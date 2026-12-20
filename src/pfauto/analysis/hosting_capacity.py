"""Hosting capacity: how much new generation fits at each bus.

For each candidate bus a temporary static generator (ElmGenstat, cos phi = 1)
is connected and its active power is raised until a violation appears that
was not there in the starting case (voltage, loading, interconnection, or a
load flow that does not converge). The extra power is balanced by the slack
(external grid), as usual in hosting-capacity studies.

The search (`search_capacity`) is pure and tested without PowerFactory: a
coarse scan from 0 to `max_mw` finds the first failing level and a bisection
narrows it down to `step_mw`. It assumes that once a level fails, higher ones
fail too (true for overloads and overvoltages; a voltage that first improves
and then worsens is still caught by the coarse scan).

A violation counts only if it is new: the pair (element, state) is not in
the starting case. Violations that already exist (for example an
undervoltage that the injection relieves or worsens) do not limit the
capacity; the result says that the starting case was not clean.

With N-1 (`n1=True`), the capacity is searched again between 0 and the N
capacity, requiring every contingency to be secure with `lim.n1()` and no new
N-1 violations. The contingencies are prepared once beforehand
(`prepare_contingencies`, which regenerates the study case's ComOutage); the
probe generator is an ElmGenstat, which is not tripped (`N1_CLASSES`).

The probe is created in the grid of the bus and deleted at the end, also from
the recycle bin (`project.delete_for_good`). Nothing else is written and the
scenario is not saved. Use `pfauto hosting-capacity`.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from pfauto.analysis.limits import analyze_load_flow
from pfauto.attributes import get
from pfauto.config import Limits

PROBE_NAME = "pfauto_hosting_capacity_probe"
NOT_CONVERGED = "NOT_CONVERGED"

# Result states of a bus
OK = "OK"                          # capacity found below max_mw
ABOVE_MAX = "ABOVE_MAX"            # no new violation even at max_mw
NONE_FITS = "NONE_FITS"            # fails already at the first step
SKIPPED = "SKIPPED"                # bus not evaluated (out of service, ...)

COLUMNS = ["bus", "kV", "hc_mw", "status", "limited_by",
           "hc_n1_mw", "status_n1", "limited_by_n1", "evaluations"]

# (element, state) of a violation, the key used to tell new from existing ones
Key = tuple[str, str]


@dataclass
class Check:
    """Result of evaluating one injection level."""
    ok: bool
    new: list[str] = field(default_factory=list)   # new violations, as text

    @property
    def worst(self) -> str:
        return self.new[0] if self.new else ""


@dataclass
class Search:
    hc_mw: float                 # largest level found without new violations
    status: str
    limited_by: str = ""         # first new violation at the failing level
    evaluations: int = 0


def search_capacity(check: Callable[[float], Check], max_mw: float, step_mw: float,
                    coarse_steps: int = 10, start_mw: float = 0.0) -> Search:
    """Largest P in [start_mw, max_mw] with `check(P).ok`, to `step_mw`.

    `check(start_mw)` is assumed to be OK (the starting case). Coarse scan
    in `coarse_steps` equal steps, then bisection on the first failing step.
    """
    if max_mw <= start_mw:
        return Search(start_mw, ABOVE_MAX)
    if step_mw <= 0:
        raise ValueError("step_mw must be positive")
    n = 0
    coarse = (max_mw - start_mw) / max(coarse_steps, 1)
    low, high, failing = start_mw, None, None
    level = start_mw
    while level < max_mw - 1e-9:
        level = min(level + coarse, max_mw)
        res = check(level)
        n += 1
        if res.ok:
            low = level
        else:
            high, failing = level, res
            break
    if high is None:
        return Search(low, ABOVE_MAX, evaluations=n)
    while high - low > step_mw + 1e-9:
        mid = (low + high) / 2
        res = check(mid)
        n += 1
        if res.ok:
            low = mid
        else:
            high, failing = mid, res
    status = NONE_FITS if low <= start_mw else OK
    return Search(low, status, failing.worst, n)


# ---------------------------------------------------------------------------
# Comparison with the starting case
# ---------------------------------------------------------------------------

def violation_keys(violations: pd.DataFrame, ignore: str = PROBE_NAME) -> set[Key]:
    """(element, state) of each violation, leaving out the probe itself."""
    if violations.empty:
        return set()
    v = violations[violations["element"] != ignore]
    return set(zip(v["element"].astype(str), v["status"].astype(str)))


def new_violations(violations: pd.DataFrame, base: set[Key],
                   ignore: str = PROBE_NAME) -> list[str]:
    """Violations whose (element, state) is not in `base`, as text, the most
    severe first (non-convergence, islands, overloads, then voltages)."""
    if violations.empty:
        return []
    order = {NOT_CONVERGED: 0, "ISLANDED_LOAD": 1, "OVERLOAD": 2, "HIGH": 3, "LOW": 3}
    v = violations[violations["element"] != ignore].copy()
    v = v[[(str(e), str(s)) not in base for e, s in zip(v["element"], v["status"])]]
    v["_g"] = v["status"].map(order).fillna(9)
    out = []
    for r in v.sort_values("_g").itertuples():
        value = getattr(r, "value", None)
        unit = getattr(r, "unit", None)
        text = f"{r.status} {r.element}"
        if value is not None and not pd.isna(value):
            text += f" {value:.3f}".rstrip("0").rstrip(".")
            if isinstance(unit, str):
                text += f" {unit}"
        out.append(text)
    return out


# ---------------------------------------------------------------------------
# PowerFactory side
# ---------------------------------------------------------------------------

def candidate_buses(app, names: list[str] | None = None,
                    kv_levels: list[float] | None = None, tol_kv_pct: float = 10.0) -> list:
    """Buses to evaluate: by name (error if one is missing) or every busbar
    in service (`iUsage` = 0), optionally only those near `kv_levels`."""
    terms = app.GetCalcRelevantObjects("*.ElmTerm")
    if names:
        by_name = {t.loc_name: t for t in terms}
        missing = [n for n in names if n not in by_name]
        if missing:
            raise KeyError(f"Buses not found: {', '.join(missing)}")
        return [by_name[n] for n in names]
    out = []
    for t in terms:
        if get(t, "outserv", 0) or get(t, "iUsage", 0) != 0:
            continue
        kv = get(t, "uknom")
        if kv_levels and not any(abs(kv - lv) <= lv * tol_kv_pct / 100 for lv in kv_levels):
            continue
        out.append(t)
    return out


@contextmanager
def probe_generator(app, bus, s_mva: float, name: str = PROBE_NAME):
    """Temporary ElmGenstat `name` at `bus` with P = 0 and cos phi = 1;
    deleted at the end (also from the recycle bin) even after an error."""
    from pfauto.project import delete_for_good
    grid = bus.GetParent()
    gen = grid.CreateObject("ElmGenstat", name)
    if gen is None:
        raise RuntimeError(f"Could not create the probe generator in {grid.loc_name}")
    cub = None
    try:
        cub = bus.CreateObject("StaCubic", f"Cub_{name}")
        if cub is None:
            raise RuntimeError(f"Could not create the probe cubicle at {bus.loc_name}")
        gen.bus1 = cub
        gen.sgn = s_mva
        gen.cosn = 1.0
        gen.ngnum = 1
        gen.outserv = 0
        gen.mode_inp = "PQ"
        gen.av_mode = "constq"
        gen.pgini = 0.0
        gen.qgini = 0.0
        yield gen
    finally:
        delete_for_good(app, gen)
        if cub is not None:
            delete_for_good(app, cub)


def lf_check(app, lim: Limits, base: set[Key]) -> Check:
    """Load flow with the current injection; OK if it converges and there are
    no new violations."""
    try:
        res = analyze_load_flow(app, lim)
    except RuntimeError:
        return Check(False, [f"{NOT_CONVERGED} load flow"])
    new = new_violations(res.violations, base)
    return Check(not new, new)


def n1_check(app, lim: Limits, contingencies, base_n1: set[Key]) -> Check:
    """Load flow (N) and every contingency; OK if no new violation in either."""
    from pfauto.analysis.n1 import analyze_n1
    try:
        res = analyze_n1(app, lim, contingencies)
    except RuntimeError:
        return Check(False, [f"{NOT_CONVERGED} load flow"])
    detail = res.detail
    if detail.empty:
        return Check(True)
    detail = detail.assign(element=detail["contingency"] + ": " + detail["element"])
    new = new_violations(detail, base_n1)
    return Check(not new, new)


def n1_keys(app, lim: Limits, contingencies) -> set[Key]:
    """(contingency: element, state) of the N-1 violations of the starting case."""
    from pfauto.analysis.n1 import analyze_n1
    detail = analyze_n1(app, lim, contingencies).detail
    if detail.empty:
        return set()
    return violation_keys(detail.assign(
        element=detail["contingency"] + ": " + detail["element"]))


@dataclass
class HostingCapacityResult:
    table: pd.DataFrame          # one row per bus (COLUMNS)
    base_violations: list[str]   # violations of the starting case (N)
    base_n1_violations: int = 0  # number of N-1 violations of the starting case

    @property
    def clean_start(self) -> bool:
        return not self.base_violations


def hosting_capacity(app, lim: Limits | None = None, buses=None, max_mw: float = 500.0,
                     step_mw: float = 5.0, n1: bool = False, coarse_steps: int = 10,
                     progress: Callable[[str], None] | None = print) -> HostingCapacityResult:
    """Hosting capacity of each bus in `buses` (default: `candidate_buses`)."""
    lim = lim or Limits()
    buses = candidate_buses(app) if buses is None else buses
    try:
        start = analyze_load_flow(app, lim)
    except RuntimeError as exc:
        raise RuntimeError("The starting load flow does not converge") from exc
    base = violation_keys(start.violations)
    base_text = new_violations(start.violations, set())
    deenergized = set(start.deenergized)

    contingencies, base_n1 = (), set()
    if n1:
        from pfauto.calculations.contingencies import prepare_contingencies
        contingencies = prepare_contingencies(app)
        base_n1 = n1_keys(app, lim, contingencies)

    rows = []
    for i, bus in enumerate(buses, 1):
        name, kv = bus.loc_name, get(bus, "uknom")
        row = dict.fromkeys(COLUMNS)
        row.update(bus=name, kV=kv)
        if name in deenergized:
            row.update(status=SKIPPED, limited_by="bus de-energised", evaluations=0)
            rows.append(row)
            continue
        with probe_generator(app, bus, s_mva=max_mw * 1.1) as gen:
            def at(p, checker):
                gen.pgini = p
                return checker()
            found = search_capacity(lambda p: at(p, lambda: lf_check(app, lim, base)),
                                    max_mw, step_mw, coarse_steps)
            row.update(hc_mw=round(found.hc_mw, 3), status=found.status,
                       limited_by=found.limited_by, evaluations=found.evaluations)
            if n1 and found.status == NONE_FITS:
                row.update(hc_n1_mw=0.0, status_n1=NONE_FITS, limited_by_n1=found.limited_by)
            elif n1:
                top = found.hc_mw if found.status != ABOVE_MAX else max_mw
                found_n1 = search_capacity(
                    lambda p: at(p, lambda: n1_check(app, lim, contingencies, base_n1)),
                    top, step_mw, coarse_steps)
                if found_n1.status == ABOVE_MAX and found.status == OK:
                    # Secure up to the N capacity: N is the binding limit.
                    found_n1 = Search(top, OK, found.limited_by, found_n1.evaluations)
                row.update(hc_n1_mw=round(found_n1.hc_mw, 3), status_n1=found_n1.status,
                           limited_by_n1=found_n1.limited_by,
                           evaluations=found.evaluations + found_n1.evaluations)
        rows.append(row)
        if progress:
            extra = f", N-1 {row['hc_n1_mw']} MW" if n1 else ""
            progress(f"  [{i}/{len(buses)}] {name}: {row['hc_mw']} MW ({row['status']}"
                     f"{': ' + row['limited_by'] if row['limited_by'] else ''}){extra}")

    # Leave the starting load flow in memory
    try:
        analyze_load_flow(app, lim)
    except RuntimeError:
        pass
    table = pd.DataFrame(rows, columns=COLUMNS)
    return HostingCapacityResult(table, base_text, len(base_n1))
