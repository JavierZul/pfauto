"""Dynamic studies with the RMS simulation: transient stability after a
fault and frequency response after the loss of a generator.

- `transient_stability`: a three-phase fault on a bus or line, cleared after
  each of the given times (by removing the fault or, with `trip`, by taking
  the faulted line out of service). A case is stable if no synchronous
  machine slips a pole (`s:outofstep` stays 0; `ComSim` itself returns 0
  even after a pole slip). It reports the largest rotor-angle swing.
- `critical_clearing_time`: bisection on the clearing time between a stable
  and an unstable one (`critical_time`, pure and tested).
- `frequency_response`: trips a generator and reads the frequency of every
  energised bus: nadir, time of the nadir, RoCoF over a window after the
  event and the final value, judged against `config.Dynamics`.

Each run is also checked as a simulation (`simulation_check`): `ComSim`
returns 0 even when it did not converge, so the output window is searched
for "No convergence" warnings, and the signals for a run that stopped early
or has non-finite values. Such a run gets the status `NO_CONVERGENCE`: its
results are not reliable, and a fault case is not counted as stable.

With the default external grid (infinite inertia, `ElmXnet.tag` = 999999)
the frequency hardly moves after a trip: `infinite_inertia_grids` lists those
grids so that the command can warn.

The pure parts (`stability_summary`, `frequency_metrics`, `critical_time`,
`simulation_check`, `case_result`, `with_simulation_check`) work on the DataFrame of `calculations.rms.RmsSession.results()` (column "t"
and "<object>|<variable>") and are tested without PowerFactory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

from pfauto.attributes import get
from pfauto.config import Dynamics

OK = "OK"
UNSTABLE = "UNSTABLE"
LOW_NADIR = "LOW_NADIR"
HIGH_ROCOF = "HIGH_ROCOF"
LOW_STEADY = "LOW_STEADY"
NO_CONVERGENCE = "NO_CONVERGENCE"
INFINITE_TAG_S = 1e5          # ElmXnet.tag at or above: infinite inertia

SIMULATION_COLUMNS = ["simulation", "no_convergence_warnings", "t_first_no_convergence_s",
                      "t_end_s"]
STABILITY_COLUMNS = ["clear_ms", "stable", "status", "first_out_of_step",
                     "t_out_of_step_s", "max_swing_deg", "max_swing_machine",
                     *SIMULATION_COLUMNS]

# Output-window lines that say an RMS step did not converge. PF 2026 SP3
# (verified 2026-12-20): "warn - (t=28:572 s) No convergence. Maximum number
# of whole system iterations has been reached without convergence of network
# model equations." The other patterns are a safety net.
NO_CONVERGENCE_PATTERN = re.compile(r"no convergence|not converg|did not converge", re.IGNORECASE)
# Simulation time of a message: "(t=28:572 s)", "(t=-100:000 ms)", "(t=03:20:00 min)"
_TIME_PATTERN = re.compile(r"\(t=(-?[\d:]+)\s*(ms|s|min)\)")


def message_time(line: str) -> float | None:
    """Simulation time (s) at the start of an output-window line, or None.
    PF writes "SS:mmm s", "SSS:mmm ms" and "MM:SS:hh min"."""
    m = _TIME_PATTERN.search(line)
    if not m:
        return None
    parts, unit = m.group(1).split(":"), m.group(2)
    try:
        if unit == "min" and len(parts) == 3:
            sign = -1.0 if parts[0].startswith("-") else 1.0
            return sign * (abs(int(parts[0])) * 60 + float(f"{parts[1]}.{parts[2]}"))
        value = float(".".join(parts[:2]))
    except ValueError:
        return None
    return value / 1000 if unit == "ms" else value


# ---------------------------------------------------------------------------
# Pure analysis of the signals
# ---------------------------------------------------------------------------

def _machines(df: pd.DataFrame, var: str) -> list[str]:
    return [c.split("|")[0] for c in df.columns if c.endswith(f"|{var}")]


def stability_summary(df: pd.DataFrame, t_event: float = 0.0) -> dict:
    """Stable or not, first machine out of step and largest angle swing
    (unwrapped `s:firel` minus its value just before `t_event`). In an
    unstable case the swing is measured only up to the first pole slip (after
    it the angle of the runaway machine grows without bound)."""
    first, t_first = "", None
    for m in _machines(df, "s:outofstep"):
        hits = df.loc[df[f"{m}|s:outofstep"] >= 0.5, "t"]
        if not hits.empty and (t_first is None or hits.iloc[0] < t_first):
            first, t_first = m, float(hits.iloc[0])
    swing, swing_machine = 0.0, ""
    if t_first is not None:
        df = df[df["t"] <= t_first]
    before = df["t"] < t_event
    for m in _machines(df, "s:firel"):
        angle = np.degrees(np.unwrap(np.radians(df[f"{m}|s:firel"].to_numpy(dtype=float))))
        start = angle[before.to_numpy()][-1] if before.any() else angle[0]
        dev = float(np.max(np.abs(angle - start)))
        if dev > swing:
            swing, swing_machine = dev, m
    stable = t_first is None
    return {"stable": stable, "status": OK if stable else UNSTABLE,
            "first_out_of_step": first,
            "t_out_of_step_s": float("nan") if t_first is None else t_first,
            "max_swing_deg": round(swing, 2), "max_swing_machine": swing_machine}


def simulation_check(df: pd.DataFrame, messages: list[str] | None, tstop: float,
                     dt: float = 0.01) -> dict:
    """Did the RMS run itself work? `ComSim` returns 0 regardless.

    Problems: output-window lines with "No convergence" (`messages`; None =
    window not read), a last time step clearly before `tstop` (more than
    max(5 dt, 0.1 s): the time column is uneven) or non-finite signal
    values. Returns `simulation` (OK / NO_CONVERGENCE),
    `no_convergence_warnings` (None if the window was not read),
    `t_first_no_convergence_s` (from the first such message; the signals
    after it are not reliable: in a frequency collapse PF went on to report
    -25 Hz), `t_end_s`, `first_warning` and `problems` (text). PF still ends
    with "Simulation successfully executed"."""
    lines = None if messages is None else [m for m in messages
                                           if NO_CONVERGENCE_PATTERN.search(m)]
    t_end = float(df["t"].iloc[-1]) if len(df) else float("nan")
    values = df.drop(columns="t").to_numpy(dtype=float)
    problems = []
    if lines:
        problems.append(f'{len(lines)} "No convergence" message(s) in the output window')
    if not len(df) or t_end < tstop - max(5 * dt, 0.1):
        problems.append(f"the simulation stopped at t = {t_end:g} s instead of {tstop:g} s")
    if values.size and not np.isfinite(values).all():
        problems.append("signals with non-finite values")
    t_first = message_time(lines[0]) if lines else None
    return {"simulation": NO_CONVERGENCE if problems else OK,
            "no_convergence_warnings": None if lines is None else len(lines),
            "t_first_no_convergence_s": t_first,
            "t_end_s": round(t_end, 4), "first_warning": lines[0] if lines else "",
            "problems": "; ".join(problems)}


def case_result(df: pd.DataFrame, check: dict, t_event: float = 0.0) -> dict:
    """`stability_summary` of a fault run plus its `simulation_check`. A run
    that did not converge is not counted as stable (status NO_CONVERGENCE)
    unless a machine had already slipped a pole (UNSTABLE)."""
    row = stability_summary(df, t_event)
    if check["simulation"] != OK and row["stable"]:
        row.update(stable=False, status=NO_CONVERGENCE)
    row.update({c: check[c] for c in SIMULATION_COLUMNS})
    return row


def frequency_metrics(t, f, t_event: float = 0.0, window_s: float = 0.5) -> dict:
    """Nadir, its time, RoCoF over [t_event, t_event + window] (Hz/s; the
    time column is not evenly spaced, so values are interpolated) and the
    final value."""
    t = np.asarray(t, dtype=float)
    f = np.asarray(f, dtype=float)
    after = t >= t_event
    i = int(np.argmin(np.where(after, f, np.inf)))
    f0 = float(np.interp(t_event, t, f))
    f1 = float(np.interp(t_event + window_s, t, f))
    return {"f_nadir_hz": round(float(f[i]), 4), "t_nadir_s": round(float(t[i]), 3),
            "rocof_hz_s": round((f1 - f0) / window_s, 4),
            "f_final_hz": round(float(f[-1]), 4)}


def frequency_status(m: dict, dyn: Dynamics) -> str:
    """States of a frequency result against the limits, joined with ','."""
    out = []
    if dyn.f_nadir_min_hz is not None and m["f_nadir_hz"] < dyn.f_nadir_min_hz:
        out.append(LOW_NADIR)
    if dyn.rocof_max_hz_s is not None and abs(m["rocof_hz_s"]) > dyn.rocof_max_hz_s:
        out.append(HIGH_ROCOF)
    if dyn.f_steady_min_hz is not None and m["f_final_hz"] < dyn.f_steady_min_hz:
        out.append(LOW_STEADY)
    return ",".join(out) or OK


def frequency_summary(df: pd.DataFrame, dyn: Dynamics, t_event: float = 0.0) -> pd.DataFrame:
    """One row per bus (`m:fehz`) plus a first row "mean" (average of the
    buses), from the lowest nadir up."""
    buses = _machines(df, "m:fehz")
    rows = []
    if buses:
        mean = df[[f"{b}|m:fehz" for b in buses]].mean(axis=1)
        m = frequency_metrics(df["t"], mean, t_event, dyn.rocof_window_s)
        rows.append({"bus": "mean", **m, "status": frequency_status(m, dyn)})
    for b in buses:
        m = frequency_metrics(df["t"], df[f"{b}|m:fehz"], t_event, dyn.rocof_window_s)
        rows.append({"bus": b, **m, "status": frequency_status(m, dyn)})
    table = pd.DataFrame(rows, columns=["bus", "f_nadir_hz", "t_nadir_s", "rocof_hz_s",
                                        "f_final_hz", "status"])
    if len(table) > 1:
        table = pd.concat([table.iloc[:1],
                           table.iloc[1:].sort_values("f_nadir_hz")], ignore_index=True)
    return table


@dataclass
class Bisection:
    cct_s: float | None        # largest stable clearing time found
    status: str                # OK, ABOVE_MAX (stable at hi), UNSTABLE_AT_MIN
    evaluations: int


def critical_time(is_stable: Callable[[float], bool], lo: float, hi: float,
                  tol: float = 0.01) -> Bisection:
    """Critical clearing time in [lo, hi] to `tol` s (pure)."""
    n = 1
    if not is_stable(lo):
        return Bisection(None, "UNSTABLE_AT_MIN", n)
    n += 1
    if is_stable(hi):
        return Bisection(hi, "ABOVE_MAX", n)
    while hi - lo > tol + 1e-12:
        mid = (lo + hi) / 2
        n += 1
        if is_stable(mid):
            lo = mid
        else:
            hi = mid
    return Bisection(round(lo, 4), OK, n)


# ---------------------------------------------------------------------------
# PowerFactory side
# ---------------------------------------------------------------------------

def find_element(app, name: str, classes=("ElmTerm", "ElmLne")):
    """Calculation-relevant object by name in `classes` (error if missing or repeated)."""
    found = [o for c in classes for o in app.GetCalcRelevantObjects(f"*.{c}")
             if o.loc_name == name]
    if not found:
        raise KeyError(f"'{name}' not found among {', '.join(classes)}")
    if len(found) > 1:
        raise KeyError(f"'{name}' is repeated among {', '.join(classes)}")
    return found[0]


def machines(app) -> list:
    """In-service synchronous machines."""
    return [g for g in app.GetCalcRelevantObjects("*.ElmSym") if not get(g, "outserv", 0)]


def infinite_inertia_grids(app) -> list[str]:
    """In-service external grids with infinite inertia (default `tag`)."""
    return [x.loc_name for x in app.GetCalcRelevantObjects("*.ElmXnet")
            if not get(x, "outserv", 0) and (get(x, "tag", 0) or 0) >= INFINITE_TAG_S]


def _simulate_fault(app, target, clear_after, dyn: Dynamics, trip=None,
                    location_pct=None) -> tuple[pd.DataFrame, dict]:
    """Signals and `simulation_check` of one fault run."""
    from pfauto.calculations.rms import rms_session
    with rms_session(app) as rms:
        rms.fault(target, at=0.0, clear_after=clear_after, location_pct=location_pct, trip=trip)
        for g in machines(app):
            rms.watch(g, "s:firel", "s:outofstep", "s:xspeed")
        if target.GetClassName() == "ElmTerm":
            rms.watch(target, "m:u")
        rms.run(dyn.tstop_fault_s, dyn.dt_s)
        df = rms.results()
        return df, simulation_check(df, rms.messages, dyn.tstop_fault_s, dyn.dt_s)


def transient_stability(app, target, clear_times_s, dyn: Dynamics | None = None, trip=None,
                        location_pct=None) -> tuple[pd.DataFrame, dict]:
    """Summary per clearing time and the signals of each run ({clear_ms: df}).
    The summary includes the simulation check of each run (`case_result`)."""
    dyn = dyn or Dynamics()
    rows, signals = [], {}
    for clear in clear_times_s:
        df, check = _simulate_fault(app, target, clear, dyn, trip, location_pct)
        ms = round(clear * 1000, 1)
        signals[ms] = df
        rows.append({"clear_ms": ms, **case_result(df, check)})
    return pd.DataFrame(rows, columns=STABILITY_COLUMNS), signals


def critical_clearing_time(app, target, dyn: Dynamics | None = None, lo: float = 0.05,
                           hi: float = 1.0, tol: float = 0.01, trip=None,
                           location_pct=None) -> Bisection:
    dyn = dyn or Dynamics()

    def stable(clear):
        # a run that did not converge counts as unstable (conservative)
        df, check = _simulate_fault(app, target, clear, dyn, trip, location_pct)
        return case_result(df, check)["stable"]
    return critical_time(stable, lo, hi, tol)


def frequency_response(app, generator, dyn: Dynamics | None = None) -> tuple[pd.DataFrame,
                                                                              pd.DataFrame,
                                                                              dict]:
    """(summary per bus, signals, simulation check) after tripping
    `generator` at t = 0. The summary has the simulation columns
    (`with_simulation_check`)."""
    from pfauto.calculations.rms import rms_session
    dyn = dyn or Dynamics()
    with rms_session(app) as rms:
        rms.outage(generator, at=0.0)
        for t in app.GetCalcRelevantObjects("*.ElmTerm"):
            if not get(t, "outserv", 0) and get(t, "iUsage", 0) == 0:
                rms.watch(t, "m:fehz")
        rms.run(dyn.tstop_frequency_s, dyn.dt_s)
        df = rms.results()
        check = simulation_check(df, rms.messages, dyn.tstop_frequency_s, dyn.dt_s)
    return with_simulation_check(frequency_summary(df, dyn), check), df, check


def with_simulation_check(summary: pd.DataFrame, check: dict) -> pd.DataFrame:
    """Frequency summary plus the simulation columns of `check`; if the run
    did not converge, every status also says NO_CONVERGENCE."""
    summary = summary.copy()
    if check["simulation"] != OK:
        summary["status"] = summary["status"].map(
            lambda st: NO_CONVERGENCE if st == OK else f"{st},{NO_CONVERGENCE}")
    for c in SIMULATION_COLUMNS:
        summary[c] = check[c]
    return summary
