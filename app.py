#app.py

import streamlit as st
import tempfile
import os 
import base64
import hashlib
import re
import math
import numpy as np
try:
    import pvlib
except ImportError:
    pvlib = None
import unicodedata
import html
from io import BytesIO, StringIO
from main import main, main_investment_candidate
from data_analyzer import build_ken_optimized_power_table
import pandas as pd 
import plotly.graph_objects as go
from constants import Constants
from battery_capacity import battery_capacity_breakdown
from spot_pricing import surcharge_eur_per_kwh
from predpriprava_podatkov import priprava_podatkov
from csv_loader import (
    CSVLoader,
    heat_pump_profile_context,
    build_heat_pump_profile_for_timestamps,
    load_heat_pump_factor_series,
    build_ev_charging_profile_for_timestamps,
    build_ev_fleet_profile_for_timestamps,
    load_ev_reference_events,
    load_imported_ev_profile,
    build_imported_ev_profile,
)
from plotting import (
    plot_initial_data,
    plot_heat_pump_profile,
    plot_ev_charging_profile,
    plot_fixed_simulation,
    plot_dynamic_simulation,
    plot_baseline_consumption_profile,
    plot_solar_generation_profile,
    plot_battery_operation_profile,
    plot_battery_soc_profile,
    plot_community_consumption_selection,
    plot_community_consumption_vs_generation,
)
from PIL import Image
from community_section_gui import render_community_section
from reactive_power_gui import render_reactive_power_section
from excel_exporter import (
    build_uvozna_tabela_values_from_tables,
    export_uvozna_tabela_variant_columns_history,
)
from investment_optimizer import (
    build_battery_search_plan,
    make_battery_candidate_args,
    point_key,
    calculate_baseline_cost,
    evaluate_candidate_solution,
    calculate_financial_metrics,
    build_best_solution_summary,
    choose_dynamic_diagnostic_battery_baseline,
)
from contract_pricing import (
    ContractType,
    EnergyContract,
    ExportPricingType,
    NegativeDeviationSettlement,
    SpotIndexResolution,
    SpotAdjustmentType,
    validate_contract,
    calculate_contract_interval_costs,
)

from contract_profile_loader import load_contract_profile
from baseline_reconstruction import (
    load_idc_prices_xlsx,
    reconstruct_self_consumption_baseline,
    reconstruct_dynamic_baseline,
    reconstruct_measured_battery_baseline,
)


from ui_theme import (
    APP_THEME_CSS, LIGHT_THEME_CSS, THEME, apply_app_plot_theme,
    set_plot_theme_mode,
)


_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_FAVICON_PATH = os.path.join(_APP_DIR, "assets", "app_favicon.png")
_page_icon = Image.open(_APP_FAVICON_PATH) if os.path.exists(_APP_FAVICON_PATH) else "⚡"

st.set_page_config(
    page_title="Energetski in investicijski simulator",
    page_icon=_page_icon,
    layout="wide",
    initial_sidebar_state="expanded",
)

# Lastna vizualna tema aplikacije. Ne vpliva na izracune.
st.markdown(APP_THEME_CSS, unsafe_allow_html=True)


@st.cache_data(show_spinner=False)
def _loading_icon_data_uri():
    """Vrne vdelan ECE plamen za centralni loading overlay."""
    icon_path = os.path.join(_APP_DIR, "assets", "app_favicon.png")
    if not os.path.exists(icon_path):
        return ""
    with open(icon_path, "rb") as icon_file:
        encoded = base64.b64encode(icon_file.read()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _loading_overlay_markup(message):
    safe_message = html.escape(str(message or "Obdelujem podatke"))
    icon_uri = _loading_icon_data_uri()
    if icon_uri:
        icon_html = f'<img class="app-loading-logo" src="{icon_uri}" alt="">'
    else:
        icon_html = '<div class="app-loading-logo" style="font-size:52px;display:grid;place-items:center;">⚡</div>'
    return f"""
    <div class="app-loading-overlay" role="status" aria-live="polite">
        <div class="app-loading-panel">
            <div class="app-loading-visual">{icon_html}</div>
            <div class="app-loading-title">{safe_message}<span class="app-loading-dots"></span></div>
            <div class="app-loading-subtitle">Izračun poteka. Aplikacijo lahko pustite odprto.</div>
        </div>
    </div>
    """


def show_loading_overlay(message="Obdelujem podatke"):
    """Prikaže lasten centralni loading overlay in vrne Streamlit placeholder."""
    placeholder = st.empty()
    placeholder.markdown(_loading_overlay_markup(message), unsafe_allow_html=True)
    return placeholder


def update_loading_overlay(placeholder, message):
    """Posodobi besedilo aktivnega loading overlaya."""
    if placeholder is not None:
        placeholder.markdown(_loading_overlay_markup(message), unsafe_allow_html=True)


def hide_loading_overlay(placeholder):
    if placeholder is not None:
        placeholder.empty()


def _global_rerun_loader_markup():
    """Stalen DOM element, ki ga CSS prikaze med vsakim Streamlit rerunom."""
    icon_uri = _loading_icon_data_uri()
    if icon_uri:
        icon_html = f'<img class="app-global-loader-logo" src="{icon_uri}" alt="">'
    else:
        icon_html = '<div class="app-global-loader-logo" style="font-size:56px;display:grid;place-items:center;">⚡</div>'
    return f"""
    <div id="app-global-rerun-loader" aria-hidden="true">
        <div class="app-global-loader-center">
            {icon_html}
            <div class="app-global-loader-caption">Posodabljam podatke<span class="app-loading-dots"></span></div>
        </div>
    </div>
    """


# Globalni loader ob vsakem rerunu je namenoma odstranjen.
# Loader se prikazuje samo pri dejanski simulaciji ali optimizaciji.

st.markdown("""
<style>
/* Widget labeli: naj se ne krajšajo z ... */
div[data-testid="stWidgetLabel"],
div[data-testid="stWidgetLabel"] label,
div[data-testid="stWidgetLabel"] p,
div[data-testid="stWidgetLabel"] span {
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    word-break: normal !important;
    overflow-wrap: break-word !important;
    line-height: 1.25rem !important;
    max-width: 100% !important;
}

/* Labeli pri text_input, number_input, selectbox, slider */
.stTextInput label,
.stNumberInput label,
.stSelectbox label,
.stSlider label,
.stRadio label,
.stCheckbox label {
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    line-height: 1.25rem !important;
}

/* Captioni pod inputi */
div[data-testid="stCaptionContainer"] p {
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    line-height: 1.25rem !important;
}

/* Da se vsebina znotraj stolpcev ne odreže */
div[data-testid="column"] {
    overflow: visible !important;
}

/* Input polja naj zavzamejo celotno širino */
.stTextInput,
.stNumberInput,
.stSelectbox {
    width: 100% !important;
}

/* Malo več prostora med elementi */
div[data-testid="stVerticalBlock"] > div {
    overflow: visible !important;
}
</style>
""", unsafe_allow_html=True)

UVOZNA_HISTORY_PATH = os.path.join("output", "uvozna_tabela_zgodovina.xlsx")

GRAPH_PERIOD_OPTIONS = {
    "Celo leto": None,
    "Januar": 1,
    "Februar": 2,
    "Marec": 3,
    "April": 4,
    "Maj": 5,
    "Junij": 6,
    "Julij": 7,
    "Avgust": 8,
    "September": 9,
    "Oktober": 10,
    "November": 11,
    "December": 12,
}

MODEL_UI_TEXTS = {
    "fixed": {
        "title": "Samooskrba z zmanjšanjem prevzema iz omrežja",
        "short_title": "Zmanjšanje prevzema iz omrežja",
        "description": (
            "SE in baterija pokrivata sprotno porabo objekta. Baterija se polni iz viškov SE "
            "in lahko pomaga zmanjševati konice prevzema iz omrežja."
        ),
    },
    "dynamic": {
        "title": "Cenovna optimizacija baterije (Dynamic BSP)",
        "short_title": "Cenovna optimizacija baterije",
        "description": (
            "Baterija se upravlja glede na tržne cene energije: polni se v ugodnih obdobjih "
            "in prazni, ko je to ekonomsko najbolj smiselno."
        ),
    },
}


ANALYSIS_MODE_KNOWN = "Stranka pozna želene velikosti"
ANALYSIS_MODE_OPTIMIZE = "Program poišče primerne velikosti"
ANALYSIS_MODE_MIXED = "Kombinirani izbor: del velikosti je znan, del se optimizira"
ANALYSIS_MODE_OPTIONS = [ANALYSIS_MODE_KNOWN, ANALYSIS_MODE_OPTIMIZE]

SE_INVESTMENT_NONE = "Brez nove/dodatne SE"
SE_INVESTMENT_KNOWN = "Poznam želeno velikost SE"
SE_INVESTMENT_OPTIMIZE = "Program naj poišče optimalno SE"
SE_INVESTMENT_OPTIONS = [
    SE_INVESTMENT_NONE,
    SE_INVESTMENT_KNOWN,
    SE_INVESTMENT_OPTIMIZE,
]

BHEE_INVESTMENT_NONE = "Brez nove/dodatne BHEE"
BHEE_INVESTMENT_KNOWN = "Poznam želeno velikost BHEE"
BHEE_INVESTMENT_OPTIMIZE = "Program naj poišče optimalno BHEE"
BHEE_INVESTMENT_OPTIONS = [
    BHEE_INVESTMENT_NONE,
    BHEE_INVESTMENT_KNOWN,
    BHEE_INVESTMENT_OPTIMIZE,
]

ROOF_TYPE_OPTIONS = ["Pločevinasta", "Opečna", "Ravna", "Betonska"]

APP_DIR = os.path.dirname(os.path.abspath(__file__))
APP_ASSETS_DIR = os.path.join(APP_DIR, "assets")
DEFAULT_IDC_PRICES_PATH = os.path.join(APP_DIR, "data", "Zvezek2.xlsx")


def render_section_heading_with_icon(title, icon_filename, fallback_icon=""):
    """Prikaže majhno slikovno ikono poravnano z naslovom razdelka."""
    icon_path = os.path.join(APP_ASSETS_DIR, icon_filename)

    if os.path.exists(icon_path):
        with open(icon_path, "rb") as icon_file:
            icon_base64 = base64.b64encode(icon_file.read()).decode("ascii")
        icon_html = (
            f'<img src="data:image/png;base64,{icon_base64}" '
            'alt="" aria-hidden="true" '
            'style="width:48px;height:48px;object-fit:contain;flex:0 0 48px;">'
        )
    else:
        icon_html = (
            f'<span aria-hidden="true" style="font-size:40px;line-height:1;">'
            f'{html.escape(fallback_icon)}</span>'
        )

    heading_html = (
        '<div style="display:flex;align-items:center;gap:10px;'
        'margin:24px 0 12px 0;min-height:38px;">'
        f'{icon_html}'
        '<span style="font-size:1.5rem;font-weight:700;line-height:1.2;">'
        f'{html.escape(title)}'
        '</span></div>'
    )
    st.markdown(heading_html, unsafe_allow_html=True)


def sync_existing_se_from_goal():
    """Izbira ohranitve obstoječe SE vedno pomeni, da objekt SE ima."""
    if st.session_state.get("se_goal_existing") == "Ohraniti obstoječo SE":
        st.session_state["has_existing_se"] = "Da"


def sync_se_goal_from_existing_state():
    """Ob vklopu obstoječe SE privzeto vklopi tudi njeno ohranitev."""
    if st.session_state.get("has_existing_se") == "Da":
        st.session_state["se_goal_existing"] = "Ohraniti obstoječo SE"
    else:
        st.session_state.pop("se_goal_existing", None)


def render_scenario_result_header(scenario_key):
    """Visual grouping only; does not change scenario data or calculations."""
    styles = {
        "current": ("1. TRENUTNO STANJE", "Izhodišče na podlagi meritev in obstoječih naprav.", "#94A3B8", "148,163,184"),
        "fixed": ("2. SAMOOSKRBA Z ZMANJŠANJEM PREVZEMA IZ OMREŽJA", "Rezultati samooskrbnega načina upravljanja SE in baterije.", "#F59E0B", "245,158,11"),
        "dynamic": ("3. DINAMIČNO UPRAVLJANJE BATERIJE", "Cenovna optimizacija glede na tržne cene energije.", "#A78BFA", "167,139,250"),
    }
    title, description, accent, rgb = styles[scenario_key]
    light = st.session_state.get("display_theme_choice", "") == "☀️ Svetlo"
    text = "#17212B" if light else "#F4F7FA"
    muted = "#475569" if light else "#CBD5E1"
    marker = "scenario-result-" + scenario_key
    # The direct-child selector excludes ancestors and nested optimisation cards.
    selector = (
        '[data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] '
        f'.{marker})'
    )
    legacy_selector = (
        '[data-testid="stVerticalBlock"]:has(> [data-testid="element-container"] '
        f'.{marker})'
    )
    st.markdown(
        f"""<style>
        {selector}, {legacy_selector} {{
            background: rgba({rgb}, {0.07 if light else 0.10}) !important;
            border-left: 5px solid {accent} !important;
            border-radius: 12px;
            padding: 20px 22px;
            margin-top: 20px;
            margin-bottom: 26px;
        }}
        .{marker} h2 {{color: {text} !important; font-size: 1.45rem;
            line-height: 1.35; margin: 0 0 8px 0;}}
        .{marker} p {{color: {muted} !important; margin: 0 0 14px 0;}}
        @media print {{
            {selector}, {legacy_selector} {{
                -webkit-print-color-adjust: exact; print-color-adjust: exact;
            }}
            .{marker} {{break-after: avoid;}}
        }}
        </style>""",
        unsafe_allow_html=True,
    )

    st.markdown(
        f'<div class="{marker}"><h2>{html.escape(title)}</h2>'
        f'<p>{html.escape(description)}</p></div>',
        unsafe_allow_html=True,
    )



def render_model_heading(scenario_key):
    model = MODEL_UI_TEXTS[scenario_key]

    st.markdown("### Omrežnina pred optimizacijo dogovorjenih moči")
    st.markdown(
        f"""
        <div style="
            font-size: 0.92rem;
            color: #9FB2C1;
            margin-top: -8px;
            margin-bottom: 14px;
            max-width: 1050px;
            line-height: 1.45;
        ">
            {html.escape(model["description"])}
        </div>
        """,
        unsafe_allow_html=True,
    )

def render_vt_mt_export_prices(key_prefix: str) -> dict:
    st.caption("Oddaja uporablja isti razpored VT/MT kot prevzem. SPOT in odbitek se ne uporabita.")
    col_vt, col_mt = st.columns(2)
    with col_vt:
        vt = st.number_input("Odkupna cena VT [EUR/MWh]", value=0.0, step=1.0,
                             key=f"{key_prefix}_vt_export_price")
    with col_mt:
        mt = st.number_input("Odkupna cena MT [EUR/MWh]", value=0.0, step=1.0,
                             key=f"{key_prefix}_mt_export_price")
    return {"export_pricing_type": ExportPricingType.VT_MT,
            "vt_export_price_eur_mwh": vt, "mt_export_price_eur_mwh": mt}


def render_export_contract_inputs(
    key_prefix: str,
) -> dict:
    mode = st.selectbox("Način obračuna oddaje", ["SPOT - odbitek", "VT / MT"],
                        key=f"{key_prefix}_export_mode")
    if mode == "VT / MT":
        return render_vt_mt_export_prices(key_prefix)
    st.caption("Oddaja se obračuna po SPOT ceni, zmanjšani za odbitek.")
    return {
        "export_pricing_type": ExportPricingType.SPOT,
        "fixed_export_price_eur_mwh": 0.0,
        "fixed_export_share": 0.0,
        "spot_export_discount_eur_mwh": st.number_input(
            "Odbitek pri SPOT oddaji [EUR/MWh]",
            value=5.6,
            step=0.1,
            key=f"{key_prefix}_spot_export_discount",
        ),
    }

def render_energy_contract_inputs() -> EnergyContract:
    st.header(
        "Pogodbeni obračun električne energije",
        divider="orange",
    )

    contract_label = st.selectbox(
        "Kako je določen pogodbeni obračun energije?",
        options=[
            "100 % FIX",
            "100 % SPOT",
            "VT / MT",
            (
                "Vsaka realizirana količina se obračuna "
                "delno FIX in delno SPOT"
            ),
            (
                "Vnaprej zakupljeni 15-minutni profil "
                "+ SPOT odstopanja"
            ),
        ],
        key="energy_contract_type",
    )

    if contract_label == "100 % FIX":
        fixed_import_price = st.number_input(
            "FIX cena prevzema [EUR/MWh]",
            value=100.0,
            step=1.0,
            key="contract_fixed_import_price",
        )

        export_values = render_export_contract_inputs(
            key_prefix="fixed_contract"
        )

        return EnergyContract(
            contract_type=ContractType.FIXED,
            fixed_import_price_eur_mwh=fixed_import_price,
            **export_values,
        )

    if contract_label == "VT / MT":
        st.caption(
            "Prevzem se obračuna po standardnem VT/MT urniku: VT ob delavnikih "
            "od 06:00 do 22:00, MT ponoči ter ob sobotah, nedeljah in praznikih."
        )
        col_vt, col_mt = st.columns(2)
        with col_vt:
            vt_price = st.number_input(
                "Cena VT prevzema [EUR/MWh]", value=120.0, step=1.0,
                key="contract_vt_import_price",
            )
        with col_mt:
            mt_price = st.number_input(
                "Cena MT prevzema [EUR/MWh]", value=80.0, step=1.0,
                key="contract_mt_import_price",
            )

        st.markdown("**Oddaja energije**")
        export_mode = st.selectbox(
            "Kako se vrednoti oddana energija?",
            options=["Fiksna odkupna cena", "SPOT - odbitek", "VT / MT"],
            key="contract_vtmt_export_mode",
        )
        if export_mode == "VT / MT":
            return EnergyContract(
                contract_type=ContractType.VT_MT,
                vt_import_price_eur_mwh=vt_price,
                mt_import_price_eur_mwh=mt_price,
                **render_vt_mt_export_prices("vtmt_contract"),
            )
        if export_mode == "Fiksna odkupna cena":
            fixed_export = st.number_input(
                "Odkupna cena oddaje [EUR/MWh]", value=60.0, step=1.0,
                key="contract_vtmt_fixed_export_price",
            )
            return EnergyContract(
                contract_type=ContractType.VT_MT,
                vt_import_price_eur_mwh=vt_price,
                mt_import_price_eur_mwh=mt_price,
                export_pricing_type=ExportPricingType.FIXED,
                fixed_export_price_eur_mwh=fixed_export,
            )

        spot_discount = st.number_input(
            "Odbitek pri SPOT oddaji [EUR/MWh]", value=5.6, step=0.1,
            key="contract_vtmt_spot_export_discount",
        )
        return EnergyContract(
            contract_type=ContractType.VT_MT,
            vt_import_price_eur_mwh=vt_price,
            mt_import_price_eur_mwh=mt_price,
            export_pricing_type=ExportPricingType.SPOT,
            spot_export_discount_eur_mwh=spot_discount,
        )

    if contract_label == "100 % SPOT":
        st.caption(
            "Indeksirana pogodba: posebej določite časovno ločljivost tržnega "
            "indeksa ter način pribitka pri prevzemu in odbitka pri oddaji."
        )

        index_label = st.selectbox(
            "Cenovni indeks pogodbe",
            options=[
                "15-min SPOT",
                "SIPX hourly (urna cena)",
            ],
            key="contract_spot_index_resolution",
            help=(
                "Pri SIPX hourly se ista urna cena uporabi za vse štiri 15-min "
                "meritve znotraj posamezne tržne ure."
            ),
        )
        spot_index_resolution = (
            SpotIndexResolution.HOURLY
            if index_label.startswith("SIPX hourly")
            else SpotIndexResolution.QUARTER_HOUR
        )
        if spot_index_resolution == SpotIndexResolution.HOURLY:
            st.info(
                "SIPX hourly: iz razpoložljive 15-min BSP serije aplikacija za vsako "
                "tržno uro izračuna aritmetično povprečje štirih cen in to urno "
                "vrednost uporabi za vse štiri 15-min meritve."
            )

        col_buy, col_sell = st.columns(2)
        with col_buy:
            st.markdown("**Prevzem A+**")
            import_adjustment_label = st.radio(
                "Način pribitka pri prevzemu",
                options=["Absolutni [EUR/MWh]", "Relativni [%]"],
                key="contract_spot_import_adjustment_type",
            )
            if import_adjustment_label.startswith("Relativni"):
                spot_import_markup_percent = st.number_input(
                    "Relativni pribitek pri prevzemu [%]",
                    min_value=0.0,
                    value=5.53,
                    step=0.01,
                    key="contract_spot_import_markup_percent",
                )
                spot_import_markup = 0.0
                import_adjustment_type = SpotAdjustmentType.RELATIVE
                st.caption(
                    f"Formula: indeks × (1 + {_format_slo_decimal(spot_import_markup_percent, 2)} %)"
                )
            else:
                spot_import_markup = st.number_input(
                    "Pribitek pri SPOT prevzemu [EUR/MWh]",
                    value=5.6,
                    step=0.1,
                    key="contract_spot_import_markup",
                )
                spot_import_markup_percent = 0.0
                import_adjustment_type = SpotAdjustmentType.ABSOLUTE

        with col_sell:
            st.markdown("**Oddaja A-**")
            spot_export_mode = st.selectbox(
                "Način obračuna oddaje", ["SPOT - odbitek", "VT / MT"],
                key="contract_spot_export_mode",
            )
            if spot_export_mode == "VT / MT":
                export_values = render_vt_mt_export_prices("spot_contract")
            else:
                export_adjustment_label = st.radio(
                    "Način odbitka pri oddaji",
                    options=["Absolutni [EUR/MWh]", "Relativni [%]"],
                    key="contract_spot_export_adjustment_type",
                )
                if export_adjustment_label.startswith("Relativni"):
                    spot_export_discount_percent = st.number_input(
                        "Relativni odbitek pri oddaji [%]",
                        min_value=0.0,
                        max_value=100.0,
                        value=15.0,
                        step=0.01,
                        key="contract_spot_export_discount_percent",
                    )
                    spot_export_discount = 0.0
                    export_adjustment_type = SpotAdjustmentType.RELATIVE
                    st.caption(
                        f"Formula: indeks × (1 - {_format_slo_decimal(spot_export_discount_percent, 2)} %)"
                    )
                else:
                    spot_export_discount = st.number_input(
                        "Odbitek pri SPOT oddaji [EUR/MWh]",
                        value=5.6,
                        step=0.1,
                        key="contract_spot_export_discount",
                    )
                    spot_export_discount_percent = 0.0
                    export_adjustment_type = SpotAdjustmentType.ABSOLUTE
                export_values = dict(
                    export_pricing_type=ExportPricingType.SPOT,
                    spot_export_discount_eur_mwh=spot_export_discount,
                    spot_export_discount_percent=spot_export_discount_percent,
                    spot_export_adjustment_type=export_adjustment_type,
                )

        return EnergyContract(
            contract_type=ContractType.SPOT,
            spot_import_markup_eur_mwh=spot_import_markup,
            spot_import_markup_percent=spot_import_markup_percent,
            spot_index_resolution=spot_index_resolution,
            spot_import_adjustment_type=import_adjustment_type,
            **export_values,
        )

    if contract_label.startswith("Vsaka realizirana"):
        st.info(
            "FIX delež se uporabi na dejansko realizirani prevzem "
            "v vsakem 15-minutnem intervalu. Pogodbeni profil se "
            "pri tej možnosti ne nalaga."
        )

        fixed_import_share_percent = st.number_input(
            "Delež FIX pri prevzemu [%]",
            min_value=0.0,
            max_value=100.0,
            value=50.0,
            step=1.0,
            key="contract_weighted_fixed_share",
        )

        fixed_import_price = st.number_input(
            "FIX cena prevzema [EUR/MWh]",
            value=100.0,
            step=1.0,
            key="contract_weighted_fixed_price",
        )

        spot_import_markup = st.number_input(
            "Pribitek pri SPOT prevzemu [EUR/MWh]",
            value=5.6,
            step=0.1,
            key="contract_weighted_spot_markup",
        )

        export_values = render_export_contract_inputs(
            key_prefix="weighted_contract"
        )

        return EnergyContract(
            contract_type=ContractType.WEIGHTED_FIX_SPOT,
            fixed_import_share=(
                fixed_import_share_percent / 100.0
            ),
            fixed_import_price_eur_mwh=fixed_import_price,
            spot_import_markup_eur_mwh=spot_import_markup,
            **export_values,
        )

    st.info(
        "Naloženi profil predstavlja vnaprej zakupljene "
        "15-minutne količine. Profil ostane enak v vseh "
        "investicijskih scenarijih."
    )

    uploaded_contract_profile = st.file_uploader(
        "Naloži 15-minutni pogodbeni profil",
        type=["csv"],
        key="contract_profile_upload",
    )

    contract_profile = None
    contract_profile_error = None

    if uploaded_contract_profile is not None:
        try:
            contract_profile = load_contract_profile(uploaded_contract_profile)
        except (TypeError, ValueError, OSError) as error:
            contract_profile_error = str(error)
            st.error(f"Pogodbenega profila ni mogoče uporabiti: {error}")
        else:
            st.success(
                f"Pogodbeni profil je uspešno prebran. "
                f"Število intervalov: {len(contract_profile)}."
            )
            st.dataframe(contract_profile.head(20), use_container_width=True)

    fixed_import_price = st.number_input(
        "FIX cena zakupljenega prevzema [EUR/MWh]",
        value=100.0,
        step=1.0,
        key="profile_contract_fixed_import_price",
    )

    spot_import_markup = st.number_input(
        "Pribitek za dodatni SPOT prevzem [EUR/MWh]",
        value=5.6,
        step=0.1,
        key="profile_contract_spot_import_markup",
    )

    spot_export_discount = st.number_input(
        "Odbitek pri SPOT prodaji presežka [EUR/MWh]",
        value=5.6,
        step=0.1,
        key="profile_contract_spot_export_discount",
    )

    settlement_label = st.selectbox(
        "Kako se obračuna neizkoriščeni del zakupa?",
        options=[
            "Proda oziroma poravna se po SPOT ceni",
            "Take-or-pay, brez povračila",
            "Poravna se po drugi fiksni ceni",
        ],
        key="negative_deviation_settlement",
    )

    if settlement_label.startswith("Proda"):
        settlement_type = NegativeDeviationSettlement.SPOT
        settlement_price = 0.0

    elif settlement_label.startswith("Take-or-pay"):
        settlement_type = NegativeDeviationSettlement.TAKE_OR_PAY
        settlement_price = 0.0

    else:
        settlement_type = NegativeDeviationSettlement.FIXED
        settlement_price = st.number_input(
            "Cena poravnave neizkoriščenega zakupa [EUR/MWh]",
            value=0.0,
            step=1.0,
            key="negative_deviation_fixed_price",
        )

    if contract_profile is None or contract_profile_error is not None:
        st.warning(
            "Za ta pogodbeni model mora biti naložen "
            "pogodbeni profil."
        )

    return EnergyContract(
        contract_type=ContractType.PROFILE_HEDGE_SPOT,
        fixed_import_price_eur_mwh=fixed_import_price,
        spot_import_markup_eur_mwh=spot_import_markup,
        spot_export_discount_eur_mwh=spot_export_discount,
        export_pricing_type=ExportPricingType.SPOT,
        negative_deviation_settlement=settlement_type,
        negative_deviation_fixed_price_eur_mwh=settlement_price,
        contract_profile=contract_profile,
    )

def render_model_info_panel():
    st.markdown(
        """
        <style>
        .model-info-box {
            font-size: 0.95rem;
            line-height: 1.55;
            color: #f2f2f2;
        }

        .model-info-box h3 {
            margin-top: 0.2rem;
            margin-bottom: 0.8rem;
            color: #ffffff;
        }

        .model-info-box h4 {
            margin-top: 1.2rem;
            margin-bottom: 0.35rem;
            color: #00CFC8;
        }

        .model-info-box .subtitle {
            color: #9FB2C1;
            font-size: 0.9rem;
            margin-bottom: 0.6rem;
        }

        .model-info-box blockquote {
            border-left: 4px solid #00CFC8;
            padding-left: 12px;
            margin-left: 0;
            color: #ffffff;
            font-weight: 600;
        }

        .model-info-table {
            border-collapse: collapse;
            width: 100%;
            margin-top: 16px;
            font-size: 0.9rem;
        }

        .model-info-table th {
            background-color: #11283A;
            color: #ffffff;
            text-align: center;
            padding: 9px;
            border: 1px solid rgba(250, 250, 250, 0.18);
        }

        .model-info-table td {
            padding: 9px;
            border: 1px solid rgba(250, 250, 250, 0.14);
            vertical-align: top;
        }
        </style>

        <div class="model-info-box">

        <h3>Kako razumeti tri modele upravljanja?</h3>

        <p>
        Ko ima uporabnik sončno elektrarno in baterijski hranilnik, se pojavita dve glavni vprašanji:
        </p>

        <p>
        <b>1. Kaj naj sistem naredi z energijo, ki jo proizvede sončna elektrarna?</b><br>
        <b>2. Kdaj naj se baterija polni in kdaj naj se prazni?</b>
        </p>

        <p>
        Kalkulator zato primerja tri različne načine upravljanja. Vsi trije uporabljajo isto osnovno opremo:
        sončno elektrarno, baterijo in priklop na omrežje. Razlikujejo pa se po tem, kakšen je cilj upravljanja.
        </p>

        <h4>1. Samooskrba z netiranjem</h4>
        <div class="subtitle">ECE Net-Met</div>

        <p>
        Ta model je najbolj podoben klasični predstavi samooskrbe.
        Ko sončna elektrarna proizvaja elektriko, se ta najprej uporabi za porabo v objektu.
        Če sončna elektrarna v določenem trenutku proizvede več elektrike, kot jo objekt potrebuje,
        nastane višek. Ta višek gre lahko v baterijo ali pa se odda v omrežje.
        </p>

        <p>
        Ko sonca ni dovolj, na primer zvečer, ponoči ali ob oblačnem vremenu, objekt energijo dobi iz baterije
        ali iz omrežja.
        </p>

        <blockquote>
        Ko imam višek elektrike, jo dam v omrežje. Ko mi elektrike manjka, jo vzamem iz omrežja.
        Na koncu se to med seboj obračunsko upošteva.
        </blockquote>

        <p>
        Bistvo tega modela je, da se upošteva razmerje med tem, koliko energije je uporabnik prevzel iz omrežja
        in koliko jo je oddal nazaj v omrežje.
        </p>

        <p>
        <b>Pomembna razlika do drugega modela:</b><br>
        Ta model bolj gleda obračunsko sliko. Glavno vprašanje je:
        <i>koliko energije sem vzel iz omrežja in koliko energije sem oddal nazaj?</i>
        Zato je ta model bolj povezan z netiranjem oziroma poračunom energije.
        </p>

        <h4>2. Samooskrba z zmanjšanjem prevzema iz omrežja</h4>

        <p>
        Ta model je bolj osredotočen na to, da objekt čim manj obremenjuje omrežje.
        Tukaj ni glavni poudarek samo na tem, koliko energije je uporabnik oddal in koliko je prevzel.
        Bolj pomembno je, kaj se dogaja v vsakem trenutku.
        </p>

        <p>
        Sončna elektrarna najprej pokriva trenutno porabo objekta. Če je sonca več, kot je porabe,
        se višek shrani v baterijo. Ko sonca ni dovolj, se baterija prazni in pomaga pokriti porabo objekta.
        </p>

        <blockquote>
        Kar lahko porabim iz sonca, porabim takoj. Kar je viška, dam v baterijo.
        Ko mi energije manjka, najprej uporabim baterijo, šele potem omrežje.
        </blockquote>

        <p>
        Cilj je, da objekt čim manj energije vzame iz omrežja, posebej takrat, ko ima veliko porabo.
        Če ima objekt trenutek, ko porabi zelo veliko energije, lahko baterija pomaga, da se iz omrežja
        ne vzame vse naenkrat. S tem se lahko zmanjšajo konice prevzema.
        </p>

        <p>
        <b>Pomembna razlika do samooskrbe z netiranjem:</b><br>
        Ta model manj razmišlja o tem, koliko se bo na koncu obračunsko poravnalo,
        in bolj razmišlja o tem, kako naj objekt v vsakem trenutku čim manj vleče iz omrežja.
        Če je prvi model bolj obračunski, je ta model bolj sproten oziroma operativen.
        </p>

        <h4>3. Cenovna optimizacija baterije</h4>
        <div class="subtitle">Dynamic BSP</div>

        <p>
        Ta model je najbolj usmerjen v cene elektrike.
        Pri prvih dveh modelih baterija večinoma gleda sonce in porabo.
        Pri cenovni optimizaciji pa baterija gleda tudi ceno elektrike.
        </p>

        <p>
        To pomeni, da baterija ne deluje samo po pravilu: <i>polni se, ko je višek sonca</i>,
        ampak tudi po pravilu: <i>polni se, ko je elektrika poceni, in prazni se, ko je elektrika draga</i>.
        </p>

        <blockquote>
        Baterija naj shranjuje energijo takrat, ko je poceni, in naj jo uporablja takrat,
        ko bi bila energija draga.
        </blockquote>

        <p>
        Ta model zato ne sledi vedno samo soncu. Lahko se zgodi, da se baterija polni tudi iz omrežja,
        če je energija takrat dovolj poceni. To je pri tem modelu normalno.
        </p>

        <p>
        <b>Pomembna razlika do prvih dveh modelov:</b><br>
        Prva dva modela razmišljata predvsem o sončni elektrarni, porabi in omrežju.
        Ta model pa razmišlja predvsem o ceni. Glavno vprašanje tukaj ni:
        <i>ali imam višek sonca?</i>, ampak: <i>ali se mi zdaj splača baterijo polniti ali prazniti?</i>
        </p>

        <h4>Najbolj enostavna primerjava</h4>

        <table class="model-info-table">
            <thead>
                <tr>
                    <th>Model</th>
                    <th>Kako razmišlja?</th>
                    <th>Kaj dela baterija?</th>
                    <th>Glavni cilj</th>
                </tr>
            </thead>
            <tbody>
                <tr>
                    <td><b>Samooskrba z netiranjem</b></td>
                    <td>Gleda prevzem in oddajo energije.</td>
                    <td>Shrani viške sonca in pomaga pri samooskrbi.</td>
                    <td>Poračun prevzete in oddane energije.</td>
                </tr>
                <tr>
                    <td><b>Samooskrba z zmanjšanjem prevzema iz omrežja</b></td>
                    <td>Gleda trenutno porabo in prevzem iz omrežja.</td>
                    <td>Polni se iz viškov sonca in prazni, ko objekt rabi energijo.</td>
                    <td>Manjši prevzem iz omrežja in manjše konice.</td>
                </tr>
                <tr>
                    <td><b>Cenovna optimizacija baterije</b></td>
                    <td>Gleda cene energije.</td>
                    <td>Polni se ob nizkih cenah in prazni ob višjih cenah.</td>
                    <td>Nižji strošek energije.</td>
                </tr>
            </tbody>
        </table>

        <h4>Če objekt nima sončne elektrarne</h4>
        <p>
        Cenovna optimizacija baterije lahko deluje tudi brez SE, ker se BHEE polni
        iz omrežja v ugodnih urah. Model zmanjšanja prevzema je brez SE smiseln le
        pri dovoljenem polnjenju iz omrežja oziroma pri rezanju konic. Samooskrba
        z netiranjem brez lastne proizvodnje ni na voljo.
        </p>

        </div>
        """,
        unsafe_allow_html=True,
    )

def toggle_model_info_panel():
    st.session_state["show_model_info_panel"] = not st.session_state.get(
        "show_model_info_panel",
        False
    )


def close_model_info_panel():
    st.session_state["show_model_info_panel"] = False

def parse_graph_datetime(series):
    """
    Robustno parsanje časovnih oznak brez Pandas setitem napak.
    Parsamo po eni vrednosti in preskočimo vse čudne datume, npr. leto 200.
    """

    def parse_one(value):
        if value is None:
            return pd.NaT

        try:
            if pd.isna(value):
                return pd.NaT
        except Exception:
            pass

        text = str(value).strip().replace("\u00a0", " ")

        if text == "" or text.lower() in {"nan", "none", "nat"}:
            return pd.NaT

        text = re.sub(r"\s+", " ", text)

        # Popravi zapise tipa "1. 2. 2025"
        text = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", text)
        text = re.sub(r"(\d)\.\s+((?:19|20|21)\d{2})", r"\1.\2", text)

        # Zahtevamo normalno leto, da ne pride do 200-02-01
        if not re.search(r"(19|20|21)\d{2}", text):
            return pd.NaT

        # Iz vrstice izlušči samo del, ki izgleda kot datum/čas
        match = re.search(
            r"((?:19|20|21)\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
            r"(?:[T\s,]+\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)?"
            r"(?:Z|[+-]\d{2}:?\d{2})?)"
            r"|"
            r"(\d{1,2}[-/.]\d{1,2}[-/.](?:19|20|21)\d{2}"
            r"(?:[T\s,]+\d{1,2}:\d{2}(?::\d{2})?)?)",
            text,
        )

        if match:
            text_to_parse = match.group(0)
        else:
            text_to_parse = text

        timezone_like = bool(
            re.search(r"(Z|[+-]\d{2}:?\d{2})\s*$", text_to_parse, flags=re.IGNORECASE)
        )

        year_first = bool(re.match(r"^(19|20|21)\d{2}", text_to_parse))
        dayfirst_options = [False] if year_first else [True, False]

        for dayfirst in dayfirst_options:
            try:
                ts = pd.to_datetime(
                    text_to_parse,
                    errors="coerce",
                    dayfirst=dayfirst,
                    utc=timezone_like,
                )
            except Exception:
                continue

            if pd.isna(ts):
                continue

            ts = pd.Timestamp(ts)

            if ts.tzinfo is not None:
                ts = ts.tz_convert("Europe/Ljubljana").tz_localize(None)

            if not (1900 <= ts.year <= 2199):
                return pd.NaT

            return ts

        return pd.NaT

    parsed_values = [parse_one(value) for value in series]

    return pd.Series(
        parsed_values,
        index=series.index,
        dtype="datetime64[ns]",
    )

def filter_dataframe_for_graph(df, selected_period):
    if df is None or df.empty:
        return df

    graph_df = df.copy()

    datetime_candidates = [
        "Časovna značka",
        "Casovna znacka",
        "datetime",
        "Datetime",
        "timestamp",
        "Timestamp",
        "Datum",
        "datum",
    ]

    datetime_col = None
    for col in datetime_candidates:
        if col in graph_df.columns:
            datetime_col = col
            break

    if datetime_col is None:
        return graph_df

    graph_df[datetime_col] = parse_graph_datetime(graph_df[datetime_col])

    graph_df = graph_df.dropna(subset=[datetime_col])

    if graph_df.empty:
        return graph_df

    # Uporabi osnovno leto analize.
    # To prepreči, da bi se pri izboru Januar vključila še vrstica 1.1. naslednjega leta.
    base_year = int(graph_df[datetime_col].dt.year.mode().iloc[0])
    graph_df = graph_df[graph_df[datetime_col].dt.year == base_year]

    selected_month = GRAPH_PERIOD_OPTIONS.get(selected_period)

    if selected_month is None:
        return graph_df

    return graph_df[graph_df[datetime_col].dt.month == selected_month]


def decode_uploaded_text_flexible(uploaded_file):
    """
    Prebere tekstovno datoteko z več možnimi kodiranji.
    Uporabno za PVGIS in CSV datoteke, ki niso vedno UTF-8.
    """
    raw = uploaded_file.getvalue()

    encodings = [
        "utf-8-sig",
        "utf-8",
        "cp1250",
        "windows-1250",
        "iso-8859-2",
        "latin1",
    ]

    last_error = None

    for encoding in encodings:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError as error:
            last_error = error

    raise ValueError(
        "Datoteke ni mogoče prebrati z znanimi kodiranji "
        f"{encodings}. Zadnja napaka: {last_error}"
    )


def _detect_csv_separator(raw, encoding):
    """
    Ugotovi ločilo CSV datoteke.
    MojElektro je običajno ';', PVGIS pa ','.
    """
    sample_text = raw[:65536].decode(encoding, errors="replace")
    lines = [line for line in sample_text.splitlines() if line.strip()]

    if not lines:
        return ","

    header_line = lines[0]

    candidates = [";", ",", "\t"]
    counts = {sep: header_line.count(sep) for sep in candidates}

    best_sep = max(counts, key=counts.get)

    if counts[best_sep] == 0:
        return ","

    return best_sep


def _read_csv_kwargs_for_engine(read_csv_kwargs, engine):
    kwargs = dict(read_csv_kwargs)

    # Python parser ne podpira low_memory
    if engine == "python":
        kwargs.pop("low_memory", None)

    return kwargs

def read_uploaded_csv_flexible(uploaded_file, **read_csv_kwargs):
    """
    Prebere uploadan CSV z več možnimi kodiranji in samodejnim zaznavanjem ločila.

    Ključno:
    - MojElektro CSV je pogosto ločen s ';'
    - PVGIS je običajno ločen z ','
    """
    raw = uploaded_file.getvalue()

    encodings = [
        "utf-8-sig",
        "utf-8",
        "cp1250",
        "windows-1250",
        "iso-8859-2",
        "latin1",
    ]

    errors = []

    for encoding in encodings:
        try:
            detected_sep = _detect_csv_separator(raw, encoding)
        except Exception as error:
            errors.append(f"{encoding} / zaznava ločila: {error}")
            continue

        sep_candidates = []
        for sep in [detected_sep, ";", ",", "\t"]:
            if sep not in sep_candidates:
                sep_candidates.append(sep)

        for sep in sep_candidates:
            try:
                df = pd.read_csv(
                    BytesIO(raw),
                    encoding=encoding,
                    sep=sep,
                    **_read_csv_kwargs_for_engine(read_csv_kwargs, "c")
                )

                if len(df.columns) == 1 and ";" in str(df.columns[0]):
                    raise ValueError(
                        "CSV je bil prebran kot en sam stolpec, čeprav header vsebuje ';'."
                    )

                return df

            except Exception as error:
                errors.append(f"{encoding} / sep={repr(sep)} / C parser: {error}")

            try:
                df = pd.read_csv(
                    BytesIO(raw),
                    encoding=encoding,
                    sep=sep,
                    engine="python",
                    on_bad_lines="skip",
                    **_read_csv_kwargs_for_engine(read_csv_kwargs, "python")
                )

                if len(df.columns) == 1 and ";" in str(df.columns[0]):
                    raise ValueError(
                        "CSV je bil prebran kot en sam stolpec, čeprav header vsebuje ';'."
                    )

                return df

            except Exception as error:
                errors.append(f"{encoding} / sep={repr(sep)} / python parser: {error}")

    raise ValueError(
        "CSV datoteke ni mogoče prebrati pravilno. Zadnji poskusi:\n"
        + "\n".join(errors[-15:])
    )



class _CachedUploadedFile:
    """Majhen adapter, da lahko cache funkcije uporabljajo obstoječe parserje."""
    def __init__(self, file_bytes):
        self._bytes = file_bytes
        self._buffer = BytesIO(file_bytes)

    def getvalue(self):
        return self._bytes

    def seek(self, position, whence=0):
        return self._buffer.seek(position, whence)

    def read(self, size=-1):
        return self._buffer.read(size)


@st.cache_data(show_spinner=False, max_entries=12)
def load_clean_user_profile_from_bytes(file_bytes, data_type):
    uploaded = _CachedUploadedFile(file_bytes)
    df = read_uploaded_csv_flexible(
        uploaded,
        header=0,
        low_memory=False,
    )
    return clean_user_profile_dataframe(df)


@st.cache_data(show_spinner=False, max_entries=8)
def read_se_timeseries_from_bytes(file_bytes):
    uploaded = _CachedUploadedFile(file_bytes)
    return read_se_timeseries(uploaded)


@st.cache_data(show_spinner=False, max_entries=8)
def read_pvgis_timeseries_from_bytes(file_bytes):
    return read_se_timeseries_from_bytes(file_bytes)


def build_zero_se_profile(user_timestamps):
    """Pripravi ničelni SE profil za battery-only analizo."""
    timestamps = pd.to_datetime(
        pd.Series(user_timestamps),
        errors="coerce",
    ).dropna().reset_index(drop=True)

    if timestamps.empty:
        raise ValueError(
            "Ničelnega SE profila ni mogoče pripraviti brez veljavnih časovnih oznak."
        )

    return pd.DataFrame(
        {
            "Časovna značka": timestamps.dt.strftime("%Y-%m-%dT%H:%M"),
            "SE proizvodnja": 0.0,
        }
    )


def write_dataframe_to_stable_temp_csv(df, prefix):
    """
    Zapiše DataFrame v stabilno temp pot glede na vsebino.
    Tako se ob vsakem Streamlit rerunu ne ustvarjajo nove poti in cache bolje deluje.
    """
    csv_bytes = df.to_csv(index=False).encode("utf-8")
    digest = hashlib.sha1(csv_bytes).hexdigest()[:16]
    path = os.path.join(tempfile.gettempdir(), f"net_met_{prefix}_{digest}.csv")

    if not os.path.exists(path):
        with open(path, "wb") as temp_file:
            temp_file.write(csv_bytes)

    return path

EXISTING_SE_SOURCE_REFERENCE = "Referenčni / sintetični profil (Open-Meteo / PVGIS)"
EXISTING_SE_SOURCE_MEASURED = "Dejanski 15-min profil SE"
EXISTING_BHEE_SOURCE_SYNTHETIC = "Ocenjeni / sintetični profil"
EXISTING_BHEE_SOURCE_MEASURED = "Dejanska 15-min telemetrija BHEE"
PROFILE_TIME_END = "Konec 15-min intervala"
PROFILE_TIME_START = "Začetek 15-min intervala"
PROFILE_UNIT_POWER = "Moč (kW)"
PROFILE_UNIT_ENERGY = "Energija v intervalu (kWh)"
BHEE_SIGN_CHARGE_POSITIVE = "Pozitivno = polnjenje"
BHEE_SIGN_DISCHARGE_POSITIVE = "Pozitivno = praznjenje"


@st.cache_data(show_spinner=False, max_entries=12)
def _analysis_calendar_bounds(uploaded_file, data_type):
    """Vrne koledarski začetek/konec analiziranega profila za datum aktivacije naprav."""
    default_start = pd.Timestamp("2025-01-01").date()
    default_end = pd.Timestamp("2025-12-31").date()
    if uploaded_file is None:
        return default_start, default_end
    try:
        timestamps = pd.to_datetime(
            get_user_timestamps_from_uploaded_file(uploaded_file, data_type),
            errors="coerce",
        ).dropna()
        if timestamps.empty:
            return default_start, default_end
        interval_starts = timestamps - pd.Timedelta(minutes=15)
        return interval_starts.min().date(), interval_starts.max().date()
    except Exception:
        return default_start, default_end


def _read_uploaded_profile_table(file_bytes, filename="profil.csv"):
    """Prebere CSV/XLSX telemetrijo in ohrani izvorna imena stolpcev."""
    lower_name = str(filename or "").lower()
    if lower_name.endswith((".xlsx", ".xls")):
        df = pd.read_excel(BytesIO(file_bytes), sheet_name=0)
    else:
        df = read_uploaded_csv_flexible(
            _CachedUploadedFile(file_bytes),
            header=0,
            low_memory=False,
        )
    df = df.copy()
    df.columns = [str(col).strip() for col in df.columns]
    if df.empty:
        raise ValueError("Naloženi profil je prazen.")
    return df


def _guess_timestamp_column(df):
    normalized = {col: _normalize_column_name(col) for col in df.columns}
    preferred = [
        "casovna znacka", "casovna oznaka", "timestamp", "datetime",
        "datum cas", "datum", "date", "time",
    ]
    for token in preferred:
        for col, norm in normalized.items():
            if norm == token or token in norm:
                return col
    return df.columns[0]


def _guess_value_column(df, keywords):
    timestamp_col = _guess_timestamp_column(df)
    normalized = {col: _normalize_column_name(col) for col in df.columns if col != timestamp_col}
    for keyword in keywords:
        keyword_norm = _normalize_column_name(keyword)
        for col, norm in normalized.items():
            if keyword_norm in norm:
                return col
    for col in df.columns:
        if col == timestamp_col:
            continue
        raw_text = (
            df[col].astype(str).str.strip()
            .str.replace("\u00a0", "", regex=False)
            .str.replace(" ", "", regex=False)
        )
        comma_mask = raw_text.str.contains(",", na=False)
        raw_text.loc[comma_mask] = (
            raw_text.loc[comma_mask]
            .str.replace(".", "", regex=False)
            .str.replace(",", ".", regex=False)
        )
        numeric = pd.to_numeric(raw_text, errors="coerce")
        if numeric.notna().sum() > max(3, len(df) // 3):
            return col
    return next((col for col in df.columns if col != timestamp_col), df.columns[0])


def _activation_mask_for_user_timestamps(user_timestamps, activation_date):
    target_ts = pd.to_datetime(pd.Series(user_timestamps), errors="coerce").reset_index(drop=True)
    if activation_date is None:
        return pd.Series(True, index=target_ts.index)
    # User profil uporablja konec 15-min intervala; datum aktivacije velja od 00:00 dalje.
    interval_start = target_ts - pd.Timedelta(minutes=15)
    start_ts = pd.Timestamp(activation_date).normalize()
    return (interval_start >= start_ts).fillna(False)


def _align_measured_series_to_user_timestamps(
    source_df,
    timestamp_col,
    value_col,
    user_timestamps,
    source_time_convention=PROFILE_TIME_END,
    activation_date=None,
    allow_missing_after_activation=False,
):
    source_ts = parse_graph_datetime(source_df[timestamp_col])
    source_values = parse_slo_numeric_series(source_df[value_col])
    valid = source_ts.notna() & source_values.notna()
    work = pd.DataFrame({"timestamp": source_ts.loc[valid], "value": source_values.loc[valid]})
    if work.empty:
        raise ValueError("V naloženem profilu ni veljavnih časovnih vrednosti.")
    if source_time_convention == PROFILE_TIME_START:
        work["timestamp"] = work["timestamp"] + pd.Timedelta(minutes=15)
    # Aplikacija uporablja en lokalni 15-min interval na časovno oznako.
    work = work.groupby("timestamp", as_index=False)["value"].mean()

    target_ts = pd.to_datetime(pd.Series(user_timestamps), errors="coerce").reset_index(drop=True)
    aligned = pd.DataFrame({"timestamp": target_ts}).merge(work, on="timestamp", how="left")["value"]
    active_mask = _activation_mask_for_user_timestamps(target_ts, activation_date)
    missing_active = active_mask & aligned.isna()
    if missing_active.any() and not allow_missing_after_activation:
        examples = target_ts.loc[missing_active].dt.strftime("%d.%m.%Y %H:%M").head(8).tolist()
        raise ValueError(
            "Naloženi dejanski profil nima podatkov za vse aktivne 15-min intervale. "
            f"Primeri manjkajočih intervalov: {examples}."
        )
    aligned = aligned.fillna(0.0)
    aligned.loc[~active_mask] = 0.0
    return aligned.astype(float), active_mask


def _power_or_energy_to_interval_kwh(values, unit):
    values = pd.to_numeric(pd.Series(values), errors="coerce").fillna(0.0).astype(float)
    return values * 0.25 if unit == PROFILE_UNIT_POWER else values


def _bhee_flows_from_signed_values(values, unit, sign_convention):
    interval_energy = _power_or_energy_to_interval_kwh(values, unit)
    if sign_convention == BHEE_SIGN_CHARGE_POSITIVE:
        charge = interval_energy.clip(lower=0.0)
        discharge = (-interval_energy).clip(lower=0.0)
    else:
        discharge = interval_energy.clip(lower=0.0)
        charge = (-interval_energy).clip(lower=0.0)
    return charge.reset_index(drop=True), discharge.reset_index(drop=True)


def _estimate_soc_pct_from_bhee_flows(
    charge_kwh,
    discharge_kwh,
    capacity_kwh,
    active_mask,
    initial_soc_pct,
    min_soc_pct,
    max_soc_pct,
    charge_eff,
    discharge_eff,
):
    cap = max(float(capacity_kwh), 0.0)
    result = pd.Series(np.nan, index=pd.RangeIndex(len(charge_kwh)), dtype=float)
    if cap <= 1e-9:
        return result
    soc = cap * float(initial_soc_pct) / 100.0
    min_soc = cap * float(min_soc_pct) / 100.0
    max_soc = cap * float(max_soc_pct) / 100.0
    ce = max(float(charge_eff), 1e-9)
    de = max(float(discharge_eff), 1e-9)
    active = pd.Series(active_mask).reset_index(drop=True).astype(bool)
    for idx in range(len(result)):
        if not active.iloc[idx]:
            continue
        soc += float(charge_kwh.iloc[idx]) * ce
        soc -= float(discharge_kwh.iloc[idx]) / de
        soc = max(min_soc, min(max_soc, soc))
        result.iloc[idx] = 100.0 * soc / cap
    return result


def _source_badge(text, kind="estimated"):
    if kind == "measured":
        color = THEME.get("green", "#7ED321")
        label = "MERJENO"
    elif kind == "reconstructed":
        color = THEME.get("orange", "#F5A623")
        label = "REKONSTRUIRANO"
    else:
        color = THEME.get("teal", "#00CFC8")
        label = "OCENJENO"
    safe_text = html.escape(str(text))
    st.markdown(
        f'<div style="margin:-4px 0 8px 0;color:#9FB2C1;font-size:13px;">'
        f'<span style="display:inline-block;border:1px solid {color};color:{color};'
        f'padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.04em;">{label}</span>'
        f'<span style="margin-left:8px;">{safe_text}</span></div>',
        unsafe_allow_html=True,
    )


def _plot_current_meter_profile(df):
    data = filter_dataframe_for_graph(df, st.session_state.get("selected_graph_period", "Celo leto"))
    if data.empty:
        return None
    ts = pd.to_datetime(data["Časovna značka"], errors="coerce")
    imp = pd.to_numeric(data["Energija A+"], errors="coerce").fillna(0.0) * 4.0
    exp = pd.to_numeric(data["Energija A-"], errors="coerce").fillna(0.0) * 4.0
    net = imp - exp
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=ts, y=net, mode="lines", name="Izmerjena neto moč MM",
        hovertemplate="<b>%{x|%d.%m.%Y %H:%M}</b><br>Neto moč MM: %{y:.2f} kW<extra></extra>",
    ))
    fig.update_layout(
        title="Izmerjeni profil merilnega mesta",
        xaxis_title="Datum in čas",
        yaxis_title="Neto moč na merilnem mestu (kW)",
        height=500,
    )
    fig.update_yaxes(zeroline=True)
    return fig


def _plot_soc_percent_series(df, column="Obstoječa BHEE SoC (%)", title="SoC obstoječe BHEE"):
    if column not in df.columns:
        return None
    data = filter_dataframe_for_graph(df, st.session_state.get("selected_graph_period", "Celo leto"))
    if data.empty:
        return None
    soc = pd.to_numeric(data[column], errors="coerce")
    if soc.notna().sum() == 0:
        return None
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=pd.to_datetime(data["Časovna značka"], errors="coerce"),
        y=soc,
        mode="lines",
        name="SoC BHEE",
        connectgaps=False,
        line=dict(color=THEME.get("teal", "#00CFC8"), width=2.0),
        hovertemplate="<b>%{x|%d.%m.%Y %H:%M}</b><br>SoC: %{y:.1f} %<extra></extra>",
    ))
    fig.update_layout(title=title, xaxis_title="Datum in čas", yaxis_title="SoC (%)", height=440)
    fig.update_yaxes(range=[0, 100], dtick=20, ticksuffix=" %")
    return fig


@st.cache_data(show_spinner=False, max_entries=8)
def build_aligned_se_15min_profile_from_bytes_cached(se_file_bytes_tuple, se_sizes_tuple, user_timestamps_iso_tuple):
    uploaded_files = [_CachedUploadedFile(file_bytes) for file_bytes in se_file_bytes_tuple]
    user_timestamps = pd.to_datetime(pd.Series(list(user_timestamps_iso_tuple)), errors="coerce")

    return build_aligned_se_15min_profile(
        uploaded_files,
        list(se_sizes_tuple),
        user_timestamps,
    )

def _normalize_column_name(value):
    text = str(value).strip().lower()
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"\s+", " ", text)
    return text

def parse_slo_numeric_series(series):
    text = series.astype(str).str.strip()

    text = (
        text
        .str.replace("\u00a0", "", regex=False)
        .str.replace(" ", "", regex=False)
    )

    text = text.replace(
        {
            "": pd.NA,
            "nan": pd.NA,
            "NaN": pd.NA,
            "None": pd.NA,
        }
    )

    comma_mask = text.str.contains(",", na=False)

    text.loc[comma_mask] = (
        text.loc[comma_mask]
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
    )

    return pd.to_numeric(text, errors="coerce").fillna(0.0)


def clean_user_profile_dataframe(df):
    df = df.copy()
    df.columns = [str(col).strip() for col in df.columns]

    if "Časovna značka" in df.columns:
        parsed_time = parse_graph_datetime(df["Časovna značka"])
        valid_time = parsed_time.notna()

        df = df.loc[valid_time].copy()
        parsed_time = parsed_time.loc[valid_time]

        df["Časovna značka"] = parsed_time.dt.strftime("%Y-%m-%dT%H:%M")

    numeric_columns = [
        "Energija A+",
        "Energija A-",
        "Energija R+",
        "Energija R-",
        "P+ Prejeta delovna moč",
        "P- Oddana delovna moč",
        "Q+ Prejeta jalova moč",
        "Q- Oddana jalova moč",
        "Dogovorjena moč",
    ]

    for col in numeric_columns:
        if col in df.columns:
            df[col] = parse_slo_numeric_series(df[col])

    if "Blok" in df.columns:
        df["Blok"] = (
            df["Blok"]
            .astype(str)
            .str.strip()
            .str.replace(".0", "", regex=False)
        )

    return df

@st.cache_data(show_spinner=False, max_entries=12)
def get_user_timestamps_from_uploaded_file(uploaded_file, data_type):
    """
    Iz naloženega profila porabe prebere časovne oznake.
    Časovni stolpec poišče po imenu, ne več po fiksnem indeksu.
    """
    if uploaded_file is None:
        raise ValueError("Najprej je treba naložiti uporabniški profil porabe.")

    df_all = load_clean_user_profile_from_bytes(
        uploaded_file.getvalue(),
        data_type,
    ).copy()

    if df_all is None or df_all.empty:
        raise ValueError("Profil porabe je prazen ali ga ni mogoče prebrati.")

    timestamp_col = None

    for col in df_all.columns:
        normalized = _normalize_column_name(col)

        if (
            "casovna" in normalized
            and ("znacka" in normalized or "oznaka" in normalized)
        ):
            timestamp_col = col
            break

        if normalized in {"datum", "date", "datetime", "timestamp", "time"}:
            timestamp_col = col
            break

    if timestamp_col is None:
        raise ValueError(
            "V profilu porabe ne najdem stolpca 'Časovna značka'. "
            f"Prebrani stolpci so: {list(df_all.columns)}"
        )

    parsed_time_series = parse_graph_datetime(df_all[timestamp_col])
    valid_count = int(parsed_time_series.notna().sum())

    if valid_count == 0:
        examples = df_all[timestamp_col].astype(str).head(20).tolist()

        raise ValueError(
            f"Stolpec '{timestamp_col}' je bil prepoznan kot časovni stolpec, "
            "ampak iz njega ni bilo mogoče prebrati datumov. "
            f"Primeri vrednosti: {examples}"
        )

    invalid_count = int(parsed_time_series.isna().sum())

    if invalid_count > 0:
        bad_examples = (
            df_all.loc[parsed_time_series.isna(), timestamp_col]
            .astype(str)
            .head(10)
            .tolist()
        )

        st.warning(
            f"Časovne oznake so bile prebrane iz stolpca '{timestamp_col}'. "
            f"Veljavnih vrstic: {valid_count}/{len(df_all)}. "
            f"Preskočene neveljavne vrednosti: {bad_examples}"
        )
    else:
        st.caption(
            f"Časovne oznake prebrane iz stolpca: '{timestamp_col}' "
            f"({valid_count}/{len(df_all)} veljavnih vrstic)."
        )

    return parsed_time_series.dropna().reset_index(drop=True)


def _find_column_contains(df, *tokens, prefer_not_instant=False):
    matches = []

    for col in df.columns:
        text = str(col).lower()
        if all(token.lower() in text for token in tokens):
            matches.append(col)

    if not matches:
        return None

    if prefer_not_instant:
        non_instant = [
            col for col in matches
            if "instant" not in str(col).lower()
        ]
        if non_instant:
            return non_instant[0]

    return matches[0]


def _parse_open_meteo_metadata(lines):
    """
    Open-Meteo CSV ima pogosto prvi dve vrstici:
    latitude,longitude,elevation,utc_offset_seconds,timezone,...
    46.061,14.571,...
    """
    metadata = {}

    if len(lines) >= 2 and "latitude" in lines[0].lower() and "longitude" in lines[0].lower():
        keys = [x.strip() for x in lines[0].split(",")]
        values = [x.strip() for x in lines[1].split(",")]
        metadata = dict(zip(keys, values))

    return metadata


def _normalize_open_meteo_timezone(source_timezone):
    timezone_text = str(source_timezone or "").strip()

    if timezone_text.upper() in {
        "GMT",
        "UTC",
        "GMT+0",
        "UTC+0",
        "ETC/UTC",
    }:
        return "UTC"

    return timezone_text


def _localize_open_meteo_times(time_series, source_timezone):
    parsed = pd.to_datetime(time_series, errors="coerce")

    if parsed.isna().all():
        raise ValueError("Open-Meteo časovnih oznak ni mogoče prebrati.")

    normalized_timezone = _normalize_open_meteo_timezone(source_timezone)

    try:
        existing_timezone = parsed.dt.tz
    except Exception:
        existing_timezone = None

    if existing_timezone is not None:
        return parsed.dt.tz_convert("UTC")

    if normalized_timezone != "UTC":
        raise ValueError(
            "Open-Meteo CSV uporablja lokalni časovni pas "
            f"'{source_timezone}', zato ure ob prehodu na zimski čas "
            "ni mogoče enolično povezati s profilom porabe. "
            "Na Open-Meteo izberi časovni pas 'Not set (GMT+0)' "
            "oziroma 'GMT' in ponovno prenesi CSV."
        )

    return parsed.dt.tz_localize("UTC")

def read_open_meteo_timeseries_from_text(raw_text, system_losses=0.14):
    """
    Prebere Open-Meteo CSV in vrne interni SE profil.

    Pomembno:
    - Ne kalibrira na PVGIS.
    - Ne uporablja target yield.
    - Leto in ura ostaneta iz Open-Meteo.
    - P se izračuna iz Open-Meteo GTI + T2m + WS10m.
    """
    if pvlib is None:
        raise ValueError(
            "Za Open-Meteo SE profil je potreben paket pvlib. "
            "Namesti ga z: pip install pvlib"
        )

    lines = raw_text.splitlines()
    metadata = _parse_open_meteo_metadata(lines)

    header_index = None
    for index, line in enumerate(lines):
        if line.strip().lower().startswith("time,"):
            header_index = index
            break

    if header_index is None:
        raise ValueError("Open-Meteo CSV nima podatkovne glave s stolpcem 'time'.")

    csv_text = "\n".join(lines[header_index:])
    df = pd.read_csv(StringIO(csv_text), low_memory=False)
    df.columns = [str(col).strip() for col in df.columns]

    if "time" not in df.columns:
        raise ValueError("Open-Meteo CSV nima stolpca 'time'.")

    # Za energijsko analizo je boljši hourly mean, če obstaja.
    # Če imaš samo instant, uporabimo instant.
    gti_col = _find_column_contains(
        df,
        "global_tilted_irradiance",
        prefer_not_instant=True,
    )

    if gti_col is None:
        raise ValueError(
            "Open-Meteo CSV nima stolpca global_tilted_irradiance. "
            "V Open-Meteo izberi Global Tilted Irradiance."
        )

    temp_col = _find_column_contains(df, "temperature_2m")
    wind_col = _find_column_contains(df, "wind_speed_10m")

    source_timezone = _normalize_open_meteo_timezone(
        metadata.get("timezone")
        or metadata.get("timezone_name")
        or "UTC"
    )

    source_times_aware = _localize_open_meteo_times(df["time"], source_timezone)
    source_times_naive = source_times_aware.dt.tz_localize(None)

    df["source_time"] = source_times_naive
    df["source_hour"] = source_times_naive.dt.floor("h")

    df["G(i)"] = (
        pd.to_numeric(df[gti_col], errors="coerce")
        .fillna(0.0)
        .clip(lower=0.0)
    )

    if temp_col is not None:
        df["T2m"] = pd.to_numeric(df[temp_col], errors="coerce").fillna(20.0)
    else:
        df["T2m"] = 20.0

    if wind_col is not None:
        df["WS10m"] = pd.to_numeric(df[wind_col], errors="coerce").fillna(1.0)

        # Če nisi v Open-Meteo nastavil wind_speed_unit=ms in dobiš km/h.
        if "km/h" in str(wind_col).lower() or "kmh" in str(wind_col).lower():
            df["WS10m"] = df["WS10m"] / 3.6
    else:
        df["WS10m"] = 1.0

    latitude = float(metadata.get("latitude", 46.0))
    longitude = float(metadata.get("longitude", 14.0))

    solar_time_index = pd.DatetimeIndex(source_times_aware)

    solar_position = pvlib.solarposition.get_solarposition(
        solar_time_index,
        latitude,
        longitude,
    )

    df["H_sun"] = (
        pd.Series(solar_position["apparent_elevation"].to_numpy(), index=df.index)
        .fillna(0.0)
        .clip(lower=0.0)
    )

    # PV model brez kalibracije:
    # Open-Meteo GTI -> temperatura celice -> PVWatts DC za 1 kWp -> sistemske izgube.
    gti = df["G(i)"].astype(float)
    temp_air = df["T2m"].astype(float)
    wind_speed = df["WS10m"].astype(float).clip(lower=0.1)

    temp_cell = pvlib.temperature.faiman(
        poa_global=gti,
        temp_air=temp_air,
        wind_speed=wind_speed,
    )

    p_dc = pvlib.pvsystem.pvwatts_dc(
        g_poa_effective=gti,
        temp_cell=temp_cell,
        pdc0=1000.0,
        gamma_pdc=-0.004,
    )

    df["P"] = (
        pd.Series(p_dc, index=df.index)
        * (1.0 - float(system_losses))
    ).clip(lower=0.0)

    df["Int"] = 0.0

    out = df.dropna(subset=["source_time", "P"]).copy()

    if out.empty:
        raise ValueError("Open-Meteo SE datoteka ne vsebuje veljavnih podatkov.")

    final_df = out[
        [
            "time",
            "source_time",
            "source_hour",
            "P",
            "G(i)",
            "H_sun",
            "T2m",
            "WS10m",
            "Int",
        ]
    ].copy()

    final_df.attrs["source_type"] = "open_meteo"
    final_df.attrs["source_timezone"] = source_timezone

    return final_df

def read_se_timeseries(uploaded_se_file):
    uploaded_se_file.seek(0)

    raw_text, _ = decode_uploaded_text_flexible(uploaded_se_file)
    lower = raw_text.lower()

    if "global_tilted_irradiance" in lower:
        return read_open_meteo_timeseries_from_text(raw_text)

    pvgis_df = read_pvgis_timeseries(uploaded_se_file)
    pvgis_df.attrs["source_type"] = "pvgis"
    pvgis_df.attrs["source_timezone"] = PVGIS_SOURCE_TIMEZONE

    return pvgis_df

def build_source_hour_keys_from_local_interval_ends(interval_end_times, source_timezone):
    """Align Open-Meteo UTC hours to actual local 15-minute meter intervals.

    The meter timestamp denotes the END of the interval. Localize that end
    first, then subtract 15 minutes in timezone-aware time. Subtracting from
    a naive local timestamp first creates a nonexistent spring time and can
    assign both occurrences of the autumn hour to the same UTC hour.
    """
    local_ends = pd.Series(interval_end_times).reset_index(drop=True)
    end_index = pd.DatetimeIndex(local_ends)
    if end_index.tz is None:
        try:
            aware_ends = end_index.tz_localize(
                USER_LOCAL_TIMEZONE, ambiguous="infer", nonexistent="raise"
            )
        except Exception as exc:
            raise ValueError(
                "Časovnih oznak porabe ni mogoče enolično poravnati ob prehodu ure. "
                "Preveri vrstni red, podvojene jesenske intervale in manjkajoče "
                "spomladanske intervale v vhodnem profilu."
            ) from exc
    else:
        aware_ends = end_index.tz_convert(USER_LOCAL_TIMEZONE)

    interval_starts_aware = aware_ends - pd.Timedelta(minutes=15)
    source_index = interval_starts_aware.tz_convert(source_timezone)
    source_hours = source_index.tz_localize(None).floor("h")
    source_hour_series = pd.Series(source_hours, index=local_ends.index)
    return source_hour_series.dt.strftime("%Y-%m-%d-%H"), source_hour_series

def read_pvgis_timeseries(uploaded_se_file):
    """
    Robustno prebere PVGIS timeseries CSV.

    Zakaj tako:
    - PVGIS datoteka ima uvodne metadata vrstice.
    - Na koncu ima lahko še dodatne opisne/footer vrstice.
    - Veljavne energijske vrstice imajo čas v obliki: YYYYMMDD:HHMM
    - Zato najprej najdemo vrstico s headerjem 'time,...',
      potem pa obdržimo samo prave podatkovne vrstice.
    """
    uploaded_se_file.seek(0)

    raw_text, detected_encoding = decode_uploaded_text_flexible(uploaded_se_file)

    lines = raw_text.splitlines()

    header_index = None
    for index, line in enumerate(lines):
        if line.strip().lower().startswith("time,"):
            header_index = index
            break

    if header_index is None:
        raise ValueError(
            "SE datoteka nima PVGIS glave s stolpcem 'time'. "
            "Pričakujem PVGIS timeseries CSV format."
        )

    data_lines = [lines[header_index]]

    for line in lines[header_index + 1:]:
        stripped = line.strip()

        if re.match(r"^\d{8}:\d{4},", stripped):
            data_lines.append(line)

    csv_text = "\n".join(data_lines)

    df = pd.read_csv(
        StringIO(csv_text),
        low_memory=False
    )

    if "time" not in df.columns or "P" not in df.columns:
        raise ValueError(
            "SE datoteka nima pričakovanih stolpcev 'time' in 'P'. "
            "Pričakujem PVGIS timeseries format."
        )

    # Obdrži samo prave PVGIS časovne vrstice, npr. 20230101:0010
    valid_time_rows = df["time"].astype(str).str.strip().str.match(
        r"^\d{8}:\d{4}$",
        na=False
    )

    df = df.loc[valid_time_rows].copy()

    df["pvgis_time"] = pd.to_datetime(
        df["time"].astype(str).str.strip(),
        format="%Y%m%d:%H%M",
        errors="coerce",
    )

    df["P"] = pd.to_numeric(df["P"], errors="coerce")

    df = df.dropna(subset=["pvgis_time", "P"]).copy()

    if df.empty:
        raise ValueError("SE datoteka ne vsebuje veljavnih PVGIS podatkov.")

    if len(df) != 8760:
        st.warning(
            f"PVGIS SE profil ima {len(df)} urnih vrstic. "
            "Za običajno leto pričakujem 8760 vrstic. "
            "Če gre za prestopno leto, je lahko pričakovana vrednost 8784."
        )

    return df

PVGIS_SOURCE_TIMEZONE = "UTC"
USER_LOCAL_TIMEZONE = "Europe/Ljubljana"


def build_pvgis_utc_keys_from_local_times(local_times):
    """
    Profil porabe ima lokalne časovne oznake Slovenije.
    PVGIS timeseries časovne oznake obravnavamo kot UTC.

    Zato lokalni čas porabe najprej pretvorimo v UTC,
    potem pa po mesecu, dnevu in uri poiščemo ustrezno PVGIS vrednost.
    """
    local_series = pd.Series(local_times).reset_index(drop=True)
    local_index = pd.DatetimeIndex(local_series)

    try:
        localized = local_index.tz_localize(
            USER_LOCAL_TIMEZONE,
            ambiguous="infer",
            nonexistent="shift_forward"
        )
    except Exception:
        localized = local_index.tz_localize(
            USER_LOCAL_TIMEZONE,
            ambiguous=True,
            nonexistent="shift_forward"
        )

    utc_index = localized.tz_convert(PVGIS_SOURCE_TIMEZONE).tz_localize(None)

    utc_series = pd.Series(utc_index, index=local_series.index)

    utc_keys = utc_series.dt.strftime("%m-%d-%H")

    return utc_keys, utc_series


def build_aligned_se_15min_profile(uploaded_se_files, se_sizes, user_timestamps):
    """
    Pretvori PVGIS urni profil v 15-min kWh profil, poravnan na profil porabe.

    Logika:
    - PVGIS P je povprečna moč v W za 1 kWp.
    - Uporabnik vnese moč SE v kW oziroma kWp.
    - Energija v enem 15-min intervalu:
        P [W/kWp] * moč_SE [kWp] / 1000 * 0,25 h
      kar je enako:
        P * moč_SE / 1000 / 4
    - Leto PVGIS profila ignoriramo.
      Ujemanje se naredi po mesecu, dnevu in uri.
    """
    if not uploaded_se_files:
        raise ValueError("Ni naloženih SE datotek.")

    if len(uploaded_se_files) != len(se_sizes):
        raise ValueError("Število SE datotek in število vnesenih moči SE se ne ujema.")

    target_times = pd.Series(user_timestamps).reset_index(drop=True)

    if target_times.empty:
        raise ValueError("Ni časovnih oznak porabe za poravnavo SE profila.")

    # Časovna značka v profilu porabe je konec 15-min intervala.
    # Zato za ujemanje uporabimo začetek intervala.
    interval_start_times = target_times - pd.Timedelta(minutes=15)

    # Profil porabe je v lokalnem slovenskem času.
    # PVGIS časovne oznake obravnavamo kot UTC.
    # Zato lokalni čas porabe najprej pretvorimo v UTC.

    total_se_energy = pd.Series(0.0, index=target_times.index)

    for uploaded_se_file, se_size in zip(uploaded_se_files, se_sizes):
        se_size = float(se_size)

        if se_size <= 0:
            continue

        if hasattr(uploaded_se_file, "getvalue"):
            se_df = read_se_timeseries_from_bytes(uploaded_se_file.getvalue())
        else:
            se_df = read_se_timeseries(uploaded_se_file)

        source_type = se_df.attrs.get("source_type", "pvgis")
        source_timezone = se_df.attrs.get("source_timezone", PVGIS_SOURCE_TIMEZONE)

        if source_type == "open_meteo":
            # Open-Meteo: TOČNO leto + datum + ura.
            # Ne ignoriramo leta.
            target_keys, target_source_hours = build_source_hour_keys_from_local_interval_ends(
                target_times,
                source_timezone,
            )

            source_keys = se_df["source_hour"].dt.strftime("%Y-%m-%d-%H")
            p_by_key = se_df.groupby(source_keys)["P"].mean()

            matched_p = target_keys.map(p_by_key)

            if matched_p.isna().any():
                missing_examples = (
                    target_source_hours.loc[matched_p.isna()]
                    .dt.strftime("%Y-%m-%d %H:%M")
                    .head(10)
                    .tolist()
                )

                raise ValueError(
                    "Open-Meteo SE profila ne morem poravnati s profilom porabe. "
                    "Manjkajo dejanske Open-Meteo ure za primere: "
                    f"{missing_examples}. "
                    "Preveri, da Open-Meteo CSV pokriva isto leto/obdobje kot uporabniški profil."
                )

        else:
            # PVGIS: star način, leto ignoriramo, ker je PVGIS lahko referenčno leto.
            target_keys, target_utc_times = build_pvgis_utc_keys_from_local_times(
                interval_start_times
            )

            pvgis_keys = se_df["pvgis_time"].dt.strftime("%m-%d-%H")
            p_by_key = se_df.groupby(pvgis_keys)["P"].mean()

            matched_p = target_keys.map(p_by_key)

            missing = matched_p.isna()

            if missing.any():
                feb_29_missing = (
                    missing
                    & (target_utc_times.dt.month == 2)
                    & (target_utc_times.dt.day == 29)
                )

                if feb_29_missing.any():
                    fallback_keys = target_utc_times.loc[feb_29_missing].apply(
                        lambda dt: dt.replace(month=2, day=28).strftime("%m-%d-%H")
                    )

                    matched_p.loc[feb_29_missing] = fallback_keys.map(p_by_key).values

            if matched_p.isna().any():
                missing_examples = (
                    interval_start_times.loc[matched_p.isna()]
                    .dt.strftime("%Y-%m-%d %H:%M")
                    .head(10)
                    .tolist()
                )

                raise ValueError(
                    "PVGIS SE profila ne morem poravnati s profilom porabe. "
                    f"Manjkajo PVGIS ure za primere: {missing_examples}"
                )

        se_energy_15min = matched_p.astype(float) * se_size / 1000.0 / 4.0
        total_se_energy = total_se_energy + se_energy_15min.reset_index(drop=True)

    aligned_se = pd.DataFrame(
        {
            "Časovna značka": target_times.dt.strftime("%Y-%m-%dT%H:%M"),
            "SE proizvodnja": total_se_energy,
        }
    )

    return aligned_se


POWER_TABLE_COLUMN_RENAMES = {
    "Tarifna postavka za moc [€/kW/mesec]": "Tarifna postavka za moč (€/kW/mesec)",
    "Tarifna postavka za moč [€/kW/mesec]": "Tarifna postavka za moč (€/kW/mesec)",
    "Tarifna postavka za moc [â‚¬/kW/mesec]": "Tarifna postavka za moč (€/kW/mesec)",

    "Dogovorjena moč": "Dogovorjena moč (kW)",
    "Dogovorjena moc": "Dogovorjena moč (kW)",

    "Največja dosežena moč": "Največja dosežena moč (kW)",
    "Največja dosežena moc": "Največja dosežena moč (kW)",
    "Najvecja dosezena moc": "Največja dosežena moč (kW)",

    "Presežena moč": "Presežena moč (kW)",
    "Presežena moc": "Presežena moč (kW)",
    "Presezena moc": "Presežena moč (kW)",
    "Presesena moc": "Presežena moč (kW)",

    "Strošek za dogovorjeno moč": "Strošek za dogovorjeno moč (€)",
    "Strosek za dogovorjeno moc": "Strošek za dogovorjeno moč (€)",

    "Strošek za preseženo moč": "Strošek za preseženo moč (€)",
    "Strosek za presezeno moc": "Strošek za preseženo moč (€)",

    "Strošek za prevzeto energijo": "Strošek za prevzeto energijo (€)",
    "Strosek za prevzeto energijo": "Strošek za prevzeto energijo (€)",

    "Skupni stroški": "Skupni stroški (€)",
    "Skupni stroski": "Skupni stroški (€)",
    "Skupni stroĹˇki": "Skupni stroški (€)",
}

INTEGER_DISPLAY_COLUMNS = {
    "Časovni blok",
    "Število mesecev",
}


def _try_float(value):
    if value is None:
        return None

    try:
        if pd.isna(value):
            return None
    except Exception:
        pass

    if isinstance(value, str):
        text = value.strip()

        if text == "":
            return None

        if text.lower() in {"skupno", "total"}:
            return None

        # Podpira decimalno piko in slovenski zapis z decimalno vejico
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(" ", "")

        try:
            return float(text)
        except ValueError:
            return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_slo_decimal(number, decimals=2):
    """Enotno prikazno pravilo: |x| >= 1.000 brez decimalk, sicer zahtevane decimalke."""
    try:
        number = float(number)
    except (TypeError, ValueError):
        return str(number)
    if abs(number) >= 1000:
        return f"{int(round(number)):,}".replace(",", ".")
    formatted = f"{number:,.{decimals}f}"
    return formatted.replace(",", "_").replace(".", ",").replace("_", ".")

def parse_slo_number_input(value, default=0.0):
    if value is None:
        return default

    text = str(value).strip().replace(" ", "")

    if text == "":
        return default

    try:
        # 20.000,50 -> 20000.50
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        else:
            # 20000 -> 20000
            # 20.000 -> 20000
            parts = text.split(".")
            if len(parts) > 1 and all(len(part) == 3 for part in parts[1:]):
                text = "".join(parts)

        return float(text)
    except Exception:
        return default


def format_slo_input_callback(raw_key, value_key, min_value, max_value):
    previous_value = st.session_state.get(value_key, min_value)

    value = parse_slo_number_input(
        st.session_state.get(raw_key, ""),
        default=previous_value
    )

    value = max(float(min_value), value)

    if max_value is not None:
        value = min(float(max_value), value)

    st.session_state[value_key] = value
    st.session_state[raw_key] = _format_slo_decimal(value)


def slo_number_text_input(label, key, value, unit="", min_value=0.0, max_value=None):
    raw_key = f"{key}_raw"
    value_key = f"{key}_value"

    if value_key not in st.session_state:
        st.session_state[value_key] = float(value)

    if raw_key not in st.session_state:
        st.session_state[raw_key] = _format_slo_decimal(float(value))

    st.text_input(
        label,
        key=raw_key,
        on_change=format_slo_input_callback,
        args=(raw_key, value_key, min_value, max_value),
    )

    current_value = float(st.session_state[value_key])

    if unit:
        st.caption(f"Uporabljeno v izračunu: {_format_slo_decimal(current_value)} {unit}")

    return current_value


def normalize_slo_number_widget(raw_key, value_key, min_value, max_value):
    previous_value = st.session_state.get(value_key, min_value)

    value = parse_slo_number_input(
        st.session_state.get(raw_key, ""),
        default=previous_value
    )

    value = max(float(min_value), value)

    if max_value is not None:
        value = min(float(max_value), value)

    st.session_state[value_key] = value
    st.session_state[raw_key] = _format_slo_decimal(value)


def slo_number_text_input(label, key, value, unit, min_value=0.0, max_value=None):
    raw_key = f"{key}_raw"
    value_key = f"{key}_value"

    if raw_key not in st.session_state:
        st.session_state[raw_key] = _format_slo_decimal(float(value))
        st.session_state[value_key] = float(value)

    st.text_input(
        label,
        key=raw_key,
        on_change=normalize_slo_number_widget,
        args=(raw_key, value_key, min_value, max_value),
    )

    current_value = float(st.session_state[value_key])

    st.caption(
        f"Uporabljeno v izračunu: {_format_slo_decimal(current_value)} {unit}"
    )

    return current_value

def _format_slo_integer(number):
    return f"{int(round(number)):,}".replace(",", ".")


def _format_power_table_cell(value, column_name):
    number = _try_float(value)

    if number is None:
        if value is None:
            return ""
        try:
            if pd.isna(value):
                return ""
        except Exception:
            pass
        return str(value)

    if column_name in INTEGER_DISPLAY_COLUMNS:
        return _format_slo_integer(number)

    # Če je absolutna vrednost večja od 1000, prikaži brez decimal
    # Primer: 12453.22 -> 12.453
    if abs(number) >= 1000:
        return _format_slo_integer(number)

    # Če je manjše ali enako 1000, pusti dve decimalki
    # Primer: 443.82 -> 443,82
    # Primer: 1.29 -> 1,29
    return _format_slo_decimal(number)


def prepare_power_table_for_display(df):
    display_df = df.copy()

    # Skrije nepotreben pandas index 0,1,2... / Skupno
    display_df = display_df.reset_index(drop=True)

    # Preimenuje stolpce z enotami
    display_df = display_df.rename(columns=POWER_TABLE_COLUMN_RENAMES)

    # Vse številke pretvori v slovenski tekstovni format:
    # 12453.22 -> 12.453,22
    for col in display_df.columns:
        display_df[col] = display_df[col].apply(
            lambda value, col=col: _format_power_table_cell(value, col)
        )

    return display_df

def _web_table_cell_align(value):
    number = _try_float(value)

    if number is not None:
        return "text-align: right;"

    return "text-align: left;"


def style_web_table(df):
    """
    Stil za vse Streamlit tabele:
    - številke desno
    - tekst levo
    - imena stolpcev sredinsko
    """
    return (
        df.style
        .map(_web_table_cell_align)
        .set_table_styles(
            [
                {
                    "selector": "th.col_heading",
                    "props": [
                        ("text-align", "center"),
                        ("vertical-align", "middle"),
                    ],
                },
                {
                    "selector": "th.blank",
                    "props": [
                        ("text-align", "center"),
                    ],
                },
                {
                    "selector": "th.row_heading",
                    "props": [
                        ("text-align", "center"),
                    ],
                },
            ],
            overwrite=False,
        )
    )

def _html_cell_value(value):
    if value is None:
        return ""

    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass

    return html.escape(str(value))


def _is_numeric_display_value(value):
    if _try_float(value) is not None:
        return True

    if isinstance(value, str):
        text = value.strip()
        return bool(
            re.match(
                r"^[+-]?(?:\d{1,3}(?:\.\d{3})*|\d+)(?:,\d+)?(?:\s|/|€|$)",
                text,
            )
        )

    return False


def build_html_web_table(df):
    display_df = df.copy().fillna("")

    parts = []

    parts.append("""
    <div class="hse-table-wrapper">
        <table class="hse-table">
    """)

    parts.append("<thead><tr>")
    for col in display_df.columns:
        parts.append(f"<th>{_html_cell_value(col)}</th>")
    parts.append("</tr></thead>")

    parts.append("<tbody>")
    for _, row in display_df.iterrows():
        parts.append("<tr>")

        for value in row:
            cell_class = "num" if _is_numeric_display_value(value) else "txt"
            parts.append(
                f"<td class='{cell_class}'>{_html_cell_value(value)}</td>"
            )

        parts.append("</tr>")
    parts.append("</tbody>")

    parts.append("""
        </table>
    </div>
    """)

    return "".join(parts)


def display_web_table(df):
    """
    Prikaz tabele v web aplikaciji:
    - številke desno
    - tekst levo
    - imena stolpcev sredinsko
    - horizontalni scroll pri širokih tabelah
    """
    st.markdown("""
        <style>
        .hse-table-wrapper {
            width: 100%;
            overflow-x: auto;
            border: 1px solid rgba(45, 217, 255, 0.14);
            border-radius: 8px;
            margin-bottom: 24px;
        }

        .hse-table {
            border-collapse: collapse;
            width: max-content;
            min-width: 100%;
            background-color: #0D1C2B;
            color: #fafafa;
            font-size: 15px;
        }

        .hse-table thead th {
            background-color: #11283A;
            color: #9FB2C1;
            text-align: center !important;
            vertical-align: middle !important;
            font-weight: 600;
            padding: 10px 12px;
            border-right: 1px solid rgba(45, 217, 255, 0.12);
            border-bottom: 1px solid rgba(45, 217, 255, 0.18);
            white-space: nowrap;
        }

        .hse-table tbody td {
            padding: 9px 12px;
            border-right: 1px solid rgba(45, 217, 255, 0.10);
            border-bottom: 1px solid rgba(45, 217, 255, 0.10);
            white-space: nowrap;
            font-variant-numeric: tabular-nums;
        }

        .hse-table tbody td.num {
            text-align: right !important;
        }

        .hse-table tbody td.txt {
            text-align: left !important;
        }

        .hse-table tbody tr:hover {
            background-color: rgba(0, 207, 200, 0.055);
        }
        </style>
    """, unsafe_allow_html=True)

    st.markdown(
        build_html_web_table(df),
        unsafe_allow_html=True
    )

def make_plotly_hover_readable(fig):
    """
    Plotly hover okna:
    - ne krajšajo imen s ...
    - imena serij prikažejo v celoti
    """
    fig.update_layout(
        hoverlabel=dict(
            namelength=-1,
            align="left",
            font_size=13,
        )
    )

    fig.update_traces(
        hoverlabel=dict(
            namelength=-1,
        )
    )

    # Enotna tema za vse grafe, tudi tiste ustvarjene neposredno v app.py.
    fig = apply_app_plot_theme(fig)
    return fig

def render_separate_energy_profile_graphs(df, selected_period, key_prefix, battery_capacity_kwh=0.0, battery_working_range=0.8):
    """
    Prikaže tri ločene profile: baseline porabe, SE in BHEE.
    SE/BHEE graf se samodejno izpusti, če tehnologija v podatkih ni prisotna.
    """
    graph_data = filter_dataframe_for_graph(df, selected_period)
    if graph_data.empty:
        st.warning(f"Za obdobje '{selected_period}' ni podatkov za prikaz profilov.")
        return

    baseline_fig = plot_baseline_consumption_profile(graph_data)
    st.plotly_chart(
        make_plotly_hover_readable(baseline_fig),
        use_container_width=True,
        key=f"{key_prefix}_baseline_profile",
    )

    se_fig = plot_solar_generation_profile(graph_data)
    if se_fig is not None:
        st.plotly_chart(
            make_plotly_hover_readable(se_fig),
            use_container_width=True,
            key=f"{key_prefix}_se_profile",
        )

    bhee_fig = plot_battery_operation_profile(graph_data)
    if bhee_fig is not None:
        st.plotly_chart(
            make_plotly_hover_readable(bhee_fig),
            use_container_width=True,
            key=f"{key_prefix}_bhee_power_profile",
        )

        soc_fig = plot_battery_soc_profile(
            graph_data,
            battery_capacity_kwh=battery_capacity_kwh,
            battery_working_range=battery_working_range,
        )
        if soc_fig is not None:
            st.plotly_chart(
                make_plotly_hover_readable(soc_fig),
                use_container_width=True,
                key=f"{key_prefix}_bhee_soc_profile",
            )


def _to_number(value):
    if value is None:
        return 0.0

    try:
        if pd.isna(value):
            return 0.0
    except Exception:
        pass

    if isinstance(value, str):
        text = value.strip()

        if text == "":
            return 0.0

        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(" ", "")

        try:
            return float(text)
        except ValueError:
            return 0.0

    try:
        return float(value)
    except Exception:
        return 0.0




def _diagnostic_numeric_series(df, candidates, default=0.0):
    """Vrne numerični stolpec iz prvega obstoječega imena."""
    if df is None or df.empty:
        return pd.Series(dtype=float)
    for col in candidates:
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce").fillna(default)
    return pd.Series(default, index=df.index, dtype=float)


def _prepare_dynamic_diagnostic_frame(df):
    """Pripravi stabilen ključ tudi za ponovljeno uro ob prehodu na zimski čas."""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy().reset_index(drop=True)
    if "Časovna značka" not in out.columns:
        return pd.DataFrame()
    out["_timestamp"] = pd.to_datetime(out["Časovna značka"], errors="coerce")
    out = out.loc[out["_timestamp"].notna()].copy()
    out["_timestamp_occurrence"] = out.groupby("_timestamp").cumcount()
    return out


def build_dynamic_arbitrage_diagnostics(
    baseline_dynamic_df,
    candidate_dynamic_df,
    simulation_args,
    result_row,
    baseline_result_row=None,
):
    """
    Transparentna kontrola BSP cen in dejanskega intervalnega učinka BHEE.

    Osnovna primerjava je vedno isti dinamični cenik in ista SE. Pri obstoječi
    BHEE, ki v zgodovinskem user CSV ni obratovala, je kontrolna osnova Dynamic
    brez BHEE (0 kW / 0 kWh), kandidat pa ista obstoječa BHEE v Dynamic režimu.
    Pri dodatni novi BHEE ostane osnova obstoječa BHEE brez razširitve.
    Ta osnova ni priporočena rešitev, temveč interni kontrolni izračun.
    """
    base = _prepare_dynamic_diagnostic_frame(baseline_dynamic_df)
    cand = _prepare_dynamic_diagnostic_frame(candidate_dynamic_df)
    if base.empty or cand.empty:
        return None

    key_cols = ["_timestamp", "_timestamp_occurrence"]
    base_cols = key_cols + [
        col for col in [
            "Total Energija A+", "From Grid", "Simulacija Energija A+",
            "Total Energija A-", "To Grid", "Simulacija Energija A-",
        ] if col in base.columns
    ]
    cand_cols = key_cols + [
        col for col in [
            "Total Energija A+", "From Grid", "Simulacija Energija A+",
            "Total Energija A-", "To Grid", "Simulacija Energija A-",
            "BSP cena [€/kWh]",
            "Dinamična nakupna cena [€/kWh]",
            "Dinamična prodajna cena [€/kWh]",
            "Variabilna omrežnina v optimizaciji [€/kWh]",
            "Kazenska cena konice v optimizaciji [€/kWh]",
            "Optimizacijska cena polnjenja [€/kWh]",
            "Charged from Grid", "Charged from Solar",
            "Discharged to Consumption", "Discharged to Grid",
            "Curtailed Solar", "Battery Level",
            "Tehnična omejitev prevzema [kW]",
            "Preseganje priključne moči [kW]",
        ] if col in cand.columns
    ]

    merged = base[base_cols].merge(
        cand[cand_cols],
        on=key_cols,
        how="inner",
        suffixes=("_brez", "_z"),
        validate="one_to_one",
    )
    if len(merged) != len(base) or len(merged) != len(cand):
        raise ValueError("Primerjalna profila nimata istih 15-minutnih intervalov.")
    if merged.empty:
        return None

    def merged_series(names, suffix="", default=0.0):
        for name in names:
            col = f"{name}{suffix}" if suffix else name
            if col in merged.columns:
                return pd.to_numeric(merged[col], errors="coerce").fillna(default)
        return pd.Series(default, index=merged.index, dtype=float)

    base_import = merged_series(
        ["Total Energija A+", "From Grid", "Simulacija Energija A+"],
        "_brez",
    )
    base_export = merged_series(
        ["Total Energija A-", "To Grid", "Simulacija Energija A-"],
        "_brez",
    )
    cand_import = merged_series(
        ["Total Energija A+", "From Grid", "Simulacija Energija A+"],
        "_z",
    )
    cand_export = merged_series(
        ["Total Energija A-", "To Grid", "Simulacija Energija A-"],
        "_z",
    )

    bsp = merged_series(["BSP cena [€/kWh]"], default=np.nan)
    contract = simulation_args.get("energy_contract")
    if not isinstance(contract, EnergyContract):
        raise TypeError("simulation_args['energy_contract'] mora biti EnergyContract.")
    pricing_frame = pd.DataFrame({
        "Časovna značka": merged["_timestamp"],
        "BSP cena [€/kWh]": bsp.to_numpy(dtype=float),
    })
    base_contract_costs = calculate_contract_interval_costs(
        pricing_frame,
        base_import,
        base_export,
        contract,
    )
    candidate_contract_costs = calculate_contract_interval_costs(
        pricing_frame,
        cand_import,
        cand_export,
        contract,
    )
    settlement_buy = bsp.copy()
    settlement_sell = bsp.copy()

    network_signal = merged_series(
        ["Variabilna omrežnina v optimizaciji [€/kWh]"]
    )
    peak_signal = merged_series(
        ["Kazenska cena konice v optimizaciji [€/kWh]"]
    )
    optimizer_buy = merged_series(["Optimizacijska cena polnjenja [€/kWh]"])
    if "Optimizacijska cena polnjenja [€/kWh]" not in merged.columns:
        optimizer_buy = settlement_buy + network_signal + peak_signal

    charged_grid = merged_series(["Charged from Grid"])
    charged_solar = merged_series(["Charged from Solar"])
    discharged_load = merged_series(["Discharged to Consumption"])
    discharged_grid = merged_series(["Discharged to Grid"])
    curtailed = merged_series(["Curtailed Solar"])
    battery_level = merged_series(["Battery Level"])
    technical_import_limit_kw = merged_series(["Tehnična omejitev prevzema [kW]"])
    connection_exceedance_kw = merged_series(["Preseganje priključne moči [kW]"])

    if not np.isfinite(bsp).all():
        raise ValueError("Manjkajo BSP cene v diagnostiki.")
    base_interval_cost = (base_import - base_export) * bsp
    cand_interval_cost = (cand_import - cand_export) * bsp
    exact_energy_effect = base_interval_cost - cand_interval_cost
    grid_charge_cost = charged_grid * bsp
    solar_opportunity_cost = charged_solar * bsp
    load_discharge_value = discharged_load * bsp
    grid_discharge_revenue = discharged_grid * bsp
    component_energy_effect = (load_discharge_value + grid_discharge_revenue
                               - grid_charge_cost - solar_opportunity_cost)
    reconciliation = exact_energy_effect - component_energy_effect

    interval_df = pd.DataFrame({
        "Časovna značka": merged["_timestamp"],
        "BSP cena [€/kWh]": bsp,
        "Dinamična nakupna cena [€/kWh]": settlement_buy,
        "Pogodbena nakupna cena [€/kWh]": base_contract_costs["Marginalna nakupna cena [€/kWh]"],
        "Dinamična prodajna cena [€/kWh]": settlement_sell,
        "Variabilna omrežnina v optimizaciji [€/kWh]": network_signal,
        "Kazenska cena konice v optimizaciji [€/kWh]": peak_signal,
        "Optimizacijska cena polnjenja [€/kWh]": optimizer_buy,
        "Prevzem brez BHEE [kWh]": base_import,
        "Oddaja brez BHEE [kWh]": base_export,
        "Prevzem z BHEE [kWh]": cand_import,
        "Oddaja z BHEE [kWh]": cand_export,
        "Polnjenje iz omrežja [kWh]": charged_grid,
        "Polnjenje iz SE [kWh]": charged_solar,
        "Praznjenje v porabo [kWh]": discharged_load,
        "Praznjenje v omrežje [kWh]": discharged_grid,
        "Omejena SE [kWh]": curtailed,
        "SOC [kWh]": battery_level,
        "Tehnična omejitev prevzema [kW]": technical_import_limit_kw,
        "Preseganje priključne moči [kW]": connection_exceedance_kw,
        "Dejanski prevzem z BHEE [kW]": cand_import * 4.0,
        "Strošek brez BHEE [€]": base_interval_cost,
        "Strošek z BHEE [€]": cand_interval_cost,
        "Bruto učinek BHEE na energijo [€]": exact_energy_effect,
        "Strošek polnjenja iz omrežja [€]": grid_charge_cost,
        "Izgubljen prihodek polnjenja iz SE [€]": solar_opportunity_cost,
        "Vrednost praznjenja v porabo [€]": load_discharge_value,
        "Prihodek praznjenja v omrežje [€]": grid_discharge_revenue,
        "Kontrolna razlika [€]": reconciliation,
    })
    # Merilni profili uporabljajo oznako konca 15-minutnega intervala.
    # Polnoč zato pripada prejšnjemu obračunskemu dnevu, ne novemu letu.
    interval_df["Datum"] = (
        interval_df["Časovna značka"] - pd.Timedelta(seconds=1)
    ).dt.date

    daily = interval_df.groupby("Datum", as_index=False).agg({
        "BSP cena [€/kWh]": ["min", "mean", "max"],
        "Dinamična nakupna cena [€/kWh]": "mean",
        "Optimizacijska cena polnjenja [€/kWh]": "mean",
        "Polnjenje iz omrežja [kWh]": "sum",
        "Polnjenje iz SE [kWh]": "sum",
        "Praznjenje v porabo [kWh]": "sum",
        "Praznjenje v omrežje [kWh]": "sum",
        "Bruto učinek BHEE na energijo [€]": "sum",
        "Strošek polnjenja iz omrežja [€]": "sum",
        "Izgubljen prihodek polnjenja iz SE [€]": "sum",
        "Vrednost praznjenja v porabo [€]": "sum",
        "Prihodek praznjenja v omrežje [€]": "sum",
        "Kontrolna razlika [€]": "sum",
    })
    daily.columns = [
        "Datum",
        "BSP min [€/kWh]", "BSP povprečje [€/kWh]", "BSP max [€/kWh]",
        "Povprečna nakupna cena [€/kWh]",
        "Povprečni optimizacijski signal [€/kWh]",
        "Polnjenje iz omrežja [kWh]", "Polnjenje iz SE [kWh]",
        "Praznjenje v porabo [kWh]", "Praznjenje v omrežje [kWh]",
        "Bruto dnevni učinek BHEE na energijo [€]",
        "Strošek polnjenja iz omrežja [€]",
        "Izgubljen prihodek polnjenja iz SE [€]",
        "Vrednost praznjenja v porabo [€]",
        "Prihodek praznjenja v omrežje [€]",
        "Kontrolna razlika [€]",
    ]
    daily["Datum"] = pd.to_datetime(daily["Datum"])

    baseline_result_row = baseline_result_row or {}

    # Dnevna kontrola ne prikazuje samo bruto arbitražnega učinka. Pri O&M
    # upoštevamo razliko kandidat - kontrolna osnova, ne absolutnega stroška
    # kandidata. Tako kontrola deluje tudi pri obstoječi BHEE in pri razširitvah.
    # Učinka omrežnine ne razporejamo umetno po dnevih, ampak ga prikažemo kot
    # ločen letni znesek.
    fixed_om_for_daily = (
        _to_number(result_row.get("Fiksno vzdrževanje BHEE (€)", 0.0))
        - _to_number(baseline_result_row.get("Fiksno vzdrževanje BHEE (€)", 0.0))
    )
    variable_om_for_daily = (
        _to_number(result_row.get("Variabilni strošek BHEE (€)", 0.0))
        - _to_number(baseline_result_row.get("Variabilni strošek BHEE (€)", 0.0))
    )
    annual_charge_throughput = float((charged_grid + charged_solar).sum())
    variable_cost_rate = (
        variable_om_for_daily / annual_charge_throughput
        if annual_charge_throughput > 1e-9 else 0.0
    )
    number_of_days = max(1, len(daily))
    daily["Strošek uporabe BHEE [€]"] = (
        daily["Polnjenje iz omrežja [kWh]"] + daily["Polnjenje iz SE [kWh]"]
    ) * variable_cost_rate
    daily["Fiksno vzdrževanje BHEE [€]"] = fixed_om_for_daily / number_of_days
    daily["Neto dnevni učinek pred omrežnino [€]"] = (
        daily["Bruto dnevni učinek BHEE na energijo [€]"]
        - daily["Strošek uporabe BHEE [€]"]
        - daily["Fiksno vzdrževanje BHEE [€]"]
    )

    hourly = interval_df.set_index("Časovna značka").resample("h").agg({
        "BSP cena [€/kWh]": "mean",
        "Dinamična nakupna cena [€/kWh]": "mean",
        "Dinamična prodajna cena [€/kWh]": "mean",
        "Optimizacijska cena polnjenja [€/kWh]": "mean",
        "Polnjenje iz omrežja [kWh]": "sum",
        "Polnjenje iz SE [kWh]": "sum",
        "Praznjenje v porabo [kWh]": "sum",
        "Praznjenje v omrežje [kWh]": "sum",
        "Bruto učinek BHEE na energijo [€]": "sum",
        "SOC [kWh]": "last",
    }).reset_index()

    year_values = interval_df["Časovna značka"].dt.year.dropna().astype(int)
    source_year = int(year_values.mode().iloc[0]) if not year_values.empty else None
    source_path = (
        getattr(Constants, f"BSP_FILE_PATH_{source_year}", "")
        if source_year is not None else ""
    )

    gross_energy_effect = float(exact_energy_effect.sum())

    # Omrežninski in skupni učinek izračunamo neposredno iz dveh neodvisno
    # ovrednotenih rezultatov. Prejšnja verzija je uporabljala že rebased
    # stolpce kandidata; pri scenariju "obstoječa BHEE, brez nove investicije"
    # sta bila baseline in kandidat ista baterija, zato je diagnostika kazala 0 €.
    baseline_network_cost = _to_number(
        baseline_result_row.get("Omrežnina po investiciji (€)", 0.0)
    )
    candidate_network_cost = _to_number(
        result_row.get("Omrežnina po investiciji (€)", 0.0)
    )
    network_effect = baseline_network_cost - candidate_network_cost

    baseline_energy_network = _to_number(
        baseline_result_row.get("Letni strošek energije + omrežnine po investiciji (€)", 0.0)
    )
    candidate_energy_network = _to_number(
        result_row.get("Letni strošek energije + omrežnine po investiciji (€)", 0.0)
    )
    technical_effect = baseline_energy_network - candidate_energy_network

    baseline_operation = _to_number(
        baseline_result_row.get("Letni strošek po investiciji brez amortizacije (€)", 0.0)
    )
    candidate_operation = _to_number(
        result_row.get("Letni strošek po investiciji brez amortizacije (€)", 0.0)
    )
    operating_effect = baseline_operation - candidate_operation

    fixed_om = fixed_om_for_daily
    variable_om = variable_om_for_daily
    def cost_delta(key):
        return _to_number(result_row.get(key, 0.0)) - _to_number(baseline_result_row.get(key, 0.0))

    other_cost_delta = sum(cost_delta(key) for key in (
        "Vzdrževanje SE (€)", "Najem / dodatni letni stroški (€)",
        "Dodatni strošek omrežnine (€)", "Degradacija BHEE (€)",
    ))
    ppa_delta = cost_delta("Strošek PPA obstoječe SE po investiciji (€)")
    reliability_delta = cost_delta("Popravek letnega stroška zaradi faktorja zanesljivosti (€)")
    raw_operating_effect = (gross_energy_effect + network_effect - ppa_delta
                            - fixed_om - variable_om - other_cost_delta)
    checked_operating_effect = raw_operating_effect - reliability_delta
    # Compare like with like, not a package effect against a battery-only effect.
    main_reconciliation = operating_effect - checked_operating_effect
    raw_reconciliation = technical_effect - (gross_energy_effect + network_effect - ppa_delta)

    summary = {
        "source_year": source_year,
        "source_path": source_path,
        "bsp_min": float(bsp.min()),
        "bsp_mean": float(bsp.mean()),
        "bsp_max": float(bsp.max()),
        "negative_bsp_intervals": int((bsp < 0).sum()),
        "charged_grid_kwh": float(charged_grid.sum()),
        "charged_solar_kwh": float(charged_solar.sum()),
        "discharged_load_kwh": float(discharged_load.sum()),
        "discharged_grid_kwh": float(discharged_grid.sum()),
        "gross_energy_effect_eur": gross_energy_effect,
        "network_effect_eur": network_effect,
        "gross_technical_effect_eur": technical_effect,
        "fixed_om_eur": fixed_om,
        "variable_om_eur": variable_om,
        "operating_effect_eur": operating_effect,
        "raw_operating_effect_eur": raw_operating_effect,
        "checked_operating_effect_eur": checked_operating_effect,
        "other_cost_delta_eur": other_cost_delta,
        "ppa_delta_eur": ppa_delta,
        "reliability_delta_eur": reliability_delta,
        "main_reconciliation_eur": main_reconciliation,
        "raw_reconciliation_eur": raw_reconciliation,
        "baseline_network_cost_eur": baseline_network_cost,
        "candidate_network_cost_eur": candidate_network_cost,
        "weighted_grid_charge_price": (
            float(grid_charge_cost.sum() / charged_grid.sum())
            if charged_grid.sum() > 1e-9 else 0.0
        ),
        "weighted_load_discharge_value": (
            float(load_discharge_value.sum() / discharged_load.sum())
            if discharged_load.sum() > 1e-9 else 0.0
        ),
        "weighted_grid_discharge_price": (
            float(grid_discharge_revenue.sum() / discharged_grid.sum())
            if discharged_grid.sum() > 1e-9 else 0.0
        ),
        "reconciliation_eur": float(reconciliation.sum()),
        "max_import_with_bhee_kw": float((cand_import * 4.0).max()),
        "max_connection_exceedance_kw": float(connection_exceedance_kw.max()),
        "technical_import_limit_kw": float(technical_import_limit_kw.max()),
    }

    return {
        "summary": summary,
        "hourly": hourly,
        "daily": daily,
        "interval": interval_df,
    }


def render_dynamic_arbitrage_diagnostics(diagnostics, display_web_table_func=None):
    """Prikaže uporabljene BSP cene in dnevni bruto učinek baterije."""
    if not diagnostics:
        return
    if display_web_table_func is None:
        display_web_table_func = display_web_table
    summary = diagnostics.get("summary", {})
    hourly = diagnostics.get("hourly", pd.DataFrame())
    daily = diagnostics.get("daily", pd.DataFrame())
    interval_df = diagnostics.get("interval", pd.DataFrame())

    with st.expander("Strokovna kontrola: BSP cene in dnevni zaslužek baterije", expanded=False):
        source = summary.get("source_path") or "pot ni razvidna"
        year = summary.get("source_year")
        st.caption(
            f"Uporabljeni vir BSP: `{source}`"
            + (f" (leto {year})" if year else "")
            + ". Dinamični cenik brez BHEE je tukaj samo interna primerjalna "
              "osnova; ni prikazan kot priporočena rešitev."
        )
        st.info(
            "Glavna primerjava zgoraj je neposredno: današnje stanje proti rešitvi "
            "Dynamic + BHEE. Ta zaprti razdelek uporablja dinamični cenik brez BHEE "
            "samo kot matematično kontrolo, da izolira zaslužek same baterije. Če se "
            "baterija napolni en dan in izprazni naslednji dan, je lahko prvi dan "
            "negativen in naslednji pozitiven."
        )

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Povprečna BSP cena", f"{_format_slo_decimal(summary.get('bsp_mean', 0.0), 5)} €/kWh")
        m2.metric("Bruto arbitražni učinek", f"{_format_slo_decimal(summary.get('gross_energy_effect_eur', 0.0))} €/leto")
        m3.metric("Učinek na omrežnino", f"{_format_slo_decimal(summary.get('network_effect_eur', 0.0))} €/leto")
        m4.metric("Neto učinek BHEE", f"{_format_slo_decimal(summary.get('operating_effect_eur', 0.0))} €/leto")
        st.caption(
            "Največji prevzem z BHEE: "
            f"{_format_slo_decimal(summary.get('max_import_with_bhee_kw', 0.0))} kW; "
            "tehnična omejitev: "
            f"{_format_slo_decimal(summary.get('technical_import_limit_kw', 0.0))} kW; "
            "največje preseganje: "
            f"{_format_slo_decimal(summary.get('max_connection_exceedance_kw', 0.0))} kW."
        )

        main_gap = _to_number(summary.get("main_reconciliation_eur", 0.0))
        raw_gap = _to_number(summary.get("raw_reconciliation_eur", 0.0))
        if abs(main_gap) <= 5.0 and abs(raw_gap) <= 5.0:
            st.success(
                "Kontrola se ujema z letnima stroškoma za isti par scenarijev: intervalni strošek energije, "
                "omrežnina in letni učinek so medsebojno usklajeni."
            )
        else:
            st.warning(
                "Kontrolni izračun se ne ujema z letnima stroškoma za isti par scenarijev. "
                f"Razlika do glavnega letnega učinka: {_format_slo_decimal(main_gap)} €; "
                f"razlika energije + omrežnine: {_format_slo_decimal(raw_gap)} €. "
                "Rezultat preverite pred uporabo v ponudbi."
            )

        price_control = pd.DataFrame([
            {"Kontrolni podatek": "Povprečna cena polnjenja iz omrežja", "Vrednost": f"{_format_slo_decimal(summary.get('weighted_grid_charge_price', 0.0), 5)} €/kWh"},
            {"Kontrolni podatek": "Povprečna vrednost praznjenja v lastno porabo", "Vrednost": f"{_format_slo_decimal(summary.get('weighted_load_discharge_value', 0.0), 5)} €/kWh"},
            {"Kontrolni podatek": "Povprečna cena praznjenja v omrežje", "Vrednost": f"{_format_slo_decimal(summary.get('weighted_grid_discharge_price', 0.0), 5)} €/kWh"},
            {"Kontrolni podatek": "Intervali z negativno BSP ceno", "Vrednost": str(int(summary.get('negative_bsp_intervals', 0)))},
        ])
        display_web_table_func(price_control)

        breakdown = pd.DataFrame([
            {"Postavka": "Bruto učinek BHEE na strošek energije", "Vrednost": summary.get("gross_energy_effect_eur", 0.0)},
            {"Postavka": "Učinek BHEE na omrežnino", "Vrednost": summary.get("network_effect_eur", 0.0)},
            {"Postavka": "Bruto učinek energije + omrežnine", "Vrednost": summary.get("gross_technical_effect_eur", 0.0)},
            {"Postavka": "Fiksno vzdrževanje BHEE", "Vrednost": -summary.get("fixed_om_eur", 0.0)},
            {"Postavka": "Strošek uporabe BHEE", "Vrednost": -summary.get("variable_om_eur", 0.0)},
            {"Postavka": "Sprememba PPA", "Vrednost": -summary.get("ppa_delta_eur", 0.0)},
            {"Postavka": "Sprememba drugih obratovalnih stroškov", "Vrednost": -summary.get("other_cost_delta_eur", 0.0)},
            {"Postavka": "Neto učinek pred faktorjem zanesljivosti", "Vrednost": summary.get("raw_operating_effect_eur", 0.0)},
            {"Postavka": "Vpliv faktorja zanesljivosti na razliko scenarijev", "Vrednost": -summary.get("reliability_delta_eur", 0.0)},
            {"Postavka": "Neto učinek po faktorju: neodvisna kontrola", "Vrednost": summary.get("checked_operating_effect_eur", 0.0)},
            {"Postavka": "Razlika letnih stroškov istega para scenarijev", "Vrednost": summary.get("operating_effect_eur", 0.0)},
            {"Postavka": "Preostala kontrolna razlika", "Vrednost": summary.get("main_reconciliation_eur", 0.0)},
        ])
        breakdown["Vrednost"] = breakdown["Vrednost"].map(
            lambda value: f"{_format_slo_decimal(value)} €"
        )
        display_web_table_func(breakdown)

        if not hourly.empty:
            fig_prices = go.Figure()
            fig_prices.add_trace(go.Scatter(
                x=hourly["Časovna značka"], y=hourly["BSP cena [€/kWh]"],
                mode="lines", name="BSP: prevzem in oddaja",
                hovertemplate="%{x|%d.%m.%Y %H:%M}<br>BSP: %{y:.5f} €/kWh<extra></extra>",
            ))
            fig_prices.add_trace(go.Scatter(
                x=hourly["Časovna značka"], y=hourly["Optimizacijska cena polnjenja [€/kWh]"],
                mode="lines", name="Signal za polnjenje z omrežnino in konico",
                hovertemplate="%{x|%d.%m.%Y %H:%M}<br>Signal: %{y:.5f} €/kWh<extra></extra>",
            ))
            fig_prices.update_layout(
                title="BSP in signal za polnjenje (urna povprečja)",
                xaxis_title="Datum in čas",
                yaxis_title="Cena [€/kWh]",
                template="plotly_dark",
                hovermode="x unified",
                xaxis=dict(rangeslider=dict(visible=True)),
                legend=dict(orientation="h"),
            )
            fig_prices = make_plotly_hover_readable(fig_prices)
            fig_prices.update_layout(
                legend=dict(orientation="h", x=0, xanchor="left", y=1.02, yanchor="bottom"),
                margin=dict(t=115),
            )
            st.plotly_chart(fig_prices, use_container_width=True)

        if not daily.empty:
            fig_daily = go.Figure()
            fig_daily.add_trace(go.Bar(
                x=daily["Datum"],
                y=daily["Bruto dnevni učinek BHEE na energijo [€]"],
                name="Bruto učinek arbitraže",
                hovertemplate="%{x|%d.%m.%Y}<br>Bruto: %{y:.2f} €<extra></extra>",
            ))
            fig_daily.add_trace(go.Scatter(
                x=daily["Datum"],
                y=daily["Neto dnevni učinek pred omrežnino [€]"],
                mode="lines",
                name="Neto po O&M, brez omrežnine",
                hovertemplate="%{x|%d.%m.%Y}<br>Neto: %{y:.2f} €<extra></extra>",
            ))
            fig_daily.update_layout(
                title="Koliko je baterija zaslužila ali izgubila vsak dan",
                xaxis_title="Datum",
                yaxis_title="Prihranek / strošek [€]",
                template="plotly_dark",
                xaxis=dict(rangeslider=dict(visible=True)),
                hovermode="x unified",
            )
            st.plotly_chart(make_plotly_hover_readable(fig_daily), use_container_width=True)

            display_daily = daily.copy()
            for col in display_daily.columns:
                if col == "Datum":
                    display_daily[col] = display_daily[col].dt.strftime("%d.%m.%Y")
                elif "€/kWh" in col:
                    display_daily[col] = display_daily[col].map(
                        lambda value: _format_slo_decimal(value, 5)
                    )
                elif "kWh" in col:
                    display_daily[col] = display_daily[col].map(
                        lambda value: _format_slo_decimal(value, 2)
                    )
                elif "€" in col:
                    display_daily[col] = display_daily[col].map(
                        lambda value: _format_slo_decimal(value, 2)
                    )
            st.markdown("##### Dnevna kontrolna tabela")
            st.dataframe(display_daily, use_container_width=True, height=420)

        d1, d2 = st.columns(2)
        with d1:
            st.download_button(
                "Prenesi uporabljene BSP cene in 15-min izračun",
                data=interval_df.to_csv(index=False).encode("utf-8-sig"),
                file_name="BSP_cene_in_15min_ucinek_BHEE.csv",
                mime="text/csv",
                use_container_width=True,
            )
        with d2:
            st.download_button(
                "Prenesi dnevni učinek BHEE",
                data=daily.to_csv(index=False).encode("utf-8-sig"),
                file_name="dnevni_ucinek_BHEE_dynamic.csv",
                mime="text/csv",
                use_container_width=True,
            )

def find_column_by_tokens(df, tokens):
    tokens = [str(token).lower() for token in tokens]

    for col in df.columns:
        col_text = str(col).lower()
        if all(token in col_text for token in tokens):
            return col

    return None


def extract_agreed_powers_from_power_table(power_table):
    block_col = find_column_by_tokens(power_table, ["blok"])
    power_col = find_column_by_tokens(power_table, ["dogovorj", "mo"])

    if block_col is None or power_col is None:
        raise ValueError("Ne najdem stolpca 'Časovni blok' ali 'Dogovorjena moč'.")

    powers = []

    for block in ["1", "2", "3", "4", "5"]:
        row = power_table.loc[
            power_table[block_col].astype(str).str.strip() == block
        ]

        if row.empty:
            raise ValueError(f"Ne najdem časovnega bloka {block}.")

        powers.append(_to_number(row.iloc[0][power_col]))

    return powers


def get_total_from_power_table(power_table, column_tokens):
    col = find_column_by_tokens(power_table, column_tokens)

    if col is None:
        return 0.0

    first_col = power_table.columns[0]

    try:
        total_row = power_table.loc[
            power_table[first_col].astype(str).str.lower().str.strip() == "skupno"
        ]

        if not total_row.empty:
            return _to_number(total_row.iloc[0][col])
    except Exception:
        pass

    try:
        return _to_number(power_table.iloc[-1][col])
    except Exception:
        return 0.0


def build_optimization_comparison_table(before_table, after_table):
    before_power = get_total_from_power_table(before_table, ["stro", "dogovorj"])
    before_ove = get_total_from_power_table(before_table, ["ove", "spte"])
    before_penalty = get_total_from_power_table(before_table, ["stro", "prese"])
    before_energy = get_total_from_power_table(before_table, ["prevzeto", "energ"])
    before_total = get_total_from_power_table(before_table, ["skupni", "stro"])

    after_power = get_total_from_power_table(after_table, ["stro", "dogovorj"])
    after_ove = get_total_from_power_table(after_table, ["ove", "spte"])
    after_penalty = get_total_from_power_table(after_table, ["stro", "prese"])
    after_energy = get_total_from_power_table(after_table, ["prevzeto", "energ"])
    after_total = get_total_from_power_table(after_table, ["skupni", "stro"])

    rows = [
        {
            "Postavka": "Strošek dogovorjene moči",
            "Pred optimizacijo (€)": before_power,
            "Po optimizaciji (€)": after_power,
            "Učinek / prihranek (€)": before_power - after_power,
        },
        {
            "Postavka": "OVE+SPTE",
            "Pred optimizacijo (€)": before_ove,
            "Po optimizaciji (€)": after_ove,
            "Učinek / prihranek (€)": before_ove - after_ove,
        },
        {
            "Postavka": "Strošek presežne moči",
            "Pred optimizacijo (€)": before_penalty,
            "Po optimizaciji (€)": after_penalty,
            "Učinek / prihranek (€)": before_penalty - after_penalty,
        },
        {
            "Postavka": "Strošek prevzete energije",
            "Pred optimizacijo (€)": before_energy,
            "Po optimizaciji (€)": after_energy,
            "Učinek / prihranek (€)": before_energy - after_energy,
        },
        {
            "Postavka": "NETO SKUPAJ",
            "Pred optimizacijo (€)": before_total,
            "Po optimizaciji (€)": after_total,
            "Učinek / prihranek (€)": before_total - after_total,
        },
    ]

    return pd.DataFrame(rows)


def _format_optimization_number(value):
    number = _to_number(value)

    if abs(number) >= 1000:
        return _format_slo_integer(number)

    return _format_slo_decimal(number)


def prepare_comparison_table_for_display(df):
    display_df = df.copy()

    for col in display_df.columns:
        if col == "Postavka":
            continue

        display_df[col] = display_df[col].apply(_format_optimization_number)

    return display_df

def _get_agreed_power_by_block(power_table):
    block_col = find_column_by_tokens(power_table, ["blok"])
    power_col = find_column_by_tokens(power_table, ["dogovorj", "mo"])

    if block_col is None or power_col is None:
        raise ValueError("Ne najdem stolpca 'Časovni blok' ali 'Dogovorjena moč'.")

    powers = {}

    for block in ["1", "2", "3", "4", "5"]:
        block_values = (
            power_table[block_col]
            .astype(str)
            .str.strip()
            .str.replace(".0", "", regex=False)
        )

        row = power_table.loc[block_values == block]

        if row.empty:
            powers[block] = 0.0
        else:
            powers[block] = _to_number(row.iloc[0][power_col])

    return powers


def build_agreed_power_optimization_table(before_table, after_table):
    before_powers = _get_agreed_power_by_block(before_table)
    after_powers = _get_agreed_power_by_block(after_table)

    rows = []

    for block in ["1", "2", "3", "4", "5"]:
        before_power = before_powers.get(block, 0.0)
        after_power = after_powers.get(block, 0.0)

        rows.append(
            {
                "Časovni blok": int(block),
                "Dogovorjena moč pred optimizacijo (kW)": before_power,
                "Povprečna optimizirana dogovorjena moč (kW)": after_power,
                "Sprememba povprečja (kW)": after_power - before_power,
            }
        )

    return pd.DataFrame(rows)


def prepare_agreed_power_optimization_table_for_display(df):
    display_df = df.copy()

    for col in display_df.columns:
        display_df[col] = display_df[col].apply(
            lambda value, col=col: _format_power_table_cell(value, col)
        )

    return display_df


def prepare_monthly_agreed_power_table_for_display(df):
    """Pripravi mesečne optimizirane schedule za transparenten prikaz."""
    if df is None or df.empty:
        return pd.DataFrame()
    display_df = df.copy()
    if "Leto" in display_df.columns and "Mesec" in display_df.columns:
        display_df.insert(
            0,
            "Obdobje",
            [
                f"{int(month):02d}/{int(year)}"
                for year, month in zip(display_df["Leto"], display_df["Mesec"])
            ],
        )
        display_df = display_df.drop(columns=["Leto", "Mesec"])
    for col in display_df.columns:
        if col == "Obdobje":
            continue
        display_df[col] = display_df[col].apply(
            lambda value: "" if pd.isna(value) else _format_slo_decimal(value, 2)
        )
    return display_df

def prepare_optimization_source_data(source_df, scenario_key):
    df = source_df.copy()

    if scenario_key == "current":
        if "Energija A+" not in df.columns:
            raise KeyError("Trenutni profil nima stolpca 'Energija A+'.")
        return df, "Energija A+"

    if scenario_key == "hse":
        return df, "Simulacija Energija A+"

    if scenario_key == "fixed":
        if "Total Energija A+" not in df.columns:
            df["Total Energija A+"] = (
                pd.to_numeric(df["Simulacija Energija A+"], errors="coerce").fillna(0.0)
                - pd.to_numeric(df["Covered by Battery"], errors="coerce").fillna(0.0)
            )

        return df, "Total Energija A+"

    if scenario_key == "dynamic":
        # Dinamični model ima lahko praznjenje baterije v lastno porabo.
        # Zato Total Energija A+ ne sme biti samo Simulacija + Charged,
        # ampak mora odšteti Discharged to Consumption.
        for col in ["Simulacija Energija A+", "Charged from Grid", "Discharged to Consumption"]:
            if col not in df.columns:
                df[col] = 0.0
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0.0)

        df["Total Energija A+"] = (
            df["Simulacija Energija A+"]
            + df["Charged from Grid"]
            - df["Discharged to Consumption"]
        ).clip(lower=0.0)

        return df, "Total Energija A+"

    raise ValueError(f"Neznan režim optimizacije: {scenario_key}")


def _network_optimization_signature(source_df, energy_column, agreed_powers):
    relevant = pd.DataFrame({
        "energy": pd.to_numeric(source_df[energy_column], errors="coerce").fillna(0.0),
    })
    time_col = next(
        (
            col for col in source_df.columns
            if isinstance(col, str) and "asovna" in col and "zna" in col.lower()
        ),
        None,
    )
    if time_col is not None:
        relevant["time"] = pd.to_datetime(
            source_df[time_col], errors="coerce"
        ).astype("int64", errors="ignore")
    hashed = pd.util.hash_pandas_object(relevant, index=False).to_numpy().tobytes()
    payload = hashed + repr([round(float(v), 6) for v in agreed_powers]).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def render_optimization_section(title, scenario_key, source_df, current_power_table):
    """Samodejno optimizira dogovorjene moči in prikaže oba izračuna.

    Tabela, ki jo model izpiše pred tem razdelkom, je informativna vrednost pri
    trenutno nastavljenih dogovorjenih močeh. Optimizirana vrednost spodaj se
    uporablja v priporočilnem modulu in ekonomiki.
    """
    optimized_key = f"optimized_power_table_{scenario_key}"
    signature_key = f"optimized_power_table_signature_{scenario_key}"

    st.markdown(f"#### Samodejna optimizacija omrežnine – {title}")
    st.caption(
        "Zgornja omrežninska tabela je informativni izračun pred optimizacijo "
        "dogovorjenih moči. Spodnji rezultat se izračuna samodejno in se "
        "uporablja v končni ekonomiki."
    )

    try:
        source_for_optimization, energy_column = prepare_optimization_source_data(
            source_df,
            scenario_key,
        )
        current_agreed_powers = extract_agreed_powers_from_power_table(
            current_power_table
        )
        signature = _network_optimization_signature(
            source_for_optimization,
            energy_column,
            current_agreed_powers,
        )

        if (
            st.session_state.get(signature_key) != signature
            or optimized_key not in st.session_state
        ):
            loading_overlay = show_loading_overlay("Optimiziram dogovorjene moči")
            try:
                optimized_table = build_ken_optimized_power_table(
                    source_for_optimization,
                    energy_column,
                    current_agreed_powers,
                    coarse_step=20.0,
                    fine_step=1.0,
                    reserve_factor=1.0,
                )
            finally:
                hide_loading_overlay(loading_overlay)
            st.session_state[optimized_key] = optimized_table
            st.session_state[signature_key] = signature

        optimized_table = st.session_state[optimized_key]
        comparison_table = build_optimization_comparison_table(
            current_power_table,
            optimized_table,
        )
        before_total = get_total_from_power_table(
            current_power_table, ["skupni", "stro"]
        )
        after_total = get_total_from_power_table(
            optimized_table, ["skupni", "stro"]
        )
        saving = before_total - after_total

        m1, m2, m3 = st.columns(3)
        m1.metric(
            "Omrežnina pred optimizacijo",
            f"{_format_slo_decimal(before_total)} €/leto",
        )
        m2.metric(
            "Omrežnina po optimizaciji",
            f"{_format_slo_decimal(after_total)} €/leto",
        )
        m3.metric(
            "Letni učinek optimizacije moči",
            f"{_format_slo_decimal(saving)} €/leto",
        )

        display_web_table(
            prepare_comparison_table_for_display(comparison_table)
        )

        agreed_power_table = build_agreed_power_optimization_table(
            current_power_table,
            optimized_table,
        )
        st.markdown("##### Povprečje mesečnih optimiziranih dogovorjenih moči")
        st.caption(
            "Optimizacija se izvaja ločeno po mesecih. Spodnjih pet vrednosti je "
            "povprečje mesečnih nastavitev posameznega časovnega bloka, ne en sam "
            "letni schedule. Monotoničnost je uveljavljena znotraj vsakega meseca; "
            "letna povprečja med bloki zato niso nujno monotona, ker isti bloki niso "
            "aktivni v istih mesecih."
        )
        display_web_table(
            prepare_agreed_power_optimization_table_for_display(agreed_power_table)
        )

        monthly_schedules = optimized_table.attrs.get(
            "monthly_optimized_schedules", pd.DataFrame()
        )
        if isinstance(monthly_schedules, pd.DataFrame) and not monthly_schedules.empty:
            with st.expander(
                "Mesečne optimizirane dogovorjene moči – kontrola monotoničnosti",
                expanded=False,
            ):
                st.caption(
                    "To so dejanske mesečne nastavitve, uporabljene v izračunu omrežnine. "
                    "Prazno polje pomeni, da časovni blok v tem mesecu ni aktiven."
                )
                display_web_table(
                    prepare_monthly_agreed_power_table_for_display(monthly_schedules)
                )

        with st.expander("Celotna omrežninska tabela po optimizaciji", expanded=False):
            optimized_display_table = prepare_power_table_for_display(
                optimized_table
            ).rename(
                columns={
                    "Dogovorjena moč (kW)": "Optimizirana dogovorjena moč (kW)"
                }
            )
            display_web_table(optimized_display_table)

    except Exception as error:
        st.error(f"Samodejne optimizacije omrežnine ni bilo mogoče izvesti: {error}")


def _slugify_filename_part(value):
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", ascii_value).strip("_")
    return cleaned[:60]


def build_analysis_label(customer_name, metering_point_id):
    customer_value = (customer_name or "").strip()
    metering_value = (metering_point_id or "").strip()
    if customer_value and metering_value:
        return f"{customer_value} | {metering_value}"
    if customer_value:
        return customer_value
    if metering_value:
        return metering_value
    return "Neimenovana analiza"


def persist_uvozna_history():
    if "uvozna_tabela_excel" not in st.session_state:
        return

    payload = st.session_state["uvozna_tabela_excel"]
    if hasattr(payload, "getvalue"):
        payload = payload.getvalue()

    os.makedirs(os.path.dirname(UVOZNA_HISTORY_PATH), exist_ok=True)

    with open(UVOZNA_HISTORY_PATH, "wb") as history_file:
        history_file.write(payload)


def run_energy_simulation(simulation_args, se_scale_factor=None, battery_scale_factor=1.0):
    Constants.EV_CHARGER_COUNT = max(1, int(simulation_args.get("ev_charger_count", 1)))
    contract = simulation_args.get("energy_contract")
    if not isinstance(contract, EnergyContract):
        raise TypeError("simulation_args['energy_contract'] mora biti EnergyContract.")
    effective_battery_capacity = max(
        0.0,
        simulation_args["velikost_baterije"] * battery_scale_factor
    )

    effective_battery_power = max(
        0.0,
        simulation_args["moc_baterije"] * battery_scale_factor
    )

    if se_scale_factor is None:
        se_scale_factor = float(
            simulation_args.get("target_se_scale_factor", 1.0)
        )

    # Datum aktivacije velja za obstoječo BHEE. Pri novi/dodatni BHEE je
    # investicijski rezultat annualiziran na celo leto, zato časovne omejitve ne prenašamo.
    existing_bhee_kw_runtime = float(simulation_args.get("existing_bhee_power_kw", 0.0) or 0.0)
    existing_bhee_kwh_runtime = float(simulation_args.get("existing_bhee_capacity_kwh", 0.0) or 0.0)
    only_existing_bhee = (
        effective_battery_power <= existing_bhee_kw_runtime + 1e-9
        and effective_battery_capacity <= existing_bhee_kwh_runtime + 1e-9
        and existing_bhee_kw_runtime > 0.0
        and existing_bhee_kwh_runtime > 0.0
    )
    Constants.BHEE_ACTIVE_FROM = (
        simulation_args.get("existing_bhee_active_from_ts") if only_existing_bhee else None
    )
    if only_existing_bhee and simulation_args.get("existing_bhee_apply_initial_soc_on_activation", False):
        soc_min = float(simulation_args.get("existing_bhee_soc_min_pct", 10.0))
        soc_max = float(simulation_args.get("existing_bhee_soc_max_pct", 90.0))
        soc_initial = float(simulation_args.get("existing_bhee_soc_initial_pct", 50.0))
        Constants.BHEE_INITIAL_USABLE_FRACTION = float(
            np.clip((soc_initial - soc_min) / max(soc_max - soc_min, 1e-9), 0.0, 1.0)
        )
    else:
        Constants.BHEE_INITIAL_USABLE_FRACTION = 0.0

    with heat_pump_profile_context(simulation_args.get("heat_pump_profile_path")):
        result = main(
            simulation_args["user_csv_path"],
            simulation_args["SE_csv_path"],
            simulation_args["data_type"],
            simulation_args["user_group"],
            simulation_args["ken_user_group"],
            simulation_args["ken_ove_spte_group"],
            simulation_args["ken_ove_spte_znizani"],
            simulation_args["heat_pump_power"],
            simulation_args["ev_annual_km"],
            simulation_args["velikost_se"],
            effective_battery_capacity,
            effective_battery_power,
            simulation_args["grid_to_HEE"],
            simulation_args["hybrid_peak_sh"],
            simulation_args["peak_shaving_power"],
            simulation_args["prikljucna_moc"],
            simulation_args["data_scale"],
            simulation_args["cb_1_power"],
            simulation_args["cb_2_power"],
            simulation_args["cb_3_power"],
            simulation_args["cb_4_power"],
            simulation_args["cb_5_power"],
            simulation_args["cb_1_power_HSE"],
            simulation_args["cb_2_power_HSE"],
            simulation_args["cb_3_power_HSE"],
            simulation_args["cb_4_power_HSE"],
            simulation_args["cb_5_power_HSE"],
            simulation_args["cb_1_power_Dyn"],
            simulation_args["cb_2_power_Dyn"],
            simulation_args["cb_3_power_Dyn"],
            simulation_args["cb_4_power_Dyn"],
            simulation_args["cb_5_power_Dyn"],
            simulation_args["cb_1_power_Fix"],
            simulation_args["cb_2_power_Fix"],
            simulation_args["cb_3_power_Fix"],
            simulation_args["cb_4_power_Fix"],
            simulation_args["cb_5_power_Fix"],
            simulation_args["manual_base_powers"],
            simulation_args["manual_hse_powers"],
            simulation_args["manual_dyn_powers"],
            simulation_args["manual_fix_powers"],
            simulation_args["visoka_T_cena"],
            simulation_args["mala_T_cena"],
            simulation_args["hse_nakup_cena"],
            simulation_args["hse_odkup_cena"],
            simulation_args["fixed_nakup_cena"],
            simulation_args["fixed_odkup_cena"],
            simulation_args["enotna_T_cena"],
            simulation_args["flex_fee_cena"],
            simulation_args["omejitve_oddaje"],
            simulation_args["omejitve_prevzema"],
            energy_contract=contract,
            reconstruct_gross_consumption=simulation_args.get("reconstruct_gross_consumption", False),
            se_scale_factor=se_scale_factor,
            scenario_baseline_csv_path=simulation_args.get("scenario_baseline_csv_path"),
            backup_reserve_kwh=simulation_args.get("backup_reserve_kwh", 0.0),
            imported_ev_profile=simulation_args.get("imported_ev_profile"),
        )

    keys = [
        "results", "tables", "excel_data", "se_production_sum", "hse_15_min", "zsrove_15_min",
        "dyn_15_min", "HSE_data", "fixed_data", "dynamic_data", "dynamic_extra_values"
    ]
    return dict(zip(keys, result))


class _InvestmentPhaseTimer:
    """Neposredne meritve; lokalne kopije funkcij ne spreminjajo modulov."""

    def __init__(self):
        from time import perf_counter
        self.clock = perf_counter
        self.rows = {}
        self.stack = []
        self.model = "skupaj"
        self.enabled = True
        self.started = self.clock()

    def wrap(self, function, label):
        from functools import wraps
        @wraps(function)
        def measured(*args, **kwargs):
            if not self.enabled:
                return function(*args, **kwargs)
            key = (self.model, label)
            frame = [self.clock(), 0.0]
            self.stack.append(frame)
            failed = False
            try:
                return function(*args, **kwargs)
            except BaseException:
                failed = True
                raise
            finally:
                elapsed = self.clock() - frame[0]
                self.stack.pop()
                if self.stack:
                    self.stack[-1][1] += elapsed
                row = self.rows.setdefault(key, [0, 0.0, 0.0, 0])
                row[0] += 1
                row[1] += elapsed
                row[2] += max(0.0, elapsed - frame[1])
                row[3] += int(failed)
        return measured

    def clone_with_phases(self, function, phases):
        from types import FunctionType
        from functools import update_wrapper
        if not isinstance(function, FunctionType):
            return function
        namespace = dict(function.__globals__)
        for name, label in phases.items():
            target = namespace.get(name)
            if callable(target):
                namespace[name] = self.wrap(target, label)
        clone = FunctionType(function.__code__, namespace, function.__name__,
                             function.__defaults__, function.__closure__)
        clone.__kwdefaults__ = function.__kwdefaults__
        update_wrapper(clone, function)
        return clone

    def runners(self, simulation, evaluation):
        from types import FunctionType
        simulation_copy = simulation
        if isinstance(simulation, FunctionType):
            main_target = simulation.__globals__.get("main_investment_candidate")
            if isinstance(main_target, FunctionType):
                main_copy = self.clone_with_phases(main_target, {
                    "_prepare_processed_data_for_investment": "Priprava podatkov kandidata",
                    "_prepare_simulation_data_for_gross_reconstruction": "Priprava rekonstrukcije",
                })
                simulation_copy = self.clone_with_phases(simulation, {})
                simulation_copy.__globals__["main_investment_candidate"] = main_copy
        evaluation_copy = self.clone_with_phases(evaluation, {
            "calculate_automatic_network_optimization": "Optimizacija omreznine",
            "calculate_scenario_energy_cost": "Obracun energije",
            "calculate_investment": "Investicija in subvencije",
            "calculate_financial_metrics": "Financni kazalniki",
        })
        return (self.wrap(simulation_copy, "Simulacija skupaj"),
                self.wrap(evaluation_copy, "Ovrednotenje skupaj"))

    def report(self, candidate_keys, signature):
        from datetime import datetime
        import sys
        elapsed = self.clock() - self.started
        self.enabled = False
        lines = [
            "MERJENJE CASA ISKANJA SE/BHEE - V2 (perf_counter, brez cProfile)",
            "Cas porocila: " + datetime.now().astimezone().isoformat(timespec="seconds"),
            "Podpis nastavitev: " + str(signature),
            f"Skupni stenski cas: {elapsed:.6f} s ({elapsed / 60:.3f} min)",
            f"Uspesno ovrednoteni unikatni kandidati: {len(candidate_keys)}",
            "Obseg: od priprave merilnikov po pritisku gumba do priprave rezultatov/posnetka.",
            "Izhodiscni obracun pred gumbom, zacetno nalaganje in poznejsi prikaz niso vkljuceni.",
            "Skupni cas faze vsebuje njene merjene podfaze: skupnih casov NE sestevajte.",
            "Preostanek faze = skupni cas minus neposredno gnezdene merjene podfaze.",
            "Preostanek NI cisti CPU cas: vkljucuje vse nemerjene podklice, cakanje in rezijo.",
            "Noben izracun ni preskocen; funkcije se izvedejo enkrat z istimi argumenti.",
            "Prvi dinamicni kandidat lahko vkljucuje prevajanje Numba.",
            "Nezabelezena faza pomeni, da ni bila zajeta/klicana, ne da je njen strosek nic.",
            "",
        ]
        for model in sorted({key[0] for key in candidate_keys}):
            lines.append(f"Kandidati {model}: {sum(key[0] == model for key in candidate_keys)}")
        module = sys.modules.get("Dynamic")
        if module is not None:
            lines.append("Numba uvoz: " + ("na voljo" if getattr(module, "njit", None) is not None else "ni na voljo"))
        lines.extend(["", "Model | Faza | Klici | Skupaj [s] | Preostanek [s] | Povprecje [s/klic] | Napake"])
        for (model, label), (calls, total, exclusive, errors) in sorted(self.rows.items()):
            lines.append(f"{model} | {label} | {calls} | {total:.6f} | {exclusive:.6f} | {total / calls:.6f} | {errors}")
        root_total = sum(v[1] for (_, label), v in self.rows.items()
                         if label in ("Simulacija skupaj", "Ovrednotenje skupaj"))
        lines.extend(["", f"Simulacije in ovrednotenja skupaj: {root_total:.6f} s",
                      f"Ostalo zunaj teh dveh faz: {max(0.0, elapsed - root_total):.6f} s",
                      "Ostalo vkljucuje izbor/rangiranje, dodatne financne razclenitve, diagnostiko, UI in pripravo posnetka."])
        return "\n".join(lines)


def run_investment_simulation_fast(simulation_args, scenario_key, se_scale_factor=None, battery_scale_factor=1.0):
    """
    Hitri zagon za priporočilni modul.
    Izračuna samo izbrani scenarij in njegovo omrežninsko tabelo, brez Excel exportov,
    brez ostalih scenarijev in brez občutljivostne analize.
    """
    contract = simulation_args.get("energy_contract")
    if not isinstance(contract, EnergyContract):
        raise TypeError("simulation_args['energy_contract'] mora biti EnergyContract.")
    effective_battery_capacity = max(
        0.0,
        simulation_args["velikost_baterije"] * battery_scale_factor,
    )

    effective_battery_power = max(
        0.0,
        simulation_args["moc_baterije"] * battery_scale_factor,
    )

    if se_scale_factor is None:
        se_scale_factor = float(
            simulation_args.get("target_se_scale_factor", 1.0)
        )

    existing_bhee_kw_runtime = float(simulation_args.get("existing_bhee_power_kw", 0.0) or 0.0)
    existing_bhee_kwh_runtime = float(simulation_args.get("existing_bhee_capacity_kwh", 0.0) or 0.0)
    only_existing_bhee = (
        effective_battery_power <= existing_bhee_kw_runtime + 1e-9
        and effective_battery_capacity <= existing_bhee_kwh_runtime + 1e-9
        and existing_bhee_kw_runtime > 0.0
        and existing_bhee_kwh_runtime > 0.0
    )
    Constants.BHEE_ACTIVE_FROM = (
        simulation_args.get("existing_bhee_active_from_ts") if only_existing_bhee else None
    )
    if only_existing_bhee and simulation_args.get("existing_bhee_apply_initial_soc_on_activation", False):
        soc_min = float(simulation_args.get("existing_bhee_soc_min_pct", 10.0))
        soc_max = float(simulation_args.get("existing_bhee_soc_max_pct", 90.0))
        soc_initial = float(simulation_args.get("existing_bhee_soc_initial_pct", 50.0))
        Constants.BHEE_INITIAL_USABLE_FRACTION = float(
            np.clip((soc_initial - soc_min) / max(soc_max - soc_min, 1e-9), 0.0, 1.0)
        )
    else:
        Constants.BHEE_INITIAL_USABLE_FRACTION = 0.0
    Constants.EV_CHARGER_COUNT = max(1, int(simulation_args.get("ev_charger_count", 1)))
    with heat_pump_profile_context(simulation_args.get("heat_pump_profile_path")):
        return main_investment_candidate(
            scenario_key,
            simulation_args["user_csv_path"],
            simulation_args["SE_csv_path"],
            simulation_args["data_type"],
            simulation_args["user_group"],
            simulation_args["ken_user_group"],
            simulation_args["ken_ove_spte_group"],
            simulation_args["ken_ove_spte_znizani"],
            simulation_args["heat_pump_power"],
            simulation_args["ev_annual_km"],
            simulation_args["velikost_se"],
            effective_battery_capacity,
            effective_battery_power,
            simulation_args["grid_to_HEE"],
            simulation_args["hybrid_peak_sh"],
            simulation_args["peak_shaving_power"],
            simulation_args["prikljucna_moc"],
            simulation_args["data_scale"],
            simulation_args["cb_1_power"],
            simulation_args["cb_2_power"],
            simulation_args["cb_3_power"],
            simulation_args["cb_4_power"],
            simulation_args["cb_5_power"],
            simulation_args["cb_1_power_HSE"],
            simulation_args["cb_2_power_HSE"],
            simulation_args["cb_3_power_HSE"],
            simulation_args["cb_4_power_HSE"],
            simulation_args["cb_5_power_HSE"],
            simulation_args["cb_1_power_Dyn"],
            simulation_args["cb_2_power_Dyn"],
            simulation_args["cb_3_power_Dyn"],
            simulation_args["cb_4_power_Dyn"],
            simulation_args["cb_5_power_Dyn"],
            simulation_args["cb_1_power_Fix"],
            simulation_args["cb_2_power_Fix"],
            simulation_args["cb_3_power_Fix"],
            simulation_args["cb_4_power_Fix"],
            simulation_args["cb_5_power_Fix"],
            simulation_args["manual_base_powers"],
            simulation_args["manual_hse_powers"],
            simulation_args["manual_dyn_powers"],
            simulation_args["manual_fix_powers"],
            simulation_args["visoka_T_cena"],
            simulation_args["mala_T_cena"],
            simulation_args["hse_nakup_cena"],
            simulation_args["hse_odkup_cena"],
            simulation_args["fixed_nakup_cena"],
            simulation_args["fixed_odkup_cena"],
            simulation_args["enotna_T_cena"],
            simulation_args["flex_fee_cena"],
            simulation_args["omejitve_oddaje"],
            simulation_args["omejitve_prevzema"],
            energy_contract=contract,
            reconstruct_gross_consumption=simulation_args.get("reconstruct_gross_consumption", False),
            se_scale_factor=se_scale_factor,
            scenario_baseline_csv_path=simulation_args.get("scenario_baseline_csv_path"),
            imported_ev_profile=simulation_args.get("imported_ev_profile"),
        )


def build_sensitivity_uvozna_excel(simulation_args, base_simulation, analysis_label, history_path):
    base_values = build_uvozna_tabela_values_from_tables(
        base_simulation["tables"],
        base_simulation["dynamic_extra_values"],
    )
    sensitivity_percent = float(simulation_args["sensitivity_percent"])
    sensitivity_factor = sensitivity_percent / 100.0
    minus_factor = max(0.0, 1.0 - sensitivity_factor)
    plus_factor = 1.0 + sensitivity_factor

    base_se_factor = float(
        simulation_args.get("target_se_scale_factor", 1.0)
    )

    combined_minus = run_energy_simulation(
        simulation_args,
        se_scale_factor=base_se_factor * minus_factor,
        battery_scale_factor=minus_factor,
    )
    combined_plus = run_energy_simulation(
        simulation_args,
        se_scale_factor=base_se_factor * plus_factor,
        battery_scale_factor=plus_factor,
    )

    variant_groups = [
        {
            "columns": [
                {
                    "label": f"SE in BHEE -{sensitivity_percent:g}%",
                    "values": build_uvozna_tabela_values_from_tables(
                        combined_minus["tables"],
                        combined_minus["dynamic_extra_values"],
                    ),
                },
                {"label": "Osnovno", "values": base_values},
                {
                    "label": f"SE in BHEE +{sensitivity_percent:g}%",
                    "values": build_uvozna_tabela_values_from_tables(
                        combined_plus["tables"],
                        combined_plus["dynamic_extra_values"],
                    ),
                },
            ],
        },
    ]

    return export_uvozna_tabela_variant_columns_history(
        variant_groups,
        analysis_label=analysis_label,
        history_path=history_path,
    )

INVESTMENT_DEFAULTS = {
    "pv_price_per_kw": 900.0,
    # Koherenten razrez investicije, kalibriran na podrobni list "Investicija"
    # v modelu Talum (primer približno 62 kW / 125 kWh).
    "bhee_fixed_cost_eur": 15000.0,
    "bhee_price_per_kw": 280.0,
    "bhee_price_per_kwh": 160.0,
    "pv_maintenance_percent": 2.0,
    "bhee_maintenance_percent": 2.0,
    # Iz Excel modela Talum: dodatni variabilni O&M glede na letni pretok
    # energije skozi novo BHEE. To ni degradacija in se zato ne šteje dvojno.
    "bhee_variable_maintenance_per_kwh": 0.01,
    "annual_rent_eur": 0.0,
    "battery_full_cycles": 6000.0,
    "pv_lifetime_years": 25.0,
    "bhee_lifetime_years": 15.0,
    "discount_rate_percent": 7.0,
    "project_horizon_years": 15.0,
    "replacement_cost_percent": 100.0,
}

SUBSIDY_PROGRAM_DEFAULTS = {
    "SE + BHEE": {
        "subsidy_se_per_kw": 180.0,
        "subsidy_bhee_per_kwh": 225.0,
        "subsidy_max_percent": 45.0,
        "de_minimis_remaining": 300000.0,
        # Omejitve so prevzete iz priloženega Excel kalkulatorja.
        # Pred dejansko prijavo je treba preveriti aktualni javni poziv.
        "max_subsidized_se_kw": 1000.0,
        "min_bhee_kwh_per_se_kw": 0.5,
        "max_bhee_kwh_per_inverter_kw": 2.0,
    },
    "Samostojni baterijski sistem": {
        "subsidy_se_per_kw": 0.0,
        "subsidy_bhee_per_kwh": 225.0,
        "subsidy_max_percent": 45.0,
        "de_minimis_remaining": 300000.0,
        "max_subsidized_se_kw": 0.0,
        "min_bhee_kwh_per_se_kw": 0.0,
        "max_bhee_kwh_per_inverter_kw": 0.0,
    },
}


def _format_investment_input_number(value):
    number = float(value)

    if abs(number) >= 1000:
        return _format_slo_integer(number)

    return _format_slo_decimal(number)


def _set_investment_input_state(key, value):
    value = float(value)

    st.session_state[f"{key}_value"] = value
    st.session_state[f"{key}_raw"] = _format_investment_input_number(value)


def normalize_investment_number_widget(raw_key, value_key, min_value, max_value):
    previous_value = st.session_state.get(value_key, min_value)

    value = parse_slo_number_input(
        st.session_state.get(raw_key, ""),
        default=previous_value,
    )

    value = max(float(min_value), value)

    if max_value is not None:
        value = min(float(max_value), value)

    st.session_state[value_key] = value
    st.session_state[raw_key] = _format_investment_input_number(value)


def investment_number_input(label, key, default_value, min_value=0.0, max_value=None):
    raw_key = f"{key}_raw"
    value_key = f"{key}_value"

    if value_key not in st.session_state:
        _set_investment_input_state(key, default_value)

    st.text_input(
        label,
        key=raw_key,
        on_change=normalize_investment_number_widget,
        args=(raw_key, value_key, min_value, max_value),
    )

    return float(st.session_state[value_key])


def apply_subsidy_program_defaults():
    program = st.session_state.get("inv_subsidy_program", "SE + BHEE")

    defaults = SUBSIDY_PROGRAM_DEFAULTS.get(
        program,
        SUBSIDY_PROGRAM_DEFAULTS["SE + BHEE"],
    )

    _set_investment_input_state(
        "inv_subsidy_se_per_kw",
        defaults["subsidy_se_per_kw"],
    )
    _set_investment_input_state(
        "inv_subsidy_bhee_per_kwh",
        defaults["subsidy_bhee_per_kwh"],
    )
    _set_investment_input_state(
        "inv_subsidy_max_percent",
        defaults["subsidy_max_percent"],
    )
    _set_investment_input_state(
        "inv_de_minimis_remaining",
        defaults["de_minimis_remaining"],
    )

    st.session_state["inv_subsidy_defaults_program"] = program


def ensure_subsidy_program_defaults():
    program = st.session_state.get("inv_subsidy_program", "SE + BHEE")

    fields_missing = any(
        f"{key}_value" not in st.session_state
        for key in [
            "inv_subsidy_se_per_kw",
            "inv_subsidy_bhee_per_kwh",
            "inv_subsidy_max_percent",
            "inv_de_minimis_remaining",
        ]
    )

    program_changed = (
        st.session_state.get("inv_subsidy_defaults_program") != program
    )

    if fields_missing or program_changed:
        apply_subsidy_program_defaults()

BHEE_OPTIMIZATION_OBJECTIVES = {
    "Najboljša ekonomska rešitev": "npv",
    "Najhitrejše vračilo med smiselnimi rešitvami": "payback",
}


def _round_up_to_step(value, step=5.0):
    step = max(1.0, float(step))
    return math.ceil(max(0.0, float(value)) / step) * step


def calculate_default_minimum_bhee_power_kw(
    connection_power_kw,
    step_kw=5.0,
):
    """
    Praktična spodnja meja za priporočilo, ne tehnična omejitev.

    - najmanj 10 kW,
    - uporabi se tudi 10 % priključne moči,
    - samodejni prag je omejen na največ 100 kW, da pri zelo velikih
      objektih ne izločimo vseh manjših, potencialno smiselnih rešitev.

    Uporabnik lahko prag v vmesniku spremeni, ker univerzalna spodnja meja ne
    obstaja.
    """
    connection_power = max(0.0, _to_number(connection_power_kw))
    absolute_floor = 10.0
    relative_floor = min(0.10 * connection_power, 100.0)
    return _round_up_to_step(max(absolute_floor, relative_floor), step_kw)


def _investment_sort_columns(result_df):
    """Baterijo razvrščamo po njenem dodatnem učinku znotraj istega modela."""
    return {
        "npv": "NPV BHEE (€)" if "NPV BHEE (€)" in result_df.columns else "NPV (€)",
        "simple_payback": "Vračilna doba BHEE (let)" if "Vračilna doba BHEE (let)" in result_df.columns else "Vračilna doba (let)",
        "discounted_payback": "Diskontirana vračilna doba BHEE (let)" if "Diskontirana vračilna doba BHEE (let)" in result_df.columns else "Diskontirana vračilna doba (let)",
        "annual_saving": "Operativni letni prihranek BHEE (€)" if "Operativni letni prihranek BHEE (€)" in result_df.columns else "Letni prihranek (€)",
        "annual_effect": "Neto letni učinek BHEE z investicijo (€)" if "Neto letni učinek BHEE z investicijo (€)" in result_df.columns else "Letni neto učinek z investicijo (€)",
        "investment": (
            "Dodatna neto investicija zaradi BHEE (€)"
            if "Dodatna neto investicija zaradi BHEE (€)" in result_df.columns
            else ("Neto investicija BHEE (€)" if "Neto investicija BHEE (€)" in result_df.columns else "Neto investicija (€)")
        ),
    }

def economically_eligible_candidate_mask(df, min_additional_power_kw=0.0):
    """
    Ekonomsko upravičena BHEE mora hkrati:
    - biti nenicelna in nad praktično spodnjo mejo,
    - znotraj izbranega modela dejansko zmanjšati strošek zaradi BHEE,
    - imeti pozitiven skupni letni prihranek glede na trenutno stanje,
    - imeti pozitiven letni učinek tudi po ekvivalentnem strošku kapitala,
    - imeti pozitiven NPV,
    - doseči diskontirano vračilo znotraj projektnega obdobja.

    Tako se izognemo priporočilu zelo majhne baterije samo zato, ker ima kratko
    enostavno vračilno dobo, in se izognemo prikazu 0/0 kot "priporočene
    velikosti".
    """
    result_df = df.copy()
    columns = _investment_sort_columns(result_df)

    add_power = pd.to_numeric(
        result_df.get("Dodatna BHEE moč (kW)", 0.0), errors="coerce"
    ).fillna(0.0)
    add_capacity = pd.to_numeric(
        result_df.get("Dodatna BHEE kapaciteta (kWh)", 0.0), errors="coerce"
    ).fillna(0.0)
    npv = pd.to_numeric(result_df.get(columns["npv"], 0.0), errors="coerce").fillna(float("-inf"))
    annual_saving = pd.to_numeric(
        result_df.get(columns["annual_saving"], 0.0), errors="coerce"
    ).fillna(float("-inf"))
    annual_effect = pd.to_numeric(
        result_df.get(columns["annual_effect"], 0.0), errors="coerce"
    ).fillna(float("-inf"))
    discounted_payback = pd.to_numeric(
        result_df.get(columns["discounted_payback"], float("nan")),
        errors="coerce",
    )
    if "Operativni letni prihranek BHEE (€)" in result_df.columns:
        battery_incremental_saving = pd.to_numeric(
            result_df["Operativni letni prihranek BHEE (€)"],
            errors="coerce",
        ).fillna(float("-inf"))
        battery_improves_selected_model = battery_incremental_saving > 1e-9
    else:
        battery_improves_selected_model = pd.Series(
            True, index=result_df.index, dtype=bool
        )

    practical_nonzero = (
        (add_power >= max(0.0, float(min_additional_power_kw)) - 1e-9)
        & (add_power > 1e-9)
        & (add_capacity > 1e-9)
    )
    return (
        practical_nonzero
        & battery_improves_selected_model
        & (annual_saving > 1e-9)
        & (annual_effect > 1e-9)
        & (npv > 1e-9)
        & discounted_payback.notna()
        & (discounted_payback > 0)
    )


def is_economically_eligible_candidate(row, min_additional_power_kw=0.0):
    if row is None:
        return False
    return bool(
        economically_eligible_candidate_mask(
            pd.DataFrame([row]),
            min_additional_power_kw=min_additional_power_kw,
        ).iloc[0]
    )


def rank_investment_results(
    df,
    objective="npv",
    min_additional_power_kw=0.0,
):
    """
    Razvrsti BHEE-kandidate po ekonomskem cilju.

    Oba cilja uporabljata isti filter ekonomske upravičenosti. Razlika je samo
    v vrstnem redu ekonomsko sprejemljivih rešitev:
    - ``npv``: največji skupni dolgoročni ekonomski učinek,
    - ``payback``: najkrajša diskontirana vračilna doba.

    Če nobena rešitev ne prestane filtra, se najvišje uvrsti najbližja
    praktična možnost, vendar je vmesnik ne označi kot priporočilo.
    Kandidat 0/0 ostane le primerjalna osnova.
    """
    result_df = df.copy()
    if result_df.empty:
        return result_df

    columns = _investment_sort_columns(result_df)
    result_df["_npv_sort"] = pd.to_numeric(
        result_df.get(columns["npv"], 0.0), errors="coerce"
    ).fillna(float("-inf"))
    result_df["_simple_payback_sort"] = pd.to_numeric(
        result_df.get(columns["simple_payback"], float("nan")), errors="coerce"
    )
    result_df["_discounted_payback_sort"] = pd.to_numeric(
        result_df.get(columns["discounted_payback"], float("nan")), errors="coerce"
    )
    result_df["_annual_saving_sort"] = pd.to_numeric(
        result_df.get(columns["annual_saving"], 0.0), errors="coerce"
    ).fillna(float("-inf"))
    result_df["_annual_effect_sort"] = pd.to_numeric(
        result_df.get(columns["annual_effect"], 0.0), errors="coerce"
    ).fillna(float("-inf"))
    result_df["_investment_sort"] = pd.to_numeric(
        result_df.get(columns["investment"], 0.0), errors="coerce"
    ).fillna(float("inf"))

    add_power = pd.to_numeric(
        result_df.get("Dodatna BHEE moč (kW)", 0.0), errors="coerce"
    ).fillna(0.0)
    add_capacity = pd.to_numeric(
        result_df.get("Dodatna BHEE kapaciteta (kWh)", 0.0), errors="coerce"
    ).fillna(0.0)
    result_df["_zero_candidate"] = (
        (add_power.abs() <= 1e-9) & (add_capacity.abs() <= 1e-9)
    )
    result_df["_practical_candidate"] = (
        (~result_df["_zero_candidate"])
        & (add_power >= max(0.0, float(min_additional_power_kw)) - 1e-9)
        & (add_capacity > 1e-9)
    )
    result_df["_economic_eligible"] = economically_eligible_candidate_mask(
        result_df,
        min_additional_power_kw=min_additional_power_kw,
    )
    result_df["_discounted_payback_filled"] = result_df[
        "_discounted_payback_sort"
    ].fillna(float("inf"))

    if objective == "payback":
        result_df = result_df.sort_values(
            by=[
                "_economic_eligible",
                "_practical_candidate",
                "_discounted_payback_filled",
                "_npv_sort",
                "_annual_effect_sort",
                "_investment_sort",
                "_zero_candidate",
            ],
            ascending=[False, False, True, False, False, True, True],
        ).reset_index(drop=True)
    else:
        result_df = result_df.sort_values(
            by=[
                "_economic_eligible",
                "_practical_candidate",
                "_npv_sort",
                "_annual_effect_sort",
                "_discounted_payback_filled",
                "_investment_sort",
                "_zero_candidate",
            ],
            ascending=[False, False, False, False, True, True, True],
        ).reset_index(drop=True)

    helper_columns = [
        "_npv_sort",
        "_simple_payback_sort",
        "_discounted_payback_sort",
        "_discounted_payback_filled",
        "_annual_saving_sort",
        "_annual_effect_sort",
        "_investment_sort",
        "_zero_candidate",
        "_practical_candidate",
        "_economic_eligible",
    ]
    return result_df.drop(columns=helper_columns, errors="ignore")


def rank_investment_results_by_payback(df):
    """Združljivost s starejšimi klici: privzeto razvrsti po največjem NPV."""
    return rank_investment_results(df, objective="npv", min_additional_power_kw=0.0)



def rebase_battery_only_results_to_scenario_baseline(
    result_df,
    project_se_kw,
    financial_inputs,
):
    """
    Dopolni rezultate z razčlenitvijo treh učinkov:

    1. sprememba modela/cenika brez nove BHEE glede na trenutno stanje,
    2. dodatni učinek same BHEE znotraj istega modela,
    3. skupni učinek predlagane rešitve glede na trenutno stanje.

    Velikost baterije se izbere po dodatnem učinku BHEE znotraj istega modela.
    Skupni učinek paketa glede na trenutno stanje se prikaže ločeno.
    """
    if result_df is None or result_df.empty:
        return result_df

    enriched = result_df.copy()
    add_power = pd.to_numeric(
        enriched.get("Dodatna BHEE moč (kW)", 0.0), errors="coerce"
    ).fillna(0.0)
    add_capacity = pd.to_numeric(
        enriched.get("Dodatna BHEE kapaciteta (kWh)", 0.0), errors="coerce"
    ).fillna(0.0)

    baseline_rows = enriched.loc[
        (add_power.abs() <= 1e-9) & (add_capacity.abs() <= 1e-9)
    ]
    if baseline_rows.empty:
        return enriched

    baseline_row = baseline_rows.iloc[0]
    scenario_baseline_network = _to_number(
        baseline_row.get("Omrežnina po investiciji (€)", 0.0)
    )
    scenario_baseline_energy = _to_number(
        baseline_row.get("Neto strošek energije po investiciji (€)", 0.0)
    )
    scenario_baseline_energy_network = _to_number(
        baseline_row.get(
            "Letni strošek energije + omrežnine po investiciji (€)",
            scenario_baseline_network + scenario_baseline_energy,
        )
    )
    scenario_baseline_operation = _to_number(
        baseline_row.get(
            "Letni strošek po investiciji brez amortizacije (€)",
            scenario_baseline_energy_network,
        )
    )

    # Ekonomika investicije uporablja optimizirano trenutno stanje kot pošteno
    # izhodišče. Današnji račun pred optimizacijo ostane ločeno prikazan.
    current_state_total = _to_number(
        baseline_row.get("Letni strošek po optimizaciji brez investicije (€)", baseline_row.get("Letni strošek pred investicijo (€)", 0.0))
    )
    actual_today_total = _to_number(
        baseline_row.get(
            "Letni strošek danes pred optimizacijo (€)",
            current_state_total,
        )
    )
    network_only_saving = _to_number(baseline_row.get(
        "Prihranek samo z optimizacijo dogovorjenih moči (€)", actual_today_total - current_state_total
    ))
    model_effect_vs_current = current_state_total - scenario_baseline_operation
    scenario_baseline_net_investment = _to_number(
        baseline_row.get("Neto investicija (€)", 0.0)
    )

    metrics_rows = []
    for _, row in enriched.iterrows():
        candidate_energy_network = _to_number(
            row.get("Letni strošek energije + omrežnine po investiciji (€)", 0.0)
        )
        candidate_operation = _to_number(
            row.get("Letni strošek po investiciji brez amortizacije (€)", 0.0)
        )

        # Samo dodatni učinek BHEE znotraj istega cenika/modela.
        battery_technical_saving = (
            scenario_baseline_energy_network - candidate_energy_network
        )
        battery_operating_saving = scenario_baseline_operation - candidate_operation

        # Pri skupnem programu subvencije se lahko z dodano BHEE spremeni tudi
        # razporeditev oziroma omejitev subvencije SE. Zato je prava začetna
        # investicija, ki jo pripišemo bateriji, razlika med celotno neto
        # investicijo kandidata in istim modelom/SE brez nove baterije.
        net_bhee_investment = max(
            0.0,
            _to_number(row.get("Neto investicija (€)", 0.0))
            - scenario_baseline_net_investment,
        )
        gross_bhee_investment = _to_number(
            row.get("Investicija BHEE (€)", 0.0)
        )
        effective_life = _to_number(
            row.get(
                "Ocenjena življenjska doba BHEE (let)",
                financial_inputs.get("bhee_lifetime_years", 15.0),
            )
        )

        battery_metrics = calculate_financial_metrics(
            net_initial_investment=net_bhee_investment,
            annual_cash_saving=battery_operating_saving,
            discount_rate_percent=_to_number(
                financial_inputs.get("discount_rate_percent", 7.0)
            ),
            project_horizon_years=_to_number(
                financial_inputs.get("project_horizon_years", 15.0)
            ),
            battery_replacement_cost=gross_bhee_investment,
            net_battery_investment=net_bhee_investment,
            effective_battery_life_years=(
                effective_life if net_bhee_investment > 1e-9 else None
            ),
            replacement_cost_percent=_to_number(
                financial_inputs.get("replacement_cost_percent", 100.0)
            ),
        )

        total_technical_saving = actual_today_total - candidate_energy_network
        total_operating_saving = actual_today_total - candidate_operation
        additional_solution_effect = current_state_total - candidate_operation

        metrics_rows.append(
            {
                "battery_technical_saving": battery_technical_saving,
                "battery_operating_saving": battery_operating_saving,
                "battery_metrics": battery_metrics,
                "incremental_net_bhee_investment": net_bhee_investment,
                "candidate_operation": candidate_operation,
                "total_technical_saving": total_technical_saving,
                "total_operating_saving": total_operating_saving,
                "additional_solution_effect": additional_solution_effect,
            }
        )

    enriched["Primerjalna osnova BHEE"] = (
        "Isti model in ista SE brez nove BHEE"
    )
    enriched["Letni strošek trenutnega stanja (€)"] = actual_today_total
    enriched["Letni strošek po optimizaciji brez investicije (€)"] = current_state_total
    enriched["Prihranek samo z optimizacijo dogovorjenih moči (€)"] = network_only_saving
    enriched["Letni strošek modela brez nove BHEE (€)"] = (
        scenario_baseline_operation
    )
    enriched["Učinek modela brez nove BHEE glede na trenutno stanje (€)"] = (
        model_effect_vs_current
    )
    enriched["Tehnični letni prihranek BHEE (€)"] = [
        item["battery_technical_saving"] for item in metrics_rows
    ]
    enriched["Operativni letni prihranek BHEE (€)"] = [
        item["battery_operating_saving"] for item in metrics_rows
    ]
    enriched["Dodatna neto investicija zaradi BHEE (€)"] = [
        item["incremental_net_bhee_investment"] for item in metrics_rows
    ]
    enriched["Vračilna doba BHEE (let)"] = [
        item["battery_metrics"].get("Enostavna vračilna doba (let)")
        for item in metrics_rows
    ]
    enriched["Diskontirana vračilna doba BHEE (let)"] = [
        item["battery_metrics"].get("Diskontirana vračilna doba (let)")
        for item in metrics_rows
    ]
    enriched["NPV BHEE (€)"] = [
        item["battery_metrics"].get("NPV (€)") for item in metrics_rows
    ]
    enriched["Neto letni učinek BHEE z investicijo (€)"] = [
        item["battery_operating_saving"]
        - _to_number(
            item["battery_metrics"].get(
                "Ekvivalentni letni strošek kapitala (€)", 0.0
            )
        )
        for item in metrics_rows
    ]

    # Jasna razčlenitev za prikaz stranki. Končna ekonomska merila ostanejo
    # generični stolpci Letni prihranek / NPV / vračilna doba, ki so že
    # izračunani glede na trenutno stanje.
    enriched["Letni učinek spremembe modela (€)"] = model_effect_vs_current
    enriched["Dodatni letni prihranek zaradi BHEE (€)"] = [
        item["battery_operating_saving"] for item in metrics_rows
    ]
    enriched["Dodatni učinek rešitve po optimizaciji omrežnine (€)"] = [
        item["additional_solution_effect"] for item in metrics_rows
    ]
    enriched["Skupni letni prihranek rešitve (€)"] = [
        item["total_operating_saving"] for item in metrics_rows
    ]
    enriched["Skupni tehnični letni prihranek rešitve (€)"] = [
        item["total_technical_saving"] for item in metrics_rows
    ]
    enriched["Letni strošek rešitve z BHEE (€)"] = [
        item["candidate_operation"] for item in metrics_rows
    ]

    return enriched


def build_investment_savings_breakdown_table(best_row):
    """
    Diagnostična tabela za investicijski modul.

    Namen:
    - pokaže, iz česa je sestavljen letni prihranek,
    - loči učinek energije/omrežnine od vzdrževanja, degradacije in amortizacije.
    """
    def value(col):
        return _to_number(best_row.get(col, 0.0))

    baseline_network = value("Omrežnina pred investicijo (€)")
    baseline_energy = value("Strošek energije pred investicijo (€)")
    baseline_grid_energy = value("Neto strošek omrežne energije pred investicijo (€)")
    baseline_ppa = value("Strošek PPA obstoječe SE pred investicijo (€)")
    if baseline_grid_energy == 0.0 and baseline_ppa == 0.0:
        baseline_grid_energy = baseline_energy
    baseline_total = value("Letni strošek pred investicijo (€)")

    after_network = value("Omrežnina po investiciji (€)")
    after_energy = value("Neto strošek energije po investiciji (€)")
    after_grid_energy = value("Neto strošek omrežne energije po investiciji (€)")
    after_ppa = value("Strošek PPA obstoječe SE po investiciji (€)")
    if after_grid_energy == 0.0 and after_ppa == 0.0:
        after_grid_energy = after_energy
    after_energy_network = value("Letni strošek energije + omrežnine po investiciji (€)")

    if after_energy_network == 0:
        after_energy_network = after_network + after_energy

    saving_before_extra = value("Prihranek pred vzdrževanjem in degradacijo (€)")
    if saving_before_extra == 0:
        saving_before_extra = baseline_total - after_energy_network

    pv_maintenance = value("Vzdrževanje SE (€)")
    bhee_maintenance_fixed = value("Fiksno vzdrževanje BHEE (€)")
    bhee_maintenance_variable = value("Variabilni strošek BHEE (€)")
    bhee_maintenance = value("Vzdrževanje BHEE (€)")
    if bhee_maintenance == 0:
        bhee_maintenance = (
            bhee_maintenance_fixed + bhee_maintenance_variable
        )
    degradation = value("Degradacija BHEE (€)")
    annual_rent = value("Najem / dodatni letni stroški (€)")

    operating_extra = value("Stroški vzdrževanja in degradacije (€)")
    if operating_extra == 0:
        operating_extra = pv_maintenance + bhee_maintenance + degradation + annual_rent

    annual_operation_cost = value("Letni strošek po investiciji brez amortizacije (€)")
    annual_saving = value("Letni prihranek (€)")
    annual_investment_cost = value("Letni strošek investicije (€)")
    annual_cost_with_investment = value("Letni strošek z investicijo (€)")
    annual_net_effect = value("Letni neto učinek z investicijo (€)")

    rows = [
        {
            "Postavka": "Omrežnina pred investicijo",
            "Znesek (€)": baseline_network,
            "Vpliv na prihranek (€)": "",
            "Opomba": "Del trenutnega letnega stroška.",
        },
        {
            "Postavka": "Neto omrežna energija pred investicijo",
            "Znesek (€)": baseline_grid_energy,
            "Vpliv na prihranek (€)": "",
            "Opomba": "Strošek A+ minus prihodek A- po izbranem pogodbenem obračunu.",
        },
        {
            "Postavka": "PPA obstoječe SE pred investicijo",
            "Znesek (€)": baseline_ppa,
            "Vpliv na prihranek (€)": "",
            "Opomba": "Plačilo tretjemu lastniku SE za proizvedeno energijo; 0 €, če PPA ni vključen.",
        },
        {
            "Postavka": "Energija skupaj pred investicijo",
            "Znesek (€)": baseline_energy,
            "Vpliv na prihranek (€)": "",
            "Opomba": "Neto omrežna energija + PPA obstoječe SE.",
        },
        {
            "Postavka": "SKUPAJ pred investicijo",
            "Znesek (€)": baseline_total,
            "Vpliv na prihranek (€)": "",
            "Opomba": "Primerjalna osnova.",
        },
        {
            "Postavka": "Omrežnina po investiciji",
            "Znesek (€)": after_network,
            "Vpliv na prihranek (€)": baseline_network - after_network,
            "Opomba": "Pozitivno pomeni nižjo omrežnino.",
        },
        {
            "Postavka": "Neto omrežna energija po investiciji",
            "Znesek (€)": after_grid_energy,
            "Vpliv na prihranek (€)": baseline_grid_energy - after_grid_energy,
            "Opomba": "Strošek A+ minus prihodek A- po izbranem pogodbenem obračunu.",
        },
        {
            "Postavka": "PPA obstoječe SE po investiciji",
            "Znesek (€)": after_ppa,
            "Vpliv na prihranek (€)": baseline_ppa - after_ppa,
            "Opomba": "PPA za obstoječo SE ostane ločen od nove/dodatne SE in od načina upravljanja BHEE.",
        },
        {
            "Postavka": "Energija skupaj po investiciji",
            "Znesek (€)": after_energy,
            "Vpliv na prihranek (€)": baseline_energy - after_energy,
            "Opomba": "Neto omrežna energija + PPA obstoječe SE.",
        },
        {
            "Postavka": "PRIHRANEK pred vzdrževanjem in degradacijo",
            "Znesek (€)": after_energy_network,
            "Vpliv na prihranek (€)": saving_before_extra,
            "Opomba": "Čisti učinek SE/BHEE na energijo in omrežnino.",
        },
        {
            "Postavka": "Vzdrževanje SE",
            "Znesek (€)": pv_maintenance,
            "Vpliv na prihranek (€)": -pv_maintenance,
            "Opomba": "Letni strošek vzdrževanja SE.",
        },
        {
            "Postavka": "Fiksno vzdrževanje BHEE",
            "Znesek (€)": bhee_maintenance_fixed,
            "Vpliv na prihranek (€)": -bhee_maintenance_fixed,
            "Opomba": "Letni delež investicije, namenjen vzdrževanju BHEE.",
        },
        {
            "Postavka": "Variabilni strošek BHEE",
            "Znesek (€)": bhee_maintenance_variable,
            "Vpliv na prihranek (€)": -bhee_maintenance_variable,
            "Opomba": "Letni pretok energije skozi novo BHEE × vneseni €/kWh.",
        },
        {
            "Postavka": "Vzdrževanje BHEE skupaj",
            "Znesek (€)": bhee_maintenance,
            "Vpliv na prihranek (€)": -bhee_maintenance,
            "Opomba": "Fiksni in variabilni strošek vzdrževanja baterije.",
        },
        {
            "Postavka": "Degradacija BHEE",
            "Znesek (€)": degradation,
            "Vpliv na prihranek (€)": -degradation,
            "Opomba": "Ocenjena letna obraba baterije glede na cikle.",
        },
        {
            "Postavka": "Najem / dodatni letni stroški",
            "Znesek (€)": annual_rent,
            "Vpliv na prihranek (€)": -annual_rent,
            "Opomba": "Dodatni letni stroški, če so vneseni.",
        },
        {
            "Postavka": "Stroški vzdrževanja in degradacije skupaj",
            "Znesek (€)": operating_extra,
            "Vpliv na prihranek (€)": -operating_extra,
            "Opomba": "To znižuje operativni prihranek.",
        },
        {
            "Postavka": "SKUPAJ po investiciji brez amortizacije",
            "Znesek (€)": annual_operation_cost,
            "Vpliv na prihranek (€)": "",
            "Opomba": (
                "Letni strošek po investiciji pred amortizacijo: "
                "omrežnina + neto energija + vzdrževanje + degradacija."
            ),
        },
        {
            "Postavka": "OPERATIVNI PRIHRANEK brez amortizacije",
            "Znesek (€)": "",
            "Vpliv na prihranek (€)": annual_saving,
            "Opomba": (
                "Letni strošek pred investicijo minus letni strošek po investiciji "
                "brez amortizacije."
            ),
        },
        {
            "Postavka": "Letni strošek investicije / amortizacija",
            "Znesek (€)": annual_investment_cost,
            "Vpliv na prihranek (€)": -annual_investment_cost,
            "Opomba": "Letni del neto investicije.",
        },
        {
            "Postavka": "SKUPAJ po investiciji z amortizacijo",
            "Znesek (€)": annual_cost_with_investment,
            "Vpliv na prihranek (€)": annual_net_effect,
            "Opomba": "Pozitivno pomeni, da je investicija letno boljša od trenutnega stanja.",
        },
    ]

    return pd.DataFrame(rows)


def prepare_investment_savings_breakdown_for_display(df):
    display_df = df.copy()

    for col in ["Znesek (€)", "Vpliv na prihranek (€)"]:
        display_df[col] = display_df[col].apply(
            lambda value: "" if value == "" else _format_optimization_number(value)
        )

    return display_df

def render_investment_recommendation_section(
    simulation_args,
    run_energy_simulation_func,
    display_web_table_func,
    profile_df,
    base_se_kw,
    battery_working_range,
    spot_price_reference_df,
    run_investment_simulation_func=None,
):
    """Primerjava modelov za znano rešitev ali skupno iskanje SE/BHEE/modela."""
    st.markdown("### 7. Primerjava rešitev")

    if run_investment_simulation_func is None:
        run_investment_simulation_func = run_investment_simulation_fast

    known_mode = bool(simulation_args.get("known_solution_mode", False))
    optimize_se = bool(simulation_args.get("optimize_se_requested", False))
    optimize_bhee = bool(simulation_args.get("optimize_bhee_requested", False))
    se_investment_mode = simulation_args.get("se_investment_mode")
    bhee_investment_mode = simulation_args.get("bhee_investment_mode")
    existing_se_kw = float(simulation_args.get("existing_se_kw", 0.0))
    existing_bhee_kw = float(simulation_args.get("existing_bhee_power_kw", 0.0))
    existing_bhee_kwh = float(simulation_args.get("existing_bhee_capacity_kwh", 0.0))
    fixed_bhee_selected = (
        bhee_investment_mode == BHEE_INVESTMENT_KNOWN
        or (known_mode and not optimize_bhee)
    )
    fixed_total_bhee_kw = (
        float(simulation_args.get("desired_bhee_power_kw", existing_bhee_kw))
        if fixed_bhee_selected
        else existing_bhee_kw
    )
    fixed_total_bhee_kwh = (
        float(simulation_args.get("desired_bhee_capacity_kwh", existing_bhee_kwh))
        if fixed_bhee_selected
        else existing_bhee_kwh
    )
    fixed_bhee_has_change = (
        abs(fixed_total_bhee_kw - existing_bhee_kw) > 1e-9
        or abs(fixed_total_bhee_kwh - existing_bhee_kwh) > 1e-9
    )
    reference_se_kw = float(simulation_args.get("reference_se_kw", 0.0))
    connection_power_kw = float(simulation_args.get("prikljucna_moc", 0.0))
    # Segment ni trenutno eksplicitno podan v simulation_args; privzeto gre za poslovnega odjemalca.
    # Ce bo kasneje dodan gospodinjski segment, ga lahko klicatelj poda z is_household=True.
    is_household = bool(simulation_args.get("is_household", False))

    with st.container(border=True):
        st.markdown("#### Finančne predpostavke")
        st.caption(
            "Investicija SE in baterije se samodejno izračuna po postavkah iz "
            "zavihka Investicija. Uporabniku ni treba vpisovati posameznih del."
        )

        fin1, fin2, fin3, fin4 = st.columns(4)
        with fin1:
            maintenance_percent = investment_number_input(
                "Vzdrževanje (% investicije/leto)",
                key="inv_maintenance_percent",
                default_value=2.0,
                min_value=0.0,
                max_value=100.0,
            )
            variable_bhee_cost = investment_number_input(
                "Strošek uporabe baterije (€/kWh pretoka)",
                key="inv_bhee_variable_maintenance_per_kwh",
                default_value=0.01,
                min_value=0.0,
            )
            annual_rent_eur = investment_number_input(
                "Najem in drugi stalni stroški (€/leto)",
                key="inv_annual_rent_eur",
                default_value=0.0,
                min_value=0.0,
            )

        with fin2:
            include_additional_network_cost = st.toggle(
                "Dodaten letni strošek omrežnine",
                value=False,
                key="inv_include_additional_network_cost",
            )
            additional_network_cost_eur = (
                investment_number_input(
                    "Dodatna omrežnina (€/leto)",
                    key="inv_additional_network_cost_eur",
                    default_value=0.0,
                    min_value=0.0,
                )
                if include_additional_network_cost
                else 0.0
            )
            simulation_deviation_factor = investment_number_input(
                "Faktor zanesljivosti simulacije (0–1)",
                key="inv_simulation_deviation_factor",
                default_value=0.9,
                min_value=0.0,
                max_value=1.0,
            )
            st.caption(
                "Faktor 0,9 konservativno zmanjša samo pozitivni simulirani prihranek."
            )

        with fin3:
            discount_rate_percent = investment_number_input(
                "Diskontna stopnja (%)",
                key="inv_discount_rate_percent",
                default_value=7.0,
                min_value=0.0,
                max_value=100.0,
            )
            project_horizon_years = investment_number_input(
                "Obdobje presoje (let)",
                key="inv_project_horizon_years",
                default_value=15.0,
                min_value=1.0,
            )
            battery_full_cycles = investment_number_input(
                "Življenjska doba baterije (polni cikli)",
                key="inv_battery_full_cycles",
                default_value=6000.0,
                min_value=1.0,
            )
            replacement_cost_percent = investment_number_input(
                "Strošek zamenjave baterije (% začetne cene)",
                key="inv_replacement_cost_percent",
                default_value=100.0,
                min_value=0.0,
                max_value=200.0,
            )

        with fin4:
            vat_rate_percent = investment_number_input(
                "Stopnja DDV (%)",
                key="inv_vat_rate_percent",
                default_value=22.0,
                min_value=0.0,
                max_value=100.0,
            )
            default_deductible = 0.0 if is_household else 100.0
            deductible_key = (
                "inv_deductible_vat_percent_household"
                if is_household
                else "inv_deductible_vat_percent_business"
            )
            deductible_vat_percent = investment_number_input(
                "Odbitni delež DDV (%)",
                key=deductible_key,
                default_value=default_deductible,
                min_value=0.0,
                max_value=100.0,
            )
            st.caption(
                "DDV se vedno izračuna in prikaže. V ekonomiko se vključi samo "
                "neodbitni del. Vse investicijske postavke se določijo samodejno."
            )
            commercial_margin_eur = 0.0

        include_subsidy = st.toggle(
            "Upoštevaj subvencije",
            value=True,
            key="inv_include_subsidy",
        )
        subsidy_program = "SE + BHEE"
        subsidy_se_per_kw = 0.0
        subsidy_bhee_per_kwh = 0.0
        subsidy_max_percent = 0.0
        de_minimis_remaining = 0.0
        if include_subsidy:
            expected_new_se = bool(
                simulation_args.get("project_se_kw", 0.0) > 0
                or simulation_args.get("optimize_se_requested", False)
            )
            preferred_subsidy_program = (
                "SE + BHEE" if expected_new_se else "Samostojni baterijski sistem"
            )
            if "inv_subsidy_program" not in st.session_state:
                st.session_state["inv_subsidy_program"] = preferred_subsidy_program
            subsidy_program = st.selectbox(
                "Program subvencije",
                ["SE + BHEE", "Samostojni baterijski sistem"],
                key="inv_subsidy_program",
            )
            ensure_subsidy_program_defaults()
            sub1, sub2, sub3, sub4 = st.columns(4)
            with sub1:
                subsidy_se_per_kw = investment_number_input(
                    "Subvencija SE (€/kW)",
                    key="inv_subsidy_se_per_kw",
                    default_value=SUBSIDY_PROGRAM_DEFAULTS[subsidy_program]["subsidy_se_per_kw"],
                    min_value=0.0,
                )
            with sub2:
                subsidy_bhee_per_kwh = investment_number_input(
                    "Subvencija BHEE (€/kWh)",
                    key="inv_subsidy_bhee_per_kwh",
                    default_value=SUBSIDY_PROGRAM_DEFAULTS[subsidy_program]["subsidy_bhee_per_kwh"],
                    min_value=0.0,
                )
            with sub3:
                subsidy_max_percent = investment_number_input(
                    "Največji delež subvencije (%)",
                    key="inv_subsidy_max_percent",
                    default_value=45.0,
                    min_value=0.0,
                    max_value=100.0,
                )
            with sub4:
                de_minimis_remaining = investment_number_input(
                    "Preostali de minimis limit (€)",
                    key="inv_de_minimis_remaining",
                    default_value=300000.0,
                    min_value=0.0,
                )

        financial_inputs = {
            "investment_model": "excel_automatic",
            "roof_type": simulation_args.get("roof_type", "Pločevinasta"),
            "include_pv_optimizers": simulation_args.get("include_pv_optimizers", True),
            "pv_contingency_percent": 5.0,
            "pv_general_cost_percent": 2.0,
            "vat_rate_percent": vat_rate_percent,
            "deductible_vat_percent": deductible_vat_percent,
            "commercial_margin_eur": commercial_margin_eur,
            "pv_maintenance_percent": maintenance_percent,
            "bhee_maintenance_percent": maintenance_percent,
            "bhee_variable_maintenance_per_kwh": variable_bhee_cost,
            # Če je obstoječa BHEE v user CSV zgodovinsko mirovala in jo zdaj
            # prvič aktiviramo v simuliranem režimu, je strošek uporabe/degradacije
            # realen operativni strošek tudi brez novega CAPEX-a.
            "apply_variable_bhee_cost_to_existing_operation": bool(
                existing_bhee_kw > 1e-9
                and existing_bhee_kwh > 1e-9
                and bhee_investment_mode == BHEE_INVESTMENT_NONE
                and not bool(simulation_args.get("reconstruct_existing_bhee", False))
            ),
            "annual_rent_eur": annual_rent_eur,
            "include_additional_network_cost": include_additional_network_cost,
            "additional_network_cost_eur": additional_network_cost_eur,
            "simulation_deviation_factor": simulation_deviation_factor,
            "battery_full_cycles": battery_full_cycles,
            "battery_working_range": battery_working_range,
            "pv_lifetime_years": 25.0,
            "bhee_lifetime_years": 15.0,
            "discount_rate_percent": discount_rate_percent,
            "project_horizon_years": project_horizon_years,
            "replacement_cost_percent": replacement_cost_percent,
            "include_subsidy": include_subsidy,
            "subsidy_program": subsidy_program,
            "subsidy_se_per_kw": subsidy_se_per_kw,
            "subsidy_bhee_per_kwh": subsidy_bhee_per_kwh,
            "subsidy_max_percent": subsidy_max_percent,
            "de_minimis_remaining": de_minimis_remaining,
            "max_subsidized_se_kw": 1000.0,
            "min_bhee_kwh_per_se_kw": 0.5,
            "max_bhee_kwh_per_inverter_kw": 2.0,
            # Stari parametri ostanejo 0; avtomatski model jih ne uporablja.
            "pv_price_per_kw": 0.0,
            "bhee_fixed_cost_eur": 0.0,
            "bhee_price_per_kw": 0.0,
            "bhee_price_per_kwh": 0.0,
        }

        scenario_specs = [
            ("fixed", "BHEE – zmanjšanje prevzema"),
            ("dynamic", "BHEE – dinamično upravljanje"),
        ]

        current_power_table = st.session_state.get("results", {}).get(
            "Omrežnina po trenutnem stanju"
        )
        if current_power_table is None:
            st.warning("Najprej zaženite energetsko simulacijo.")
            return
        baseline_cost = calculate_baseline_cost(
            profile_df,
            current_power_table,
            simulation_args,
            spot_price_reference=spot_price_reference_df,
        )

        timed_simulation_runner = run_investment_simulation_func
        timed_evaluation_runner = evaluate_candidate_solution
        phase_timer = None
        evaluation_cache = {}
        simulation_bundle_cache = {}
        network_tables_cache = {}

        def evaluation_key(model_key, project_se_kw, total_bhee_kw, total_bhee_kwh):
            return (
                model_key,
                round(float(project_se_kw), 6),
                round(float(total_bhee_kw), 6),
                round(float(total_bhee_kwh), 6),
            )

        def total_bhee_from_additional(additional_power_kw):
            additional = max(0.0, float(additional_power_kw))
            return (
                existing_bhee_kw + additional,
                existing_bhee_kwh + 2.0 * additional,
            )

        def candidate_available(model_key, project_se_kw, total_bhee_kw):
            total_se = existing_se_kw + project_se_kw
            if model_key == "hse" and total_se <= 1e-9:
                return False
            if (
                model_key == "fixed"
                and total_se <= 1e-9
                and total_bhee_kw > 1e-9
                and not simulation_args.get("grid_to_HEE", False)
                and not simulation_args.get("hybrid_peak_sh", False)
            ):
                return False
            return True

        def evaluate_point(model_key, project_se_kw, total_bhee_kw, total_bhee_kwh):
            if phase_timer is not None:
                phase_timer.model = str(model_key)
            key = evaluation_key(
                model_key, project_se_kw, total_bhee_kw, total_bhee_kwh
            )
            if key in evaluation_cache:
                return evaluation_cache[key]
            if not candidate_available(model_key, project_se_kw, total_bhee_kw):
                return None
            point = (
                float(project_se_kw), float(total_bhee_kw), float(total_bhee_kwh)
            )
            candidate_args, se_factor = make_battery_candidate_args(
                simulation_args, point
            )
            if existing_se_kw + project_se_kw > 0 and se_factor <= 0:
                raise ValueError(
                    "Za preverjanje SE manjka veljaven referenčni profil oziroma njegova moč."
                )
            bundle = timed_simulation_runner(
                candidate_args,
                model_key,
                se_scale_factor=se_factor,
                battery_scale_factor=1.0,
            )
            financial_inputs_local = dict(financial_inputs)
            financial_inputs_local["subsidy_reference_se_kw"] = max(0.0, project_se_kw)
            financial_inputs_local["subsidy_inverter_power_kw"] = max(0.0, project_se_kw)
            row = timed_evaluation_runner(
                simulation_bundle=bundle,
                scenario_key=model_key,
                baseline_cost=baseline_cost,
                profile_df=profile_df,
                simulation_args=candidate_args,
                point=point,
                financial_inputs=financial_inputs_local,
            )
            if isinstance(row, dict):
                network_tables_cache[key] = row.pop("_network_tables", None)
            evaluation_cache[key] = row
            simulation_bundle_cache[key] = bundle
            return row

        def add_battery_metrics(rows_df, project_se_kw):
            return rebase_battery_only_results_to_scenario_baseline(
                rows_df,
                project_se_kw=project_se_kw,
                financial_inputs=financial_inputs,
            )

        def _effect_text(value):
            amount = _to_number(value)
            if amount > 1e-9:
                return f"prihranek {_format_slo_decimal(amount)} €/leto"
            if amount < -1e-9:
                return f"dodatni strošek {_format_slo_decimal(abs(amount))} €/leto"
            return "brez pomembne spremembe"

        def package_status(row):
            annual = _to_number(
                row.get(
                    "Skupni letni prihranek rešitve (€)",
                    row.get("Skupni letni učinek glede na današnji račun (€)", row.get("Letni prihranek (€)", 0.0)),
                )
            )
            npv = _to_number(row.get("NPV (€)", 0.0))
            if annual > 0 and npv > 0:
                return "Se izplača"
            if annual > 0:
                return "Račun je nižji, investicija pa se ne povrne"
            if abs(annual) <= 1e-9 and abs(npv) <= 1e-9:
                return "Enako kot danes"
            return "Dražje od trenutnega stanja"

        def customer_explanation(row):
            annual = _to_number(
                row.get(
                    "Skupni letni prihranek rešitve (€)",
                    row.get("Skupni letni učinek glede na današnji račun (€)", row.get("Letni prihranek (€)", 0.0)),
                )
            )
            npv = _to_number(row.get("NPV (€)", 0.0))
            battery_effect = _to_number(
                row.get("Operativni letni prihranek BHEE (€)", 0.0)
            )
            if annual > 1e-9 and npv > 1e-9:
                return "Rešitev zniža letni strošek in se v izbranem obdobju povrne."
            if annual > 1e-9:
                return (
                    "Letni račun je nižji, vendar prihranek v izbranem obdobju "
                    "ne pokrije investicije in vseh stroškov."
                )
            if battery_effect > 1e-9:
                return (
                    "Baterija znotraj tega načina pomaga, vendar je celotna rešitev "
                    "še vedno dražja od današnjega stanja."
                )
            return "Celotna rešitev je pri teh vhodnih podatkih dražja od današnjega stanja."

        def _current_price_mode_label_base():
            contract = simulation_args["energy_contract"]
            if contract.contract_type == ContractType.SPOT:
                index_text = (
                    "SIPX hourly"
                    if contract.spot_index_resolution == SpotIndexResolution.HOURLY
                    else "15-min SPOT"
                )
                if contract.spot_import_adjustment_type == SpotAdjustmentType.RELATIVE:
                    buy_text = (
                        f"+ {_format_slo_decimal(contract.spot_import_markup_percent, 2)} %"
                    )
                else:
                    buy_text = (
                        f"+ {_format_slo_decimal(contract.spot_import_markup_eur_mwh)} €/MWh"
                    )
                if contract.spot_export_adjustment_type == SpotAdjustmentType.RELATIVE:
                    sell_text = (
                        f"- {_format_slo_decimal(contract.spot_export_discount_percent, 2)} %"
                    )
                else:
                    sell_text = (
                        f"- {_format_slo_decimal(contract.spot_export_discount_eur_mwh)} €/MWh"
                    )
                return f"{index_text} ({buy_text} A+ / {sell_text} A-)"
            if contract.contract_type == ContractType.FIXED:
                return f"FIX {_format_slo_decimal(contract.fixed_import_price_eur_mwh)} €/MWh"
            if contract.contract_type == ContractType.WEIGHTED_FIX_SPOT:
                return f"FIX/SPOT ({_format_slo_decimal(contract.fixed_import_share * 100.0)} % FIX)"
            if contract.contract_type == ContractType.VT_MT:
                return (f"VT {_format_slo_decimal(contract.vt_import_price_eur_mwh)} / "
                        f"MT {_format_slo_decimal(contract.mt_import_price_eur_mwh)} €/MWh")
            return "Profilni zakup + SPOT odstopanja"

        def _current_price_mode_label():
            contract = simulation_args.get("energy_contract")
            base = _current_price_mode_label_base()
            if contract.export_pricing_type != ExportPricingType.VT_MT:
                return base
            if contract.contract_type == ContractType.SPOT:
                base = base.split(" / ", 1)[0] + ")"
            return (f"{base}; oddaja VT {_format_slo_decimal(contract.vt_export_price_eur_mwh)} / "
                    f"MT {_format_slo_decimal(contract.mt_export_price_eur_mwh)} €/MWh")

        def result_comparison_table(model_rows):
            today_cost = _to_number(
                baseline_cost.get(
                    "Letni strošek danes pred optimizacijo (€)",
                    baseline_cost.get("Letni strošek pred investicijo (€)", 0.0),
                )
            )
            optimized_current_cost = _to_number(
                baseline_cost.get(
                    "Letni strošek po optimizaciji brez investicije (€)",
                    baseline_cost.get("Letni strošek pred investicijo (€)", 0.0),
                )
            )
            network_only_effect = today_cost - optimized_current_cost
            rows = [
                {
                    "Rešitev": f"Trenutno stanje – {_current_price_mode_label()}",
                    "SE": f"{_format_slo_decimal(existing_se_kw)} kW",
                    "BHEE": f"{_format_slo_decimal(existing_bhee_kw)} kW / {_format_slo_decimal(existing_bhee_kwh)} kWh",
                    "Ocenjeni letni strošek": f"{_format_slo_decimal(today_cost)} €",
                    "Razlika glede na danes": "izhodišče",
                    "Investicija po subvenciji": "0 €",
                    "Vračilo": "–",
                    "Ocena": "Trenutno stanje",
                    "Zakaj": "Današnji račun pri trenutno nastavljenih dogovorjenih močeh.",
                },
                {
                    "Rešitev": "Optimizacija dogovorjenih moči brez investicije",
                    "SE": f"{_format_slo_decimal(existing_se_kw)} kW",
                    "BHEE": f"{_format_slo_decimal(existing_bhee_kw)} kW / {_format_slo_decimal(existing_bhee_kwh)} kWh",
                    "Ocenjeni letni strošek": f"{_format_slo_decimal(optimized_current_cost)} €",
                    "Razlika glede na danes": _effect_text(network_only_effect),
                    "Investicija po subvenciji": "0 €",
                    "Vračilo": "takoj",
                    "Ocena": "Ukrep brez investicije",
                    "Zakaj": "Spremenijo se samo dogovorjene moči; energetski profil ostane enak.",
                },
            ]
            for model_label, row in model_rows:
                payback = row.get("Diskontirana vračilna doba (let)")
                payback_text = (
                    "Ni vračila"
                    if payback is None or pd.isna(payback)
                    else f"{_format_slo_decimal(payback, 1)} let"
                )
                annual_cost = _to_number(
                    row.get(
                        "Letni strošek po investiciji brez amortizacije (€)",
                        optimized_current_cost - _to_number(row.get("Letni prihranek (€)", 0.0)),
                    )
                )
                total_effect = today_cost - annual_cost
                rows.append({
                    "Rešitev": model_label,
                    "SE": f"{_format_slo_decimal(row.get('Skupna SE po investiciji (kW)', 0.0))} kW",
                    "BHEE": f"{_format_slo_decimal(row.get('Optimalna skupna BHEE moč (kW)', 0.0))} kW / {_format_slo_decimal(row.get('Optimalna skupna BHEE kapaciteta (kWh)', 0.0))} kWh",
                    "Ocenjeni letni strošek": f"{_format_slo_decimal(annual_cost)} €",
                    "Razlika glede na danes": _effect_text(total_effect),
                    "Investicija po subvenciji": f"{_format_slo_decimal(row.get('Neto investicija (€)', 0.0))} €",
                    "Vračilo": payback_text,
                    "Ocena": package_status(row),
                    "Zakaj": customer_explanation(row),
                })
            return pd.DataFrame(rows)

        def annual_effect_breakdown_table(model_rows):
            today_cost = _to_number(
                baseline_cost.get(
                    "Letni strošek danes pred optimizacijo (€)",
                    baseline_cost.get("Letni strošek pred investicijo (€)", 0.0),
                )
            )
            optimized_current_cost = _to_number(
                baseline_cost.get(
                    "Letni strošek po optimizaciji brez investicije (€)",
                    baseline_cost.get("Letni strošek pred investicijo (€)", 0.0),
                )
            )
            network_only = _to_number(baseline_cost["Prihranek samo z optimizacijo dogovorjenih moči (€)"])
            rows = []
            for model_label, row in model_rows:
                solution_cost = _to_number(
                    row.get("Letni strošek po investiciji brez amortizacije (€)", optimized_current_cost)
                )
                model_baseline = _to_number(row.get("Letni strošek modela brez nove BHEE (€)", optimized_current_cost))
                has_model_baseline = "Letni strošek modela brez nove BHEE (€)" in row
                battery_only = model_baseline - solution_cost if has_model_baseline else None
                model_change = optimized_current_cost - model_baseline if has_model_baseline else None
                total = today_cost - solution_cost
                rows.append({
                    "Rešitev": model_label,
                    "Optimizacija dogovorjenih moči brez investicije": _effect_text(network_only),
                    "Učinek modela in izbrane SE brez nove BHEE": _effect_text(model_change) if model_change is not None else "Ni ločene osnove",
                    "Dodatni učinek nove BHEE": _effect_text(battery_only) if battery_only is not None else "Ni ločene osnove",
                    "Skupni učinek glede na današnji račun": _effect_text(total),
                })
            return pd.DataFrame(rows)

        run_label = (
            "Primerjaj načine upravljanja"
            if known_mode
            else "Poišči velikost in primerjaj načine upravljanja"
        )

        # Iskalni parametri se pokažejo samo za tehnologije, izbrane za optimizacijo.
        # Fiksno znana tehnologija ostane med iskanjem druge tehnologije nespremenjena.
        if not known_mode:
            st.markdown("#### Območje iskanja")

            # Meji iskanja sta NAMERNO uporabniško nastavljivi. Priključna moč in
            # ocenjena letna poraba sta le osnova za predlagano začetno vrednost,
            # ne pa fizikalni oziroma programski hard limit.
            estimated_se_uncapped_kw = max(
                0.0,
                float(simulation_args.get("estimated_se_uncapped_kw", 0.0)),
            )
            suggested_max_additional_se_kw = max(
                0.0,
                connection_power_kw - existing_se_kw,
                estimated_se_uncapped_kw - existing_se_kw,
            )

            search1, search2, search3, search4 = st.columns(4)
            with search1:
                max_additional_se_kw = (
                    investment_number_input(
                        "Zgornja meja iskanja nove/dodatne SE (kW)",
                        key="joint_max_additional_se_kw",
                        default_value=suggested_max_additional_se_kw,
                        min_value=0.0,
                    )
                    if optimize_se else 0.0
                )
            with search2:
                se_step_kw = (
                    investment_number_input(
                        "Korak preverjanja SE (kW)",
                        key="joint_se_step_kw",
                        default_value=10.0,
                        min_value=5.0,
                    )
                    if optimize_se else 10.0
                )
            with search3:
                min_additional_bhee_kw = (
                    investment_number_input(
                        "Najmanjša dodatna moč BHEE (kW)",
                        key="joint_min_additional_bhee_kw_v2",
                        default_value=5.0,
                        min_value=5.0,
                    )
                    if optimize_bhee else 0.0
                )
            with search4:
                suggested_max_total_bhee_kw = max(
                    1.25 * connection_power_kw,
                    existing_bhee_kw + min_additional_bhee_kw,
                )
                max_total_bhee_kw = (
                    investment_number_input(
                        "Zgornja meja iskanja skupne BHEE moči (kW)",
                        key="joint_max_total_bhee_kw",
                        default_value=suggested_max_total_bhee_kw,
                        min_value=existing_bhee_kw + min_additional_bhee_kw,
                    )
                    if optimize_bhee else fixed_total_bhee_kw
                )

            if optimize_se or optimize_bhee:
                st.caption(
                    "Zgornji meji sta samo predlagani začetni vrednosti in ju lahko poljubno povečate. "
                    "Če najboljša rešitev konča na zgornjem robu območja, je smiselno mejo povečati in izračun ponoviti."
                )
            if optimize_bhee:
                st.caption(
                    "Vse baterije, ki jih program sam išče, so 2-urne. Program pri BHEE "
                    "ohranja obstoječo optimizacijsko logiko in korak 5 kW."
                )
            elif fixed_bhee_selected:
                st.caption(
                    "BHEE je fiksna na "
                    f"{_format_slo_decimal(fixed_total_bhee_kw)} kW / "
                    f"{_format_slo_decimal(fixed_total_bhee_kwh)} kWh; program je med iskanjem SE ne spreminja."
                )
        else:
            max_additional_se_kw = 0.0
            se_step_kw = 10.0
            min_additional_bhee_kw = 0.0
            max_total_bhee_kw = fixed_total_bhee_kw

        contract = simulation_args.get("energy_contract")
        if not isinstance(contract, EnergyContract):
            raise TypeError("simulation_args['energy_contract'] mora biti EnergyContract.")
        contract_profile = contract.contract_profile
        if contract_profile is None:
            contract_profile_hash = None
        else:
            profile_meta = "|".join(
                f"{column}:{contract_profile[column].dtype}"
                for column in contract_profile.columns
            )
            profile_bytes = pd.util.hash_pandas_object(
                contract_profile, index=True
            ).to_numpy().tobytes()
            contract_profile_hash = hashlib.sha256(
                profile_meta.encode("utf-8") + profile_bytes
            ).hexdigest()

        signature_payload = {
            "calculation_version": "bhee_diagnostics_grid_v11",
            "heat_pump_profile_type": simulation_args.get("heat_pump_profile_type", "Gospodinjstvo"),
            "heat_pump_profile_sha256": simulation_args.get("heat_pump_profile_sha256", ""),
            "imported_ev_hash": simulation_args.get("imported_ev_hash", ""),
            "financial_inputs": financial_inputs,
            "known_mode": known_mode,
            "se_investment_mode": se_investment_mode,
            "bhee_investment_mode": bhee_investment_mode,
            "optimize_se": optimize_se,
            "optimize_bhee": optimize_bhee,
            "project_se_kw": float(simulation_args.get("project_se_kw", 0.0)),
            "desired_bhee_power_kw": float(simulation_args.get("desired_bhee_power_kw", existing_bhee_kw)),
            "desired_bhee_capacity_kwh": float(simulation_args.get("desired_bhee_capacity_kwh", existing_bhee_kwh)),
            "existing_se_kw": float(existing_se_kw),
            "existing_bhee_kw": float(existing_bhee_kw),
            "existing_bhee_kwh": float(existing_bhee_kwh),
            "has_existing_se": bool(simulation_args.get("has_existing_se", existing_se_kw > 0)),
            "has_existing_bhee": bool(simulation_args.get("has_existing_bhee", existing_bhee_kw > 0 or existing_bhee_kwh > 0)),
            "existing_se_profile_source": simulation_args.get("existing_se_profile_source"),
            "existing_se_activation_date": simulation_args.get("existing_se_activation_date"),
            "existing_bhee_profile_source": simulation_args.get("existing_bhee_profile_source"),
            "existing_bhee_activation_date": simulation_args.get("existing_bhee_activation_date"),
            "existing_se_commercial_model": simulation_args.get("existing_se_commercial_model"),
            "existing_se_ppa_enabled": bool(simulation_args.get("existing_se_ppa_enabled", False)),
            "existing_se_ppa_price_eur_mwh": float(simulation_args.get("existing_se_ppa_price_eur_mwh", 0.0)),
            "existing_se_ppa_generation_kwh": float(simulation_args.get("existing_se_ppa_generation_kwh", 0.0)),
            "reconstruct_existing_bhee": bool(simulation_args.get("reconstruct_existing_bhee", False)),
            "scenario_baseline_signature": os.path.basename(
                simulation_args.get("scenario_baseline_csv_path") or ""
            ),
            "max_additional_se_kw": float(max_additional_se_kw),
            "se_step_kw": float(se_step_kw),
            "min_additional_bhee_kw": float(min_additional_bhee_kw),
            "max_total_bhee_kw": float(max_total_bhee_kw),
            "spot_surcharge_eur_mwh": simulation_args.get("spot_surcharge_eur_mwh"),
            "roof_type": simulation_args.get("roof_type"),
            "optimizers": simulation_args.get("include_pv_optimizers"),
            "contract_type": contract.contract_type.value,
            "fixed_import_price_eur_mwh": (
                contract.fixed_import_price_eur_mwh
            ),
            "fixed_export_price_eur_mwh": (
                contract.fixed_export_price_eur_mwh
            ),
            "vt_import_price_eur_mwh": contract.vt_import_price_eur_mwh,
            "mt_import_price_eur_mwh": contract.mt_import_price_eur_mwh,
            "fixed_import_share": contract.fixed_import_share,
            "fixed_export_share": contract.fixed_export_share,
            "spot_import_markup_eur_mwh": (
                contract.spot_import_markup_eur_mwh
            ),
            "spot_export_discount_eur_mwh": (
                contract.spot_export_discount_eur_mwh
            ),
            "spot_import_markup_percent": contract.spot_import_markup_percent,
            "spot_export_discount_percent": contract.spot_export_discount_percent,
            "spot_index_resolution": contract.spot_index_resolution.value,
            "spot_import_adjustment_type": contract.spot_import_adjustment_type.value,
            "spot_export_adjustment_type": contract.spot_export_adjustment_type.value,
            "export_pricing_type": contract.export_pricing_type.value,
            "vt_export_price_eur_mwh": contract.vt_export_price_eur_mwh,
            "mt_export_price_eur_mwh": contract.mt_export_price_eur_mwh,
            "negative_deviation_settlement": (
                contract.negative_deviation_settlement.value
            ),
            "negative_deviation_fixed_price_eur_mwh": (
                contract.negative_deviation_fixed_price_eur_mwh
            ),
            "curtailment_allowed": contract.curtailment_allowed,
            "contract_profile_hash": contract_profile_hash,
        }
        comparison_signature = hashlib.sha256(
            repr(signature_payload).encode("utf-8")
        ).hexdigest()
        old_signature = st.session_state.get("unified_model_signature")
        if old_signature and old_signature != comparison_signature:
            st.session_state.pop("unified_model_comparison", None)
            st.session_state.pop("unified_model_best_rows", None)
            st.session_state.pop("dynamic_arbitrage_diagnostics", None)
            st.session_state.pop("unified_search_boundary_messages", None)

        timing_enabled = st.checkbox(
            "Izmeri cas iskanja SE/BHEE",
            value=True,
            key="investment_timing_enabled",
            help="Neposredne meritve faz brez cProfile. Ne spreminjajo kandidatov ali formul. Po zagonu prenesite TXT porocilo.",
        )
        if st.button(run_label, key="run_unified_solution_comparison", use_container_width=True):
            st.session_state.pop("investment_timing_report", None)
            phase_timer = _InvestmentPhaseTimer() if timing_enabled else None
            if phase_timer is not None:
                timed_simulation_runner, timed_evaluation_runner = phase_timer.runners(
                    run_investment_simulation_func, evaluate_candidate_solution
                )
            loading_overlay = None
            try:
                all_best_rows = []
                loading_overlay = show_loading_overlay("Pripravljam primerjavo rešitev")
                total_models = max(1, len(scenario_specs))

                for model_index, (model_key, model_label) in enumerate(scenario_specs):
                    if known_mode:
                        project_se = float(simulation_args.get("project_se_kw", 0.0))
                        total_bhee_kw = float(simulation_args.get("desired_bhee_power_kw", existing_bhee_kw))
                        total_bhee_kwh = float(simulation_args.get("desired_bhee_capacity_kwh", existing_bhee_kwh))
                        candidate = evaluate_point(model_key, project_se, total_bhee_kw, total_bhee_kwh)
                        if candidate is None:
                            continue
                        baseline_row = evaluate_point(
                            model_key, project_se, existing_bhee_kw, existing_bhee_kwh
                        )
                        group = pd.DataFrame([baseline_row, candidate])
                        group = add_battery_metrics(group, project_se)
                        selected = group.iloc[-1]
                        all_best_rows.append((model_label, selected))
                    else:
                        if optimize_se:
                            se_values = list(
                                np.arange(0.0, max_additional_se_kw + 1e-9, max(5.0, se_step_kw))
                            )
                            if not se_values or abs(se_values[-1] - max_additional_se_kw) > 1e-9:
                                se_values.append(max_additional_se_kw)
                            estimated = max(
                                0.0,
                                float(simulation_args.get("annual_consumption_for_se_kwh", 0.0)) / 1200.0 - existing_se_kw,
                            )
                            if estimated <= max_additional_se_kw + 1e-9:
                                se_values.append(estimated)
                            se_values = sorted(set(round(max(0.0, x), 6) for x in se_values))
                        else:
                            se_values = [float(simulation_args.get("project_se_kw", 0.0))]

                        # NOVA mešana možnost: BHEE je vnaprej znana, optimizira se samo SE.
                        # Tu moramo vsako moč SE ovrednotiti neposredno z vneseno BHEE.
                        # Če bi SE najprej rangirali brez BHEE, bi lahko zgrešili optimum,
                        # ker fiksna baterija spremeni energetski in finančni učinek SE.
                        if optimize_se and fixed_bhee_selected and fixed_bhee_has_change and not optimize_bhee:
                            fixed_package_rows = []
                            for se_value in se_values:
                                candidate = evaluate_point(
                                    model_key,
                                    se_value,
                                    fixed_total_bhee_kw,
                                    fixed_total_bhee_kwh,
                                )
                                if candidate is not None:
                                    fixed_package_rows.append(candidate)

                            if not fixed_package_rows:
                                continue

                            fixed_package_df = pd.DataFrame(fixed_package_rows)
                            fixed_package_df["_package_npv"] = pd.to_numeric(
                                fixed_package_df["NPV (€)"], errors="coerce"
                            ).fillna(float("-inf"))
                            best_fixed_raw = fixed_package_df.sort_values(
                                "_package_npv", ascending=False
                            ).iloc[0]
                            best_fixed_se = _to_number(
                                best_fixed_raw.get("Projektna SE (kW)", 0.0)
                            )

                            # Baseline iste SE brez nove BHEE uporabimo samo za razčlenitev
                            # učinka BHEE; izbor SE je bil že narejen po celotnem paketu.
                            fixed_baseline = evaluate_point(
                                model_key,
                                best_fixed_se,
                                existing_bhee_kw,
                                existing_bhee_kwh,
                            )
                            if fixed_baseline is not None:
                                rebased = add_battery_metrics(
                                    pd.DataFrame([fixed_baseline, best_fixed_raw]),
                                    best_fixed_se,
                                )
                                best_fixed_row = rebased.iloc[-1]
                            else:
                                best_fixed_row = best_fixed_raw

                            all_best_rows.append((model_label, best_fixed_row))
                            update_loading_overlay(
                                loading_overlay,
                                f"Preverjam rešitev: {model_label}",
                            )
                            continue

                        # Obstoječa logika: pri optimizaciji BHEE se SE najprej grobo
                        # pregleda brez nove baterije, nato se BHEE natančneje preveri
                        # v najobetavnejših območjih. Ta veja ostaja nespremenjena.
                        # Prvi korak: model brez nove baterije za vse moči SE.
                        se_baselines = []
                        for se_value in se_values:
                            row = evaluate_point(
                                model_key, se_value, existing_bhee_kw, existing_bhee_kwh
                            )
                            if row is not None:
                                se_baselines.append(row)
                        if not se_baselines:
                            continue
                        baseline_df = pd.DataFrame(se_baselines)
                        baseline_df["_package_npv"] = pd.to_numeric(
                            baseline_df["NPV (€)"], errors="coerce"
                        ).fillna(float("-inf"))
                        # Check every successfully evaluated PV size, not only a shortlist.
                        selected_se = sorted(set(
                            float(value) for value in baseline_df["Projektna SE (kW)"]
                        ))
                        model_candidates = []
                        for se_value in selected_se:
                            rows = []
                            base_row = evaluate_point(
                                model_key, se_value, existing_bhee_kw, existing_bhee_kwh
                            )
                            if base_row is None:
                                continue
                            rows.append(base_row)

                            if optimize_bhee:
                                start_total = max(
                                    existing_bhee_kw + min_additional_bhee_kw,
                                    existing_bhee_kw,
                                )
                                power_values = list(
                                    np.arange(start_total, max_total_bhee_kw + 1e-9, 5.0)
                                )
                                if power_values and abs(power_values[-1] - max_total_bhee_kw) > 1e-9:
                                    power_values.append(max_total_bhee_kw)
                                for total_power in power_values:
                                    additional_power = max(0.0, total_power - existing_bhee_kw)
                                    total_capacity = existing_bhee_kwh + 2.0 * additional_power
                                    row = evaluate_point(
                                        model_key, se_value, total_power, total_capacity
                                    )
                                    if row is not None:
                                        rows.append(row)
                            elif fixed_bhee_selected and fixed_bhee_has_change:
                                fixed_row = evaluate_point(
                                    model_key,
                                    se_value,
                                    fixed_total_bhee_kw,
                                    fixed_total_bhee_kwh,
                                )
                                if fixed_row is not None:
                                    rows.append(fixed_row)

                            group = add_battery_metrics(pd.DataFrame(rows), se_value)
                            if optimize_bhee:
                                ranked = rank_investment_results(
                                    group,
                                    objective="npv",
                                    min_additional_power_kw=min_additional_bhee_kw,
                                )
                                # Compare complete package cash flows, including the same PV
                                # without a new battery. Never force a nonzero investment.
                                package_npv = pd.to_numeric(
                                    group["NPV (€)"], errors="coerce"
                                ).fillna(float("-inf"))
                                package_rank = group.assign(_selection_npv=package_npv)
                                chosen = package_rank.sort_values(
                                    ["_selection_npv", "Dodatna BHEE kapaciteta (kWh)"],
                                    ascending=[False, True], kind="stable",
                                ).iloc[0].drop(labels=["_selection_npv"])
                            elif fixed_bhee_selected and len(group) > 1:
                                # Pri znani BHEE izberemo točno vneseno baterijo. Prva vrstica
                                # ostane samo scenarijski baseline za pravilno razčlenitev učinka.
                                chosen = group.iloc[-1]
                            else:
                                chosen = group.iloc[0]
                            model_candidates.append(chosen)

                        if not model_candidates:
                            continue
                        model_df = pd.DataFrame(model_candidates)
                        model_df["_package_npv"] = pd.to_numeric(
                            model_df["NPV (€)"], errors="coerce"
                        ).fillna(float("-inf"))
                        best_model_row = model_df.sort_values(
                            "_package_npv", ascending=False
                        ).iloc[0]
                        all_best_rows.append((model_label, best_model_row))

                    update_loading_overlay(
                        loading_overlay,
                        f"Preverjam rešitev: {model_label}",
                    )

                if not all_best_rows:
                    st.warning("Za izbrane nastavitve ni bilo mogoče pripraviti primerjave.")
                    return

                comparison = result_comparison_table(all_best_rows)

                # Za dinamični model shranimo pregled dejansko uporabljenih BSP
                # cen in intervalnega učinka baterije. S tem se letni rezultat
                # lahko preveri po dnevih in po vseh 15-minutnih intervalih.
                dynamic_diagnostics = None
                for stored_label, stored_row in all_best_rows:
                    if stored_label != "BHEE – dinamično upravljanje":
                        continue
                    project_se_value = _to_number(
                        stored_row.get("Projektna SE (kW)", 0.0)
                    )
                    total_power_value = _to_number(
                        stored_row.get("Optimalna skupna BHEE moč (kW)", 0.0)
                    )
                    total_capacity_value = _to_number(
                        stored_row.get("Optimalna skupna BHEE kapaciteta (kWh)", 0.0)
                    )
                    candidate_bundle = simulation_bundle_cache.get(
                        evaluation_key(
                            "dynamic", project_se_value,
                            total_power_value, total_capacity_value,
                        )
                    )

                    # Če obstoječa BHEE v zgodovinskem user CSV ni obratovala in
                    # ne dodajamo nove BHEE, mora biti strokovna kontrola
                    # "Dynamic brez BHEE" proti "ista obstoječa BHEE v Dynamic".
                    # Prejšnja verzija je primerjala 324/723 proti isti 324/723
                    # in zato vedno dobila 0 €.
                    diagnostic_base_kw, diagnostic_base_kwh = (
                        choose_dynamic_diagnostic_battery_baseline(
                            existing_bhee_kw,
                            existing_bhee_kwh,
                            no_new_bhee=(bhee_investment_mode == BHEE_INVESTMENT_NONE),
                            reconstruct_existing_bhee=bool(
                                simulation_args.get("reconstruct_existing_bhee", False)
                            ),
                        )
                    )
                    diagnostic_baseline_row = evaluate_point(
                        "dynamic",
                        project_se_value,
                        diagnostic_base_kw,
                        diagnostic_base_kwh,
                    )
                    baseline_bundle = simulation_bundle_cache.get(
                        evaluation_key(
                            "dynamic", project_se_value,
                            diagnostic_base_kw, diagnostic_base_kwh,
                        )
                    )
                    if (
                        candidate_bundle is not None
                        and baseline_bundle is not None
                        and diagnostic_baseline_row is not None
                    ):
                        dynamic_diagnostics = build_dynamic_arbitrage_diagnostics(
                            baseline_bundle.get("dynamic_data"),
                            candidate_bundle.get("dynamic_data"),
                            simulation_args,
                            stored_row,
                            baseline_result_row=diagnostic_baseline_row,
                        )
                    break

                boundary_messages = []
                if optimize_se and max_additional_se_kw > 0:
                    if any(
                        _to_number(row.get("Projektna SE (kW)", 0.0))
                        >= float(max_additional_se_kw) - 1e-6
                        for _, row in all_best_rows
                    ):
                        boundary_messages.append(
                            "Najboljša preverjena SE je dosegla zgornjo mejo iskanja. "
                            "Povečajte zgornjo mejo SE in izračun ponovite, če želite preveriti, ali je optimum še višje."
                        )
                if optimize_bhee and max_total_bhee_kw > 0:
                    if any(
                        _to_number(row.get("Optimalna skupna BHEE moč (kW)", 0.0))
                        >= float(max_total_bhee_kw) - 1e-6
                        for _, row in all_best_rows
                    ):
                        boundary_messages.append(
                            "Najboljša preverjena BHEE je dosegla zgornjo mejo iskanja. "
                            "Povečajte zgornjo mejo BHEE in izračun ponovite, če želite preveriti, ali je optimum še višje."
                        )

                st.session_state["unified_model_comparison"] = comparison
                st.session_state["unified_model_best_rows"] = [
                    (label, row.to_dict() if hasattr(row, "to_dict") else dict(row))
                    for label, row in all_best_rows
                ]
                st.session_state["unified_search_boundary_messages"] = boundary_messages
                if dynamic_diagnostics is not None:
                    st.session_state["dynamic_arbitrage_diagnostics"] = dynamic_diagnostics
                else:
                    st.session_state.pop("dynamic_arbitrage_diagnostics", None)
                st.session_state["unified_model_signature"] = comparison_signature
                # Aggregate only the already calculated selected candidate; never rerun it for export.
                report_energy = {}
                report_model_dfs = {}
                report_network_tables = {}
                for report_label, report_row in st.session_state["unified_model_best_rows"]:
                    report_model = report_row.get("Scenarij")
                    report_key = evaluation_key(
                        report_model,
                        report_row.get("Projektna SE (kW)", report_row.get("SE (kW)", 0.0)),
                        report_row.get("BHEE moč (kW)", 0.0),
                        report_row.get("BHEE kapaciteta (kWh)", 0.0),
                    )
                    report_bundle = simulation_bundle_cache.get(report_key, {})
                    report_df = report_bundle.get({"fixed": "fixed_data", "dynamic": "dynamic_data", "hse": "HSE_data"}.get(report_model))
                    report_network_tables[report_model] = network_tables_cache.get(report_key)
                    if isinstance(report_df, pd.DataFrame):
                        report_model_dfs[report_model] = report_df
                        report_energy[report_model] = {}
                        # Najvišja 15-min moč prevzema po investiciji (kWh/interval -> kW).
                        report_import = None
                        for report_import_col in ("Total Energija A+", "From Grid", "Simulacija Energija A+"):
                            if report_import_col in report_df.columns:
                                report_import = pd.to_numeric(report_df[report_import_col], errors="coerce")
                                break
                        if report_import is not None and report_import.notna().any():
                            report_energy[report_model]["peak_import_kw"] = float(report_import.max()) / float(Constants.casovni_korak_h)
                        for report_col in ("SE_scaled", "SE proizvodnja", "Charged from Grid", "Charged from Solar", "Discharged to Consumption", "Discharged to Grid", "Solar Used for Battery", "Grid Used for Battery", "Covered by Battery"):
                            if report_col in report_df.columns:
                                report_energy[report_model][report_col] = float(pd.to_numeric(report_df[report_col], errors="coerce").sum(min_count=1))
                report_current_energy = {}
                report_current_df = st.session_state.get("current_state_breakdown_df")
                if isinstance(report_current_df, pd.DataFrame):
                    for report_col in ("SE proizvodnja", "To Battery", "Covered by Battery"):
                        if report_col in report_current_df.columns:
                            report_current_energy[report_col] = float(pd.to_numeric(report_current_df[report_col], errors="coerce").sum(min_count=1))
                # Podatki za grafe in omrežninske tabele v Word analizi (brez novih simulacij).
                report_visuals = {}
                try:
                    report_step_h = float(Constants.casovni_korak_h)

                    def _report_times(frame):
                        for time_col in frame.columns:
                            if isinstance(time_col, str) and "asovna" in time_col and "zna" in time_col.lower():
                                return pd.to_datetime(frame[time_col], errors="coerce")
                        return None

                    def _report_series(frame, columns):
                        total = None
                        for column in columns:
                            if column in frame.columns:
                                values = pd.to_numeric(frame[column], errors="coerce").fillna(0.0).to_numpy()
                                total = values if total is None else total + values
                        return total

                    if isinstance(profile_df, pd.DataFrame) and "Energija A+" in profile_df.columns:
                        profile_times = _report_times(profile_df)
                        if profile_times is not None:
                            report_visuals["profile"] = {
                                "time": profile_times.to_numpy(),
                                "load_kw": pd.to_numeric(profile_df["Energija A+"], errors="coerce").fillna(0.0).to_numpy() / report_step_h,
                            }
                            primary_model_key = "dynamic" if "dynamic" in report_model_dfs else "fixed"
                            primary_df = report_model_dfs.get(primary_model_key)
                            if isinstance(primary_df, pd.DataFrame):
                                se_values = _report_series(primary_df, ("SE proizvodnja",)) if "SE proizvodnja" in primary_df.columns else _report_series(primary_df, ("SE_scaled",))
                                if se_values is not None and len(se_values) == len(profile_times):
                                    report_visuals["profile"]["se_kw"] = se_values / report_step_h

                    # Izmerjeni profil MM (neto moč A+ − A−) za BHEE prihranki – isti podatki kot graf v appu.
                    meter_payload = st.session_state.get("prepared_input_payload") or {}
                    meter_df = meter_payload.get("df_measured_original")
                    if isinstance(meter_df, pd.DataFrame) and {"Energija A+", "Energija A-"}.issubset(meter_df.columns):
                        meter_times = _report_times(meter_df)
                        if meter_times is not None:
                            meter_net = (
                                pd.to_numeric(meter_df["Energija A+"], errors="coerce").fillna(0.0)
                                - pd.to_numeric(meter_df["Energija A-"], errors="coerce").fillna(0.0)
                            ).to_numpy() / report_step_h
                            report_visuals["meter"] = {"time": meter_times.to_numpy(), "net_kw": meter_net}

                    battery_model_key = "dynamic" if "dynamic" in report_model_dfs else "fixed"
                    battery_df = report_model_dfs.get(battery_model_key)
                    if isinstance(battery_df, pd.DataFrame):
                        battery_times = _report_times(battery_df)
                        charge = _report_series(battery_df, ("Charged from Grid", "Charged from Solar"))
                        if charge is None:
                            charge = _report_series(battery_df, ("To Battery",))
                        discharge = _report_series(battery_df, ("Discharged to Consumption", "Discharged to Grid"))
                        if discharge is None:
                            discharge = _report_series(battery_df, ("Covered by Battery",))
                        if battery_times is None and isinstance(profile_df, pd.DataFrame) and len(profile_df) == len(battery_df):
                            battery_times = _report_times(profile_df)
                        if battery_times is not None and (charge is not None or discharge is not None):
                            report_visuals["battery"] = {
                                "model": battery_model_key,
                                "time": battery_times.to_numpy(),
                                "charge_kw": None if charge is None else charge / report_step_h,
                                "discharge_kw": None if discharge is None else discharge / report_step_h,
                            }

                    def _report_network(before_table, after_table):
                        if not isinstance(before_table, pd.DataFrame) or not isinstance(after_table, pd.DataFrame):
                            return None
                        result = {
                            "before_table": before_table.copy(),
                            "comparison": build_optimization_comparison_table(before_table, after_table),
                            "before_total": get_total_from_power_table(before_table, ["skupni", "stro"]),
                            "after_total": get_total_from_power_table(after_table, ["skupni", "stro"]),
                        }
                        try:
                            result["agreed"] = build_agreed_power_optimization_table(before_table, after_table)
                        except Exception:
                            result["agreed"] = None
                        return result

                    report_visuals["network"] = {}
                    current_network = _report_network(
                        baseline_cost.get("Omrežninska tabela danes pred optimizacijo"),
                        baseline_cost.get("Omrežninska tabela po optimizaciji brez investicije"),
                    )
                    if current_network:
                        report_visuals["network"]["current"] = current_network
                    for network_model, network_tables in report_network_tables.items():
                        if isinstance(network_tables, dict):
                            model_network = _report_network(network_tables.get("before"), network_tables.get("after"))
                            if model_network:
                                report_visuals["network"][network_model] = model_network
                except Exception as report_visual_error:
                    report_visuals["error"] = str(report_visual_error)

                # Reporting metadata only; no simulations or financial recalculation.
                report_profile_metadata = {}
                if isinstance(profile_df, pd.DataFrame) and "Časovna značka" in profile_df.columns:
                    report_times = pd.to_datetime(profile_df["Časovna značka"], errors="coerce").dropna()
                    if not report_times.empty:
                        report_interval_minutes = float(Constants.casovni_korak_h) * 60.0
                        report_starts = report_times - pd.Timedelta(minutes=report_interval_minutes)
                        report_last = report_times.max() - pd.Timedelta(microseconds=1)
                        report_profile_metadata = {
                            "years": ", ".join(str(year) for year in sorted(report_starts.dt.year.unique())),
                            "period": report_starts.min().strftime("%d. %m. %Y") + " - " + report_last.strftime("%d. %m. %Y"),
                            "interval_minutes": report_interval_minutes,
                        }
                        # Only use actually prepared additional-load series, not assumed zeros.
                        report_load_columns = ("Toplotna črpalka (kWh)", "EV polnjenje (kWh)")
                        if all(column in profile_df.columns for column in report_load_columns):
                            report_load_values = profile_df[list(report_load_columns)].apply(pd.to_numeric, errors="coerce")
                            report_years = sorted(report_starts.dt.year.unique())
                            if len(report_years) == 1 and report_load_values.notna().all().all():
                                report_year = int(report_years[0])
                                report_year_start = pd.Timestamp(year=report_year, month=1, day=1)
                                report_year_end = pd.Timestamp(year=report_year + 1, month=1, day=1)
                                report_expected = int((report_year_end - report_year_start) / pd.Timedelta(minutes=report_interval_minutes))
                                if report_starts.min() == report_year_start and report_times.max() == report_year_end and len(report_times) == report_expected and report_times.nunique() == report_expected:
                                    report_profile_metadata["additional_load_kwh"] = float(report_load_values.sum().sum())
                from copy import deepcopy
                from datetime import datetime
                st.session_state["customer_word_snapshot"] = deepcopy({
                    "metadata": {
                        "customer": simulation_args.get("report_customer_name"),
                        "meter": simulation_args.get("report_metering_point_id"),
                        "location": None,
                        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
                    },
                    "simulation_args": simulation_args,
                    "financial_inputs": financial_inputs,
                    "baseline": baseline_cost,
                    "profile_metadata": report_profile_metadata,
                    "visuals": report_visuals,
                    "energy": report_energy,
                    "current_energy": report_current_energy,
                    "current_peak_import_kw": (
                        float(pd.to_numeric(profile_df["Energija A+"], errors="coerce").max()) / float(Constants.casovni_korak_h)
                        if isinstance(profile_df, pd.DataFrame) and "Energija A+" in profile_df.columns
                        else None
                    ),
                    "annual_consumption_kwh": (
                        float(simulation_args.get("estimated_gross_consumption_kwh", 0.0) or 0.0)
                        or (
                            float(pd.to_numeric(profile_df["Energija A+"], errors="coerce").sum())
                            if isinstance(profile_df, pd.DataFrame) and "Energija A+" in profile_df.columns
                            else None
                        )
                    ),
                    "best_rows": st.session_state["unified_model_best_rows"],
                })
                st.session_state.pop("customer_word_bytes", None)
                st.session_state.pop("template_reports", None)
                st.session_state.pop("template_size_sensitivity", None)
                # Rezultat shranimo na disk (porocila/snapshoti), da lahko Word poročila
                # kasneje naredimo brez ponovne simulacije (porocila/naredi_porocila.py).
                try:
                    from porocila.report_template import save_snapshot
                    st.session_state["report_snapshot_path"] = str(
                        save_snapshot(st.session_state["customer_word_snapshot"])
                    )
                except Exception as snapshot_save_error:
                    st.session_state.pop("report_snapshot_path", None)
                    st.warning(f"Rezultata ni bilo mogoče shraniti na disk: {snapshot_save_error}")
            except Exception as error:
                st.error(f"Primerjave ni bilo mogoče izračunati: {error}")
            finally:
                if phase_timer is not None:
                    try:
                        st.session_state["investment_timing_report"] = phase_timer.report(
                            list(evaluation_cache), comparison_signature
                        )
                    except Exception as timing_error:
                        phase_timer.enabled = False
                        st.session_state["investment_timing_report"] = (
                            f"Napaka priprave diagnostike: {timing_error}"
                        )
                hide_loading_overlay(loading_overlay)

        timing_report = st.session_state.get("investment_timing_report")
        if timing_report:
            with st.expander("Merjenje casa zadnjega iskanja SE/BHEE", expanded=True):
                st.caption("Porocilo velja za zadnji merjeni zagon. Kumulativni casi se prekrivajo in se ne sestevajo.")
                st.download_button(
                    "Prenesi porocilo merjenja (TXT)",
                    data=timing_report.encode("utf-8-sig"),
                    file_name="merjenje_SE_BHEE.txt",
                    mime="text/plain",
                    key="download_investment_timing_report",
                )
                st.text(timing_report.split("NAJVECJI KUMULATIVNI CASI")[0])

        if "unified_model_comparison" in st.session_state:
            comparison = st.session_state["unified_model_comparison"]
            st.markdown("#### Primerjava načinov upravljanja")
            display_web_table_func(comparison)
            report_snapshot = st.session_state.get("customer_word_snapshot")
            if report_snapshot is not None:
                if st.session_state.get("report_snapshot_path"):
                    st.caption(
                        "Rezultat je shranjen: "
                        + os.path.basename(st.session_state["report_snapshot_path"])
                        + ". Word dokumente lahko kadarkoli narediš brez simulacije: "
                        "py porocila/naredi_porocila.py"
                    )
                # Izpolnjena Word analiza iz templatov (template_dokumenti/).
                # Polja brez podatkov ostanejo kot [POLJE] in so obarvana rdeče.
                st.markdown("#### Analiza za stranko (Word template)")
                # Občutljivost moči SE in BHEE (±% iz polja »Občutljivostna analiza«):
                # 4 dodatne simulacije za model z najvišjim NPV, samo na zahtevo.
                if st.button(
                    "Izračunaj občutljivost SE/BHEE (4 dodatne simulacije)",
                    key="run_template_size_sensitivity",
                ):
                    size_overlay = None
                    try:
                        size_pct = float(simulation_args.get("sensitivity_percent", 10.0) or 0.0) / 100.0
                        size_candidates = [
                            row for _, row in report_snapshot.get("best_rows", [])
                            if _to_number(row.get("Neto investicija (€)", 0.0)) > 1e-9
                        ]
                        if size_pct <= 0 or not size_candidates:
                            raise ValueError("Ni rešitve z investicijo ali je odstotek občutljivosti 0.")
                        size_base = max(size_candidates, key=lambda row: _to_number(row.get("NPV (€)", 0.0)))
                        size_model = str(size_base.get("Scenarij"))
                        size_se = _to_number(size_base.get("Projektna SE (kW)", 0.0))
                        size_kw = _to_number(size_base.get("BHEE moč (kW)", 0.0))
                        size_kwh = _to_number(size_base.get("BHEE kapaciteta (kWh)", 0.0))
                        size_overlay = show_loading_overlay("Računam občutljivost SE in BHEE")
                        size_result = {"model": size_model, "percent": size_pct * 100.0}
                        size_cases = (
                            ("se", "minus", (size_se * (1 - size_pct), size_kw, size_kwh)),
                            ("se", "plus", (size_se * (1 + size_pct), size_kw, size_kwh)),
                            ("bhee", "minus", (size_se, size_kw * (1 - size_pct), size_kwh * (1 - size_pct))),
                            ("bhee", "plus", (size_se, size_kw * (1 + size_pct), size_kwh * (1 + size_pct))),
                        )
                        for size_idx, (size_part, size_side, size_point) in enumerate(size_cases, start=1):
                            update_loading_overlay(
                                size_overlay,
                                f"Občutljivost SE/BHEE: simulacija {size_idx} od {len(size_cases)}",
                            )
                            size_row = evaluate_point(size_model, *size_point)
                            if size_row is None:
                                continue
                            size_result.setdefault(size_part, {})[size_side] = {
                                key: (None if size_row.get(key) is None or pd.isna(size_row.get(key)) else float(size_row.get(key)))
                                for key in ("NPV (€)", "IRR (%)", "Vračilna doba (let)")
                            }
                        st.session_state["template_size_sensitivity"] = size_result
                        try:
                            from porocila.report_template import save_snapshot
                            save_snapshot(
                                dict(report_snapshot, size_sensitivity=size_result),
                                st.session_state.get("report_snapshot_path"),
                            )
                        except Exception:
                            pass
                        st.session_state.pop("template_reports", None)
                        st.success("Občutljivost SE/BHEE je izračunana. Zdaj pripravi analizo.")
                    except Exception as size_error:
                        st.error(f"Občutljivosti SE/BHEE ni bilo mogoče izračunati: {size_error}")
                    finally:
                        if size_overlay is not None:
                            hide_loading_overlay(size_overlay)
                elif st.session_state.get("template_size_sensitivity"):
                    st.caption("Občutljivost SE/BHEE je izračunana in bo vključena v zahtevno analizo.")
                if st.button("Pripravi Word dokumente (analize, prihranki, ponudba)", key="prepare_template_reports"):
                    try:
                        from porocila.report_template import build_reports, save_snapshot
                        report_overrides = {}
                        report_full_snapshot = dict(
                            report_snapshot,
                            size_sensitivity=st.session_state.get("template_size_sensitivity"),
                            overrides={k: v for k, v in report_overrides.items() if v},
                        )
                        st.session_state["template_reports"] = build_reports(
                            report_full_snapshot,
                            overrides=report_overrides,
                        )
                        try:
                            save_snapshot(report_full_snapshot, st.session_state.get("report_snapshot_path"))
                        except Exception:
                            pass
                    except ImportError:
                        st.error(
                            "Za Word izvoz namestite python-docx v okolje aplikacije: "
                            r".\.venv\Scripts\python.exe -m pip install python-docx"
                        )
                    except Exception as report_error:
                        st.error(f"Analize ni bilo mogoče pripraviti: {report_error}")
                template_reports = st.session_state.get("template_reports")
                if template_reports:
                    report_name = (
                        str(report_snapshot.get("metadata", {}).get("customer") or "stranka").strip()
                        or "stranka"
                    )
                    for report_kind, report_title in (
                        ("zahtevna", "Zahtevna analiza"),
                        ("osnovna", "Osnovna analiza"),
                        ("prihranki", "BHEE prihranki"),
                        ("ponudba", "Ponudba za upravljanje BHEE"),
                    ):
                        if report_kind not in template_reports:
                            continue
                        report_bytes, report_missing = template_reports[report_kind]
                        st.download_button(
                            f"Prenesi: {report_title} (.docx)",
                            data=report_bytes,
                            file_name=f"{report_name} - {report_title}.docx",
                            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            key=f"download_template_report_{report_kind}",
                        )
                        if report_missing:
                            st.caption(
                                f"{report_title}: {len(report_missing)} polj brez podatka (v dokumentu rdeče): "
                                + ", ".join(report_missing)
                            )
            for boundary_message in st.session_state.get("unified_search_boundary_messages", []):
                st.warning(boundary_message)
            st.caption(
                "Tabela loči današnji račun, brezplačno optimizacijo dogovorjenih moči "
                "in celotne rešitve z BHEE. Dinamični cenik brez BHEE ni prikazan kot "
                "rešitev; uporablja se samo v zaprti strokovni kontroli arbitraže."
            )
            stored_rows_for_effect = st.session_state.get("unified_model_best_rows", [])
            if stored_rows_for_effect:
                effect_rows = [
                    (label, pd.Series(data))
                    for label, data in stored_rows_for_effect
                ]
                st.markdown("##### Od kod pride letni učinek")
                display_web_table_func(annual_effect_breakdown_table(effect_rows))
                st.caption(
                    "Prvi del je prihranek, ki ga lahko stranka doseže že brez investicije. "
                    "Preostanek je razdeljen na učinek modela z izbrano SE brez nove BHEE "
                    "in dodatni učinek nove BHEE znotraj istega modela. Pri obstoječi BHEE "
                    "brez širitve je učinek njenega upravljanja del učinka modela."
                )
            render_dynamic_arbitrage_diagnostics(
                st.session_state.get("dynamic_arbitrage_diagnostics"),
                display_web_table_func=display_web_table_func,
            )

            stored_rows = st.session_state.get("unified_model_best_rows", [])
            if stored_rows:
                ranked_rows = sorted(
                    stored_rows,
                    key=lambda item: _to_number(item[1].get("NPV (€)", float("-inf"))),
                    reverse=True,
                )
                best_label, best_data = ranked_rows[0]
                best_npv = _to_number(best_data.get("NPV (€)", 0.0))
                if best_npv > 0:
                    _render_solution_recommendation(best_label, best_npv, financial_inputs)
                else:
                    st.warning(
                        "Nobena preverjena sprememba po vseh vnesenih stroških ni "
                        "boljša od trenutnega stanja. Tabela vseeno pokaže najmanj "
                        "neugodno možnost."
                    )

                if _to_number(best_data.get("Dodatna BHEE kapaciteta (kWh)", 0.0)) <= 1e-9:
                    st.info(
                        "Izbrana rešitev ne vključuje nove baterije oziroma širitve obstoječe. "
                        "Pozitiven rezultat paketa ni dokaz upravičenosti nakupa baterije."
                    )
                best_series = pd.Series(best_data)
                if best_npv > 0:
                    st.markdown("#### Predlagana konfiguracija")
                else:
                    st.markdown("#### Najboljša od preverjenih možnosti – vendar se ne izplača")
                display_web_table_func(build_best_solution_summary(best_series))
                _render_customer_cost_charts(best_data)

                with st.expander("Kako je sestavljena investicija", expanded=False):
                    invest_rows = []
                    for prefix, label in [("SE – ", "SE"), ("BHEE – ", "BHEE")]:
                        for key, value in best_data.items():
                            if str(key).startswith(prefix) and abs(_to_number(value)) > 1e-9:
                                invest_rows.append({
                                    "Del investicije": label,
                                    "Postavka": str(key)[len(prefix):].replace(" (€)", ""),
                                    "Znesek": f"{_format_slo_decimal(value)} €",
                                })
                    invest_rows.extend([
                        {"Del investicije": "Skupaj", "Postavka": "Investicija brez DDV", "Znesek": f"{_format_slo_decimal(best_data.get('Investicija brez DDV (€)', 0.0))} €"},
                        {"Del investicije": "Skupaj", "Postavka": "Obračunani DDV", "Znesek": f"{_format_slo_decimal(best_data.get('Obračunani DDV (€)', 0.0))} €"},
                        {"Del investicije": "Skupaj", "Postavka": "Odbitni DDV", "Znesek": f"{_format_slo_decimal(best_data.get('Odbitni DDV (€)', 0.0))} €"},
                        {"Del investicije": "Skupaj", "Postavka": "Subvencija", "Znesek": f"{_format_slo_decimal(best_data.get('Subvencija (€)', 0.0))} €"},
                        {"Del investicije": "Skupaj", "Postavka": "Končna investicija", "Znesek": f"{_format_slo_decimal(best_data.get('Neto investicija (€)', 0.0))} €"},
                    ])
                    display_web_table_func(pd.DataFrame(invest_rows))

                with st.expander("Kako nastane letni rezultat", expanded=False):
                    today_annual_cost = _to_number(
                        best_data.get(
                            "Letni strošek danes pred optimizacijo (€)",
                            best_data.get("Letni strošek trenutnega stanja (€)", best_data.get("Letni strošek pred investicijo (€)", 0.0)),
                        )
                    )
                    optimized_current_cost = _to_number(
                        best_data.get("Letni strošek po optimizaciji brez investicije (€)", best_data.get("Letni strošek pred investicijo (€)", 0.0))
                    )
                    solution_annual_cost = _to_number(
                        best_data.get(
                            "Letni strošek po investiciji brez amortizacije (€)",
                            optimized_current_cost - _to_number(best_data.get("Letni prihranek (€)", 0.0)),
                        )
                    )
                    network_only_effect = _to_number(best_data.get("Prihranek samo z optimizacijo dogovorjenih moči (€)", 0.0))
                    additional_solution_effect = optimized_current_cost - solution_annual_cost
                    total_effect = today_annual_cost - solution_annual_cost
                    annual_rows = [
                        {
                            "Postavka": "Letni strošek današnjega stanja",
                            "Vrednost": f"{_format_slo_decimal(today_annual_cost)} €",
                        },
                        {
                            "Postavka": "Omrežnina danes pred optimizacijo",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Omrežnina danes pred optimizacijo (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Omrežnina po optimizaciji brez investicije",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Omrežnina po optimizaciji brez investicije (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Prihranek samo z optimizacijo dogovorjenih moči",
                            "Vrednost": _effect_text(network_only_effect),
                        },
                        {
                            "Postavka": "Omrežnina izbrane rešitve pred optimizacijo – informativno",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Omrežnina rešitve pred optimizacijo (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Omrežnina izbrane rešitve po optimizaciji – uporabljena v ekonomiki",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Omrežnina rešitve po optimizaciji (€)', best_data.get('Omrežnina po investiciji (€)', 0.0)))} €",
                        },
                        {
                            "Postavka": "Ocenjeni letni strošek izbrane rešitve",
                            "Vrednost": f"{_format_slo_decimal(solution_annual_cost)} €",
                        },
                        {
                            "Postavka": "Učinek spremembe cenovnega modela in rešitve skupaj",
                            "Vrednost": _effect_text(additional_solution_effect),
                        },
                        {
                            "Postavka": "Skupni učinek glede na današnji račun",
                            "Vrednost": _effect_text(total_effect),
                        },
                        {
                            "Postavka": "Bruto učinek BHEE znotraj istega modela – strokovna kontrola",
                            "Vrednost": _effect_text(best_data.get("Tehnični letni prihranek BHEE (€)", 0.0)),
                        },
                        {
                            "Postavka": "Neto učinek BHEE znotraj istega modela – strokovna kontrola",
                            "Vrednost": _effect_text(best_data.get("Operativni letni prihranek BHEE (€)", 0.0)),
                        },
                        {
                            "Postavka": "Vzdrževanje nove SE na leto",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Vzdrževanje SE (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Fiksno vzdrževanje nove baterije na leto",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Fiksno vzdrževanje BHEE (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Strošek uporabe nove baterije na leto",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Variabilni strošek BHEE (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Najem in drugi stalni stroški na leto",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Najem / dodatni letni stroški (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Dodaten ročno vneseni strošek omrežnine na leto",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Dodatni strošek omrežnine (€)', 0.0))} €",
                        },
                        {
                            "Postavka": "Konservativni faktor simulacije",
                            "Vrednost": f"{_format_slo_decimal(best_data.get('Faktor odstopanj simulacije', 1.0), 2)}",
                        },
                    ]
                    display_web_table_func(pd.DataFrame(annual_rows))



def _slo_amount(value, decimals=2):
    """Prikaz s piko za tisočice, brez izgube zahtevanih decimalk."""
    return f"{float(value):,.{decimals}f}".translate(str.maketrans(",.", ".,"))


def _vary_existing_terme_profile(timestamps, values, max_interval_kwh):
    """Ponovljiv profil obstoječe TČ: sezona, urnik in večdnevna nihanja."""
    interval_start = pd.DatetimeIndex(pd.to_datetime(timestamps, errors="raise")) - pd.Timedelta(minutes=15)
    reference = np.asarray(values, dtype=float)
    if reference.shape != (len(interval_start),) or interval_start.hasnans:
        raise ValueError("Časi in vrednosti sintetične TČ se ne ujemajo.")
    if not np.isfinite(reference).all() or (reference < 0).any():
        raise ValueError("Sintetični profil TČ mora vsebovati končne nenegativne vrednosti.")
    total = float(reference.sum())
    if total <= 0.0:
        return reference.copy()
    day = (interval_start.normalize() - pd.Timestamp("2000-01-01")).days.to_numpy(dtype=float)
    hour = interval_start.hour.to_numpy(dtype=float) + interval_start.minute.to_numpy(dtype=float) / 60.0
    phase = 2.0 * np.pi
    # Urnik je scenarijska predpostavka in ni izmerjen urnik objekta.
    morning = np.exp(-0.5 * ((hour - 8.0) / 1.8) ** 2)
    evening = np.exp(-0.5 * ((hour - 18.0) / 2.2) ** 2)
    schedules = 0.12 * morning + 0.11 * evening + 0.04 * (interval_start.dayofweek.to_numpy() >= 5)
    multi_day = 0.12 * np.sin(phase * day / 6.7) + 0.065 * np.sin(phase * day / 13.1 + 1.1)
    stages = 0.055 * np.sin(phase * np.floor(hour / 0.75) / 3.0 + phase * day / 4.3)
    adjusted = reference * (1.0 + schedules + multi_day + stages)
    # Ohranimo energijo obdobja in zgornjo mejo modela (nazivna moč / COP).
    # Če vhodna serija že preseže predpostavljeno mejo, ohranimo vsaj njeno konico.
    cap = max(float(max_interval_kwh), float(reference.max()))
    normalized = adjusted * (total / float(adjusted.sum()))
    if normalized.max() <= cap:
        return normalized
    lo = 0.0
    hi = cap / float(adjusted[adjusted > 0].min())
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if np.minimum(adjusted * mid, cap).sum() < total:
            lo = mid
        else:
            hi = mid
    return np.minimum(adjusted * hi, cap)


def _plot_existing_hp_breakdown(data, daily=False):
    """Prikaže razčlenitev odjema z istima barvama na obeh grafih."""
    times = pd.to_datetime(data["Časovna značka"], errors="raise")
    series = [
        ("Ocenjena bazna poraba brez TČ (kWh)", "Ocenjena poraba brez toplotne črpalke", "#8FB4D6"),
        ("Sintetična obstoječa TČ (kWh)", "Sintetična poraba toplotne črpalke", "#F5C842"),
    ]
    if daily:
        series.insert(0, ("Vhodni odjem (kWh)", "Vhodni odjem", "#F3A2A7"))
        chart_data = data[[column for column, _, _ in series]].copy()
        chart_data.index = pd.DatetimeIndex(times) - pd.Timedelta(minutes=15)
        chart_data = chart_data.resample("D").sum(min_count=1)
        times = chart_data.index
    else:
        chart_data = data
    fig = go.Figure()
    for column, label, _ in series:
        values = chart_data[column].to_numpy(dtype=float) * (1.0 if daily else 4.0)
        unit = "kWh" if daily else "kW"
        timestamp_fmt = "%d.%m.%Y" if daily else "%d.%m.%Y %H:%M"
        fig.add_trace(go.Scattergl(
            x=times, y=values, mode="lines", name=label, connectgaps=False,
            hovertemplate=(f"%{{x|{timestamp_fmt}}}<br>{label}: "
                           f"%{{y:,.2f}} {unit}<extra></extra>"),
        ))
    fig = make_plotly_hover_readable(fig)
    for trace, (_, _, color) in zip(fig.data, series):
        trace.update(line=dict(color=color, width=1.5 if daily else 1.1))
    fig.update_layout(
        title="Dnevni odjem in ocenjena poraba toplotne črpalke" if daily
              else "Razčlenitev odjema: toplotna črpalka in preostala poraba",
        xaxis_title="Dan" if daily else "Datum in čas",
        yaxis_title="Dnevna energija (kWh)" if daily else "Povprečna moč v 15-minutnem intervalu (kW)",
        separators=",.", showlegend=True,
        legend=dict(orientation="v", x=0, xanchor="left", y=-0.19, yanchor="top"),
        margin=dict(b=145), height=500,
    )
    fig.update_yaxes(zeroline=True, rangemode="normal", tickformat=",~f")
    return fig


def _render_solution_recommendation(label, npv, financial_inputs):
    horizon = _slo_amount(financial_inputs.get("project_horizon_years", 15), 0)
    rate = _slo_amount(financial_inputs.get("discount_rate_percent", 7))
    explanation = (
        "Med preverjenimi možnostmi ima ta rešitev najvišjo neto sedanjo vrednost (NPV). "
        f"Znesek je današnja vrednost ocenjenih učinkov v {horizon}-letnem obdobju "
        f"pri diskontni stopnji {rate} %, po odšteti neto investiciji in ob upoštevanju "
        "modeliranih stroškov. Ni letni prihranek ali izplačilo. Ime načina samo po sebi "
        "ne pomeni, da rešitev vključuje nakup baterije."
    )
    safe = html.escape(explanation)
    st.markdown(
        """<style>
        .solution-recommendation {padding:.9rem 1.1rem;border-radius:.65rem;
          background:rgba(34,197,94,.14);border-left:3px solid #22c55e;}
        .solution-info {position:relative;display:inline-block;margin-left:.4rem;
          border:1px solid currentColor;border-radius:50%;width:1.35rem;height:1.35rem;
          text-align:center;line-height:1.2rem;cursor:help;font-weight:700;}
        .solution-info-tip {display:none;position:absolute;z-index:100;
          top:calc(100% + .4rem);left:50%;transform:translateX(-50%);
          width:min(340px,72vw);padding:.7rem .85rem;color:#f8fafc;background:#17283a;
          border:1px solid #49637d;border-radius:.45rem;box-shadow:0 6px 20px #0005;
          text-align:left;font-size:.85rem;font-weight:400;line-height:1.4;}
        .solution-info:hover .solution-info-tip,.solution-info:focus .solution-info-tip {display:block;}
        </style>"""
        f'<div class="solution-recommendation">Najprimernejši način je <strong>{html.escape(label)}</strong>. '
        f'Po vseh vnesenih stroških je ocenjeni rezultat <strong>{_slo_amount(npv, 0)} €</strong>.'
        f'<span tabindex="0" class="solution-info" aria-label="{safe}">i'
        f'<span class="solution-info-tip" role="tooltip">{safe}</span></span></div>',
        unsafe_allow_html=True,
    )


def _customer_cost_data(row):
    """Razčleni obstoječe rezultate, brez posega v izračune ali rangiranje."""
    def get(key):
        value = _to_number(row.get(key, 0.0))
        return value if math.isfinite(value) else 0.0

    se = get("Investicija SE (€)")
    bhee = get("Investicija BHEE (€)")
    before_vat = get("Investicija brez DDV (€)")
    vat = get("Obračunani DDV (€)")
    deductible = get("Odbitni DDV (€)")
    subsidy = get("Subvencija (€)")
    net = get("Neto investicija (€)")
    # Uporabi razrez samo, ko se agregati skladajo s prikazano investicijo.
    if se < 0 or bhee < 0 or se + bhee > before_vat + 0.01:
        capex = [("Investicija brez DDV", before_vat)]
    else:
        capex = [("Sončna elektrarna", se), ("Baterijski hranilnik", bhee),
                 ("Druge investicijske postavke", before_vat - se - bhee)]
    capex.append(("Obračunani DDV", vat))
    energy = get("Neto strošek energije po investiciji (€)")
    ppa = get("Strošek PPA obstoječe SE po investiciji (€)")
    annual = [
        ("Neto strošek omrežne energije",
         get("Neto strošek omrežne energije po investiciji (€)")
         if "Neto strošek omrežne energije po investiciji (€)" in row else energy - ppa),
        ("PPA obstoječe sončne elektrarne", ppa),
        ("Omrežnina in prispevki v obračunu", get("Omrežnina po investiciji (€)")),
        ("Vzdrževanje sončne elektrarne", get("Vzdrževanje SE (€)")),
        ("Fiksno vzdrževanje hranilnika", get("Fiksno vzdrževanje BHEE (€)")),
        ("Variabilni strošek hranilnika", get("Variabilni strošek BHEE (€)")),
        ("Najem in drugi stalni stroški", get("Najem / dodatni letni stroški (€)")),
    ]
    if not any(abs(x[1]) > 1e-9 for x in annual[-3:-1]):
        annual.append(("Vzdrževanje hranilnika skupaj", get("Vzdrževanje BHEE (€)")))
    annual_total = get("Letni strošek po investiciji brez amortizacije (€)")
    degradation = get("Degradacija BHEE (€)")
    # V investicijskem izračunu je ročna omrežnina ločena od tarifne tabele.
    extra_network = get("Dodatni strošek omrežnine (€)")
    if abs(extra_network) > 1e-9:
        annual.append(("Dodatna ročno vnesena omrežnina", extra_network))
    reliability_adjustment = get("Popravek letnega stroška zaradi faktorja zanesljivosti (€)")
    gap = annual_total - degradation - reliability_adjustment - sum(value for _, value in annual)
    return capex, annual, (before_vat + vat, deductible, subsidy, net), (annual_total, degradation, gap)


def _render_customer_cost_charts(row):
    capex, annual, investment_totals, annual_totals = _customer_cost_data(row)
    gross, deductible, subsidy, net = investment_totals
    annual_total, degradation, gap = annual_totals
    st.markdown("##### Kaj plača stranka")
    st.caption("Enkratna investicija in letni stroški so prikazani ločeno. Prikaz uporablja postavke iz modela.")
    capex_col, annual_col = st.columns(2)
    palette = ["#2BA9C8", "#F5C842", "#6DBC93", "#AD9BE6", "#F19985", "#75A7E0", "#D79CC2", "#9FA9B9"]

    def render_pie(items, unit, key):
        positive = [(label, value) for label, value in items if value > 0.005]
        if not positive:
            st.caption("Ni pozitivnih stroškovnih postavk za krožni prikaz.")
            return
        labels, values = zip(*positive)
        fig = go.Figure(go.Pie(
            labels=labels, values=values, hole=0.50, sort=False, textinfo="percent",
            marker=dict(colors=palette[:len(values)]),
            customdata=[f"{_slo_amount(value)} {unit}" for value in values],
            hovertemplate="%{label}<br>%{customdata}<extra></extra>",
        ))
        fig.update_layout(separators=",.", showlegend=True, height=365,
                          legend=dict(orientation="v", x=0, y=-0.03),
                          margin=dict(l=12, r=12, t=10, b=14))
        st.plotly_chart(fig, use_container_width=True, key=key)

    with capex_col:
        st.markdown("**Enkratna investicija**")
        render_pie(capex, "€", "customer_capex_breakdown")
        st.caption(f"Investicija z obračunanim DDV: {_slo_amount(gross)} €")
        if deductible > 0.005:
            st.caption(f"Odbitni DDV: −{_slo_amount(deductible)} €")
        if subsidy > 0.005:
            st.caption(f"Ocenjena subvencija: −{_slo_amount(subsidy)} €")
        st.markdown(f"**Neto investicija po odbitkih: {_slo_amount(net)} €**")
        if not math.isclose(gross - deductible - subsidy, net, abs_tol=0.05, rel_tol=0.0):
            st.caption("Neto znesek je prevzet iz modela; prikazane postavke ga ne pojasnijo v celoti.")
    with annual_col:
        st.markdown("**Letni obratovalni stroški**")
        render_pie(annual, "€/leto", "customer_annual_cost_breakdown")
        for label, value in annual:
            if value < -0.005:
                st.caption(f"Dobropis izven grafa · {label}: {_slo_amount(value)} €/leto")
        if degradation > 0.005:
            st.caption(f"Ocenjena obraba baterije: {_slo_amount(degradation)} €/leto; ni neposredno plačilo.")
        reliability_adjustment = _to_number(row.get("Popravek letnega stroška zaradi faktorja zanesljivosti (€)", 0.0))
        if abs(reliability_adjustment) > 0.005:
            st.caption(f"Konservativni popravek: {_slo_amount(reliability_adjustment)} €/leto. To ni postavka računa.")
        if abs(gap) > 0.05:
            st.caption(f"Razlika do letnega stroška iz modela (ni razčlenjena): {_slo_amount(gap)} €/leto.")
        st.markdown(f"**Letni strošek po modelu, brez amortizacije: {_slo_amount(annual_total)} €/leto**")
        st.caption("Omrežna energija je prikazana neto, po upoštevanju oddaje. Amortizacije ne prištevamo k plačilom.")


def _existing_hp_breakdown(measured, synthetic):
    """Razclenitev brez omejevanja ali spreminjanja vhodnega odjema."""
    measured = np.asarray(measured, dtype=float)
    synthetic = np.asarray(synthetic, dtype=float)
    if measured.ndim != 1 or measured.shape != synthetic.shape:
        raise ValueError("Profila morata imeti enako stevilo intervalov.")
    if not np.isfinite(measured).all() or not np.isfinite(synthetic).all():
        raise ValueError("Profila vsebujeta manjkajoce ali nekoncne vrednosti.")
    return measured - synthetic


@st.cache_data(show_spinner=False, max_entries=12)
def calculate_planning_annual_consumption_cached(
    file_bytes,
    data_type,
    data_scale,
    heat_pump_power,
    ev_enabled,
    ev_profile_valid,
    ev_annual_consumption_kwh,
    heat_pump_profile_path=None,
    heat_pump_profile_sha256="",
):
    """Težji predizračun odjema izvede samo ob spremembi relevantnih vhodov."""
    planning_profile_df = load_clean_user_profile_from_bytes(
        file_bytes, data_type
    ).copy()
    if "Energija A+" not in planning_profile_df.columns:
        raise ValueError("V uporabniškem profilu manjka stolpec 'Energija A+'.")
    annual_kwh = float(
        pd.to_numeric(
            planning_profile_df["Energija A+"], errors="coerce"
        ).fillna(0.0).sum()
    ) * float(data_scale)
    if float(heat_pump_power) > 0.0:
        hp_profile = build_heat_pump_profile_for_timestamps(
            planning_profile_df["Časovna značka"],
            float(heat_pump_power),
            heat_pump_profile_path,
        )
        annual_kwh += float(hp_profile["HP_scaled"].sum())
    if bool(ev_enabled) and bool(ev_profile_valid):
        annual_kwh += float(ev_annual_consumption_kwh)
    return float(annual_kwh)


@st.cache_data(show_spinner=False, max_entries=12)
def estimate_default_agreed_powers(uploaded_file, data_type, data_scale):
    """
    Estimate default agreed powers from the uploaded user profile using
    the average of the top 5 15-minute powers per block.
    Returns defaults for block 1 and for the shared block 2-5 input.
    """
    if uploaded_file is None:
        return 5.0, 5.0

    try:
        file_bytes = uploaded_file.getvalue()
        if not file_bytes:
            return 5.0, 5.0

        if data_type == "OneSpace":
            required_columns = [1, 3, 4, 2]
        else:
            required_columns = [2, 5, 6, 13]

        df = load_clean_user_profile_from_bytes(
            file_bytes,
            data_type,
        ).copy()

        required_names = ["Časovna značka", "Energija A+", "Energija A-", "Blok"]

        missing_columns = [
            col for col in required_names
            if col not in df.columns
        ]

        if missing_columns:
            return 5.0, 5.0

        df = df[required_names].copy()

        if df.empty:
            return 5.0, 5.0

        df["Časovna značka"] = parse_graph_datetime(df["Časovna značka"])
        df = df.dropna(subset=["Časovna značka"]).copy()
        df["Energija A+"] = pd.to_numeric(df["Energija A+"], errors="coerce").fillna(0) * data_scale
        df["Blok"] = df["Blok"].astype(str).str.strip()

        suggested_powers = {}
        for blok in ["1", "2", "3", "4", "5"]:
            blok_values = (df.loc[df["Blok"] == blok, "Energija A+"] * 4).dropna()
            if blok_values.empty:
                suggested_powers[blok] = 5.0
            elif len(blok_values) >= 5:
                suggested_powers[blok] = round(float(blok_values.nlargest(5).mean()), 1)
            else:
                suggested_powers[blok] = round(float(blok_values.mean()), 1)

        cb_1_default = max(0.0, suggested_powers["1"])
        cb_2_default = max(
            cb_1_default,
            suggested_powers["2"],
            suggested_powers["3"],
            suggested_powers["4"],
            suggested_powers["5"],
        )
        return cb_1_default, cb_2_default

    except Exception:
        return 5.0, 5.0



BATTERY_MODE_TOGGLE_KEYS = {
    "standard": "battery_mode_standard",
    "grid": "grid_toggle",
    "peak": "hybrid_shaving",
}


def initialize_battery_mode_state():
    """
    Poskrbi, da je vedno izbran natanko en režim delovanja baterije.

    Privzeto:
    - standardni režim je vključen,
    - polnjenje iz omrežja je izključeno,
    - rezanje konic je izključeno.
    """
    standard_key = BATTERY_MODE_TOGGLE_KEYS["standard"]
    grid_key = BATTERY_MODE_TOGGLE_KEYS["grid"]
    peak_key = BATTERY_MODE_TOGGLE_KEYS["peak"]

    if standard_key not in st.session_state:
        st.session_state[standard_key] = not (
            st.session_state.get(grid_key, False)
            or st.session_state.get(peak_key, False)
        )

    if grid_key not in st.session_state:
        st.session_state[grid_key] = False

    if peak_key not in st.session_state:
        st.session_state[peak_key] = False

    active_modes = [
        mode
        for mode, key in BATTERY_MODE_TOGGLE_KEYS.items()
        if st.session_state.get(key, False)
    ]

    # Če ni izbran noben režim, vključi standardnega.
    if not active_modes:
        st.session_state[standard_key] = True
        st.session_state[grid_key] = False
        st.session_state[peak_key] = False

    # Varnost za stare session-state vrednosti, kjer bi bila aktivna dva režima.
    elif len(active_modes) > 1:
        if st.session_state.get(grid_key, False):
            selected_mode = "grid"
        elif st.session_state.get(peak_key, False):
            selected_mode = "peak"
        else:
            selected_mode = "standard"

        for mode, key in BATTERY_MODE_TOGGLE_KEYS.items():
            st.session_state[key] = mode == selected_mode


def select_battery_mode(selected_mode):
    """
    Vklop enega režima samodejno izključi druga dva.

    Če uporabnik izključi trenutno aktivni režim, se ponovno vključi
    standardni režim, da nikoli ne ostane nejasno stanje brez izbire.
    """
    selected_key = BATTERY_MODE_TOGGLE_KEYS[selected_mode]

    if st.session_state.get(selected_key, False):
        for mode, key in BATTERY_MODE_TOGGLE_KEYS.items():
            st.session_state[key] = mode == selected_mode
    else:
        for mode, key in BATTERY_MODE_TOGGLE_KEYS.items():
            st.session_state[key] = mode == "standard"

# ========================
# FUNKCIJA ZA LOGIN
# ========================
def check_login():
    if "logged_in" not in st.session_state:
        st.session_state.logged_in = False

    if not st.session_state.logged_in:
        logo = Image.open("Logo_ECE_HSE.png")
        col_logo, col_title = st.columns([1, 5])
        with col_logo:
            st.image(logo, width=290)

        with col_title:
            st.markdown(f"<h1 style='color: #F4F7FA; padding-top: 20px;'>Energetski in investicijski simulator</h1>", unsafe_allow_html=True)

        st.markdown("""
            <div style='
                height: 2px;
                background: linear-gradient(to right, transparent, #00CFC8, rgba(45,217,255,0.55), transparent);
                margin-top: 5px;
                margin-bottom: 30px;
                border-radius: 1px;
            '></div>
        """, unsafe_allow_html=True)

        # FORM za prijavo
        with st.form("login_form"):
            st.subheader("\U0001F512 Prijava")
            username = st.text_input("Uporabniško ime")
            password = st.text_input("Geslo", type="password")
            submitted = st.form_submit_button("Prijava")
            if submitted:
                if username == Constants.username and password == Constants.password:
                    st.session_state.logged_in = True
                    st.rerun()
                else:
                    st.error("Napačno uporabniško ime ali geslo")
        return False
    return True

# ========================
# LOG IN PREVERJANJE
# ========================
if not check_login():
    st.stop()


def _runtime_diagnostic_report():
    """Kratek sinteticni test dejanskega DP jedra, brez zagona simulacije."""
    import sys
    import importlib
    import traceback
    from pathlib import Path
    from time import perf_counter
    from datetime import datetime
    lines = [
        "DIAGNOSTIKA OKOLJA IN NUMBA - V3",
        "Cas: " + datetime.now().astimezone().isoformat(timespec="seconds"),
        "Python: " + sys.executable,
        "Python verzija: " + sys.version.replace("\n", " "),
        "Delovna mapa: " + os.getcwd(),
        "app.py: " + str(Path(__file__).resolve()),
        "app SHA256: " + hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "Merjenje iskanja: V2 perf_counter (brez cProfile)",
        "Test uporablja sinteticne podatke, ne uporabnikovega profila.",
        "Test lahko prevede jedro in ogreje JIT; ne spreminja Constants ali simulacijskih podatkov.",
        "Uspeh velja za testirana tipa pogodbe in tipe vhodov, ne za vse mogoce vhode.",
        "",
    ]
    for name in ("Dynamic", "main", "investment_optimizer", "contract_pricing"):
        module = sys.modules.get(name)
        path = getattr(module, "__file__", None)
        lines.append(name + ": " + str(path or "modul ni nalozen"))
        if path:
            try:
                lines.append("  SHA256: " + hashlib.sha256(Path(path).read_bytes()).hexdigest())
            except OSError as error:
                lines.append("  Napaka branja: " + str(error))
    try:
        module = importlib.import_module("Dynamic")
        core = module._battery_dp_core
        reference = module._battery_dp_core_python
        lines.append("Jedro je neposredna Python funkcija: " + str(core is reference))
        try:
            numba = importlib.import_module("numba")
            lines.append("Numba verzija: " + str(numba.__version__))
            lines.append("NUMBA_DISABLE_JIT: " + str(numba.config.DISABLE_JIT))
        except Exception:
            lines.append("Numba uvoz ni uspel:\n" + traceback.format_exc())
        lines.append("Nopython podpisi pred testom: " + str(getattr(core, "nopython_signatures", [])))
        n = 8
        zeros = np.zeros(n, dtype=np.float64)
        levels = np.array([0.0, 0.5, 1.0], dtype=np.float64)
        start = np.zeros(3, dtype=np.int16)
        end = np.full(3, 3, dtype=np.int16)
        all_ok = True
        for contract_code in (0, 3):
            args = (
                np.full(n, 0.5, dtype=np.float64), zeros.copy(),
                np.array([0.05, 0.05, 0.1, 0.2, 0.3, 0.2, 0.1, 0.05], dtype=np.float64),
                np.full(n, 0.04, dtype=np.float64), int(contract_code),
                np.full(n, 0.25, dtype=np.float64),
                np.full(n, 0.15, dtype=np.float64),
                np.full(n, 0.04, dtype=np.float64), False, True,
                zeros.copy(), np.zeros(n, dtype=np.int8), zeros.copy(),
                0.1, 0.04, levels, start, end,
                np.ones(n, dtype=np.int8), 0, 0.95, 10.0, 10.0,
            )
            expected = reference(*args)
            began = perf_counter()
            actual = core(*args)
            first = perf_counter() - began
            began = perf_counter()
            repeated = core(*args)
            second = perf_counter() - began
            equal = np.array_equal(actual, expected) and np.array_equal(repeated, expected)
            compiled = bool(getattr(core, "nopython_signatures", [])) and core is not reference
            all_ok = all_ok and equal and compiled
            lines.extend([
                f"Pogodba {contract_code}: enaki back_pointer rezultati kot Python: {equal}",
                f"  Prvi klic (lahko vsebuje prevajanje): {first:.6f} s",
                f"  Ponovljeni klic: {second:.6f} s",
                f"  Potrjeni nopython podpisi: {getattr(core, 'nopython_signatures', [])}",
            ])
        lines.append("REZULTAT: " + (
            "NUMBA JEDRO USPESNO IZVEDENO; oba testa enaka Python izvedbi."
            if all_ok else "POSPESENA IZVEDBA NI POTRJENA ALI SE REZULTATI NE UJEMAJO."))
        lines.append("V Dynamic.py ni samodejnega prehoda na Python ob napaki prevajanja; napaka se prenese naprej.")
    except Exception:
        lines.append("REZULTAT: TEST NI USPEL\n" + traceback.format_exc())
    return "\n".join(lines)


theme_choice = st.session_state.get("display_theme_choice", "🌙 Temno")
light_theme_enabled = theme_choice == "☀️ Svetlo"
set_plot_theme_mode("light" if light_theme_enabled else "dark")
if light_theme_enabled:
    st.markdown(LIGHT_THEME_CSS, unsafe_allow_html=True)

# ========================
# STRANSKI MENI - GLAVNI ZAVIHKI
# ========================
# =============== SIDEBAR ===============
st.sidebar.image("Logo_ECE_HSE.png", width=218)
st.sidebar.markdown("### Navigacija")
st.sidebar.caption("Energetski in investicijski simulator")
module = st.sidebar.radio(
    "Moduli",
    ["Energetski in investicijski simulator", "Priprava podatkov", "Analiza skupnosti", "Analiza jalove moči"],
)

# ========================
# HEADER
# ========================
logo = Image.open("Logo_ECE_HSE.png")

if module == "Energetski in investicijski simulator":
    col_logo, col_title, col_help = st.columns([1, 4, 1.3])
else:
    col_logo, col_title = st.columns([1, 5])

with col_logo:
    st.image(logo, width=290)

with col_title:
    st.markdown(
        f"<h1 style='color: #F4F7FA; padding-top: 20px;'>{module}</h1>",
        unsafe_allow_html=True
    )

if module == "Energetski in investicijski simulator":
    with col_help:
        st.markdown('<div class="app-header-actions-spacer"></div>', unsafe_allow_html=True)
        st.radio(
            "Tema prikaza",
            options=["🌙 Temno", "☀️ Svetlo"],
            horizontal=True,
            key="display_theme_choice",
            help="Izberite temni ali svetli prikaz aplikacije in grafov.",
            label_visibility="collapsed",
        )
        pdf_path = os.path.join(APP_ASSETS_DIR, "Navodila_Energetski_in_investicijski_simulator.pdf")

        if os.path.exists(pdf_path):
            with open(pdf_path, "rb") as f:
                pdf_bytes = f.read()

            st.download_button(
                label="📄 Navodila",
                data=pdf_bytes,
                file_name="Navodila_Energetski_in_investicijski_simulator.pdf",
                mime="application/pdf",
                use_container_width=True
            )
        else:
            st.warning("Navodila niso bila najdena.")
        if "show_model_info_panel" not in st.session_state:
            st.session_state["show_model_info_panel"] = False

        st.button(
            "ℹ️ Kaj pomenijo modeli?",
            use_container_width=True,
            key="toggle_model_info_panel_button",
            on_click=toggle_model_info_panel,
        )


st.markdown("""
    <div style='
        height: 2px;
        background: linear-gradient(to right, transparent, #00CFC8, rgba(45,217,255,0.55), transparent);
        margin-top: 5px;
        margin-bottom: 30px;
        border-radius: 1px;
    '></div>
""", unsafe_allow_html=True)

if module == "Energetski in investicijski simulator" and st.session_state.get("show_model_info_panel", False):
    with st.container(border=True):
        close_col, spacer_col = st.columns([1, 5])

        with close_col:
            st.button(
                "✖ Zapri razlago",
                key="close_model_info_panel_button",
                on_click=close_model_info_panel,
                use_container_width=True,
            )

        render_model_info_panel()



# ========================================================================================
# 1️. ENERGETSKA SIMULACIJA
# ========================================================================================
if module == "Energetski in investicijski simulator":

    data_type = "MojElektro"
#    st.header("Nalaganje osnovnih datotek za simulacijo")
#    data_type = st.selectbox(
#        "Izberite vrsto podatkov, ki jih želite naložiti:",
#        ["MojElektro", "OneSpace"]
#    )

    st.markdown("### 1. Osnovni podatki")
    st.caption("Najprej naložite profil porabe in nastavite osnovne vhodne podatke za analizo.")

    customer_col1, customer_col2 = st.columns(2)
    with customer_col1:
        customer_name = st.text_input("Ime stranke / Naziv objekta", placeholder="npr. Podjetje Novak d.o.o.")
    with customer_col2:
        metering_point_id = st.text_input("Številka merilnega mesta", placeholder="npr. 7-123456789")


    basics_col1, basics_col2 = st.columns(2)
    with basics_col1:
        uploaded_file = st.file_uploader("Naloži uporabniško datoteko (user CSV)", type=["csv"])
        data_scale = st.slider("Skaliranje porabe v objektu",min_value=0.0,max_value=15.0,step=0.01,value=1.00)
    with basics_col2:
        ken_user_group = st.selectbox(
            "Izberite uporabniško skupino [0-3]",
            [
                "Uporabniška skupina 0",
                "Uporabniška skupina 1",
                "Uporabniška skupina 2",
                "Uporabniška skupina 3",
            ],
            index=0
        )
        ken_ove_spte_group = st.selectbox(
            "Izberite OVE/SPTE skupino [1-7]",
            [f"OVE/SPTE skupina {i}" for i in range(1, 8)],
            index=0
        )
        ken_ove_spte_znizani = st.toggle("Znižani OVE/SPTE prispevek", value=False, key="ken_ove_spte_znizani")

    user_group = (
        "Uporabniška skupina 0"
        if ken_user_group == "Uporabniška skupina 0"
        else "Uporabniška skupina 1"
    )

    cb_1_power_default, cb_2_power_default = estimate_default_agreed_powers(
        uploaded_file,
        data_type,
        data_scale,
    )

    analysis_start_date, analysis_end_date = _analysis_calendar_bounds(
        uploaded_file, data_type
    )

    st.markdown("### 2. Trenutno stanje in cilj investicije")
    st.caption(
        "Najprej opišite trenutno stanje objekta. Za obstoječo SE in BHEE lahko "
        "ločeno določite vir profila in datum, od katerega je naprava vključena v "
        "merilni profil. Trenutno stanje vedno ostane originalni uporabniški profil; "
        "rekonstrukcija se uporablja samo za pošteno primerjavo simuliranih scenarijev."
    )

    state_col1, state_col2 = st.columns(2)

    existing_se_profile_source = EXISTING_SE_SOURCE_REFERENCE
    existing_se_present_full_year = True
    existing_se_activation_date = analysis_start_date
    existing_se_commercial_model = "owned"
    existing_se_ppa_enabled = False
    existing_se_ppa_price_eur_mwh = 0.0

    with state_col1:
        prikljucna_moc = slo_number_text_input(
            "Priključna moč objekta (kW)",
            key="prikljucna_moc",
            value=10.0,
            unit="kW",
            min_value=0.0,
        )

        has_existing_se = st.radio(
            "Ali ima objekt obstoječo SE?",
            options=["Da", "Ne"],
            index=1,
            horizontal=True,
            key="has_existing_se",
            on_change=sync_se_goal_from_existing_state,
        ) == "Da"

        if has_existing_se:
            existing_se_profile_source = st.radio(
                "Vir profila obstoječe SE",
                [EXISTING_SE_SOURCE_REFERENCE, EXISTING_SE_SOURCE_MEASURED],
                key="existing_se_profile_source",
                help=(
                    "Izberite dejanski 15-min profil, če imate telemetrijo proizvodnje SE. "
                    "Če je nimate, uporabite referenčni Open-Meteo/PVGIS profil."
                ),
            )
            existing_se_present_full_year = st.toggle(
                "SE je bila prisotna celo analizirano leto",
                value=True,
                key="existing_se_present_full_year",
                help=(
                    "Če je SE začela obratovati sredi leta, izklopite to možnost in "
                    "vnesite datum. Pred tem datumom se pri rekonstrukciji njen vpliv ne odstranjuje."
                ),
            )
            if not existing_se_present_full_year:
                existing_se_activation_date = st.date_input(
                    "Datum vključitve SE v profil",
                    value=analysis_start_date,
                    min_value=analysis_start_date,
                    max_value=analysis_end_date,
                    key="existing_se_activation_date",
                    format="DD.MM.YYYY",
                )
            else:
                existing_se_activation_date = analysis_start_date

            st.markdown("**Lastništvo in obračun obstoječe SE**")
            existing_se_commercial_label = st.radio(
                "Kako je financirana oziroma obračunana obstoječa SE?",
                options=[
                    "SE je v lasti stranke",
                    "SE je v lasti tretje osebe / PPA",
                ],
                key="existing_se_commercial_model",
                help=(
                    "Pri PPA oziroma tretjem lastniku stranka ni financirala obstoječe SE, "
                    "temveč lastniku elektrarne plačuje pogodbeno ceno za proizvedeno energijo."
                ),
            )
            if existing_se_commercial_label.startswith("SE je v lasti tretje"):
                existing_se_commercial_model = "third_party_ppa"
                existing_se_ppa_enabled = True
                existing_se_ppa_price_eur_mwh = slo_number_text_input(
                    "PPA cena za proizvedeno energijo iz obstoječe SE (EUR/MWh)",
                    key="existing_se_ppa_price_eur_mwh",
                    value=85.0,
                    unit="EUR/MWh",
                    min_value=0.0,
                )
                st.caption(
                    "PPA strošek se obračuna na celotno proizvodnjo obstoječe SE: "
                    "proizvodnja SE [MWh] × PPA cena [EUR/MWh]. Pri novi/dodatni SE "
                    "se ta strošek ne uporabi, razen če je ta del posebej označen kot obstoječa PPA SE."
                )
            else:
                existing_se_commercial_model = "owned"
                existing_se_ppa_enabled = False
                existing_se_ppa_price_eur_mwh = 0.0

    existing_bhee_present_full_year = True
    existing_bhee_activation_date = analysis_start_date
    reconstruct_existing_bhee = False
    existing_bhee_profile_source = EXISTING_BHEE_SOURCE_SYNTHETIC
    existing_bhee_reconstruction_mode = "Samooskrba"
    existing_bhee_idc_file = None
    existing_bhee_soc_min_pct = 10.0
    existing_bhee_soc_max_pct = 90.0
    existing_bhee_soc_initial_pct = 50.0
    existing_bhee_charge_eff_pct = 95.0
    existing_bhee_discharge_eff_pct = 95.0
    existing_bhee_telemetry_file_bytes = None
    existing_bhee_telemetry_filename = None
    existing_bhee_telemetry_timestamp_col = None
    existing_bhee_telemetry_power_col = None
    existing_bhee_telemetry_soc_col = None
    existing_bhee_telemetry_unit = PROFILE_UNIT_POWER
    existing_bhee_telemetry_time_convention = PROFILE_TIME_END
    existing_bhee_telemetry_sign = BHEE_SIGN_CHARGE_POSITIVE
    existing_bhee_telemetry_soc_unit = "%"

    with state_col2:
        has_existing_bhee = st.radio(
            "Ali ima objekt obstoječo BHEE?",
            options=["Da", "Ne"],
            index=1,
            horizontal=True,
            key="has_existing_bhee",
        ) == "Da"

        if has_existing_bhee:
            existing_bhee_capacity_kwh = slo_number_text_input(
                "Obstoječa kapaciteta BHEE (kWh)",
                key="existing_bhee_capacity",
                value=0.0,
                unit="kWh",
                min_value=0.0,
            )
            existing_bhee_power_kw = slo_number_text_input(
                "Obstoječa moč BHEE (kW)",
                key="existing_bhee_power",
                value=0.0,
                unit="kW",
                min_value=0.0,
            )

            existing_bhee_present_full_year = st.toggle(
                "BHEE je bila prisotna celo analizirano leto",
                value=True,
                key="existing_bhee_present_full_year",
                help=(
                    "Če je baterija začela obratovati sredi leta, izklopite možnost in "
                    "vnesite datum. Pred tem datumom baterija pri rekonstrukciji in pri "
                    "primerjavi obstoječih režimov ne obratuje."
                ),
            )
            if not existing_bhee_present_full_year:
                existing_bhee_activation_date = st.date_input(
                    "Datum vključitve BHEE v profil",
                    value=analysis_start_date,
                    min_value=analysis_start_date,
                    max_value=analysis_end_date,
                    key="existing_bhee_activation_date",
                    format="DD.MM.YYYY",
                )
            else:
                existing_bhee_activation_date = analysis_start_date

            reconstruct_existing_bhee = st.toggle(
                "User CSV že vključuje delovanje obstoječe BHEE",
                value=False,
                key="reconstruct_existing_bhee",
                help=(
                    "Vključite, če je naloženi A+/A- profil nastal v času, ko je BHEE že "
                    "delovala. Program bo za simulirane scenarije ocenil baseline brez vpliva "
                    "baterije. Originalni profil trenutnega stanja ostane nespremenjen."
                ),
            )

            if reconstruct_existing_bhee:
                existing_bhee_profile_source = st.radio(
                    "Vir zgodovinskega profila BHEE",
                    [EXISTING_BHEE_SOURCE_SYNTHETIC, EXISTING_BHEE_SOURCE_MEASURED],
                    key="existing_bhee_profile_source",
                    help=(
                        "Dejanska telemetrija ima prednost. Če je nimate, program oceni "
                        "zgodovinsko delovanje baterije iz meritev, SE, cen in izbranega režima."
                    ),
                )

                if existing_bhee_profile_source == EXISTING_BHEE_SOURCE_SYNTHETIC:
                    existing_bhee_reconstruction_mode = st.radio(
                        "Kako je obstoječa BHEE pretežno obratovala?",
                        ["Samooskrba", "Dinamično / IDC"],
                        horizontal=True,
                        key="existing_bhee_reconstruction_mode",
                    )
                else:
                    bhee_telemetry_file = st.file_uploader(
                        "Naloži dejansko 15-min telemetrijo BHEE",
                        type=["csv", "xlsx", "xls"],
                        key="existing_bhee_telemetry_file",
                        help=(
                            "Minimalno potrebujete časovno oznako in moč oziroma energijo BHEE. "
                            "SoC je opcijski. Če SoC manjka, ga program oceni iz tokov baterije."
                        ),
                    )
                    if bhee_telemetry_file is not None:
                        try:
                            telemetry_preview = _read_uploaded_profile_table(
                                bhee_telemetry_file.getvalue(), bhee_telemetry_file.name
                            )
                            existing_bhee_telemetry_file_bytes = bhee_telemetry_file.getvalue()
                            existing_bhee_telemetry_filename = bhee_telemetry_file.name
                            col_a, col_b = st.columns(2)
                            with col_a:
                                default_ts = _guess_timestamp_column(telemetry_preview)
                                existing_bhee_telemetry_timestamp_col = st.selectbox(
                                    "Stolpec časa BHEE",
                                    list(telemetry_preview.columns),
                                    index=list(telemetry_preview.columns).index(default_ts),
                                    key="existing_bhee_telemetry_timestamp_col",
                                )
                                existing_bhee_telemetry_time_convention = st.selectbox(
                                    "Časovna oznaka BHEE pomeni",
                                    [PROFILE_TIME_END, PROFILE_TIME_START],
                                    key="existing_bhee_telemetry_time_convention",
                                )
                            with col_b:
                                default_power = _guess_value_column(
                                    telemetry_preview,
                                    ["moc bhee", "power", "baterija", "battery", "kw"],
                                )
                                existing_bhee_telemetry_power_col = st.selectbox(
                                    "Stolpec moči/energije BHEE",
                                    list(telemetry_preview.columns),
                                    index=list(telemetry_preview.columns).index(default_power),
                                    key="existing_bhee_telemetry_power_col",
                                )
                                existing_bhee_telemetry_unit = st.selectbox(
                                    "Enota profila BHEE",
                                    [PROFILE_UNIT_POWER, PROFILE_UNIT_ENERGY],
                                    key="existing_bhee_telemetry_unit",
                                )
                            existing_bhee_telemetry_sign = st.selectbox(
                                "Predznak profila BHEE",
                                [BHEE_SIGN_CHARGE_POSITIVE, BHEE_SIGN_DISCHARGE_POSITIVE],
                                key="existing_bhee_telemetry_sign",
                            )
                            soc_options = ["Ni na voljo"] + list(telemetry_preview.columns)
                            existing_bhee_telemetry_soc_col = st.selectbox(
                                "Stolpec SoC BHEE (opcijsko)",
                                soc_options,
                                index=0,
                                key="existing_bhee_telemetry_soc_col",
                            )
                            if existing_bhee_telemetry_soc_col != "Ni na voljo":
                                existing_bhee_telemetry_soc_unit = st.selectbox(
                                    "Enota SoC",
                                    ["%", "kWh"],
                                    key="existing_bhee_telemetry_soc_unit",
                                )
                        except Exception as telemetry_error:
                            st.error(f"Telemetrije BHEE ni mogoče prebrati: {telemetry_error}")

                st.markdown("**Omejitve in izkoristki obstoječe BHEE**")
                bc1, bc2, bc3 = st.columns(3)
                with bc1:
                    existing_bhee_soc_min_pct = slo_number_text_input(
                        "Minimalni SoC (%)", key="existing_bhee_soc_min_pct",
                        value=10.0, unit="%", min_value=0.0, max_value=100.0
                    )
                with bc2:
                    existing_bhee_soc_max_pct = slo_number_text_input(
                        "Maksimalni SoC (%)", key="existing_bhee_soc_max_pct",
                        value=90.0, unit="%", min_value=0.0, max_value=100.0
                    )
                with bc3:
                    existing_bhee_soc_initial_pct = slo_number_text_input(
                        "Začetni SoC (%)", key="existing_bhee_soc_initial_pct",
                        value=50.0, unit="%", min_value=0.0, max_value=100.0
                    )
                with st.expander("Napredne nastavitve BHEE", expanded=False):
                    be1, be2 = st.columns(2)
                    with be1:
                        existing_bhee_charge_eff_pct = slo_number_text_input(
                            "Izkoristek polnjenja (%)", key="existing_bhee_charge_eff_pct",
                            value=95.0, unit="%", min_value=1.0, max_value=100.0
                        )
                    with be2:
                        existing_bhee_discharge_eff_pct = slo_number_text_input(
                            "Izkoristek praznjenja (%)", key="existing_bhee_discharge_eff_pct",
                            value=95.0, unit="%", min_value=1.0, max_value=100.0
                        )
                if existing_bhee_soc_min_pct >= existing_bhee_soc_max_pct:
                    st.error("Minimalni SoC mora biti manjši od maksimalnega SoC.")
                if not (
                    existing_bhee_soc_min_pct
                    <= existing_bhee_soc_initial_pct
                    <= existing_bhee_soc_max_pct
                ):
                    st.error("Začetni SoC mora biti med minimalnim in maksimalnim SoC.")
                if (
                    existing_bhee_profile_source == EXISTING_BHEE_SOURCE_SYNTHETIC
                    and existing_bhee_reconstruction_mode == "Dinamično / IDC"
                ):
                    if os.path.exists(DEFAULT_IDC_PRICES_PATH):
                        st.success("✓ Uporabljene privzete 15-min SPOT cene")
                    else:
                        st.error("Privzeta datoteka z 15-min SPOT cenami ni najdena v mapi data.")
                if existing_bhee_profile_source == EXISTING_BHEE_SOURCE_SYNTHETIC:
                    st.caption(
                        "Rekonstrukcija je ocena, ker brez dejanske 15-min telemetrije BHEE "
                        "zgodovinskega profila baterije ni mogoče enolično določiti."
                    )
                else:
                    st.caption(
                        "Pri dejanski telemetriji se profil BHEE ne ugiba. Za rekonstrukcijo "
                        "se uporablja energijska bilanca merilnega mesta, SE in izmerjenega toka BHEE."
                    )
        else:
            existing_bhee_capacity_kwh = 0.0
            existing_bhee_power_kw = 0.0

    # Ob prehodu iz starega UI enkrat preslikamo obstoječo izbiro v novi model.
    if "se_investment_mode" not in st.session_state:
        old_analysis_mode = st.session_state.get("analysis_mode")
        if old_analysis_mode == ANALYSIS_MODE_OPTIMIZE:
            st.session_state["se_investment_mode"] = (
                SE_INVESTMENT_OPTIMIZE
                if st.session_state.get("optimize_se_requested", not has_existing_se)
                else SE_INVESTMENT_NONE
            )
        elif has_existing_se and st.session_state.get("known_se_goal_existing") == "Dodati znano moč SE":
            st.session_state["se_investment_mode"] = SE_INVESTMENT_KNOWN
        elif (not has_existing_se) and st.session_state.get("known_se_goal_no_existing") == "Da, znana moč":
            st.session_state["se_investment_mode"] = SE_INVESTMENT_KNOWN
        else:
            st.session_state["se_investment_mode"] = SE_INVESTMENT_NONE

    if "bhee_investment_mode" not in st.session_state:
        old_analysis_mode = st.session_state.get("analysis_mode")
        if old_analysis_mode == ANALYSIS_MODE_OPTIMIZE:
            st.session_state["bhee_investment_mode"] = (
                BHEE_INVESTMENT_OPTIMIZE
                if st.session_state.get("optimize_bhee_requested", True)
                else BHEE_INVESTMENT_NONE
            )
        else:
            # Stari način "Stranka pozna želene velikosti" je vedno omogočal
            # ročni vnos ciljne BHEE, zato ga preslikamo 1:1.
            st.session_state["bhee_investment_mode"] = BHEE_INVESTMENT_KNOWN

    st.markdown("#### Cilj investicije")
    goal_col1, goal_col2 = st.columns(2)

    with goal_col1:
        st.markdown("**Sončna elektrarna (SE)**")
        se_investment_mode = st.radio(
            "Kako določimo novo oziroma dodatno SE?",
            SE_INVESTMENT_OPTIONS,
            key="se_investment_mode",
        )
        optimize_se_requested = se_investment_mode == SE_INVESTMENT_OPTIMIZE

        if se_investment_mode == SE_INVESTMENT_KNOWN:
            planned_additional_se_kw = slo_number_text_input(
                "Želena dodatna moč SE (kW)" if has_existing_se else "Želena moč nove SE (kW)",
                key="planned_additional_se",
                value=0.0,
                unit="kW",
                min_value=0.0,
            )
        else:
            planned_additional_se_kw = 0.0

        if optimize_se_requested:
            st.caption("Program bo moč nove/dodatne SE poiskal znotraj območja, ki ga določite v primerjavi rešitev.")
        elif se_investment_mode == SE_INVESTMENT_KNOWN:
            st.caption("Vnesena moč SE ostane med optimizacijo drugih tehnologij fiksna.")
        else:
            st.caption("Obstoječa SE se ohrani, nove oziroma dodatne SE pa ne dodajamo.")

    with goal_col2:
        st.markdown("**Baterijski hranilnik (BHEE)**")
        bhee_investment_mode = st.radio(
            "Kako določimo novo oziroma dodatno BHEE?",
            BHEE_INVESTMENT_OPTIONS,
            key="bhee_investment_mode",
        )
        optimize_bhee_requested = bhee_investment_mode == BHEE_INVESTMENT_OPTIMIZE

        if bhee_investment_mode == BHEE_INVESTMENT_KNOWN:
            desired_bhee_power_kw = slo_number_text_input(
                "Želena skupna moč BHEE po investiciji (kW)",
                key="desired_bhee_power_kw",
                value=max(float(existing_bhee_power_kw), 0.0),
                unit="kW",
                min_value=float(existing_bhee_power_kw),
            )
            desired_bhee_capacity_kwh = slo_number_text_input(
                "Želena skupna kapaciteta BHEE po investiciji (kWh)",
                key="desired_bhee_capacity_kwh",
                value=max(float(existing_bhee_capacity_kwh), 0.0),
                unit="kWh",
                min_value=float(existing_bhee_capacity_kwh),
            )
            st.caption("Vnesena BHEE ostane med optimizacijo SE fiksna; razmerje kW/kWh je lahko poljubno.")
        else:
            desired_bhee_power_kw = float(existing_bhee_power_kw)
            desired_bhee_capacity_kwh = float(existing_bhee_capacity_kwh)
            if optimize_bhee_requested:
                st.caption("Program bo novo/dodatno BHEE poiskal po obstoječi 2-urni optimizacijski logiki.")
            else:
                st.caption("Obstoječa BHEE se ohrani, nove oziroma dodatne BHEE pa ne dodajamo.")

    wants_new_se = se_investment_mode != SE_INVESTMENT_NONE
    battery_only_without_se = not has_existing_se and not wants_new_se

    # Združljivost z obstoječim izračunskim jedrom: če se ne optimizira nobena
    # tehnologija, ostane stari "known" izračun. Če se optimizira vsaj ena,
    # uporabimo isti obstoječi optimizacijski tok.
    known_solution_mode = not optimize_se_requested and not optimize_bhee_requested
    optimize_solution_mode = not known_solution_mode
    if known_solution_mode:
        analysis_mode = ANALYSIS_MODE_KNOWN
    elif optimize_se_requested and optimize_bhee_requested:
        analysis_mode = ANALYSIS_MODE_OPTIMIZE
    else:
        analysis_mode = ANALYSIS_MODE_MIXED

    if se_investment_mode == SE_INVESTMENT_NONE and bhee_investment_mode == BHEE_INVESTMENT_NONE:
        st.info(
            "Izbrana ni nova investicija. Obstoječa SE/BHEE ostaneta v analizi: "
            "trenutno stanje ostane izmerjeni user CSV, aplikacija pa lahko primerja "
            "optimizacijo dogovorjenih moči ter alternativne načine upravljanja obstoječe BHEE brez novega CAPEX-a."
        )

    render_section_heading_with_icon(
        "Dodatna poraba: toplotna črpalka",
        "heat_pump_icon.png",
        fallback_icon="♨️",
    )
    hp_profile_status = st.selectbox(
        "Ali vhodni profil porabe že vključuje delovanje TČ?",
        options=["Ni določeno", "Da", "Ne", "Ne vem"],
        key="hp_profile_status_v2",
    )
    existing_hp_display_data = None
    if hp_profile_status == "Da":
        with st.expander("Razčlenitev obstoječe TČ v vhodni porabi", expanded=True):
            existing_hp_breakdown_enabled = st.checkbox(
                "Prikaži ocenjeno bazno porabo in sintetični profil obstoječe TČ",
                value=False, key="existing_hp_breakdown_enabled_v1",
            )
            if existing_hp_breakdown_enabled:
                existing_hp_kind = st.radio(
                    "Profil obstoječe TČ", ["Gospodinjstvo", "Terme"],
                    horizontal=True, key="existing_hp_kind_v1",
                )
                existing_hp_kw = slo_number_text_input(
                    "Nazivna toplotna moč obstoječe TČ (kWth)",
                    key="existing_hp_breakdown_kw_v1", value=9.0, unit="kWth", min_value=0.0,
                )
                existing_hp_path = Constants.PROFILE_DATA_PATH
                if existing_hp_kind == "Terme":
                    existing_hp_path = os.path.join(
                        os.path.dirname(os.path.abspath(Constants.PROFILE_DATA_PATH)), "HP_data_terme.csv"
                    )
                    st.caption(
                        "Terme: COP 4, povprečna toplotna obremenitev 50 %. "
                        "Dnevna in večdnevna nihanja so modelirana in ponovljiva; "
                        "ne temeljijo na meritvah toplotne črpalke."
                    )
                st.caption(
                    "Samo razčlenitev: ocenjena baza = vhodni odjem − sintetična TČ. "
                    "Merjeni odjem za simulacijo ostane nespremenjen. To ni meritev ločene TČ. "
                    "Če je za števcem SE/BHEE, gre za razčlenitev merjenega prevzema, ne nujno bruto porabe objekta."
                )
                if uploaded_file is None:
                    st.info("Za razčlenitev najprej naložite vhodni profil porabe.")
                else:
                    try:
                        breakdown_source = load_clean_user_profile_from_bytes(
                            uploaded_file.getvalue(), data_type
                        ).copy()
                        breakdown_hp = build_heat_pump_profile_for_timestamps(
                            breakdown_source["Časovna značka"], float(existing_hp_kw), existing_hp_path
                        )
                        breakdown_measured = pd.to_numeric(
                            breakdown_source["Energija A+"], errors="raise"
                        ).to_numpy(dtype=float) * float(data_scale)
                        breakdown_synthetic = breakdown_hp["HP_scaled"].to_numpy(dtype=float)
                        if existing_hp_kind == "Terme":
                            breakdown_synthetic = _vary_existing_terme_profile(
                                breakdown_source["Časovna značka"], breakdown_synthetic,
                                max_interval_kwh=float(existing_hp_kw) / 4.0 * 0.25,
                            )
                        breakdown_base = _existing_hp_breakdown(breakdown_measured, breakdown_synthetic)
                        breakdown_table = pd.DataFrame({
                            "Časovna značka": breakdown_source["Časovna značka"].to_numpy(),
                            "Vhodni odjem (kWh)": breakdown_measured,
                            "Ocenjena bazna poraba brez TČ (kWh)": breakdown_base,
                            "Sintetična obstoječa TČ (kWh)": breakdown_synthetic,
                        })
                        cols = st.columns(3)
                        cols[0].metric("Vhodni odjem v obdobju", f"{_slo_amount(breakdown_measured.sum())} kWh")
                        cols[1].metric("Ocenjena baza v obdobju", f"{_slo_amount(breakdown_base.sum())} kWh")
                        cols[2].metric("Sintetična obstoječa TČ v obdobju", f"{_slo_amount(breakdown_synthetic.sum())} kWh")
                        st.caption("Dnevne vsote energije (kWh). CSV vsebuje vse 15-minutne vrednosti.")
                        st.plotly_chart(
                            _plot_existing_hp_breakdown(breakdown_table, daily=True),
                            use_container_width=True, key="existing_hp_daily_breakdown",
                        )
                        st.download_button(
                            "Prenesi intervalno razčlenitev obstoječe TČ (CSV)",
                            data=breakdown_table.to_csv(index=False, sep=";").encode("utf-8-sig"),
                            file_name="razclenitev_obstojece_TC.csv", mime="text/csv",
                            key="download_existing_hp_breakdown_v1",
                        )
                        existing_hp_display_data = breakdown_table
                    except Exception as breakdown_error:
                        st.error(f"Razčlenitve obstoječe TČ ni mogoče pripraviti: {breakdown_error}")

    hp_additional_confirmed = False
    if hp_profile_status == "Da":
        st.info("Obstoječa TČ ostane vključena v meritvah. Iste TČ ne dodajajte ponovno.")
        hp_additional_confirmed = st.checkbox(
            "Dodajam drugo, dodatno TČ, ki je meritve še ne vključujejo",
            value=False, key="hp_additional_confirmed_v2",
        )
    hp_addition_allowed = hp_profile_status == "Ne" or hp_additional_confirmed
    if hp_profile_status in ("Ni določeno", "Ne vem"):
        st.warning("Pred dodajanjem TČ določite, ali je njena poraba že v meritvah.")
    hp_toggle_value = st.toggle(
        "Dodaj profil nove oziroma dodatne toplotne črpalke",
        value=False, key="heat_pump_enabled", disabled=not hp_addition_allowed,
    )
    # Do not trust a retained Streamlit toggle value after status changes.
    heat_pump_enabled = bool(hp_addition_allowed and hp_toggle_value)

    heat_pump_profile_type = "Gospodinjstvo"
    heat_pump_profile_path = Constants.PROFILE_DATA_PATH
    heat_pump_profile_sha256 = ""
    heat_pump_power = 0.0
    heat_pump_profile_valid = True
    heat_pump_annual_consumption_kwh = 0.0
    heat_pump_peak_electric_kw = 0.0

    if heat_pump_enabled:
        heat_pump_profile_type = st.radio(
            "Vrsta profila TČ",
            options=["Gospodinjstvo", "Terme"],
            index=0, horizontal=True, key="heat_pump_profile_type",
        )
        if heat_pump_profile_type == "Terme":
            heat_pump_profile_path = os.path.join(
                os.path.dirname(os.path.abspath(Constants.PROFILE_DATA_PATH)),
                "HP_data_terme.csv",
            )
            st.caption(
                "Terme – ocenjeni sintetični profil. V faktorjih sta že vključeni "
                "predpostavki COP 4 in 50 % povprečne toplotne obremenitve. "
                "Profil ni meritev konkretne lokacije."
            )
        try:
            with open(heat_pump_profile_path, "rb") as hp_reference_file:
                heat_pump_profile_sha256 = hashlib.sha256(hp_reference_file.read()).hexdigest()
        except OSError as hp_file_error:
            heat_pump_profile_valid = False
            st.error(f"Izbrani profil TČ ni dostopen: {heat_pump_profile_path}: {hp_file_error}")
        hp_input_col, hp_info_col = st.columns([1, 2])

        with hp_input_col:
            heat_pump_power = slo_number_text_input(
                "Nazivna toplotna moč TČ (kWth)",
                key="heat_pump_thermal_power_kw",
                value=9.0,
                unit="kWth",
                min_value=0.0,
            )

        with hp_info_col:
            st.caption("Vnesite nazivno toplotno moč TČ.")

            try:
                hp_factors = load_heat_pump_factor_series(
                    heat_pump_profile_path
                )
                hp_electric_power = hp_factors * float(heat_pump_power)
                heat_pump_annual_consumption_kwh = float(
                    hp_electric_power.sum() * Constants.casovni_korak_h
                )
                heat_pump_peak_electric_kw = float(
                    hp_electric_power.max()
                )

                hp_metric_col1, hp_metric_col2 = st.columns(2)
                hp_metric_col1.metric(
                    "Ocenjena letna poraba TČ",
                    f"{_format_slo_decimal(heat_pump_annual_consumption_kwh)} kWh",
                )
                hp_metric_col2.metric(
                    "Največja 15-minutna električna moč TČ",
                    f"{_format_slo_decimal(heat_pump_peak_electric_kw)} kW",
                )
            except Exception as hp_profile_error:
                heat_pump_profile_valid = False
                st.error(
                    "Normiranega profila TČ ni mogoče uporabiti: "
                    f"{hp_profile_error}"
                )


    render_section_heading_with_icon(
        "Dodatna poraba: električno vozilo",
        "ev_charger_icon.png",
        fallback_icon="🔌",
    )
    ev_enabled = st.toggle(
        "Vključi profil domačega polnjenja električnega vozila",
        value=False,
        key="ev_charging_enabled",
    )

    ev_annual_km = 0.0
    ev_charger_count = 1
    ev_fleet_enabled = False
    ev_profile_valid = True
    ev_annual_consumption_kwh = 0.0
    ev_peak_charging_kw = 0.0
    ev_charging_hours = 0.0
    ev_reference_event_count = 0

    imported_ev_profile = None
    imported_ev_hash = ""
    ev_source = "Kilometri"
    if ev_enabled:
        ev_source = st.radio("Vir profila polnjenja EV", ["Kilometri", "Uvoz profila polnilnice (.xlsx)"], horizontal=True, key="ev_profile_source")
    if ev_enabled and ev_source != "Kilometri":
        st.caption("Naložite profil dodatne porabe EV, ki še ni vključen v meritvah objekta. Potrebna sta enako obdobje in čas konca 15-minutnega intervala.")
        ev_file = st.file_uploader("Profil porabe polnilnice", type=["xlsx"], key="ev_profile_xlsx")
        ev_profile_valid = False
        if ev_file is None or uploaded_file is None:
            st.info("Za preverjanje uvoza naložite profil objekta in Excel profil polnilnice.")
        else:
            try:
                ev_bytes = ev_file.getvalue()
                profile_hash = hashlib.sha256(ev_bytes).hexdigest()
                ev_cached = st.session_state.get("_parsed_ev_xlsx")
                if ev_cached is None or ev_cached[0] != profile_hash:
                    ev_cached = (profile_hash, load_imported_ev_profile(ev_bytes))
                    st.session_state["_parsed_ev_xlsx"] = ev_cached
                target = load_clean_user_profile_from_bytes(uploaded_file.getvalue(), data_type)
                imported_preview = build_imported_ev_profile(target["Časovna značka"], ev_cached[1])
                imported_ev_profile = ev_cached[1]
                imported_ev_hash = profile_hash
                ev_annual_consumption_kwh = float(imported_preview["EV_scaled"].sum())
                ev_peak_charging_kw = float(imported_preview["EV moč polnjenja (kW)"].max())
                ev_profile_valid = True
                import_energy, import_peak = st.columns(2)
                import_energy.metric("Energija EV v obdobju", f"{_slo_amount(ev_annual_consumption_kwh)} kWh")
                import_peak.metric("Največja 15-minutna moč EV", f"{_slo_amount(ev_peak_charging_kw)} kW")
            except Exception as ev_import_error:
                st.error(f"Uvoz profila polnilnice ni uspel: {ev_import_error}")
    if ev_enabled and ev_source == "Kilometri":
        ev_fleet_enabled = st.toggle(
            "Poslovni/flotni profil (več polnilnih mest)",
            value=False,
            key="ev_fleet_enabled",
            help=(
                "Vklopite za podjetje oziroma lokacijo z več EV polnilnimi mesti. "
                "Polnjenje se sintetično razporedi podnevi in ponoči brez cenovne optimizacije."
            ),
        )

        ev_input_col, ev_info_col = st.columns([1, 2])

        with ev_input_col:
            ev_annual_km = slo_number_text_input(
                "Letno prevoženi kilometri EV na polnilno mesto (km/leto)"
                if ev_fleet_enabled
                else "Letno prevoženi kilometri EV (km/leto)",
                key="ev_annual_kilometres",
                value=20000.0,
                unit="km/leto",
                min_value=0.0,
            )
            if ev_fleet_enabled:
                ev_charger_count = int(st.number_input(
                    "Število polnilnih mest",
                    min_value=2,
                    max_value=500,
                    value=max(2, int(st.session_state.get("ev_charger_count", 2))),
                    step=1,
                    key="ev_charger_count",
                ))
            else:
                ev_charger_count = 1
            Constants.EV_CHARGER_COUNT = ev_charger_count

        # Pri flotnem profilu je vnesena kilometrina kilometrina NA POLNILNO MESTO.
        # Zato se skupna letna energija in skupne ekvivalentne ure skalirajo z N.
        fleet_scale = float(ev_charger_count) if ev_fleet_enabled else 1.0
        ev_annual_consumption_kwh = (
            float(ev_annual_km)
            * float(Constants.EV_CONSUMPTION_KWH_PER_100KM)
            / 100.0
            * fleet_scale
        )
        ev_peak_charging_kw = (
            float(Constants.EV_NOMINAL_CHARGING_POWER_KW) * float(ev_charger_count)
            if ev_annual_consumption_kwh > 0.0
            else 0.0
        )
        # Charger-hours: vsota ekvivalentnih ur vseh polnilnih mest pri nazivni moci.
        ev_charging_hours = (
            ev_annual_consumption_kwh
            / float(Constants.EV_NOMINAL_CHARGING_POWER_KW)
            if ev_annual_consumption_kwh > 0.0
            else 0.0
        )

        with ev_info_col:
            if not ev_fleet_enabled:
                st.caption(
                    "Letna energija se oceni z 16 kWh/100 km. Uporabljen je obstoječi profil domačega polnjenja."
                )
            else:
                total_fleet_km = float(ev_annual_km) * float(ev_charger_count)
                st.caption(
                    "Poslovni/flotni profil: polnjenje poteka podnevi in ponoči brez cenovne optimizacije. "
                    f"Skupna modelirana kilometrina flote: {_format_slo_decimal(total_fleet_km)} km/leto."
                )

            try:
                if not ev_fleet_enabled:
                    ev_reference_events = load_ev_reference_events(
                        Constants.EV_REFERENCE_EVENTS_PATH
                    )
                    ev_reference_event_count = int(len(ev_reference_events))
                else:
                    ev_reference_event_count = 0

                ev_metric_col1, ev_metric_col2, ev_metric_col3 = st.columns(3)
                ev_metric_col1.metric(
                    "Ocenjena skupna letna poraba EV" if ev_fleet_enabled else "Ocenjena letna poraba EV",
                    f"{_format_slo_decimal(ev_annual_consumption_kwh)} kWh",
                )
                ev_metric_col2.metric(
                    "Največja razpoložljiva moč" if ev_fleet_enabled else "Moč polnega intervala",
                    f"{_format_slo_decimal(ev_peak_charging_kw)} kW",
                )
                ev_metric_col3.metric(
                    "Skupne ekvivalentne ure polnjenja" if ev_fleet_enabled else "Ekvivalent ur polnjenja",
                    f"{_format_slo_decimal(ev_charging_hours)} h/leto",
                    help=(
                        "Pri floti gre za vsoto ekvivalentnih ur vseh polnilnih mest pri nazivni moči 8 kW."
                        if ev_fleet_enabled else None
                    ),
                )
            except Exception as ev_profile_error:
                ev_profile_valid = False
                st.error(
                    "Referenčnega profila EV ni mogoče uporabiti: "
                    f"{ev_profile_error}"
                )

    annual_consumption_for_se_kwh = 0.0
    if uploaded_file is not None:
        try:
            annual_consumption_for_se_kwh = calculate_planning_annual_consumption_cached(
                uploaded_file.getvalue(),
                data_type,
                float(data_scale),
                float(heat_pump_power),
                bool(ev_enabled),
                bool(ev_profile_valid),
                float(ev_annual_consumption_kwh),
                heat_pump_profile_path,
                heat_pump_profile_sha256,
            )
        except Exception as planning_error:
            st.warning(
                "Letnega odjema za oceno nove SE ni bilo mogoče izračunati: "
                f"{planning_error}"
            )

    estimated_se_uncapped_kw = (
        annual_consumption_for_se_kwh / 1200.0
        if annual_consumption_for_se_kwh > 0
        else 0.0
    )
    estimated_se_cap_kw = max(0.0, 0.80 * float(prikljucna_moc))
    estimated_new_se_kw = min(
        estimated_se_uncapped_kw,
        estimated_se_cap_kw,
    )

    st.markdown("### 3. Sončna elektrarna")
    se_combined = None
    se_combined_unmasked = None
    existing_se_reconstruction_profile = None
    uploaded_SE_files = []
    se_sizes = []
    reference_se_kw = 0.0
    roof_type = "Pločevinasta"
    include_pv_optimizers = True

    if wants_new_se:
        roof_col1, roof_col2 = st.columns(2)
        with roof_col1:
            roof_type = st.selectbox(
                "Tip strehe za novo oziroma dodatno SE",
                ROOF_TYPE_OPTIONS,
                key="pv_roof_type",
            )
        with roof_col2:
            include_pv_optimizers = st.toggle(
                "Vključi optimizatorje v investicijsko oceno SE",
                value=True,
                key="pv_include_optimizers",
            )
        st.caption(
            "Tip strehe vpliva na podkonstrukcijo, AC/DC-komponente in montažo, "
            "ne pa neposredno na proizvodni profil."
        )

    needs_se_profile = has_existing_se or wants_new_se

    if needs_se_profile and has_existing_se and existing_se_profile_source == EXISTING_SE_SOURCE_MEASURED:
        st.header("Nalaganje: dejanski 15-min profil obstoječe SE")
        reference_se_kw = slo_number_text_input(
            "Moč obstoječe SE (kW)",
            key="existing_se_measured_installed_kw",
            value=0.0,
            unit="kW",
            min_value=0.0,
        )
        measured_se_file = st.file_uploader(
            "Naloži dejanski profil proizvodnje SE",
            type=["csv", "xlsx", "xls"],
            key="existing_se_measured_file",
            help=(
                "Profil naj vsebuje časovno oznako in dejansko proizvodnjo SE. "
                "Podprta je moč v kW ali energija v kWh na 15-min interval."
            ),
        )
        SE_csv_path = None
        if measured_se_file is not None and uploaded_file is not None:
            try:
                measured_se_preview = _read_uploaded_profile_table(
                    measured_se_file.getvalue(), measured_se_file.name
                )
                c1, c2 = st.columns(2)
                with c1:
                    guessed_ts = _guess_timestamp_column(measured_se_preview)
                    measured_se_ts_col = st.selectbox(
                        "Stolpec časa SE",
                        list(measured_se_preview.columns),
                        index=list(measured_se_preview.columns).index(guessed_ts),
                        key="existing_se_measured_ts_col",
                    )
                    measured_se_time_convention = st.selectbox(
                        "Časovna oznaka SE pomeni",
                        [PROFILE_TIME_END, PROFILE_TIME_START],
                        key="existing_se_measured_time_convention",
                    )
                with c2:
                    guessed_value = _guess_value_column(
                        measured_se_preview,
                        ["se proizvodnja", "proizvodnja", "pv", "production", "power", "kw", "kwh"],
                    )
                    measured_se_value_col = st.selectbox(
                        "Stolpec proizvodnje SE",
                        list(measured_se_preview.columns),
                        index=list(measured_se_preview.columns).index(guessed_value),
                        key="existing_se_measured_value_col",
                    )
                    measured_se_unit = st.selectbox(
                        "Enota profila SE",
                        [PROFILE_UNIT_POWER, PROFILE_UNIT_ENERGY],
                        key="existing_se_measured_unit",
                    )

                user_timestamps_for_se = get_user_timestamps_from_uploaded_file(
                    uploaded_file, data_type
                )
                measured_values, se_active_mask = _align_measured_series_to_user_timestamps(
                    measured_se_preview,
                    measured_se_ts_col,
                    measured_se_value_col,
                    user_timestamps_for_se,
                    source_time_convention=measured_se_time_convention,
                    activation_date=existing_se_activation_date,
                    allow_missing_after_activation=False,
                )
                measured_energy = _power_or_energy_to_interval_kwh(
                    measured_values, measured_se_unit
                )
                se_combined = pd.DataFrame({
                    "Časovna značka": pd.to_datetime(user_timestamps_for_se).dt.strftime("%Y-%m-%dT%H:%M"),
                    "SE proizvodnja": measured_energy.to_numpy(),
                })
                se_combined_unmasked = se_combined.copy()
                existing_se_reconstruction_profile = se_combined.copy()
                SE_csv_path = write_dataframe_to_stable_temp_csv(
                    se_combined, "existing_se_measured_profile"
                )
                st.success(
                    "Dejanska proizvodnja obstoječe SE v aktivnem obdobju: "
                    f"{_format_slo_decimal(se_combined['SE proizvodnja'].sum())} kWh"
                )
                if wants_new_se:
                    st.warning(
                        "Za dodatno/novo SE je za celoletno investicijsko simulacijo praviloma "
                        "boljši referenčni Open-Meteo/PVGIS profil. Dejanski profil obstoječe SE "
                        "je lahko pred datumom vgradnje prazen in zato ni idealen kot referenca za novo SE."
                    )
            except Exception as se_error:
                st.error(f"Napaka pri pripravi dejanskega SE profila: {se_error}")
                SE_csv_path = None
        elif measured_se_file is not None and uploaded_file is None:
            st.warning("Za časovno poravnavo dejanskega SE profila najprej naložite profil porabe.")

    elif needs_se_profile:
        if has_existing_se:
            se_header = "Referenčni Open-Meteo/PVGIS profil obstoječe SE"
            se_power_label = "Moč obstoječe SE"
            default_profile_power = 0.0
            se_widget_prefix = "existing_se"
        else:
            se_header = "Referenčni Open-Meteo/PVGIS profil za novo SE"
            se_power_label = "Referenčna moč profila"
            default_profile_power = 1.0
            se_widget_prefix = "new_se_reference"

        st.header(f"Nalaganje: {se_header} (do 4 orientacije)")
        multiple_orientations = st.toggle(
            "Objekt ima več orientacij elektrarne",
            value=False,
            key="multiple_se_orientations",
        )
        number_of_orientations = 4 if multiple_orientations else 1

        for i in range(number_of_orientations):
            cols = st.columns([2, 1])
            with cols[0]:
                file = st.file_uploader(
                    f"Naloži SE datoteko #{i+1}",
                    type=["csv"],
                    key=f"{se_widget_prefix}_file_{i}",
                )
            with cols[1]:
                se_size = slo_number_text_input(
                    f"{se_power_label} #{i+1} (kW)",
                    key=f"{se_widget_prefix}_size_{i}",
                    value=default_profile_power if i == 0 else 0.0,
                    unit="kW",
                    min_value=0.0,
                )
            if file is not None:
                uploaded_SE_files.append(file)
                se_sizes.append(se_size)

        reference_se_kw = float(sum(se_sizes))
        if uploaded_SE_files:
            if uploaded_file is None:
                st.warning("Za časovno poravnavo SE profila najprej naložite profil porabe.")
                SE_csv_path = None
            else:
                try:
                    user_timestamps_for_se = get_user_timestamps_from_uploaded_file(
                        uploaded_file, data_type
                    )
                    se_file_bytes_tuple = tuple(file.getvalue() for file in uploaded_SE_files)
                    se_sizes_tuple = tuple(float(size) for size in se_sizes)
                    user_timestamps_iso_tuple = tuple(
                        pd.Series(user_timestamps_for_se).dt.strftime("%Y-%m-%dT%H:%M").tolist()
                    )
                    se_combined_unmasked = build_aligned_se_15min_profile_from_bytes_cached(
                        se_file_bytes_tuple,
                        se_sizes_tuple,
                        user_timestamps_iso_tuple,
                    )
                    se_combined = se_combined_unmasked.copy()
                    if has_existing_se:
                        active_mask = _activation_mask_for_user_timestamps(
                            se_combined["Časovna značka"], existing_se_activation_date
                        )
                        se_combined.loc[~active_mask.to_numpy(), "SE proizvodnja"] = 0.0
                        existing_se_reconstruction_profile = se_combined.copy()

                    # Če ne dodajamo nove SE, pri scenarijih spoštujemo zgodovinski datum aktivacije.
                    # Pri novi/dodatni SE ostane referenčni profil celoletni za annualizirano ekonomiko.
                    scenario_se_profile = (
                        se_combined
                        if has_existing_se and se_investment_mode == SE_INVESTMENT_NONE
                        else se_combined_unmasked
                    )
                    SE_csv_path = write_dataframe_to_stable_temp_csv(
                        scenario_se_profile, "se_profile"
                    )
                    st.success(
                        "Proizvodnja SE v profilu: "
                        f"{_format_slo_decimal(se_combined['SE proizvodnja'].sum())} kWh"
                    )
                except Exception as se_error:
                    import traceback
                    st.error(f"Napaka pri pripravi SE profila: {se_error}")
                    with st.expander("Tehnične podrobnosti napake"):
                        st.code(traceback.format_exc())
                    SE_csv_path = None
        else:
            SE_csv_path = None

    else:
        if uploaded_file is not None:
            try:
                user_timestamps_for_se = get_user_timestamps_from_uploaded_file(
                    uploaded_file, data_type
                )
                se_combined = build_zero_se_profile(user_timestamps_for_se)
                se_combined_unmasked = se_combined.copy()
                SE_csv_path = write_dataframe_to_stable_temp_csv(
                    se_combined, "zero_se_profile"
                )
            except Exception as zero_se_error:
                st.error(
                    "Ničelnega SE profila za battery-only analizo ni bilo mogoče "
                    f"pripraviti: {zero_se_error}"
                )
                SE_csv_path = None
        else:
            SE_csv_path = None

    if has_existing_se:
        existing_se_kw = reference_se_kw
        project_se_kw = (
            float(planned_additional_se_kw)
            if se_investment_mode == SE_INVESTMENT_KNOWN
            else 0.0
        )
        target_total_se_kw = existing_se_kw + project_se_kw
        needs_existing_se_reconstruction = existing_se_kw > 0.0
        reconstruct_gross_consumption = False  # V7 pripravi ločen scenarijski baseline v app.py.
        se_project_source = (
            "manual"
            if se_investment_mode == SE_INVESTMENT_KNOWN and project_se_kw > 0
            else ("optimizer" if optimize_se_requested else "none")
        )
    elif se_investment_mode == SE_INVESTMENT_KNOWN and wants_new_se:
        existing_se_kw = 0.0
        project_se_kw = float(planned_additional_se_kw)
        target_total_se_kw = project_se_kw
        needs_existing_se_reconstruction = False
        reconstruct_gross_consumption = False
        se_project_source = "manual"
    elif optimize_se_requested:
        existing_se_kw = 0.0
        project_se_kw = 0.0
        target_total_se_kw = 0.0
        needs_existing_se_reconstruction = False
        reconstruct_gross_consumption = False
        se_project_source = "optimizer"
    else:
        existing_se_kw = 0.0
        project_se_kw = 0.0
        target_total_se_kw = 0.0
        needs_existing_se_reconstruction = False
        reconstruct_gross_consumption = False
        se_project_source = "none"

    if reference_se_kw > 0:
        target_se_scale_factor = target_total_se_kw / reference_se_kw
    elif target_total_se_kw == 0:
        target_se_scale_factor = 1.0
    else:
        target_se_scale_factor = 0.0

    velikost_se = target_total_se_kw

    existing_se_ppa_generation_kwh = 0.0
    existing_se_ppa_settings_valid = True
    if existing_se_ppa_enabled:
        if (
            existing_se_reconstruction_profile is None
            or "SE proizvodnja" not in existing_se_reconstruction_profile.columns
        ):
            existing_se_ppa_settings_valid = False
            st.warning(
                "Za PPA obračun obstoječe SE naložite veljaven profil proizvodnje SE. "
                "Brez proizvodnega profila stroška EUR/MWh ni mogoče pravilno izračunati."
            )
        else:
            existing_se_ppa_generation_kwh = float(
                pd.to_numeric(
                    existing_se_reconstruction_profile["SE proizvodnja"], errors="coerce"
                ).fillna(0.0).clip(lower=0.0).sum()
            )
            if existing_se_ppa_generation_kwh <= 1e-9:
                existing_se_ppa_settings_valid = False
                st.warning(
                    "PPA je vključen, vendar je proizvodnja obstoječe SE v aktivnem "
                    "obdobju enaka 0 kWh. Preverite profil in datum vključitve SE."
                )
            else:
                ppa_preview_cost = (
                    existing_se_ppa_generation_kwh
                    * float(existing_se_ppa_price_eur_mwh)
                    / 1000.0
                )
                st.info(
                    "PPA obstoječe SE: "
                    f"{_format_slo_decimal(existing_se_ppa_generation_kwh / 1000.0)} MWh × "
                    f"{_format_slo_decimal(existing_se_ppa_price_eur_mwh)} EUR/MWh = "
                    f"{_format_slo_decimal(ppa_preview_cost)} EUR/leto."
                )

    if optimize_se_requested:
        st.info(
            "Referenčni profil SE je pripravljen za iskanje. Moč nove oziroma "
            "dodatne SE bo program določil v končnem primerjalnem izračunu."
        )

    if has_existing_se and project_se_kw > 0:
        st.caption(
            "Dodatna SE je simulirana z enako normalizirano obliko proizvodnje "
            "kot izbrani referenčni profil. Če bo dodatna SE imela drugačno "
            "orientacijo, uporabite ustrezen referenčni profil."
        )

    st.markdown("### 4. Baterija in način obratovanja")
    render_section_heading_with_icon(
        "Konfiguracija baterije",
        "battery_icon.png",
        fallback_icon="🔋",
    )

    fixed_bhee_requested = bhee_investment_mode == BHEE_INVESTMENT_KNOWN
    velikost_baterije = float(
        desired_bhee_capacity_kwh if fixed_bhee_requested else existing_bhee_capacity_kwh
    )
    moc_baterije = float(
        desired_bhee_power_kw if fixed_bhee_requested else existing_bhee_power_kw
    )
    backup_reserve_available = bool(
        velikost_baterije > 0.0 and not optimize_bhee_requested
    )
    backup_reserve_enabled = st.toggle(
        "Želim rezervirati del baterije za rezervno napajanje",
        value=False,
        disabled=not backup_reserve_available,
        key="bhee_backup_reserve_enabled",
        help=(
            "Možnost je na voljo samo, ko je skupna nazivna kapaciteta BHEE že določena. "
            "Rezervirana energija se ne uporablja v ekonomski optimizaciji."
        ),
    )
    max_backup_reserve_kwh = float(velikost_baterije) * 0.8
    if not backup_reserve_available:
        st.caption(
            "Rezervno napajanje lahko določite šele, ko je znana skupna kapaciteta BHEE."
        )
    backup_reserve_kwh = 0.0
    if backup_reserve_enabled and backup_reserve_available:
        backup_reserve_kwh = slo_number_text_input(
            "Rezervirana kapaciteta za rezervno napajanje (kWh)",
            key="bhee_backup_reserve_kwh",
            value=0.0,
            unit="kWh",
            min_value=0.0,
        )
        if backup_reserve_kwh > max_backup_reserve_kwh + 1e-9:
            st.error(
                "Rezervna kapaciteta presega fizično uporabno kapaciteto BHEE. "
                f"Največ je {max_backup_reserve_kwh:.2f} kWh pri območju SoC 10–90 %."
            )
            st.stop()
        capacity_info = battery_capacity_breakdown(
            velikost_baterije, backup_reserve_kwh, 0.8
        )
        st.caption(
            f"Uporabna kapaciteta pri SoC 10–90 %: {capacity_info.usable_kwh:.2f} kWh; "
            f"rezerva: {capacity_info.backup_reserve_kwh:.2f} kWh; "
            f"za analizo: {capacity_info.economic_kwh:.2f} kWh."
        )

    if fixed_bhee_requested:
        st.info(
            "Osnovna simulacija uporablja izbrano skupno BHEE "
            f"{_format_slo_decimal(moc_baterije)} kW / "
            f"{_format_slo_decimal(velikost_baterije)} kWh. "
            "Če se optimizira SE, bo ta baterija pri vseh preverjenih močeh SE ostala fiksna."
        )
    elif optimize_bhee_requested:
        if has_existing_bhee:
            st.info(
                "Osnovna simulacija uporablja obstoječo BHEE "
                f"{_format_slo_decimal(existing_bhee_power_kw)} kW / "
                f"{_format_slo_decimal(existing_bhee_capacity_kwh)} kWh. "
                "Priporočilni modul bo po obstoječi logiki preveril dodatno 2-urno BHEE."
            )
        else:
            st.caption(
                "Objekt trenutno nima BHEE. Osnovna simulacija se izvede z 0 kW / "
                "0 kWh, priporočilni modul pa poišče optimalno novo 2-urno BHEE."
            )
    else:
        st.caption(
            "Nova oziroma dodatna BHEE ni izbrana; v simulaciji ostane samo obstoječe stanje BHEE."
        )

    initialize_battery_mode_state()

    st.markdown(
        r"""
        <style>
        .battery-mode-detail {
            opacity: 0;
            max-height: 0;
            overflow: hidden;
            margin: 0 auto;
            padding: 0 12px;
            color: #D9E7F0;
            background: linear-gradient(135deg, rgba(13,28,43,0.98), rgba(17,40,58,0.98));
            border: 1px solid rgba(0,207,200,0.0);
            border-radius: 12px;
            font-size: 12.5px;
            line-height: 1.48;
            box-shadow: 0 12px 30px rgba(0,0,0,0.18);
            transform: translateY(-4px);
            transition: opacity 0.18s ease, max-height 0.22s ease, padding 0.22s ease, margin 0.22s ease, transform 0.18s ease, border-color 0.18s ease;
            pointer-events: none;
        }

        .st-key-battery_mode_standard_card:has(div[data-testid="stToggle"]:hover) .battery-mode-detail,
        .st-key-battery_mode_grid_card:has(div[data-testid="stToggle"]:hover) .battery-mode-detail,
        .st-key-battery_mode_peak_card:has(div[data-testid="stToggle"]:hover) .battery-mode-detail,
        .st-key-battery_mode_standard_card:has(div[data-testid="stToggle"]:focus-within) .battery-mode-detail,
        .st-key-battery_mode_grid_card:has(div[data-testid="stToggle"]:focus-within) .battery-mode-detail,
        .st-key-battery_mode_peak_card:has(div[data-testid="stToggle"]:focus-within) .battery-mode-detail {
            opacity: 1;
            max-height: 190px;
            margin-top: 8px;
            padding: 11px 12px;
            transform: translateY(0);
            border-color: rgba(0,207,200,0.42);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    standard_mode_help = (
        "BHEE se polni samo iz viškov sončne elektrarne, ki bi bili sicer oddani "
        "v omrežje. Nato se prazni za pokrivanje porabe objekta in zmanjšanje "
        "prevzema iz omrežja. V tem načinu se baterija ne polni iz omrežja in "
        "ne sledi tržnim cenam."
    )
    grid_mode_help = (
        "BHEE se lahko poleg viškov SE polni tudi iz omrežja v cenovno ugodnih "
        "oziroma nočnih intervalih. Energija se nato uporabi pozneje, ko je "
        "prevzem dražji ali je smiselno zmanjšati porabo iz omrežja. Upoštevani "
        "so izkoristki, SoC in omejitve moči baterije."
    )
    peak_mode_help = (
        "BHEE skuša omejiti visoke konice prevzema, predvsem v višji sezoni. "
        "Pred pričakovano konico se lahko pripravi tudi s polnjenjem iz omrežja, "
        "nato pa se prazni, ko bi moč presegla nastavljeno mejo. Glavni cilj je "
        "znižanje konic in omrežninskega stroška, ne cenovna arbitraža."
    )

    col1, col2, col3, col4 = st.columns(
        [1.35, 1.35, 1.45, 1.15]
    )

    with col1:
        with st.container(key="battery_mode_standard_card"):
            st.markdown(
                """
                <div style="text-align:center;font-size:16px;font-weight:bold;margin-bottom:5px;">
                    🔋 Standardni režim obratovanja<br>
                    <span style="color:#9FB2C1;font-size:13px;font-weight:normal;">
                        (polnjenje iz viškov SE in praznjenje za lastno porabo)
                    </span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            col_center = st.columns([1, 2, 1])[1]
            with col_center:
                standard_battery_mode = st.toggle(
                    "Vključi",
                    key="battery_mode_standard",
                    help=standard_mode_help,
                    on_change=select_battery_mode,
                    args=("standard",),
                )
            st.markdown(
                f'<div class="battery-mode-detail"><b>Kaj pomeni ta način?</b><br>{html.escape(standard_mode_help)}</div>',
                unsafe_allow_html=True,
            )

    with col2:
        with st.container(key="battery_mode_grid_card"):
            st.markdown(
                """
                <div style="text-align:center;font-size:16px;font-weight:bold;margin-bottom:5px;">
                    ⚡ Polnjenje tudi iz omrežja<br>
                    <span style="color:#9FB2C1;font-size:13px;font-weight:normal;">
                        (nočno oziroma cenovno ugodno polnjenje)
                    </span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            col_center = st.columns([1, 2, 1])[1]
            with col_center:
                grid_to_HEE = st.toggle(
                    "Vključi",
                    key="grid_toggle",
                    help=grid_mode_help,
                    on_change=select_battery_mode,
                    args=("grid",),
                )
            st.markdown(
                f'<div class="battery-mode-detail"><b>Kaj pomeni ta način?</b><br>{html.escape(grid_mode_help)}</div>',
                unsafe_allow_html=True,
            )

    with col3:
        with st.container(key="battery_mode_peak_card"):
            st.markdown(
                """
                <div style="text-align:center;font-size:16px;font-weight:bold;margin-bottom:5px;">
                    📉 Rezanje konic v višji sezoni<br>
                    <span style="color:#9FB2C1;font-size:13px;font-weight:normal;">
                        (BHEE se pripravi tudi s polnjenjem iz omrežja)
                    </span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            col_center = st.columns([1, 2, 1])[1]
            with col_center:
                hybrid_peak_sh = st.toggle(
                    "Vključi",
                    key="hybrid_shaving",
                    help=peak_mode_help,
                    on_change=select_battery_mode,
                    args=("peak",),
                )
            st.markdown(
                f'<div class="battery-mode-detail"><b>Kaj pomeni ta način?</b><br>{html.escape(peak_mode_help)}</div>',
                unsafe_allow_html=True,
            )

            if hybrid_peak_sh:
                peak_shaving_power = st.number_input(
                    "Meja konične moči (kW)",
                    min_value=0.0,
                    value=max(5.0, float(prikljucna_moc) * 0.8),
                    step=0.1,
                    key="peak_shaving_input",
                )
            else:
                peak_shaving_power = 0.0

    with col4:
        sensitivity_percent = st.number_input(
            "Občutljivostna analiza (+/- %)",
            min_value=0.0,
            max_value=100.0,
            step=1.0,
            value=10.0,
        )

    has_any_se_after_project = target_total_se_kw > 0.0
    if not has_any_se_after_project and standard_battery_mode:
        st.warning(
            "Standardni režim brez SE ne more delovati, ker baterija nima vira "
            "za polnjenje. Za battery-only analizo izberite polnjenje iz omrežja, "
            "rezanje konic ali dinamični cenovni model."
        )

    st.markdown("### 5. Omrežnina in omejitve omrežja")
    config_col1, config_col2 = st.columns(2)

    with config_col1:
        st.header("Priključna moč", divider="orange")
        st.metric(
            "Uporabljena priključna moč",
            f"{_format_slo_decimal(prikljucna_moc)} kW",
        )
        st.caption(
            "Priključna moč je določena v razdelku 'Trenutno stanje in cilj investicije'."
        )

    with config_col2:
        st.header("Omejitve prevzema in oddaje iz omrežja", divider="orange")
        has_grid_limits = st.toggle(
            "Objekt ima omejitve prevzema in oddaje iz omrežja",
            value=False,
            key="has_grid_limits",
        )
        if has_grid_limits:
            omejitve_prevzema = st.number_input(
                "Moč omejitve pri prevzemu iz omrežja (kW)",
                min_value=0.0,
                step=0.1,
                value=float(prikljucna_moc),
            )
            omejitve_oddaje = st.number_input(
                "Moč omejitve pri oddaji v omrežje (kW)",
                min_value=0.0,
                step=0.1,
                value=float(prikljucna_moc),
            )
        else:
            omejitve_prevzema = 999999.0
            omejitve_oddaje = 999999.0
            st.caption("Omejitve niso vključene.")

    with st.expander("Ročno določene omrežninske moči", expanded=False):
        st.caption("Če ročnih moči ne nastavite, se za izračun uporabijo samodejno ocenjene moči iz 15-minutnega profila posameznega scenarija.")

        manual_base_powers = st.toggle("Ročno nastavi moči za obstoječe stanje", value=False, key="manual_base_powers")
        if manual_base_powers:
            st.header("Trenutna Dogovorjena Moč po Časovnih Blokih", divider = "orange")
            col1, col2 = st.columns(2)
            with col1:
                cb_1_power = st.number_input("Časovni blok 1 Moč (kW)", min_value=0.0, step=0.1, key="cb_1_power", value=cb_1_power_default)
            with col2:
                cb_2_power = st.number_input("Časovni blok 2 Moč (kW)", min_value=cb_1_power, step=0.1, key="cb_2_power", value=max(cb_2_power_default, cb_1_power))
        else:
            cb_1_power = cb_1_power_default
            cb_2_power = cb_2_power_default

        # Model netiranja ni del poslovne cenovne poti, vendar osnovni backend
        # zaradi združljivosti še pričakuje ti dve vrednosti.
        manual_hse_powers = False
        cb_1_power_HSE = 0.0
        cb_2_power_HSE = 0.0

        manual_fix_powers = st.toggle("Ročno nastavi moči za samooskrbo z zmanjšanjem prevzema iz omrežja", value=False, key="manual_fix_powers")
        if manual_fix_powers:
            st.header("Dogovorjena moč po časovnih blokih za samooskrbo z zmanjšanjem prevzema iz omrežja")
            col1, col2 = st.columns(2)
            with col1:
                cb_1_power_Fix = st.number_input("Časovni blok 1 Moč (kW)", min_value=0.0, step=0.1, key="cb_1_power_Fix", value=5.0)
            with col2:
                cb_2_power_Fix = st.number_input("Časovni blok 2 Moč (kW)", min_value=cb_1_power_Fix, step=0.1, key="cb_2_power_Fix", value=max(5.0, cb_1_power_Fix))
        else:
            cb_1_power_Fix = 0.0
            cb_2_power_Fix = 0.0

        manual_dyn_powers = st.toggle("Ročno nastavi moči za cenovno optimizacijo baterije", value=False, key="manual_dyn_powers")
        if manual_dyn_powers:
            st.header("Dogovorjena moč po časovnih blokih za cenovno optimizacijo baterije")
            col1, col2 = st.columns(2)
            with col1:
                cb_1_power_Dyn = st.number_input("Časovni blok 1 Moč (kW)", min_value=0.0, step=0.1, key="cb_1_power_Dyn", value=5.0)
            with col2:
                cb_2_power_Dyn = st.number_input("Časovni blok 2 Moč (kW)", min_value=cb_1_power_Dyn, step=0.1, key="cb_2_power_Dyn", value=max(5.0, cb_1_power_Dyn))
        else:
            cb_1_power_Dyn = 0.0
            cb_2_power_Dyn = 0.0

        if uploaded_file is not None and manual_base_powers:
            st.caption("Privzete vrednosti za obstoječe stanje so ocenjene iz naloženega profila po povprečju 5 največjih 15-minutnih moči. Za bloke 2-5 je uporabljen največji ocenjeni nivo.")

    with st.expander("Nastavitve cen", expanded=False):
        st.header("💸 Cene električne energije", divider="orange")
        energy_contract = render_energy_contract_inputs()
        try:
            validate_contract(energy_contract)
            price_settings_valid = not (
                energy_contract.contract_type == ContractType.PROFILE_HEDGE_SPOT
                and energy_contract.contract_profile is None
            )
            price_settings_valid = (
                price_settings_valid and existing_se_ppa_settings_valid
            )
        except (TypeError, ValueError) as error:
            st.error(f"Nastavitve pogodbe niso veljavne: {error}")
            price_settings_valid = False

    # Stari cenovni argumenti ostanejo samo zaradi združljivosti podpisov
    # simulacijskih funkcij; v ekonomskem izračunu se ne uporabljajo več.
    visoka_T_cena = 0.0
    mala_T_cena = 0.0
    enotna_T_cena = 0.0
    hse_nakup_cena = 0.0
    hse_odkup_cena = 0.0
    fixed_nakup_cena = 0.0
    fixed_odkup_cena = 0.0
    legacy_spot_surcharge = (
        energy_contract.spot_import_markup_eur_mwh
        if (
            energy_contract.contract_type == ContractType.SPOT
            and energy_contract.spot_import_adjustment_type == SpotAdjustmentType.ABSOLUTE
        )
        else 0.0
    )
    flex_fee_cena = surcharge_eur_per_kwh(legacy_spot_surcharge)


#    if uploaded_SE_file:
#        with tempfile.NamedTemporaryFile(delete=False, suffix=".csv") as tmp_file:
#            tmp_file.write(uploaded_SE_file.read())
#            SE_csv_path = tmp_file.name

    simulation_args = {
        "report_customer_name": customer_name,
        "report_metering_point_id": metering_point_id,
        "user_csv_path": None,
        "SE_csv_path": SE_csv_path,
        "data_type": data_type,
        "user_group": user_group,
        "ken_user_group": ken_user_group,
        "ken_ove_spte_group": ken_ove_spte_group,
        "ken_ove_spte_znizani": ken_ove_spte_znizani,
        "heat_pump_power": heat_pump_power,
        "heat_pump_profile_type": heat_pump_profile_type,
        "heat_pump_profile_path": heat_pump_profile_path,
        "heat_pump_profile_sha256": heat_pump_profile_sha256,
        "heat_pump_enabled": heat_pump_enabled,
        "hp_profile_status": hp_profile_status,
        "hp_additional_confirmed": hp_additional_confirmed,
        "heat_pump_profile_valid": heat_pump_profile_valid,
        "heat_pump_annual_consumption_kwh": heat_pump_annual_consumption_kwh,
        "heat_pump_peak_electric_kw": heat_pump_peak_electric_kw,
        "ev_annual_km": ev_annual_km,
        "imported_ev_profile": imported_ev_profile,
        "imported_ev_hash": imported_ev_hash,
        "ev_charger_count": ev_charger_count,
        "ev_fleet_enabled": ev_fleet_enabled,
        "ev_enabled": ev_enabled,
        "ev_profile_valid": ev_profile_valid,
        "ev_annual_consumption_kwh": ev_annual_consumption_kwh,
        "ev_peak_charging_kw": ev_peak_charging_kw,
        "ev_charging_hours": ev_charging_hours,
        "ev_reference_event_count": ev_reference_event_count,
        "velikost_se": velikost_se,
        "velikost_baterije": velikost_baterije,
            "backup_reserve_kwh": backup_reserve_kwh,
        "moc_baterije": moc_baterije,
        "sensitivity_percent": sensitivity_percent,
        "grid_to_HEE": grid_to_HEE,
        "hybrid_peak_sh": hybrid_peak_sh,
        "peak_shaving_power": peak_shaving_power,
        "prikljucna_moc": prikljucna_moc,
        "data_scale": data_scale,
        "cb_1_power": cb_1_power,
        "cb_2_power": cb_2_power,
        "cb_3_power": cb_2_power,
        "cb_4_power": cb_2_power,
        "cb_5_power": cb_2_power,
        "cb_1_power_HSE": cb_1_power_HSE,
        "cb_2_power_HSE": cb_2_power_HSE,
        "cb_3_power_HSE": cb_2_power_HSE,
        "cb_4_power_HSE": cb_2_power_HSE,
        "cb_5_power_HSE": cb_2_power_HSE,
        "cb_1_power_Dyn": cb_1_power_Dyn,
        "cb_2_power_Dyn": cb_2_power_Dyn,
        "cb_3_power_Dyn": cb_2_power_Dyn,
        "cb_4_power_Dyn": cb_2_power_Dyn,
        "cb_5_power_Dyn": cb_2_power_Dyn,
        "cb_1_power_Fix": cb_1_power_Fix,
        "cb_2_power_Fix": cb_2_power_Fix,
        "cb_3_power_Fix": cb_2_power_Fix,
        "cb_4_power_Fix": cb_2_power_Fix,
        "cb_5_power_Fix": cb_2_power_Fix,
        "manual_base_powers": manual_base_powers,
        "manual_hse_powers": manual_hse_powers,
        "manual_dyn_powers": manual_dyn_powers,
        "manual_fix_powers": manual_fix_powers,
        "visoka_T_cena": visoka_T_cena,
        "mala_T_cena": mala_T_cena,
        "hse_nakup_cena": hse_nakup_cena,
        "hse_odkup_cena": hse_odkup_cena,
        "fixed_nakup_cena": fixed_nakup_cena,
        "fixed_odkup_cena": fixed_odkup_cena,
        "enotna_T_cena": enotna_T_cena,
        "flex_fee_cena": flex_fee_cena,
        "spot_surcharge_eur_mwh": float(legacy_spot_surcharge),
        "energy_contract": energy_contract,
        "analysis_mode": analysis_mode,
        "known_solution_mode": known_solution_mode,
        "optimize_solution_mode": optimize_solution_mode,
        "se_investment_mode": se_investment_mode,
        "bhee_investment_mode": bhee_investment_mode,
        "optimize_se_requested": optimize_se_requested,
        "optimize_bhee_requested": optimize_bhee_requested,
        "desired_bhee_power_kw": desired_bhee_power_kw,
        "desired_bhee_capacity_kwh": desired_bhee_capacity_kwh,
        "roof_type": roof_type,
        "include_pv_optimizers": include_pv_optimizers,
        "price_settings_valid": price_settings_valid,
        "omejitve_oddaje": omejitve_oddaje,
        "omejitve_prevzema": omejitve_prevzema,
        "reconstruct_gross_consumption": reconstruct_gross_consumption,
        "has_existing_se": has_existing_se,
        "existing_se_kw": existing_se_kw,
        "project_se_kw": project_se_kw,
        "target_total_se_kw": target_total_se_kw,
        "target_se_scale_factor": target_se_scale_factor,
        "reference_se_kw": reference_se_kw,
        "se_project_source": se_project_source,
        "annual_consumption_for_se_kwh": annual_consumption_for_se_kwh,
        "estimated_se_uncapped_kw": estimated_se_uncapped_kw,
        "estimated_se_cap_kw": estimated_se_cap_kw,
        "has_existing_bhee": has_existing_bhee,
        "existing_bhee_power_kw": existing_bhee_power_kw,
        "existing_bhee_capacity_kwh": existing_bhee_capacity_kwh,
        "existing_se_profile_source": existing_se_profile_source,
        "existing_se_activation_date": str(existing_se_activation_date),
        "existing_se_commercial_model": existing_se_commercial_model,
        "existing_se_ppa_enabled": bool(existing_se_ppa_enabled),
        "existing_se_ppa_price_eur_mwh": float(existing_se_ppa_price_eur_mwh),
        "existing_se_ppa_generation_kwh": float(existing_se_ppa_generation_kwh),
        "existing_bhee_profile_source": existing_bhee_profile_source,
        "existing_bhee_activation_date": str(existing_bhee_activation_date),
        "existing_bhee_present_full_year": bool(existing_bhee_present_full_year),
        "existing_bhee_soc_min_pct": float(existing_bhee_soc_min_pct),
        "existing_bhee_soc_max_pct": float(existing_bhee_soc_max_pct),
        "existing_bhee_soc_initial_pct": float(existing_bhee_soc_initial_pct),
        # Začetni SoC na datum vključitve uporabimo samo pri delno-letni obstoječi BHEE.
        # Tako celoletni primeri ohranijo obstoječe računsko vedenje.
        "existing_bhee_apply_initial_soc_on_activation": bool(
            has_existing_bhee and not existing_bhee_present_full_year
        ),
        "reconstruct_existing_bhee": reconstruct_existing_bhee,
        "scenario_baseline_csv_path": None,
        # Prvi aktiven BHEE interval je 00:00-00:15 na izbrani datum.
        "existing_bhee_active_from_ts": (
            pd.Timestamp(existing_bhee_activation_date) + pd.Timedelta(minutes=15)
        ).isoformat() if has_existing_bhee else None,
    }

    st.markdown("### 6. Priprava vhodnih podatkov in grafov")
    st.caption(
        "Najprej izpolnite tehnične podatke in naložite datoteke. Profili, rekonstrukcije "
        "in vhodni grafi se pripravijo šele po kliku spodnjega gumba."
    )

    if uploaded_file:
        technical_signature_payload = {
            "uploaded_user_sha256": hashlib.sha256(uploaded_file.getvalue()).hexdigest(),
            "data_type": data_type,
            "user_group": user_group,
            "heat_pump_power": float(heat_pump_power),
            "heat_pump_profile_type": heat_pump_profile_type,
            "heat_pump_profile_sha256": heat_pump_profile_sha256,
            "heat_pump_enabled": bool(heat_pump_enabled),
            "hp_profile_status": hp_profile_status,
            "hp_additional_confirmed": bool(hp_additional_confirmed),
            "ev_enabled": bool(ev_enabled),
            "ev_annual_km": float(ev_annual_km),
            "imported_ev_hash": imported_ev_hash,
            "ev_charger_count": int(ev_charger_count),
            "velikost_se": float(velikost_se),
            "velikost_baterije": float(velikost_baterije),
            "moc_baterije": float(moc_baterije),
            "backup_reserve_kwh": float(backup_reserve_kwh),
            "grid_to_HEE": bool(grid_to_HEE),
            "hybrid_peak_sh": bool(hybrid_peak_sh),
            "peak_shaving_power": float(peak_shaving_power),
            "data_scale": float(data_scale),
            "has_existing_se": bool(has_existing_se),
            "existing_se_kw": float(existing_se_kw),
            "existing_se_profile_source": existing_se_profile_source,
            "has_existing_bhee": bool(has_existing_bhee),
            "existing_bhee_power_kw": float(existing_bhee_power_kw),
            "existing_bhee_capacity_kwh": float(existing_bhee_capacity_kwh),
            "existing_bhee_profile_source": existing_bhee_profile_source,
            "reconstruct_existing_bhee": bool(reconstruct_existing_bhee),
            "existing_bhee_soc_min_pct": float(existing_bhee_soc_min_pct),
            "existing_bhee_soc_max_pct": float(existing_bhee_soc_max_pct),
            "existing_bhee_soc_initial_pct": float(existing_bhee_soc_initial_pct),
        }
        technical_signature = hashlib.sha256(
            repr(sorted(technical_signature_payload.items())).encode("utf-8")
        ).hexdigest()
        prepared_payload = st.session_state.get("prepared_input_payload")
        prepared_is_current = bool(
            prepared_payload and prepared_payload.get("signature") == technical_signature
        )
        prepare_inputs_clicked = st.button(
            "📊 Potrdi vhodne podatke in pripravi analizo",
            key="prepare_input_analysis",
            use_container_width=True,
            type="primary",
        )
        if not prepared_is_current and not prepare_inputs_clicked:
            if prepared_payload is not None:
                st.warning(
                    "Tehnični vhodni podatki so bili spremenjeni. Ponovno potrdite vhodne "
                    "podatke, preden zaženete simulacijo."
                )
            else:
                st.info(
                    "Obdelava datotek in risanje grafov se še nista začela. Ko so vsi "
                    "tehnični podatki pripravljeni, kliknite zgornji gumb."
                )
            st.stop()
        if prepared_is_current and not prepare_inputs_clicked:
            df_input = prepared_payload["df_input"].copy()
            df_measured_original = prepared_payload["df_measured_original"].copy()
            st.session_state["clean_user_profile_df"] = df_input.copy()
            simulation_args.update(prepared_payload.get("simulation_arg_updates", {}))
            cached_breakdown = prepared_payload.get("current_state_breakdown_df")
            if cached_breakdown is not None:
                st.session_state["current_state_breakdown_df"] = cached_breakdown.copy()
            else:
                st.session_state.pop("current_state_breakdown_df", None)
            st.session_state["current_state_breakdown_sources"] = dict(
                prepared_payload.get("current_state_breakdown_sources", {})
            )
        else:
            df_input = load_clean_user_profile_from_bytes(
                uploaded_file.getvalue(),
                data_type,
            ).copy()

            user_csv_path = write_dataframe_to_stable_temp_csv(
                df_input,
                "user_profile" + ("_hp_" + heat_pump_profile_sha256[:16] if heat_pump_enabled else ""),
            )
            simulation_args["user_csv_path"] = user_csv_path

            df_input = df_input.copy()

            df_input["Energija A+"] = pd.to_numeric(
                df_input["Energija A+"].astype(str).str.replace(",", ".", regex=False),
                errors="coerce"
            ).fillna(0.0)

            df_input["Energija A-"] = pd.to_numeric(
                df_input["Energija A-"].astype(str).str.replace(",", ".", regex=False),
                errors="coerce"
            ).fillna(0.0)

            df_input["Energija A+"] *= data_scale
            df_input["Osnovna Energija A+"] = df_input["Energija A+"]
            df_input["Osnovna Energija A-"] = df_input["Energija A-"]

            # Originalni izmerjeni profil hranimo ločeno. Rekonstrukcija SE/BHEE
            # ne sme nikoli prepisati prikaza ali stroška trenutnega stanja.
            df_measured_original = df_input.copy()

            if float(heat_pump_power) > 0.0:
                try:
                    hp_profile_df = build_heat_pump_profile_for_timestamps(
                        df_input["Časovna značka"],
                        heat_pump_power,
                        heat_pump_profile_path,
                    )
                    df_input["HP_factor"] = hp_profile_df["HP_factor"].to_numpy()
                    df_input["Toplotna črpalka moč (kW)"] = hp_profile_df[
                        "Toplotna črpalka moč (kW)"
                    ].to_numpy()
                    df_input["HP_scaled"] = hp_profile_df["HP_scaled"].to_numpy()
                    df_input["Toplotna črpalka (kWh)"] = hp_profile_df[
                        "Toplotna črpalka (kWh)"
                    ].to_numpy()
                except Exception as hp_alignment_error:
                    heat_pump_profile_valid = False
                    simulation_args["heat_pump_profile_valid"] = False
                    df_input["HP_factor"] = 0.0
                    df_input["Toplotna črpalka moč (kW)"] = 0.0
                    df_input["HP_scaled"] = 0.0
                    df_input["Toplotna črpalka (kWh)"] = 0.0
                    st.error(
                        "Profila TČ ni mogoče poravnati z uporabniškim profilom: "
                        f"{hp_alignment_error}"
                    )
            else:
                df_input["HP_factor"] = 0.0
                df_input["Toplotna črpalka moč (kW)"] = 0.0
                df_input["HP_scaled"] = 0.0
                df_input["Toplotna črpalka (kWh)"] = 0.0

            if ev_enabled and (float(ev_annual_km) > 0.0 or imported_ev_profile is not None):
                try:
                    if imported_ev_profile is not None:
                        ev_profile_df = build_imported_ev_profile(df_input["Časovna značka"], imported_ev_profile)
                    elif ev_charger_count == 1:
                        ev_profile_df = build_ev_charging_profile_for_timestamps(
                            df_input["Časovna značka"],
                            ev_annual_km,
                            Constants.EV_REFERENCE_EVENTS_PATH,
                        )
                    else:
                        ev_profile_df = build_ev_fleet_profile_for_timestamps(
                            df_input["Časovna značka"],
                            float(ev_annual_km) * float(ev_charger_count),
                            ev_charger_count,
                        )
                    df_input["EV moč polnjenja (kW)"] = ev_profile_df[
                        "EV moč polnjenja (kW)"
                    ].to_numpy()
                    df_input["EV_scaled"] = ev_profile_df["EV_scaled"].to_numpy()
                    df_input["EV polnjenje (kWh)"] = ev_profile_df[
                        "EV polnjenje (kWh)"
                    ].to_numpy()
                except Exception as ev_alignment_error:
                    ev_profile_valid = False
                    simulation_args["ev_profile_valid"] = False
                    df_input["EV moč polnjenja (kW)"] = 0.0
                    df_input["EV_scaled"] = 0.0
                    df_input["EV polnjenje (kWh)"] = 0.0
                    st.error(
                        "Profila EV ni mogoče poravnati z uporabniškim profilom: "
                        f"{ev_alignment_error}"
                    )
            else:
                df_input["EV moč polnjenja (kW)"] = 0.0
                df_input["EV_scaled"] = 0.0
                df_input["EV polnjenje (kWh)"] = 0.0

            hp_energy_for_profile = pd.to_numeric(
                df_input["Toplotna črpalka (kWh)"],
                errors="coerce",
            ).fillna(0.0)
            ev_energy_for_profile = pd.to_numeric(
                df_input["EV polnjenje (kWh)"],
                errors="coerce",
            ).fillna(0.0)
            total_additional_energy = hp_energy_for_profile + ev_energy_for_profile

            if float(total_additional_energy.abs().sum()) > 1e-9:
                # Dodatna poraba najprej zmanjša sočasno oddajo A-, šele preostanek
                # poveča prevzem A+. TČ in EV se prištejeta samo enkrat.
                net_grid_exchange_with_loads = (
                    df_input["Osnovna Energija A+"]
                    - df_input["Osnovna Energija A-"]
                    + total_additional_energy
                )
                df_input["Energija A+"] = net_grid_exchange_with_loads.clip(lower=0.0)
                df_input["Energija A-"] = (-net_grid_exchange_with_loads).clip(lower=0.0)
            else:
                df_input["Energija A+"] = df_input["Osnovna Energija A+"]
                df_input["Energija A-"] = df_input["Osnovna Energija A-"]

            # Za glavno simulacijo ostane začasni CSV brez TČ in EV; main.py ju doda
            # iz istih referenčnih profilov, zato ni dvojnega prištevanja.

            # --- V7: ločeno trenutno stanje in scenarijski baseline -----------------
            # Trenutno stanje vedno ostane originalni izmerjeni A+/A-. Za simulirane
            # scenarije po potrebi pripravimo ločen baseline brez vpliva obstoječe SE/BHEE.
            st.session_state["clean_user_profile_df"] = df_input.copy()
            simulation_args["scenario_baseline_csv_path"] = None
            simulation_args["reconstruct_gross_consumption"] = False

            current_breakdown_df = df_measured_original.copy().reset_index(drop=True)
            current_breakdown_df["Časovna značka"] = pd.to_datetime(
                current_breakdown_df["Časovna značka"], errors="coerce"
            )

            try:
                recon_ts = pd.to_datetime(
                    df_measured_original["Časovna značka"], errors="coerce"
                ).reset_index(drop=True)
                a_plus_hist = pd.to_numeric(
                    df_measured_original["Energija A+"], errors="coerce"
                ).fillna(0.0).reset_index(drop=True)
                a_minus_hist = pd.to_numeric(
                    df_measured_original["Energija A-"], errors="coerce"
                ).fillna(0.0).reset_index(drop=True)

                n_recon = len(a_plus_hist)
                if has_existing_se:
                    if (
                        existing_se_reconstruction_profile is None
                        or "SE proizvodnja" not in existing_se_reconstruction_profile.columns
                    ):
                        raise ValueError(
                            "Objekt ima obstoječo SE, vendar manjka veljaven profil za rekonstrukcijo."
                        )
                    pv_recon = pd.to_numeric(
                        existing_se_reconstruction_profile["SE proizvodnja"],
                        errors="coerce",
                    ).fillna(0.0).reset_index(drop=True)
                    n_recon = min(n_recon, len(pv_recon))
                else:
                    pv_recon = pd.Series(np.zeros(n_recon), dtype=float)

                recon_ts = recon_ts.iloc[:n_recon].reset_index(drop=True)
                a_plus_hist = a_plus_hist.iloc[:n_recon].reset_index(drop=True)
                a_minus_hist = a_minus_hist.iloc[:n_recon].reset_index(drop=True)
                pv_recon = pv_recon.iloc[:n_recon].reset_index(drop=True)

                # Baseline brez BHEE. Pri obstoječi SE ohranimo dosedanjo konzervativno
                # rekonstrukcijo lastne porabe; datum aktivacije je že v pv_recon maskiran.
                if has_existing_se and existing_se_kw > 0:
                    estimated_self_from_se = (pv_recon - a_minus_hist).clip(lower=0.0)
                    gross_baseline = (a_plus_hist + estimated_self_from_se).clip(lower=0.0)
                else:
                    estimated_self_from_se = pd.Series(np.zeros(n_recon), dtype=float)
                    gross_baseline = a_plus_hist.copy()

                bhee_charge = pd.Series(np.zeros(n_recon), dtype=float)
                bhee_discharge = pd.Series(np.zeros(n_recon), dtype=float)
                bhee_soc_pct = pd.Series(np.nan, index=pd.RangeIndex(n_recon), dtype=float)
                bhee_source_kind = None

                if reconstruct_existing_bhee:
                    if existing_bhee_power_kw <= 0 or existing_bhee_capacity_kwh <= 0:
                        raise ValueError(
                            "Za rekonstrukcijo BHEE morata biti moč in kapaciteta večji od 0."
                        )
                    if existing_bhee_soc_min_pct >= existing_bhee_soc_max_pct:
                        raise ValueError("Minimalni SoC mora biti manjši od maksimalnega SoC.")
                    if not (
                        existing_bhee_soc_min_pct
                        <= existing_bhee_soc_initial_pct
                        <= existing_bhee_soc_max_pct
                    ):
                        raise ValueError("Začetni SoC mora biti med minimalnim in maksimalnim SoC.")

                    bhee_active_mask = _activation_mask_for_user_timestamps(
                        recon_ts, existing_bhee_activation_date
                    ).reset_index(drop=True)
                    charge_eff_frac = existing_bhee_charge_eff_pct / 100.0
                    discharge_eff_frac = existing_bhee_discharge_eff_pct / 100.0

                    if existing_bhee_profile_source == EXISTING_BHEE_SOURCE_MEASURED:
                        if (
                            existing_bhee_telemetry_file_bytes is None
                            or existing_bhee_telemetry_timestamp_col is None
                            or existing_bhee_telemetry_power_col is None
                        ):
                            raise ValueError(
                                "Izbrana je dejanska telemetrija BHEE, vendar datoteka oziroma stolpci niso določeni."
                            )
                        telemetry_df = _read_uploaded_profile_table(
                            existing_bhee_telemetry_file_bytes,
                            existing_bhee_telemetry_filename,
                        )
                        signed_values, telemetry_active_mask = _align_measured_series_to_user_timestamps(
                            telemetry_df,
                            existing_bhee_telemetry_timestamp_col,
                            existing_bhee_telemetry_power_col,
                            recon_ts,
                            source_time_convention=existing_bhee_telemetry_time_convention,
                            activation_date=existing_bhee_activation_date,
                            allow_missing_after_activation=False,
                        )
                        bhee_charge, bhee_discharge = _bhee_flows_from_signed_values(
                            signed_values,
                            existing_bhee_telemetry_unit,
                            existing_bhee_telemetry_sign,
                        )
                        measured_recon = reconstruct_measured_battery_baseline(
                            a_plus_hist,
                            a_minus_hist,
                            pv_recon,
                            bhee_charge,
                            bhee_discharge,
                        )
                        gross_baseline = pd.Series(
                            measured_recon["Bruto poraba objekta"].to_numpy(), dtype=float
                        )
                        bhee_source_kind = "measured"

                        if (
                            existing_bhee_telemetry_soc_col
                            and existing_bhee_telemetry_soc_col != "Ni na voljo"
                        ):
                            soc_values, _ = _align_measured_series_to_user_timestamps(
                                telemetry_df,
                                existing_bhee_telemetry_timestamp_col,
                                existing_bhee_telemetry_soc_col,
                                recon_ts,
                                source_time_convention=existing_bhee_telemetry_time_convention,
                                activation_date=existing_bhee_activation_date,
                                allow_missing_after_activation=False,
                            )
                            if existing_bhee_telemetry_soc_unit == "kWh":
                                bhee_soc_pct = (
                                    soc_values / max(float(existing_bhee_capacity_kwh), 1e-9) * 100.0
                                )
                            else:
                                bhee_soc_pct = soc_values.astype(float)
                            bhee_soc_pct.loc[~telemetry_active_mask.reset_index(drop=True)] = np.nan
                            bhee_soc_pct = bhee_soc_pct.clip(lower=0.0, upper=100.0)
                        else:
                            bhee_soc_pct = _estimate_soc_pct_from_bhee_flows(
                                bhee_charge,
                                bhee_discharge,
                                existing_bhee_capacity_kwh,
                                telemetry_active_mask,
                                existing_bhee_soc_initial_pct,
                                existing_bhee_soc_min_pct,
                                existing_bhee_soc_max_pct,
                                charge_eff_frac,
                                discharge_eff_frac,
                            )
                    else:
                        active_indices = np.flatnonzero(bhee_active_mask.to_numpy())
                        if len(active_indices) > 0:
                            first_active = int(active_indices[0])
                            active_slice = slice(first_active, n_recon)
                            if existing_bhee_reconstruction_mode == "Samooskrba":
                                recon_active = reconstruct_self_consumption_baseline(
                                    a_plus_hist.iloc[active_slice],
                                    a_minus_hist.iloc[active_slice],
                                    pv_recon.iloc[active_slice],
                                    existing_bhee_power_kw,
                                    existing_bhee_capacity_kwh,
                                    charge_eff=charge_eff_frac,
                                    discharge_eff=discharge_eff_frac,
                                    soc_min=existing_bhee_soc_min_pct / 100.0,
                                    soc_max=existing_bhee_soc_max_pct / 100.0,
                                    initial_soc=existing_bhee_soc_initial_pct / 100.0,
                                )
                            else:
                                if not os.path.exists(DEFAULT_IDC_PRICES_PATH):
                                    raise ValueError(
                                        "Privzeta datoteka z IDC cenami ni najdena: "
                                        f"{DEFAULT_IDC_PRICES_PATH}"
                                    )
                                with open(DEFAULT_IDC_PRICES_PATH, "rb") as idc_file:
                                    idc_prices_recon = load_idc_prices_xlsx(idc_file.read())
                                recon_active = reconstruct_dynamic_baseline(
                                    a_plus_hist.iloc[active_slice],
                                    a_minus_hist.iloc[active_slice],
                                    pv_recon.iloc[active_slice],
                                    recon_ts.iloc[active_slice],
                                    idc_prices_recon,
                                    existing_bhee_power_kw,
                                    existing_bhee_capacity_kwh,
                                    charge_eff=charge_eff_frac,
                                    discharge_eff=discharge_eff_frac,
                                    soc_min=existing_bhee_soc_min_pct / 100.0,
                                    soc_max=existing_bhee_soc_max_pct / 100.0,
                                    initial_soc=existing_bhee_soc_initial_pct / 100.0,
                                )
                            gross_baseline.iloc[active_slice] = recon_active[
                                "Bruto poraba objekta"
                            ].to_numpy()
                            bhee_charge.iloc[active_slice] = recon_active[
                                "Sintetično polnjenje BHEE"
                            ].to_numpy()
                            bhee_discharge.iloc[active_slice] = recon_active[
                                "Sintetično praznjenje BHEE"
                            ].to_numpy()
                            bhee_soc_pct.iloc[active_slice] = (
                                recon_active["Sintetični SoC BHEE"].to_numpy()
                                / max(float(existing_bhee_capacity_kwh), 1e-9)
                                * 100.0
                            )
                        bhee_source_kind = "estimated"

                # Podatki za vizualno razčlenitev trenutnega stanja.
                current_breakdown_df = current_breakdown_df.iloc[:n_recon].copy()
                current_breakdown_df["Bruto poraba objekta"] = gross_baseline.to_numpy()
                current_breakdown_df["SE proizvodnja"] = pv_recon.to_numpy()
                current_breakdown_df["To Battery"] = bhee_charge.to_numpy()
                current_breakdown_df["Covered by Battery"] = bhee_discharge.to_numpy()
                current_breakdown_df["Battery Level"] = 0.0
                current_breakdown_df["Obstoječa BHEE SoC (%)"] = bhee_soc_pct.to_numpy()

                needs_scenario_baseline = bool(
                    (has_existing_se and existing_se_kw > 0.0) or reconstruct_existing_bhee
                )
                if needs_scenario_baseline:
                    baseline_input_for_sim = load_clean_user_profile_from_bytes(
                        uploaded_file.getvalue(), data_type
                    ).copy()
                    baseline_input_for_sim = baseline_input_for_sim.iloc[:n_recon].copy()
                    scale_safe = float(data_scale) if abs(float(data_scale)) > 1e-12 else 1.0
                    baseline_input_for_sim["Energija A+"] = gross_baseline.to_numpy() / scale_safe
                    baseline_input_for_sim["Energija A-"] = 0.0
                    scenario_baseline_path = write_dataframe_to_stable_temp_csv(
                        baseline_input_for_sim,
                        "scenario_baseline_without_existing_assets" + ("_hp_" + heat_pump_profile_sha256[:16] if heat_pump_enabled else ""),
                    )
                    simulation_args["scenario_baseline_csv_path"] = scenario_baseline_path
                    simulation_args["reconstruct_gross_consumption"] = False

                simulation_args["estimated_gross_consumption_kwh"] = float(
                    gross_baseline.sum() + total_additional_energy.iloc[:n_recon].sum()
                )
                st.session_state["current_state_breakdown_df"] = current_breakdown_df.copy()
                st.session_state["current_state_breakdown_sources"] = {
                    "se": (
                        "measured"
                        if existing_se_profile_source == EXISTING_SE_SOURCE_MEASURED
                        else "estimated"
                    ) if has_existing_se else None,
                    "bhee": bhee_source_kind,
                    "baseline": "reconstructed" if needs_scenario_baseline else None,
                }

                if needs_scenario_baseline:
                    st.success(
                        "Scenarijski baseline je pripravljen ločeno od trenutnega stanja. "
                        "Originalni user CSV ostaja nespremenjen; Dynamic/Samooskrba uporabljata "
                        "rekonstruirano porabo brez zgodovinskega vpliva obstoječih naprav."
                    )
            except Exception as gross_diag_error:
                simulation_args["scenario_baseline_csv_path"] = None
                simulation_args["reconstruct_gross_consumption"] = False
                simulation_args["estimated_gross_consumption_kwh"] = float(
                    pd.to_numeric(
                        df_measured_original["Energija A+"], errors="coerce"
                    ).fillna(0.0).sum()
                    + total_additional_energy.sum()
                )
                st.session_state.pop("current_state_breakdown_df", None)
                st.session_state.pop("current_state_breakdown_sources", None)
                st.warning(
                    "Rekonstrukcije trenutnega sistema ni bilo mogoče pripraviti: "
                    f"{gross_diag_error}"
                )

            prepared_update_keys = [
                "user_csv_path", "scenario_baseline_csv_path",
                "reconstruct_gross_consumption", "estimated_gross_consumption_kwh",
                "heat_pump_profile_valid", "ev_profile_valid",
            ]
            st.session_state["prepared_input_payload"] = {
                "signature": technical_signature,
                "df_input": df_input.copy(),
                "df_measured_original": df_measured_original.copy(),
                "simulation_arg_updates": {
                    key: simulation_args.get(key) for key in prepared_update_keys
                },
                "current_state_breakdown_df": (
                    st.session_state.get("current_state_breakdown_df").copy()
                    if isinstance(st.session_state.get("current_state_breakdown_df"), pd.DataFrame)
                    else None
                ),
                "current_state_breakdown_sources": dict(
                    st.session_state.get("current_state_breakdown_sources", {})
                ),
            }
            st.success(
                "Vhodni podatki so pripravljeni. Spodaj lahko pregledate grafe, nato "
                "vnesete cenike in zaženete primerjavo scenarijev."
            )

        st.markdown("### 7. Prikaz pripravljenih grafov")
        selected_graph_period = st.selectbox(
            "Izberi obdobje za prikaz grafov",
            list(GRAPH_PERIOD_OPTIONS.keys()),
            index=0,
            key="selected_graph_period",
        )

        # Razčlenitev se pokaže pred scenariji, da je jasno, kaj je merjeno in kaj ocenjeno.
        st.markdown("#### Trenutno stanje – razčlenitev profilov")
        st.caption(
            "Izmerjeni profil merilnega mesta ostane nedotaknjen. Profili SE/BHEE in baseline "
            "so označeni kot MERJENO, OCENJENO ali REKONSTRUIRANO glede na izbrani vir podatkov."
        )
        meter_fig = _plot_current_meter_profile(df_measured_original)
        if meter_fig is not None:
            _source_badge("Originalni A+/A− iz user CSV", "measured")
            st.plotly_chart(
                make_plotly_hover_readable(meter_fig),
                use_container_width=True,
                key="current_measured_meter_profile",
            )

        breakdown_df = st.session_state.get("current_state_breakdown_df")
        source_info = st.session_state.get("current_state_breakdown_sources", {})
        if breakdown_df is not None and not breakdown_df.empty:
            if source_info.get("baseline"):
                _source_badge(
                    "Poraba objekta pred vplivom obstoječe SE/BHEE",
                    source_info.get("baseline", "reconstructed"),
                )
                baseline_graph = filter_dataframe_for_graph(
                    breakdown_df, selected_graph_period
                )
                if not baseline_graph.empty:
                    st.plotly_chart(
                        make_plotly_hover_readable(
                            plot_baseline_consumption_profile(baseline_graph)
                        ),
                        use_container_width=True,
                        key="current_reconstructed_baseline_profile",
                    )

            if has_existing_se and float(pd.to_numeric(
                breakdown_df.get("SE proizvodnja", 0.0), errors="coerce"
            ).fillna(0.0).abs().sum()) > 1e-9:
                _source_badge(
                    "Dejanska proizvodnja SE" if source_info.get("se") == "measured"
                    else "Referenčni/sintetični profil obstoječe SE",
                    source_info.get("se", "estimated"),
                )
                se_graph_data = filter_dataframe_for_graph(
                    breakdown_df, selected_graph_period
                )
                se_fig_current = plot_solar_generation_profile(se_graph_data)
                if se_fig_current is not None:
                    st.plotly_chart(
                        make_plotly_hover_readable(se_fig_current),
                        use_container_width=True,
                        key="current_existing_se_profile",
                    )

            if has_existing_bhee and source_info.get("bhee"):
                _source_badge(
                    "Dejanska telemetrija obstoječe BHEE"
                    if source_info.get("bhee") == "measured"
                    else "Sintetično ocenjen zgodovinski profil obstoječe BHEE",
                    source_info.get("bhee", "estimated"),
                )
                bhee_graph_data = filter_dataframe_for_graph(
                    breakdown_df, selected_graph_period
                )
                bhee_power_fig = plot_battery_operation_profile(bhee_graph_data)
                if bhee_power_fig is not None:
                    st.plotly_chart(
                        make_plotly_hover_readable(bhee_power_fig),
                        use_container_width=True,
                        key="current_existing_bhee_power_profile",
                    )
                soc_fig_current = _plot_soc_percent_series(
                    breakdown_df,
                    "Obstoječa BHEE SoC (%)",
                    "SoC obstoječe BHEE",
                )
                if soc_fig_current is not None:
                    st.plotly_chart(
                        make_plotly_hover_readable(soc_fig_current),
                        use_container_width=True,
                        key="current_existing_bhee_soc_profile",
                    )
            elif has_existing_bhee and not reconstruct_existing_bhee:
                st.info(
                    "Obstoječa BHEE je vnesena, vendar njen zgodovinski profil ni ločeno prikazan, "
                    "ker rekonstrukcija BHEE ni vključena. Če je njen vpliv že v user CSV, vključite "
                    "možnost ‘User CSV že vključuje delovanje obstoječe BHEE’ in izberite dejansko telemetrijo ali sintetično oceno."
                )


        if float(heat_pump_power) > 0.0:
            st.subheader("Profil porabe toplotne črpalke")
            hp_graph_data = filter_dataframe_for_graph(
                df_input,
                selected_graph_period,
            )
            if hp_graph_data.empty:
                st.warning(
                    "Za izbrano obdobje ni podatkov profila toplotne črpalke."
                )
            else:
                fig_hp = plot_heat_pump_profile(hp_graph_data)
                fig_hp = make_plotly_hover_readable(fig_hp)
                st.plotly_chart(fig_hp, use_container_width=True)

        if ev_enabled and (float(ev_annual_km) > 0.0 or imported_ev_profile is not None):
            st.subheader(
                "Profil domačega polnjenja električnega vozila"
                if ev_charger_count == 1
                else "Agregiran profil polnjenja EV"
            )
            ev_graph_data = filter_dataframe_for_graph(
                df_input,
                selected_graph_period,
            )
            if ev_graph_data.empty:
                st.warning(
                    "Za izbrano obdobje ni podatkov profila polnjenja EV."
                )
            else:
                fig_ev = plot_ev_charging_profile(ev_graph_data)
                fig_ev.update_layout(
                    title="Profil polnjenja EV iz uvožene datoteke" if imported_ev_profile is not None else "Profil polnjenja EV",
                    xaxis_title="Datum in čas", yaxis_title="Povprečna moč polnjenja (kW)",
                )
                fig_ev = make_plotly_hover_readable(fig_ev)
                st.plotly_chart(fig_ev, use_container_width=True)

        has_hp_profile = float(heat_pump_power) > 0.0
        has_ev_profile = ev_enabled and (float(ev_annual_km) > 0.0 or imported_ev_profile is not None)
        if has_hp_profile and has_ev_profile:
            input_profile_title = "Vhodni profil z dodano TČ in polnjenjem EV"
        elif has_hp_profile:
            input_profile_title = "Vhodni profil z dodano TČ"
        elif has_ev_profile:
            input_profile_title = "Vhodni profil z dodanim polnjenjem EV"
        else:
            input_profile_title = "Vhodni podatki oziroma trenutno stanje"

        st.subheader(input_profile_title)

        df_input_graph = filter_dataframe_for_graph(
            df_input,
            selected_graph_period
        )

        if existing_hp_display_data is not None:
            hp_display_period = filter_dataframe_for_graph(
                existing_hp_display_data, selected_graph_period
            )
            if hp_display_period.empty:
                st.warning("V izbranem obdobju ni podatkov za razčlenitev obstoječe TČ.")
            else:
                st.caption(
                    "Ocenjena baza = vhodni prevzem − sintetična obstoječa TČ. "
                    "Graf je namenjen prikazu razčlenitve in ne spreminja vhodov simulacije."
                )
                fig = _plot_existing_hp_breakdown(hp_display_period)
                st.plotly_chart(fig, use_container_width=True, key="existing_hp_interval_breakdown")
        elif df_input_graph.empty:
            st.warning(f"Za obdobje '{selected_graph_period}' ni vhodnih podatkov.")
        else:
            fig = plot_baseline_consumption_profile(df_input_graph)
            fig = make_plotly_hover_readable(fig)
            st.plotly_chart(fig, use_container_width=True)


        st.markdown("""
            <style>
            div.stButton > button {
                background: linear-gradient(135deg, rgba(0,207,200,0.22), rgba(45,217,255,0.12));
                color: #F4F7FA;
                border: 2px solid #00CFC8;
                border-radius: 12px;
                padding: 0.45em 2.5em;
                font-size: 34px;
                font-weight: 850;
                min-width: 350px;
                box-shadow: 0 8px 30px rgba(0,207,200,0.10);
                transition: all 0.2s ease-in-out;
            }
            div.stButton > button:hover {
                background: linear-gradient(135deg, #00CFC8, #2DD9FF);
                color: #04101A;
                transform: translateY(-1px) scale(1.015);
                border-color: #2DD9FF;
                box-shadow: 0 10px 34px rgba(0,207,200,0.20);
                cursor: pointer;
            }
            </style>
        """, unsafe_allow_html=True)

        if st.button("🚀 Zaženi energetsko simulacijo", key="start_simulacija"):
            # --- POBRIŠI REZULTATE OB NOVI SIMULACIJI ---
            for key in [
                "excel_data",
                "hse_15_min",
                "zsrove_15_min",
                "dyn_15_min",
                "results",
                "HSE_data",
                "fixed_data",
                "dynamic_data",
                "simulacija_zagnana",
                "tables",
                "uvozna_tabela_excel",
                "uvozna_tabela_error",
                "dynamic_extra_values",
                "simulation_args_for_uvozna",
                "simulation_args_active",
                "simulation_profile_active",
                "analysis_label",
                "optimized_power_table_hse",
                "optimized_power_table_fixed",
                "optimized_power_table_dynamic",
                "investment_recommendation_fixed",
                "investment_recommendation_dynamic",
                "investment_recommendation_v4_fixed",
                "investment_recommendation_v4_dynamic",
                "investment_recommendation_v6_raw_fixed",
                "investment_recommendation_v6_raw_dynamic",
                "unified_model_comparison",
                "unified_model_best_rows",
                "unified_model_signature",
            ]:
                if key in st.session_state:
                    del st.session_state[key]

            try:
                if not simulation_args.get("price_settings_valid", False):
                    raise ValueError(
                        "Nastavitve cen niso popolne. Odprite razdelek "
                        "Nastavitve cen in vnesite manjkajoče pogodbene cene."
                    )

                if (
                    simulation_args.get("heat_pump_enabled", False)
                    and not simulation_args.get("heat_pump_profile_valid", False)
                ):
                    raise ValueError(
                        "Profil toplotne črpalke ni veljaven. Preverite datoteko "
                        f"{simulation_args.get('heat_pump_profile_path', Constants.PROFILE_DATA_PATH)} in ponovno zaženite simulacijo."
                    )

                if (
                    simulation_args.get("ev_enabled", False)
                    and not simulation_args.get("ev_profile_valid", False)
                ):
                    raise ValueError(
                        "Profil EV ni veljaven. Preverite datoteko "
                        "Data/EV_reference_events.csv in ponovno zaženite simulacijo."
                    )

                if simulation_args.get("SE_csv_path") is None:
                    raise ValueError(
                        "Manjka SE profil. Za objekt brez SE in brez načrtovane "
                        "SE mora aplikacija pripraviti ničelni SE profil."
                    )

                if has_existing_se and reference_se_kw <= 0:
                    raise ValueError(
                        "Objekt je označen kot objekt z obstoječo SE. Naložite "
                        "dejanski ali referenčni profil obstoječe SE in vnesite njeno moč."
                    )

                reconstruction_required = bool(
                    (has_existing_se and existing_se_kw > 0.0)
                    or reconstruct_existing_bhee
                )
                if reconstruction_required and not simulation_args.get("scenario_baseline_csv_path"):
                    raise ValueError(
                        "Scenarijskega baselinea brez vpliva obstoječe SE/BHEE ni bilo mogoče pripraviti. "
                        "Preverite vir profila, datum aktivacije in naložene datoteke. Simulacija je ustavljena, "
                        "da se obstoječa naprava ne bi pomotoma upoštevala dvakrat."
                    )

                if target_total_se_kw > 0 and reference_se_kw <= 0:
                    raise ValueError(
                        "Za simulacijo SE naložite PVGIS profil in vnesite njegovo "
                        "referenčno oziroma obstoječo moč."
                    )

                if (
                    not has_any_se_after_project
                    and standard_battery_mode
                    and existing_bhee_capacity_kwh <= 0
                ):
                    st.info(
                        "Objekt nima SE in nima obstoječe BHEE. Standardni režim "
                        "ne bo ustvaril učinka; za priporočilo uporabite dinamični "
                        "model ali izberite polnjenje iz omrežja oziroma rezanje konic."
                    )

                loading_overlay = show_loading_overlay("Izvajam energetsko simulacijo")
                try:
                    simulation_bundle = run_energy_simulation(simulation_args)
                finally:
                    hide_loading_overlay(loading_overlay)
                analysis_label = build_analysis_label(customer_name, metering_point_id)

                # Shrani v session state
                st.session_state["excel_data"] = simulation_bundle["excel_data"]
                st.session_state["hse_15_min"] = simulation_bundle["hse_15_min"]
                st.session_state["zsrove_15_min"] = simulation_bundle["zsrove_15_min"]
                st.session_state["dyn_15_min"] = simulation_bundle["dyn_15_min"]
                st.session_state["results"] = simulation_bundle["results"]
                st.session_state["HSE_data"] = simulation_bundle["HSE_data"]
                st.session_state["fixed_data"] = simulation_bundle["fixed_data"]
                st.session_state["dynamic_data"] = simulation_bundle["dynamic_data"]
                st.session_state["tables"] = simulation_bundle["tables"]
                st.session_state["dynamic_extra_values"] = simulation_bundle["dynamic_extra_values"]
                st.session_state["simulation_args_for_uvozna"] = dict(simulation_args)
                st.session_state["simulation_args_active"] = dict(simulation_args)
                st.session_state["simulation_profile_active"] = df_input.copy()
                st.session_state["customer_name"] = customer_name.strip()
                st.session_state["metering_point_id"] = metering_point_id.strip()
                st.session_state["analysis_label"] = analysis_label
                st.session_state["simulacija_zagnana"] = True

                st.success(
                    "Simulacija je uspešno zaključena! "
                    "Uvozno tabelo z občutljivostjo pripravi posebej v razdelku Dokumenti."
                )

            except Exception as e:
                st.error(f"Napaka pri izvajanju simulacije: {e}")

    if st.session_state.get("simulacija_zagnana"):
        customer_file_base = (st.session_state.get("customer_name", "") or "").strip()
        customer_file_base = re.sub(r'[<>:"/\\\\|?*]', " ", customer_file_base)
        customer_file_base = re.sub(r"\s+", " ", customer_file_base).strip()
        customer_file_base = customer_file_base or "Stranka"

        active_simulation_args = st.session_state.get(
            "simulation_args_active",
            simulation_args,
        )
        active_heat_pump_kwth = float(
            active_simulation_args.get("heat_pump_power", 0.0)
        )
        active_ev_present = (
            float(active_simulation_args.get("ev_annual_km", 0.0)) > 0.0
            or active_simulation_args.get("imported_ev_profile") is not None
        )

        if active_heat_pump_kwth > 0.0 and active_ev_present:
            current_grid_title = "Omrežnina po profilu z dodano TČ in EV"
        elif active_heat_pump_kwth > 0.0:
            current_grid_title = "Omrežnina po profilu z dodano TČ"
        elif active_ev_present:
            current_grid_title = "Omrežnina po profilu z dodanim EV"
        else:
            current_grid_title = "Omrežnina po trenutnem stanju"

        with st.container(border=True):
            render_scenario_result_header("current")
            st.subheader(current_grid_title)
            st.caption(
                "Informativni izračun pri trenutno nastavljenih dogovorjenih močeh. "
                "Končna ekonomika uporablja samodejno optimizirano omrežnino, prikazano spodaj."
            )
            display_web_table(
                prepare_power_table_for_display(
                    st.session_state["results"]["Omrežnina po trenutnem stanju"]
                )
            )
            render_optimization_section(
                "Trenutno stanje brez nove investicije",
                "current",
                st.session_state["simulation_profile_active"],
                st.session_state["results"]["Omrežnina po trenutnem stanju"],
            )
        active_has_se = float(
            active_simulation_args.get("target_total_se_kw", 0.0)
        ) > 0.0
        active_fixed_available = bool(
            active_has_se
            or active_simulation_args.get("grid_to_HEE", False)
            or active_simulation_args.get("hybrid_peak_sh", False)
        )

        if active_fixed_available:
            with st.container(border=True):
                render_scenario_result_header("fixed")
                render_model_heading("fixed")
                st.caption(
                    "Informativna omrežnina pred samodejno optimizacijo dogovorjenih moči."
                )
                display_web_table(
                    prepare_power_table_for_display(
                        st.session_state["results"]["Omrežnina fiksni cenik"]
                    )
                )

                st.markdown("#### Profili scenarija")
                st.caption(
                    "Baseline porabe, proizvodnja SE in delovanje BHEE so prikazani ločeno. "
                    "Graf SE oziroma BHEE se ne prikaže, če tehnologija v scenariju ni prisotna."
                )
                render_separate_energy_profile_graphs(
                    st.session_state["fixed_data"],
                    selected_graph_period,
                    key_prefix="fixed",
                    battery_capacity_kwh=float(active_simulation_args.get("velikost_baterije", 0.0)),
                    battery_working_range=float(Constants.delovni_razpon),
                )

                render_optimization_section(
                    MODEL_UI_TEXTS["fixed"]["title"],
                    "fixed",
                    st.session_state["fixed_data"],
                    st.session_state["results"]["Omrežnina fiksni cenik"],
                )
        else:
            st.info(
                "Model zmanjšanja prevzema brez SE ni prikazan v standardnem "
                "režimu, ker se baterija nima iz česa polniti. Izberite "
                "polnjenje iz omrežja ali rezanje konic."
            )

        with st.container(border=True):
            render_scenario_result_header("dynamic")
            render_model_heading("dynamic")
            st.caption(
                "Informativna omrežnina pred samodejno optimizacijo dogovorjenih moči."
            )
            display_web_table(
                prepare_power_table_for_display(
                    st.session_state["results"]["Omrežnina dinamični cenik"]
                )
            )

            st.markdown("#### Profili scenarija")
            st.caption(
                "Baseline porabe, proizvodnja SE in delovanje BHEE so prikazani ločeno. "
                "Graf SE oziroma BHEE se ne prikaže, če tehnologija v scenariju ni prisotna."
            )
            render_separate_energy_profile_graphs(
                st.session_state["dynamic_data"],
                selected_graph_period,
                key_prefix="dynamic",
                battery_capacity_kwh=float(active_simulation_args.get("velikost_baterije", 0.0)),
                battery_working_range=float(Constants.delovni_razpon),
            )

            render_optimization_section(
                MODEL_UI_TEXTS["dynamic"]["title"],
                "dynamic",
                st.session_state["dynamic_data"],
                st.session_state["results"]["Omrežnina dinamični cenik"],
            )

        if "simulation_profile_active" in st.session_state:
            render_investment_recommendation_section(
                simulation_args=active_simulation_args,
                run_energy_simulation_func=run_energy_simulation,
                display_web_table_func=display_web_table,
                run_investment_simulation_func=run_investment_simulation_fast,
                profile_df=st.session_state["simulation_profile_active"],
                base_se_kw=float(
                    active_simulation_args.get("target_total_se_kw", 0.0)
                ),
                battery_working_range=float(Constants.delovni_razpon),
                spot_price_reference_df=st.session_state["dynamic_data"],
            )
        else:
            st.warning(
                "Za priporočilni modul manjka profil aktivne simulacije. "
                "Najprej naloži uporabniški CSV in zaženi simulacijo."
            )

    st.header("📁 Dokumenti izvedene simulacije", divider="orange")

    required_download_keys = [
        "excel_data",
        "zsrove_15_min",
        "dyn_15_min",
    ]

    missing_download_keys = [
        key for key in required_download_keys
        if key not in st.session_state
    ]

    if missing_download_keys:
        st.info("Dokumenti še niso pripravljeni. Najprej zaženi simulacijo.")
    else:
        st.markdown("""
            <style>
            .download-title {
                min-height: 128px;
                display: flex;
                align-items: flex-start;
                gap: 10px;
                font-size: 21px;
                font-weight: 800;
                line-height: 1.25;
                margin-bottom: 10px;
                overflow: visible;
            }

            .download-title .icon {
                flex: 0 0 auto;
                line-height: 1.25;
                padding-top: 2px;
            }

            .download-title .text {
                flex: 1;
                white-space: normal;
                overflow-wrap: break-word;
            }

            div.stDownloadButton > button {
                width: 100%;
            }
            </style>
        """, unsafe_allow_html=True)

        col1, col2, col3, col4 = st.columns(4, gap="medium")

        with col1:
            st.markdown(
                """
                <div class="download-title">
                    <span class="icon">📄</span>
                    <span class="text">Celoten pregled</span>
                </div>
                """,
                unsafe_allow_html=True
            )
            st.download_button(
                label="Prenesi",
                data=st.session_state["excel_data"],
                file_name=f"{customer_file_base} Celoten pregled.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="celoten_pregled_download"
            )

        with col2:
            st.markdown(
                """
                <div class="download-title">
                    <span class="icon">📈</span>
                    <span class="text">Zmanjšanje prevzema<br>iz omrežja<br>15-min</span>
                </div>
                """,
                unsafe_allow_html=True
            )
            st.download_button(
                label="Prenesi",
                data=st.session_state["zsrove_15_min"],
                file_name=f"{customer_file_base} Samooskrba z zmanjšanjem prevzema iz omrežja 15min.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="zsrove_15min_data"
            )

        with col3:
            st.markdown(
                """
                <div class="download-title">
                    <span class="icon">⚡</span>
                    <span class="text">Cenovna optimizacija<br>baterije<br>15-min</span>
                </div>
                """,
                unsafe_allow_html=True
            )
            st.download_button(
                label="Prenesi",
                data=st.session_state["dyn_15_min"],
                file_name=f"{customer_file_base} Cenovna optimizacija baterije 15min.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="dynamic_15min_data"
            )

        with col4:
            st.markdown(
                """
                <div class="download-title">
                    <span class="icon">🧾</span>
                    <span class="text">Za nadaljnjo<br>obdelavo</span>
                </div>
                """,
                unsafe_allow_html=True
            )

            if "uvozna_tabela_excel" in st.session_state:
                st.download_button(
                    label="Prenesi",
                    data=st.session_state["uvozna_tabela_excel"],
                    file_name=f"{customer_file_base} Uvozna tabela.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                    key="uvozna_tabela_excel_download",
                    on_click=persist_uvozna_history,
                )
            else:
                st.caption(
                    "Uvozna tabela z občutljivostjo +/- se zdaj pripravlja samo na zahtevo, "
                    "da osnovna simulacija ne teče 3x."
                )

                if st.button(
                    "Pripravi",
                    key="prepare_uvozna_tabela_button",
                    use_container_width=True,
                ):
                    try:
                        loading_overlay = show_loading_overlay("Pripravljam občutljivostno analizo")
                        try:
                            base_simulation_for_uvozna = {
                                "tables": st.session_state["tables"],
                                "dynamic_extra_values": st.session_state["dynamic_extra_values"],
                            }

                            uvozna_args = dict(
                                st.session_state.get(
                                    "simulation_args_for_uvozna",
                                    simulation_args,
                                )
                            )

                            st.session_state["uvozna_tabela_excel"] = build_sensitivity_uvozna_excel(
                                uvozna_args,
                                base_simulation_for_uvozna,
                                st.session_state.get("analysis_label", "Neimenovana analiza"),
                                UVOZNA_HISTORY_PATH,
                            )

                            st.session_state.pop("uvozna_tabela_error", None)
                            st.success("Uvozna tabela je pripravljena. Klikni 'Prenesi'.")
                        finally:
                            hide_loading_overlay(loading_overlay)
                        st.rerun()
                    except Exception as uvozna_error:
                        st.session_state["uvozna_tabela_error"] = str(uvozna_error)

                if "uvozna_tabela_error" in st.session_state:
                    st.error(
                        "Uvozna tabela ni bila pripravljena. "
                        f"Napaka: {st.session_state['uvozna_tabela_error']}"
                    )

    
# ========================================================================================
# 2. ANALIZA SKUPNOSTI
# ========================================================================================
elif module == "Analiza skupnosti":
    render_community_section()

# ========================================================================================
# 3️. PRIPRAVA PODATKOV
# ========================================================================================
elif module == "Priprava podatkov":

    uploaded_file = st.file_uploader("Naloži Excel datoteko za pripravo", type=["xlsx"])

    stolpci = [chr(i) for i in range(ord('A'), ord('Z')+1)]

    param_time_letter = st.radio("Izberi stolpec s časovnimi oznakami (A-Z):", options=stolpci, horizontal=True)
    param1_letter = st.radio("Izberi stolpec za porabo A+ (A-Z):", options=stolpci, horizontal=True)
    param2_letter = st.radio("Izberi stolpec za SE A- (A-Z):", options=stolpci, horizontal=True)

    param1_index = ord(param1_letter) - ord('A')
    param2_index = ord(param2_letter) - ord('A')
    param_time_index = ord(param_time_letter) - ord('A')

    col1, col2 = st.columns(2)
    
    # -------------------------------
    # 1h → 15min (navadno leto)
    with col1:
        if st.button("Predobdelava 1h v 15min podatke"):
            if uploaded_file:
                try:
                    excel_filename = uploaded_file.name
                    output_filename = "Analizator_uporabnika_" + excel_filename.replace(".xlsx", "") + "_1h.csv"
                    
                    output_path = priprava_podatkov(uploaded_file, 
                                                    [param1_index, param2_index], 
                                                    param_time_index, 
                                                    output_filename, 
                                                    vhodne_vrstice=8760, 
                                                    deli_s_4=True, 
                                                    interval_min=60, 
                                                    prestopno=False, 
                                                    razbij_na_15min=True)
                  
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="Prenesi datoteko",
                            data=f,
                            file_name=output_filename,
                            mime="text/csv"
                        )
                    st.success("Obdelava uspešno zaključena!")
                except Exception as e:
                    st.error(f"Napaka pri obdelavi: {e}")
            else:
                st.warning("Naloži datoteko.")

    # 15min → 15min (navadno leto)
        if st.button("Predobdelava 15min v 15min podatke"):
            if uploaded_file:
                try:
                    excel_filename = uploaded_file.name
                    output_filename = "Analizator_uporabnika_" + excel_filename.replace(".xlsx", "") + "_15min.csv"
                    
                    output_path = priprava_podatkov(uploaded_file, 
                                                    [param1_index, param2_index], 
                                                    param_time_index, 
                                                    output_filename, 
                                                    vhodne_vrstice=35040, 
                                                    deli_s_4=False, 
                                                    interval_min=15, 
                                                    prestopno=False, 
                                                    razbij_na_15min=False)
                  
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="Prenesi datoteko",
                            data=f,
                            file_name=output_filename,
                            mime="text/csv"
                        )
                    st.success("Obdelava uspešno zaključena!")
                except Exception as e:
                    st.error(f"Napaka pri obdelavi: {e}")
            else:
                st.warning("Naloži datoteko.")

    # -------------------------------
    # PRESTOPNO LETO - col2
    with col2:
        if st.button("Predobdelava 1h v 15min podatke - prestopno leto"):
            if uploaded_file:
                try:
                    excel_filename = uploaded_file.name
                    output_filename = "Analizator_uporabnika_" + excel_filename.replace(".xlsx", "") + "_1h_prestopno.csv"
                    
                    output_path = priprava_podatkov(uploaded_file, 
                                                    [param1_index, param2_index], 
                                                    param_time_index, 
                                                    output_filename, 
                                                    vhodne_vrstice=8784, 
                                                    deli_s_4=True, 
                                                    interval_min=60, 
                                                    prestopno=True, 
                                                    razbij_na_15min=True)
                  
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="Prenesi datoteko",
                            data=f,
                            file_name=output_filename,
                            mime="text/csv"
                        )
                    st.success("Obdelava uspešno zaključena!")
                except Exception as e:
                    st.error(f"Napaka pri obdelavi: {e}")
            else:
                st.warning("Naloži datoteko.")
                
        if st.button("Predobdelava 15min v 15min podatke - prestopno leto"):
            if uploaded_file:
                try:
                    excel_filename = uploaded_file.name
                    output_filename = "Analizator_uporabnika_" + excel_filename.replace(".xlsx", "") + "_15min_prestopno.csv"
                    
                    output_path = priprava_podatkov(uploaded_file, 
                                                    [param1_index, param2_index], 
                                                    param_time_index, 
                                                    output_filename, 
                                                    vhodne_vrstice=35136, 
                                                    deli_s_4=False, 
                                                    interval_min=15, 
                                                    prestopno=True, 
                                                    razbij_na_15min=False)
                  
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="Prenesi datoteko",
                            data=f,
                            file_name=output_filename,
                            mime="text/csv"
                        )
                    st.success("Obdelava uspešno zaključena!")
                except Exception as e:
                    st.error(f"Napaka pri obdelavi: {e}")
            else:
                st.warning("Naloži datoteko.")



# ========================================================================================
# 4. ANALIZA JALOVE MOČI
# ========================================================================================

elif module == "Analiza jalove moči":
    render_reactive_power_section()
