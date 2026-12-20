"""RMS (electromechanical) simulation with ComInc + ComSim.

    with rms_session(app) as rms:
        rms.fault(bus, at=0.0, clear_after=0.1)       # three-phase, cleared
        rms.outage(generator, at=0.0)                 # take out of service
        rms.watch(gen, "s:firel", "s:outofstep")
        rms.run(tstop=5.0)
        signals = rms.results()                       # DataFrame, column "t"
        rms.messages                                  # output-window lines of the run

PowerFactory 2026 SP3 behaviour that this module handles (verified
2026-12-07; docs/verified_attributes.md and docs/powerfactory_notes.md):

- The session creates its own `IntEvt` (events) and `ElmRes` (results) in
  the study case and points `ComInc.p_event` / `p_resvar` to them, so the
  user's events and results are never touched.
- Events cannot be deleted while a simulation is loaded: the session calls
  `app.ResetCalculation()` first. Events left behind would run again in the
  next simulation.
- `ComInc.Execute()` creates an `IntScn` "Simulation Scan" in the study case
  and rewrites `p_simscn` and `dtout`, and `ComSim.Execute()` rewrites
  `dtstop` (relative stop time): they are put back at the end.
- `ComSim.Execute()` returns 0 even after a pole slip, a failed event or
  hundreds of "No convergence" warnings: stability is judged from the
  signals (`s:outofstep`), and the run itself from the output window, which
  `run` clears before ComInc and reads after ComSim (`messages`; see
  `analysis.dynamics.simulation_check`).
- `EvtSwitch` needs a breaker (`StaSwitch`) in the cubicle and does nothing
  without one; `EvtOutage` works always, so it is used to trip elements.

Everything created is deleted for good (`project.delete_for_good`) and the
ComInc/ComSim options are restored, even after an error. The scenario is
not saved.
"""

from __future__ import annotations

from contextlib import contextmanager

import pandas as pd

from pfauto.attributes import get

PREFIX = "pfauto_rms"
CLEAR = 4            # EvtShc.i_shc: clear the fault
THREE_PHASE = 0      # EvtShc.i_shc: three-phase fault
OUT_OF_SERVICE = 0   # EvtOutage.i_what
INC_OPTIONS = ("iopt_sim", "iopt_net", "dtgrd", "tstart", "p_event", "p_resvar",
               "p_simscn", "dtout")
SIM_OPTIONS = ("tstop", "dtstop")   # PF rewrites dtstop (= tstop - tstart) when it runs


class RmsSession:
    """Events, monitored variables and runs of one RMS study (see module)."""

    def __init__(self, app, study_case, events, results, inc, sim):
        self.app = app
        self.study_case = study_case
        self.events = events          # own IntEvt
        self.res = results            # own ElmRes
        self.inc = inc
        self.sim = sim
        self._n = 0
        self._watched: list[tuple] = []   # (object, variable)
        self.messages: list[str] | None = None   # output window of the last run
        self.tstop: float | None = None

    # -- events -------------------------------------------------------------
    def _event(self, cls: str, target, at: float, **attrs):
        self._n += 1
        ev = self.events.CreateObject(cls, f"{PREFIX}_{self._n}")
        if ev is None:
            raise RuntimeError(f"Could not create the {cls} event")
        ev.p_target = target
        ev.time = float(at)
        for a, v in attrs.items():
            ev.SetAttribute(a, v)
        return ev

    def fault(self, target, at: float = 0.0, clear_after: float | None = 0.1,
              location_pct: float | None = None, trip=None):
        """Three-phase fault on a bus or line at `at` s. Cleared after
        `clear_after` s by removing the fault (`i_shc` = 4) or, if `trip` is
        given (usually the faulted line), by taking `trip` out of service."""
        attrs = {"i_shc": THREE_PHASE}
        if location_pct is not None:
            attrs["shcLocation"] = float(location_pct)
        self._event("EvtShc", target, at, **attrs)
        if clear_after is None:
            return
        if trip is None:
            self._event("EvtShc", target, at + clear_after, i_shc=CLEAR)
        else:
            self.outage(trip, at + clear_after)   # removes the faulted element

    def outage(self, target, at: float = 0.0):
        """Take `target` (generator, line...) out of service at `at` s."""
        self._event("EvtOutage", target, at, i_what=OUT_OF_SERVICE)

    # -- results ------------------------------------------------------------
    def watch(self, obj, *variables: str):
        for var in variables:
            self.res.AddVariable(obj, var)
            self._watched.append((obj, var))

    def run(self, tstop: float, dt: float = 0.01, tstart: float = -0.1) -> None:
        """Initial conditions and simulation up to `tstop` s (absolute).

        The output window is cleared first and its lines are kept in
        `messages` afterwards (None if it cannot be read)."""
        self.tstop = float(tstop)
        window = _output_window(self.app)
        if window is not None:
            window.Clear()
        self.inc.iopt_sim = "rms"
        self.inc.iopt_net = "sym"
        self.inc.dtgrd = float(dt)
        self.inc.tstart = float(tstart)
        self.inc.p_event = self.events
        self.inc.p_resvar = self.res
        code = self.inc.Execute()
        if code != 0:
            self.messages = _read_window(window)
            raise RuntimeError(f"The initial conditions (ComInc) failed (code {code})")
        self.sim.tstop = float(tstop)
        code = self.sim.Execute()
        self.messages = _read_window(window)
        if code != 0:
            raise RuntimeError(f"The RMS simulation (ComSim) failed (code {code})")

    def results(self) -> pd.DataFrame:
        """Watched signals: column "t" (s) and one column "<object>|<var>" each.
        A variable that PF does not record is left out."""
        return read_results(self.res, self._watched)

    def clear_events(self) -> None:
        """Delete the events (after ResetCalculation) to run another case."""
        from pfauto.project import delete_for_good
        self.app.ResetCalculation()
        for ev in self.events.GetContents():
            delete_for_good(self.app, ev)
        self._n = 0


def _output_window(app):
    """PF output window (`app.GetOutputWindow()`), or None if not available."""
    try:
        return app.GetOutputWindow()
    except Exception:          # noqa: BLE001 (old API, fake app in tests)
        return None


def _read_window(window) -> list[str] | None:
    if window is None:
        return None
    try:
        return [str(line) for line in window.GetContent()]
    except Exception:          # noqa: BLE001
        return None


def read_results(res, watched) -> pd.DataFrame:
    """Read the watched (object, variable) columns of an ElmRes after a run."""
    res.Load()
    try:
        n = res.GetNumberOfRows()
        data = {"t": [res.GetValue(r, -1)[1] for r in range(n)]}
        for obj, var in watched:
            col = res.FindColumn(obj, var)
            if col < 0:
                continue
            data[f"{obj.loc_name}|{var}"] = [res.GetValue(r, col)[1] for r in range(n)]
    finally:
        res.Release()
    return pd.DataFrame(data)


@contextmanager
def rms_session(app):
    """An RmsSession on the active study case, cleaned up at the end."""
    from pfauto.project import delete_for_good
    study_case = app.GetActiveStudyCase()
    if study_case is None:
        raise RuntimeError("No active study case")
    inc = app.GetFromStudyCase("ComInc")
    sim = app.GetFromStudyCase("ComSim")
    previous_inc = {a: get(inc, a) for a in INC_OPTIONS}
    previous_sim = {a: get(sim, a) for a in SIM_OPTIONS}
    events = study_case.CreateObject("IntEvt", f"{PREFIX}_events")
    results = study_case.CreateObject("ElmRes", f"{PREFIX}_results")
    if events is None or results is None:
        raise RuntimeError("Could not create the events folder or the result object")
    session = RmsSession(app, study_case, events, results, inc, sim)
    try:
        yield session
    finally:
        app.ResetCalculation()
        new_scan = get(inc, "p_simscn")
        for ev in events.GetContents():
            delete_for_good(app, ev)
        delete_for_good(app, events)
        delete_for_good(app, results)
        old_scan = previous_inc["p_simscn"]
        if new_scan is not None and (old_scan is None or new_scan.loc_name != old_scan.loc_name):
            delete_for_good(app, new_scan)       # the IntScn that ComInc created
        for a, v in previous_inc.items():
            inc.SetAttribute(a, v)
        for a, v in previous_sim.items():
            sim.SetAttribute(a, v)
