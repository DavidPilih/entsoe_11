from __future__ import annotations

import pandas as pd


TIMESTAMP_COLUMN = "Časovna značka"
IMPORT_COLUMN = "Energija A+"
EXPORT_COLUMN = "Energija A-"

_TIMESTAMP_CANDIDATES = (
    "Časovna značka", "Casovna znacka", "timestamp", "Timestamp",
    "datetime", "DateTime",
)
_IMPORT_CANDIDATES = ("Energija A+", "A+", "Prevzeta energija", "Prevzem")
_EXPORT_CANDIDATES = ("Energija A-", "A-", "Oddana energija", "Oddaja")


def _find_column(dataframe: pd.DataFrame, candidates: tuple[str, ...]) -> str | None:
    normalized = {str(column).strip().lower(): str(column) for column in dataframe.columns}
    for candidate in candidates:
        match = normalized.get(candidate.strip().lower())
        if match is not None:
            return match
    return None


def _read_csv(source) -> pd.DataFrame:
    last_error = None
    for encoding in ("utf-8-sig", "utf-8", "cp1250", "windows-1250", "iso-8859-2"):
        if hasattr(source, "seek"):
            source.seek(0)
        try:
            return pd.read_csv(source, sep=None, engine="python", encoding=encoding)
        except (UnicodeDecodeError, pd.errors.ParserError, ValueError) as error:
            last_error = error
    raise ValueError(f"Pogodbenega profila ni mogoče prebrati: {last_error}")


def load_contract_profile(source) -> pd.DataFrame:
    if source is None:
        raise ValueError("Pogodbeni profil ni naložen.")

    dataframe = _read_csv(source)
    if dataframe.empty:
        raise ValueError("Pogodbeni profil je prazen.")
    dataframe.columns = [str(column).strip() for column in dataframe.columns]

    timestamp_source = _find_column(dataframe, _TIMESTAMP_CANDIDATES)
    import_source = _find_column(dataframe, _IMPORT_CANDIDATES)
    export_source = _find_column(dataframe, _EXPORT_CANDIDATES)
    if timestamp_source is None:
        raise ValueError("V pogodbenem profilu manjka stolpec s časovno značko.")
    if import_source is None:
        raise ValueError("V pogodbenem profilu manjka stolpec 'Energija A+'.")

    result = pd.DataFrame({
        TIMESTAMP_COLUMN: pd.to_datetime(
            dataframe[timestamp_source], errors="coerce", dayfirst=True
        ),
        IMPORT_COLUMN: pd.to_numeric(
            dataframe[import_source].astype(str).str.strip().str.replace(",", ".", regex=False),
            errors="coerce",
        ),
    })
    if export_source is None:
        result[EXPORT_COLUMN] = 0.0
    else:
        result[EXPORT_COLUMN] = pd.to_numeric(
            dataframe[export_source].astype(str).str.strip().str.replace(",", ".", regex=False),
            errors="coerce",
        )

    if result.isna().any().any():
        raise ValueError("Pogodbeni profil vsebuje neveljavne vrednosti.")
    if (result[[IMPORT_COLUMN, EXPORT_COLUMN]] < 0.0).any().any():
        raise ValueError("Pogodbeni profil vsebuje negativne količine.")
    if len(result) < 2:
        raise ValueError("Pogodbeni profil mora vsebovati najmanj dva intervala.")

    differences = result[TIMESTAMP_COLUMN].diff().dropna().dt.total_seconds().div(60.0)
    allowed = differences.eq(15.0) | differences.eq(-45.0) | differences.eq(75.0)
    invalid = differences[~allowed]
    if not invalid.empty:
        raise ValueError(
            "Pogodbeni profil nima pričakovane 15-minutne časovne ločljivosti. "
            f"Prvi nedovoljeni korak: {invalid.iloc[0]} minut."
        )

    duplicated = result[TIMESTAMP_COLUMN].duplicated(keep=False)
    if duplicated.any() and not differences.eq(-45.0).any():
        raise ValueError("Pogodbeni profil vsebuje podvojene intervale.")
    return result.reset_index(drop=True)
