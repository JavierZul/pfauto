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
