"""Tests of pfauto.analysis.dynamics and pfauto.calculations.rms (no PowerFactory)."""

import numpy as np
import pandas as pd
import pytest

from pfauto.analysis import dynamics as dy
from pfauto.calculations import rms
from pfauto.config import Dynamics, dynamics
from fake_pf import App, Obj


def signals(stable=True):
    t = np.round(np.arange(-0.1, 2.0, 0.01), 4)
    g1 = 40 + np.where(t > 0, 20 * np.sin(np.clip(t, 0, None) * 3), 0)
    if stable:
        g2 = 30 + np.where(t > 0, 10 * np.sin(np.clip(t, 0, None) * 3), 0)
        oos = np.zeros_like(t)
    else:
        # G2 runs away: the angle wraps at 180 and out-of-step flags at 0.6 s
        raw = 30 + np.where(t > 0, 400 * t, 0)
        g2 = (raw + 180) % 360 - 180
        oos = (t >= 0.6).astype(float)
    return pd.DataFrame({"t": t, "G1|s:firel": g1, "G1|s:outofstep": 0.0,
                         "G2|s:firel": g2, "G2|s:outofstep": oos})


def test_stability_summary_stable():
    s = dy.stability_summary(signals(True))
    assert s["stable"] and s["status"] == dy.OK and s["first_out_of_step"] == ""
    assert np.isnan(s["t_out_of_step_s"])
    assert s["max_swing_machine"] == "G1" and s["max_swing_deg"] == pytest.approx(20, abs=0.1)


def test_stability_summary_unstable_unwraps_angle():
    s = dy.stability_summary(signals(False))
    assert not s["stable"] and s["status"] == dy.UNSTABLE
    assert (s["first_out_of_step"], s["t_out_of_step_s"]) == ("G2", pytest.approx(0.6))
    # unwrapped through the +-180 wrap, but only up to the pole slip at 0.6 s
    assert s["max_swing_machine"] == "G2" and s["max_swing_deg"] == pytest.approx(240, abs=1)


def test_frequency_metrics_uneven_time():
    t = [-0.1, 0.0, 0.1017, 0.5, 1.0, 2.46, 5.0, 20.0]
    f = [50.0, 50.0, 49.96, 49.82, 49.78, 49.739, 49.745, 49.75]
    m = dy.frequency_metrics(t, f, t_event=0.0, window_s=0.5)
    assert m == {"f_nadir_hz": 49.739, "t_nadir_s": 2.46,
                 "rocof_hz_s": pytest.approx(-0.36), "f_final_hz": 49.75}


def test_frequency_status_and_summary():
    dyn = Dynamics()
    t = np.array([-0.1, 0.0, 0.5, 2.0, 20.0])
    df = pd.DataFrame({"t": t,
                       "A|m:fehz": [50, 50, 49.9, 49.7, 49.85],
                       "B|m:fehz": [50, 50, 49.3, 49.1, 49.7]})
    s = dy.frequency_summary(df, dyn)
    assert s["bus"].tolist() == ["mean", "B", "A"]
    assert s.set_index("bus").loc["B", "status"] == "LOW_NADIR,HIGH_ROCOF,LOW_STEADY"
    assert s.set_index("bus").loc["A", "status"] == dy.OK
    assert s.iloc[0]["f_nadir_hz"] == pytest.approx(49.4)
    off = Dynamics(f_nadir_min_hz=None, rocof_max_hz_s=None, f_steady_min_hz=None)
    assert set(dy.frequency_summary(df, off)["status"]) == {dy.OK}


def test_critical_time():
    calls = []

    def stable(clear):
        calls.append(clear)
        return clear <= 0.265
    b = dy.critical_time(stable, 0.05, 1.0, tol=0.002)
    assert b.status == dy.OK and 0.263 <= b.cct_s <= 0.265
    assert b.evaluations == len(calls)
    assert dy.critical_time(lambda c: True, 0.05, 1.0).status == "ABOVE_MAX"
    b = dy.critical_time(lambda c: False, 0.05, 1.0)
    assert (b.status, b.cct_s) == ("UNSTABLE_AT_MIN", None)


def test_config_dynamics():
    assert dynamics({}) == Dynamics()
    d = dynamics({"dynamics": {"f_nadir_min_hz": 59.3, "tstop_fault_s": 3}})
    assert (d.f_nadir_min_hz, d.tstop_fault_s, d.rocof_max_hz_s) == (59.3, 3, 1.0)


def test_infinite_inertia_and_machines():
    app = App(ElmXnet=[Obj("Grid", "ElmXnet", outserv=0, tag=999999.0),
                       Obj("Grid2", "ElmXnet", outserv=0, tag=10.0)],
              ElmSym=[Obj("G1", "ElmSym", outserv=0), Obj("G2", "ElmSym", outserv=1)])
    assert dy.infinite_inertia_grids(app) == ["Grid"]
    assert [g.loc_name for g in dy.machines(app)] == ["G1"]


# ---------------------------------------------------------------------------
# RMS session with fake PF objects
# ---------------------------------------------------------------------------

class Folder(Obj):
    """PF object that holds children (CreateObject / GetContents / Delete)."""

    def __init__(self, name, cls, log, parent=None, **attrs):
        super().__init__(name, cls, **attrs)
        self.children, self.log, self.parent = [], log, parent

    def CreateObject(self, cls, name):
        child = Folder(name, cls, self.log, self)
        self.children.append(child)
        return child

    def GetContents(self, *args):
        return list(self.children)

    def Delete(self):
        if self.log.get("loaded"):
            return 1                          # PF: cannot delete while loaded
        self.parent.children.remove(self)
        self.log.setdefault("deleted", []).append(self.loc_name)
        return 0


class FakeRes(Folder):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.vars = []

    def AddVariable(self, obj, var):
        self.vars.append((obj.loc_name, var))
        return 0

    def Load(self):
        self.log["res_loaded"] = True

    def Release(self):
        self.log["res_loaded"] = False

    def GetNumberOfRows(self):
        return 3

    def FindColumn(self, obj, var):
        key = (obj.loc_name, var)
        return self.vars.index(key) if key in self.vars and var != "m:missing" else -1

    def GetValue(self, row, col):
        return [0, [-0.1, 0.0, 0.1017][row] if col == -1 else 10 * col + row]


def fake_app(monkeypatch):
    log = {}
    case = Folder("Base Case", "IntCase", log)
    old_scan = Obj("My scan", "IntScn")
    inc = Obj("inc", "ComInc", iopt_sim="rms", iopt_net="sym", dtgrd=0.005, tstart=0.0,
              p_event=None, p_resvar=None, p_simscn=old_scan, dtout=0.01)
    sim = Obj("sim", "ComSim", tstop=1.0, dtstop=0.0)

    def inc_execute():
        scan = case.CreateObject("IntScn", "Simulation Scan")
        inc.SetAttribute("p_simscn", scan)
        inc.SetAttribute("dtout", 0.02)
        log["inc_events"] = [e.loc_name for e in inc.p_event.GetContents()]
        return 0

    def sim_execute():
        log["loaded"] = True
        # PF rewrites the relative stop time when it runs
        sim.SetAttribute("dtstop", sim.GetAttribute("tstop") - inc.GetAttribute("tstart"))
        return 0
    inc.Execute, sim.Execute = inc_execute, sim_execute
    # Obj stores attributes set with "." as Python attributes: route them
    inc.__class__ = type("Inc", (Obj,), {
        "__setattr__": lambda self, k, v: (Obj.__setattr__(self, k, v) if k.startswith("_")
                                           or k in ("loc_name", "Execute")
                                           else self.SetAttribute(k, v)),
        "__getattr__": lambda self, k: self._attrs[k]})
    sim.__class__ = inc.__class__
    app = App()
    app.GetActiveStudyCase = lambda: case
    app.GetFromStudyCase = lambda cls: {"ComInc": inc, "ComSim": sim}[cls]

    def reset():
        log["loaded"] = False
    app.ResetCalculation = reset
    # ElmRes creation returns a FakeRes
    orig = case.CreateObject

    def create(cls, name):
        if cls == "ElmRes":
            r = FakeRes(name, cls, log, case)
            case.children.append(r)
            return r
        return orig(cls, name)
    case.CreateObject = create

    def delete_for_good(app_, obj):
        if obj.Delete() != 0:
            raise RuntimeError(f"Could not delete {obj.loc_name}")
        return 0
    monkeypatch.setattr("pfauto.project.delete_for_good", delete_for_good)
    return app, case, inc, sim, log, old_scan


def test_rms_session_runs_and_cleans_up(monkeypatch):
    app, case, inc, sim, log, old_scan = fake_app(monkeypatch)
    bus, line, gen = Obj("B1", "ElmTerm"), Obj("L1", "ElmLne"), Obj("G1", "ElmSym")
    with rms.rms_session(app) as s:
        s.fault(bus, at=0.0, clear_after=0.1)
        s.fault(line, at=0.0, clear_after=0.15, location_pct=30, trip=line)
        s.outage(gen, at=1.0)
        s.watch(gen, "s:firel", "m:missing")
        s.run(tstop=5.0, dt=0.01)
        df = s.results()
        events = {e.loc_name: e for e in s.events.GetContents()}
    # events: fault + clear on the bus, fault + outage of the line, outage of G1
    kinds = [(e._cls, e.time, e._attrs.get("i_shc"), e._attrs.get("i_what"))
             for e in events.values()]
    assert kinds == [("EvtShc", 0.0, 0, None), ("EvtShc", 0.1, 4, None),
                     ("EvtShc", 0.0, 0, None), ("EvtOutage", 0.15, None, 0),
                     ("EvtOutage", 1.0, None, 0)]
    assert events["pfauto_rms_3"]._attrs["shcLocation"] == 30.0
    assert len(log["inc_events"]) == 5
    assert list(df.columns) == ["t", "G1|s:firel"] and df["t"].tolist() == [-0.1, 0.0, 0.1017]
    # cleanup: everything created is gone (deleted after ResetCalculation)
    assert case.children == []
    assert "Simulation Scan" in log["deleted"]
    # options restored (including the user's scan and the output step)
    assert inc.GetAttribute("p_simscn") is old_scan
    assert (inc.GetAttribute("dtout"), inc.GetAttribute("dtgrd"), inc.GetAttribute("tstart"),
            inc.GetAttribute("p_event"), inc.GetAttribute("p_resvar")) == (0.01, 0.005, 0.0,
                                                                          None, None)
    assert (sim.GetAttribute("tstop"), sim.GetAttribute("dtstop")) == (1.0, 0.0)


def test_rms_session_cleans_up_after_error(monkeypatch):
    app, case, inc, sim, log, _ = fake_app(monkeypatch)
    with pytest.raises(ValueError):
        with rms.rms_session(app) as s:
            s.outage(Obj("G1", "ElmSym"))
            s.run(tstop=1.0)
            raise ValueError
    assert case.children == [] and sim.GetAttribute("tstop") == 1.0


# ---------------------------------------------------------------------------
# Simulation check ("No convergence")
# ---------------------------------------------------------------------------

def _signals(t_end=5.0, value=1.0):
    t = np.linspace(-0.1, t_end, 50)
    return pd.DataFrame({"t": t, "G1|s:firel": np.full_like(t, 30.0),
                         "G1|s:outofstep": np.zeros_like(t), "B1|m:fehz": np.full_like(t, value)})


def test_simulation_check_ok_and_window_not_read():
    ok = dy.simulation_check(_signals(4.98), ["Simulation successfully executed"], tstop=5.0)
    assert ok["simulation"] == dy.OK and ok["no_convergence_warnings"] == 0
    unknown = dy.simulation_check(_signals(), None, tstop=5.0)
    assert unknown["simulation"] == dy.OK and unknown["no_convergence_warnings"] is None


def test_simulation_check_finds_no_convergence_messages():
    lines = ["Newton-Raphson converged with 3 iterations",
             "warn - 't=12.340 s': No convergence in time step",
             "warn - 't=12.350 s': No convergence in time step",
             "Simulation successfully executed"]
    c = dy.simulation_check(_signals(), lines, tstop=5.0)
    assert c["simulation"] == dy.NO_CONVERGENCE and c["no_convergence_warnings"] == 2
    assert "12.340" in c["first_warning"]


def test_simulation_check_stopped_early_or_nan():
    early = dy.simulation_check(_signals(t_end=2.0), [], tstop=5.0)
    assert early["simulation"] == dy.NO_CONVERGENCE and "stopped at t = 2" in early["problems"]
    nan = dy.simulation_check(_signals(value=np.nan), [], tstop=5.0)
    assert nan["simulation"] == dy.NO_CONVERGENCE and "non-finite" in nan["problems"]


def test_case_result_does_not_count_a_failed_run_as_stable():
    df = _signals()
    bad = dy.simulation_check(df, ["No convergence"], tstop=5.0)
    row = dy.case_result(df, bad)
    assert (row["stable"], row["status"], row["simulation"]) == (False, dy.NO_CONVERGENCE,
                                                                 dy.NO_CONVERGENCE)
    good = dy.case_result(df, dy.simulation_check(df, [], tstop=5.0))
    assert (good["stable"], good["status"]) == (True, dy.OK)
    unstable = df.copy()
    unstable.loc[unstable["t"] > 1.0, "G1|s:outofstep"] = 1.0
    assert dy.case_result(unstable, bad)["status"] == dy.UNSTABLE


class FakeWindow:
    def __init__(self, log):
        self.lines, self.log = [], log

    def Clear(self):
        self.lines = []
        self.log["cleared"] = self.log.get("cleared", 0) + 1

    def GetContent(self):
        return list(self.lines)


def test_rms_session_reads_the_output_window(monkeypatch):
    app, case, inc, sim, log, _ = fake_app(monkeypatch)
    window = FakeWindow(log)
    window.lines = ["old message from before"]
    app.GetOutputWindow = lambda: window
    run = sim.Execute

    def sim_execute():
        window.lines.append("No convergence")
        return run()
    sim.Execute = sim_execute
    with rms.rms_session(app) as s:
        s.outage(Obj("G1", "ElmSym"))
        s.run(tstop=1.0)
        assert s.messages == ["No convergence"] and s.tstop == 1.0
    assert log["cleared"] == 1


def test_message_time_formats_of_the_output_window():
    assert dy.message_time("warn - (t=28:572 s) No convergence. Maximum number") == 28.572
    assert dy.message_time("info - (t=-100:000 ms) Executing simulation...") == -0.1
    assert dy.message_time("info - (t=03:20:00 min) Simulation successfully executed.") == 200.0
    assert dy.message_time("info - Newton-Raphson converged with 3 iterations.") is None


def test_real_pf_message_and_frequency_summary_columns():
    lines = ["info - Calculating initial conditions...",
             "info - Newton-Raphson converged with 3 iterations.",
             "warn - (t=28:572 s) No convergence. Maximum number of whole system iterations "
             "has been reached without convergence of network model equations.",
             "info - (t=03:20:00 min) Simulation successfully executed."]
    df = _signals(t_end=200.0)
    check = dy.simulation_check(df, lines, tstop=200.0)
    assert check["no_convergence_warnings"] == 1 and check["t_first_no_convergence_s"] == 28.572
    summary = dy.with_simulation_check(dy.frequency_summary(df, Dynamics()), check)
    assert summary["status"].str.endswith(dy.NO_CONVERGENCE).all()
    assert (summary["t_first_no_convergence_s"] == 28.572).all()
    ok = dy.with_simulation_check(dy.frequency_summary(df, Dynamics()),
                                  dy.simulation_check(df, lines[:2], tstop=200.0))
    assert set(dy.SIMULATION_COLUMNS) <= set(ok.columns) and (ok["simulation"] == dy.OK).all()
