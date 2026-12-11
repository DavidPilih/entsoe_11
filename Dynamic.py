#Dynamic.py

import pandas as pd
import numpy as np
from io import BytesIO
import logging
from HSE_Net_Metering import HSENetMetering
from constants import Constants
from battery_capacity import economic_battery_capacity_from_constants
from spot_pricing import (
    SPOT_PRICE_COLUMN,
    attach_spot_price_column,
    prepare_spot_price_series,
)
from data_analyzer import build_ken_power_table

try:
    from numba import njit
except ImportError:  # numba je pospešek, ne obvezna odvisnost
    njit = None
from contract_pricing import (
    ContractType,
    EnergyContract,
    calculate_contract_interval_costs,
    NegativeDeviationSettlement,
    align_contract_profile,
    spot_import_price_array,
    spot_export_price_array,
)

def _battery_dp_core_python(
    base_import,
    base_export,
    buy_prices,
    sell_prices,
    contract_type_code,
    hedge_import,
    profile_imbalance_buy_price,
    profile_imbalance_sell_price,
    profile_take_or_pay,
    curtailment_allowed,
    hedge_export,
    profile_settlement_code,
    profile_settlement_price,
    profile_fixed_import_price,
    profile_fixed_export_price,
    soc_levels,
    transition_start,
    transition_end,
    active_mask,
    initial_state_idx,
    efficiency,
    import_limit,
    export_limit,
):
    """
    Dinamično-programsko jedro za optimalno letno obratovanje BHEE.

    Model je eksakten na diskretizirani mreži SOC. Za vsak 15-min interval
    preveri vse izvedljive prehode med stanji baterije in minimizira:

        strošek prevzema - prihodek od oddaje.

    Če je neto prodajna cena negativna, je dovoljena omejitev proizvodnje
    (curtailment), zato model ni prisiljen plačevati za oddajo v omrežje.
    """
    interval_count = len(base_import)
    state_count = len(soc_levels)
    inf = float("inf")
    tolerance = 1e-9

    previous_cost = np.full(state_count, inf, dtype=np.float64)
    previous_cost[0] = 0.0
    back_pointer = np.full(
        (interval_count, state_count), -1, dtype=np.int16
    )

    for t in range(interval_count):
        # Ob vklopu obstoječe BHEE sredi leta začetni SoC predstavlja energijo,
        # ki je ob priklopu že v bateriji, zato prehod nanj nima stroška polnjenja.
        if int(active_mask[t]) != 0 and (t == 0 or int(active_mask[t - 1]) == 0):
            carried_cost = previous_cost[0]
            previous_cost[:] = inf
            previous_cost[int(initial_state_idx)] = carried_cost

        current_cost = np.full(state_count, inf, dtype=np.float64)
        imp = max(0.0, float(base_import[t]))
        exp_raw = max(0.0, float(base_export[t]))
        buy = float(buy_prices[t])
        sell = float(sell_prices[t])

        for from_idx in range(state_count):
            base_cost_so_far = previous_cost[from_idx]
            if not np.isfinite(base_cost_so_far):
                continue

            from_soc = soc_levels[from_idx]
            if int(active_mask[t]) == 0:
                # Pred datumom aktivacije BHEE je dovoljen samo prehod brez
                # spremembe SOC. Ker je začetno stanje 0, ostane baterija 0.
                first_to = from_idx
                last_to = from_idx + 1
            else:
                first_to = int(transition_start[from_idx])
                last_to = int(transition_end[from_idx])

            for to_idx in range(first_to, last_to):
                delta_soc = soc_levels[to_idx] - from_soc

                if delta_soc > tolerance:
                    raw_charge = delta_soc / efficiency
                    solar_used = min(exp_raw, raw_charge)
                    grid_charge = max(0.0, raw_charge - solar_used)
                    available_grid_room = max(0.0, import_limit - imp)
                    if grid_charge > available_grid_room + 1e-8:
                        continue
                    import_after = imp + grid_charge
                    export_after = max(0.0, exp_raw - solar_used)
                    export_after = min(export_after, export_limit)

                elif delta_soc < -tolerance:
                    delivered = (-delta_soc) * efficiency
                    to_consumption = min(imp, delivered)
                    remaining = max(0.0, delivered - to_consumption)

                    # Oddaja iz baterije je smiselna samo ob pozitivni neto
                    # prodajni ceni. Pri negativni ceni se preostanek ne odda.
                    if sell > 0.0 or not curtailment_allowed:
                        base_export_limited = min(exp_raw, export_limit)
                        export_room = max(0.0, export_limit - base_export_limited)
                        if remaining > export_room + 1e-8:
                            continue
                        export_after = base_export_limited + remaining
                    else:
                        if remaining > 1e-8:
                            continue
                        export_after = 0.0

                    import_after = max(0.0, imp - to_consumption)

                else:
                    import_after = imp
                    export_after = min(exp_raw, export_limit)

                # Pri negativni prodajni ceni dovolimo omejitev proizvodnje.
                # Zato se takšna oddaja ne upošteva kot obvezen strošek.
                paid_export = export_after if (sell > 0.0 or not curtailment_allowed) else 0.0
                if contract_type_code == 3:
                    hedge = float(hedge_import[t])
                    hedge_export_value = float(hedge_export[t])
                    imbalance_buy = float(profile_imbalance_buy_price[t])
                    imbalance_sell = float(profile_imbalance_sell_price[t])

                    import_shortfall = max(import_after - hedge, 0.0)
                    unused_hedge = max(hedge - import_after, 0.0)
                    export_shortfall = max(hedge_export_value - export_after, 0.0)
                    export_surplus = max(export_after - hedge_export_value, 0.0)

                    profile_import_cost = (
                        hedge * profile_fixed_import_price
                        + import_shortfall * imbalance_buy
                        + export_shortfall * imbalance_buy
                    )

                    if profile_settlement_code[t] == 1 or profile_take_or_pay:
                        unused_hedge_revenue = 0.0
                    elif profile_settlement_code[t] == 2:
                        unused_hedge_revenue = (
                            unused_hedge * profile_settlement_price[t]
                        )
                    else:
                        unused_hedge_revenue = unused_hedge * imbalance_sell

                    profile_export_revenue = (
                        hedge_export_value * profile_fixed_export_price
                        + export_surplus * imbalance_sell
                        + unused_hedge_revenue
                    )
                    interval_cost = profile_import_cost - profile_export_revenue
                else:
                    interval_cost = (
                        import_after * buy
                        - paid_export * sell
                    )
                candidate_cost = base_cost_so_far + interval_cost

                if candidate_cost + 1e-12 < current_cost[to_idx]:
                    current_cost[to_idx] = candidate_cost
                    back_pointer[t, to_idx] = from_idx

        previous_cost = current_cost

    return back_pointer


_battery_dp_core = (
    njit(cache=False)(_battery_dp_core_python)
    if njit is not None
    else _battery_dp_core_python
)


class Dynamic:
    """
    Performs dynamic calculations for energy simulation, including battery storage, based on Simulacija Energija A+ and Simulacija Energija A-.
    """

    def __init__(self, data: pd.DataFrame, contract: EnergyContract):
        """
        Initializes the Dynamic class with raw input data without applying net metering calculations.
        
        Args:
            data (pd.DataFrame): The raw input data containing energy measurements.
        """
        self.data = data.copy()
        self.contract = contract
        self.contract_interval_costs = None
        self.bsp_energija = None
        self.bsp_prices_full = None  #15-minutne BSP cene za export


        self.hse_net_metering = HSENetMetering(self.data)

        if self.data is None or self.data.empty:
            logging.error("Dynamic initialization failed: Input data is None or empty.")
            raise ValueError("Input data is None or empty.")

    def _prepare_bsp_prices(self, entsoe_prices):
        """
        Vrne SPOT cene v EUR/kWh na dejanski tržni časovni ločljivosti.
        """
        return prepare_spot_price_series(entsoe_prices)


    def _set_bsp_price_column(self, bsp_prices):
        """
        V self.data doda stolpec 'BSP cena [€/kWh]', da ga lahko uporabi
        investment_optimizer.py.
        """
        self.data = attach_spot_price_column(self.data, bsp_prices)



    def _ensure_dynamic_totals(self):
        """
        Enoten izračun dinamičnih stolpcev.

        Pomembno:
        - Charged from Grid poveča prevzem iz omrežja.
        - Charged from Solar preusmeri višek SE iz oddaje v baterijo.
        - Discharged to Consumption zmanjša prevzem iz omrežja.
        - Discharged to Grid poveča oddajo v omrežje.
        - Oddaja je omejena z dovoljeno močjo priključka; presežek se vodi kot
          omejena oziroma zavržena energija.
        """
        numeric_cols = [
            "Simulacija Energija A+",
            "Simulacija Energija A-",
            "Charged from Grid",
            "Charged from Solar",
            "Discharged to Consumption",
            "Discharged to Grid",
            "Curtailed Solar",
            "Battery Level",
        ]

        for col in numeric_cols:
            if col not in self.data.columns:
                self.data[col] = 0.0

            self.data[col] = pd.to_numeric(
                self.data[col],
                errors="coerce",
            ).fillna(0.0)

        self.data["Total Energija A+"] = (
            self.data["Simulacija Energija A+"]
            + self.data["Charged from Grid"]
            - self.data["Discharged to Consumption"]
        ).clip(lower=0.0)

        raw_export = (
            self.data["Simulacija Energija A-"]
            - self.data["Charged from Solar"]
            - self.data["Curtailed Solar"]
            + self.data["Discharged to Grid"]
        ).clip(lower=0.0)

        interval_h = float(getattr(Constants, "casovni_korak_h", 0.25))
        export_limit_kw = float(getattr(Constants, "limita_oddaja", float("inf")))
        export_limit = (
            export_limit_kw * interval_h
            if np.isfinite(export_limit_kw) and export_limit_kw > 0.0
            else float("inf")
        )
        if np.isfinite(export_limit):
            self.data["Presežena oddaja"] = (raw_export - export_limit).clip(lower=0.0)
            self.data["Total Energija A-"] = raw_export.clip(upper=export_limit)
        else:
            self.data["Presežena oddaja"] = 0.0
            self.data["Total Energija A-"] = raw_export

        self.data["Omejena energija"] = self.data["Presežena oddaja"]

        losses = float(Constants.izgube)
        eff = max(0.0, 1.0 - losses)

        self.data["Solar To Battery"] = self.data["Charged from Solar"] * eff
        self.data["Grid To Battery"] = self.data["Charged from Grid"] * eff
        self.data["To Battery"] = (
            self.data["Charged from Grid"]
            + self.data["Charged from Solar"]
        ) * eff

        self.data["To Grid"] = self.data["Total Energija A-"]
        self.data["From Grid"] = self.data["Total Energija A+"]


    def simulate_dynamic_battery(self, entsoe_prices):
        """
        Cenovno optimalno obratovanje BHEE z 15-minutnim dinamičnim programiranjem.

        Za razliko od starega pravila »dve najcenejši in dve najdražji uri« ta
        postopek:
        - upošteva vse 15-minutne intervale v letu,
        - samodejno prilagodi število polnilnih in praznilnih intervalov moči in
          uporabni kapaciteti posamezne BHEE,
        - polni najprej iz razpoložljivih viškov SE, nato iz omrežja,
        - prazni najprej v lastno porabo in šele nato v omrežje,
        - upošteva izgube, BSP cene, pribitek ter omejitve prevzema/oddaje,
        - zahteva enako začetno in končno stanje baterije, zato rezultat ne dobi
          umetnega prihranka zaradi polne baterije ob koncu leta.

        Optimizacija minimizira strošek energije. Omrežnina se nato izračuna iz
        dejanskega rezultirajočega 15-minutnega profila v obstoječem modulu.
        """
        bsp_prices = self._prepare_bsp_prices(entsoe_prices)
        self._set_bsp_price_column(bsp_prices)

        self.data["Časovna značka"] = pd.to_datetime(
            self.data["Časovna značka"],
            errors="coerce",
        )

        for col in [
            "Simulacija Energija A+",
            "Simulacija Energija A-",
            "BSP cena [€/kWh]",
        ]:
            if col not in self.data.columns:
                self.data[col] = 0.0
            self.data[col] = pd.to_numeric(
                self.data[col], errors="coerce"
            ).fillna(0.0)

        self.data["Battery Level"] = 0.0
        self.data["Charged from Grid"] = 0.0
        self.data["Charged from Solar"] = 0.0
        self.data["Discharged to Consumption"] = 0.0
        self.data["Discharged to Grid"] = 0.0
        self.data["Curtailed Solar"] = 0.0
        self.data["Presežena oddaja"] = 0.0
        self.data["Omejena energija"] = 0.0

        battery_capacity = max(
            0.0,
            economic_battery_capacity_from_constants(Constants),
        )
        losses = float(Constants.izgube)
        eff = max(0.0, 1.0 - losses)
        interval_h = float(getattr(Constants, "casovni_korak_h", 0.25))
        max_raw_transfer = max(0.0, float(Constants.moc_HEE) * interval_h)


        base_import = self.data["Simulacija Energija A+"].to_numpy(dtype=float)
        base_export = self.data["Simulacija Energija A-"].to_numpy(dtype=float)
        prices = self.data[SPOT_PRICE_COLUMN].to_numpy(dtype=float)
        if not np.isfinite(prices).all():
            raise ValueError("SPOT cene vsebujejo neveljavne vrednosti.")

        # V dinamični odločitvi mora biti poleg BSP cene upoštevana tudi
        # variabilna omrežnina po časovnem bloku. Brez tega bi se baterija lahko
        # polnila v BSP-poceni, vendar omrežninsko dragem intervalu.
        block_energy_prices = {
            "1": float(getattr(Constants, "cb_1_energy_price", 0.0)),
            "2": float(getattr(Constants, "cb_2_energy_price", 0.0)),
            "3": float(getattr(Constants, "cb_3_energy_price", 0.0)),
            "4": float(getattr(Constants, "cb_4_energy_price", 0.0)),
            "5": float(getattr(Constants, "cb_5_energy_price", 0.0)),
        }
        if "Blok" in self.data.columns:
            network_energy_price = (
                self.data["Blok"].astype(str).str.strip()
                .map(block_energy_prices)
                .fillna(0.0)
                .to_numpy(dtype=float)
            )
        else:
            network_energy_price = np.zeros(len(self.data), dtype=float)

        contract_pricing = calculate_contract_interval_costs(
            dataframe=self.data,
            import_energy=self.data["Simulacija Energija A+"],
            export_energy=self.data["Simulacija Energija A-"],
            contract=self.contract,
        )

        buy_prices = contract_pricing[
            "Marginalna nakupna cena [€/kWh]"
        ].to_numpy(dtype=float)

        sell_prices = contract_pricing[
            "Marginalna prodajna cena [€/kWh]"
        ].to_numpy(dtype=float)

        # Dynamic/BSP mode: the dispatch signal is the interval BSP price.
        # Import additionally bears variable network energy and the peak proxy.
        bsp_decision_prices = self.data[SPOT_PRICE_COLUMN].to_numpy(dtype=float)
        if not np.isfinite(bsp_decision_prices).all():
            raise ValueError("BSP prices contain invalid values.")
        buy_prices = bsp_decision_prices.copy() + network_energy_price
        sell_prices = bsp_decision_prices.copy()

        # Aproksimacija marginalnega stroška presežne moči.
        # Končni strošek omrežnine se še vedno izračuna natančno v Ken tabeli,
        # ta člen pa prepreči, da bi cenovni optimizer zaradi poceni BSP cene
        # ustvarjal nove omrežninske konice. Uporabljena je odvodna vrednost
        # obstoječe formule sqrt(sum(presežek^2)).
        power_penalty = np.zeros(len(self.data), dtype=float)
        if "Blok" in self.data.columns and "Časovna značka" in self.data.columns:
            block_series = self.data["Blok"].astype(str).str.strip()
            month_series = self.data["Časovna značka"].dt.to_period("M").astype(str)

            dyn_agreed = [
                float(getattr(Constants, "cb_1_power_Dyn", 0.0)),
                float(getattr(Constants, "cb_2_power_Dyn", 0.0)),
                float(getattr(Constants, "cb_3_power_Dyn", 0.0)),
                float(getattr(Constants, "cb_4_power_Dyn", 0.0)),
                float(getattr(Constants, "cb_5_power_Dyn", 0.0)),
            ]
            base_agreed = [
                float(getattr(Constants, "cb_1_power", 0.0)),
                float(getattr(Constants, "cb_2_power", 0.0)),
                float(getattr(Constants, "cb_3_power", 0.0)),
                float(getattr(Constants, "cb_4_power", 0.0)),
                float(getattr(Constants, "cb_5_power", 0.0)),
            ]
            agreed = [
                dyn_agreed[i] if dyn_agreed[i] > 0 else base_agreed[i]
                for i in range(5)
            ]
            power_prices = [
                float(getattr(Constants, "cb_1_power_price", 0.0)),
                float(getattr(Constants, "cb_2_power_price", 0.0)),
                float(getattr(Constants, "cb_3_power_price", 0.0)),
                float(getattr(Constants, "cb_4_power_price", 0.0)),
                float(getattr(Constants, "cb_5_power_price", 0.0)),
            ]
            fex = float(getattr(Constants, "fex", 1.0))
            base_power_kw = base_import / max(interval_h, 1e-9)

            for block_idx, block_label in enumerate(["1", "2", "3", "4", "5"]):
                threshold = agreed[block_idx]
                if threshold <= 0:
                    continue
                block_mask = (block_series == block_label).to_numpy()
                for month_value in pd.unique(month_series[block_mask]):
                    mask = block_mask & (month_series.to_numpy() == month_value)
                    excess = np.maximum(base_power_kw[mask] - threshold, 0.0)
                    norm = float(np.sqrt(np.sum(excess ** 2)))
                    if norm <= 1e-9:
                        continue
                    marginal = (
                        power_prices[block_idx]
                        * fex
                        * (1.0 / max(interval_h, 1e-9))
                        * excess / norm
                    )
                    power_penalty[mask] = np.clip(marginal, 0.0, 2.0)

        buy_prices = buy_prices + power_penalty

        # Diagnostični stolpci: uporabnik lahko preveri ne le surovo BSP ceno,
        # temveč tudi dejanske cene poravnave in signal, ki ga je optimizer
        # uporabil pri odločitvah polnjenja/praznjenja.
        self.data["Dinamična nakupna cena [€/kWh]"] = (
            contract_pricing[
                "Marginalna nakupna cena [€/kWh]"
            ].to_numpy(dtype=float)
        )
        self.data["Dinamična prodajna cena [€/kWh]"] = sell_prices
        self.data["BSP cena odločanja [€/kWh]"] = bsp_decision_prices
        self.data["Variabilna omrežnina v optimizaciji [€/kWh]"] = (
            network_energy_price
        )
        self.data["Kazenska cena konice v optimizaciji [€/kWh]"] = power_penalty
        self.data["Optimizacijska cena polnjenja [€/kWh]"] = buy_prices

        # Tudi scenarij brez BHEE ohrani vse cenovne diagnostične stolpce.
        # Uporablja se samo kot interna primerjalna osnova za ločitev učinka
        # dinamičnega cenika od dodatnega učinka baterije.
        if battery_capacity <= 1e-9 or max_raw_transfer <= 1e-9 or eff <= 1e-9:
            self._ensure_dynamic_totals()
            return (
                self.data[
                    [
                        "Časovna značka",
                        "Battery Level",
                        "Charged from Grid",
                        "Charged from Solar",
                        "Discharged to Consumption",
                        "Discharged to Grid",
                        "Curtailed Solar",
                    ]
                ],
                0.0,
            )

        configured_import_limit_kw = float(
            getattr(Constants, "limita_prevzem", float("inf"))
        )

        configured_import_limit = (
            configured_import_limit_kw * interval_h
            if (
                np.isfinite(configured_import_limit_kw)
                and configured_import_limit_kw > 0.0
            )
            else float("inf")
        )
        connection_power_kw = float(
            getattr(Constants, "prikljucna_moc_Ken", 0.0)
        )
        technical_import_limit = (
            connection_power_kw * interval_h
            if connection_power_kw > 0.0
            else float("inf")
        )
        finite_import_limits = [
            value
            for value in [configured_import_limit, technical_import_limit]
            if np.isfinite(value) and value > 0.0
        ]
        import_limit = (
            min(finite_import_limits)
            if finite_import_limits
            else float("inf")
        )

        export_limit_kw = float(
            getattr(Constants, "limita_oddaja", float("inf"))
        )

        export_limit = (
            export_limit_kw * interval_h
            if (
                np.isfinite(export_limit_kw)
                and export_limit_kw > 0.0
            )
            else float("inf")
        )
        if not np.isfinite(export_limit) or export_limit <= 0.0:
            export_limit = float("inf")

        self.data["Tehnična omejitev prevzema [kW]"] = (
            import_limit / max(interval_h, 1e-9)
            if np.isfinite(import_limit)
            else np.nan
        )

        max_internal_charge = max_raw_transfer * eff
        max_internal_discharge = max_raw_transfer / eff

        # Natančnejša diskretizacija SOC: najmanj 16 in največ 48 intervalov
        # kapacitete. S tem je matematični model bistveno manj občutljiv na
        # izbrano nazivno moč baterije kot prejšnja groba mreža.
        natural_steps = battery_capacity / max(max_internal_charge, 1e-9)
        target_state_count = int(min(49, max(17, round(natural_steps * 4.0) + 1)))
        soc_levels = np.linspace(0.0, battery_capacity, target_state_count)

        transition_start = np.zeros(target_state_count, dtype=np.int16)
        transition_end = np.zeros(target_state_count, dtype=np.int16)
        for state_idx, state_value in enumerate(soc_levels):
            transition_start[state_idx] = int(np.searchsorted(
                soc_levels,
                state_value - max_internal_discharge - 1e-9,
                side="left",
            ))
            transition_end[state_idx] = int(np.searchsorted(
                soc_levels,
                state_value + max_internal_charge + 1e-9,
                side="right",
            ))

        state_count = len(soc_levels)
        interval_count = len(self.data)

        if self.contract.contract_type == ContractType.PROFILE_HEDGE_SPOT:
            aligned_contract = align_contract_profile(
                scenario_dataframe=self.data,
                contract_profile=self.contract.contract_profile,
            )

            contract_type_code = 3

            hedge_import = aligned_contract[
                "Energija A+"
            ].to_numpy(dtype=float)
            hedge_export = aligned_contract[
                "Energija A-"
            ].to_numpy(dtype=float)

            profile_imbalance_buy_price = (
                spot_import_price_array(
                    self.data, self.data[SPOT_PRICE_COLUMN], self.contract
                )
                + network_energy_price
                + power_penalty
            )

            profile_imbalance_sell_price = spot_export_price_array(
                self.data, self.data[SPOT_PRICE_COLUMN], self.contract
            )

            profile_take_or_pay = (
                self.contract.negative_deviation_settlement
                == NegativeDeviationSettlement.TAKE_OR_PAY
            )
            profile_settlement_code = np.zeros(len(self.data), dtype=np.int8)
            if self.contract.negative_deviation_settlement == NegativeDeviationSettlement.TAKE_OR_PAY:
                profile_settlement_code[:] = 1
            elif self.contract.negative_deviation_settlement == NegativeDeviationSettlement.FIXED:
                profile_settlement_code[:] = 2
            profile_settlement_price = np.full(
                len(self.data),
                self.contract.negative_deviation_fixed_price_eur_mwh / 1000.0,
                dtype=float,
            )
            profile_fixed_import_price = self.contract.fixed_import_price_eur_mwh / 1000.0
            profile_fixed_export_price = self.contract.fixed_export_price_eur_mwh / 1000.0
        else:
            contract_type_code = 0
            hedge_import = np.zeros(len(self.data), dtype=float)
            profile_imbalance_buy_price = np.zeros(
                len(self.data),
                dtype=float,
            )
            profile_imbalance_sell_price = np.zeros(
                len(self.data),
                dtype=float,
            )
            profile_take_or_pay = False
            hedge_export = np.zeros(len(self.data), dtype=float)
            profile_settlement_code = np.zeros(len(self.data), dtype=np.int8)
            profile_settlement_price = np.zeros(len(self.data), dtype=float)
            profile_fixed_import_price = 0.0
            profile_fixed_export_price = 0.0

        battery_active_from = getattr(Constants, "BHEE_ACTIVE_FROM", None)
        if battery_active_from is None:
            active_mask = np.ones(interval_count, dtype=np.int8)
            initial_usable_fraction = 0.0
        else:
            active_from_ts = pd.Timestamp(battery_active_from)
            active_mask = (
                pd.to_datetime(self.data["Časovna značka"], errors="coerce")
                >= active_from_ts
            ).fillna(False).astype(np.int8).to_numpy()
            initial_usable_fraction = float(
                np.clip(getattr(Constants, "BHEE_INITIAL_USABLE_FRACTION", 0.0), 0.0, 1.0)
            )
        desired_initial_internal = battery_capacity * initial_usable_fraction
        initial_state_idx = int(np.argmin(np.abs(soc_levels - desired_initial_internal)))

        back_pointer = _battery_dp_core(
            np.ascontiguousarray(
                base_import,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                base_export,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                buy_prices,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                sell_prices,
                dtype=np.float64,
            ),
            int(contract_type_code),
            np.ascontiguousarray(
                hedge_import,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                profile_imbalance_buy_price,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                profile_imbalance_sell_price,
                dtype=np.float64,
            ),
            bool(profile_take_or_pay),
            bool(self.contract.curtailment_allowed),
            np.ascontiguousarray(hedge_export, dtype=np.float64),
            np.ascontiguousarray(profile_settlement_code, dtype=np.int8),
            np.ascontiguousarray(profile_settlement_price, dtype=np.float64),
            float(profile_fixed_import_price),
            float(profile_fixed_export_price),
            np.ascontiguousarray(
                soc_levels,
                dtype=np.float64,
            ),
            np.ascontiguousarray(
                transition_start,
                dtype=np.int16,
            ),
            np.ascontiguousarray(
                transition_end,
                dtype=np.int16,
            ),
            np.ascontiguousarray(
                active_mask,
                dtype=np.int8,
            ),
            int(initial_state_idx),
            float(eff),
            float(import_limit),
            float(export_limit),
        )

        # Ciklično letno stanje: začnemo in končamo prazni. Tako zadnji negativni
        # cenovni interval ne ustvari umetnega dobička z energijo, ki ostane v BHEE.
        final_state = 0
        if back_pointer[-1, final_state] < 0 and interval_count > 0:
            raise ValueError(
                "Dinamična optimizacija ni našla izvedljive SOC poti. "
                "Preveri omejitve prevzema/oddaje in parametre BHEE."
            )

        state_path = np.zeros(interval_count + 1, dtype=np.int16)
        state_path[-1] = final_state

        for t in range(interval_count - 1, -1, -1):
            previous_state = int(back_pointer[t, state_path[t + 1]])
            if previous_state < 0:
                previous_state = 0
            state_path[t] = previous_state

        soc_path = soc_levels[state_path]
        delta_soc = np.diff(soc_path)

        charged_from_solar = np.zeros(interval_count, dtype=float)
        charged_from_grid = np.zeros(interval_count, dtype=float)
        discharged_to_consumption = np.zeros(interval_count, dtype=float)
        discharged_to_grid = np.zeros(interval_count, dtype=float)
        curtailed_solar = np.zeros(interval_count, dtype=float)

        charge_mask = delta_soc > 1e-9
        if np.any(charge_mask):
            raw_charge = np.zeros(interval_count, dtype=float)
            raw_charge[charge_mask] = delta_soc[charge_mask] / eff
            charged_from_solar[charge_mask] = np.minimum(
                base_export[charge_mask], raw_charge[charge_mask]
            )
            charged_from_grid[charge_mask] = np.maximum(
                0.0,
                raw_charge[charge_mask] - charged_from_solar[charge_mask],
            )

        discharge_mask = delta_soc < -1e-9
        if np.any(discharge_mask):
            delivered = np.zeros(interval_count, dtype=float)
            delivered[discharge_mask] = (-delta_soc[discharge_mask]) * eff
            discharged_to_consumption[discharge_mask] = np.minimum(
                base_import[discharge_mask], delivered[discharge_mask]
            )
            remaining = np.maximum(
                0.0,
                delivered - discharged_to_consumption,
            )
            base_export_limited = np.minimum(base_export, export_limit)
            export_room = np.maximum(0.0, export_limit - base_export_limited)
            positive_sell = sell_prices > 0.0
            eligible = discharge_mask & positive_sell
            discharged_to_grid[eligible] = np.minimum(
                remaining[eligible], export_room[eligible]
            )

        # Preostali sončni višek se ob negativni neto prodajni ceni omeji.
        remaining_solar_export = np.maximum(0.0, base_export - charged_from_solar)
        curtailed_solar[sell_prices <= 0.0] = remaining_solar_export[sell_prices <= 0.0]

        inactive_mask = active_mask == 0
        if np.any(inactive_mask):
            charged_from_solar[inactive_mask] = 0.0
            charged_from_grid[inactive_mask] = 0.0
            discharged_to_consumption[inactive_mask] = 0.0
            discharged_to_grid[inactive_mask] = 0.0

        battery_level_output = soc_path[1:].copy()
        battery_level_output[inactive_mask] = 0.0

        self.data["Charged from Solar"] = charged_from_solar
        self.data["Charged from Grid"] = charged_from_grid
        self.data["Discharged to Consumption"] = discharged_to_consumption
        self.data["Discharged to Grid"] = discharged_to_grid
        self.data["Curtailed Solar"] = curtailed_solar
        self.data["Battery Level"] = battery_level_output

        total_internal_charge_solar = float((charged_from_solar * eff).sum())
        total_internal_charge_grid = float((charged_from_grid * eff).sum())
        total_internal_charge = total_internal_charge_solar + total_internal_charge_grid
        total_discharge_to_consumption = float(discharged_to_consumption.sum())
        total_discharge_to_grid = float(discharged_to_grid.sum())

        self._ensure_dynamic_totals()
        resulting_power_kw = (
            pd.to_numeric(self.data["Total Energija A+"], errors="coerce")
            .fillna(0.0)
            / max(interval_h, 1e-9)
        )
        if np.isfinite(import_limit):
            limit_kw = import_limit / max(interval_h, 1e-9)
            self.data["Preseganje priključne moči [kW]"] = (
                resulting_power_kw - limit_kw
            ).clip(lower=0.0)
        else:
            self.data["Preseganje priključne moči [kW]"] = 0.0

        battery_cycles = (
            total_internal_charge / battery_capacity
            if battery_capacity > 0
            else 0.0
        )

        print("---------------------------------------")
        print("Dinamični - 15-min cenovna optimizacija")
        print(f"V baterijo iz SE viškov po izgubah: {total_internal_charge_solar:.2f} kWh")
        print(f"V baterijo iz omrežja po izgubah: {total_internal_charge_grid:.2f} kWh")
        print(f"Skupaj v baterijo po izgubah: {total_internal_charge:.2f} kWh")
        print(f"Iz baterije v lastno porabo: {total_discharge_to_consumption:.2f} kWh")
        print(f"Iz baterije v omrežje: {total_discharge_to_grid:.2f} kWh")
        print(f"Total battery cycles (dynamic): {battery_cycles:.2f}")
        print(f"Omejena energija zaradi omejitve priklopa: {self.data['Omejena energija'].sum():.2f} kWh")
        print(f"Omejena energija zaradi negativne prodajne cene: {curtailed_solar.sum():.2f} kWh")

        return (
            self.data[
                [
                    "Časovna značka",
                    "Battery Level",
                    "Charged from Grid",
                    "Charged from Solar",
                    "Discharged to Consumption",
                    "Discharged to Grid",
                ]
            ],
            battery_cycles,
        )

    def calculate_et_energija(self, entsoe_prices):
        """Settle the Dynamic/BSP scenario at interval BSP prices.

        The ordinary customer bill outside the Dynamic scenario remains governed
        by ``EnergyContract``. This method values Dynamic import and export at
        the attached Day-Ahead/BSP price and exposes the same totals to the
        investment optimizer and reports.
        """
        try:
            self._ensure_dynamic_totals()
            if SPOT_PRICE_COLUMN not in self.data.columns:
                self._attach_bsp_prices(entsoe_prices)

            bsp = pd.to_numeric(
                self.data[SPOT_PRICE_COLUMN], errors="coerce"
            ).to_numpy(dtype=float)
            if not np.isfinite(bsp).all():
                raise ValueError("BSP prices contain missing or invalid values.")

            imported = pd.to_numeric(
                self.data["Total Energija A+"], errors="coerce"
            ).fillna(0.0).to_numpy(dtype=float)
            exported = pd.to_numeric(
                self.data["Total Energija A-"], errors="coerce"
            ).fillna(0.0).to_numpy(dtype=float)
            if (imported < -1e-9).any() or (exported < -1e-9).any():
                raise ValueError("Import and export energy must be non-negative.")

            purchase = imported * bsp
            revenue = exported * bsp
            net = purchase - revenue
            self.data["Strošek prevzema po BSP [€]"] = purchase
            self.data["Prihodek oddaje po BSP [€]"] = revenue
            self.data["Neto strošek energije po BSP [€]"] = net
            self.data["BSP cena obračuna [€/kWh]"] = bsp

            # Compatibility attributes consumed by main.py and reports.
            self.dynamic_cost_a_plus = float(purchase.sum())
            self.dynamic_revenue_a_minus = float(revenue.sum())
            months = self.data["Časovna značka"].dt.strftime("%B")
            monthly = pd.Series(net, index=self.data.index).groupby(months).sum().reindex([
                "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December",
            ]).fillna(0.0)
            monthly.loc["Skupaj"] = monthly.sum()
            self.bsp_energija = monthly
            self.bsp_prices_full = bsp
            self.contract_interval_costs = pd.DataFrame({
                "Strošek prevzema [€]": purchase,
                "Prihodek oddaje [€]": revenue,
                "Neto strošek energije [€]": net,
                "Marginalna nakupna cena [€/kWh]": bsp,
                "Marginalna prodajna cena [€/kWh]": bsp,
            }, index=self.data.index)
            logging.info("Dynamic scenario settled at BSP prices.")
        except Exception as exc:
            logging.error(f"Failed BSP settlement: {exc}")
            raise

    def group_dynamic_energy_by_month_with_costs(self):
        """
        Groups the energy consumption and production after dynamic battery logic.
        Uses Total Energija A+ and Total Energija A- so solar charging is correctly
        subtracted from export and battery discharge is correctly added.
        """
        try:
            self._ensure_dynamic_totals()

            self.data['Simulacija Energija A+'] = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce')
            self.data['Simulacija Energija A-'] = pd.to_numeric(self.data['Simulacija Energija A-'], errors='coerce')
            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')

            simulacija_A_plus, _ = self.group_dynamic_simulacija_energy()
            self._ensure_dynamic_totals()

            soncna_energija = (
                self.data
                .groupby('month')['Total Energija A-']
                .sum()
                .reindex(simulacija_A_plus.index)
                .fillna(0)
            )

            grouped_data_tariff = pd.DataFrame({
                'Odjem': simulacija_A_plus['Skupaj'],
                'Oddaja': soncna_energija
            })

            grouped_data_tariff['Neto stroški  €'] = self.bsp_energija

            total_consumption = grouped_data_tariff['Odjem']
            grouped_data_tariff['Trosarina II'] = total_consumption * Constants.trosarina
            grouped_data_tariff['Prispevek za energetsko učinkovitost'] = total_consumption * Constants.prispevek_EnU
            grouped_data_tariff['Prispevek OVE+SPTE'] = Constants.cb_1_power_Dyn * Constants.prispevek_OVE_SPTO
            grouped_data_tariff['Prispevek DelOp'] = total_consumption * Constants.prispevek_DelOp
            grouped_data_tariff['Fiksni del - pavšal'] = Constants.fix_del_et

            relevant_columns = ['Neto stroški  €', 'Trosarina II', 'Prispevek za energetsko učinkovitost',
                                'Prispevek OVE+SPTE', 'Prispevek DelOp', 'Fiksni del - pavšal']
            grouped_data_tariff['z DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1) * (1 + Constants.davek)
            grouped_data_tariff['DDV'] = Constants.davek
            grouped_data_tariff['Skupaj brez DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1)

            final_sum_row = grouped_data_tariff.iloc[:-1].sum(numeric_only=True)
            grouped_data_tariff.loc['Skupaj'] = final_sum_row
            grouped_data_tariff.at['Skupaj', 'DDV'] = Constants.davek
            grouped_data_tariff.index.name = "Podatki od dobavitelja"

            logging.info("Grouped dynamic energy by month with costs successfully.")
            return grouped_data_tariff

        except Exception as e:
            logging.error(f"Failed to group dynamic energy by month with costs: {e}")
            raise

    def group_dynamic_simulacija_energy(self):
        """
        Groups the dynamic Simulacija Energija A+ (including Charged from Grid) and 
        Simulacija Energija A- (including Discharged to Grid) by 'Blok' and 'month' for reporting.
        Prints the relevant columns for verification.
        """
        try:

            self._ensure_dynamic_totals()

            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


            #print("\nDynamic Energy Simulation Results:")
            #print(self.data[['Časovna značka', 'Simulacija Energija A+', 'Simulacija Energija A-', 
            #                'Charged from Grid', 'Discharged to Grid', 
            #                'Total Energija A+', 'Total Energija A-']].iloc[130:190])  # Print a sample range


            simulacija_A_plus = self.data.groupby(['Blok', 'month'])['Total Energija A+'].sum().unstack('Blok').fillna(0)


            simulacija_A_minus = self.data.groupby(['Blok', 'month'])['Total Energija A-'].sum().unstack('Blok').fillna(0)


            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                        'August', 'September', 'October', 'November', 'December']
            simulacija_A_plus = simulacija_A_plus.reindex(month_order)
            simulacija_A_minus = simulacija_A_minus.reindex(month_order)


            blok_columns = [f'{i+1}. Čas. blok' for i in range(len(simulacija_A_plus.columns))]
            simulacija_A_plus.columns = blok_columns
            simulacija_A_minus.columns = blok_columns


            simulacija_A_plus['Skupaj'] = simulacija_A_plus.sum(axis=1)
            simulacija_A_minus['Skupaj'] = simulacija_A_minus.sum(axis=1)

            simulacija_A_plus.loc['Skupaj'] = simulacija_A_plus.sum()
            simulacija_A_minus.loc['Skupaj'] = simulacija_A_minus.sum()

            simulacija_A_plus.index.name = "Podatki o prevzeti energiji [kWh]"
            simulacija_A_minus.index.name = "Podatki o oddani energiji [kWh]"

            logging.info("Grouped dynamic Simulacija Energija A+ and A- by Blok and month.")
            return simulacija_A_plus, simulacija_A_minus

        except Exception as e:
            logging.error(f"Failed to group dynamic Simulacija energy by Blok and month: {e}")
            raise


    def generate_dynamic_simulation_power_table(self):
        """
        Preusmeritev stare dinamične power table funkcije na Ken izračun.

        Stara funkcija je uporabljala Constants.cb_x_power_price.
        Nova funkcija uporablja build_ken_power_table(...) in tarife iz omreznina_exe.py.
        """
        return self.generate_dynamic_simulation_power_table_Ken()

    def generate_dynamic_simulation_power_table_Ken(self):
        try:
            self._ensure_dynamic_totals()

            power_table_Ken = build_ken_power_table(
                self.data,
                "Total Energija A+",
                [
                    Constants.cb_1_power_Dyn,
                    Constants.cb_2_power_Dyn,
                    Constants.cb_3_power_Dyn,
                    Constants.cb_4_power_Dyn,
                    Constants.cb_5_power_Dyn,
                ],
            )
            logging.info(f"Generated dynamic Ken power table:\n{power_table_Ken}")
            return power_table_Ken.reset_index(drop=True)

        except Exception as e:
            logging.error(f"Failed to generate dynamic Ken power table: {e}")
            raise


    def generate_monthly_dynamic_power_costs_table(self):
        """
        Calculates the monthly total cost for each block, including:
        - Energy cost based on summed 'Total Energija A+' (Simulacija Energija A+ + Charged from Grid) and energy prices.
        - Agreed power cost if a block is present in the month, calculated from power price and power.
        - Exceeded power cost if maximum power exceeds the agreed power for that block.
        Adds a 'Total' column with the sum of costs for each month across all blocks,
        and a 'Total' row with the sum of costs for each block across all months.

        Returns:
            pd.DataFrame: A DataFrame with months as rows, blocks as columns, showing the total cost for each block and overall totals.
        """
        try:
            self._ensure_dynamic_totals()
            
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
                Constants.cb_1_power_Dyn, Constants.cb_2_power_Dyn, Constants.cb_3_power_Dyn,
                Constants.cb_4_power_Dyn, Constants.cb_5_power_Dyn
            ]
            
            monthly_cost_df = pd.DataFrame(index=sorted(self.data['month'].unique(), key=lambda x: pd.to_datetime(x, format='%B')), columns=blok_labels)
            monthly_cost_df.index.name = 'Month'
            
            for blok_index, blok_label in enumerate(blok_labels):
                blok_data = self.data[self.data['Blok'] == blok_label]
                
                for month, month_data in blok_data.groupby('month'):
                    energy_quantity = month_data['Total Energija A+'].sum()
                    energy_cost = energy_quantity * energy_prices[blok_index]
                    
                    agreed_power_cost = powers[blok_index] * power_prices[blok_index]
                    
                    power_values = month_data['Total Energija A+'] * 4
                    exceeded_values = power_values[power_values > powers[blok_index]] - powers[blok_index]
                    
                    if not exceeded_values.empty:
                        exceeded_cost = np.sqrt((exceeded_values ** 2).sum()) * power_prices[blok_index] * Constants.fex
                    else:
                        exceeded_cost = 0
                    
                    total_cost = energy_cost
                    
                    monthly_cost_df.loc[month, blok_label] = total_cost

            #monthly_cost_df = monthly_cost_df.fillna(0)
            monthly_cost_df = monthly_cost_df.fillna(0).infer_objects(copy=False)
            monthly_cost_df['Total'] = monthly_cost_df.sum(axis=1)

            total_row = pd.DataFrame(monthly_cost_df.sum(axis=0)).T
            total_row.index = ['Total']
            monthly_cost_df = pd.concat([monthly_cost_df, total_row])

            monthly_cost_df.columns = [f"Čas. blok {blok}" for blok in blok_labels] + ['Total']

            monthly_cost_df.index.name = "Stroški omrežnine 5.ČB brez DDV [€]"
            
            logging.info(f"Calculated monthly total cost table with energy, agreed power, and exceeded power costs for dynamic simulation: \n{monthly_cost_df}")
            return monthly_cost_df

        except Exception as e:
            logging.error(f"Failed to calculate monthly total cost for dynamic power table: {e}")
            raise

    def generate_total_energy_summary(self):
        """
        Generates a total energy summary with the following columns:
        - Proizvedena: Total energy produced by the solar system (SE proizvodnja).
        - Direktno porabljena: Directly consumed energy (Energija A+).
        - Predana (viški): Energy sent to the grid (from simulacija_A_minus.loc['Skupaj']).
        - Prevzeta: Total energy taken from the grid (from simulacija_A_plus.loc['Skupaj']).
        - Razlika iz omrežja: Difference between energy taken from and sent to the grid (Prevzeta - Predana (viški)).
        """
        try:
            self.data['SE proizvodnja'] = pd.to_numeric(self.data['SE proizvodnja'], errors='coerce').fillna(0)
            self.data['Simulacija Energija A+'] = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce').fillna(0)
            self.data['Simulacija Energija A-'] = pd.to_numeric(self.data['Simulacija Energija A-'], errors='coerce').fillna(0)

            simulacija_A_plus, simulacija_A_minus = self.group_dynamic_simulacija_energy()

            if 'Skupaj' not in simulacija_A_plus.index:
                simulacija_A_plus.loc['Skupaj'] = simulacija_A_plus.sum()
            if 'Skupaj' not in simulacija_A_minus.index:
                simulacija_A_minus.loc['Skupaj'] = simulacija_A_minus.sum()

            prevzeta = simulacija_A_plus.loc['Skupaj', 'Skupaj']
            predana_viski = simulacija_A_minus.loc['Skupaj', 'Skupaj']

            proizvedena = self.data['SE proizvodnja'].sum()
            direktno_porabljena = self.data['Energija A+'].sum()
            razlika_iz_omrezja = prevzeta - predana_viski

            summary = {
                "Proizvedena": [f"{proizvedena:.2f}"],
                "Direktno porabljena": [f"{direktno_porabljena:.2f}"],
                "Predana (viški)": [f"{predana_viski:.2f}"],
                "Prevzeta": [f"{prevzeta:.2f}"],
                "Razlika iz omrežja": [f"{razlika_iz_omrezja:.2f}"]
            }

            summary_table = pd.DataFrame.from_dict(summary, orient='index', columns=['Energija [kWh]'])

            logging.info("Generated total energy summary successfully.")
            return summary_table

        except Exception as e:
            logging.error(f"Failed to generate total energy summary: {e}")
            raise

    def export_to_excel(self):
        """
        Exports the dynamic simulation data and summaries to an Excel file as a BytesIO object.
        15-Minute Data ima enako strukturo kot pri HSE/Net metering:
        Časovna značka, Energija A+, Energija A-, SE proizvodnja,
        Net Energija A+, Simulacija Energija A+, Simulacija Energija A-,
        Battery Level, To Battery, Discharged to Grid, To Grid, From Grid
        """
        try:
            columns_to_export = [
                'Časovna značka',
                'Energija A+',
                'Energija A-',
                'SE proizvodnja',
                'Net Energija A+',
                'Simulacija Energija A+',
                'Simulacija Energija A-',
                'Battery Level',
                'Charged from Solar',
                'Charged from Grid',
                'To Battery',
                'Discharged to Consumption',
                'Discharged to Grid',
                'To Grid',
                'From Grid'
            ]


            base_numeric_cols = [
                'Energija A+',
                'Energija A-',
                'SE proizvodnja',
                'Simulacija Energija A+',
                'Simulacija Energija A-',
                'Battery Level',
                'Charged from Grid',
                'Charged from Solar',
                'Discharged to Consumption',
                'Discharged to Grid',
                'Total Energija A+',
                'Total Energija A-'
            ]
            for col in base_numeric_cols:
                if col in self.data.columns:
                    self.data[col] = pd.to_numeric(self.data[col], errors='coerce').fillna(0.0)
                else:
                    self.data[col] = 0.0

            if 'Net Energija A+' not in self.data.columns:
                if all(c in self.data.columns for c in ['Total consumption', 'Total SE']):
                    self.data['Net Energija A+'] = (
                        pd.to_numeric(self.data['Total consumption'], errors='coerce').fillna(0.0)
                        - pd.to_numeric(self.data['Total SE'], errors='coerce').fillna(0.0)
                    )
                else:
                    self.data['Net Energija A+'] = (
                        self.data['Simulacija Energija A+'] - self.data['Simulacija Energija A-']
                    )


            self.data['Battery Level'] = pd.to_numeric(self.data['Battery Level'], errors='coerce').fillna(0.0)


            losses = Constants.izgube
            self.data['To Battery'] = self.data['Charged from Grid'] * (1.0 - losses)

            self.data['Discharged to Grid'] = pd.to_numeric(
                self.data['Discharged to Grid'], errors='coerce'
            ).fillna(0.0)


            if 'Total Energija A-' not in self.data.columns or (
                self.data['Total Energija A-'].abs().sum() == 0
            ):
                self.data['Total Energija A-'] = (
                    self.data['Simulacija Energija A-'] + self.data['Discharged to Grid']
                )

            self.data['To Grid'] = self.data['Total Energija A-']


            self._ensure_dynamic_totals()
            self.data["From Grid"] = self.data["Total Energija A+"]


            for col in columns_to_export:
                if col not in self.data.columns:
                    if col == 'Časovna značka':
                        continue
                    self.data[col] = 0.0

            excel_buffer = BytesIO()
            with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:

                self.data[columns_to_export].to_excel(writer, index=False, sheet_name='15-Minute Data')

                summary_sheets = {
                    'Monthly Costs': self.group_dynamic_energy_by_month_with_costs(),
                    'Power Table': self.generate_dynamic_simulation_power_table(),
                    'Total Energy Summary': self.generate_total_energy_summary()
                }

                if self.bsp_energija is not None:
                    summary_sheets['BSP Energy Summary'] = self.bsp_energija
                else:
                    pd.DataFrame(
                        {"Note": ["BSP data not available in this simulation."]}
                    ).to_excel(writer, index=False, sheet_name='BSP Data Note')

                for sheet_name, summary_df in summary_sheets.items():
                    summary_df.to_excel(writer, sheet_name=sheet_name)

            excel_buffer.seek(0)
            logging.info("Dynamic Excel data exported to memory with HSE-like 15-min structure.")
            return excel_buffer
        except Exception as e:
            logging.error(f"Failed to export dynamic data to Excel: {e}")
            raise


    def export_15min_to_excel(self):
        """
        Exports 15-minute raw data for Dynamic simulation to an Excel file.
        15-Minute Data ima enako strukturo kot pri HSE/Net metering,
        brez BSP stolpca:

        Časovna značka, Energija A+, Energija A-, SE proizvodnja,
        Net Energija A+, Simulacija Energija A+, Simulacija Energija A-,
        Battery Level, To Battery, Discharged to Grid, To Grid, From Grid
        """
        try:
            columns_base = [
                'Časovna značka',
                'Energija A+',
                'Energija A-',
                'SE proizvodnja',
                'Net Energija A+',
                'Simulacija Energija A+',
                'Simulacija Energija A-',
                'Battery Level',
                'Charged from Solar',
                'Charged from Grid',
                'To Battery',
                'Discharged to Consumption',
                'Discharged to Grid',
                'To Grid',
                'From Grid'
            ]

            base_numeric_cols = [
                'Energija A+',
                'Energija A-',
                'SE proizvodnja',
                'Simulacija Energija A+',
                'Simulacija Energija A-',
                'Battery Level',
                'Charged from Grid',
                'Charged from Solar',
                'Discharged to Consumption',
                'Discharged to Grid',
                'Total Energija A+',
                'Total Energija A-'
            ]
            for col in base_numeric_cols:
                if col in self.data.columns:
                    self.data[col] = pd.to_numeric(self.data[col], errors='coerce').fillna(0.0)
                else:
                    self.data[col] = 0.0

            # Net Energija A+
            if 'Net Energija A+' not in self.data.columns:
                if all(c in self.data.columns for c in ['Total consumption', 'Total SE']):
                    self.data['Net Energija A+'] = (
                        pd.to_numeric(self.data['Total consumption'], errors='coerce').fillna(0.0)
                        - pd.to_numeric(self.data['Total SE'], errors='coerce').fillna(0.0)
                    )
                else:
                    self.data['Net Energija A+'] = (
                        self.data['Simulacija Energija A+'] - self.data['Simulacija Energija A-']
                    )

            self._ensure_dynamic_totals()

            # Poskrbimo, da vsi ciljni stolpci obstajajo
            for col in columns_base:
                if col not in self.data.columns:
                    if col == 'Časovna značka':
                        continue
                    self.data[col] = 0.0

            export_df = self.data[columns_base].copy()

            excel_buffer = BytesIO()
            with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
                export_df.to_excel(writer, index=False, sheet_name='15-Minute Data')

            excel_buffer.seek(0)
            logging.info("Dynamic 15-min data exported to memory (HSE-like structure, brez BSP).")
            return excel_buffer

        except Exception as e:
            logging.error(f"Failed to export Dynamic 15-min data to Excel: {e}")
            raise
