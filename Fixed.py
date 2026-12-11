# Fixed.py

import pandas as pd
import numpy as np
import logging
from HSE_Net_Metering import HSENetMetering
from constants import Constants
from battery_capacity import economic_battery_capacity_from_constants
from io import BytesIO
from data_analyzer import build_ken_power_table
from contract_pricing import (
    EnergyContract,
    calculate_contract_interval_costs,
)

class Fixed:
    """
    Performs fixed calculations for energy simulation, including battery storage, based on Simulacija Energija A+ and Simulacija Energija A-.
    """

    def __init__(self, data: pd.DataFrame, contract: EnergyContract):
        """
        Initializes the Fixed class with raw input data without applying net metering calculations.

        Args:
            data (pd.DataFrame): The raw input data containing energy measurements.
        """

        self.data = data.copy()
        self.contract = contract
        self.contract_interval_costs = None
        self.hse_net_metering = HSENetMetering(self.data)


        if self.data is None or self.data.empty:
            logging.error("Fixed initialization failed: Input data is None or empty.")
            raise ValueError("Input data is None or empty.")



    def group_fixed_energy_by_month_with_costs(self):
        """
        Groups the energy consumption (Simulacija Energija A+) by month for the fixed simulation.
        Uses 'Skupaj' from simulacija_A_plus as 'Odjem' and 'Skupaj' from simulacija_A_minus as 'Oddaja'.

        Energijo vrednoti po isti pogodbi kot ostale scenarije:
        prevzem = SPOT + pribitek, oddaja = SPOT - pribitek.
        NEW: Calculates VT/MT monthly sums from 'Total Energija A+' (after battery effects)
            and appends the columns at the end of the table:
            - 'Prevzeto po VT (kWh)'
            - 'Prevzeto po MT (kWh)'
        """
        try:
            # Ensure numerics
            self.data['Simulacija Energija A+'] = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce')
            self.data['Simulacija Energija A-'] = pd.to_numeric(self.data['Simulacija Energija A-'], errors='coerce')

            # Total A+ should already include battery effects (charging/discharging)
            if 'Total Energija A+' in self.data.columns:
                a_plus_total = pd.to_numeric(self.data['Total Energija A+'], errors='coerce').fillna(0.0)
            else:
                # fallback (shouldn't happen if simulate_fixed_battery ran)
                a_plus_total = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce').fillna(0.0)

            # Month label to align with existing grouping
            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')

            # Your existing monthly aggregates (their index order is the one we align to)
            simulacija_A_plus, simulacija_A_minus = self.group_fixed_simulation()

            grouped_data_tariff = pd.DataFrame({
                'Odjem':  simulacija_A_plus['Skupaj'],
                'Oddaja': simulacija_A_minus['Skupaj']
            })


            # VT = Mon–Fri between 06:00 (inclusive) and 22:00 (exclusive); else MT
            times    = self.data['Časovna značka'].dt.time
            weekdays = self.data['Časovna značka'].dt.weekday  # 0=Mon ... 6=Sun

            import datetime
            vt_mask = (weekdays <= 4) & (times >= datetime.time(6, 0)) & (times < datetime.time(22, 0))

            vt_series = a_plus_total.where(vt_mask, 0.0)
            mt_series = a_plus_total.where(~vt_mask, 0.0)

            vt_by_month = vt_series.groupby(self.data['month']).sum()
            mt_by_month = mt_series.groupby(self.data['month']).sum()


            grouped_data_tariff['Prevzeto po VT (kWh)'] = vt_by_month.reindex(grouped_data_tariff.index, fill_value=0.0)
            grouped_data_tariff['Prevzeto po MT (kWh)'] = mt_by_month.reindex(grouped_data_tariff.index, fill_value=0.0)

            # ---------- Pogodbeni stroški po dejanskih intervalih ----------
            export_total = pd.to_numeric(
                self.data.get('Total Energija A-', self.data['Simulacija Energija A-']),
                errors='coerce',
            ).fillna(0.0)
            dataframe = self.data
            import_series = a_plus_total
            export_series = export_total
            interval_costs = calculate_contract_interval_costs(
                dataframe=dataframe,
                import_energy=import_series,
                export_energy=export_series,
                contract=self.contract,
            )
            self.contract_interval_costs = interval_costs
            monthly_import_cost = interval_costs['Strošek prevzema [€]'].groupby(
                self.data['month']
            ).sum()
            monthly_export_revenue = interval_costs['Prihodek oddaje [€]'].groupby(
                self.data['month']
            ).sum()

            grouped_data_tariff['SPOT + pribitek - prevzem €'] = (
                monthly_import_cost.reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff['SPOT - oddaja €'] = -(
                monthly_export_revenue.reindex(grouped_data_tariff.index, fill_value=0.0)
            )
            grouped_data_tariff['SPOT - neto €'] = (
                grouped_data_tariff['SPOT + pribitek - prevzem €']
                + grouped_data_tariff['SPOT - oddaja €']
            )
            for cost_column in [
                'SPOT + pribitek - prevzem €',
                'SPOT - oddaja €',
                'SPOT - neto €',
            ]:
                grouped_data_tariff.at['Skupaj', cost_column] = (
                    grouped_data_tariff.loc[
                        grouped_data_tariff.index != 'Skupaj', cost_column
                    ].sum()
                )

            total_consumption = grouped_data_tariff['Odjem']

            grouped_data_tariff['Trosarina II']                        = total_consumption * Constants.trosarina
            grouped_data_tariff['Prispevek za energetsko učinkovitost'] = total_consumption * Constants.prispevek_EnU
            grouped_data_tariff['Prispevek OVE+SPTE']                  = Constants.cb_1_power_Fix * Constants.prispevek_OVE_SPTO
            grouped_data_tariff['Prispevek DelOp']                     = total_consumption * Constants.prispevek_DelOp
            grouped_data_tariff['Fiksni del - pavšal']                 = Constants.fix_del_et

            # Totals row
            grouped_data_tariff.at['Skupaj', 'Fiksni del - pavšal']      = grouped_data_tariff.loc[grouped_data_tariff.index[:-1], 'Fiksni del - pavšal'].sum()
            grouped_data_tariff.at['Skupaj', 'Prispevek OVE+SPTE']       = grouped_data_tariff['Prispevek OVE+SPTE'].sum()
            grouped_data_tariff.at['Skupaj', 'Prevzeto po VT (kWh)']     = grouped_data_tariff.loc[grouped_data_tariff.index[:-1], 'Prevzeto po VT (kWh)'].sum()
            grouped_data_tariff.at['Skupaj', 'Prevzeto po MT (kWh)']     = grouped_data_tariff.loc[grouped_data_tariff.index[:-1], 'Prevzeto po MT (kWh)'].sum()

            relevant_columns = [
                'SPOT + pribitek - prevzem €', 'SPOT - oddaja €', 'Trosarina II',
                'Prispevek za energetsko učinkovitost', 'Prispevek OVE+SPTE',
                'Prispevek DelOp', 'Fiksni del - pavšal'
            ]
            grouped_data_tariff['Skupaj brez DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1)
            grouped_data_tariff['z DDV']           = grouped_data_tariff['Skupaj brez DDV'] * (1 + Constants.davek)
            grouped_data_tariff['DDV']             = Constants.davek

            grouped_data_tariff.index.name = "Podatki od dobavitelja"

            cols = list(grouped_data_tariff.columns)
            tail = ['Prevzeto po VT (kWh)', 'Prevzeto po MT (kWh)']
            for c in tail:
                if c in cols:
                    cols.remove(c)
            cols.extend(tail)
            grouped_data_tariff = grouped_data_tariff[cols]

            return grouped_data_tariff

        except Exception as e:
            logging.error(f"Failed to group fixed data by month with costs: {e}")
            raise




    def simulate_fixed_battery(self):
        """
        Fiksni režim + nočno polnjenje iz omrežja (22:30–05:30, enakomerno):
        - V nočnem oknu se baterija samo polni; pokrivanje porabe je dovoljeno šele od 06:00.
        - Pre-loss energija za nočno polnjenje se doda k Total Energija A+ in tudi k Simulacija A+ (za kompatibilnost z exporterjem).
        - 'To Battery' = (Solar To Battery + Grid To Battery) [po izgubah].
        - Vedno ustvarimo in polnimo stolpca 'Solar Used for Battery' in 'Grid Used for Battery' (pre-loss).
        """
        import datetime
        import pandas as pd

        base_cols = [
            'Battery Level','Solar To Battery','Grid To Battery','To Battery',
            'Covered by Battery','Presežena oddaja','Grid Used for Battery',
            'Solar Used for Battery','Total Energija A+','Total Energija A-'
        ]
        for c in base_cols:
            if c not in self.data.columns:
                self.data[c] = 0.0

        battery_capacity = economic_battery_capacity_from_constants(Constants)
        current_battery  = 0.0
        total_energy_in  = 0.0
        losses           = Constants.izgube
        eff_in           = (1 - losses)

        # Močnostna omejitev baterije:
        # max energija v 15 min = moč baterije [kW] * 0,25 h
        max_battery_energy_per_interval = (
            float(Constants.moc_HEE) * float(getattr(Constants, "casovni_korak_h", 0.25))
        )

        max_charge_to_battery_internal = max_battery_energy_per_interval * eff_in

        count_exceeded    = 0
        sum_excess_energy = 0.0
        high_season_months = {'January','February','November','December'}

        # Rezanje konic mora delovati tudi brez SE. V tem primeru se BHEE
        # ponoči pripravi s polnjenjem iz omrežja, četudi uporabnik ni izbral
        # ločenega režima 'polnjenje tudi iz omrežja'.
        grid_charging_enabled = bool(
            Constants.grid_charging_HEE or Constants.peak_shave_status
        )

        def in_grid_window(ts):
            t = ts.time()
            return (t >= datetime.time(22,30)) or (t <= datetime.time(5,30))

        def discharging_allowed(ts):
            # Če polnjenje iz omrežja ni vključeno, je praznjenje dovoljeno ves čas.
            if not grid_charging_enabled:
                return True

            # Če je grid charging vključen, praznjenje dovoli šele od 06:15 dalje
            return ts.time() >= datetime.time(6, 15)

        def remaining_slots_in_window(current_ts):
            # konec okna je 05:30 "današnjega" jutra (če smo po polnoči) ali jutri (če smo >= 22:30)
            if current_ts.time() >= datetime.time(22,30):
                end_date = (current_ts + pd.Timedelta(days=1)).date()
            else:
                end_date = current_ts.date()
            end_dt = datetime.datetime.combine(end_date, datetime.time(5,30))
            window_end = pd.Timestamp(end_dt, tz=current_ts.tz) if current_ts.tz is not None else pd.Timestamp(end_dt)
            if current_ts > window_end:
                return 0
            delta = window_end - current_ts
            return int(delta / pd.Timedelta(minutes=15)) + 1

        battery_active_from = getattr(Constants, "BHEE_ACTIVE_FROM", None)
        battery_active_from = (
            pd.Timestamp(battery_active_from)
            if battery_active_from is not None
            else None
        )
        activation_initial_fraction = float(
            max(0.0, min(1.0, getattr(Constants, "BHEE_INITIAL_USABLE_FRACTION", 0.0)))
        )
        battery_initialized_after_activation = battery_active_from is None

        # Fast path only for the ordinary, unambiguous float64 tables.
        # Other input representations retain the original implementation.
        required_inputs = ['Simulacija Energija A+', 'Simulacija Energija A-']
        if (
            not self.data.index.is_unique
            or not self.data.columns.is_unique
            or any(self.data[c].dtype != np.dtype('float64') for c in base_cols + required_inputs)
        ):
            return self._simulate_fixed_battery_reference()
        output_values = {c: self.data[c].tolist() for c in base_cols}
        import_values = self.data['Simulacija Energija A+'].tolist()
        export_values = self.data['Simulacija Energija A-'].tolist()
        timestamps = self.data['Časovna značka'].tolist()
        for idx, (ts, cons_base, surplus) in enumerate(zip(timestamps, import_values, export_values)):
            month_str = ts.strftime('%B')
            is_high   = Constants.peak_shave_status and (month_str in high_season_months)


            cons_kw   = cons_base * 4

            if (
                battery_active_from is not None
                and pd.Timestamp(ts) < battery_active_from
            ):
                # Obstoječa BHEE pred datumom vključitve še ne obstaja.
                current_battery = 0.0
                for column in [
                    'Battery Level', 'Solar To Battery', 'Grid To Battery',
                    'To Battery', 'Covered by Battery', 'Grid Used for Battery',
                    'Solar Used for Battery'
                ]:
                    output_values[column][idx] = 0.0
                output_values['Total Energija A+'][idx] = max(0.0, cons_base)
                to_grid = max(0.0, surplus)
                if to_grid > Constants.limita_oddaja:
                    exceeded = to_grid - Constants.limita_oddaja
                    output_values['Presežena oddaja'][idx] = exceeded
                    count_exceeded += 1
                    sum_excess_energy += exceeded
                    to_grid = Constants.limita_oddaja
                else:
                    output_values['Presežena oddaja'][idx] = 0.0
                output_values['Total Energija A-'][idx] = to_grid
                continue

            if not battery_initialized_after_activation:
                current_battery = battery_capacity * activation_initial_fraction
                battery_initialized_after_activation = True

            solar_to_batt_int = 0.0         
            grid_to_batt_int  = 0.0            
            solar_pre_loss    = 0.0            
            grid_pre_loss     = 0.0            
            covered           = 0.0

            if surplus > 0:
                free_space = battery_capacity - current_battery
                solar_pre_loss = min(
                    surplus,
                    free_space / eff_in if eff_in > 0 else 0.0,
                    max_battery_energy_per_interval,
                )

                solar_to_batt_int = solar_pre_loss * eff_in

                if solar_to_batt_int > 0:
                    current_battery += solar_to_batt_int
                    total_energy_in += solar_to_batt_int

            did_grid_charge = False
            if grid_charging_enabled and in_grid_window(ts):
                slots_left = remaining_slots_in_window(ts)
                free_space = battery_capacity - current_battery
                if free_space > 1e-9 and slots_left > 0:
                    per_step_int = min(
                        free_space / slots_left,
                        max_charge_to_battery_internal,
                    )
                    if per_step_int > 0:
                        grid_to_batt_int = per_step_int
                        grid_pre_loss    = grid_to_batt_int / eff_in
                        current_battery += grid_to_batt_int
                        total_energy_in += grid_to_batt_int
                        did_grid_charge  = True

                        import_values[idx] = cons_base + grid_pre_loss
                        cons_base = cons_base + grid_pre_loss


            if discharging_allowed(ts) and not did_grid_charge:
                if is_high:
                    if cons_kw > Constants.peak_shave_power:
                        max_allowed  = Constants.peak_shave_power / 4
                        excess       = max(cons_base - max_allowed, 0.0)
                        max_discharge = min(
                            current_battery * eff_in,
                            max_battery_energy_per_interval,
                        )
                        covered = min(excess, max_discharge)
                else:
                    if cons_base > 0:
                        max_discharge = min(
                            current_battery * eff_in,
                            max_battery_energy_per_interval,
                        )
                        covered = min(cons_base, max_discharge)

                if covered > 0:
                    current_battery -= covered / eff_in


            current_battery = max(0.0, min(current_battery, battery_capacity))
            output_values['Battery Level'][idx]           = current_battery
            output_values['Solar To Battery'][idx]        = solar_to_batt_int
            output_values['Grid To Battery'][idx]         = grid_to_batt_int
            output_values['To Battery'][idx]              = solar_to_batt_int + grid_to_batt_int
            output_values['Covered by Battery'][idx]      = covered
            output_values['Solar Used for Battery'][idx]  = solar_pre_loss      # pre-loss sonce
            output_values['Grid Used for Battery'][idx]   = grid_pre_loss       # pre-loss omrežje


            to_grid = max(surplus - solar_pre_loss, 0.0)
            if to_grid > Constants.limita_oddaja:
                output_values['Presežena oddaja'][idx] = to_grid - Constants.limita_oddaja
                count_exceeded += 1
                sum_excess_energy += (to_grid - Constants.limita_oddaja)
                to_grid = Constants.limita_oddaja
            else:
                output_values['Presežena oddaja'][idx] = 0.0
            output_values['Total Energija A-'][idx] = to_grid


            total_a_plus = cons_base - covered
            if total_a_plus < 0:
                total_a_plus = 0.0
            output_values['Total Energija A+'][idx] = total_a_plus

        for column in base_cols:
            self.data[column] = np.asarray(output_values[column], dtype=np.float64)
        self.data['Simulacija Energija A+'] = np.asarray(import_values, dtype=np.float64)

        # statistika ciklov
        battery_cycles = (total_energy_in / battery_capacity) if battery_capacity > 0 else 0.0

        print("---------------------------------------")
        print("Fiksni režim / rezanje konic z nočnim polnjenjem po potrebi")
        print(f"Total battery cycles: {battery_cycles:.2f}")
        print(f"Presežene oddaje: {count_exceeded}")
        print(f"Vsota presežene energije: {sum_excess_energy:.2f} kWh")

        return (
            self.data[['Časovna značka',
                    'Net Energija A+',
                    'Simulacija Energija A+',
                    'Total Energija A+',
                    'Simulacija Energija A-',
                    'Total Energija A-',
                    'Battery Level',
                    'Solar To Battery','Grid To Battery','To Battery',
                    'Solar Used for Battery','Grid Used for Battery',
                    'Covered by Battery','Presežena oddaja']],
            battery_cycles
        )


    def _simulate_fixed_battery_reference(self):
        """
        Fiksni režim + nočno polnjenje iz omrežja (22:30–05:30, enakomerno):
        - V nočnem oknu se baterija samo polni; pokrivanje porabe je dovoljeno šele od 06:00.
        - Pre-loss energija za nočno polnjenje se doda k Total Energija A+ in tudi k Simulacija A+ (za kompatibilnost z exporterjem).
        - 'To Battery' = (Solar To Battery + Grid To Battery) [po izgubah].
        - Vedno ustvarimo in polnimo stolpca 'Solar Used for Battery' in 'Grid Used for Battery' (pre-loss).
        """
        import datetime
        import pandas as pd

        base_cols = [
            'Battery Level','Solar To Battery','Grid To Battery','To Battery',
            'Covered by Battery','Presežena oddaja','Grid Used for Battery',
            'Solar Used for Battery','Total Energija A+','Total Energija A-'
        ]
        for c in base_cols:
            if c not in self.data.columns:
                self.data[c] = 0.0

        battery_capacity = economic_battery_capacity_from_constants(Constants)
        current_battery  = 0.0
        total_energy_in  = 0.0
        losses           = Constants.izgube
        eff_in           = (1 - losses)

        # Močnostna omejitev baterije:
        # max energija v 15 min = moč baterije [kW] * 0,25 h
        max_battery_energy_per_interval = (
            float(Constants.moc_HEE) * float(getattr(Constants, "casovni_korak_h", 0.25))
        )

        max_charge_to_battery_internal = max_battery_energy_per_interval * eff_in

        count_exceeded    = 0
        sum_excess_energy = 0.0
        high_season_months = {'January','February','November','December'}

        # Rezanje konic mora delovati tudi brez SE. V tem primeru se BHEE
        # ponoči pripravi s polnjenjem iz omrežja, četudi uporabnik ni izbral
        # ločenega režima 'polnjenje tudi iz omrežja'.
        grid_charging_enabled = bool(
            Constants.grid_charging_HEE or Constants.peak_shave_status
        )

        def in_grid_window(ts):
            t = ts.time()
            return (t >= datetime.time(22,30)) or (t <= datetime.time(5,30))

        def discharging_allowed(ts):
            # Če polnjenje iz omrežja ni vključeno, je praznjenje dovoljeno ves čas.
            if not grid_charging_enabled:
                return True

            # Če je grid charging vključen, praznjenje dovoli šele od 06:15 dalje
            return ts.time() >= datetime.time(6, 15)

        def remaining_slots_in_window(current_ts):
            # konec okna je 05:30 "današnjega" jutra (če smo po polnoči) ali jutri (če smo >= 22:30)
            if current_ts.time() >= datetime.time(22,30):
                end_date = (current_ts + pd.Timedelta(days=1)).date()
            else:
                end_date = current_ts.date()
            end_dt = datetime.datetime.combine(end_date, datetime.time(5,30))
            window_end = pd.Timestamp(end_dt, tz=current_ts.tz) if current_ts.tz is not None else pd.Timestamp(end_dt)
            if current_ts > window_end:
                return 0
            delta = window_end - current_ts
            return int(delta / pd.Timedelta(minutes=15)) + 1

        battery_active_from = getattr(Constants, "BHEE_ACTIVE_FROM", None)
        battery_active_from = (
            pd.Timestamp(battery_active_from)
            if battery_active_from is not None
            else None
        )
        activation_initial_fraction = float(
            max(0.0, min(1.0, getattr(Constants, "BHEE_INITIAL_USABLE_FRACTION", 0.0)))
        )
        battery_initialized_after_activation = battery_active_from is None

        for idx, row in self.data.iterrows():
            ts        = row['Časovna značka']
            month_str = ts.strftime('%B')
            is_high   = Constants.peak_shave_status and (month_str in high_season_months)


            cons_base = float(row['Simulacija Energija A+'])
            surplus   = float(row['Simulacija Energija A-'])
            cons_kw   = cons_base * 4

            if (
                battery_active_from is not None
                and pd.Timestamp(ts) < battery_active_from
            ):
                # Obstoječa BHEE pred datumom vključitve še ne obstaja.
                current_battery = 0.0
                for column in [
                    'Battery Level', 'Solar To Battery', 'Grid To Battery',
                    'To Battery', 'Covered by Battery', 'Grid Used for Battery',
                    'Solar Used for Battery'
                ]:
                    self.data.at[idx, column] = 0.0
                self.data.at[idx, 'Total Energija A+'] = max(0.0, cons_base)
                to_grid = max(0.0, surplus)
                if to_grid > Constants.limita_oddaja:
                    exceeded = to_grid - Constants.limita_oddaja
                    self.data.at[idx, 'Presežena oddaja'] = exceeded
                    count_exceeded += 1
                    sum_excess_energy += exceeded
                    to_grid = Constants.limita_oddaja
                else:
                    self.data.at[idx, 'Presežena oddaja'] = 0.0
                self.data.at[idx, 'Total Energija A-'] = to_grid
                continue

            if not battery_initialized_after_activation:
                current_battery = battery_capacity * activation_initial_fraction
                battery_initialized_after_activation = True

            solar_to_batt_int = 0.0         
            grid_to_batt_int  = 0.0            
            solar_pre_loss    = 0.0            
            grid_pre_loss     = 0.0            
            covered           = 0.0

            if surplus > 0:
                free_space = battery_capacity - current_battery
                solar_pre_loss = min(
                    surplus,
                    free_space / eff_in if eff_in > 0 else 0.0,
                    max_battery_energy_per_interval,
                )

                solar_to_batt_int = solar_pre_loss * eff_in

                if solar_to_batt_int > 0:
                    current_battery += solar_to_batt_int
                    total_energy_in += solar_to_batt_int

            did_grid_charge = False
            if grid_charging_enabled and in_grid_window(ts):
                slots_left = remaining_slots_in_window(ts)
                free_space = battery_capacity - current_battery
                if free_space > 1e-9 and slots_left > 0:
                    per_step_int = min(
                        free_space / slots_left,
                        max_charge_to_battery_internal,
                    )
                    if per_step_int > 0:
                        grid_to_batt_int = per_step_int
                        grid_pre_loss    = grid_to_batt_int / eff_in
                        current_battery += grid_to_batt_int
                        total_energy_in += grid_to_batt_int
                        did_grid_charge  = True

                        self.data.at[idx, 'Simulacija Energija A+'] = cons_base + grid_pre_loss
                        cons_base = cons_base + grid_pre_loss


            if discharging_allowed(ts) and not did_grid_charge:
                if is_high:
                    if cons_kw > Constants.peak_shave_power:
                        max_allowed  = Constants.peak_shave_power / 4
                        excess       = max(cons_base - max_allowed, 0.0)
                        max_discharge = min(
                            current_battery * eff_in,
                            max_battery_energy_per_interval,
                        )
                        covered = min(excess, max_discharge)
                else:
                    if cons_base > 0:
                        max_discharge = min(
                            current_battery * eff_in,
                            max_battery_energy_per_interval,
                        )
                        covered = min(cons_base, max_discharge)

                if covered > 0:
                    current_battery -= covered / eff_in


            current_battery = max(0.0, min(current_battery, battery_capacity))
            self.data.at[idx, 'Battery Level']           = current_battery
            self.data.at[idx, 'Solar To Battery']        = solar_to_batt_int
            self.data.at[idx, 'Grid To Battery']         = grid_to_batt_int
            self.data.at[idx, 'To Battery']              = solar_to_batt_int + grid_to_batt_int
            self.data.at[idx, 'Covered by Battery']      = covered
            self.data.at[idx, 'Solar Used for Battery']  = solar_pre_loss      # pre-loss sonce
            self.data.at[idx, 'Grid Used for Battery']   = grid_pre_loss       # pre-loss omrežje


            to_grid = max(surplus - solar_pre_loss, 0.0)
            if to_grid > Constants.limita_oddaja:
                self.data.at[idx, 'Presežena oddaja'] = to_grid - Constants.limita_oddaja
                count_exceeded += 1
                sum_excess_energy += (to_grid - Constants.limita_oddaja)
                to_grid = Constants.limita_oddaja
            else:
                self.data.at[idx, 'Presežena oddaja'] = 0.0
            self.data.at[idx, 'Total Energija A-'] = to_grid


            total_a_plus = cons_base - covered
            if total_a_plus < 0:
                total_a_plus = 0.0
            self.data.at[idx, 'Total Energija A+'] = total_a_plus

        # statistika ciklov
        battery_cycles = (total_energy_in / battery_capacity) if battery_capacity > 0 else 0.0

        print("---------------------------------------")
        print("Fiksni režim / rezanje konic z nočnim polnjenjem po potrebi")
        print(f"Total battery cycles: {battery_cycles:.2f}")
        print(f"Presežene oddaje: {count_exceeded}")
        print(f"Vsota presežene energije: {sum_excess_energy:.2f} kWh")

        return (
            self.data[['Časovna značka',
                    'Net Energija A+',
                    'Simulacija Energija A+',
                    'Total Energija A+',
                    'Simulacija Energija A-',
                    'Total Energija A-',
                    'Battery Level',
                    'Solar To Battery','Grid To Battery','To Battery',
                    'Solar Used for Battery','Grid Used for Battery',
                    'Covered by Battery','Presežena oddaja']],
            battery_cycles
        )


    def group_fixed_simulation(self):
        """
        Groups the fixed simulation results, adjusting Simulacija Energija A+ and A- with battery interactions.
        """
        try:

            self.data['Total Energija A+'] = self.data['Simulacija Energija A+'] - self.data['Covered by Battery']
            self.data['Total Energija A-'] = self.data['Simulacija Energija A-'] - self.data['Solar Used for Battery']

            self.data['Total Energija A-'] = self.data['Total Energija A-'].clip(upper=Constants.limita_oddaja)


            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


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

            logging.info("Grouped fixed simulation results by Blok and month.")
            return simulacija_A_plus, simulacija_A_minus

        except Exception as e:
            logging.error(f"Failed to group fixed simulation energy by Blok and month: {e}")
            raise

    def generate_fixed_simulation_power_table(self):
        """
        Generates a power table based on the fixed simulation with battery interactions for Total Energija A+.
        """
        try:
            self.data['Total Energija A+'] = self.data['Simulacija Energija A+'] - self.data['Covered by Battery']

            blok_labels = ['1', '2', '3', '4', '5']
            months_per_blok = (
                self.data.groupby('Blok')['month']
                .nunique()
                .reindex(blok_labels)
                .fillna(0)
                .astype(int) 
                .infer_objects(copy=False)
            )

            prices = [
                Constants.cb_1_power_price, Constants.cb_2_power_price, Constants.cb_3_power_price,
                Constants.cb_4_power_price, Constants.cb_5_power_price
            ]
            powers = [
                Constants.cb_1_power_Fix, Constants.cb_2_power_Fix, Constants.cb_3_power_Fix,
                Constants.cb_4_power_Fix, Constants.cb_5_power_Fix
            ]


            max_powers = (self.data.groupby('Blok')['Total Energija A+'].max().reindex(blok_labels).fillna(0)) * 4
            differences = (max_powers - powers).clip(lower=0)
            power_costs = months_per_blok.values * powers * prices


            strosek_presezene_moci = []
            for i, blok in enumerate(blok_labels):
                blok_data = self.data[self.data['Blok'] == blok]
                monthly_costs = []
                for month, month_data in blok_data.groupby('month'):
                    power_values = month_data['Total Energija A+'] * 4
                    exceeded_power = power_values[power_values > powers[i]] - powers[i]
                    if not exceeded_power.empty:
                        exceeded_cost = np.sqrt((exceeded_power ** 2).sum())
                        exceeded_cost *= prices[i] * Constants.fex
                        monthly_costs.append(exceeded_cost)
                    else:
                        monthly_costs.append(0)
                strosek_presezene_moci.append(sum(monthly_costs))


            energy_prices = [
                Constants.cb_1_energy_price, Constants.cb_2_energy_price, Constants.cb_3_energy_price,
                Constants.cb_4_energy_price, Constants.cb_5_energy_price
            ]
            strosek_za_energijo = []
            for i, blok in enumerate(blok_labels):
                total_energy = self.data[self.data['Blok'] == blok]['Total Energija A+'].sum()
                energy_cost = total_energy * energy_prices[i]
                strosek_za_energijo.append(energy_cost)


            skupni_stroski = [
                power_costs[i] + strosek_presezene_moci[i] + strosek_za_energijo[i]
                for i in range(len(blok_labels))
            ]


            ddv_factor = 1 + Constants.davek
            #strosek_za_dogovorjeno_moc_ddv = power_costs * ddv_factor
            #strosek_za_presezeno_moc_ddv = np.array(strosek_presezene_moci) * ddv_factor
            #skupni_stroski_ddv = np.array(skupni_stroski) * ddv_factor


            power_table = pd.DataFrame({
                'Časovni blok': blok_labels,
                'Število mesecev': months_per_blok.values,
                'Tarifna postavka za moc [€/kW/mesec]': prices,
                'Dogovorjena moc': powers,
                'Najvecja dosezena moc': max_powers.values,
                'Presesena moc': differences.values,
                'Strosek za dogovorjeno moc': power_costs,
                'Strosek za presezeno moc': strosek_presezene_moci,
                'Strosek za prevzeto energijo': strosek_za_energijo,
                'Skupni stroški': skupni_stroski,
                #'Strosek za dogovorjeno moc + DDV': strosek_za_dogovorjeno_moc_ddv,
                #'Strosek za presezeno moc + DDV': strosek_za_presezeno_moc_ddv,
                #'Skupni strosek + DDV': skupni_stroski_ddv
            })


            power_table.loc['Skupno'] = [
                'Skupno', '', '', '', '', '', 
                sum(power_costs), sum(strosek_presezene_moci), sum(strosek_za_energijo), sum(skupni_stroski),
                #sum(strosek_za_dogovorjeno_moc_ddv), sum(strosek_za_presezeno_moc_ddv), sum(skupni_stroski_ddv)
            ]

            logging.info(f"Generated fixed simulation power table with Skupni stroški and DDV: \n{power_table}")
            return power_table.reset_index(drop=True)

        except Exception as e:
            logging.error(f"Failed to generate fixed simulation power table with Skupni stroški and DDV: {e}")
            raise

    def generate_fixed_simulation_power_table_Ken(self):
        try:
            self.data['Total Energija A+'] = self.data['Simulacija Energija A+'] - self.data['Covered by Battery']
            power_table_Ken = build_ken_power_table(
                self.data,
                'Total Energija A+',
                [
                    Constants.cb_1_power_Fix,
                    Constants.cb_2_power_Fix,
                    Constants.cb_3_power_Fix,
                    Constants.cb_4_power_Fix,
                    Constants.cb_5_power_Fix,
                ],
            )
            logging.info(f"Generated fixed Ken power table:\n{power_table_Ken}")
            return power_table_Ken.reset_index(drop=True)
        except Exception as e:
            logging.error(f"Failed to generate fixed Ken power table: {e}")
            raise

    def generate_monthly_fixed_power_costs_table(self):
        """
        Calculates the monthly total cost for each block, including:
        - Energy cost based on summed 'Total Energija A+' and energy prices.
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
                Constants.cb_1_power_Fix, Constants.cb_2_power_Fix, Constants.cb_3_power_Fix,
                Constants.cb_4_power_Fix, Constants.cb_5_power_Fix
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
            
            logging.info(f"Calculated monthly total cost table with energy, agreed power, and exceeded power costs: \n{monthly_cost_df}")
            return monthly_cost_df

        except Exception as e:
            logging.error(f"Failed to calculate monthly total cost with exceeded power: {e}")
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

            simulacija_A_plus, simulacija_A_minus = self.group_fixed_simulation()

            if 'Skupaj' not in simulacija_A_plus.index:
                simulacija_A_plus.loc['Skupaj'] = simulacija_A_plus.sum()
            if 'Skupaj' not in simulacija_A_minus.index:
                simulacija_A_minus.loc['Skupaj'] = simulacija_A_minus.sum()

            porabljena = self.data['Total consumption'].sum()
            proizvedena = self.data['SE proizvodnja'].sum()
            SE_to_HEE = self.data['To Battery'].sum()*(1+Constants.izgube)
            SE_to_grid = self.data['Total Energija A-'].sum()
            direktno_porabljena = porabljena - self.data['Simulacija Energija A+'].sum()
            HEE_to_grid = 0.0
            HEE_to_house = self.data['To Battery'].sum()*(1-Constants.izgube)
            prevzeta = self.data['Total Energija A+'].sum()
            razlika_iz_omrezja = SE_to_grid - prevzeta

            summary = {
                "Potreba": [f"{porabljena:.2f}".replace(".", ",")],
                "Proizvodnja": [f"{proizvedena:.2f}".replace(".", ",")],
                "Iz SE v baterijo": [f"{SE_to_HEE:.2f}".replace(".", ",")],
                "Iz SE v omrežje": [f"{SE_to_grid:.2f}".replace(".", ",")],
                "Iz SE v hišo": [f"{direktno_porabljena:.2f}".replace(".", ",")],
                "Iz HEE v omrežje": [f"{HEE_to_grid:.2f}".replace(".", ",")],
                "Iz HEE v hišo": [f"{HEE_to_house:.2f}".replace(".", ",")],
                "Predana": [f"{SE_to_grid:.2f}".replace(".", ",")],
                "Prevzeta": [f"{prevzeta:.2f}".replace(".", ",")],
                "Razlika": [f"{razlika_iz_omrezja:.2f}".replace(".", ",")]
            }

            summary_table = pd.DataFrame.from_dict(summary, orient='index', columns=['Energija [kWh]'])

            logging.info("Generated total energy summary successfully.")
            return summary_table

        except Exception as e:
            logging.error(f"Failed to generate total energy summary: {e}")
            raise



    def export_to_excel(self):
        """
        Exports the fixed simulation results, ensures required timestamps exist,
        removes fixed DST rows:
        - 2023-03-26 02:00–02:45
        - 2024-03-31 02:00–02:45
        - 2025-03-30 02:00–02:45
        and saves results into an Excel file as a BytesIO object.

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
                'Solar To Battery',
                'Grid To Battery',
                'To Battery',
                'Covered by Battery',
                'Solar Used for Battery',
                'Grid Used for Battery',
                'Discharged to Grid',
                'To Grid',
                'From Grid',
                'DIAG Battery free space [kWh]',
                'DIAG PV surplus before BHEE [kWh]',
                'DIAG Should charge from PV',
                'DIAG Unused PV surplus with free battery',
                'DIAG Should discharge to load',
                'DIAG Energy balance error [kWh]',
                'DIAG Status'
            ]


            if 'Časovna značka' in self.data.columns:
                self.data['Časovna značka'] = pd.to_datetime(self.data['Časovna značka'], errors='coerce')
                self.data = self.data.dropna(subset=['Časovna značka'])
                self.data['Časovna značka'] = pd.to_datetime(self.data['Časovna značka'])

                min_time = self.data['Časovna značka'].min()
                max_time = self.data['Časovna značka'].max()
                all_timestamps = pd.date_range(start=min_time, end=max_time, freq='15min')
                full_data = pd.DataFrame({'Časovna značka': all_timestamps})
                self.data = pd.merge(full_data, self.data, on='Časovna značka', how='left')


            base_numeric_cols = [
                'Energija A+',
                'Energija A-',
                'SE proizvodnja',
                'Simulacija Energija A+',
                'Simulacija Energija A-',
                'Total Energija A+',
                'Total Energija A-',
                'To Battery',
                'Battery Level'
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
                    # fallback: neto ≈ Sim A+ - Sim A-
                    self.data['Net Energija A+'] = (
                        self.data['Simulacija Energija A+'] - self.data['Simulacija Energija A-']
                    )

            self.data['Discharged to Grid'] = 0.0

            self.data['To Grid'] = self.data['Total Energija A-']

            self.data['From Grid'] = self.data['Total Energija A+']

            # Diagnostika samooskrbnega BHEE dispatcha. Ne vpliva na simulacijo;
            # stolpci so namenjeni izključno kontroli 15-min izvoza.
            battery_capacity_diag = economic_battery_capacity_from_constants(Constants)
            tol = 1e-6
            self.data['DIAG Battery free space [kWh]'] = (battery_capacity_diag - self.data['Battery Level']).clip(lower=0.0)
            self.data['DIAG PV surplus before BHEE [kWh]'] = self.data['Simulacija Energija A-'].clip(lower=0.0)
            self.data['DIAG Should charge from PV'] = (
                (self.data['DIAG PV surplus before BHEE [kWh]'] > tol)
                & (self.data['DIAG Battery free space [kWh]'] > tol)
            )
            self.data['DIAG Unused PV surplus with free battery'] = (
                self.data['DIAG Should charge from PV']
                & (self.data['Solar Used for Battery'] <= tol)
            )
            self.data['DIAG Should discharge to load'] = (
                (self.data['Simulacija Energija A+'] > tol)
                & (self.data['Battery Level'] > tol)
            )
            # Kontrola algebraične bilance po dispatchu (brez izgub, ki so že zajete
            # v Solar/Grid Used for Battery in Covered by Battery).
            expected_from_grid = (self.data['Simulacija Energija A+'] - self.data['Covered by Battery']).clip(lower=0.0)
            expected_to_grid = (self.data['Simulacija Energija A-'] - self.data['Solar Used for Battery']).clip(lower=0.0)
            self.data['DIAG Energy balance error [kWh]'] = (
                (self.data['From Grid'] - expected_from_grid).abs()
                + (self.data['To Grid'] - expected_to_grid).abs()
            )
            self.data['DIAG Status'] = 'OK'
            self.data.loc[self.data['DIAG Unused PV surplus with free battery'], 'DIAG Status'] = 'CHECK_PV_CHARGE'
            self.data.loc[self.data['DIAG Energy balance error [kWh]'] > 1e-5, 'DIAG Status'] = 'CHECK_BALANCE'

            for col in columns_to_export:
                if col not in self.data.columns:

                    if col == 'Časovna značka':
                        continue
                    self.data[col] = 0.0


            fixed_windows = [
                ("2023-03-26 02:00", 4),
                ("2024-03-31 02:00", 4),
                ("2025-03-30 02:00", 4),
            ]
            target_times_list = []
            for start_str, periods in fixed_windows:
                rng = pd.date_range(start=pd.to_datetime(start_str), periods=periods, freq="15min")
                target_times_list.extend(rng.to_list())
            target_times = pd.to_datetime(pd.Series(target_times_list))

            mask_fixed = self.data['Časovna značka'].isin(target_times)
            to_remove = self.data[mask_fixed].copy()

            if to_remove.empty:
                print("[Fixed export] Ni fiksnih vrstic za izbris (02:00–02:45 na izbranih datumih).")
            else:
                print(f"[Fixed export] Brišem {len(to_remove)} fiksnih vrstic. Časovne značke:")
                print(to_remove['Časovna značka'].dt.strftime("%Y-%m-%d %H:%M").to_list())
                self.data = self.data.drop(index=to_remove.index)

            excel_buffer = BytesIO()
            with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
                self.data[columns_to_export].to_excel(writer, index=False, sheet_name='15-Minute Data')

                summary_sheets = {
                    'Fixed Monthly Costs': self.group_fixed_energy_by_month_with_costs(),
                    'Fixed Power Table': self.generate_fixed_simulation_power_table(),
                    'Fixed Total Energy Summary': self.generate_total_energy_summary(),
                    'Fixed SE Production': self.group_fixed_simulation()[0]
                }

                for sheet_name, summary_df in summary_sheets.items():
                    summary_df.to_excel(writer, sheet_name=sheet_name)

            excel_buffer.seek(0)
            logging.info("Fixed simulation Excel data exported to memory successfully (HSE-like 15-min structure).")
            return excel_buffer

        except Exception as e:
            logging.error(f"Failed to export fixed simulation data to Excel: {e}")
            raise
