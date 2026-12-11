# community_loader.py

import pandas as pd
from typing import Dict, List, Tuple, Any


def _safe_string(value: Any) -> str:
    """Varno pretvori vrednost v string brez None."""
    if value is None:
        return ""
    return str(value).strip()


def get_excel_sheets(uploaded_excel) -> List[str]:
    """
    Vrne seznam listov v naloženi Excel datoteki.
    """
    try:
        xls = pd.ExcelFile(uploaded_excel)
        return xls.sheet_names
    except Exception as e:
        raise ValueError(f"Excel datoteke ni bilo možno prebrati: {e}")


def get_excel_columns(uploaded_excel, sheet_name: str) -> List[str]:
    """
    Prebere samo glavo izbranega lista in vrne seznam stolpcev.
    """
    try:
        preview_df = pd.read_excel(uploaded_excel, sheet_name=sheet_name, nrows=5)
    except Exception as e:
        raise ValueError(f"Lista '{sheet_name}' ni bilo možno prebrati: {e}")

    columns = [_safe_string(col) for col in preview_df.columns]
    if not columns:
        raise ValueError(f"List '{sheet_name}' nima prepoznanih stolpcev.")
    return columns


def preview_excel_sheet(uploaded_excel, sheet_name: str, nrows: int = 10) -> pd.DataFrame:
    """
    Vrne kratek predogled izbranega lista.
    """
    try:
        preview_df = pd.read_excel(uploaded_excel, sheet_name=sheet_name, nrows=nrows)
        return preview_df
    except Exception as e:
        raise ValueError(f"Predogleda lista '{sheet_name}' ni bilo možno pripraviti: {e}")


def validate_consumption_excel_selection(
    uploaded_excel,
    sheet_name: str,
    timestamp_column: str,
    member_columns: List[str],
    renamed_members: Dict[str, str] | None = None,
) -> Tuple[List[str], List[str]]:
    """
    Preveri vhodne nastavitve za Excel porabnikov.
    Vrne:
    - errors: seznam napak
    - warnings: seznam opozoril
    """
    errors: List[str] = []
    warnings: List[str] = []

    if uploaded_excel is None:
        errors.append("Excel datoteka ni naložena.")
        return errors, warnings

    if not sheet_name:
        errors.append("List v Excel datoteki ni izbran.")
        return errors, warnings

    try:
        columns = get_excel_columns(uploaded_excel, sheet_name)
    except Exception as e:
        errors.append(str(e))
        return errors, warnings

    if not timestamp_column:
        errors.append("Časovni stolpec ni izbran.")
    elif timestamp_column not in columns:
        errors.append(f"Časovni stolpec '{timestamp_column}' ne obstaja na listu '{sheet_name}'.")

    if not member_columns:
        errors.append("Ni izbran noben stolpec porabe članov skupnosti.")
    else:
        missing_member_cols = [col for col in member_columns if col not in columns]
        if missing_member_cols:
            errors.append(
                f"Naslednji stolpci članov ne obstajajo na listu '{sheet_name}': {missing_member_cols}"
            )

    if timestamp_column and member_columns and timestamp_column in member_columns:
        warnings.append("Časovni stolpec je tudi med stolpci članov. To navadno ni pravilno.")

    if renamed_members:
        final_names = []
        for original_col in member_columns:
            new_name = _safe_string(renamed_members.get(original_col, original_col))
            if new_name == "":
                warnings.append(f"Novo ime za stolpec '{original_col}' je prazno. Uporabljeno bo izvorno ime.")
                new_name = original_col
            final_names.append(new_name)

        if len(final_names) != len(set(final_names)):
            errors.append("Po preimenovanju imajo nekateri člani enako ime. Imena morajo biti unikatna.")

    return errors, warnings


def load_consumption_community_excel(
    uploaded_excel,
    sheet_name: str,
    timestamp_column: str,
    member_columns: List[str],
    renamed_members: Dict[str, str] | None = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """
    Prebere Excel za porabnike skupnosti in vrne:
    - standardiziran DataFrame
    - meta podatke

    Izhodni DataFrame vsebuje:
    - timestamp
    - stolpce članov skupnosti
    - Skupna poraba skupnosti
    """
    errors, warnings = validate_consumption_excel_selection(
        uploaded_excel=uploaded_excel,
        sheet_name=sheet_name,
        timestamp_column=timestamp_column,
        member_columns=member_columns,
        renamed_members=renamed_members,
    )

    if errors:
        raise ValueError(" | ".join(errors))

    try:
        raw_df = pd.read_excel(uploaded_excel, sheet_name=sheet_name)
    except Exception as e:
        raise ValueError(f"Lista '{sheet_name}' ni bilo možno prebrati: {e}")

    selected_columns = [timestamp_column] + member_columns
    df = raw_df[selected_columns].copy()

    # Preimenuj člane
    rename_map = {}
    for col in member_columns:
        if renamed_members and col in renamed_members:
            new_name = _safe_string(renamed_members[col])
            rename_map[col] = new_name if new_name else col
        else:
            rename_map[col] = col

    df = df.rename(columns={timestamp_column: "timestamp", **rename_map})

    # Pretvori časovni stolpec
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")

    invalid_timestamps = int(df["timestamp"].isna().sum())
    if invalid_timestamps > 0:
        raise ValueError(
            f"V časovnem stolpcu je {invalid_timestamps} neveljavnih časovnih vrednosti."
        )

    # Pretvori porabo v številke
    member_names = list(rename_map.values())
    for col in member_names:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    non_numeric_counts = {col: int(df[col].isna().sum()) for col in member_names}
    problematic_cols = {col: cnt for col, cnt in non_numeric_counts.items() if cnt > 0}

    # Tukaj ne vržemo takoj napake, ampak manjkajoče zapolnimo z 0 in damo opozorilo v meta
    df[member_names] = df[member_names].fillna(0.0)

    # Uredi vrstice po času
    df = df.sort_values("timestamp").reset_index(drop=True)

    # Dodaj skupno porabo
    df["Skupna poraba skupnosti"] = df[member_names].sum(axis=1)

    # Osnovna časovna diagnostika
    duplicate_timestamps = int(df["timestamp"].duplicated().sum())

    time_diff_series = df["timestamp"].diff().dropna()
    detected_step = None
    if not time_diff_series.empty:
        most_common_step = time_diff_series.mode()
        if not most_common_step.empty:
            detected_step = str(most_common_step.iloc[0])

    metadata = {
        "sheet_name": sheet_name,
        "timestamp_column_original": timestamp_column,
        "member_columns_original": member_columns,
        "member_columns_final": member_names,
        "row_count": len(df),
        "duplicate_timestamps": duplicate_timestamps,
        "detected_time_step": detected_step,
        "warnings": warnings.copy(),
        "non_numeric_values_replaced_with_zero": problematic_cols,
    }

    if duplicate_timestamps > 0:
        metadata["warnings"].append(
            f"Zaznanih je {duplicate_timestamps} podvojenih časovnih značk."
        )

    if problematic_cols:
        metadata["warnings"].append(
            f"Nekatere neštevilske ali prazne vrednosti porabe so bile zamenjane z 0: {problematic_cols}"
        )

    return df, metadata