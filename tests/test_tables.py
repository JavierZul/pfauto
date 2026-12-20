"""Tests of pfauto.export.tables with the fictitious grid (no PowerFactory)."""

import pytest

from pfauto.export import tables as tb
from fictitious_grid import TECHNOLOGIES, grid


def test_dispatch_signs_and_stopped_units():
    app, _ = grid()
    d = tb.dispatch_table(app, "High", technologies=TECHNOLOGIES).set_index("unit")
    assert d.loc["Gen Coal South", "technology"] == "coal"
    assert d.loc["Gen Coal South", "cos_phi"] == pytest.approx(0.949, abs=1e-3)
    assert d.loc["Gen Coal South", "loading_pct"] == pytest.approx(63.2, abs=0.1)
    assert not d.loc["Gen Hydro North", "in_service"] and d.loc["Gen Hydro North", "P_MW"] == 0.0
    assert (d.loc["Gen Coal South", "control"],
            d.loc["Gen Coal South", "voltage_setpoint_pu"]) == ("V", 1.04)
    assert d.loc["SVS East", "Q_Mvar"] == 40.0          # positive injection
    assert d.loc["ExtGrid Neighbour", "P_MW"] == -95.0


def test_summary_balance_and_losses():
    app, _ = grid()
    d, c = tb.dispatch_table(app, "High"), tb.loads_table(app, "High")
    r = tb.scenario_summary("High", d, c)
    assert r["demand_MW"] == 200.0 and r["generation_MW"] == 300.0
    assert r["losses_MW"] == 5.0                    # 300 - 95 - 200
    assert r["units_in_service"] == 1
    assert list(c["category"]) == ["industrial", "residential"]


def test_technology_by_prefix():
    assert tb.technology("Gen Hydro North", technologies=TECHNOLOGIES) == "hydro"
    assert tb.technology("Wind East", technologies=TECHNOLOGIES) == "wind"
    assert tb.technology("Other", technologies=TECHNOLOGIES) is None
    assert tb.technology("Gen Coal South") is None          # without a map it is not guessed
    assert tb.technology("PV West", static=True) == "RES"  # ElmGenstat without a map


def test_min_stable_generation_over_p_max():
    app, _ = grid()
    g = tb.generators_table(app, technologies=TECHNOLOGIES).set_index("generator")
    assert g.loc["Gen Coal South", "P_max_MW"] == 450.0      # 500 MVA * 0.9
    assert g.loc["Gen Coal South", "P_min_MW"] == 180.0      # 40 % of 450
    assert g.loc["Gen Hydro North", "P_min_MW"] == 45.0      # 10 % of 450
    assert tb.generators_table(app).set_index("generator").loc["Gen Coal South", "P_min_MW"] is None


def test_dispatch_and_summary_with_res_and_condenser():
    app, res = grid(with_res=True)
    d = tb.dispatch_table(app, "RES", res)
    row = d.set_index("unit")
    assert row.loc["Wind East", "technology"] == "wind"
    assert row.loc["Wind East", "cos_phi"] == 1.0
    assert row.loc["Gen Coal North", "synchronous_condenser"]
    r = tb.scenario_summary("RES", d, tb.loads_table(app, "RES"))
    assert r["res_MW"] == 100.0 and r["conventional_MW"] == 300.0
    assert r["losses_MW"] == 105.0                  # 300 + 100 - 95 - 200
    assert r["res_share_pct"] == 50.0
    assert (r["units_in_service"], r["synchronous_condensers"]) == (1, 1)


def test_res_without_configuration_counts_as_res():
    app, _ = grid(with_res=True)
    d = tb.dispatch_table(app, "RES")                # no [res] nor [technologies]
    assert d.set_index("unit").loc["Wind East", "technology"] == "RES"
    assert tb.scenario_summary("RES", d, tb.loads_table(app, "RES"))["res_MW"] == 100.0


def test_components_include_res():
    app, res = grid(with_res=True)
    g = tb.generators_table(app, res).set_index("generator")
    assert g.loc["Wind East", "technology"] == "wind"
    assert g.loc["Wind East", "P_max_MW"] == pytest.approx(200.0, abs=0.1)


def test_three_winding_transformers_series_elements_and_shunts():
    from fake_pf import App, Obj, cub
    hv, mv, lv = (Obj(n, "ElmTerm") for n in ("132 A", "33 A", "11 A"))
    typ = Obj("T3 type", "TypTr3", strn3_h=100.0, strn3_m=60.0, strn3_l=40.0,
              utrn3_h=132.0, utrn3_m=33.0, utrn3_l=11.0, uktr3_h=12.0, uktr3_m=8.0,
              uktr3_l=15.0, pcut3_h=300.0, pcut3_m=120.0, pcut3_l=200.0)
    tr3 = Obj("T3", "ElmTr3", typ_id=typ, bushv=cub(hv), busmv=cub(mv), buslv=cub(lv), nt3nm=1)
    rea = Obj("SR", "ElmSind", bus1=cub(hv), bus2=cub(mv), ucn=132.0, Curn=0.5, rrea=0.5,
              xrea=12.0)
    cap = Obj("SC", "ElmScap", bus1=cub(hv), bus2=cub(mv), ucn=132.0, Curn=1.0, xcap=20.0,
              ibypassed=1)
    sh = Obj("Cap A", "ElmShnt", bus1=cub(mv), outserv=0, shtype=2, ushnm=33.0, qcapn=5.0,
             ncapx=4, ncapa=2, **{"m:Q:bus1": -9.8})
    app = App(ElmTr3=[tr3], ElmSind=[rea], ElmScap=[cap], ElmShnt=[sh])

    t = tb.transformers_3w_table(app).iloc[0]
    assert (t.hv_bus, t.mv_bus, t.lv_bus) == ("132 A", "33 A", "11 A")
    assert (t.uk_hv_mv_pct, t.uk_mv_lv_pct, t.uk_lv_hv_pct) == (12.0, 8.0, 15.0)
    assert t.S_lv_MVA == 40.0

    s = tb.series_elements_table(app).set_index("element")
    assert s.loc["SC", "kind"] == "capacitor" and s.loc["SC", "bypassed"]
    assert s.loc["SR", "S_rated_MVA"] == pytest.approx(114.3, abs=0.1)   # sqrt(3) * 132 * 0.5

    sh_row = tb.shunts_table(app, "High").iloc[0]
    assert (sh_row.type, sh_row.steps_active, sh_row.Q_Mvar) == ("capacitor", 2, 9.8)


def test_component_tables_of_a_grid_without_those_elements_are_empty():
    from fake_pf import App
    app = App()
    for table in (tb.transformers_3w_table(app), tb.series_elements_table(app),
                  tb.shunts_table(app, "x"), tb.svs_table(app)):
        assert table.empty and len(table.columns) > 0
