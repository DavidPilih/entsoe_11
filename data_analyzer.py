#data_analyzer.py

import pandas as pd
import numpy as np
import logging
import os
import importlib.util
from constants import Constants
from spot_pricing import spot_contract_interval_costs
from contract_pricing import EnergyContract, calculate_contract_interval_costs

_OMREZNINA_EXE_MODULE = None


def _load_omreznina_exe_module():
    global _OMREZNINA_EXE_MODULE

    if _OMREZNINA_EXE_MODULE is not None:
        return _OMREZNINA_EXE_MODULE

    project_dir = os.path.dirname(os.path.abspath(__file__))
    candidate_paths = [
        os.path.join(os.path.dirname(project_dir), "Omreznina_app", "omreznina_exe.py"),
        os.path.join(project_dir, "omreznina_exe.py"),
    ]
    omreznina_exe_path = next(
        (path for path in candidate_paths if os.path.exists(path)),
        None,
    )

    if omreznina_exe_path is None:
        raise FileNotFoundError(
            "omreznina_exe.py ni bil najden. Preverjene poti: "
            + ", ".join(candidate_paths)
        )

    spec = importlib.util.spec_from_file_location("omreznina_exe_backend", omreznina_exe_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load omreznina_exe.py from {omreznina_exe_path}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _OMREZNINA_EXE_MODULE = module
    return module


def _get_tarifa_moc_za_mesec_safe(omreznina_exe, year, month, user_group):
    """For 2027, missing tariffs are fatal; never fall back to another period."""
    return omreznina_exe.tarifa_moc_za_mesec(int(year), int(month), int(user_group))


def _prepare_ken_dataframe(source_df, energy_column):
    omreznina_exe = _load_omreznina_exe_module()

    df = source_df.copy()
    datetime_col = next(
        (
            col for col in df.columns
            if isinstance(col, str) and 'asovna' in col and 'zna' in col.lower()
        ),
        None
    )
    if datetime_col is None:
        raise KeyError("No time-column variant matching 'Časovna značka' was found.")

    df[datetime_col] = pd.to_datetime(df[datetime_col], errors='coerce')
    df[energy_column] = pd.to_numeric(df[energy_column], errors='coerce').fillna(0)
    df = df.dropna(subset=[datetime_col])

    df_ken = df[[datetime_col, energy_column]].copy()
    df_ken['datetime'] = df_ken[datetime_col]
    df_ken['Energija A+'] = df_ken[energy_column]
    df_ken['Value'] = df_ken[energy_column] * 4
    df_ken = omreznina_exe.premakni_leto_meritev(df_ken, int(Constants.ken_optimizacijsko_leto))
    df_ken = omreznina_exe.dodaj_bloke(df_ken)
    return df_ken

FIXED_BLOCK_MONTH_COUNTS = {
    "1": 4,
    "2": 4,
    "3": 12,
    "4": 12,
    "5": 8,
}


def _apply_fixed_block_month_counts(power_table):
    table = power_table.copy()

    if "Časovni blok" not in table.columns:
        return table

    if "Število mesecev" not in table.columns:
        return table

    if int(Constants.ken_optimizacijsko_leto) >= 2027:
        return table
    for idx, row in table.iterrows():
        block = str(row["Časovni blok"]).strip()

        if block in FIXED_BLOCK_MONTH_COUNTS:
            table.at[idx, "Število mesecev"] = FIXED_BLOCK_MONTH_COUNTS[block]
        elif block.lower() in ["skupno", "skupaj", "total"]:
            table.at[idx, "Število mesecev"] = ""

    return table

def _normalize_ken_power_table_columns(power_table):
    expected_columns = [
        "Časovni blok",
        "Število mesecev",
        "Tarifna postavka za moč [€/kW/mesec]",
        "Dogovorjena moč",
        "Največja dosežena moč",
        "Presežena moč",
        "Strošek za dogovorjeno moč",
        "Strošek za preseženo moč",
        "Strošek za prevzeto energijo",
        "Strošek za OVE+SPTE",
        "Skupni stroški",
    ]

    if len(power_table.columns) == len(expected_columns):
        power_table = power_table.copy()
        power_table.columns = expected_columns
        power_table = _apply_fixed_block_month_counts(power_table)
        return power_table

    return power_table


def build_ken_power_table(source_df, energy_column, agreed_powers):
    omreznina_exe = _load_omreznina_exe_module()

    df = source_df.copy()
    datetime_col = next(
        (
            col for col in df.columns
            if isinstance(col, str) and 'asovna' in col and 'zna' in col.lower()
        ),
        None
    )
    if datetime_col is None:
        raise KeyError("No time-column variant matching 'Časovna značka' was found.")

    df[datetime_col] = pd.to_datetime(df[datetime_col], errors='coerce')
    df[energy_column] = pd.to_numeric(df[energy_column], errors='coerce').fillna(0)
    df = df.dropna(subset=[datetime_col])

    df_ken = df[[datetime_col, energy_column]].copy()
    df_ken['datetime'] = df_ken[datetime_col]
    df_ken['Energija A+'] = df_ken[energy_column]
    df_ken['Value'] = df_ken[energy_column] * 4
    df_ken = omreznina_exe.dodaj_bloke(df_ken)
    df_ken = _prepare_ken_dataframe(source_df, energy_column)

    blok_labels = ['1', '2', '3', '4', '5']
    Ppr_kw = float(Constants.prikljucna_moc_Ken)
    user_group = int(Constants.uporabniska_skupina_Ken)
    minimal_power = float(omreznina_exe.minimalna_moc_3f(Ppr_kw, int(Constants.ken_optimizacijsko_leto)))

    agreed_powers_ken = {
        1: max(float(agreed_powers[0]), minimal_power),
        2: max(float(agreed_powers[1]), minimal_power),
        3: max(float(agreed_powers[2]), minimal_power),
        4: max(float(agreed_powers[3]), minimal_power),
        5: max(float(agreed_powers[4]), minimal_power),
    }
    energy_prices = {
        1: float(Constants.cb_1_energy_price),
        2: float(Constants.cb_2_energy_price),
        3: float(Constants.cb_3_energy_price),
        4: float(Constants.cb_4_energy_price),
        5: float(Constants.cb_5_energy_price),
    }

    block_totals = {
        blok: {
            'months_count': 0,
            'tariff_sum': 0.0,
            'max_power': 0.0,
            'exceeded_power': 0.0,
            'agreed_power_cost': 0.0,
            'exceeded_power_cost': 0.0,
        }
        for blok in range(1, 6)
    }

    for (year, month), month_df in df_ken.groupby(['year', 'month'], sort=True):
        monthly_tariffs = _get_tarifa_moc_za_mesec_safe(
            omreznina_exe,
            int(year),
            int(month),
            user_group,
        )
        monthly_factor_ex = float(omreznina_exe.faktor_ex(int(year)))

        for blok, blok_month_df in month_df.groupby('blok', sort=True):
            blok = int(blok)
            agreed_power = agreed_powers_ken[blok]
            values = blok_month_df['Value'].to_numpy(dtype=float)
            monthly_tariff = float(monthly_tariffs[blok])
            max_power = float(blok_month_df['Value'].max()) if not blok_month_df.empty else 0.0
            exceeded_power = float(omreznina_exe.penal_kw(values, agreed_power, Ppr_kw))

            block_totals[blok]['months_count'] += 1
            block_totals[blok]['tariff_sum'] += monthly_tariff
            block_totals[blok]['max_power'] = max(block_totals[blok]['max_power'], max_power)
            block_totals[blok]['exceeded_power'] += exceeded_power
            block_totals[blok]['agreed_power_cost'] += agreed_power * monthly_tariff
            block_totals[blok]['exceeded_power_cost'] += exceeded_power * monthly_tariff * monthly_factor_ex

    energy_by_block = (
        df_ken.groupby('blok')['Energija A+']
        .sum()
        .reindex(range(1, 6), fill_value=0.0)
    )

    power_table_Ken = pd.DataFrame([
        {
            'Časovni blok': blok_label,
            'Število mesecev': block_totals[blok]['months_count'],
            'Tarifna postavka za moč [€/kW/mesec]': (
                block_totals[blok]['tariff_sum'] / block_totals[blok]['months_count']
                if block_totals[blok]['months_count'] > 0 else 0.0
            ),
            'Dogovorjena moč': agreed_powers_ken[blok],
            'Največja dosežena moč': block_totals[blok]['max_power'],
            'Presežena moč': block_totals[blok]['exceeded_power'],
            'Strošek za dogovorjeno moč': block_totals[blok]['agreed_power_cost'],
            'Strošek za preseženo moč': block_totals[blok]['exceeded_power_cost'],
            'Strošek za prevzeto energijo': float(energy_by_block.loc[blok]) * energy_prices[blok],
            'Strošek za OVE+SPTE': block_totals[blok]['ove_spte_cost'],
            'Skupni stroški': (
                block_totals[blok]['agreed_power_cost']
                + block_totals[blok]['exceeded_power_cost']
                + float(energy_by_block.loc[blok]) * energy_prices[blok]
                + block_totals[blok]['ove_spte_cost']
            ),
        }
        for blok_label in blok_labels
        for blok in [int(blok_label)]
    ])

    power_table_Ken.loc['Skupno'] = [
        'Skupno', '', '', '', '', '',
        power_table_Ken['Strošek za dogovorjeno moč'].sum(),
        power_table_Ken['Strošek za preseženo moč'].sum(),
        power_table_Ken['Strošek za prevzeto energijo'].sum(),
        power_table_Ken['Strošek za OVE+SPTE'].sum(),
        power_table_Ken['Skupni stroški'].sum(),
    ]

    return _normalize_ken_power_table_columns(power_table_Ken)


def build_ken_power_table(source_df, energy_column, agreed_powers):
    omreznina_exe = _load_omreznina_exe_module()
    df_ken = _prepare_ken_dataframe(source_df, energy_column)

    blok_labels = ['1', '2', '3', '4', '5']
    Ppr_kw = float(Constants.prikljucna_moc_Ken)
    user_group = int(Constants.uporabniska_skupina_Ken)
    minimal_power = float(omreznina_exe.minimalna_moc_3f(Ppr_kw, int(Constants.ken_optimizacijsko_leto)))

    agreed_powers_ken = {
        1: max(float(agreed_powers[0]), minimal_power),
        2: max(float(agreed_powers[1]), minimal_power),
        3: max(float(agreed_powers[2]), minimal_power),
        4: max(float(agreed_powers[3]), minimal_power),
        5: max(float(agreed_powers[4]), minimal_power),
    }
    energy_prices = {
        1: float(Constants.cb_1_energy_price),
        2: float(Constants.cb_2_energy_price),
        3: float(Constants.cb_3_energy_price),
        4: float(Constants.cb_4_energy_price),
        5: float(Constants.cb_5_energy_price),
    }
    ove_spte_group = int(Constants.ove_spte_skupina_Ken)
    ove_spte_znizani = bool(Constants.ove_spte_znizani_Ken)

    block_totals = {
        blok: {
            'months_count': 0,
            'tariff_sum': 0.0,
            'max_power': 0.0,
            'exceeded_power': 0.0,
            'agreed_power_cost': 0.0,
            'exceeded_power_cost': 0.0,
            'ove_spte_cost': 0.0,
        }
        for blok in range(1, 6)
    }

    for (year, month), month_df in df_ken.groupby(['year', 'month'], sort=True):
        monthly_tariffs = _get_tarifa_moc_za_mesec_safe(
            omreznina_exe,
            int(year),
            int(month),
            user_group,
        )
        monthly_factor_ex = float(omreznina_exe.faktor_ex(int(year)))
        ove_spte_block = int(omreznina_exe.ove_blok_za_mesec(int(month)))
        monthly_ove_spte_tariff = (0.0 if int(year) >= 2027 else float(
            omreznina_exe.doloci_ove_tarifo(ove_spte_group, ove_spte_znizani)
        ))
        active_blocks = sorted(int(blok) for blok in month_df['blok'].unique())
        schedule_oper_month = omreznina_exe.normaliziraj_schedule(
            {blok: agreed_powers_ken[blok] for blok in active_blocks},
            blocks=active_blocks,
            P_min_global=minimal_power,
            Ppr_kw=Ppr_kw,
        )

        df_by_block = {
            int(blok): blok_df.copy()
            for blok, blok_df in month_df.groupby('blok', sort=True)
        }
        block_cache = {
            blok: omreznina_exe.prepare_block_excess_cache(blok_df)
            for blok, blok_df in df_by_block.items()
        }
        block_meta = {
            blok: {
                "F_ex": monthly_factor_ex,
                "T_C": float(monthly_tariffs[blok]),
            }
            for blok in active_blocks
        }
        month_costs = omreznina_exe.izracun_operater_mesec(
            month_df,
            schedule_oper_month,
            monthly_tariffs,
            df_by_block,
            block_cache,
            block_meta,
            Ppr_kw=Ppr_kw,
            obracunaj_penal=True,
        )

        if ove_spte_block in schedule_oper_month:
            block_totals[ove_spte_block]['ove_spte_cost'] += (
                schedule_oper_month[ove_spte_block] * monthly_ove_spte_tariff
            )

        for blok, blok_month_df in df_by_block.items():
            monthly_tariff = float(monthly_tariffs[blok])
            max_power = float(blok_month_df['Value'].max()) if not blok_month_df.empty else 0.0
            agreed_power = float(schedule_oper_month[blok])
            exceeded_power = float(
                omreznina_exe.penal_kw(
                    blok_month_df['Value'].to_numpy(dtype=float),
                    agreed_power,
                    Ppr_kw,
                )
            )
            month_cost_row = month_costs.loc[month_costs['blok'] == blok].iloc[0]

            block_totals[blok]['months_count'] += 1
            block_totals[blok]['tariff_sum'] += monthly_tariff
            block_totals[blok]['max_power'] = max(block_totals[blok]['max_power'], max_power)
            block_totals[blok]['exceeded_power'] += exceeded_power
            block_totals[blok]['agreed_power_cost'] += float(month_cost_row['cost_moc_oper'])
            block_totals[blok]['exceeded_power_cost'] += float(month_cost_row['cost_penal_oper'])

    energy_by_block = (
        df_ken.groupby('blok')['Energija A+']
        .sum()
        .reindex(range(1, 6), fill_value=0.0)
    )

    power_table_Ken = pd.DataFrame([
        {
            'ÄŚasovni blok': blok_label,
            'Ĺ tevilo mesecev': block_totals[blok]['months_count'],
            'Tarifna postavka za moc [â‚¬/kW/mesec]': (
                block_totals[blok]['tariff_sum'] / block_totals[blok]['months_count']
                if block_totals[blok]['months_count'] > 0 else 0.0
            ),
            'Dogovorjena moč': agreed_powers_ken[blok],
            'Največja dosežena moč': block_totals[blok]['max_power'],
            'Presežena moč': block_totals[blok]['exceeded_power'],
            'Strošek za dogovorjeno moč': block_totals[blok]['agreed_power_cost'],
            'Strošek za preseženo moč': block_totals[blok]['exceeded_power_cost'],
            'Strošek za prevzeto energijo': float(energy_by_block.loc[blok]) * energy_prices[blok],
            'Strošek za OVE+SPTE': block_totals[blok]['ove_spte_cost'],
            'Skupni stroĹˇki': (
                block_totals[blok]['agreed_power_cost']
                + block_totals[blok]['exceeded_power_cost']
                + float(energy_by_block.loc[blok]) * energy_prices[blok]
                + block_totals[blok]['ove_spte_cost']
            ),
        }
        for blok_label in blok_labels
        for blok in [int(blok_label)]
    ])

    power_table_Ken.loc['Skupno'] = [
        'Skupno', '', '', '', '', '',
        power_table_Ken['Strošek za dogovorjeno moč'].sum(),
        power_table_Ken['Strošek za preseženo moč'].sum(),
        power_table_Ken['Strošek za prevzeto energijo'].sum(),
        power_table_Ken['Strošek za OVE+SPTE'].sum(),
        power_table_Ken['Skupni stroĹˇki'].sum(),
    ]

    return _normalize_ken_power_table_columns(power_table_Ken)

def build_ken_optimized_power_table(
    source_df,
    energy_column,
    agreed_powers,
    coarse_step=50.0,
    fine_step=10.0,
    passes=2,
    reserve_factor=1.0,
):
    """
    Optimizira dogovorjene moči po mesecih z uporabo omreznina_exe.optimiziraj_mesec_global.

    Vrne letno povzetkovno tabelo v enaki obliki kot build_ken_power_table.
    Stolpec 'Dogovorjena moč' v tej tabeli pomeni povprečno optimizirano dogovorjeno moč
    po mesecih za posamezen časovni blok.
    """
    omreznina_exe = _load_omreznina_exe_module()
    df_ken = _prepare_ken_dataframe(source_df, energy_column)

    blok_labels = ["1", "2", "3", "4", "5"]

    Ppr_kw = float(Constants.prikljucna_moc_Ken)
    user_group = int(Constants.uporabniska_skupina_Ken)
    minimal_power = float(omreznina_exe.minimalna_moc_3f(Ppr_kw, int(Constants.ken_optimizacijsko_leto)))

    agreed_powers_ken = {
        1: max(float(agreed_powers[0]), minimal_power),
        2: max(float(agreed_powers[1]), minimal_power),
        3: max(float(agreed_powers[2]), minimal_power),
        4: max(float(agreed_powers[3]), minimal_power),
        5: max(float(agreed_powers[4]), minimal_power),
    }

    energy_prices = {
        1: float(Constants.cb_1_energy_price),
        2: float(Constants.cb_2_energy_price),
        3: float(Constants.cb_3_energy_price),
        4: float(Constants.cb_4_energy_price),
        5: float(Constants.cb_5_energy_price),
    }

    ove_spte_group = int(Constants.ove_spte_skupina_Ken)
    ove_spte_znizani = bool(Constants.ove_spte_znizani_Ken)

    block_totals = {
        blok: {
            "months_count": 0,
            "tariff_sum": 0.0,
            "optimized_power_sum": 0.0,
            "max_power": 0.0,
            "exceeded_power": 0.0,
            "agreed_power_cost": 0.0,
            "exceeded_power_cost": 0.0,
            "ove_spte_cost": 0.0,
        }
        for blok in range(1, 6)
    }
    monthly_schedule_records = []

    for (year, month), month_df in df_ken.groupby(["year", "month"], sort=True):
        monthly_tariffs = _get_tarifa_moc_za_mesec_safe(
            omreznina_exe,
            int(year),
            int(month),
            user_group,
        )

        monthly_factor_ex = float(omreznina_exe.faktor_ex(int(year)))

        ove_spte_block = int(omreznina_exe.ove_blok_za_mesec(int(month)))
        monthly_ove_spte_tariff = (
            0.0 if int(year) >= 2027 else float(
                omreznina_exe.doloci_ove_tarifo(
                    ove_spte_group, ove_spte_znizani,
                )
            )
        )

        active_blocks = sorted(int(blok) for blok in month_df["blok"].unique())

        if not active_blocks:
            continue

        schedule_start = omreznina_exe.normaliziraj_schedule(
            {blok: agreed_powers_ken[blok] for blok in active_blocks},
            blocks=active_blocks,
            P_min_global=minimal_power,
            Ppr_kw=Ppr_kw,
        )

        opt_df, _ = omreznina_exe.optimiziraj_mesec_global(
            month_df,
            schedule_start,
            minimal_power,
            monthly_tariffs,
            Ppr_kw,
            ove_spte_group,
            ove_spte_znizani,
            coarse_step=coarse_step,
            fine_step=fine_step,
            passes=passes,
        )

        optimized_schedule = {
            int(row["blok"]): float(row["P_opt_kW"])
            for _, row in opt_df.iterrows()
        }

        optimized_schedule = omreznina_exe.normaliziraj_schedule(
            optimized_schedule,
            blocks=active_blocks,
            P_min_global=minimal_power,
            Ppr_kw=Ppr_kw,
        )

        # Dodaj 10 % varnostne rezerve samo na ČB1 in ČB2.
        # ČB3, ČB4 in ČB5 ostanejo na optimizirani vrednosti.
        if int(year) < 2027:
            optimized_schedule = {
                blok: power * reserve_factor if blok in [1, 2] else power
                for blok, power in optimized_schedule.items()
            }

        # Ponovno normaliziraj, da ostanejo upoštevane omejitve:
        # minimalna moč, monotoničnost blokov in priključna moč.
        optimized_schedule = omreznina_exe.normaliziraj_schedule(
            optimized_schedule,
            blocks=active_blocks,
            P_min_global=minimal_power,
            Ppr_kw=Ppr_kw,
        )

        # V letu 2027 je izhodiscni razpored dopustna alternativa.
        # Preveri oba z istimi 15-min meritvami, tarifami in faktorjem presezkov.
        # Ce optimizer vrne drazjo moc, obdrzi izhodisce. Energijski del se ne spremeni.
        if int(year) >= 2027:
            def _monthly_power_cost(schedule):
                return sum(
                    float(monthly_tariffs[int(b)]) * (
                        float(schedule[int(b)])
                        + monthly_factor_ex * float(omreznina_exe.penal_kw(
                            group['Value'].to_numpy(dtype=float),
                            float(schedule[int(b)]), Ppr_kw,
                        ))
                    )
                    for b, group in month_df.groupby('blok', sort=True)
                )
            initial_cost = _monthly_power_cost(schedule_start)
            optimized_cost = _monthly_power_cost(optimized_schedule)
            if optimized_cost > initial_cost + 1e-7:
                optimized_schedule = schedule_start.copy()

        # Shranimo dejanski mesečni schedule. Monotoničnost je zakonska
        # omejitev znotraj posameznega meseca; letna 5-vrstična tabela spodaj
        # prikazuje le povprečja po blokih, ki zaradi različnih aktivnih
        # sezon niso nujno medsebojno monotona.
        monthly_schedule_records.append({
            "Leto": int(year),
            "Mesec": int(month),
            **{
                f"ČB{blok} (kW)": (
                    float(optimized_schedule[blok])
                    if blok in optimized_schedule else None
                )
                for blok in range(1, 6)
            },
        })

        if ove_spte_block in optimized_schedule:
            block_totals[ove_spte_block]["ove_spte_cost"] += (
                optimized_schedule[ove_spte_block] * monthly_ove_spte_tariff
            )

        for blok, blok_month_df in month_df.groupby("blok", sort=True):
            blok = int(blok)

            optimized_power = float(optimized_schedule[blok])
            monthly_tariff = float(monthly_tariffs[blok])

            values = blok_month_df["Value"].to_numpy(dtype=float)

            max_power = float(blok_month_df["Value"].max()) if not blok_month_df.empty else 0.0

            exceeded_power = float(
                omreznina_exe.penal_kw(
                    values,
                    optimized_power,
                    Ppr_kw,
                )
            )

            block_totals[blok]["months_count"] += 1
            block_totals[blok]["tariff_sum"] += monthly_tariff
            block_totals[blok]["optimized_power_sum"] += optimized_power
            block_totals[blok]["max_power"] = max(
                block_totals[blok]["max_power"],
                max_power,
            )
            block_totals[blok]["exceeded_power"] += exceeded_power
            block_totals[blok]["agreed_power_cost"] += optimized_power * monthly_tariff
            block_totals[blok]["exceeded_power_cost"] += (
                exceeded_power * monthly_tariff * monthly_factor_ex
            )

    energy_by_block = (
        df_ken.groupby("blok")["Energija A+"]
        .sum()
        .reindex(range(1, 6), fill_value=0.0)
    )

    power_table = pd.DataFrame([
        {
            "Časovni blok": blok_label,
            "Število mesecev": block_totals[blok]["months_count"],
            "Tarifna postavka za moč [€/kW/mesec]": (
                block_totals[blok]["tariff_sum"] / block_totals[blok]["months_count"]
                if block_totals[blok]["months_count"] > 0 else 0.0
            ),
            "Dogovorjena moč": (
                block_totals[blok]["optimized_power_sum"] / block_totals[blok]["months_count"]
                if block_totals[blok]["months_count"] > 0 else agreed_powers_ken[blok]
            ),
            "Največja dosežena moč": block_totals[blok]["max_power"],
            "Presežena moč": block_totals[blok]["exceeded_power"],
            "Strošek za dogovorjeno moč": block_totals[blok]["agreed_power_cost"],
            "Strošek za preseženo moč": block_totals[blok]["exceeded_power_cost"],
            "Strošek za prevzeto energijo": float(energy_by_block.loc[blok]) * energy_prices[blok],
            "Strošek za OVE+SPTE": block_totals[blok]["ove_spte_cost"],
            "Skupni stroški": (
                block_totals[blok]["agreed_power_cost"]
                + block_totals[blok]["exceeded_power_cost"]
                + float(energy_by_block.loc[blok]) * energy_prices[blok]
                + block_totals[blok]["ove_spte_cost"]
            ),
        }
        for blok_label in blok_labels
        for blok in [int(blok_label)]
    ])

    power_table.loc["Skupno"] = [
        "Skupno",
        "",
        "",
        "",
        "",
        "",
        power_table["Strošek za dogovorjeno moč"].sum(),
        power_table["Strošek za preseženo moč"].sum(),
        power_table["Strošek za prevzeto energijo"].sum(),
        power_table["Strošek za OVE+SPTE"].sum(),
        power_table["Skupni stroški"].sum(),
    ]

    normalized_power_table = _normalize_ken_power_table_columns(power_table)
    normalized_power_table.attrs["monthly_optimized_schedules"] = pd.DataFrame(
        monthly_schedule_records
    )
    normalized_power_table.attrs["agreed_power_summary_is_monthly_average"] = True
    return normalized_power_table


class DataAnalyzer:

    """
    Performs various calculations and analyses on the processed data.
    """

    def __init__(self, data: pd.DataFrame, contract: EnergyContract = None):
        self.data = data
        self.contract = contract
        self._ensure_not_empty()

    def _contract_interval_costs(self, import_energy, export_energy):
        if self.contract is not None:
            return calculate_contract_interval_costs(
                dataframe=self.data,
                import_energy=import_energy,
                export_energy=export_energy,
                contract=self.contract,
            )
        return spot_contract_interval_costs(
            self.data,
            import_energy,
            export_energy,
            getattr(Constants, "spot_surcharge_eur_mwh", 0.0),
        )

    def _ensure_not_empty(self):
        """
        Ensures that the DataFrame is not empty before performing calculations.
        """
        if self.data is None or self.data.empty:
            raise ValueError("The DataFrame is empty. Ensure that the data is loaded and processed correctly.")


    def group_energy_by_tariff_and_month_with_costs(self):
        """
        Groups the energy consumption (Energija A+) by tariff (VT/MT) and by month.
        Also calculates the energy costs based on the tariffs and adds columns for 'Omreznina VT', 'Omreznina MT',
        'Trosarina II', 'Prispevek za energetsko učinkovitost', 'Prispevek OVE+SPTE', 'Prispevek DelOp', 
        'Fiksni del - pavsal', 'Obračunska moč', and 'Skupaj z davkom'.
        Summarizes it by adding totals per tariff and per month.
        Returns a DataFrame and exports it to an Excel file.
        Starts the table at cell B3 and adds headers in A1 and B2.
        """
        try:

            self.data['Energija A+'] = pd.to_numeric(self.data['Energija A+'], errors='coerce')


            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


            grouped_data_tariff = self.data.groupby(['tariff', 'month'])['Energija A+'].sum().unstack('tariff').fillna(0)


            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                        'August', 'September', 'October', 'November', 'December']
            grouped_data_tariff = grouped_data_tariff.reindex(month_order)


            grouped_data_tariff.columns = ['VT skupaj', 'MT skupaj']


            grouped_data_tariff.loc['Skupaj'] = grouped_data_tariff.sum()


            interval_costs = self._contract_interval_costs(
                self.data['Energija A+'],
                pd.Series(0.0, index=self.data.index),
            )
            cost_by_tariff = (
                pd.DataFrame({
                    'month': self.data['month'],
                    'tariff': self.data['tariff'],
                    'cost': interval_costs['Strošek prevzema [€]'],
                })
                .groupby(['month', 'tariff'])['cost']
                .sum()
                .unstack('tariff')
            )
            grouped_data_tariff['VT - energija €'] = (
                cost_by_tariff.get('VT', pd.Series(dtype=float))
                .reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff['MT - energija €'] = (
                cost_by_tariff.get('MT', pd.Series(dtype=float))
                .reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff.at['Skupaj', 'VT - energija €'] = (
                grouped_data_tariff.loc[month_order, 'VT - energija €'].sum()
            )
            grouped_data_tariff.at['Skupaj', 'MT - energija €'] = (
                grouped_data_tariff.loc[month_order, 'MT - energija €'].sum()
            )


            grouped_data_tariff['Omreznina VT'] = grouped_data_tariff['VT skupaj'] * Constants.vt_omreznina
            grouped_data_tariff['Omreznina MT'] = grouped_data_tariff['MT skupaj'] * Constants.mt_omreznina


            total_consumption = grouped_data_tariff['VT skupaj'] + grouped_data_tariff['MT skupaj']


            grouped_data_tariff['Trosarina II'] = total_consumption * Constants.trosarina
            grouped_data_tariff['Prispevek za energetsko učinkovitost'] = total_consumption * Constants.prispevek_EnU
            grouped_data_tariff['Prispevek OVE+SPTE'] = Constants.obracunska_moc * Constants.prispevek_OVE_SPTO


            grouped_data_tariff['Prispevek DelOp'] = total_consumption * Constants.prispevek_DelOp


            grouped_data_tariff['Fiksni del - pavšal'] = Constants.fix_del_vtmt


            grouped_data_tariff.at['Skupaj', 'Fiksni del - pavšal'] = grouped_data_tariff.loc[month_order, 'Fiksni del - pavšal'].sum()


            grouped_data_tariff['Obračunska moč'] = Constants.obracunska_moc * Constants.obracunska_moc_price
            grouped_data_tariff.at['Skupaj', 'Obračunska moč'] = grouped_data_tariff.loc[month_order, 'Obračunska moč'].sum()


            relevant_columns = ['VT - energija €', 'MT - energija €', 'Omreznina VT', 'Omreznina MT', 'Trosarina II', 
                                'Prispevek za energetsko učinkovitost', 'Prispevek OVE+SPTE',
                                'Prispevek DelOp', 'Fiksni del - pavšal', 'Obračunska moč']
            
            grouped_data_tariff.at['Skupaj', 'Prispevek OVE+SPTE'] = grouped_data_tariff['Prispevek OVE+SPTE'].sum()
            
            grouped_data_tariff['z DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1) * (1 + Constants.davek)
            grouped_data_tariff.at['Skupaj', 'z DDV'] = grouped_data_tariff.loc[month_order, 'z DDV'].sum()


            grouped_data_tariff['DDV'] = Constants.davek


            grouped_data_tariff['Skupaj brez DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1)

            grouped_data_tariff.index.name = "Podatki od dobavitelja"

            return grouped_data_tariff

        except Exception as e:
            logging.error(f"Failed to group data by tariff and month: {e}")
            raise


    def group_energy_by_blok_and_month(self):
        """
        Groups the energy consumption (Energija A+) by 'Blok' and 'month'.
        Summarizes it by adding totals per month and per Blok.
        Renames columns to match the format like '1.ČB', '2.ČB', etc.
        """
        try:

            grouped_data_blok = self.data.groupby(['Blok', 'month'])['Energija A+'].sum().unstack('Blok').fillna(0)


            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                           'August', 'September', 'October', 'November', 'December']
            grouped_data_blok = grouped_data_blok.reindex(month_order)


            blok_columns = [f'{i+1}.ČB' for i in range(len(grouped_data_blok.columns))]
            grouped_data_blok.columns = blok_columns


            grouped_data_blok['Skupaj'] = grouped_data_blok.sum(axis=1)


            grouped_data_blok.loc['Skupaj'] = grouped_data_blok.sum()

            grouped_data_blok.index.name = "Podatki o prevzeti energiji [kWh]"

            return grouped_data_blok

        except Exception as e:
            logging.error(f"Failed to group data by Blok and month: {e}")
            raise

    def group_energy_by_blok_and_month_A_minus(self):
        """
        Groups the energy consumption (Energija A-) by 'Blok' and 'month'.
        Summarizes it by adding totals per month and per Blok.
        Renames columns to match the format like '1.ČB', '2.ČB', etc.
        """
        try:

            self.data['Energija A-'] = pd.to_numeric(self.data['Energija A-'], errors='coerce')


            grouped_data_blok_minus = self.data.groupby(['Blok', 'month'])['Energija A-'].sum().unstack('Blok').fillna(0)


            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                        'August', 'September', 'October', 'November', 'December']
            grouped_data_blok_minus = grouped_data_blok_minus.reindex(month_order)


            blok_columns = [f'{i+1}. Čas. blok' for i in range(len(grouped_data_blok_minus.columns))]
            grouped_data_blok_minus.columns = blok_columns


            grouped_data_blok_minus['Skupaj'] = grouped_data_blok_minus.sum(axis=1)


            grouped_data_blok_minus.loc['Skupaj'] = grouped_data_blok_minus.sum()

            grouped_data_blok_minus.index.name = "Podatki o oddani energiji [kWh]"
            
            return grouped_data_blok_minus

        except Exception as e:
            logging.error(f"Failed to group data by Blok and month for Energija A-: {e}")
            raise

    def generate_power_table(self):
        """
        Preusmeritev stare funkcije na nov Ken izračun omrežnine.
        """
        return self.generate_power_table_Ken()

    def generate_power_table_Ken(self):
        """
        Generates the Ken base power table using backend logic from omreznina_exe.py.
        The output columns are kept identical to the existing generate_power_table method.
        """
        try:
            omreznina_exe = _load_omreznina_exe_module()

            df = self.data.copy()
            datetime_col = next(
                (
                    col for col in df.columns
                    if isinstance(col, str) and 'asovna' in col and 'zna' in col.lower()
                ),
                None
            )
            if datetime_col is None:
                raise KeyError("No time-column variant matching 'Časovna značka' was found.")
            df[datetime_col] = pd.to_datetime(df[datetime_col], errors='coerce')
            df['Energija A+'] = pd.to_numeric(df['Energija A+'], errors='coerce').fillna(0)
            df = df.dropna(subset=[datetime_col])

            df_ken = df[[datetime_col, 'Energija A+']].copy()
            df_ken['datetime'] = df_ken[datetime_col]
            df_ken['Value'] = df_ken['Energija A+'] * 4
            df_ken = omreznina_exe.dodaj_bloke(df_ken)
            df_ken = _prepare_ken_dataframe(self.data, 'Energija A+')

            blok_labels = ['1', '2', '3', '4', '5']
            Ppr_kw = float(Constants.prikljucna_moc_Ken)
            user_group = int(Constants.uporabniska_skupina_Ken)
            minimal_power = float(omreznina_exe.minimalna_moc_3f(Ppr_kw, int(Constants.ken_optimizacijsko_leto)))

            agreed_powers = {
                1: max(float(Constants.cb_1_power), minimal_power),
                2: max(float(Constants.cb_2_power), minimal_power),
                3: max(float(Constants.cb_3_power), minimal_power),
                4: max(float(Constants.cb_4_power), minimal_power),
                5: max(float(Constants.cb_5_power), minimal_power),
            }
            ove_spte_group = int(Constants.ove_spte_skupina_Ken)
            ove_spte_znizani = bool(Constants.ove_spte_znizani_Ken)
            energy_prices = {
                1: float(Constants.cb_1_energy_price),
                2: float(Constants.cb_2_energy_price),
                3: float(Constants.cb_3_energy_price),
                4: float(Constants.cb_4_energy_price),
                5: float(Constants.cb_5_energy_price),
            }

            block_totals = {
                blok: {
                    'months_count': 0,
                    'tariff_sum': 0.0,
                    'max_power': 0.0,
                    'exceeded_power': 0.0,
                    'agreed_power_cost': 0.0,
                    'exceeded_power_cost': 0.0,
                    'ove_spte_cost': 0.0,
                }
                for blok in range(1, 6)
            }

            for (year, month), month_df in df_ken.groupby(['year', 'month'], sort=True):
                monthly_tariffs = _get_tarifa_moc_za_mesec_safe(
                    omreznina_exe,
                    int(year),
                    int(month),
                    user_group,
                )
                monthly_factor_ex = float(omreznina_exe.faktor_ex(int(year)))
                ove_spte_block = int(omreznina_exe.ove_blok_za_mesec(int(month)))
                monthly_ove_spte_tariff = (
                    0.0 if int(year) >= 2027 else float(
                        omreznina_exe.doloci_ove_tarifo(ove_spte_group, ove_spte_znizani)
                    )
                )
                active_blocks = sorted(int(blok) for blok in month_df['blok'].unique())
                schedule_oper_month = omreznina_exe.normaliziraj_schedule(
                    {blok: agreed_powers[blok] for blok in active_blocks},
                    blocks=active_blocks,
                    P_min_global=minimal_power,
                    Ppr_kw=Ppr_kw,
                )

                df_by_block = {
                    int(blok): blok_df.copy()
                    for blok, blok_df in month_df.groupby('blok', sort=True)
                }
                block_cache = {
                    blok: omreznina_exe.prepare_block_excess_cache(blok_df)
                    for blok, blok_df in df_by_block.items()
                }
                block_meta = {
                    blok: {
                        "F_ex": monthly_factor_ex,
                        "T_C": float(monthly_tariffs[blok]),
                    }
                    for blok in active_blocks
                }
                month_costs = omreznina_exe.izracun_operater_mesec(
                    month_df,
                    schedule_oper_month,
                    monthly_tariffs,
                    df_by_block,
                    block_cache,
                    block_meta,
                    Ppr_kw=Ppr_kw,
                    obracunaj_penal=True,
                )

                if ove_spte_block in schedule_oper_month:
                    block_totals[ove_spte_block]['ove_spte_cost'] += (
                        schedule_oper_month[ove_spte_block] * monthly_ove_spte_tariff
                    )

                for blok, blok_month_df in df_by_block.items():
                    monthly_tariff = float(monthly_tariffs[blok])
                    max_power = float(blok_month_df['Value'].max()) if not blok_month_df.empty else 0.0
                    agreed_power = float(schedule_oper_month[blok])
                    exceeded_power = float(
                        omreznina_exe.penal_kw(
                            blok_month_df['Value'].to_numpy(dtype=float),
                            agreed_power,
                            Ppr_kw,
                        )
                    )
                    month_cost_row = month_costs.loc[month_costs['blok'] == blok].iloc[0]

                    block_totals[blok]['months_count'] += 1
                    block_totals[blok]['tariff_sum'] += monthly_tariff
                    block_totals[blok]['max_power'] = max(block_totals[blok]['max_power'], max_power)
                    block_totals[blok]['exceeded_power'] += exceeded_power
                    block_totals[blok]['agreed_power_cost'] += float(month_cost_row['cost_moc_oper'])
                    block_totals[blok]['exceeded_power_cost'] += float(month_cost_row['cost_penal_oper'])

            energy_by_block = (
                df_ken.groupby('blok')['Energija A+']
                .sum()
                .reindex(range(1, 6), fill_value=0.0)
            )

            power_table_Ken = pd.DataFrame([
                {
                    'Časovni blok': blok_label,
                    'Število mesecev': block_totals[blok]['months_count'],
                    'Tarifna postavka za moč [€/kW/mesec]': (
                        block_totals[blok]['tariff_sum'] / block_totals[blok]['months_count']
                        if block_totals[blok]['months_count'] > 0 else 0.0
                    ),
                    'Dogovorjena moč': agreed_powers[blok],
                    'Največja dosežena moč': block_totals[blok]['max_power'],
                    'Presežena moč': block_totals[blok]['exceeded_power'],
                    'Strošek za dogovorjeno moč': block_totals[blok]['agreed_power_cost'],
                    'Strošek za preseženo moč': block_totals[blok]['exceeded_power_cost'],
                    'Strošek za prevzeto energijo': float(energy_by_block.loc[blok]) * energy_prices[blok],
                    'Strošek za OVE+SPTE': block_totals[blok]['ove_spte_cost'],
                    'Skupni stroški': (
                        block_totals[blok]['agreed_power_cost']
                        + block_totals[blok]['exceeded_power_cost']
                        + float(energy_by_block.loc[blok]) * energy_prices[blok]
                        + block_totals[blok]['ove_spte_cost']
                    ),
                }
                for blok_label in blok_labels
                for blok in [int(blok_label)]
            ])

            power_table_Ken.loc['Skupno'] = [
                'Skupno', '', '', '', '', '',
                power_table_Ken['Strošek za dogovorjeno moč'].sum(),
                power_table_Ken['Strošek za preseženo moč'].sum(),
                power_table_Ken['Strošek za prevzeto energijo'].sum(),
                power_table_Ken['Strošek za OVE+SPTE'].sum(),
                power_table_Ken['Skupni stroški'].sum(),
            ]

            power_table_Ken = _normalize_ken_power_table_columns(power_table_Ken)
            logging.info(f"Generated Ken power table:\n{power_table_Ken}")
            return power_table_Ken

        except Exception as e:
            logging.error(f"Failed to generate Ken power table: {e}")
            raise

    def generate_power_table_Ken_info(self):
        """
        Returns a compact table of key Ken-specific inputs and rules used by the new base calculation.
        """
        try:
            omreznina_exe = _load_omreznina_exe_module()
            minimal_power = float(omreznina_exe.minimalna_moc_3f(float(Constants.prikljucna_moc_Ken), int(Constants.ken_optimizacijsko_leto)))

            user_group_label = f"Uporabniška skupina {int(Constants.uporabniska_skupina_Ken)}"

            info_table_Ken = pd.DataFrame({
                'Parameter': [
                    'Priključna moč [kW]',
                    'Uporabniška skupina',
                    'OVE/SPTE skupina',
                    'OVE/SPTE prispevek',
                    'Minimalna moč [kW]',
                    'Tarife moči',
                    'Faktor presežkov',
                ],
                'Vrednost': [
                    float(Constants.prikljucna_moc_Ken),
                    user_group_label,
                    int(Constants.ove_spte_skupina_Ken),
                    'znižani' if bool(Constants.ove_spte_znizani_Ken) else 'polni',
                    minimal_power,
                    'po mesecih iz omreznina_exe.py',
                    'faktor_ex(leto)',
                ]
            })

            return info_table_Ken

        except Exception as e:
            logging.error(f"Failed to generate Ken info table: {e}")
            raise

    def generate_monthly_power_costs_table(self):
        """
        Calculates the monthly total cost for each block, including:
        - Energy cost based on summed 'Energija A+' and energy prices.
        - Agreed power cost if a block is present in the month, calculated from power price and power.
        - Exceeded power cost if maximum power exceeds the agreed power for that block.
        Adds a 'Total' column with the sum of costs for each month across all blocks,
        and a 'Total' row with the sum of costs for each block across all months.

        Returns:
            pd.DataFrame: A DataFrame with months as rows, blocks as columns, showing the total cost for each block and overall totals.
        """
        try:
            blok_labels = ['1', '2', '3', '4', '5']
            energy_prices = [
                Constants.cb_1_energy_price, Constants.cb_2_energy_price, Constants.cb_3_energy_price,
                Constants.cb_4_energy_price, Constants.cb_5_energy_price
            ]
            power_prices = [
                Constants.cb_1_power_price, Constants.cb_2_power_price, Constants.cb_3_power_price,
                Constants.cb_4_power_price, Constants.cb_5_power_price
            ]
            powers = [
                Constants.cb_1_power, Constants.cb_2_power, Constants.cb_3_power,
                Constants.cb_4_power, Constants.cb_5_power
            ]
            
            monthly_cost_df = pd.DataFrame(index=sorted(self.data['month'].unique(), key=lambda x: pd.to_datetime(x, format='%B')), columns=blok_labels)
            monthly_cost_df.index.name = 'Month'
            
            for blok_index, blok_label in enumerate(blok_labels):
                blok_data = self.data[self.data['Blok'] == blok_label]
                
                for month, month_data in blok_data.groupby('month'):
                    energy_quantity = month_data['Energija A+'].sum()
                    energy_cost = energy_quantity * energy_prices[blok_index]
                    
                    agreed_power_cost = powers[blok_index] * power_prices[blok_index]
                    
                    power_values = month_data['Energija A+'] * 4 
                    exceeded_values = power_values[power_values > powers[blok_index]] - powers[blok_index]
                    
                    if not exceeded_values.empty:
                        exceeded_cost = np.sqrt((exceeded_values ** 2).sum()) * power_prices[blok_index] * Constants.fex
                    else:
                        exceeded_cost = 0
                    
                    total_cost = energy_cost
                    #total_cost = (energy_cost + agreed_power_cost + exceeded_cost) * (1 + Constants.davek)
                    
                    monthly_cost_df.loc[month, blok_label] = total_cost

            #monthly_cost_df = monthly_cost_df.fillna(0)
            monthly_cost_df = monthly_cost_df.fillna(0).infer_objects(copy=False)


            monthly_cost_df['Total'] = monthly_cost_df.sum(axis=1)

            total_row = pd.DataFrame(monthly_cost_df.sum(axis=0)).T
            total_row.index = ['Total']
            monthly_cost_df = pd.concat([monthly_cost_df, total_row])

            monthly_cost_df.columns = [f"Čas. blok {blok}" for blok in blok_labels] + ['Total']

            monthly_cost_df.index.name = "Stroški omrežnine 5.ČB brez DDV [€]"
            
            logging.info(f"Calculated monthly total cost table with energy, agreed power, and exceeded power costs: \n{monthly_cost_df}")
            return monthly_cost_df

        except Exception as e:
            logging.error(f"Failed to calculate monthly total cost with exceeded power: {e}")
            raise

    def basic_with_HP(self):
        """
        Groups the energy consumption (Energija A+) by tariff (VT/MT) and by month.
        Also calculates the energy costs based on the tariffs and adds columns for 'Omreznina VT', 'Omreznina MT',
        'Trosarina II', 'Prispevek za energetsko učinkovitost', 'Prispevek OVE+SPTE', 'Prispevek DelOp', 
        'Fiksni del - pavsal', 'Obračunska moč', and 'Skupaj z davkom'.
        Summarizes it by adding totals per tariff and per month.
        Returns a DataFrame and exports it to an Excel file.
        Starts the table at cell B3 and adds headers in A1 and B2.
        """
        try:

            # Energija A+ je v main.py že povečana za profil TČ.
            self.data['Energija A+'] = pd.to_numeric(
                self.data['Energija A+'], errors='coerce'
            ).fillna(0.0)

            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


            grouped_data_tariff = self.data.groupby(['tariff', 'month'])['Energija A+'].sum().unstack('tariff').fillna(0)


            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                        'August', 'September', 'October', 'November', 'December']
            grouped_data_tariff = grouped_data_tariff.reindex(month_order)


            grouped_data_tariff.columns = ['VT skupaj', 'MT skupaj']


            grouped_data_tariff.loc['Skupaj'] = grouped_data_tariff.sum()


            interval_costs = self._contract_interval_costs(
                self.data['Energija A+'],
                pd.Series(0.0, index=self.data.index),
            )
            cost_by_tariff = (
                pd.DataFrame({
                    'month': self.data['month'],
                    'tariff': self.data['tariff'],
                    'cost': interval_costs['Strošek prevzema [€]'],
                })
                .groupby(['month', 'tariff'])['cost']
                .sum()
                .unstack('tariff')
            )
            grouped_data_tariff['VT - energija €'] = (
                cost_by_tariff.get('VT', pd.Series(dtype=float))
                .reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff['MT - energija €'] = (
                cost_by_tariff.get('MT', pd.Series(dtype=float))
                .reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff.at['Skupaj', 'VT - energija €'] = (
                grouped_data_tariff.loc[month_order, 'VT - energija €'].sum()
            )
            grouped_data_tariff.at['Skupaj', 'MT - energija €'] = (
                grouped_data_tariff.loc[month_order, 'MT - energija €'].sum()
            )


            grouped_data_tariff['Omreznina VT'] = grouped_data_tariff['VT skupaj'] * Constants.vt_omreznina
            grouped_data_tariff['Omreznina MT'] = grouped_data_tariff['MT skupaj'] * Constants.mt_omreznina


            total_consumption = grouped_data_tariff['VT skupaj'] + grouped_data_tariff['MT skupaj']


            grouped_data_tariff['Trosarina II'] = total_consumption * Constants.trosarina
            grouped_data_tariff['Prispevek za energetsko učinkovitost'] = total_consumption * Constants.prispevek_EnU
            grouped_data_tariff['Prispevek OVE+SPTE'] = total_consumption * Constants.prispevek_OVE_SPTO


            grouped_data_tariff['Prispevek DelOp'] = total_consumption * Constants.prispevek_DelOp


            grouped_data_tariff['Fiksni del - pavšal'] = Constants.fix_del_vtmt


            grouped_data_tariff.at['Skupaj', 'Fiksni del - pavšal'] = grouped_data_tariff.loc[month_order, 'Fiksni del - pavšal'].sum()


            grouped_data_tariff['Obračunska moč'] = Constants.obracunska_moc * Constants.obracunska_moc_price
            grouped_data_tariff.at['Skupaj', 'Obračunska moč'] = grouped_data_tariff.loc[month_order, 'Obračunska moč'].sum()


            relevant_columns = ['VT - energija €', 'MT - energija €', 'Omreznina VT', 'Omreznina MT', 'Trosarina II', 
                                'Prispevek za energetsko učinkovitost', 'Prispevek OVE+SPTE', 
                                'Prispevek DelOp', 'Fiksni del - pavšal', 'Obračunska moč']
            
            grouped_data_tariff['z DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1) * (1 + Constants.davek)
            grouped_data_tariff.at['Skupaj', 'z DDV'] = grouped_data_tariff.loc[month_order, 'z DDV'].sum()


            grouped_data_tariff['DDV'] = Constants.davek


            grouped_data_tariff['Skupaj brez DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1)

            grouped_data_tariff.index.name = "Podatki od dobavitelja"

            return grouped_data_tariff

        except Exception as e:
            logging.error(f"Failed to group data by tariff and month: {e}")
            raise
