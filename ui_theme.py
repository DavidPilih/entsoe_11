"""Vizualna tema Energetskega in investicijskega simulatorja.

Ta modul vsebuje samo prikazne nastavitve. Ne posega v izracune.
"""

from __future__ import annotations

_PLOT_THEME_MODE = "dark"

def set_plot_theme_mode(mode: str) -> None:
    global _PLOT_THEME_MODE
    _PLOT_THEME_MODE = "light" if str(mode).lower() == "light" else "dark"

THEME = {
    "background": "#07131F",
    "background_deep": "#04101A",
    "card": "#0D1C2B",
    "card_alt": "#11283A",
    "border": "#1C4052",
    "border_soft": "rgba(66, 126, 153, 0.30)",
    "teal": "#00CFC8",
    "cyan": "#2DD9FF",
    "green": "#7ED321",
    "purple": "#9B7BFF",
    "orange": "#F5A623",
    "red": "#FF6B6B",
    "text": "#F4F7FA",
    "muted": "#9FB2C1",
    "grid": "#203A4D",
}

COLORWAY = [
    THEME["teal"],
    THEME["cyan"],
    THEME["green"],
    THEME["purple"],
    THEME["orange"],
    "#5FA8FF",
    "#55E6A5",
    "#C8A7FF",
]


def _series_color(name: str | None):
    text = (name or "").strip().lower()
    if not text:
        return None

    # Specifične BHEE serije morajo imeti prednost pred generičnim pravilom
    # za besedi "BHEE" / "baterija". Sicer bi tema prepisala ročno določeni
    # barvi in bi bila polnjenje ter praznjenje ponovno oba vijolična.
    if "soc" in text or "stanje napolnjenosti" in text:
        return THEME["teal"]
    if "polnjenje" in text or "charging" in text:
        return THEME["cyan"]
    if "praznjenje" in text or "discharging" in text:
        return THEME["purple"]

    if any(token in text for token in ["sonc", "proizvod", "se ", "višek se", "visek se"]):
        return THEME["green"]
    if any(token in text for token in ["bater", "bhee", "battery"]):
        return THEME["purple"]
    if any(token in text for token in ["prevzem", "poraba", "from grid", "a+", "manko"]):
        return THEME["cyan"]
    if any(token in text for token in ["oddaja", "to grid", "a-", "izvoz"]):
        return THEME["teal"]
    if any(token in text for token in ["bsp", "cena", "strošek", "strosek", "signal"]):
        return THEME["orange"]
    if any(token in text for token in ["toplot", "tč", "tc"]):
        return "#5FA8FF"
    if any(token in text for token in ["ev", "električno vozilo", "elektricno vozilo"]):
        return THEME["teal"]
    if any(token in text for token in ["osnovna", "baseline", "trenutno"]):
        return "#7692A7"
    return None


def apply_app_plot_theme(fig, *, height=None, hovermode=None):
    """Uporabi izbrano temno ali svetlo temo na Plotly grafu."""
    light = _PLOT_THEME_MODE == "light"
    text = "#17212B" if light else THEME["text"]
    muted = "#394B59" if light else THEME["muted"]
    grid = "#D9DEE5" if light else THEME["grid"]
    border = "#7A8793" if light else THEME["border"]
    layout_kwargs = dict(
        template="none",
        paper_bgcolor="#FFFFFF" if light else "rgba(0,0,0,0)",
        plot_bgcolor="#FFFFFF" if light else THEME["card"],
        font=dict(family="Inter, Segoe UI, Arial, sans-serif", color=text, size=13),
        title=dict(font=dict(color=text, size=18), x=0.02, xanchor="left"),
        colorway=COLORWAY, separators=",.",
        hoverlabel=dict(bgcolor="#FFFFFF" if light else THEME["card_alt"], bordercolor=border, font=dict(color=text, size=12), namelength=-1, align="left"),
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color=muted), title_font=dict(color=text)),
        margin=dict(l=54, r=30, t=64, b=54),
    )
    if height is not None: layout_kwargs["height"] = height
    if hovermode is not None: layout_kwargs["hovermode"] = hovermode
    fig.update_layout(**layout_kwargs)
    axis_style = dict(gridcolor=grid, zerolinecolor=border, linecolor=border, tickfont=dict(color=muted), title_font=dict(color=muted), showline=True, automargin=True)
    fig.update_xaxes(**axis_style); fig.update_yaxes(**axis_style)
    for trace in fig.data:
        color = _series_color(getattr(trace, "name", None))
        if not color: continue
        if hasattr(trace, "line") and trace.line is not None:
            try:
                trace.line.color = color
                if getattr(trace.line, "width", None) in (None, 0): trace.line.width = 2
            except Exception: pass
        if hasattr(trace, "marker") and trace.marker is not None:
            try: trace.marker.color = color
            except Exception: pass
    return fig

APP_THEME_CSS = r"""
<style>
:root {
    --app-bg: #07131F;
    --app-bg-deep: #04101A;
    --app-card: #0D1C2B;
    --app-card-alt: #11283A;
    --app-border: #1C4052;
    --app-teal: #00CFC8;
    --app-cyan: #2DD9FF;
    --app-green: #7ED321;
    --app-purple: #9B7BFF;
    --app-orange: #F5A623;
    --app-text: #F4F7FA;
    --app-muted: #9FB2C1;
}

html, body, [data-testid="stAppViewContainer"], .stApp {
    background:
        radial-gradient(circle at 78% 0%, rgba(0, 207, 200, 0.08), transparent 28rem),
        linear-gradient(180deg, #07131F 0%, #06111C 100%) !important;
    color: var(--app-text) !important;
}

[data-testid="stHeader"] {
    background: rgba(7, 19, 31, 0.74) !important;
    backdrop-filter: blur(12px);
    border-bottom: 1px solid rgba(28, 64, 82, 0.35);
}
[data-testid="stToolbar"], #MainMenu, footer, [data-testid="stStatusWidget"] {
    visibility: hidden !important;
}

.block-container {
    max-width: 1560px;
    padding-top: 1.2rem !important;
    padding-bottom: 3rem !important;
}

/* Sidebar kot produktna navigacija */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #081827 0%, #071522 100%) !important;
    border-right: 1px solid rgba(45, 217, 255, 0.12);
}
[data-testid="stSidebar"] > div:first-child {
    padding-top: 1.1rem;
}
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3 {
    color: var(--app-text) !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label {
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 0.48rem 0.65rem;
    margin: 0.16rem 0;
    transition: all 0.16s ease;
}
[data-testid="stSidebar"] [role="radiogroup"] label:hover {
    background: rgba(0, 207, 200, 0.08);
    border-color: rgba(0, 207, 200, 0.22);
}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
    background: linear-gradient(90deg, rgba(0, 207, 200, 0.18), rgba(45, 217, 255, 0.06));
    border-color: rgba(0, 207, 200, 0.42);
    box-shadow: inset 3px 0 0 var(--app-teal);
}

/* Tipografija */
h1, h2, h3, h4, h5, h6 {
    color: var(--app-text) !important;
    letter-spacing: -0.015em;
}
p, span, label, div {
    font-family: Inter, "Segoe UI", Arial, sans-serif;
}
[data-testid="stCaptionContainer"] p,
.stCaption, small {
    color: var(--app-muted) !important;
}

/* Kartice / containerji / expanderji */
[data-testid="stVerticalBlockBorderWrapper"] {
    border-color: rgba(45, 217, 255, 0.17) !important;
    border-radius: 14px !important;
    background: linear-gradient(180deg, rgba(17, 40, 58, 0.74), rgba(13, 28, 43, 0.78));
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.18);
}
[data-testid="stExpander"] {
    background: rgba(13, 28, 43, 0.76) !important;
    border: 1px solid rgba(45, 217, 255, 0.15) !important;
    border-radius: 12px !important;
    overflow: hidden;
}
[data-testid="stExpander"] summary:hover {
    color: var(--app-teal) !important;
}

/* KPI */
[data-testid="stMetric"] {
    background: linear-gradient(145deg, rgba(17, 40, 58, 0.92), rgba(10, 28, 42, 0.92));
    border: 1px solid rgba(45, 217, 255, 0.16);
    border-radius: 12px;
    padding: 0.85rem 1rem;
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.025);
}
[data-testid="stMetricValue"] {
    color: var(--app-cyan) !important;
}
[data-testid="stMetricLabel"] {
    color: var(--app-muted) !important;
}

/* Inputi */
.stTextInput input,
.stNumberInput input,
.stSelectbox div[data-baseweb="select"] > div,
.stMultiSelect div[data-baseweb="select"] > div,
.stDateInput input,
.stTextArea textarea {
    background: #0A1A28 !important;
    color: var(--app-text) !important;
    border-color: rgba(45, 217, 255, 0.18) !important;
    border-radius: 9px !important;
}
.stTextInput input:focus,
.stNumberInput input:focus,
.stTextArea textarea:focus {
    border-color: var(--app-teal) !important;
    box-shadow: 0 0 0 1px rgba(0, 207, 200, 0.45) !important;
}

/* Gumbi */
.stButton > button,
.stDownloadButton > button,
button[kind="primary"] {
    background: linear-gradient(135deg, rgba(0, 207, 200, 0.18), rgba(45, 217, 255, 0.10)) !important;
    color: var(--app-text) !important;
    border: 1px solid rgba(0, 207, 200, 0.55) !important;
    border-radius: 10px !important;
    font-weight: 650 !important;
    box-shadow: 0 4px 18px rgba(0, 207, 200, 0.06);
    transition: all 0.15s ease !important;
}
.stButton > button:hover,
.stDownloadButton > button:hover,
button[kind="primary"]:hover {
    background: linear-gradient(135deg, rgba(0, 207, 200, 0.30), rgba(45, 217, 255, 0.16)) !important;
    border-color: var(--app-teal) !important;
    box-shadow: 0 0 0 1px rgba(0, 207, 200, 0.18), 0 8px 28px rgba(0, 207, 200, 0.12) !important;
    transform: translateY(-1px);
}

/* Toggle */
[data-testid="stToggle"] [data-baseweb="checkbox"] > div {
    border-color: rgba(45, 217, 255, 0.28) !important;
}

/* Alerts */
[data-testid="stAlert"] {
    border-radius: 10px !important;
    border: 1px solid rgba(45, 217, 255, 0.16) !important;
    background: rgba(13, 28, 43, 0.88) !important;
}

/* Plotly okvir */
[data-testid="stPlotlyChart"] {
    border: 1px solid rgba(45, 217, 255, 0.13);
    border-radius: 14px;
    background: rgba(13, 28, 43, 0.74);
    padding: 0.35rem 0.35rem 0.1rem 0.35rem;
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.16);
}

/* Dataframe */
[data-testid="stDataFrame"] {
    border: 1px solid rgba(45, 217, 255, 0.14);
    border-radius: 10px;
    overflow: hidden;
}



/* Globalni loading ob VSAKEM Streamlit rerunu (npr. sprememba inputa, selectboxa, sliderja ...).
   Streamlit med rerunom stare elemente oznaci kot stale; :has() to stanje uporabi kot sprozilec.
   Dodani sta obe znani obliki atributa zaradi zdruzljivosti med verzijami Streamlita. */
#app-global-rerun-loader {
    position: fixed;
    inset: 0;
    z-index: 2147482000;
    display: none;
    align-items: center;
    justify-content: center;
    background:
        radial-gradient(circle at 50% 50%, rgba(0, 207, 200, 0.10), transparent 21rem),
        rgba(3, 12, 20, 0.56);
    backdrop-filter: blur(3px) saturate(0.92);
    -webkit-backdrop-filter: blur(3px) saturate(0.92);
    pointer-events: all;
}

body:has([stale_data="true"]) #app-global-rerun-loader,
body:has([data-stale="true"]) #app-global-rerun-loader,
body:has([data-testid="stAppViewContainer"] [stale_data="true"]) #app-global-rerun-loader,
body:has([data-testid="stAppViewContainer"] [data-stale="true"]) #app-global-rerun-loader {
    display: flex;
}

.app-global-loader-center {
    position: relative;
    width: 172px;
    height: 172px;
    display: grid;
    place-items: center;
}

.app-global-loader-center::before {
    content: "";
    position: absolute;
    inset: 7px;
    border-radius: 50%;
    border: 2px solid rgba(45, 217, 255, 0.08);
    border-top-color: rgba(45, 217, 255, 0.98);
    border-right-color: rgba(0, 207, 200, 0.78);
    border-bottom-color: rgba(126, 211, 33, 0.30);
    box-shadow:
        0 0 24px rgba(45, 217, 255, 0.18),
        inset 0 0 18px rgba(0, 207, 200, 0.05);
    animation: appLoaderSpin 1.35s linear infinite;
}

.app-global-loader-center::after {
    content: "";
    position: absolute;
    width: 104px;
    height: 104px;
    border-radius: 50%;
    background: radial-gradient(
        circle,
        rgba(45, 217, 255, 0.30) 0%,
        rgba(0, 207, 200, 0.18) 34%,
        rgba(0, 207, 200, 0.05) 57%,
        transparent 76%
    );
    filter: blur(11px);
    animation: appLoaderGlow 1.25s ease-in-out infinite;
}

.app-global-loader-logo {
    position: relative;
    z-index: 2;
    width: 72px;
    height: 88px;
    object-fit: contain;
    filter:
        drop-shadow(0 0 10px rgba(45, 217, 255, 0.72))
        drop-shadow(0 0 26px rgba(0, 207, 200, 0.42))
        drop-shadow(0 0 42px rgba(45, 217, 255, 0.20));
    animation: appLoaderPulse 1.25s ease-in-out infinite;
}

.app-global-loader-caption {
    position: absolute;
    top: 154px;
    left: 50%;
    transform: translateX(-50%);
    min-width: 190px;
    text-align: center;
    color: rgba(244, 247, 250, 0.92);
    font-size: 0.88rem;
    font-weight: 650;
    letter-spacing: 0.015em;
    text-shadow: 0 0 16px rgba(0, 207, 200, 0.25);
}


/* Centralni loading overlay - lasten ECE/HSE vizual, brez Streamlit videza */
.app-loading-overlay {
    position: fixed;
    inset: 0;
    z-index: 2147483000;
    display: flex;
    align-items: center;
    justify-content: center;
    background:
        radial-gradient(circle at 50% 50%, rgba(0, 207, 200, 0.11), transparent 23rem),
        rgba(3, 12, 20, 0.68);
    backdrop-filter: blur(5px) saturate(0.88);
    -webkit-backdrop-filter: blur(5px) saturate(0.88);
    pointer-events: all;
}

.app-loading-panel {
    min-width: 250px;
    max-width: min(440px, calc(100vw - 40px));
    padding: 26px 34px 24px;
    border-radius: 20px;
    border: 1px solid rgba(45, 217, 255, 0.24);
    background: linear-gradient(160deg, rgba(13, 28, 43, 0.94), rgba(5, 18, 29, 0.95));
    box-shadow:
        0 28px 80px rgba(0, 0, 0, 0.46),
        0 0 42px rgba(0, 207, 200, 0.10),
        inset 0 1px 0 rgba(255,255,255,0.035);
    text-align: center;
}

.app-loading-visual {
    position: relative;
    width: 116px;
    height: 116px;
    margin: 0 auto 16px;
    display: grid;
    place-items: center;
}

.app-loading-visual::before {
    content: "";
    position: absolute;
    inset: 3px;
    border-radius: 50%;
    border: 2px solid rgba(45, 217, 255, 0.10);
    border-top-color: #2DD9FF;
    border-right-color: #00CFC8;
    box-shadow: 0 0 24px rgba(0, 207, 200, 0.14);
    animation: appLoaderSpin 1.45s linear infinite;
}

.app-loading-visual::after {
    content: "";
    position: absolute;
    width: 72px;
    height: 72px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(0, 207, 200, 0.30) 0%, rgba(45, 217, 255, 0.08) 46%, transparent 72%);
    filter: blur(8px);
    animation: appLoaderGlow 1.35s ease-in-out infinite;
}

.app-loading-logo {
    position: relative;
    z-index: 2;
    width: 61px;
    height: 74px;
    object-fit: contain;
    filter:
        drop-shadow(0 0 10px rgba(45, 217, 255, 0.55))
        drop-shadow(0 0 22px rgba(0, 207, 200, 0.25));
    animation: appLoaderPulse 1.35s ease-in-out infinite;
}

.app-loading-title {
    color: #F4F7FA;
    font-size: 1.02rem;
    font-weight: 700;
    letter-spacing: 0.01em;
    line-height: 1.35;
}

.app-loading-subtitle {
    margin-top: 6px;
    color: #9FB2C1;
    font-size: 0.82rem;
    line-height: 1.35;
}

.app-loading-dots::after {
    content: "";
    display: inline-block;
    width: 1.5em;
    text-align: left;
    animation: appLoaderDots 1.25s steps(4, end) infinite;
}

@keyframes appLoaderSpin {
    to { transform: rotate(360deg); }
}

@keyframes appLoaderPulse {
    0%, 100% { transform: scale(0.94); opacity: 0.82; }
    50% { transform: scale(1.08); opacity: 1; }
}

@keyframes appLoaderGlow {
    0%, 100% { transform: scale(0.86); opacity: 0.48; }
    50% { transform: scale(1.22); opacity: 0.95; }
}

@keyframes appLoaderDots {
    0% { content: ""; }
    25% { content: "."; }
    50% { content: ".."; }
    75%, 100% { content: "..."; }
}

/* Help gumba v glavnem headerju: poravnava pod fiksnim vrhom aplikacije. */
.app-header-actions-spacer {
    height: 20px;
}

/* Horizontal rule / divider */
hr {
    border-color: rgba(45, 217, 255, 0.16) !important;
}

/* Lep scroll */
* {
    scrollbar-width: thin;
    scrollbar-color: #24536B #081827;
}
::-webkit-scrollbar { width: 10px; height: 10px; }
::-webkit-scrollbar-track { background: #081827; }
::-webkit-scrollbar-thumb { background: #24536B; border-radius: 10px; }
::-webkit-scrollbar-thumb:hover { background: #2F6A87; }
</style>
"""


LIGHT_THEME_CSS = r"""
<style>
html,body,[data-testid="stAppViewContainer"],.stApp{background:#F4F6F8!important;color:#17212B!important}
[data-testid="stHeader"]{background:rgba(255,255,255,.94)!important;border-bottom:1px solid #D9DEE5!important}
h1,h2,h3,h4,h5,h6,p,span,label,div{color:#17212B}
[data-testid="stCaptionContainer"] p,.stCaption,small{color:#596773!important}
[data-testid="stVerticalBlockBorderWrapper"],[data-testid="stExpander"],[data-testid="stMetric"],[data-testid="stAlert"]{background:#FFF!important;border-color:#D9DEE5!important;color:#17212B!important}
.stTextInput input,.stNumberInput input,.stSelectbox div[data-baseweb="select"]>div,.stMultiSelect div[data-baseweb="select"]>div,.stDateInput input,.stTextArea textarea{background:#FFF!important;color:#17212B!important;border-color:#B8C1CA!important}
[data-testid="stPlotlyChart"]{background:#FFF!important;border-color:#D9DEE5!important;box-shadow:0 8px 24px rgba(23,33,43,.08)!important}
[data-testid="stMetricValue"]{color:#007F7A!important}[data-testid="stMetricLabel"]{color:#596773!important}
</style>
"""
