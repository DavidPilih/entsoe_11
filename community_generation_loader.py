# community_generation_loader.py

import pandas as pd
from typing import List, Dict, Tuple, Any
from io import StringIO
import calendar
import pandas as pd
from io import StringIO


def _safe_name(value: Any, default: str = "Vir") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _read_uploaded_file_text(file) -> str:
    """
    Prebere uploaded file v besedilo in resetira kazalec datoteke.
    """
    if file is None:
        raise ValueError("Datoteka ni naložena.")

    raw = file.read()

    try:
        file.seek(0)
    except Exception:
        pass

    if isinstance(raw, bytes):
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            return raw.decode("latin-1")

    return str(raw)


def _extract_pvgis_csv_block(text: str) -> pd.DataFrame:
    """
    Iz PVGIS CSV besedila izlušči tabelarični del:

    - prvih 10 vrstic = meta
    - 11. vrstica = glava
    - nato sledi 8760 ali 8784 vrstic podatkov
    """
    lines = text.splitlines()

    if len(lines) < 12:
        raise ValueError("Datoteka je prekratka in ne vsebuje pričakovane PVGIS strukture.")

    header_line = lines[10].strip().strip('"')
    data_lines_all = [line.strip().strip('"') for line in lines[11:] if line.strip() != ""]

    if not header_line.startswith("time,"):
        raise ValueError(
            f"Pričakovana glava v vrstici 11 se ne začne z 'time,'. Najdeno: {header_line}"
        )

    data_lines_only = []
    for line in data_lines_all:
        if len(line) >= 13 and line[:8].isdigit() and ":" in line:
            data_lines_only.append(line)
        else:
            break

    if not data_lines_only:
        raise ValueError("Po glavi ni bilo najdenih nobenih podatkovnih vrstic.")

    first_timestamp = data_lines_only[0].split(",")[0]
    first_dt = pd.to_datetime(first_timestamp, format="%Y%m%d:%H%M", errors="coerce")

    if pd.isna(first_dt):
        raise ValueError(f"Prve časovne značke ni bilo mogoče prebrati: {first_timestamp}")

    expected_rows = 8784 if calendar.isleap(first_dt.year) else 8760

    if len(data_lines_only) < expected_rows:
        raise ValueError(
            f"Najdenih je {len(data_lines_only)} vrstic podatkov, "
            f"za leto {first_dt.year} pa jih pričakujem {expected_rows}."
        )

    data_lines_only = data_lines_only[:expected_rows]

    csv_text = "\n".join([header_line] + data_lines_only)

    df = pd.read_csv(StringIO(csv_text), sep=",", engine="python")
    df.columns = [str(col).strip() for col in df.columns]

    return df


def _find_power_column(df_raw: pd.DataFrame) -> str:
    """
    Poišče pravi stolpec za moč PV sistema.
    Prednost ima stolpec 'P'.
    """
    columns = [str(col).strip() for col in df_raw.columns]

    if "P" in columns:
        return "P"

    # fallback, če bi bil stolpec poimenovan malo drugače
    for col in columns:
        if col.lower() == "p":
            return col

    raise ValueError(
        "V PVGIS datoteki ni stolpca 'P' (PV system power)."
    )


def _prepare_pvgis_generation_profile(
    df_raw: pd.DataFrame,
    source_name: str,
    source_power_kwp: float,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Pripravi PVGIS podatke:
    - čas vzame iz stolpca 'time'
    - moč vzame iz stolpca 'P'
    - čas ':10' premakne na polno uro
    - urno moč v W pretvori v 15-min energijo v kWh
    - nato pomnoži z močjo vira [kWp]

    Predpostavka:
    - datoteka predstavlja profil za 1 kWp
    """
    if df_raw.empty:
        raise ValueError(f"PVGIS podatki za vir '{source_name}' so prazni.")

    if "time" not in df_raw.columns:
        raise ValueError(f"PVGIS datoteka za vir '{source_name}' nima stolpca 'time'.")

    power_col = _find_power_column(df_raw)

    df = df_raw[["time", power_col]].copy()
    df.columns = ["timestamp_raw", source_name]

    df["timestamp"] = pd.to_datetime(
        df["timestamp_raw"],
        format="%Y%m%d:%H%M",
        errors="coerce"
    )

    invalid_timestamps = int(df["timestamp"].isna().sum())
    if invalid_timestamps > 0:
        raise ValueError(
            f"Vir '{source_name}' vsebuje {invalid_timestamps} neveljavnih časovnih značk."
        )

    df[source_name] = pd.to_numeric(df[source_name], errors="coerce")
    invalid_values = int(df[source_name].isna().sum())
    df[source_name] = df[source_name].fillna(0.0)

    # Negativne vrednosti moči za proizvodnjo nimajo smisla -> 0
    negative_count = int((df[source_name] < 0).sum())
    df[source_name] = df[source_name].clip(lower=0.0)

    # Čas je podan na :10, mi pa želimo uro poravnati na :00
    df["timestamp"] = df["timestamp"] - pd.Timedelta(minutes=10)

    expanded_rows = []
    for _, row in df.iterrows():
        base_ts = row["timestamp"]
        power_w = float(row[source_name])

        # W -> kWh za 15 min:
        # power_w / 1000 = kW
        # * 0.25 h = kWh
        energy_15min_kwh_for_1kwp = power_w / 1000.0 / 4.0

        for add_min in (0, 15, 30, 45):
            expanded_rows.append({
                "timestamp": base_ts + pd.Timedelta(minutes=add_min),
                source_name: energy_15min_kwh_for_1kwp
            })

    df_15 = pd.DataFrame(expanded_rows)

    # Skaliranje z močjo vira iz GUI
    source_power_kwp = float(source_power_kwp) if source_power_kwp is not None else 0.0
    df_15[source_name] = df_15[source_name] * source_power_kwp

    metadata = {
        "source_name": source_name,
        "source_power_kwp": source_power_kwp,
        "source_format": "PVGIS time,P,...",
        "source_value_column": power_col,
        "rows_before_expand": len(df),
        "rows_after_expand": len(df_15),
        "invalid_values_replaced_with_zero": invalid_values,
        "negative_values_clipped_to_zero": negative_count,
        "annual_energy_kwh": float(df_15[source_name].sum()),
    }

    return df_15, metadata


def load_single_generation_profile(
    file,
    source_name: str,
    source_power_kwp: float
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Prebere en profil proizvodnje iz PVGIS CSV datoteke.
    """
    if file is None:
        raise ValueError(f"Datoteka za vir '{source_name}' ni naložena.")

    clean_name = _safe_name(source_name, "Vir")
    text = _read_uploaded_file_text(file)
    df_raw = _extract_pvgis_csv_block(text)

    return _prepare_pvgis_generation_profile(
        df_raw=df_raw,
        source_name=clean_name,
        source_power_kwp=source_power_kwp
    )


def load_generation_sources(
    source_configs: List[Dict[str, Any]]
) -> Tuple[pd.DataFrame, List[Dict[str, Any]], List[str]]:
    """
    Prebere vse proizvodne vire skupnosti.

    source_configs:
    [
        {
            "name": "SE 1",
            "power_kwp": 50.0,
            "file": uploaded_file_object
        },
        ...
    ]

    Vrne:
    - generation_df: vsi viri v ločenih stolpcih + timestamp
    - sources_meta
    - warnings
    """
    if not source_configs:
        raise ValueError("Ni podan noben proizvodni vir.")

    source_frames = []
    sources_meta = []
    warnings = []
    used_names = set()

    for i, source in enumerate(source_configs):
        raw_name = source.get("name", f"Vir {i+1}")
        clean_name = _safe_name(raw_name, f"Vir {i+1}")

        final_name = clean_name
        suffix = 2
        while final_name in used_names:
            final_name = f"{clean_name}_{suffix}"
            suffix += 1

        if final_name != clean_name:
            warnings.append(
                f"Ime vira '{clean_name}' je bilo preimenovano v '{final_name}', ker ni bilo unikatno."
            )

        used_names.add(final_name)

        source_file = source.get("file", None)
        source_power_kwp = source.get("power_kwp", 0.0)

        df_source, meta = load_single_generation_profile(
            file=source_file,
            source_name=final_name,
            source_power_kwp=source_power_kwp
        )

        source_frames.append(df_source)
        sources_meta.append(meta)

    merged_df = source_frames[0].copy()
    for df_part in source_frames[1:]:
        merged_df = merged_df.merge(df_part, on="timestamp", how="outer")

    generation_columns = [c for c in merged_df.columns if c != "timestamp"]
    merged_df[generation_columns] = merged_df[generation_columns].apply(
        pd.to_numeric, errors="coerce"
    ).fillna(0.0)

    merged_df = merged_df.sort_values("timestamp").reset_index(drop=True)

    return merged_df, sources_meta, warnings