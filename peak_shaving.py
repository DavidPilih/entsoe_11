import pandas as pd
import matplotlib.pyplot as plt
import logging
import streamlit as st
from csv_loader import CSVLoader
from constants import Constants
import plotly.graph_objects as go
from ui_theme import apply_app_plot_theme
from typing import Optional



def data_setup(user_csv_path: str, SE_csv_path: str, data_scale: float, velikost_se: float, velikost_baterije: float) -> pd.DataFrame:
    try:
        logging.info("Začenjam nalaganje podatkov za rezanje konic...")

        Constants.data_scaler = data_scale
        Constants.velikost_HEE = velikost_baterije
        Constants.velikost_SE = velikost_se

        csv_loader = CSVLoader()
        Constants.USER_DATA_PATH = user_csv_path
        Constants.SE_FILE_PATH = SE_csv_path

        csv_loader.load_user_csv()
        csv_loader.load_SE_data()

        if csv_loader.user_data is None or csv_loader.SE_data is None:
            raise ValueError("Napaka pri nalaganju podatkov - manjkajoči podatki!")

        if "Blok" in csv_loader.user_data.columns:
            csv_loader.user_data = csv_loader.user_data.drop(columns=["Blok"])
            logging.info("Odstranjen stolpec 'Blok' iz uporabniških podatkov.")

        combined_data = pd.concat([csv_loader.user_data, csv_loader.SE_data], axis=1)

        if combined_data.iloc[0, 0] == "Časovna značka":
            combined_data = combined_data.iloc[1:].reset_index(drop=True)

        if "Energija A-" in combined_data.columns:
            combined_data["Energija A-"] = pd.to_numeric(combined_data["Energija A-"], errors='coerce').fillna(0)

        if "SE proizvodnja" in combined_data.columns:
            combined_data["Simulacija Energija A-"] = combined_data["Energija A-"] + combined_data["SE proizvodnja"]

        combined_data["Simulacija Energija A+"] = combined_data["Energija A+"]

        ordered_columns = ["Časovna značka", "Energija A+", "Energija A-", "SE proizvodnja", 
                           "Simulacija Energija A+", "Simulacija Energija A-"]
        combined_data = combined_data[ordered_columns]

        if combined_data.empty:
            raise ValueError("Napaka pri združevanju podatkov - podatki so prazni!")

        logging.info("Podatki uspešno pripravljeni za nadaljnjo obdelavo.")
        return combined_data

    except Exception as e:
        logging.error(f"Napaka pri pripravi podatkov za rezanje konic: {e}")
        raise

def apply_peak_shaving(data: pd.DataFrame, peak_shaving_power: float) -> pd.DataFrame:
    try:
        logging.info(f"Izračunavam Neto energijo in moč za rezanje konic (prag: {peak_shaving_power} kW)...")

        required_columns = {"Simulacija Energija A+", "Simulacija Energija A-"}
        if not required_columns.issubset(data.columns):
            raise ValueError(f"Manjkajo podatki: {required_columns - set(data.columns)}")

        data["Neto Energija"] = data["Simulacija Energija A+"] - data["Simulacija Energija A-"]
        data["Neto Moč"] = data["Neto Energija"] * 4

        return data

    except Exception as e:
        logging.error(f"Napaka pri izračunu Neto moči: {e}")
        raise


def simulate_battery_usage(
    data: pd.DataFrame, 
    battery_capacity: float, 
    peak_shaving_power: float, 
    max_charge_discharge: float
) -> pd.DataFrame:
    """
    Simulira uporabo baterije za optimizacijo porabe energije pri rezanju konic.
    Baterija ne sme preseči 95% ali pasti pod 15% svoje maksimalne kapacitete.
    """
    try:
        logging.info(f"Izvajam simulacijo baterije (Kapaciteta: {battery_capacity} kWh, Max moč: {max_charge_discharge} kW)")

        # Inicializiramo stanje baterije
        current_battery_level = battery_capacity * 0.5  # Začnemo s 50% napolnjenostjo
        efficiency_factor = 0.9  # Učinkovitost polnjenja/praznjenja

        # Nastavimo meje za baterijo (ne sme preseči 95% ali pasti pod 15%)
        min_battery_level = battery_capacity * 0.15  # 15% kapacitete
        max_battery_level = battery_capacity * 0.95  # 95% kapacitete

        # Dodamo stolpce za baterijo
        data["Baterija Polnjenje"] = 0.0
        data["Baterija Praznjenje"] = 0.0
        data["Baterija Napolnjenost"] = current_battery_level

        # Simuliramo uporabo baterije
        for index, row in data.iterrows():
            net_power = row["Neto Moč"]

            if net_power < 0 and current_battery_level < max_battery_level:  # Če je neto moč negativna (presežek energije)
                # Polnjenje baterije
                charge_power = min(-net_power * efficiency_factor, max_charge_discharge, max_battery_level - current_battery_level)
                current_battery_level += charge_power
                data.at[index, "Baterija Polnjenje"] = charge_power

            elif net_power > peak_shaving_power and current_battery_level > min_battery_level:  # Če je neto moč nad pragom rezanja konic
                # Praznjenje baterije
                discharge_power = min((net_power - peak_shaving_power) / efficiency_factor, max_charge_discharge, current_battery_level - min_battery_level)
                current_battery_level -= discharge_power
                data.at[index, "Baterija Praznjenje"] = discharge_power

            # Shranimo trenutno stanje baterije
            data.at[index, "Baterija Napolnjenost"] = current_battery_level

        logging.info("Simulacija baterije uspešno zaključena.")
        return data

    except Exception as e:
        logging.error(f"Napaka pri simulaciji baterije: {e}")
        raise


def plot_battery_simulation(data: pd.DataFrame, velikost_baterije: float, peak_shaving_power: float) -> Optional[go.Figure]:
    """
    Vizualizacija energijskih tokov v enotah energije (kWh) z označeno mejo za rezanje konic.
    """
    try:
        # Preverimo zahtevane stolpce
        required_columns = {"Časovna značka", "Neto Moč", "Baterija Napolnjenost", "Baterija Praznjenje"}
        if not required_columns.issubset(data.columns):
            raise ValueError(f"Manjkajo zahtevani stolpci: {required_columns - set(data.columns)}")

        # Pretvorba časovnih oznak
        data["Časovna značka"] = pd.to_datetime(data["Časovna značka"])

        # Pretvorba moči (kW) v energijo (kWh), če so podatki v 15-minutnih intervalih
        conversion_factor = 15 / 60  # Faktor za pretvorbo kW -> kWh
        data["Neto Energija"] = data["Neto Moč"] * conversion_factor
        data["Pokrita Energija"] = data["Baterija Praznjenje"] * conversion_factor

        # Ustvarimo graf
        fig = go.Figure()

        # Neto energija (celotna)
        fig.add_trace(go.Scatter(x=data["Časovna značka"], y=data["Neto Energija"], 
                                 mode="lines", name="Neto Energija", line=dict(color="royalblue"), opacity=0.7))

        # Pokriti del neto energije (kadar baterija pomaga)
        fig.add_trace(go.Scatter(x=data["Časovna značka"], y=data["Pokrita Energija"], 
                                 mode="lines", name="Pokrita Energija (Baterija)", line=dict(color="green"), opacity=0.7))

        # Stanje baterije (rumena barva)
        fig.add_trace(go.Scatter(x=data["Časovna značka"], y=data["Baterija Napolnjenost"], 
                                 mode="lines", name="Napolnjenost baterije", line=dict(color="yellow", dash="dot")))

        # Dodamo horizontalne črte za mejne vrednosti baterije (95% in 15%)
        fig.add_hline(y=velikost_baterije * 0.95, line=dict(color="green", dash="dash"), annotation_text="🟢 95% (Maksimalna meja)", annotation_position="top left")
        fig.add_hline(y=velikost_baterije * 0.15, line=dict(color="red", dash="dash"), annotation_text="🔴 15% (Minimalna meja)", annotation_position="bottom left")

        # Dodamo mejo za rezanje konic (pretvorjena v kWh)
        peak_shaving_energy = peak_shaving_power * conversion_factor  # Pretvorimo prag rezanja konic v kWh
        fig.add_hline(y=peak_shaving_energy, line=dict(color="orange", dash="dash"), annotation_text="🟠 Meja rezanja konic (kWh)", annotation_position="top right")

        # Konfiguracija osi (vse vrednosti so zdaj v kWh)
        fig.update_layout(
            title="🔋 Neto Energija in Stanje Baterije skozi čas",
            xaxis_title="Čas",
            yaxis=dict(title="Energija (kWh)", side="left"),
            template="none"
        )

        return apply_app_plot_theme(fig)

    except Exception as e:
        logging.error(f"Napaka pri ustvarjanju interaktivnega grafa: {e}")
        return None

def calculate_energy_statistics(data: pd.DataFrame) -> dict:
    try:
        statistics = {
            "Sum Simulacija Energija A+": data["Simulacija Energija A+"].sum(),
            "Sum Simulacija Energija A-": data["Simulacija Energija A-"].sum(),
            "Sum Pozitivnega Neto Energija": data["Neto Energija"][data["Neto Energija"] > 0].sum(),
            "Sum Praznjenja Iz Baterije": data["Baterija Praznjenje"].sum() if "Baterija Praznjenje" in data.columns else 0
        }
        return statistics
    except Exception as e:
        logging.error(f"Napaka pri izračunu statistike: {e}")
        return {}

