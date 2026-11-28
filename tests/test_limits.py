"""Tests of pfauto.analysis.limits with fake PowerFactory objects."""

import pytest

from pfauto.analysis.limits import (
    HIGH, LOW, LOW_PF, OK, OVER_P, OVER_Q, OVERLOAD, analyze_load_flow, branch_table,
    bus_table, generator_table, interconnection_table, loading_status, voltage_status)
from pfauto.config import Limits, limits
from fake_pf import App, Obj, cub

# Example limits with every check enabled
LIM = Limits(loading_max_pct=80.0, cosphi_gen_min=0.9, cosphi_res_min=0.95,
             interconnection_p_mw=800.0, interconnection_q_mvar=200.0)


def example_grid():
    b1 = Obj("B1", **{"m:u": 1.00, "uknom": 400.0, "outserv": 0})
    b2 = Obj("B2", **{"m:u": 0.93, "uknom": 220.0, "outserv": 0})
    b3 = Obj("B3", **{"m:u": 1.06, "uknom": 110.0, "outserv": 0})
    isolated = Obj("B4", **{"m:u": 0.0, "uknom": 110.0, "outserv": 0})
    out = Obj("B5", **{"m:u": 1.0, "uknom": 110.0, "outserv": 1})
    no_voltage = Obj("B6", **{"m:u": 0.97, "uknom": 110.0, "outserv": 0,
                              "ciEnergized": 0})
    l1 = Obj("L1", **{"c:loading": 45.0, "bus1": cub(b1), "bus2": cub(b2), "outserv": 0})
    l2 = Obj("L2", **{"c:loading": 85.0, "bus1": cub(b2), "bus2": cub(b3), "outserv": 0})
    l3 = Obj("L3", **{"c:loading": 0.0, "bus1": cub(b1), "bus2": cub(b3), "outserv": 1})
    t1 = Obj("T1", **{"c:loading": 112.0, "bushv": cub(b1), "buslv": cub(b3), "outserv": 0})
    return App(ElmTerm=[b1, b2, b3, isolated, out, no_voltage],
               ElmLne=[l1, l2, l3], ElmTr2=[t1])


@pytest.mark.parametrize("u, expected", [
    (0.9499, LOW), (0.95, OK), (1.0, OK), (1.05, OK), (1.0501, HIGH)])
def test_voltage_status_edges(u, expected):
    assert voltage_status(u, LIM) == expected


@pytest.mark.parametrize("loading, expected", [
    (79.99, OK), (80.0, OK), (80.01, OVERLOAD), (100.0, OVERLOAD)])
def test_loading_status_edges(loading, expected):
    assert loading_status(loading, LIM) == expected


@pytest.mark.parametrize("loading, expected", [
    (80.01, OK), (100.0, OK), (100.01, OVERLOAD)])
def test_loading_status_n1(loading, expected):
    assert loading_status(loading, LIM.n1()) == expected


def test_bus_table_excludes_deenergized_and_sorts():
    table, deenergized = bus_table(example_grid(), LIM)
    assert list(table["bus"]) == ["B2", "B1", "B3"]          # by voltage
    assert list(table["status"]) == [LOW, OK, HIGH]
    assert sorted(deenergized) == ["B4", "B5", "B6"]


def test_branch_table():
    table = branch_table(example_grid(), LIM)
    assert list(table["element"]) == ["T1", "L2", "L1"]      # L3 out of service
    assert list(table["status"]) == [OVERLOAD, OVERLOAD, OK]
    t1 = table.iloc[0]
    assert (t1["type"], t1["from_bus"], t1["to_bus"]) == ("transformer", "B1", "B3")


def test_branch_without_loading_attribute_gives_a_clear_error():
    app = App(ElmLne=[Obj("Lx", outserv=0)])
    with pytest.raises(AttributeError, match="loading attribute"):
        branch_table(app, LIM)


def test_full_analysis_and_violations():
    res = analyze_load_flow(example_grid(), LIM)
    assert not res.ok
    v = res.violations
    assert set(v["element"]) == {"B2", "B3", "T1", "L2"}
    assert set(v.loc[v["type"] == "bus", "unit"]) == {"pu"}


def test_loading_between_80_and_100_fails_base_case_but_not_n1():
    def app():
        b = Obj("B", **{"m:u": 1.0, "uknom": 400.0, "outserv": 0})
        line = Obj("L", **{"c:loading": 90.0, "bus1": cub(b), "bus2": cub(b), "outserv": 0})
        return App(ElmTerm=[b], ElmLne=[line])
    base = analyze_load_flow(app(), LIM)
    assert not base.ok
    assert list(base.violations["status"]) == [OVERLOAD]
    assert analyze_load_flow(app(), LIM.n1()).ok


def test_no_violations_empty_table():
    b = Obj("B", **{"m:u": 1.0, "uknom": 400.0, "outserv": 0})
    res = analyze_load_flow(App(ElmTerm=[b]))
    assert res.ok and res.violations.empty


def test_load_flow_does_not_converge():
    app = example_grid()
    app.ldf.Execute = lambda: 1
    with pytest.raises(RuntimeError, match="did not converge"):
        analyze_load_flow(app)


def test_limits_from_config():
    assert limits({}) == Limits()
    assert limits({"limits": {"u_min_pu": 0.9}}).u_min_pu == 0.9


def test_default_limits_do_not_check_cos_phi_nor_interconnection():
    default = Limits()
    assert default.loading_max_pct == 100.0
    app = App(ElmSym=[gen("G", 580, 392)], ElmXnet=[xnet(-2330, 688)])
    assert set(generator_table(app, default)["status"]) == {OK}
    assert set(interconnection_table(app, default)["status"]) == {OK}
    assert "cos phi" not in default.describe() and "cos phi" in LIM.describe()


# ---------------------------------------------------------------------------
# Generator cos phi
# ---------------------------------------------------------------------------

def gen(name, p, q, outserv=0):
    return Obj(name, **{"m:P:bus1": p, "m:Q:bus1": q, "outserv": outserv,
                        "bus1": cub(Obj("B_" + name))})


def test_generator_cos_phi():
    app = App(ElmSym=[
        gen("G_ok", 580, 280.9),      # cos 0.9 exactly (580 * tan(acos 0.9))
        gen("G_bad", 580, 392),       # cos 0.83
        gen("G_cap", 580, -280.9),    # capacitive, cos 0.9: also valid
        gen("G_stopped", 0.0, 50),    # no P: does not count
        gen("G_out", 580, 500, outserv=1)])
    t = generator_table(app, LIM).set_index("generator")
    assert list(t.index) == ["G_ok", "G_bad", "G_cap"]
    assert t.loc["G_ok", "status"] == OK
    assert t.loc["G_cap", "status"] == OK
    assert t.loc["G_bad", "status"] == LOW_PF
    assert round(t.loc["G_bad", "cos_phi"], 3) == 0.829


def test_res_cos_phi_limit_095():
    app = App(ElmGenstat=[
        gen("R_ok", 800, 262.9),      # cos 0.95 exactly
        gen("R_cap", 800, -262.9),    # capacitive: also valid
        gen("R_bad", 800, 300),       # cos 0.936 < 0.95 (would be fine for a synchronous one)
        gen("R_one", 800, 0.0)])      # cos phi = 1
    t = generator_table(app, LIM).set_index("generator")
    assert t.loc["R_ok", "status"] == OK
    assert t.loc["R_cap", "status"] == OK
    assert t.loc["R_one", "status"] == OK
    assert t.loc["R_bad", "status"] == LOW_PF


def test_generator_with_low_cos_fails_and_appears_in_violations():
    b = Obj("B", **{"m:u": 1.0, "uknom": 400.0, "outserv": 0})
    res = analyze_load_flow(App(ElmTerm=[b], ElmSym=[gen("G", 580, 392)]), LIM)
    assert not res.ok
    v = res.violations
    assert list(v["type"]) == ["generator"] and list(v["status"]) == [LOW_PF]
    assert list(v["unit"]) == ["cos_phi"]


# ---------------------------------------------------------------------------
# Interconnection (LIM: +-800 MW, +-200 Mvar)
# ---------------------------------------------------------------------------

def xnet(p, q, outserv=0):
    return Obj("External Grid", **{"m:P:bus1": p, "m:Q:bus1": q, "outserv": outserv,
                                   "bus1": cub(Obj("400 Neighbour"))})


@pytest.mark.parametrize("p, q, expected", [
    (-474, 110, OK),
    (-392, 281, OVER_Q),
    (-2330, 688, "OVER_P+OVER_Q"),
    (800, -200, OK),               # right at the limit (importing)
    (800.1, 0, OVER_P),
])
def test_interconnection_status(p, q, expected):
    t = interconnection_table(App(ElmXnet=[xnet(p, q)]), LIM)
    assert list(t["status"]) == [expected]


def test_out_of_service_interconnection_does_not_count():
    assert interconnection_table(App(ElmXnet=[xnet(-2000, 500, outserv=1)]), LIM).empty


def test_interconnection_in_violations_one_row_per_quantity():
    b = Obj("B", **{"m:u": 1.0, "uknom": 400.0, "outserv": 0})
    res = analyze_load_flow(App(ElmTerm=[b], ElmXnet=[xnet(-2330, 688)]), LIM)
    assert not res.ok
    v = res.violations
    assert list(zip(v["status"], v["unit"])) == [(OVER_P, "MW"), (OVER_Q, "Mvar")]
    assert list(v["value"]) == [-2330, 688]


def test_voltage_range_by_level():
    assert LIM.voltage_range(400.0) == (0.95, 1.05)       # base case: the same everywhere
    n1 = LIM.n1()
    assert n1.voltage_range(132.0) == (0.90, 1.10)
    assert n1.voltage_range(20.0) == (0.90, 1.10)
    assert n1.voltage_range(400.0) == (0.90, 1.05)
    assert voltage_status(1.07, n1, 132.0) == OK
    assert voltage_status(1.07, n1, 400.0) == HIGH
    assert voltage_status(1.07, LIM, 132.0) == HIGH
