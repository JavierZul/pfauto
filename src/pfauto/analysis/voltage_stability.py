"""Voltage stability: PV curves (loadability) and QV curves (reactive margin).

PV curve (`pv_curve`)
    Every selected load (`ElmLod` in service, optionally filtered by name) is
    scaled by a loading factor lambda (P and Q together, so cos phi is kept),
    starting at 1.0 (the case as it is). The extra demand is taken by the
    slack (`dispatch="slack"`) or shared among the generators in service in
    proportion to their P setpoint (`dispatch="proportional"`; the slack
    still covers losses and whatever the generators cannot give with the
    `ComLdf` P limits). Lambda is raised in steps until the load flow no
    longer converges; a bisection then narrows the last step down to
    `tolerance`. The last converged lambda is the "nose" of the curve:
    the maximum loadability. With a Newton-Raphson load flow the true nose is
    approached from below (the load flow tends to fail slightly before it),
    so the result is on the safe side.

    The margin is reported twice: up to the nose (voltage collapse) and up to
    the first new violation against [limits] (a voltage out of its band, an
    overload...), which is usually what limits operation.

QV curve (`qv_curve`)
    At one bus a temporary static generator with P = 0 and a very large
    reactive range (`PROBE_MVA`) controls the voltage (`av_mode = constv`).
    Its voltage setpoint is swept from the operating voltage down to `v_min`
    and up to `v_max`; at each point the Q that the probe has to inject is
    read. Where the curve has its minimum is the limit of voltage stability
    at that bus. The reactive margin is minus that minimum: the Mvar of
    reactive load the bus can still take. A negative margin (the minimum is
    above zero) means the bus is short of reactive power already.
    Do not use it at a bus where another element controls the voltage (a
    generator or SVS in `constv`): two controllers of the same voltage fight.

The pure parts (`trace_pv`, `pv_summary`, `qv_summary`, `sweep_values`) are
tested without PowerFactory. The PowerFactory parts write to the model only
temporarily: loads and generator setpoints are restored by writing the old
values back (`models.temporary`), the probe is deleted also from the recycle
bin, and the scenario is not saved. Use `pfauto pv-curve` / `pfauto qv-curve`.
"""

from __future__ import annotations

import fnmatch
import math
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from pfauto.analysis.hosting_capacity import new_violations, violation_keys
from pfauto.analysis.limits import analyze_load_flow
from pfauto.attributes import get
from pfauto.config import Limits

QV_PROBE_NAME = "pfauto_qv_probe"
PROBE_MVA = 10000.0      # rated power of the QV probe: reactive range +-PROBE_MVA

# Attributes verified in PowerFactory 2026 SP3 (docs/verified_attributes.md)
ATTR_Q = "m:Q:bus1"      # ElmGenstat: Q delivered to the grid [Mvar]
ATTR_U = "m:u"           # ElmTerm: voltage [pu]

# States of a PV curve
NOSE = "NOSE"                        # nose found below max_factor
ABOVE_MAX = "ABOVE_MAX"              # still converging at max_factor
BASE_NOT_CONVERGED = "BASE_NOT_CONVERGED"

# States of a QV curve
STABLE = "STABLE"                    # minimum found below zero: positive margin
NO_MARGIN = "NO_MARGIN"              # minimum above zero: negative margin
BOTTOM_NOT_REACHED = "BOTTOM_NOT_REACHED"   # Q still falling at the lowest V reached
NOT_CONVERGED = "NOT_CONVERGED"      # no point converged

DISPATCH = ("slack", "proportional")


# ---------------------------------------------------------------------------
# PV curve: search (pure)
# ---------------------------------------------------------------------------

@dataclass
class PvTrace:
    points: list[tuple[float, object]]   # (lambda, result of solve) of the converged points
    lambda_max: float                    # last converged lambda (nan if none)
    status: str
    evaluations: int = 0


def trace_pv(solve: Callable[[float], object | None], step: float = 0.05,
             max_factor: float = 3.0, tolerance: float = 0.005) -> PvTrace:
    """Converged points of the PV curve from lambda = 1 to the nose.

    `solve(lam)` returns the result at that loading factor, or None if the
    load flow does not converge. Steps of `step` up to `max_factor`; at the
    first failure, bisection between the last converged lambda and the
    failing one until they are `tolerance` apart. The points are sorted by
    lambda.
    """
    if step <= 0 or tolerance <= 0:
        raise ValueError("step and tolerance must be positive")
    n = 1
    first = solve(1.0)
    if first is None:
        return PvTrace([], math.nan, BASE_NOT_CONVERGED, n)
    points = [(1.0, first)]
    low, high = 1.0, None
    while low < max_factor - 1e-9:
        lam = round(min(low + step, max_factor), 9)
        res = solve(lam)
        n += 1
        if res is None:
            high = lam
            break
        points.append((lam, res))
        low = lam
    if high is None:
        return PvTrace(points, low, ABOVE_MAX, n)
    while high - low > tolerance + 1e-9:
        mid = (low + high) / 2
        res = solve(mid)
        n += 1
        if res is None:
            high = mid
        else:
            points.append((mid, res))
            low = mid
    points.sort(key=lambda p: p[0])
    return PvTrace(points, low, NOSE, n)


@dataclass
class PvSummary:
    status: str
    lambda_max: float             # maximum loadability factor (nose)
    p0_mw: float                  # scaled demand at lambda = 1
    p_max_mw: float               # scaled demand at the nose
    margin_mw: float              # p_max - p0
    margin_pct: float             # (lambda_max - 1) * 100
    lambda_limits: float          # last lambda without new violations
    margin_limits_mw: float
    limited_by: str               # first new violation after lambda_limits
    weakest_bus: str              # lowest voltage at the nose
    u_weakest_pu: float


def pv_summary(table: pd.DataFrame, status: str, bus_columns: list[str]) -> PvSummary:
    """Summary of a PV table (`pv_table`): columns `lambda`, `load_MW`,
    `new_violations` (list of text) and one voltage column per bus."""
    if table.empty:
        nan = math.nan
        return PvSummary(status, nan, nan, nan, nan, nan, nan, nan, "", "", nan)
    t = table.sort_values("lambda").reset_index(drop=True)
    p0 = float(t["load_MW"].iloc[0])
    last = t.iloc[-1]
    lam_max = float(last["lambda"])
    clean = t["new_violations"].map(len) == 0
    if clean.all():
        lam_lim, limited_by = lam_max, ("" if status == ABOVE_MAX else "voltage collapse")
        p_lim = float(last["load_MW"])
    elif not clean.iloc[0]:
        lam_lim, p_lim, limited_by = 1.0, p0, t["new_violations"].iloc[0][0]
    else:
        first_bad = int((~clean).idxmax())
        lam_lim = float(t["lambda"].iloc[first_bad - 1])
        p_lim = float(t["load_MW"].iloc[first_bad - 1])
        limited_by = t["new_violations"].iloc[first_bad][0]
    voltages = last[bus_columns].astype(float) if bus_columns else pd.Series(dtype=float)
    voltages = voltages.dropna()
    weakest = str(voltages.idxmin()) if not voltages.empty else ""
    return PvSummary(
        status=status, lambda_max=lam_max, p0_mw=p0, p_max_mw=float(last["load_MW"]),
        margin_mw=float(last["load_MW"]) - p0, margin_pct=(lam_max - 1.0) * 100.0,
        lambda_limits=lam_lim, margin_limits_mw=p_lim - p0, limited_by=limited_by,
        weakest_bus=weakest,
        u_weakest_pu=float(voltages.min()) if not voltages.empty else math.nan)


def weakest_buses(table: pd.DataFrame, bus_columns: list[str], n: int = 5) -> list[str]:
    """The `n` buses whose voltage falls most from the first to the last point."""
    if table.empty or not bus_columns:
        return []
    t = table.sort_values("lambda")
    drop = (t[bus_columns].iloc[0] - t[bus_columns].iloc[-1]).astype(float).dropna()
    return list(drop.sort_values(ascending=False).index[:n])


# ---------------------------------------------------------------------------
# QV curve: sweep and summary (pure)
# ---------------------------------------------------------------------------

def sweep_values(start: float, stop: float, step: float) -> list[float]:
    """Values from `start` to `stop` (included) in steps of |step|, rounded
    to 6 decimals; empty if start == stop."""
    if step <= 0:
        raise ValueError("step must be positive")
    if math.isclose(start, stop):
        return []
    sign = 1 if stop > start else -1
    n = int(math.floor(abs(stop - start) / step + 1e-9))
    values = [round(start + sign * step * k, 6) for k in range(1, n + 1)]
    if not values or not math.isclose(values[-1], stop, abs_tol=1e-9):
        values.append(round(stop, 6))
    return values


@dataclass
class QvSummary:
    status: str
    q_margin_mvar: float    # -min(Q injected by the probe)
    v_at_min_pu: float      # voltage setpoint at the minimum of the curve
    v0_pu: float            # operating voltage (Q of the probe = 0)
    v_lowest_pu: float      # lowest voltage that converged


def qv_summary(curve: pd.DataFrame, v0_pu: float) -> QvSummary:
    """Summary of a QV curve: columns `v_pu` (setpoint), `q_mvar` (Q injected
    by the probe) and `converged`."""
    ok = curve[curve["converged"]] if not curve.empty else curve
    if ok.empty:
        nan = math.nan
        return QvSummary(NOT_CONVERGED, nan, nan, v0_pu, nan)
    ok = ok.sort_values("v_pu")
    i_min = ok["q_mvar"].astype(float).idxmin()
    q_min, v_min = float(ok.loc[i_min, "q_mvar"]), float(ok.loc[i_min, "v_pu"])
    v_lowest = float(ok["v_pu"].iloc[0])
    if q_min > 0:
        status = NO_MARGIN
    elif math.isclose(v_min, v_lowest) and len(ok) > 1:
        status = BOTTOM_NOT_REACHED
    else:
        status = STABLE
    return QvSummary(status, -q_min, v_min, v0_pu, v_lowest)


# ---------------------------------------------------------------------------
# PowerFactory side
# ---------------------------------------------------------------------------

def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


def select_loads(app, patterns: list[str] | None = None) -> list:
    """Loads in service whose name matches one of `patterns` (fnmatch, e.g.
    "Ind*"); all of them if `patterns` is empty. Error if none matches."""
    loads = [ld for ld in app.GetCalcRelevantObjects("*.ElmLod") if _in_service(ld)]
    if patterns:
        loads = [ld for ld in loads
                 if any(fnmatch.fnmatchcase(ld.loc_name, p) for p in patterns)]
    if not loads:
        raise ValueError("No load in service matches " + (", ".join(patterns or []) or "*"))
    return loads


def dispatchable_generators(app) -> list:
    """ElmSym and ElmGenstat in service with a positive P setpoint."""
    gens = []
    for cls in ("ElmSym", "ElmGenstat"):
        for g in app.GetCalcRelevantObjects(f"*.{cls}"):
            if _in_service(g) and (get(g, "pgini", 0) or 0) > 1e-6:
                gens.append(g)
    return gens


class LoadScaler:
    """Sets the loading factor lambda on the loads (and generators), through
    a `TemporaryChanges` so that everything is restored afterwards.

    Loads with `mode_inp = "PC"` get only `plini` (PF recomputes `qlini` from
    cos phi); the rest get `plini` and `qlini`.
    """

    def __init__(self, changes, loads, generators=()):
        self.changes = changes
        self.loads = [(ld, float(get(ld, "plini", 0) or 0), float(get(ld, "qlini", 0) or 0),
                       get(ld, "mode_inp") == "PC") for ld in loads]
        self.p0_mw = sum(p for _, p, _, _ in self.loads)
        self.generators = [(g, float(get(g, "pgini", 0) or 0)) for g in generators]
        self.gen0_mw = sum(p for _, p in self.generators)

    def set(self, lam: float) -> None:
        for ld, p, q, pc in self.loads:
            self.changes.set("pv-curve", ld, "plini", p * lam)
            if not pc:
                self.changes.set("pv-curve", ld, "qlini", q * lam)
        if self.generators and self.gen0_mw > 0:
            factor = 1.0 + (lam - 1.0) * self.p0_mw / self.gen0_mw
            for g, p in self.generators:
                self.changes.set("pv-curve", g, "pgini", p * factor)


def _bus_voltages(app, buses) -> dict[str, float]:
    out = {}
    for b in buses:
        u = get(b, ATTR_U)
        energized = get(b, "ciEnergized", 1)
        out[b.loc_name] = float(u) if u is not None and energized and u > 0 else math.nan
    return out


def _slack_mw(app) -> float:
    total = 0.0
    for x in app.GetCalcRelevantObjects("*.ElmXnet"):
        if _in_service(x):
            total += float(get(x, "m:P:bus1", 0) or 0)
    return total


@dataclass
class PvResult:
    table: pd.DataFrame          # one row per converged point (lambda order)
    summary: PvSummary
    bus_columns: list[str]
    base_violations: list[str] = field(default_factory=list)
    loads: int = 0
    generators: int = 0


def pv_curve(app, lim: Limits | None = None, load_patterns: list[str] | None = None,
             buses=None, dispatch: str = "slack", step: float = 0.05,
             max_factor: float = 3.0, tolerance: float = 0.005,
             progress: Callable[[str], None] | None = print) -> PvResult:
    """PV curve of the active study case and scenario (see the module doc)."""
    from pfauto.analysis.hosting_capacity import candidate_buses
    from pfauto.models.temporary import temporary_changes
    if dispatch not in DISPATCH:
        raise ValueError(f"dispatch must be one of {DISPATCH}")
    lim = lim or Limits()
    buses = candidate_buses(app) if buses is None else buses
    loads = select_loads(app, load_patterns)
    try:
        start = analyze_load_flow(app, lim)
    except RuntimeError as exc:
        raise RuntimeError("The starting load flow does not converge") from exc
    base = violation_keys(start.violations)
    base_text = new_violations(start.violations, set())
    gens = dispatchable_generators(app) if dispatch == "proportional" else []
    names = [b.loc_name for b in buses]

    with temporary_changes(first_only=True) as changes:
        scaler = LoadScaler(changes, loads, gens)
        state = {"failed": False, "last_ok": 1.0}

        def solve(lam):
            # After a failed load flow PF may start from a meaningless state:
            # solve the last good point again before trying a new one.
            if state["failed"]:
                scaler.set(state["last_ok"])
                try:
                    analyze_load_flow(app, lim)
                except RuntimeError:
                    pass
            scaler.set(lam)
            try:
                res = analyze_load_flow(app, lim)
            except RuntimeError:
                state["failed"] = True
                if progress:
                    progress(f"  lambda {lam:.4f}: no convergence")
                return None
            state["failed"], state["last_ok"] = False, lam
            row = {"lambda": lam, "load_MW": scaler.p0_mw * lam, "slack_MW": _slack_mw(app),
                   "new_violations": new_violations(res.violations, base)}
            row.update(_bus_voltages(app, buses))
            if progress:
                volt = {k: v for k, v in row.items() if k in names and not math.isnan(v)}
                low = min(volt, key=volt.get) if volt else ""
                progress(f"  lambda {lam:.4f}: {row['load_MW']:.1f} MW"
                         + (f", lowest U {volt[low]:.3f} pu at {low}" if low else "")
                         + (f", {len(row['new_violations'])} new violations"
                            if row["new_violations"] else ""))
            return row

        trace = trace_pv(solve, step, max_factor, tolerance)
    # Leave the starting load flow in memory
    try:
        analyze_load_flow(app, lim)
    except RuntimeError:
        pass

    columns = ["lambda", "load_MW", "slack_MW", "new_violations"] + names
    table = pd.DataFrame([r for _, r in trace.points], columns=columns)
    summary = pv_summary(table, trace.status, names)
    return PvResult(table, summary, names, base_text, len(loads), len(gens))


def find_bus(app, name: str):
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        if t.loc_name == name:
            return t
    raise KeyError(f"Bus not found: {name}")


@dataclass
class QvResult:
    bus: str
    curve: pd.DataFrame          # v_pu, u_pu, q_mvar, converged (sorted by v_pu)
    summary: QvSummary


def qv_curve(app, bus, v_min: float = 0.6, v_max: float = 1.2, v_step: float = 0.01,
             lim: Limits | None = None, max_failures: int = 2,
             progress: Callable[[str], None] | None = print) -> QvResult:
    """QV curve at `bus` (an ElmTerm) of the active study case and scenario."""
    from pfauto.analysis.hosting_capacity import probe_generator
    lim = lim or Limits()
    try:
        analyze_load_flow(app, lim)
    except RuntimeError as exc:
        raise RuntimeError("The starting load flow does not converge") from exc
    v0 = float(get(bus, ATTR_U))
    rows = []
    with probe_generator(app, bus, s_mva=PROBE_MVA, name=QV_PROBE_NAME) as gen:
        gen.SetAttribute("q_min", -1.0)       # pu of sgn = PROBE_MVA
        gen.SetAttribute("q_max", 1.0)
        gen.SetAttribute("usetp", round(v0, 6))
        gen.SetAttribute("av_mode", "constv")

        def solve(v):
            gen.SetAttribute("usetp", v)
            try:
                analyze_load_flow(app, lim)
            except RuntimeError:
                return None
            return float(get(gen, ATTR_Q)), float(get(bus, ATTR_U))

        for values in (sweep_values(v0, v_min, v_step), sweep_values(v0, v_max, v_step)):
            last_ok, failures = v0, 0
            first = solve(v0)           # start every direction from the operating point
            if first is not None:
                rows.append({"v_pu": v0, "u_pu": first[1], "q_mvar": first[0],
                             "converged": True})
            for v in values:
                res = solve(v)
                if res is None:
                    rows.append({"v_pu": v, "u_pu": math.nan, "q_mvar": math.nan,
                                 "converged": False})
                    failures += 1
                    if failures >= max_failures:
                        break
                    solve(last_ok)      # back to a good starting point
                    continue
                failures, last_ok = 0, v
                rows.append({"v_pu": v, "u_pu": res[1], "q_mvar": res[0], "converged": True})
    try:
        analyze_load_flow(app, lim)
    except RuntimeError:
        pass
    curve = (pd.DataFrame(rows, columns=["v_pu", "u_pu", "q_mvar", "converged"])
             .drop_duplicates("v_pu").sort_values("v_pu").reset_index(drop=True))
    summary = qv_summary(curve, v0)
    if progress:
        progress(f"  {bus.loc_name}: U0 {v0:.3f} pu, {int(curve['converged'].sum())} points, "
                 f"margin {summary.q_margin_mvar:.1f} Mvar at {summary.v_at_min_pu:.3f} pu "
                 f"({summary.status})")
    return QvResult(bus.loc_name, curve, summary)
