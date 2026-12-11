import pandas as pd


def rebalance_shares_with_locks(df_shares: pd.DataFrame) -> pd.DataFrame:
    """
    Preračuna deleže na 100 %, pri čemer zaklenjenih deležev ne spreminja.
    Nezaklenjene prerazporedi sorazmerno glede na trenutne vrednosti.
    Če so vsi nezaklenjeni 0, jih razdeli enakomerno.
    """
    df = df_shares.copy()

    df["Delež [%]"] = pd.to_numeric(df["Delež [%]"], errors="coerce").fillna(0.0)

    if "Zakleni delež" not in df.columns:
        df["Zakleni delež"] = False

    df["Zakleni delež"] = df["Zakleni delež"].fillna(False).astype(bool)

    locked_mask = df["Zakleni delež"]
    unlocked_mask = ~locked_mask

    locked_sum = float(df.loc[locked_mask, "Delež [%]"].sum())

    if locked_sum > 100.0 + 1e-9:
        raise ValueError(
            f"Vsota zaklenjenih deležev je {locked_sum:.4f} %, kar je več kot 100 %."
        )

    remaining = 100.0 - locked_sum

    if unlocked_mask.sum() == 0:
        if abs(locked_sum - 100.0) > 0.01:
            raise ValueError(
                f"Vsi deleži so zaklenjeni, njihova vsota pa ni 100 % "
                f"(trenutno {locked_sum:.4f} %)."
            )
        df["Delež [%]"] = df["Delež [%]"].round(4)
        return df

    unlocked_values = df.loc[unlocked_mask, "Delež [%]"].copy()
    unlocked_sum = float(unlocked_values.sum())

    if unlocked_sum > 0:
        df.loc[unlocked_mask, "Delež [%]"] = unlocked_values / unlocked_sum * remaining
    else:
        df.loc[unlocked_mask, "Delež [%]"] = remaining / unlocked_mask.sum()

    df["Delež [%]"] = df["Delež [%]"].round(4)

    diff = 100.0 - float(df["Delež [%]"].sum())
    if abs(diff) > 0:
        if unlocked_mask.sum() > 0:
            first_idx = df.index[unlocked_mask][0]
        else:
            first_idx = df.index[0]

        df.loc[first_idx, "Delež [%]"] = round(
            float(df.loc[first_idx, "Delež [%]"]) + diff,
            4
        )

    return df


def build_initial_shares_editor_df(consumption_df: pd.DataFrame, optimal_shares: dict) -> pd.DataFrame:
    member_columns = [
        col for col in consumption_df.columns
        if col not in ["timestamp", "Skupna poraba skupnosti", "Blok"]
    ]

    return pd.DataFrame([
        {
            "Član skupnosti": member,
            "Delež [%]": round(float(optimal_shares.get(member, 0.0)) * 100.0, 4),
            "Zakleni delež": False
        }
        for member in member_columns
    ])


def build_generation_df_for_optimization(generation_df: pd.DataFrame) -> pd.DataFrame:
    df = generation_df.copy()
    generation_cols = [c for c in df.columns if c != "timestamp"]
    df["Skupna proizvodnja skupnosti"] = df[generation_cols].sum(axis=1)
    return df


def build_generation_preview_df(consumption_df: pd.DataFrame, generation_df: pd.DataFrame) -> pd.DataFrame:
    cons_df = consumption_df.copy()
    gen_df = generation_df.copy()

    min_rows = min(len(cons_df), len(gen_df))

    cons_df = cons_df.iloc[:min_rows].reset_index(drop=True)
    gen_df = gen_df.iloc[:min_rows].reset_index(drop=True)

    if "timestamp" in gen_df.columns:
        gen_df = gen_df.drop(columns=["timestamp"])

    temp_prepared_df = pd.concat([cons_df, gen_df], axis=1)

    generation_cols_only = [
        col for col in gen_df.columns
        if col in temp_prepared_df.columns
    ]

    temp_prepared_df["Skupna proizvodnja skupnosti"] = temp_prepared_df[
        generation_cols_only
    ].sum(axis=1)

    return temp_prepared_df