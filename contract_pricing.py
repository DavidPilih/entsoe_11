from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

import numpy as np
import pandas as pd


SPOT_PRICE_COLUMN = "BSP cena [€/kWh]"
TIMESTAMP_COLUMN = "Časovna značka"
IMPORT_COLUMN = "Energija A+"
EXPORT_COLUMN = "Energija A-"


class ContractType(str, Enum):
    FIXED = "fixed"
    SPOT = "spot"
    WEIGHTED_FIX_SPOT = "weighted_fix_spot"
    PROFILE_HEDGE_SPOT = "profile_hedge_spot"
    VT_MT = "vt_mt"


class ExportPricingType(str, Enum):
    VT_MT = "vt_mt"
    FIXED = "fixed"
    SPOT = "spot"
    WEIGHTED_FIX_SPOT = "weighted_fix_spot"
    ZERO = "zero"


class NegativeDeviationSettlement(str, Enum):
    SPOT = "spot"
    TAKE_OR_PAY = "take_or_pay"
    FIXED = "fixed"


class SpotIndexResolution(str, Enum):
    QUARTER_HOUR = "quarter_hour"
    HOURLY = "hourly"


class SpotAdjustmentType(str, Enum):
    ABSOLUTE = "absolute_eur_mwh"
    RELATIVE = "relative_percent"


@dataclass(frozen=True)
class EnergyContract:
    contract_type: ContractType

    fixed_import_price_eur_mwh: float = 0.0
    fixed_export_price_eur_mwh: float = 0.0

    vt_import_price_eur_mwh: float = 0.0
    mt_import_price_eur_mwh: float = 0.0

    fixed_import_share: float = 0.0
    fixed_export_share: float = 0.0

    spot_import_markup_eur_mwh: float = 0.0
    spot_export_discount_eur_mwh: float = 0.0
    spot_import_markup_percent: float = 0.0
    spot_export_discount_percent: float = 0.0
    spot_index_resolution: SpotIndexResolution = SpotIndexResolution.QUARTER_HOUR
    spot_import_adjustment_type: SpotAdjustmentType = SpotAdjustmentType.ABSOLUTE
    spot_export_adjustment_type: SpotAdjustmentType = SpotAdjustmentType.ABSOLUTE

    export_pricing_type: ExportPricingType = ExportPricingType.SPOT

    negative_deviation_settlement: NegativeDeviationSettlement = (
        NegativeDeviationSettlement.SPOT
    )
    negative_deviation_fixed_price_eur_mwh: float = 0.0

    contract_profile: Optional[pd.DataFrame] = None

    curtailment_allowed: bool = True
    vt_export_price_eur_mwh: float = 0.0
    mt_export_price_eur_mwh: float = 0.0


def eur_mwh_to_eur_kwh(value: float) -> float:
    value = float(value)

    if not np.isfinite(value):
        raise ValueError("Cena mora biti končno število.")

    return value / 1000.0


def validate_contract(contract: EnergyContract) -> None:
    if not isinstance(contract, EnergyContract):
        raise TypeError("contract mora biti objekt EnergyContract.")

    if not isinstance(contract.contract_type, ContractType):
        raise TypeError("contract_type mora biti vrednost ContractType.")

    if not isinstance(contract.export_pricing_type, ExportPricingType):
        raise TypeError(
            "export_pricing_type mora biti vrednost ExportPricingType."
        )

    if not isinstance(contract.spot_index_resolution, SpotIndexResolution):
        raise TypeError(
            "spot_index_resolution mora biti vrednost SpotIndexResolution."
        )

    if not isinstance(contract.spot_import_adjustment_type, SpotAdjustmentType):
        raise TypeError(
            "spot_import_adjustment_type mora biti vrednost SpotAdjustmentType."
        )

    if not isinstance(contract.spot_export_adjustment_type, SpotAdjustmentType):
        raise TypeError(
            "spot_export_adjustment_type mora biti vrednost SpotAdjustmentType."
        )

    if not isinstance(
        contract.negative_deviation_settlement,
        NegativeDeviationSettlement,
    ):
        raise TypeError(
            "negative_deviation_settlement mora biti vrednost "
            "NegativeDeviationSettlement."
        )

    if (contract.contract_type == ContractType.PROFILE_HEDGE_SPOT
            and contract.export_pricing_type == ExportPricingType.VT_MT):
        raise ValueError("Profilni zakup uporablja obstoječi obračun SPOT odstopanj.")

    if not 0.0 <= float(contract.fixed_import_share) <= 1.0:
        raise ValueError("Delež FIX pri prevzemu mora biti med 0 in 1.")

    if not 0.0 <= float(contract.fixed_export_share) <= 1.0:
        raise ValueError("Delež FIX pri oddaji mora biti med 0 in 1.")

    numeric_values = {
        "VT cena oddaje": contract.vt_export_price_eur_mwh,
        "MT cena oddaje": contract.mt_export_price_eur_mwh,
        "FIX cena prevzema": contract.fixed_import_price_eur_mwh,
        "FIX cena oddaje": contract.fixed_export_price_eur_mwh,
        "VT cena prevzema": contract.vt_import_price_eur_mwh,
        "MT cena prevzema": contract.mt_import_price_eur_mwh,
        "SPOT pribitek prevzema": contract.spot_import_markup_eur_mwh,
        "SPOT odbitek oddaje": contract.spot_export_discount_eur_mwh,
        "SPOT relativni pribitek prevzema": contract.spot_import_markup_percent,
        "SPOT relativni odbitek oddaje": contract.spot_export_discount_percent,
        (
            "Fiksna cena poravnave neizkoriščenega zakupa"
        ): contract.negative_deviation_fixed_price_eur_mwh,
    }

    for name, value in numeric_values.items():
        if not np.isfinite(float(value)):
            raise ValueError(f"{name} ni veljavna številka.")

    if (
        contract.spot_import_adjustment_type == SpotAdjustmentType.RELATIVE
        and float(contract.spot_import_markup_percent) < 0.0
    ):
        raise ValueError("Relativni pribitek pri prevzemu ne sme biti negativen.")

    if contract.spot_export_adjustment_type == SpotAdjustmentType.RELATIVE:
        discount = float(contract.spot_export_discount_percent)
        if not 0.0 <= discount <= 100.0:
            raise ValueError("Relativni odbitek pri oddaji mora biti med 0 in 100 %.")

    if (
        contract.contract_type == ContractType.PROFILE_HEDGE_SPOT
        and contract.contract_profile is None
    ):
        raise ValueError(
            "Za model pogodbenega profila mora biti naložen "
            "15-minutni pogodbeni profil."
        )


def _prepare_energy_series(
    series: pd.Series,
    expected_length: int,
    name: str,
) -> pd.Series:
    result = pd.to_numeric(series, errors="coerce").reset_index(drop=True)

    if len(result) != expected_length:
        raise ValueError(
            f"Serija '{name}' nima enake dolžine kot cenovni profil."
        )

    if result.isna().any():
        raise ValueError(f"Serija '{name}' vsebuje neveljavne vrednosti.")

    if (result < 0.0).any():
        raise ValueError(f"Serija '{name}' vsebuje negativne količine.")

    return result.astype(float)


def _prepare_spot_series(dataframe: pd.DataFrame) -> pd.Series:
    if SPOT_PRICE_COLUMN not in dataframe.columns:
        raise KeyError(
            f"Za pogodbeni obračun manjka stolpec "
            f"'{SPOT_PRICE_COLUMN}'."
        )

    spot = pd.to_numeric(
        dataframe[SPOT_PRICE_COLUMN],
        errors="coerce",
    ).reset_index(drop=True)

    if spot.isna().any():
        raise ValueError(
            "SPOT cene vsebujejo manjkajoče ali neveljavne vrednosti."
        )

    return spot.astype(float)




def contract_spot_index_array(
    dataframe: pd.DataFrame,
    spot: pd.Series,
    contract: EnergyContract,
) -> np.ndarray:
    """Vrne pogodbeni tržni indeks na ločljivosti, določeni v pogodbi.

    Pri urnem indeksu aplikacija iz intervalnih BSP cen pripravi aritmetično
    povprečje štirih 15-min cen iste tržne ure in isto urno vrednost pripiše
    vsem štirim meritvam. Časovne značke meritev predstavljajo konec 15-min
    intervala, zato pred združevanjem odštejemo 15 minut.
    """
    values = pd.to_numeric(spot, errors="coerce").reset_index(drop=True)
    if values.isna().any():
        raise ValueError("SPOT cene vsebujejo neveljavne vrednosti.")

    if contract.spot_index_resolution == SpotIndexResolution.QUARTER_HOUR:
        return values.to_numpy(dtype=float)

    if TIMESTAMP_COLUMN not in dataframe.columns:
        raise KeyError(
            f"Za urni SIPX indeks manjka stolpec '{TIMESTAMP_COLUMN}'."
        )

    timestamps = pd.to_datetime(
        dataframe[TIMESTAMP_COLUMN], errors="coerce"
    ).reset_index(drop=True)
    if timestamps.isna().any():
        raise ValueError("Urni SIPX obračun zahteva veljavne časovne značke.")

    try:
        if timestamps.dt.tz is not None:
            timestamps = (
                timestamps.dt.tz_convert("Europe/Ljubljana").dt.tz_localize(None)
            )
    except (AttributeError, TypeError):
        pass

    interval_starts = timestamps - pd.Timedelta(minutes=15)
    hour_key = interval_starts.dt.floor("h")
    hourly = values.groupby(hour_key).transform("mean")
    return hourly.to_numpy(dtype=float)


def spot_import_price_array(
    dataframe: pd.DataFrame,
    spot: pd.Series,
    contract: EnergyContract,
) -> np.ndarray:
    base = contract_spot_index_array(dataframe, spot, contract)
    if contract.spot_import_adjustment_type == SpotAdjustmentType.RELATIVE:
        return base * (1.0 + float(contract.spot_import_markup_percent) / 100.0)
    return base + eur_mwh_to_eur_kwh(contract.spot_import_markup_eur_mwh)


def spot_export_price_array(
    dataframe: pd.DataFrame,
    spot: pd.Series,
    contract: EnergyContract,
) -> np.ndarray:
    base = contract_spot_index_array(dataframe, spot, contract)
    if contract.spot_export_adjustment_type == SpotAdjustmentType.RELATIVE:
        return base * (1.0 - float(contract.spot_export_discount_percent) / 100.0)
    return base - eur_mwh_to_eur_kwh(contract.spot_export_discount_eur_mwh)


def _base_result(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
) -> pd.DataFrame:
    result = pd.DataFrame(index=range(len(dataframe)))

    if TIMESTAMP_COLUMN in dataframe.columns:
        result[TIMESTAMP_COLUMN] = pd.to_datetime(
            dataframe[TIMESTAMP_COLUMN],
            errors="coerce",
        ).reset_index(drop=True)

    result["Realizirani prevzem [kWh]"] = imported.to_numpy(dtype=float)
    result["Realizirana oddaja [kWh]"] = exported.to_numpy(dtype=float)
    result["SPOT cena [€/kWh]"] = spot.to_numpy(dtype=float)

    return result


def _finish_result(
    result: pd.DataFrame,
    purchase_cost: np.ndarray,
    export_revenue: np.ndarray,
    marginal_buy_price: np.ndarray,
    marginal_sell_price: np.ndarray,
) -> pd.DataFrame:
    result["Strošek prevzema [€]"] = purchase_cost
    result["Prihodek oddaje [€]"] = export_revenue

    result["Neto strošek energije [€]"] = (
        result["Strošek prevzema [€]"]
        - result["Prihodek oddaje [€]"]
    )

    result["Marginalna nakupna cena [€/kWh]"] = marginal_buy_price
    result["Marginalna prodajna cena [€/kWh]"] = marginal_sell_price

    return result


def _export_price_array(
    dataframe: pd.DataFrame,
    spot: pd.Series,
    contract: EnergyContract,
) -> np.ndarray:
    if contract.export_pricing_type == ExportPricingType.VT_MT:
        if TIMESTAMP_COLUMN not in dataframe:
            raise KeyError(f"Za VT/MT oddajo manjka stolpec '{TIMESTAMP_COLUMN}'.")
        return np.where(
            _vt_mask(dataframe[TIMESTAMP_COLUMN]),
            eur_mwh_to_eur_kwh(contract.vt_export_price_eur_mwh),
            eur_mwh_to_eur_kwh(contract.mt_export_price_eur_mwh),
        )

    fixed_sell = eur_mwh_to_eur_kwh(
        contract.fixed_export_price_eur_mwh
    )
    spot_sell = spot_export_price_array(dataframe, spot, contract)

    if contract.export_pricing_type == ExportPricingType.SPOT:
        return spot_sell

    if contract.export_pricing_type == ExportPricingType.FIXED:
        return np.full(len(spot), fixed_sell, dtype=float)

    if contract.export_pricing_type == ExportPricingType.ZERO:
        return np.zeros(len(spot), dtype=float)

    if (
        contract.export_pricing_type
        == ExportPricingType.WEIGHTED_FIX_SPOT
    ):
        beta = float(contract.fixed_export_share)

        return (
            beta * fixed_sell
            + (1.0 - beta) * spot_sell
        )

    raise ValueError(
        f"Neveljaven način vrednotenja oddaje: "
        f"{contract.export_pricing_type}"
    )


def fixed_interval_costs(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    spot_values = spot.to_numpy(dtype=float)
    import_values = imported.to_numpy(dtype=float)
    export_values = exported.to_numpy(dtype=float)

    fixed_buy = eur_mwh_to_eur_kwh(
        contract.fixed_import_price_eur_mwh
    )

    buy_price = np.full(
        len(dataframe),
        fixed_buy,
        dtype=float,
    )
    sell_price = _export_price_array(dataframe, spot, contract)

    result = _base_result(
        dataframe,
        imported,
        exported,
        spot,
    )
    result["Pogodbeni indeks [€/kWh]"] = contract_spot_index_array(
        dataframe, spot, contract
    )

    result["Nakupna cena [€/kWh]"] = buy_price
    result["Odkupna cena [€/kWh]"] = sell_price

    return _finish_result(
        result=result,
        purchase_cost=import_values * buy_price,
        export_revenue=export_values * sell_price,
        marginal_buy_price=buy_price,
        marginal_sell_price=sell_price,
    )


def spot_interval_costs(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    spot_values = spot.to_numpy(dtype=float)
    import_values = imported.to_numpy(dtype=float)
    export_values = exported.to_numpy(dtype=float)

    buy_price = spot_import_price_array(dataframe, spot, contract)
    sell_price = (
        _export_price_array(dataframe, spot, contract)
        if contract.export_pricing_type == ExportPricingType.VT_MT
        else spot_export_price_array(dataframe, spot, contract)
    )

    result = _base_result(
        dataframe,
        imported,
        exported,
        spot,
    )
    result["Pogodbeni indeks [€/kWh]"] = contract_spot_index_array(
        dataframe, spot, contract
    )

    result["Nakupna cena [€/kWh]"] = buy_price
    result["Odkupna cena [€/kWh]"] = sell_price

    return _finish_result(
        result=result,
        purchase_cost=import_values * buy_price,
        export_revenue=export_values * sell_price,
        marginal_buy_price=buy_price,
        marginal_sell_price=sell_price,
    )


def weighted_interval_costs(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    spot_values = spot.to_numpy(dtype=float)
    import_values = imported.to_numpy(dtype=float)
    export_values = exported.to_numpy(dtype=float)

    alpha = float(contract.fixed_import_share)

    fixed_buy = eur_mwh_to_eur_kwh(
        contract.fixed_import_price_eur_mwh
    )
    spot_buy = spot_import_price_array(dataframe, spot, contract)

    buy_price = (
        alpha * fixed_buy
        + (1.0 - alpha) * spot_buy
    )
    sell_price = _export_price_array(dataframe, spot, contract)

    result = _base_result(
        dataframe,
        imported,
        exported,
        spot,
    )
    result["Pogodbeni indeks [€/kWh]"] = contract_spot_index_array(
        dataframe, spot, contract
    )

    result["Delež FIX prevzem [-]"] = alpha
    result["Delež SPOT prevzem [-]"] = 1.0 - alpha

    result["FIX prevzem [kWh]"] = import_values * alpha
    result["SPOT prevzem [kWh]"] = import_values * (1.0 - alpha)

    result["Nakupna cena [€/kWh]"] = buy_price
    result["Odkupna cena [€/kWh]"] = sell_price

    return _finish_result(
        result=result,
        purchase_cost=import_values * buy_price,
        export_revenue=export_values * sell_price,
        marginal_buy_price=buy_price,
        marginal_sell_price=sell_price,
    )


def align_contract_profile(
    scenario_dataframe: pd.DataFrame,
    contract_profile: pd.DataFrame,
) -> pd.DataFrame:
    if TIMESTAMP_COLUMN not in scenario_dataframe.columns:
        raise KeyError(
            f"V simulacijskem profilu manjka '{TIMESTAMP_COLUMN}'."
        )

    required = {
        TIMESTAMP_COLUMN,
        IMPORT_COLUMN,
        EXPORT_COLUMN,
    }
    missing = required - set(contract_profile.columns)

    if missing:
        raise ValueError(
            "V pogodbenem profilu manjkajo stolpci: "
            + ", ".join(sorted(missing))
        )

    scenario = pd.DataFrame(
        {
            "_row_order": np.arange(len(scenario_dataframe)),
            TIMESTAMP_COLUMN: pd.to_datetime(
                scenario_dataframe[TIMESTAMP_COLUMN],
                errors="coerce",
            ),
        }
    )

    contract_profile = contract_profile.copy()

    contract_profile[TIMESTAMP_COLUMN] = pd.to_datetime(
        contract_profile[TIMESTAMP_COLUMN],
        errors="coerce",
    )

    contract_profile[IMPORT_COLUMN] = pd.to_numeric(
        contract_profile[IMPORT_COLUMN],
        errors="coerce",
    )
    contract_profile[EXPORT_COLUMN] = pd.to_numeric(
        contract_profile[EXPORT_COLUMN],
        errors="coerce",
    )

    required_columns = [
        TIMESTAMP_COLUMN,
        IMPORT_COLUMN,
        EXPORT_COLUMN,
    ]

    if contract_profile[required_columns].isna().any().any():
        raise ValueError(
            "Pogodbeni profil vsebuje neveljavne časovne "
            "ali energijske vrednosti."
        )

    if (
        contract_profile[[IMPORT_COLUMN, EXPORT_COLUMN]] < 0.0
    ).any().any():
        raise ValueError(
            "Pogodbene količine ne smejo biti negativne."
        )

    scenario["_occurrence"] = scenario.groupby(
        TIMESTAMP_COLUMN,
        dropna=False,
    ).cumcount()

    contract_profile["_occurrence"] = contract_profile.groupby(
        TIMESTAMP_COLUMN,
        dropna=False,
    ).cumcount()

    merged = scenario.merge(
        contract_profile[
            [
                TIMESTAMP_COLUMN,
                "_occurrence",
                IMPORT_COLUMN,
                EXPORT_COLUMN,
            ]
        ],
        on=[TIMESTAMP_COLUMN, "_occurrence"],
        how="left",
        sort=False,
        validate="one_to_one",
    )

    merged = merged.sort_values("_row_order").reset_index(drop=True)

    if merged[[IMPORT_COLUMN, EXPORT_COLUMN]].isna().any().any():
        bad_rows = merged[
            merged[[IMPORT_COLUMN, EXPORT_COLUMN]].isna().any(axis=1)
        ]

        first_bad_timestamp = bad_rows[TIMESTAMP_COLUMN].iloc[0]

        raise ValueError(
            "Pogodbeni in simulacijski profil se časovno ne "
            f"ujemata. Prvi manjkajoči interval: "
            f"{first_bad_timestamp}."
        )

    return merged


def profile_hedge_interval_costs(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    aligned = align_contract_profile(
        scenario_dataframe=dataframe,
        contract_profile=contract.contract_profile,
    )

    spot_values = spot.to_numpy(dtype=float)
    import_values = imported.to_numpy(dtype=float)
    export_values = exported.to_numpy(dtype=float)

    hedged_import = aligned[IMPORT_COLUMN].to_numpy(dtype=float)
    hedged_export = aligned[EXPORT_COLUMN].to_numpy(dtype=float)

    fixed_buy = eur_mwh_to_eur_kwh(
        contract.fixed_import_price_eur_mwh
    )
    fixed_sell = eur_mwh_to_eur_kwh(
        contract.fixed_export_price_eur_mwh
    )

    imbalance_buy_price = spot_import_price_array(dataframe, spot, contract)
    imbalance_sell_price = spot_export_price_array(dataframe, spot, contract)

    import_shortfall = np.maximum(
        import_values - hedged_import,
        0.0,
    )
    unused_import_hedge = np.maximum(
        hedged_import - import_values,
        0.0,
    )

    export_above_hedge = np.maximum(
        export_values - hedged_export,
        0.0,
    )
    missing_export = np.maximum(
        hedged_export - export_values,
        0.0,
    )

    fixed_import_cost = hedged_import * fixed_buy
    fixed_export_revenue = hedged_export * fixed_sell

    additional_import_cost = (
        import_shortfall * imbalance_buy_price
    )
    additional_export_revenue = (
        export_above_hedge * imbalance_sell_price
    )

    if (
        contract.negative_deviation_settlement
        == NegativeDeviationSettlement.SPOT
    ):
        unused_hedge_revenue = (
            unused_import_hedge * imbalance_sell_price
        )
    elif (
        contract.negative_deviation_settlement
        == NegativeDeviationSettlement.TAKE_OR_PAY
    ):
        unused_hedge_revenue = np.zeros(
            len(dataframe),
            dtype=float,
        )
    elif (
        contract.negative_deviation_settlement
        == NegativeDeviationSettlement.FIXED
    ):
        settlement_price = eur_mwh_to_eur_kwh(
            contract.negative_deviation_fixed_price_eur_mwh
        )
        unused_hedge_revenue = (
            unused_import_hedge * settlement_price
        )
    else:
        raise ValueError(
            "Neveljaven način poravnave neizkoriščenega zakupa."
        )

    missing_export_cost = (
        missing_export * imbalance_buy_price
    )

    total_purchase_cost = (
        fixed_import_cost
        + additional_import_cost
        + missing_export_cost
    )

    total_export_revenue = (
        fixed_export_revenue
        + unused_hedge_revenue
        + additional_export_revenue
    )

    if contract.negative_deviation_settlement == NegativeDeviationSettlement.SPOT:
        below_hedge_marginal = imbalance_sell_price
    elif contract.negative_deviation_settlement == NegativeDeviationSettlement.FIXED:
        below_hedge_marginal = np.full(
            len(dataframe),
            eur_mwh_to_eur_kwh(
                contract.negative_deviation_fixed_price_eur_mwh
            ),
            dtype=float,
        )
    else:
        below_hedge_marginal = np.zeros(len(dataframe), dtype=float)

    marginal_import_price = np.where(
        import_values >= hedged_import,
        imbalance_buy_price,
        below_hedge_marginal,
    )

    result = _base_result(
        dataframe,
        imported,
        exported,
        spot,
    )
    result["Pogodbeni indeks [€/kWh]"] = contract_spot_index_array(
        dataframe, spot, contract
    )

    result["Pogodbeni prevzem [kWh]"] = hedged_import
    result["Pogodbena oddaja [kWh]"] = hedged_export

    result["Dodatni prevzem [kWh]"] = import_shortfall
    result["Neizkoriščeni zakup [kWh]"] = unused_import_hedge
    result["Dodatna oddaja [kWh]"] = export_above_hedge
    result["Primanjkljaj pogodbene oddaje [kWh]"] = missing_export

    result["FIX strošek prevzema [€]"] = fixed_import_cost
    result["Prihodek pogodbene oddaje [€]"] = fixed_export_revenue

    result["Strošek dodatnega prevzema [€]"] = (
        additional_import_cost
    )
    result["Prihodek neizkoriščenega zakupa [€]"] = (
        unused_hedge_revenue
    )
    result["Prihodek dodatne oddaje [€]"] = (
        additional_export_revenue
    )
    result["Strošek primanjkljaja pogodbene oddaje [€]"] = (
        missing_export_cost
    )

    result["Nakupna cena odstopanja [€/kWh]"] = (
        imbalance_buy_price
    )
    result["Odkupna cena odstopanja [€/kWh]"] = (
        imbalance_sell_price
    )

    return _finish_result(
        result=result,
        purchase_cost=total_purchase_cost,
        export_revenue=total_export_revenue,
        marginal_buy_price=marginal_import_price,
        marginal_sell_price=imbalance_sell_price,
    )



def _easter_sunday(year: int) -> pd.Timestamp:
    """Gregorian Easter Sunday (Meeus/Jones/Butcher algorithm)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return pd.Timestamp(year=year, month=month, day=day)


def _slovenian_nonworking_holidays(year: int) -> set[pd.Timestamp]:
    fixed = [
        (1, 1), (1, 2), (2, 8), (4, 27), (5, 1), (5, 2),
        (6, 25), (8, 15), (10, 31), (11, 1), (12, 25), (12, 26),
    ]
    holidays = {pd.Timestamp(year=year, month=m, day=d).normalize() for m, d in fixed}
    holidays.add((_easter_sunday(year) + pd.Timedelta(days=1)).normalize())
    return holidays


def _vt_mask(timestamps: pd.Series) -> np.ndarray:
    """Standard VT: delavnik 06:00-22:00; MT: noc, vikendi in prazniki."""
    ts = pd.to_datetime(timestamps, errors="coerce")
    if ts.isna().any():
        raise ValueError("VT/MT obračun zahteva veljavne časovne značke.")
    holiday_cache = {}
    mask = []
    for value in ts:
        year = int(value.year)
        # Izracunaj praznike samo ob prvem pojavu leta v tem klicu.
        if year not in holiday_cache:
            holiday_cache[year] = _slovenian_nonworking_holidays(year)
        holidays = holiday_cache[year]
        is_workday = value.weekday() < 5 and value.normalize() not in holidays
        is_vt_hour = 6 <= value.hour < 22
        mask.append(is_workday and is_vt_hour)
    return np.asarray(mask, dtype=bool)


def vt_mt_interval_costs(
    dataframe: pd.DataFrame,
    imported: pd.Series,
    exported: pd.Series,
    spot: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    if TIMESTAMP_COLUMN not in dataframe.columns:
        raise KeyError(f"Za VT/MT obračun manjka stolpec '{TIMESTAMP_COLUMN}'.")

    spot_values = spot.to_numpy(dtype=float)
    import_values = imported.to_numpy(dtype=float)
    export_values = exported.to_numpy(dtype=float)
    vt = _vt_mask(dataframe[TIMESTAMP_COLUMN])

    vt_buy = eur_mwh_to_eur_kwh(contract.vt_import_price_eur_mwh)
    mt_buy = eur_mwh_to_eur_kwh(contract.mt_import_price_eur_mwh)
    buy_price = np.where(vt, vt_buy, mt_buy)
    sell_price = _export_price_array(dataframe, spot, contract)

    result = _base_result(dataframe, imported, exported, spot)
    result["Pogodbeni indeks [€/kWh]"] = contract_spot_index_array(
        dataframe, spot, contract
    )
    result["Tarifa VT/MT"] = np.where(vt, "VT", "MT")
    result["Nakupna cena [€/kWh]"] = buy_price
    result["Odkupna cena [€/kWh]"] = sell_price

    return _finish_result(
        result=result,
        purchase_cost=import_values * buy_price,
        export_revenue=export_values * sell_price,
        marginal_buy_price=buy_price,
        marginal_sell_price=sell_price,
    )

def calculate_contract_interval_costs(
    dataframe: pd.DataFrame,
    import_energy: pd.Series,
    export_energy: pd.Series,
    contract: EnergyContract,
) -> pd.DataFrame:
    validate_contract(contract)

    spot = _prepare_spot_series(dataframe)

    imported = _prepare_energy_series(
        import_energy,
        expected_length=len(dataframe),
        name="prevzem",
    )

    exported = _prepare_energy_series(
        export_energy,
        expected_length=len(dataframe),
        name="oddaja",
    )

    if contract.contract_type == ContractType.FIXED:
        return fixed_interval_costs(
            dataframe,
            imported,
            exported,
            spot,
            contract,
        )

    if contract.contract_type == ContractType.SPOT:
        return spot_interval_costs(
            dataframe,
            imported,
            exported,
            spot,
            contract,
        )

    if contract.contract_type == ContractType.WEIGHTED_FIX_SPOT:
        return weighted_interval_costs(
            dataframe,
            imported,
            exported,
            spot,
            contract,
        )

    if contract.contract_type == ContractType.VT_MT:
        return vt_mt_interval_costs(
            dataframe,
            imported,
            exported,
            spot,
            contract,
        )

    if contract.contract_type == ContractType.PROFILE_HEDGE_SPOT:
        return profile_hedge_interval_costs(
            dataframe,
            imported,
            exported,
            spot,
            contract,
        )

    raise ValueError(
        f"Nepodprt pogodbeni model: {contract.contract_type}"
    )


def contract_summary(contract: EnergyContract) -> dict:
    return {
        "Vrsta pogodbe": contract.contract_type.value,
        "FIX cena prevzema [EUR/MWh]": (
            contract.fixed_import_price_eur_mwh
        ),
        "FIX cena oddaje [EUR/MWh]": (
            contract.fixed_export_price_eur_mwh
        ),
        "VT cena prevzema [EUR/MWh]": contract.vt_import_price_eur_mwh,
        "MT cena prevzema [EUR/MWh]": contract.mt_import_price_eur_mwh,
        "Delež FIX prevzema [%]": (
            contract.fixed_import_share * 100.0
        ),
        "Delež FIX oddaje [%]": (
            contract.fixed_export_share * 100.0
        ),
        "SPOT pribitek prevzema [EUR/MWh]": (
            contract.spot_import_markup_eur_mwh
        ),
        "SPOT odbitek oddaje [EUR/MWh]": (
            contract.spot_export_discount_eur_mwh
        ),
        "SPOT relativni pribitek prevzema [%]": (
            contract.spot_import_markup_percent
        ),
        "SPOT relativni odbitek oddaje [%]": (
            contract.spot_export_discount_percent
        ),
        "Ločljivost SPOT indeksa": contract.spot_index_resolution.value,
        "Način pribitka prevzema": contract.spot_import_adjustment_type.value,
        "Način odbitka oddaje": contract.spot_export_adjustment_type.value,
        "Način oddaje": contract.export_pricing_type.value,
        **({
            "VT cena oddaje [EUR/MWh]": contract.vt_export_price_eur_mwh,
            "MT cena oddaje [EUR/MWh]": contract.mt_export_price_eur_mwh,
        } if contract.export_pricing_type == ExportPricingType.VT_MT else {}),
        "Poravnava neizkoriščenega zakupa": (
            contract.negative_deviation_settlement.value
        ),
    }
