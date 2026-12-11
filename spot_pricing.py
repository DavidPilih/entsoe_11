"""Skupna cenovna logika za pogodbo 100 % SPOT + pribitek."""

from __future__ import annotations

from typing import Iterable

import pandas as pd

from contract_pricing import (
    ContractType,
    EnergyContract,
    ExportPricingType,
    calculate_contract_interval_costs,
)

SPOT_PRICE_COLUMN = "BSP cena [€/kWh]"


def _resample_with_complete_last_period(prices: pd.Series) -> pd.Series:
    """Razširi cene na 15 min in dopolni tudi zadnji izvorni interval."""
    positive_diffs = prices.index.to_series().diff().dropna()
    positive_diffs = positive_diffs[positive_diffs > pd.Timedelta(0)]
    source_step = (
        positive_diffs.median()
        if not positive_diffs.empty
        else pd.Timedelta(hours=1)
    )
    sentinel_time = prices.index[-1] + source_step
    with_sentinel = pd.concat(
        [prices, pd.Series([prices.iloc[-1]], index=[sentinel_time])]
    )
    expanded = with_sentinel.resample("15min").ffill()
    return expanded.loc[expanded.index < sentinel_time]


def _normalize_local_prices_to_96_per_day(prices: pd.Series) -> pd.Series:
    """Normalizira lokalne SPOT cene na tocno 96 unikatnih 15-min intervalov/dan.

    - podvojene lokalne intervale (jesenski DST) zdruzi v eno ceno z aritmeticnim
      povprecjem; s tem odstrani visek intervalov brez izgube cenovne informacije;
    - manjkajoce intervale (spomladanski DST ali posamezne vrzeli) dopolni z
      linearno casovno interpolacijo med najblizjima znanima cenama. Pri eni sami
      manjkajoci tocki je to aritmeticno povprecje obeh sosednjih intervalov;
    - originalnega vhodnega Excela oziroma vira ne spreminja.
    """
    if prices.empty:
        raise ValueError("SPOT cen ni mogoce normalizirati, ker so prazne.")

    s = pd.Series(
        pd.to_numeric(prices, errors="coerce").to_numpy(),
        index=pd.DatetimeIndex(prices.index),
        dtype=float,
        name=SPOT_PRICE_COLUMN,
    ).dropna().sort_index()
    if s.empty:
        raise ValueError("SPOT cene po pretvorbi ne vsebujejo veljavnih vrednosti.")

    # Visek ob jesenskem DST: vsak lokalni timestamp ostane samo enkrat.
    s = s.groupby(level=0).mean().sort_index()

    first_day = s.index.min().normalize()
    last_day = s.index.max().normalize()
    full_index = pd.date_range(
        first_day,
        last_day + pd.Timedelta(hours=23, minutes=45),
        freq="15min",
    )
    s = s.reindex(full_index)

    # Luknje dopolnimo iz okolnih cen. method='time' za 15-min mrezo pomeni
    # linearno interpolacijo; pri eni luknji je rezultat povprecje sosedov.
    s = s.interpolate(method="time", limit_direction="both")

    if s.isna().any():
        raise ValueError("SPOT cen po DST normalizaciji ni mogoce v celoti dopolniti.")

    counts = pd.Series(1, index=s.index).groupby(s.index.normalize()).sum()
    if not (counts == 96).all():
        raise ValueError("DST normalizacija SPOT cen ni ustvarila 96 intervalov za vsak dan.")

    s.name = SPOT_PRICE_COLUMN
    return s


def surcharge_eur_per_kwh(surcharge_eur_per_mwh: float) -> float:
    """Pretvori pogodbeni pribitek iz €/MWh v €/kWh."""
    surcharge = float(surcharge_eur_per_mwh)
    if surcharge < 0:
        raise ValueError("Pogodbeni pribitek ne sme biti negativen.")
    return surcharge / 1000.0


def prepare_spot_price_series(entsoe_prices) -> pd.Series:
    """Vrne SPOT cene v €/kWh na izvorni tržni časovni ločljivosti."""
    if getattr(entsoe_prices, "bsp", None) is None:
        raise ValueError("Vir SPOT cen ne vsebuje BSP podatkov.")

    prices = pd.to_numeric(entsoe_prices.bsp, errors="coerce") / 1000.0
    prices = prices.dropna().copy()
    if prices.empty:
        raise ValueError("Vir SPOT cen je prazen.")

    prices.index = pd.DatetimeIndex(prices.index)
    prices = prices.sort_index()
    if prices.index.tz is not None:
        # Razširitev se izvede še na časovno enoličnem indeksu. Šele nato ga
        # pretvorimo v lokalni čas, kjer se jesenska ura upravičeno ponovi.
        prices = _resample_with_complete_last_period(prices)
        prices.index = (
            prices.index.tz_convert("Europe/Ljubljana").tz_localize(None)
        )
    elif not prices.index.has_duplicates:
        prices = _resample_with_complete_last_period(prices)

    # Aplikacija uporablja koledarski model 96 x 15 min na vsak lokalni dan.
    # Zato DST anomalije odpravimo na enem mestu, preden se cene poravnajo z
    # merilnim profilom.
    prices = _normalize_local_prices_to_96_per_day(prices)
    prices.name = SPOT_PRICE_COLUMN
    return prices


def _expand_prices_to_quarter_hours(prices: pd.Series) -> pd.Series:
    """Zagotovi 15-minutno ločljivost brez agregiranja pravih 15-min cen."""
    if prices.empty:
        raise ValueError("SPOT cen ni mogoče časovno poravnati, ker so prazne.")

    # prepare_spot_price_series je časovno razširitev že izvedel pred nastankom
    # podvojenih lokalnih ur. Ta veja podpira tudi neposredno podano testno serijo.
    if prices.index.has_duplicates:
        return prices

    expanded = _resample_with_complete_last_period(prices)
    expanded.name = SPOT_PRICE_COLUMN
    return expanded


def _occurrence_keys(timestamps: Iterable) -> pd.DataFrame:
    frame = pd.DataFrame({"_timestamp": pd.to_datetime(timestamps, errors="coerce")})
    frame["_occurrence"] = frame.groupby("_timestamp", dropna=False).cumcount()
    frame["_row_order"] = range(len(frame))
    return frame


def align_spot_prices(timestamps: Iterable, prices: pd.Series) -> pd.Series:
    """Poravna SPOT cene s profilom po kanonicnem lokalnem 15-min casu.

    Cenovni profil je pred tem normaliziran na natanko 96 unikatnih lokalnih
    intervalov na dan. Pri jesenskem DST se zato morebitni ponovljeni intervali
    v meritvah namerno preslikajo na isto (povpreceno) lokalno ceno; ne
    uporabljamo occurrence kljucev. S tem DST ne more povzrociti lazno
    manjkajoce cene.
    """
    target_ts = pd.to_datetime(pd.Series(list(timestamps)), errors="coerce")
    if target_ts.isna().any():
        raise ValueError("Profil vsebuje neveljavne casovne znacke.")

    # Ce so meritve timezone-aware, jih najprej pretvorimo v lokalni stenski cas
    # in odstranimo timezone. Sele nato odstejemo 15 min (meritev = konec
    # intervala, trzna cena = zacetek intervala). Tako jesenski DST ne zamakne
    # intervalov prek UTC pretvorbe.
    try:
        if target_ts.dt.tz is not None:
            target_ts = target_ts.dt.tz_convert("Europe/Ljubljana").dt.tz_localize(None)
    except (AttributeError, TypeError):
        pass
    interval_starts = target_ts - pd.Timedelta(minutes=15)

    expanded = _normalize_local_prices_to_96_per_day(
        pd.Series(
            pd.to_numeric(prices, errors="coerce").to_numpy(),
            index=pd.DatetimeIndex(prices.index),
            dtype=float,
            name=SPOT_PRICE_COLUMN,
        ).dropna()
    )

    # Po normalizaciji je source indeks unikaten. Podvojeni lokalni timestampi
    # v ciljnem profilu dobijo isto povpreceno ceno, kar je namerna 96/dan
    # koledarska konvencija aplikacije.
    lookup = expanded.to_dict()
    aligned = interval_starts.map(lookup)

    if aligned.isna().any():
        missing = interval_starts[aligned.isna()]
        example = missing.iloc[0]
        raise ValueError(
            "Za vse 15-minutne intervale ni ustrezne SPOT cene. "
            f"Prvi manjkajoci interval: {example}."
        )

    return pd.Series(aligned.to_numpy(dtype=float))


def attach_spot_price_column(
    dataframe: pd.DataFrame,
    prices: pd.Series,
    timestamp_column: str = "Časovna značka",
) -> pd.DataFrame:
    """Vrne kopijo tabele z intervalno SPOT ceno v €/kWh."""
    if timestamp_column not in dataframe.columns:
        raise KeyError(f"Manjka stolpec '{timestamp_column}'.")

    result = dataframe.copy()
    aligned = align_spot_prices(result[timestamp_column], prices)
    result[SPOT_PRICE_COLUMN] = aligned.to_numpy(dtype=float)
    return result


def spot_contract_interval_costs(
    dataframe: pd.DataFrame,
    import_energy: pd.Series,
    export_energy: pd.Series,
    surcharge_eur_per_mwh: float,
) -> pd.DataFrame:
    """
    Združljivostni ovoj za staro pogodbo:
    prevzem = SPOT + pribitek,
    oddaja = SPOT - isti pribitek.
    """
    contract = EnergyContract(
        contract_type=ContractType.SPOT,
        spot_import_markup_eur_mwh=float(
            surcharge_eur_per_mwh
        ),
        spot_export_discount_eur_mwh=float(
            surcharge_eur_per_mwh
        ),
        export_pricing_type=ExportPricingType.SPOT,
    )

    return calculate_contract_interval_costs(
        dataframe=dataframe,
        import_energy=import_energy,
        export_energy=export_energy,
        contract=contract,
    )

