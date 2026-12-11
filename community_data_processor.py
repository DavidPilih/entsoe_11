# community_data_processor.py

import pandas as pd
from typing import Dict, List, Tuple, Any


def _detect_member_columns(consumption_df: pd.DataFrame) -> List[str]:
    """
    Vrne seznam stolpcev članov skupnosti iz porabniškega DataFrame.
    Izloči:
    - timestamp
    - Skupna poraba skupnosti
    """
    excluded = {"timestamp", "Skupna poraba skupnosti"}
    return [col for col in consumption_df.columns if col not in excluded]


def _detect_generation_columns(generation_df: pd.DataFrame) -> List[str]:
    """
    Vrne seznam stolpcev proizvodnih virov.
    Izloči timestamp.
    """
    return [col for col in generation_df.columns if col != "timestamp"]


def validate_community_dataframes(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame
) -> Tuple[List[str], List[str]]:
    """
    Osnovna preverba porabe in proizvodnje pred združitvijo.

    Vrne:
    - errors
    - warnings
    """
    errors: List[str] = []
    warnings: List[str] = []

    if consumption_df is None or consumption_df.empty:
        errors.append("Porabniški podatki ne obstajajo ali so prazni.")
        return errors, warnings

    if generation_df is None or generation_df.empty:
        errors.append("Podatki proizvodnje ne obstajajo ali so prazni.")
        return errors, warnings

    if "Skupna poraba skupnosti" not in consumption_df.columns:
        errors.append("V porabniških podatkih manjka stolpec 'Skupna poraba skupnosti'.")

    if "timestamp" not in consumption_df.columns:
        warnings.append("V porabniških podatkih ni stolpca 'timestamp'. Združitev bo potekala samo po vrsticah.")

    member_columns = _detect_member_columns(consumption_df)
    if not member_columns:
        errors.append("V porabniških podatkih ni zaznan noben stolpec člana skupnosti.")

    generation_columns = _detect_generation_columns(generation_df)
    if not generation_columns:
        errors.append("V proizvodnih podatkih ni zaznan noben stolpec proizvodnega vira.")

    if len(consumption_df) != len(generation_df):
        warnings.append(
            f"Poraba ({len(consumption_df)} vrstic) in proizvodnja ({len(generation_df)} vrstic) nimata enake dolžine. "
            f"Podatki bodo obrezani na krajšo dolžino."
        )

    if "timestamp" in consumption_df.columns:
        duplicate_timestamps = int(consumption_df["timestamp"].duplicated().sum())
        if duplicate_timestamps > 0:
            warnings.append(f"Zaznanih je {duplicate_timestamps} podvojenih časovnih značk v porabniških podatkih.")

    return errors, warnings


def prepare_community_input_data(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame
) -> Tuple[pd.DataFrame, Dict[str, Any], List[str]]:
    """
    Združi porabo in proizvodnjo v enoten DataFrame za nadaljnje račune.
    """

    errors, warnings = validate_community_dataframes(consumption_df, generation_df)
    if errors:
        raise ValueError(" | ".join(errors))

    min_rows = min(len(consumption_df), len(generation_df))

    cons = consumption_df.iloc[:min_rows].reset_index(drop=True).copy()
    gen = generation_df.iloc[:min_rows].reset_index(drop=True).copy()

    member_columns = _detect_member_columns(cons)
    generation_columns = _detect_generation_columns(gen)

    # Pretvorba v numeric
    for col in member_columns + ["Skupna poraba skupnosti"]:
        cons[col] = pd.to_numeric(cons[col], errors="coerce").fillna(0.0)

    for col in generation_columns:
        gen[col] = pd.to_numeric(gen[col], errors="coerce").fillna(0.0)


    if "timestamp" in cons.columns and "timestamp" in gen.columns:
        prepared_df = cons.merge(gen, on="timestamp", how="inner")
    else:
        prepared_df = pd.concat([cons, gen], axis=1)

    # Skupna proizvodnja
    prepared_df["Skupna proizvodnja skupnosti"] = prepared_df[generation_columns].sum(axis=1)

    metadata = {
        "row_count": len(prepared_df),
        "member_columns": member_columns,
        "generation_columns": generation_columns,
        "has_timestamp": "timestamp" in prepared_df.columns,
        "total_consumption_kwh": float(prepared_df["Skupna poraba skupnosti"].sum()),
        "total_generation_kwh": float(prepared_df["Skupna proizvodnja skupnosti"].sum()),
    }

    return prepared_df, metadata, warnings


def calculate_basic_community_flows(
    prepared_df: pd.DataFrame
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Osnovni energijski tokovi brez baterije
    """

    required_cols = {"Skupna poraba skupnosti", "Skupna proizvodnja skupnosti"}
    missing = required_cols - set(prepared_df.columns)
    if missing:
        raise ValueError(f"Manjkajo zahtevani stolpci: {sorted(missing)}")

    result_df = prepared_df.copy()

    result_df["Neposredna lastna raba"] = result_df[
        ["Skupna poraba skupnosti", "Skupna proizvodnja skupnosti"]
    ].min(axis=1)

    result_df["Prevzem iz omrežja"] = (
        result_df["Skupna poraba skupnosti"] - result_df["Neposredna lastna raba"]
    ).clip(lower=0)

    result_df["Oddaja v omrežje"] = (
        result_df["Skupna proizvodnja skupnosti"] - result_df["Neposredna lastna raba"]
    ).clip(lower=0)

    total_consumption = float(result_df["Skupna poraba skupnosti"].sum())
    total_generation = float(result_df["Skupna proizvodnja skupnosti"].sum())
    total_self = float(result_df["Neposredna lastna raba"].sum())
    total_import = float(result_df["Prevzem iz omrežja"].sum())
    total_export = float(result_df["Oddaja v omrežje"].sum())

    summary = {
        "Skupna poraba [kWh]": total_consumption,
        "Skupna proizvodnja [kWh]": total_generation,
        "Neposredna lastna raba [kWh]": total_self,
        "Prevzem iz omrežja [kWh]": total_import,
        "Oddaja v omrežje [kWh]": total_export,
        "Stopnja samooskrbe [%]": (total_self / total_consumption * 100) if total_consumption else 0,
        "Stopnja lastne rabe [%]": (total_self / total_generation * 100) if total_generation else 0,
    }

    return result_df, summary