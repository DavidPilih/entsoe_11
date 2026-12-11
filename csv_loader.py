#csv_loader.py

import pandas as pd
import os
import logging
import calendar
import math
import random
from constants import Constants

from contextvars import ContextVar
from contextlib import contextmanager

_HEAT_PUMP_PROFILE_CONTEXT = ContextVar("heat_pump_profile_path", default=None)

@contextmanager
def heat_pump_profile_context(profile_path=None):
    """Izbira za sinhroni klic simulacije; brez spreminjanja Constants."""
    token = _HEAT_PUMP_PROFILE_CONTEXT.set(profile_path)
    try:
        yield
    finally:
        _HEAT_PUMP_PROFILE_CONTEXT.reset(token)


def _resolve_heat_pump_profile_path(profile_path=None):
    requested = os.path.abspath(profile_path or Constants.PROFILE_DATA_PATH)
    default = os.path.abspath(Constants.PROFILE_DATA_PATH)
    selected = _HEAT_PUMP_PROFILE_CONTEXT.get()
    if selected and os.path.normcase(requested) == os.path.normcase(default):
        return os.path.abspath(selected)
    return requested


def parse_mixed_datetime(series):
    """
    Robustno branje časovnih oznak:
    - ISO zapis: 2025-01-01T00:15
    - slovenski zapis: 01.01.2025 00:15
    """
    text = series.astype(str).str.strip()

    iso_like = text.str.match(
        r"^\d{4}-\d{2}-\d{2}([T\s]\d{2}:\d{2}(:\d{2})?)?"
    )

    parsed = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")

    if iso_like.any():
        parsed.loc[iso_like] = pd.to_datetime(
            text.loc[iso_like],
            errors="coerce",
            dayfirst=False
        )

    if (~iso_like).any():
        parsed.loc[~iso_like] = pd.to_datetime(
            text.loc[~iso_like],
            errors="coerce",
            dayfirst=True
        )

    return parsed


HEAT_PUMP_FACTOR_COLUMN_CANDIDATES = (
    "faktor_kwel_na_kwth",
    "HP_factor",
    "HP",
)

HEAT_PUMP_TIMESTAMP_COLUMN_CANDIDATES = (
    "Casovna znacka",
    "Časovna značka",
    "datum_cas_lokalno",
    "datetime",
    "timestamp",
)

HEAT_PUMP_REFERENCE_YEAR = 2025
HEAT_PUMP_LOCAL_TIMEZONE = "Europe/Ljubljana"
HEAT_PUMP_INTERVAL_MINUTES = 15
HEAT_PUMP_INTERVAL_DELTA = pd.Timedelta(minutes=HEAT_PUMP_INTERVAL_MINUTES)


def _is_last_sunday(timestamp, month):
    timestamp = pd.Timestamp(timestamp)
    return (
        timestamp.month == int(month)
        and timestamp.weekday() == 6
        and timestamp.day >= 25
    )


def _heat_pump_calendar_key(timestamp_series):
    return timestamp_series.dt.strftime("%m-%d-%H-%M")


def load_heat_pump_factor_profile(profile_path=None):
    """
    Prebere in preveri normirani letni profil toplotne črpalke.

    Referenčni profil mora vsebovati 35.040 zaporednih 15-minutnih vrednosti
    navadnega leta. Časovni stolpec je priporočljiv; če ga ni, se uporabi
    kanonični koledar referenčnega leta 2025.
    """
    resolved_path = _resolve_heat_pump_profile_path(profile_path)
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(
            f"Profil toplotne črpalke ni najden: {resolved_path}"
        )

    data = pd.read_csv(
        resolved_path,
        sep=None,
        engine="python",
        encoding="utf-8",
    )
    data.columns = [str(column).strip() for column in data.columns]

    factor_col = next(
        (col for col in HEAT_PUMP_FACTOR_COLUMN_CANDIDATES if col in data.columns),
        None,
    )
    if factor_col is None:
        raise ValueError(
            "V profilu TČ ne najdem faktorja. Pričakujem enega od stolpcev: "
            + ", ".join(HEAT_PUMP_FACTOR_COLUMN_CANDIDATES)
        )

    factors = pd.to_numeric(data[factor_col], errors="coerce")
    if factors.isna().any():
        invalid_count = int(factors.isna().sum())
        raise ValueError(
            f"Profil TČ vsebuje {invalid_count} neveljavnih faktorjev."
        )

    factors = factors.astype(float).reset_index(drop=True)
    if len(factors) != 35040:
        raise ValueError(
            "Referenčni profil TČ mora imeti 35.040 15-minutnih vrednosti "
            f"navadnega leta; prebranih je {len(factors)}."
        )
    if (factors < 0).any():
        raise ValueError("Profil TČ vsebuje negativne faktorje.")

    timestamp_col = next(
        (col for col in HEAT_PUMP_TIMESTAMP_COLUMN_CANDIDATES if col in data.columns),
        None,
    )

    if timestamp_col is None:
        reference_times = pd.Series(
            pd.date_range(
                start=f"{HEAT_PUMP_REFERENCE_YEAR}-01-01 00:00",
                periods=len(factors),
                freq=f"{HEAT_PUMP_INTERVAL_MINUTES}min",
            )
        )
    else:
        reference_times = parse_mixed_datetime(data[timestamp_col]).reset_index(drop=True)
        if reference_times.isna().any():
            invalid_count = int(reference_times.isna().sum())
            raise ValueError(
                f"Referenčni profil TČ vsebuje {invalid_count} neveljavnih "
                "časovnih oznak."
            )

    reference_diffs = reference_times.diff().dropna()
    invalid_reference_steps = reference_diffs[
        reference_diffs != HEAT_PUMP_INTERVAL_DELTA
    ]
    if not invalid_reference_steps.empty:
        first_bad_index = int(invalid_reference_steps.index[0])
        previous_time = reference_times.iloc[first_bad_index - 1]
        current_time = reference_times.iloc[first_bad_index]
        raise ValueError(
            "Referenčni profil TČ ni v pravilnem neprekinjenem 15-minutnem "
            "vrstnem redu. Prvo odstopanje je med "
            f"{previous_time} in {current_time}."
        )

    calendar_keys = _heat_pump_calendar_key(reference_times)
    if calendar_keys.duplicated().any():
        duplicate_examples = calendar_keys[calendar_keys.duplicated(keep=False)].head(8).tolist()
        raise ValueError(
            "Referenčni profil TČ vsebuje podvojene koledarske intervale: "
            f"{duplicate_examples}."
        )

    return pd.DataFrame(
        {
            "referencni_cas": reference_times,
            "calendar_key": calendar_keys,
            "HP_factor": factors,
        }
    )


def load_heat_pump_factor_series(profile_path=None):
    """Vrne samo normirani faktor [kWel/kWth] iz preverjenega profila TČ."""
    return load_heat_pump_factor_profile(profile_path)["HP_factor"].reset_index(drop=True)


def _detect_heat_pump_timestamp_convention(timestamp_series):
    """
    Ugotovi, ali časovna značka predstavlja začetek ali konec intervala.

    MojElektro praviloma uporablja konec intervala: prvi zapis je 1. 1. ob
    00:15, zadnji pa 1. 1. naslednjega leta ob 00:00. Podprt je tudi profil,
    označen z začetki intervalov (00:00 ... 23:45).
    """
    if timestamp_series.empty:
        return "end"

    first_time = pd.Timestamp(timestamp_series.iloc[0])
    last_time = pd.Timestamp(timestamp_series.iloc[-1])

    looks_like_start = (
        first_time.month == 1
        and first_time.day == 1
        and first_time.hour == 0
        and first_time.minute == 0
        and last_time.month == 12
        and last_time.day == 31
        and last_time.hour == 23
        and last_time.minute == 45
        and last_time.year == first_time.year
    )
    if looks_like_start:
        return "start"

    looks_like_end = (
        first_time.month == 1
        and first_time.day == 1
        and first_time.hour == 0
        and first_time.minute == 15
        and last_time.month == 1
        and last_time.day == 1
        and last_time.hour == 0
        and last_time.minute == 0
        and last_time.year == first_time.year + 1
    )
    if looks_like_end:
        return "end"

    # Aplikacija je zgrajena okoli MojElektro profilov, kjer oznaka pomeni
    # konec intervala. Pri delnem letu ali netipičnih mejah zato varno
    # ohranimo isto konvencijo.
    return "end"


def _classify_user_time_sequence(timestamp_series):
    """
    Preveri vrstni red uporabniških časovnih oznak.

    Dovoljena sta dva običajna zapisa:
    - neprekinjen lokalni koledar s korakom 15 minut,
    - dejanski slovenski lokalni čas, kjer je spomladi skok +75 minut in
      jeseni en pričakovan skok -45 minut zaradi premika ure.
    """
    differences = timestamp_series.diff()
    spring_jumps = []
    autumn_fallbacks = []
    invalid_steps = []

    for index in range(1, len(timestamp_series)):
        previous_time = pd.Timestamp(timestamp_series.iloc[index - 1])
        current_time = pd.Timestamp(timestamp_series.iloc[index])
        difference = current_time - previous_time

        if difference == HEAT_PUMP_INTERVAL_DELTA:
            continue

        is_spring_jump = (
            difference == pd.Timedelta(minutes=75)
            and previous_time.date() == current_time.date()
            and _is_last_sunday(current_time, 3)
            and previous_time.hour == 1
            and current_time.hour == 3
        )
        if is_spring_jump:
            spring_jumps.append(index)
            continue

        is_autumn_fallback = (
            difference == pd.Timedelta(minutes=-45)
            and previous_time.date() == current_time.date()
            and _is_last_sunday(current_time, 10)
            and previous_time.hour == 2
            and current_time.hour == 2
        )
        if is_autumn_fallback:
            autumn_fallbacks.append(index)
            continue

        invalid_steps.append(
            {
                "row": index + 1,
                "previous": previous_time,
                "current": current_time,
                "difference_minutes": difference.total_seconds() / 60.0,
            }
        )

    if invalid_steps:
        examples = "; ".join(
            f"vrstica {item['row']}: {item['previous']} -> {item['current']} "
            f"({item['difference_minutes']:.0f} min)"
            for item in invalid_steps[:5]
        )
        raise ValueError(
            "Časovne oznake uporabniškega profila vsebujejo nepričakovane "
            "preskoke ali napačen vrstni red. Dovoljen je korak 15 minut ter "
            "običajna prehoda na poletni/zimski čas. Primeri: "
            + examples
        )

    duplicate_mask = timestamp_series.duplicated(keep=False)
    if duplicate_mask.any():
        duplicated_times = timestamp_series[duplicate_mask]
        invalid_duplicates = duplicated_times[
            ~duplicated_times.apply(
                lambda value: _is_last_sunday(value, 10)
                and pd.Timestamp(value).hour == 2
            )
        ]
        if not invalid_duplicates.empty:
            examples = invalid_duplicates.astype(str).head(8).tolist()
            raise ValueError(
                "Uporabniški profil vsebuje podvojene časovne oznake izven "
                "pričakovane ponovljene ure ob prehodu na zimski čas: "
                f"{examples}."
            )

    return {
        "spring_jump_count": len(spring_jumps),
        "autumn_fallback_count": len(autumn_fallbacks),
        "uses_dst_clock": bool(spring_jumps or autumn_fallbacks),
    }


def _localize_user_times_for_interval_shift(timestamp_series):
    """Lokalizira časovne oznake in pravilno razreši ponovljeno jesensko uro."""
    local_index = pd.DatetimeIndex(timestamp_series)

    try:
        return local_index.tz_localize(
            HEAT_PUMP_LOCAL_TIMEZONE,
            ambiguous="infer",
            nonexistent="raise",
        )
    except Exception as infer_error:
        # Rezervna pot: pri ponovljeni uri je prva pojavitev poletni čas,
        # druga pa zimski čas. Za neambiguous čase pandas vrednost ignorira.
        occurrence_counter = {}
        ambiguous_flags = []
        for timestamp in local_index:
            timestamp = pd.Timestamp(timestamp)
            if _is_last_sunday(timestamp, 10) and timestamp.hour == 2:
                occurrence = occurrence_counter.get(timestamp, 0)
                ambiguous_flags.append(occurrence == 0)
                occurrence_counter[timestamp] = occurrence + 1
            else:
                ambiguous_flags.append(False)

        try:
            return local_index.tz_localize(
                HEAT_PUMP_LOCAL_TIMEZONE,
                ambiguous=ambiguous_flags,
                nonexistent="raise",
            )
        except Exception as fallback_error:
            raise ValueError(
                "Časovnih oznak ni mogoče pravilno razrešiti v časovnem pasu "
                f"{HEAT_PUMP_LOCAL_TIMEZONE}. Prva napaka: {infer_error}; "
                f"rezervna napaka: {fallback_error}."
            ) from fallback_error


def _build_interval_start_times(timestamp_series, convention, uses_dst_clock):
    if convention == "start":
        return timestamp_series.copy()

    if not uses_dst_clock:
        return timestamp_series - HEAT_PUMP_INTERVAL_DELTA

    localized_end_times = _localize_user_times_for_interval_shift(timestamp_series)
    localized_start_times = localized_end_times - HEAT_PUMP_INTERVAL_DELTA
    return pd.Series(
        localized_start_times.tz_convert(HEAT_PUMP_LOCAL_TIMEZONE).tz_localize(None),
        index=timestamp_series.index,
    )


def _map_heat_pump_factors_to_interval_starts(interval_start_times, factor_profile):
    lookup = factor_profile.set_index("calendar_key")["HP_factor"]
    interval_keys = _heat_pump_calendar_key(interval_start_times)
    mapped_factors = interval_keys.map(lookup)

    leap_day_mask = mapped_factors.isna() & (
        (interval_start_times.dt.month == 2)
        & (interval_start_times.dt.day == 29)
    )
    if leap_day_mask.any():
        times_of_day = interval_start_times.loc[leap_day_mask].dt.strftime("%H-%M")
        february_28_keys = "02-28-" + times_of_day
        march_1_keys = "03-01-" + times_of_day
        mapped_factors.loc[leap_day_mask] = (
            february_28_keys.map(lookup).to_numpy()
            + march_1_keys.map(lookup).to_numpy()
        ) / 2.0

    if mapped_factors.isna().any():
        bad_rows = mapped_factors[mapped_factors.isna()].index[:8]
        examples = [
            str(interval_start_times.loc[index])
            for index in bad_rows
        ]
        raise ValueError(
            "Za nekatere uporabniške intervale v referenčnem profilu TČ ni "
            "ustreznega 15-minutnega faktorja. Preverite ločljivost in časovne "
            f"oznake. Primeri začetkov intervalov: {examples}."
        )

    return mapped_factors.astype(float).reset_index(drop=True), int(leap_day_mask.sum())


def build_heat_pump_profile_for_timestamps(
    timestamps,
    thermal_power_kw,
    profile_path=None,
):
    """
    Normirani profil pomnoži z nazivno toplotno močjo TČ.

    Poravnava ni več odvisna od gole številke vrstice. Faktor se izbere po
    lokalnem mesecu, dnevu in uri začetka vsakega 15-minutnega intervala.
    Tako so pravilno podprti:
    - spomladanski preskok ure,
    - ponovljena jesenska ura,
    - profili drugih let,
    - prestopno leto (29. februar se interpolira med 28. 2. in 1. 3.),
    - časovne oznake na začetku ali koncu intervala.

    Rezultat:
    - HP_factor: kWel/kWth,
    - Toplotna črpalka moč (kW): povprečna električna moč intervala,
    - HP_scaled / Toplotna črpalka (kWh): električna energija v 15 minutah.
    """
    thermal_power_kw = float(thermal_power_kw or 0.0)
    if thermal_power_kw < 0:
        raise ValueError("Nazivna toplotna moč TČ ne sme biti negativna.")

    timestamp_series = parse_mixed_datetime(pd.Series(timestamps)).reset_index(drop=True)
    if timestamp_series.isna().any():
        invalid_count = int(timestamp_series.isna().sum())
        raise ValueError(
            "Profila TČ ni mogoče poravnati, ker uporabniški profil vsebuje "
            f"{invalid_count} neveljavnih časovnih oznak."
        )
    if timestamp_series.empty:
        raise ValueError("Profila TČ ni mogoče pripraviti brez časovnih oznak.")

    sequence_diagnostics = _classify_user_time_sequence(timestamp_series)
    timestamp_convention = _detect_heat_pump_timestamp_convention(timestamp_series)
    interval_start_times = _build_interval_start_times(
        timestamp_series,
        timestamp_convention,
        sequence_diagnostics["uses_dst_clock"],
    )

    factor_profile = load_heat_pump_factor_profile(profile_path)
    factors, leap_day_interval_count = _map_heat_pump_factors_to_interval_starts(
        interval_start_times,
        factor_profile,
    )

    electric_power_kw = factors * thermal_power_kw
    interval_energy_kwh = electric_power_kw * float(Constants.casovni_korak_h)

    result = pd.DataFrame(
        {
            "Časovna značka": timestamp_series,
            "Začetek intervala TČ": interval_start_times,
            "HP_factor": factors,
            "Toplotna črpalka moč (kW)": electric_power_kw,
            "HP_scaled": interval_energy_kwh,
            "Toplotna črpalka (kWh)": interval_energy_kwh,
        }
    )
    result.attrs["heat_pump_alignment"] = {
        **sequence_diagnostics,
        "timestamp_convention": timestamp_convention,
        "leap_day_interval_count": leap_day_interval_count,
        "alignment_method": "local_calendar_interval_start",
    }
    return result



EV_REFERENCE_REQUIRED_COLUMNS = (
    "event_id",
    "month",
    "day",
    "start_hour",
    "start_minute",
    "reference_intervals",
)


def load_ev_reference_events(profile_path=None):
    """
    Prebere referenčne nočne dogodke polnjenja EV.

    Datoteka ne vsebuje porabe konkretnega uporabnika, ampak samo časovni
    vzorec: datume, začetke in relativna trajanja nočnih polnjenj. Dnevni
    dogodki iz izvornega merilnega profila niso vključeni.
    """
    resolved_path = os.path.abspath(
        profile_path or Constants.EV_REFERENCE_EVENTS_PATH
    )
    if not os.path.exists(resolved_path):
        raise FileNotFoundError(
            f"Referenčni dogodki polnjenja EV niso najdeni: {resolved_path}"
        )

    events = pd.read_csv(resolved_path, encoding="utf-8")
    events.columns = [str(column).strip() for column in events.columns]

    missing = [
        column
        for column in EV_REFERENCE_REQUIRED_COLUMNS
        if column not in events.columns
    ]
    if missing:
        raise ValueError(
            "V referenčni datoteki EV manjkajo stolpci: " + ", ".join(missing)
        )

    for column in EV_REFERENCE_REQUIRED_COLUMNS:
        events[column] = pd.to_numeric(events[column], errors="coerce")

    if events[list(EV_REFERENCE_REQUIRED_COLUMNS)].isna().any().any():
        raise ValueError(
            "Referenčna datoteka EV vsebuje neveljavne številčne vrednosti."
        )

    integer_columns = [
        "event_id",
        "month",
        "day",
        "start_hour",
        "start_minute",
        "reference_intervals",
    ]
    for column in integer_columns:
        events[column] = events[column].astype(int)

    invalid = events[
        ~events["month"].between(1, 12)
        | ~events["day"].between(1, 31)
        | ~events["start_hour"].between(0, 23)
        | ~events["start_minute"].isin([0, 15, 30, 45])
        | (events["reference_intervals"] <= 0)
    ]
    if not invalid.empty:
        raise ValueError(
            "Referenčna datoteka EV vsebuje neveljaven datum, čas ali trajanje."
        )

    # Ohranimo izvorni vrstni red, ker predstavlja zaporedje dogodkov skozi leto.
    return events.reset_index(drop=True)


def _find_ev_start_index(interval_start_times, year, month, day, hour, minute):
    """Poišče točen ali prvi naslednji interval na izbranem lokalnem dnevu."""
    try:
        target = pd.Timestamp(
            year=int(year),
            month=int(month),
            day=int(day),
            hour=int(hour),
            minute=int(minute),
        )
    except ValueError:
        return None

    exact = interval_start_times[interval_start_times == target]
    if not exact.empty:
        return int(exact.index[0])

    same_day = interval_start_times[
        (interval_start_times.dt.year == target.year)
        & (interval_start_times.dt.month == target.month)
        & (interval_start_times.dt.day == target.day)
        & (
            (interval_start_times.dt.hour * 60 + interval_start_times.dt.minute)
            >= (target.hour * 60 + target.minute)
        )
    ]
    if same_day.empty:
        return None
    return int(same_day.index[0])


def _ev_event_slot_indices(interval_start_times, start_index, used_mask):
    """
    Vrne še proste zaporedne intervale od začetka dogodka do 08:00.

    Iteriramo po vrstnem redu vhodnega profila, zato sta pravilno obravnavana
    spomladanski preskok in ponovljena jesenska ura.
    """
    start_time = pd.Timestamp(interval_start_times.iloc[start_index])
    if start_time.hour <= 3:
        end_date = start_time.date()
    else:
        end_date = (start_time + pd.Timedelta(days=1)).date()

    slots = []
    for index in range(start_index, len(interval_start_times)):
        current = pd.Timestamp(interval_start_times.iloc[index])

        if current.date() > end_date:
            break
        if current.date() == end_date and current.hour >= 8:
            break

        # Dogodek ne sme segati več kot eno noč v prihodnost.
        if (current.date() - start_time.date()).days > 1:
            break

        if not bool(used_mask.iloc[index]):
            slots.append(index)

    return slots


def _fill_ev_slots(
    energy_series,
    used_mask,
    slot_indices,
    requested_energy_kwh,
    session_power_kw=None,
    first_interval_fraction=1.0,
):
    """
    Zaporedne intervale napolni s stabilnim platojem posamezne seje.

    Polni 15-minutni intervali praviloma uporabljajo nazivno moč 7,8 kW.
    Prvi interval je lahko delen, kar predstavlja priklop vozila znotraj
    intervala. Zadnji interval je samodejno delen, kadar zahtevana energija
    ni večkratnik energije polnega intervala. Moč nikoli ne preseže 8 kW.
    """
    remaining = max(0.0, float(requested_energy_kwh))
    max_power_kw = float(Constants.EV_MAX_CHARGING_POWER_KW)
    selected_power_kw = (
        max_power_kw
        if session_power_kw is None
        else min(max_power_kw, max(0.1, float(session_power_kw)))
    )
    interval_cap_kwh = (
        selected_power_kw * float(Constants.casovni_korak_h)
    )
    first_fraction = min(1.0, max(0.25, float(first_interval_fraction)))
    assigned_slot_count = 0

    for index in slot_indices:
        if remaining <= 1e-12:
            break
        if bool(used_mask.iloc[index]):
            continue

        slot_cap_kwh = interval_cap_kwh
        if assigned_slot_count == 0:
            slot_cap_kwh *= first_fraction

        assigned = min(slot_cap_kwh, remaining)
        energy_series.iloc[index] += assigned
        used_mask.iloc[index] = True
        remaining -= assigned
        assigned_slot_count += 1

    return max(0.0, remaining)


def _extend_ev_session_slots(
    energy_series,
    used_mask,
    slot_indices,
    requested_energy_kwh,
    session_power_kw,
):
    """
    Podaljša že začeto sejo brez umetnega padca moči sredi polnjenja.

    Če je zadnji uporabljeni interval delno zapolnjen, ga najprej dopolni do
    stabilnega platoja. Izjema je seja z enim samim delnim prvim intervalom:
    tega ne dopolnimo, ker predstavlja priklop znotraj intervala, temveč
    nadaljujemo v naslednjem intervalu. Nato se polnjenje nadaljuje zaporedno.
    """
    remaining = max(0.0, float(requested_energy_kwh))
    if remaining <= 1e-12:
        return 0.0

    max_power_kw = float(Constants.EV_MAX_CHARGING_POWER_KW)
    selected_power_kw = min(
        max_power_kw,
        max(0.1, float(session_power_kw)),
    )
    interval_cap_kwh = (
        selected_power_kw * float(Constants.casovni_korak_h)
    )

    ordered_slots = list(slot_indices)
    used_positions = [
        position
        for position, index in enumerate(ordered_slots)
        if bool(used_mask.iloc[index])
    ]

    start_position = 0
    if used_positions:
        last_used_position = max(used_positions)
        last_used_index = ordered_slots[last_used_position]

        # Dopolnimo samo pravi zadnji delni interval, ne pa edinega prvega
        # intervala, ki je lahko delen zaradi priklopa sredi četrt ure.
        if len(used_positions) > 1:
            current_energy = float(energy_series.iloc[last_used_index])
            available_top_up = max(0.0, interval_cap_kwh - current_energy)
            if available_top_up > 1e-12:
                assigned = min(available_top_up, remaining)
                energy_series.iloc[last_used_index] += assigned
                remaining -= assigned
                if remaining <= 1e-12:
                    return 0.0

        start_position = last_used_position + 1

    for index in ordered_slots[start_position:]:
        if remaining <= 1e-12:
            break
        if bool(used_mask.iloc[index]):
            continue

        assigned = min(interval_cap_kwh, remaining)
        energy_series.iloc[index] += assigned
        used_mask.iloc[index] = True
        remaining -= assigned

    return max(0.0, remaining)


def _select_naturally_spaced_items(
    items,
    count,
    max_gap_days,
    seed,
):
    """
    Izbere dogodke po naravno spremenljivih razmikih, vendar brez dolgih vrzeli.

    Razmiki niso več povsem periodični. Generator je determinističen, zato isti
    vhodni profil in ista kilometrina vedno vrneta enak rezultat.
    """
    if count <= 0 or not items:
        return []
    if count >= len(items):
        return list(items)
    if count == 1:
        return [items[len(items) // 2]]

    rng = random.Random(int(seed))
    total_days = len(items)
    gap_count = count - 1
    max_gap = max(1, int(max_gap_days))

    # Začetek in konec leta ne ostaneta brez polnjenja več kot približno
    # polovico dovoljenega največjega razmika.
    edge_limit = min(max_gap - 1, max(0, total_days - count))
    start_offset = rng.randint(0, edge_limit) if edge_limit > 0 else 0
    end_offset = rng.randint(0, edge_limit) if edge_limit > 0 else 0
    target_span = total_days - 1 - start_offset - end_offset

    minimum_span = gap_count
    maximum_span = gap_count * max_gap
    target_span = min(maximum_span, max(minimum_span, target_span))

    # Začetni vzorec daje večjo verjetnost dvema in trem dnevom, občasno pa
    # tudi zaporednima dnevoma. Nato se vsota razmikov natančno prilagodi
    # razpoložljivemu koledarskemu obsegu.
    gap_choices = list(range(1, max_gap + 1))
    if max_gap >= 3:
        gap_weights = [0.14, 0.46, 0.40] + [0.0] * (max_gap - 3)
    elif max_gap == 2:
        gap_weights = [0.25, 0.75]
    else:
        gap_weights = [1.0]

    gaps = rng.choices(gap_choices, weights=gap_weights, k=gap_count)

    while sum(gaps) < target_span:
        candidates = [i for i, gap in enumerate(gaps) if gap < max_gap]
        if not candidates:
            break
        gaps[rng.choice(candidates)] += 1

    while sum(gaps) > target_span:
        candidates = [i for i, gap in enumerate(gaps) if gap > 1]
        if not candidates:
            break
        gaps[rng.choice(candidates)] -= 1

    positions = [start_offset]
    for gap in gaps:
        positions.append(positions[-1] + gap)

    # Zaradi zaokroževanja ali skrajšanega vhodnega obdobja ostanemo znotraj
    # razpoložljivih kandidatov in odstranimo morebitne podvojitve.
    positions = sorted(
        {min(total_days - 1, max(0, int(position))) for position in positions}
    )
    if len(positions) < count:
        available = [i for i in range(total_days) if i not in positions]
        rng.shuffle(available)
        positions.extend(available[: count - len(positions)])
        positions.sort()

    return [items[position] for position in positions[:count]]


def _natural_ev_session_parameters(rng, event_index):
    """Vrne stabilno moč platoja, delni prvi interval in energijsko utež."""
    max_power = float(Constants.EV_MAX_CHARGING_POWER_KW)
    nominal_power = float(Constants.EV_NOMINAL_CHARGING_POWER_KW)
    session_power_kw = min(max_power, max(0.1, nominal_power))

    # Priklop znotraj 15-minutnega intervala ustvari realističen delni prvi
    # korak. Vsi naslednji polni intervali ostanejo na istem platoju 7,8 kW.
    first_interval_fraction = rng.choice([0.55, 0.70, 0.85, 1.00])

    # Različne dnevne vožnje ustvarijo različno količino energije in s tem
    # predvsem različno trajanje seje, ne pa naključne moči polnilnice.
    energy_weight = rng.triangular(0.62, 1.38, 1.0)

    # Majhen determinističen popravek prepreči povsem ponavljajoč vzorec sej.
    energy_weight *= 1.0 + 0.025 * ((event_index % 5) - 2)

    return {
        "session_power_kw": float(session_power_kw),
        "first_interval_fraction": float(first_interval_fraction),
        "energy_weight": max(0.55, float(energy_weight)),
    }


def _balanced_ev_start_pattern(events):
    """
    Vrne majhen nabor večernih začetkov polnjenja v minutah po polnoči.

    Referenčni profil se uporabi samo za oceno tipične nočne ure začetka,
    ne pa več za kopiranje konkretnih datumov uporabnikovega vodje. Tako
    dopusti, službene poti ali polnjenje drugje ne ustvarjajo več dolgih
    umetnih vrzeli v generičnem profilu.
    """
    evening = events[
        events["start_hour"].between(20, 23)
    ].copy()

    if evening.empty:
        base_minute = 22 * 60 + 30
    else:
        minute_of_day = (
            evening["start_hour"] * 60 + evening["start_minute"]
        )
        base_minute = int(round(float(minute_of_day.median()) / 15.0) * 15)

    base_minute = min(23 * 60 + 15, max(21 * 60 + 30, base_minute))
    offsets = [0, -30, 30, -15, 15, -45, 45]

    pattern = []
    for offset in offsets:
        value = int(round((base_minute + offset) / 15.0) * 15)
        value = min(23 * 60 + 45, max(20 * 60 + 30, value))
        if value not in pattern:
            pattern.append(value)

    return pattern or [22 * 60 + 30]


def _build_balanced_ev_candidates(
    interval_start_times,
    year,
    start_pattern_minutes,
    used_mask,
    seed,
):
    """Pripravi naravno raznolike možne nočne dogodke za vsak dan."""
    year_mask = interval_start_times.dt.year == int(year)
    available_dates = sorted(
        set(interval_start_times.loc[year_mask].dt.date.tolist())
    )

    rng = random.Random(int(seed))
    candidates = []
    for position, charge_date in enumerate(available_dates):
        start_minute_of_day = rng.choice(start_pattern_minutes)

        # Ob koncu tedna se vozilo lahko priklopi nekoliko prej, med tednom
        # pa občasno pozneje. Premiki ostanejo na 15-minutni mreži.
        if charge_date.weekday() >= 5:
            start_minute_of_day -= rng.choice([0, 15, 30, 45])
        else:
            start_minute_of_day += rng.choice([-15, 0, 0, 15, 30])

        # Dodaten majhen premik prepreči ponavljanje povsem enakega cikla.
        if position % 11 == 0:
            start_minute_of_day += 15
        elif position % 13 == 0:
            start_minute_of_day -= 15

        start_minute_of_day = int(
            round(start_minute_of_day / 15.0) * 15
        )
        start_minute_of_day = min(
            23 * 60 + 45,
            max(20 * 60, start_minute_of_day),
        )
        hour = int(start_minute_of_day // 60)
        minute = int(start_minute_of_day % 60)

        start_index = _find_ev_start_index(
            interval_start_times,
            year,
            charge_date.month,
            charge_date.day,
            hour,
            minute,
        )
        if start_index is None:
            continue

        slots = _ev_event_slot_indices(
            interval_start_times,
            int(start_index),
            used_mask,
        )
        # Zahtevamo vsaj eno uro razpoložljivega nočnega okna. S tem se
        # izognemo kratkemu dogodku povsem na koncu naloženega profila.
        if len(slots) < 4:
            continue

        candidates.append(
            {
                "start_index": int(start_index),
                "start_time": pd.Timestamp(
                    interval_start_times.iloc[int(start_index)]
                ),
                "slots": slots,
            }
        )

    return candidates

def _max_gap_between_ev_events_days(event_times):
    if len(event_times) < 2:
        return 0.0
    ordered = pd.Series(pd.to_datetime(event_times)).sort_values()
    return float(ordered.diff().dropna().dt.total_seconds().max() / 86400.0)


def build_ev_fleet_profile_for_timestamps(
    timestamps,
    annual_kilometres,
    charger_count,
):
    """Deterministicen 15-minutni profil za podjetje z vec EV polnilnimi mesti.

    Skupni km/leto dolocajo energijo, stevilo polnilnih mest pa razpolozljivo
    socasno moc. Seje se pojavljajo podnevi in ponoci; cena elektrike se ne
    uporablja. Rezultat je ponovljiv za enake vhode.
    """
    annual_kilometres = float(annual_kilometres or 0.0)
    charger_count = int(charger_count or 1)
    if annual_kilometres < 0:
        raise ValueError("Letno stevilo kilometrov EV ne sme biti negativno.")
    if charger_count < 2:
        return build_ev_charging_profile_for_timestamps(timestamps, annual_kilometres)

    timestamp_series = parse_mixed_datetime(pd.Series(timestamps)).reset_index(drop=True)
    if timestamp_series.isna().any() or timestamp_series.empty:
        raise ValueError("Profila EV ni mogoce pripraviti brez veljavnih casovnih oznak.")
    diag = _classify_user_time_sequence(timestamp_series)
    convention = _detect_heat_pump_timestamp_convention(timestamp_series)
    starts = _build_interval_start_times(timestamp_series, convention, diag["uses_dst_clock"]).reset_index(drop=True)

    dt = float(Constants.casovni_korak_h)
    charger_kw = float(Constants.EV_MAX_CHARGING_POWER_KW)
    interval_per_charger_kwh = charger_kw * dt
    total_interval_cap = charger_count * interval_per_charger_kwh
    energy = pd.Series(0.0, index=starts.index, dtype=float)

    # Poslovni profil: jutranji/dopoldanski in popoldanski promet, z realnim
    # vecernim/nocnim polnjenjem. To niso cenovni signali, ampak utezi prihodov.
    hour_weights = {
        0: 0.45, 1: 0.35, 2: 0.25, 3: 0.20, 4: 0.20, 5: 0.30,
        6: 0.55, 7: 0.85, 8: 1.25, 9: 1.35, 10: 1.15, 11: 1.00,
        12: 0.95, 13: 1.00, 14: 1.10, 15: 1.20, 16: 1.15, 17: 1.00,
        18: 0.85, 19: 0.75, 20: 0.70, 21: 0.75, 22: 0.70, 23: 0.55,
    }

    years = sorted(int(y) for y in starts.dt.year.unique())
    session_count = 0
    for year in years:
        idxs = list(starts.index[starts.dt.year == year])
        if not idxs:
            continue
        target = annual_kilometres * float(Constants.EV_CONSUMPTION_KWH_PER_100KM) / 100.0
        max_possible = len(idxs) * total_interval_cap
        if target > max_possible + 1e-6:
            raise ValueError(
                f"Z {charger_count} polnilnimi mesti po {charger_kw:g} kW ni mogoce "
                f"razporediti {target:.1f} kWh v letu {year}."
            )
        rng = random.Random(731_921 + year * 101 + charger_count * 1009 + int(round(annual_kilometres * 10)))
        remaining = target
        attempts = 0
        max_attempts = max(20000, len(idxs) * 20)
        while remaining > 1e-8 and attempts < max_attempts:
            attempts += 1
            # Izberi zacetni interval po casovni utezi in z rahlo manj vikend prometa.
            candidates = rng.sample(idxs, min(96, len(idxs)))
            def score(j):
                ts = starts.iloc[j]
                w = hour_weights[int(ts.hour)] * (0.72 if ts.weekday() >= 5 else 1.0)
                return rng.random() ** (1.0 / max(w, 0.05))
            start_i = max(candidates, key=score)
            # Tipicna seja 8-32 kWh, obcasno krajsa/daljsa; vedno v kosu.
            session_kwh = min(remaining, max(4.0, min(40.0, rng.gauss(18.0, 7.0))))
            j = start_i
            allocated = 0.0
            while allocated + 1e-9 < session_kwh and j < len(starts):
                if starts.iloc[j].year != year:
                    break
                free = max(0.0, total_interval_cap - float(energy.iloc[j]))
                if free <= 1e-10:
                    j += 1
                    continue
                add = min(interval_per_charger_kwh, free, session_kwh - allocated, remaining)
                energy.iloc[j] += add
                allocated += add
                remaining -= add
                j += 1
            if allocated > 1e-9:
                session_count += 1
        if remaining > 1e-6:
            # Deterministicen fallback: zapolni prosto kapaciteto brez izgube energije.
            for j in idxs:
                free = max(0.0, total_interval_cap - float(energy.iloc[j]))
                add = min(free, remaining)
                energy.iloc[j] += add
                remaining -= add
                if remaining <= 1e-8:
                    break
        if remaining > 1e-6:
            raise ValueError(f"Flotnega EV profila ni bilo mogoce energijsko zapreti; manjka {remaining:.3f} kWh.")

    power = energy / dt
    result = pd.DataFrame({
        "Casovna znacka": timestamp_series,
        "Zacetek intervala EV": starts,
        "EV moc polnjenja (kW)": power,
        "EV_scaled": energy,
        "EV polnjenje (kWh)": energy,
    })
    # Ohranimo tocna slovenska imena stolpcev, ki jih uporablja preostanek aplikacije.
    result = result.rename(columns={
        "Casovna znacka": "Časovna značka",
        "Zacetek intervala EV": "Začetek intervala EV",
        "EV moc polnjenja (kW)": "EV moč polnjenja (kW)",
    })
    result.attrs["ev_alignment"] = {
        **diag,
        "timestamp_convention": convention,
        "alignment_method": "deterministic_business_fleet_sessions",
        "annual_kilometres": annual_kilometres,
        "charger_count": charger_count,
        "annual_energy_target_kwh": annual_kilometres * float(Constants.EV_CONSUMPTION_KWH_PER_100KM) / 100.0,
        "profile_energy_kwh": float(energy.sum()),
        "max_charging_power_kw": float(power.max()),
        "session_count": int(session_count),
    }
    return result


def _ev_utc_interval_keys(timestamps):
    times = pd.DatetimeIndex(parse_mixed_datetime(pd.Series(timestamps)))
    if len(times) == 0 or times.hasnans:
        raise ValueError("Profil EV ali objekta nima veljavnih časovnih oznak.")
    if times.tz is None:
        times = _localize_user_times_for_interval_shift(times)
    utc = times.tz_convert("UTC").tz_localize(None).to_numpy(dtype="datetime64[ns]")
    keys = utc.astype("<i8")
    step = 15 * 60 * 10**9
    if (keys % step != 0).any() or (keys[1:] - keys[:-1] != step).any():
        raise ValueError("Časi morajo biti urejeni, brez vrzeli, v 15-minutnih korakih. Ohranite vrstni red ponovljene jesenske ure.")
    return keys


def load_imported_ev_profile(file_bytes):
    """Naloži čas konca intervala in delovno energijo iz odjemnega XLSX profila."""
    from io import BytesIO
    import numpy as np

    data = pd.read_excel(BytesIO(file_bytes), sheet_name="Profil porabe energije",
                         engine="openpyxl", usecols=lambda c: str(c).strip() in {"Časovna značka", "Energija A+"})
    data.columns = data.columns.str.strip()
    if not {"Časovna značka", "Energija A+"}.issubset(data.columns):
        raise ValueError("List mora vsebovati stolpca 'Časovna značka' in 'Energija A+'.")
    values = data["Energija A+"].map(lambda v: v.strip().replace(",", ".") if isinstance(v, str) else v)
    energy = pd.to_numeric(values, errors="coerce").to_numpy(dtype="<f8")
    if not np.isfinite(energy).all() or (energy < 0).any():
        raise ValueError("Energija A+ mora vsebovati nenegativne številčne vrednosti v kWh; prazna polja niso ničle.")
    keys = _ev_utc_interval_keys(data["Časovna značka"])
    return keys.tobytes(), energy.tobytes()


def build_imported_ev_profile(timestamps, payload):
    """Uporabi izvorno energijo brez skaliranja, samo ob popolnem časovnem ujemanju."""
    import numpy as np
    source_keys = np.frombuffer(payload[0], dtype="<i8")
    energy = np.frombuffer(payload[1], dtype="<f8")
    target_keys = _ev_utc_interval_keys(timestamps)
    if len(energy) != len(source_keys) or not np.array_equal(source_keys, target_keys):
        raise ValueError("Profil polnilnice mora pokrivati iste 15-minutne intervale kot profil objekta. Preverite leto, obdobje, čas konca intervala in premik ure.")
    return pd.DataFrame({"EV moč polnjenja (kW)": energy * 4.0,
                         "EV_scaled": energy, "EV polnjenje (kWh)": energy})


def build_ev_charging_profile_for_timestamps(
    timestamps,
    annual_kilometres,
    events_path=None,
):
    """
    Pripravi naravno razgiban 15-minutni profil domačega polnjenja EV.

    Letna energija:
        E = km/leto * 16 kWh/100 km.

    Referenčna meritev določa samo značilno večerno območje priklopa. Konkretni
    datumi se ne kopirajo. Razmiki med dogodki, čas začetka, moč in energija
    posamezne seje se zmerno spreminjajo, vendar je rezultat determinističen.

    Polni intervali posamezne seje uporabljajo stabilen plato približno
    7,8 kW. Nižje moči se pojavijo predvsem v prvem in zadnjem delnem
    intervalu. Profil nikoli ne preseže 8 kW. Večja kilometrina podaljša ali
    zgosti nočna polnjenja, ne pa moči.
    """
    annual_kilometres = float(annual_kilometres or 0.0)
    if annual_kilometres < 0:
        raise ValueError("Letno število kilometrov EV ne sme biti negativno.")

    timestamp_series = parse_mixed_datetime(
        pd.Series(timestamps)
    ).reset_index(drop=True)
    if timestamp_series.isna().any():
        invalid_count = int(timestamp_series.isna().sum())
        raise ValueError(
            "Profila EV ni mogoče poravnati, ker uporabniški profil vsebuje "
            f"{invalid_count} neveljavnih časovnih oznak."
        )
    if timestamp_series.empty:
        raise ValueError("Profila EV ni mogoče pripraviti brez časovnih oznak.")

    sequence_diagnostics = _classify_user_time_sequence(timestamp_series)
    timestamp_convention = _detect_heat_pump_timestamp_convention(
        timestamp_series
    )
    interval_start_times = _build_interval_start_times(
        timestamp_series,
        timestamp_convention,
        sequence_diagnostics["uses_dst_clock"],
    ).reset_index(drop=True)

    events = load_ev_reference_events(events_path)
    start_pattern_minutes = _balanced_ev_start_pattern(events)

    energy_series = pd.Series(
        0.0,
        index=interval_start_times.index,
        dtype=float,
    )
    used_mask = pd.Series(
        False,
        index=interval_start_times.index,
        dtype=bool,
    )

    annual_energy_kwh = (
        annual_kilometres
        * float(Constants.EV_CONSUMPTION_KWH_PER_100KM)
        / 100.0
    )
    interval_cap_kwh = (
        float(Constants.EV_MAX_CHARGING_POWER_KW)
        * float(Constants.casovni_korak_h)
    )
    max_gap_days = max(
        1,
        int(Constants.EV_MAX_DAYS_BETWEEN_CHARGES),
    )
    target_average_gap_days = max(
        1.0,
        float(Constants.EV_TARGET_AVERAGE_GAP_DAYS),
    )
    typical_session_capacity_kwh = (
        float(Constants.EV_NOMINAL_CHARGING_POWER_KW)
        * float(Constants.EV_TYPICAL_SESSION_HOURS)
    )

    natural_event_count = 0
    overflow_event_count = 0
    unallocated_energy_kwh = 0.0
    allocated_event_times = []
    allocated_session_powers = []

    years = sorted(
        int(year) for year in interval_start_times.dt.year.unique()
    )
    for year in years:
        year_mask = interval_start_times.dt.year == year
        year_indices = interval_start_times.index[year_mask].tolist()
        if not year_indices:
            continue

        expected_intervals = (366 if calendar.isleap(year) else 365) * 96
        coverage_fraction = min(1.0, len(year_indices) / expected_intervals)
        target_energy_kwh = annual_energy_kwh * coverage_fraction
        if target_energy_kwh <= 1e-12:
            continue

        # Seed je stabilen: isti vhod in ista kilometrina vrneta isti profil,
        # vendar ta ni videti kot povsem periodičen umetni vzorec.
        year_seed = (
            int(year) * 10007
            + int(round(annual_kilometres * 10.0))
            + 270519
        )
        candidates = _build_balanced_ev_candidates(
            interval_start_times,
            year,
            start_pattern_minutes,
            used_mask,
            seed=year_seed + 11,
        )
        if not candidates:
            unallocated_energy_kwh += target_energy_kwh
            continue

        covered_days = max(
            1,
            (
                candidates[-1]["start_time"].date()
                - candidates[0]["start_time"].date()
            ).days
            + 1,
        )

        # S ciljnim povprečnim razmikom okoli 2,5 dneva dobimo mešanico
        # zaporednih dni ter dvo- in tridnevnih razmikov. Tako ni niti dolgih
        # praznin niti povsem enakomernega ritma.
        density_event_count = max(
            1,
            int(math.ceil(covered_days / target_average_gap_days)),
        )
        energy_event_count = max(
            1,
            int(
                math.ceil(
                    target_energy_kwh
                    / max(typical_session_capacity_kwh, interval_cap_kwh)
                )
            ),
        )
        selected_event_count = min(
            len(candidates),
            max(density_event_count, energy_event_count),
        )

        selected = _select_naturally_spaced_items(
            candidates,
            selected_event_count,
            max_gap_days=max_gap_days,
            seed=year_seed + 29,
        )

        session_rng = random.Random(year_seed + 47)
        session_specs = []
        for event_index, item in enumerate(selected):
            parameters = _natural_ev_session_parameters(
                session_rng,
                event_index,
            )
            session_specs.append({**item, **parameters})

        total_weight = float(
            sum(item["energy_weight"] for item in session_specs)
        )
        remaining_for_year = target_energy_kwh

        for item in session_specs:
            requested = (
                target_energy_kwh
                * item["energy_weight"]
                / max(total_weight, 1e-12)
            )
            remainder = _fill_ev_slots(
                energy_series,
                used_mask,
                item["slots"],
                requested,
                session_power_kw=item["session_power_kw"],
                first_interval_fraction=item["first_interval_fraction"],
            )
            allocated = requested - remainder
            remaining_for_year -= allocated
            if allocated > 1e-12:
                natural_event_count += 1
                allocated_event_times.append(item["start_time"])
                allocated_session_powers.append(item["session_power_kw"])

        remaining_for_year = max(0.0, remaining_for_year)

        # Če posamezna naravna seja zaradi poznega začetka ne sprejme celotnega
        # deleža, uporabimo njene preostale nočne intervale. Tudi v tem koraku
        # moč ne preseže 8 kW.
        if remaining_for_year > 1e-9:
            extension_order = sorted(
                session_specs,
                key=lambda item: (
                    len(item["slots"]),
                    item["start_time"],
                ),
                reverse=True,
            )
            for item in extension_order:
                if remaining_for_year <= 1e-9:
                    break
                free_slots = [
                    slot
                    for slot in item["slots"]
                    if not bool(used_mask.iloc[slot])
                ]
                if not free_slots:
                    continue
                requested = min(
                    remaining_for_year,
                    len(free_slots) * interval_cap_kwh,
                )
                remainder = _extend_ev_session_slots(
                    energy_series,
                    used_mask,
                    item["slots"],
                    requested,
                    session_power_kw=float(
                        Constants.EV_NOMINAL_CHARGING_POWER_KW
                    ),
                )
                remaining_for_year -= requested - remainder

        # Pri zelo visoki kilometrini dodamo še naravno izbrane proste noči.
        if remaining_for_year > 1e-9:
            selected_ids = {item["start_index"] for item in selected}
            extra_candidates = [
                item
                for item in candidates
                if item["start_index"] not in selected_ids
            ]
            needed_extra = max(
                1,
                int(
                    math.ceil(
                        remaining_for_year
                        / max(typical_session_capacity_kwh, interval_cap_kwh)
                    )
                ),
            )
            chosen_extra = _select_naturally_spaced_items(
                extra_candidates,
                min(needed_extra, len(extra_candidates)),
                max_gap_days=max_gap_days,
                seed=year_seed + 83,
            )
            chosen_ids = {item["start_index"] for item in chosen_extra}
            chosen_extra.extend(
                item
                for item in extra_candidates
                if item["start_index"] not in chosen_ids
            )

            extra_rng = random.Random(year_seed + 101)
            for extra_index, item in enumerate(chosen_extra):
                if remaining_for_year <= 1e-9:
                    break
                free_slots = [
                    slot
                    for slot in item["slots"]
                    if not bool(used_mask.iloc[slot])
                ]
                if not free_slots:
                    continue

                parameters = _natural_ev_session_parameters(
                    extra_rng,
                    extra_index + len(session_specs),
                )
                available_energy = (
                    len(free_slots)
                    * parameters["session_power_kw"]
                    * float(Constants.casovni_korak_h)
                )
                requested = min(remaining_for_year, available_energy)
                remainder = _fill_ev_slots(
                    energy_series,
                    used_mask,
                    free_slots,
                    requested,
                    session_power_kw=parameters["session_power_kw"],
                    first_interval_fraction=parameters[
                        "first_interval_fraction"
                    ],
                )
                allocated = requested - remainder
                remaining_for_year -= allocated
                if allocated > 1e-12:
                    overflow_event_count += 1
                    allocated_event_times.append(item["start_time"])
                    allocated_session_powers.append(
                        parameters["session_power_kw"]
                    )

        unallocated_energy_kwh += max(0.0, remaining_for_year)

    if unallocated_energy_kwh > 1e-6:
        max_supported_km = (
            float(energy_series.sum())
            / float(Constants.EV_CONSUMPTION_KWH_PER_100KM)
            * 100.0
        )
        raise ValueError(
            "Z največ 8 kW nočnega polnjenja ni mogoče razporediti celotne "
            f"zahtevane energije. Nerazporejeno: {unallocated_energy_kwh:.2f} kWh. "
            f"Približno podprta kilometrina za ta časovni obseg je "
            f"{max_supported_km:.0f} km."
        )

    charging_power_kw = energy_series / float(Constants.casovni_korak_h)
    charging_power_kw = charging_power_kw.clip(
        lower=0.0,
        upper=float(Constants.EV_MAX_CHARGING_POWER_KW),
    )
    energy_series = charging_power_kw * float(Constants.casovni_korak_h)

    positive_power = charging_power_kw[charging_power_kw > 1e-9]
    result = pd.DataFrame(
        {
            "Časovna značka": timestamp_series,
            "Začetek intervala EV": interval_start_times,
            "EV moč polnjenja (kW)": charging_power_kw,
            "EV_scaled": energy_series,
            "EV polnjenje (kWh)": energy_series,
        }
    )
    result.attrs["ev_alignment"] = {
        **sequence_diagnostics,
        "timestamp_convention": timestamp_convention,
        "alignment_method": "direct_user_timeline_naturalized_night_events",
        "annual_kilometres": annual_kilometres,
        "annual_energy_target_kwh": annual_energy_kwh,
        "profile_energy_kwh": float(energy_series.sum()),
        "max_charging_power_kw": float(charging_power_kw.max()),
        "natural_event_count": int(natural_event_count),
        "overflow_event_count": int(overflow_event_count),
        "max_gap_between_event_starts_days": _max_gap_between_ev_events_days(
            allocated_event_times
        ),
        "max_configured_gap_days": int(max_gap_days),
        "target_average_gap_days": float(target_average_gap_days),
        "start_pattern_minutes": list(start_pattern_minutes),
        "minimum_active_power_kw": (
            float(positive_power.min()) if not positive_power.empty else 0.0
        ),
        "median_active_power_kw": (
            float(positive_power.median()) if not positive_power.empty else 0.0
        ),
        "median_session_power_kw": (
            float(pd.Series(allocated_session_powers).median())
            if allocated_session_powers
            else 0.0
        ),
    }
    return result


class CSVLoader:
    """
    Handles loading and parsing of CSV files.
    """

    def __init__(self):
        self.profile_data = None
        self.user_data = None
        self.SE_data = None

    def load_csv(self, file_path: str, required_columns=None, custom_names=None):
        """
        General method to load any CSV file.
        :param file_path: Path to the CSV file.
        :param required_columns: List of column indexes to read (None for all columns).
        :param custom_names: Optional column names to apply.
        """
        try:
            resolved_path = os.path.abspath(file_path)
            logging.info(f"Resolved file path: {resolved_path}")

            if not os.path.exists(resolved_path):
                logging.error(f"File not found: {resolved_path}")
                raise FileNotFoundError(f"CSV file not found at path: {resolved_path}")

            data = pd.read_csv(
                resolved_path,
                usecols=required_columns,
                header=None if custom_names else 'infer',
                names=custom_names if custom_names else None,
                low_memory=False
            )

            if data.empty:
                logging.error(f"CSV file is empty at path: {resolved_path}")
                raise ValueError(f"CSV file is empty: {file_path}")

            logging.info(f"CSV data loaded successfully from {file_path}. First rows:\n{data.head()}")
            return data

        except Exception as e:
            logging.error(f"Failed to load CSV file at {file_path}: {e}")
            raise

    def load_profile_csv(self):
        """
        Naloži normirani faktor profila toplotne črpalke.

        Časovno poravnavo in pretvorbo v kWh naredi scale_heat_pump_column(),
        ko je uporabniški profil že naložen.
        """
        try:
            factors = load_heat_pump_factor_series(Constants.PROFILE_DATA_PATH)
            self.profile_data = pd.DataFrame({"HP_factor": factors})
            logging.info(
                "Normirani profil TČ je uspešno naložen: %s vrstic.",
                len(self.profile_data),
            )
        except Exception as e:
            logging.error(f"Failed to load heat pump profile: {e}")
            raise


    def load_user_csv(self):
        """
        Loads the user data CSV file with specific columns and names.

        Pomembno:
        - CSV ima header vrstico, zato uporabljamo header=0.
        - Ne odstranjujemo zadnje vrstice, ker je 2026-01-01T00:00 zadnji 15-min interval leta 2025.
        - Časovne oznake pretvorimo v datetime, da se SE profil lahko pravilno časovno poravna.
        """
        try:
            logging.info(f"Loading user CSV from path: {Constants.USER_DATA_PATH}")

            import csv

            path = Constants.USER_DATA_PATH
            names = ["Časovna značka", "Energija A+", "Energija A-", "Blok"]
            with open(path, encoding="utf-8-sig", newline="") as handle:
                header = next((line for line in handle if line.strip()), "")
            for separator in (",", ";", "\t"):
                columns = next(csv.reader([header], delimiter=separator), [])
                normalized = [column.strip() for column in columns]
                if not all(name in normalized for name in names):
                    continue
                if any(normalized.count(name) != 1 for name in names):
                    raise ValueError("V profilu MojElektro so podvojena imena zahtevanih stolpcev.")
                original_names = [columns[normalized.index(name)] for name in names]
                self.user_data = pd.read_csv(
                    path, sep=separator, encoding="utf-8-sig", usecols=original_names,
                    decimal="," if separator != "," else ".", low_memory=False,
                ).loc[:, original_names].copy()
                self.user_data.columns = names
                if separator != ",":
                    for name in names[1:3]:
                        if not pd.api.types.is_numeric_dtype(self.user_data[name]):
                            self.user_data[name] = self.user_data[name].str.replace(
                                ",", ".", regex=False
                            )
                break
            else:
                # Preserve the original full-width, comma-delimited legacy format.
                columns = next(csv.reader([header]), [])
                if len(columns) < 14 or any(name in columns for name in names):
                    raise ValueError(
                        "Profil MojElektro nima zahtevanih stolpcev: " + ", ".join(names)
                    )
                self.user_data = pd.read_csv(
                    path, usecols=[2, 5, 6, 13], header=0, low_memory=False
                )
                self.user_data.columns = names

            if self.user_data is None or self.user_data.empty:
                logging.error("User data is empty or None.")
                return

            self.user_data["Časovna značka"] = parse_mixed_datetime(
                self.user_data["Časovna značka"]
            )

            before_drop = len(self.user_data)
            self.user_data = self.user_data.dropna(subset=["Časovna značka"]).reset_index(drop=True)
            after_drop = len(self.user_data)

            if before_drop != after_drop:
                logging.warning(
                    f"Dropped {before_drop - after_drop} rows with invalid timestamps from user data."
                )

            self.user_data["Energija A+"] = (
                pd.to_numeric(self.user_data["Energija A+"], errors="coerce")
                .fillna(0.0)
                * Constants.data_scaler
            )

            self.user_data["Energija A-"] = (
                pd.to_numeric(self.user_data["Energija A-"], errors="coerce")
                .fillna(0.0)
            )

            self.user_data["Blok"] = self.user_data["Blok"].astype(str).str.strip()

            logging.info(f"User data loaded correctly: {len(self.user_data)} rows.")

            over_limit = self.user_data["Energija A+"] > Constants.limita_prevzem
            num_events = int(over_limit.sum())
            cumulative_difference = (
                self.user_data.loc[over_limit, "Energija A+"] - Constants.limita_prevzem
            ).sum()

            print("#### ZAČETEK ANALIZE ####")
            print("Odvzem iz omrežja")
            print(f"Število preseženih primerov prevzema: {num_events}")
            print(f"Vsota presežene energije nad mejo: {cumulative_difference:.2f} kWh")

        except Exception as e:
            logging.error(f"Failed to load user CSV: {e}")
            raise



    def load_onespace_csv(self):
        """
        Loads the 'onespace' user data CSV file with specific columns and names.
        """
        try:
            logging.info(f"Loading onespace CSV from path: {Constants.USER_DATA_PATH}")

            self.user_data = pd.read_csv(
                Constants.USER_DATA_PATH,
                usecols=[1, 3, 4, 2],
                header=0,
                low_memory=False
            )

            self.user_data.columns = [
                "Časovna značka",
                "Energija A+",
                "Energija A-",
                "Blok",
            ]

            if self.user_data is None or self.user_data.empty:
                logging.error("User data from onespace is empty or None.")
                return

            self.user_data["Časovna značka"] = parse_mixed_datetime(
                self.user_data["Časovna značka"]
            )

            self.user_data = self.user_data.dropna(subset=["Časovna značka"]).reset_index(drop=True)

            self.user_data["Energija A+"] = (
                pd.to_numeric(self.user_data["Energija A+"], errors="coerce")
                .fillna(0.0)
                * Constants.data_scaler
            )

            self.user_data["Energija A-"] = (
                pd.to_numeric(self.user_data["Energija A-"], errors="coerce")
                .fillna(0.0)
            )

            self.user_data["Blok"] = self.user_data["Blok"].astype(str).str.strip()

            logging.info(f"User data from onespace loaded correctly: {len(self.user_data)} rows.")

        except Exception as e:
            logging.error(f"Failed to load onespace CSV: {e}")
            raise


    def load_SE_data(self):
        """
        Loads SE production data.

        Nova logika:
        - Če SE datoteka že vsebuje stolpec 'SE proizvodnja', pomeni, da je app.py že pripravil
        časovno poravnan 15-min profil v kWh. V tem primeru ga samo preberemo.
        - Če gre za star enostolpčni format, se uporabi stara logika kot varnostna rezerva.
        """
        try:
            logging.info(f"Loading SE production CSV from path: {Constants.SE_FILE_PATH}")

            try:
                preview = pd.read_csv(Constants.SE_FILE_PATH, nrows=5, low_memory=False)
            except FileNotFoundError:
                logging.error("SE file not found at specified path.")
                print("Error: SE file not found.")
                return

            # Nov format: app.py pripravi 15-min časovno poravnan profil
            if "SE proizvodnja" in preview.columns:
                se_data = pd.read_csv(Constants.SE_FILE_PATH, low_memory=False)

                se_data["SE proizvodnja"] = (
                    pd.to_numeric(se_data["SE proizvodnja"], errors="coerce")
                    .fillna(0.0)
                )

                self.SE_data = se_data[["SE proizvodnja"]].copy()

                logging.info(
                    f"Aligned SE data loaded: {len(self.SE_data)} rows, "
                    f"sum={self.SE_data['SE proizvodnja'].sum():.2f} kWh."
                )

                return

            # Stari format: en stolpec, urna moč, brez timestampov
            logging.warning(
                "SE file does not contain 'SE proizvodnja' column. "
                "Using legacy row-order based SE loading."
            )

            self.SE_data = pd.read_csv(Constants.SE_FILE_PATH, header=None, usecols=[0])
            self.SE_data.columns = ["SE proizvodnja"]

            if self.SE_data is None or self.SE_data.empty:
                logging.error("SE data is empty or None.")
                print("Error: SE data is empty or None.")
                return

            logging.info(f"Legacy SE data loaded: {len(self.SE_data)} rows before processing.")

            self.SE_data = self.SE_data.loc[self.SE_data.index.repeat(4)].reset_index(drop=True)

            self.SE_data["SE proizvodnja"] = pd.to_numeric(
                self.SE_data["SE proizvodnja"],
                errors="coerce"
            ).fillna(0.0)

            self.SE_data["SE proizvodnja"] = self.SE_data["SE proizvodnja"] / 4 / 1000

            logging.info(
                f"Legacy SE data converted to 15-min: {len(self.SE_data)} rows, "
                f"sum={self.SE_data['SE proizvodnja'].sum():.2f} kWh."
            )

        except Exception as e:
            logging.error(f"Failed to load SE data CSV: {e}")
            print(f"Exception occurred: {e}")
            raise


    def scale_heat_pump_column(self, heat_pump_power):
        """
        Ustvari električni 15-minutni profil TČ iz nazivne toplotne moči [kWth].

        HP_scaled je energija [kWh] v posameznem 15-minutnem intervalu in se
        zato lahko neposredno prišteje stolpcu Energija A+.
        """
        if self.user_data is None or self.user_data.empty:
            raise ValueError(
                "Uporabniški profil mora biti naložen pred pripravo profila TČ."
            )

        self.profile_data = build_heat_pump_profile_for_timestamps(
            self.user_data["Časovna značka"],
            heat_pump_power,
            Constants.PROFILE_DATA_PATH,
        ).drop(columns=["Časovna značka"])

        logging.info(
            "Profil TČ pripravljen za %.3f kWth: %.2f kWh/leto, vrh %.3f kWel.",
            float(heat_pump_power or 0.0),
            float(self.profile_data["HP_scaled"].sum()),
            float(self.profile_data["Toplotna črpalka moč (kW)"].max()),
        )


    def scale_ev_charging_column(self, annual_kilometres, imported_ev_profile=None):
        """
        Ustvari 15-minutni profil domačega polnjenja EV iz letnih kilometrov.

        EV_scaled je energija [kWh] v posameznem intervalu. Moč je omejena na
        8 kW, večja kilometrina pa podaljša oziroma zgosti nočna polnjenja.
        """
        if self.user_data is None or self.user_data.empty:
            raise ValueError(
                "Uporabniški profil mora biti naložen pred pripravo profila EV."
            )

        charger_count = max(1, int(getattr(Constants, "EV_CHARGER_COUNT", 1)))
        if imported_ev_profile is not None:
            ev_profile = build_imported_ev_profile(self.user_data["Časovna značka"], imported_ev_profile)
        elif charger_count == 1:
            ev_profile = build_ev_charging_profile_for_timestamps(
                self.user_data["Časovna značka"],
                annual_kilometres,
                Constants.EV_REFERENCE_EVENTS_PATH,
            ).drop(columns=["Časovna značka"])
        else:
            ev_profile = build_ev_fleet_profile_for_timestamps(
                self.user_data["Časovna značka"],
                float(annual_kilometres) * float(charger_count),
                charger_count,
            ).drop(columns=["Časovna značka"])

        if self.profile_data is None:
            self.profile_data = ev_profile.reset_index(drop=True)
        else:
            self.profile_data = self.profile_data.reset_index(drop=True)
            ev_profile = ev_profile.reset_index(drop=True)
            if len(self.profile_data) != len(ev_profile):
                raise ValueError(
                    "Profil TČ in profil EV nimata enakega števila intervalov."
                )
            for column in ev_profile.columns:
                self.profile_data[column] = ev_profile[column].to_numpy()

        logging.info(
            "Profil EV pripravljen za %.0f km/leto: %.2f kWh, vrh %.3f kW.",
            float(annual_kilometres or 0.0),
            float(self.profile_data["EV_scaled"].sum()),
            float(self.profile_data["EV moč polnjenja (kW)"].max()),
        )


    def concatenate_data(self):
        """
        Concatenates the profile data, user data, and SE production data side by side.
        """
        try:
            logging.info("Starting data concatenation process...")

            if self.profile_data is None or self.user_data is None or self.SE_data is None:
                logging.error("One or more data sources are None. Ensure all files are loaded.")
                raise ValueError("Profile data, user data, or SE data is not loaded properly.")

            if self.profile_data.empty or self.user_data.empty or self.SE_data.empty:
                logging.error("One or more data sources are empty. Cannot concatenate empty data.")
                raise ValueError("Profile data, user data, or SE data is empty.")

            logging.info(f"Profile data rows: {len(self.profile_data)}, User data rows: {len(self.user_data)}, SE data rows: {len(self.SE_data)}")


            row_counts = {
                "profile_data": len(self.profile_data),
                "user_data": len(self.user_data),
                "SE_data": len(self.SE_data),
            }

            if len(set(row_counts.values())) != 1:
                logging.error(f"Input row count mismatch: {row_counts}")
                raise ValueError(
                    "Vhodni podatki nimajo enakega števila vrstic. "
                    f"Število vrstic: {row_counts}. "
                    "To pomeni, da poraba, profil dodatnih porabnikov ali SE profil niso časovno usklajeni."
                )

            profile_data_trimmed = self.profile_data.reset_index(drop=True)
            user_data_trimmed = self.user_data.reset_index(drop=True)
            SE_data_trimmed = self.SE_data.reset_index(drop=True)


            concatenated_data = pd.concat([user_data_trimmed, profile_data_trimmed, SE_data_trimmed], axis=1)
            logging.info(f"Data concatenated successfully. Number of rows: {len(concatenated_data)}")

            #print(concatenated_data)
            
            return concatenated_data

        except Exception as e:
            logging.error(f"Failed to concatenate data: {e}")
            raise

