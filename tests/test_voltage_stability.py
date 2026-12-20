"""Tests of pfauto.analysis.voltage_stability (no PowerFactory)."""

import math
from contextlib import contextmanager

import pandas as pd
import pytest

from pfauto import config
from pfauto.analysis import hosting_capacity as hc
from pfauto.analysis import voltage_stability as vs
from fake_pf import App, Obj


# ---------------------------------------------------------------------------
# trace_pv
# ---------------------------------------------------------------------------

def nose_at(lam_max):
    tried = []

    def solve(lam):
        tried.append(lam)
        return {"lambda": lam} if lam <= lam_max else None
    solve.tried = tried
    return solve


def test_trace_pv_finds_nose_within_tolerance():
    solve = nose_at(1.873)
    tr = vs.trace_pv(solve, step=0.1, max_factor=3.0, tolerance=0.005)
    assert tr.status == vs.NOSE
    assert 1.873 - 0.005 <= tr.lambda_max <= 1.873
    lams = [p[0] for p in tr.points]
    assert lams == sorted(lams) and lams[0] == 1.0 and lams[-1] == tr.lambda_max
    assert tr.evaluations == len(solve.tried)


def test_trace_pv_above_max():
    tr = vs.trace_pv(nose_at(10), step=0.5, max_factor=2.0)
    assert tr.status == vs.ABOVE_MAX
    assert [p[0] for p in tr.points] == [1.0, 1.5, 2.0]
    assert tr.lambda_max == 2.0


def test_trace_pv_base_not_converged():
    tr = vs.trace_pv(nose_at(0.9))
    assert tr.status == vs.BASE_NOT_CONVERGED
    assert tr.points == [] and math.isnan(tr.lambda_max)


def test_trace_pv_nose_in_first_step():
    tr = vs.trace_pv(nose_at(1.01), step=0.1, tolerance=0.001)
    assert tr.status == vs.NOSE and 1.009 <= tr.lambda_max <= 1.01


def test_trace_pv_rejects_bad_step():
    with pytest.raises(ValueError):
        vs.trace_pv(nose_at(2), step=0)


# ---------------------------------------------------------------------------
# pv_summary / weakest_buses
# ---------------------------------------------------------------------------

def pv_table(viol):
    return pd.DataFrame({"lambda": [1.0, 1.2, 1.4, 1.5],
                         "load_MW": [100.0, 120.0, 140.0, 150.0],
                         "new_violations": viol,
                         "A": [1.0, 0.98, 0.95, 0.93],
                         "B": [1.0, 0.95, 0.88, 0.80]})


def test_pv_summary_margins():
    s = vs.pv_summary(pv_table([[], [], ["LOW B 0.88 pu"], ["LOW B 0.8 pu"]]), vs.NOSE,
                      ["A", "B"])
    assert (s.lambda_max, s.p0_mw, s.p_max_mw, s.margin_mw) == (1.5, 100.0, 150.0, 50.0)
    assert s.margin_pct == pytest.approx(50.0)
    assert (s.lambda_limits, s.margin_limits_mw, s.limited_by) == (1.2, 20.0, "LOW B 0.88 pu")
    assert (s.weakest_bus, s.u_weakest_pu) == ("B", 0.80)


def test_pv_summary_clean_until_the_nose():
    s = vs.pv_summary(pv_table([[]] * 4), vs.NOSE, ["A", "B"])
    assert (s.lambda_limits, s.margin_limits_mw, s.limited_by) == (1.5, 50.0, "voltage collapse")
    s = vs.pv_summary(pv_table([[]] * 4), vs.ABOVE_MAX, ["A", "B"])
    assert s.limited_by == ""


def test_pv_summary_violation_at_start_and_empty():
    s = vs.pv_summary(pv_table([["OVERLOAD L"], [], [], []]), vs.NOSE, ["A", "B"])
    assert (s.lambda_limits, s.margin_limits_mw, s.limited_by) == (1.0, 0.0, "OVERLOAD L")
    e = vs.pv_summary(pd.DataFrame(), vs.BASE_NOT_CONVERGED, [])
    assert e.status == vs.BASE_NOT_CONVERGED and math.isnan(e.lambda_max)


def test_weakest_buses():
    assert vs.weakest_buses(pv_table([[]] * 4), ["A", "B"], 1) == ["B"]
    assert vs.weakest_buses(pd.DataFrame(), ["A"]) == []


# ---------------------------------------------------------------------------
# sweep_values / qv_summary
# ---------------------------------------------------------------------------

def test_sweep_values():
    assert vs.sweep_values(1.0, 0.95, 0.02) == [0.98, 0.96, 0.95]
    assert vs.sweep_values(1.0, 1.04, 0.02) == [1.02, 1.04]
    assert vs.sweep_values(1.0, 1.0, 0.02) == []
    with pytest.raises(ValueError):
        vs.sweep_values(1.0, 0.9, 0)


def curve(points):
    return pd.DataFrame(points, columns=["v_pu", "q_mvar", "converged"])


def test_qv_summary_stable():
    c = curve([(0.7, -10, True), (0.8, -16, True), (0.9, -12, True), (1.0, 0, True),
               (0.6, math.nan, False)])
    s = vs.qv_summary(c, 1.0)
    assert (s.status, s.q_margin_mvar, s.v_at_min_pu, s.v_lowest_pu) == (vs.STABLE, 16, 0.8, 0.7)


def test_qv_summary_other_states():
    assert vs.qv_summary(curve([(0.8, 5, True), (0.9, 3, True), (1.0, 4, True)]),
                         1.0).status == vs.NO_MARGIN
    s = vs.qv_summary(curve([(0.8, -20, True), (0.9, -10, True), (1.0, 0, True)]), 1.0)
    assert (s.status, s.q_margin_mvar) == (vs.BOTTOM_NOT_REACHED, 20)
    assert vs.qv_summary(curve([(0.8, math.nan, False)]), 1.0).status == vs.NOT_CONVERGED


# ---------------------------------------------------------------------------
# PowerFactory side with fake objects
# ---------------------------------------------------------------------------

def test_select_loads_and_generators():
    loads = [Obj("Ind1", "ElmLod", outserv=0), Obj("Res1", "ElmLod", outserv=0),
             Obj("Ind2", "ElmLod", outserv=1)]
    gens = [Obj("G1", "ElmSym", outserv=0, pgini=50.0), Obj("G2", "ElmSym", outserv=0,
            pgini=1e-10), Obj("W1", "ElmGenstat", outserv=0, pgini=10.0)]
    app = App(ElmLod=loads, ElmSym=gens[:2], ElmGenstat=gens[2:])
    assert [ld.loc_name for ld in vs.select_loads(app)] == ["Ind1", "Res1"]
    assert [ld.loc_name for ld in vs.select_loads(app, ["Ind*"])] == ["Ind1"]
    with pytest.raises(ValueError):
        vs.select_loads(app, ["Nothing*"])
    assert [g.loc_name for g in vs.dispatchable_generators(app)] == ["G1", "W1"]


def test_load_scaler_and_restore():
    from pfauto.models.temporary import temporary_changes
    a = Obj("A", "ElmLod", plini=60.0, qlini=20.0, mode_inp="DEF")
    b = Obj("B", "ElmLod", plini=40.0, qlini=10.0, mode_inp="PC")
    g = Obj("G", "ElmSym", pgini=50.0)
    with temporary_changes(first_only=True) as t:
        sc = vs.LoadScaler(t, [a, b], [g])
        sc.set(1.5)
        assert (a._attrs["plini"], a._attrs["qlini"]) == (90.0, 30.0)
        assert (b._attrs["plini"], b._attrs["qlini"]) == (60.0, 10.0)   # PF recomputes Q
        assert g._attrs["pgini"] == pytest.approx(50.0 + 0.5 * 100.0)  # takes all the extra
        sc.set(1.2)
    assert (a._attrs["plini"], a._attrs["qlini"], b._attrs["plini"], g._attrs["pgini"]) == \
        (60.0, 20.0, 40.0, 50.0)


class Grid(App):
    """Two buses; the voltage of "Weak" falls with the total load and the
    load flow fails above `p_max` MW."""

    def __init__(self, p_max=200.0):
        self.loads = [Obj("L1", "ElmLod", outserv=0, plini=60.0, qlini=20.0, mode_inp="DEF"),
                      Obj("L2", "ElmLod", outserv=0, plini=40.0, qlini=10.0, mode_inp="DEF")]
        self.strong = Obj("Strong", "ElmTerm", uknom=132.0, outserv=0, iUsage=0, **{"m:u": 1.0})
        self.weak = Obj("Weak", "ElmTerm", uknom=132.0, outserv=0, iUsage=0, **{"m:u": 1.0})
        super().__init__(ElmLod=self.loads, ElmTerm=[self.strong, self.weak])
        self.p_max = p_max
        self.ldf.Execute = self.run

    def run(self):
        p = sum(ld._attrs["plini"] for ld in self.loads)
        if p > self.p_max:
            return 1
        self.weak._attrs["m:u"] = 1.0 - 0.3 * (p / self.p_max) ** 2
        return 0


def test_pv_curve_end_to_end():
    grid = Grid(p_max=180.0)
    res = vs.pv_curve(grid, step=0.25, max_factor=3.0, tolerance=0.01, progress=None)
    s = res.summary
    assert s.status == vs.NOSE
    assert 1.79 <= s.lambda_max <= 1.80
    assert s.p0_mw == 100.0 and s.weakest_bus == "Weak"
    # With the default band (0.95 pu) Weak is already LOW at the start (0.907 pu):
    # an existing violation does not limit the margin.
    assert res.base_violations and s.limited_by == "voltage collapse"
    # everything restored, starting load flow left in memory
    assert [ld._attrs["plini"] for ld in grid.loads] == [60.0, 40.0]
    assert grid.weak._attrs["m:u"] == pytest.approx(1.0 - 0.3 * (100 / 180) ** 2)
    assert list(res.table.columns[:4]) == ["lambda", "load_MW", "slack_MW", "new_violations"]


def test_pv_curve_first_new_violation():
    grid = Grid(p_max=400.0)
    lim = config.Limits(u_min_pu=0.9)
    res = vs.pv_curve(grid, lim, step=0.5, max_factor=5.0, tolerance=0.01, progress=None)
    s = res.summary
    # LOW (u < 0.9) from p > 400*sqrt(1/3) = 230.9 MW, i.e. lambda > 2.309
    assert 2.29 <= s.lambda_limits <= 2.309 and s.limited_by.startswith("LOW Weak")
    assert 3.99 <= s.lambda_max <= 4.0


def test_pv_curve_base_does_not_converge():
    with pytest.raises(RuntimeError):
        vs.pv_curve(Grid(p_max=50.0), progress=None)


def test_qv_curve_end_to_end(monkeypatch):
    bus = Obj("Weak", "ElmTerm", uknom=132.0, outserv=0, iUsage=0, **{"m:u": 1.0})
    probe = Obj("probe", "ElmGenstat")
    app = App(ElmTerm=[bus])
    deleted = []

    @contextmanager
    def fake_probe(app_, bus_, s_mva, name):
        assert name == vs.QV_PROBE_NAME and s_mva == vs.PROBE_MVA
        yield probe
        deleted.append(name)
    monkeypatch.setattr(hc, "probe_generator", fake_probe)

    def run():
        mode = probe._attrs.get("av_mode")
        if mode != "constv":          # starting LF, or after the probe is gone
            bus._attrs["m:u"] = 1.0
            return 0
        v = probe._attrs["usetp"]
        if v < 0.65:
            return 1
        bus._attrs["m:u"] = v
        probe._attrs["m:Q:bus1"] = 400 * (v - 0.8) ** 2 - 16
        return 0
    app.ldf.Execute = run

    res = vs.qv_curve(app, bus, v_min=0.5, v_max=1.1, v_step=0.05, progress=None)
    s = res.summary
    assert (s.status, s.v0_pu, s.v_at_min_pu) == (vs.STABLE, 1.0, 0.8)
    assert s.q_margin_mvar == pytest.approx(16.0)
    c = res.curve
    assert c["v_pu"].is_monotonic_increasing and c["v_pu"].is_unique
    assert c["converged"].sum() == len(vs.sweep_values(1.0, 0.65, 0.05)) + 1 + 2
    assert (~c["converged"]).sum() == 2           # stops after two failures
    assert probe._attrs["q_min"] == -1.0 and probe._attrs["q_max"] == 1.0
    assert deleted == [vs.QV_PROBE_NAME]


def test_config_voltage_stability():
    st = config.voltage_stability({})
    assert (st.pv_step, st.pv_max_factor, st.pv_margin_min_pct) == (0.05, 3.0, None)
    st = config.voltage_stability({"voltage_stability": {"qv_v_min_pu": 0.7,
                                                         "qv_margin_min_mvar": 50}})
    assert (st.qv_v_min_pu, st.qv_margin_min_mvar, st.qv_v_max_pu) == (0.7, 50, 1.2)


# ---------------------------------------------------------------------------
# Analytic two-bus references (used to check PowerFactory)
# ---------------------------------------------------------------------------

def test_analytic_pv_nose_two_bus():
    from pfauto.reference.analytic import pv_nose_two_bus
    lam = pv_nose_two_bus(110, 1.0, 5, 20, 50, 20)
    assert lam == pytest.approx(3.43715, rel=1e-5)
    for factor, sign in ((0.999, 1), (1.001, -1)):     # V2^2 quadratic: real roots up to it
        p, q = 50 * lam * factor, 20 * lam * factor
        b = 2 * (p * 5 + q * 20) - 110 ** 2
        assert sign * (b * b - 4 * (p * p + q * q) * 425) > 0


def test_analytic_qv_two_bus():
    from pfauto.reference.analytic import pv_nose_two_bus, qv_two_bus, solve_two_bus
    u2 = solve_two_bus(110, 1.0, 5, 20, 50, 20)["u2_pu"]
    assert qv_two_bus(110, 1.0, 5, 20, 50, 20, u2) == pytest.approx(0, abs=1e-9)
    assert qv_two_bus(110, 1.0, 5, 20, 50, 20, 0.05) is None
    v = [0.3 + 0.0005 * k for k in range(1600)]
    q = [qv_two_bus(110, 1.0, 5, 20, 50, 20, x) for x in v]
    q_min = min(x for x in q if x is not None)
    assert q_min == pytest.approx(-118.36, abs=0.01)
    # Consistency: a reactive load of -q_min at bus 2 puts the case at its nose
    assert pv_nose_two_bus(110, 1.0, 5, 20, 50, 20 - q_min) == pytest.approx(1.0, abs=1e-4)


def test_refine_boundary():
    pts = vs.refine_boundary(lambda lam: {"bad": lam > 1.237} if lam <= 1.3 else None,
                             1.2, 1.25, 0.001, lambda r: r["bad"])
    good = [lam for lam, r in pts if not r["bad"]]
    bad = [lam for lam, r in pts if r["bad"]]
    assert 1.236 <= max(good) <= 1.237 < min(bad) <= 1.238


def test_pv_curve_retries_a_failed_point_once():
    grid = Grid(p_max=400.0)
    calls = {"n": 0}
    run = grid.run

    def flaky():                      # 250 MW fails the first time only
        p = sum(ld._attrs["plini"] for ld in grid.loads)
        if abs(p - 250.0) < 1e-6 and calls["n"] == 0:
            calls["n"] += 1
            return 1
        return run()
    grid.ldf.Execute = flaky
    res = vs.pv_curve(grid, step=0.5, max_factor=5.0, tolerance=0.01, progress=None)
    assert calls["n"] == 1 and 2.5 in res.table["lambda"].tolist()
    assert 3.99 <= res.summary.lambda_max <= 4.0


def qv_grid(**extra):
    bus = Obj("B", "ElmTerm", uknom=132.0, outserv=0, iUsage=0, **{"m:u": 1.0})
    return bus, App(ElmTerm=[bus], **extra)


def test_qv_skips_bus_with_voltage_controller():
    bus, app = qv_grid(ElmSvs=[Obj("SVS", "ElmSvs", outserv=0, i_ctrl=1, bus1=Obj(
        "c", cterm=None))])
    app._objs["ElmSvs"][0]._attrs["bus1"] = Obj("c", cterm=bus)
    res = vs.qv_curve(app, bus, progress=None)
    assert res.summary.status == vs.CONTROLLED_BUS and "SVS" in res.notes[0]
    assert "freeze_controllers" in res.notes[0] and res.curve.empty
    gen = Obj("G", "ElmSym", outserv=0, av_mode="constv", bus1=Obj("c", cterm=bus))
    bus, app = qv_grid(ElmSym=[gen])
    gen._attrs["bus1"] = Obj("c", cterm=bus)
    res = vs.qv_curve(app, bus, freeze_controllers=True, progress=None)
    assert res.summary.status == vs.CONTROLLED_BUS and "G" in res.notes[0]


def test_freeze_reads_then_writes_and_is_undone():
    from pfauto.models.temporary import temporary_changes
    bus = Obj("B", "ElmTerm")
    svs = Obj("SVS", "ElmSvs", outserv=0, i_ctrl=1, qsetp=0.0, **{"m:Q:bus1": -35.0})
    t1 = Obj("T1", "ElmTr2", outserv=0, ntrcn=1, nntap=0, **{"c:nntap": 3.0})
    t2 = Obj("T2", "ElmTr2", outserv=0, ntrcn=0, nntap=1, **{"c:nntap": 1.0})
    t3 = Obj("T3", "ElmTr3", outserv=0, ntrcn=1)
    app = App(ElmTr2=[t1, t2], ElmTr3=[t3])
    with temporary_changes() as ch:
        notes = vs.freeze(app, ch, {"svs": [svs]}, taps=True)
        assert (svs._attrs["i_ctrl"], svs._attrs["qsetp"]) == (2, -35.0)
        assert (t1._attrs["ntrcn"], t1._attrs["nntap"]) == (0, 3)
        assert (t2._attrs["ntrcn"], t2._attrs["nntap"]) == (0, 1)
        assert len(notes) == 3 and "T3" in notes[2]
    assert (svs._attrs["i_ctrl"], t1._attrs["ntrcn"], t1._attrs["nntap"]) == (1, 1, 0)
    assert vs.freeze(app, ch, None, taps=False) == []
