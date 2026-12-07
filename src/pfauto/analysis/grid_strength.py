"""Grid strength at the connection points of renewable plants (SCR).

The short-circuit ratio of a connection point is

    SCR = Sk'' at the bus / rated active power of the RES connected there

A low SCR (a "weak grid") means voltage that moves a lot with the plant's
output and converter control problems; below about 3 is usually called weak.

- RES = in-service `ElmGenstat`, grouped by the bus they connect to; rated P
  = `sgn` · `cosn` · `ngnum`.
- Sk'' comes from two three-phase IEC 60909 runs: maximum currents
  (`SCR_max`) and minimum currents (`SCR_min`, the weakest grid; the state is
  judged on it).
- The plants' own contribution is left out, as usual for the SCR: in IEC
  60909 an `ElmGenstat` only adds the current entered in `Ikss3PF` /
  `Ikss1PF` / `Ikss2PF` (verified 2026-12-07), so those are set to 0 during
  the calculation (`temporary_changes`, restored afterwards; the minimum run
  ignores them anyway). Nothing is saved.

The connection point is the bus of the generator. If a plant connects
through its own step-up transformer, the HV bus is a better point: pass it
with `buses=` (its SCR then uses the RES behind it only if they are at that
bus; group them by hand in that case).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.calculations.short_circuit import run_short_circuit, shc_options
from pfauto.models.temporary import temporary_changes

OK = "OK"
WEAK = "WEAK"
CONTRIBUTION_ATTRS = ("Ikss3PF", "Ikss1PF", "Ikss2PF")
COLUMNS = ["bus", "kV", "generators", "P_rated_MW", "Skss_max_MVA", "Skss_min_MVA",
           "SCR_max", "SCR_min", "status"]


@dataclass
class ResPoint:
    bus: str
    kv: float | None
    generators: list[str]
    p_rated_mw: float


def rated_p(gen) -> float:
    """Rated active power of an ElmGenstat in MW: sgn · cosn · ngnum."""
    return float(get(gen, "sgn", 0.0) or 0.0) * float(get(gen, "cosn", 1.0) or 1.0) \
        * float(get(gen, "ngnum", 1) or 1)


def res_points(app) -> list[ResPoint]:
    """In-service ElmGenstat grouped by their bus, largest first."""
    by_bus: dict[str, list] = defaultdict(list)
    kv: dict[str, float | None] = {}
    for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
        if get(g, "outserv", 0):
            continue
        cub = get(g, "bus1")
        term = get(cub, "cterm")
        name = terminal_of(cub)
        if not name:
            continue
        by_bus[name].append(g)
        kv[name] = get(term, "uknom")
    points = [ResPoint(b, kv[b], sorted(g.loc_name for g in gens),
                       round(sum(rated_p(g) for g in gens), 3))
              for b, gens in by_bus.items()]
    return sorted(points, key=lambda p: -p.p_rated_mw)


def has_contributions(app) -> bool:
    """True if some in-service ElmGenstat has a short-circuit contribution
    entered (then the calculation writes 0 to it temporarily)."""
    return any(get(g, a) for g in app.GetCalcRelevantObjects("*.ElmGenstat")
               if not get(g, "outserv", 0) for a in CONTRIBUTION_ATTRS)


def scr_status(scr: float | None, scr_min: float) -> str:
    return WEAK if scr is not None and scr < scr_min else OK


def scr_table(points: list[ResPoint], sk_max: dict, sk_min: dict,
              scr_min: float = 3.0) -> pd.DataFrame:
    """Table of SCRs from Sk'' per bus (MVA) of the max and min runs (pure)."""
    rows = []
    for p in points:
        smax, smin = sk_max.get(p.bus), sk_min.get(p.bus)

        def ratio(s):
            return None if s is None or not p.p_rated_mw else round(s / p.p_rated_mw, 2)
        rows.append({"bus": p.bus, "kV": p.kv, "generators": ", ".join(p.generators),
                     "P_rated_MW": p.p_rated_mw, "Skss_max_MVA": smax,
                     "Skss_min_MVA": smin, "SCR_max": ratio(smax), "SCR_min": ratio(smin),
                     "status": scr_status(ratio(smin), scr_min)})
    df = pd.DataFrame(rows, columns=COLUMNS)
    return df.sort_values("SCR_min", na_position="last", ignore_index=True)


def _sk_at(app, buses: set[str]) -> dict:
    out = {}
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        if t.loc_name in buses:
            v = get(t, "m:Skss")
            out[t.loc_name] = None if v is None else round(float(v), 1)
    return out


def grid_strength(app, scr_min: float = 3.0, exclude_own: bool = True) -> pd.DataFrame:
    """SCR at each bus with RES (see the module docstring)."""
    points = res_points(app)
    buses = {p.bus for p in points}
    with temporary_changes() as t:
        if exclude_own:
            for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
                for a in CONTRIBUTION_ATTRS:
                    if get(g, a):
                        t.set("grid-strength", g, a, 0.0)
        run_short_circuit(app, shc_options("3ph", "max"))
        sk_max = _sk_at(app, buses)
    run_short_circuit(app, shc_options("3ph", "min"))
    sk_min = _sk_at(app, buses)
    return scr_table(points, sk_max, sk_min, scr_min)
