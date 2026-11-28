"""Automatic pruning: which elements can be removed without violations.

It automates a check that is usually done by hand ("removing any of the
condensers causes violations"):

- `try_one_by_one`: removes each candidate on its own (outserv = 1),
  evaluates the criterion and puts it back. Answers "which one is redundant
  if I remove only one".
- `greedy_prune`: removes the candidates in the given order and keeps out
  those that can be removed, accumulating. Answers "how many do I keep". The
  result depends on the order.

A criterion is any function `app -> Evaluation`; two are provided:
`lf_criterion` (load flow within limits) and `n1_criterion` (also N-1
secure). That way it can be tested without PowerFactory.

The changes are made with `models.temporary.temporary_changes`: at the end
the model is left as it was (except `greedy_prune(..., apply=True)`). Still,
use a copy of the project. outserv belongs to the scenario: if applied, save
the scenario (project.save_active_scenario).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from pfauto.analysis.limits import HIGH, LOW, OVERLOAD, analyze_load_flow
from pfauto.attributes import get
from pfauto.calculations.load_flow import run_load_flow
from pfauto.config import Limits
from pfauto.models.temporary import temporary_changes

NOT_CONVERGED = "NOT_CONVERGED"
VIOLATION_COLUMNS = ["element", "type", "value", "unit", "status"]
CANDIDATE_CLASSES = ("ElmSym", "ElmGenstat", "ElmLne", "ElmTr2", "ElmSvs", "ElmShnt")
# Severity order to pick the "worst" violation of an evaluation
_SEVERITY = {NOT_CONVERGED: 0, "ISLANDED_LOAD": 1, OVERLOAD: 2, LOW: 3, HIGH: 3,
             "OVER_Q": 4, "OVER_P": 4}


@dataclass
class Evaluation:
    ok: bool
    violations: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=VIOLATION_COLUMNS))

    @property
    def worst(self) -> str:
        """The most severe violation, as text ('' if there is none)."""
        if self.violations.empty:
            return ""
        v = self.violations.assign(_g=self.violations["status"].map(_SEVERITY).fillna(9))
        f = v.sort_values("_g").iloc[0]
        value = "" if pd.isna(f["value"]) else f" {f['value']:.3f}".rstrip("0").rstrip(".")
        unit = f" {f['unit']}" if isinstance(f["unit"], str) else ""
        return f"{f['status']} {f['element']}{value}{unit}"


Criterion = Callable[[object], Evaluation]


def _not_converged(name: str) -> Evaluation:
    return Evaluation(False, pd.DataFrame([{"element": name, "type": "load flow",
                                            "value": None, "unit": None,
                                            "status": NOT_CONVERGED}]))


# ---------------------------------------------------------------------------
# Criteria
# ---------------------------------------------------------------------------

def lf_criterion(lim: Limits | None = None) -> Criterion:
    """Load flow that converges and has no `LoadFlowResult` violations with `lim`."""
    lim = lim or Limits()

    def evaluate(app) -> Evaluation:
        try:
            res = analyze_load_flow(app, lim)
        except RuntimeError:
            return _not_converged("base case")
        return Evaluation(res.ok, res.violations)
    return evaluate


def n1_criterion(lim: Limits | None = None, classes=None) -> Criterion:
    """Base case within `lim` and N-1 secure (with `lim.n1()`).

    The contingencies are regenerated on every evaluation
    (`prepare_contingencies`, which deletes the study case's ComOutage and
    only creates those of in-service elements): that way a removed element
    is not tripped. Slow: a full N-1 per candidate.
    """
    from pfauto.analysis.n1 import analyze_n1
    from pfauto.calculations.contingencies import N1_CLASSES, prepare_contingencies
    lim = lim or Limits()
    base = lf_criterion(lim)
    classes = classes or N1_CLASSES

    def evaluate(app) -> Evaluation:
        ev = base(app)
        if not ev.ok:
            return ev
        res = analyze_n1(app, lim, prepare_contingencies(app, classes))
        viol = res.detail
        if not viol.empty:
            viol = viol.assign(element=viol["contingency"] + ": " + viol["element"])
        return Evaluation(res.secure, viol.reindex(columns=VIOLATION_COLUMNS))
    return evaluate


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------

def find_candidates(app, names: list[str], classes=CANDIDATE_CLASSES) -> list:
    """Objects by name in the given classes. Error if one is missing or repeated."""
    by_name: dict[str, list] = {}
    for cls in classes:
        for obj in app.GetCalcRelevantObjects(f"*.{cls}"):
            by_name.setdefault(obj.loc_name, []).append(obj)
    missing = [n for n in names if n not in by_name]
    if missing:
        raise KeyError(f"Not found: {', '.join(missing)}")
    repeated = [n for n in names if len(by_name[n]) > 1]
    if repeated:
        raise KeyError(f"Name repeated in several classes: {', '.join(repeated)}")
    return [by_name[n][0] for n in names]


def synchronous_condensers(app, p_max_mw: float = 1.0) -> list:
    """In-service ElmSym with a P setpoint ~ 0 (`pgini`; PF stores 0 as 1e-10)."""
    return [g for g in app.GetCalcRelevantObjects("*.ElmSym")
            if not get(g, "outserv", 0) and abs(get(g, "pgini", 0.0) or 0.0) < p_max_mw]


# ---------------------------------------------------------------------------
# Pruning
# ---------------------------------------------------------------------------

def _row(obj, ev: Evaluation, **extra) -> dict:
    return {"element": obj.loc_name, "class": obj.GetClassName(), "removable": ev.ok,
            "violations": len(ev.violations), "worst_violation": ev.worst, **extra}


def _recompute_base(app) -> None:
    try:
        run_load_flow(app)
    except RuntimeError:
        pass


def try_one_by_one(app, candidates: list, criterion: Criterion,
                   progress=print) -> tuple[Evaluation, pd.DataFrame]:
    """Remove each candidate on its own and evaluate. Returns (evaluation of
    the starting case, table with one row per candidate). Candidates already
    out of service are marked as such and not tested."""
    initial = criterion(app)
    rows = []
    try:
        for obj in candidates:
            if get(obj, "outserv", 0):
                rows.append({"element": obj.loc_name, "class": obj.GetClassName(),
                             "removable": None, "violations": None,
                             "worst_violation": "already out of service"})
                continue
            with temporary_changes() as t:
                t.set("pruning", obj, "outserv", 1)
                ev = criterion(app)
            rows.append(_row(obj, ev))
            if progress:
                progress(f"  without {obj.loc_name}: {'removable' if ev.ok else ev.worst}")
    finally:
        _recompute_base(app)
    return initial, pd.DataFrame(rows)


def greedy_prune(app, candidates: list, criterion: Criterion, apply: bool = False,
                 progress=print) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Remove the candidates in order; keep out each one whose removal (added
    to the previous ones) meets the criterion. Returns (steps, change log
    with the previous values).

    With `apply=False` (default) everything goes back to its state at the
    end. With `apply=True` the removed ones stay out of service: save the
    scenario and the log (output/) afterwards.
    """
    steps = []
    try:
        with temporary_changes() as t:
            for obj in candidates:
                if get(obj, "outserv", 0):
                    continue
                t.set("pruning", obj, "outserv", 1)
                ev = criterion(app)
                if not ev.ok:                     # not possible: put it back
                    t.undo_last()
                steps.append(_row(obj, ev, removed=ev.ok, removed_so_far=len(t.rows)))
                if progress:
                    progress(f"  {obj.loc_name}: "
                             f"{'removed' if ev.ok else 'kept (' + ev.worst + ')'}")
            log = t.table()
            if apply:
                t.keep()
    finally:
        _recompute_base(app)
    return pd.DataFrame(steps), log
