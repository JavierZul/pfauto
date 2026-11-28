"""Tests of the hourly dispatch and the quasi-dynamic simulation (no PF)."""

import pandas as pd
import pytest

from pfauto.calculations import quasi_dynamic as qd
from pfauto.calculations.qds import annual_vector, hourly_summary, results_table
from pfauto.config import Limits
from pfauto.models.temporary import temporary_changes
from pfauto.timeseries import dispatch as dp
from pfauto.timeseries.setpoints import VoltageSchedule
from fake_pf import App, Obj, cub

FLEET = pd.DataFrame({
    "generator": ["Coal A", "Hydro B", "Hydro C"],
    "technology": ["coal", "hydro", "hydro"],
    "P_max_MW": [600.0, 900.0, 400.0],
    "P_min_MW": [240.0, 90.0, 40.0],
})


def test_merit_order_hydro_first_and_proportional_sharing():
    p = dp.merit_order_dispatch(1000.0, FLEET)
    # Hydro B (900) is not enough: Hydro C comes in; same fraction between P_min and P_max
    assert p["Coal A"] == 0.0
    assert p.sum() == pytest.approx(1000.0)
    frac = (1000 - 130) / (1300 - 130)
    assert p["Hydro B"] == pytest.approx(90 + frac * 810)


def test_merit_order_below_minimum_and_without_need():
    assert dp.merit_order_dispatch(50.0, FLEET)["Hydro B"] == 90.0     # P_min; the rest is exported
    assert dp.merit_order_dispatch(-10.0, FLEET).sum() == 0.0
    everything = dp.merit_order_dispatch(5000.0, FLEET)
    assert everything.tolist() == [600.0, 900.0, 400.0]              # shortfall: import


def test_dispatch_hour_with_curtailment():
    res = pd.Series({"Wind X": 3000.0, "PV Y": 1000.0})
    h = dp.dispatch_hour(2000.0, res, FLEET, max_export_mw=800.0, losses_pct=0.0)
    assert h.curtailment_mw == pytest.approx(1200.0)              # 4000 - (2000 + 800)
    assert h.res_mw["Wind X"] == pytest.approx(2100.0)            # same % for all
    assert h.conventional_mw.sum() == 0.0 and h.committed == []
    h = dp.dispatch_hour(2000.0, res * 0.1, FLEET, losses_pct=2.0)
    assert h.curtailment_mw == 0.0
    assert h.conventional_mw.sum() == pytest.approx(2040.0 - 400.0)


def test_representative_hours_and_days():
    idx = pd.date_range("2018-01-01", periods=72, freq="h", tz="UTC")
    load = pd.Series(range(72), index=idx, dtype=float)
    net = load.copy()
    net.iloc[30] = 500.0
    h = dp.representative_hours(load, net)
    assert h["peak_load"] == idx[71] and h["max_net_load"] == idx[30]
    assert h["max_ramp_up"] == idx[30] and h["max_ramp_down"] == idx[31]
    days = dp.days_of([idx[30], idx[31]], idx)
    assert len(days) == 24 and days[0] == idx[24]


def grid():
    b = Obj("B", "ElmTerm", uknom=132.0, ciEnergized=1, **{"m:u": 1.0})
    ld = Obj("LoadRes A", "ElmLod", bus1=cub(b), outserv=0, plini=1000.0, qlini=200.0,
             mode_inp="DEF")
    ld2 = Obj("LoadInd B", "ElmLod", bus1=cub(b), outserv=0, plini=1000.0, qlini=480.0,
              mode_inp="PC")
    wind = Obj("Wind X", "ElmGenstat", bus1=cub(b), outserv=0, pgini=500.0, sgn=1000.0)
    typ = Obj("T", "TypSym", sgn=1000.0)
    gens = [Obj(n, "ElmSym", typ_id=typ, bus1=cub(b), outserv=o, pgini=pg)
            for n, o, pg in [("Coal A", 0, 0.0), ("Hydro B", 0, 500.0), ("Hydro C", 1, 0.0)]]
    return App(ElmTerm=[b], ElmLod=[ld, ld2], ElmGenstat=[wind], ElmSym=gens)


def test_apply_hour_and_restore():
    app = grid()
    m = qd.read_model(app, ["Wind X"], FLEET["generator"].tolist())
    assert m.base_load_mw == 2000.0 and m.in_service == {"Coal A", "Hydro B"}
    hour = dp.Hour(1500.0, pd.Series({"Wind X": 300.0}), 0.0,
                   pd.Series({"Coal A": 0.0, "Hydro B": 0.0, "Hydro C": 400.0}))
    table = qd.simulate(app, m, [(pd.Timestamp("2018-01-01"), hour)], progress=None)
    assert table.iloc[0]["converged"] and table.iloc[0]["units_committed"] == 1
    assert table.iloc[0]["load_MW"] == 1500.0
    # everything restored
    ld, ld2 = app._objs["ElmLod"]
    assert (ld.GetAttribute("plini"), ld.GetAttribute("qlini"), ld2.GetAttribute("plini")) == \
        (1000.0, 200.0, 1000.0)
    assert [g.GetAttribute("outserv") for g in app._objs["ElmSym"]] == [0, 0, 1]
    assert app._objs["ElmGenstat"][0].GetAttribute("pgini") == 500.0


def test_apply_hour_writes_values():
    app = grid()
    m = qd.read_model(app, ["Wind X"], FLEET["generator"].tolist())
    hour = dp.Hour(1500.0, pd.Series({"Wind X": 300.0}), 0.0,
                   pd.Series({"Coal A": 0.0, "Hydro B": 0.0, "Hydro C": 400.0}))
    with temporary_changes(first_only=True) as t:
        qd.apply_hour(t, m, hour)
        ld, ld2 = app._objs["ElmLod"]
        assert (ld.GetAttribute("plini"), ld.GetAttribute("qlini")) == (750.0, 150.0)
        assert ld2.GetAttribute("qlini") == 480.0          # PC: PF recomputes Q
        coal, hb, hc = app._objs["ElmSym"]
        assert (coal.GetAttribute("outserv"), coal.GetAttribute("pgini")) == (0, 0.0)  # condenser
        assert (hc.GetAttribute("outserv"), hc.GetAttribute("pgini")) == (0, 400.0)
        qd.apply_hour(t, m, hour, stopped="off")
        assert coal.GetAttribute("outserv") == 1


def test_read_model_errors():
    app = grid()
    with pytest.raises(KeyError, match="PV Z"):
        qd.read_model(app, ["PV Z"], [])
    app._objs["ElmGenstat"][0].SetAttribute("outserv", 1)
    with pytest.raises(RuntimeError, match="out of service"):
        qd.read_model(app, ["Wind X"], [])


def test_continuous_periods():
    idx = pd.date_range("2018-01-01", periods=48, freq="h", tz="UTC")
    sel = idx[:3].append(idx[10:12])
    p = dp.continuous_periods(sel)
    assert p == [(idx[0], idx[3]), (idx[10], idx[12])]
    assert dp.continuous_periods(sel[:0]) == []


def test_qds_hourly_summary():
    t = [1514764800.0, 1514768400.0, 1514772000.0]
    df = results_table(t, {
        "QDS|b:noconv": [0, 0, 1],
        "132 A|m:u": [1.0, 0.93, 1e35], "400 B|m:u": [1.04, 1.06, 1e35], "20 C|m:u": [0.0, 1.0, 1e35],
        "L1|c:loading": [70.0, 85.0, 1e35], "X|m:P:bus1": [100.0, -900.0, 0.0],
        "X|m:Q:bus1": [10.0, 250.0, 0.0], "Grid|c:LossP": [50.0, 60.0, 1e35],
        "Grid|c:LoadP": [4000.0, 4100.0, 1e35]})
    r = hourly_summary(df, {"132 A": 132, "400 B": 400, "20 C": 20}, ["L1"], ["X"],
                       Limits(loading_max_pct=80.0, interconnection_p_mw=800.0,
                              interconnection_q_mvar=200.0))
    assert r["status"].tolist() == ["OK", "VIOLATIONS", "NOT_CONVERGED"]
    assert r.iloc[0]["u_min_bus"] == "132 A"           # 20 C de-energised: ignored
    assert r.iloc[1]["violations"] == 5                # LOW, HIGH, OVERLOAD, OVER_P, OVER_Q
    assert r.iloc[1]["worst_violation"] == "OVERLOAD L1 85.0 %"
    assert r.iloc[0]["losses_MW"] == 50.0 and pd.isna(r.iloc[2]["u_min_pu"])
    # annual vector: PF uses vector[k] at the UTC instant 1 Jan + k - 1 h
    s = pd.Series(range(8760), index=pd.date_range("2018-01-01", periods=8760, freq="h", tz="UTC"),
                  dtype=float)
    v = annual_vector(s, 2018)
    assert len(v) == 8784 and v[1] == 0.0 and v[2] == 1.0 and v[8760] == 8759.0 and v[8783] == 8759.0


def test_voltage_schedule():
    p = VoltageSchedule.from_config({"load_mw": [2500, 5500], "u_gen": [1.01, 1.05],
                                     "q_fixed_mvar": [300, 300], "u_grid": [1.0, 1.0]})
    c = p.evaluate(pd.Series([2000.0, 4000.0, 6000.0]))
    assert c["u_gen"].tolist() == pytest.approx([1.01, 1.03, 1.05])
    assert c["q_fixed_mvar"].tolist() == [300.0] * 3 and c["u_grid"].tolist() == [1.0] * 3
    constant = VoltageSchedule().evaluate(pd.Series([2000.0, 6000.0]))   # default
    assert constant["u_gen"].tolist() == [1.0, 1.0] and constant["q_fixed_mvar"].tolist() == [0.0, 0.0]
    with pytest.raises(ValueError):
        VoltageSchedule(load_mw=(1.0, 2.0), u_gen=(1.0,))


def test_simulate_with_schedule_and_restore():
    app = grid()
    sym = app._objs["ElmSym"]
    sym[0].SetAttribute("av_mode", "constq")
    sym[0].SetAttribute("mode_inp", "PC")
    sym[0].SetAttribute("qgini", 300.0)
    sym[1].SetAttribute("av_mode", "constv")
    sym[1].SetAttribute("usetp", 1.04)
    xn = Obj("XN", "ElmXnet", bus1=cub(app._objs["ElmTerm"][0]), outserv=0, usetp=1.0)
    app._objs["ElmXnet"] = [xn]
    m = qd.read_model(app, ["Wind X"], FLEET["generator"].tolist())
    assert m.modes == {"Coal A": "constq", "Hydro B": "constv"}
    hour = dp.Hour(1500.0, pd.Series({"Wind X": 300.0}), 0.0,
                   pd.Series({"Coal A": 0.0, "Hydro B": 400.0, "Hydro C": 0.0}))
    seen = {}
    orig = qd.apply_setpoints

    def spy(t, m_, c):
        orig(t, m_, c)
        seen.update(q=sym[0].GetAttribute("qgini"), mode=sym[0].GetAttribute("mode_inp"),
                    u=sym[1].GetAttribute("usetp"), ux=xn.GetAttribute("usetp"))
    qd.apply_setpoints = spy
    try:
        schedule = VoltageSchedule(load_mw=(1000.0, 2000.0), u_gen=(1.0, 1.02),
                                   q_fixed_mvar=(0.0, 200.0), u_grid=(0.99, 1.01))
        qd.simulate(app, m, [(pd.Timestamp("2018-01-01"), hour)], progress=None,
                    schedule=schedule)
    finally:
        qd.apply_setpoints = orig
    assert seen == {"q": 100.0, "mode": "PQ", "u": pytest.approx(1.01), "ux": pytest.approx(1.0)}
    assert (sym[0].GetAttribute("mode_inp"), sym[0].GetAttribute("qgini")) == ("PC", 300.0)
    assert sym[1].GetAttribute("usetp") == 1.04 and xn.GetAttribute("usetp") == 1.0


def test_cap_units():
    f = dp.cap_units(FLEET, {"Hydro B": 600.0, "Coal A": 100.0})
    assert f.set_index("generator")["P_max_MW"].to_dict() == {"Hydro B": 600.0, "Hydro C": 400.0}
    with pytest.raises(KeyError):
        dp.cap_units(FLEET, {"X": 1.0})
