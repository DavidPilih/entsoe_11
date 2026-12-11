# HSE_Net_Metering.py

import pandas as pd
pd.set_option('future.no_silent_downcasting', True)
import numpy as np
from io import BytesIO
import logging
from constants import Constants
from battery_capacity import economic_battery_capacity_from_constants
from data_analyzer import build_ken_power_table

class HSENetMetering:
    """
    Performs calculations related to net metering based on solar energy production and consumption data.
    """
    
    def __init__(self, data: pd.DataFrame):
        self.data = data
        self._ensure_columns_exist(['Energija A+', "Energija A-",'SE proizvodnja', 'Blok']) 
        self.bsp_energija =None


    def _ensure_columns_exist(self, required_columns):
        """
        Ensures required columns are present in the data.
        """
        for column in required_columns:
            if column not in self.data.columns:
                raise ValueError(f"Column '{column}' is missing from the DataFrame.")

    def calculate_net_energy_consumption(self):
        """
        Calculates the net energy consumption by subtracting SE production (scaled by velikost_SE) from Energija A+.
        """
        try:

            self.data['SE proizvodnja'] = self.data['SE proizvodnja'].fillna(0).infer_objects(copy=False)


            # Convert and clean
            self.data['Energija A+'] = pd.to_numeric(self.data['Energija A+'], errors='coerce').fillna(0)
            self.data['Energija A-'] = pd.to_numeric(self.data['Energija A-'], errors='coerce').fillna(0)
            self.data['SE proizvodnja'] = pd.to_numeric(self.data['SE proizvodnja'], errors='coerce').fillna(0)
            if 'HP_scaled' not in self.data.columns:
                self.data['HP_scaled'] = 0.0
            self.data['HP_scaled'] = pd.to_numeric(
                self.data['HP_scaled'], errors='coerce'
            ).fillna(0.0)

            # Energija A+ že vsebuje dodatno porabo TČ. Ne prištevamo je ponovno.
            self.data['Total consumption'] = self.data['Energija A+']

            # Add feed-in to SE (if modeling gross solar)
            self.data['Total SE'] = self.data['SE proizvodnja'] + self.data['Energija A-']

            # Net energy draw from grid
            self.data['Net Energija A+'] = self.data['Total consumption'] - self.data['Total SE']

            # Split into consumption or feed-in
            self.data['Simulacija Energija A+'] = self.data['Net Energija A+'].apply(lambda x: x if x > 0 else 0)
            self.data['Simulacija Energija A-'] = self.data['Net Energija A+'].apply(lambda x: -x if x < 0 else 0)


            logging.info("Net energy consumption and simulation columns calculated successfully.")
            return self.data 

        except Exception as e:
            logging.error(f"Failed to calculate net energy consumption: {e}")
            raise

    def group_energy_by_tariff_and_month_with_costs(self):
        """
        Groups the energy consumption (Simulacija Energija A+) by month and calculates net metering.
        Processes positive and negative energy values separately for cost calculations.
        Adds a column 'ET - neto €' that combines energy and buyback costs.
        Returns a DataFrame and exports it to an Excel file.
        """
        try:

            self.data['Simulacija Energija A+'] = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce')
            self.data['To Grid'] = pd.to_numeric(self.data['To Grid'], errors='coerce')


            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


            self.data['Net metering'] = self.data['From Grid'] - self.data['To Grid']


            self.data['Positive Net Cost'] =  self.data['From Grid'] * Constants.net_metering_price

            self.data['Negative Net Cost'] = self.data['To Grid'] * Constants.net_metering_odkup * (-1)


            grouped_data_tariff = self.data.groupby('month').agg({
                'From Grid': 'sum',
                'To Grid': 'sum',
                'Positive Net Cost': 'sum',
                'Negative Net Cost': 'sum'
            }).reindex([
                'January', 'February', 'March', 'April', 'May', 'June', 
                'July', 'August', 'September', 'October', 'November', 'December'
            ]).fillna(0).infer_objects(copy=False)


            grouped_data_tariff = grouped_data_tariff.rename(columns={
                'From Grid': 'Odjem',
                'To Grid': 'Oddaja',
                'Positive Net Cost': 'ET - energija €',
                'Negative Net Cost': 'ET - odkup €'
            })


            grouped_data_tariff.loc['Skupaj'] = grouped_data_tariff.sum()


            grouped_data_tariff['ET - neto €'] = grouped_data_tariff['ET - energija €'] + grouped_data_tariff['ET - odkup €']


            total_consumption = grouped_data_tariff['Odjem']

            grouped_data_tariff['Trosarina II'] = total_consumption * Constants.trosarina
            grouped_data_tariff['Prispevek za energetsko učinkovitost'] = total_consumption * Constants.prispevek_EnU
            grouped_data_tariff['Prispevek OVE+SPTE'] = Constants.cb_1_power_HSE * Constants.prispevek_OVE_SPTO
            grouped_data_tariff['Prispevek DelOp'] = total_consumption * Constants.prispevek_DelOp
            grouped_data_tariff['Fiksni del - pavšal'] = Constants.fix_del_et


            grouped_data_tariff.at['Skupaj', 'Fiksni del - pavšal'] = grouped_data_tariff.loc[grouped_data_tariff.index[:-1], 'Fiksni del - pavšal'].sum()


            relevant_columns = ['ET - energija €', 'Trosarina II', 'Prispevek OVE+SPTE',
                                'Prispevek za energetsko učinkovitost',
                                'Prispevek DelOp', 'Fiksni del - pavšal']
            grouped_data_tariff.at['Skupaj', 'Prispevek OVE+SPTE'] = grouped_data_tariff['Prispevek OVE+SPTE'].sum()
            grouped_data_tariff['z DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1) * (1 + Constants.davek)
            grouped_data_tariff.at['Skupaj', 'z DDV'] = grouped_data_tariff.loc[grouped_data_tariff.index[:-1], 'z DDV'].sum()

            grouped_data_tariff['DDV'] = Constants.davek
            grouped_data_tariff['Skupaj brez DDV'] = grouped_data_tariff[relevant_columns].sum(axis=1)
            grouped_data_tariff.index.name = "Podatki od dobavitelja"

            return grouped_data_tariff

        except Exception as e:
            logging.error(f"Failed to group data by month with costs: {e}")
            raise


    def simulate_battery_storage(self, entsoe_prices):
        """
        Simulates battery storage management with support for:
        - Solar surplus charging,
        - Discharging during BSP peak hours,
        - Optional grid charging if BSP price is below daily average and enabled in settings.
        - HARD LIMIT on feed-in (To Grid) each 15-min per Constants.limita_oddaja
        - always look for limitation on grid (to and from grid) solar production is first, then discharging from grid
        if(solar_production>Constants.limita_oddaja -> dont discharge battrey)
        """


        bsp_prices = entsoe_prices.bsp / 1000
        bsp_prices.name = 'bsp'
        bsp_prices.index = bsp_prices.index.tz_convert("Europe/Brussels").tz_localize(None)
        bsp_prices = bsp_prices.ffill()


        try:
            years_in_series = sorted(set(bsp_prices.index.year.tolist()))
            for y in years_in_series:
                date_str = f"{y}-01-01"
                try:
                    day_slice = bsp_prices.loc[date_str]
                except KeyError:
                    continue
                vals = day_slice.dropna()
                if vals.empty:
                    continue
                print(f"\nBSP (urna) za {date_str} — (ura -> cena):")
                for ts, val in vals.items():
                    print(f"{ts.strftime('%Y-%m-%d %H:%M')} -> {val}")
                present_hours = sorted(vals.index.hour.unique().tolist())
                missing_hours = sorted(set(range(24)) - set(present_hours))
                print(f"Ure prisotne: {present_hours} | št. točk: {len(vals)}")
                if missing_hours:
                    print(f"Manjkajoče ure: {missing_hours}")
        except Exception as e:
            print(f"Neuspešen izpis BSP za 31.3.: {e}")
        # -------------------------------------------------------------------------------

        daily_avg_bsp = bsp_prices.groupby(bsp_prices.index.date).mean()


        filtered_bsp_prices = bsp_prices[bsp_prices.index.hour >= 15]  # po 15:00 lokalno
        daily_peak_hours = filtered_bsp_prices.groupby(filtered_bsp_prices.index.date).apply(
            lambda x: x.groupby(x.index.hour).mean().nlargest(2).index.tolist()
        )


        self.data['Battery Level'] = 0.0
        self.data['To Battery'] = 0.0
        self.data['To Grid'] = 0.0
        self.data['Discharged to Grid'] = 0.0
        self.data['Presežena oddaja'] = 0.0
        self.data['Battery to Consumption'] = 0.0
        self.data['From Grid'] = 0.0
        self.data['To Battery from Grid'] = 0.0


        battery_capacity = economic_battery_capacity_from_constants(Constants)
        current_battery_level = 0.0
        losses = Constants.izgube
        eff = 1 - losses

        # Močnostna omejitev baterije:
        # max energija v 15 min = moč baterije [kW] * 0,25 h
        max_battery_energy_per_interval = (
            float(Constants.moc_HEE) * float(getattr(Constants, "casovni_korak_h", 0.25))
        )
        total_energy_charged = 0.0
        count_exceeded = 0
        sum_exceeded_energy = 0.0


        def clamp_feed_in(idx, potential_to_grid):
            """Omeji 'To Grid' na limito in zabeleži presežek v 'Presežena oddaja'."""
            nonlocal count_exceeded, sum_exceeded_energy
            limit = float(Constants.limita_oddaja)
            if potential_to_grid <= limit:
                self.data.at[idx, 'To Grid'] = potential_to_grid
                return potential_to_grid, 0.0
            exceeded = potential_to_grid - limit
            self.data.at[idx, 'To Grid'] = limit
            self.data.at[idx, 'Presežena oddaja'] += exceeded
            count_exceeded += 1
            sum_exceeded_energy += exceeded
            return limit, exceeded

        bsp_prices_utc = None
        battery_active_from = getattr(Constants, "BHEE_ACTIVE_FROM", None)
        battery_active_from = (
            pd.Timestamp(battery_active_from)
            if battery_active_from is not None
            else None
        )
        activation_initial_fraction = float(
            np.clip(getattr(Constants, "BHEE_INITIAL_USABLE_FRACTION", 0.0), 0.0, 1.0)
        )
        battery_initialized_after_activation = battery_active_from is None

        for index, row in self.data.iterrows():
            timestamp = row['Časovna značka']
            surplus_energy = row['Simulacija Energija A-']  # viški SE (kWh/15min)
            energy_needed = row['Simulacija Energija A+']   # potreba objekta (kWh/15min)
            hour = timestamp.hour
            date = timestamp.date()

            # Pri obstoječi BHEE, ki je začela obratovati sredi analiziranega leta,
            # pred datumom aktivacije baterija fizično ne obstaja. To velja samo,
            # kadar app.py nastavi Constants.BHEE_ACTIVE_FROM; nova/dodatna BHEE
            # ostane annualizirana na celo leto.
            if (
                battery_active_from is not None
                and pd.Timestamp(timestamp) < battery_active_from
            ):
                current_battery_level = 0.0
                self.data.at[index, 'Battery Level'] = 0.0
                self.data.at[index, 'To Battery'] = 0.0
                self.data.at[index, 'Discharged to Grid'] = 0.0
                self.data.at[index, 'Battery to Consumption'] = 0.0
                self.data.at[index, 'To Battery from Grid'] = 0.0
                clamp_feed_in(index, max(0.0, surplus_energy))
                self.data.at[index, 'From Grid'] = max(0.0, energy_needed)
                continue

            if not battery_initialized_after_activation:
                current_battery_level = battery_capacity * activation_initial_fraction
                battery_initialized_after_activation = True

            if date in daily_peak_hours and hour in daily_peak_hours[date]:
                max_possible_discharge = current_battery_level * eff
                discharge_rate = min(
                    max_possible_discharge,
                    max_battery_energy_per_interval,
                )


                used_for_consumption = min(discharge_rate, energy_needed)
                discharge_rate -= used_for_consumption
                self.data.at[index, 'Battery to Consumption'] = used_for_consumption

                self.data.at[index, 'Simulacija Energija A+'] = max(0.0, energy_needed - used_for_consumption)


                solar_to_grid = surplus_energy
                potential_to_grid = discharge_rate + solar_to_grid


                limited_to_grid, exceeded = clamp_feed_in(index, potential_to_grid)


                battery_to_grid_effective = max(0.0, limited_to_grid - solar_to_grid)
                self.data.at[index, 'Discharged to Grid'] = battery_to_grid_effective


                total_from_battery = used_for_consumption + battery_to_grid_effective
                if (1 - losses) > 0:
                    current_battery_level -= total_from_battery / (1 - losses)
                else:
                    current_battery_level = max(0.0, current_battery_level - total_from_battery)


            elif surplus_energy > 0.0:
                available_battery_space = battery_capacity - current_battery_level

                charge_raw = min(
                    surplus_energy,
                    available_battery_space / eff if eff > 0 else 0.0,
                    max_battery_energy_per_interval,
                )

                charge_to_battery = charge_raw * eff

                current_battery_level += charge_to_battery
                total_energy_charged += charge_to_battery

                potential_to_grid = max(0.0, surplus_energy - charge_raw)


                clamp_feed_in(index, potential_to_grid)

                self.data.at[index, 'To Battery'] = charge_to_battery

            elif energy_needed > 0.0 and current_battery_level > 0.0:
                # Če ni viškov SE, objekt pa potrebuje energijo,
                # baterija pomaga pokriti porabo objekta.
                max_possible_discharge = current_battery_level * eff

                discharge_to_consumption = min(
                    max_possible_discharge,
                    max_battery_energy_per_interval,
                    energy_needed
                )

                self.data.at[index, 'Battery to Consumption'] = discharge_to_consumption

                self.data.at[index, 'Simulacija Energija A+'] = max(
                    0.0,
                    energy_needed - discharge_to_consumption
                )

                if eff > 0:
                    current_battery_level -= discharge_to_consumption / eff
                else:
                    current_battery_level = max(
                        0.0,
                        current_battery_level - discharge_to_consumption
                    )

            elif Constants.grid_charging_HEE:
                if bsp_prices_utc is None:
                    bsp_prices_utc = (entsoe_prices.bsp / 1000).rename('bsp')
                    if getattr(bsp_prices_utc.index, "tz", None) is None:
                        bsp_prices_utc.index = bsp_prices_utc.index.tz_localize("Europe/Brussels")
                    bsp_prices_utc = bsp_prices_utc.tz_convert("UTC").ffill()

                ts = pd.Timestamp(timestamp)
                try:
                    ts_local = ts.tz_localize("Europe/Brussels", ambiguous="infer", nonexistent="shift_forward")
                except Exception:
                    ts_local = ts.tz_localize("Europe/Brussels", ambiguous=True, nonexistent="shift_forward")
                ts_utc = ts_local.tz_convert("UTC")

                try:
                    nearest_index = bsp_prices_utc.index.get_indexer([ts_utc], method='nearest')[0]
                    current_price = float(bsp_prices_utc.iloc[nearest_index])
                except (KeyError, IndexError):
                    current_price = None

                avg_price_today = daily_avg_bsp.get(date, None)

                if current_price is not None and avg_price_today is not None and current_price < 0.5 * avg_price_today:
                    energy_needed_now = self.data.at[index, 'Simulacija Energija A+']
                    allowed_grid_power = max(0.0, Constants.limita_prevzem - energy_needed_now)

                    available_battery_space = battery_capacity - current_battery_level

                    charge_from_grid_raw = min(
                        available_battery_space / eff if eff > 0 else 0.0,
                        allowed_grid_power,
                        max_battery_energy_per_interval,
                    )

                    charge_from_grid_to_battery = charge_from_grid_raw * eff

                    if charge_from_grid_to_battery > 0.0:
                        current_battery_level += charge_from_grid_to_battery
                        total_energy_charged += charge_from_grid_to_battery
                        self.data.at[index, 'To Battery'] = charge_from_grid_to_battery
                        self.data.at[index, 'To Battery from Grid'] = charge_from_grid_to_battery



            current_battery_level = max(0.0, min(current_battery_level, battery_capacity))
            self.data.at[index, 'Battery Level'] = current_battery_level

            self.data.at[index, 'From Grid'] = (
                self.data.at[index, 'Simulacija Energija A+'] +
                (
                    self.data.at[index, 'To Battery from Grid'] / eff
                    if eff > 0 else 0.0
                )
            )

        battery_cycles = total_energy_charged / battery_capacity if battery_capacity > 0 else 0

        print("---------------------------------------")
        print("ECE NET MET")
        print(f"Total battery cycles: {battery_cycles}")
        print(f"Število preseženih primerov oddaje: {count_exceeded}")
        print(f"Vsota presežene energije nad mejo: {sum_exceeded_energy:.2f} kWh")

        return self.data[['Časovna značka', 'Net Energija A+', 'Simulacija Energija A+',
                        'Simulacija Energija A-', 'Battery Level', 'To Battery', 'To Grid',
                        'Discharged to Grid', 'Battery to Consumption',
                        'From Grid']], battery_cycles


    
    def group_simulacija_energy_by_blok_and_month(self):
        """
        Groups the Simulacija Energija A+ and energy sent to grid (To Grid + Discharged to Grid) by 'Blok' and 'month' for reporting.
        """
        try:

            self.data['month'] = self.data['Časovna značka'].dt.strftime('%B')


            simulacija_A_plus = self.data.groupby(['Blok', 'month'])['From Grid'].sum().unstack('Blok').fillna(0).infer_objects(copy=False)

          
            self.data['Energy Sent to Grid'] = self.data['To Grid']
            simulacija_A_minus_grid = self.data.groupby(['Blok', 'month'])['Energy Sent to Grid'].sum().unstack('Blok').fillna(0).infer_objects(copy=False)

  
            month_order = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 
                        'August', 'September', 'October', 'November', 'December']
            simulacija_A_plus = simulacija_A_plus.reindex(month_order)
            simulacija_A_minus_grid = simulacija_A_minus_grid.reindex(month_order)

   
            blok_columns = [f'{i+1}. Čas. blok' for i in range(len(simulacija_A_plus.columns))]
            simulacija_A_plus.columns = blok_columns
            simulacija_A_minus_grid.columns = blok_columns

     
            simulacija_A_plus['Skupaj'] = simulacija_A_plus.sum(axis=1)
            simulacija_A_minus_grid['Skupaj'] = simulacija_A_minus_grid.sum(axis=1)

            simulacija_A_plus.loc['Skupaj'] = simulacija_A_plus.sum()
            simulacija_A_minus_grid.loc['Skupaj'] = simulacija_A_minus_grid.sum()

            simulacija_A_plus.index.name = "Podatki o prevzeti energiji [kWh]"
            simulacija_A_minus_grid.index.name = "Podatki o oddani energiji [kWh]"
         

            logging.info("Grouped Simulacija Energija A+ and Energy Sent to Grid by Blok and month.")
            return simulacija_A_plus, simulacija_A_minus_grid

        except Exception as e:
            logging.error(f"Failed to group Simulacija energy by Blok and month: {e}")
            raise

    def generate_simulation_power_table(self):
        """
        Generates a power table based on Simulacija Energija A+ with the following columns:
        - Časovni blok: Lists the 5 Bloks.
        - Število mesecev: Calculates how many months each Blok occurs.
        - Tarifna postavka za moc: Prices for each Blok from constants.
        - Dogovorjena moc: Power values for each Blok from constants.
        - Najvecja dosezena moc: Finds the maximum power that occurred in each Blok, multiplied by 4 (15-minute interval).
        - Presesena moc: Calculates the difference between 'Najvecja dosezena moc' and 'Dogovorjena moc'. If negative, set to 0.00.
        - Strosek za dogovorjeno moc: The cost for agreed power.
        - Strosek za presezeno moc: The cost for exceeded power based on the specified formula.
        - Strosek za energijo: Total energy cost based on the cb_x_energy_price for each Blok.
        - Skupni stroški: Sum of 'Strosek za dogovorjeno moc', 'Strosek za presezeno moc', and 'Strosek za energijo'.
        """
        try:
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
                Constants.cb_1_power_HSE, Constants.cb_2_power_HSE, Constants.cb_3_power_HSE,
                Constants.cb_4_power_HSE, Constants.cb_5_power_HSE
            ]


            max_powers = (self.data.groupby('Blok')['From Grid'].max().reindex(blok_labels).fillna(0).infer_objects(copy=False)) * 4
            differences = (max_powers - powers).clip(lower=0)


            strosek_presezene_moci = []
            for i, blok in enumerate(blok_labels):
                blok_data = self.data[self.data['Blok'] == blok]
                annual_exceeded_power_sum = 0 
                for month, month_data in blok_data.groupby('month'):

                    power_values = month_data['From Grid'] * 4  
                    exceeded_power = power_values[power_values > powers[i]] - powers[i]
                    annual_exceeded_power_sum += (exceeded_power ** 2).sum() 

                exceeded_cost = np.sqrt(annual_exceeded_power_sum) * prices[i] * Constants.fex
                strosek_presezene_moci.append(exceeded_cost)


            energy_prices = [
                Constants.cb_1_energy_price, Constants.cb_2_energy_price, Constants.cb_3_energy_price,
                Constants.cb_4_energy_price, Constants.cb_5_energy_price
            ]
            strosek_za_energijo = [
                self.data[self.data['Blok'] == blok]['From Grid'].sum() * energy_prices[i]
                for i, blok in enumerate(blok_labels)
            ]


            power_costs = months_per_blok.values * powers * prices


            skupni_stroski = [
                power_costs[i] + strosek_presezene_moci[i] + strosek_za_energijo[i]
                for i in range(len(blok_labels))
            ]


            ddv_factor = 1 + Constants.davek
            #strosek_za_dogovorjeno_moc_ddv = power_costs * ddv_factor
            #strosek_za_presezno_moc_ddv = np.array(strosek_presezene_moci) * ddv_factor
            #skupni_stroski_ddv = np.array(skupni_stroski) * ddv_factor

            # Create the power table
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
                #'Strosek za presezeno moc + DDV': strosek_za_presezno_moc_ddv,
                #'Skupni strosek + DDV': skupni_stroski_ddv
            })

            # Adding a summary row
            power_table.loc['Skupno'] = [
                'Skupno', '', '', '', '', '', 
                sum(power_costs), sum(strosek_presezene_moci), sum(strosek_za_energijo), sum(skupni_stroski),
                #sum(strosek_za_dogovorjeno_moc_ddv), sum(strosek_za_presezno_moc_ddv), sum(skupni_stroski_ddv)
            ]

            logging.info(f"Generated power table with Skupni stroški and DDV: \n{power_table}")
            return power_table.reset_index(drop=True)

        except Exception as e:
            logging.error(f"Failed to generate simulation power table with Skupni stroški and DDV: {e}")
            raise

    def generate_simulation_power_table_Ken(self):
        try:
            power_table_Ken = build_ken_power_table(
                self.data,
                'From Grid',
                [
                    Constants.cb_1_power_HSE,
                    Constants.cb_2_power_HSE,
                    Constants.cb_3_power_HSE,
                    Constants.cb_4_power_HSE,
                    Constants.cb_5_power_HSE,
                ],
            )
            logging.info(f"Generated HSE Ken power table:\n{power_table_Ken}")
            return power_table_Ken.reset_index(drop=True)
        except Exception as e:
            logging.error(f"Failed to generate HSE Ken power table: {e}")
            raise


    def generate_monthly_costs_table(self):
        """
        Calculates the monthly total cost for each block, including:
        - Energy cost based on summed 'Simulacija Energija A+' and energy prices.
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
                Constants.cb_1_power_HSE, Constants.cb_2_power_HSE, Constants.cb_3_power_HSE,
                Constants.cb_4_power_HSE, Constants.cb_5_power_HSE
            ]
            

            monthly_cost_df = pd.DataFrame(index=sorted(self.data['month'].unique(), key=lambda x: pd.to_datetime(x, format='%B')), columns=blok_labels)
            monthly_cost_df.index.name = 'Month'
            
            for blok_index, blok_label in enumerate(blok_labels):

                blok_data = self.data[self.data['Blok'] == blok_label]
                

                for month, month_data in blok_data.groupby('month'):

                    energy_quantity = month_data['From Grid'].sum()
                    energy_cost = energy_quantity * energy_prices[blok_index]
                    

                    agreed_power_cost = powers[blok_index] * power_prices[blok_index]
                    

                    power_values = month_data['From Grid'] * 4 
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

            monthly_cost_df.columns = [f"Čas. blok {blok}" for blok in blok_labels] + ['Skupaj']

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
        - Direktno porabljena: Directly consumed energy (difference between SE proizvodnja and To Grid).
        - Predana (viški): Energy sent to the grid (To Grid).
        - Prevzeta: Energy taken from the grid (Simulacija Energija A+ total).
        - Razlika iz omrežja: Difference between energy taken from and sent to the grid (Prevzeta - Predana (viški)).
        """
        try:
            self.data['SE proizvodnja'] = pd.to_numeric(self.data['SE proizvodnja'], errors='coerce').fillna(0).infer_objects(copy=False)
            self.data['To Grid'] = pd.to_numeric(self.data['To Grid'], errors='coerce').fillna(0).infer_objects(copy=False)
            self.data['Simulacija Energija A+'] = pd.to_numeric(self.data['Simulacija Energija A+'], errors='coerce').fillna(0).infer_objects(copy=False)

            proizvedena = self.data['SE proizvodnja'].sum()
            porabljena = self.data['Total consumption'].sum()
            direktno_porabljena = self.data['SE proizvodnja'].sum() - self.data['Simulacija Energija A-'].sum()
            simulacija_prevzeta = porabljena - direktno_porabljena
            SE_to_HEE = self.data['To Battery'].sum()*(1+Constants.izgube) - self.data['To Battery from Grid'].sum()
            SE_grid = self.data['To Grid'].sum() - self.data['Discharged to Grid'].sum()
            HEE_to_grid = self.data['Discharged to Grid'].sum()
            HEE_to_house = self.data['To Battery'].sum()*(1-Constants.izgube) - HEE_to_grid
            grid_to_HEE = self.data['To Battery from Grid'].sum()
            predana = self.data['To Grid'].sum()
            prevzeta = self.data['From Grid'].sum()  
            razlika_iz_omrezja = predana - prevzeta

            summary = {
                "Potreba": [f"{porabljena:.2f}".replace(".", ",")],
                "Proizvodnja": [f"{proizvedena:.2f}".replace(".", ",")],
                #"Simulacija A+": [f"{simulacija_prevzeta:.2f}".replace(".", ",")],
                #"Simulacija A-": [f"{self.data['Simulacija Energija A-'].sum():.2f}".replace(".", ",")],
                "Iz SE v baterijo": [f"{SE_to_HEE:.2f}".replace(".", ",")],
                "Iz SE v omrežje": [f"{SE_grid:.2f}".replace(".", ",")],
                "Iz SE v hišo": [f"{direktno_porabljena:.2f}".replace(".", ",")],
                "Iz HEE v omrežje": [f"{HEE_to_grid:.2f}".replace(".", ",")],
                "Iz HEE v hišo": [f"{HEE_to_house:.2f}".replace(".", ",")],
                "Iz omrežja v HEE": [f"{grid_to_HEE:.2f}".replace(".", ",")],
                "Predana": [f"{predana:.2f}".replace(".", ",")],
                "Prevzeta": [f"{prevzeta:.2f}".replace(".", ",")],
                "Razlika": [f"{razlika_iz_omrezja:.2f}".replace(".", ",")]
            }

            summary_table = pd.DataFrame.from_dict(summary, orient='index', columns=['Energija [kWh]'])

            logging.info("Generated total energy summary successfully.")
            return summary_table

        except Exception as e:
            logging.error(f"Failed to generate total energy summary: {e}")
            raise


    def SE_production_table(self, export_path=None):
        """
        Generates a table showing the total SE (solar energy) production by month.
        The month names are set as the index, and the 'Mesec' column is removed.
        Optionally exports the table to an Excel file.
        """
        try:
            
            self.data['SE proizvodnja'] = pd.to_numeric(self.data['SE proizvodnja'], errors='coerce').fillna(0).infer_objects(copy=False)

            self.data['Mesec'] = self.data['Časovna značka'].dt.strftime('%B')

            monthly_se_energy = self.data.groupby('Mesec')['SE proizvodnja'].sum().reindex([
                'January', 'February', 'March', 'April', 'May', 'June', 
                'July', 'August', 'September', 'October', 'November', 'December'
            ]).fillna(0).infer_objects(copy=False)

            se_energy_table = pd.DataFrame({
                'Proizvedena SE energija [kWh]': monthly_se_energy.values
            }, index=monthly_se_energy.index)

            total_energy = se_energy_table['Proizvedena SE energija [kWh]'].sum()
            se_energy_table.loc['Skupaj'] = total_energy

            if export_path:
                se_energy_table.to_excel(export_path, index=True, sheet_name='SE Production')
                logging.info(f"Exported SE production table to: {export_path}")

            logging.info("Generated monthly SE energy production table successfully.")
            return se_energy_table

        except Exception as e:
            logging.error(f"Failed to generate monthly SE energy table: {e}")
            raise


    def export_to_excel(self):
        """
        Exports energy data to Excel and deletes fixed DST-related rows:
        - 2023-03-26 02:00–02:45
        - 2024-03-31 02:00–02:45
        - 2025-03-30 02:00–02:45
        Matching timestamps (if present) are printed to CMD.
        """
        try:
            columns_to_export = [
                'Časovna značka', 'Energija A+', 'Energija A-', 'SE proizvodnja',
                'Net Energija A+', 'Simulacija Energija A+', 'Simulacija Energija A-',
                'Battery Level', 'To Battery', 'Discharged to Grid', 'To Grid',
                'From Grid'
            ]


            if 'Časovna značka' in self.data.columns:
                self.data['Časovna značka'] = pd.to_datetime(self.data['Časovna značka'], errors='coerce')
                self.data = self.data.dropna(subset=['Časovna značka'])


                min_time = self.data['Časovna značka'].min()
                max_time = self.data['Časovna značka'].max()
                all_timestamps = pd.date_range(start=min_time, end=max_time, freq='15min')
                full_data = pd.DataFrame({'Časovna značka': all_timestamps})
                self.data = pd.merge(full_data, self.data, on='Časovna značka', how='left')

            for column in columns_to_export:
                if column not in self.data.columns:
                    self.data[column] = 0
            self.data.fillna({col: 0 for col in columns_to_export if col != 'Časovna značka'}, inplace=True)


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
                print("Ni fiksnih vrstic za izbris (nič ujemanj v 02:00–02:45 za določene datume).")
            else:
                print(f"Brišem {len(to_remove)} fiksnih vrstic. Časovne značke:")
                print(to_remove['Časovna značka'].dt.strftime("%Y-%m-%d %H:%M").to_list())

                self.data = self.data.drop(index=to_remove.index)


            excel_buffer = BytesIO()
            with pd.ExcelWriter(excel_buffer, engine='openpyxl') as writer:
                self.data[columns_to_export].to_excel(writer, index=False, sheet_name='15-Minute Data')

                summary_sheets = {
                    'Monthly Costs': self.generate_monthly_costs_table(),
                    'Power Table': self.generate_simulation_power_table(),
                    'Total Energy Summary': self.generate_total_energy_summary(),
                    'SE Production': self.SE_production_table()
                }
                for sheet_name, summary_df in summary_sheets.items():
                    summary_df.to_excel(writer, sheet_name=sheet_name)

            excel_buffer.seek(0)
            logging.info("Excel exported after deleting fixed DST rows.")
            return excel_buffer

        except Exception as e:
            logging.error(f"Failed to export data to Excel: {e}")
            raise
