from __future__ import annotations

import math
from datetime import timedelta
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd
from dateutil.easter import easter
from data_analyzer import build_ken_optimized_power_table
from spot_pricing import (
    SPOT_PRICE_COLUMN,
    attach_spot_price_column,
)

from contract_pricing import (
    EnergyContract,
    calculate_contract_interval_costs,
)


Point = Tuple[float, float, float]  # nova/dodatna SE kW, skupna BHEE kW, skupna BHEE kWh


@dataclass
class SearchPlan:
    """
    Iskalni načrt za eno izbrano moč nove oziroma dodatne SE.

    Združeni priporočilni modul lahko to funkcijo uporabi večkrat za različne
    moči SE; znotraj posameznega načrta pa se izčrpno preverijo samo 2-urne
    BHEE.
    """
    mode: str
    fixed_project_se_kw: float
    full_bhee_kw_candidates: List[float]
    durations_h: List[float]
    initial_points: List[Point]
    total_exact_points: int
    max_bhee_power_kw: float
    coarse_step_kw: float


# -----------------------------------------------------------------------------
# Formatting / parsing helpers
# -----------------------------------------------------------------------------

def to_number(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default

    try:
        if pd.isna(value):
            return default
    except Exception:
        pass

    if isinstance(value, str):
        text = value.strip().replace("\u00a0", "")
        if text == "":
            return default

        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(" ", "")

        try:
            return float(text)
        except Exception:
            return default

    try:
        return float(value)
    except Exception:
        return default

def get_energy_contract(
    simulation_args: Dict[str, Any],
) -> EnergyContract:
    contract = simulation_args.get("energy_contract")

    if contract is None:
        raise ValueError(
            "V simulation_args manjka objekt 'energy_contract'."
        )

    if not isinstance(contract, EnergyContract):
        raise TypeError(
            "'energy_contract' mora biti objekt EnergyContract."
        )

    return contract


def calculate_existing_se_ppa_cost(
    simulation_args: Dict[str, Any],
) -> Dict[str, float]:
    """Vrne letni pogodbeni strošek obstoječe SE v lasti tretje osebe.

    PPA je ločen od omrežnega A+/A- obračuna. Strošek se obračuna na celotno
    proizvodnjo *obstoječe* SE, zato se ne spreminja zaradi načina upravljanja
    BHEE in se ne uporablja za novo/dodatno SE v lasti stranke.
    """
    enabled = bool(simulation_args.get("existing_se_ppa_enabled", False))
    if not enabled:
        return {
            "generation_kwh": 0.0,
            "price_eur_mwh": 0.0,
            "cost_eur": 0.0,
        }

    generation_kwh = max(
        0.0,
        to_number(simulation_args.get("existing_se_ppa_generation_kwh", 0.0)),
    )
    price_eur_mwh = max(
        0.0,
        to_number(simulation_args.get("existing_se_ppa_price_eur_mwh", 0.0)),
    )
    if generation_kwh <= 1e-9:
        raise ValueError(
            "PPA obstoječe SE je vključen, vendar manjka veljavna proizvodnja "
            "obstoječe SE za obračunsko obdobje."
        )

    return {
        "generation_kwh": generation_kwh,
        "price_eur_mwh": price_eur_mwh,
        "cost_eur": generation_kwh * price_eur_mwh / 1000.0,
    }


def format_slo_decimal(value: Any, decimals: int = 2, empty_for_none: bool = False) -> str:
    if value is None:
        return "" if empty_for_none else "0,00"

    try:
        if pd.isna(value):
            return "" if empty_for_none else "0,00"
    except Exception:
        pass

    number = to_number(value)
    if abs(number) >= 1000:
        return format_slo_integer(number)
    formatted = f"{number:,.{decimals}f}"
    return formatted.replace(",", "_").replace(".", ",").replace("_", ".")


def format_slo_integer(value: Any) -> str:
    number = int(round(to_number(value)))
    return f"{number:,}".replace(",", ".")



def format_slo_adaptive(value: Any, decimals: int = 2, empty_for_none: bool = False) -> str:
    """Brez decimalk pri |vrednosti| >= 1.000, sicer slovenski decimalni zapis."""
    if value is None:
        return "" if empty_for_none else "0,00"

    try:
        if pd.isna(value):
            return "" if empty_for_none else "0,00"
    except Exception:
        pass

    number = to_number(value)
    if abs(number) >= 1000:
        return format_slo_integer(number)
    return format_slo_decimal(number, decimals)



# -----------------------------------------------------------------------------
# Excel-based automatic investment models
# -----------------------------------------------------------------------------

BHEE_SIZE_THRESHOLDS_KW = [5000.0, 1001.0, 700.0, 400.0, 100.0, 50.0]
BHEE_FACTOR_TABLE = {
    "Priklop na merilno mesto": [0.7, 1.0, 1.1, 1.3, 1.4, 1.0],
    "Montaža, zagon in priklop": [0.8, 1.0, 1.3, 1.5, 2.0, 4.0],
    "Požarna varnost": [0.9, 1.0, 1.8, 4.0, 5.0, 1.0],
    "Pravica gradnje": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
    "Krmilni sistem": [0.5, 1.0, 1.8, 5.0, 8.0, 1.0],
    "Projektna dokumentacija": [0.8, 1.0, 1.0, 1.2, 0.5, 1.0],
    "Gradbena dela": [1.0, 1.0, 1.0, 1.3, 1.2, 1.0],
    "Nadzor izvedbe": [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
    "Transformatorska postaja": [1.0, 1.0, 1.0, 0.0, 0.0, 1.0],
    "Razgradnja in reciklaža": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
    "Baterijska oprema": [1.0, 1.0, 1.1, 1.3, 1.2, 1.0],
}

PV_SIZE_THRESHOLDS_KW = [5000.0, 1001.0, 700.0, 300.0, 100.0]
PV_BASE_PRICES_EUR_PER_KW = {
    "Moduli": 158.24175824175825,
    "Optimizatorji": 131.86813186813202,
    "Razsmerniki": 100.0,
    "Podkonstrukcija": 100.0,
    "AC + DC komponente": 70.0,
    "Montaža": 120.0,
    "Postopki in dokumentacija": 20.0,
}
PV_ROOF_FACTORS = {
    "Pločevinasta": {
        "Moduli": 1.0, "Optimizatorji": 1.0, "Razsmerniki": 1.0,
        "Podkonstrukcija": 1.0, "AC + DC komponente": 1.0,
        "Montaža": 1.0, "Postopki in dokumentacija": 1.0,
    },
    "Opečna": {
        "Moduli": 1.0, "Optimizatorji": 1.0, "Razsmerniki": 1.0,
        "Podkonstrukcija": 1.2, "AC + DC komponente": 1.03,
        "Montaža": 1.10, "Postopki in dokumentacija": 1.0,
    },
    "Ravna": {
        "Moduli": 1.0, "Optimizatorji": 1.0, "Razsmerniki": 1.0,
        "Podkonstrukcija": 1.3, "AC + DC komponente": 1.05,
        "Montaža": 1.15, "Postopki in dokumentacija": 1.0,
    },
    "Betonska": {
        "Moduli": 1.0, "Optimizatorji": 1.0, "Razsmerniki": 1.0,
        "Podkonstrukcija": 1.1, "AC + DC komponente": 1.02,
        "Montaža": 1.08, "Postopki in dokumentacija": 1.0,
    },
}
PV_POWER_FACTORS = {
    "Moduli": [0.95, 0.98, 1.0, 1.0, 1.0],
    "Optimizatorji": [0.95, 0.98, 1.0, 1.0, 1.0],
    "Razsmerniki": [0.90, 0.90, 0.90, 1.0, 1.0],
    "Podkonstrukcija": [1.0, 1.2, 1.3, 1.1, 1.1],
    "AC + DC komponente": [1.0, 1.03, 1.05, 1.02, 1.02],
    "Montaža": [0.85, 0.90, 0.95, 1.0, 1.08],
    "Postopki in dokumentacija": [0.85, 0.90, 0.95, 1.0, 1.0],
    "Transformatorska postaja": [3.0, 2.0, 1.0, 0.0, 0.0],
}


def _descending_threshold_index(value: float, thresholds: Sequence[float]) -> int:
    """Posnema Excel ``MATCH(vrednost; padajoči_pragovi; -1)``.

    Pri padajočem seznamu Excel izbere *najmanjši prag, ki je še večji ali
    enak iskani vrednosti*. Primer: pri pragovih ``400, 100, 50`` se za
    125 kW uporabi razred 400 kW, za 62,5 kW pa razred 100 kW. Za vrednosti
    pod najmanjšim pragom varno uporabimo zadnji razred, za vrednosti nad
    največjim pa prvi razred.
    """
    if not thresholds:
        raise ValueError("Seznam pragov ne sme biti prazen.")

    x = max(0.0, float(value))
    for idx in range(len(thresholds) - 1, -1, -1):
        if x <= float(thresholds[idx]) + 1e-12:
            return idx
    return 0


def calculate_excel_bhee_investment(power_kw: float, capacity_kwh: float) -> Dict[str, Any]:
    """Samodejna postavkovna ocena BHEE po zavihku Investicija."""
    power = max(0.0, float(power_kw))
    capacity = max(0.0, float(capacity_kwh))
    if power <= 1e-9 and capacity <= 1e-9:
        return {"total_without_vat": 0.0, "breakdown": {}}

    # Excelov model je 2-urni. Pri manjšem odstopanju uporabimo dejansko moč,
    # sicer konservativno večjo od vnesene moči in kapacitete/2.
    sizing_power = max(power, capacity / 2.0)
    idx = _descending_threshold_index(sizing_power, BHEE_SIZE_THRESHOLDS_KW)
    factor = lambda name: float(BHEE_FACTOR_TABLE[name][idx])

    breakdown = {
        "Priklop na merilno mesto": factor("Priklop na merilno mesto")
        * ((10000.0 + (30000.0 if sizing_power < 200.0 else 0.0)) / 1000.0)
        * sizing_power,
        "Montaža, zagon in priklop": factor("Montaža, zagon in priklop")
        * ((56875.0 + 500.0 + 1000.0) / 1000.0) * sizing_power,
        "Požarna varnost": factor("Požarna varnost") * 8.0 * sizing_power,
        "Pravica gradnje": 10000.0 if sizing_power > 1000.0 else 0.0,
        "Krmilni sistem": factor("Krmilni sistem") * 7.5 * sizing_power,
        "Projektna dokumentacija": 12000.0 + 3000.0
        + (factor("Projektna dokumentacija") * 12000.0 if sizing_power > 2000.0 else 0.0),
        "Gradbena dela": factor("Gradbena dela") * 3.0 * sizing_power,
        "Nadzor izvedbe": factor("Nadzor izvedbe") * 4.0 * sizing_power,
        "Transformatorska postaja": factor("Transformatorska postaja") * 35.0 * sizing_power,
        # V Excelu postavka obstaja, vendar je uporabljena vrednost 0.
        "Razgradnja in reciklaža": 0.0,
        "Baterijska oprema": factor("Baterijska oprema") * 260.0 * sizing_power,
    }
    total = float(sum(max(0.0, v) for v in breakdown.values()))
    return {"total_without_vat": total, "breakdown": breakdown}


def calculate_excel_pv_investment(
    power_kw: float,
    roof_type: str = "Pločevinasta",
    include_optimizers: bool = True,
    contingency_percent: float = 5.0,
    general_cost_percent: float = 2.0,
    transformer_threshold_kw: float = 5000.0,
    transformer_cost_eur: float = 35000.0,
) -> Dict[str, Any]:
    """Samodejna postavkovna ocena nove/dodatne SE po zavihku Investicija."""
    power = max(0.0, float(power_kw))
    if power <= 1e-9:
        return {"total_without_vat": 0.0, "breakdown": {}}

    roof = roof_type if roof_type in PV_ROOF_FACTORS else "Pločevinasta"
    idx = _descending_threshold_index(power, PV_SIZE_THRESHOLDS_KW)
    breakdown: Dict[str, float] = {}
    for name, base_price in PV_BASE_PRICES_EUR_PER_KW.items():
        if name == "Optimizatorji" and not include_optimizers:
            breakdown[name] = 0.0
            continue
        roof_factor = PV_ROOF_FACTORS[roof][name]
        power_factor = PV_POWER_FACTORS[name][idx]
        breakdown[name] = power * base_price * roof_factor * power_factor

    transformer_base = transformer_cost_eur if power >= transformer_threshold_kw else 0.0
    breakdown["Transformatorska postaja"] = (
        transformer_base * PV_POWER_FACTORS["Transformatorska postaja"][idx]
    )
    subtotal_before_general = sum(breakdown.values())
    breakdown["Splošni stroški"] = subtotal_before_general * max(0.0, general_cost_percent) / 100.0
    subtotal = sum(breakdown.values())
    breakdown["Nepredvidena dela"] = subtotal * max(0.0, contingency_percent) / 100.0
    total = float(sum(breakdown.values()))
    return {"total_without_vat": total, "breakdown": breakdown}


def apply_vat_to_investment(
    amount_without_vat: float,
    vat_rate_percent: float,
    deductible_vat_percent: float,
) -> Dict[str, float]:
    base = max(0.0, float(amount_without_vat))
    vat_rate = max(0.0, float(vat_rate_percent)) / 100.0
    deductible_share = min(1.0, max(0.0, float(deductible_vat_percent)) / 100.0)
    vat_total = base * vat_rate
    vat_deductible = vat_total * deductible_share
    vat_nondeductible = vat_total - vat_deductible
    return {
        "without_vat": base,
        "vat_total": vat_total,
        "vat_deductible": vat_deductible,
        "vat_nondeductible": vat_nondeductible,
        "economic_cost": base + vat_nondeductible,
        "invoice_total": base + vat_total,
    }

# -----------------------------------------------------------------------------
# Search planning for 2-hour BHEE at a selected PV size
# -----------------------------------------------------------------------------

def build_power_candidates(
    max_power_kw: float,
    step_kw: float = 20.0,
    min_power_kw: float = 0.0,
) -> List[float]:
    max_power_kw = max(0.0, float(max_power_kw))
    min_power_kw = max(0.0, float(min_power_kw))
    step_kw = max(1.0, float(step_kw))

    if max_power_kw < min_power_kw:
        raise ValueError("Zgornja meja moči ne sme biti manjša od spodnje meje.")

    values = [round(min_power_kw, 6)]

    current = math.ceil(min_power_kw / step_kw) * step_kw
    while current < max_power_kw - 1e-9:
        if current >= min_power_kw - 1e-9:
            values.append(round(current, 6))
        current += step_kw

    values.append(round(max_power_kw, 6))
    return sorted(set(values))


def _unique_points(points: Iterable[Point]) -> List[Point]:
    unique: List[Point] = []
    seen = set()

    for point in points:
        key = point_key(point)
        if key not in seen:
            unique.append(point)
            seen.add(key)

    return unique


def build_battery_search_plan(
    project_se_kw: float,
    max_bhee_power_kw: float,
    step_kw: float = 5.0,
    durations_h: Sequence[float] = (2.0,),
    existing_bhee_power_kw: float = 0.0,
    existing_bhee_capacity_kwh: float = 0.0,
    min_additional_bhee_power_kw: float = 0.0,
) -> SearchPlan:
    """
    Pripravi vse BHEE kandidate pri vnaprej določeni moči SE.

    Iskanje je izčrpno in uporablja dogovorjeno fiksno mrežo:
    - primerjalna osnova brez nove BHEE oziroma obstoječa BHEE brez širitve,
    - nove rešitve se začnejo pri praktični spodnji meji dodatne moči,
    - vse moči do uporabniško določene zgornje meje v koraku 5 kW,
    - samo 2-urna BHEE.
    """
    project_se_kw = max(0.0, float(project_se_kw))
    existing_power = max(0.0, float(existing_bhee_power_kw))
    existing_capacity = max(0.0, float(existing_bhee_capacity_kwh))
    min_additional_power = max(0.0, float(min_additional_bhee_power_kw))
    min_total_candidate_power = existing_power + min_additional_power

    # Parameter durations_h ostaja v podpisu funkcije zaradi združljivosti
    # s starejšimi klici, vendar je iskalni prostor namensko in strogo
    # omejen samo na 2-urne BHEE. Tako morebiten star klic z (2, 4) ne more
    # ponovno vključiti 4-urnih kandidatov.
    clean_durations = [2.0]

    powers = build_power_candidates(
        max_power_kw=max_bhee_power_kw,
        step_kw=step_kw,
        min_power_kw=min_total_candidate_power,
    )

    points: List[Point] = []
    points.append((project_se_kw, existing_power, existing_capacity))

    for power_kw in powers:
        if power_kw <= 0:
            continue

        for duration_h in clean_durations:
            capacity_kwh = existing_capacity + (power_kw - existing_power) * duration_h

            if power_kw + 1e-9 < existing_power:
                continue
            if capacity_kwh + 1e-9 < existing_capacity:
                continue

            points.append(
                (
                    project_se_kw,
                    float(power_kw),
                    float(capacity_kwh),
                )
            )

    points = _unique_points(points)

    return SearchPlan(
        mode="exact",
        fixed_project_se_kw=project_se_kw,
        full_bhee_kw_candidates=powers,
        durations_h=clean_durations,
        initial_points=points,
        total_exact_points=len(points),
        max_bhee_power_kw=max(0.0, float(max_bhee_power_kw)),
        coarse_step_kw=max(1.0, float(step_kw)),
    )


def build_battery_local_refinement_points(
    results_df: pd.DataFrame,
    plan: SearchPlan,
    evaluated_keys: Iterable[Tuple[float, float, float]],
    fine_step_kw: float = 5.0,
    local_radius_kw: Optional[float] = None,
    top_n: int = 4,
) -> List[Point]:
    """
    Pripravi morebitno lokalno mrežo okoli najboljših rešitev.

    Ločljivost ostane 5 kW, dovoljeno trajanje pa ostane samo 2 h.
    V trenutni aplikaciji se uporablja že izčrpno iskanje, zato dodatno lokalno
    iskanje praviloma ni potrebno.
    """
    if results_df is None or results_df.empty:
        return []

    fine_step_kw = max(1.0, float(fine_step_kw))
    radius = (
        max(fine_step_kw, float(local_radius_kw))
        if local_radius_kw is not None
        else max(fine_step_kw, float(plan.coarse_step_kw))
    )

    candidates = []

    technical_col = "Tehnični letni prihranek BHEE (€)"
    if technical_col in results_df.columns:
        technical = results_df.copy()
        technical[technical_col] = pd.to_numeric(
            technical[technical_col], errors="coerce"
        ).fillna(float("-inf"))
        candidates.append(
            technical.sort_values(technical_col, ascending=False).head(top_n)
        )

    if "Vračilna doba (let)" in results_df.columns:
        economic = results_df.copy()
        economic["_payback"] = pd.to_numeric(
            economic["Vračilna doba (let)"], errors="coerce"
        )
        economic = economic.loc[
            economic["_payback"].notna() & (economic["_payback"] > 0)
        ].sort_values("_payback", ascending=True).head(top_n)
        if not economic.empty:
            candidates.append(economic)

    if not candidates:
        candidates = [results_df.head(top_n)]

    seed_df = pd.concat(candidates, ignore_index=True).drop_duplicates(
        subset=[
            "Optimalna skupna BHEE moč (kW)",
            "Optimalna skupna BHEE kapaciteta (kWh)",
        ]
    )

    evaluated = set(evaluated_keys)
    points: List[Point] = []

    for _, row in seed_df.iterrows():
        center_power = to_number(
            row.get("Optimalna skupna BHEE moč (kW)", 0.0)
        )
        center_capacity = to_number(
            row.get("Optimalna skupna BHEE kapaciteta (kWh)", 0.0)
        )

        # Tudi morebitno lokalno iskanje je omejeno izključno na
        # dogovorjeni 2-urni konfiguraciji.
        durations = [2.0]

        low = max(0.0, center_power - radius)
        high = min(plan.max_bhee_power_kw, center_power + radius)

        start = math.floor(low / fine_step_kw) * fine_step_kw
        power = max(0.0, start)

        while power <= high + 1e-9:
            if power <= 1e-9:
                point = (plan.fixed_project_se_kw, 0.0, 0.0)
                if point_key(point) not in evaluated:
                    points.append(point)
            else:
                for duration in durations:
                    point = (
                        plan.fixed_project_se_kw,
                        round(float(power), 6),
                        round(float(power) * float(duration), 6),
                    )
                    if point_key(point) not in evaluated:
                        points.append(point)
            power += fine_step_kw

    return _unique_points(points)


def point_key(point: Point) -> Tuple[float, float, float]:
    return (
        round(float(point[0]), 6),
        round(float(point[1]), 6),
        round(float(point[2]), 6),
    )


def make_battery_candidate_args(
    base_args: Dict[str, Any],
    point: Point,
) -> Tuple[Dict[str, Any], float]:
    """
    Pripravi argumente za eno BHEE kombinacijo.

    ``point[0]`` predstavlja moč nove oziroma dodatne SE. Skupna SE kandidata
    je obstoječa SE plus ta moč, faktor proizvodnega profila pa se za vsak
    kandidat izračuna glede na referenčno moč naloženega SE-profila.
    """
    project_se_kw, total_bhee_kw, total_bhee_kwh = point

    candidate_args = dict(base_args)
    candidate_args["moc_baterije"] = max(0.0, float(total_bhee_kw))
    candidate_args["velikost_baterije"] = max(0.0, float(total_bhee_kwh))

    existing_bhee_kw = max(
        0.0,
        to_number(base_args.get("existing_bhee_power_kw", 0.0)),
    )
    existing_bhee_kwh = max(
        0.0,
        to_number(base_args.get("existing_bhee_capacity_kwh", 0.0)),
    )

    candidate_args["project_se_kw"] = max(0.0, float(project_se_kw))
    candidate_args["additional_bhee_power_kw"] = max(
        0.0,
        float(total_bhee_kw) - existing_bhee_kw,
    )
    candidate_args["additional_bhee_capacity_kwh"] = max(
        0.0,
        float(total_bhee_kwh) - existing_bhee_kwh,
    )

    existing_se_kw = max(0.0, to_number(base_args.get("existing_se_kw", 0.0)))
    target_total_se_kw = existing_se_kw + max(0.0, float(project_se_kw))
    candidate_args["velikost_se"] = target_total_se_kw
    candidate_args["target_total_se_kw"] = target_total_se_kw

    reference_se_kw = max(0.0, to_number(base_args.get("reference_se_kw", 0.0)))
    if reference_se_kw > 1e-9:
        se_scale_factor = target_total_se_kw / reference_se_kw
    elif target_total_se_kw <= 1e-9:
        se_scale_factor = 1.0
    else:
        se_scale_factor = 0.0

    candidate_args["target_se_scale_factor"] = se_scale_factor
    return candidate_args, se_scale_factor


# -----------------------------------------------------------------------------
# Data extraction helpers
# -----------------------------------------------------------------------------

def find_column_by_tokens(df: pd.DataFrame, tokens: Sequence[str]) -> Optional[str]:
    if df is None or df.empty:
        return None

    lowered_tokens = [str(token).lower() for token in tokens]

    for col in df.columns:
        col_text = str(col).lower()
        if all(token in col_text for token in lowered_tokens):
            return col

    return None


def get_total_from_power_table(power_table: pd.DataFrame, column_tokens: Sequence[str]) -> float:
    if power_table is None or power_table.empty:
        return 0.0

    col = find_column_by_tokens(power_table, column_tokens)
    if col is None:
        return 0.0

    first_col = power_table.columns[0]

    try:
        labels = power_table[first_col].astype(str).str.lower().str.strip()
        total_row = power_table.loc[labels.isin(["skupno", "total"])]
        if not total_row.empty:
            return to_number(total_row.iloc[0][col])
    except Exception:
        pass

    try:
        return to_number(power_table.iloc[-1][col])
    except Exception:
        return 0.0


def sum_first_existing_column(df: pd.DataFrame, candidates: Sequence[str]) -> float:
    if df is None or df.empty:
        return 0.0

    for col in candidates:
        if col in df.columns:
            return float(pd.to_numeric(df[col], errors="coerce").fillna(0.0).sum())

    return 0.0


def numeric_series_from_first_existing(df: pd.DataFrame, candidates: Sequence[str]) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)

    for col in candidates:
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce").fillna(0.0)

    return pd.Series(0.0, index=df.index, dtype=float)


def get_scenario_result_key(scenario_key: str) -> str:
    if scenario_key == "fixed":
        return "Omrežnina fiksni cenik"
    if scenario_key == "dynamic":
        return "Omrežnina dinamični cenik"
    if scenario_key == "hse":
        return "Omrežnina HSE_net_metering"
    raise ValueError(f"Neznan scenarij: {scenario_key}")


def get_scenario_dataframe(simulation_bundle: Dict[str, Any], scenario_key: str) -> pd.DataFrame:
    if scenario_key == "fixed":
        return simulation_bundle["fixed_data"]
    if scenario_key == "dynamic":
        return simulation_bundle["dynamic_data"]
    if scenario_key == "hse":
        return simulation_bundle["HSE_data"]
    raise ValueError(f"Neznan scenarij: {scenario_key}")


# -----------------------------------------------------------------------------
# Cost logic
# -----------------------------------------------------------------------------

def _timestamp_series(df: pd.DataFrame) -> Optional[pd.Series]:
    for col in ["Časovna značka", "Casovna znacka", "Timestamp", "DateTime", "Datum"]:
        if col in df.columns:
            return pd.to_datetime(df[col], errors="coerce", dayfirst=True)
    return None


def _tariff_series(df: pd.DataFrame) -> pd.Series:
    for col in ["tariff", "Tarifa", "TARIFA"]:
        if col in df.columns:
            return df[col].astype(str).str.upper().str.strip()
    timestamps = _timestamp_series(df)
    if timestamps is None:
        return pd.Series("ET", index=df.index, dtype=object)
    # Enaka delitev kot v DataProcessor.add_tariff_column(), vključno s
    # slovenskimi prazniki in velikonočnim ponedeljkom.
    fixed_holidays = {
        "01-01", "02-01", "08-02", "27-04", "01-05", "02-05",
        "25-06", "15-08", "31-10", "01-11", "25-12", "26-12",
    }
    holiday = timestamps.dt.strftime("%d-%m").isin(fixed_holidays)
    valid_years = timestamps.dt.year.dropna().astype(int).unique()
    easter_mondays = {easter(int(year)) + timedelta(days=1) for year in valid_years}
    holiday = holiday | timestamps.dt.date.isin(easter_mondays)
    weekday = (timestamps.dt.dayofweek < 5) & ~holiday
    minute_of_day = timestamps.dt.hour * 60 + timestamps.dt.minute

    # Merilni profili Moj Elektro praviloma označujejo konec 15-minutnega
    # intervala. Zato so delavniški intervali z oznakami 06:15–22:00 VT,
    # preostali intervali, vikendi in prazniki pa MT.
    tariff = pd.Series("MT", index=df.index, dtype=object)
    tariff.loc[
        weekday & (minute_of_day > 6 * 60) & (minute_of_day <= 22 * 60)
    ] = "VT"
    return tariff


def _with_spot_prices(
    df: pd.DataFrame,
    spot_price_reference: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    if SPOT_PRICE_COLUMN in df.columns:
        return df
    if spot_price_reference is None or spot_price_reference.empty:
        raise ValueError(
            "Za ovrednotenje trenutnega stanja manjkajo intervalne SPOT cene."
        )
    if SPOT_PRICE_COLUMN not in spot_price_reference.columns:
        raise ValueError(
            f"Referenčni profil nima stolpca '{SPOT_PRICE_COLUMN}'."
        )

    timestamp_column = next(
        (
            col for col in ["Časovna značka", "Casovna znacka", "Timestamp", "DateTime", "Datum"]
            if col in spot_price_reference.columns
        ),
        None,
    )
    if timestamp_column is None:
        raise ValueError("Referenčni profil SPOT cen nima časovnih značk.")

    prices = pd.Series(
        pd.to_numeric(
            spot_price_reference[SPOT_PRICE_COLUMN], errors="coerce"
        ).to_numpy(dtype=float),
        index=pd.to_datetime(
            spot_price_reference[timestamp_column], errors="coerce"
        ) - pd.Timedelta(minutes=15),
        name=SPOT_PRICE_COLUMN,
    )
    return attach_spot_price_column(df, prices)


def _contract_energy_cost(
    df: pd.DataFrame,
    import_series: pd.Series,
    export_series: pd.Series,
    simulation_args: Dict[str, Any],
    spot_price_reference: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    priced_df = _with_spot_prices(
        df,
        spot_price_reference,
    )

    contract = get_energy_contract(simulation_args)

    interval_costs = calculate_contract_interval_costs(
        dataframe=priced_df,
        import_energy=import_series,
        export_energy=export_series,
        contract=contract,
    )

    purchase_cost = float(
        interval_costs["Strošek prevzema [€]"].sum()
    )
    export_revenue = float(
        interval_costs["Prihodek oddaje [€]"].sum()
    )

    return {
        "purchase_cost": purchase_cost,
        "export_revenue": export_revenue,
        "net_energy_cost": purchase_cost - export_revenue,
        "contract_interval_costs": interval_costs,
    }


def _find_table_column_by_tokens(df: pd.DataFrame, tokens: Sequence[str]) -> Optional[str]:
    lowered = [str(token).lower() for token in tokens]
    for col in df.columns:
        text = str(col).lower()
        if all(token in text for token in lowered):
            return str(col)
    return None


def _extract_agreed_powers_from_table(power_table: pd.DataFrame) -> List[float]:
    block_col = _find_table_column_by_tokens(power_table, ["blok"])
    power_col = _find_table_column_by_tokens(power_table, ["dogovorj", "mo"])
    if block_col is None or power_col is None:
        raise ValueError(
            "V omrežninski tabeli ne najdem stolpcev za časovni blok in dogovorjeno moč."
        )

    block_values = (
        power_table[block_col]
        .astype(str)
        .str.strip()
        .str.replace(".0", "", regex=False)
    )
    powers: List[float] = []
    for block in ["1", "2", "3", "4", "5"]:
        row = power_table.loc[block_values == block]
        if row.empty:
            raise ValueError(f"V omrežninski tabeli manjka časovni blok {block}.")
        powers.append(to_number(row.iloc[0][power_col]))
    return powers


def _prepare_network_optimization_source(
    source_df: pd.DataFrame,
    scenario_key: str,
) -> Tuple[pd.DataFrame, str]:
    df = source_df.copy()

    if scenario_key == "current":
        if "Energija A+" not in df.columns:
            raise KeyError("Trenutni profil nima stolpca 'Energija A+'.")
        return df, "Energija A+"

    if scenario_key == "hse":
        for candidate in ["Total Energija A+", "Simulacija Energija A+", "Energija A+"]:
            if candidate in df.columns:
                return df, candidate
        raise KeyError("Net-Met profil nima stolpca prevzete energije.")

    if scenario_key == "fixed":
        if "Total Energija A+" not in df.columns:
            simulation = pd.to_numeric(
                df.get("Simulacija Energija A+", 0.0), errors="coerce"
            ).fillna(0.0)
            covered = pd.to_numeric(
                df.get("Covered by Battery", 0.0), errors="coerce"
            ).fillna(0.0)
            df["Total Energija A+"] = (simulation - covered).clip(lower=0.0)
        return df, "Total Energija A+"

    if scenario_key == "dynamic":
        if "Total Energija A+" not in df.columns:
            simulation = pd.to_numeric(
                df.get("Simulacija Energija A+", 0.0), errors="coerce"
            ).fillna(0.0)
            charged = pd.to_numeric(
                df.get("Charged from Grid", 0.0), errors="coerce"
            ).fillna(0.0)
            discharged = pd.to_numeric(
                df.get("Discharged to Consumption", 0.0), errors="coerce"
            ).fillna(0.0)
            df["Total Energija A+"] = (
                simulation + charged - discharged
            ).clip(lower=0.0)
        return df, "Total Energija A+"

    raise ValueError(f"Neznan scenarij omrežninske optimizacije: {scenario_key}")


def calculate_automatic_network_optimization(
    source_df: pd.DataFrame,
    scenario_key: str,
    pre_optimization_table: pd.DataFrame,
) -> Dict[str, Any]:
    """Samodejno optimizira dogovorjene moči za podani 15-minutni profil.

    Tabela pred optimizacijo ostane informativna. V ekonomiki se uporablja
    skupni strošek iz optimizirane tabele.
    """
    before_cost = get_total_from_power_table(
        pre_optimization_table, ["skupni", "stro"]
    )
    source, energy_column = _prepare_network_optimization_source(
        source_df, scenario_key
    )
    agreed_powers = _extract_agreed_powers_from_table(pre_optimization_table)
    optimized_table = build_ken_optimized_power_table(
        source,
        energy_column,
        agreed_powers,
        coarse_step=20.0,
        fine_step=1.0,
        reserve_factor=1.0,
    )
    after_cost = get_total_from_power_table(
        optimized_table, ["skupni", "stro"]
    )
    return {
        "before_table": pre_optimization_table,
        "after_table": optimized_table,
        "before_cost": before_cost,
        "after_cost": after_cost,
        "saving": before_cost - after_cost,
        "agreed_powers_before": agreed_powers,
        "agreed_powers_after": _extract_agreed_powers_from_table(optimized_table),
    }


def calculate_baseline_cost(
    profile_df: pd.DataFrame,
    current_power_table: pd.DataFrame,
    simulation_args: Dict[str, Any],
    spot_price_reference: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Trenutno stanje in brezplačna optimizacija dogovorjenih moči.

    Za ekonomiko investicije se kot poštena primerjalna osnova uporablja
    trenutno stanje *po* optimizaciji dogovorjenih moči. Današnji račun pred
    optimizacijo ostane ločeno prikazan, da stranka vidi oba učinka.
    """
    network_optimization = calculate_automatic_network_optimization(
        profile_df,
        "current",
        current_power_table,
    )
    network_before = float(network_optimization["before_cost"])
    network_after = float(network_optimization["after_cost"])

    import_series = numeric_series_from_first_existing(profile_df, ["Energija A+"])
    export_series = numeric_series_from_first_existing(profile_df, ["Energija A-"])
    pricing = _contract_energy_cost(
        profile_df,
        import_series,
        export_series,
        simulation_args,
        spot_price_reference=spot_price_reference,
    )
    grid_energy_cost = float(pricing["net_energy_cost"])
    ppa = calculate_existing_se_ppa_cost(simulation_args)
    ppa_cost = float(ppa["cost_eur"])
    energy_cost = grid_energy_cost + ppa_cost
    today_total = network_before + energy_cost
    optimized_total = network_after + energy_cost
    network_only_saving = today_total - optimized_total

    return {
        # Združljivost z obstoječimi ekonomskimi formulami: ta polja pomenijo
        # pošteno izhodišče po brezplačni optimizaciji dogovorjenih moči.
        "Omrežnina pred investicijo (€)": network_after,
        "Strošek energije pred investicijo (€)": energy_cost,
        "Neto strošek omrežne energije pred investicijo (€)": grid_energy_cost,
        "Strošek PPA obstoječe SE pred investicijo (€)": ppa_cost,
        "PPA proizvodnja obstoječe SE (kWh)": ppa["generation_kwh"],
        "PPA cena obstoječe SE (EUR/MWh)": ppa["price_eur_mwh"],
        "Letni strošek pred investicijo (€)": optimized_total,
        # Jasna razčlenitev za prikaz stranki.
        "Omrežnina danes pred optimizacijo (€)": network_before,
        "Omrežnina po optimizaciji brez investicije (€)": network_after,
        "Prihranek samo z optimizacijo dogovorjenih moči (€)": network_only_saving,
        "Letni strošek danes pred optimizacijo (€)": today_total,
        "Letni strošek po optimizaciji brez investicije (€)": optimized_total,
        "Omrežninska tabela danes pred optimizacijo": network_optimization["before_table"],
        "Omrežninska tabela po optimizaciji brez investicije": network_optimization["after_table"],
        "Dogovorjene moči danes (kW)": network_optimization["agreed_powers_before"],
        "Optimalne dogovorjene moči brez investicije (kW)": network_optimization["agreed_powers_after"],
        "Strošek prevzete energije pred investicijo (€)": pricing["purchase_cost"],
        "Prihodek od oddaje pred investicijo (€)": pricing["export_revenue"],
        "Prevzem pred investicijo (kWh)": float(import_series.sum()),
        "Oddaja pred investicijo (kWh)": float(export_series.sum()),
    }


def calculate_scenario_energy_cost(
    scenario_df: pd.DataFrame,
    scenario_key: str,
    simulation_args: Dict[str, Any],
) -> Dict[str, float]:
    import_series = numeric_series_from_first_existing(
        scenario_df,
        ["Total Energija A+", "From Grid", "Simulacija Energija A+"],
    )
    export_series = numeric_series_from_first_existing(
        scenario_df,
        ["Total Energija A-", "To Grid", "Simulacija Energija A-"],
    )
    import_kwh = float(import_series.sum())
    export_kwh = float(export_series.sum())

    if scenario_key == "dynamic" and {
        "Strošek prevzema po BSP [€]", "Prihodek oddaje po BSP [€]"
    }.issubset(scenario_df.columns):
        purchase_cost = float(pd.to_numeric(
            scenario_df["Strošek prevzema po BSP [€]"], errors="coerce"
        ).fillna(0.0).sum())
        export_revenue = float(pd.to_numeric(
            scenario_df["Prihodek oddaje po BSP [€]"], errors="coerce"
        ).fillna(0.0).sum())
    else:
        pricing = _contract_energy_cost(
            scenario_df,
            import_series,
            export_series,
            simulation_args,
        )
        purchase_cost = pricing["purchase_cost"]
        export_revenue = pricing["export_revenue"]
    grid_net_energy_cost = purchase_cost - export_revenue
    ppa = calculate_existing_se_ppa_cost(simulation_args)
    ppa_cost = float(ppa["cost_eur"])

    return {
        "Prevzem iz omrežja (kWh)": import_kwh,
        "Oddaja v omrežje (kWh)": export_kwh,
        "Strošek dobavljene energije (€)": purchase_cost,
        "Prihodek od oddaje energije (€)": export_revenue,
        "Neto strošek omrežne energije (€)": grid_net_energy_cost,
        "Strošek PPA obstoječe SE (€)": ppa_cost,
        "PPA proizvodnja obstoječe SE (kWh)": ppa["generation_kwh"],
        "PPA cena obstoječe SE (EUR/MWh)": ppa["price_eur_mwh"],
        "Neto strošek energije (€)": grid_net_energy_cost + ppa_cost,
    }

def calculate_battery_throughput(scenario_df: pd.DataFrame) -> float:
    """Letni energijski pretok v baterijo v kWh.

    Dynamic ima lastna stolpca ``Charged from Grid`` in ``Charged from Solar``.
    Ta morata imeti prednost pred morebitnim podedovanim ``To Battery`` iz
    predprocesiranja, sicer lahko cikle pomotoma izračunamo iz drugega režima.
    Fixed/HSE uporabljata ``To Battery`` oziroma starejša Grid/Solar stolpca.
    """
    has_dynamic_charge_columns = any(
        column in scenario_df.columns
        for column in ("Charged from Grid", "Charged from Solar")
    )
    if has_dynamic_charge_columns:
        solar = sum_first_existing_column(scenario_df, ["Charged from Solar"])
        grid = sum_first_existing_column(scenario_df, ["Charged from Grid"])
        return solar + grid

    to_battery = sum_first_existing_column(scenario_df, ["To Battery"])
    if to_battery > 0:
        return to_battery

    solar = sum_first_existing_column(scenario_df, ["Solar To Battery"])
    grid = sum_first_existing_column(scenario_df, ["Grid To Battery"])
    return solar + grid


def choose_dynamic_diagnostic_battery_baseline(
    existing_bhee_kw: float,
    existing_bhee_kwh: float,
    *,
    no_new_bhee: bool,
    reconstruct_existing_bhee: bool,
) -> Tuple[float, float]:
    """Izbere baterijsko osnovo za strokovno Dynamic kontrolo.

    Če obstoječa BHEE v zgodovinskem profilu ni obratovala in ne dodajamo nove
    baterije, je kontrolna osnova 0/0. V vseh drugih primerih kontrola ohrani
    obstoječo BHEE in izolira le dodatni del oziroma spremembo upravljanja.
    """
    existing_kw = max(0.0, float(existing_bhee_kw))
    existing_kwh = max(0.0, float(existing_bhee_kwh))
    historical_bhee_inactive = (
        existing_kw > 1e-9
        and existing_kwh > 1e-9
        and bool(no_new_bhee)
        and not bool(reconstruct_existing_bhee)
    )
    if historical_bhee_inactive:
        return 0.0, 0.0
    return existing_kw, existing_kwh


def calculate_battery_life_from_cycles(
    total_bhee_kwh: float,
    annual_throughput_kwh: float,
    working_range: float,
    full_cycles_lifetime: float,
    calendar_life_years: float,
) -> Tuple[float, float, float]:
    """Vrne (cikli/leto, življenjska doba po ciklih, efektivna doba).

    Efektivna doba je vedno minimum koledarske in ciklične omejitve tudi za
    že obstoječo BHEE. To je tehnični kazalnik in ni vezan na to, ali je v
    scenariju prisotna nova investicija.
    """
    capacity = max(0.0, float(total_bhee_kwh))
    usable_capacity = capacity * max(0.0, min(1.0, float(working_range)))
    annual_throughput = max(0.0, float(annual_throughput_kwh))
    cycles_per_year = (
        annual_throughput / usable_capacity if usable_capacity > 1e-9 else 0.0
    )

    full_cycles = max(1.0, float(full_cycles_lifetime))
    calendar_life = max(1.0, float(calendar_life_years))
    cycle_life_years = (
        full_cycles / cycles_per_year
        if cycles_per_year > 1e-9
        else float("inf")
    )
    effective_life = (
        min(calendar_life, cycle_life_years)
        if capacity > 1e-9
        else calendar_life
    )
    return cycles_per_year, cycle_life_years, effective_life


def calculate_investment(
    se_kw: float,
    bhee_kw: float,
    bhee_kwh: float,
    pv_price_per_kw: float = 0.0,
    bhee_fixed_cost_eur: float = 0.0,
    bhee_price_per_kw: float = 0.0,
    bhee_price_per_kwh: float = 0.0,
    include_subsidy: bool = False,
    subsidy_se_per_kw: float = 0.0,
    subsidy_bhee_per_kwh: float = 0.0,
    subsidy_max_percent: float = 0.0,
    de_minimis_remaining: float = 0.0,
    subsidy_program: str = "SE + BHEE",
    subsidy_reference_se_kw: Optional[float] = None,
    subsidy_inverter_power_kw: Optional[float] = None,
    max_subsidized_se_kw: float = 1000.0,
    min_bhee_kwh_per_se_kw: float = 0.5,
    max_bhee_kwh_per_inverter_kw: float = 2.0,
    investment_model: str = "excel_automatic",
    roof_type: str = "Pločevinasta",
    include_pv_optimizers: bool = True,
    pv_contingency_percent: float = 5.0,
    pv_general_cost_percent: float = 2.0,
    vat_rate_percent: float = 22.0,
    deductible_vat_percent: float = 100.0,
    commercial_margin_eur: float = 0.0,
) -> Dict[str, Any]:
    """
    Investicijo nove/dodatne SE in BHEE samodejno oceni po postavkah iz
    zavihka ``Investicija``. Stari linearni parametri ostanejo samo kot
    rezervna združljivostna možnost ``legacy_linear``.

    DDV se vedno izračuna. V ekonomsko investicijo se vključi samo neodbitni
    del DDV, zato poslovni uporabnik s 100 % odbitkom ne dobi umetno višje
    investicije.
    """
    se_kw = max(0.0, float(se_kw))
    bhee_kw = max(0.0, float(bhee_kw))
    bhee_kwh = max(0.0, float(bhee_kwh))
    model = str(investment_model or "excel_automatic").strip().lower()

    if model == "legacy_linear":
        pv_without_vat = se_kw * max(0.0, pv_price_per_kw)
        bhee_without_vat = 0.0
        if bhee_kw > 1e-9 or bhee_kwh > 1e-9:
            bhee_without_vat = (
                max(0.0, bhee_fixed_cost_eur)
                + bhee_kw * max(0.0, bhee_price_per_kw)
                + bhee_kwh * max(0.0, bhee_price_per_kwh)
            )
        pv_breakdown = {"Poenostavljena ocena SE": pv_without_vat} if pv_without_vat else {}
        bhee_breakdown = {"Poenostavljena ocena BHEE": bhee_without_vat} if bhee_without_vat else {}
    else:
        pv_model = calculate_excel_pv_investment(
            se_kw,
            roof_type=roof_type,
            include_optimizers=include_pv_optimizers,
            contingency_percent=pv_contingency_percent,
            general_cost_percent=pv_general_cost_percent,
        )
        bhee_model = calculate_excel_bhee_investment(bhee_kw, bhee_kwh)
        pv_without_vat = pv_model["total_without_vat"]
        bhee_without_vat = bhee_model["total_without_vat"]
        pv_breakdown = pv_model["breakdown"]
        bhee_breakdown = bhee_model["breakdown"]

    # Komercialna marža je skupni znesek in se pri razčlenitvi pripiše BHEE,
    # kadar je ta del investicije prisoten, sicer SE.
    margin = max(0.0, float(commercial_margin_eur))
    if margin > 0:
        if bhee_without_vat > 0:
            bhee_without_vat += margin
            bhee_breakdown = dict(bhee_breakdown)
            bhee_breakdown["Komercialna marža"] = margin
        else:
            pv_without_vat += margin
            pv_breakdown = dict(pv_breakdown)
            pv_breakdown["Komercialna marža"] = margin

    pv_vat = apply_vat_to_investment(
        pv_without_vat, vat_rate_percent, deductible_vat_percent
    )
    bhee_vat = apply_vat_to_investment(
        bhee_without_vat, vat_rate_percent, deductible_vat_percent
    )

    investment_before_subsidy = pv_vat["economic_cost"] + bhee_vat["economic_cost"]
    invoice_total = pv_vat["invoice_total"] + bhee_vat["invoice_total"]

    eligible_se_kw = 0.0
    eligible_bhee_kwh = 0.0
    raw_subsidy_pv = 0.0
    raw_subsidy_bhee = 0.0
    subsidy = 0.0

    if include_subsidy and investment_before_subsidy > 0:
        program = str(subsidy_program or "").strip()
        reference_se_kw = max(
            0.0,
            float(se_kw if subsidy_reference_se_kw is None else subsidy_reference_se_kw),
        )
        inverter_kw = max(
            0.0,
            float(reference_se_kw if subsidy_inverter_power_kw is None else subsidy_inverter_power_kw),
        )

        if program == "Samostojni baterijski sistem":
            eligible_bhee_kwh = bhee_kwh
        elif program == "SE + BHEE":
            eligible_se_kw = min(se_kw, max(0.0, float(max_subsidized_se_kw)))
            minimum_required_bhee = reference_se_kw * max(0.0, float(min_bhee_kwh_per_se_kw))
            maximum_eligible_bhee = (
                min(reference_se_kw, inverter_kw)
                * max(0.0, float(max_bhee_kwh_per_inverter_kw))
            )
            if reference_se_kw > 0.0 and inverter_kw > 0.0 and bhee_kwh + 1e-9 >= minimum_required_bhee:
                eligible_bhee_kwh = min(bhee_kwh, maximum_eligible_bhee)
        else:
            eligible_se_kw = se_kw
            eligible_bhee_kwh = bhee_kwh

        # Subsidise only newly purchased assets in this candidate.
        # Existing batteries do not create eligibility for a new battery grant.
        if bhee_kw <= 1e-9 or bhee_kwh <= 1e-9:
            eligible_bhee_kwh = 0.0
        if se_kw <= 1e-9:
            eligible_se_kw = 0.0

        raw_subsidy_pv = eligible_se_kw * max(0.0, float(subsidy_se_per_kw))
        raw_subsidy_bhee = eligible_bhee_kwh * max(0.0, float(subsidy_bhee_per_kwh))
        gross_subsidy = raw_subsidy_pv + raw_subsidy_bhee
        subsidy = max(
            0.0,
            min(
                gross_subsidy,
                investment_before_subsidy * max(0.0, float(subsidy_max_percent)) / 100.0,
                max(0.0, float(de_minimis_remaining)),
                investment_before_subsidy,
            ),
        )

    raw_subsidy_total = raw_subsidy_pv + raw_subsidy_bhee
    if raw_subsidy_total > 1e-9:
        subsidy_pv = subsidy * raw_subsidy_pv / raw_subsidy_total
        subsidy_bhee = subsidy * raw_subsidy_bhee / raw_subsidy_total
    else:
        subsidy_pv = 0.0
        subsidy_bhee = 0.0

    net_investment = investment_before_subsidy - subsidy
    net_pv = max(0.0, pv_vat["economic_cost"] - subsidy_pv)
    net_bhee = max(0.0, bhee_vat["economic_cost"] - subsidy_bhee)

    result: Dict[str, Any] = {
        "Investicija SE brez DDV (€)": pv_without_vat,
        "Investicija BHEE brez DDV (€)": bhee_without_vat,
        "Investicija SE (€)": pv_vat["economic_cost"],
        "Investicija BHEE (€)": bhee_vat["economic_cost"],
        "Investicija brez DDV (€)": pv_without_vat + bhee_without_vat,
        "Obračunani DDV (€)": pv_vat["vat_total"] + bhee_vat["vat_total"],
        "Odbitni DDV (€)": pv_vat["vat_deductible"] + bhee_vat["vat_deductible"],
        "Neodbitni DDV (€)": pv_vat["vat_nondeductible"] + bhee_vat["vat_nondeductible"],
        "Račun z DDV (€)": invoice_total,
        # Staro ime ohranjamo zaradi združljivosti prikazov.
        "Bruto investicija (€)": investment_before_subsidy,
        "Investicija pred subvencijo (€)": investment_before_subsidy,
        "Subvencija (€)": subsidy,
        "Subvencija SE (€)": subsidy_pv,
        "Subvencija BHEE (€)": subsidy_bhee,
        "Upravičena moč SE za subvencijo (kW)": eligible_se_kw,
        "Upravičena kapaciteta BHEE za subvencijo (kWh)": eligible_bhee_kwh,
        "Neto investicija (€)": net_investment,
        "Neto investicija SE (€)": net_pv,
        "Neto investicija BHEE (€)": net_bhee,
        "Investicijski model": "Excel postavkovni model" if model != "legacy_linear" else "Poenostavljena ocena",
        "Razčlenitev SE": pv_breakdown,
        "Razčlenitev BHEE": bhee_breakdown,
    }
    for name, value in pv_breakdown.items():
        result[f"SE – {name} (€)"] = float(value)
    for name, value in bhee_breakdown.items():
        result[f"BHEE – {name} (€)"] = float(value)
    return result

def capital_recovery_factor(discount_rate: float, years: float) -> float:
    years = max(1e-9, float(years))
    rate = max(0.0, float(discount_rate))
    if rate <= 1e-12:
        return 1.0 / years
    growth = (1.0 + rate) ** years
    return rate * growth / (growth - 1.0)


def calculate_financial_metrics(
    net_initial_investment: float,
    annual_cash_saving: float,
    discount_rate_percent: float,
    project_horizon_years: float,
    battery_replacement_cost: float = 0.0,
    net_battery_investment: float = 0.0,
    effective_battery_life_years: Optional[float] = None,
    replacement_cost_percent: float = 100.0,
    cashflow_lifetime_years: Optional[float] = None,
    _with_irr: bool = True,
) -> Dict[str, Optional[float]]:
    """
    Izračuna NPV, IRR, enostavno in diskontirano vračilno dobo ter ekvivalentni
    letni strošek kapitala.

    Obraba baterije se ne odšteva še enkrat kot navidezni letni strošek. Namesto
    dvojnega štetja se upošteva skozi dejansko krajšo življenjsko dobo in
    morebitne zamenjave baterije znotraj projektnega obdobja.
    """
    initial = max(0.0, float(net_initial_investment))
    annual = float(annual_cash_saving)
    rate = max(0.0, float(discount_rate_percent)) / 100.0
    horizon = max(1.0, float(project_horizon_years))
    replacement_base = max(0.0, float(battery_replacement_cost))
    initial_battery_value = max(0.0, float(net_battery_investment))
    replacement_factor = max(0.0, float(replacement_cost_percent)) / 100.0

    # Tudi sprememba cenika oziroma načina upravljanja brez nove investicije
    # ima lahko pozitiven ali negativen dolgoročni učinek. Zato pri začetni
    # investiciji 0 EUR ne vrnemo avtomatsko NPV = 0, ampak diskontiramo
    # dejanske letne denarne tokove. Vračilna doba je v tem primeru 0 let le,
    # kadar je letni učinek pozitiven.
    if initial <= 1e-9:
        simple_payback = 0.0 if annual > 1e-9 else None
    else:
        simple_payback = initial / annual if annual > 1e-9 else None

    life = None
    if effective_battery_life_years is not None:
        life = max(0.25, float(effective_battery_life_years))

    replacement_times = []
    if replacement_base > 0 and life is not None and life < horizon - 1e-9:
        t = life
        while t < horizon - 1e-9:
            replacement_times.append(t)
            t += life

    replacement_cost_pv = 0.0
    for t in replacement_times:
        replacement_cost_pv += (
            replacement_base * replacement_factor / ((1.0 + rate) ** t)
        )

    # Preostala vrednost zadnje baterije ob koncu projektnega obdobja.
    residual_pv = 0.0
    if replacement_base > 0 and life is not None:
        last_install = replacement_times[-1] if replacement_times else 0.0
        age_at_horizon = horizon - last_install
        remaining_fraction = max(0.0, 1.0 - age_at_horizon / life)
        residual_base = (
            replacement_base * replacement_factor
            if replacement_times
            else initial_battery_value
        )
        residual_nominal = residual_base * remaining_fraction
        residual_pv = residual_nominal / ((1.0 + rate) ** horizon)

    # Pri obstoječi BHEE brez nove investicije nimamo podane nabavne cene za
    # prihodnjo zamenjavo. V takem primeru ne smemo avtomatsko predpostaviti,
    # da isti letni prihranek teče tudi po izteku tehnične življenjske dobe.
    # Zato lahko klicatelj omeji trajanje pozitivnih denarnih tokov. Če je
    # modelirana zamenjava (replacement_base > 0), učinek normalno teče skozi
    # celotno projektno obdobje.
    cashflow_horizon = horizon
    if cashflow_lifetime_years is not None and replacement_base <= 1e-9:
        cashflow_horizon = min(
            horizon, max(0.0, float(cashflow_lifetime_years))
        )

    npv = -initial - replacement_cost_pv + residual_pv
    cumulative_discounted = -initial
    discounted_payback = 0.0 if initial <= 1e-9 and annual > 1e-9 else None

    full_project_years = int(math.floor(horizon))
    for year in range(1, full_project_years + 1):
        start = float(year - 1)
        end = float(year)
        active_fraction = max(
            0.0, min(end, cashflow_horizon) - min(start, cashflow_horizon)
        )
        if active_fraction > 1e-12:
            discounted_cashflow = (
                annual * active_fraction / ((1.0 + rate) ** year)
            )
            cumulative_discounted += discounted_cashflow
            npv += discounted_cashflow

        for replacement_time in replacement_times:
            if year - 1 < replacement_time <= year:
                cumulative_discounted -= (
                    replacement_base * replacement_factor
                    / ((1.0 + rate) ** replacement_time)
                )
        if discounted_payback is None and cumulative_discounted >= 0:
            discounted_payback = float(year)

    # Frakcijski zadnji del projektnega obdobja oziroma življenjske dobe.
    fractional_start = float(full_project_years)
    if horizon > fractional_start and cashflow_horizon > fractional_start:
        active_fraction = min(horizon, cashflow_horizon) - fractional_start
        if active_fraction > 1e-12:
            t = min(horizon, cashflow_horizon)
            discounted_cashflow = annual * active_fraction / ((1.0 + rate) ** t)
            cumulative_discounted += discounted_cashflow
            npv += discounted_cashflow
            if discounted_payback is None and cumulative_discounted >= 0:
                discounted_payback = float(t)

    equivalent_capital_cost = (
        initial + replacement_cost_pv - residual_pv
    ) * capital_recovery_factor(rate, horizon)

    # IRR = diskontna stopnja, pri kateri je NPV enak 0. Uporabimo isto
    # logiko denarnih tokov (zamenjave, preostala vrednost) kot za NPV,
    # zato je IRR skladen z NPV. Brez investicije IRR ni definiran.
    irr_percent = None
    if _with_irr and initial > 1e-9:
        def npv_at(rate_percent: float) -> float:
            return calculate_financial_metrics(
                net_initial_investment=net_initial_investment,
                annual_cash_saving=annual_cash_saving,
                discount_rate_percent=rate_percent,
                project_horizon_years=project_horizon_years,
                battery_replacement_cost=battery_replacement_cost,
                net_battery_investment=net_battery_investment,
                effective_battery_life_years=effective_battery_life_years,
                replacement_cost_percent=replacement_cost_percent,
                cashflow_lifetime_years=cashflow_lifetime_years,
                _with_irr=False,
            )["NPV (€)"]

        low, high = 0.0, 500.0
        npv_low, npv_high = npv_at(low), npv_at(high)
        # Negativnih IRR ne iščemo (izračun NPV ne podpira negativne
        # diskontne stopnje); takrat je IRR < 0 in ga ne prikažemo.
        if npv_low >= 0 > npv_high:
            for _ in range(60):
                mid = (low + high) / 2.0
                if npv_at(mid) >= 0:
                    low = mid
                else:
                    high = mid
            irr_percent = (low + high) / 2.0

    # Nediskontirana vsota letnih prihrankov v obdobju upoštevanih tokov.
    total_undiscounted_savings = annual * cashflow_horizon

    return {
        "NPV (€)": npv,
        "IRR (%)": irr_percent,
        "Skupni nediskontirani prihranki (€)": total_undiscounted_savings,
        "Enostavna vračilna doba (let)": simple_payback,
        "Diskontirana vračilna doba (let)": discounted_payback,
        "Ekvivalentni letni strošek kapitala (€)": equivalent_capital_cost,
        "Strošek zamenjav - sedanja vrednost (€)": replacement_cost_pv,
        "Preostala vrednost BHEE (€)": residual_pv,
        "Obdobje upoštevanih denarnih tokov (let)": cashflow_horizon,
    }


def evaluate_candidate_solution(
    simulation_bundle: Dict[str, Any],
    scenario_key: str,
    baseline_cost: Dict[str, float],
    profile_df: pd.DataFrame,
    simulation_args: Dict[str, Any],
    point: Point,
    financial_inputs: Dict[str, Any],
) -> Dict[str, Any]:
    project_se_kw, total_bhee_kw, total_bhee_kwh = point

    existing_se_kw = max(0.0, to_number(simulation_args.get("existing_se_kw", 0.0)))
    total_se_kw = max(
        0.0,
        to_number(
            simulation_args.get(
                "target_total_se_kw",
                simulation_args.get("velikost_se", existing_se_kw + project_se_kw),
            )
        ),
    )

    existing_bhee_kw = max(0.0, to_number(simulation_args.get("existing_bhee_power_kw", 0.0)))
    existing_bhee_kwh = max(0.0, to_number(simulation_args.get("existing_bhee_capacity_kwh", 0.0)))
    additional_bhee_kw = max(0.0, total_bhee_kw - existing_bhee_kw)
    additional_bhee_kwh = max(0.0, total_bhee_kwh - existing_bhee_kwh)

    result_key = get_scenario_result_key(scenario_key)
    scenario_df = get_scenario_dataframe(simulation_bundle, scenario_key)
    if scenario_df is None or scenario_df.empty:
        raise ValueError("Simulacija kandidata ni vrnila 15-minutnih podatkov.")

    pre_optimization_power_table = simulation_bundle["results"][result_key]
    network_optimization = calculate_automatic_network_optimization(
        scenario_df,
        scenario_key,
        pre_optimization_power_table,
    )
    network_cost_before_optimization = float(network_optimization["before_cost"])
    network_cost = float(network_optimization["after_cost"])
    energy_data = calculate_scenario_energy_cost(
        scenario_df,
        scenario_key,
        simulation_args,
    )

    investment = calculate_investment(
        se_kw=project_se_kw,
        bhee_kw=additional_bhee_kw,
        bhee_kwh=additional_bhee_kwh,
        pv_price_per_kw=to_number(financial_inputs.get("pv_price_per_kw", 0.0)),
        bhee_fixed_cost_eur=to_number(financial_inputs.get("bhee_fixed_cost_eur", 0.0)),
        bhee_price_per_kw=to_number(financial_inputs.get("bhee_price_per_kw", 0.0)),
        bhee_price_per_kwh=to_number(financial_inputs.get("bhee_price_per_kwh", 0.0)),
        include_subsidy=bool(financial_inputs.get("include_subsidy", False)),
        subsidy_se_per_kw=to_number(financial_inputs.get("subsidy_se_per_kw", 0.0)),
        subsidy_bhee_per_kwh=to_number(financial_inputs.get("subsidy_bhee_per_kwh", 0.0)),
        subsidy_max_percent=to_number(financial_inputs.get("subsidy_max_percent", 0.0)),
        de_minimis_remaining=to_number(financial_inputs.get("de_minimis_remaining", 0.0)),
        subsidy_program=str(
            financial_inputs.get("subsidy_program", "SE + BHEE")
        ),
        subsidy_reference_se_kw=to_number(
            financial_inputs.get("subsidy_reference_se_kw", project_se_kw)
        ),
        subsidy_inverter_power_kw=to_number(
            financial_inputs.get("subsidy_inverter_power_kw", project_se_kw)
        ),
        max_subsidized_se_kw=to_number(
            financial_inputs.get("max_subsidized_se_kw", 1000.0)
        ),
        min_bhee_kwh_per_se_kw=to_number(
            financial_inputs.get("min_bhee_kwh_per_se_kw", 0.5)
        ),
        max_bhee_kwh_per_inverter_kw=to_number(
            financial_inputs.get("max_bhee_kwh_per_inverter_kw", 2.0)
        ),
        investment_model=str(financial_inputs.get("investment_model", "excel_automatic")),
        roof_type=str(financial_inputs.get("roof_type", "Pločevinasta")),
        include_pv_optimizers=bool(financial_inputs.get("include_pv_optimizers", True)),
        pv_contingency_percent=to_number(financial_inputs.get("pv_contingency_percent", 5.0)),
        pv_general_cost_percent=to_number(financial_inputs.get("pv_general_cost_percent", 2.0)),
        vat_rate_percent=to_number(financial_inputs.get("vat_rate_percent", 22.0)),
        deductible_vat_percent=to_number(financial_inputs.get("deductible_vat_percent", 100.0)),
        commercial_margin_eur=to_number(financial_inputs.get("commercial_margin_eur", 0.0)),
    )

    battery_throughput = calculate_battery_throughput(scenario_df)
    working_range = to_number(financial_inputs.get("battery_working_range", 0.8), 0.8)
    full_cycles_lifetime = max(
        1.0,
        to_number(financial_inputs.get("battery_full_cycles", 6000.0), 6000.0),
    )
    calendar_life = max(
        1.0,
        to_number(financial_inputs.get("bhee_lifetime_years", 15.0), 15.0),
    )
    battery_cycles, cycle_life_years, effective_battery_life = (
        calculate_battery_life_from_cycles(
            total_bhee_kwh=total_bhee_kwh,
            annual_throughput_kwh=battery_throughput,
            working_range=working_range,
            full_cycles_lifetime=full_cycles_lifetime,
            calendar_life_years=calendar_life,
        )
    )

    # Enako kot v zavihku Ekonomika se odstotni strošek vzdrževanja računa
    # od investicije pred subvencijo in brez DDV. DDV zato ne poveča osnove
    # za vzdrževanje, subvencija pa je tudi ne zmanjša.
    pv_maintenance = (
        investment["Investicija SE brez DDV (€)"]
        * to_number(financial_inputs.get("pv_maintenance_percent", 0.0))
        / 100.0
    )
    bhee_maintenance_fixed = (
        investment["Investicija BHEE brez DDV (€)"]
        * to_number(financial_inputs.get("bhee_maintenance_percent", 0.0))
        / 100.0
    )
    # Variabilni O&M na kWh pretoka. Pri klasični razširitvi obstoječe BHEE
    # strošek pripišemo samo dodatnemu deležu kapacitete. Če pa obstoječa BHEE
    # v zgodovinskem user CSV sploh ni obratovala in jo zdaj aktiviramo brez
    # novega CAPEX-a, je celoten simulirani pretok nov operativni strošek in
    # ga moramo upoštevati v ekonomiki.
    if bool(financial_inputs.get("apply_variable_bhee_cost_to_existing_operation", False)):
        incremental_battery_throughput = battery_throughput if total_bhee_kwh > 1e-9 else 0.0
    else:
        new_battery_share = (
            min(1.0, additional_bhee_kwh / total_bhee_kwh)
            if total_bhee_kwh > 1e-9
            else 0.0
        )
        incremental_battery_throughput = battery_throughput * new_battery_share
    bhee_maintenance_variable = (
        incremental_battery_throughput
        * max(
            0.0,
            to_number(
                financial_inputs.get(
                    "bhee_variable_maintenance_per_kwh", 0.0
                )
            ),
        )
    )
    bhee_maintenance = bhee_maintenance_fixed + bhee_maintenance_variable
    has_new_investment = project_se_kw > 1e-9 or additional_bhee_kwh > 1e-9
    annual_rent = (
        to_number(financial_inputs.get("annual_rent_eur", 0.0))
        if has_new_investment
        else 0.0
    )
    additional_network_cost = (
        to_number(financial_inputs.get("additional_network_cost_eur", 0.0))
        if has_new_investment and bool(financial_inputs.get("include_additional_network_cost", False))
        else 0.0
    )

    # Poštena osnova za investicijo je trenutno stanje po brezplačni
    # optimizaciji dogovorjenih moči. Današnji račun pred optimizacijo je
    # ohranjen ločeno za prikaz skupnega učinka X + Y.
    contract_baseline_total = baseline_cost["Letni strošek pred investicijo (€)"]
    baseline_total = contract_baseline_total
    baseline_grid_energy = to_number(baseline_cost.get("Neto strošek omrežne energije pred investicijo (€)", 0.0))
    if scenario_key == "dynamic":
        reference = _with_spot_prices(profile_df.copy(), scenario_df)
        prices = pd.to_numeric(reference[SPOT_PRICE_COLUMN], errors="coerce")
        if prices.isna().any():
            raise ValueError("Manjkajo BSP cene v primerjalnem profilu.")
        base_import = numeric_series_from_first_existing(reference, ["Energija A+"])
        base_export = numeric_series_from_first_existing(reference, ["Energija A-"])
        baseline_grid_energy = float(((base_import - base_export) * prices).sum())
        baseline_total = (
            to_number(baseline_cost["Omrežnina pred investicijo (€)"])
            + baseline_grid_energy
            + to_number(baseline_cost.get("Strošek PPA obstoječe SE pred investicijo (€)", 0.0))
        )
    today_total_before_network_optimization = to_number(
        baseline_cost.get(
            "Letni strošek danes pred optimizacijo (€)",
            baseline_total,
        )
    )
    network_only_saving = to_number(
        baseline_cost.get(
            "Prihranek samo z optimizacijo dogovorjenih moči (€)",
            today_total_before_network_optimization - baseline_total,
        )
    )
    annual_energy_network_cost = network_cost + energy_data["Neto strošek energije (€)"]
    annual_maintenance_cost = (
        pv_maintenance + bhee_maintenance + annual_rent + additional_network_cost
    )

    # Faktor odstopanj je konservativni popravek pozitivnega simuliranega
    # učinka. Slabega rezultata ne olepšujemo; pozitiven učinek pa zmanjšamo.
    simulation_factor = min(
        1.0, max(0.0, to_number(financial_inputs.get("simulation_deviation_factor", 1.0), 1.0))
    )
    raw_technical_saving = baseline_total - annual_energy_network_cost
    technical_annual_saving = (
        raw_technical_saving * simulation_factor
        if raw_technical_saving > 0 else raw_technical_saving
    )
    annual_operation_cost_raw = annual_energy_network_cost + annual_maintenance_cost
    raw_annual_cash_saving = baseline_total - annual_operation_cost_raw
    annual_cash_saving = (
        raw_annual_cash_saving * simulation_factor
        if raw_annual_cash_saving > 0 else raw_annual_cash_saving
    )
    annual_operation_cost = baseline_total - annual_cash_saving
    additional_solution_effect_after_network_optimization = (
        baseline_total - annual_operation_cost
    )
    total_effect_vs_today = (
        today_total_before_network_optimization - annual_operation_cost
    )

    financial_metrics = calculate_financial_metrics(
        net_initial_investment=investment["Neto investicija (€)"],
        annual_cash_saving=annual_cash_saving,
        discount_rate_percent=to_number(financial_inputs.get("discount_rate_percent", 7.0)),
        project_horizon_years=to_number(financial_inputs.get("project_horizon_years", 15.0)),
        battery_replacement_cost=investment["Investicija BHEE (€)"],
        net_battery_investment=investment["Neto investicija BHEE (€)"],
        effective_battery_life_years=(
            effective_battery_life if additional_bhee_kwh > 1e-9 else None
        ),
        replacement_cost_percent=to_number(financial_inputs.get("replacement_cost_percent", 100.0)),
        cashflow_lifetime_years=(
            effective_battery_life
            if (
                not has_new_investment
                and total_bhee_kwh > 1e-9
                and battery_throughput > 1e-9
            )
            else None
        ),
    )

    annual_capital_cost = to_number(
        financial_metrics.get("Ekvivalentni letni strošek kapitala (€)", 0.0)
    )
    annual_cost_with_investment = annual_operation_cost + annual_capital_cost
    annual_net_effect_with_investment = baseline_total - annual_cost_with_investment
    payback = financial_metrics.get("Enostavna vračilna doba (let)")

    total_consumption = to_number(simulation_args.get("estimated_gross_consumption_kwh", 0.0))
    if total_consumption <= 0:
        total_consumption = sum_first_existing_column(profile_df, ["Energija A+"])
    import_after = energy_data["Prevzem iz omrežja (kWh)"]

    baseline_import = to_number(baseline_cost.get("Prevzem pred investicijo (kWh)", 0.0))
    baseline_export = to_number(baseline_cost.get("Oddaja pred investicijo (kWh)", 0.0))
    if (
        total_se_kw <= 0.0
        and existing_bhee_kwh <= 0.0
        and baseline_export <= 10.0
        and baseline_import > 0.0
        and import_after < baseline_import * 0.95
    ):
        raise ValueError(
            "Kontrola energijske bilance ni uspela: battery-only scenarij "
            "brez SE kaže nerealno velik padec skupnega prevzema iz omrežja."
        )

    self_sufficiency = (
        max(0.0, min(100.0, (1.0 - import_after / total_consumption) * 100.0))
        if total_consumption > 0
        else 0.0
    )

    return {
        "Scenarij": scenario_key,
        "Projektna SE (kW)": project_se_kw,
        "Vir moči SE": str(simulation_args.get("se_project_source", "")),
        "Obstoječa SE (kW)": existing_se_kw,
        "Skupna SE po investiciji (kW)": total_se_kw,
        "Obstoječa BHEE moč (kW)": existing_bhee_kw,
        "Obstoječa BHEE kapaciteta (kWh)": existing_bhee_kwh,
        "Optimalna skupna BHEE moč (kW)": total_bhee_kw,
        "Optimalna skupna BHEE kapaciteta (kWh)": total_bhee_kwh,
        "Dodatna BHEE moč (kW)": additional_bhee_kw,
        "Dodatna BHEE kapaciteta (kWh)": additional_bhee_kwh,
        "SE (kW)": project_se_kw,
        "Dodatna SE (kW)": project_se_kw,
        "BHEE moč (kW)": total_bhee_kw,
        "BHEE kapaciteta (kWh)": total_bhee_kwh,
        **investment,
        "Letni strošek pred investicijo (€)": baseline_total,
        "Letni strošek danes pred optimizacijo (€)": today_total_before_network_optimization,
        "Letni strošek po optimizaciji brez investicije (€)": contract_baseline_total,
        "Učinek prevrednotenja izhodišča na cenik scenarija (€)": contract_baseline_total - baseline_total,
        "Prihranek samo z optimizacijo dogovorjenih moči (€)": network_only_saving,
        "Dodatni učinek rešitve po optimizaciji omrežnine (€)": additional_solution_effect_after_network_optimization,
        "Skupni letni učinek glede na današnji račun (€)": total_effect_vs_today,
        "Omrežnina pred investicijo (€)": baseline_cost.get("Omrežnina pred investicijo (€)", 0.0),
        "Omrežnina danes pred optimizacijo (€)": baseline_cost.get("Omrežnina danes pred optimizacijo (€)", 0.0),
        "Omrežnina po optimizaciji brez investicije (€)": baseline_cost.get("Omrežnina po optimizaciji brez investicije (€)", 0.0),
        "Strošek energije pred investicijo (€)": baseline_total - to_number(baseline_cost.get("Omrežnina pred investicijo (€)", 0.0)),
        "Neto strošek omrežne energije pred investicijo (€)": baseline_grid_energy,
        "Strošek PPA obstoječe SE pred investicijo (€)": baseline_cost.get("Strošek PPA obstoječe SE pred investicijo (€)", 0.0),
        "Prevzem pred investicijo (kWh)": baseline_cost.get("Prevzem pred investicijo (kWh)", 0.0),
        "Oddaja pred investicijo (kWh)": baseline_cost.get("Oddaja pred investicijo (kWh)", 0.0),
        "Omrežnina rešitve pred optimizacijo (€)": network_cost_before_optimization,
        "Omrežnina po investiciji (€)": network_cost,
        "Omrežnina rešitve po optimizaciji (€)": network_cost,
        "Prihranek z optimizacijo omrežnine rešitve (€)": (
            network_cost_before_optimization - network_cost
        ),
        "Dogovorjene moči rešitve pred optimizacijo (kW)": network_optimization["agreed_powers_before"],
        "Optimalne dogovorjene moči rešitve (kW)": network_optimization["agreed_powers_after"],
        "Neto strošek energije po investiciji (€)": energy_data["Neto strošek energije (€)"],
        "Neto strošek omrežne energije po investiciji (€)": energy_data["Neto strošek omrežne energije (€)"],
        "Strošek PPA obstoječe SE po investiciji (€)": energy_data["Strošek PPA obstoječe SE (€)"],
        "PPA proizvodnja obstoječe SE po investiciji (kWh)": energy_data["PPA proizvodnja obstoječe SE (kWh)"],
        "PPA cena obstoječe SE po investiciji (EUR/MWh)": energy_data["PPA cena obstoječe SE (EUR/MWh)"],
        "Letni strošek energije + omrežnine po investiciji (€)": annual_energy_network_cost,
        "Prihranek pred vzdrževanjem in degradacijo (€)": technical_annual_saving,
        "Tehnični letni prihranek (€)": technical_annual_saving,
        "Vzdrževanje skupaj (€)": annual_maintenance_cost,
        "Stroški vzdrževanja in degradacije (€)": annual_maintenance_cost,
        "Strošek dobavljene energije (€)": energy_data["Strošek dobavljene energije (€)"],
        "Prihodek od oddaje energije (€)": energy_data["Prihodek od oddaje energije (€)"],
        "Vzdrževanje SE (€)": pv_maintenance,
        "Fiksno vzdrževanje BHEE (€)": bhee_maintenance_fixed,
        "Variabilni strošek BHEE (€)": bhee_maintenance_variable,
        "Vzdrževanje BHEE (€)": bhee_maintenance,
        "Pretok skozi novo BHEE (kWh)": incremental_battery_throughput,
        "Najem / dodatni letni stroški (€)": annual_rent,
        "Dodatni strošek omrežnine (€)": additional_network_cost,
        "Faktor odstopanj simulacije": simulation_factor,
        "Degradacija BHEE (€)": 0.0,
        "Degradacija BHEE (€/kWh)": 0.0,
        "Ocenjena življenjska doba BHEE (let)": effective_battery_life,
        "Življenjska doba po ciklih (let)": cycle_life_years,
        "Letni obratovalni strošek pred faktorjem zanesljivosti (€)": annual_operation_cost_raw,
        "Popravek letnega stroška zaradi faktorja zanesljivosti (€)": raw_annual_cash_saving - annual_cash_saving,
        "Letni strošek po investiciji brez amortizacije (€)": annual_operation_cost,
        "Letni strošek investicije (€)": annual_capital_cost,
        "Letni strošek z investicijo (€)": annual_cost_with_investment,
        "Letni prihranek (€)": annual_cash_saving,
        "Letni neto učinek z investicijo (€)": annual_net_effect_with_investment,
        "Vračilna doba (let)": payback,
        "Diskontirana vračilna doba (let)": financial_metrics.get("Diskontirana vračilna doba (let)"),
        "NPV (€)": financial_metrics.get("NPV (€)"),
        "IRR (%)": financial_metrics.get("IRR (%)"),
        "Skupni nediskontirani prihranki (€)": financial_metrics.get(
            "Skupni nediskontirani prihranki (€)"
        ),
        "Strošek zamenjav - sedanja vrednost (€)": financial_metrics.get("Strošek zamenjav - sedanja vrednost (€)"),
        "Preostala vrednost BHEE (€)": financial_metrics.get("Preostala vrednost BHEE (€)"),
        "Obdobje upoštevanih denarnih tokov (let)": financial_metrics.get(
            "Obdobje upoštevanih denarnih tokov (let)"
        ),
        "Samooskrba (%)": self_sufficiency,
        "Prevzem iz omrežja (kWh)": import_after,
        "Oddaja v omrežje (kWh)": energy_data["Oddaja v omrežje (kWh)"],
        "Energija skozi BHEE (kWh)": battery_throughput,
        "Cikli BHEE/leto": battery_cycles,
        # Samo za Word poročilo (slike omrežninskih tabel); app ga odstrani iz vrstice.
        "_network_tables": {
            "before": network_optimization.get("before_table"),
            "after": network_optimization.get("after_table"),
        },
    }


# -----------------------------------------------------------------------------
# Display preparation
# -----------------------------------------------------------------------------

INTEGER_COLUMNS = {
    "SE (kW)",
    "Projektna SE (kW)",
    "Obstoječa SE (kW)",
    "Skupna SE po investiciji (kW)",
    "BHEE moč (kW)",
    "BHEE kapaciteta (kWh)",
    "Obstoječa BHEE moč (kW)",
    "Obstoječa BHEE kapaciteta (kWh)",
    "Optimalna skupna BHEE moč (kW)",
    "Optimalna skupna BHEE kapaciteta (kWh)",
    "Dodatna BHEE moč (kW)",
    "Dodatna BHEE kapaciteta (kWh)",
}

ONE_DECIMAL_COLUMNS = {
    "Vračilna doba (let)",
    "Diskontirana vračilna doba (let)",
    "Ocenjena življenjska doba BHEE (let)",
    "Življenjska doba po ciklih (let)",
    "Samooskrba (%)",
    "Cikli BHEE/leto",
}


def prepare_investment_results_for_display(df: pd.DataFrame) -> pd.DataFrame:
    display_df = df.copy()

    for col in display_df.columns:
        if col == "Scenarij":
            continue

        if col in {"Vračilna doba (let)", "Diskontirana vračilna doba (let)"}:
            display_df[col] = display_df[col].apply(
                lambda value: (
                    "Ni vračila"
                    if value is None or pd.isna(value)
                    else format_slo_decimal(value, 1)
                )
            )
        elif col in INTEGER_COLUMNS:
            display_df[col] = display_df[col].apply(format_slo_integer)
        elif col in ONE_DECIMAL_COLUMNS:
            display_df[col] = display_df[col].apply(
                lambda value: format_slo_decimal(value, 1)
            )
        else:
            display_df[col] = display_df[col].apply(
                lambda value: format_slo_adaptive(value, 2)
            )

    return display_df


def build_best_solution_summary(best_row: pd.Series) -> pd.DataFrame:
    existing_se_kw = to_number(best_row.get("Obstoječa SE (kW)", 0.0))
    project_se_kw = to_number(best_row.get("Projektna SE (kW)", 0.0))
    total_se_kw = to_number(
        best_row.get("Skupna SE po investiciji (kW)", 0.0)
    )

    existing_bhee_kw = to_number(
        best_row.get("Obstoječa BHEE moč (kW)", 0.0)
    )
    existing_bhee_kwh = to_number(
        best_row.get("Obstoječa BHEE kapaciteta (kWh)", 0.0)
    )
    total_bhee_kw = to_number(
        best_row.get(
            "Optimalna skupna BHEE moč (kW)",
            best_row.get("BHEE moč (kW)", 0.0),
        )
    )
    total_bhee_kwh = to_number(
        best_row.get(
            "Optimalna skupna BHEE kapaciteta (kWh)",
            best_row.get("BHEE kapaciteta (kWh)", 0.0),
        )
    )
    additional_bhee_kw = to_number(
        best_row.get("Dodatna BHEE moč (kW)", total_bhee_kw)
    )
    additional_bhee_kwh = to_number(
        best_row.get("Dodatna BHEE kapaciteta (kWh)", total_bhee_kwh)
    )

    rows = []

    if existing_se_kw > 0:
        rows.append(
            ("Obstoječa SE", f"{format_slo_integer(existing_se_kw)} kW")
        )
        ppa_price = to_number(
            best_row.get("PPA cena obstoječe SE po investiciji (EUR/MWh)", 0.0)
        )
        ppa_generation = to_number(
            best_row.get("PPA proizvodnja obstoječe SE po investiciji (kWh)", 0.0)
        )
        if ppa_price > 0.0 and ppa_generation > 0.0:
            rows.append(
                (
                    "PPA obstoječe SE",
                    f"{format_slo_decimal(ppa_price, 2)} EUR/MWh | "
                    f"{format_slo_decimal(ppa_generation / 1000.0, 1)} MWh/leto",
                )
            )

    if project_se_kw > 0:
        se_source = str(best_row.get("Vir moči SE", ""))
        if se_source == "estimated":
            project_label = "Samodejno ocenjena nova SE"
        elif existing_se_kw > 0:
            project_label = "Načrtovana dodatna SE"
        else:
            project_label = "Načrtovana nova SE"

        rows.append(
            (
                project_label,
                f"{format_slo_integer(project_se_kw)} kW",
            )
        )

    if total_se_kw > 0:
        rows.append(
            (
                "Skupna SE po investiciji",
                f"{format_slo_integer(total_se_kw)} kW",
            )
        )
    else:
        rows.append(("SE po investiciji", "0 kW"))

    if existing_bhee_kw > 0 or existing_bhee_kwh > 0:
        rows.append(
            (
                "Obstoječa BHEE",
                f"{format_slo_integer(existing_bhee_kw)} kW / "
                f"{format_slo_integer(existing_bhee_kwh)} kWh",
            )
        )

    rows.append(
        (
            "Velikost baterije",
            f"{format_slo_integer(total_bhee_kw)} kW / "
            f"{format_slo_integer(total_bhee_kwh)} kWh",
        )
    )

    if existing_bhee_kw > 0 or existing_bhee_kwh > 0:
        rows.append(
            (
                "Dodatna baterija",
                f"{format_slo_integer(additional_bhee_kw)} kW / "
                f"{format_slo_integer(additional_bhee_kwh)} kWh",
            )
        )

    optimized_current_cost = to_number(
        best_row.get("Letni strošek pred investicijo (€)", 0.0)
    )
    current_cost = to_number(
        best_row.get(
            "Letni strošek danes pred optimizacijo (€)",
            best_row.get("Letni strošek trenutnega stanja (€)", optimized_current_cost),
        )
    )
    network_only_effect = to_number(best_row.get("Prihranek samo z optimizacijo dogovorjenih moči (€)", 0.0))
    solution_cost = to_number(
        best_row.get(
            "Letni strošek po investiciji brez amortizacije (€)",
            optimized_current_cost - to_number(best_row.get("Letni prihranek (€)", 0.0)),
        )
    )
    contract_optimized_cost = to_number(best_row.get(
        "Letni strošek po optimizaciji brez investicije (€)", current_cost - network_only_effect
    ))
    additional_solution_effect = contract_optimized_cost - solution_cost
    total_effect = current_cost - solution_cost
    total_label = (
        "Letni prihranek glede na danes"
        if total_effect >= 0
        else "Dodatni letni strošek glede na danes"
    )
    total_value = total_effect if total_effect >= 0 else abs(total_effect)

    net_investment_value = to_number(best_row.get("Neto investicija (€)", 0.0))
    has_new_investment = net_investment_value > 1e-9
    payback_text = (
        (
            "Ni vračila"
            if pd.isna(best_row["Vračilna doba (let)"])
            else f"{format_slo_decimal(best_row['Vračilna doba (let)'], 1)} let"
        )
        if has_new_investment
        else "Ni nove investicije"
    )
    discounted_payback_text = (
        (
            "Ni vračila v obdobju"
            if pd.isna(best_row.get("Diskontirana vračilna doba (let)"))
            else f"{format_slo_decimal(best_row.get('Diskontirana vračilna doba (let)'), 1)} let"
        )
        if has_new_investment
        else "Ni nove investicije"
    )
    long_term_result_label = (
        "Diskontirani finančni rezultat investicije po optimizaciji moči"
        if has_new_investment
        else "Diskontirani učinek izboljšanega upravljanja"
    )
    cashflow_lifetime = to_number(
        best_row.get("Obdobje upoštevanih denarnih tokov (let)", 0.0)
    )

    rows += [
        (
            "Investicija pred subvencijo",
            f"{format_slo_adaptive(best_row.get('Investicija pred subvencijo (€)', best_row.get('Bruto investicija (€)', 0.0)))} €",
        ),
        (
            "Subvencija",
            f"{format_slo_adaptive(best_row['Subvencija (€)'])} €",
        ),
        (
            "Končna investicija",
            f"{format_slo_adaptive(best_row['Neto investicija (€)'])} €",
        ),
        (
            "Letni strošek današnjega stanja",
            f"{format_slo_adaptive(current_cost)} €",
        ),
        (
            "Primerjalna osnova investicije (BSP)" if best_row.get("Scenarij") == "dynamic"
            else "Primerjalna osnova investicije",
            f"{format_slo_adaptive(optimized_current_cost)} €",
        ),
        (
            "Prihranek samo z optimizacijo dogovorjenih moči",
            f"{format_slo_adaptive(network_only_effect)} €",
        ),
        (
            "Današnji pogodbeni strošek po optimizaciji moči",
            f"{format_slo_adaptive(contract_optimized_cost)} €",
        ),
        (
            "Ocenjeni letni strošek rešitve po faktorju zanesljivosti",
            f"{format_slo_adaptive(solution_cost)} €",
        ),
        (
            "Učinek cenovnega modela in rešitve po optimizaciji moči",
            f"{format_slo_adaptive(additional_solution_effect)} €",
        ),
        (
            total_label,
            f"{format_slo_adaptive(total_value)} €",
        ),
        (
            "Vračilna doba rešitve",
            payback_text,
        ),
        (
            long_term_result_label,
            f"{format_slo_adaptive(best_row.get('NPV (€)', 0.0))} €",
        ),
        (
            "Vračilna doba z upoštevanjem časa",
            discounted_payback_text,
        ),
        (
            "Ocenjena življenjska doba baterije",
            f"{format_slo_decimal(best_row.get('Ocenjena življenjska doba BHEE (let)', 0.0), 1)} let",
        ),
        (
            "Ocenjeno število ciklov na leto",
            format_slo_decimal(best_row.get("Cikli BHEE/leto", 0.0), 1),
        ),
    ]

    if not has_new_investment and cashflow_lifetime > 0.0:
        rows.append(
            (
                "Obdobje upoštevanega dolgoročnega učinka",
                f"{format_slo_decimal(cashflow_lifetime, 1)} let",
            )
        )

    return pd.DataFrame(rows, columns=["Kazalnik", "Vrednost"])
