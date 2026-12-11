from __future__ import annotations

import numpy as np
import pandas as pd
from datetime import date, timedelta
from dateutil.easter import easter

# ======================================================
# ======
# TARIFE
# ============================================================

TARIFA_MOC_PO_OBDOBJU = {
    date(2025, 11, 1): {
        0: {1: 1.71126, 2: 0.91224, 3: 0.16297, 4: 0.00407, 5: 0.00000},
        1: {1: 2.61566, 2: 1.37830, 3: 0.18405, 4: 0.00150, 5: 0.00000},
        2: {1: 1.87985, 2: 1.05262, 3: 0.12837, 4: 0.00000, 5: 0.00000},
        3: {1: 0.95288, 2: 0.48956, 3: 0.06404, 4: 0.00000, 5: 0.00000},
    },
    date(2026, 3, 1): {
        0: {1: 3.82301, 2: 1.09230, 3: 0.28902, 4: 0.02436, 5: 0.00245},
        1: {1: 4.90409, 2: 1.29280, 3: 0.28782, 4: 0.01070, 5: 0.00175},
        2: {1: 3.93968, 2: 1.20210, 3: 0.25096, 4: 0.00447, 5: 0.00236},
        3: {1: 1.81419, 2: 0.55075, 3: 0.13672, 4: 0.00368, 5: 0.00165},
    },
}

# PISRS ANJP349, 1.-3. clen. Prenosni + distribucijski del.
_TARIFA_MOC_2027 = tuple(dict(enumerate(row, 1)) for row in (
    (3.23942, 1.86803, 0.68853, 0.17385, 0.00544),
    (4.04644, 2.56402, 0.65238, 0.10021, 0.00184),
    (3.26994, 2.07242, 0.63467, 0.06192, 0.00216),
    (2.17577, 1.38106, 0.47360, 0.04870, 0.00172),
    (0.93295, 0.47729, 0.26079, 0.03307, 0.00104),
))
_CB1_JAN_FEB_2027 = (2.26759, 2.83251, 2.28896, 1.52304, 0.65307)
_CB1_NOV_DEC_2027 = (2.91547, 3.64180, 2.94295, 1.95819, 0.83965)


def skupine_za_leto(leto: int) -> tuple[int, ...]:
    return (0, 1, 2, 3, 4) if leto == 2027 else (0, 1, 2, 3)


def tarifa_moc_za_mesec(leto: int, mesec: int, skupina: int) -> dict[int, float]:
    target = date(leto, mesec, 1)
    if leto > 2027:
        raise ValueError(f"Tarifne postavke za {leto} niso vnesene.")
    if skupina not in skupine_za_leto(leto):
        raise ValueError(f"Tarife za skupino {skupina} v letu {leto} niso vnesene.")
    if leto == 2027:
        tarife = _TARIFA_MOC_2027[skupina].copy()
        if mesec in (1, 2):
            tarife[1] = _CB1_JAN_FEB_2027[skupina]
        elif mesec in (11, 12):
            tarife[1] = _CB1_NOV_DEC_2027[skupina]
        return tarife
    kandidati = [d for d in TARIFA_MOC_PO_OBDOBJU if d <= target]
    if not kandidati:
        raise ValueError(f"Ni tarif za {target}")
    veljavnost = max(kandidati)
    return TARIFA_MOC_PO_OBDOBJU[veljavnost][skupina]



# ============================================================
# MINIMALNA MOČ
# ============================================================

MIN_MOC_3F_LOOKUP = {
    11.0: 2.8, 14.0: 2.8, 17.0: 3.4, 22.0: 4.4,
    24.0: 4.8, 28.0: 5.6, 35.0: 7.0, 43.0: 8.6,
}

def minimalna_moc_3f_od_2026(Ppr_kw: float) -> float:
    Ppr = float(Ppr_kw)

    if Ppr > 43.0:
        return max(0.15 * Ppr, 8.6)

    Pk = round(Ppr, 1)
    if Pk in MIN_MOC_3F_LOOKUP:
        return float(MIN_MOC_3F_LOOKUP[Pk])

    return max(0.20 * Ppr, 2.8)

# ============================================================
# BLOKI
# ============================================================

blok_def = {
    ("VISJA", "delovni"): {1: [(7,14),(16,20)],2:[(6,7),(14,16),(20,22)],3:[(0,6),(22,24)]},
    ("VISJA", "prost"):   {2: [(7,14),(16,20)],3:[(6,7),(14,16),(20,22)],4:[(0,6),(22,24)]},
    ("NIZJA", "delovni"): {2: [(7,14),(16,20)],3:[(6,7),(14,16),(20,22)],4:[(0,6),(22,24)]},
    ("NIZJA", "prost"):   {3: [(7,14),(16,20)],4:[(6,7),(14,16),(20,22)],5:[(0,6),(22,24)]},
}

# ANJP192, Priloga 2, razpored v uporabi od 1. 1. 2027.
_BLOKI_OD_2027 = {
    ("VISJA", "delovni"): {1: [(6, 12), (17, 20)], 2: [(12, 17), (20, 22)], 3: [(0, 6), (22, 24)]},
    ("VISJA", "prost"): {3: [(6, 12), (17, 22)], 4: [(0, 6), (12, 17), (22, 24)]},
    ("NIZJA", "delovni"): {3: [(6, 12), (17, 22)], 4: [(12, 17)], 5: [(0, 6), (22, 24)]},
    ("NIZJA", "prost"): {4: [(6, 12), (17, 22)], 5: [(0, 6), (12, 17), (22, 24)]},
}


def aktivni_bloki_za_mesec(leto: int, mesec: int) -> list[int]:
    sezona = "VISJA" if date(leto, mesec, 1).month in (1, 2, 11, 12) else "NIZJA"
    urnik = _BLOKI_OD_2027 if leto >= 2027 else blok_def
    return sorted(set(urnik[sezona, "delovni"]) | set(urnik[sezona, "prost"]))


def minimalna_moc_3f(Ppr_kw: float, leto: int) -> float:
    """Minimum CB1. Monotonost prenese spodnjo mejo na nadaljnje bloke."""
    p = float(Ppr_kw)
    if leto <= 2026:
        return minimalna_moc_3f_od_2026(p)
    if not np.isfinite(p) or p <= 0:
        raise ValueError("Prikljucna moc mora biti pozitivno koncno stevilo.")
    if p <= 43:
        return max(0.20 * p, 2.8)
    return (0.20 if leto == 2027 else 0.25) * p  # ANJP313, 12. in 56.c (s stresico)


def slovenski_dela_prosti_dnevi(year: int) -> set[date]:
    easter_monday = easter(year) + timedelta(days=1)

    return {
        date(year, 1, 1),
        date(year, 1, 2),
        date(year, 2, 8),
        easter_monday,
        date(year, 4, 27),
        date(year, 5, 1),
        date(year, 5, 2),
        date(year, 6, 25),
        date(year, 8, 15),
        date(year, 10, 31),
        date(year, 11, 1),
        date(year, 12, 25),
        date(year, 12, 26),
    }

def dodaj_bloke(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    dt = df["datetime"]
    h = dt.dt.hour + dt.dt.minute / 60.0

    df["year"] = dt.dt.year
    df["month"] = dt.dt.month
    df["sezona"] = np.where(df["month"].isin([11, 12, 1, 2]), "VISJA", "NIZJA")

    prazniki_po_letu = {
        int(y): slovenski_dela_prosti_dnevi(int(y))
        for y in sorted(df["year"].unique())
    }

    je_praznik = dt.dt.date.map(lambda d: d in prazniki_po_letu[d.year])
    je_dela_prost_dan = (dt.dt.weekday >= 5) | je_praznik

    df["tip_dneva"] = np.where(je_dela_prost_dan, "prost", "delovni")
    df["blok"] = np.nan

    for leto_mask, urnik in ((df["year"] < 2027, blok_def), (df["year"] >= 2027, _BLOKI_OD_2027)):
        for (sezona, tip), mapping in urnik.items():
            base = leto_mask & (df["sezona"] == sezona) & (df["tip_dneva"] == tip)
            for b, intervals in mapping.items():
                for zacetek, konec in intervals:
                    df.loc[base & (h >= zacetek) & (h < konec), "blok"] = b
    return df.dropna(subset=["blok"]).astype({"blok": int})

def premakni_leto_meritev(df, year):
    df = df.copy()

    def _shift(d):
        try:
            return d.replace(year=year)
        except ValueError:
            if d.month == 2 and d.day == 29:
                return d.replace(year=year, day=28)
            raise

    df["datetime"] = pd.to_datetime(df["datetime"]).apply(_shift)
    df["year"] = df["datetime"].dt.year
    df["month"] = df["datetime"].dt.month
    return df

# ============================================================
# FAKTOR
# ============================================================

def faktor_ex(leto:int)->float:
    if leto in (2024,2025): return 0.90
    if leto in (2026,2027): return 1.05
    return 1.20

# ============================================================
# OVE + SPTE
# ============================================================

# Polni prispevek OVE+SPTE [EUR/kW/mesec], brez DDV
OVE_TARIFA_POLNA = {
    1: 0.77562,  # Gospodinjski odjemalci, NN izvod 400/230 V
    2: 1.23398,  # Ostali odjem brez merjenja moci, NN izvod 400/230 V
    3: 2.19296,  # Ostali odjem s prikljucno mocjo nad 43 kW, NN izvod 400/230 V
    4: 2.45255,  # NN na zbiralnici NN v TP SN/NN
    5: 3.44078,  # SN izvod 35, 20 in 10 kV
    6: 4.42816,  # SN na zbiralnici SN v RTP VN/SN
    7: 2.97160,  # VN izvod 400, 220 in 110 kV
}

# Znizani prispevek OVE+SPTE [EUR/kW/mesec], brez DDV
# Velja samo za upravicene odjemalce.
OVE_TARIFA_ZNIZANA = {
    3: 0.65789,
    4: 0.73577,
    5: 1.03223,
    6: 1.32845,
    7: 0.89148,
}

OVE_SKUPINA_OPIS = {
    1: "Gospodinjski odjemalci - NN izvod 400/230 V",
    2: "Ostali odjem brez merjenja moci - NN izvod 400/230 V",
    3: "Ostali odjem nad 43 kW - NN izvod 400/230 V",
    4: "NN na zbiralnici NN v TP SN/NN",
    5: "SN izvod 35, 20 in 10 kV",
    6: "SN na zbiralnici SN v RTP VN/SN",
    7: "VN izvod 400, 220 in 110 kV",
}

def doloci_ove_tarifo(ove_skupina: int, znizani: bool = False) -> float:
    """
    Vrne tarifno postavko OVE+SPTE v EUR/kW/mesec.

    ove_skupina:
        1..7 po aktu OVE+SPTE

    znizani:
        True samo za upravicene odjemalce.
        Znizani prispevek obstaja za skupine 3, 4, 5, 6, 7.
    """
    ove_skupina = int(ove_skupina)

    if znizani:
        if ove_skupina not in OVE_TARIFA_ZNIZANA:
            raise ValueError(
                f"Znižani OVE+SPTE prispevek ni določen za OVE+SPTE skupino {ove_skupina}."
            )
        return float(OVE_TARIFA_ZNIZANA[ove_skupina])

    if ove_skupina not in OVE_TARIFA_POLNA:
        raise ValueError(f"Neznana OVE+SPTE skupina: {ove_skupina}")

    return float(OVE_TARIFA_POLNA[ove_skupina])


def ove_blok_za_mesec(m: int) -> int:
    """
    Za 15-minutno merjene odjemalce:
    - višja sezona: blok 1
    - nižja sezona: blok 2
    """
    return 1 if int(m) in (11, 12, 1, 2) else 2


# ============================================================
# OPTIMIZACIJA CORE
# ============================================================

def prepare_block_excess_cache(df):
    return {
        "values": df["Value"].to_numpy(dtype=float)
    }

def penal_kw(values: np.ndarray, dog_kw: float, Ppr_kw: float | None = None) -> float:
    excess = np.clip(values.astype(float) - float(dog_kw), 0.0, None)
    cex = float(np.sqrt(np.square(excess).sum()))

    if Ppr_kw is not None:
        cex = min(cex, max(float(Ppr_kw) - float(dog_kw), 0.0))

    return cex

def strosek_mesec_blok_brez_energije_fast(
    cache,
    blok,
    C,
    tarifa,
    meta,
    Ppr_kw: float | None = None,
    obracunaj_penal: bool = True
):
    P_cost = tarifa[blok] * C

    if obracunaj_penal:
        Cex = penal_kw(
            cache["values"],
            dog_kw=C,
            Ppr_kw=Ppr_kw
        )
        pen = meta[blok]["F_ex"] * meta[blok]["T_C"] * Cex
    else:
        pen = 0.0

    return {
        "total": P_cost + pen,
        "moc": P_cost,
        "penal": pen
    }

def normaliziraj_schedule(
    schedule: dict[int, float],
    blocks: list[int],
    P_min_global: float,
    Ppr_kw: float
) -> dict[int, float]:
    """
    Poskrbi, da je schedule:
    - >= P_min_global
    - <= Ppr_kw
    - monotono naraščajoč po blokih: b+1 >= b
    """
    out = {}
    prev = float(P_min_global)

    for b in blocks:
        x = float(schedule.get(b, prev))
        x = max(x, P_min_global, prev)
        x = min(x, Ppr_kw)
        out[int(b)] = round(x, 1)
        prev = out[int(b)]

    return out

def optimiziraj_mesec_po_blokih_fast(df_month,schedule_oper_month,P_min_global,tarifa_moc,df_by_block,block_cache,block_meta,step=0.1,window_kw=1,coarse_step_kw=50):
    results=[]
    for blok,df_mb in df_by_block.items():
        lo=P_min_global
        hi=schedule_oper_month[blok]
        P=np.arange(lo,hi+1e-9,step)

        best=None
        best_cost=np.inf
        for p in P:
            c=strosek_mesec_blok_brez_energije_fast(block_cache[blok],blok,p,tarifa_moc,block_meta)["total"]
            if c<best_cost:
                best_cost=c
                best=p

        results.append({
            "year":df_month["year"].iloc[0],
            "month":df_month["month"].iloc[0],
            "blok":blok,
            "P_opt_kW":best,
            "cost_total":best_cost
        })

    return pd.DataFrame(results), len(results)

def _strosek_mreze_2027(values, grid, tarifa, faktor, ppr):
    """Izracun po odsekih omeji pomnilnik; uporabi dejanske razlike moci."""
    out = np.empty(len(grid))
    for i in range(0, len(grid), 1024):
        p = grid[i:i + 1024]
        excess = np.maximum(values[None, :] - p[:, None], 0.0)
        cex = np.minimum(np.sqrt(np.einsum("ij,ij->i", excess, excess)), ppr - p)
        out[i:i + len(p)] = tarifa * (p + faktor * np.maximum(cex, 0.0))
    return out


def _optimiziraj_moc_2027(df, baseline, tarifa, ppr, pmin):
    """Natancen diskretni optimum na dopustni mrezi 0,1 kW."""
    year, month = int(df["year"].iloc[0]), int(df["month"].iloc[0])
    blocks = aktivni_bloki_za_mesec(year, month)
    if set(df["blok"]) != set(blocks) or not set(blocks).issubset(baseline):
        raise ValueError("Manjkajo meritve ali izhodiscne moci za koledarsko aktivne bloke.")
    ppr, pmin = float(ppr), max(float(pmin), minimalna_moc_3f(ppr, year))
    lo, hi = int(np.ceil(10 * pmin - 1e-9)), int(np.floor(10 * ppr + 1e-9))
    if lo > hi:
        raise ValueError("Ni dopustne dogovorjene moci na mrezi 0,1 kW.")
    grid = np.arange(lo, hi + 1) / 10.0
    indices = np.arange(len(grid))
    vals = {int(b): g["Value"].to_numpy(dtype=float) for b, g in df.groupby("blok")}
    if any(not np.isfinite(v).all() for v in vals.values()):
        raise ValueError("Meritve vsebujejo neveljavne vrednosti moci.")
    factor = faktor_ex(year)
    parent, cost = {}, None
    for b in blocks:
        c = _strosek_mreze_2027(vals[b], grid, tarifa[b], factor, ppr)
        if cost is not None:
            prefix = np.minimum.accumulate(cost)
            parent[b] = np.maximum.accumulate(np.where(cost == prefix, indices, 0))
            c += prefix
        cost = c
    j = int(np.argmin(cost))
    rows = []
    for b in reversed(blocks):
        p = float(grid[j])
        cap = p * tarifa[b]
        pen = penal_kw(vals[b], p, ppr) * tarifa[b] * factor
        rows.append(dict(year=year, month=month, blok=b, P_opt_kW=p,
                         cost_total=cap + pen, cost_moc=cap, cost_penal=pen))
        if b in parent:
            j = int(parent[b][j])
    return pd.DataFrame(rows[::-1]), len(blocks) * len(grid)


def ohrani_operaterjevo_moc(rez_oper):
    return rez_oper.rename(columns={"P_oper_kW": "P_opt_kW", "cost_total_oper": "cost_total",
                                    "cost_moc_oper": "cost_moc", "cost_penal_oper": "cost_penal"}).copy()


def optimiziraj_mesec_global(
    df_month,
    schedule_oper_month,
    P_min_global,
    tarifa_moc,
    Ppr_kw,
    ove_skupina,
    ove_znizani=False,
    coarse_step=50.0,
    fine_step=10.0,
    passes=2
):
    if int(df_month["year"].iloc[0]) == 2027:
        return _optimiziraj_moc_2027(df_month, schedule_oper_month, tarifa_moc, Ppr_kw, P_min_global)
    F_ex = faktor_ex(int(df_month["year"].iloc[0]))
    mesec = int(df_month["month"].iloc[0])

    # OVE/SPTE del objective funkcije
    blok_ove = ove_blok_za_mesec(mesec)
    tarifa_ove = doloci_ove_tarifo(ove_skupina, ove_znizani)

    blocks = sorted(int(b) for b in schedule_oper_month.keys())

    df_by_block = {
        int(b): g.copy()
        for b, g in df_month.groupby("blok", sort=False)
    }

    values_by_block = {
        b: df_by_block[b]["Value"].to_numpy(dtype=float)
        for b in blocks
    }

    def compute_total_cost(schedule_in):
        schedule = normaliziraj_schedule(
            schedule_in,
            blocks=blocks,
            P_min_global=P_min_global,
            Ppr_kw=Ppr_kw
        )

        # 1) strošek dogovorjene moči
        cap_cost = sum(schedule[b] * tarifa_moc[b] for b in blocks)

        # 2) penal
        penal_cost = 0.0
        for b in blocks:
            Cex = penal_kw(
                values_by_block[b],
                dog_kw=schedule[b],
                Ppr_kw=Ppr_kw
            )
            penal_cost += Cex * tarifa_moc[b] * F_ex

        # 3) OVE/SPTE
        ove_cost = schedule.get(blok_ove, 0.0) * tarifa_ove

        # optimizer minimizira isti total kot ga kasneje prikazuješ
        total_cost_with_ove = cap_cost + penal_cost + ove_cost

        return schedule, total_cost_with_ove

    best, best_cost = compute_total_cost(schedule_oper_month)
    evals = 1

    for step in (coarse_step, fine_step):
        for _ in range(passes):
            improved = False

            for b in blocks:
                candidates = np.arange(P_min_global, Ppr_kw + 1e-9, step)

                for p in candidates:
                    trial = best.copy()
                    trial[b] = float(p)

                    trial, cost = compute_total_cost(trial)
                    evals += 1

                    if cost + 1e-9 < best_cost:
                        best = trial
                        best_cost = cost
                        improved = True

            if not improved:
                break

    rows = []
    for b in blocks:
        cap_cost = best[b] * tarifa_moc[b]
        penal_cost = penal_kw(
            values_by_block[b],
            dog_kw=best[b],
            Ppr_kw=Ppr_kw
        ) * tarifa_moc[b] * F_ex

        # cost_total tukaj ostane BREZ OVE,
        # ker OVE kasneje še vedno prišteješ v GUI
        rows.append({
            "year": int(df_month["year"].iloc[0]),
            "month": int(df_month["month"].iloc[0]),
            "blok": b,
            "P_opt_kW": best[b],
            "cost_total": cap_cost + penal_cost
        })

    return pd.DataFrame(rows), evals

def izracun_operater_mesec(
    df_month,
    schedule_oper_month,
    tarifa_moc,
    df_by_block,
    block_cache,
    block_meta,
    Ppr_kw: float | None = None,
    obracunaj_penal: bool = True
):
    year = int(df_month["year"].iloc[0])
    month = int(df_month["month"].iloc[0])

    rows = []
    for blok in sorted(df_month["blok"].unique().tolist()):
        blok = int(blok)

        if blok not in schedule_oper_month:
            continue
        if blok not in df_by_block:
            continue
        if blok not in block_cache:
            continue
        if blok not in block_meta:
            continue

        P_oper = float(schedule_oper_month[blok])
        c = strosek_mesec_blok_brez_energije_fast(
            block_cache[blok],
            blok,
            P_oper,
            tarifa_moc,
            block_meta,
            Ppr_kw=Ppr_kw,
            obracunaj_penal=obracunaj_penal
        )

        rows.append({
            "year": year,
            "month": month,
            "blok": blok,
            "P_oper_kW": P_oper,
            "cost_total_oper": float(c["total"]),
            "cost_moc_oper": float(c["moc"]),
            "cost_penal_oper": float(c["penal"]),
        })

    return pd.DataFrame(rows).sort_values(["year", "month", "blok"]).reset_index(drop=True)

# ============================================================
# EXCEL HELPERS (GUI needs)
# ============================================================

def preberi_meritve_excel(path):
    df = pd.read_excel(path).copy()
    df.columns = [str(c).strip() for c in df.columns]

    # -------------------------
    # Value stolpec
    # -------------------------
    val_col = None
    for c in df.columns:
        cl = c.lower()
        if cl in ("value", "vrednost"):
            val_col = c
            break

    if val_col is None:
        raise ValueError("Ne najdem stolpca Value/Vrednost v meritvah.")

    # -------------------------
    # Datum / timestamp stolpec
    # -------------------------
    dt_col = None
    for cand in ("timestamp", "datetime", "datumcas", "datum_cas", "datum čas", "datum"):
        for c in df.columns:
            if c.lower() == cand:
                dt_col = c
                break
        if dt_col is not None:
            break

    if dt_col is None:
        dt_col = df.columns[0]

    # -------------------------
    # Parse
    # -------------------------
    df["__base_dt"] = pd.to_datetime(df[dt_col], errors="coerce", dayfirst=True)
    df["Value"] = pd.to_numeric(df[val_col], errors="coerce")

    df = df.dropna(subset=["__base_dt", "Value"]).copy()

    # -------------------------
    # Če ni ure, jo rekonstruiraj
    # -------------------------
    only_midnight = (
        df["__base_dt"].dt.hour.eq(0).all()
        and df["__base_dt"].dt.minute.eq(0).all()
        and df["__base_dt"].dt.second.eq(0).all()
    )

    if only_midnight:
        day_key = df["__base_dt"].dt.normalize()

        # 0,1,2,... znotraj istega dne
        slot_idx = day_key.groupby(day_key, sort=False).cumcount()

        # samo warning, ne fail
        counts = day_key.value_counts().sort_index()
        bad_days = counts[~counts.isin([92, 96, 100])]
        if not bad_days.empty:
            print("OPOZORILO - dnevi z neobicajnim stevilom vrstic:", bad_days.to_dict())

        df["datetime"] = day_key + pd.to_timedelta(slot_idx * 15, unit="m")
    else:
        df["datetime"] = df["__base_dt"]

    df = df.drop(columns="__base_dt").reset_index(drop=True)
    return df

def preberi_dogovorjene_moci_operator(path, sheet_name=None):
    xls = pd.ExcelFile(path)

    # 👇 najdi pravi sheet ignoriraj presledke
    for s in xls.sheet_names:
        if "dogovorjene_moci_operator" in s.lower().replace(" ", ""):
            return pd.read_excel(xls, sheet_name=s)

    # fallback
    return pd.read_excel(xls, sheet_name=xls.sheet_names[0])

def izberi_schedule_za_mesec(df, year, month):
    df = df.copy()

    meseci = {
        1: "Januar", 2: "Februar", 3: "Marec", 4: "April",
        5: "Maj", 6: "Junij", 7: "Julij", 8: "Avgust",
        9: "September", 10: "Oktober", 11: "November", 12: "December"
    }

    mesec_ime = meseci.get(month)

    df = df[df["Mesec"] == mesec_ime]

    if df.empty:
        raise ValueError(f"Ni podatkov za {mesec_ime}")

    df["blok"] = (
        df["Zaračunljiv element"]
        .str.extract(r"blok (\d)", expand=False)
        .astype(int)
    )

    df["P_oper_kW"] = pd.to_numeric(df["Količina"], errors="coerce")

    return {int(k): float(v) for k, v in zip(df["blok"], df["P_oper_kW"])}