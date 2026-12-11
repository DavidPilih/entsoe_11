import plotly.graph_objects as go
import pandas as pd
from ui_theme import apply_app_plot_theme, THEME


SLO_MONTH_ABBR = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "Maj",
    6: "Jun",
    7: "Jul",
    8: "Avg",
    9: "Sep",
    10: "Okt",
    11: "Nov",
    12: "Dec",
}


def _find_datetime_column(df):
    candidates = [
        "Časovna značka",
        "Casovna znacka",
        "datetime",
        "Datetime",
        "timestamp",
        "Timestamp",
        "Datum",
        "datum",
    ]

    for col in candidates:
        if col in df.columns:
            return col

    return None

def _first_existing_column(df, candidates, label):
    for col in candidates:
        if col in df.columns:
            return col

    available_columns = ", ".join([str(col) for col in df.columns])
    raise KeyError(
        f"Ne najdem stolpca za {label}. "
        f"Iskal sem: {candidates}. "
        f"Na voljo so: {available_columns}"
    )

def parse_graph_datetime(series):
    text = series.astype(str).str.strip()

    iso_like = text.str.match(
        r"^\d{4}-\d{2}-\d{2}([T\s]\d{2}:\d{2}(:\d{2})?)?"
    )

    parsed = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")

    if iso_like.any():
        parsed.loc[iso_like] = pd.to_datetime(
            text.loc[iso_like],
            errors="coerce",
            dayfirst=False
        )

    if (~iso_like).any():
        parsed.loc[~iso_like] = pd.to_datetime(
            text.loc[~iso_like],
            errors="coerce",
            dayfirst=True
        )

    return parsed

def break_long_time_gaps(df, value_columns, max_gap_hours=2):
    """
    Plotly drugače poveže zadnjo točko pred vrzeljo z naslednjo točko po vrzeli.
    To naredi čudne diagonalne črte med meseci.
    Ta funkcija vstavi prazno vrstico z None, da se črta prekine.
    """
    if df is None or df.empty:
        return df

    datetime_col = _find_datetime_column(df)

    if datetime_col is None:
        return df

    work_df = df.copy()
    work_df[datetime_col] = pd.to_datetime(work_df[datetime_col], errors="coerce")
    work_df = work_df.dropna(subset=[datetime_col]).sort_values(datetime_col)

    if work_df.empty:
        return work_df

    max_gap = pd.Timedelta(hours=max_gap_hours)

    rows = []
    previous_time = None

    for _, row in work_df.iterrows():
        current_time = row[datetime_col]

        if previous_time is not None:
            gap = current_time - previous_time

            if gap > max_gap:
                empty_row = {col: None for col in work_df.columns}
                empty_row[datetime_col] = previous_time + pd.Timedelta(minutes=15)

                for col in value_columns:
                    if col in empty_row:
                        empty_row[col] = None

                rows.append(empty_row)

        rows.append(row.to_dict())
        previous_time = current_time

    return pd.DataFrame(rows, columns=work_df.columns)


def apply_slovenian_time_axis(fig, df):
    datetime_col = _find_datetime_column(df)

    if datetime_col is None or df is None or df.empty:
        return fig

    x = pd.to_datetime(df[datetime_col], errors="coerce").dropna()

    if x.empty:
        return fig

    start = x.min()
    end = x.max()
    span_days = (end - start).total_seconds() / 86400

    if span_days > 90:
        first_month = pd.Timestamp(year=start.year, month=start.month, day=1)
        ticks = pd.date_range(start=first_month, end=end, freq="MS")

        ticktext = []
        for tick in ticks:
            if tick.month == 1:
                ticktext.append(f"{SLO_MONTH_ABBR[tick.month]} {tick.year}")
            else:
                ticktext.append(SLO_MONTH_ABBR[tick.month])

        fig.update_xaxes(
            tickmode="array",
            tickvals=ticks,
            ticktext=ticktext,
        )

    elif span_days > 3:
        ticks = pd.date_range(start=start.normalize(), end=end.normalize(), freq="D")
        ticktext = [
            f"{tick.day}. {SLO_MONTH_ABBR[tick.month].lower()}"
            for tick in ticks
        ]

        fig.update_xaxes(
            tickmode="array",
            tickvals=ticks,
            ticktext=ticktext,
        )

    return fig


def finalize_energy_plot(fig, df=None):
    """
    Skupni format za energetske grafe:
    - zelena črta 'Stanje baterije' se preimenuje v 'SoC (kWh)'
    - y-os uporablja slovenski zapis tisočic: 1.000, 2.000, 3.000
    - x-os uporablja slovenske mesece
    """
    for trace in fig.data:
        if trace.name and str(trace.name).strip().lower() == "stanje baterije":
            trace.name = "SoC (kWh)"

    fig.update_layout(
        separators=",.",
        hovermode="x unified",
    )

    fig.update_yaxes(
        tickformat=",.0f"
    )

    if df is not None:
        fig = apply_slovenian_time_axis(fig, df)

    fig = apply_app_plot_theme(fig, hovermode="x unified")
    return fig


def _prepare_graph_dataframe(df, datetime_col="Časovna značka"):
    graph_df = df.copy()

    if datetime_col in graph_df.columns:
        graph_df[datetime_col] = parse_graph_datetime(graph_df[datetime_col])
        graph_df = graph_df.dropna(subset=[datetime_col])
        graph_df = graph_df.sort_values(datetime_col)

    return graph_df


def plot_initial_data(df):
    """
    Izriše profil na merilnem mestu pred in po dodatni porabi TČ in/ali EV.

    TČ je prikazana vijolično, polnjenje EV zeleno. Dodatna poraba najprej
    zmanjša A-, šele nato poveča A+, zato graf prikazuje dejanski spremenjeni
    profil prevzema in oddaje na merilnem mestu.
    """
    data = _prepare_graph_dataframe(df)

    total_import = pd.to_numeric(
        data["Energija A+"],
        errors="coerce",
    ).fillna(0.0)
    export_energy = pd.to_numeric(
        data["Energija A-"],
        errors="coerce",
    ).fillna(0.0)

    hp_energy_col = next(
        (
            candidate
            for candidate in ["Toplotna črpalka (kWh)", "HP_scaled"]
            if candidate in data.columns
        ),
        None,
    )
    if hp_energy_col is not None:
        hp_energy = pd.to_numeric(
            data[hp_energy_col],
            errors="coerce",
        ).fillna(0.0)
    else:
        hp_energy = pd.Series(0.0, index=data.index, dtype=float)

    ev_energy_col = next(
        (
            candidate
            for candidate in ["EV polnjenje (kWh)", "EV_scaled"]
            if candidate in data.columns
        ),
        None,
    )
    if ev_energy_col is not None:
        ev_energy = pd.to_numeric(
            data[ev_energy_col],
            errors="coerce",
        ).fillna(0.0)
    else:
        ev_energy = pd.Series(0.0, index=data.index, dtype=float)

    has_heat_pump = float(hp_energy.abs().sum()) > 1e-9
    has_ev = float(ev_energy.abs().sum()) > 1e-9
    has_additional_load = has_heat_pump or has_ev

    if "Osnovna Energija A+" in data.columns:
        base_import = pd.to_numeric(
            data["Osnovna Energija A+"],
            errors="coerce",
        ).fillna(0.0)
    else:
        base_import = total_import.copy()

    if "Osnovna Energija A-" in data.columns:
        base_export = pd.to_numeric(
            data["Osnovna Energija A-"],
            errors="coerce",
        ).fillna(0.0)
    else:
        base_export = export_energy.copy()

    export_changed = (
        has_additional_load
        and float((base_export - export_energy).abs().sum()) > 1e-9
    )

    data["Osnovna moč A+ (kW)"] = base_import * 4.0
    data["Osnovna moč A- (kW)"] = base_export * 4.0
    data["Moč TČ (kW)"] = hp_energy * 4.0
    data["Moč EV (kW)"] = ev_energy * 4.0
    data["Prevzeta moč po dodatnih porabnikih (kW)"] = total_import * 4.0
    data["Oddana moč po dodatnih porabnikih (kW)"] = export_energy * 4.0

    break_columns = [
        "Osnovna moč A+ (kW)",
        "Prevzeta moč po dodatnih porabnikih (kW)",
        "Oddana moč po dodatnih porabnikih (kW)",
    ]
    if has_heat_pump:
        break_columns.append("Moč TČ (kW)")
    if has_ev:
        break_columns.append("Moč EV (kW)")
    if export_changed:
        break_columns.append("Osnovna moč A- (kW)")

    data = break_long_time_gaps(data, break_columns, max_gap_hours=2)

    fig = go.Figure()

    if has_additional_load:
        fig.add_trace(go.Scatter(
            x=data["Časovna značka"],
            y=data["Osnovna moč A+ (kW)"],
            mode="lines",
            name="Osnovna prevzeta moč (A+)",
            line=dict(color="royalblue"),
            connectgaps=False,
        ))
        if has_heat_pump:
            fig.add_trace(go.Scatter(
                x=data["Časovna značka"],
                y=data["Moč TČ (kW)"],
                mode="lines",
                name="Električna moč toplotne črpalke",
                line=dict(color="#a855f7", width=2),
                connectgaps=False,
            ))
        if has_ev:
            fig.add_trace(go.Scatter(
                x=data["Časovna značka"],
                y=data["Moč EV (kW)"],
                mode="lines",
                name="Moč domačega polnjenja EV",
                line=dict(color="#22c55e", width=2, shape="hv"),
                connectgaps=False,
                hovertemplate=(
                    "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
                    "Moč polnjenja EV: %{y:.2f} kW"
                    "<extra></extra>"
                ),
            ))
        fig.add_trace(go.Scatter(
            x=data["Časovna značka"],
            y=data["Prevzeta moč po dodatnih porabnikih (kW)"],
            mode="lines",
            name="Prevzeta moč po dodatnih porabnikih",
            line=dict(color="#22d3ee", width=2),
            connectgaps=False,
        ))
        if export_changed:
            fig.add_trace(go.Scatter(
                x=data["Časovna značka"],
                y=data["Osnovna moč A- (kW)"],
                mode="lines",
                name="Osnovna oddana moč (A-)",
                line=dict(color="orange", dash="dot"),
                connectgaps=False,
            ))
    else:
        fig.add_trace(go.Scatter(
            x=data["Časovna značka"],
            y=data["Prevzeta moč po dodatnih porabnikih (kW)"],
            mode="lines",
            name="Potrebna moč iz omrežja (A+)",
            line=dict(color="royalblue"),
            connectgaps=False,
        ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Oddana moč po dodatnih porabnikih (kW)"],
        mode="lines",
        name=(
            "Oddana moč po dodatnih porabnikih (A-)"
            if has_additional_load
            else "Oddana moč / proizvodnja (A-)"
        ),
        line=dict(color="orange"),
        connectgaps=False,
    ))

    fig.update_layout(
        xaxis_title="Datum in čas",
        yaxis_title="Povprečna moč v 15-min intervalu (kW)",
        template="none",
        height=600,
    )

    return finalize_energy_plot(fig, data)


def plot_heat_pump_profile(df):
    """Izriše samostojen letni oziroma mesečni profil električne moči TČ."""
    data = _prepare_graph_dataframe(df)

    if "Toplotna črpalka moč (kW)" in data.columns:
        hp_power = pd.to_numeric(
            data["Toplotna črpalka moč (kW)"],
            errors="coerce",
        ).fillna(0.0)
    elif "Toplotna črpalka (kWh)" in data.columns:
        hp_power = pd.to_numeric(
            data["Toplotna črpalka (kWh)"],
            errors="coerce",
        ).fillna(0.0) * 4.0
    elif "HP_scaled" in data.columns:
        hp_power = pd.to_numeric(
            data["HP_scaled"],
            errors="coerce",
        ).fillna(0.0) * 4.0
    else:
        raise KeyError("V podatkih ni profila toplotne črpalke.")

    data["Moč TČ (kW)"] = hp_power
    data = break_long_time_gaps(data, ["Moč TČ (kW)"], max_gap_hours=2)

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Moč TČ (kW)"],
        mode="lines",
        name="Električna moč toplotne črpalke",
        line=dict(color="#a855f7", width=2),
        connectgaps=False,
    ))

    fig.update_layout(
        xaxis_title="Čas",
        yaxis_title="Povprečna električna moč TČ (kW)",
        template="none",
        height=520,
    )

    return finalize_energy_plot(fig, data)



def plot_ev_charging_profile(df):
    """Izriše samostojen letni oziroma mesečni profil moči polnjenja EV."""
    data = _prepare_graph_dataframe(df)

    if "EV moč polnjenja (kW)" in data.columns:
        ev_power = pd.to_numeric(
            data["EV moč polnjenja (kW)"],
            errors="coerce",
        ).fillna(0.0)
    elif "EV polnjenje (kWh)" in data.columns:
        ev_power = pd.to_numeric(
            data["EV polnjenje (kWh)"],
            errors="coerce",
        ).fillna(0.0) * 4.0
    elif "EV_scaled" in data.columns:
        ev_power = pd.to_numeric(
            data["EV_scaled"],
            errors="coerce",
        ).fillna(0.0) * 4.0
    else:
        raise KeyError("V podatkih ni profila polnjenja EV.")

    data["Moč EV (kW)"] = ev_power
    data = break_long_time_gaps(data, ["Moč EV (kW)"], max_gap_hours=2)

    peak_power = float(ev_power.max()) if not ev_power.empty else 0.0
    y_axis_upper = max(1.0, peak_power * 1.15)

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Moč EV (kW)"],
        mode="lines",
        name="Moč domačega polnjenja EV",
        line=dict(color="#22c55e", width=2, shape="hv"),
        connectgaps=False,
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "Moč polnjenja: %{y:.2f} kW"
            "<extra></extra>"
        ),
    ))

    fig.update_layout(
        xaxis_title="Datum in čas",
        yaxis_title="Povprečna moč polnjenja EV (kW)",
        template="none",
        height=520,
        hovermode="x unified",
    )

    fig = finalize_energy_plot(fig, data)

    # Za ta graf ne uporabimo fiksnega letnega nabora oznak mesecev. Samodejna
    # časovna os se ob povečavi prilagodi in pokaže tudi uro ter minute.
    fig.update_xaxes(
        title_text="Datum in čas",
        tickmode="auto",
        hoverformat="%d.%m.%Y %H:%M",
        tickformatstops=[
            dict(dtickrange=[None, 60 * 60 * 1000], value="%H:%M"),
            dict(
                dtickrange=[60 * 60 * 1000, 24 * 60 * 60 * 1000],
                value="%d.%m. %H:%M",
            ),
            dict(
                dtickrange=[24 * 60 * 60 * 1000, 31 * 24 * 60 * 60 * 1000],
                value="%d.%m.%Y",
            ),
            dict(
                dtickrange=[31 * 24 * 60 * 60 * 1000, None],
                value="%m.%Y",
            ),
        ],
        showspikes=True,
        spikemode="across",
        spikesnap="cursor",
    )
    fig.update_yaxes(
        range=[0.0, y_axis_upper],
        tickformat=",.1f",
        rangemode="tozero",
    )

    return fig


def plot_HSE_net_metering(df):
    """
    Izriše ECE Net-Met simulacijo.
    Časovno obdobje določi app.py s filtriranjem podatkov.
    """
    data = _prepare_graph_dataframe(df)

    data = break_long_time_gaps(
        data,
        ["From Grid", "To Grid", "Battery Level"],
        max_gap_hours=2
    )

    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["From Grid"],
        mode="lines",
        name="Prevzeta energija iz omrežja",
        line=dict(color="blue"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["To Grid"],
        mode="lines",
        name="Oddana energija v omrežje (SE viški + HEE)",
        line=dict(color="orange"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Battery Level"],
        mode="lines",
        name="Stanje baterije",
        line=dict(color="green"),
        connectgaps=False,
    ))

    fig.update_layout(
        xaxis_title="Čas",
        yaxis_title="Energija (kWh)",
        template="none",
        height=600
    )

    return finalize_energy_plot(fig, data)


def plot_fixed_simulation(df):
    """
    Izriše ZSROVE / fiksni samooskrbni model.
    Časovno obdobje določi app.py s filtriranjem podatkov.
    """
    data = _prepare_graph_dataframe(df)

    from_grid_col = _first_existing_column(
        data,
        ["From Grid", "Total Energija A+", "Simulacija Energija A+"],
        "prevzem iz omrežja"
    )

    to_grid_col = _first_existing_column(
        data,
        ["To Grid", "Simulacija Energija A-", "Oddana energija v omrežje"],
        "oddaja v omrežje"
    )

    battery_col = _first_existing_column(
        data,
        ["Battery Level", "Stanje baterije"],
        "stanje baterije"
    )

    data = break_long_time_gaps(
        data,
        [from_grid_col, to_grid_col, battery_col],
        max_gap_hours=2
    )

    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data[from_grid_col],
        mode="lines",
        name="Prevzeta energija iz omrežja",
        line=dict(color="blue"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data[to_grid_col],
        mode="lines",
        name="Oddana energija v omrežje (SE viški)",
        line=dict(color="orange"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data[battery_col],
        mode="lines",
        name="Stanje baterije",
        line=dict(color="green"),
        connectgaps=False,
    ))

    fig.update_layout(
        xaxis_title="Čas",
        yaxis_title="Energija (kWh)",
        template="none",
        height=600
    )

    return finalize_energy_plot(fig, data)


def plot_dynamic_simulation(df):
    """
    Izriše dinamični BSP model.
    Časovno obdobje določi app.py s filtriranjem podatkov.
    """
    data = _prepare_graph_dataframe(df)

    data = break_long_time_gaps(
        data,
        ["Charged from Grid", "Discharged to Grid", "Battery Level"],
        max_gap_hours=2
    )

    fig = go.Figure()

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Charged from Grid"],
        mode="lines",
        name="Polnjenje iz omrežja",
        line=dict(color="blue"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Discharged to Grid"],
        mode="lines",
        name="Praznjenje v omrežje",
        line=dict(color="orange"),
        connectgaps=False,
    ))

    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Battery Level"],
        mode="lines",
        name="Stanje baterije",
        line=dict(color="green"),
        connectgaps=False,
    ))

    fig.update_layout(
        xaxis_title="Čas",
        yaxis_title="Energija (kWh)",
        template="none",
        height=600
    )

    return finalize_energy_plot(fig, data)



def _profile_energy_to_power(series):
    """Pretvori 15-min energijo [kWh] v povprecno moc intervala [kW]."""
    return pd.to_numeric(series, errors="coerce").fillna(0.0) * 4.0


def plot_baseline_consumption_profile(df):
    """Samostojen graf baseline/bruto porabe objekta brez vpliva SE in BHEE."""
    data = _prepare_graph_dataframe(df)

    baseline_col = None
    for candidate in [
        "Bruto poraba objekta",
        "Energija A+",
        "Simulacija Energija A+",
    ]:
        if candidate in data.columns:
            baseline_col = candidate
            break

    if baseline_col is None:
        raise KeyError("V podatkih ni stolpca za baseline porabe objekta.")

    data["Baseline porabe (kW)"] = _profile_energy_to_power(data[baseline_col])
    data = break_long_time_gaps(
        data,
        ["Baseline porabe (kW)"],
        max_gap_hours=2,
    )

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Baseline porabe (kW)"],
        mode="lines",
        name="Baseline porabe objekta",
        connectgaps=False,
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "Baseline porabe: %{y:.2f} kW"
            "<extra></extra>"
        ),
    ))

    fig.update_layout(
        title="Baseline porabe objekta",
        xaxis_title="Datum in čas",
        yaxis_title="Povprečna moč v 15-min intervalu (kW)",
        template="none",
        height=520,
    )
    fig.update_yaxes(rangemode="tozero")
    return finalize_energy_plot(fig, data)


def plot_solar_generation_profile(df):
    """Samostojen graf proizvodnega profila SE; vrne None, ce SE ni prisotna."""
    data = _prepare_graph_dataframe(df)
    if "SE proizvodnja" not in data.columns:
        return None

    se_energy = pd.to_numeric(data["SE proizvodnja"], errors="coerce").fillna(0.0)
    if float(se_energy.abs().sum()) <= 1e-9:
        return None

    data["Moč SE (kW)"] = se_energy * 4.0
    data = break_long_time_gaps(data, ["Moč SE (kW)"], max_gap_hours=2)

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["Moč SE (kW)"],
        mode="lines",
        name="Proizvodnja SE",
        connectgaps=False,
        fill="tozeroy",
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "Proizvodnja SE: %{y:.2f} kW"
            "<extra></extra>"
        ),
    ))

    fig.update_layout(
        title="Profil sončne elektrarne (SE)",
        xaxis_title="Datum in čas",
        yaxis_title="Povprečna proizvodna moč v 15-min intervalu (kW)",
        template="none",
        height=520,
    )
    fig.update_yaxes(rangemode="tozero")
    return finalize_energy_plot(fig, data)


def _battery_profile_series(df):
    """Vrne pripravljene BHEE tokove in SoC za ločena grafa."""
    data = _prepare_graph_dataframe(df)

    def s(col):
        if col not in data.columns:
            return pd.Series(0.0, index=data.index, dtype=float)
        return pd.to_numeric(data[col], errors="coerce").fillna(0.0)

    dynamic_columns_present = any(
        col in data.columns
        for col in [
            "Charged from Grid",
            "Charged from Solar",
            "Discharged to Consumption",
        ]
    )

    if dynamic_columns_present:
        charge = s("Charged from Grid") + s("Charged from Solar")
        discharge = s("Discharged to Consumption") + s("Discharged to Grid")
    else:
        charge = s("To Battery")
        discharge = s("Covered by Battery") + s("Discharged to Grid")

    soc = s("Battery Level")
    activity = float(charge.abs().sum() + discharge.abs().sum() + soc.abs().sum())
    return data, charge, discharge, soc, activity


def plot_battery_operation_profile(df):
    """Samostojen graf moči BHEE. + pomeni polnjenje, - praznjenje."""
    data, charge, discharge, soc, activity = _battery_profile_series(df)
    if activity <= 1e-9:
        return None

    data["Neto moč BHEE (kW)"] = (charge - discharge) * 4.0
    data = break_long_time_gaps(
        data,
        ["Neto moč BHEE (kW)"],
        max_gap_hours=2,
    )

    # Polnjenje in praznjenje sta prikazana kot dve barvno ločeni, vendar
    # zvezni krivulji. Ne uporabljamo NaN za nasprotni predznak, ker bi s tem
    # Plotly ustvaril vizualne luknje med zaporednimi 15-min intervali.
    # Namesto tega neaktivni del vsake serije leži na ničelni osi. Dejanske
    # daljše časovne vrzeli, ki jih vstavi break_long_time_gaps(), ostanejo NaN.
    net_power = pd.to_numeric(data["Neto moč BHEE (kW)"], errors="coerce")
    charging_power = net_power.clip(lower=0.0)
    discharging_power = net_power.clip(upper=0.0)

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=charging_power,
        mode="lines",
        name="Polnjenje BHEE (+)",
        connectgaps=False,
        line=dict(color=THEME["cyan"], width=2.0, shape="linear"),
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "Polnjenje BHEE: %{y:.2f} kW"
            "<extra></extra>"
        ),
    ))
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=discharging_power,
        mode="lines",
        name="Praznjenje BHEE (−)",
        connectgaps=False,
        line=dict(color=THEME["purple"], width=2.0, shape="linear"),
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "Praznjenje BHEE: %{y:.2f} kW"
            "<extra></extra>"
        ),
    ))

    fig.update_layout(
        title="Moč baterijskega hranilnika (BHEE)",
        xaxis_title="Datum in čas",
        yaxis_title="Moč BHEE (kW)",
        template="none",
        height=500,
    )
    fig.update_yaxes(zeroline=True)
    return finalize_energy_plot(fig, data)


def plot_battery_soc_profile(df, battery_capacity_kwh, battery_working_range=0.8):
    """Ločen graf fizičnega SoC BHEE v %. Battery Level je energija znotraj uporabnega območja."""
    data, charge, discharge, soc, activity = _battery_profile_series(df)
    if activity <= 1e-9 or float(soc.abs().sum()) <= 1e-9:
        return None

    nameplate_capacity = max(float(battery_capacity_kwh or 0.0), 0.0)
    working_range = max(min(float(battery_working_range or 0.0), 1.0), 0.0)
    usable_capacity = nameplate_capacity * working_range

    # Pri fixed modelu lahko uporabno kapaciteto dodatno preverimo neposredno
    # iz diagnostičnega stolpca. To prepreči napačen % ob drugačni nastavitvi.
    if "DIAG Battery free space [kWh]" in data.columns:
        free_space = pd.to_numeric(
            data["DIAG Battery free space [kWh]"], errors="coerce"
        ).fillna(0.0)
        inferred = pd.to_numeric(soc + free_space, errors="coerce").replace(0, pd.NA).dropna()
        if not inferred.empty:
            inferred_capacity = float(inferred.median())
            if inferred_capacity > 1e-9:
                usable_capacity = inferred_capacity

    if usable_capacity <= 1e-9:
        return None

    # Battery Level v modelu predstavlja energijo znotraj uporabnega delovnega
    # območja. Pri privzetem delovnem razponu 0,8 to pomeni fizični SoC 10-90 %.
    soc_min_pct = (1.0 - working_range) * 50.0
    soc_max_pct = 100.0 - soc_min_pct
    data["SoC (%)"] = (
        soc_min_pct + (soc / usable_capacity) * (soc_max_pct - soc_min_pct)
    ).clip(lower=0.0, upper=100.0)
    data = break_long_time_gaps(data, ["SoC (%)"], max_gap_hours=2)

    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=data["Časovna značka"],
        y=data["SoC (%)"],
        mode="lines",
        name="SoC BHEE",
        connectgaps=False,
        line=dict(color=THEME["teal"], width=2.0),
        fill="tozeroy",
        fillcolor="rgba(0, 207, 200, 0.10)",
        hovertemplate=(
            "<b>%{x|%d.%m.%Y %H:%M}</b><br>"
            "SoC: %{y:.1f} %"
            "<extra></extra>"
        ),
    ))

    fig.update_layout(
        title="Stanje napolnjenosti baterije (SoC)",
        xaxis_title="Datum in čas",
        yaxis_title="SoC (%)",
        template="none",
        height=440,
    )
    fig.update_yaxes(range=[0, 100], dtick=20, ticksuffix=" %")
    fig = finalize_energy_plot(fig, data)
    # Tema privzeto vse BHEE/SoC serije obarva vijolično; tukaj SoC namenoma
    # ločimo s teal barvo, da je vizualno jasno različen od grafa moči BHEE.
    fig.update_traces(line=dict(color=THEME["teal"], width=2.0))
    return fig


def plot_community_consumption_selection(consumption_df):
    """
    Graf porabe izbranih članov skupnosti.
    Prikaže:
    - skupno porabo skupnosti
    - posamezne člane skupnosti
    """
    if consumption_df is None or consumption_df.empty:
        raise ValueError("Consumption DataFrame je prazen.")

    if "Skupna poraba skupnosti" not in consumption_df.columns:
        raise ValueError("V consumption_df manjka stolpec 'Skupna poraba skupnosti'.")

    member_columns = [
        col for col in consumption_df.columns
        if col not in ["timestamp", "Skupna poraba skupnosti"]
    ]

    fig = go.Figure()

    x_values = consumption_df["timestamp"] if "timestamp" in consumption_df.columns else consumption_df.index

    fig.add_trace(go.Scatter(
        x=x_values,
        y=consumption_df["Skupna poraba skupnosti"],
        mode="lines",
        name="Skupna poraba skupnosti",
        line=dict(width=3)
    ))

    for col in member_columns:
        fig.add_trace(go.Scatter(
            x=x_values,
            y=consumption_df[col],
            mode="lines",
            name=col,
            line=dict(width=1),
            opacity=0.7
        ))

        fig.update_layout(
            title="Poraba izbranih članov skupnosti",
            xaxis_title="Čas",
            yaxis_title="Poraba [kWh]",
            hovermode="x unified",
            template="none",
            height=650,
            legend=dict(
                orientation="h",
                yanchor="top",
                y=-0.25,
                xanchor="center",
                x=0.5
            ),

            margin=dict(
                l=40,
                r=40,
                t=60,
                b=120
            )
        )

    return apply_app_plot_theme(fig)


def plot_community_consumption_vs_generation(prepared_df):
    """
    Graf:
    - skupna poraba skupnosti
    - skupna proizvodnja skupnosti
    - posamezni proizvodni viri

    Pričakuje DataFrame, ki vsebuje:
    - timestamp (opcijsko)
    - Skupna poraba skupnosti
    - Skupna proizvodnja skupnosti
    - posamezne stolpce proizvodnih virov
    """
    if prepared_df is None or prepared_df.empty:
        raise ValueError("Prepared DataFrame je prazen.")

    required_cols = ["Skupna poraba skupnosti", "Skupna proizvodnja skupnosti"]
    for col in required_cols:
        if col not in prepared_df.columns:
            raise ValueError(f"V prepared_df manjka stolpec '{col}'.")

    excluded_cols = {
        "timestamp",
        "Skupna poraba skupnosti",
        "Skupna proizvodnja skupnosti",
        "Neposredna lastna raba",
        "Prevzem iz omrežja",
        "Oddaja v omrežje",
    }

    generation_columns = [
        col for col in prepared_df.columns
        if col not in excluded_cols
    ]

    fig = go.Figure()

    x_values = prepared_df["timestamp"] if "timestamp" in prepared_df.columns else prepared_df.index

    # Skupna poraba
    fig.add_trace(go.Scatter(
        x=x_values,
        y=prepared_df["Skupna poraba skupnosti"],
        mode="lines",
        name="Skupna poraba skupnosti",
        line=dict(width=3)
    ))

    # Posamezni proizvodni viri
    for col in generation_columns:
        fig.add_trace(go.Scatter(
            x=x_values,
            y=prepared_df[col],
            mode="lines",
            name=col,
            line=dict(width=1),
            opacity=0.5,
            visible="legendonly"
        ))

    # Skupna proizvodnja
    fig.add_trace(go.Scatter(
        x=x_values,
        y=prepared_df["Skupna proizvodnja skupnosti"],
        mode="lines",
        name="Skupna proizvodnja skupnosti",
        line=dict(width=3)
    ))

    fig.update_layout(
        title="Skupna poraba in proizvodnja skupnosti",
        xaxis_title="Čas",
        yaxis_title="Energija [kWh]",
        hovermode="x unified",
        template="none",
        height=650,
        legend=dict(
            orientation="h",
            yanchor="top",
            y=-0.25,
            xanchor="center",
            x=0.5
        ),
        margin=dict(
            l=40,
            r=40,
            t=60,
            b=120
        )
    )

    return apply_app_plot_theme(fig)

def plot_community_allocation_summary(summary_df):

    df = summary_df.copy()

    if "Član skupnosti" not in df.columns:
        raise ValueError("V summary_df manjka stolpec 'Član skupnosti'.")

    df = df[df["Član skupnosti"] != "SKUPAJ"].copy()

    required_cols = [
        "Skupna poraba [kWh]",
        "Dodeljena proizvodnja [kWh]",
        "Neposredna raba [kWh]",
        "Manko iz omrežja [kWh]",
        "Višek [kWh]",
    ]
    for col in required_cols:
        if col not in df.columns:
            raise ValueError(f"V summary_df manjka stolpec '{col}'.")

    fig = go.Figure()

    fig.add_bar(
        x=df["Član skupnosti"],
        y=pd.to_numeric(df["Skupna poraba [kWh]"], errors="coerce").fillna(0),
        name="Skupna poraba [kWh]"
    )

    fig.add_bar(
        x=df["Član skupnosti"],
        y=pd.to_numeric(df["Dodeljena proizvodnja [kWh]"], errors="coerce").fillna(0),
        name="Dodeljena proizvodnja [kWh]"
    )

    fig.add_bar(
        x=df["Član skupnosti"],
        y=pd.to_numeric(df["Neposredna raba [kWh]"], errors="coerce").fillna(0),
        name="Neposredna raba [kWh]"
    )

    fig.add_bar(
        x=df["Član skupnosti"],
        y=pd.to_numeric(df["Manko iz omrežja [kWh]"], errors="coerce").fillna(0),
        name="Manko iz omrežja [kWh]"
    )

    fig.add_bar(
        x=df["Član skupnosti"],
        y=pd.to_numeric(df["Višek [kWh]"], errors="coerce").fillna(0),
        name="Višek [kWh]"
    )

    fig.update_layout(
        barmode="group",
        height=650,
        xaxis_title="Član skupnosti",
        yaxis_title="Energija [kWh]",
        legend_title="Kazalnik"
    )

    return apply_app_plot_theme(fig)

def plot_production_battery_soc(battery_debug_df):

    df = battery_debug_df.copy()

    if "timestamp" not in df.columns:
        raise ValueError("V battery_debug_df manjka stolpec 'timestamp'.")

    soc_columns = [col for col in df.columns if "SoC baterije [kWh]" in col]

    if not soc_columns:
        raise ValueError("Ni stolpcev za SoC baterij.")

    fig = go.Figure()

    for col in soc_columns:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | SoC baterije [kWh]", "")
            )
        )

    fig.update_layout(
        height=550,
        xaxis_title="Čas",
        yaxis_title="SoC [kWh]",
        legend_title="Baterija"
    )

    return apply_app_plot_theme(fig)

def plot_production_battery_surplus_debug(battery_debug_df):

    df = battery_debug_df.copy()

    if "timestamp" not in df.columns:
        raise ValueError("V battery_debug_df manjka stolpec 'timestamp'.")

    before_cols = [col for col in df.columns if "Višek SE pred baterijo" in col]
    after_cols = [col for col in df.columns if "Višek SE po bateriji" in col]

    if not before_cols and not after_cols:
        raise ValueError("Ni stolpcev za višek SE pred/po bateriji.")

    fig = go.Figure()

    for col in before_cols:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | Višek SE pred baterijo", " | višek pred")
            )
        )

    for col in after_cols:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | Višek SE po bateriji", " | višek po")
            )
        )

    fig.update_layout(
        height=550,
        xaxis_title="Čas",
        yaxis_title="Energija [kWh]",
        legend_title="Viški SE"
    )

    return apply_app_plot_theme(fig)

def plot_production_battery_debug_combined(battery_debug_df):

    df = battery_debug_df.copy()

    if "timestamp" not in df.columns:
        raise ValueError("V battery_debug_df manjka stolpec 'timestamp'.")

    soc_columns = [col for col in df.columns if "SoC baterije [kWh]" in col]
    before_cols = [col for col in df.columns if "Višek SE pred baterijo" in col]
    after_cols = [col for col in df.columns if "Višek SE po bateriji" in col]

    if not soc_columns and not before_cols and not after_cols:
        raise ValueError("Ni stolpcev za SoC ali višek SE.")

    fig = go.Figure()

    for col in soc_columns:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | SoC baterije [kWh]", " | SoC"),
                yaxis="y1"
            )
        )

    for col in before_cols:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | Višek SE pred baterijo", " | višek pred"),
                yaxis="y2"
            )
        )

    for col in after_cols:
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=pd.to_numeric(df[col], errors="coerce").fillna(0),
                mode="lines",
                name=col.replace(" | Višek SE po bateriji", " | višek po"),
                yaxis="y2"
            )
        )

    fig.update_layout(
        height=600,
        xaxis=dict(title="Čas"),
        yaxis=dict(
            title="SoC [kWh]",
            side="left"
        ),
        yaxis2=dict(
            title="Višek SE [kWh]",
            overlaying="y",
            side="right"
        ),
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="left",
            x=0
        )
    )

    return apply_app_plot_theme(fig)