"""Izpolnjevanje Word templatov analize (zahtevna in osnovna) iz rezultatov NET-MET.

Vrednosti se vzamejo iz posnetka zadnje zaključene primerjave
(``st.session_state["customer_word_snapshot"]``). Simulacije se ne zaganjajo.

Dogovor (David, 11. 11. 2026):
- ``*_STATICNI_*``   = trenutno stanje (brez investicije),
- ``*_STATICNI_2_*`` in ``*_SCENARIJ_2_*`` ("Drugi scenarij") = samooskrba (model ``fixed``),
- polja, za katera podatka nimamo, ostanejo v dokumentu kot ``[POLJE]`` in so
  obarvana rdeče, da jih ročno vpišemo ali odstranimo.
"""

import copy
import math
import re
from datetime import date, datetime
from io import BytesIO
from numbers import Real
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
# Če obstaja mapa template_dokumenti_novi (templati brez ročnih rdečih polj), se uporabi ta.
TEMPLATE_DIR = PROJECT_DIR / "template_dokumenti_novi"
if not TEMPLATE_DIR.exists():
    TEMPLATE_DIR = PROJECT_DIR / "template_dokumenti"
SNAPSHOT_DIR = Path(__file__).resolve().parent / "snapshoti"
OUTPUT_DIR = Path(__file__).resolve().parent / "izhod"
ZAHTEVNA_TEMPLATE = TEMPLATE_DIR / "Analiza_zahtevna_template.docx"
OSNOVNA_TEMPLATE = TEMPLATE_DIR / "Analiza_osnovna_template.docx"
PRIHRANKI_TEMPLATE = TEMPLATE_DIR / "BHEE prihranki template.docx"
PONUDBA_TEMPLATE = TEMPLATE_DIR / "Ponudba_za_upravljanje_BHEE 040926.docx"

# Vrednost za polja, ki za izbrani stolpec nimajo pomena (npr. NPV trenutnega stanja).
NOT_APPLICABLE = "–"

# Podatki javnega poziva. Ko je objavljen nov poziv, popravi tukaj.
# Prazen niz = polje ostane rdeče in ga vpišemo ročno.
RAZPIS_DEFAULTS = {
    "NAZIV_RAZPISA": "",
    "UL_RS_STEVILKA": "",
    "DATUM_OBJAVE_RAZPISA": "",
    "IZVAJALEC_RAZPISA": "",
    "DATUM_SOGASJE_PO": "",
    "DATUM_ZACETEK_DEL_PO": "",
    "SHEMA_PRIKLOPA_1": "",
    "SHEMA_PRIKLOPA_2": "",
    "OMEJITEV_DE_MINIMIS": "300.000 €",
}

# Polja: [POLJE] (analize, prihranki, tudi s šumniki) ali {POLJE} (ponudba).
FIELD_RE = re.compile(r"[\[{](?!START_|END_)([A-ZČŠŽĆĐ][A-Za-z0-9_+/ČŠŽĆĐčšžćđ]*)[\]}]")

RED = "C00000"


# ---------------------------------------------------------------------------
# Pomožne funkcije
# ---------------------------------------------------------------------------

def _num(value):
    """Vrne float ali None (prazno, besedilo, NaN)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Real):
        value = float(value)
        return value if math.isfinite(value) else None
    return None


def _is_missing(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, Real) and not isinstance(value, bool):
        return not math.isfinite(float(value))
    return False


def _slo(value, decimals):
    text = f"{value:,.{decimals}f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def _decimals_for(field):
    f = field.upper()
    if f.endswith("_MWH") or "FAKTOR" in f:
        return 2
    if f.endswith("_PROCENT") or f.endswith("_LET") or f.endswith("_LETA") or f.endswith("_MW"):
        return 1
    if "KWH_KWP" in f:
        return 0
    return 0


def format_value(field, value):
    if isinstance(value, bool):
        return "Da" if value else "Ne"
    number = _num(value)
    if number is not None:
        decimals = _decimals_for(field)
        # Cela števila (npr. 15 let, 5 %) brez ",0".
        if decimals == 1 and abs(number - round(number)) < 1e-9:
            decimals = 0
        return _slo(number, decimals)
    return str(value).strip()


def _models(snapshot):
    return {row.get("Scenarij"): row for _label, row in snapshot.get("best_rows", [])}


def _primary(models):
    return models.get("dynamic") or models.get("fixed") or {}


# ---------------------------------------------------------------------------
# Vrednosti polj
# ---------------------------------------------------------------------------

def build_values(snapshot, overrides=None):
    """Vrne slovar {POLJE: vrednost} za oba templata.

    ``overrides`` (npr. lokacija, tip opreme BHEE iz vnosnih polj) ima prednost.
    """
    from excel_exporter import build_customer_word_export

    values = dict(build_customer_word_export(snapshot, return_values=True))
    models = _models(snapshot)
    fixed = models.get("fixed") or {}
    dynamic = models.get("dynamic") or {}
    primary = _primary(models)
    fin = snapshot.get("financial_inputs", {}) or {}
    args = snapshot.get("simulation_args", {}) or {}
    baseline = snapshot.get("baseline", {}) or {}
    energy = snapshot.get("energy", {}) or {}
    meta = snapshot.get("metadata", {}) or {}

    def row_value(row, key):
        return _num(row.get(key)) if row else None

    def has_investment(row):
        return (row_value(row, "Neto investicija (€)") or 0.0) > 1e-9

    # --- Osnovni podatki ----------------------------------------------------
    values["DATUM_ANALIZE"] = values.get("DATUM_ANALIZE") or date.today().strftime("%d. %m. %Y")
    if meta.get("location"):
        values["LOKACIJA"] = meta.get("location")

    # --- Velikosti ----------------------------------------------------------
    values["SE_MOC_KWP"] = row_value(primary, "Projektna SE (kW)")

    # --- Investicija --------------------------------------------------------
    inv_se = row_value(primary, "Investicija SE brez DDV (€)")
    inv_bhee = row_value(primary, "Investicija BHEE brez DDV (€)")
    if inv_se is not None or inv_bhee is not None:
        values["INVESTICIJA_SKUPAJ_EUR"] = (inv_se or 0.0) + (inv_bhee or 0.0)
    # BHEE: "Splošni stroški" = ostale postavke (priklop, požarna varnost,
    # gradbena dela, TP ...), da je vsota vrstic enaka skupni investiciji.
    bhee_parts = primary.get("Razčlenitev BHEE", {}) if primary else {}
    if bhee_parts and inv_bhee:
        listed = ("Baterijska oprema", "Krmilni sistem", "Montaža, zagon in priklop",
                  "Projektna dokumentacija", "Nadzor izvedbe")
        rest = inv_bhee - sum(_num(bhee_parts.get(k)) or 0.0 for k in listed)
        values["INVESTICIJA_SPLOSNI_STROSKI_EUR"] = max(0.0, rest)

    # --- Subvencije ---------------------------------------------------------
    if fin.get("include_subsidy") is True:
        se_rate = _num(fin.get("subsidy_se_per_kw"))
        bhee_rate = _num(fin.get("subsidy_bhee_per_kwh"))
        values["SUBVENCIJA_SE_EUR_KWE"] = se_rate
        se_kw = row_value(primary, "Projektna SE (kW)")
        bhee_kwh = row_value(primary, "Dodatna BHEE kapaciteta (kWh)")
        if se_rate is not None and se_kw is not None:
            values["SUBVENCIJA_SE_MAX_EUR"] = se_rate * se_kw
        eligible_from_model = row_value(primary, "Upravičena kapaciteta BHEE za subvencijo (kWh)")
        if bhee_rate is not None and eligible_from_model is not None:
            values["SUBVENCIJA_BHEE_MAX_EUR"] = bhee_rate * eligible_from_model
        elif bhee_rate is not None and bhee_kwh is not None:
            # Poziv prizna največ X kWh BHEE na kW razsmernika SE (privzeto 2).
            ratio = _num(fin.get("max_bhee_kwh_per_inverter_kw"))
            inverter_kw = _num(fin.get("subsidy_inverter_power_kw")) or se_kw
            eligible_kwh = bhee_kwh
            if ratio and inverter_kw is not None:
                eligible_kwh = min(bhee_kwh, ratio * inverter_kw)
            values["SUBVENCIJA_BHEE_MAX_EUR"] = bhee_rate * eligible_kwh

    # --- Profil -------------------------------------------------------------
    consumption = _num(snapshot.get("annual_consumption_kwh"))
    baseline_export = _num(baseline.get("Oddaja pred investicijo (kWh)")) or 0.0
    gross_known = (_num(args.get("estimated_gross_consumption_kwh")) or 0.0) > 0
    # Če objekt že oddaja (obstoječa SE) in bruto porabe ne poznamo, je prevzem
    # manjši od dejanske porabe -> raje rdeče kot napačna številka.
    if consumption and (gross_known or baseline_export <= 1.0):
        values["LETNA_PORABA_KWH"] = consumption
    def se_energy(model):
        # Simulacije shranijo proizvodnjo SE kot "SE proizvodnja" (starejše: "SE_scaled").
        data = energy.get(model, {}) or {}
        for key in ("SE_scaled", "SE proizvodnja"):
            if _num(data.get(key)) is not None:
                return _num(data.get(key))
        return None

    se_production = se_energy(primary.get("Scenarij")) if primary else None
    if se_production is not None:
        values["LETNA_PROIZVODNJA_SE_KWH"] = se_production
    if _is_missing(values.get("SE_PROIZVEDENA_EE_DINAMICNI_KWH")) and dynamic:
        values["SE_PROIZVEDENA_EE_DINAMICNI_KWH"] = se_energy("dynamic")

    # --- Statični = trenutno stanje (brez investicije) ------------------------
    for field in ("PRIHRANEK_STATICNI_EUR", "NPV_STATICNI_EUR", "IRR_STATICNI_PROCENT",
                  "VRACILNA_STATICNI_LET", "SKUPNI_PRIHRANKI_STATICNI_EUR"):
        values[field] = NOT_APPLICABLE
    values["PREDPOSTAVKA_STATICNI_MODEL"] = (
        values.get("PREDPOSTAVKA_STATICNI_MODEL")
        or "Trenutno stanje, pred optimizacijo dogovorjenih moči."
    )
    if _is_missing(values.get("EE_PREKO_BHEE_STATICNI_KWH")) and not args.get("has_existing_bhee"):
        values["EE_PREKO_BHEE_STATICNI_KWH"] = 0.0
    if (_is_missing(values.get("SE_PROIZVEDENA_EE_STATICNI_KWH")) and not args.get("has_existing_se")
            and (_num(baseline.get("Oddaja pred investicijo (kWh)")) or 0.0) <= 1.0):
        values["SE_PROIZVEDENA_EE_STATICNI_KWH"] = 0.0

    # --- Ekonomika po modelih ------------------------------------------------
    def economics(row, suffix_saving, suffix_npv, suffix_irr, suffix_payback, suffix_total):
        if not row:
            return
        values[suffix_saving] = row_value(row, "Letni prihranek (€)")
        values[suffix_npv] = row_value(row, "NPV (€)")
        if has_investment(row):
            irr = row_value(row, "IRR (%)")
            # IRR iščemo samo >= 0 %; če ga ni, je projekt pod 0 %.
            values[suffix_irr] = irr if irr is not None else "< 0"
            payback = row_value(row, "Vračilna doba (let)")
            values[suffix_payback] = payback if payback and payback > 0 else None
        else:
            values[suffix_irr] = NOT_APPLICABLE
            values[suffix_payback] = NOT_APPLICABLE
        values[suffix_total] = row_value(row, "Skupni nediskontirani prihranki (€)")

    economics(dynamic, "PRIHRANEK_DINAMICNI_EUR", "NPV_DINAMICNI_EUR", "IRR_DINAMICNI_PROCENT",
              "VRACILNA_DINAMICNI_LET", "SKUPNI_PRIHRANKI_DINAMICNI_EUR")
    economics(fixed, "PRIHRANEK_SAMOOSKRBA_EUR", "NPV_SAMOOSKRBA_EUR", "IRR_SAMOOSKRBA_PROCENT",
              "VRACILNA_SAMOOSKRBA_LET", "SKUPNI_PRIHRANKI_SCENARIJ_2_EUR")
    # Drugi scenarij = samooskrba
    for target, source in (("NPV_SCENARIJ_2_EUR", "NPV_SAMOOSKRBA_EUR"),
                           ("IRR_SCENARIJ_2_PROCENT", "IRR_SAMOOSKRBA_PROCENT"),
                           ("VRACILNA_SCENARIJ_2_LET", "VRACILNA_SAMOOSKRBA_LET")):
        values[target] = values.get(source)

    # --- Energetski tokovi samooskrbe (stolpec "Drugi scenarij") -------------
    if fixed:
        fixed_energy = energy.get("fixed", {})
        values["SE_PROIZVEDENA_EE_STATICNI_2_KWH"] = se_energy("fixed")
        values["PREVZEM_EE_STATICNI_2_KWH"] = row_value(fixed, "Prevzem iz omrežja (kWh)")
        values["ODDANA_EE_STATICNI_2_KWH"] = row_value(fixed, "Oddaja v omrežje (kWh)")
        through = _num(fixed_energy.get("Covered by Battery"))
        values["EE_PREKO_BHEE_STATICNI_2_KWH"] = (
            through if through is not None else row_value(fixed, "Energija skozi BHEE (kWh)")
        )
        values["STROSKI_PRIHODKI_STATICNI_2_EUR"] = row_value(
            fixed, "Letni strošek po investiciji brez amortizacije (€)")
        values["PRIHRANEK_STATICNI_2_GLEDE_NA_STATICNI_EUR"] = row_value(
            fixed, "Skupni letni učinek glede na današnji račun (€)")

    # Razlika = dinamični − samooskrba
    for target, left, right in (
        ("STROSKI_PRIHODKI_RAZLIKA_EUR", "STROSKI_PRIHODKI_DINAMICNI_EUR", "STROSKI_PRIHODKI_STATICNI_2_EUR"),
        ("PRIHRANEK_RAZLIKA_EUR", "PRIHRANEK_DINAMICNI_GLEDE_NA_STATICNI_EUR", "PRIHRANEK_STATICNI_2_GLEDE_NA_STATICNI_EUR"),
    ):
        a, b = _num(values.get(left)), _num(values.get(right))
        values[target] = a - b if a is not None and b is not None else None

    # --- Povzetek = izbrana (primarna) rešitev ------------------------------
    if primary:
        values["LETNI_PRIHRANEK_EUR"] = row_value(primary, "Letni prihranek (€)")
        values["NPV_EUR"] = row_value(primary, "NPV (€)")
        irr = row_value(primary, "IRR (%)")
        values["IRR_PROCENT"] = irr if irr is not None or not has_investment(primary) else "< 0 %"
        payback = row_value(primary, "Vračilna doba (let)")
        values["VRACILNA_DOBA_LET"] = payback if payback and payback > 0 else None

    # --- Konice in omrežnina ------------------------------------------------
    peak_before = _num(snapshot.get("current_peak_import_kw"))
    peak_after = _num(energy.get(primary.get("Scenarij"), {}).get("peak_import_kw")) if primary else None
    values["KONICA_PRED_KW"] = peak_before
    values["KONICA_PO_KW"] = peak_after
    if peak_before is not None and peak_after is not None:
        values["ZNIZANJE_KONICE_KW"] = peak_before - peak_after
    network_today = row_value(primary, "Omrežnina danes pred optimizacijo (€)")
    network_after = row_value(primary, "Omrežnina po investiciji (€)")
    if network_today is not None and network_after is not None:
        values["PRIHRANEK_OMREZNINA_EUR"] = network_today - network_after

    # --- Občutljivost: investicijska vrednost ±% ----------------------------
    sensitivity = _num(args.get("sensitivity_percent"))
    if sensitivity:
        values["SCENARIJ_MINUS_PROCENT"] = f"-{_slo(sensitivity, 0)} %"
        values["SCENARIJ_PLUS_PROCENT"] = f"+{_slo(sensitivity, 0)} %"
        best = max((r for r in (dynamic, fixed) if r and has_investment(r)),
                   key=lambda r: row_value(r, "NPV (€)") or -1e18, default=None)
        if best:
            values.update(_sensitivity(best, fin, sensitivity))
    # Moč SE in BHEE ±%: rezultati 4 dodatnih simulacij (gumb v appu).
    size_sens = snapshot.get("size_sensitivity") or {}
    for prefix, part in (("SCENARIJ_SE_MOC", "se"), ("SCENARIJ_BHEE", "bhee")):
        pair = size_sens.get(part) or {}
        low, high = pair.get("minus"), pair.get("plus")
        if not low or not high:
            continue
        values[prefix + "_VRACILNA_DOBA_LET"] = _pair(low, high, "Vračilna doba (let)", 1, "ni povrnjena")
        values[prefix + "_NPV_EUR"] = _pair(low, high, "NPV (€)", 0)
        values[prefix + "_IRR_PROCENT"] = _pair(low, high, "IRR (%)", 1, "< 0")

    # --- Razpis in ročni vnosi ----------------------------------------------
    for field, default in RAZPIS_DEFAULTS.items():
        if _is_missing(values.get(field)) and default:
            values[field] = default
    # Referenčna cena: dinamični model vedno uporablja intervalne BSP SPOT cene;
    # pri SPOT pogodbi z urnim indeksom se obračun izvede po SIPX urnih cenah.
    if _is_missing(values.get("REFERENCNA_CENA")):
        contract = (snapshot.get("simulation_args", {}) or {}).get("energy_contract")
        contract_type = str(getattr(getattr(contract, "contract_type", None), "value", "") or "")
        resolution = str(getattr(getattr(contract, "spot_index_resolution", None), "value", "") or "")
        if contract_type == "spot" and resolution == "hourly":
            values["REFERENCNA_CENA"] = "BSP SouthPool (SIPX, urne)"
        else:
            values["REFERENCNA_CENA"] = "BSP SouthPool (15-min SPOT)"
    for field, value in (overrides or {}).items():
        if not _is_missing(value):
            values[field] = value
    # --- Osnovna analiza (DP polja) -----------------------------------------
    values.update(_osnovna_values(values, primary, fixed, dynamic, baseline, energy, snapshot))
    values.update(_prihranki_values(values, fixed, dynamic, baseline, snapshot))
    values.update(_ponudba_values(values))
    values.update(_investment_context(values, primary, fixed, dynamic, snapshot))
    for field, value in (overrides or {}).items():
        if not _is_missing(value):
            values[field] = value

    return values


NO_PAYBACK = "se ne povrne"
SUBSIDY_PROGRAM_LABELS = {
    "SE + BHEE": "Sončna elektrarna z baterijskim hranilnikom (SE + BHEE)",
    "Samostojni baterijski sistem": "Samostojni baterijski hranilnik (BHEE brez nove SE)",
}


def _investment_context(values, primary, fixed, dynamic, snapshot):
    """Besedila in bloki, ki so odvisni od tega, kaj je nova investicija
    (nova SE, nova/dodatna BHEE, obstoječa oprema)."""
    out = {}
    args = snapshot.get("simulation_args", {}) or {}
    fin = snapshot.get("financial_inputs", {}) or {}
    row = primary or {}

    def n(key):
        return _num(row.get(key)) or 0.0

    def kw(v):
        return _slo(v, 0 if float(v).is_integer() else 1)

    new_se = n("Projektna SE (kW)")
    existing_se = n("Obstoječa SE (kW)")
    add_bhee_kw, add_bhee_kwh = n("Dodatna BHEE moč (kW)"), n("Dodatna BHEE kapaciteta (kWh)")
    total_bhee_kw, total_bhee_kwh = n("BHEE moč (kW)"), n("BHEE kapaciteta (kWh)")
    existing_bhee_kwh = n("Obstoječa BHEE kapaciteta (kWh)")

    blocks, rows = set(), set(values.get("_VRSTICE") or {"PPA", "SPOT_PREVZEM", "SPOT_ODDAJA"})
    if new_se > 1e-9:
        blocks.add("NOVA_SE"); rows.add("NOVA_SE")
    else:
        blocks.add("BREZ_NOVE_SE")
    if add_bhee_kwh > 1e-9:
        blocks.add("NOVA_BHEE"); rows.add("NOVA_BHEE")
    peak_before, peak_after = _num(values.get("KONICA_PRED_KW")), _num(values.get("KONICA_PO_KW"))
    if peak_before is not None and peak_after is not None and peak_after > peak_before + 1.0:
        blocks.add("KONICA_VISJA")
    out["_BLOKI"] = blocks
    out["_VRSTICE"] = rows

    # Opis investicije (povzetek, interpretacija)
    parts = []
    if new_se > 1e-9:
        if existing_se > 1e-9:
            parts.append(f"dodatno sončno elektrarno moči {kw(new_se)} kWp "
                         f"(obstoječa {kw(existing_se)} kWp, skupaj {kw(new_se + existing_se)} kWp)")
        else:
            parts.append(f"sončno elektrarno moči {kw(new_se)} kWp")
    if add_bhee_kwh > 1e-9:
        if existing_bhee_kwh > 1e-9:
            parts.append(f"dodatni baterijski hranilnik moči {kw(add_bhee_kw)} kW in kapacitete "
                         f"{kw(add_bhee_kwh)} kWh (obstoječi {kw(total_bhee_kw - add_bhee_kw)} kW / "
                         f"{kw(total_bhee_kwh - add_bhee_kwh)} kWh, skupaj {kw(total_bhee_kw)} kW / "
                         f"{kw(total_bhee_kwh)} kWh)")
        else:
            parts.append(f"baterijski hranilnik moči {kw(total_bhee_kw)} kW in kapacitete "
                         f"{kw(total_bhee_kwh)} kWh")
    out["OPIS_INVESTICIJE"] = " ter ".join(parts) if parts else "obstoječo opremo brez nove investicije"

    # Osnovna: moč BHEE z deležem nove opreme
    if add_bhee_kwh > 1e-9 and existing_bhee_kwh > 1e-9:
        out["DP009_Moc_BHEE_kW"] = f"{kw(total_bhee_kw)} kW"
        out["DP010_Kapaciteta_BHEE_kWh"] = (f"{kw(total_bhee_kwh)} kWh (od tega novo "
                                             f"+{kw(add_bhee_kw)} kW / +{kw(add_bhee_kwh)} kWh)")

    # Zahtevna: tabela investicije prikazuje novo (dodatno) opremo
    if add_bhee_kwh > 1e-9 and existing_bhee_kwh > 1e-9:
        out["BHEE_INV_MOC_KW"] = f"{kw(add_bhee_kw)} (skupaj z obstoječim: {kw(total_bhee_kw)})"
        out["BHEE_INV_KAPACITETA_KWH"] = f"{kw(add_bhee_kwh)} (skupaj z obstoječim: {kw(total_bhee_kwh)})"
        out["BHEE_INV_KAPACITETA_KRATKO"] = kw(add_bhee_kwh)
    else:
        out["BHEE_INV_MOC_KW"] = kw(total_bhee_kw)
        out["BHEE_INV_KAPACITETA_KWH"] = kw(total_bhee_kwh)
        out["BHEE_INV_KAPACITETA_KRATKO"] = kw(total_bhee_kwh)
    if "KONICA_VISJA" in blocks:
        out["ZNIZANJE_KONICE_KW"] = f"povečanje za {kw(round(peak_after - peak_before))}"

    # Subvencija
    program = str(fin.get("subsidy_program") or "SE + BHEE")
    out["SUBVENCIJA_PROGRAM"] = SUBSIDY_PROGRAM_LABELS.get(program, program)

    # Povzetek: NPV trditev mora veljati za prikazane modele
    period = values.get("OBDOBJE_ANALIZE_LET")
    period_txt = f"{_slo(_num(period), 0)}-letnem" if _num(period) else "obravnavanem"
    models = []
    for name, key_npv, key_irr, key_pb in (("dinamičnega upravljanja", "NPV_DINAMICNI_EUR", "IRR_DINAMICNI_PROCENT", "VRACILNA_DINAMICNI_LET"),
                                           ("samooskrbe", "NPV_SAMOOSKRBA_EUR", "IRR_SAMOOSKRBA_PROCENT", "VRACILNA_SAMOOSKRBA_LET")):
        npv = _num(values.get(key_npv))
        if npv is not None:
            models.append((name, npv, _num(values.get(key_irr)), _num(values.get(key_pb))))
    positive = [m for m in models if m[1] > 0]
    negative = [m for m in models if m[1] <= 0]
    if models and not negative:
        text = (f"se v {period_txt} obdobju za vse prikazane modele kaže pozitivna neto sedanja vrednost (NPV) "
                "ter visoke interne stopnje donosnosti (IRR). Ocenjene povračilne dobe so primerne za izvedbo "
                "nadaljnjih korakov za preučitev investicijskih vlaganj.")
    elif positive:
        best = max(positive, key=lambda m: m[1])
        detail = f"NPV {_eur(best[1])} €"
        if best[2] is not None:
            detail += f", IRR {_slo(best[2], 1)} %"
        if best[3]:
            detail += f", povračilna doba {_slo(best[3], 1)} let"
        others = ", ".join(m[0] for m in negative)
        text = (f"se v {period_txt} obdobju pozitivna neto sedanja vrednost (NPV) kaže pri modelu {best[0]} "
                f"({detail}), model {others} pa v tem obdobju ne doseže pozitivne NPV. Ocenjena povračilna doba "
                f"najprimernejšega modela je primerna za izvedbo nadaljnjih korakov za preučitev investicijskih vlaganj.")
    else:
        text = (f"se v {period_txt} obdobju pri nobenem od prikazanih modelov ne kaže pozitivna neto sedanja "
                "vrednost (NPV), zato investicija v obravnavani konfiguraciji brez sprememb ni ekonomsko upravičena.")
    out["POVZETEK_KAZALNIKI"] = text

    # Vračilna doba: model z investicijo, ki se ne povrne
    primary_npv = _num(row.get("NPV (€)"))
    for key, npv in (("VRACILNA_SAMOOSKRBA_LET", _num(values.get("NPV_SAMOOSKRBA_EUR"))),
                     ("VRACILNA_SCENARIJ_2_LET", _num(values.get("NPV_SAMOOSKRBA_EUR"))),
                     ("VRACILNA_DINAMICNI_LET", _num(values.get("NPV_DINAMICNI_EUR"))),
                     ("VRACILNA_DOBA_LET", primary_npv),
                     ("DP020_Vracilna_doba_leta", primary_npv)):
        if _is_missing(values.get(key)) and npv is not None and n("Neto investicija (€)") > 1e-9:
            out[key] = NO_PAYBACK

    # Energija skozi BHEE v trenutnem stanju: pri obstoječi BHEE je že v meritvah
    if _is_missing(values.get("EE_PREKO_BHEE_STATICNI_KWH")):
        covered = _num((snapshot.get("current_energy") or {}).get("Covered by Battery"))
        out["EE_PREKO_BHEE_STATICNI_KWH"] = covered if covered else NOT_APPLICABLE

    # BHEE prihranki: ali simulacija vključuje novo opremo
    if parts:
        out["PRIHRANKI_OPOMBA_INVESTICIJE"] = (
            "ob upoštevanju predvidene nove opreme: " + " ter ".join(parts)
            + ", ki je vključena v simulacijo scenarijev")
    else:
        out["PRIHRANKI_OPOMBA_INVESTICIJE"] = "brez obravnave nove investicije"
    return out


def _sensitivity(row, fin, sensitivity):
    """Občutljivost brez nove simulacije (±% ``sensitivity``).

    - Investicija: neto investicija, zamenjava BHEE in odstotno vzdrževanje
      se spremenijo za ±%, prihranki ostanejo enaki.
    - Cena EE: stroška energije pred in po investiciji se spremenita za ±%,
      zato se energijski del prihranka spremeni za ±%; omrežnina ostane enaka.
      Vozni red baterije ostane enak (pri višjih cenah bi optimizacija dosegla
      kvečjemu več), zato je ocena konservativna.
    Moči SE in BHEE brez nove simulacije ne moremo spremeniti.
    """
    from investment_optimizer import calculate_financial_metrics

    def num(key, default=0.0):
        value = _num(row.get(key))
        return default if value is None else value

    factor_sim = num("Faktor odstopanj simulacije", 1.0)
    energy_saving = num("Strošek energije pred investicijo (€)") - num("Neto strošek energije po investiciji (€)")

    def metrics(invest_factor=1.0, price_factor=1.0):
        maintenance = num("Vzdrževanje SE (€)") + num("Fiksno vzdrževanje BHEE (€)")
        annual = num("Letni prihranek (€)") - maintenance * (invest_factor - 1.0)
        annual += energy_saving * (price_factor - 1.0) * factor_sim
        return calculate_financial_metrics(
            net_initial_investment=num("Neto investicija (€)") * invest_factor,
            annual_cash_saving=annual,
            discount_rate_percent=_num(fin.get("discount_rate_percent")) or 7.0,
            project_horizon_years=_num(fin.get("project_horizon_years")) or 15.0,
            battery_replacement_cost=num("Investicija BHEE (€)") * invest_factor,
            net_battery_investment=num("Neto investicija BHEE (€)") * invest_factor,
            effective_battery_life_years=(
                _num(row.get("Ocenjena življenjska doba BHEE (let)"))
                if num("Dodatna BHEE kapaciteta (kWh)") > 1e-9 else None
            ),
            replacement_cost_percent=_num(fin.get("replacement_cost_percent")) or 100.0,
        )

    step = sensitivity / 100.0
    out = {}
    for prefix, low, high in (
        ("SCENARIJ_INVESTICIJA", metrics(invest_factor=1 - step), metrics(invest_factor=1 + step)),
        # Nižja cena EE = nižji prihranki (levo), višja = višji (desno).
        ("SCENARIJ_CENA_EE", metrics(price_factor=1 - step), metrics(price_factor=1 + step)),
    ):
        out[prefix + "_VRACILNA_DOBA_LET"] = _pair(low, high, "Enostavna vračilna doba (let)", 1, "ni povrnjena")
        out[prefix + "_NPV_EUR"] = _pair(low, high, "NPV (€)", 0)
        out[prefix + "_IRR_PROCENT"] = _pair(low, high, "IRR (%)", 1, "< 0")
    return out


def _pair(low, high, key, decimals, none_text=None):
    def one(result):
        value = result.get(key)
        if value is None:
            return none_text
        return _slo(value, decimals)
    a, b = one(low), one(high)
    if a is None or b is None:
        return None
    return f"{a} / {b}"




# ---------------------------------------------------------------------------
# BHEE prihranki (poročilo po scenarijih upravljanja) in ponudba za upravljanje
# ---------------------------------------------------------------------------

SCENARIJ_IMENA = {
    1: "Optimizacija dogovorjenih moči",
    2: "Maksimalizacija samooskrbe",
    3: "BSP tržno upravljanje",
}

CONTRACT_LABELS = {
    "fixed": "100 % FIX",
    "spot": "100 % SPOT",
    "vt_mt": "VT / MT",
    "weighted_fix_spot": "Delno FIX in delno SPOT",
    "profile_hedge_spot": "Zakupljeni 15-minutni profil + SPOT odstopanja",
}


def _eur(value):
    return _slo(value, 0)


def _prihranki_values(values, fixed, dynamic, baseline, snapshot):
    out = {}
    args = snapshot.get("simulation_args", {}) or {}
    fin = snapshot.get("financial_inputs", {}) or {}
    meta = snapshot.get("profile_metadata", {}) or {}

    out["NAROČNIK"] = values.get("NAROCNIK")

    # Obstoječa ali nova oprema: določa oznake v tabelah in bloke
    # [START_OBSTOJECA]…[END_OBSTOJECA] / [START_NOVA]…[END_NOVA] v templatih.
    has_se = bool(args.get("has_existing_se")) and (_num(args.get("existing_se_kw")) or 0) > 0
    has_bhee = bool(args.get("has_existing_bhee")) and (_num(args.get("existing_bhee_power_kw")) or 0) > 0
    out["_VARIANTA"] = "OBSTOJECA" if (has_se or has_bhee) else "NOVA"
    out["OZNAKA_SE"] = "Obstoječa sončna elektrarna" if has_se else "Nova sončna elektrarna (investicija)"
    out["OZNAKA_PROIZVODNJA_SE"] = ("Dejanska proizvodnja obstoječe SE" if has_se
                                    else "Ocenjena proizvodnja nove SE")
    out["OZNAKA_BHEE"] = "Obstoječi BHEE" if has_bhee else "Nov BHEE (investicija)"
    out["OZNAKA_PPA_SE"] = ("Proizvodnja energije iz obstoječe SE po PPA" if has_se
                            else "Proizvodnja energije iz nove SE po PPA")
    out["OZNAKA_SE_KRATKO"] = "obstoječe SE" if has_se else "nove SE"
    out["MERILNO_MESTO"] = values.get("MERILNO_MESTO")
    out["DATUM_POROČILA"] = values.get("DATUM_ANALIZE")

    interval = _num(meta.get("interval_minutes"))
    if interval:
        out["ČASOVNA_LOČLJIVOST_PODATKOV"] = f"{_slo(interval, 0)}-minutni podatki"
    conn = _num(args.get("prikljucna_moc"))
    if conn:
        out["PRIKLJUČNA_MOČ"] = _slo(conn, 0)

    def first(*items):
        for item in items:
            number = _num(item)
            if number:
                return number
        return None

    primary = dynamic or fixed or {}
    se_kw = first(args.get("existing_se_kw"), primary.get("Skupna SE po investiciji (kW)"))
    bhee_kw = first(args.get("existing_bhee_power_kw"), primary.get("BHEE moč (kW)"))
    bhee_kwh = first(args.get("existing_bhee_capacity_kwh"), primary.get("BHEE kapaciteta (kWh)"))
    if se_kw:
        out["MOČ_SE"] = _slo(se_kw, 0 if float(se_kw).is_integer() else 1)
    if bhee_kw:
        out["MOČ_BHEE"] = _slo(bhee_kw, 0 if float(bhee_kw).is_integer() else 1)
    if bhee_kwh:
        out["KAPACITETA_BHEE"] = _slo(bhee_kwh, 0 if float(bhee_kwh).is_integer() else 1)
    production = _num(values.get("LETNA_PROIZVODNJA_SE_KWH"))
    if production is None:
        production = _num(baseline.get("PPA proizvodnja obstoječe SE (kWh)"))
    if production is not None:
        out["LETNA_PROIZVODNJA_SE"] = _eur(production)

    group = str(args.get("ken_user_group") or "").replace("Uporabniška skupina", "").strip()
    if group:
        out["UPORABNIŠKA_SKUPINA"] = group
    ove = str(args.get("ken_ove_spte_group") or "").replace("OVE/SPTE skupina", "").strip()
    if ove:
        out["OVE_SPTE_SKUPINA"] = ove + (" (znižani prispevek)" if args.get("ken_ove_spte_znizani") else "")

    contract = args.get("energy_contract")
    contract_type = str(getattr(getattr(contract, "contract_type", None), "value", "") or "")
    if contract_type:
        out["NAČIN_OBRAČUNA_ENERGIJE"] = CONTRACT_LABELS.get(contract_type, contract_type)
    rows = set()
    if args.get("existing_se_ppa_enabled") or (_num(baseline.get("Strošek PPA obstoječe SE pred investicijo (€)")) or 0) > 0:
        rows.add("PPA")
    if contract is not None:
        spot_based = contract_type in ("spot", "weighted_fix_spot", "profile_hedge_spot")
        if spot_based:
            rows.add("SPOT_PREVZEM")
        if str(getattr(getattr(contract, "export_pricing_type", None), "value", "")) == "spot":
            rows.add("SPOT_ODDAJA")
    else:
        rows.update({"SPOT_PREVZEM", "SPOT_ODDAJA"})
    # Vrstice tabel z oznako [VRSTICA_X] ostanejo samo, če je X v tem seznamu.
    out["_VRSTICE"] = rows
    if contract is not None:
        if not spot_based:
            out["PRIBITEK_PRI_PREVZEMU"] = NOT_APPLICABLE
        elif str(getattr(getattr(contract, "spot_import_adjustment_type", None), "value", "")) == "relative_percent":
            out["PRIBITEK_PRI_PREVZEMU"] = _slo(_num(getattr(contract, "spot_import_markup_percent", 0.0)) or 0.0, 1) + " %"
        else:
            out["PRIBITEK_PRI_PREVZEMU"] = _slo(_num(getattr(contract, "spot_import_markup_eur_mwh", 0.0)) or 0.0, 2) + " €/MWh"
        export_spot = str(getattr(getattr(contract, "export_pricing_type", None), "value", "")) == "spot"
        if not export_spot:
            out["ODBITEK_PRI_ODDAJI"] = NOT_APPLICABLE
        elif str(getattr(getattr(contract, "spot_export_adjustment_type", None), "value", "")) == "relative_percent":
            out["ODBITEK_PRI_ODDAJI"] = _slo(_num(getattr(contract, "spot_export_discount_percent", 0.0)) or 0.0, 1) + " %"
        else:
            out["ODBITEK_PRI_ODDAJI"] = _slo(_num(getattr(contract, "spot_export_discount_eur_mwh", 0.0)) or 0.0, 2) + " €/MWh"
    factor = _num(fin.get("simulation_deviation_factor"))
    if factor is not None:
        out["FAKTOR_ZANESLJIVOSTI_SIMULACIJE"] = _slo(factor, 2)

    ppa_cost = _num(baseline.get("Strošek PPA obstoječe SE pred investicijo (€)"))
    if ppa_cost is not None:
        out["LETNI_STROŠEK_PPA"] = _eur(ppa_cost)
    ppa_price = _num(baseline.get("PPA cena obstoječe SE (EUR/MWh)"))
    if ppa_price:
        out["PPA_CENA"] = _slo(ppa_price, 2)
    elif not args.get("existing_se_ppa_enabled"):
        # PPA ni vključen: strošek 0 €, cena "–".
        out["PPA_CENA"] = NOT_APPLICABLE
        out["LETNI_STROŠEK_PPA"] = _eur(ppa_cost or 0.0)
    network = _num(baseline.get("Omrežnina danes pred optimizacijo (€)"))
    if network is not None:
        out["LETNI_STROŠEK_OMREŽNINE"] = _eur(network)
    # Energija iz omrežja (neto: prevzem − prihodek od oddaje), da se tabela izhodiščnega stanja sešteje.
    energy = _num(baseline.get("Neto strošek omrežne energije pred investicijo (€)",
                               baseline.get("Strošek energije pred investicijo (€)")))
    if energy is not None:
        out["LETNI_STROŠEK_ENERGIJE"] = _eur(energy)
    grid_import = _num(baseline.get("Prevzem pred investicijo (kWh)"))
    if grid_import is not None:
        out["PREVZEM_IZ_OMREŽJA"] = _eur(grid_import)

    today = _num(baseline.get("Letni strošek danes pred optimizacijo (€)"))
    if today is None:
        today = _num(baseline.get("Letni strošek pred investicijo (€)"))
    costs = {
        1: _num(baseline.get("Letni strošek po optimizaciji brez investicije (€)",
                             baseline.get("Letni strošek pred investicijo (€)"))),
        2: _num(fixed.get("Letni strošek po investiciji brez amortizacije (€)")) if fixed else None,
        3: _num(dynamic.get("Letni strošek po investiciji brez amortizacije (€)")) if dynamic else None,
    }
    if today is None:
        return out
    out["IZHODIŠČNI_LETNI_STROŠEK"] = _eur(today)
    best = None
    for idx, cost in costs.items():
        if cost is None:
            continue
        saving = today - cost
        out[f"STROŠEK_SCENARIJ_{idx}"] = _eur(cost)
        out[f"PRIHRANEK_SCENARIJ_{idx}"] = _eur(saving)
        if today:
            out[f"RELATIVNI_PRIHRANEK_SCENARIJ_{idx}"] = _slo(saving / today * 100.0, 1)
        if best is None or saving > best[1]:
            best = (idx, saving, cost)
    if best:
        idx, saving, cost = best
        out["PREDLAGANI_SCENARIJ"] = SCENARIJ_IMENA[idx]
        out["LETNI_STROŠEK_PREDLAGANEGA_SCENARIJA"] = _eur(cost)
        out["LETNI_PRIHRANEK_PREDLAGANEGA_SCENARIJA"] = _eur(saving)
        if today:
            out["RELATIVNI_PRIHRANEK_PREDLAGANEGA_SCENARIJA"] = _slo(saving / today * 100.0, 1)
    return out


def _ponudba_values(values):
    """Ponudba: iz simulacije samo naročnik, lokacija, datum in scenarij.
    Številka, veljavnost, nadomestilo in pripravljavec ostanejo rdeči."""
    return {
        "NAROCNIK_NAZIV": values.get("NAROCNIK"),
        "NAROCNIK_LOKACIJA": values.get("LOKACIJA"),
        "PONUDBA_DATUM": values.get("DATUM_ANALIZE"),
        "IZBRANI_SCENARIJ_UPRAVLJANJA": values.get("PREDLAGANI_SCENARIJ"),
    }

def _omejitve_scenarijev(snapshot, primary):
    """DP023/DP024: fiksno besedilo, dopolnjeno z nastavitvami iz appa."""
    args = snapshot.get("simulation_args", {}) or {}
    conn = _num(args.get("prikljucna_moc"))
    p_bhee = _num(primary.get("BHEE moč (kW)")) if primary else None
    if p_bhee is None:
        p_bhee = _num(args.get("moc_baterije"))
    reserve = _num(args.get("backup_reserve_kwh")) or 0.0

    def kw(v):
        return _slo(v, 0 if float(v).is_integer() else 1) + " kW"

    common = []
    if conn:
        common.append(f"omejitev priključne moči {kw(conn)}")
    if p_bhee:
        common.append(f"moč BHEE največ {kw(p_bhee)}")
    common.append("obratovanje BHEE v območju SoC 10–90 %")
    if reserve > 0:
        common.append(f"rezerva BHEE {_slo(reserve, 0)} kWh")

    if args.get("hybrid_peak_sh"):
        peak = _num(args.get("peak_shaving_power"))
        s1 = ["rezanje konic" + (f" nad {kw(peak)}" if peak else "")
              + " s polnjenjem tudi iz omrežja"]
    elif args.get("grid_to_HEE"):
        s1 = ["polnjenje iz viškov SE in iz omrežja v cenovno ugodnih intervalih"]
    else:
        s1 = ["polnjenje samo iz viškov SE, brez polnjenja iz omrežja"]
    s1 += common + ["brez sodelovanja na trgu prožnosti"]
    s2 = (["polnjenje iz SE in omrežja glede na SPOT cene, ki so znane le en dan vnaprej"]
          + common + ["brez sodelovanja na trgu prožnosti"])

    def sentence(parts):
        text = "; ".join(parts) + "."
        return text[0].upper() + text[1:]

    return {"DP023_Omejitve_scenarij_1": sentence(s1),
            "DP024_Omejitve_scenarij_2": sentence(s2)}

def _osnovna_values(values, primary, fixed, dynamic, baseline, energy, snapshot):
    out = {}

    def rv(row, key):
        return _num(row.get(key)) if row else None

    out["DP001_Narocnik"] = values.get("NAROCNIK")
    out["DP002_Lokacija"] = values.get("LOKACIJA")
    out["DP003_Merilno_mesto"] = values.get("MERILNO_MESTO")
    out["DP004_Datum_analize"] = values.get("DATUM_ANALIZE")
    inv_se = rv(primary, "Investicija SE brez DDV (€)")
    inv_bhee = rv(primary, "Investicija BHEE brez DDV (€)")
    out["DP005_Investicija_SE_EUR"] = inv_se
    out["DP006_Investicija_BHEE_EUR"] = inv_bhee
    if inv_se is not None or inv_bhee is not None:
        out["DP005+DP006_Skupna_investicija"] = (inv_se or 0.0) + (inv_bhee or 0.0)
    out["DP007_Moc_SE_kWp"] = rv(primary, "Projektna SE (kW)")
    total_se = rv(primary, "Skupna SE po investiciji (kW)")
    production = values.get("LETNA_PROIZVODNJA_SE_KWH")
    if _num(production) and total_se:
        out["DP008_Specificna_proizvodnja_kWh_kWp"] = _num(production) / total_se
    out["DP009_Moc_BHEE_kW"] = rv(primary, "BHEE moč (kW)")
    out["DP010_Kapaciteta_BHEE_kWh"] = rv(primary, "BHEE kapaciteta (kWh)")
    # Cena EE = strošek prevzete energije iz omrežja / prevzem (brez PPA stroška
    # obstoječe SE in brez prihodka od oddaje).
    energy_cost = _num(baseline.get("Strošek prevzete energije pred investicijo (€)"))
    if energy_cost is None:
        energy_cost = _num(baseline.get("Strošek energije pred investicijo (€)"))
        ppa = _num(baseline.get("Strošek PPA obstoječe SE pred investicijo (€)")) or 0.0
        if energy_cost is not None:
            energy_cost -= ppa
    energy_import = _num(baseline.get("Prevzem pred investicijo (kWh)"))
    if energy_cost and energy_import:
        out["DP011_Cena_EE_EUR_MWh"] = energy_cost / energy_import * 1000.0
    out["DP012_Stroski_vzdrzevanja_EUR_leto"] = rv(primary, "Vzdrževanje skupaj (€)")
    out["DP013_Subvencija_EUR"] = rv(primary, "Subvencija (€)")
    out["DP014_Opis_scenarij_1"] = (
        "Samooskrba: BHEE shranjuje presežke SE in zmanjšuje prevzem iz omrežja." if fixed else None)
    out["DP015_Opis_scenarij_2"] = (
        "Dinamično upravljanje: BHEE se polni in prazni glede na tržne cene energije." if dynamic else None)
    if energy_import is not None:
        for key, row in (("DP016_Prihranek_energije_S1_kWh", fixed), ("DP017_Prihranek_energije_S2_kWh", dynamic)):
            after = rv(row, "Prevzem iz omrežja (kWh)")
            if after is not None:
                out[key] = energy_import - after
    s1 = rv(fixed, "Letni prihranek (€)")
    s2 = rv(dynamic, "Letni prihranek (€)")
    out["DP018_Letni_prihranek_S1_EUR"] = s1
    out["DP019_Letni_prihranek_S2_EUR"] = s2
    if s1 is not None or s2 is not None:
        out["DP018/DP019_Letni_prihranek"] = " / ".join(
            _slo(v, 0) + " €" if v is not None else NOT_APPLICABLE for v in (s1, s2))
    payback = rv(primary, "Vračilna doba (let)")
    out["DP020_Vracilna_doba_leta"] = payback if payback and payback > 0 else None
    out.update(_omejitve_scenarijev(snapshot, primary))
    meta = snapshot.get("profile_metadata", {}) or {}
    out["DP021_Profil_odjema_datoteka_obdobje"] = meta.get("period")
    additional = _num(meta.get("additional_load_kwh"))
    if additional is None:
        # Fallback: letni oceni TČ in EV iz vnosa v appu (0, če nista vključeni).
        args = snapshot.get("simulation_args", {}) or {}
        additional = 0.0
        if args.get("heat_pump_enabled"):
            additional += _num(args.get("heat_pump_annual_consumption_kwh")) or 0.0
        if args.get("ev_enabled") or args.get("ev_fleet_enabled"):
            additional += _num(args.get("ev_annual_consumption_kwh")) or 0.0
    out["DP022_Dodatni_porabniki_kWh_leto"] = additional
    return out


# ---------------------------------------------------------------------------
# Polnjenje .docx
# ---------------------------------------------------------------------------

BLOCK_NAMES = ("OBSTOJECA", "NOVA", "MODEL_DINAMICNI", "MODEL_STATICNI", "MODEL_SAMOOSKRBA",
               "MODEL_KOMBINIRANI", "MODEL_KONICE", "NOVA_SE", "BREZ_NOVE_SE", "NOVA_BHEE",
               "KONICA_VISJA")
_BLOCK_RE = re.compile(r"^\[(START|END)_(" + "|".join(BLOCK_NAMES) + r")\]$")


def _active_blocks(values):
    """Kateri bloki [START_X]…[END_X] ostanejo v dokumentu."""
    active = {values.get("_VARIANTA") or "OBSTOJECA"}
    # Najprimernejši model: višji NPV med dinamičnim in samooskrbo (sicer višji prihranek).
    candidates = []
    for name, npv_key, saving_key in (("MODEL_DINAMICNI", "NPV_DINAMICNI_EUR", "PRIHRANEK_DINAMICNI_EUR"),
                                      ("MODEL_SAMOOSKRBA", "NPV_SAMOOSKRBA_EUR", "PRIHRANEK_SAMOOSKRBA_EUR")):
        npv, saving = _num(values.get(npv_key)), _num(values.get(saving_key))
        if npv is not None or saving is not None:
            candidates.append((npv if npv is not None else float("-inf"),
                               saving if saving is not None else float("-inf"), name))
    active.add(max(candidates)[2] if candidates else "MODEL_DINAMICNI")
    active |= set(values.get("_BLOKI") or ())
    return active


def _apply_variant_blocks(document, active):
    """Bloki [START_X] … [END_X] (X iz BLOCK_NAMES) v telesu dokumenta.
    Blok, ki je v active, ostane (izbrišejo se samo oznake), ostali se izbrišejo cel.
    Oznake morajo biti vsaka v svojem odstavku."""
    if isinstance(active, str):
        active = {active}
    from docx.oxml.ns import qn
    body = document.element.body
    removing = None
    for el in list(body.iterchildren()):
        text = ""
        if el.tag == qn("w:p"):
            text = "".join(t.text or "" for t in el.iter(qn("w:t"))).strip()
        match = _BLOCK_RE.match(text)
        if match:
            kind, name = match.groups()
            if kind == "START" and name not in active:
                removing = name
            elif kind == "END" and removing == name:
                removing = None
            body.remove(el)
            continue
        if removing:
            body.remove(el)


_ROW_TAG_RE = re.compile(r"^\s*\[VRSTICA_([A-Z_]+)\]")


def _apply_row_tags(document, active):
    """Vrstica tabele, ki se v prvi celici začne z [VRSTICA_X], ostane samo,
    če je X v active (oznaka se izbriše); sicer se izbriše cela vrstica."""
    from docx.oxml.ns import qn
    active = set(active or ())
    for tr in list(document.element.body.iter(qn("w:tr"))):
        tc = tr.find(qn("w:tc"))
        if tc is None:
            continue
        texts = list(tc.iter(qn("w:t")))
        joined = "".join(t.text or "" for t in texts)
        match = _ROW_TAG_RE.match(joined)
        if not match:
            continue
        if match.group(1) not in active:
            tr.getparent().remove(tr)
            continue
        remove = match.end()
        for t in texts:  # odstrani oznako (lahko je razdeljena čez več runov)
            if remove <= 0:
                break
            text = t.text or ""
            t.text = text[remove:]
            remove -= len(text)


def _iter_paragraph_elements(document):
    from docx.oxml.ns import qn

    parts = [document.element.body]
    for section in document.sections:
        for part in (section.header, section.footer, section.first_page_header,
                     section.first_page_footer, section.even_page_header, section.even_page_footer):
            try:
                if part is not None and not part.is_linked_to_previous:
                    parts.append(part._element)
            except Exception:
                continue
    seen = set()
    for root in parts:
        for p in list(root.iter(qn("w:p"))):
            if p not in seen:
                seen.add(p)
                yield p


def _run_elements(p):
    from docx.oxml.ns import qn
    # Neposredni runi in runi v hiperpovezavah / poljih (w:ins, w:hyperlink).
    return [r for r in p.iter(qn("w:r")) if r.getparent() is p or r.getparent().tag in (
        qn("w:hyperlink"), qn("w:ins"), qn("w:smartTag"))]


def _run_text(r):
    from docx.oxml.ns import qn
    return "".join(t.text or "" for t in r.iter(qn("w:t")))


def _set_run_text(r, text):
    from docx.oxml.ns import qn
    ts = list(r.iter(qn("w:t")))
    if not ts:
        return
    ts[0].text = text
    ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in ts[1:]:
        t.text = ""


def _split_run(r, offset):
    """Razdeli run pri ``offset`` znakov; vrne novi (desni) run."""
    text = _run_text(r)
    right = copy.deepcopy(r)
    _set_run_text(r, text[:offset])
    _set_run_text(right, text[offset:])
    r.addnext(right)
    return right


def _make_red(r):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    rpr = r.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        r.insert(0, rpr)
    color = rpr.find(qn("w:color"))
    if color is None:
        color = OxmlElement("w:color")
        rpr.append(color)
    color.set(qn("w:val"), RED)
    for tag in ("w:b",):
        if rpr.find(qn(tag)) is None:
            rpr.append(OxmlElement(tag))


def _replace_in_paragraph(p, resolver):
    """Zamenja vsa [POLJA] v odstavku od leve proti desni.

    ``resolver(field) -> (text, red)``. Word pogosto razbije polje na več
    runov, zato najprej ujemanje izoliramo v lastne rune, besedilo vpišemo v
    prvega in ostale odstranimo; oblikovanje prvega runa ostane.
    Vrne seznam (polje, rdeče).
    """
    found = []
    cursor = 0
    while True:
        runs = [r for r in _run_elements(p) if _run_text(r)]
        full = "".join(_run_text(r) for r in runs)
        m = FIELD_RE.search(full, cursor)
        if m is None:
            return found
        text, red = resolver(m.group(1))
        if red:
            text = m.group(0)
        start, end = m.start(), m.end()
        pos = 0
        selected = []
        for r in runs:
            t = _run_text(r)
            r_start, r_end = pos, pos + len(t)
            pos = r_end
            if r_end <= start or r_start >= end:
                continue
            if r_start < start:
                r = _split_run(r, start - r_start)
                r_start = start
            if r_end > end:
                _split_run(r, end - r_start)
            selected.append(r)
        _set_run_text(selected[0], text)
        for r in selected[1:]:
            r.getparent().remove(r)
        if red:
            _make_red(selected[0])
        found.append((m.group(1), red))
        cursor = start + len(text)


def _set_cell_text(cell, text):
    paragraphs = cell.paragraphs
    if not paragraphs:
        return
    runs = paragraphs[0].runs
    if runs:
        runs[0].text = text
        for r in runs[1:]:
            r.text = ""
    else:
        paragraphs[0].add_run(text)
    for extra in paragraphs[1:]:
        for r in extra.runs:
            r.text = ""


def _rename_labels(document, horizon_years):
    """Statični -> Trenutno stanje, drugi 'Statični'/'Drugi scenarij' -> Samooskrba."""
    horizon = None
    if horizon_years:
        horizon = _slo(horizon_years, 0)
    for table in document.tables:
        for row in table.rows:
            seen_static = 0
            for cell in row.cells:
                text = cell.text.strip()
                if text == "Statični":
                    seen_static += 1
                    _set_cell_text(cell, "Trenutno stanje" if seen_static == 1 else "Samooskrba")
                elif text == "Drugi scenarij":
                    _set_cell_text(cell, "Samooskrba")
                elif text == "Razlika":
                    _set_cell_text(cell, "Razlika (dinamični − samooskrba)")
                elif text in ("Statični model", "Statični tarifni model"):
                    _set_cell_text(cell, "Trenutno stanje")
                elif text == "Razlika (prihranek) glede na statični model":
                    _set_cell_text(cell, "Razlika (prihranek) glede na trenutno stanje")
                elif horizon and text == "IRR 15 let":
                    _set_cell_text(cell, f"IRR {horizon} let")
    if horizon:
        for paragraph in document.paragraphs:
            if paragraph.text.strip() == "Ekonomski rezultati in kazalniki (15 let)":
                for run in paragraph.runs:
                    if "15 let" in run.text:
                        run.text = run.text.replace("15 let", f"{horizon} let")


def _excel_column_paragraphs(document):
    """Odstavki v stolpcih z naslovom 'Excel polje' ostanejo nespremenjeni."""
    skip = set()
    for table in document.tables:
        excel_cols = set()
        for row in table.rows:
            for idx, cell in enumerate(row.cells):
                if cell.text.strip() in ("Excel polje", "Oznaka dinamičnega polja"):
                    excel_cols.add(idx)
        if not excel_cols:
            continue
        for row in table.rows:
            for idx, cell in enumerate(row.cells):
                if idx in excel_cols:
                    for p in cell._tc.iter():
                        if p.tag.endswith("}p"):
                            skip.add(p)
    return skip


SUMMARY_UNITS = {
    "INVESTICIJA_SKUPAJ_EUR": " €",
    "SUBVENCIJA_SKUPAJ_EUR": " €",
    "LETNI_PRIHRANEK_EUR": " €/leto",
    "VRACILNA_DOBA_LET": " let",
    "NPV_EUR": " €",
    "IRR_PROCENT": " %",
    "DP005+DP006_Skupna_investicija": " €",
    "DP020_Vracilna_doba_leta": " let",
}


# Osnovna analiza nima stolpca z enotami, zato enote vedno dodamo.
DP_UNITS = {
    "DP005_Investicija_SE_EUR": " €",
    "DP006_Investicija_BHEE_EUR": " €",
    "DP007_Moc_SE_kWp": " kWp",
    "DP008_Specificna_proizvodnja_kWh_kWp": " kWh/kWp",
    "DP009_Moc_BHEE_kW": " kW",
    "DP010_Kapaciteta_BHEE_kWh": " kWh",
    "DP011_Cena_EE_EUR_MWh": " €/MWh",
    "DP012_Stroski_vzdrzevanja_EUR_leto": " €/leto",
    "DP013_Subvencija_EUR": " €",
    "DP016_Prihranek_energije_S1_kWh": " kWh/leto",
    "DP017_Prihranek_energije_S2_kWh": " kWh/leto",
    "DP018_Letni_prihranek_S1_EUR": " €/leto",
    "DP019_Letni_prihranek_S2_EUR": " €/leto",
    "DP022_Dodatni_porabniki_kWh_leto": " kWh/leto",
}





# ---------------------------------------------------------------------------
# Grafi in omrežninske tabele (zahtevna analiza): slike iz templata zamenjamo
# z dejanskimi PNG iz simulacije. Diagrami in logotipi ostanejo.
# ---------------------------------------------------------------------------

BG = "#ffffff"
PANEL = "#f2f5f9"
GRID = "#d0d7e0"
TEXT = "#1f2d3d"
ACCENT = "#0077b6"

# slika v templatu -> kaj narišemo
ZAHTEVNA_IMAGES = {
    "image7.png": ("profile", None),
    "image15.png": ("battery", None),
    "image10.png": ("network_table", "current"),
    "image11.png": ("remove", None),
    "image12.png": ("network_compare", "current"),
    "image13.png": ("network_agreed", "current"),
    "image9.png": ("network_compare", "dynamic"),
    "image14.png": ("network_table", "fixed"),
}

# BHEE prihranki: slika »Izmerjeni profil merilnega mesta«
PRIHRANKI_IMAGES = {
    "image2.png": ("meter_profile", None),
}

MODEL_TITLES = {
    "current": "Trenutno stanje brez nove investicije",
    "dynamic": "Cenovna optimizacija baterije (Dynamic BSP)",
    "fixed": "Samooskrba z zmanjšanjem prevzema",
}


def _fig_to_png(fig):
    import matplotlib.pyplot as plt
    stream = BytesIO()
    fig.savefig(stream, format="png", dpi=150, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    return stream.getvalue()


def _style_axes(ax):
    ax.set_facecolor(BG)
    ax.tick_params(colors=TEXT, labelsize=8)
    for spine in ax.spines.values():
        spine.set_color(GRID)
    ax.grid(True, color=GRID, linewidth=0.5, alpha=0.7)
    ax.xaxis.label.set_color(TEXT)
    ax.yaxis.label.set_color(TEXT)
    ax.title.set_color(TEXT)


def _month_axis(ax):
    import matplotlib.dates as mdates
    months = ["jan", "feb", "mar", "apr", "maj", "jun", "jul", "avg", "sep", "okt", "nov", "dec"]
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(
        __import__("matplotlib.ticker", fromlist=["FuncFormatter"]).FuncFormatter(
            lambda x, _pos: months[mdates.num2date(x).month - 1]))


def _new_fig(width=10, height=4.2):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(width, height))
    fig.patch.set_facecolor(BG)
    _style_axes(ax)
    return fig, ax


def _render_profile(data):
    import numpy as np
    fig, ax = _new_fig()
    times = data["time"]
    ax.plot(times, np.asarray(data["load_kw"], dtype=float), color=ACCENT, linewidth=0.4, label="Poraba objekta (kW)")
    if data.get("se_kw") is not None:
        ax.plot(times, np.asarray(data["se_kw"], dtype=float), color="#2e9e2e", linewidth=0.4, alpha=0.8,
                label="Proizvodnja SE (kW)")
    ax.set_title("Profil porabe in proizvodnje SE (povprečna moč v 15-min intervalu)", fontsize=10)
    ax.set_ylabel("Moč (kW)")
    ax.set_xlabel("Datum in čas")
    _month_axis(ax)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8, loc="upper left")
    return _fig_to_png(fig)


def _render_meter_profile(data):
    """Izmerjeni profil MM (neto moč = A+ − A−), kot graf v appu."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    import numpy as np
    import pandas as pd
    times = pd.to_datetime(pd.Series(data["time"]), errors="coerce")
    net = np.asarray(data["net_kw"], dtype=float)
    fig, ax = plt.subplots(figsize=(11, 4.6))
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    ax.plot(times, net, color="#636efa", linewidth=0.5)
    ax.axhline(0, color="#9aa5b1", linewidth=0.8)
    ax.grid(color="#e1e6ec", linewidth=0.6)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("Izmerjeni profil merilnega mesta", loc="left", fontsize=12, color="#2a3f5f")
    ax.set_xlabel("Datum in čas", color="#2a3f5f")
    ax.set_ylabel("Neto moč na merilnem mestu (kW)", color="#2a3f5f")
    ax.tick_params(colors="#2a3f5f", labelsize=8, length=0)
    ax.xaxis.set_major_locator(mdates.MonthLocator(interval=2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
    fig.tight_layout()
    stream = BytesIO()
    fig.savefig(stream, format="png", dpi=150, facecolor=fig.get_facecolor())
    plt.close(fig)
    return stream.getvalue()


def _render_battery(data):
    import numpy as np
    fig, ax = _new_fig()
    times = data["time"]
    if data.get("charge_kw") is not None:
        ax.plot(times, np.asarray(data["charge_kw"], dtype=float), color="#6a4bd8", linewidth=0.5,
                label="Polnjenje BHEE (kW)")
    if data.get("discharge_kw") is not None:
        ax.plot(times, np.asarray(data["discharge_kw"], dtype=float), color="#0f9d7a", linewidth=0.5, alpha=0.85,
                label="Praznjenje BHEE (kW)")
    title = MODEL_TITLES.get(data.get("model"), "")
    ax.set_title("Moč baterijskega hranilnika" + (f" – {title}" if title else ""), fontsize=10)
    ax.set_ylabel("Moč baterijskega hranilnika (kW)")
    ax.set_xlabel("Čas")
    _month_axis(ax)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT, fontsize=8, loc="upper left")
    return _fig_to_png(fig)


def _cell(value):
    number = _num(value)
    if number is None:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return "" if value is None else str(value)
        if not math.isfinite(number):
            return ""
    return _slo(number, 0 if abs(number) >= 1000 or float(number).is_integer() else 2)


def _render_table(title, df, cards=None, subtitle=None, width=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import textwrap
    columns = [textwrap.fill(str(c), 22) for c in df.columns]
    rows = [[_cell(v) if i or not isinstance(v, str) else v for i, v in enumerate(r)]
            for r in df.itertuples(index=False)]
    n_rows = len(rows) + 1 + max(c.count("\n") for c in columns) * 0.6
    card_h = 0.9 if cards else 0.0
    head_h = 0.55 + (0.3 if subtitle else 0.0)
    height = head_h + card_h + 0.32 * n_rows + 0.2
    width = width or max(8.0, min(14.0, 1.6 * len(columns)))
    fig = plt.figure(figsize=(width, height))
    fig.patch.set_facecolor(BG)
    top = 1.0
    fig.text(0.01, top - 0.30 / height, title, color=TEXT, fontsize=12, fontweight="bold", va="top")
    if subtitle:
        fig.text(0.01, top - 0.62 / height, subtitle, color="#5b6b7c", fontsize=8, va="top")
    if cards:
        card_top = 1.0 - head_h / height
        width_each = 0.98 / len(cards)
        for idx, (label, value) in enumerate(cards):
            ax = fig.add_axes([0.01 + idx * width_each, card_top - card_h / height + 0.08 / height,
                               width_each - 0.015, (card_h - 0.12) / height])
            ax.set_facecolor(PANEL)
            ax.set_xticks([]); ax.set_yticks([])
            for spine in ax.spines.values():
                spine.set_color(GRID)
            ax.text(0.04, 0.75, label, color="#5b6b7c", fontsize=8, transform=ax.transAxes, va="center")
            ax.text(0.04, 0.32, value, color=ACCENT, fontsize=14, transform=ax.transAxes, va="center")
    table_h = 0.32 * n_rows / height
    ax = fig.add_axes([0.01, 0.1 / height, 0.98, table_h])
    ax.axis("off")
    table = ax.table(cellText=rows or [[""] * len(columns)], colLabels=columns, loc="upper center",
                     cellLoc="right", colLoc="center", bbox=[0, 0, 1, 1])
    table.auto_set_font_size(False)
    table.set_fontsize(8)
    for (r, c), cell in table.get_celld().items():
        cell.set_edgecolor(GRID)
        cell.set_facecolor(PANEL if r == 0 else BG)
        cell.get_text().set_color(TEXT)
        if r == 0:
            cell.get_text().set_fontweight("bold")
            cell.get_text().set_wrap(True)
        if c == 0 and r > 0:
            cell.get_text().set_ha("left")
    return _fig_to_png(fig)


def _render_missing(text):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig = plt.figure(figsize=(8, 1.2))
    fig.patch.set_facecolor("white")
    fig.text(0.5, 0.5, text, color="#" + RED, fontsize=12, fontweight="bold", ha="center", va="center")
    return _fig_to_png(fig)


def _visual_png(kind, key, visuals):
    network = (visuals.get("network") or {}).get(key) if key else None
    if kind == "profile" and visuals.get("profile"):
        return _render_profile(visuals["profile"])
    if kind == "meter_profile":
        meter = visuals.get("meter")
        if not meter and visuals.get("profile"):
            # starejši rezultati: shranjen je samo prevzem (A+)
            meter = {"time": visuals["profile"]["time"], "net_kw": visuals["profile"]["load_kw"]}
        return _render_meter_profile(meter) if meter else None
    if kind == "battery" and visuals.get("battery"):
        return _render_battery(visuals["battery"])
    if kind == "network_table" and network:
        titles = {"current": "Omrežnina po trenutnem stanju",
                  "fixed": "Omrežnina – Samooskrba z zmanjšanjem prevzema",
                  "dynamic": "Omrežnina – Cenovna optimizacija baterije (Dynamic BSP)"}
        return _render_network_split(titles.get(key, "Omrežnina"), network["before_table"])
    if kind == "network_compare" and network:
        before, after = _num(network.get("before_total")) or 0.0, _num(network.get("after_total")) or 0.0
        cards = [("Omrežnina pred optimizacijo", f"{_slo(before, 0)} €/leto"),
                 ("Omrežnina po optimizaciji", f"{_slo(after, 0)} €/leto"),
                 ("Letni učinek optimizacije moči", f"{_slo(before - after, 0)} €/leto")]
        png = _render_table(f"Samodejna optimizacija omrežnine – {MODEL_TITLES.get(key, key)}",
                            network["comparison"], cards=cards,
                            subtitle="Optimizirane dogovorjene moči se uporabljajo v končni ekonomiki.")
        if key == "dynamic" and network.get("agreed") is not None:
            return _stack_png([png, _render_table("Predlagane dogovorjene moči", network["agreed"])])
        return png
    if kind == "network_agreed" and network and network.get("agreed") is not None:
        return _render_table("Predlagane dogovorjene moči", network["agreed"])
    return None


def _render_network_split(title, df):
    """Široko tabelo omrežnine (11 stolpcev) razdeli na dve: moči in stroški."""
    cols = list(df.columns)
    if len(cols) < 8:
        return _render_table(title, df, subtitle="Izračun pri trenutno nastavljenih dogovorjenih močeh.")
    block = cols[0]
    cost_cols = [c for c in cols[1:] if str(c).lower().startswith(("strošek", "skupni"))]
    power_cols = [c for c in cols[1:] if c not in cost_cols]
    if not cost_cols or not power_cols:
        return _render_table(title, df, subtitle="Izračun pri trenutno nastavljenih dogovorjenih močeh.")
    first = df[block].astype(str).str.strip().str.lower()
    power_df = df.loc[first != "skupno", [block] + power_cols].reset_index(drop=True)
    cost_df = df[[block] + cost_cols].reset_index(drop=True)
    width = 10.0
    return _stack_png([
        _render_table(f"{title} – moči", power_df,
                      subtitle="Izračun pri trenutno nastavljenih dogovorjenih močeh (kW).", width=width),
        _render_table(f"{title} – stroški (€)", cost_df, width=width),
    ])


def _stack_png(pngs):
    from PIL import Image
    images = [Image.open(BytesIO(p)).convert("RGB") for p in pngs]
    width = max(i.width for i in images)
    out = Image.new("RGB", (width, sum(i.height for i in images)), BG)
    y = 0
    for image in images:
        out.paste(image, (0, y))
        y += image.height
    stream = BytesIO()
    out.save(stream, format="PNG")
    return stream.getvalue()


# Oznake slik v templatu: [SLIKA_X] tik pred sliko (v istem odstavku ali
# odstavku pred njo). Skripta zamenja prvo sliko za oznako, oznako pa izbriše.
# Ime datoteke slike ni pomembno (Word ob shranjevanju slike preimenuje).
IMAGE_TAGS = {
    "SLIKA_PROFIL": ("profile", None),
    "SLIKA_BATERIJA": ("battery", None),
    "SLIKA_OMREZNINA_TRENUTNO": ("network_table", "current"),
    "SLIKA_OMREZNINA_SAMOOSKRBA": ("network_table", "fixed"),
    "SLIKA_OMREZNINA_DINAMICNI": ("network_table", "dynamic"),
    "SLIKA_OMREZNINA_OPTIMIZACIJA_TRENUTNO": ("network_compare", "current"),
    "SLIKA_OMREZNINA_OPTIMIZACIJA_DINAMICNI": ("network_compare", "dynamic"),
    "SLIKA_OMREZNINA_OPTIMIZACIJA_SAMOOSKRBA": ("network_compare", "fixed"),
    "SLIKA_DOGOVORJENE_MOCI": ("network_agreed", "current"),
    "SLIKA_PROFIL_MERILNEGA_MESTA": ("meter_profile", None),
}
_IMAGE_TAG_RE = re.compile(r"\[(SLIKA_[A-Z0-9_]+)\]")


def _set_image(document, blip, png):
    """Zamenja vsebino slike (blip) s PNG; širina ostane, višina po razmerju."""
    from docx.oxml.ns import qn
    from PIL import Image

    part = document.part.related_parts.get(blip.get(qn("r:embed")))
    if part is None:
        return
    part._blob = png
    drawing = blip
    while drawing is not None and drawing.tag != qn("w:drawing"):
        drawing = drawing.getparent()
    if drawing is not None:
        with Image.open(BytesIO(png)) as image:
            ratio = image.height / float(image.width)
        for ext in list(drawing.iter(qn("wp:extent"))) + list(drawing.iter(qn("a:ext"))):
            cx = ext.get("cx")
            if cx:
                ext.set("cy", str(int(int(cx) * ratio)))


def _render_for(kind, key, visuals, label, missing):
    try:
        png = _visual_png(kind, key, visuals or {})
    except Exception as error:  # slika ne sme podreti celega dokumenta
        png = None
        missing.append(f"{label}: {error}")
    if png is None:
        png = _render_missing("Graf/tabela ni na voljo – ponovno zaženi primerjavo")
        missing.append(f"{label} ({kind} {key or ''})".strip())
    return png


def _replace_tagged_images(document, visuals):
    """Zamenja slike za oznakami [SLIKA_X]. Vrne (število oznak, seznam manjkajočih)."""
    from docx.oxml.ns import qn

    missing, count = [], 0
    for p in list(_iter_paragraph_elements(document)):
        text = "".join(_run_text(r) for r in _run_elements(p))
        tags = _IMAGE_TAG_RE.findall(text)
        if not tags:
            continue
        # oznake izbrišemo iz besedila
        for t in p.iter(qn("w:t")):
            if t.text and "[" in t.text or (t.text and "SLIKA_" in t.text):
                t.text = _IMAGE_TAG_RE.sub("", t.text)
        if _IMAGE_TAG_RE.search("".join(_run_text(r) for r in _run_elements(p))):
            # oznaka je bila razbita čez več runov
            runs = _run_elements(p)
            whole = _IMAGE_TAG_RE.sub("", "".join(_run_text(r) for r in runs))
            first = True
            for r in runs:
                for t in r.iter(qn("w:t")):
                    t.text = whole if first else ""
                    first = False
        # slike: najprej v istem odstavku, sicer v naslednjih odstavkih
        blips = list(p.iter(qn("a:blip")))
        nxt = p.getnext()
        hops = 0
        while len(blips) < len(tags) and nxt is not None and hops < 3:
            blips += list(nxt.iter(qn("a:blip")))
            nxt = nxt.getnext()
            hops += 1
        for tag, blip in zip(tags, blips):
            count += 1
            if tag not in IMAGE_TAGS:
                missing.append(f"neznana oznaka slike [{tag}]")
                continue
            kind, key = IMAGE_TAGS[tag]
            _set_image(document, blip, _render_for(kind, key, visuals, f"slika [{tag}]", missing))
        for tag in tags[len(blips):]:
            missing.append(f"oznaka [{tag}] nima slike za seboj")
    return count, missing


def _replace_images(document, visuals, mapping=None):
    """Starejši templati brez oznak: slike po imenu datoteke (ZAHTEVNA_IMAGES)."""
    from docx.oxml.ns import qn

    mapping = ZAHTEVNA_IMAGES if mapping is None else mapping
    missing = []
    for blip in list(document.element.body.iter(qn("a:blip"))):
        part = document.part.related_parts.get(blip.get(qn("r:embed")))
        if part is None:
            continue
        name = str(part.partname).rsplit("/", 1)[-1]
        if name not in mapping:
            continue
        kind, key = mapping[name]
        if kind == "remove":
            drawing = blip
            while drawing is not None and drawing.tag != qn("w:drawing"):
                drawing = drawing.getparent()
            if drawing is not None:
                drawing.getparent().remove(drawing)
            continue
        _set_image(document, blip, _render_for(kind, key, visuals, f"slika {name}", missing))
    return missing

def _drop_unit_after(p, phrase):
    """»se ne povrne let« -> »se ne povrne« (enota v templatu za poljem)."""
    from docx.oxml.ns import qn
    texts = list(p.iter(qn("w:t")))
    if phrase not in "".join(t.text or "" for t in texts):
        return
    for i, t in enumerate(texts):
        if not t.text or phrase not in t.text:
            continue
        t.text = re.sub(re.escape(phrase) + r"\s*(let|leta|let\.)\b", phrase, t.text)
        if t.text.endswith(phrase):
            for nxt in texts[i + 1:]:
                if not nxt.text:
                    continue
                nxt.text = re.sub(r"^\s*(let|leta)\b", "", nxt.text)
                break


def fill_template(template_path, values, visuals=None):
    """Izpolni template. Vrne (bytes, seznam rdečih polj)."""
    from docx import Document

    document = Document(str(template_path))
    _apply_variant_blocks(document, _active_blocks(values))
    _apply_row_tags(document, values.get("_VRSTICE", {"PPA", "SPOT_PREVZEM", "SPOT_ODDAJA"}))
    tagged, image_missing = _replace_tagged_images(document, visuals)
    if not tagged:  # template brez oznak [SLIKA_X]
        if Path(template_path).name == ZAHTEVNA_TEMPLATE.name:
            image_missing = _replace_images(document, visuals)
        elif Path(template_path).name == PRIHRANKI_TEMPLATE.name:
            image_missing = _replace_images(document, visuals, PRIHRANKI_IMAGES)
    if Path(template_path).name in (ZAHTEVNA_TEMPLATE.name, OSNOVNA_TEMPLATE.name):
        _rename_labels(document, _num(values.get("OBDOBJE_ANALIZE_LET")))
    skip = _excel_column_paragraphs(document)
    missing = []
    # Enote dodamo samo prvi pojavitvi (kartice v povzetku); drugje ima
    # template enoto že v sosednjem stolpcu ali besedilu.
    units_used = set()

    for p in _iter_paragraph_elements(document):
        if p in skip:
            continue
        whole = "".join(_run_text(r) for r in _run_elements(p)).strip()

        def resolver(field, whole=whole):
            value = values.get(field)
            if _is_missing(value):
                return f"[{field}]", True
            text = format_value(field, value)
            if (field in SUMMARY_UNITS and field not in units_used
                    and whole == f"[{field}]" and _num(value) is not None):
                text += SUMMARY_UNITS[field]
                units_used.add(field)
            elif field in DP_UNITS and _num(value) is not None:
                text += DP_UNITS[field]
            return text, False

        for field, red in _replace_in_paragraph(p, resolver):
            if red and field not in missing:
                missing.append(field)
        _drop_unit_after(p, NO_PAYBACK)

    stream = BytesIO()
    document.save(stream)
    return stream.getvalue(), missing + image_missing


def build_reports(snapshot, overrides=None):
    """Vrne {"zahtevna": (bytes, manjkajoča), "osnovna": (bytes, manjkajoča)}."""
    values = build_values(snapshot, overrides)
    reports = {
        "zahtevna": fill_template(ZAHTEVNA_TEMPLATE, values, snapshot.get("visuals")),
        "osnovna": fill_template(OSNOVNA_TEMPLATE, values),
    }
    for kind, path in (("prihranki", PRIHRANKI_TEMPLATE), ("ponudba", PONUDBA_TEMPLATE)):
        if path.exists():
            reports[kind] = fill_template(path, values, snapshot.get("visuals"))
    return reports


# ---------------------------------------------------------------------------
# Shranjevanje rezultatov primerjave na disk (da poročil ni treba delati
# s ponovno simulacijo).
# ---------------------------------------------------------------------------

def _safe_name(text):
    text = re.sub(r"[^\w\- ]+", "", str(text or "stranka"), flags=re.UNICODE).strip()
    return re.sub(r"\s+", "_", text) or "stranka"


def _picklable(value):
    import pickle
    try:
        pickle.dumps(value)
        return True
    except Exception:
        return False


def save_snapshot(snapshot, path=None):
    """Shrani snapshot (+ občutljivost, vnose) v porocila/snapshoti/. Vrne pot."""
    import pickle
    data = dict(snapshot)
    args = data.get("simulation_args")
    if isinstance(args, dict):
        data["simulation_args"] = {k: v for k, v in args.items() if _picklable(v)}
    data = {k: v for k, v in data.items() if _picklable(v)}
    if path is None:
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        customer = (data.get("metadata") or {}).get("customer")
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
        path = SNAPSHOT_DIR / f"{_safe_name(customer)}_{stamp}.pkl"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        pickle.dump(data, handle, protocol=pickle.HIGHEST_PROTOCOL)
    return path


def load_snapshot(path):
    import pickle
    with open(path, "rb") as handle:
        return pickle.load(handle)


def latest_snapshot():
    files = sorted(SNAPSHOT_DIR.glob("*.pkl"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


REPORT_TITLES = {
    "zahtevna": "Zahtevna analiza",
    "osnovna": "Osnovna analiza",
    "prihranki": "BHEE prihranki",
    "ponudba": "Ponudba za upravljanje BHEE",
}
