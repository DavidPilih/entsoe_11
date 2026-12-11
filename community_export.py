from io import BytesIO
import re
import pandas as pd


def _safe_numeric(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _get_timestamp_series(*dfs: pd.DataFrame, preferred_col: str = "timestamp") -> pd.Series:
    for df in dfs:
        if df is not None and not df.empty and preferred_col in df.columns:
            return df[preferred_col].reset_index(drop=True)
    raise ValueError("Ni bilo mogoče najti stolpca 'timestamp' v podanih podatkih.")


def _autosize_worksheet(
    worksheet,
    df: pd.DataFrame,
    min_width: int = 14,
    max_width: int = 35
) -> None:
    for i, col in enumerate(df.columns):
        if df.empty:
            max_len = len(str(col))
        else:
            max_len = max(len(str(col)), df[col].astype(str).map(len).max())
        width = min(max(max_len + 2, min_width), max_width)
        worksheet.set_column(i, i, width)


def build_skupnost_15min_sheet(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame | None = None,
    allocation_df: pd.DataFrame | None = None,
    battery_debug_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Glavni 15-min pregled na nivoju celotne skupnosti.
    """
    if consumption_df is None or consumption_df.empty:
        raise ValueError("consumption_df je prazen.")

    timestamp = _get_timestamp_series(
        consumption_df,
        generation_df,
        allocation_df,
        battery_debug_df
    )

    result = pd.DataFrame({
        "Časovna značka": timestamp
    })

    if "Skupna poraba skupnosti" in consumption_df.columns:
        result["Skupna poraba skupnosti [kWh]"] = _safe_numeric(
            consumption_df["Skupna poraba skupnosti"]
        ).reset_index(drop=True)

    if generation_df is not None and not generation_df.empty:
        if "Skupna proizvodnja skupnosti" in generation_df.columns:
            result["Skupna proizvodnja skupnosti [kWh]"] = _safe_numeric(
                generation_df["Skupna proizvodnja skupnosti"]
            ).reset_index(drop=True)
        else:
            generation_cols = [c for c in generation_df.columns if c != "timestamp"]
            if generation_cols:
                result["Skupna proizvodnja skupnosti [kWh]"] = generation_df[generation_cols].apply(
                    pd.to_numeric, errors="coerce"
                ).fillna(0.0).sum(axis=1).reset_index(drop=True)

    if allocation_df is not None and not allocation_df.empty:
        allocated_cols = [c for c in allocation_df.columns if c.endswith(" | Dodeljena proizvodnja")]
        direct_use_cols = [c for c in allocation_df.columns if c.endswith(" | Neposredna raba")]
        export_loss_cols = [c for c in allocation_df.columns if c.endswith(" | Višek ")]
        grid_import_cols = [c for c in allocation_df.columns if c.endswith(" | Manko iz omrežja")]
        cons_charge_cols = [c for c in allocation_df.columns if c.endswith(" | Polnjenje baterije poraba")]
        cons_discharge_cols = [c for c in allocation_df.columns if c.endswith(" | Praznjenje baterije poraba")]
        cons_soc_cols = [c for c in allocation_df.columns if c.endswith(" | SoC baterije poraba [kWh]")]

        if cons_charge_cols:
            result["Skupno polnjenje porabniških baterij [kWh]"] = allocation_df[cons_charge_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if cons_discharge_cols:
            result["Skupno praznjenje porabniških baterij [kWh]"] = allocation_df[cons_discharge_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if cons_soc_cols:
            result["Skupni SoC porabniških baterij [kWh]"] = allocation_df[cons_soc_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if allocated_cols:
            result["Skupna dodeljena proizvodnja [kWh]"] = allocation_df[allocated_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if direct_use_cols:
            result["Neposredna raba skupnosti [kWh]"] = allocation_df[direct_use_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if export_loss_cols:
            result["Višek [kWh]"] = allocation_df[export_loss_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if grid_import_cols:
            result["Manko iz omrežja [kWh]"] = allocation_df[grid_import_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

    if battery_debug_df is not None and not battery_debug_df.empty:
        charge_cols = [c for c in battery_debug_df.columns if " | Polnjenje baterije" in c]
        discharge_cols = [c for c in battery_debug_df.columns if " | Praznjenje baterije" in c]
        soc_cols = [c for c in battery_debug_df.columns if " | SoC baterije [kWh]" in c]

        if charge_cols:
            result["Skupno polnjenje baterij [kWh]"] = battery_debug_df[charge_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if discharge_cols:
            result["Skupno praznjenje baterij [kWh]"] = battery_debug_df[discharge_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

        if soc_cols:
            result["Skupni SoC baterij [kWh]"] = battery_debug_df[soc_cols].apply(
                pd.to_numeric, errors="coerce"
            ).fillna(0.0).sum(axis=1).reset_index(drop=True)

    return result


def build_clani_15min_wide_sheet(
    allocation_df: pd.DataFrame
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Pripravi podatke za wide Excel izpis članov:
    - 1. stolpec: Časovna značka
    - nato za vsakega člana 6 stolpcev vzporedno

    Vrne:
    - data_df: podatki brez posebne glave
    - header_groups: seznam skupin za merge v Excelu
    """
    if allocation_df is None or allocation_df.empty:
        raise ValueError("allocation_df je prazen.")

    if "timestamp" not in allocation_df.columns:
        raise ValueError("V allocation_df manjka stolpec 'timestamp'.")

    member_names = []
    for col in allocation_df.columns:
        if col.endswith(" | Poraba"):
            member = col.replace(" | Poraba", "").strip()
            member_names.append(member)

    member_names = list(dict.fromkeys(member_names))

    if not member_names:
        raise ValueError("V allocation_df ni bilo mogoče najti članov.")

    data_df = pd.DataFrame({
        "Časovna značka": allocation_df["timestamp"].reset_index(drop=True)
    })

    header_groups = []
    current_col_idx = 1

    for member in member_names:
        col_poraba = f"{member} | Poraba"
        col_delez = f"{member} | Delež"
        col_dodeljena = f"{member} | Dodeljena proizvodnja"
        col_neposredna = f"{member} | Neposredna raba"
        col_visek = f"{member} | Višek "
        col_manko = f"{member} | Manko iz omrežja"
        col_charge = f"{member} | Polnjenje baterije poraba"
        col_discharge = f"{member} | Praznjenje baterije poraba"
        col_soc = f"{member} | SoC baterije poraba [kWh]"

        missing_cols = [
            c for c in [
                col_poraba,
                col_delez,
                col_dodeljena,
                col_neposredna,
                col_visek,
                col_manko,
            ]
            if c not in allocation_df.columns
        ]
        if missing_cols:
            raise ValueError(
                f"Za člana '{member}' manjkajo stolpci v allocation_df: {missing_cols}"
            )

        share_percent = 0.0
        share_series = _safe_numeric(allocation_df[col_delez]).reset_index(drop=True)
        if not share_series.empty:
            share_percent = float(share_series.iloc[0]) * 100.0

        start_col = current_col_idx

        export_columns = [
            (f"{member} | Osnovna poraba [kWh]", col_poraba),
            (f"{member} | Dodeljena proizvodnja [kWh]", col_dodeljena),
            (f"{member} | Neposredna raba [kWh]", col_neposredna),
            (f"{member} | Višek [kWh]", col_visek),
            (f"{member} | Nova poraba iz omrežja [kWh]", col_manko),
        ]

        if col_charge in allocation_df.columns:
            export_columns.append((f"{member} | Polnjenje porabniške baterije [kWh]", col_charge))
        if col_discharge in allocation_df.columns:
            export_columns.append((f"{member} | Praznjenje porabniške baterije [kWh]", col_discharge))
        if col_soc in allocation_df.columns:
            export_columns.append((f"{member} | SoC porabniške baterije [kWh]", col_soc))

        for out_col, src_col in export_columns:
            data_df[out_col] = _safe_numeric(allocation_df[src_col]).reset_index(drop=True)

        data_df[f"{member} | Prihranek [kWh]"] = (
            data_df[f"{member} | Osnovna poraba [kWh]"]
            - data_df[f"{member} | Nova poraba iz omrežja [kWh]"]
        )

        end_col = current_col_idx + len(export_columns)

        header_groups.append({
            "member_name": member,
            "share_percent": share_percent,
            "start_col": start_col,
            "end_col": end_col,
            "has_consumer_battery": col_charge in allocation_df.columns or col_discharge in allocation_df.columns or col_soc in allocation_df.columns,
        })

        current_col_idx = end_col + 1

    return data_df, header_groups


def write_clani_15min_wide_sheet(
    writer,
    allocation_df: pd.DataFrame,
    sheet_name: str = "Clani_15min"
) -> None:
    """
    Zapiše Clani_15min v wide obliki z merge glavo:
    - vrstica 1: ime člana + letni delež
    - vrstica 2: naslovi stolpcev
    - vrstica 3 naprej: podatki
    """
    data_df, header_groups = build_clani_15min_wide_sheet(allocation_df)

    workbook = writer.book
    worksheet = workbook.add_worksheet(sheet_name)
    writer.sheets[sheet_name] = worksheet

    fmt_top = workbook.add_format({
        "bold": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    fmt_sub = workbook.add_format({
        "bold": True,
        "text_wrap": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    fmt_time = workbook.add_format({
        "bold": True,
        "text_wrap": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    worksheet.merge_range(0, 0, 1, 0, "Časovna značka", fmt_time)

    for group in header_groups:
        start_col = group["start_col"]
        end_col = group["end_col"]
        member_name = group["member_name"]
        share_percent = group["share_percent"]

        top_text = f"{member_name} | Letni delež: {share_percent:.4f} %"
        worksheet.merge_range(0, start_col, 0, end_col, top_text, fmt_top)

    worksheet.write(1, 0, "Časovna značka", fmt_sub)

    col_idx = 1
    for group in header_groups:
        subheaders = [
            "Osnovna poraba [kWh]",
            "Dodeljena proizvodnja [kWh]",
            "Neposredna raba [kWh]",
            "Višek [kWh]",
            "Nova poraba iz omrežja [kWh]",
        ]

        if group.get("has_consumer_battery", False):
            subheaders.extend([
                "Polnjenje porabniške baterije [kWh]",
                "Praznjenje porabniške baterije [kWh]",
                "SoC porabniške baterije [kWh]",
            ])

        subheaders.append("Prihranek [kWh]")

        for sub in subheaders:
            worksheet.write(1, col_idx, sub, fmt_sub)
            col_idx += 1

    worksheet.write(1, 0, "Časovna značka", fmt_sub)

    col_idx = 1
    for _group in header_groups:
        for sub in subheaders:
            worksheet.write(1, col_idx, sub, fmt_sub)
            col_idx += 1

    data_df.to_excel(
        writer,
        sheet_name=sheet_name,
        index=False,
        header=False,
        startrow=2
    )

    worksheet.set_row(0, 24)
    worksheet.set_row(1, 36)
    worksheet.set_column(0, 0, 22)
    worksheet.set_column(1, len(data_df.columns) - 1, 22)
    worksheet.freeze_panes(2, 1)


def build_viri_baterije_15min_wide_sheet(
    battery_debug_df: pd.DataFrame
) -> tuple[pd.DataFrame, list[dict]]:
    """
    Pripravi podatke za wide Excel izpis proizvodnih virov:
    - 1. stolpec: Časovna značka
    - nato za vsak vir 10 stolpcev vzporedno

    Vrne:
    - data_df: podatki brez posebne glave
    - header_groups: seznam skupin za merge v Excelu
    """
    if battery_debug_df is None or battery_debug_df.empty:
        raise ValueError("battery_debug_df je prazen.")

    if "timestamp" not in battery_debug_df.columns:
        raise ValueError("V battery_debug_df manjka stolpec 'timestamp'.")

    pattern = re.compile(r"^(.*?) \| ")
    source_names = []

    for col in battery_debug_df.columns:
        if col == "timestamp":
            continue
        match = pattern.match(col)
        if match:
            source_names.append(match.group(1).strip())

    source_names = list(dict.fromkeys(source_names))

    if not source_names:
        raise ValueError("V battery_debug_df ni bilo mogoče najti virov.")

    data_df = pd.DataFrame({
        "Časovna značka": battery_debug_df["timestamp"].reset_index(drop=True)
    })

    header_groups = []
    current_col_idx = 1

    suffixes = [
        "Surova proizvodnja",
        "Polnjenje baterije",
        "Praznjenje baterije",
        "SoC baterije [kWh]",
        "Neto proizvodnja",
        "Višek SE pred baterijo",
        "Višek SE po bateriji",
        "Manko sistema pred baterijo",
        "Manko sistema po bateriji",
        "Odrez zaradi omejitve pred baterijo",
        "Odrez zaradi omejitve po bateriji",
    ]

    nice_names = [
        "Surova proizvodnja [kWh]",
        "Polnjenje baterije [kWh]",
        "Praznjenje baterije [kWh]",
        "SoC baterije [kWh]",
        "Neto proizvodnja [kWh]",
        "Višek SE pred baterijo [kWh]",
        "Višek SE po bateriji [kWh]",
        "Manko sistema pred baterijo [kWh]",
        "Manko sistema po bateriji [kWh]",
        "Odrez pred baterijo [kWh]",
        "Odrez po bateriji [kWh]",
    ]

    for source in source_names:
        start_col = current_col_idx

        for suffix, nice_name in zip(suffixes, nice_names):
            full_col = f"{source} | {suffix}"
            if full_col in battery_debug_df.columns:
                data_df[f"{source} | {nice_name}"] = _safe_numeric(
                    battery_debug_df[full_col]
                ).reset_index(drop=True)
            else:
                data_df[f"{source} | {nice_name}"] = 0.0

            current_col_idx += 1

        end_col = current_col_idx - 1

        header_groups.append({
            "source_name": source,
            "start_col": start_col,
            "end_col": end_col,
        })

    return data_df, header_groups


def write_viri_baterije_15min_wide_sheet(
    writer,
    battery_debug_df: pd.DataFrame,
    sheet_name: str = "Viri_baterije_15min"
) -> None:
    """
    Zapiše Viri_baterije_15min v wide obliki z merge glavo:
    - vrstica 1: ime vira
    - vrstica 2: naslovi stolpcev
    - vrstica 3 naprej: podatki
    """
    data_df, header_groups = build_viri_baterije_15min_wide_sheet(battery_debug_df)

    workbook = writer.book
    worksheet = workbook.add_worksheet(sheet_name)
    writer.sheets[sheet_name] = worksheet

    fmt_top = workbook.add_format({
        "bold": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    fmt_sub = workbook.add_format({
        "bold": True,
        "text_wrap": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    fmt_time = workbook.add_format({
        "bold": True,
        "text_wrap": True,
        "align": "center",
        "valign": "vcenter",
        "border": 1
    })

    worksheet.merge_range(0, 0, 1, 0, "Časovna značka", fmt_time)

    for group in header_groups:
        worksheet.merge_range(
            0,
            group["start_col"],
            0,
            group["end_col"],
            group["source_name"],
            fmt_top
        )

    subheaders = [
        "Surova proizvodnja [kWh]",
        "Polnjenje baterije [kWh]",
        "Praznjenje baterije [kWh]",
        "SoC baterije [kWh]",
        "Neto proizvodnja [kWh]",
        "Višek SE pred baterijo [kWh]",
        "Višek SE po bateriji [kWh]",
        "Manko sistema pred baterijo [kWh]",
        "Manko sistema po bateriji [kWh]",
        "Odrez pred baterijo [kWh]",
        "Odrez po bateriji [kWh]",
    ]

    worksheet.write(1, 0, "Časovna značka", fmt_sub)

    col_idx = 1
    for _group in header_groups:
        for sub in subheaders:
            worksheet.write(1, col_idx, sub, fmt_sub)
            col_idx += 1

    data_df.to_excel(
        writer,
        sheet_name=sheet_name,
        index=False,
        header=False,
        startrow=2
    )

    worksheet.set_row(0, 24)
    worksheet.set_row(1, 42)
    worksheet.set_column(0, 0, 22)
    worksheet.set_column(1, len(data_df.columns) - 1, 21)
    worksheet.freeze_panes(2, 1)


def export_community_analysis_excel(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame | None = None,
    allocation_df: pd.DataFrame | None = None,
    allocation_summary_df: pd.DataFrame | None = None,
    battery_debug_df: pd.DataFrame | None = None,
) -> BytesIO:
    """
    Pripravi Excel s 4 sheeti:
    - Skupnost_15min
    - Clani_15min
    - Viri_baterije_15min
    - Povzetek_clanov
    """
    output = BytesIO()

    with pd.ExcelWriter(
        output,
        engine="xlsxwriter",
        datetime_format="dd.mm.yyyy hh:mm"
    ) as writer:
        # 1) Skupnost
        skupnost_df = build_skupnost_15min_sheet(
            consumption_df=consumption_df,
            generation_df=generation_df,
            allocation_df=allocation_df,
            battery_debug_df=battery_debug_df,
        )
        skupnost_df.to_excel(writer, sheet_name="Skupnost_15min", index=False)
        _autosize_worksheet(writer.sheets["Skupnost_15min"], skupnost_df)

        # 2) Člani - wide
        if allocation_df is not None and not allocation_df.empty:
            write_clani_15min_wide_sheet(
                writer=writer,
                allocation_df=allocation_df,
                sheet_name="Clani_15min"
            )

        # 3) Viri in baterije - wide
        if battery_debug_df is not None and not battery_debug_df.empty:
            write_viri_baterije_15min_wide_sheet(
                writer=writer,
                battery_debug_df=battery_debug_df,
                sheet_name="Viri_baterije_15min"
            )

        # 4) Povzetek članov
        if allocation_summary_df is not None and not allocation_summary_df.empty:
            povzetek_df = allocation_summary_df.copy()
            povzetek_df.to_excel(writer, sheet_name="Povzetek_clanov", index=False)
            _autosize_worksheet(writer.sheets["Povzetek_clanov"], povzetek_df)

    output.seek(0)
    return output