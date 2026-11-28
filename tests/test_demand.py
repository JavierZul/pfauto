"""Tests of pfauto.analysis.demand with fake PowerFactory objects."""

import math

import pytest

from pfauto.analysis.demand import (
    COSPHI, INDUSTRIAL, OK, RESIDENTIAL, check_demand, classify, cosphi, fix_cosphi)
from pfauto.config import Demand, demand
from fake_pf import App, Obj, cub

# Example composition: 2000/4000/6000 MW, 70 % residential (cos 0.98) and
# 30 % industrial (cos 0.90)
SPEC = Demand(scenarios_mw=(2000.0, 4000.0, 6000.0), residential_share=0.70,
              cosphi_residential=0.98, cosphi_industrial=0.90)
TAN_RES = math.tan(math.acos(0.98))
TAN_IND = math.tan(math.acos(0.90))


def load(name, p, q, **extra):
    return Obj(name, plini=p, qlini=q, outserv=0, mode_inp="PC",
               bus1=cub(Obj("B_" + name)), **extra)


def grid_6000(q_north=1560 * TAN_RES):
    """4200 MW residential + 1800 MW industrial."""
    return App(ElmLod=[
        load("LoadRes North", 1560, q_north),
        load("LoadRes West", 2640, 2640 * TAN_RES),
        load("LoadInd South", 660, 660 * TAN_IND),
        load("LoadInd East", 1140, 1140 * TAN_IND),
    ])


def test_classify_by_name():
    assert classify("LoadInd South", SPEC) == INDUSTRIAL
    assert classify("LoadInd East", SPEC) == INDUSTRIAL
    assert classify("LoadRes North", SPEC) == RESIDENTIAL
    assert classify("LoadRes West", SPEC) == RESIDENTIAL


def test_signed_cosphi():
    assert math.isclose(cosphi(100, 100 * TAN_RES), 0.98)
    assert cosphi(100, -100 * TAN_RES) < 0       # capacitive
    assert cosphi(100, 0) == 1.0


def test_correct_grid():
    res = check_demand(grid_6000(), SPEC)
    assert res.ok, res.problems
    assert res.scenario_mw == 6000
    assert math.isclose(res.residential_share, 0.70)
    assert set(res.loads["status"]) == {OK}


def test_detects_cosphi_typed_in_the_q_field():
    """Real error found in a model: Q = 0.9 Mvar on 1560 MW."""
    res = check_demand(grid_6000(q_north=0.9), SPEC)
    assert not res.ok
    wrong = res.loads[res.loads["status"] == COSPHI]
    assert list(wrong["load"]) == ["LoadRes North"]
    assert any("LoadRes North" in p for p in res.problems)


def test_capacitive_load_is_an_error():
    res = check_demand(grid_6000(q_north=-1560 * TAN_RES), SPEC)
    assert list(res.loads.loc[res.loads["status"] == COSPHI, "load"]) == ["LoadRes North"]


def test_demand_that_is_not_a_scenario():
    app = App(ElmLod=[load("LoadA", 3500 * 0.7, 3500 * 0.7 * TAN_RES),
                      load("LoadIndB", 3500 * 0.3, 3500 * 0.3 * TAN_IND)])
    res = check_demand(app, SPEC)
    assert res.scenario_mw is None
    assert any("3500.0 MW" in p for p in res.problems)


def test_demand_requested_explicitly():
    assert check_demand(grid_6000(), SPEC, demand_mw=6000).ok
    res = check_demand(grid_6000(), SPEC, demand_mw=4000)
    assert any("4000 MW" in p for p in res.problems)


def test_wrong_split():
    app = App(ElmLod=[load("LoadA", 3000, 3000 * TAN_RES),
                      load("LoadIndB", 3000, 3000 * TAN_IND)])
    res = check_demand(app, SPEC)
    assert res.scenario_mw == 6000
    assert any("split" in p for p in res.problems)


def test_out_of_service_loads_do_not_count():
    app = grid_6000()
    app._objs["ElmLod"].append(Obj("LoadExtra", plini=500, qlini=0, outserv=1))
    assert check_demand(app, SPEC).ok


def test_fix_cosphi_only_changes_the_wrong_ones():
    app = grid_6000(q_north=0.9)
    changes = fix_cosphi(app, SPEC)
    assert list(changes["load"]) == ["LoadRes North"]
    assert changes.iloc[0]["old_Q_Mvar"] == 0.9
    north = app._objs["ElmLod"][0]
    assert north.GetAttribute("mode_inp") == "PC"
    assert north.GetAttribute("coslini") == 0.98
    assert north.GetAttribute("pf_recap") == 0
    assert "coslini" not in app._objs["ElmLod"][1]._attrs     # untouched


def test_demand_from_config():
    assert demand({}) == Demand()
    assert demand({"demand": {"scenarios_mw": [100, 200]}}).scenarios_mw == (100, 200)


def test_without_configuration_nothing_is_checked():
    app = App(ElmLod=[load("LoadA", 3500, 0.9), load("LoadIndB", 10, -5)])
    res = check_demand(app, Demand())
    assert res.ok and res.scenario_mw is None
    assert set(res.loads["status"]) == {OK}
    assert fix_cosphi(app, Demand()).empty


@pytest.mark.parametrize("name", ["LoadResX", "LoadRes Center"])
def test_residential_without_res_prefix(name):
    assert classify(name, SPEC) == RESIDENTIAL
