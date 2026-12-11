import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from ui_theme import apply_app_plot_theme
from plotly.subplots import make_subplots
from io import BytesIO
from openpyxl.styles import Font


def excel_column_name(index):
    name = ""
    index += 1  # 0-based -> 1-based
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


class ReactivePowerCalculator:
    def __init__(
        self,
        df,
        time_col,
        q_plus_col,
        q_minus_col,
        max_power=100,
        reactive_kvarh_price=0.0094,
        tax=1.22,
    ):
        self.raw_df = df.copy()
        self.time_col = time_col
        self.q_plus_col = q_plus_col
        self.q_minus_col = q_minus_col
        self.max_power = max_power
        self.reactive_kvarh_price = reactive_kvarh_price
        self.tax = tax
        self.df = self._prepare_dataframe()

    def _prepare_dataframe(self):
        df = self.raw_df.copy()

        df = df[[self.time_col, self.q_plus_col, self.q_minus_col]].copy()
        df.columns = ["Časovna značka", "Q+ Prejeta jalova moč", "Q- Oddana jalova moč"]

        df["Časovna značka"] = pd.to_datetime(
            df["Časovna značka"],
            errors="coerce",
            dayfirst=True
        )

        df["Q+ Prejeta jalova moč"] = pd.to_numeric(
            df["Q+ Prejeta jalova moč"], errors="coerce"
        ).fillna(0)

        df["Q- Oddana jalova moč"] = pd.to_numeric(
            df["Q- Oddana jalova moč"], errors="coerce"
        ).fillna(0)

        df = df.dropna(subset=["Časovna značka"]).copy()
        df = df.sort_values("Časovna značka").reset_index(drop=True)

        df["Time diff (h)"] = df["Časovna značka"].diff().dt.total_seconds() / 3600.0
        df.loc[0, "Time diff (h)"] = 0.0
        df["Time diff (h)"] = df["Time diff (h)"].fillna(0.0)


        return df

    def calculate_reactive_power_after_compensation(self, x):
        if x > self.max_power:
            return x - self.max_power
        elif x < -self.max_power:
            return x + self.max_power
        else:
            return 0

    def calculate_power_profile(self):
        df = self.df.copy()

        df["Q+ po kompenzaciji"] = df["Q+ Prejeta jalova moč"].apply(
            self.calculate_reactive_power_after_compensation
        )
        df["Q- po kompenzaciji"] = df["Q- Oddana jalova moč"].apply(
            self.calculate_reactive_power_after_compensation
        )

        l_imported = (df["Q+ Prejeta jalova moč"] * df["Time diff (h)"]).sum()
        c_exported = (df["Q- Oddana jalova moč"] * df["Time diff (h)"]).sum()
        total_before = l_imported + c_exported

        l_after_comp = (df["Q+ po kompenzaciji"] * df["Time diff (h)"]).sum()
        c_after_comp = (df["Q- po kompenzaciji"] * df["Time diff (h)"]).sum()
        total_after = l_after_comp + c_after_comp

        compensated_energy = total_before - total_after
        price_before = total_before * self.reactive_kvarh_price * self.tax
        savings = compensated_energy * self.reactive_kvarh_price * self.tax

        max_reactive_power = max(
            df["Q+ Prejeta jalova moč"].max(),
            df["Q- Oddana jalova moč"].max()
        )

        if total_before > 0:
            compensation_factor = (1 - (total_after / total_before)) * 100
        else:
            compensation_factor = 0.0

        summary = {
            "Imported reactive energy (L) [kVArh]": l_imported,
            "Exported reactive energy (C) [kVArh]": c_exported,
            "Total reactive energy before [kVArh]": total_before,
            "Reactive energy price before [€]": price_before,
            "Compensation power [kVAr]": self.max_power,
            "Maximum reactive power [kVAr]": max_reactive_power,
            "Reactive energy after (L) [kVArh]": l_after_comp,
            "Reactive energy after (C) [kVArh]": c_after_comp,
            "Total reactive energy after [kVArh]": total_after,
            "Compensated reactive energy [kVArh]": compensated_energy,
            "Compensation factor [%]": compensation_factor,
            "Savings [€]": savings,
            "Reactive energy price [€/kVArh]": self.reactive_kvarh_price,
        }

        return df, summary

    def create_plotly_figure(self, df):
        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.12,
            subplot_titles=("Pred kompenzacijo", "Po kompenzaciji")
        )

        fig.add_trace(
            go.Scatter(
                x=df["Časovna značka"],
                y=df["Q+ Prejeta jalova moč"],
                mode="lines",
                name="Q+ Prejeta jalova moč"
            ),
            row=1,
            col=1
        )

        fig.add_trace(
            go.Scatter(
                x=df["Časovna značka"],
                y=df["Q- Oddana jalova moč"],
                mode="lines",
                name="Q- Oddana jalova moč"
            ),
            row=1,
            col=1
        )

        fig.add_trace(
            go.Scatter(
                x=df["Časovna značka"],
                y=df["Q+ po kompenzaciji"],
                mode="lines",
                name="Q+ po kompenzaciji"
            ),
            row=2,
            col=1
        )

        fig.add_trace(
            go.Scatter(
                x=df["Časovna značka"],
                y=df["Q- po kompenzaciji"],
                mode="lines",
                name="Q- po kompenzaciji"
            ),
            row=2,
            col=1
        )

        fig.update_yaxes(title_text="Moč [kVAr]", row=1, col=1)
        fig.update_yaxes(title_text="Moč [kVAr]", row=2, col=1)
        fig.update_xaxes(title_text="Čas", row=2, col=1)

        fig.update_layout(
            height=750,
            margin=dict(l=40, r=20, t=70, b=40),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
            hovermode="x unified"
        )

        return apply_app_plot_theme(fig)


def render_reactive_power_section():
    st.header("Analiza jalove moči", divider="gray")

    uploaded_file = st.file_uploader(
        "Naloži CSV ali Excel datoteko z meritvami jalove moči",
        type=["csv", "xlsx", "xls"],
        key="reactive_power_file"
    )

    if uploaded_file is None:
        st.info("Najprej naloži CSV datoteko.")
        return

    try:
        file_name = uploaded_file.name.lower()

        if file_name.endswith(".csv"):
            try:
                # EU format
                df_raw = pd.read_csv(uploaded_file, sep=";", decimal=",")
            except Exception:
                uploaded_file.seek(0)
                df_raw = pd.read_csv(uploaded_file)

        elif file_name.endswith((".xlsx", ".xls")):
            df_raw = pd.read_excel(uploaded_file)

        else:
            st.error("Nepodprt format datoteke.")
            return

    except Exception as e:
        st.error(f"Datoteke ni bilo mogoče prebrati: {e}")
        return

    if df_raw.empty:
        st.warning("Datoteka je prazna.")
        return

    st.subheader("Izbira stolpcev")

    available_columns = list(df_raw.columns)

    column_options = []
    for i, col in enumerate(available_columns):
        excel_col = excel_column_name(i)
        label = f"{excel_col} — {col}"
        column_options.append((label, col))

    option_labels = [item[0] for item in column_options]
    label_to_column = {label: col for label, col in column_options}

    def get_default_label(target_name):
        if target_name in available_columns:
            idx = available_columns.index(target_name)
            return option_labels[idx]
        return option_labels[0]

    col_map1, col_map2, col_map3 = st.columns(3)

    with col_map1:
        time_label = st.selectbox(
            "Stolpec za časovno značko",
            options=option_labels,
            index=option_labels.index(get_default_label("Časovna značka")),
            key="reactive_time_col"
        )

    with col_map2:
        q_plus_label = st.selectbox(
            "Stolpec za Q+ Prejeta jalova moč",
            options=option_labels,
            index=option_labels.index(get_default_label("Q+ Prejeta jalova moč")),
            key="reactive_qplus_col"
        )

    with col_map3:
        q_minus_label = st.selectbox(
            "Stolpec za Q- Oddana jalova moč",
            options=option_labels,
            index=option_labels.index(get_default_label("Q- Oddana jalova moč")),
            key="reactive_qminus_col"
        )

    time_col = label_to_column[time_label]
    q_plus_col = label_to_column[q_plus_label]
    q_minus_col = label_to_column[q_minus_label]

    if len({time_col, q_plus_col, q_minus_col}) < 3:
        st.error("Za čas, Q+ in Q- moraš izbrati tri različne stolpce.")
        return

    st.subheader("Nastavitve kompenzacije")

    graph_col, side_col = st.columns([4, 1.3])

    try:
        preview_df = df_raw[[q_plus_col, q_minus_col]].copy()
        preview_df[q_plus_col] = pd.to_numeric(preview_df[q_plus_col], errors="coerce").fillna(0)
        preview_df[q_minus_col] = pd.to_numeric(preview_df[q_minus_col], errors="coerce").fillna(0)

        max_input_reactive_power = max(
            preview_df[q_plus_col].max(),
            preview_df[q_minus_col].max()
        )
    except Exception:
        max_input_reactive_power = 0.0

    with side_col:
        max_power = st.slider(
            "Predlagana kompenzacijska moč [kVAr]",
            min_value=0,
            max_value=1000,
            value=100,
            step=10,
            key="reactive_slider_power"
        )

        reactive_kvarh_price = st.number_input(
            "Cena jalove energije [€/kVArh]",
            min_value=0.0,
            value=0.0094,
            step=0.0001,
            format="%.4f",
            key="reactive_price_input"
        )

        st.markdown(
            f"""
            <div style="font-size:18px;">
                Maksimalna jalova moč v vhodnih podatkih: 
                <b style="font-size:22px;">{max_input_reactive_power:,.2f} kVAr</b>
            </div>
            """,
            unsafe_allow_html=True
        )

    try:
        calculator = ReactivePowerCalculator(
            df=df_raw,
            time_col=time_col,
            q_plus_col=q_plus_col,
            q_minus_col=q_minus_col,
            max_power=max_power,
            reactive_kvarh_price=reactive_kvarh_price,
            tax=1.22,
        )

        df_result, summary = calculator.calculate_power_profile()
        fig = calculator.create_plotly_figure(df_result)

        with graph_col:
            st.plotly_chart(fig, use_container_width=True)

        st.subheader("Povzetek izračuna")

        m1, m2, m3, m4 = st.columns(4)
        m1.metric(
            "Jalova energija pred kompenzacijo [kVArh]",
            f"{summary['Total reactive energy before [kVArh]']:.1f}"
        )
        m2.metric(
            "Jalova energija po kompenzaciji [kVArh]",
            f"{summary['Total reactive energy after [kVArh]']:.1f}"
        )
        m3.metric(
            "Prihranek [€]",
            f"{summary['Savings [€]']:.2f}"
        )
        m4.metric(
            "Faktor kompenzacije [%]",
            f"{summary['Compensation factor [%]']:.1f}"
        )

        st.subheader("Podrobnosti")

        details_rows = [
            {"Parameter": "Predlagana kompenzacijska moč", "Vrednost": summary["Compensation power [kVAr]"], "Enota": "kVAr"},
            {"Parameter": "Maksimalna jalova moč", "Vrednost": summary["Maximum reactive power [kVAr]"], "Enota": "kVAr"},
            {"Parameter": "Prihranek", "Vrednost": summary["Savings [€]"], "Enota": "€"},
            {"Parameter": "Cena jalove energije", "Vrednost": summary["Reactive energy price [€/kVArh]"], "Enota": "€/kVArh"},
            {"Parameter": "Prevzeta jalova energija (L)", "Vrednost": summary["Imported reactive energy (L) [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Oddana jalova energija (C)", "Vrednost": summary["Exported reactive energy (C) [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Skupna jalova energija pred kompenzacijo", "Vrednost": summary["Total reactive energy before [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Strošek jalove energije pred kompenzacijo", "Vrednost": summary["Reactive energy price before [€]"], "Enota": "€"},
            {"Parameter": "Prevzeta jalova energija po kompenzaciji", "Vrednost": summary["Reactive energy after (L) [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Oddana jalova energija po kompenzaciji", "Vrednost": summary["Reactive energy after (C) [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Skupna jalova energija po kompenzaciji", "Vrednost": summary["Total reactive energy after [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Kompenzirana jalova energija", "Vrednost": summary["Compensated reactive energy [kVArh]"], "Enota": "kVArh"},
            {"Parameter": "Faktor kompenzacije", "Vrednost": summary["Compensation factor [%]"], "Enota": "%"},
        ]

        details_df = pd.DataFrame(details_rows)

        def format_detail_value(row):
            if row["Enota"] == "%":
                return f"{row['Vrednost']:.1f}"
            elif row["Enota"] == "€":
                return f"{row['Vrednost']:.2f}"
            elif row["Enota"] == "€/kVArh":
                return f"{row['Vrednost']:.4f}"
            elif row["Enota"] in ["kVArh", "kVAr"]:
                return f"{row['Vrednost']:,.2f}"
            return str(row["Vrednost"])

        details_df["Vrednost"] = details_df.apply(format_detail_value, axis=1)

        st.dataframe(
            details_df,
            use_container_width=True,
            hide_index=True
        )

        with st.expander("Predogled vhodnih podatkov"):
            st.dataframe(df_raw.head(30), use_container_width=True)

        with st.expander("Predogled rezultatov"):
            st.dataframe(df_result.head(50), use_container_width=True)

        output = BytesIO()

        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            # 1. LIST: POVZETEK
            details_export = pd.DataFrame(details_rows)
            details_export.to_excel(writer, index=False, sheet_name="Povzetek")

            # 2. LIST: 15-MIN PODATKI
            df_result.to_excel(writer, index=False, sheet_name="15 - min podatki")

            # OBLIKOVANJE
            workbook = writer.book

            # Povzetek sheet
            ws_summary = writer.sheets["Povzetek"]

            # Header bold
            for cell in ws_summary[1]:
                cell.font = Font(bold=True)

            # Prve 3 vrstice podatkov (vrstice 2, 3, 4) bold + večja pisava
            for row_idx in [2, 3, 4]:
                for cell in ws_summary[row_idx]:
                    cell.font = Font(bold=True, size=13)

            # Širine stolpcev na summary
            for col in ws_summary.columns:
                max_length = 0
                col_letter = col[0].column_letter

                for cell in col:
                    try:
                        if cell.value is not None:
                            max_length = max(max_length, len(str(cell.value)))
                    except Exception:
                        pass

                adjusted_width = max(max_length + 2, 20)
                ws_summary.column_dimensions[col_letter].width = adjusted_width

            # 15-min podatki sheet
            ws_data = writer.sheets["15 - min podatki"]

            for cell in ws_data[1]:
                cell.font = Font(bold=True)

            for col in ws_data.columns:
                max_length = 0
                col_letter = col[0].column_letter

                for cell in col:
                    try:
                        if cell.value is not None:
                            max_length = max(max_length, len(str(cell.value)))
                    except Exception:
                        pass

                adjusted_width = max(max_length + 2, 20)
                ws_data.column_dimensions[col_letter].width = adjusted_width

        output.seek(0)

        base_name = uploaded_file.name.rsplit(".", 1)[0]
        output_file_name = f"Analiza Jalove moči - {base_name}.xlsx"

        st.download_button(
            label="Prenesi rezultate kot Excel",
            data=output,
            file_name=output_file_name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="download_reactive_results_excel"
        )

    except Exception as e:
        st.error(f"Napaka pri obdelavi datoteke: {e}")