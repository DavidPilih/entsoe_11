# -----------------------------------------------------------------------------
# APP.PY SNIPPET - dodaj v app.py po build_sensitivity_uvozna_excel(...)
# Zahteva import iz investment_optimizer.py na vrhu app.py.
# -----------------------------------------------------------------------------

def render_investment_recommendation_section(
    simulation_args,
    run_energy_simulation_func,
    display_web_table_func,
    profile_df,
    base_se_kw,
    battery_working_range,
):
    st.markdown("### 6. Priporočilo optimalne rešitve")

    with st.container(border=True):
        st.markdown(
            """
            Modul preizkusi kombinacije SE in BHEE ter predlaga rešitev z najnižjim
            letnim stroškom z investicijo. Obstoječi Excel exporti ostanejo nespremenjeni.
            """
        )

        max_power_kw = float(simulation_args.get("prikljucna_moc", 0.0))
        search_step_kw = 50.0

        st.caption(
            f"Iskanje: max SE = priključna moč ({_format_slo_decimal(max_power_kw)} kW), "
            f"max BHEE moč = priključna moč, korak = {_format_slo_decimal(search_step_kw)} kW, "
            "BHEE kapaciteta = BHEE moč × 2."
        )

        fin_col1, fin_col2, fin_col3 = st.columns(3)

        with fin_col1:
            pv_price_per_kw = st.number_input(
                "Cena SE (€/kW)",
                min_value=0.0,
                value=0.0,
                step=50.0,
                key="inv_pv_price_per_kw",
            )
            bhee_price_per_kwh = st.number_input(
                "Cena BHEE (€/kWh)",
                min_value=0.0,
                value=0.0,
                step=10.0,
                key="inv_bhee_price_per_kwh",
            )
            annual_rent_eur = st.number_input(
                "Najem / dodatni letni stroški (€/leto)",
                min_value=0.0,
                value=0.0,
                step=100.0,
                key="inv_annual_rent_eur",
            )

        with fin_col2:
            pv_maintenance_percent = st.number_input(
                "Vzdrževanje SE (% investicije/leto)",
                min_value=0.0,
                value=0.0,
                step=0.1,
                key="inv_pv_maintenance_percent",
            )
            bhee_maintenance_percent = st.number_input(
                "Vzdrževanje BHEE (% investicije/leto)",
                min_value=0.0,
                value=0.0,
                step=0.1,
                key="inv_bhee_maintenance_percent",
            )
            battery_full_cycles = st.number_input(
                "Življenjska doba BHEE - polni cikli",
                min_value=1.0,
                value=6000.0,
                step=500.0,
                key="inv_battery_full_cycles",
            )

        with fin_col3:
            pv_lifetime_years = st.number_input(
                "Amortizacija SE (let)",
                min_value=1.0,
                value=25.0,
                step=1.0,
                key="inv_pv_lifetime_years",
            )
            bhee_lifetime_years = st.number_input(
                "Amortizacija BHEE (let)",
                min_value=1.0,
                value=15.0,
                step=1.0,
                key="inv_bhee_lifetime_years",
            )
            exact_search = st.toggle(
                "Natančno preveri vse kombinacije",
                value=False,
                key="inv_exact_search",
            )

        include_subsidy = st.toggle(
            "Upoštevaj subvencije",
            value=False,
            key="inv_include_subsidy",
        )

        subsidy_se_per_kw = 0.0
        subsidy_bhee_per_kwh = 0.0
        subsidy_max_percent = 0.0
        de_minimis_remaining = 0.0

        if include_subsidy:
            sub_col1, sub_col2, sub_col3, sub_col4 = st.columns(4)

            with sub_col1:
                subsidy_se_per_kw = st.number_input(
                    "Subvencija SE (€/kW)",
                    min_value=0.0,
                    value=0.0,
                    step=10.0,
                    key="inv_subsidy_se_per_kw",
                )
            with sub_col2:
                subsidy_bhee_per_kwh = st.number_input(
                    "Subvencija BHEE (€/kWh)",
                    min_value=0.0,
                    value=0.0,
                    step=10.0,
                    key="inv_subsidy_bhee_per_kwh",
                )
            with sub_col3:
                subsidy_max_percent = st.number_input(
                    "Max subvencija (% investicije)",
                    min_value=0.0,
                    max_value=100.0,
                    value=0.0,
                    step=1.0,
                    key="inv_subsidy_max_percent",
                )
            with sub_col4:
                de_minimis_remaining = st.number_input(
                    "Preostali de minimis limit (€)",
                    min_value=0.0,
                    value=0.0,
                    step=1000.0,
                    key="inv_de_minimis_remaining",
                )

        plan = build_search_plan(
            prikljucna_moc_kw=max_power_kw,
            step_kw=search_step_kw,
            exact=exact_search,
        )

        if plan.mode == "exact":
            st.info(f"Način iskanja: natančno. Število simulacij: {plan.total_exact_points}.")
        else:
            st.info(
                "Način iskanja: hitro adaptivno iskanje. "
                f"Celotna mreža ima {plan.total_exact_points} kombinacij, "
                f"prvi krog preveri {len(plan.initial_points)} kombinacij, "
                "potem se izvede fino lokalno iskanje okoli najboljših rešitev."
            )

        btn_col1, btn_col2 = st.columns(2)
        run_fixed = btn_col1.button(
            "🔍 Poišči optimalno rešitev za samooskrbo",
            key="run_investment_fixed",
            use_container_width=True,
        )
        run_dynamic = btn_col2.button(
            "⚡ Poišči optimalno rešitev za dinamični cenik",
            key="run_investment_dynamic",
            use_container_width=True,
        )

        financial_inputs = {
            "pv_price_per_kw": pv_price_per_kw,
            "bhee_price_per_kwh": bhee_price_per_kwh,
            "pv_maintenance_percent": pv_maintenance_percent,
            "bhee_maintenance_percent": bhee_maintenance_percent,
            "annual_rent_eur": annual_rent_eur,
            "battery_full_cycles": battery_full_cycles,
            "pv_lifetime_years": pv_lifetime_years,
            "bhee_lifetime_years": bhee_lifetime_years,
            "battery_working_range": battery_working_range,
            "include_subsidy": include_subsidy,
            "subsidy_se_per_kw": subsidy_se_per_kw,
            "subsidy_bhee_per_kwh": subsidy_bhee_per_kwh,
            "subsidy_max_percent": subsidy_max_percent,
            "de_minimis_remaining": de_minimis_remaining,
        }

        if run_fixed or run_dynamic:
            scenario_key = "fixed" if run_fixed else "dynamic"
            session_key = f"investment_recommendation_{scenario_key}"

            if simulation_args.get("SE_csv_path") is None:
                st.error("Za priporočilni modul mora biti naložen in pripravljen SE profil.")
                return

            if simulation_args.get("user_csv_path") is None:
                st.error("Najprej naloži uporabniški profil in zaženi osnovno simulacijo.")
                return

            if float(base_se_kw) <= 0:
                st.error(
                    "Trenutna moč SE je 0 kW. Za optimizacijo velikosti SE mora biti "
                    "naložen PVGIS profil z vneseno začetno močjo SE."
                )
                return

            if pv_price_per_kw <= 0 or bhee_price_per_kwh <= 0:
                st.error("Vnesi ceno SE (€/kW) in ceno BHEE (€/kWh), obe morata biti večji od 0.")
                return

            baseline_cost = calculate_baseline_cost(
                profile_df,
                st.session_state["results"]["Omrežnina po trenutnem stanju"],
                simulation_args,
            )

            rows = []
            evaluated_keys = set()

            def evaluate_points(points, label):
                progress = st.progress(0)
                status = st.empty()
                total = len(points)

                for index, point in enumerate(points, start=1):
                    key = point_key(point)
                    if key in evaluated_keys:
                        progress.progress(index / max(total, 1))
                        continue

                    evaluated_keys.add(key)

                    se_kw, bhee_kw, bhee_kwh = point
                    status.write(
                        f"{label}: {index}/{total} - "
                        f"SE {_format_slo_decimal(se_kw)} kW, "
                        f"BHEE {_format_slo_decimal(bhee_kw)} kW / {_format_slo_decimal(bhee_kwh)} kWh"
                    )

                    candidate_args, se_scale_factor = make_candidate_args(
                        simulation_args,
                        point,
                        base_se_kw,
                    )

                    candidate_bundle = run_energy_simulation_func(
                        candidate_args,
                        se_scale_factor=se_scale_factor,
                        battery_scale_factor=1.0,
                    )

                    row = evaluate_candidate_solution(
                        simulation_bundle=candidate_bundle,
                        scenario_key=scenario_key,
                        baseline_cost=baseline_cost,
                        profile_df=profile_df,
                        simulation_args=candidate_args,
                        point=point,
                        financial_inputs=financial_inputs,
                    )
                    rows.append(row)

                    progress.progress(index / max(total, 1))

                progress.empty()
                status.empty()

            try:
                evaluate_points(plan.initial_points, "Prvi krog")

                if plan.mode == "adaptive":
                    first_df = pd.DataFrame(rows)
                    local_points = build_local_refinement_points(
                        first_df,
                        plan,
                        evaluated_keys,
                    )

                    if local_points:
                        evaluate_points(local_points, "Fino lokalno iskanje")

                if not rows:
                    st.error("Priporočilni modul ni izračunal nobene kombinacije.")
                    return

                result_df = pd.DataFrame(rows).sort_values(
                    "Letni strošek z investicijo (€)",
                    ascending=True,
                ).reset_index(drop=True)

                st.session_state[session_key] = result_df

                scenario_title = (
                    "samooskrbo"
                    if scenario_key == "fixed"
                    else "dinamični cenik"
                )

                best = result_df.iloc[0]
                st.success(
                    f"Priporočena rešitev za {scenario_title}: "
                    f"SE {_format_slo_decimal(best['SE (kW)'])} kW, "
                    f"BHEE {_format_slo_decimal(best['BHEE moč (kW)'])} kW / "
                    f"{_format_slo_decimal(best['BHEE kapaciteta (kWh)'])} kWh."
                )

            except Exception as error:
                st.error(f"Napaka pri priporočilni optimizaciji: {error}")
                return

        for scenario_key, title in [
            ("fixed", "Samooskrba"),
            ("dynamic", "Dinamični cenik"),
        ]:
            session_key = f"investment_recommendation_{scenario_key}"
            if session_key not in st.session_state:
                continue

            result_df = st.session_state[session_key]
            if result_df.empty:
                continue

            best = result_df.iloc[0]

            st.markdown(f"#### Priporočena rešitev - {title}")
            display_web_table_func(build_best_solution_summary(best))

            display_cols = [
                "SE (kW)",
                "BHEE moč (kW)",
                "BHEE kapaciteta (kWh)",
                "Bruto investicija (€)",
                "Subvencija (€)",
                "Neto investicija (€)",
                "Letni strošek pred investicijo (€)",
                "Letni strošek po investiciji brez amortizacije (€)",
                "Letni strošek z investicijo (€)",
                "Letni prihranek (€)",
                "Vračilna doba (let)",
                "Samooskrba (%)",
                "Cikli BHEE/leto",
                "Degradacija BHEE (€)",
            ]

            st.markdown(f"##### Top 10 kombinacij - {title}")
            display_web_table_func(
                prepare_investment_results_for_display(
                    result_df.head(10)[display_cols]
                )
            )
