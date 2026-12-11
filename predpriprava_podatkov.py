import pandas as pd
import numpy as np
import tempfile
import os
import streamlit as st


def robust_datetime_parser(series):
    if pd.api.types.is_datetime64_any_dtype(series):
        return series

    if pd.api.types.is_numeric_dtype(series):
        return pd.to_datetime(series, unit='d', origin='1899-12-30', errors='coerce')

    series_str = series.astype(str)

    parsed = pd.to_datetime(series_str, format="%d.%m.%Y %H:%M:%S", errors='coerce')

    if parsed.isnull().any():
        parsed_iso = pd.to_datetime(series_str, format="%Y-%m-%dT%H:%M", errors='coerce')
        parsed = parsed.fillna(parsed_iso)

    if parsed.isnull().any():
        parsed_auto = pd.to_datetime(series_str, dayfirst=True, errors='coerce')
        parsed = parsed.fillna(parsed_auto)

    if parsed.isnull().any():
        serial_numeric = pd.to_numeric(series_str, errors='coerce')
        parsed_serial = pd.to_datetime(serial_numeric, unit='d', origin='1899-12-30', errors='coerce')
        parsed = parsed.fillna(parsed_serial)

    return parsed


def priprava_podatkov(uploaded_excel, excel_col_indexes, time_col_index, output_filename,
                      vhodne_vrstice, deli_s_4, interval_min, prestopno, razbij_na_15min):

    excel_data = pd.read_excel(uploaded_excel)

    if prestopno:
        template_path = os.path.join("Predpriprava_data", "template_prestopno.csv")
    else:
        template_path = os.path.join("Predpriprava_data", "template.csv")

    csv_data = pd.read_csv(template_path, sep=",")
    csv_col_indexes = [5, 6]

    if len(excel_col_indexes) != 2:
        raise ValueError("Podajte natanko 2 indeksa za Excel stolpce.")
    if max(excel_col_indexes + [time_col_index]) >= excel_data.shape[1]:
        raise IndexError("Indeks presega število stolpcev v Excel datoteki.")

    timestamps = robust_datetime_parser(excel_data.iloc[:, time_col_index])

    if ((timestamps.dt.month == 2) & (timestamps.dt.day == 29)).any():
        st.warning("Opozorilo: V podatkih je prisoten 29. februar - podatki so verjetno iz prestopnega leta!")

    if timestamps.isna().any():
        raise ValueError("V datoteki so še vedno neveljavne časovne oznake. Preverite format časa v Excelu.")


    excel_data['__timestamp__'] = timestamps
    excel_data = excel_data.drop_duplicates(subset='__timestamp__', keep='first')

    start_time = excel_data['__timestamp__'].min()
    end_time = excel_data['__timestamp__'].max()
    full_range = pd.date_range(start=start_time, end=end_time, freq=f'{interval_min}min')

    df = excel_data.set_index('__timestamp__').reindex(full_range).reset_index().rename(columns={'index':'Čas'})

    for idx in excel_col_indexes:
        original_colname = excel_data.columns[idx]
        if original_colname not in df.columns:
            df[original_colname] = 0
        df[original_colname] = df[original_colname].fillna(0)

    df = df.iloc[:vhodne_vrstice]

    modified_columns = {}
    for ex_idx, csv_idx in zip(excel_col_indexes, csv_col_indexes):
        original_colname = excel_data.columns[ex_idx]
        csv_column_name = csv_data.columns[csv_idx]

        excel_column = df[original_colname].values

        if deli_s_4:
            excel_column = excel_column / 4

        if razbij_na_15min:
            expanded_values = np.repeat(excel_column, 4)
        else:
            expanded_values = excel_column

        modified_columns[csv_column_name] = expanded_values


    for col in modified_columns:
        csv_data[col] = modified_columns[col]

    temp_dir = tempfile.mkdtemp()
    output_path = os.path.join(temp_dir, output_filename)
    csv_data.to_csv(output_path, sep=",", index=False)
    return output_path
