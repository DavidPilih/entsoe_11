# excel_exporter.py

import os
from copy import copy
from io import BytesIO
import pandas as pd
import logging
from openpyxl.styles import numbers, Alignment, Font, PatternFill, Border, Side
from openpyxl import Workbook, load_workbook
from constants import Constants
from datetime import datetime, date, time
from openpyxl.utils import get_column_letter

GENERAL_EXPORT_FORMAT_2_DECIMALS = '#,##0.00'
GENERAL_EXPORT_FORMAT_0_DECIMALS = '#,##0'


GENERAL_EXPORT_HEADER_RENAMES = {
    "časovna značka": "Časovna značka [datum/čas]",
    "casovna znacka": "Časovna značka [datum/čas]",
    "datetime": "Časovna značka [datum/čas]",
    "timestamp": "Časovna značka [datum/čas]",

    "blok": "Časovni blok [-]",
    "časovni blok": "Časovni blok [-]",
    "casovni blok": "Časovni blok [-]",
    "število mesecev": "Število mesecev [-]",
    "stevilo mesecev": "Število mesecev [-]",

    "energija a+": "Energija A+ [kWh]",
    "energija a-": "Energija A- [kWh]",
    "simulacija energija a+": "Simulacija Energija A+ [kWh]",
    "simulacija energija a-": "Simulacija Energija A- [kWh]",
    "total energija a+": "Total Energija A+ [kWh]",
    "total energija a-": "Total Energija A- [kWh]",
    "se proizvodnja": "SE proizvodnja [kWh]",

    "from grid": "Prevzem iz omrežja [kWh]",
    "to grid": "Oddaja v omrežje [kWh]",
    "from battery": "Energija iz baterije [kWh]",
    "to battery": "Energija v baterijo [kWh]",
    "to battery from grid": "Polnjenje baterije iz omrežja [kWh]",
    "battery to consumption": "Baterija v porabo [kWh]",
    "battery level": "Stanje baterije [kWh]",
    "covered by battery": "Pokrito z baterijo [kWh]",
    "solar used for battery": "SE za baterijo [kWh]",
    "grid used for battery": "Omrežje za baterijo [kWh]",
    "charged from grid": "Polnjenje iz omrežja [kWh]",
    "discharged to grid": "Praznjenje v omrežje [kWh]",

    "dogovorjena moč": "Dogovorjena moč [kW]",
    "dogovorjena moc": "Dogovorjena moč [kW]",
    "največja dosežena moč": "Največja dosežena moč [kW]",
    "najvecja dosezena moc": "Največja dosežena moč [kW]",
    "presežena moč": "Presežena moč [kW]",
    "presezena moc": "Presežena moč [kW]",

    "tarifna postavka za moč": "Tarifna postavka za moč [€/kW/mesec]",
    "tarifna postavka za moc": "Tarifna postavka za moč [€/kW/mesec]",

    "strošek za dogovorjeno moč": "Strošek za dogovorjeno moč [€]",
    "strosek za dogovorjeno moc": "Strošek za dogovorjeno moč [€]",
    "strošek za preseženo moč": "Strošek za preseženo moč [€]",
    "strosek za presezeno moc": "Strošek za preseženo moč [€]",
    "strošek za prevzeto energijo": "Strošek za prevzeto energijo [€]",
    "strosek za prevzeto energijo": "Strošek za prevzeto energijo [€]",
    "strošek za ove+spte": "Strošek za OVE+SPTE [€]",
    "strosek za ove+spte": "Strošek za OVE+SPTE [€]",
    "skupni stroški": "Skupni stroški [€]",
    "skupni stroski": "Skupni stroški [€]",

    "battery cycles": "Št. ciklov baterije [-]",
}


def _normalize_excel_header_text(value):
    return str(value).strip().lower()


def _header_with_unit(value):
    if value is None:
        return value

    if not isinstance(value, str):
        return value

    text = value.strip()

    if text == "":
        return value

    # Če enota že obstaja, ne dodajaj ničesar.
    if "[" in text and "]" in text:
        return value

    key = _normalize_excel_header_text(text)

    if key in GENERAL_EXPORT_HEADER_RENAMES:
        return GENERAL_EXPORT_HEADER_RENAMES[key]

    # Dodatna generična pravila za stolpce, ki mogoče niso v slovarju.
    key_plain = key.replace("č", "c").replace("š", "s").replace("ž", "z")

    if "energija" in key_plain or "energy" in key_plain:
        return f"{text} [kWh]"

    if "bater" in key_plain or "battery" in key_plain:
        if "cycle" in key_plain or "cikl" in key_plain:
            return f"{text} [-]"
        return f"{text} [kWh]"

    if "moc" in key_plain or "power" in key_plain:
        if "tarif" in key_plain:
            return f"{text} [€/kW/mesec]"
        if "stros" in key_plain or "cost" in key_plain:
            return f"{text} [€]"
        return f"{text} [kW]"

    if "stros" in key_plain or "cost" in key_plain or "prihodek" in key_plain or "revenue" in key_plain:
        return f"{text} [€]"

    if "cena" in key_plain or "price" in key_plain:
        return f"{text} [€/kWh]"

    return value

def _apply_uvozna_column_header_style(cell):
    cell.alignment = Alignment(
        horizontal="center",
        vertical="center",
        wrap_text=True
    )

def _format_general_excel_cell(cell):
    # Najprej vse poravnaj levo.
    cell.alignment = Alignment(
        horizontal="left",
        vertical="center",
        wrap_text=isinstance(cell.value, str)
    )

    # Enote v tekstovnih naslovih/stolpcih.
    if isinstance(cell.value, str):
        cell.value = _header_with_unit(cell.value)

    # Datumov ne formatiraj kot številke.
    if cell.is_date or isinstance(cell.value, (datetime, date, time)):
        cell.alignment = Alignment(horizontal="left", vertical="center")
        return

    # Številke: >=1000 brez decimal, ostalo dve decimalki.
    if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
        if abs(float(cell.value)) >= 1000:
            cell.number_format = GENERAL_EXPORT_FORMAT_0_DECIMALS
        else:
            cell.number_format = GENERAL_EXPORT_FORMAT_2_DECIMALS


def _adjust_general_excel_widths(ws):
    for col_idx in range(1, ws.max_column + 1):
        col_letter = get_column_letter(col_idx)

        max_len = 0
        max_rows_to_check = min(ws.max_row, 200)

        for row_idx in range(1, max_rows_to_check + 1):
            value = ws.cell(row=row_idx, column=col_idx).value
            if value is None:
                continue
            max_len = max(max_len, len(str(value)))

        target_width = min(max(max_len + 2, 12), 35)
        current_width = ws.column_dimensions[col_letter].width or 0

        ws.column_dimensions[col_letter].width = max(current_width, target_width)


def format_excel_download_bytes(excel_data):
    """
    Splošni formatter za izvozne Excel datoteke:
    - Celoten pregled
    - Samooskrba z netiranjem - 15-min
    - ZSROVE 15-min
    - Dynamic 15-min

    Ne uporabljaj za Uvozno tabelo, ker ima svoj poseben format.
    """
    if excel_data is None:
        return excel_data

    if hasattr(excel_data, "getvalue"):
        payload = excel_data.getvalue()
    elif isinstance(excel_data, (bytes, bytearray)):
        payload = bytes(excel_data)
    else:
        return excel_data

    input_stream = BytesIO(payload)
    wb = load_workbook(input_stream)

    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                _format_general_excel_cell(cell)

        _adjust_general_excel_widths(ws)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output

def export_to_excel_with_formatting(
    tables,
    soncna,
    baterija,
    letni_ekvivalent,
    se_production_sum,
    output_path=None,
    moc_baterije=None,
    contract_interval_costs=None,
    contract_summary_data=None,
):
    """
    Exports multiple DataFrames to an Excel file with two-decimal formatting.
    
    Args:
        tables (list of dict): List of tables with DataFrames and positions.
        output_path (str or None): File path for Excel output. If None, returns in-memory BytesIO.
    """
    try:
        output = BytesIO() if output_path is None else output_path

        with pd.ExcelWriter(output, engine='openpyxl') as writer:

            for table in tables:
                dataframe = table['dataframe']
                start_row = table['start_row']
                start_col = table['start_col']
                export_index = table.get('export_index', True)


                dataframe.to_excel(writer, sheet_name='Sheet1', startrow=start_row, startcol=start_col, index=export_index)

            if "Sheet1" not in writer.sheets:
                pd.DataFrame().to_excel(writer, sheet_name="Sheet1", index=False)

            if contract_interval_costs is not None:
                contract_interval_costs.to_excel(
                    writer,
                    sheet_name="Pogodbeni_obracun_15min",
                    index=False,
                )
            if contract_summary_data:
                pd.DataFrame(
                    list(contract_summary_data.items()),
                    columns=["Parameter pogodbe", "Vrednost"],
                ).to_excel(
                    writer,
                    sheet_name="Povzetek_pogodbe",
                    index=False,
                )
                

            worksheet = writer.sheets['Sheet1']
            

            row_heights = [3, 19, 35, 45, 60, 75, 85, 100, 115, 125, 140, 155]
            for row in row_heights:
                worksheet.row_dimensions[row].height = 40


            for col in range(2, 32):
                col_letter = get_column_letter(col)
                worksheet.column_dimensions[col_letter].width = 15


            for row in worksheet.iter_rows(min_row=1, min_col=1, max_row=worksheet.max_row, max_col=worksheet.max_column):
                for cell in row:
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                    if isinstance(cell.value, (int, float)):
                        cell.number_format = numbers.FORMAT_NUMBER_00

            for row in row_heights:
                for cell in worksheet[row]:
                    cell.alignment = Alignment(wrap_text=True, horizontal='center', vertical='center')


            header_cells = {
                "A1": "Profil porabe pred investicijo",
                "B2": "Energija pred investicijo po SPOT pogodbi",
                "B18": "Ta tabela prikazuje omrežnino po mesecih. Podatki v teh tabelah so v €. Upoštevan je tudi davek.",
                "B34": "Ta tabela prikazuje omrežnino za celotno leto. V skupnem znesku ni upoštevan davek.",
                "Z34": "Omrežninski parametri",
                "O2": "Obstoječe stanje stroškov po pogodbi 100 % SPOT + pribitek",
                "A43": "ECE Net metering",
                "B44": "Nova investicija - letni net metering ECE",
                "A83": "Cenovna optimizacija baterije - cenik",
                "B84": "Nova investicija - Cenovna optimizacija baterije - cenik ECE FLEKS - dinamično polnjenje/praznjenje",
                "A123": "ZSROVE",
                "B124": "Nova investicija - ZSROVE (samooskrbno upravljanje)",
                "C173": "Pogodba 100 % SPOT",
                "D173": "Prevzeta EE",
                "E173": "Predana EE",
                "C174": "Formula",
                "D174": "SPOT + pribitek",
                "E174": "SPOT - pribitek",
                "C175": "Pribitek [€/MWh]",
                "D175": Constants.spot_surcharge_eur_mwh,
                "E175": "/",
                "C176": "",
                "D176": "",
                "E176": "",
                "C177": "",
                "D177": "",
                "E177": "",
                "C178": "",
                "D178": "",
                "E178": "",
                "C168": "Velikost sončne elektrarne [kWp]:",
                "F168": soncna,
                "C169": "Letna proizvodnja simulirane SE [kWh]",
                "F169": round(se_production_sum, 2),
                "C170": "Velikost baterijskega hranilnika (kWh):",
                "F170": baterija,
                "C171": "Nazivna toplotna moč TČ [kWth]:",
                "F171": letni_ekvivalent,
                "C172": "Moč baterijskega hranilnika [kW]:",
                "F172": moc_baterije if moc_baterije is not None else "",
                "V211": "?? Kopiraj obrobljene celice ??"
            }

            for cell, value in header_cells.items():
                worksheet[cell].value = value
                worksheet[cell].font = Font(bold=True)
                worksheet[cell].alignment = Alignment(horizontal='left')

            # Svetlo oranžna barva (hex color: "FFD966")
            light_orange_fill = PatternFill(start_color="FFD966", end_color="FFD966", fill_type="solid")
            for row in worksheet.iter_rows(min_row=1, max_row=2, max_col=worksheet.max_column):
                for cell in row:
                    cell.fill = light_orange_fill

            # Zelena barva (hex color: #90e055)
            green_fill = PatternFill(start_color="90e055", end_color="90e055", fill_type="solid")
            for row in worksheet.iter_rows(min_row=43, max_row=44, max_col=worksheet.max_column):
                for cell in row:
                    cell.fill = green_fill

            # Modra barva (hex color: #ADD8E6)
            blue_fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            for row in worksheet.iter_rows(min_row=83, max_row=84, max_col=worksheet.max_column):
                for cell in row:
                    cell.fill = blue_fill

            # Rumena barva (hex color: #ffe633)
            yellow_fill = PatternFill(start_color="ffe633", end_color="ffe633", fill_type="solid")
            for row in worksheet.iter_rows(min_row=123, max_row=124, max_col=worksheet.max_column):
                for cell in row:
                    cell.fill = yellow_fill

            for row in range(1, 211):
                worksheet.cell(row=row, column=31).border = Border(left=Side(style='thin'))

            for col in range(1, 31):
                worksheet.cell(row=211, column=col).border = Border(top=Side(style='thin'))

                    
            if output_path is None:
                output.seek(0) 
                return output 
            else:
                logging.info(f"Data exported to {output_path}")

        logging.info(f"Data exported to {output_path} with two-decimal formatting for all numeric cells.")
        
    except Exception as e:
        logging.error(f"Failed to export data to Excel: {e}")
        raise


UVOZNA_TABELA_LABELS = {
    2: "Skup. prevzem EE pred investicijo [kWh]",
    3: "Skup. oddaja EE pred investicijo [kWh]",
    4: "Strošek prevzema EE pred investicijo [€]",
    5: "Ocena omrežnine pred investicijo [€]",
    6: "Prihodek oddaje EE pred investicijo [€]",

    8: "Cenovna optimizacija baterije - Proizvedena EE v SE po investiciji [kWh]",
    9: "Cenovna optimizacija baterije - Prevzem EE iz omrežja po investiciji [kWh]",
    10: "Cenovna optimizacija baterije - Oddana EE v omrežje po investiciji [kWh]",
    11: "Cenovna optimizacija baterije - Količina EE preko BHEE [kWh]",
    12: "Cenovna optimizacija baterije - št. ciklov BHEE [-]",
    13: "Cenovna optimizacija baterije - Izgube BHEE [kWh]",
    14: "Cenovna optimizacija baterije - Strošek prevzema EE po investiciji [€]",
    15: "Cenovna optimizacija baterije - Ocena omrežnine po investiciji [€]",
    16: "Cenovna optimizacija baterije - Prihodek oddaje EE po investiciji [€]",

    18: "Samooskrba z zmanjšanjem prevzema iz omrežja - Proizvedena EE v SE po investiciji [kWh]",
    19: "Samooskrba z zmanjšanjem prevzema iz omrežja - Prevzem EE iz omrežja po investiciji [kWh]",
    20: "Samooskrba z zmanjšanjem prevzema iz omrežja - Oddana EE v omrežje po investiciji [kWh]",
    21: "Samooskrba z zmanjšanjem prevzema iz omrežja - Količina EE preko BHEE [kWh]",
    22: "Samooskrba z zmanjšanjem prevzema iz omrežja - št. ciklov BHEE [-]",
    23: "Samooskrba z zmanjšanjem prevzema iz omrežja - Izgube BHEE [kWh]",
    24: "Samooskrba z zmanjšanjem prevzema iz omrežja - Strošek prevzema EE po investiciji [€]",
    25: "Samooskrba z zmanjšanjem prevzema iz omrežja - Ocena omrežnine po investiciji [€]",
    26: "Samooskrba z zmanjšanjem prevzema iz omrežja - Prihodek oddaje EE po investiciji [€]",

    28: "Samooskrba z netiranjem - Proizvedena EE v SE po investiciji [kWh]",
    29: "Samooskrba z netiranjem - Prevzem EE iz omrežja po investiciji [kWh]",
    30: "Samooskrba z netiranjem - Oddana EE v omrežje po investiciji [kWh]",
    31: "Samooskrba z netiranjem - Količina EE preko BHEE [kWh]",
    32: "Samooskrba z netiranjem - št. ciklov BHEE [-]",
    33: "Samooskrba z netiranjem - Izgube BHEE [kWh]",
    34: "Samooskrba z netiranjem - Strošek prevzema EE po investiciji [€]",
    35: "Samooskrba z netiranjem - Ocena omrežnine po investiciji [€]",
    36: "Samooskrba z netiranjem - Prihodek oddaje EE po investiciji [€]",

    38: "Dogovorjena moč - ČB1 (obstoječe stanje) [kW]",
    39: "Dogovorjena moč - ČB2 (obstoječe stanje) [kW]",
    40: "Dogovorjena moč - ČB3 (obstoječe stanje) [kW]",
    41: "Dogovorjena moč - ČB4 (obstoječe stanje) [kW]",
    42: "Dogovorjena moč - ČB5 (obstoječe stanje) [kW]",

    44: "Poraba - ČB1 (obstoječe stanje) [kWh]",
    45: "Poraba - ČB2 (obstoječe stanje) [kWh]",
    46: "Poraba - ČB3 (obstoječe stanje) [kWh]",
    47: "Poraba - ČB4 (obstoječe stanje) [kWh]",
    48: "Poraba - ČB5 (obstoječe stanje) [kWh]",

    50: "Strošek dogovorjene moči - ČB1 (obstoječe stanje) [€]",
    51: "Strošek dogovorjene moči - ČB2 (obstoječe stanje) [€]",
    52: "Strošek dogovorjene moči - ČB3 (obstoječe stanje) [€]",
    53: "Strošek dogovorjene moči - ČB4 (obstoječe stanje) [€]",
    54: "Strošek dogovorjene moči - ČB5 (obstoječe stanje) [€]",

    56: "Omrežnina za prevzeto energijo - ČB1 (obstoječe stanje) [€]",
    57: "Omrežnina za prevzeto energijo - ČB2 (obstoječe stanje) [€]",
    58: "Omrežnina za prevzeto energijo - ČB3 (obstoječe stanje) [€]",
    59: "Omrežnina za prevzeto energijo - ČB4 (obstoječe stanje) [€]",
    60: "Omrežnina za prevzeto energijo - ČB5 (obstoječe stanje) [€]",

    62: "OVE+SPTE strošek skupaj (obstoječe stanje) [€]",
    63: "Trošarina skupaj (obstoječe stanje) [€]",
    64: "Prispevek ENU skupaj (obstoječe stanje) [€]",
}

UVOZNA_HISTORY_BLOCK_WIDTH = 5
UVOZNA_HISTORY_MAX_BLOCKS = 30

UVOZNA_FORMAT_2_DECIMALS = '#,##0.00'
UVOZNA_FORMAT_0_DECIMALS = '#,##0'

UVOZNA_SHARED_SENSITIVITY_ROWS = set(range(2, 7)) | set(range(38, 65))

UVOZNA_SHARED_PATTERN_FILL = PatternFill(
    fill_type="darkTrellis",
    fgColor="000000",
    bgColor="FFFFFF"
)


def _merge_key_for_uvozna_value(value):
    if value is None:
        return ""

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(float(value), 6)

    return str(value).strip()


def _hide_duplicate_values_in_sensitivity_columns(ws):
    """
    Pri občutljivostni analizi za vrstice, kjer so vrednosti enake v vseh treh
    stolpcih (-%, Osnovno, +%), prikaže vrednost samo v srednjem stolpcu.

    Levi in desni stolpec ostaneta prazna in dobita pattern fill.
    """
    for block_start_col in range(1, ws.max_column + 1, UVOZNA_HISTORY_BLOCK_WIDTH):
        if ws.cell(row=1, column=block_start_col).value is None:
            continue

        minus_col = block_start_col + 1
        base_col = block_start_col + 2
        plus_col = block_start_col + 3

        if plus_col > ws.max_column:
            continue

        for row in UVOZNA_SHARED_SENSITIVITY_ROWS:
            minus_cell = ws.cell(row=row, column=minus_col)
            base_cell = ws.cell(row=row, column=base_col)
            plus_cell = ws.cell(row=row, column=plus_col)

            values = [
                minus_cell.value,
                base_cell.value,
                plus_cell.value,
            ]

            normalized_values = [
                _merge_key_for_uvozna_value(value)
                for value in values
            ]

            if normalized_values[0] == "":
                continue

            if len(set(normalized_values)) != 1:
                continue

            # Vrednost obdrži samo sredinski stolpec Osnovno
            base_cell.value = values[1]

            minus_cell.value = ""
            plus_cell.value = ""

            minus_cell.fill = UVOZNA_SHARED_PATTERN_FILL
            plus_cell.fill = UVOZNA_SHARED_PATTERN_FILL

            minus_cell.alignment = Alignment(horizontal="center", vertical="center")
            base_cell.alignment = Alignment(horizontal="center", vertical="center")
            plus_cell.alignment = Alignment(horizontal="center", vertical="center")

            _apply_uvozna_value_style(base_cell)

def _apply_uvozna_label_style(cell):
    cell.alignment = Alignment(
        horizontal="left",
        vertical="center",
        wrap_text=True
    )


def _apply_uvozna_value_style(cell):
    cell.alignment = Alignment(
        horizontal="right",
        vertical="center"
    )

    if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
        if abs(float(cell.value)) >= 1000:
            cell.number_format = UVOZNA_FORMAT_0_DECIMALS
        else:
            cell.number_format = UVOZNA_FORMAT_2_DECIMALS


def _format_all_uvozna_blocks(ws):
    """
    Formatira vse bloke v Uvozni tabeli:
    - label stolpec: levo, wrap text
    - vrednosti: levo
    - >1000 brez decimal
    - <=1000 dve decimalki
    - osveži oznake vrstic z enotami tudi pri zgodovini
    """
    for start_col in range(1, ws.max_column + 1, UVOZNA_HISTORY_BLOCK_WIDTH):
        if ws.cell(row=1, column=start_col).value is None:
            continue

        ws.column_dimensions[get_column_letter(start_col)].width = 75

        title_cell = ws.cell(row=1, column=start_col)
        title_cell.alignment = Alignment(
            horizontal="left",
            vertical="center",
            wrap_text=True
        )

        for row, label in UVOZNA_TABELA_LABELS.items():
            label_cell = ws.cell(row=row, column=start_col)
            label_cell.value = label
            _apply_uvozna_label_style(label_cell)

        content_end_col = min(
            start_col + UVOZNA_HISTORY_BLOCK_WIDTH - 2,
            ws.max_column
        )

        for col in range(start_col + 1, content_end_col + 1):
            ws.column_dimensions[get_column_letter(col)].width = 18

            header_cell = ws.cell(row=1, column=col)
            _apply_uvozna_column_header_style(header_cell)

            for row in UVOZNA_TABELA_LABELS:
                value_cell = ws.cell(row=row, column=col)
                _apply_uvozna_value_style(value_cell)

        for row in range(1, 65):
            ws.row_dimensions[row].height = 18

def export_uvozna_tabela(values):

    labels = {
        2: "Skup. prevzem EE pred investicijo",
        3: "Skup. oddaja EE pred investicijo",
        4: "Strošek prevzema EE pred investicijo",
        5: "Ocena omrežnine pred investicijo",
        6: "Prihodek oddaje EE pred investicijo",

        8: "Cenovna optimizacija baterije -  Proizvedena EE v SE po investiciji",
        9: "Cenovna optimizacija baterije -  Prevzem EE iz omrežja po investiciji",
        10: "Cenovna optimizacija baterije -  Oddana EE v omrežje po investiciji",
        11: "Cenovna optimizacija baterije -  Količina EE preko BHEE",
        12: "Cenovna optimizacija baterije -  št. Ciklov",
        13: "Cenovna optimizacija baterije -  Izgube BHEE",
        14: "Cenovna optimizacija baterije -  Strošek prevzema EE po investiciji",
        15: "Cenovna optimizacija baterije -  Ocena omrežnine po investiciji",
        16: "Cenovna optimizacija baterije -  Prihodek oddaje EE po investiciji",

        18: "Samooskrba z zmanjšanjem prevzema iz omrežja - Proizvedena EE v SE po investiciji",
        19: "Samooskrba z zmanjšanjem prevzema iz omrežja - Prevzem EE iz omrežja po investiciji",
        20: "Samooskrba z zmanjšanjem prevzema iz omrežja - Oddana EE v omrežje po investiciji",
        21: "Samooskrba z zmanjšanjem prevzema iz omrežja - Količina EE preko BHEE",
        22: "Samooskrba z zmanjšanjem prevzema iz omrežja - št. Ciklov",
        23: "Samooskrba z zmanjšanjem prevzema iz omrežja - Izgube BHEE",
        24: "Samooskrba z zmanjšanjem prevzema iz omrežja - Strošek prevzema EE po investiciji",
        25: "Samooskrba z zmanjšanjem prevzema iz omrežja - Ocena omrežnine po investiciji",
        26: "Samooskrba z zmanjšanjem prevzema iz omrežja - Prihodek oddaje EE po investiciji",

        28: "Samooskrba z netiranjem -  Proizvedena EE v SE po investiciji",
        29: "Samooskrba z netiranjem -  Prevzem EE iz omrežja po investiciji",
        30: "Samooskrba z netiranjem -  Oddana EE v omrežje po investiciji",
        31: "Samooskrba z netiranjem -  Količina EE preko BHEE",
        32: "Samooskrba z netiranjem -  št. Ciklov",
        33: "Samooskrba z netiranjem -  Izgube BHEE",
        34: "Samooskrba z netiranjem -  Strošek prevzema EE po investiciji",
        35: "Samooskrba z netiranjem -  Ocena omrežnine po investiciji",
        36: "Samooskrba z netiranjem -  Prihodek oddaje EE po investiciji",

        38: "dogovorjena moč kW - ČB1",
        39: "dogovorjena moč kW - ČB2",
        40: "dogovorjena moč kW - ČB3",
        41: "dogovorjena moč kW - ČB4",
        42: "dogovorjena moč kW - ČB5",

        44: "Poraba kWh - ČB1",
        45: "Poraba kWh - ČB2",
        46: "Poraba kWh - ČB3",
        47: "Poraba kWh - ČB4",
        48: "Poraba kWh - ČB5",

        50: "dogovorjena moč  € -ČB1",
        51: "dogovorjena moč € - ČB2",
        52: "dogovorjena moč € - ČB3",
        53: "dogovorjena moč € - ČB4",
        54: "dogovorjena moč € - ČB5",

        56: "Omrežnina poraba € - ČB1",
        57: "Omrežnina poraba € - ČB2",
        58: "Omrežnina poraba € - ČB3",
        59: "Omrežnina poraba € - ČB4",
        60: "Omrežnina poraba € - ČB5",

        62: "OVE SPTE strošek kW - € skupaj",
        63: "Trošarina € skupaj",
        64: "Prispevek ENU € skupaj",
    }

    wb = Workbook()
    ws = wb.active
    ws.title = "Uvozna tabela"

    ws["A1"] = "Št. Analize  - vnos iz Simulatorja"
    ws["B1"] = "Vrednost"

    ws["A1"].font = Font(bold=True)
    ws["B1"].font = Font(bold=True)

    for row, label in labels.items():
        ws.cell(row=row, column=1).value = label
        ws.cell(row=row, column=2).value = values.get(row, "")

    ws.column_dimensions["A"].width = 65
    ws.column_dimensions["B"].width = 18

    for row in range(1, 65):
        ws.cell(row=row, column=1).alignment = Alignment(vertical="center", wrap_text=True)
        ws.cell(row=row, column=2).alignment = Alignment(vertical="center")

    _format_all_uvozna_blocks(ws)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def export_uvozna_tabela_from_tables(tables, dynamic_extra_values=None):
    from constants import Constants

    if dynamic_extra_values is None:
        dynamic_extra_values = {}

    def df(i):
        return tables[i]["dataframe"]

    def num(x):
        try:
            if isinstance(x, str):
                x = x.replace(",", ".")
            return float(x)
        except Exception:
            return 0.0

    def get_total(dataframe, row_name, col_name):
        try:
            return num(dataframe.loc[row_name, col_name])
        except Exception:
            return 0.0

    def find_row_by_tokens(dataframe, tokens):
        normalized_tokens = [token.lower() for token in tokens]
        for row_name in dataframe.index:
            row_text = str(row_name).lower()
            if all(token in row_text for token in normalized_tokens):
                return row_name
        return None

    def get_total_by_tokens(dataframe, row_tokens, col_tokens):
        row_name = find_row_by_tokens(dataframe, row_tokens)
        col_name = find_column_by_tokens(dataframe, col_tokens)
        if row_name is None or col_name is None:
            return 0.0
        try:
            return num(dataframe.loc[row_name, col_name])
        except Exception:
            return 0.0

    def get_sum_row(dataframe, col_name):
        for row_name in ["Skupaj", "Total", "Skupno"]:
            try:
                return num(dataframe.loc[row_name, col_name])
            except Exception:
                pass
        return 0.0

    def find_column_by_tokens(dataframe, tokens):
        normalized_tokens = [token.lower() for token in tokens]
        for col in dataframe.columns:
            col_text = str(col).lower()
            if all(token in col_text for token in normalized_tokens):
                return col
        return None

    def get_sum_row_by_tokens(dataframe, tokens):
        col = find_column_by_tokens(dataframe, tokens)
        if col is None:
            return 0.0
        return get_sum_row(dataframe, col)

    def get_sum_row_by_col_index(dataframe, col_index):
        for row_name in ["Skupaj", "Total", "Skupno"]:
            try:
                return num(dataframe.loc[row_name].iloc[col_index])
            except Exception:
                pass
        return 0.0

    def get_power_total(dataframe, col_name):
        for first_col in ["?asovni blok", "??asovni blok", dataframe.columns[0]]:
            try:
                return num(dataframe.loc[dataframe[first_col].astype(str) == "Skupno", col_name].iloc[0])
            except Exception:
                pass
        return 0.0

    def get_power_total_by_tokens(dataframe, tokens):
        col = find_column_by_tokens(dataframe, tokens)
        if col is None:
            return 0.0
        return get_power_total(dataframe, col)

    def get_power_block_value(dataframe, block_label, col_index):
        try:
            first_col = dataframe.columns[0]
            match = dataframe.loc[dataframe[first_col].astype(str) == str(block_label)]
            if not match.empty:
                return num(match.iloc[0, col_index])
        except Exception:
            pass
        return 0.0

    # Trenutni vrstni red tabel iz main.py
    current_cost = df(0)
    current_a_plus = df(1)
    current_a_minus = df(2)
    current_power = df(3)

    hse_cost = df(5)
    hse_power = df(8)
    hse_cycles = df(19)
    hse_summary = df(24)

    dynamic_cost = df(16)
    dynamic_power = df(11)
    dynamic_cycles = df(17)
    dynamic_summary = df(25)

    fixed_cost = df(15)
    fixed_power = df(14)
    fixed_cycles = df(18)
    fixed_summary = df(26)

    dyn_cycle_value = num(dynamic_cycles.iloc[0, 0])
    fix_cycle_value = num(fixed_cycles.iloc[0, 0])
    hse_cycle_value = num(hse_cycles.iloc[0, 0])

    dyn_bhee = num(dynamic_extra_values.get("dynamic_bhee_energy", 0.0))
    fix_bhee = num(dynamic_extra_values.get("fixed_bhee_energy", 0.0))
    hse_bhee = num(dynamic_extra_values.get("hse_bhee_energy", 0.0))

    loss_factor = 1 - Constants.izgube
    dyn_losses = (dyn_bhee / loss_factor - dyn_bhee * loss_factor) if loss_factor > 0 else 0.0
    fix_losses = (fix_bhee / loss_factor - fix_bhee * loss_factor) if loss_factor > 0 else 0.0
    hse_losses = (hse_bhee / loss_factor - hse_bhee * loss_factor) if loss_factor > 0 else 0.0

    values = {
        # Pred investicijo
        2: get_total(current_a_plus, "Skupaj", "Skupaj"),
        3: get_total(current_a_minus, "Skupaj", "Skupaj"),
        4: get_sum_row_by_tokens(current_cost, ["vt", "energija"]) + get_sum_row_by_tokens(current_cost, ["mt", "energija"]),
        5: get_power_total_by_tokens(current_power, ["skupni", "stro"]),
        6: 0.0,

        # Dinami?ni
        8: get_total_by_tokens(dynamic_summary, ["proizvedena"], ["energija"]),
        9: get_total_by_tokens(dynamic_summary, ["prevzeta"], ["energija"]),
        10: get_total_by_tokens(dynamic_summary, ["predana"], ["energija"]),
        11: dyn_bhee,
        12: dyn_cycle_value,
        13: dyn_losses,
        14: dynamic_extra_values.get("dynamic_cost_a_plus", ""),
        15: get_power_total_by_tokens(dynamic_power, ["skupni", "stro"]),
        16: dynamic_extra_values.get("dynamic_revenue_a_minus", ""),

        # ZSROVE
        18: get_total_by_tokens(fixed_summary, ["proizvodnja"], ["energija"]),
        19: get_total_by_tokens(fixed_summary, ["prevzeta"], ["energija"]),
        20: get_total_by_tokens(fixed_summary, ["predana"], ["energija"]),
        21: fix_bhee,
        22: fix_cycle_value,
        23: fix_losses,
        24: get_sum_row_by_tokens(fixed_cost, ["et", "energija"]),
        25: get_power_total_by_tokens(fixed_power, ["skupni", "stro"]),
        26: abs(get_sum_row_by_tokens(fixed_cost, ["et", "odkup"])),

        # Samooskrba z netiranjem -
        28: get_total_by_tokens(hse_summary, ["proizvodnja"], ["energija"]),
        29: get_total_by_tokens(hse_summary, ["prevzeta"], ["energija"]),
        30: get_total_by_tokens(hse_summary, ["predana"], ["energija"]),
        31: hse_bhee,
        32: hse_cycle_value,
        33: hse_losses,
        34: get_sum_row_by_tokens(hse_cost, ["et", "energija"]),
        35: get_power_total_by_tokens(hse_power, ["skupni", "stro"]),
        36: abs(get_sum_row_by_tokens(hse_cost, ["et", "odkup"])),

        # Obstoje?e stanje - omre?ninske postavke po blokih
        38: get_power_block_value(current_power, "1", 3),
        39: get_power_block_value(current_power, "2", 3),
        40: get_power_block_value(current_power, "3", 3),
        41: get_power_block_value(current_power, "4", 3),
        42: get_power_block_value(current_power, "5", 3),

        44: get_sum_row_by_col_index(current_a_plus, 0),
        45: get_sum_row_by_col_index(current_a_plus, 1),
        46: get_sum_row_by_col_index(current_a_plus, 2),
        47: get_sum_row_by_col_index(current_a_plus, 3),
        48: get_sum_row_by_col_index(current_a_plus, 4),

        50: get_power_block_value(current_power, "1", 6),
        51: get_power_block_value(current_power, "2", 6),
        52: get_power_block_value(current_power, "3", 6),
        53: get_power_block_value(current_power, "4", 6),
        54: get_power_block_value(current_power, "5", 6),

        56: get_power_block_value(current_power, "1", 8),
        57: get_power_block_value(current_power, "2", 8),
        58: get_power_block_value(current_power, "3", 8),
        59: get_power_block_value(current_power, "4", 8),
        60: get_power_block_value(current_power, "5", 8),

        62: get_power_total_by_tokens(current_power, ["ove", "spte"]),
        63: get_sum_row_by_tokens(current_cost, ["trosarina"]),
        64: get_sum_row_by_tokens(current_cost, ["prispevek", "ener"]),
    }

    return export_uvozna_tabela(values)


def build_uvozna_tabela_values_from_tables(tables, dynamic_extra_values=None):
    from constants import Constants

    if dynamic_extra_values is None:
        dynamic_extra_values = {}

    def df(i):
        return tables[i]["dataframe"]

    def num(x):
        try:
            if isinstance(x, str):
                x = x.replace(",", ".")
            return float(x)
        except Exception:
            return 0.0

    def get_total(dataframe, row_name, col_name):
        try:
            return num(dataframe.loc[row_name, col_name])
        except Exception:
            return 0.0

    def find_row_by_tokens(dataframe, tokens):
        normalized_tokens = [token.lower() for token in tokens]
        for row_name in dataframe.index:
            row_text = str(row_name).lower()
            if all(token in row_text for token in normalized_tokens):
                return row_name
        return None

    def get_total_by_tokens(dataframe, row_tokens, col_tokens):
        row_name = find_row_by_tokens(dataframe, row_tokens)
        col_name = find_column_by_tokens(dataframe, col_tokens)
        if row_name is None or col_name is None:
            return 0.0
        try:
            return num(dataframe.loc[row_name, col_name])
        except Exception:
            return 0.0

    def get_sum_row(dataframe, col_name):
        for row_name in ["Skupaj", "Total", "Skupno"]:
            try:
                return num(dataframe.loc[row_name, col_name])
            except Exception:
                pass
        return 0.0

    def find_column_by_tokens(dataframe, tokens):
        normalized_tokens = [token.lower() for token in tokens]
        for col in dataframe.columns:
            col_text = str(col).lower()
            if all(token in col_text for token in normalized_tokens):
                return col
        return None

    def get_sum_row_by_tokens(dataframe, tokens):
        col = find_column_by_tokens(dataframe, tokens)
        if col is None:
            return 0.0
        return get_sum_row(dataframe, col)

    def get_sum_row_by_col_index(dataframe, col_index):
        for row_name in ["Skupaj", "Total", "Skupno"]:
            try:
                return num(dataframe.loc[row_name].iloc[col_index])
            except Exception:
                pass
        return 0.0

    def get_power_total(dataframe, col_name):
        for first_col in ["?asovni blok", "??asovni blok", dataframe.columns[0]]:
            try:
                return num(dataframe.loc[dataframe[first_col].astype(str) == "Skupno", col_name].iloc[0])
            except Exception:
                pass
        return 0.0

    def get_power_total_by_tokens(dataframe, tokens):
        col = find_column_by_tokens(dataframe, tokens)
        if col is None:
            return 0.0
        return get_power_total(dataframe, col)

    def get_power_block_value(dataframe, block_label, col_index):
        try:
            first_col = dataframe.columns[0]
            match = dataframe.loc[dataframe[first_col].astype(str) == str(block_label)]
            if not match.empty:
                return num(match.iloc[0, col_index])
        except Exception:
            pass
        return 0.0

    current_cost = df(0)
    current_a_plus = df(1)
    current_a_minus = df(2)
    current_power = df(3)

    hse_cost = df(5)
    hse_power = df(8)
    hse_cycles = df(19)
    hse_summary = df(24)

    dynamic_cost = df(16)
    dynamic_power = df(11)
    dynamic_cycles = df(17)
    dynamic_summary = df(25)

    fixed_cost = df(15)
    fixed_power = df(14)
    fixed_cycles = df(18)
    fixed_summary = df(26)

    dyn_cycle_value = num(dynamic_cycles.iloc[0, 0])
    fix_cycle_value = num(fixed_cycles.iloc[0, 0])
    hse_cycle_value = num(hse_cycles.iloc[0, 0])

    dyn_bhee = num(dynamic_extra_values.get("dynamic_bhee_energy", 0.0))
    fix_bhee = num(dynamic_extra_values.get("fixed_bhee_energy", 0.0))
    hse_bhee = num(dynamic_extra_values.get("hse_bhee_energy", 0.0))

    loss_factor = 1 - Constants.izgube
    dyn_losses = (dyn_bhee / loss_factor - dyn_bhee * loss_factor) if loss_factor > 0 else 0.0
    fix_losses = (fix_bhee / loss_factor - fix_bhee * loss_factor) if loss_factor > 0 else 0.0
    hse_losses = (hse_bhee / loss_factor - hse_bhee * loss_factor) if loss_factor > 0 else 0.0

    return {
        2: get_total(current_a_plus, "Skupaj", "Skupaj"),
        3: get_total(current_a_minus, "Skupaj", "Skupaj"),
        4: get_sum_row_by_tokens(current_cost, ["vt", "energija"]) + get_sum_row_by_tokens(current_cost, ["mt", "energija"]),
        5: get_power_total_by_tokens(current_power, ["skupni", "stro"]),
        6: 0.0,
        8: get_total_by_tokens(dynamic_summary, ["proizvedena"], ["energija"]),
        9: get_total_by_tokens(dynamic_summary, ["prevzeta"], ["energija"]),
        10: get_total_by_tokens(dynamic_summary, ["predana"], ["energija"]),
        11: dyn_bhee,
        12: dyn_cycle_value,
        13: dyn_losses,
        14: dynamic_extra_values.get("dynamic_cost_a_plus", ""),
        15: get_power_total_by_tokens(dynamic_power, ["skupni", "stro"]),
        16: dynamic_extra_values.get("dynamic_revenue_a_minus", ""),
        18: get_total_by_tokens(fixed_summary, ["proizvodnja"], ["energija"]),
        19: get_total_by_tokens(fixed_summary, ["prevzeta"], ["energija"]),
        20: get_total_by_tokens(fixed_summary, ["predana"], ["energija"]),
        21: fix_bhee,
        22: fix_cycle_value,
        23: fix_losses,
        24: get_sum_row_by_tokens(fixed_cost, ["et", "energija"]),
        25: get_power_total_by_tokens(fixed_power, ["skupni", "stro"]),
        26: abs(get_sum_row_by_tokens(fixed_cost, ["et", "odkup"])),
        28: get_total_by_tokens(hse_summary, ["proizvodnja"], ["energija"]),
        29: get_total_by_tokens(hse_summary, ["prevzeta"], ["energija"]),
        30: get_total_by_tokens(hse_summary, ["predana"], ["energija"]),
        31: hse_bhee,
        32: hse_cycle_value,
        33: hse_losses,
        34: get_sum_row_by_tokens(hse_cost, ["et", "energija"]),
        35: get_power_total_by_tokens(hse_power, ["skupni", "stro"]),
        36: abs(get_sum_row_by_tokens(hse_cost, ["et", "odkup"])),
        38: get_power_block_value(current_power, "1", 3),
        39: get_power_block_value(current_power, "2", 3),
        40: get_power_block_value(current_power, "3", 3),
        41: get_power_block_value(current_power, "4", 3),
        42: get_power_block_value(current_power, "5", 3),
        44: get_sum_row_by_col_index(current_a_plus, 0),
        45: get_sum_row_by_col_index(current_a_plus, 1),
        46: get_sum_row_by_col_index(current_a_plus, 2),
        47: get_sum_row_by_col_index(current_a_plus, 3),
        48: get_sum_row_by_col_index(current_a_plus, 4),
        50: get_power_block_value(current_power, "1", 6),
        51: get_power_block_value(current_power, "2", 6),
        52: get_power_block_value(current_power, "3", 6),
        53: get_power_block_value(current_power, "4", 6),
        54: get_power_block_value(current_power, "5", 6),
        56: get_power_block_value(current_power, "1", 8),
        57: get_power_block_value(current_power, "2", 8),
        58: get_power_block_value(current_power, "3", 8),
        59: get_power_block_value(current_power, "4", 8),
        60: get_power_block_value(current_power, "5", 8),
        62: get_power_total_by_tokens(current_power, ["ove", "spte"]),
        63: get_sum_row_by_tokens(current_cost, ["trosarina"]),
        64: get_sum_row_by_tokens(current_cost, ["prispevek", "ener"]),
    }

 
def _write_uvozna_analysis_block(ws, start_col, variant_groups, analysis_label):
    content_end_col = start_col + UVOZNA_HISTORY_BLOCK_WIDTH - 2
    header_fill = PatternFill(start_color="E7E7E7", end_color="E7E7E7", fill_type="solid")
    side_border = Side(style="medium", color="A6A6A6")

    ws.cell(row=1, column=start_col).value = analysis_label
    ws.cell(row=1, column=start_col).font = Font(bold=True)
    ws.cell(row=1, column=start_col).alignment = Alignment(vertical="center", wrap_text=True)

    current_col = start_col + 1
    for group in variant_groups:
        for column in group["columns"]:
            header_cell = ws.cell(row=1, column=current_col)
            header_cell.value = column["label"]
            header_cell.font = Font(bold=True)
            header_cell.alignment = Alignment(horizontal="center", vertical="center")
            current_col += 1
        current_col += 1

    for row, label in UVOZNA_TABELA_LABELS.items():
        ws.cell(row=row, column=start_col).value = label

    current_col = start_col + 1
    for group in variant_groups:
        for column in group["columns"]:
            values = column["values"]
            for row in UVOZNA_TABELA_LABELS:
                cell = ws.cell(row=row, column=current_col)
                cell.value = values.get(row, "")
                cell.alignment = Alignment(vertical="center")
                if isinstance(cell.value, (int, float)):
                    cell.number_format = numbers.FORMAT_NUMBER_00
            current_col += 1
        current_col += 1

    ws.column_dimensions[get_column_letter(start_col)].width = 65
    for col in range(start_col + 1, current_col):
        ws.column_dimensions[get_column_letter(col)].width = 18

    for row in range(1, 65):
        ws.cell(row=row, column=start_col).alignment = Alignment(vertical="center", wrap_text=True)

    for col in range(start_col, content_end_col + 1):
        ws.cell(row=1, column=col).fill = header_fill

    for row in range(1, 65):
        left_cell = ws.cell(row=row, column=start_col)
        right_cell = ws.cell(row=row, column=content_end_col)
        left_cell.border = Border(
            left=side_border,
            top=left_cell.border.top,
            right=left_cell.border.right,
            bottom=left_cell.border.bottom,
        )
        right_cell.border = Border(
            left=right_cell.border.left,
            top=right_cell.border.top,
            right=side_border,
            bottom=right_cell.border.bottom,
        )


def export_uvozna_tabela_variant_columns(variant_groups, analysis_label="Št. Analize - vnos iz Simulatorja", history_path=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Uvozna tabela"

    ws["A1"] = "Št. Analize - vnos iz Simulatorja"
    ws["A1"].font = Font(bold=True)
    ws["A1"].alignment = Alignment(vertical="center", wrap_text=True)

    current_col = 2
    for group in variant_groups:
        for column in group["columns"]:
            header_cell = ws.cell(row=1, column=current_col)
            header_cell.value = column["label"]
            header_cell.font = Font(bold=True)
            header_cell.alignment = Alignment(horizontal="center", vertical="center")
            current_col += 1

        current_col += 1

    for row, label in UVOZNA_TABELA_LABELS.items():
        ws.cell(row=row, column=1).value = label

    current_col = 2
    for group in variant_groups:
        for column in group["columns"]:
            values = column["values"]
            for row in UVOZNA_TABELA_LABELS:
                cell = ws.cell(row=row, column=current_col)
                cell.value = values.get(row, "")
                cell.alignment = Alignment(vertical="center")
                if isinstance(cell.value, (int, float)):
                    cell.number_format = numbers.FORMAT_NUMBER_00
            current_col += 1
        current_col += 1

    ws.column_dimensions["A"].width = 65
    for col in range(2, ws.max_column + 1):
        ws.column_dimensions[get_column_letter(col)].width = 18

    for row in range(1, 65):
        ws.cell(row=row, column=1).alignment = Alignment(vertical="center", wrap_text=True)

    _format_all_uvozna_blocks(ws)

    _hide_duplicate_values_in_sensitivity_columns(ws)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def export_uvozna_tabela_variant_columns_history(variant_groups, analysis_label="Št. Analize - vnos iz Simulatorja", history_path=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Uvozna tabela"

    _write_uvozna_analysis_block(ws, 1, variant_groups, analysis_label)

    if history_path and os.path.exists(history_path):
        old_wb = load_workbook(history_path)
        old_ws = old_wb.active
        col_shift = UVOZNA_HISTORY_BLOCK_WIDTH
        max_history_columns = (UVOZNA_HISTORY_MAX_BLOCKS - 1) * UVOZNA_HISTORY_BLOCK_WIDTH

        for row in old_ws.iter_rows():
            for old_cell in row:
                if old_cell.value is None:
                    continue
                if old_cell.column > max_history_columns:
                    continue
                new_cell = ws.cell(row=old_cell.row, column=old_cell.column + col_shift)
                new_cell.value = old_cell.value
                new_cell.font = copy(old_cell.font)
                new_cell.fill = copy(old_cell.fill)
                new_cell.border = copy(old_cell.border)
                new_cell.alignment = copy(old_cell.alignment)
                new_cell.number_format = old_cell.number_format
                new_cell.protection = copy(old_cell.protection)

        for col_idx in range(1, min(old_ws.max_column, max_history_columns) + 1):
            old_letter = get_column_letter(col_idx)
            new_letter = get_column_letter(col_idx + col_shift)
            ws.column_dimensions[new_letter].width = old_ws.column_dimensions[old_letter].width

        for row_idx in range(1, old_ws.max_row + 1):
            ws.row_dimensions[row_idx].height = old_ws.row_dimensions[row_idx].height

    _format_all_uvozna_blocks(ws)

    _hide_duplicate_values_in_sensitivity_columns(ws)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output


# Word export uses an immutable snapshot of a completed comparison only.
def build_customer_word_export(snapshot, return_values=False):
    """Create DOCX bytes without running simulations or estimating missing values."""
    import math
    from numbers import Real
    from io import BytesIO
    try:
        from docx import Document
        from docx.shared import Cm, Pt
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
    except ImportError as exc:
        raise ImportError(
            "Za Word izvoz manjka python-docx. Namestite ga v okolje aplikacije."
        ) from exc

    def fmt(value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return "Da" if value else "Ne"
        if isinstance(value, Real):
            if not math.isfinite(float(value)):
                return ""
            return f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return str(value) if str(value).strip() else ""

    doc=Document()
    section=doc.sections[0]
    section.top_margin=section.bottom_margin=Cm(1.7)
    section.left_margin=section.right_margin=Cm(1.7)
    doc.styles['Normal'].font.name='Calibri'
    doc.styles['Normal'].font.size=Pt(9)
    doc.add_heading('Podatki simulacije za stranko',0)
    doc.add_paragraph(
        'Izvoz zadnje uspešno zaključene primerjave. Statični model pomeni trenutno '
        'stanje pred optimizacijo dogovorjenih moči. Manjkajoče, neizračunane in nerelevantne vrednosti so prazne.'
    )
    meta=snapshot.get('metadata',{})
    args=snapshot.get('simulation_args',{})
    fin=snapshot.get('financial_inputs',{})
    baseline=snapshot.get('baseline',{})
    best=snapshot.get('best_rows',[])
    doc.add_paragraph('Datum zaključka primerjave: '+fmt(meta.get('date')))
    doc.add_paragraph(
        'Velikosti izbranih naprav se lahko med scenariji razlikujejo. '
        'Letne oznake veljajo za simulirano obdobje; izvoz ne izvaja dodatne annualizacije. '
        'Investicijske postavke so brez DDV; neto investicija uporablja obstoječo obravnavo DDV in subvencij.'
    )
    fields = ['NAROCNIK', 'LOKACIJA', 'MERILNO_MESTO', 'DATUM_ANALIZE', 'SE_MOC_KWP', 'TIP_STREHE', 'TIP_OPREME_BHEE', 'BHEE_MOC_KW', 'BHEE_KAPACITETA_KWH', 'BHEE_KAPACITETA_MWH', 'INVESTICIJA_BHEE_OPREMA_EUR', 'INVESTICIJA_NADZORNI_SISTEM_EUR', 'INVESTICIJA_MONTAZA_ZAGON_EUR', 'INVESTICIJA_PROJEKTNA_DOKUMENTACIJA_EUR', 'INVESTICIJA_NADZOR_IZVEDBA_EUR', 'INVESTICIJA_SPLOSNI_STROSKI_EUR', 'INVESTICIJA_BHEE_SKUPAJ_EUR', 'SE_POSTAVKE_SKUPAJ_EUR', 'INVESTICIJA_SE_MODULI_EUR', 'INVESTICIJA_SE_RAZSMERNIKI_OPTIMIZATORJI_EUR', 'INVESTICIJA_SE_PODKONSTRUKCIJA_EUR', 'INVESTICIJA_SE_AC_DC_KOMPONENTE_EUR', 'INVESTICIJA_SE_MONTAZA_EUR', 'INVESTICIJA_SE_POSTOPKI_DOKUMENTACIJA_EUR', 'INVESTICIJA_SE_SPLOSNI_STROSKI_EUR', 'INVESTICIJA_SE_SKUPAJ_BREZ_REZERVE_EUR', 'NEPREDVIDENO_DELEZ_PROCENT', 'NEPREDVIDENO_EUR', 'INVESTICIJA_SE_SKUPAJ_EUR', 'PREJETA_DE_MINIMIS_POMOC_EUR', 'SUBVENCIJA_SE_MAX_EUR', 'SUBVENCIJA_BHEE_MAX_EUR', 'SUBVENCIJA_SKUPAJ_EUR', 'INVESTICIJA_PO_SUBVENCIJI_EUR', 'OMEJITEV_DE_MINIMIS', 'VZDRZEVANJE_DELEZ_PROCENT', 'NAJEM_LETNO_EUR', 'FAKTOR_TVEGANJA_BSP', 'CASOVNI_INTERVAL_MIN', 'SE_PROIZVEDENA_EE_STATICNI_KWH', 'SE_PROIZVEDENA_EE_DINAMICNI_KWH', 'PREVZEM_EE_STATICNI_KWH', 'PREVZEM_EE_DINAMICNI_KWH', 'ODDANA_EE_STATICNI_KWH', 'ODDANA_EE_DINAMICNI_KWH', 'POLNJENJE_BHEE_STATICNI_KWH', 'EE_PREKO_BHEE_STATICNI_KWH', 'POLNJENJE_BHEE_DINAMICNI_KWH', 'EE_PREKO_BHEE_DINAMICNI_KWH', 'PREDPOSTAVKA_STATICNI_MODEL', 'PREDPOSTAVKA_SAMOOSKRBA_MODEL', 'PREDPOSTAVKA_DINAMICNI_MODEL', 'STROSKI_PRIHODKI_STATICNI_EUR', 'STROSKI_PRIHODKI_DINAMICNI_EUR', 'PRIHRANEK_DINAMICNI_GLEDE_NA_STATICNI_EUR', 'SKUPNI_PRIHRANKI_DINAMICNI_EUR', 'SKUPNI_PRIHRANKI_STATICNI_EUR', 'NPV_DINAMICNI_EUR', 'NPV_STATICNI_EUR', 'IRR_DINAMICNI_PROCENT', 'IRR_STATICNI_PROCENT', 'VRACILNA_DINAMICNI_LET', 'VRACILNA_STATICNI_LET', 'PRIHRANEK_SAMOOSKRBA_EUR', 'NPV_SAMOOSKRBA_EUR', 'IRR_SAMOOSKRBA_PROCENT', 'VRACILNA_SAMOOSKRBA_LET', 'REFERENCNA_CENA', 'OBDOBJE_ANALIZE_LET', 'LETO_DIAGRAMA_PORABE', 'NAZIV_RAZPISA', 'UL_RS_STEVILKA', 'DATUM_OBJAVE_RAZPISA', 'IZVAJALEC_RAZPISA', 'SUBVENCIJA_PROCENT', 'SUBVENCIJA_SE_EUR_KWE', 'SUBVENCIJA_BHEE_EUR_KWH', 'MAKS_MOC_SE_MW', 'DATUM_SOGASJE_PO', 'DATUM_ZACETEK_DEL_PO', 'SHEMA_PRIKLOPA_1', 'SHEMA_PRIKLOPA_2', 'SE_PROIZVEDENA_EE_STATICNI_2_KWH', 'PREVZEM_EE_STATICNI_2_KWH', 'ODDANA_EE_STATICNI_2_KWH', 'EE_PREKO_BHEE_STATICNI_2_KWH', 'STROSKI_PRIHODKI_STATICNI_2_EUR', 'PRIHRANEK_STATICNI_2_GLEDE_NA_STATICNI_EUR', 'PRIHRANEK_RAZLIKA_EUR', 'SKUPNI_PRIHRANKI_SCENARIJ_2_EUR', 'NPV_SCENARIJ_2_EUR', 'IRR_SCENARIJ_2_PROCENT', 'VRACILNA_SCENARIJ_2_LET', 'PRIHRANEK_KONICE_EUR', 'NPV_KONICE_EUR', 'IRR_KONICE_PROCENT', 'VRACILNA_KONICE_LET', 'KONICA_PRED_KW', 'KONICA_PO_KW', 'ZNIZANJE_KONICE_KW', 'PRIHRANEK_OMREZNINA_EUR', 'POLNJENJE_OD', 'POLNJENJE_DO', 'PRAZNJENJE_OD', 'PRAZNJENJE_DO', 'MOC_POLNJENJA_KW', 'MOC_PRAZNJENJA_KW', 'SCENARIJ_MINUS_PROCENT', 'SCENARIJ_PLUS_PROCENT', 'SCENARIJ_CENA_EE_VRACILNA_DOBA_LET', 'SCENARIJ_CENA_EE_NPV_EUR', 'SCENARIJ_CENA_EE_IRR_PROCENT', 'SCENARIJ_SE_MOC_VRACILNA_DOBA_LET', 'SCENARIJ_SE_MOC_NPV_EUR', 'SCENARIJ_SE_MOC_IRR_PROCENT', 'SCENARIJ_BHEE_VRACILNA_DOBA_LET', 'SCENARIJ_BHEE_NPV_EUR', 'SCENARIJ_BHEE_IRR_PROCENT', 'SCENARIJ_INVESTICIJA_VRACILNA_DOBA_LET', 'SCENARIJ_INVESTICIJA_NPV_EUR', 'SCENARIJ_INVESTICIJA_IRR_PROCENT', 'CENA_EE_EUR_MWH', 'PREVZEM_EE_SAMOOSKRBA_KWH', 'PROFIL_ODJEMA_DATOTEKA_OBDOBJE', 'DODATNI_PORABNIKI_KWH_LETO', 'OMEJITVE_SCENARIJ_1', 'OMEJITVE_SCENARIJ_2']
    direct={
        'BHEE_MOC_KW':'BHEE moč (kW)',
        'BHEE_KAPACITETA_KWH':'BHEE kapaciteta (kWh)',
        'INVESTICIJA_BHEE_SKUPAJ_EUR':'Investicija BHEE brez DDV (€)',
        'INVESTICIJA_SE_SKUPAJ_EUR':'Investicija SE brez DDV (€)',
        'SUBVENCIJA_SKUPAJ_EUR':'Subvencija (€)',
        'INVESTICIJA_PO_SUBVENCIJI_EUR':'Neto investicija (€)',
        'PREVZEM_EE_DINAMICNI_KWH':'Prevzem iz omrežja (kWh)',
        'ODDANA_EE_DINAMICNI_KWH':'Oddaja v omrežje (kWh)',
        'STROSKI_PRIHODKI_DINAMICNI_EUR':'Letni strošek po investiciji brez amortizacije (€)',
        'PRIHRANEK_DINAMICNI_GLEDE_NA_STATICNI_EUR':'Skupni letni učinek glede na današnji račun (€)',
        'NPV_DINAMICNI_EUR':'NPV (€)',
        'VRACILNA_DINAMICNI_LET':'Vračilna doba (let)',
        'PRIHRANEK_SAMOOSKRBA_EUR':'Skupni letni učinek glede na današnji račun (€)',
        'NPV_SAMOOSKRBA_EUR':'NPV (€)',
        'VRACILNA_SAMOOSKRBA_LET':'Vračilna doba (let)',
    }
    components={
        'INVESTICIJA_BHEE_OPREMA_EUR':('Razčlenitev BHEE','Baterijska oprema'),
        'INVESTICIJA_NADZORNI_SISTEM_EUR':('Razčlenitev BHEE','Krmilni sistem'),
        'INVESTICIJA_MONTAZA_ZAGON_EUR':('Razčlenitev BHEE','Montaža, zagon in priklop'),
        'INVESTICIJA_PROJEKTNA_DOKUMENTACIJA_EUR':('Razčlenitev BHEE','Projektna dokumentacija'),
        'INVESTICIJA_NADZOR_IZVEDBA_EUR':('Razčlenitev BHEE','Nadzor izvedbe'),
        'INVESTICIJA_SE_MODULI_EUR':('Razčlenitev SE','Moduli'),
        'INVESTICIJA_SE_PODKONSTRUKCIJA_EUR':('Razčlenitev SE','Podkonstrukcija'),
        'INVESTICIJA_SE_AC_DC_KOMPONENTE_EUR':('Razčlenitev SE','AC + DC komponente'),
        'INVESTICIJA_SE_MONTAZA_EUR':('Razčlenitev SE','Montaža'),
        'INVESTICIJA_SE_POSTOPKI_DOKUMENTACIJA_EUR':('Razčlenitev SE','Postopki in dokumentacija'),
        'INVESTICIJA_SE_SPLOSNI_STROSKI_EUR':('Razčlenitev SE','Splošni stroški'),
        'NEPREDVIDENO_EUR':('Razčlenitev SE','Nepredvidena dela'),
    }
    def resolve(field,row,model):
        metadata={'NAROCNIK':'customer','LOKACIJA':'location','MERILNO_MESTO':'meter','DATUM_ANALIZE':'date'}
        if field in metadata:
            return meta.get(metadata[field]),'Identifikacija analize'
        if field=='TIP_STREHE': return args.get('roof_type'),'Vhod: roof_type'
        if field=='PREDPOSTAVKA_STATICNI_MODEL':
            return 'Trenutno stanje, pred optimizacijo dogovorjenih moči.','Dogovorjeni pomen'
        if field=='PREDPOSTAVKA_SAMOOSKRBA_MODEL':
            return 'zmanjšanje prevzema iz omrežja.','Model fixed'
        if field=='PREDPOSTAVKA_DINAMICNI_MODEL':
            return 'dinamično upravljanje baterije.','Model dynamic'
        baseline_map={
            'PREVZEM_EE_STATICNI_KWH':'Prevzem pred investicijo (kWh)',
            'ODDANA_EE_STATICNI_KWH':'Oddaja pred investicijo (kWh)',
            'STROSKI_PRIHODKI_STATICNI_EUR':'Letni strošek danes pred optimizacijo (€)',
        }
        if field in baseline_map:
            key=baseline_map[field]; return baseline.get(key),'Trenutno stanje: '+key
        if field.endswith('_DINAMICNI_KWH') or '_DINAMICNI_' in field:
            if model!='dynamic': return None,'Velja za dinamični scenarij'
        if 'SAMOOSKRBA' in field and model!='fixed': return None,'Velja za scenarij fixed'
        if field in ('SE_PROIZVEDENA_EE_STATICNI_KWH','POLNJENJE_BHEE_STATICNI_KWH','PRAZNJENJE_BHEE_STATICNI_KWH'):
            key={'SE_PROIZVEDENA_EE_STATICNI_KWH':'SE proizvodnja','POLNJENJE_BHEE_STATICNI_KWH':'To Battery','PRAZNJENJE_BHEE_STATICNI_KWH':'Covered by Battery'}[field]
            return snapshot.get('current_energy',{}).get(key),'Trenutno stanje, merjeno ali rekonstruirano: '+key
        if field=='SE_PROIZVEDENA_EE_DINAMICNI_KWH':
            return snapshot.get('energy',{}).get('dynamic',{}).get('SE_scaled'),'Vsota SE_scaled iz izbranega dinamičnega kandidata'
        if field in ('POLNJENJE_BHEE_DINAMICNI_KWH','PRAZNJENJE_BHEE_DINAMICNI_KWH'):
            energy=snapshot.get('energy',{}).get('dynamic',{})
            keys=('Charged from Grid','Charged from Solar') if field.startswith('POLNJENJE') else ('Discharged to Consumption','Discharged to Grid')
            return (sum(energy[k] for k in keys) if all(k in energy for k in keys) else None),'Vsota izbranega kandidata: '+' + '.join(keys)
        if field in direct:
            key=direct[field]; return row.get(key),'Rezultat: '+key
        if field in components:
            group,key=components[field]
            return row.get(group,{}).get(key),group+': '+key
        if field=='SE_MOC_KWP':
            return None,'V kodi je moč označena v kW, ne potrjeno kot DC moč kWp; glejte prilogo.'
        if field=='BHEE_KAPACITETA_MWH':
            value=row.get('BHEE kapaciteta (kWh)')
            return (float(value)/1000 if value is not None else None),'Izpeljano: kWh / 1000'
        if field=='INVESTICIJA_SE_RAZSMERNIKI_OPTIMIZATORJI_EUR':
            parts=row.get('Razčlenitev SE',{})
            keys=['Razsmerniki','Optimizatorji']
            return (sum(parts[k] for k in keys) if all(k in parts for k in keys) else None),'Vsota: razsmerniki + optimizatorji'
        if field=='INVESTICIJA_SE_SKUPAJ_BREZ_REZERVE_EUR':
            total=row.get('Investicija SE brez DDV (€)'); reserve=row.get('Razčlenitev SE',{}).get('Nepredvidena dela')
            return (total-reserve if total is not None and reserve is not None else None),'SE brez DDV minus nepredvidena dela'
        financial={'NEPREDVIDENO_DELEZ_PROCENT':'pv_contingency_percent',
                   'NAJEM_LETNO_EUR':'annual_rent_eur','FAKTOR_TVEGANJA_BSP':'simulation_deviation_factor'}
        if field in financial: return fin.get(financial[field]),'Vhod: '+financial[field]
        if field=='VZDRZEVANJE_DELEZ_PROCENT':
            pv_rate = confirmed_number(fin, 'pv_maintenance_percent')
            bhee_rate = confirmed_number(fin, 'bhee_maintenance_percent')
            rate = pv_rate if pv_rate is not None and bhee_rate is not None and math.isclose(pv_rate, bhee_rate, rel_tol=0.0, abs_tol=1e-9) else None
            return rate, 'Enaka stopnja vzdrževanja SE in BHEE'
        if field=='OMEJITEV_DE_MINIMIS':
            return None,'Skupna omejitev ni potrjena; preostala razpoložljiva pomoč je v finančnih predpostavkah.'
        if field.startswith('SKUPNI_PRIHRANKI'):
            return None,'Kumulativni nediskontirani prihranki niso shranjeni; ne nadomeščamo z letnim prihrankom × leta ali NPV.'
        if field.startswith('IRR_'): return None,'IRR ni v shranjenem rezultatu.'
        if field in ('NPV_STATICNI_EUR','VRACILNA_STATICNI_LET'):
            return 'Ni relevantno','Trenutno stanje ni nova investicija.'
        if field.startswith('SUBVENCIJA_') and '_MAX_' in field:
            return None,'Najvišja možna subvencija ni enaka dodeljeni; dejanski zneski so v prilogi.'
        return None,'Ni nedvoumno potrjenega podatka; glejte prilogo dejanskih vrednosti.'

    def table(headers,rows):
        t=doc.add_table(rows=1,cols=len(headers)); t.style='Table Grid'
        for cell,title in zip(t.rows[0].cells,headers): cell.text=title
        repeat=OxmlElement('w:tblHeader'); t.rows[0]._tr.get_or_add_trPr().append(repeat)
        for values in rows:
            cells=t.add_row().cells
            for cell,value in zip(cells,values): cell.text=fmt(value)
        return t

    models = {row.get('Scenarij'): row for label, row in best}
    primary = models.get('dynamic') or models.get('fixed') or (best[0][1] if best else {})
    primary_model = primary.get('Scenarij')
    doc.add_paragraph(
        'Skupne tehnične in investicijske postavke se nanašajo na izbrano rešitev: '
        + str(primary_model or 'ni zaključene rešitve')
        + '. Oznake DINAMICNI in SAMOOSKRBA uporabljajo vsak svoj izračunani scenarij.'
    )

    def confirmed_number(mapping, key):
        value = mapping.get(key)
        if isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(float(value)):
            return float(value)
        return None

    def new_asset(row, kind):
        keys = ('Dodatna BHEE kapaciteta (kWh)', 'Dodatna BHEE moč (kW)') if kind == 'bhee' else ('Projektna SE (kW)', 'Dodatna SE (kW)')
        values = [confirmed_number(row, key) for key in keys]
        if any(value is not None and value > 1e-9 for value in values):
            return True
        # Capacity is required to conclude that no new battery was selected.
        required = keys[0]
        if confirmed_number(row, required) is not None:
            return False
        return None

    bhee_fields = {
        'INVESTICIJA_BHEE_OPREMA_EUR', 'INVESTICIJA_NADZORNI_SISTEM_EUR',
        'INVESTICIJA_MONTAZA_ZAGON_EUR', 'INVESTICIJA_PROJEKTNA_DOKUMENTACIJA_EUR',
        'INVESTICIJA_NADZOR_IZVEDBA_EUR', 'INVESTICIJA_SPLOSNI_STROSKI_EUR',
        'INVESTICIJA_BHEE_SKUPAJ_EUR', 'SUBVENCIJA_BHEE_MAX_EUR',
    }
    se_fields = {field for field in fields if field.startswith('INVESTICIJA_SE_')}
    se_fields.update({'SE_POSTAVKE_SKUPAJ_EUR', 'NEPREDVIDENO_DELEZ_PROCENT',
                      'NEPREDVIDENO_EUR', 'SUBVENCIJA_SE_MAX_EUR'})

    def contextual_value(field):
        # External labels follow the specification; existing resolver keys stay stable.
        field = {
            'EE_PREKO_BHEE_STATICNI_KWH': 'PRAZNJENJE_BHEE_STATICNI_KWH',
            'EE_PREKO_BHEE_DINAMICNI_KWH': 'PRAZNJENJE_BHEE_DINAMICNI_KWH',
        }.get(field, field)
        if field == 'DATUM_ANALIZE':
            value = meta.get('date')
            if isinstance(value, (datetime, date)):
                return value.strftime('%d. %m. %Y')
            if isinstance(value, str):
                try:
                    return datetime.fromisoformat(value.replace('Z', '+00:00')).strftime('%d. %m. %Y')
                except ValueError:
                    for pattern in ('%d. %m. %Y', '%d.%m.%Y'):
                        try:
                            return datetime.strptime(value.strip(), pattern).strftime('%d. %m. %Y')
                        except ValueError:
                            pass
            return ''
        if field == 'OBDOBJE_ANALIZE_LET':
            return confirmed_number(fin, 'project_horizon_years')
        if field == 'LETO_DIAGRAMA_PORABE':
            return snapshot.get('profile_metadata', {}).get('years', '')
        if field == 'PROFIL_ODJEMA_DATOTEKA_OBDOBJE':
            return snapshot.get('profile_metadata', {}).get('period', '')
        if field == 'CASOVNI_INTERVAL_MIN':
            return snapshot.get('profile_metadata', {}).get('interval_minutes')
        if field == 'DODATNI_PORABNIKI_KWH_LETO':
            return snapshot.get('profile_metadata', {}).get('additional_load_kwh')
        if field == 'PREVZEM_EE_SAMOOSKRBA_KWH':
            return confirmed_number(models.get('fixed', {}), 'Prevzem iz omrežja (kWh)')
        if field in ('SUBVENCIJA_PROCENT', 'SUBVENCIJA_BHEE_EUR_KWH', 'MAKS_MOC_SE_MW'):
            if fin.get('include_subsidy') is not True:
                return ''
            key = {'SUBVENCIJA_PROCENT': 'subsidy_max_percent',
                   'SUBVENCIJA_BHEE_EUR_KWH': 'subsidy_bhee_per_kwh',
                   'MAKS_MOC_SE_MW': 'max_subsidized_se_kw'}[field]
            value = confirmed_number(fin, key)
            return value / 1000.0 if field == 'MAKS_MOC_SE_MW' and value is not None else value
        # No inferred reference price, second scenario, call conditions, or schedules.
        # Those new labels remain blank until their meanings and sources are confirmed.
        row = primary
        model = primary_model
        if '_DINAMICNI_' in field:
            model = 'dynamic'
            row = models.get(model)
        elif 'SAMOOSKRBA' in field and not field.startswith('PREDPOSTAVKA_'):
            model = 'fixed'
            row = models.get(model)
        if row is None:
            return ""
        bhee_new = new_asset(row, 'bhee')
        se_new = new_asset(row, 'se')
        if field in bhee_fields and bhee_new is False:
            return ""
        if field in se_fields and se_new is False:
            return ""
        if field in ('SUBVENCIJA_SKUPAJ_EUR', 'INVESTICIJA_PO_SUBVENCIJI_EUR') and bhee_new is False and se_new is False:
            return ""
        if field.startswith('SUBVENCIJA_') and fin.get('include_subsidy') is False:
            return ""
        if field in ('NPV_STATICNI_EUR', 'IRR_STATICNI_PROCENT', 'VRACILNA_STATICNI_LET'):
            return ""
        if field == 'SKUPNI_PRIHRANKI_STATICNI_EUR':
            return ""
        if field in ('POLNJENJE_BHEE_STATICNI_KWH', 'PRAZNJENJE_BHEE_STATICNI_KWH'):
            if args.get('has_existing_bhee') is False:
                return ""
            if args.get('has_existing_bhee') is True and args.get('reconstruct_existing_bhee') is False:
                return ""
        if field == 'SE_PROIZVEDENA_EE_STATICNI_KWH' and args.get('has_existing_se') is False:
            return ""
        if field == 'TIP_OPREME_BHEE':
            return ""
        if field == 'LOKACIJA' and not meta.get('location'):
            return ""
        if field == 'PREJETA_DE_MINIMIS_POMOC_EUR':
            return ""
        if field == 'OMEJITEV_DE_MINIMIS':
            return ""
        if field.startswith('IRR_'):
            return ""
        if field.startswith('SKUPNI_PRIHRANKI_'):
            return ""
        if field.startswith('SUBVENCIJA_') and '_MAX_' in field:
            return ""
        if field == 'INVESTICIJA_SPLOSNI_STROSKI_EUR' and 'Splošni stroški' not in row.get('Razčlenitev BHEE', {}):
            return ""
        if field == 'SE_POSTAVKE_SKUPAJ_EUR':
            parts = row.get('Razčlenitev SE', {})
            if parts:
                return sum(value for key, value in parts.items() if key not in ('Splošni stroški', 'Nepredvidena dela'))
        if field in ('VRACILNA_DINAMICNI_LET', 'VRACILNA_SAMOOSKRBA_LET'):
            investment = confirmed_number(row, 'Neto investicija (€)')
            payback = confirmed_number(row, 'Vračilna doba (let)')
            # A zero-cost measure has no investment payback; do not export a misleading 0.
            if investment is None or investment <= 0 or payback is None or payback <= 0:
                return ''
            return payback
        value, reason = resolve(field, row, model)
        if value is None:
            if field in components or field == 'INVESTICIJA_SE_RAZSMERNIKI_OPTIMIZATORJI_EUR':
                return ""
            if field == 'SE_MOC_KWP':
                return ""
            return ""
        if isinstance(value, Real) and not math.isfinite(float(value)):
            return ""
        return value

    if return_values:
        # Uporablja report_template.py: iste vrednosti kot Word tabela.
        return {field: contextual_value(field) for field in fields}
    table(['Oznaka', 'Vrednost'], [(field, contextual_value(field)) for field in fields])
    stream=BytesIO(); doc.save(stream)
    return stream.getvalue()
