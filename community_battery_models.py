import pandas as pd
import numpy as np
from typing import Dict, List, Tuple, Optional


def _safe_numeric_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _get_member_columns(
    consumption_df: pd.DataFrame,
    timestamp_column: str = "timestamp",
    total_consumption_column: str = "Skupna poraba skupnosti",
) -> List[str]:
    excluded = {timestamp_column, total_consumption_column, "Blok"}
    return [col for col in consumption_df.columns if col not in excluded]


def _build_share_vector(
    consumption_df: pd.DataFrame,
    member_columns: List[str],
    annual_shares: Optional[Dict[str, float]] = None,
) -> np.ndarray:
    """
    Če so letni deleži podani, jih uporabi.
    Sicer vzame približek iz letne porabe članov.
    """
    n = len(member_columns)
    if n == 0:
        return np.array([1.0], dtype=float)

    if annual_shares is not None:
        shares = np.array(
            [max(float(annual_shares.get(member, 0.0)), 0.0) for member in member_columns],
            dtype=float
        )
        total = shares.sum()
        if total > 0:
            return shares / total

    annual_consumption = (
        consumption_df[member_columns]
        .apply(pd.to_numeric, errors="coerce")
        .fillna(0.0)
        .sum(axis=0)
        .to_numpy(dtype=float)
    )

    total = annual_consumption.sum()
    if total > 0:
        return annual_consumption / total

    return np.ones(n, dtype=float) / n


def _useful_energy_for_total_supply(
    total_supply_kwh: float,
    member_loads_kwh: np.ndarray,
    shares: np.ndarray,
) -> float:
    """
    Koliko energije je v tem intervalu dejansko koristno poslati v skupnost,
    če se energija članom dodeli po letnih deležih.
    """
    total_supply_kwh = max(float(total_supply_kwh), 0.0)
    allocated = total_supply_kwh * shares
    useful = np.minimum(member_loads_kwh, allocated).sum()
    return float(useful)


def _waste_energy_for_total_supply(
    total_supply_kwh: float,
    member_loads_kwh: np.ndarray,
    shares: np.ndarray,
) -> float:
    useful = _useful_energy_for_total_supply(total_supply_kwh, member_loads_kwh, shares)
    return max(float(total_supply_kwh) - useful, 0.0)


def _incremental_discharge_score(
    base_supply_kwh: float,
    extra_discharge_kwh: float,
    member_loads_kwh: np.ndarray,
    shares: np.ndarray,
    surplus_penalty: float = 1.0,
) -> float:
    """
    Ocenimo, ali se praznjenje baterije splača.
    Pozitiven rezultat pomeni:
    - več koristne rabe
    - brez prevelikega dodatnega viška
    """
    base_supply_kwh = max(float(base_supply_kwh), 0.0)
    extra_discharge_kwh = max(float(extra_discharge_kwh), 0.0)

    useful_before = _useful_energy_for_total_supply(base_supply_kwh, member_loads_kwh, shares)
    waste_before = _waste_energy_for_total_supply(base_supply_kwh, member_loads_kwh, shares)

    supply_after = base_supply_kwh + extra_discharge_kwh
    useful_after = _useful_energy_for_total_supply(supply_after, member_loads_kwh, shares)
    waste_after = _waste_energy_for_total_supply(supply_after, member_loads_kwh, shares)

    delta_useful = useful_after - useful_before
    delta_waste = waste_after - waste_before

    return float(delta_useful - surplus_penalty * delta_waste)


def _build_discharge_candidates(
    base_supply_kwh: float,
    max_discharge_kwh: float,
    member_loads_kwh: np.ndarray,
    shares: np.ndarray,
) -> List[float]:
    """
    Funkcija koristne rabe je kosovno linearna.
    Kandidati za najboljšo točko so:
    - 0
    - max_discharge
    - prelomi c_i / s_i
    """
    candidates = {0.0, max(float(max_discharge_kwh), 0.0)}

    for load, share in zip(member_loads_kwh, shares):
        if share > 0:
            breakpoint_supply = float(load) / float(share)
            extra = breakpoint_supply - float(base_supply_kwh)
            if 0.0 <= extra <= max_discharge_kwh:
                candidates.add(float(extra))

    return sorted(candidates)


def _allocate_charge_across_sources(
    exportable_raw: List[float],
    clipped_before: List[float],
    charge_caps: List[float],
    total_charge_target: float,
) -> Tuple[List[float], List[float], List[float]]:
    """
    Polnjenje razdeli po virih.
    Najprej porabi odrezano energijo zaradi omejitve oddaje,
    potem šele preostanek exportable_raw viška.
    """
    n = len(exportable_raw)
    charge_total = [0.0] * n
    charge_from_clipped = [0.0] * n
    charge_from_exportable = [0.0] * n

    remaining = max(float(total_charge_target), 0.0)

    # 1) najprej iz clipped energije
    order_clipped = sorted(range(n), key=lambda i: clipped_before[i], reverse=True)
    for i in order_clipped:
        if remaining <= 0:
            break
        possible = min(clipped_before[i], charge_caps[i], remaining)
        if possible > 0:
            charge_total[i] += possible
            charge_from_clipped[i] += possible
            remaining -= possible

    # 2) nato iz exportable viška
    order_exportable = sorted(
        range(n),
        key=lambda i: max(exportable_raw[i], 0.0),
        reverse=True
    )
    for i in order_exportable:
        if remaining <= 0:
            break

        cap_left = charge_caps[i] - charge_total[i]
        possible = min(exportable_raw[i], cap_left, remaining)
        if possible > 0:
            charge_total[i] += possible
            charge_from_exportable[i] += possible
            remaining -= possible

    return charge_total, charge_from_clipped, charge_from_exportable


def _allocate_discharge_across_sources(
    discharge_caps: List[float],
    total_discharge_target: float,
    soc_levels: List[float],
) -> List[float]:
    """
    Praznjenje razdeli po virih.
    Prednost imajo baterije z več energije.
    """
    n = len(discharge_caps)
    discharge = [0.0] * n
    remaining = max(float(total_discharge_target), 0.0)

    order = sorted(range(n), key=lambda i: soc_levels[i], reverse=True)
    for i in order:
        if remaining <= 0:
            break

        possible = min(discharge_caps[i], remaining)
        if possible > 0:
            discharge[i] = possible
            remaining -= possible

    return discharge

def _detect_allocation_members(allocation_df: pd.DataFrame) -> List[str]:
    members = []
    for col in allocation_df.columns:
        if col.endswith(" | Poraba"):
            members.append(col.replace(" | Poraba", "").strip())
    return list(dict.fromkeys(members))

def simulate_single_production_battery(
    source_series: pd.Series,
    total_consumption_series: pd.Series,
    capacity_kwh: float,
    charge_power_kw: float,
    discharge_power_kw: float,
    export_limit_kw: float | None = None,
    soc_initial_percent: float = 50.0,
    soc_min_percent: float = 0.0,
    soc_max_percent: float = 100.0,
    charge_efficiency: float = 0.95,
    discharge_efficiency: float = 0.95,
    interval_hours: float = 0.25,
) -> pd.DataFrame:
    """
    Stara enovirska funkcija naj ostane zaradi združljivosti.
    Uporabi preprost rule-based tok:
    - najprej poraba
    - višek v baterijo
    - baterija prazni ob manku
    """
    src = _safe_numeric_series(source_series).reset_index(drop=True)
    load = _safe_numeric_series(total_consumption_series).reset_index(drop=True)

    n = len(src)
    if len(load) != n:
        raise ValueError("source_series in total_consumption_series nimata enake dolžine.")

    capacity_kwh = max(float(capacity_kwh), 0.0)
    charge_power_kw = max(float(charge_power_kw), 0.0)
    discharge_power_kw = max(float(discharge_power_kw), 0.0)

    charge_efficiency = min(max(float(charge_efficiency), 0.0001), 1.0)
    discharge_efficiency = min(max(float(discharge_efficiency), 0.0001), 1.0)

    soc_initial_percent = min(max(float(soc_initial_percent), 0.0), 100.0)
    soc_min_percent = min(max(float(soc_min_percent), 0.0), 100.0)
    soc_max_percent = min(max(float(soc_max_percent), 0.0), 100.0)

    if soc_min_percent > soc_max_percent:
        raise ValueError("soc_min_percent ne more biti večji od soc_max_percent.")

    soc_min_kwh = capacity_kwh * soc_min_percent / 100.0
    soc_max_kwh = capacity_kwh * soc_max_percent / 100.0
    soc_kwh = capacity_kwh * soc_initial_percent / 100.0
    soc_kwh = min(max(soc_kwh, soc_min_kwh), soc_max_kwh)

    max_charge_energy_per_step = charge_power_kw * interval_hours
    max_discharge_energy_per_step = discharge_power_kw * interval_hours

    if export_limit_kw is None:
        export_limit_energy_per_step = None
    else:
        export_limit_energy_per_step = max(float(export_limit_kw), 0.0) * interval_hours

    raw_generation = []
    battery_charge = []
    battery_discharge = []
    battery_soc_kwh = []
    net_generation = []
    pv_surplus_before_battery = []
    pv_surplus_after_battery = []
    system_deficit_before_battery = []
    system_deficit_after_battery = []
    export_clipped_before_battery = []
    export_clipped_after_battery = []

    for i in range(n):
        g = float(src.iloc[i])
        c = float(load.iloc[i])

        if export_limit_energy_per_step is None:
            exportable_raw = g
            clipped_before = 0.0
        else:
            exportable_raw = min(g, export_limit_energy_per_step)
            clipped_before = max(g - exportable_raw, 0.0)

        direct_now = min(exportable_raw, c)
        exportable_surplus = max(exportable_raw - direct_now, 0.0)
        deficit_before = max(c - direct_now, 0.0)

        free_capacity_kwh = max(soc_max_kwh - soc_kwh, 0.0)
        charge_cap = min(
            exportable_surplus + clipped_before,
            max_charge_energy_per_step,
            free_capacity_kwh / charge_efficiency if charge_efficiency > 0 else 0.0
        )
        charge_kwh = max(charge_cap, 0.0)
        soc_kwh += charge_kwh * charge_efficiency

        available_from_battery_kwh = max(soc_kwh - soc_min_kwh, 0.0)
        discharge_cap = min(
            deficit_before,
            max_discharge_energy_per_step,
            available_from_battery_kwh * discharge_efficiency
        )
        discharge_kwh = max(discharge_cap, 0.0)
        soc_kwh -= discharge_kwh / discharge_efficiency if discharge_efficiency > 0 else 0.0

        soc_kwh = min(max(soc_kwh, soc_min_kwh), soc_max_kwh)

        charge_from_clipped = min(clipped_before, charge_kwh)
        charge_from_exportable = max(charge_kwh - charge_from_clipped, 0.0)

        net_g = exportable_raw - charge_from_exportable + discharge_kwh
        surplus_after = max(net_g - c, 0.0)
        deficit_after = max(c - net_g, 0.0)
        clipped_after = max(clipped_before - charge_from_clipped, 0.0)

        raw_generation.append(g)
        battery_charge.append(charge_kwh)
        battery_discharge.append(discharge_kwh)
        battery_soc_kwh.append(soc_kwh)
        net_generation.append(net_g)
        pv_surplus_before_battery.append(exportable_surplus + clipped_before)
        pv_surplus_after_battery.append(surplus_after + clipped_after)
        system_deficit_before_battery.append(deficit_before)
        system_deficit_after_battery.append(deficit_after)
        export_clipped_before_battery.append(clipped_before)
        export_clipped_after_battery.append(clipped_after)

    return pd.DataFrame({
        "raw_generation": raw_generation,
        "battery_charge": battery_charge,
        "battery_discharge": battery_discharge,
        "battery_soc_kwh": battery_soc_kwh,
        "net_generation": net_generation,
        "pv_surplus_before_battery": pv_surplus_before_battery,
        "pv_surplus_after_battery": pv_surplus_after_battery,
        "system_deficit_before_battery": system_deficit_before_battery,
        "system_deficit_after_battery": system_deficit_after_battery,
        "export_clipped_before_battery": export_clipped_before_battery,
        "export_clipped_after_battery": export_clipped_after_battery,
    })


def simulate_all_production_side_batteries(
    generation_df: pd.DataFrame,
    consumption_df: pd.DataFrame,
    source_battery_configs: list,
    timestamp_column: str = "timestamp",
    total_consumption_column: str = "Skupna poraba skupnosti",
    interval_hours: float = 0.25,
    annual_shares: Optional[Dict[str, float]] = None,
    surplus_penalty: float = 1.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Nova logika:
    - viri se ne primerjajo več vsak posebej s celotno porabo
    - najprej ocenimo, koliko energije je smiselno poslati v skupnost
      glede na letne deleže in trenutno porabo članov
    - višek gre v baterije
    - baterije praznijo samo, če s tem zmanjšamo manko bolj kot ustvarimo nov višek
    """
    if total_consumption_column not in consumption_df.columns:
        raise ValueError(f"V consumption_df manjka stolpec '{total_consumption_column}'.")

    min_rows = min(len(generation_df), len(consumption_df))
    gen = generation_df.iloc[:min_rows].reset_index(drop=True).copy()
    cons = consumption_df.iloc[:min_rows].reset_index(drop=True).copy()

    if timestamp_column in cons.columns:
        timestamp_series = cons[timestamp_column].reset_index(drop=True)
    elif timestamp_column in gen.columns:
        timestamp_series = gen[timestamp_column].reset_index(drop=True)
    else:
        timestamp_series = pd.Series(range(min_rows), name=timestamp_column)

    member_columns = _get_member_columns(
        consumption_df=cons,
        timestamp_column=timestamp_column,
        total_consumption_column=total_consumption_column,
    )

    if member_columns:
        consumption_matrix = (
            cons[member_columns]
            .apply(pd.to_numeric, errors="coerce")
            .fillna(0.0)
            .to_numpy(dtype=float)
        )
        shares = _build_share_vector(
            consumption_df=cons,
            member_columns=member_columns,
            annual_shares=annual_shares,
        )
    else:
        total_load = _safe_numeric_series(cons[total_consumption_column]).to_numpy(dtype=float)
        consumption_matrix = total_load.reshape(-1, 1)
        shares = np.array([1.0], dtype=float)

    net_generation_df = pd.DataFrame({timestamp_column: timestamp_series})
    battery_debug_df = pd.DataFrame({timestamp_column: timestamp_series})

    active_sources = []
    source_states = {}

    for cfg in source_battery_configs:
        source_name = cfg.get("source_name")
        if source_name not in gen.columns:
            continue

        capacity_kwh = max(float(cfg.get("capacity_kwh", 0.0)), 0.0)
        charge_power_kw = max(float(cfg.get("charge_power_kw", 0.0)), 0.0)
        discharge_power_kw = max(float(cfg.get("discharge_power_kw", 0.0)), 0.0)

        charge_efficiency = min(max(float(cfg.get("charge_efficiency", 0.95)), 0.0001), 1.0)
        discharge_efficiency = min(max(float(cfg.get("discharge_efficiency", 0.95)), 0.0001), 1.0)

        soc_initial_percent = min(max(float(cfg.get("soc_initial_percent", 50.0)), 0.0), 100.0)
        soc_min_percent = min(max(float(cfg.get("soc_min_percent", 0.0)), 0.0), 100.0)
        soc_max_percent = min(max(float(cfg.get("soc_max_percent", 100.0)), 0.0), 100.0)

        soc_min_kwh = capacity_kwh * soc_min_percent / 100.0
        soc_max_kwh = capacity_kwh * soc_max_percent / 100.0
        soc_kwh = capacity_kwh * soc_initial_percent / 100.0
        soc_kwh = min(max(soc_kwh, soc_min_kwh), soc_max_kwh)

        active_sources.append(source_name)
        source_states[source_name] = {
            "battery_enabled": bool(cfg.get("battery_enabled", False)),
            "capacity_kwh": capacity_kwh,
            "charge_power_kw": charge_power_kw,
            "discharge_power_kw": discharge_power_kw,
            "export_limit_kw": cfg.get("export_limit_kw", None),
            "soc_min_kwh": soc_min_kwh,
            "soc_max_kwh": soc_max_kwh,
            "soc_kwh": soc_kwh,
            "charge_efficiency": charge_efficiency,
            "discharge_efficiency": discharge_efficiency,
            "max_charge_energy_per_step": charge_power_kw * interval_hours,
            "max_discharge_energy_per_step": discharge_power_kw * interval_hours,
            "raw_generation": [],
            "battery_charge": [],
            "battery_discharge": [],
            "battery_soc_kwh": [],
            "net_generation": [],
            "pv_surplus_before_battery": [],
            "pv_surplus_after_battery": [],
            "system_deficit_before_battery": [],
            "system_deficit_after_battery": [],
            "export_clipped_before_battery": [],
            "export_clipped_after_battery": [],
        }

    total_consumption_series = _safe_numeric_series(cons[total_consumption_column]).to_numpy(dtype=float)

    for t in range(min_rows):
        member_loads = consumption_matrix[t]
        total_load = float(total_consumption_series[t])

        raw_by_source = []
        exportable_raw_by_source = []
        clipped_before_by_source = []
        charge_caps = []
        discharge_caps = []
        soc_levels = []

        # -------------------------
        # 1) stanje po virih pred dispatch-em
        # -------------------------
        for source_name in active_sources:
            state = source_states[source_name]
            raw_generation = float(pd.to_numeric(gen.at[t, source_name], errors="coerce"))
            if np.isnan(raw_generation):
                raw_generation = 0.0
            raw_generation = max(raw_generation, 0.0)

            export_limit_kw = state["export_limit_kw"]
            if export_limit_kw is None:
                exportable_raw = raw_generation
                clipped_before = 0.0
            else:
                export_limit_energy = max(float(export_limit_kw), 0.0) * interval_hours
                exportable_raw = min(raw_generation, export_limit_energy)
                clipped_before = max(raw_generation - exportable_raw, 0.0)

            battery_enabled = state["battery_enabled"]
            free_capacity_kwh = max(state["soc_max_kwh"] - state["soc_kwh"], 0.0)
            available_from_battery_kwh = max(state["soc_kwh"] - state["soc_min_kwh"], 0.0)

            if battery_enabled and state["capacity_kwh"] > 0:
                charge_cap = min(
                    raw_generation,
                    state["max_charge_energy_per_step"],
                    free_capacity_kwh / state["charge_efficiency"] if state["charge_efficiency"] > 0 else 0.0
                )
                discharge_cap = min(
                    state["max_discharge_energy_per_step"],
                    available_from_battery_kwh * state["discharge_efficiency"]
                )
            else:
                charge_cap = 0.0
                discharge_cap = 0.0

            raw_by_source.append(raw_generation)
            exportable_raw_by_source.append(exportable_raw)
            clipped_before_by_source.append(clipped_before)
            charge_caps.append(max(charge_cap, 0.0))
            discharge_caps.append(max(discharge_cap, 0.0))
            soc_levels.append(state["soc_kwh"])

        total_exportable_raw = float(sum(exportable_raw_by_source))
        total_clipped_before = float(sum(clipped_before_by_source))

        # -------------------------
        # 2) koliko je smiselno takoj poslati v skupnost
        # -------------------------
        useful_direct_from_raw = _useful_energy_for_total_supply(
            total_exportable_raw,
            member_loads,
            shares
        )

        # Ta del bi pri trenutnih letnih deležih šel v nič, če ga ne prestavimo v baterijo
        avoidable_surplus_from_exportable = max(total_exportable_raw - useful_direct_from_raw, 0.0)

        # Koristen manko pred baterijo
        useful_deficit_before = max(total_load - useful_direct_from_raw, 0.0)

        # -------------------------
        # 3) razdelitev "koristnega" dela po virih sorazmerno exportable proizvodnji
        # -------------------------
        direct_from_source = [0.0] * len(active_sources)
        if total_exportable_raw > 0:
            for i in range(len(active_sources)):
                direct_from_source[i] = useful_direct_from_raw * exportable_raw_by_source[i] / total_exportable_raw

        charge_available_by_source = []
        for i in range(len(active_sources)):
            exportable_surplus_i = max(exportable_raw_by_source[i] - direct_from_source[i], 0.0)
            charge_available_i = exportable_surplus_i + clipped_before_by_source[i]
            charge_available_by_source.append(charge_available_i)

        total_charge_target = min(
            avoidable_surplus_from_exportable + total_clipped_before,
            float(sum(charge_caps))
        )

        charge_total_by_source, charge_from_clipped_by_source, charge_from_exportable_by_source = (
            _allocate_charge_across_sources(
                exportable_raw=charge_available_by_source,
                clipped_before=clipped_before_by_source,
                charge_caps=charge_caps,
                total_charge_target=total_charge_target,
            )
        )

        provisional_net_by_source = []
        for i in range(len(active_sources)):
            provisional_net = exportable_raw_by_source[i] - charge_from_exportable_by_source[i]
            provisional_net_by_source.append(max(provisional_net, 0.0))

        provisional_supply = float(sum(provisional_net_by_source))

        # -------------------------
        # 4) praznjenje baterij samo, če dejansko pomaga
        # -------------------------
        max_total_discharge = float(sum(discharge_caps))
        discharge_total_target = 0.0

        if max_total_discharge > 0:
            candidates = _build_discharge_candidates(
                base_supply_kwh=provisional_supply,
                max_discharge_kwh=max_total_discharge,
                member_loads_kwh=member_loads,
                shares=shares,
            )

            best_score = 0.0
            best_discharge = 0.0

            for cand in candidates:
                score = _incremental_discharge_score(
                    base_supply_kwh=provisional_supply,
                    extra_discharge_kwh=cand,
                    member_loads_kwh=member_loads,
                    shares=shares,
                    surplus_penalty=surplus_penalty,
                )
                if score > best_score + 1e-12:
                    best_score = score
                    best_discharge = cand

            discharge_total_target = max(best_discharge, 0.0)

        discharge_by_source = _allocate_discharge_across_sources(
            discharge_caps=discharge_caps,
            total_discharge_target=discharge_total_target,
            soc_levels=soc_levels,
        )

        final_net_by_source = []
        for i in range(len(active_sources)):
            final_net = provisional_net_by_source[i] + discharge_by_source[i]
            final_net_by_source.append(max(final_net, 0.0))

        final_supply = float(sum(final_net_by_source))
        useful_after = _useful_energy_for_total_supply(final_supply, member_loads, shares)
        useful_deficit_after = max(total_load - useful_after, 0.0)
        waste_after = max(final_supply - useful_after, 0.0)

        # -------------------------
        # 5) posodobi SoC in shrani debug
        # -------------------------
        for i, source_name in enumerate(active_sources):
            state = source_states[source_name]

            charge_i = float(charge_total_by_source[i])
            discharge_i = float(discharge_by_source[i])

            if charge_i > 0:
                state["soc_kwh"] += charge_i * state["charge_efficiency"]

            if discharge_i > 0:
                state["soc_kwh"] -= discharge_i / state["discharge_efficiency"] if state["discharge_efficiency"] > 0 else 0.0

            state["soc_kwh"] = min(max(state["soc_kwh"], state["soc_min_kwh"]), state["soc_max_kwh"])

            leftover_clipped_after = max(clipped_before_by_source[i] - charge_from_clipped_by_source[i], 0.0)
            leftover_exportable_after = max(
                exportable_raw_by_source[i] - direct_from_source[i] - charge_from_exportable_by_source[i],
                0.0
            )

            state["raw_generation"].append(raw_by_source[i])
            state["battery_charge"].append(charge_i)
            state["battery_discharge"].append(discharge_i)
            state["battery_soc_kwh"].append(state["soc_kwh"])
            state["net_generation"].append(final_net_by_source[i])

            state["pv_surplus_before_battery"].append(charge_available_by_source[i])
            state["pv_surplus_after_battery"].append(leftover_clipped_after + leftover_exportable_after)
            state["system_deficit_before_battery"].append(useful_deficit_before)
            state["system_deficit_after_battery"].append(useful_deficit_after)
            state["export_clipped_before_battery"].append(clipped_before_by_source[i])
            state["export_clipped_after_battery"].append(leftover_clipped_after)

    # -------------------------
    # 6) sestavi izhodna DataFrame-a
    # -------------------------
    net_columns = []
    for source_name in active_sources:
        state = source_states[source_name]
        net_generation_df[source_name] = state["net_generation"]
        net_columns.append(source_name)

        battery_debug_df[f"{source_name} | Surova proizvodnja"] = state["raw_generation"]
        battery_debug_df[f"{source_name} | Polnjenje baterije"] = state["battery_charge"]
        battery_debug_df[f"{source_name} | Praznjenje baterije"] = state["battery_discharge"]
        battery_debug_df[f"{source_name} | SoC baterije [kWh]"] = state["battery_soc_kwh"]
        battery_debug_df[f"{source_name} | Neto proizvodnja"] = state["net_generation"]
        battery_debug_df[f"{source_name} | Višek SE pred baterijo"] = state["pv_surplus_before_battery"]
        battery_debug_df[f"{source_name} | Višek SE po bateriji"] = state["pv_surplus_after_battery"]
        battery_debug_df[f"{source_name} | Manko sistema pred baterijo"] = state["system_deficit_before_battery"]
        battery_debug_df[f"{source_name} | Manko sistema po bateriji"] = state["system_deficit_after_battery"]
        battery_debug_df[f"{source_name} | Odrez zaradi omejitve pred baterijo"] = state["export_clipped_before_battery"]
        battery_debug_df[f"{source_name} | Odrez zaradi omejitve po bateriji"] = state["export_clipped_after_battery"]

    if net_columns:
        net_generation_df["Skupna proizvodnja skupnosti"] = net_generation_df[net_columns].sum(axis=1)
    else:
        net_generation_df["Skupna proizvodnja skupnosti"] = 0.0

    return net_generation_df, battery_debug_df

def simulate_consumer_side_batteries(
    allocation_df: pd.DataFrame,
    consumer_battery_configs: list,
    timestamp_column: str = "timestamp",
    interval_hours: float = 0.25,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Simulira baterije na porabni strani po članih.

    Vrstni red na člana:
    - dodeljena proizvodnja najprej pokrije porabo,
    - višek dodeljene proizvodnje polni baterijo člana,
    - če poraba še vedno ni pokrita, baterija prazni za istega člana,
    - preostanek ostane kot višek ali manko iz omrežja.
    """
    if allocation_df is None or allocation_df.empty:
        raise ValueError("allocation_df je prazen.")

    result_df = allocation_df.copy()

    if timestamp_column in result_df.columns:
        timestamp_series = result_df[timestamp_column].reset_index(drop=True)
    else:
        timestamp_series = pd.Series(range(len(result_df)), name=timestamp_column)

    member_names = _detect_allocation_members(result_df)
    if not member_names:
        raise ValueError("V allocation_df ni bilo mogoče najti članov za simulacijo baterij na porabni strani.")

    consumer_debug_df = pd.DataFrame({timestamp_column: timestamp_series})

    config_map = {str(cfg.get("member_name", "")).strip(): cfg for cfg in consumer_battery_configs}
    state_map: Dict[str, Dict[str, float]] = {}

    for member in member_names:
        cfg = config_map.get(member, {})

        battery_enabled = bool(cfg.get("battery_enabled", False))
        capacity_kwh = max(float(cfg.get("capacity_kwh", 0.0)), 0.0)
        charge_power_kw = max(float(cfg.get("charge_power_kw", 0.0)), 0.0)
        discharge_power_kw = max(float(cfg.get("discharge_power_kw", 0.0)), 0.0)

        charge_efficiency = min(max(float(cfg.get("charge_efficiency", 0.95)), 0.0001), 1.0)
        discharge_efficiency = min(max(float(cfg.get("discharge_efficiency", 0.95)), 0.0001), 1.0)

        soc_initial_percent = min(max(float(cfg.get("soc_initial_percent", 0.0)), 0.0), 100.0)
        soc_min_percent = min(max(float(cfg.get("soc_min_percent", 0.0)), 0.0), 100.0)
        soc_max_percent = min(max(float(cfg.get("soc_max_percent", 100.0)), 0.0), 100.0)

        if soc_min_percent > soc_max_percent:
            raise ValueError(f"Pri članu '{member}' je minimalni SoC večji od maksimalnega SoC.")

        soc_min_kwh = capacity_kwh * soc_min_percent / 100.0
        soc_max_kwh = capacity_kwh * soc_max_percent / 100.0
        soc_kwh = capacity_kwh * soc_initial_percent / 100.0
        soc_kwh = min(max(soc_kwh, soc_min_kwh), soc_max_kwh)

        state_map[member] = {
            "battery_enabled": battery_enabled,
            "capacity_kwh": capacity_kwh,
            "charge_efficiency": charge_efficiency,
            "discharge_efficiency": discharge_efficiency,
            "soc_min_kwh": soc_min_kwh,
            "soc_max_kwh": soc_max_kwh,
            "soc_kwh": soc_kwh,
            "max_charge_energy_per_step": charge_power_kw * interval_hours,
            "max_discharge_energy_per_step": discharge_power_kw * interval_hours,
        }

        result_df[f"{member} | Polnjenje baterije poraba"] = 0.0
        result_df[f"{member} | Praznjenje baterije poraba"] = 0.0
        result_df[f"{member} | SoC baterije poraba [kWh]"] = 0.0
        result_df[f"{member} | Neposredna raba po bateriji"] = 0.0

        consumer_debug_df[f"{member} | Polnjenje baterije poraba"] = 0.0
        consumer_debug_df[f"{member} | Praznjenje baterije poraba"] = 0.0
        consumer_debug_df[f"{member} | SoC baterije poraba [kWh]"] = 0.0
        consumer_debug_df[f"{member} | Višek po bateriji"] = 0.0
        consumer_debug_df[f"{member} | Manko po bateriji"] = 0.0

    for idx in result_df.index:
        for member in member_names:
            col_poraba = f"{member} | Poraba"
            col_dodeljena = f"{member} | Dodeljena proizvodnja"
            col_neposredna = f"{member} | Neposredna raba"
            col_visek = f"{member} | Višek "
            col_manko = f"{member} | Manko iz omrežja"

            consumption = float(pd.to_numeric(result_df.at[idx, col_poraba], errors="coerce"))
            if np.isnan(consumption):
                consumption = 0.0

            allocated = float(pd.to_numeric(result_df.at[idx, col_dodeljena], errors="coerce"))
            if np.isnan(allocated):
                allocated = 0.0

            direct_use = min(consumption, allocated)
            surplus_after_direct = max(allocated - direct_use, 0.0)
            deficit_after_direct = max(consumption - direct_use, 0.0)

            state = state_map[member]
            charge_input = 0.0
            discharge_to_load = 0.0

            if state["battery_enabled"] and state["capacity_kwh"] > 0:
                free_capacity_kwh = max(state["soc_max_kwh"] - state["soc_kwh"], 0.0)
                max_charge_by_space = (
                    free_capacity_kwh / state["charge_efficiency"] if state["charge_efficiency"] > 0 else 0.0
                )
                charge_input = min(
                    surplus_after_direct,
                    state["max_charge_energy_per_step"],
                    max_charge_by_space,
                )
                charge_input = max(charge_input, 0.0)

                if charge_input > 0:
                    state["soc_kwh"] += charge_input * state["charge_efficiency"]
                    surplus_after_direct -= charge_input

                available_from_battery_kwh = max(state["soc_kwh"] - state["soc_min_kwh"], 0.0)
                max_discharge_to_load = min(
                    state["max_discharge_energy_per_step"],
                    available_from_battery_kwh * state["discharge_efficiency"],
                )
                discharge_to_load = min(deficit_after_direct, max_discharge_to_load)
                discharge_to_load = max(discharge_to_load, 0.0)

                if discharge_to_load > 0:
                    state["soc_kwh"] -= discharge_to_load / state["discharge_efficiency"]
                    deficit_after_direct -= discharge_to_load

                state["soc_kwh"] = min(max(state["soc_kwh"], state["soc_min_kwh"]), state["soc_max_kwh"])

            result_df.at[idx, col_neposredna] = direct_use
            result_df.at[idx, col_visek] = surplus_after_direct
            result_df.at[idx, col_manko] = deficit_after_direct
            result_df.at[idx, f"{member} | Polnjenje baterije poraba"] = charge_input
            result_df.at[idx, f"{member} | Praznjenje baterije poraba"] = discharge_to_load
            result_df.at[idx, f"{member} | SoC baterije poraba [kWh]"] = state["soc_kwh"]
            result_df.at[idx, f"{member} | Neposredna raba po bateriji"] = direct_use + discharge_to_load

            consumer_debug_df.at[idx, f"{member} | Polnjenje baterije poraba"] = charge_input
            consumer_debug_df.at[idx, f"{member} | Praznjenje baterije poraba"] = discharge_to_load
            consumer_debug_df.at[idx, f"{member} | SoC baterije poraba [kWh]"] = state["soc_kwh"]
            consumer_debug_df.at[idx, f"{member} | Višek po bateriji"] = surplus_after_direct
            consumer_debug_df.at[idx, f"{member} | Manko po bateriji"] = deficit_after_direct

    return result_df, consumer_debug_df