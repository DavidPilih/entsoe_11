# entsoe_prices.py
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd
from constants import Constants

__all__ = ["Entsoe"]


class Entsoe:
    """
    Local BSP loader (no API). Public API kept identical:
      - datetime_start_end()
      - get_BSP_prices()

    Sets:
      - self.start_date, self.end_date  (tz-aware Europe/Brussels)
      - self.bsp                        (pd.Series na izvorni tržni ločljivosti)
    """

    def __init__(self, csv_loader):
        self.user_data = csv_loader.user_data
        self.start_date: Optional[pd.Timestamp] = None
        self.end_date: Optional[pd.Timestamp] = None
        self.bsp: Optional[pd.Series] = None
        self._tz = "Europe/Brussels"


    def _user_times_as_local(self):
        """
        Časovne oznake profila porabe interpretira kot lokalni čas.
        Profil porabe je v lokalnem času, ne v UTC.
        """
        dt_col = "Časovna značka"

        times = pd.to_datetime(
            self.user_data[dt_col],
            errors="coerce"
        )

        valid_times = times.dropna()

        if valid_times.empty:
            raise ValueError(
                "V profilu porabe ne najdem veljavnih časovnih oznak."
            )

        if getattr(valid_times.dt, "tz", None) is None:
            local_times = valid_times.dt.tz_localize(
                self._tz,
                ambiguous=True,
                nonexistent="shift_forward"
            )
        else:
            local_times = valid_times.dt.tz_convert(self._tz)

        return local_times

    # -----------------------
    # 1) Časovno okno
    # -----------------------
    def datetime_start_end(self):
        """
        Določi časovno okno BSP cen iz profila porabe.

        Pomembno:
        - profil porabe je v lokalnem času Europe/Brussels,
        - časovna značka predstavlja konec 15-min intervala,
        - zato za cenovno poravnavo uporabimo začetek intervala:
          timestamp - 15 minut.
        """
        if self.user_data is None or self.user_data.empty:
            print("User data is empty or not loaded. Unable to determine start and end dates.")
            return

        try:
            local_times = self._user_times_as_local()

            interval_start_times = local_times - pd.Timedelta(minutes=15)

            self.start_date = interval_start_times.min()
            self.end_date = interval_start_times.max()

            print(
                f"BSP časovno okno: "
                f"{self.start_date.strftime('%Y-%m-%d %H:%M')} → "
                f"{self.end_date.strftime('%Y-%m-%d %H:%M')} [{self._tz}]"
            )

        except Exception as e:
            print(f"Napaka pri določanju BSP časovnega okna: {e}")
            raise

    # -------------------------------------
    # 2) Nalaganje BSP in poravnava na H
    # -------------------------------------
    def get_BSP_prices(self):
        """
        Naloži SPOT cene in ohrani njihovo izvorno tržno ločljivost.

        Urne zgodovinske cene se kasneje razširijo na 15-minutne merilne
        intervale. Prave 15-minutne cene se ne smejo agregirati na uro.
        """
        if self.start_date is None or self.end_date is None:
            print("Error: Start and end dates are not set. Please run datetime_start_end() first.")
            return

        # Leto določimo iz lokalnega časa začetka 15-min intervala.
        # Tako zadnja vrstica 2026-01-01 00:00 ne prestavi analize v leto 2026,
        # ker pripada intervalu 2025-12-31 23:45–2026-01-01 00:00.
        try:
            local_times = self._user_times_as_local()
            interval_start_times = local_times - pd.Timedelta(minutes=15)
            data_years = sorted(interval_start_times.dt.year.unique().tolist())

            if len(data_years) != 1:
                print(
                    f"Warning: Profil porabe vsebuje več let: {data_years}. "
                    f"Uporabljam prvo leto: {data_years[0]}."
                )

            y_first = int(data_years[0])

        except Exception:
            y_first = int(self.start_date.year)

        if len(self.user_data) > 8000:
            try:
                local_times = self._user_times_as_local()
                interval_start_times = local_times - pd.Timedelta(minutes=15)
                y_8k = int(interval_start_times.iloc[8000].year)

                if y_first != y_8k:
                    print(
                        f"Warning: Year mismatch between first interval ({y_first}) "
                        f"and row 8000 ({y_8k}). Using {y_first}."
                    )
            except Exception:
                pass

        # Preberi podatke (Parquet ali CSV)
        s = None
        all_parquet = getattr(Constants, "BSP_ALL_PARQUET", None)
        if all_parquet and Path(all_parquet).exists():
            s = self._load_from_all_parquet(Path(all_parquet), y_first)
        else:
            year_to_path = {
                2023: getattr(Constants, "BSP_FILE_PATH_2023", ""),
                2024: getattr(Constants, "BSP_FILE_PATH_2024", ""),
                2025: getattr(Constants, "BSP_FILE_PATH_2025", ""),
            }

            raw_path_str = year_to_path.get(int(y_first), "")
            if not raw_path_str:
                print(f"Napaka: Ni definirane BSP poti za leto {y_first}. Dodaj BSP_FILE_PATH_{y_first} v constants.py.")
                return

            raw_path = Path(raw_path_str)
            s = self._load_from_packed_csv(raw_path)

        if s is None or s.empty:
            print("Napaka pri nalaganju BSP cen: ni podatkov.")
            return

        self.bsp = s.loc[
            (s.index >= self.start_date) & (s.index <= self.end_date)
        ].copy()
        self.bsp.name = "bsp"
        if self.bsp.empty:
            raise ValueError(
                "V datoteki ni SPOT cen za časovno obdobje uporabniškega profila."
            )

        # --- DODANO: izpis BSP za 31. marec (uro -> cena) ---
        try:
            years_to_check = sorted({int(self.start_date.year), int(self.end_date.year)})
            for y in years_to_check:
                date_str = f"{y}-01-01"
                try:
                    day_slice = self.bsp.loc[date_str]  # tz-aware (Europe/Brussels)
                except KeyError:
                    continue

                vals = day_slice.dropna()
                if vals.empty:
                    continue

                print(f"\nBSP (urna) za {date_str} [Europe/Brussels] — (ura -> cena):")
                for ts, val in vals.items():
                    print(f"{ts.strftime('%Y-%m-%d %H:%M')} -> {val}")

                present_hours = sorted(vals.index.hour.unique().tolist())
                missing_hours = sorted(set(range(24)) - set(present_hours))
                print(f"Ure prisotne: {present_hours} | št. točk: {len(vals)}")
                if missing_hours:
                    print(f"Manjkajoče ure: {missing_hours}")
        except Exception as e:
            print(f"Neuspešen izpis za 31.3.: {e}")


    # -------------------------------------------------------
    # 3) Parquet loader (index → Brussels tz-aware)
    # -------------------------------------------------------
    def _load_from_all_parquet(self, path_all: Path, year: int) -> pd.Series:
        """Load single Parquet with both years. Index stored as UTC-naive or a DateTime column."""
        try:
            df = pd.read_parquet(path_all)
        except Exception as e:
            print(f"Napaka pri branju Parquet: {e}. Prehajam na surov CSV.")
            return None

        # Ugotovi datetime index
        if not isinstance(df.index, pd.DatetimeIndex):
            if "DateTimeUTC" in df.columns:
                df.index = pd.to_datetime(df.pop("DateTimeUTC"), errors="coerce")
            else:
                for c in ("DateTime", "Datetime", "Timestamp", "Time", "Datum", "Date"):
                    if c in df.columns:
                        df.index = pd.to_datetime(df.pop(c), errors="coerce")
                        break

        if not isinstance(df.index, pd.DatetimeIndex):
            raise ValueError("Parquet does not contain a datetime index/column.")

        # Interpretiraj index kot UTC-naive → pretvori v Brussels
        idx_bxl = pd.DatetimeIndex(df.index.tz_localize("UTC").tz_convert(self._tz))
        s = pd.Series(pd.to_numeric(df["BSP"], errors="coerce").values, index=idx_bxl, name="bsp").sort_index()
        s = s[~s.index.duplicated(keep="last")]

        # filtriraj po letu
        s_year = s[s.index.year == int(year)]
        return s_year if not s_year.empty else s

    # ------------------------------------------------------
    # 4) CSV loader (en ‘packed’ stolpec)
    # ------------------------------------------------------
    def _load_from_packed_csv(self, raw_path: Path) -> pd.Series:
        """
        Read a 'packed' CSV where each row is: "YYYY-mm-dd HH:MM:SS+01:00,price"
        - beremo kot en stolpec, split na PRVO vejico,
        - parse z utc=True in nato UTC→Brussels,
        - podpira decimalno vejico ali piko.
        """
        if not raw_path.exists():
            print(f"Datoteka ne obstaja: {raw_path}")
            return None

        print(f"Nalagam BSP cene iz: {raw_path}")
        df = pd.read_csv(
            raw_path,
            sep=";",               # packed v eni koloni
            header=None,
            names=["packed"],
            encoding="utf-8-sig",
            engine="python",
        )

        df = df[df["packed"].astype(str).str.strip() != ""]

        parts = df["packed"].astype(str).str.strip().str.split(",", n=1, expand=True)
        if parts.shape[1] != 2:
            raise ValueError("Nepričakovan format: vrstica ne vsebuje ločila ',' med datumom in ceno.")

        dt_str = parts[0].str.strip()
        px_str = parts[1].str.strip()

        # Datumi → UTC-aware → Brussels
        dt_utc = pd.to_datetime(dt_str, errors="coerce", utc=True)
        if dt_utc.isna().all():
            raise ValueError("Nisem mogel razbrati nobenega datuma/časa iz datoteke BSP.")
        idx = pd.DatetimeIndex(dt_utc.dt.tz_convert(self._tz))

        price = pd.to_numeric(px_str.str.replace(",", ".", regex=False), errors="coerce")

        s = pd.Series(price.values, index=idx, name="bsp")
        s = s[~s.index.isna()]
        s = s[~s.isna()]
        s = s[~s.index.duplicated(keep="last")].sort_index()
        return s





#################################



#import time
#from datetime import timedelta
#import pandas as pd
#from entsoe import EntsoePandasClient
#from constants import Constants
#
#class Entsoe:
#    def __init__(self, csv_loader):
#        self.user_data = csv_loader.user_data
#        self.start_date = None
#        self.end_date = None 
#        self.bsp = None
#
#    def datetime_start_end(self):
#        if self.user_data is not None and not self.user_data.empty:
#            first_row_time = pd.to_datetime(self.user_data['Časovna značka'].iloc[1])
#            last_row_time = pd.to_datetime(self.user_data['Časovna značka'].iloc[-1])
#
#
#            self.start_date = first_row_time.floor('h').tz_localize('Europe/Brussels')
#            self.end_date = last_row_time.floor('h').tz_localize('Europe/Brussels')
#
#            #print(f"Start Date: {self.start_date}")
#            #print(f"End Date: {self.end_date}")
#        else:
#            print("User data is empty or not loaded. Unable to determine start and end dates.")
#
#    def get_BSP_prices(self):
#        if self.start_date is None or self.end_date is None:
#            print("Error: Start and end dates are not set. Please run datetime_start_end() first.")
#            return
#
#        client = EntsoePandasClient(Constants.entsoe_api_key)
#        country_code = Constants.entsoe_country
#        max_interval = timedelta(days=3*30)  #Nabiranje podatkov za 3 mesece na enkrat
#
#        current_start = self.start_date
#        prices = []
#
#        try:
#
#            while current_start < self.end_date:
#                current_end = min(current_start + max_interval, self.end_date)
#                #print(f"Fetching prices from {current_start} to {current_end}")
#
#
#                response = client.query_day_ahead_prices(country_code, start=current_start, end=current_end)
#                #print(f"Fetched {len(response)} entries from {current_start} to {current_end}")
#                prices.append(response)
#
#                current_start = current_end + timedelta(hours=1)
#                
#                time.sleep(1)
#
#
#            self.bsp = pd.concat(prices)
#
#
#            full_date_range = pd.date_range(start=self.start_date, end=self.end_date, freq='h', tz='Europe/Brussels')
#            self.bsp = self.bsp.reindex(full_date_range)
#
#
#            missing_dates = full_date_range.difference(self.bsp.dropna().index)
#            if not missing_dates.empty:
#                print(f"Warning: Missing dates in BSP data: {missing_dates}")
#            else:
#                #print("All hourly dates are covered in BSP data.")
#                None
#
#            #print("Sample of BSP prices from 5000 to 5050:")
#            #print(self.bsp[2160:2200])
#
#        except Exception as e:
#            print(f"An error occurred while fetching BSP prices: {e}")
