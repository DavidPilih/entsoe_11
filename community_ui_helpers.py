import pandas as pd


def build_consumption_member_summary(cons_df: pd.DataFrame, meta: dict) -> pd.DataFrame:
    member_columns_final = [
        col for col in cons_df.columns
        if col not in ["timestamp", "Skupna poraba skupnosti"]
    ]

    start_ts = cons_df["timestamp"].min() if "timestamp" in cons_df.columns else None
    end_ts = cons_df["timestamp"].max() if "timestamp" in cons_df.columns else None

    bad_value_counts = meta.get("non_numeric_values_replaced_with_zero", {})
    total_community_consumption = (
        float(cons_df["Skupna poraba skupnosti"].sum())
        if "Skupna poraba skupnosti" in cons_df.columns else 0.0
    )

    member_summary_rows = []
    for col in member_columns_final:
        member_sum = float(cons_df[col].sum())
        member_avg = float(cons_df[col].mean())
        member_max_energy = float(cons_df[col].max())

        # 15-min energija [kWh] -> moč [kW]
        member_max_power = member_max_energy * 4.0

        # Povprečje 5 največjih moči v bloku 1
        avg_top5_block1_power = None
        if "Blok" in cons_df.columns:
            block1_series = pd.to_numeric(
                cons_df.loc[cons_df["Blok"] == 1, col],
                errors="coerce"
            ).fillna(0.0)

            if not block1_series.empty:
                top5_block1_power = (block1_series * 4.0).nlargest(5)
                if not top5_block1_power.empty:
                    avg_top5_block1_power = float(top5_block1_power.mean())

        member_summary_rows.append({
            "Član skupnosti": col,
            "Vsota porabe [kWh]": round(member_sum, 0),
            "Delež v skupni porabi [%]": round(
                (member_sum / total_community_consumption * 100.0)
                if total_community_consumption > 0 else 0.0,
                2
            ),
            "Povprečna poraba [kWh]": round(member_avg, 2),
            "Maksimalna poraba [kWh]": round(member_max_energy, 2),
            "Maksimalna moč [kW]": round(member_max_power, 2),
            "Povprečje 5 max moči v bloku 1 [kW]": round(avg_top5_block1_power, 2)
            if avg_top5_block1_power is not None else None,
            "Napačne/prazne vrednosti": int(bad_value_counts.get(col, 0)),
            "Število vrstic": len(cons_df),
            "Začetni datum": start_ts,
            "Zadnji datum": end_ts,
            "Časovni korak": meta.get("detected_time_step", "-"),
            "Podvojeni timestampi": meta.get("duplicate_timestamps", 0),
        })

    return pd.DataFrame(member_summary_rows)


def build_generation_summary(generation_df: pd.DataFrame, gen_meta_raw: list) -> pd.DataFrame:
    summary_rows = []
    for item in gen_meta_raw:
        source_name = item.get("source_name", "-")
        source_power = item.get("source_power_kwp", 0.0)

        annual_energy = 0.0
        if source_name in generation_df.columns:
            annual_energy = float(
                pd.to_numeric(generation_df[source_name], errors="coerce")
                .fillna(0)
                .sum()
            )

        summary_rows.append({
            "Naziv vira": source_name,
            "Moč vira [kWp]": round(float(source_power), 2),
            "Letna proizvodnja [kWh]": round(annual_energy, 2),
            "Število vrstic": item.get("rows_after_expand", 0),
            "Nadomeščene neštevilske vrednosti": item.get("invalid_values_replaced_with_zero", 0),
        })

    total_power = sum(
        float(row["Moč vira [kWp]"])
        for row in summary_rows
        if isinstance(row["Moč vira [kWp]"], (int, float))
    )

    total_energy = sum(
        float(row["Letna proizvodnja [kWh]"])
        for row in summary_rows
        if isinstance(row["Letna proizvodnja [kWh]"], (int, float))
    )

    summary_rows.append({
        "Naziv vira": "SKUPAJ",
        "Moč vira [kWp]": round(total_power, 2),
        "Letna proizvodnja [kWh]": round(total_energy, 2),
        "Število vrstic": "",
        "Nadomeščene neštevilske vrednosti": "",
    })

    return pd.DataFrame(summary_rows)

def build_allocation_summary_from_result_df(allocation_df: pd.DataFrame) -> pd.DataFrame:
    if allocation_df is None or allocation_df.empty:
        return pd.DataFrame()

    member_names = []
    for col in allocation_df.columns:
        if col.endswith(" | Poraba"):
            member_names.append(col.replace(" | Poraba", "").strip())
    member_names = list(dict.fromkeys(member_names))

    summary_rows = []
    for member in member_names:
        share_col = f"{member} | Delež"
        consumption_col = f"{member} | Poraba"
        allocated_col = f"{member} | Dodeljena proizvodnja"
        direct_use_col = f"{member} | Neposredna raba"
        export_col = f"{member} | Višek "
        import_col = f"{member} | Manko iz omrežja"
        batt_charge_col = f"{member} | Polnjenje baterije poraba"
        batt_discharge_col = f"{member} | Praznjenje baterije poraba"

        share_percent = 0.0
        if share_col in allocation_df.columns:
            share_series = pd.to_numeric(allocation_df[share_col], errors="coerce").fillna(0.0)
            if not share_series.empty:
                share_percent = float(share_series.iloc[0]) * 100.0

        row = {
            "Član skupnosti": member,
            "Skupna poraba [kWh]": round(float(pd.to_numeric(allocation_df.get(consumption_col, 0.0), errors="coerce").fillna(0.0).sum()), 2),
            "Dodeljena proizvodnja [kWh]": round(float(pd.to_numeric(allocation_df.get(allocated_col, 0.0), errors="coerce").fillna(0.0).sum()), 2),
            "Neposredna raba [kWh]": round(float(pd.to_numeric(allocation_df.get(direct_use_col, 0.0), errors="coerce").fillna(0.0).sum()), 2),
            "Višek [kWh]": round(float(pd.to_numeric(allocation_df.get(export_col, 0.0), errors="coerce").fillna(0.0).sum()), 2),
            "Manko iz omrežja [kWh]": round(float(pd.to_numeric(allocation_df.get(import_col, 0.0), errors="coerce").fillna(0.0).sum()), 2),
        }

        if share_col in allocation_df.columns:
            if allocation_df[share_col].nunique(dropna=False) <= 1:
                row["Letni delež [%]"] = round(share_percent, 4)
            else:
                row["Povprečni mesečni delež [%]"] = round(
                    float(pd.to_numeric(allocation_df[share_col], errors="coerce").fillna(0.0).mean()) * 100.0,
                    4,
                )

        if batt_charge_col in allocation_df.columns:
            row["Polnjenje baterije poraba [kWh]"] = round(
                float(pd.to_numeric(allocation_df[batt_charge_col], errors="coerce").fillna(0.0).sum()), 2
            )
        if batt_discharge_col in allocation_df.columns:
            row["Praznjenje baterije poraba [kWh]"] = round(
                float(pd.to_numeric(allocation_df[batt_discharge_col], errors="coerce").fillna(0.0).sum()), 2
            )

        summary_rows.append(row)

    return pd.DataFrame(summary_rows)

def add_total_row_to_allocation_summary(allocation_summary_df: pd.DataFrame) -> pd.DataFrame:
    share_col = None
    if "Letni delež [%]" in allocation_summary_df.columns:
        share_col = "Letni delež [%]"
    elif "Povprečni mesečni delež [%]" in allocation_summary_df.columns:
        share_col = "Povprečni mesečni delež [%]"

    total_row = {
        "Član skupnosti": "SKUPAJ",
        "Skupna poraba [kWh]": round(allocation_summary_df["Skupna poraba [kWh]"].sum(), 2),
        "Dodeljena proizvodnja [kWh]": round(allocation_summary_df["Dodeljena proizvodnja [kWh]"].sum(), 2),
        "Neposredna raba [kWh]": round(allocation_summary_df["Neposredna raba [kWh]"].sum(), 2),
        "Višek [kWh]": round(allocation_summary_df["Višek [kWh]"].sum(), 2),
        "Manko iz omrežja [kWh]": round(allocation_summary_df["Manko iz omrežja [kWh]"].sum(), 2),
    }

    if share_col is not None:
        total_row[share_col] = round(allocation_summary_df[share_col].fillna(0).sum(), 4)

    if "Prevzem VT [kWh]" in allocation_summary_df.columns:
        total_row["Prevzem VT [kWh]"] = round(
            allocation_summary_df["Prevzem VT [kWh]"].fillna(0).sum(), 2
        )

    if "Prevzem MT [kWh]" in allocation_summary_df.columns:
        total_row["Prevzem MT [kWh]"] = round(
            allocation_summary_df["Prevzem MT [kWh]"].fillna(0).sum(), 2
        )

    if "Polnjenje baterije poraba [kWh]" in allocation_summary_df.columns:
        total_row["Polnjenje baterije poraba [kWh]"] = round(
            allocation_summary_df["Polnjenje baterije poraba [kWh]"].fillna(0).sum(), 2
        )

    if "Praznjenje baterije poraba [kWh]" in allocation_summary_df.columns:
        total_row["Praznjenje baterije poraba [kWh]"] = round(
            allocation_summary_df["Praznjenje baterije poraba [kWh]"].fillna(0).sum(), 2
        )

    return pd.concat(
        [allocation_summary_df, pd.DataFrame([total_row])],
        ignore_index=True
    )