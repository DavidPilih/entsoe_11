"""Enotna logika uporabne in rezervirane kapacitete BHEE."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BatteryCapacityBreakdown:
    nameplate_kwh: float
    working_range: float
    usable_kwh: float
    backup_reserve_kwh: float
    economic_kwh: float


def battery_capacity_breakdown(
    nameplate_kwh: float,
    backup_reserve_kwh: float = 0.0,
    working_range: float = 0.8,
) -> BatteryCapacityBreakdown:
    nameplate = max(0.0, float(nameplate_kwh))
    working = float(working_range)
    reserve = float(backup_reserve_kwh)
    if not 0.0 <= working <= 1.0:
        raise ValueError("Delovni razpon BHEE mora biti med 0 in 1.")
    if reserve < -1e-9:
        raise ValueError("Rezervna kapaciteta BHEE ne sme biti negativna.")
    usable = nameplate * working
    if reserve > usable + 1e-9:
        raise ValueError(
            "Rezervna kapaciteta presega fizično uporabno kapaciteto BHEE: "
            f"največ {usable:.2f} kWh pri območju SoC 10–90 %."
        )
    reserve = min(max(reserve, 0.0), usable)
    return BatteryCapacityBreakdown(
        nameplate_kwh=nameplate,
        working_range=working,
        usable_kwh=usable,
        backup_reserve_kwh=reserve,
        economic_kwh=max(0.0, usable - reserve),
    )


def economic_battery_capacity_from_constants(constants) -> float:
    return battery_capacity_breakdown(
        nameplate_kwh=getattr(constants, "velikost_HEE", 0.0),
        backup_reserve_kwh=getattr(constants, "BHEE_BACKUP_RESERVE_KWH", 0.0),
        working_range=getattr(constants, "delovni_razpon", 0.8),
    ).economic_kwh
