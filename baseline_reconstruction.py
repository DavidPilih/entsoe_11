import io
import numpy as np
import pandas as pd


def _battery_limits(power_kw, capacity_kwh, interval_h=0.25, soc_min=0.10, soc_max=0.90, initial_soc=0.50):
    p = max(float(power_kw), 0.0)
    cap = max(float(capacity_kwh), 0.0)
    return p * interval_h, cap * soc_min, cap * soc_max, cap * initial_soc


def simulate_self_consumption_battery(gross_load_kwh, pv_kwh, power_kw, capacity_kwh,
                                      charge_eff=0.95, discharge_eff=0.95, interval_h=0.25,
                                      soc_min=0.10, soc_max=0.90, initial_soc=0.50):
    load = np.asarray(gross_load_kwh, dtype=float)
    pv = np.asarray(pv_kwh, dtype=float)
    max_e, soc_min, soc_max, soc = _battery_limits(power_kw, capacity_kwh, interval_h, soc_min, soc_max, initial_soc)
    charge = np.zeros(len(load)); discharge = np.zeros(len(load)); soc_path = np.zeros(len(load))
    for i in range(len(load)):
        surplus = max(pv[i] - load[i], 0.0)
        deficit = max(load[i] - pv[i], 0.0)
        if surplus > 0 and soc < soc_max:
            grid_charge = min(surplus, max_e, (soc_max - soc) / max(charge_eff, 1e-9))
            charge[i] = grid_charge
            soc += grid_charge * charge_eff
        elif deficit > 0 and soc > soc_min:
            delivered = min(deficit, max_e, (soc - soc_min) * discharge_eff)
            discharge[i] = delivered
            soc -= delivered / max(discharge_eff, 1e-9)
        soc_path[i] = soc
    return charge, discharge, soc_path


def reconstruct_self_consumption_baseline(import_kwh, export_kwh, pv_kwh, power_kw, capacity_kwh,
                                           iterations=12, charge_eff=0.95, discharge_eff=0.95,
                                           soc_min=0.10, soc_max=0.90, initial_soc=0.50):
    imp = np.asarray(import_kwh, dtype=float); exp = np.asarray(export_kwh, dtype=float); pv = np.asarray(pv_kwh, dtype=float)
    meter_net = imp - exp
    gross = np.clip(meter_net + pv, 0.0, None)
    for _ in range(max(int(iterations), 1)):
        charge, discharge, soc = simulate_self_consumption_battery(gross, pv, power_kw, capacity_kwh, charge_eff, discharge_eff, soc_min=soc_min, soc_max=soc_max, initial_soc=initial_soc)
        updated = np.clip(meter_net + pv - charge + discharge, 0.0, None)
        if np.max(np.abs(updated - gross)) < 1e-7:
            gross = updated; break
        gross = 0.5 * gross + 0.5 * updated
    charge, discharge, soc = simulate_self_consumption_battery(gross, pv, power_kw, capacity_kwh, charge_eff, discharge_eff, soc_min=soc_min, soc_max=soc_max, initial_soc=initial_soc)
    return pd.DataFrame({"Bruto poraba objekta": gross, "Sintetično polnjenje BHEE": charge,
                         "Sintetično praznjenje BHEE": discharge, "Sintetični SoC BHEE": soc})


def load_idc_prices_xlsx(file_bytes):
    """Prebere privzeti 15-min cenovni profil in ga normalizira na 96 intervalov/dan.

    Podprta sta stari BSP IDC format in novi SPOT format (Časovnica CET, SPOT).
    Pri jesenskem DST podvojene lokalne intervale združi s povprečjem cen.
    Pri spomladanskem DST manjkajoče lokalne intervale dopolni z linearno
    interpolacijo med sosednjima znanima cenama. Rezultat je vedno lokalni,
    timezone-naive profil, primeren za 96-intervalni model aplikacije.
    """
    df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=0)

    if {"Časovnica CET", "SPOT"}.issubset(df.columns):
        ts = pd.to_datetime(df["Časovnica CET"], errors="coerce")
        price = pd.to_numeric(df["SPOT"], errors="coerce")
    elif {"Delivery Date", "Volume Weighted Average Price"}.issubset(df.columns):
        # Legacy BSP export: pretvori UTC v lokalni slovenski čas, nato ga
        # normaliziramo na aplikacijski model 96 intervalov na koledarski dan.
        utc_ts = pd.to_datetime(
            df["Delivery Date"].astype(str).str.replace(" UTC", "", regex=False),
            utc=True, errors="coerce"
        )
        ts = utc_ts.dt.tz_convert("Europe/Ljubljana").dt.tz_localize(None)
        price = pd.to_numeric(df["Volume Weighted Average Price"], errors="coerce")
    else:
        raise ValueError(
            "Cenovni Excel mora vsebovati 'Časovnica CET' + 'SPOT' ali "
            "'Delivery Date' + 'Volume Weighted Average Price'."
        )

    raw = pd.DataFrame({"timestamp": ts, "price_eur_mwh": price}).dropna()
    if raw.empty:
        raise ValueError("Cenovni Excel ne vsebuje veljavnih časovnih podatkov.")

    # Jesenski DST: isti lokalni 15-min timestamp se pojavi dvakrat.
    # Za 96-intervalni model uporabimo aritmetično sredino obeh cen.
    out = (raw.groupby("timestamp", as_index=False)["price_eur_mwh"]
              .mean()
              .sort_values("timestamp"))

    first_day = out["timestamp"].min().normalize()
    last_day = out["timestamp"].max().normalize()
    full_index = pd.date_range(first_day, last_day + pd.Timedelta(hours=23, minutes=45), freq="15min")
    out = out.set_index("timestamp").reindex(full_index)

    # Spomladanski DST (in morebitne posamezne vrzeli): ceno ocenimo med
    # najbližjima znanima intervaloma. Ne spreminjamo originalnega Excela.
    out["price_eur_mwh"] = out["price_eur_mwh"].interpolate(method="time", limit_direction="both")
    out.index.name = "timestamp"
    return out.reset_index()

def simulate_price_battery(timestamps, prices_eur_mwh, power_kw, capacity_kwh,
                           charge_eff=0.95, discharge_eff=0.95, interval_h=0.25,
                           soc_min=0.10, soc_max=0.90, initial_soc=0.50):
    ts = pd.to_datetime(pd.Series(timestamps), utc=True, errors="coerce")
    prices = np.asarray(prices_eur_mwh, dtype=float)
    max_e, soc_min, soc_max, soc = _battery_limits(power_kw, capacity_kwh, interval_h, soc_min, soc_max, initial_soc)
    charge = np.zeros(len(prices)); discharge = np.zeros(len(prices)); soc_path = np.zeros(len(prices))
    days = ts.dt.date
    low = pd.Series(prices).groupby(days).transform(lambda s: s.quantile(0.25)).to_numpy()
    high = pd.Series(prices).groupby(days).transform(lambda s: s.quantile(0.75)).to_numpy()
    for i, price in enumerate(prices):
        if not np.isfinite(price):
            soc_path[i] = soc; continue
        if price <= low[i] and soc < soc_max:
            e = min(max_e, (soc_max - soc) / max(charge_eff, 1e-9)); charge[i] = e; soc += e * charge_eff
        elif price >= high[i] and soc > soc_min:
            e = min(max_e, (soc - soc_min) * discharge_eff); discharge[i] = e; soc -= e / max(discharge_eff, 1e-9)
        soc_path[i] = soc
    return charge, discharge, soc_path


def reconstruct_dynamic_baseline(import_kwh, export_kwh, pv_kwh, timestamps, idc_prices,
                                 power_kw, capacity_kwh, charge_eff=0.95, discharge_eff=0.95,
                                 soc_min=0.10, soc_max=0.90, initial_soc=0.50):
    raw_ts = pd.to_datetime(pd.Series(timestamps), errors="coerce")
    # Aplikacija uporablja koledarski 96-intervalni lokalni profil. Tudi privzete
    # cene so ob branju normalizirane na isti lokalni, timezone-naive časovni indeks.
    if getattr(raw_ts.dt, "tz", None) is not None:
        target_ts = raw_ts.dt.tz_convert("Europe/Ljubljana").dt.tz_localize(None)
    else:
        target_ts = raw_ts
    p = idc_prices.copy(); p["timestamp"] = pd.to_datetime(p["timestamp"], errors="coerce")
    if getattr(p["timestamp"].dt, "tz", None) is not None:
        p["timestamp"] = p["timestamp"].dt.tz_convert("Europe/Ljubljana").dt.tz_localize(None)
    aligned = pd.DataFrame({"timestamp": target_ts}).merge(p, on="timestamp", how="left")
    if aligned["price_eur_mwh"].isna().any():
        n = int(aligned["price_eur_mwh"].isna().sum())
        raise ValueError(f"IDC cen ni mogoče poravnati z {n} intervali uporabniškega profila.")
    charge, discharge, soc = simulate_price_battery(target_ts, aligned["price_eur_mwh"], power_kw, capacity_kwh, charge_eff, discharge_eff, soc_min=soc_min, soc_max=soc_max, initial_soc=initial_soc)
    meter_net = np.asarray(import_kwh, float) - np.asarray(export_kwh, float)
    pv = np.asarray(pv_kwh, float)
    gross = np.clip(meter_net + pv - charge + discharge, 0.0, None)
    return pd.DataFrame({"Bruto poraba objekta": gross, "Sintetično polnjenje BHEE": charge,
                         "Sintetično praznjenje BHEE": discharge, "Sintetični SoC BHEE": soc,
                         "IDC cena [€/MWh]": aligned["price_eur_mwh"].to_numpy()})


def reconstruct_measured_battery_baseline(import_kwh, export_kwh, pv_kwh,
                                            charge_kwh, discharge_kwh):
    """Rekonstruira bruto porabo, ko je zgodovinski tok BHEE dejansko izmerjen.

    Predznakovna konvencija na vhodu je že razdeljena na pozitivna tokova:
    ``charge_kwh`` poveča neto prevzem, ``discharge_kwh`` pa ga zmanjša.
    Zato velja energijska bilanca:

        bruto poraba = (A+ - A-) + SE - polnjenje + praznjenje

    Funkcija ne ugiba izkoristkov, ker predpostavlja AC telemetrijo BHEE na isti
    strani merjenja kot uporabniški profil.
    """
    imp = np.asarray(import_kwh, dtype=float)
    exp = np.asarray(export_kwh, dtype=float)
    pv = np.asarray(pv_kwh, dtype=float)
    charge = np.asarray(charge_kwh, dtype=float)
    discharge = np.asarray(discharge_kwh, dtype=float)
    n = min(len(imp), len(exp), len(pv), len(charge), len(discharge))
    gross = np.clip(
        imp[:n] - exp[:n] + pv[:n] - charge[:n] + discharge[:n],
        0.0,
        None,
    )
    return pd.DataFrame({
        "Bruto poraba objekta": gross,
        "Izmerjeno polnjenje BHEE": charge[:n],
        "Izmerjeno praznjenje BHEE": discharge[:n],
    })


def activation_mask_15min(timestamps, active_from):
    """Maska intervalov, aktivnih od koledarskega datuma/časa dalje.

    Časovna značka aplikacije predstavlja konec 15-min intervala, zato datum
    2025-07-01 pomeni, da je prvi aktiven interval 00:00-00:15.
    """
    ts = pd.to_datetime(pd.Series(timestamps), errors="coerce")
    if active_from is None:
        return pd.Series(True, index=ts.index)
    start = pd.Timestamp(active_from)
    if start.hour == 0 and start.minute == 0 and start.second == 0:
        interval_start = ts - pd.Timedelta(minutes=15)
        return (interval_start >= start.normalize()).fillna(False)
    return (ts >= start).fillna(False)
