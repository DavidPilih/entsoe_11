#community_section_gui.py

import streamlit as st
import pandas as pd
from plotting import plot_community_consumption_selection,plot_community_consumption_vs_generation, plot_community_allocation_summary, plot_production_battery_debug_combined
from community_loader import get_excel_sheets,get_excel_columns, preview_excel_sheet, load_consumption_community_excel
from community_generation_loader import load_generation_sources
from community_data_processor import prepare_community_input_data, calculate_basic_community_flows
from community_allocation_optimizer import optimize_annual_shares, apply_annual_shares, optimize_monthly_shares, apply_monthly_shares
from community_share_utils import rebalance_shares_with_locks,build_initial_shares_editor_df,build_generation_df_for_optimization,build_generation_preview_df
from community_ui_helpers import build_consumption_member_summary,build_generation_summary,build_allocation_summary_from_result_df,add_total_row_to_allocation_summary
from community_battery_models import simulate_all_production_side_batteries, simulate_consumer_side_batteries
from community_export import export_community_analysis_excel
from constants import Constants

def rebalance_monthly_shares_df(df_monthly: pd.DataFrame) -> pd.DataFrame:
    """
    Za vsak mesec posebej preračuna deleže na 100 %.
    Pri mesečnem editorju za zdaj ni zaklepanja deležev.
    """
    if df_monthly is None or df_monthly.empty:
        return df_monthly

    df = df_monthly.copy()
    df["Delež [%]"] = pd.to_numeric(df["Delež [%]"], errors="coerce").fillna(0.0)

    out_parts = []
    for month, grp in df.groupby("Mesec", dropna=False):
        grp = grp.copy()
        total = float(grp["Delež [%]"].sum())

        if total > 0:
            grp["Delež [%]"] = grp["Delež [%]"] / total * 100.0
        else:
            n = len(grp)
            if n > 0:
                grp["Delež [%]"] = 100.0 / n

        grp["Delež [%]"] = grp["Delež [%]"].round(4)

        diff = round(100.0 - float(grp["Delež [%]"].sum()), 4)
        if len(grp) > 0 and abs(diff) > 0:
            first_idx = grp.index[0]
            grp.loc[first_idx, "Delež [%]"] = round(float(grp.loc[first_idx, "Delež [%]"]) + diff, 4)

        out_parts.append(grp)

    return pd.concat(out_parts, axis=0).reset_index(drop=True)


def monthly_editor_df_to_dict(df_monthly: pd.DataFrame) -> dict:
    """
    Pretvori editor tabelo v slovar:
    {
        "2026-01": {"Član 1": 0.35, "Član 2": 0.65},
        ...
    }
    """
    result = {}

    if df_monthly is None or df_monthly.empty:
        return result

    df = df_monthly.copy()
    df["Delež [%]"] = pd.to_numeric(df["Delež [%]"], errors="coerce").fillna(0.0)

    for month, grp in df.groupby("Mesec", dropna=False):
        result[str(month)] = {
            str(row["Član skupnosti"]): float(row["Delež [%]"]) / 100.0
            for _, row in grp.iterrows()
        }

    return result

def get_configured_member_names() -> list[str]:
    if "community_consumption_df" in st.session_state:
        return [
            col for col in st.session_state["community_consumption_df"].columns
            if col not in ["timestamp", "Skupna poraba skupnosti", "Blok", "Mesec"]
        ]

    selected_columns = st.session_state.get("community_selected_columns", [])
    rename_members = st.session_state.get("community_rename_members_toggle", False)

    member_names = []
    for i, col_name in enumerate(selected_columns):
        if rename_members:
            member_names.append(st.session_state.get(f"community_member_name_{i}", f"Član {i+1}"))
        else:
            member_names.append(col_name)

    return member_names


def build_consumer_battery_configs(member_names: list[str]) -> list[dict]:
    battery_eff = 1.0 - float(Constants.izgube)
    configs = []

    for i, member_name in enumerate(member_names):
        power_value = st.session_state.get(f"cons_battery_power_{i}", 0.0)
        soc_min_value = st.session_state.get(f"cons_battery_soc_min_{i}", 15.0)

        configs.append({
            "member_name": member_name,
            "battery_enabled": st.session_state.get(f"cons_battery_enabled_{i}", False),
            "capacity_kwh": st.session_state.get(f"cons_battery_capacity_{i}", 0.0),
            "charge_power_kw": power_value,
            "discharge_power_kw": power_value,
            "soc_initial_percent": soc_min_value,
            "soc_min_percent": soc_min_value,
            "soc_max_percent": st.session_state.get(f"cons_battery_soc_max_{i}", 95.0),
            "charge_efficiency": battery_eff,
            "discharge_efficiency": battery_eff,
        })

    return configs

def get_total_battery_metrics() -> tuple[float, float, float]:
    total_charge = 0.0
    total_discharge = 0.0
    total_capacity = 0.0

    if "community_battery_debug_df" in st.session_state:
        battery_df = st.session_state["community_battery_debug_df"]
        charge_cols = [c for c in battery_df.columns if " | Polnjenje baterije" in c]
        discharge_cols = [c for c in battery_df.columns if " | Praznjenje baterije" in c]

        if charge_cols:
            total_charge += float(battery_df[charge_cols].sum().sum())
        if discharge_cols:
            total_discharge += float(battery_df[discharge_cols].sum().sum())

        n_sources_state = int(st.session_state.get("n_sources", 0))
        for i in range(n_sources_state):
            if st.session_state.get(f"prod_battery_enabled_{i}", False):
                total_capacity += float(st.session_state.get(f"prod_battery_capacity_{i}", 0.0))

    if "community_consumer_battery_debug_df" in st.session_state:
        battery_df = st.session_state["community_consumer_battery_debug_df"]
        charge_cols = [c for c in battery_df.columns if " | Polnjenje baterije poraba" in c]
        discharge_cols = [c for c in battery_df.columns if " | Praznjenje baterije poraba" in c]

        if charge_cols:
            total_charge += float(battery_df[charge_cols].sum().sum())
        if discharge_cols:
            total_discharge += float(battery_df[discharge_cols].sum().sum())

        member_names = get_configured_member_names()
        for i, _member_name in enumerate(member_names):
            if st.session_state.get(f"cons_battery_enabled_{i}", False):
                total_capacity += float(st.session_state.get(f"cons_battery_capacity_{i}", 0.0))

    cycles = total_discharge / total_capacity if total_capacity > 0 else 0.0
    return total_charge, total_discharge, cycles

def render_community_section():
    st.title(":orange[Analiza skupnosti]")

    # =========================================================
    # 1. PROFILI PORABE ČLANOV
    # =========================================================
    st.header("Profili porabe članov skupnosti", divider="orange")

    col1, col2 = st.columns([2, 1])

    with col1:
        uploaded_community_excel = st.file_uploader(
            "Naloži Excel datoteko s porabniki skupnosti",
            type=["xlsx"],
            key="community_excel_upload"
        )

    with col2:
        st.markdown("<br>", unsafe_allow_html=True)
        use_single_excel = st.toggle(
            "En Excel za več članov",
            value=True,
            key="use_single_excel"
        )

    if use_single_excel:
        st.subheader("Izbor stolpcev porabe za skupnost")

        if uploaded_community_excel is not None:
            try:
                excel_sheet_names = get_excel_sheets(uploaded_community_excel)

                selected_sheet = st.selectbox(
                    "Izberi list v Excel datoteki",
                    options=excel_sheet_names,
                    key="community_selected_sheet"
                )

                selected_sheet_columns = get_excel_columns(uploaded_community_excel, selected_sheet)

                timestamp_column = st.selectbox(
                    "Izberi stolpec s časom",
                    options=selected_sheet_columns,
                    key="community_timestamp_column"
                )

                selected_columns = st.multiselect(
                    "Izberi stolpce, ki predstavljajo člane skupnosti",
                    options=selected_sheet_columns,
                    default=[],
                    key="community_selected_columns"
                )

                rename_members = st.toggle(
                    "Želim preimenovati člane skupnosti",
                    value=False,
                    key="community_rename_members_toggle"
                )

                renamed_members = {}
                if rename_members and selected_columns:
                    st.markdown("#### Imena članov skupnosti")
                    for i, col_name in enumerate(selected_columns):
                        renamed_members[col_name] = st.text_input(
                            f"Ime za stolpec '{col_name}'",
                            value=f"Član {i+1}",
                            key=f"community_member_name_{i}"
                        )

                preview_df = preview_excel_sheet(uploaded_community_excel, selected_sheet, nrows=10)
                st.markdown("#### Predogled naložene datoteke")
                st.dataframe(preview_df, use_container_width=True)

                if selected_columns:
                    st.success(f"Izbranih članov skupnosti: {len(selected_columns)}")


                if "community_consumption_df" in st.session_state:
                    try:
                        fig_consumption = plot_community_consumption_selection(
                            st.session_state["community_consumption_df"]
                        )
                        st.plotly_chart(fig_consumption, use_container_width=True)
                    except Exception as e:
                        st.warning(f"Grafa porabe ni bilo možno prikazati: {e}")

                if "community_consumption_df" in st.session_state:
                    cons_df = st.session_state["community_consumption_df"].copy()
                    meta = st.session_state.get("community_consumption_meta", {})

                    st.markdown("#### Povzetek po članih")
                    st.dataframe(
                        build_consumption_member_summary(cons_df, meta),
                        use_container_width=True
                    )

                    warnings = meta.get("warnings", [])
                    for warn in warnings:
                        st.warning(warn)

            except Exception as e:
                st.error(f"Napaka pri pripravi izbire stolpcev: {e}")

        else:
            st.info("Najprej naloži Excel datoteko, nato bo možen izbor lista in stolpcev.")

    else:
        st.subheader("Ločeni profili porabe po članih")

        n_members = st.number_input(
            "Število članov skupnosti",
            min_value=1,
            max_value=20,
            value=3,
            step=1,
            key="community_n_members_manual"
        )

        for i in range(int(n_members)):
            st.markdown(f"### Član {i+1}")
            col1, col2, col3 = st.columns(3)

            with col1:
                st.text_input(
                    f"Naziv člana {i+1}",
                    value=f"Član {i+1}",
                    key=f"community_manual_member_name_{i}"
                )

            with col2:
                st.file_uploader(
                    f"Naloži CSV/Excel profil porabe za člana {i+1}",
                    type=["csv", "xlsx"],
                    key=f"community_manual_member_file_{i}"
                )

            with col3:
                st.number_input(
                    f"Faktor skaliranja porabe člana {i+1}",
                    min_value=0.0,
                    max_value=20.0,
                    value=1.0,
                    step=0.1,
                    key=f"community_manual_member_scale_{i}"
                )

    # =========================================================
    # 3. PROIZVODNI VIRI
    # =========================================================
    st.header("Profili proizvodnih virov", divider="orange")

    n_sources = st.number_input(
        "Število proizvodnih virov",
        min_value=1,
        max_value=20,
        value=1,
        step=1,
        key="community_n_sources"
    )
    st.session_state["n_sources"] = int(n_sources)

    for i in range(int(n_sources)):
        st.markdown(f"### Proizvodni vir {i+1}")

        col1, col2, col3 = st.columns(3)

        with col1:
            st.text_input(
                f"Naziv vira {i+1}",
                value=f"SE vir {i+1}",
                key=f"community_source_name_{i}"
            )

        with col2:
            st.number_input(
                f"Moč vira {i+1} [kWp]",
                min_value=0.0,
                value=50.0,
                step=0.1,
                key=f"community_source_power_{i}"
            )

        with col3:
            st.number_input(
                f"Omejitev oddaje vira {i+1} [kW]",
                min_value=0.0,
                value=50.0,
                step=0.1,
                key=f"community_source_export_limit_kw_{i}"
            )

        st.file_uploader(
            f"Naloži profil proizvodnje za vir {i+1}",
            type=["csv", "xlsx"],
            key=f"community_source_file_{i}"
        )
    # =========================================================
    # 3A. BRANJE PROIZVODNIH VIROV
    # =========================================================
    st.markdown("### Branje proizvodnih virov")


    if "community_generation_df" in st.session_state:
        generation_df = st.session_state["community_generation_df"]

        if "community_generation_meta" in st.session_state:
            st.markdown("#### Povzetek proizvodnih virov")

            gen_meta_raw = st.session_state["community_generation_meta"]
            st.dataframe(
                build_generation_summary(generation_df, gen_meta_raw),
                use_container_width=True
            )

        try:
            if "community_consumption_df" in st.session_state:
                temp_prepared_df = build_generation_preview_df(
                    st.session_state["community_consumption_df"],
                    generation_df
                )

                fig_generation = plot_community_consumption_vs_generation(temp_prepared_df)
                st.plotly_chart(fig_generation, use_container_width=True)

        except Exception as e:
            st.warning(f"Grafa porabe in proizvodnje ni bilo možno prikazati: {e}")

        for warn in st.session_state.get("community_generation_warnings", []):
            st.warning(warn)

    # =========================================================
    # 4. BATERIJSKI SISTEM
    # =========================================================
    st.header("Baterijski sistem", divider="orange")

    battery_placement = st.selectbox(
        "Kje se nahaja baterijski sistem?",
        ["Ni baterijskega sistema", "Proizvodna stran", "Porabna stran", "Oboje"],
        key="community_battery_placement"
    )

    if battery_placement in ["Proizvodna stran", "Oboje"]:
        st.markdown("### Baterije na proizvodni strani")

        for i in range(int(n_sources)):
            source_name_default = st.session_state.get(f"community_source_name_{i}", f"SE vir {i+1}")
            st.markdown(f"#### Baterija za vir: {source_name_default}")

            enabled_key = f"prod_battery_enabled_{i}"
            cap_key = f"prod_battery_capacity_{i}"
            power_key = f"prod_battery_power_{i}"
            socmin_key = f"prod_battery_soc_min_{i}"
            socmax_key = f"prod_battery_soc_max_{i}"

            st.toggle(
                f"Vir {i+1} ima baterijo",
                value=False,
                key=enabled_key
            )

            col1, col2, col3 = st.columns(3)

            with col1:
                st.number_input(
                    f"Kapaciteta [kWh] - vir {i+1}",
                    min_value=0.0,
                    value=100.0,
                    step=1.0,
                    key=cap_key
                )

            with col2:
                st.number_input(
                    f"Moč polnjenja/praznjenja [kW] - vir {i+1}",
                    min_value=0.0,
                    value=50.0,
                    step=1.0,
                    key=power_key
                )

            with col3:
                st.number_input(
                    f"Minimalni SoC [%] - vir {i+1}",
                    min_value=0.0,
                    max_value=100.0,
                    value=15.0,
                    step=1.0,
                    key=socmin_key
                )

                st.number_input(
                    f"Maksimalni SoC [%] - vir {i+1}",
                    min_value=0.0,
                    max_value=100.0,
                    value=95.0,
                    step=1.0,
                    key=socmax_key
                )

    if battery_placement in ["Porabna stran", "Oboje"]:
        st.markdown("### Baterije na porabni strani")

        member_names_for_battery = get_configured_member_names()

        if not member_names_for_battery:
            st.info("Najprej pripravi ali izberi člane skupnosti, nato bo možna nastavitev baterij na porabni strani.")
        else:
            selected_consumer_battery_members = st.multiselect(
                "Izberi porabnike, ki imajo baterijo",
                options=member_names_for_battery,
                default=st.session_state.get("selected_consumer_battery_members", []),
                key="selected_consumer_battery_members",
            )

            if not selected_consumer_battery_members:
                st.info("Izberi vsaj enega porabnika, če želiš nastaviti baterijo na porabni strani.")
            else:
                member_index_map = {
                    member_name: i for i, member_name in enumerate(member_names_for_battery)
                }

                for member_name in selected_consumer_battery_members:
                    i = member_index_map[member_name]

                    st.markdown(f"#### Baterija za člana: {member_name}")

                    enabled_key = f"cons_battery_enabled_{i}"
                    cap_key = f"cons_battery_capacity_{i}"
                    power_key = f"cons_battery_power_{i}"
                    socmin_key = f"cons_battery_soc_min_{i}"
                    socmax_key = f"cons_battery_soc_max_{i}"

                    if enabled_key not in st.session_state:
                        st.session_state[enabled_key] = True

                    st.toggle(
                        f"Član {member_name} ima baterijo",
                        value=st.session_state.get(enabled_key, True),
                        key=enabled_key
                    )

                    col1, col2, col3 = st.columns(3)

                    with col1:
                        st.number_input(
                            f"Kapaciteta [kWh] - član {member_name}",
                            min_value=0.0,
                            value=float(st.session_state.get(cap_key, 100.0)),
                            step=1.0,
                            key=cap_key
                        )

                    with col2:
                        st.number_input(
                            f"Moč polnjenja/praznjenja [kW] - član {member_name}",
                            min_value=0.0,
                            value=float(st.session_state.get(power_key, 50.0)),
                            step=1.0,
                            key=power_key
                        )

                    with col3:
                        st.number_input(
                            f"Minimalni SoC [%] - član {member_name}",
                            min_value=0.0,
                            max_value=100.0,
                            value=float(st.session_state.get(socmin_key, 15.0)),
                            step=1.0,
                            key=socmin_key
                        )

                        st.number_input(
                            f"Maksimalni SoC [%] - član {member_name}",
                            min_value=0.0,
                            max_value=100.0,
                            value=float(st.session_state.get(socmax_key, 95.0)),
                            step=1.0,
                            key=socmax_key
                        )

                selected_set = set(selected_consumer_battery_members)
                for i, member_name in enumerate(member_names_for_battery):
                    enabled_key = f"cons_battery_enabled_{i}"
                    if member_name not in selected_set:
                        st.session_state[enabled_key] = False


    # =========================================================
    # 5. PRIPRAVA VHODNIH PODATKOV
    # =========================================================
    st.header("Priprava vhodnih podatkov", divider="orange")

    shares_mode = st.radio(
        "IZRAČUN DELEŽEZ",
        options=["Letni", "Mesečni"],
        horizontal=True,
        key="community_shares_mode"
    )

    col1, col2, col3 = st.columns(3)

    with col1:
        if st.button("Pripravi vhodne podatke skupnosti", key="community_prepare_all_inputs"):
            try:
                # -------------------------
                # 1. PORABNIKI
                # -------------------------
                uploaded_community_excel = st.session_state.get("community_excel_upload", None)
                selected_sheet = st.session_state.get("community_selected_sheet", None)
                timestamp_column = st.session_state.get("community_timestamp_column", None)
                selected_columns = st.session_state.get("community_selected_columns", [])

                rename_members = st.session_state.get("community_rename_members_toggle", False)
                renamed_members = {}

                if uploaded_community_excel is None:
                    raise ValueError("Excel porabnikov ni naložen.")

                if selected_sheet is None or timestamp_column is None or not selected_columns:
                    raise ValueError("Nastavitve porabnikov niso popolne.")

                if rename_members and selected_columns:
                    for i, col_name in enumerate(selected_columns):
                        renamed_members[col_name] = st.session_state.get(
                            f"community_member_name_{i}",
                            f"Član {i+1}"
                        )

                community_consumption_df, community_consumption_meta = load_consumption_community_excel(
                    uploaded_excel=uploaded_community_excel,
                    sheet_name=selected_sheet,
                    timestamp_column=timestamp_column,
                    member_columns=selected_columns,
                    renamed_members=renamed_members if rename_members else None,
                )

                st.session_state["community_consumption_df"] = community_consumption_df
                st.session_state["community_consumption_meta"] = community_consumption_meta

                # -------------------------
                # 2. PROIZVODNI VIRI
                # -------------------------
                n_sources_state = int(st.session_state.get("community_n_sources", 0))
                source_configs = []

                for i in range(n_sources_state):
                    source_name = st.session_state.get(f"community_source_name_{i}", f"SE vir {i+1}")
                    source_power = st.session_state.get(f"community_source_power_{i}", 0.0)
                    source_file = st.session_state.get(f"community_source_file_{i}", None)

                    if source_file is None:
                        raise ValueError(f"Datoteka za proizvodni vir {i+1} ni naložena.")

                    source_configs.append({
                        "name": source_name,
                        "power_kwp": source_power,
                        "file": source_file
                    })

                community_generation_df, community_generation_meta, generation_warnings = load_generation_sources(source_configs)

                st.session_state["community_generation_df"] = community_generation_df
                st.session_state["community_generation_meta"] = community_generation_meta
                st.session_state["community_generation_warnings"] = generation_warnings

                # -------------------------
                # 3. UPARJANJE
                # -------------------------
                prepared_df, prepared_meta, prepared_warnings = prepare_community_input_data(
                    consumption_df=st.session_state["community_consumption_df"],
                    generation_df=st.session_state["community_generation_df"]
                )

                for key in [
                    "community_optimal_shares",
                    "community_optimization_summary",
                    "community_shares_editor_df",
                    "community_optimal_annual_shares",
                    "community_annual_optimization_summary",
                    "community_annual_shares_editor_df",
                    "community_optimal_monthly_shares",
                    "community_monthly_optimization_summary_df",
                    "community_monthly_shares_editor_df",
                    "community_allocation_result_df",
                    "community_allocation_summary_df",
                    "community_manual_shares_percent",
                    "community_battery_debug_df",
                    "community_result_df",
                    "community_result_summary",
                    "community_consumer_battery_debug_df",
                    "community_generation_after_battery_df",
                ]:
                    if key in st.session_state:
                        del st.session_state[key]

                st.session_state["community_prepared_df"] = prepared_df
                st.session_state["community_prepared_meta"] = prepared_meta
                st.session_state["community_prepared_warnings"] = prepared_warnings

                st.session_state["community_flash_message"] = (
                    "Poraba, proizvodnja in vhodni podatki skupnosti so uspešno pripravljeni."
                )
                st.rerun()

            except Exception as e:
                st.error(f"Napaka pri pripravi vhodnih podatkov: {e}")

    with col2:
        if st.button("Optimiziraj deleže", key="community_optimize_shares"):
            try:
                if "community_consumption_df" not in st.session_state:
                    raise ValueError("Porabniški podatki še niso pripravljeni.")

                if "community_generation_df" not in st.session_state:
                    raise ValueError("Proizvodni podatki še niso pripravljeni.")

                consumption_df_for_opt = st.session_state["community_consumption_df"].copy()
                raw_generation_df = st.session_state["community_generation_df"].copy()

                battery_placement_current = st.session_state.get(
                    "community_battery_placement",
                    "Ni baterijskega sistema"
                )

                if battery_placement_current in ["Proizvodna stran", "Oboje"]:
                    source_battery_configs = []
                    battery_eff = 1.0 - float(Constants.izgube)

                    for i in range(int(n_sources)):
                        source_name = st.session_state.get(
                            f"community_source_name_{i}",
                            f"SE vir {i+1}"
                        )
                        power_value = st.session_state.get(f"prod_battery_power_{i}", 0.0)
                        soc_min_value = st.session_state.get(f"prod_battery_soc_min_{i}", 15.0)

                        source_battery_configs.append({
                            "source_name": source_name,
                            "battery_enabled": st.session_state.get(f"prod_battery_enabled_{i}", False),
                            "capacity_kwh": st.session_state.get(f"prod_battery_capacity_{i}", 0.0),
                            "charge_power_kw": power_value,
                            "discharge_power_kw": power_value,
                            "export_limit_kw": st.session_state.get(f"community_source_export_limit_kw_{i}", None),
                            "soc_initial_percent": soc_min_value,
                            "soc_min_percent": soc_min_value,
                            "soc_max_percent": st.session_state.get(f"prod_battery_soc_max_{i}", 95.0),
                            "charge_efficiency": battery_eff,
                            "discharge_efficiency": battery_eff,
                        })

                    net_generation_df, battery_debug_df = simulate_all_production_side_batteries(
                        generation_df=raw_generation_df,
                        consumption_df=consumption_df_for_opt,
                        source_battery_configs=source_battery_configs,
                        timestamp_column="timestamp",
                        total_consumption_column="Skupna poraba skupnosti",
                        interval_hours=0.25,
                        annual_shares=None,
                        surplus_penalty=1.0,
                    )

                    st.session_state["community_battery_debug_df"] = battery_debug_df
                    st.session_state["community_generation_after_battery_df"] = net_generation_df.copy()
                    generation_df_for_opt = net_generation_df

                else:
                    st.session_state.pop("community_battery_debug_df", None)
                    st.session_state["community_generation_after_battery_df"] = build_generation_df_for_optimization(raw_generation_df).copy()
                    generation_df_for_opt = st.session_state["community_generation_after_battery_df"]

                if shares_mode == "Letni":
                    optimal_shares, optimization_summary = optimize_annual_shares(
                        consumption_df=consumption_df_for_opt,
                        generation_df=generation_df_for_opt,
                        weight_surplus=1.0,
                        weight_import=1.0,
                    )

                    st.session_state["community_optimal_annual_shares"] = optimal_shares
                    st.session_state["community_annual_optimization_summary"] = optimization_summary
                    st.session_state["community_annual_shares_editor_df"] = build_initial_shares_editor_df(
                        consumption_df_for_opt,
                        optimal_shares
                    )

                    st.success("Optimizacija letnih deležev je uspešno zaključena.")

                else:
                    monthly_shares_dict, monthly_summary_df = optimize_monthly_shares(
                        consumption_df=consumption_df_for_opt,
                        generation_df=generation_df_for_opt,
                        weight_surplus=1.0,
                        weight_import=1.0,
                    )

                    monthly_editor_df = monthly_summary_df[["Mesec", "Član skupnosti", "Delež [%]"]].copy()
                    monthly_editor_df["Zakleni delež"] = False

                    st.session_state["community_optimal_monthly_shares"] = monthly_shares_dict
                    st.session_state["community_monthly_optimization_summary_df"] = monthly_summary_df
                    st.session_state["community_monthly_shares_editor_df"] = monthly_editor_df

                    st.success("Optimizacija mesečnih deležev je uspešno zaključena.")

            except Exception as e:
                st.error(f"Napaka pri optimizaciji deležev: {e}")

    with col3:
        if st.button("Izračunaj tokove po deležih", key="community_apply_selected_shares"):
            try:
                if "community_consumption_df" not in st.session_state:
                    raise ValueError("Porabniški podatki še niso pripravljeni.")

                if "community_generation_df" not in st.session_state:
                    raise ValueError("Proizvodni podatki še niso pripravljeni.")

                raw_generation_df = st.session_state["community_generation_df"].copy()
                consumption_df_for_calc = st.session_state["community_consumption_df"].copy()

                battery_placement_current = st.session_state.get(
                    "community_battery_placement",
                    "Ni baterijskega sistema"
                )

                annual_shares = None
                monthly_shares = None

                if shares_mode == "Letni":
                    if "community_annual_shares_editor_df" not in st.session_state:
                        raise ValueError("Tabela letnih deležev še ni pripravljena.")

                    edited_df = st.session_state["community_annual_shares_editor_df"].copy()
                    edited_df = rebalance_shares_with_locks(edited_df)
                    st.session_state["community_annual_shares_editor_df"] = edited_df.copy()

                    manual_shares_percent = {
                        row["Član skupnosti"]: float(row["Delež [%]"])
                        for _, row in edited_df.iterrows()
                    }

                    annual_shares = {
                        member: value / 100.0
                        for member, value in manual_shares_percent.items()
                    }

                    st.session_state["community_manual_shares_percent"] = manual_shares_percent

                else:
                    if "community_monthly_shares_editor_df" not in st.session_state:
                        raise ValueError("Tabela mesečnih deležev še ni pripravljena.")

                    edited_monthly_df = st.session_state["community_monthly_shares_editor_df"].copy()
                    edited_monthly_df = rebalance_monthly_shares_df(edited_monthly_df)
                    st.session_state["community_monthly_shares_editor_df"] = edited_monthly_df.copy()

                    monthly_shares = monthly_editor_df_to_dict(edited_monthly_df)

                if battery_placement_current in ["Proizvodna stran", "Oboje"]:
                    source_battery_configs = []
                    battery_eff = 1.0 - float(Constants.izgube)

                    for i in range(int(n_sources)):
                        source_name = st.session_state.get(f"community_source_name_{i}", f"SE vir {i+1}")
                        power_value = st.session_state.get(f"prod_battery_power_{i}", 0.0)
                        soc_min_value = st.session_state.get(f"prod_battery_soc_min_{i}", 15.0)

                        source_battery_configs.append({
                            "source_name": source_name,
                            "battery_enabled": st.session_state.get(f"prod_battery_enabled_{i}", False),
                            "capacity_kwh": st.session_state.get(f"prod_battery_capacity_{i}", 0.0),
                            "charge_power_kw": power_value,
                            "discharge_power_kw": power_value,
                            "export_limit_kw": st.session_state.get(f"community_source_export_limit_kw_{i}", None),
                            "soc_initial_percent": soc_min_value,
                            "soc_min_percent": soc_min_value,
                            "soc_max_percent": st.session_state.get(f"prod_battery_soc_max_{i}", 95.0),
                            "charge_efficiency": battery_eff,
                            "discharge_efficiency": battery_eff,
                        })

                    net_generation_df, battery_debug_df = simulate_all_production_side_batteries(
                        generation_df=raw_generation_df,
                        consumption_df=consumption_df_for_calc,
                        source_battery_configs=source_battery_configs,
                        timestamp_column="timestamp",
                        total_consumption_column="Skupna poraba skupnosti",
                        interval_hours=0.25,
                        annual_shares=annual_shares,
                        surplus_penalty=1.0,
                    )

                    st.session_state["community_battery_debug_df"] = battery_debug_df
                    generation_df_for_alloc = net_generation_df

                else:
                    generation_df_for_alloc = build_generation_df_for_optimization(raw_generation_df)

                if shares_mode == "Letni":
                    allocation_result_df, allocation_summary_df = apply_annual_shares(
                        consumption_df=consumption_df_for_calc,
                        generation_df=generation_df_for_alloc,
                        annual_shares=annual_shares
                    )
                else:
                    allocation_result_df, allocation_summary_df = apply_monthly_shares(
                        consumption_df=consumption_df_for_calc,
                        generation_df=generation_df_for_alloc,
                        monthly_shares=monthly_shares
                    )

                if battery_placement_current in ["Porabna stran", "Oboje"]:
                    member_names_for_battery = [
                        col for col in consumption_df_for_calc.columns
                        if col not in ["timestamp", "Skupna poraba skupnosti", "Blok", "Mesec"]
                    ]
                    consumer_battery_configs = build_consumer_battery_configs(member_names_for_battery)

                    allocation_result_df, consumer_battery_debug_df = simulate_consumer_side_batteries(
                        allocation_df=allocation_result_df,
                        consumer_battery_configs=consumer_battery_configs,
                        timestamp_column="timestamp",
                        interval_hours=0.25,
                    )

                    st.session_state["community_consumer_battery_debug_df"] = consumer_battery_debug_df
                    allocation_summary_df = build_allocation_summary_from_result_df(allocation_result_df)
                else:
                    st.session_state.pop("community_consumer_battery_debug_df", None)

                allocation_summary_df = add_total_row_to_allocation_summary(allocation_summary_df)

                st.session_state["community_allocation_result_df"] = allocation_result_df
                st.session_state["community_allocation_summary_df"] = allocation_summary_df

                st.success("Tokovi po deležih so uspešno izračunani.")

            except Exception as e:
                st.error(f"Napaka pri izračunu tokov po deležih: {e}")

    if "community_optimal_annual_shares" in st.session_state:
        st.markdown("### Letni deleži članov")

        if "community_annual_shares_editor_df" not in st.session_state:
            st.session_state["community_annual_shares_editor_df"] = build_initial_shares_editor_df(
                st.session_state["community_consumption_df"],
                st.session_state["community_optimal_annual_shares"]
            )

        edited_shares_df = st.data_editor(
            st.session_state["community_annual_shares_editor_df"],
            use_container_width=True,
            num_rows="fixed",
            hide_index=True,
            key="community_annual_shares_data_editor",
            column_config={
                "Član skupnosti": st.column_config.TextColumn(
                    "Član skupnosti",
                    disabled=True
                ),
                "Delež [%]": st.column_config.NumberColumn(
                    "Delež [%]",
                    min_value=0.0,
                    max_value=100.0,
                    step=0.0001,
                    format="%.4f"
                ),
                "Zakleni delež": st.column_config.CheckboxColumn(
                    "Zakleni delež"
                ),
            }
        )

        st.session_state["community_annual_shares_editor_df"] = edited_shares_df.copy()

        col_a, col_b = st.columns(2)

        with col_a:
            if st.button("Uporabi izračunane letne deleže", key="reset_optimal_annual_shares_table"):
                st.session_state["community_annual_shares_editor_df"] = build_initial_shares_editor_df(
                    st.session_state["community_consumption_df"],
                    st.session_state["community_optimal_annual_shares"]
                )
                st.rerun()

        with col_b:
            if st.button("Preračunaj letne deleže na 100 %", key="normalize_annual_shares_table"):
                try:
                    normalized_df = rebalance_shares_with_locks(
                        st.session_state["community_annual_shares_editor_df"]
                    )
                    st.session_state["community_annual_shares_editor_df"] = normalized_df
                    st.rerun()
                except Exception as e:
                    st.error(f"Napaka pri preračunu letnih deležev: {e}")

        total_share_percent = float(
            pd.to_numeric(
                st.session_state["community_annual_shares_editor_df"]["Delež [%]"],
                errors="coerce"
            ).fillna(0.0).sum()
        )

        if abs(total_share_percent - 100.0) <= 0.01:
            st.success(f"Vsota letnih deležev: {total_share_percent:.4f} %")
        else:
            st.warning(f"Vsota letnih deležev trenutno znaša {total_share_percent:.4f} %")

        opt_summary = st.session_state.get("community_annual_optimization_summary", {})
        if opt_summary:
            st.markdown("#### Povzetek optimizacije letnih deležev")
            st.write(
                f"Vrednost ciljne funkcije: {opt_summary.get('objective_value', 0):,.2f} | "
                f"Iteracije: {opt_summary.get('iterations', 0)} | "
                f"Uspeh: {opt_summary.get('success', False)} | "
                f"Sporočilo: {opt_summary.get('message', '-')}"
            )

    if "community_monthly_shares_editor_df" in st.session_state:
        with st.expander("Mesečni deleži članov", expanded=False):
            edited_monthly_df = st.data_editor(
                st.session_state["community_monthly_shares_editor_df"],
                use_container_width=True,
                num_rows="fixed",
                hide_index=True,
                key="community_monthly_shares_data_editor",
                column_config={
                    "Mesec": st.column_config.TextColumn(
                        "Mesec",
                        disabled=True
                    ),
                    "Član skupnosti": st.column_config.TextColumn(
                        "Član skupnosti",
                        disabled=True
                    ),
                    "Delež [%]": st.column_config.NumberColumn(
                        "Delež [%]",
                        min_value=0.0,
                        max_value=100.0,
                        step=0.0001,
                        format="%.4f"
                    ),
                    "Zakleni delež": st.column_config.CheckboxColumn(
                        "Zakleni delež",
                        disabled=True
                    ),
                }
            )

            st.session_state["community_monthly_shares_editor_df"] = edited_monthly_df.copy()

            col_m1, col_m2 = st.columns(2)

            with col_m1:
                if st.button("Preračunaj mesečne deleže po mesecih na 100 %", key="normalize_monthly_shares_table"):
                    try:
                        normalized_monthly_df = rebalance_monthly_shares_df(
                            st.session_state["community_monthly_shares_editor_df"]
                        )
                        st.session_state["community_monthly_shares_editor_df"] = normalized_monthly_df
                        st.rerun()
                    except Exception as e:
                        st.error(f"Napaka pri preračunu mesečnih deležev: {e}")

            with col_m2:
                if st.button("Obnovi izračunane mesečne deleže", key="reset_monthly_shares_table"):
                    try:
                        monthly_summary_df = st.session_state.get("community_monthly_optimization_summary_df", pd.DataFrame())
                        if not monthly_summary_df.empty:
                            monthly_editor_df = monthly_summary_df[["Mesec", "Član skupnosti", "Delež [%]"]].copy()
                            monthly_editor_df["Zakleni delež"] = False
                            st.session_state["community_monthly_shares_editor_df"] = monthly_editor_df
                            st.rerun()
                    except Exception as e:
                        st.error(f"Napaka pri obnovi mesečnih deležev: {e}")

        with st.expander("Kontrola vsote deležev po mesecih", expanded=False):
            monthly_check_df = rebalance_monthly_shares_df(
                st.session_state["community_monthly_shares_editor_df"][["Mesec", "Član skupnosti", "Delež [%]", "Zakleni delež"]]
            )

            monthly_sums = (
                monthly_check_df.groupby("Mesec")["Delež [%]"]
                .sum()
                .reset_index()
                .rename(columns={"Delež [%]": "Vsota [%]"})
            )

            st.dataframe(monthly_sums, use_container_width=True)

        monthly_summary_df = st.session_state.get("community_monthly_optimization_summary_df", pd.DataFrame())
        if not monthly_summary_df.empty:
            with st.expander("Povzetek optimizacije mesečnih deležev", expanded=False):
                st.dataframe(monthly_summary_df, use_container_width=True)

    if "community_allocation_summary_df" in st.session_state:
        st.markdown("### Povzetek tokov po deležih")

        summary_df = st.session_state["community_allocation_summary_df"].copy()
        total_df = summary_df[summary_df["Član skupnosti"] == "SKUPAJ"].copy()

        # =========================
        # BATTERY KPI
        # =========================
        total_charge, total_discharge, cycles = get_total_battery_metrics()

        if "community_battery_debug_df" in st.session_state:
            battery_df = st.session_state["community_battery_debug_df"]

            charge_cols = [c for c in battery_df.columns if "Polnjenje baterije" in c]
            discharge_cols = [c for c in battery_df.columns if "Praznjenje baterije" in c]

            if charge_cols:
                total_charge = float(battery_df[charge_cols].sum().sum())

            if discharge_cols:
                total_discharge = float(battery_df[discharge_cols].sum().sum())

            total_capacity = 0.0
            n_sources_state = int(st.session_state.get("n_sources", 0))

            for i in range(n_sources_state):
                if st.session_state.get(f"prod_battery_enabled_{i}", False):
                    total_capacity += float(st.session_state.get(f"prod_battery_capacity_{i}", 0.0))

            if total_capacity > 0:
                cycles = total_discharge / total_capacity

        # =========================
        # SELF-SUFFICIENCY BEFORE BATTERY
        # =========================
        self_sufficiency_before = 0.0

        try:
            raw_gen_df = st.session_state["community_generation_df"].copy()
            cons_df = st.session_state["community_consumption_df"].copy()

            min_rows = min(len(raw_gen_df), len(cons_df))
            raw_gen_df = raw_gen_df.iloc[:min_rows].reset_index(drop=True)
            cons_df = cons_df.iloc[:min_rows].reset_index(drop=True)

            raw_generation_series = raw_gen_df.drop(columns=["timestamp"], errors="ignore").sum(axis=1)
            consumption_series = pd.to_numeric(
                cons_df["Skupna poraba skupnosti"],
                errors="coerce"
            ).fillna(0.0)

            direct_use_before = pd.concat(
                [raw_generation_series, consumption_series],
                axis=1
            ).min(axis=1).sum()

            total_consumption = consumption_series.sum()

            if total_consumption > 0:
                self_sufficiency_before = direct_use_before / total_consumption * 100.0

        except Exception:
            pass

        if not total_df.empty:
            total_row = total_df.iloc[0]

            skupna_poraba = float(total_row.get("Skupna poraba [kWh]", 0))
            dodeljena_proizvodnja = float(total_row.get("Dodeljena proizvodnja [kWh]", 0))
            neposredna_raba = float(total_row.get("Neposredna raba [kWh]", 0))
            visek_v_nic = float(total_row.get("Višek [kWh]", 0))
            manko_iz_omrezja = float(total_row.get("Manko iz omrežja [kWh]", 0))

            samooskrba_se = (
                self_sufficiency_before
                if skupna_poraba > 0 else 0.0
            )

            samooskrba_se_bhee = (
                (skupna_poraba - manko_iz_omrezja) / skupna_poraba * 100.0
                if skupna_poraba > 0 else 0.0
            )

            izboljsanje_samooskrbe = samooskrba_se_bhee - samooskrba_se

            izkoristek_dodeljene_proizvodnje = (
                neposredna_raba / dodeljena_proizvodnja * 100.0
                if dodeljena_proizvodnja > 0 else 0.0
            )

            col1, col2, col3, col4, col5, col6 = st.columns(6)

            with col1:
                st.metric("Skupna poraba [kWh]", f"{skupna_poraba:,.0f}")

            with col2:
                st.metric("Dodeljena proizvodnja [kWh]", f"{dodeljena_proizvodnja:,.0f}")

            with col3:
                st.metric("Neposredna raba [kWh]", f"{neposredna_raba:,.0f}")

            with col4:
                st.metric("Manko iz omrežja [kWh]", f"{manko_iz_omrezja:,.0f}")

            with col5:
                st.metric("Višek [kWh]", f"{visek_v_nic:,.0f}")

            with col6:
                st.metric("Izkoristek dodeljene proizvodnje [%]", f"{izkoristek_dodeljene_proizvodnje:,.1f}")

            st.markdown("#### ☀️ Samooskrba")

            col7, col8, col9 = st.columns(3)

            with col7:
                st.metric(
                    "Samooskrba SE [%]",
                    f"{samooskrba_se:,.1f}"
                )

            with col8:
                st.metric(
                    "Samooskrba SE + BHEE [%]",
                    f"{samooskrba_se_bhee:,.1f}",
                    delta=f"{izboljsanje_samooskrbe:+.1f} o.t."
                )

            with col9:
                st.metric(
                    "Izboljšanje samooskrbe [o.t.]",
                    f"{izboljsanje_samooskrbe:,.1f}"
                )

            samooskrba_progress = min(max(samooskrba_se_bhee / 100.0, 0.0), 1.0)
            st.progress(samooskrba_progress)

            st.markdown("#### 🔋 Baterija")

            col10, col11, col12 = st.columns(3)

            with col10:
                st.metric("Polnjenje baterij [kWh]", f"{total_charge:,.0f}")

            with col11:
                st.metric("Praznjenje baterij [kWh]", f"{total_discharge:,.0f}")

            with col12:
                st.metric("Št. ciklov baterij [-]", f"{cycles:,.1f}")

            if "Letni delež [%]" in total_row.index:
                delez_vsota = float(total_row.get("Letni delež [%]", 0))
                delez_label = "Vsota letnih deležev [%]"
            elif "Povprečni mesečni delež [%]" in total_row.index:
                delez_vsota = float(total_row.get("Povprečni mesečni delež [%]", 0))
                delez_label = "Vsota povpr. mesečnih deležev [%]"
            else:
                delez_vsota = 0.0
                delez_label = "Vsota deležev [%]"

            st.markdown("#### Kontrola deležev")
            st.metric(delez_label, f"{delez_vsota:,.2f}")

        try:
            st.plotly_chart(
                plot_community_allocation_summary(summary_df),
                use_container_width=True
            )
        except Exception as e:
            st.warning(f"Grafa povzetka tokov ni bilo možno prikazati: {e}")

        st.dataframe(
            summary_df,
            use_container_width=True
        )

        

        if "community_battery_debug_df" in st.session_state:
            with st.expander("Debug - baterije na proizvodni strani", expanded=False):
                battery_debug_df = st.session_state["community_battery_debug_df"]

                try:
                    st.plotly_chart(
                        plot_production_battery_debug_combined(battery_debug_df),
                        use_container_width=True
                    )
                except Exception as e:
                    st.warning(f"Debug grafa baterij ni bilo možno prikazati: {e}")

                st.dataframe(
                    battery_debug_df.head(50),
                    use_container_width=True
                )

        if "community_prepared_df" in st.session_state:
            with st.expander("Debug - pripravljeni vhodni podatki", expanded=False):
                st.dataframe(
                    st.session_state["community_prepared_df"].head(20),
                    use_container_width=True
                )

                try:
                    fig_prepared = plot_community_consumption_vs_generation(
                        st.session_state["community_prepared_df"]
                    )
                    st.plotly_chart(fig_prepared, use_container_width=True)
                except Exception as e:
                    st.warning(f"Grafa porabe in proizvodnje ni bilo možno prikazati: {e}")

                meta = st.session_state.get("community_prepared_meta", {})
                if meta:
                    st.markdown("#### Povzetek vhodnih podatkov")
                    st.write(f"**Število vrstic:** {meta.get('row_count', '-')}")
                    st.write(f"**Člani skupnosti:** {meta.get('member_columns', [])}")
                    st.write(f"**Proizvodni viri:** {meta.get('generation_columns', [])}")
                    st.write(f"**Skupna poraba [kWh]:** {meta.get('total_consumption_kwh', 0):,.2f}")
                    st.write(f"**Skupna proizvodnja [kWh]:** {meta.get('total_generation_kwh', 0):,.2f}")

                for warn in st.session_state.get("community_prepared_warnings", []):
                    st.warning(warn)

        if "community_result_df" in st.session_state:
            with st.expander("Debug - osnovni energijski tokovi skupnosti", expanded=False):
                st.dataframe(
                    st.session_state["community_result_df"].head(20),
                    use_container_width=True
                )

                summary = st.session_state.get("community_result_summary", {})
                if summary:
                    col1, col2, col3 = st.columns(3)

                    with col1:
                        st.metric("Skupna poraba [kWh]", f"{summary.get('Skupna poraba [kWh]', 0):,.2f}")
                        st.metric("Neposredna lastna raba [kWh]", f"{summary.get('Neposredna lastna raba [kWh]', 0):,.2f}")

                    with col2:
                        st.metric("Skupna proizvodnja [kWh]", f"{summary.get('Skupna proizvodnja [kWh]', 0):,.2f}")
                        st.metric("Prevzem iz omrežja [kWh]", f"{summary.get('Prevzem iz omrežja [kWh]', 0):,.2f}")

                    with col3:
                        st.metric("Oddaja v omrežje [kWh]", f"{summary.get('Oddaja v omrežje [kWh]', 0):,.2f}")
                        st.metric("Stopnja samooskrbe [%]", f"{summary.get('Stopnja samooskrbe [%]', 0):,.2f}")

        # =========================
        # EXPORT ANALIZE V EXCEL
        # =========================
        st.markdown("### Izvoz podatkov")

        try:
            if "community_generation_after_battery_df" in st.session_state:
                generation_df_export = st.session_state["community_generation_after_battery_df"].copy()
            else:
                generation_df_export = st.session_state["community_generation_df"].copy()

            if st.button("Pripravi Excel za prenos", key="prepare_community_excel"):
                try:
                    if "community_generation_after_battery_df" in st.session_state:
                        generation_df_export = st.session_state["community_generation_after_battery_df"].copy()
                    else:
                        generation_df_export = st.session_state["community_generation_df"].copy()

                    excel_file = export_community_analysis_excel(
                        consumption_df=st.session_state["community_consumption_df"].copy(),
                        generation_df=generation_df_export,
                        allocation_df=st.session_state.get("community_allocation_result_df", None),
                        allocation_summary_df=st.session_state.get("community_allocation_summary_df", None),
                        battery_debug_df=st.session_state.get("community_battery_debug_df", None),
                    )

                    st.session_state["community_excel_file"] = excel_file
                    st.success("Excel je pripravljen za prenos.")

                except Exception as e:
                    st.warning(f"Excela ni bilo možno pripraviti: {e}")

            if "community_excel_file" in st.session_state:
                st.download_button(
                    label="📥 Prenesi Excel analizo skupnosti",
                    data=st.session_state["community_excel_file"],
                    file_name="analiza_skupnosti.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="download_community_analysis_excel"
                )

        except Exception as e:
            st.warning(f"Excela ni bilo možno pripraviti: {e}")