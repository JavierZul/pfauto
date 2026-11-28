"""N-1 analysis: each contingency against the N-1 limits.

Criterion (`Limits.n1()`): N-1 voltage ranges per level (by default, those
of the SO GL, see config.Limits), loading <= `loading_max_n1_pct`,
interconnection, and no part of the grid with load may be islanded.
Generator cos phi (LOW_PF) does not count in N-1: after a contingency the
generators may reach their reactive limit (`NOT_COUNTED_IN_N1`).

Islands: buses without voltage that had it in the base case, or left in an
island other than that of the external grid (`b:ipat`). They are classified:

- with in-service load -> ISLANDED_LOAD (violation);
- with generation only -> GENERATOR_DISCONNECTED (not a violation). It is
  the outage of a step-up transformer: equivalent to losing the generator.
  PF leaves that generator in an energised island and solves the main grid
  as if its power were still arriving (checked in PF 2026 SP3), so the
  contingency is recomputed tripping those generators too and judged with
  that result;
- without load or generation -> ignored.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from pfauto.analysis.limits import (HIGH, LOW, LOW_PF, OVERLOAD, LoadFlowResult,
                                    read_lf_results)
from pfauto.attributes import get, terminal_of
from pfauto.calculations.contingencies import PFRunner, elements
from pfauto.calculations.load_flow import run_load_flow
from pfauto.config import Limits

ISLANDED_LOAD = "ISLANDED_LOAD"
GENERATOR_DISCONNECTED = "GENERATOR_DISCONNECTED"
NOT_CONVERGED = "NOT_CONVERGED"

TYPES = {"ElmLne": "line", "ElmSym": "generator", "ElmTr2": "transformer",
         "ElmTr3": "transformer_3w", "ElmGenstat": "generator"}

SUMMARY_COLUMNS = [
    "contingency", "element", "type", "converged", "islanding", "islanded_buses",
    "lost_load_MW", "lost_generation_MW", "u_min_pu", "u_min_bus", "u_max_pu",
    "u_max_bus", "max_loading_pct", "max_loading_element", "interconnection_MW",
    "interconnection_Mvar", "violations", "secure"]
DETAIL_COLUMNS = ["contingency", "element", "type", "value", "unit", "status"]

# LoadFlowResult states that are not a violation in N-1
NOT_COUNTED_IN_N1 = {LOW_PF}

# Severity order to list the insecure contingencies
_SEVERITY = {ISLANDED_LOAD: 0, NOT_CONVERGED: 1, OVERLOAD: 2, LOW: 3, HIGH: 3}

_ATTR_ISLAND = "b:ipat"   # ElmTerm: island index after the calculation
_P_MIN_MW = 1e-6          # a 0 MW load in an island does not count as lost


# ---------------------------------------------------------------------------
# Topology: what is at each bus and which buses are islanded
# ---------------------------------------------------------------------------

def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


def _p(obj) -> float:
    """P of the last calculation [MW]; 0 if there is no result."""
    return get(obj, "m:P:bus1", 0.0) or 0.0


@dataclass
class _Grid:
    """What is connected to each bus in the base case."""
    load_mw: dict            # bus -> in-service load P [MW]
    generators: dict         # bus -> [in-service generator objects]
    p_gen_mw: dict           # generator name -> P in the base case [MW]
    base_isolated: set       # buses already without voltage in the base case


def _read_grid(app, base_isolated) -> _Grid:
    load, gens, p_gen = {}, {}, {}
    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        if _in_service(ld):
            bus = terminal_of(get(ld, "bus1"))
            load[bus] = load.get(bus, 0.0) + _p(ld)
    for cls in ("ElmSym", "ElmGenstat"):
        for g in app.GetCalcRelevantObjects(f"*.{cls}"):
            if _in_service(g):
                gens.setdefault(terminal_of(get(g, "bus1")), []).append(g)
                p_gen[g.loc_name] = _p(g)
    return _Grid(load, gens, p_gen, set(base_isolated))


def _main_island(app):
    """Island index of the external grid (or None if it cannot be read)."""
    for x in app.GetCalcRelevantObjects("*.ElmXnet"):
        if _in_service(x):
            terminal = get(get(x, "bus1"), "cterm")
            island = get(terminal, _ATTR_ISLAND)
            if island is not None:
                return island
    return None


def isolated_buses(app, deenergized) -> set:
    """Buses without voltage or in an island other than the external grid's."""
    isolated = set(deenergized)
    main = _main_island(app)
    if main is None:
        return isolated
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        if _in_service(t):
            island = get(t, _ATTR_ISLAND)
            if island is not None and island != main:
                isolated.add(t.loc_name)
    return isolated


def _branches_at(app, buses) -> set:
    """Names of lines and transformers with an end in `buses`."""
    sides = {"ElmLne": ("bus1", "bus2"), "ElmTr2": ("bushv", "buslv"),
             "ElmTr3": ("bushv", "busmv", "buslv")}
    names = set()
    for cls, ends in sides.items():
        for r in app.GetCalcRelevantObjects(f"*.{cls}"):
            if any(terminal_of(get(r, side)) in buses for side in ends):
                names.add(r.loc_name)
    return names


# ---------------------------------------------------------------------------
# Result
# ---------------------------------------------------------------------------

@dataclass
class N1Result:
    summary: pd.DataFrame    # one row per contingency (SUMMARY_COLUMNS)
    detail: pd.DataFrame     # violations in long format (DETAIL_COLUMNS)

    @property
    def secure(self) -> bool:
        """True if every contingency is secure."""
        return bool(self.summary["secure"].all())

    @property
    def insecure(self) -> pd.DataFrame:
        """Insecure contingencies, from most to least severe: islands with
        load, non-convergence, overload, voltage; within each group by
        maximum loading."""
        bad = self.summary[~self.summary["secure"].astype(bool)].copy()
        if bad.empty:
            return bad
        severity = (self.detail.assign(g=self.detail["status"].map(_SEVERITY).fillna(4))
                    .groupby("contingency")["g"].min())
        bad["_g"] = bad["contingency"].map(severity).fillna(4)
        bad["_c"] = bad["max_loading_pct"].fillna(0)
        return (bad.sort_values(["_g", "_c"], ascending=[True, False])
                .drop(columns=["_g", "_c"]).reset_index(drop=True))


def _row(name, elms, **values) -> dict:
    row = dict.fromkeys(SUMMARY_COLUMNS)
    row.update(contingency=name,
               element=", ".join(e.loc_name for e in elms),
               type=", ".join(sorted({TYPES.get(e.GetClassName(), e.GetClassName())
                                      for e in elms})),
               converged=True, islanding="", islanded_buses="",
               lost_load_MW=0.0, lost_generation_MW=0.0, violations=0, secure=True)
    row.update(values)
    return row


def _fill_from_lf(row: dict, res: LoadFlowResult) -> None:
    if not res.buses.empty:
        bmin, bmax = res.buses.iloc[0], res.buses.iloc[-1]
        row.update(u_min_pu=round(bmin["u_pu"], 4), u_min_bus=bmin["bus"],
                   u_max_pu=round(bmax["u_pu"], 4), u_max_bus=bmax["bus"])
    if not res.branches.empty:
        worst = res.branches.iloc[0]
        row.update(max_loading_pct=round(worst["loading_pct"], 1),
                   max_loading_element=worst["element"])
    if not res.interconnections.empty:
        x = res.interconnections.iloc[0]
        row.update(interconnection_MW=round(x["P_MW"], 1),
                   interconnection_Mvar=round(x["Q_Mvar"], 1))


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def _not_converged(name, elms, **values) -> tuple[dict, list[dict]]:
    return (_row(name, elms, converged=False, secure=False, violations=1, **values),
            [{"contingency": name, "element": name, "type": "contingency",
              "value": None, "unit": None, "status": NOT_CONVERGED}])


def _evaluate(app, lim_n1, cnt, grid: _Grid, runner) -> tuple[dict, list[dict]]:
    """Compute and judge one contingency. Returns (summary row, violations)."""
    elms = elements(cnt)
    name = cnt.loc_name
    tripped = {e.loc_name for e in elms}
    lost_gen = sum(grid.p_gen_mw.get(n, 0.0) for n in tripped)

    try:
        runner.contingency(cnt)
    except RuntimeError:
        return _not_converged(name, elms, lost_generation_MW=round(lost_gen, 1))

    res = read_lf_results(app, lim_n1, exclude_branches=tripped)
    isolated = isolated_buses(app, res.deenergized) - grid.base_isolated
    with_load = sorted(b for b in isolated if grid.load_mw.get(b, 0.0) > _P_MIN_MW)
    gens_in_islands = [g for b in sorted(isolated) for g in grid.generators.get(b, [])]
    island_gens = [g for g in gens_in_islands if g.loc_name not in tripped]
    lost_load = sum(grid.load_mw[b] for b in with_load)
    lost_gen += sum(grid.p_gen_mw.get(g.loc_name, 0.0) for g in island_gens)

    islanding = ""
    if with_load:
        islanding = ISLANDED_LOAD
    elif gens_in_islands:
        islanding = GENERATOR_DISCONNECTED
    if not with_load and island_gens:
        try:
            runner.elements(elms + island_gens)
        except RuntimeError:
            return _not_converged(name, elms, islanding=islanding,
                                  islanded_buses="; ".join(sorted(isolated)),
                                  lost_generation_MW=round(lost_gen, 1))
        tripped |= {g.loc_name for g in island_gens}

    exclude = tripped | _branches_at(app, isolated)
    res = read_lf_results(app, lim_n1, exclude_branches=exclude)

    detail = [{"contingency": name, "element": b, "type": "bus",
               "value": round(grid.load_mw[b], 1), "unit": "MW", "status": ISLANDED_LOAD}
              for b in with_load]
    detail += [dict(contingency=name, **v) for v in res.violations.to_dict("records")
               if v["status"] not in NOT_COUNTED_IN_N1]

    row = _row(name, elms, islanding=islanding,
               islanded_buses="; ".join(sorted(isolated)),
               lost_load_MW=round(lost_load, 1),
               lost_generation_MW=round(lost_gen, 1),
               violations=len(detail), secure=not detail)
    _fill_from_lf(row, res)
    return row, detail


def analyze_n1(app, lim: Limits | None = None, contingencies=(),
               runner=None) -> N1Result:
    """Compute each contingency and compare it with `lim.n1()`.

    `contingencies`: ComOutage (calculations.contingencies.prepare_contingencies).
    `runner`: runs the contingencies; by default PFRunner(app). The tests pass
    a fake one.

    At the end (even after an error) the auxiliary contingency is deleted and
    the base case is recomputed, to leave its result in memory.
    """
    lim_n1 = (lim or Limits()).n1()
    runner = runner or PFRunner(app)

    run_load_flow(app)
    base = read_lf_results(app, lim_n1)
    grid = _read_grid(app, isolated_buses(app, base.deenergized))

    rows, detail = [], []
    try:
        for cnt in contingencies:
            row, viol = _evaluate(app, lim_n1, cnt, grid, runner)
            rows.append(row)
            detail.extend(viol)
    finally:
        runner.cleanup()
        run_load_flow(app)

    return N1Result(summary=pd.DataFrame(rows, columns=SUMMARY_COLUMNS),
                    detail=pd.DataFrame(detail, columns=DETAIL_COLUMNS))
