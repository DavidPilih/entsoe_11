import pandas as pd
import logging
from datetime import timedelta
from dateutil.easter import easter

class DataProcessor:
    """
    Processes parsed data to prepare it for further analysis and calculations.
    """

    def __init__(self, combined_data: pd.DataFrame):
        self.data = combined_data
        self._ensure_not_empty()

    def _ensure_not_empty(self):
        """
        Ensures that the DataFrame is not empty after loading and concatenation.
        """
        if self.data is None or self.data.empty:
            raise ValueError("The DataFrame is empty. Ensure that the CSV files were loaded and concatenated correctly.")

    def _ensure_datetime_column(self):
        """
        Converts 'Časovna značka' column to datetime with a specified format.
        Logs any invalid or missing date entries.
        """
        try:

            logging.info(f"First few rows of 'Časovna značka' before conversion:\n{self.data['Časovna značka'].head()}")

            #'Časovna značka' (2023-01-01T00:30)
            expected_format = '%Y-%m-%dT%H:%M'


            self.data['Časovna značka'] = pd.to_datetime(
                self.data['Časovna značka'],
                format=expected_format,
                errors='coerce'  
            )


            invalid_dates = self.data[self.data['Časovna značka'].isna()]
            if not invalid_dates.empty:
                logging.warning(f"Found {len(invalid_dates)} rows with invalid datetime entries:\n{invalid_dates}")


            logging.info(f"Before dropping NaT values, data contains {len(self.data)} rows.")
            self.data.dropna(subset=['Časovna značka'], inplace=True)
            logging.info(f"After dropping NaT values, data contains {len(self.data)} rows.")

            if not pd.api.types.is_datetime64_any_dtype(self.data['Časovna značka']): 
                raise ValueError("'Časovna značka' column is not a datetime dtype.")

        except Exception as e:
            logging.error(f"Error in processing 'Časovna značka': {e}")
            raise


    def add_day_of_week(self):
        """
        Adds a column for day of the week based on 'Časovna značka'.
        """
        try:
            self._ensure_datetime_column()
            self.data['day_of_week'] = self.data['Časovna značka'].dt.dayofweek
            logging.info("Day of the week column added successfully.")
        except Exception as e:
            logging.error(f"Failed to add day of the week column: {e}")
            raise

    def add_hour_column(self):
        """
        Adds a column for the hour of the day based on 'Časovna značka'.
        """
        try:
            self._ensure_datetime_column()
            self.data['hour'] = self.data['Časovna značka'].dt.hour
            logging.info("Hour column added successfully.")
        except Exception as e:
            logging.error(f"Failed to add hour column: {e}")
            raise

    def add_day_type_column(self):
        """
        Adds a column for the type of day (weekday or holiday) based on 'day_of_week' and specific holidays.
        """
        try:
            if 'day_of_week' not in self.data.columns:
                raise KeyError("The 'day_of_week' column is missing.")

            fixed_holidays = {
                '01-01', '02-01', '08-02', '27-04', '01-05', '02-05',
                '25-06', '15-08', '31-10', '01-11', '25-12', '26-12',
            }

            self.data['day_type'] = self.data['day_of_week'].apply(
                lambda x: 'Delavnik' if x <= 4 else 'Praznik'
            )
            self.data['date_str'] = self.data['Časovna značka'].dt.strftime('%d-%m')
            self.data.loc[
                self.data['date_str'].isin(fixed_holidays),
                'day_type',
            ] = 'Praznik'

            # Velikonočni ponedeljek je premični praznik in ga fiksni seznam
            # ne more pravilno zajeti.
            easter_mondays = {
                easter(int(year)) + timedelta(days=1)
                for year in self.data['Časovna značka'].dt.year.dropna().unique()
            }
            date_only = self.data['Časovna značka'].dt.date
            self.data.loc[date_only.isin(easter_mondays), 'day_type'] = 'Praznik'

            self.data.drop(columns=['date_str'], inplace=True)
            logging.info("Day type column added successfully.")
        except Exception as e:
            logging.error(f"Failed to add day type column: {e}")
            raise

    def add_tariff_column(self):
        """
        Adds a column for the tariff based on 'day_type' and 'hour'.
        """
        try:
            if 'day_type' not in self.data.columns or 'hour' not in self.data.columns:
                raise KeyError("The 'day_type' or 'hour' column is missing.")

            # Časovna značka pri merilnih profilih praviloma predstavlja konec
            # 15-minutnega intervala: VT je delavnik od 06:15 do vključno
            # 22:00, MT pa ponoči, ob vikendih in praznikih.
            self.data['tariff'] = 'MT'
            minute_of_day = (
                self.data['Časovna značka'].dt.hour * 60
                + self.data['Časovna značka'].dt.minute
            )
            self.data.loc[
                (self.data['day_type'] == 'Delavnik')
                & (minute_of_day > 6 * 60)
                & (minute_of_day <= 22 * 60),
                'tariff'
            ] = 'VT'

            logging.info("Tariff column added successfully.")
        except Exception as e:
            logging.error(f"Failed to add tariff column: {e}")
            raise
