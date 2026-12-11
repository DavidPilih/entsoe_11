# main.py

import logging
import os
import re
from functools import lru_cache
import pandas as pd 
from csv_loader import CSVLoader
from data_processor import DataProcessor
from data_analyzer import DataAnalyzer, build_ken_power_table
from HSE_Net_Metering import HSENetMetering
from Dynamic import Dynamic
from Fixed import Fixed
from constants import Constants
from excel_exporter import export_to_excel_with_formatting, format_excel_download_bytes
from entsoe_prices import Entsoe
from spot_pricing import attach_spot_price_column, prepare_spot_price_series
from contract_pricing import EnergyContract, contract_summary, validate_contract

def setup_logging():
    """
    Configures logging to write only to a file and disables console output.
    """
    log_directory = os.path.dirname(Constants.LOG_FILE_PATH)
    os.makedirs(log_directory, exist_ok=True)


    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)


    logging.basicConfig(
        filename=Constants.LOG_FILE_PATH,
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        filemode='w'  # 'w' = vsakič prepiše datoteko, 'a' = dodaj v obstoječo datoteko
    )


    logging.getLogger().propagate = False

    logging.info("Logging initialized (only to file, no cmd output).")


def estimate_agreed_powers_from_profile(df, energy_column):
    blok_labels = ['1', '2', '3', '4', '5']
    estimated_powers = []

    if 'Blok' not in df.columns or energy_column not in df.columns:
        return [5.0, 5.0, 5.0, 5.0, 5.0]

    blok_series = df['Blok'].astype(str).str.strip()
    previous_power = 0.0

    for blok in blok_labels:
        block_values = pd.to_numeric(
            df.loc[blok_series == blok, energy_column],
            errors='coerce'
        ).dropna() * 4

        if block_values.empty:
            suggested_power = previous_power if previous_power > 0 else 5.0
        elif len(block_values) >= 5:
            suggested_power = float(block_values.nlargest(5).mean())
        else:
            suggested_power = float(block_values.mean())

        monotonic_power = round(max(previous_power, suggested_power, 0.0), 1)
        estimated_powers.append(monotonic_power)
        previous_power = monotonic_power

    return estimated_powers


def apply_power_constants(prefix, powers):
    suffix = f"_{prefix}" if prefix else ""
    for index, value in enumerate(powers, start=1):
        setattr(Constants, f"cb_{index}_power{suffix}", value)


def current_agreed_powers_from_constants():
    """Vrne trenutno veljavne dogovorjene moči objekta (ČB1..ČB5)."""
    return [
        float(getattr(Constants, f"cb_{index}_power", 0.0))
        for index in range(1, 6)
    ]


def inherit_current_agreed_powers(prefix):
    """Za scenarij pred optimizacijo ohrani današnje dogovorjene moči.

    Če uporabnik ni ročno določil ločenih scenarijskih moči, se pri Fixed,
    Dynamic in HSE pred samodejno optimizacijo ne sme ustvariti nov 'začetni'
    schedule iz simuliranega profila. Zgornja tabela mora pomeniti dejansko
    trenutno pogodbeno stanje, spodnja pa šele optimizirano rešitev.
    """
    apply_power_constants(prefix, current_agreed_powers_from_constants())


def extract_user_group_index(group_value, allowed_groups):
    match = re.search(r"([0-9])\s*$", str(group_value))
    if not match:
        raise ValueError(f"Invalid user group: {group_value}")

    group_index = int(match.group(1))
    if group_index not in allowed_groups:
        raise ValueError(f"Invalid user group: {group_value}")

    return group_index


def _safe_series_sum(dataframe, column_name):
    try:
        return pd.to_numeric(dataframe[column_name], errors='coerce').fillna(0.0).sum()
    except Exception:
        return 0.0


def _safe_last_value(dataframe, column_name):
    try:
        series = pd.to_numeric(dataframe[column_name], errors='coerce').fillna(0.0)
        if series.empty:
            return 0.0
        return float(series.iloc[-1])
    except Exception:
        return 0.0


def _apply_additional_loads(dataframe):
    """
    TČ in domače polnjenje EV prišteje osnovnemu profilu natanko enkrat.

    Vhodna stolpca HP_scaled in EV_scaled vsebujeta 15-minutno električno
    energijo [kWh]. Dodatna poraba najprej zmanjša sočasno oddajo A-, šele
    preostanek poveča prevzem A+. Tako ne ustvarimo umetnega hkratnega
    prevzema in oddaje.
    """
    data = dataframe.copy()

    if "Energija A+" not in data.columns:
        raise ValueError("V vhodnih podatkih manjka stolpec 'Energija A+'.")

    base_import = pd.to_numeric(
        data["Energija A+"],
        errors="coerce",
    ).fillna(0.0)
    if "Energija A-" in data.columns:
        base_export = pd.to_numeric(
            data["Energija A-"],
            errors="coerce",
        ).fillna(0.0)
    else:
        base_export = pd.Series(0.0, index=data.index, dtype=float)

    if "HP_scaled" in data.columns:
        hp_energy = pd.to_numeric(
            data["HP_scaled"],
            errors="coerce",
        ).fillna(0.0)
    else:
        hp_energy = pd.Series(0.0, index=data.index, dtype=float)

    if "EV_scaled" in data.columns:
        ev_energy = pd.to_numeric(
            data["EV_scaled"],
            errors="coerce",
        ).fillna(0.0)
    else:
        ev_energy = pd.Series(0.0, index=data.index, dtype=float)

    additional_energy = hp_energy + ev_energy

    data["Osnovna Energija A+"] = base_import
    data["Osnovna Energija A-"] = base_export
    data["Toplotna črpalka (kWh)"] = hp_energy
    data["EV polnjenje (kWh)"] = ev_energy

    if float(additional_energy.abs().sum()) > 1e-9:
        net_grid_exchange = base_import - base_export + additional_energy
        data["Energija A+"] = net_grid_exchange.clip(lower=0.0)
        data["Energija A-"] = (-net_grid_exchange).clip(lower=0.0)
    else:
        data["Energija A+"] = base_import
        data["Energija A-"] = base_export

    if "Toplotna črpalka moč (kW)" not in data.columns:
        data["Toplotna črpalka moč (kW)"] = (
            hp_energy / float(Constants.casovni_korak_h)
        )
    if "EV moč polnjenja (kW)" not in data.columns:
        data["EV moč polnjenja (kW)"] = (
            ev_energy / float(Constants.casovni_korak_h)
        )

    return data


def _apply_heat_pump_load(dataframe):
    """Združljivostni ovoj za stare klice."""
    return _apply_additional_loads(dataframe)



def _prepare_simulation_data_for_gross_reconstruction(processed_data, reconstruct_gross_consumption=False):
    """
    Če vhodni MojElektro profil že vsebuje obstoječo SE, A+ ni bruto poraba,
    ampak samo prevzem iz omrežja po lastni porabi obstoječe SE.

    Za simulacijo novih scenarijev zato ocenimo bruto porabo:
        bruto poraba = A+ + max(obstoječa SE proizvodnja - A-, 0)

    Pomembno:
    - izračun trenutnega stanja mora še vedno uporabljati originalni A+/A-,
    - samo scenariji HSE/Fixed/Dynamic uporabljajo rekonstruirano bruto porabo,
    - A- v scenarijski osnovi nastavimo na 0, ker bo oddajo ponovno določila simulirana SE.
    """
    original_data = processed_data.copy()
    simulation_data = processed_data.copy()

    diagnostics = {
        "gross_reconstruction_enabled": bool(reconstruct_gross_consumption),
        "original_import_kwh": _safe_series_sum(original_data, "Energija A+"),
        "original_export_kwh": _safe_series_sum(original_data, "Energija A-"),
        "existing_se_generation_kwh": 0.0,
        "estimated_existing_self_consumption_kwh": 0.0,
        "estimated_gross_consumption_kwh": _safe_series_sum(original_data, "Energija A+"),
    }

    if not reconstruct_gross_consumption:
        return original_data, simulation_data, diagnostics

    required_cols = ["Energija A+", "Energija A-", "SE proizvodnja"]
    missing = [col for col in required_cols if col not in simulation_data.columns]
    if missing:
        raise ValueError(
            "Rekonstrukcija bruto porabe je vključena, ampak manjkajo stolpci: "
            + ", ".join(missing)
        )

    a_plus = pd.to_numeric(original_data["Energija A+"], errors="coerce").fillna(0.0)
    a_minus = pd.to_numeric(original_data["Energija A-"], errors="coerce").fillna(0.0)

    # Ta stolpec ustvarimo pred skaliranjem kandidatne SE.
    # Če ga ni, uporabimo trenutno SE proizvodnjo.
    existing_se_col = "Obstoječa SE proizvodnja"
    if existing_se_col in original_data.columns:
        existing_se = pd.to_numeric(original_data[existing_se_col], errors="coerce").fillna(0.0)
    else:
        existing_se = pd.to_numeric(original_data["SE proizvodnja"], errors="coerce").fillna(0.0)

    existing_self_consumption = (existing_se - a_minus).clip(lower=0.0)
    gross_consumption = (a_plus + existing_self_consumption).clip(lower=0.0)

    simulation_data["Original Energija A+"] = a_plus
    simulation_data["Original Energija A-"] = a_minus
    simulation_data["Obstoječa SE proizvodnja"] = existing_se
    simulation_data["Ocenjena lastna poraba obstoječe SE"] = existing_self_consumption
    simulation_data["Bruto poraba objekta"] = gross_consumption

    simulation_data["Energija A+"] = gross_consumption
    simulation_data["Energija A-"] = 0.0

    diagnostics.update(
        {
            "existing_se_generation_kwh": float(existing_se.sum()),
            "estimated_existing_self_consumption_kwh": float(existing_self_consumption.sum()),
            "estimated_gross_consumption_kwh": float(gross_consumption.sum()),
        }
    )

    return original_data, simulation_data, diagnostics

def _find_column_by_tokens(df, tokens):
    tokens = [t.lower() for t in tokens]

    for col in df.columns:
        col_text = str(col).lower()
        if all(t in col_text for t in tokens):
            return col

    return None


def _extract_agreed_powers_from_power_table(power_table):
    """
    Iz že obstoječe HSE/ZSROVE power tabele vzame dogovorjene moči.
    To je pomembno, ker so pri HSE/ZSROVE moči lahko že optimizirane/samodejno ocenjene.
    """
    block_col = _find_column_by_tokens(power_table, ["blok"])
    power_col = _find_column_by_tokens(power_table, ["dogovorjena", "mo"])

    if block_col is None or power_col is None:
        raise ValueError("Ne najdem stolpca 'Časovni blok' ali 'Dogovorjena moč' v power tabeli.")

    agreed_powers = []

    for block in ["1", "2", "3", "4", "5"]:
        row = power_table.loc[power_table[block_col].astype(str).str.strip() == block]

        if row.empty:
            raise ValueError(f"V power tabeli ne najdem časovnega bloka {block}.")

        agreed_powers.append(float(row.iloc[0][power_col]))

    return agreed_powers


def _find_energy_column_for_ken(df):
    """
    Poišče pravi stolpec prevzete energije za Ken power table.
    """
    candidates = [
        "Total Energija A+",
        "Simulacija Energija A+",
        "Energija A+",
    ]

    for col in candidates:
        if col in df.columns:
            return col

    raise ValueError(
        "Ne najdem stolpca za prevzeto energijo. Pričakujem enega od: "
        "Total Energija A+, Simulacija Energija A+, Energija A+."
    )


def rebuild_power_table_with_ken_tariffs(source_df, old_power_table):
    """
    Ohranimo dogovorjene moči iz stare scenarijske tabele,
    ampak tarife, presežke, OVE/SPTE in stroške preračunamo z omreznina_exe.py.
    """
    energy_col = _find_energy_column_for_ken(source_df)
    agreed_powers = _extract_agreed_powers_from_power_table(old_power_table)

    return build_ken_power_table(
        source_df,
        energy_col,
        agreed_powers,
    ).reset_index(drop=True)

def main(user_csv_path, SE_csv_path, data_type, user_group, ken_user_group, ken_ove_spte_group, ken_ove_spte_znizani, heat_pump_power, ev_annual_km, velikost_se, velikost_baterije, moc_baterije, grid_to_HEE, hybrid_peak_sh, peak_shaving_power, prikljucna_moc, data_scale,
         cb_1_power, cb_2_power, cb_3_power, cb_4_power, cb_5_power,
         cb_1_power_HSE, cb_2_power_HSE, cb_3_power_HSE, cb_4_power_HSE, cb_5_power_HSE,
         cb_1_power_Dyn, cb_2_power_Dyn, cb_3_power_Dyn, cb_4_power_Dyn, cb_5_power_Dyn,
         cb_1_power_Fix, cb_2_power_Fix, cb_3_power_Fix, cb_4_power_Fix, cb_5_power_Fix,
         manual_base_powers, manual_hse_powers, manual_dyn_powers, manual_fix_powers,
         visoka_T_cena, mala_T_cena, hse_nakup_cena, hse_odkup_cena, fixed_nakup_cena, fixed_odkup_cena, enotna_T_cena, flex_fee_cena,
         omejitve_oddaje, omejitve_prevzema, energy_contract: EnergyContract, reconstruct_gross_consumption=False, se_scale_factor=1.0,
         scenario_baseline_csv_path=None, backup_reserve_kwh=0.0,
    imported_ev_profile=None,
         ):
    """
    Main function that processes user data and performs energy simulations.

    Args:
        user_csv_path (str): Path to the user CSV data uploaded via Streamlit.

    Returns:
        dict: A dictionary of result DataFrames to display in Streamlit.
    """
    validate_contract(energy_contract)
    setup_logging()
    logging.info("Starting the data processing pipeline.")

    import re

    def _extract_group_number(value, default=0):
        match = re.search(r"\d+", str(value))
        if not match:
            return default
        return int(match.group(0))


    Constants.prikljucna_moc_Ken = float(prikljucna_moc)
    Constants.uporabniska_skupina_Ken = _extract_group_number(ken_user_group, default=0)
    Constants.ove_spte_skupina_Ken = _extract_group_number(ken_ove_spte_group, default=1)
    Constants.ove_spte_znizani_Ken = bool(ken_ove_spte_znizani)


    Constants.data_scaler = data_scale
    Constants.velikost_HEE = velikost_baterije
    Constants.BHEE_BACKUP_RESERVE_KWH = float(backup_reserve_kwh)
    Constants.moc_HEE = moc_baterije
    Constants.grid_charging_HEE = grid_to_HEE
    Constants.peak_shave_status = hybrid_peak_sh
    Constants.peak_shave_power = peak_shaving_power
    Constants.velikost_SE = velikost_se
    Constants.prikljucna_moc_Ken = prikljucna_moc
    Constants.obracunska_moc = prikljucna_moc
    Constants.ove_spte_skupina_Ken = int(str(ken_ove_spte_group).split()[-1])
    Constants.ove_spte_znizani_Ken = bool(ken_ove_spte_znizani)

    Constants.cb_1_power = cb_1_power
    Constants.cb_2_power = cb_2_power
    Constants.cb_3_power = cb_3_power
    Constants.cb_4_power = cb_4_power
    Constants.cb_5_power = cb_5_power

    Constants.cb_1_power_HSE = cb_1_power_HSE
    Constants.cb_2_power_HSE = cb_2_power_HSE
    Constants.cb_3_power_HSE = cb_3_power_HSE
    Constants.cb_4_power_HSE = cb_4_power_HSE
    Constants.cb_5_power_HSE = cb_5_power_HSE

    Constants.cb_1_power_Dyn = cb_1_power_Dyn
    Constants.cb_2_power_Dyn = cb_2_power_Dyn
    Constants.cb_3_power_Dyn = cb_3_power_Dyn
    Constants.cb_4_power_Dyn = cb_4_power_Dyn
    Constants.cb_5_power_Dyn = cb_5_power_Dyn

    Constants.cb_1_power_Fix = cb_1_power_Fix
    Constants.cb_2_power_Fix = cb_2_power_Fix
    Constants.cb_3_power_Fix = cb_3_power_Fix
    Constants.cb_4_power_Fix = cb_4_power_Fix
    Constants.cb_5_power_Fix = cb_5_power_Fix

    Constants.vt_price = visoka_T_cena
    Constants.mt_price = mala_T_cena
    Constants.et_price = enotna_T_cena
    Constants.net_metering_price = hse_nakup_cena
    Constants.net_metering_odkup = hse_odkup_cena
    Constants.fixed_price = fixed_nakup_cena
    Constants.fixed_odkup = fixed_odkup_cena
    Constants.spot_surcharge_eur_mwh = float(flex_fee_cena) * 1000.0

    Constants.limita_oddaja = float(omejitve_oddaje)
    Constants.limita_prevzem = float(omejitve_prevzema)

    try:
        Constants.uporabniska_skupina_Ken = extract_user_group_index(ken_user_group, {0, 1, 2, 3})
        legacy_user_group_index = extract_user_group_index(user_group, {0, 1, 2, 3})
    except ValueError:
        logging.error(f"Unknown user group combination: user_group={user_group}, ken_user_group={ken_user_group}")
        raise

    if legacy_user_group_index == 0:
        Constants.cb_1_power_price = Constants.cb_1_power_price_UO0
        Constants.cb_2_power_price = Constants.cb_2_power_price_UO0
        Constants.cb_3_power_price = Constants.cb_3_power_price_UO0
        Constants.cb_4_power_price = Constants.cb_4_power_price_UO0
        Constants.cb_5_power_price = Constants.cb_5_power_price_UO0

        Constants.cb_1_energy_price = Constants.cb_1_energy_price_UO0
        Constants.cb_2_energy_price = Constants.cb_2_energy_price_UO0
        Constants.cb_3_energy_price = Constants.cb_3_energy_price_UO0
        Constants.cb_4_energy_price = Constants.cb_4_energy_price_UO0
        Constants.cb_5_energy_price = Constants.cb_5_energy_price_UO0
    elif legacy_user_group_index in {1, 2, 3}:
        Constants.cb_1_power_price = Constants.cb_1_power_price_UO1
        Constants.cb_2_power_price = Constants.cb_2_power_price_UO1
        Constants.cb_3_power_price = Constants.cb_3_power_price_UO1
        Constants.cb_4_power_price = Constants.cb_4_power_price_UO1
        Constants.cb_5_power_price = Constants.cb_5_power_price_UO1
    
        Constants.cb_1_energy_price = Constants.cb_1_energy_price_UO1
        Constants.cb_2_energy_price = Constants.cb_2_energy_price_UO1
        Constants.cb_3_energy_price = Constants.cb_3_energy_price_UO1
        Constants.cb_4_energy_price = Constants.cb_4_energy_price_UO1
        Constants.cb_5_energy_price = Constants.cb_5_energy_price_UO1
    else:
        logging.error(f"Unknown legacy user group: {user_group}")
        raise ValueError(f"Invalid user group: {user_group}")


    # Step 1: Load CSV files
    csv_loader = CSVLoader()
    logging.info("Loading heat pump factor profile...")
    csv_loader.load_profile_csv()

    # Uporabniški profil mora biti naložen pred časovno poravnavo TČ.
    logging.info("Loading user CSV...")
    Constants.USER_DATA_PATH = user_csv_path
    if data_type == "MojElektro":
        logging.info("Loading user CSV as 'mojelektro' format.")
        csv_loader.load_user_csv()
    elif data_type == "OneSpace":
        logging.info("Loading user CSV as 'onespace' format.")
        csv_loader.load_onespace_csv()
    else:
        logging.error(f"Unknown data type: {data_type}")
        raise ValueError(f"Invalid data type: {data_type}")

    csv_loader.scale_heat_pump_column(heat_pump_power)
    csv_loader.scale_ev_charging_column(ev_annual_km, imported_ev_profile)

    logging.info("Loading SE production CSV...")
    Constants.SE_FILE_PATH = SE_csv_path
    csv_loader.load_SE_data()

    # Step 2: Concatenate profile, user, and SE data
    logging.info("Concatenating profile, user, and SE data...")
    concatenated_data = csv_loader.concatenate_data()

    if concatenated_data is None:
        logging.error("Concatenation failed. Exiting.")
        return

    # TČ je dodatna poraba objekta in mora vplivati na trenutno stanje,
    # omrežnino ter vse nadaljnje scenarije.
    concatenated_data = _apply_additional_loads(concatenated_data)

    if "SE proizvodnja" in concatenated_data.columns:
        # Originalni PVGIS profil uporabimo za rekonstrukcijo obstoječe SE.
        # Kandidatna SE se nato skalira posebej s se_scale_factor.
        original_se_generation = pd.to_numeric(
            concatenated_data["SE proizvodnja"],
            errors="coerce"
        ).fillna(0.0)
        concatenated_data["Obstoječa SE proizvodnja"] = original_se_generation
        concatenated_data["SE proizvodnja"] = original_se_generation * se_scale_factor
    
    # Step 3: Initialize Entsoe and retrieve BSP prices
    logging.info("Initializing Entsoe and retrieving BSP prices.")
    entsoe_prices = Entsoe(csv_loader)
    entsoe_prices.datetime_start_end()
    entsoe_prices.get_BSP_prices()
    spot_prices = prepare_spot_price_series(entsoe_prices)

    # Step 4: Process the concatenated data
    logging.info("Processing concatenated data...")
    data_processor = DataProcessor(combined_data=concatenated_data)
    data_processor.add_day_of_week()
    data_processor.add_hour_column()
    data_processor.add_day_type_column()
    data_processor.add_tariff_column()
    data_processor.data = attach_spot_price_column(
        data_processor.data,
        spot_prices,
    )

    current_processed_data, scenario_processed_data, gross_reconstruction_info = (
        _prepare_simulation_data_for_gross_reconstruction(
            data_processor.data,
            reconstruct_gross_consumption=reconstruct_gross_consumption,
        )
    )

    # V7 lahko app.py pripravi ločen bruto baseline brez zgodovinskega vpliva
    # obstoječe SE/BHEE. Trenutno stanje še vedno ostane originalni user CSV,
    # samo simulirani scenariji dobijo ta ločeni profil.
    if scenario_baseline_csv_path:
        scenario_processed_data, _ = _prepare_processed_data_for_investment(
            scenario_baseline_csv_path,
            SE_csv_path,
            data_type,
            heat_pump_power,
            ev_annual_km,
            data_scale,
            user_group,
            ken_user_group,
            se_scale_factor,
            imported_ev_profile=imported_ev_profile,
        )
        gross_reconstruction_info = dict(gross_reconstruction_info)
        gross_reconstruction_info["external_scenario_baseline"] = True
        gross_reconstruction_info["gross_reconstruction_enabled"] = True
        # Helper začasno spremeni globalno pot; za poročila ohranimo original.
        Constants.USER_DATA_PATH = user_csv_path
        Constants.SE_FILE_PATH = SE_csv_path

    if not manual_base_powers:
        apply_power_constants("", estimate_agreed_powers_from_profile(current_processed_data, 'Energija A+'))

    # Step 5: Perform Net Metering Calculation
    logging.info("Calculating net metering...")
    hse_net_metering = HSENetMetering(scenario_processed_data.copy())
    hse_net_metering.calculate_net_energy_consumption()

    scenario_base_data = hse_net_metering.data.copy()
    # Step 6: Simulate Battery Storage
    logging.info("Simulating battery storage...")
    HSE_data, battery_cycles_HSE = hse_net_metering.simulate_battery_storage(entsoe_prices)
    if not manual_hse_powers:
        inherit_current_agreed_powers("HSE")
    hse_net_metering_cost_table = hse_net_metering.group_energy_by_tariff_and_month_with_costs()
    battery_cycles_HSE_df = pd.DataFrame([[battery_cycles_HSE]], columns=["Battery Cycles"])

    logging.info("Exporting analyzed data to Excel...")
    hse_15_min = format_excel_download_bytes(
        hse_net_metering.export_to_excel()
    )

    # Step 7: Group the simulation results for A+ and A- (for reporting in Excel)
    simulacija_A_plus, simulacija_A_minus = hse_net_metering.group_simulacija_energy_by_blok_and_month()
    table7 = hse_net_metering.generate_simulation_power_table()
    table7_Ken = hse_net_metering.generate_simulation_power_table_Ken()

    # Step 8: Dynamic simulation battery calculations
    logging.info("Running dynamic energy simulation with battery...")

    # HSENetMetering.calculate_net_energy_consumption() pripravi stolpca
    # "Simulacija Energija A+" in "Simulacija Energija A-".
    # Dynamic in Fixed model morata delati na teh pripravljenih podatkih,
    # ne direktno na scenario_processed_data, ker sicer dobimo KeyError:
    # 'Simulacija Energija A+'.
    scenario_base_data = hse_net_metering.data.copy()

    if not manual_dyn_powers:
        inherit_current_agreed_powers("Dyn")
    dynamic_simulation = Dynamic(scenario_base_data.copy(), contract=energy_contract)
    #dynamic_simulation.simulate_dynamic_battery()
    dynamic_data, battery_cycles_dyn = dynamic_simulation.simulate_dynamic_battery(entsoe_prices)
    if not manual_dyn_powers:
        dynamic_simulation._ensure_dynamic_totals()

    # Calculate ET - energija € for dynamic simulation
    logging.info("Calculating ET - energija € with dynamic simulation.")
    dynamic_simulation.calculate_et_energija(entsoe_prices)

    losses = Constants.izgube

    dynamic_grid_charge = _safe_series_sum(dynamic_simulation.data, 'Charged from Grid')
    dynamic_solar_charge = _safe_series_sum(dynamic_simulation.data, 'Charged from Solar')
    dynamic_to_battery = (dynamic_grid_charge + dynamic_solar_charge) * (1 - losses)
    dynamic_gross_charge = dynamic_grid_charge + dynamic_solar_charge
    dynamic_output = (
        _safe_series_sum(dynamic_simulation.data, 'Discharged to Consumption')
        + _safe_series_sum(dynamic_simulation.data, 'Discharged to Grid')
    )
    dynamic_end_level = _safe_last_value(dynamic_simulation.data, 'Battery Level')

    hse_to_battery = _safe_series_sum(hse_net_metering.data, 'To Battery')
    hse_grid_to_battery = _safe_series_sum(hse_net_metering.data, 'To Battery from Grid')
    hse_solar_to_battery = max(hse_to_battery - hse_grid_to_battery, 0.0)
    hse_gross_charge = (
        (hse_solar_to_battery / (1 - losses) if (1 - losses) > 0 else 0.0)
        + hse_grid_to_battery * (1 + losses)
    )
    hse_output = (
        _safe_series_sum(hse_net_metering.data, 'Battery to Consumption')
        + _safe_series_sum(hse_net_metering.data, 'Discharged to Grid')
    )
    hse_end_level = _safe_last_value(hse_net_metering.data, 'Battery Level')

    dyn_15_min = format_excel_download_bytes(
        dynamic_simulation.export_15min_to_excel()
    )


    # Step 9: Fixed simulation battery calculations
    logging.info("Running fixed energy simulation with battery...")
    if not manual_fix_powers:
        inherit_current_agreed_powers("Fix")
    fixed_simulation = Fixed(scenario_base_data.copy(), contract=energy_contract)
    #fixed_simulation.simulate_fixed_battery()
    fixed_data, battery_cycles_fix = fixed_simulation.simulate_fixed_battery()
    if not manual_fix_powers:
        fixed_simulation.data['Total Energija A+'] = fixed_simulation.data['Simulacija Energija A+'] - fixed_simulation.data['Covered by Battery']

    # Step 10: Generate dynamic power table
    logging.info("Generating dynamic simulation power table...")
    dynamic_power_table = dynamic_simulation.generate_dynamic_simulation_power_table_Ken()
    dynamic_power_table_Ken = dynamic_simulation.generate_dynamic_simulation_power_table_Ken()

    # Step 11: Group and print dynamic simulation results
    logging.info("Grouping dynamic simulation results...")
    dynamic_A_plus, dynamic_A_minus = dynamic_simulation.group_dynamic_simulacija_energy()
    dynamic_cost_table = dynamic_simulation.group_dynamic_energy_by_month_with_costs()
    #dynamic_data, battery_cycles_dyn = dynamic_simulation.simulate_dynamic_battery()
    battery_cycles_dyn_df = pd.DataFrame([[battery_cycles_dyn]], columns=["Battery Cycles"])

    # Step 12: Remaining steps for data analysis and exporting to Excel
    logging.info("Starting data analysis...")
    data_analyzer = DataAnalyzer(
        current_processed_data.copy(),
        contract=energy_contract,
    )
    table1 = data_analyzer.group_energy_by_tariff_and_month_with_costs()
    table2 = data_analyzer.group_energy_by_blok_and_month()
    table3 = data_analyzer.group_energy_by_blok_and_month_A_minus()
    table4 = data_analyzer.generate_power_table_Ken()
    power_table_Ken = data_analyzer.generate_power_table_Ken()
    power_table_Ken_info = data_analyzer.generate_power_table_Ken_info()

    # Step 13: Generate fixed simulation power table
    logging.info("Generating fixed simulation power table...")
    fixed_power_table = fixed_simulation.generate_fixed_simulation_power_table()
    fixed_power_table_Ken = fixed_simulation.generate_fixed_simulation_power_table_Ken()

    # Step 14: Group and print fixed simulation results
    logging.info("Grouping fixed simulation results...")
    fixed_A_plus, fixed_A_minus = fixed_simulation.group_fixed_simulation()
    fixed_cost_table = fixed_simulation.group_fixed_energy_by_month_with_costs()
    #fixed_data, battery_cycles_fix = fixed_simulation.simulate_fixed_battery()
    battery_cycles_fix_df = pd.DataFrame([[battery_cycles_fix]], columns=["Battery Cycles"])

    fixed_to_battery = _safe_series_sum(fixed_simulation.data, 'To Battery')
    fixed_gross_charge = (
        _safe_series_sum(fixed_simulation.data, 'Solar Used for Battery')
        + _safe_series_sum(fixed_simulation.data, 'Grid Used for Battery')
    )
    fixed_output = _safe_series_sum(fixed_simulation.data, 'Covered by Battery')
    fixed_end_level = _safe_last_value(fixed_simulation.data, 'Battery Level')

    dynamic_extra_values = {
        **gross_reconstruction_info,
        "dynamic_cost_a_plus": dynamic_simulation.dynamic_cost_a_plus,
        "dynamic_revenue_a_minus": dynamic_simulation.dynamic_revenue_a_minus,
        "dynamic_bhee_energy": dynamic_to_battery,
        "dynamic_bhee_losses": max(dynamic_gross_charge - dynamic_output - dynamic_end_level, 0.0),
        "fixed_bhee_energy": fixed_to_battery,
        "fixed_bhee_losses": max(fixed_gross_charge - fixed_output - fixed_end_level, 0.0),
        "hse_bhee_energy": hse_to_battery,
        "hse_bhee_losses": max(hse_gross_charge - hse_output - hse_end_level, 0.0),
    }

    omreznina_mesec = data_analyzer.generate_monthly_power_costs_table()
    hse_omreznina_mesec = hse_net_metering.generate_monthly_costs_table()
    fix_omreznina_mesec = fixed_simulation.generate_monthly_fixed_power_costs_table()
    dyn_omreznina_mesec = dynamic_simulation.generate_monthly_dynamic_power_costs_table()

    # Posodobi dynamic_data za web prikaz in optimizacijo.
    # Prvotni dynamic_data iz simulate_dynamic_battery vsebuje samo:
    # Časovna značka, Battery Level, Charged from Grid, Discharged to Grid.
    # Za optimizacijo pa potrebujemo tudi Simulacija Energija A+ in Total Energija A+.
    for col in [
        "Simulacija Energija A+",
        "Simulacija Energija A-",
        "Charged from Grid",
        "Charged from Solar",
        "Discharged to Consumption",
        "Discharged to Grid",
    ]:
        if col not in dynamic_simulation.data.columns:
            dynamic_simulation.data[col] = 0.0

        dynamic_simulation.data[col] = pd.to_numeric(
            dynamic_simulation.data[col],
            errors="coerce"
        ).fillna(0.0)

    dynamic_simulation._ensure_dynamic_totals()

    dynamic_data = dynamic_simulation.data.copy()

    hse_pregled = hse_net_metering.generate_total_energy_summary()
    dynamic_pregled = dynamic_simulation.generate_total_energy_summary()
    fixed_pregled = fixed_simulation.generate_total_energy_summary()

    basic_with_HP = data_analyzer.basic_with_HP()

    SE_tabela = hse_net_metering.SE_production_table()

    zsrove_15_min = format_excel_download_bytes(
        fixed_simulation.export_to_excel()
    )

    tables = [
        {'dataframe': table1, 'start_row': 2, 'start_col': 1},
        {'dataframe': table2, 'start_row': 18, 'start_col': 9},
        {'dataframe': table3, 'start_row': 18, 'start_col': 16},
        {'dataframe': power_table_Ken, 'start_row': 34, 'start_col': 1, 'export_index': False},
        {'dataframe': power_table_Ken_info, 'start_row': 34, 'start_col': 25, 'export_index': False},
        {'dataframe': hse_net_metering_cost_table, 'start_row': 44, 'start_col': 1},
        {'dataframe': simulacija_A_plus, 'start_row': 59, 'start_col': 9},
        {'dataframe': simulacija_A_minus, 'start_row': 59, 'start_col': 16},
        {'dataframe': table7_Ken, 'start_row': 74, 'start_col': 1, 'export_index': False},
        {'dataframe': dynamic_A_plus, 'start_row': 99, 'start_col': 9},
        {'dataframe': dynamic_A_minus, 'start_row': 99, 'start_col': 16},
        {'dataframe': dynamic_power_table_Ken, 'start_row': 114, 'start_col': 1, 'export_index': False},
        {'dataframe': fixed_A_plus, 'start_row': 139, 'start_col': 9},
        {'dataframe': fixed_A_minus, 'start_row': 139, 'start_col': 16},
        {'dataframe': fixed_power_table_Ken, 'start_row': 154, 'start_col': 1, 'export_index': False},
        {'dataframe': fixed_cost_table, 'start_row': 124, 'start_col': 1},
        {'dataframe': dynamic_cost_table, 'start_row': 84, 'start_col': 1},
        {'dataframe': battery_cycles_dyn_df, 'start_row': 82, 'start_col': 15},
        {'dataframe': battery_cycles_fix_df, 'start_row': 122, 'start_col': 15},
        {'dataframe': battery_cycles_HSE_df, 'start_row': 42, 'start_col': 15},
        {'dataframe': hse_omreznina_mesec, 'start_row': 59, 'start_col': 1},
        {'dataframe': omreznina_mesec, 'start_row': 18, 'start_col': 1},
        {'dataframe': fix_omreznina_mesec, 'start_row': 139, 'start_col': 1},
        {'dataframe': dyn_omreznina_mesec, 'start_row': 99, 'start_col': 1},
        {'dataframe': hse_pregled, 'start_row': 44, 'start_col': 17},
        {'dataframe': dynamic_pregled, 'start_row': 84, 'start_col': 17},
        {'dataframe': fixed_pregled, 'start_row': 124, 'start_col': 17},
        {'dataframe': basic_with_HP, 'start_row': 180, 'start_col': 1},
        {'dataframe': SE_tabela, 'start_row': 196, 'start_col': 1}
    ]

    se_production_sum = hse_net_metering.data['SE proizvodnja'].sum()

    # Rezultati za prikaz v aplikaciji
    # Uporabimo Ken tabele tudi za ECE Net-Met in ZSROVE.
    results = {
        "Omrežnina po trenutnem stanju": table4.map(
            lambda x: round(x, 2) if isinstance(x, float) else x
        ),
        "Omrežnina HSE_net_metering": table7_Ken.map(
            lambda x: round(x, 2) if isinstance(x, float) else x
        ),
        "Omrežnina dinamični cenik": dynamic_power_table_Ken.map(
            lambda x: round(x, 2) if isinstance(x, float) else x
        ),
        "Omrežnina fiksni cenik": fixed_power_table_Ken.map(
            lambda x: round(x, 2) if isinstance(x, float) else x
        ),
    }

    # Poskrbi, da tudi Excel uporablja iste popravljene Ken tabele.
    tables[8]["dataframe"] = results["Omrežnina HSE_net_metering"]
    tables[14]["dataframe"] = results["Omrežnina fiksni cenik"]

    logging.info("Exporting analyzed data to Excel...")
    excel_data = export_to_excel_with_formatting(
        tables,
        velikost_se,
        velikost_baterije,
        heat_pump_power,
        se_production_sum,
        output_path=None,
        moc_baterije=moc_baterije,
        contract_interval_costs=dynamic_simulation.contract_interval_costs,
        contract_summary_data=contract_summary(energy_contract),
    )

    excel_data = format_excel_download_bytes(excel_data)

    logging.info("Data analysis and export completed.")

    # Posodobi dynamic_data za web prikaz in optimizacijo Dinamični BSP.
    # dynamic_data, ki ga vrne simulate_dynamic_battery, je lahko okrnjen.
    # Za optimizacijo potrebujemo polni dynamic_simulation.data.
    dynamic_data = dynamic_simulation.data.copy()

    required_dynamic_cols = [
        "Simulacija Energija A+",
        "Simulacija Energija A-",
        "Charged from Grid",
        "Charged from Solar",
        "Discharged to Consumption",
        "Discharged to Grid",
    ]

    missing_dynamic_cols = [
        col for col in required_dynamic_cols
        if col not in dynamic_data.columns
    ]

    if missing_dynamic_cols:
        raise ValueError(
            "Za optimizacijo Dinamični BSP manjkajo stolpci v dynamic_data: "
            + ", ".join(missing_dynamic_cols)
        )

    for col in required_dynamic_cols:
        dynamic_data[col] = pd.to_numeric(
            dynamic_data[col],
            errors="coerce"
        ).fillna(0.0)

    dynamic_simulation._ensure_dynamic_totals()
    dynamic_data = dynamic_simulation.data.copy()
    # Polna tabela mora ohraniti tudi intervalne SPOT cene, da je ekonomsko
    # vrednotenje modela zmanjšanja prevzema enako vrednotenju Dynamic modela.
    fixed_data = fixed_simulation.data.copy()
    fixed_data["From Grid"] = pd.to_numeric(
        fixed_data["Total Energija A+"], errors="coerce"
    ).fillna(0.0)
    fixed_data["To Grid"] = pd.to_numeric(
        fixed_data["Total Energija A-"], errors="coerce"
    ).fillna(0.0)

    return results, tables, excel_data, se_production_sum, hse_15_min, zsrove_15_min, dyn_15_min, HSE_data, fixed_data, dynamic_data, dynamic_extra_values


def _configure_runtime_constants_for_investment(
    user_group,
    ken_user_group,
    ken_ove_spte_group,
    ken_ove_spte_znizani,
    velikost_se,
    velikost_baterije,
    moc_baterije,
    grid_to_HEE,
    hybrid_peak_sh,
    peak_shaving_power,
    prikljucna_moc,
    data_scale,
    cb_1_power,
    cb_2_power,
    cb_3_power,
    cb_4_power,
    cb_5_power,
    cb_1_power_HSE,
    cb_2_power_HSE,
    cb_3_power_HSE,
    cb_4_power_HSE,
    cb_5_power_HSE,
    cb_1_power_Dyn,
    cb_2_power_Dyn,
    cb_3_power_Dyn,
    cb_4_power_Dyn,
    cb_5_power_Dyn,
    cb_1_power_Fix,
    cb_2_power_Fix,
    cb_3_power_Fix,
    cb_4_power_Fix,
    cb_5_power_Fix,
    visoka_T_cena,
    mala_T_cena,
    hse_nakup_cena,
    hse_odkup_cena,
    fixed_nakup_cena,
    fixed_odkup_cena,
    enotna_T_cena,
    flex_fee_cena,
    omejitve_oddaje,
    omejitve_prevzema,
    backup_reserve_kwh=0.0,
):
    """
    Enaka nastavitev Constants kot v main(), vendar brez Excel/export dela.
    Uporablja jo hitri investicijski zagon za en scenarij.
    """
    def _extract_group_number(value, default=0):
        match = re.search(r"\d+", str(value))
        if not match:
            return default
        return int(match.group(0))

    Constants.prikljucna_moc_Ken = float(prikljucna_moc)
    Constants.uporabniska_skupina_Ken = _extract_group_number(ken_user_group, default=0)
    Constants.ove_spte_skupina_Ken = _extract_group_number(ken_ove_spte_group, default=1)
    Constants.ove_spte_znizani_Ken = bool(ken_ove_spte_znizani)

    Constants.data_scaler = data_scale
    Constants.velikost_HEE = velikost_baterije
    Constants.BHEE_BACKUP_RESERVE_KWH = float(backup_reserve_kwh)
    Constants.moc_HEE = moc_baterije
    Constants.grid_charging_HEE = grid_to_HEE
    Constants.peak_shave_status = hybrid_peak_sh
    Constants.peak_shave_power = peak_shaving_power
    Constants.velikost_SE = velikost_se
    Constants.prikljucna_moc_Ken = prikljucna_moc
    Constants.obracunska_moc = prikljucna_moc
    Constants.ove_spte_skupina_Ken = int(str(ken_ove_spte_group).split()[-1])
    Constants.ove_spte_znizani_Ken = bool(ken_ove_spte_znizani)

    Constants.cb_1_power = cb_1_power
    Constants.cb_2_power = cb_2_power
    Constants.cb_3_power = cb_3_power
    Constants.cb_4_power = cb_4_power
    Constants.cb_5_power = cb_5_power

    Constants.cb_1_power_HSE = cb_1_power_HSE
    Constants.cb_2_power_HSE = cb_2_power_HSE
    Constants.cb_3_power_HSE = cb_3_power_HSE
    Constants.cb_4_power_HSE = cb_4_power_HSE
    Constants.cb_5_power_HSE = cb_5_power_HSE

    Constants.cb_1_power_Dyn = cb_1_power_Dyn
    Constants.cb_2_power_Dyn = cb_2_power_Dyn
    Constants.cb_3_power_Dyn = cb_3_power_Dyn
    Constants.cb_4_power_Dyn = cb_4_power_Dyn
    Constants.cb_5_power_Dyn = cb_5_power_Dyn

    Constants.cb_1_power_Fix = cb_1_power_Fix
    Constants.cb_2_power_Fix = cb_2_power_Fix
    Constants.cb_3_power_Fix = cb_3_power_Fix
    Constants.cb_4_power_Fix = cb_4_power_Fix
    Constants.cb_5_power_Fix = cb_5_power_Fix

    Constants.vt_price = visoka_T_cena
    Constants.mt_price = mala_T_cena
    Constants.et_price = enotna_T_cena
    Constants.net_metering_price = hse_nakup_cena
    Constants.net_metering_odkup = hse_odkup_cena
    Constants.fixed_price = fixed_nakup_cena
    Constants.fixed_odkup = fixed_odkup_cena
    Constants.spot_surcharge_eur_mwh = float(flex_fee_cena) * 1000.0

    Constants.limita_oddaja = float(omejitve_oddaje)
    Constants.limita_prevzem = float(omejitve_prevzema)

    try:
        Constants.uporabniska_skupina_Ken = extract_user_group_index(ken_user_group, {0, 1, 2, 3})
        legacy_user_group_index = extract_user_group_index(user_group, {0, 1, 2, 3})
    except ValueError:
        raise

    if legacy_user_group_index == 0:
        Constants.cb_1_power_price = Constants.cb_1_power_price_UO0
        Constants.cb_2_power_price = Constants.cb_2_power_price_UO0
        Constants.cb_3_power_price = Constants.cb_3_power_price_UO0
        Constants.cb_4_power_price = Constants.cb_4_power_price_UO0
        Constants.cb_5_power_price = Constants.cb_5_power_price_UO0

        Constants.cb_1_energy_price = Constants.cb_1_energy_price_UO0
        Constants.cb_2_energy_price = Constants.cb_2_energy_price_UO0
        Constants.cb_3_energy_price = Constants.cb_3_energy_price_UO0
        Constants.cb_4_energy_price = Constants.cb_4_energy_price_UO0
        Constants.cb_5_energy_price = Constants.cb_5_energy_price_UO0
    elif legacy_user_group_index in {1, 2, 3}:
        Constants.cb_1_power_price = Constants.cb_1_power_price_UO1
        Constants.cb_2_power_price = Constants.cb_2_power_price_UO1
        Constants.cb_3_power_price = Constants.cb_3_power_price_UO1
        Constants.cb_4_power_price = Constants.cb_4_power_price_UO1
        Constants.cb_5_power_price = Constants.cb_5_power_price_UO1

        Constants.cb_1_energy_price = Constants.cb_1_energy_price_UO1
        Constants.cb_2_energy_price = Constants.cb_2_energy_price_UO1
        Constants.cb_3_energy_price = Constants.cb_3_energy_price_UO1
        Constants.cb_4_energy_price = Constants.cb_4_energy_price_UO1
        Constants.cb_5_energy_price = Constants.cb_5_energy_price_UO1
    else:
        raise ValueError(f"Invalid user group: {user_group}")



@lru_cache(maxsize=8)
def _prepare_processed_base_for_investment_cached(
    user_csv_path,
    SE_csv_path,
    data_type,
    heat_pump_power,
    ev_annual_km,
    data_scale,
    user_group_cache_key,
    ken_user_group_cache_key,
    imported_ev_profile=None,
):
    """
    Težki del investicijskega zagona: branje CSV, združevanje profila,
    priprava časovnih stolpcev in BSP cen.

    Namenoma NE upošteva se_scale_factor, ker se SE pri kandidatih samo linearno
    skalira iz iste osnovne tabele. Tako se podatki preberejo enkrat, kandidati pa
    delajo samo kopijo DataFrame-a in spremenijo SE proizvodnjo.
    """
    csv_loader = CSVLoader()
    csv_loader.load_profile_csv()

    Constants.USER_DATA_PATH = user_csv_path
    if data_type == "MojElektro":
        csv_loader.load_user_csv()
    elif data_type == "OneSpace":
        csv_loader.load_onespace_csv()
    else:
        raise ValueError(f"Invalid data type: {data_type}")

    csv_loader.scale_heat_pump_column(heat_pump_power)
    csv_loader.scale_ev_charging_column(ev_annual_km, imported_ev_profile)

    Constants.SE_FILE_PATH = SE_csv_path
    csv_loader.load_SE_data()

    concatenated_data = csv_loader.concatenate_data()
    if concatenated_data is None:
        raise ValueError("Concatenation failed.")

    concatenated_data = _apply_additional_loads(concatenated_data)

    entsoe_prices = Entsoe(csv_loader)
    entsoe_prices.datetime_start_end()
    entsoe_prices.get_BSP_prices()

    data_processor = DataProcessor(combined_data=concatenated_data)
    data_processor.add_day_of_week()
    data_processor.add_hour_column()
    data_processor.add_day_type_column()
    data_processor.add_tariff_column()

    spot_prices = prepare_spot_price_series(entsoe_prices)
    data_processor.data = attach_spot_price_column(
        data_processor.data,
        spot_prices,
    )

    return data_processor.data.copy(), entsoe_prices


def _prepare_processed_data_for_investment(
    user_csv_path,
    SE_csv_path,
    data_type,
    heat_pump_power,
    ev_annual_km,
    data_scale,
    user_group,
    ken_user_group,
    se_scale_factor,
    imported_ev_profile=None,
):
    base_data, entsoe_prices = _prepare_processed_base_for_investment_cached(
        user_csv_path,
        SE_csv_path,
        data_type,
        float(heat_pump_power),
        float(ev_annual_km),
        float(data_scale),
        str(user_group),
        str(ken_user_group),
        imported_ev_profile=imported_ev_profile,
    )

    processed_data = base_data.copy()

    if "SE proizvodnja" in processed_data.columns:
        original_se_generation = pd.to_numeric(
            processed_data["SE proizvodnja"],
            errors="coerce"
        ).fillna(0.0)
        processed_data["Obstoječa SE proizvodnja"] = original_se_generation
        processed_data["SE proizvodnja"] = original_se_generation * se_scale_factor

    return processed_data, entsoe_prices


def main_investment_candidate(
    scenario_key,
    user_csv_path,
    SE_csv_path,
    data_type,
    user_group,
    ken_user_group,
    ken_ove_spte_group,
    ken_ove_spte_znizani,
    heat_pump_power,
    ev_annual_km,
    velikost_se,
    velikost_baterije,
    moc_baterije,
    grid_to_HEE,
    hybrid_peak_sh,
    peak_shaving_power,
    prikljucna_moc,
    data_scale,
    cb_1_power,
    cb_2_power,
    cb_3_power,
    cb_4_power,
    cb_5_power,
    cb_1_power_HSE,
    cb_2_power_HSE,
    cb_3_power_HSE,
    cb_4_power_HSE,
    cb_5_power_HSE,
    cb_1_power_Dyn,
    cb_2_power_Dyn,
    cb_3_power_Dyn,
    cb_4_power_Dyn,
    cb_5_power_Dyn,
    cb_1_power_Fix,
    cb_2_power_Fix,
    cb_3_power_Fix,
    cb_4_power_Fix,
    cb_5_power_Fix,
    manual_base_powers,
    manual_hse_powers,
    manual_dyn_powers,
    manual_fix_powers,
    visoka_T_cena,
    mala_T_cena,
    hse_nakup_cena,
    hse_odkup_cena,
    fixed_nakup_cena,
    fixed_odkup_cena,
    enotna_T_cena,
    flex_fee_cena,
    omejitve_oddaje,
    omejitve_prevzema,
    energy_contract: EnergyContract,
    reconstruct_gross_consumption=False,
    se_scale_factor=1.0,
    scenario_baseline_csv_path=None,
    backup_reserve_kwh=0.0,
    imported_ev_profile=None,
):
    """
    Hitri zagon za investicijsko priporočilo.

    Vrne enako obliko slovarja, ki jo potrebuje investment_optimizer.py,
    vendar izračuna samo izbrani scenarij:
    - hse: samo ECE Net-Met + Ken omrežninska tabela,
    - fixed: samo zmanjšanje prevzema + Ken omrežninska tabela,
    - dynamic: samo dinamično upravljanje + Ken omrežninska tabela.
    """
    if scenario_key not in {"hse", "fixed", "dynamic"}:
        raise ValueError("Neznan investicijski scenarij.")

    validate_contract(energy_contract)

    _configure_runtime_constants_for_investment(
        user_group,
        ken_user_group,
        ken_ove_spte_group,
        ken_ove_spte_znizani,
        velikost_se,
        velikost_baterije,
        moc_baterije,
        grid_to_HEE,
        hybrid_peak_sh,
        peak_shaving_power,
        prikljucna_moc,
        data_scale,
        cb_1_power,
        cb_2_power,
        cb_3_power,
        cb_4_power,
        cb_5_power,
        cb_1_power_HSE,
        cb_2_power_HSE,
        cb_3_power_HSE,
        cb_4_power_HSE,
        cb_5_power_HSE,
        cb_1_power_Dyn,
        cb_2_power_Dyn,
        cb_3_power_Dyn,
        cb_4_power_Dyn,
        cb_5_power_Dyn,
        cb_1_power_Fix,
        cb_2_power_Fix,
        cb_3_power_Fix,
        cb_4_power_Fix,
        cb_5_power_Fix,
        visoka_T_cena,
        mala_T_cena,
        hse_nakup_cena,
        hse_odkup_cena,
        fixed_nakup_cena,
        fixed_odkup_cena,
        enotna_T_cena,
        flex_fee_cena,
        omejitve_oddaje,
        omejitve_prevzema,
        backup_reserve_kwh,
    )

    effective_scenario_user_path = scenario_baseline_csv_path or user_csv_path
    processed_data, entsoe_prices = _prepare_processed_data_for_investment(
        effective_scenario_user_path,
        SE_csv_path,
        data_type,
        heat_pump_power,
        ev_annual_km,
        data_scale,
        user_group,
        ken_user_group,
        se_scale_factor,
        imported_ev_profile=imported_ev_profile,
    )

    _, processed_data, _ = _prepare_simulation_data_for_gross_reconstruction(
        processed_data,
        reconstruct_gross_consumption=(
            reconstruct_gross_consumption and not bool(scenario_baseline_csv_path)
        ),
    )

    # Pomembno: Dynamic in Fixed model ne smeta delati direktno na surovem profilu.
    # V polnem main() se pred njima vedno izvede HSENetMetering.calculate_net_energy_consumption(),
    # ki pripravi stolpca "Simulacija Energija A+" in "Simulacija Energija A-".
    # Brez tega fast investicijski zagon napačno nastavi Simulacija Energija A+ na 0,
    # kar povzroči nerealno velike prihranke.
    hse_preprocessor = HSENetMetering(processed_data)
    hse_preprocessor.calculate_net_energy_consumption()

    if scenario_key == "hse":
        hse_data, _ = hse_preprocessor.simulate_battery_storage(entsoe_prices)
        if not manual_hse_powers:
            inherit_current_agreed_powers("HSE")
        power_table = hse_preprocessor.generate_simulation_power_table_Ken()
        result_data = hse_preprocessor.data.copy()
        if "From Grid" not in result_data.columns and "Simulacija Energija A+" in result_data.columns:
            result_data["From Grid"] = pd.to_numeric(
                result_data["Simulacija Energija A+"], errors="coerce"
            ).fillna(0.0)
        if "To Grid" not in result_data.columns and "Simulacija Energija A-" in result_data.columns:
            result_data["To Grid"] = pd.to_numeric(
                result_data["Simulacija Energija A-"], errors="coerce"
            ).fillna(0.0)
        return {
            "results": {
                "Omrežnina HSE_net_metering": power_table.map(
                    lambda x: round(x, 2) if isinstance(x, float) else x
                ),
            },
            "fixed_data": pd.DataFrame(),
            "dynamic_data": pd.DataFrame(),
            "HSE_data": result_data,
        }

    processed_data = hse_preprocessor.data.copy()

    # V investicijskem kandidatu so cb_1..cb_5 že današnje dogovorjene moči,
    # podane iz aktivne simulacije. Ne ocenjujemo jih ponovno iz scenarijskega
    # profila, ker bi s tem vsak kandidat dobil drugo "stanje pred optimizacijo".

    if scenario_key == "dynamic":
        if not manual_dyn_powers:
            inherit_current_agreed_powers("Dyn")
        dynamic_simulation = Dynamic(processed_data, contract=energy_contract)
        dynamic_simulation.simulate_dynamic_battery(entsoe_prices)
        dynamic_simulation._ensure_dynamic_totals()

        dynamic_simulation.calculate_et_energija(entsoe_prices)
        dynamic_power_table_Ken = dynamic_simulation.generate_dynamic_simulation_power_table_Ken()
        dynamic_simulation._ensure_dynamic_totals()

        dynamic_data = dynamic_simulation.data.copy()
        dynamic_data["From Grid"] = dynamic_data["Total Energija A+"]
        dynamic_data["To Grid"] = dynamic_data["Total Energija A-"]

        return {
            "results": {
                "Omrežnina dinamični cenik": dynamic_power_table_Ken.map(
                    lambda x: round(x, 2) if isinstance(x, float) else x
                ),
            },
            "fixed_data": pd.DataFrame(),
            "dynamic_data": dynamic_data,
            "HSE_data": pd.DataFrame(),
        }

    if not manual_fix_powers:
        inherit_current_agreed_powers("Fix")
    fixed_simulation = Fixed(processed_data, contract=energy_contract)
    fixed_simulation.simulate_fixed_battery()

    if not manual_fix_powers:
        fixed_simulation.data["Total Energija A+"] = (
            pd.to_numeric(fixed_simulation.data["Simulacija Energija A+"], errors="coerce").fillna(0.0)
            - pd.to_numeric(fixed_simulation.data["Covered by Battery"], errors="coerce").fillna(0.0)
        ).clip(lower=0.0)

    fixed_power_table_Ken = fixed_simulation.generate_fixed_simulation_power_table_Ken()
    fixed_data = fixed_simulation.data.copy()

    if "Total Energija A+" not in fixed_data.columns:
        fixed_data["Total Energija A+"] = (
            pd.to_numeric(fixed_data["Simulacija Energija A+"], errors="coerce").fillna(0.0)
            - pd.to_numeric(fixed_data["Covered by Battery"], errors="coerce").fillna(0.0)
        ).clip(lower=0.0)

    if "Total Energija A-" not in fixed_data.columns and "Simulacija Energija A-" in fixed_data.columns:
        fixed_data["Total Energija A-"] = pd.to_numeric(
            fixed_data["Simulacija Energija A-"],
            errors="coerce",
        ).fillna(0.0)

    fixed_data["From Grid"] = fixed_data["Total Energija A+"]
    if "Total Energija A-" in fixed_data.columns:
        fixed_data["To Grid"] = fixed_data["Total Energija A-"]

    return {
        "results": {
            "Omrežnina fiksni cenik": fixed_power_table_Ken.map(
                lambda x: round(x, 2) if isinstance(x, float) else x
            ),
        },
        "fixed_data": fixed_data,
        "dynamic_data": pd.DataFrame(),
        "HSE_data": pd.DataFrame(),
    }
