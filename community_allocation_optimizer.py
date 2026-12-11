import numpy as np
import pandas as pd
from typing import Dict, List, Tuple
from scipy.optimize import minimize


def get_member_columns(consumption_df: pd.DataFrame) -> List[str]:
    return [
        col for col in consumption_df.columns
        if col not in ["timestamp", "Skupna poraba skupnosti", "Blok", "Mesec"]
    ]


def _softmax(z: np.ndarray) -> np.ndarray:
    z = np.asarray(z, dtype=float)
    z = z - np.max(z)
    exp_z = np.exp(z)
    return exp_z / np.sum(exp_z)


def _softplus(x: np.ndarray, beta: float = 50.0) -> np.ndarray:
    """
    Gladek približek za max(x, 0).
    Večji beta -> bližje pravemu max().
    """
    return np.logaddexp(0.0, beta * x) / beta


def _prepare_common_inputs(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, List[str]]:
    member_columns = get_member_columns(consumption_df)
    if not member_columns:
        raise ValueError("Ni zaznanih članov skupnosti v consumption_df.")

    if "Skupna proizvodnja skupnosti" not in generation_df.columns:
        raise ValueError("V generation_df manjka stolpec 'Skupna proizvodnja skupnosti'.")

    min_rows = min(len(consumption_df), len(generation_df))
    cons = consumption_df.iloc[:min_rows].reset_index(drop=True).copy()
    gen = generation_df.iloc[:min_rows].reset_index(drop=True).copy()

    return cons, gen, member_columns


def optimize_annual_shares(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    weight_surplus: float = 1.0,
    weight_import: float = 1.0,
) -> Tuple[Dict[str, float], Dict[str, float]]:
    """
    Izračuna letne deleže članov.

    Cilj:
    zmanjšati vsoto viškov in mankov po vseh članih.
    """
    cons, gen, member_columns = _prepare_common_inputs(consumption_df, generation_df)

    consumption_matrix = (
        cons[member_columns]
        .apply(pd.to_numeric, errors="coerce")
        .fillna(0.0)
        .to_numpy(dtype=float)
    )

    total_generation = (
        pd.to_numeric(gen["Skupna proizvodnja skupnosti"], errors="coerce")
        .fillna(0.0)
        .to_numpy(dtype=float)
    )

    n_members = len(member_columns)

    annual_member_consumption = consumption_matrix.sum(axis=0)
    if annual_member_consumption.sum() > 0:
        init_shares = annual_member_consumption / annual_member_consumption.sum()
    else:
        init_shares = np.ones(n_members) / n_members

    x0 = np.log(np.clip(init_shares, 1e-12, 1.0))

    def objective(z: np.ndarray) -> float:
        shares = _softmax(z)

        allocated = np.outer(total_generation, shares)

        surplus = _softplus(allocated - consumption_matrix, beta=50.0)
        grid_import = _softplus(consumption_matrix - allocated, beta=50.0)

        loss = weight_surplus * surplus.sum() + weight_import * grid_import.sum()
        return float(loss)

    result = minimize(
        objective,
        x0=x0,
        method="L-BFGS-B",
        options={"maxiter": 1000}
    )

    if result.success:
        shares = _softmax(result.x)
        success_flag = True
        message = result.message
        iterations = int(getattr(result, "nit", 0))
        objective_value = float(result.fun)
    else:
        shares = init_shares
        success_flag = False
        message = f"{result.message} | uporabljen fallback po letni porabi"
        iterations = int(getattr(result, "nit", 0))
        objective_value = float(objective(x0))

    optimal_shares_dict = {
        member: float(share)
        for member, share in zip(member_columns, shares)
    }

    optimization_summary = {
        "objective_value": objective_value,
        "iterations": iterations,
        "success": success_flag,
        "message": str(message),
        "total_generation_kwh": float(total_generation.sum()),
        "total_consumption_kwh": float(cons[member_columns].sum().sum()),
        "share_level": "annual",
    }

    return optimal_shares_dict, optimization_summary


def optimize_monthly_shares(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    weight_surplus: float = 1.0,
    weight_import: float = 1.0,
) -> Tuple[Dict[str, Dict[str, float]], pd.DataFrame]:
    """
    Izračuna mesečne deleže članov.

    Vrne:
    - monthly_shares_dict:
        {
            "2026-01": {"Član 1": 0.35, "Član 2": 0.65},
            ...
        }

    - monthly_summary_df:
        tabela po mesecih in članih
    """
    cons, gen, member_columns = _prepare_common_inputs(consumption_df, generation_df)

    if "timestamp" not in cons.columns:
        raise ValueError("Za mesečne deleže mora imeti consumption_df stolpec 'timestamp'.")

    cons["timestamp"] = pd.to_datetime(cons["timestamp"], errors="coerce")
    gen["timestamp"] = pd.to_datetime(
        gen["timestamp"] if "timestamp" in gen.columns else cons["timestamp"],
        errors="coerce"
    )

    if cons["timestamp"].isna().any():
        raise ValueError("V consumption_df so neveljavne časovne značke, zato mesečni deleži niso možni.")

    cons["Mesec"] = cons["timestamp"].dt.to_period("M").astype(str)
    gen["Mesec"] = cons["Mesec"].values

    monthly_shares_dict: Dict[str, Dict[str, float]] = {}
    monthly_summary_rows = []

    for month in sorted(cons["Mesec"].dropna().unique()):
        cons_m = cons.loc[cons["Mesec"] == month].copy()
        gen_m = gen.loc[gen["Mesec"] == month].copy()

        shares_dict, summary_dict = optimize_annual_shares(
            consumption_df=cons_m,
            generation_df=gen_m,
            weight_surplus=weight_surplus,
            weight_import=weight_import,
        )

        monthly_shares_dict[month] = shares_dict

        for member in member_columns:
            monthly_summary_rows.append({
                "Mesec": month,
                "Član skupnosti": member,
                "Delež [%]": round(float(shares_dict.get(member, 0.0)) * 100.0, 4),
                "Objective value": round(float(summary_dict.get("objective_value", 0.0)), 6),
                "Iteracije": int(summary_dict.get("iterations", 0)),
                "Uspeh": bool(summary_dict.get("success", False)),
                "Sporočilo": str(summary_dict.get("message", "")),
            })

    monthly_summary_df = pd.DataFrame(monthly_summary_rows)

    return monthly_shares_dict, monthly_summary_df


def apply_annual_shares(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    annual_shares: Dict[str, float]
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Uporabi letne deleže in pripravi:
    - intervalne rezultate
    - povzetek po članih
    """
    cons, gen, member_columns = _prepare_common_inputs(consumption_df, generation_df)

    missing_members = [m for m in member_columns if m not in annual_shares]
    if missing_members:
        raise ValueError(f"Za nekatere člane manjkajo deleži: {missing_members}")

    result_df = pd.DataFrame()
    if "timestamp" in cons.columns:
        result_df["timestamp"] = cons["timestamp"]

    if "Blok" in cons.columns:
        result_df["Blok"] = cons["Blok"]

    result_df["Skupna proizvodnja skupnosti"] = pd.to_numeric(
        gen["Skupna proizvodnja skupnosti"], errors="coerce"
    ).fillna(0.0)

    summary_rows = []

    for member in member_columns:
        share = float(annual_shares[member])

        consumption = pd.to_numeric(cons[member], errors="coerce").fillna(0.0)
        allocated = result_df["Skupna proizvodnja skupnosti"] * share

        direct_use = np.minimum(consumption, allocated)
        export_loss = np.maximum(allocated - consumption, 0.0)
        grid_import = np.maximum(consumption - allocated, 0.0)

        result_df[f"{member} | Poraba"] = consumption
        result_df[f"{member} | Delež"] = share
        result_df[f"{member} | Dodeljena proizvodnja"] = allocated
        result_df[f"{member} | Neposredna raba"] = direct_use
        result_df[f"{member} | Višek "] = export_loss
        result_df[f"{member} | Manko iz omrežja"] = grid_import

        summary_rows.append({
            "Član skupnosti": member,
            "Letni delež [%]": round(share * 100.0, 4),
            "Skupna poraba [kWh]": round(float(consumption.sum()), 2),
            "Dodeljena proizvodnja [kWh]": round(float(allocated.sum()), 2),
            "Neposredna raba [kWh]": round(float(direct_use.sum()), 2),
            "Višek [kWh]": round(float(export_loss.sum()), 2),
            "Manko iz omrežja [kWh]": round(float(grid_import.sum()), 2),
        })

    summary_df = pd.DataFrame(summary_rows)

    return result_df, summary_df


def apply_monthly_shares(
    consumption_df: pd.DataFrame,
    generation_df: pd.DataFrame,
    monthly_shares: Dict[str, Dict[str, float]]
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Uporabi mesečne deleže in pripravi:
    - intervalne rezultate
    - povzetek po članih

    monthly_shares:
        {
            "2026-01": {"Član 1": 0.35, "Član 2": 0.65},
            ...
        }
    """
    cons, gen, member_columns = _prepare_common_inputs(consumption_df, generation_df)

    if "timestamp" not in cons.columns:
        raise ValueError("Za mesečne deleže mora imeti consumption_df stolpec 'timestamp'.")

    cons["timestamp"] = pd.to_datetime(cons["timestamp"], errors="coerce")
    if cons["timestamp"].isna().any():
        raise ValueError("V consumption_df so neveljavne časovne značke, zato mesečni izračun ni možen.")

    result_df = pd.DataFrame()
    result_df["timestamp"] = cons["timestamp"]

    if "Blok" in cons.columns:
        result_df["Blok"] = cons["Blok"]

    result_df["Mesec"] = cons["timestamp"].dt.to_period("M").astype(str)

    result_df["Skupna proizvodnja skupnosti"] = pd.to_numeric(
        gen["Skupna proizvodnja skupnosti"], errors="coerce"
    ).fillna(0.0)

    summary_accumulator = {
        member: {
            "Član skupnosti": member,
            "Povprečni mesečni delež [%]": 0.0,
            "Skupna poraba [kWh]": 0.0,
            "Dodeljena proizvodnja [kWh]": 0.0,
            "Neposredna raba [kWh]": 0.0,
            "Višek [kWh]": 0.0,
            "Manko iz omrežja [kWh]": 0.0,
        }
        for member in member_columns
    }

    monthly_share_values_for_avg = {member: [] for member in member_columns}

    for member in member_columns:
        shares_for_member = result_df["Mesec"].map(
            lambda m: float(monthly_shares.get(m, {}).get(member, 0.0))
        )

        consumption = pd.to_numeric(cons[member], errors="coerce").fillna(0.0)
        allocated = result_df["Skupna proizvodnja skupnosti"] * shares_for_member

        direct_use = np.minimum(consumption, allocated)
        export_loss = np.maximum(allocated - consumption, 0.0)
        grid_import = np.maximum(consumption - allocated, 0.0)

        result_df[f"{member} | Poraba"] = consumption
        result_df[f"{member} | Delež"] = shares_for_member
        result_df[f"{member} | Dodeljena proizvodnja"] = allocated
        result_df[f"{member} | Neposredna raba"] = direct_use
        result_df[f"{member} | Višek "] = export_loss
        result_df[f"{member} | Manko iz omrežja"] = grid_import

        summary_accumulator[member]["Skupna poraba [kWh]"] = round(float(consumption.sum()), 2)
        summary_accumulator[member]["Dodeljena proizvodnja [kWh]"] = round(float(allocated.sum()), 2)
        summary_accumulator[member]["Neposredna raba [kWh]"] = round(float(direct_use.sum()), 2)
        summary_accumulator[member]["Višek [kWh]"] = round(float(export_loss.sum()), 2)
        summary_accumulator[member]["Manko iz omrežja [kWh]"] = round(float(grid_import.sum()), 2)

        monthly_unique = (
            result_df[["Mesec"]]
            .assign(share=shares_for_member.values)
            .drop_duplicates(subset=["Mesec"])
        )
        monthly_share_values_for_avg[member] = monthly_unique["share"].tolist()

    summary_rows = []
    for member in member_columns:
        avg_share = 0.0
        share_values = monthly_share_values_for_avg.get(member, [])
        if share_values:
            avg_share = float(np.mean(share_values)) * 100.0

        row = summary_accumulator[member]
        row["Povprečni mesečni delež [%]"] = round(avg_share, 4)
        summary_rows.append(row)

    summary_df = pd.DataFrame(summary_rows)

    return result_df, summary_df