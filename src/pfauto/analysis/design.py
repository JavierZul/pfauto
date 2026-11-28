"""Check of grid design requirements.

Checks, against config/settings.toml ([design] and [demand]) and only the
requirements that are set:
- number of buses (e.g. a licence limit);
- km of corridors at one voltage level and km of cable (multiple circuits
  between the same buses count once);
- lines shorter than the minimum distance between nodes;
- rating of the step-up transformers against that of their generators;
- number of nodes with residential and industrial load;
- that loads and generators do not share a bus;
- number of interconnections (ElmXnet).

These are network data checks, without a load flow. Loads and generators
out of service in the active scenario do not count.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from pfauto.analysis.demand import INDUSTRIAL, RESIDENTIAL, classify
from pfauto.attributes import get, name_of
from pfauto.config import Demand, Design

OK = "OK"
FAIL = "FAIL"
WARN = "WARN"

COLUMNS = ["requirement", "value", "limit", "status", "detail"]


def _terminal(cub):
    return get(cub, "cterm")


def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------

def line_data(app, req: Design) -> pd.DataFrame:
    """One row per line: ends, kV, km, circuits, type and whether it is a cable."""
    rows = []
    for ln in app.GetCalcRelevantObjects("*.ElmLne"):
        t1, t2 = _terminal(get(ln, "bus1")), _terminal(get(ln, "bus2"))
        typ = get(ln, "typ_id")
        type_name = name_of(typ) or ""
        rows.append({"line": ln.loc_name, "from_bus": name_of(t1), "to_bus": name_of(t2),
                     "kV": get(t1, "uknom"), "km": get(ln, "dline", 0.0) or 0.0,
                     "parallel": get(ln, "nlnum", 1), "type": type_name,
                     "cable": req.cable_pattern.lower() in type_name.lower(),
                     "cohl_": get(typ, "cohl_")})
    return pd.DataFrame(rows, columns=["line", "from_bus", "to_bus", "kV", "km",
                                       "parallel", "type", "cable", "cohl_"])


def corridors(lines: pd.DataFrame) -> pd.DataFrame:
    """Group the lines that join the same two buses (multiple circuits).

    Each corridor counts once, with the length of its longest line.
    """
    if lines.empty:
        return pd.DataFrame(columns=["corridor", "kV", "km", "cable", "lines"])
    df = lines.assign(corridor=[" - ".join(sorted((str(a), str(b))))
                                for a, b in zip(lines["from_bus"], lines["to_bus"])])
    return (df.groupby(["corridor", "kV", "cable"], as_index=False)
              .agg(km=("km", "max"), lines=("line", ", ".join))
              [["corridor", "kV", "km", "cable", "lines"]])


def mislabelled_types(lines: pd.DataFrame) -> list[str]:
    """Types whose PF overhead/cable flag (cohl_: 1 = overhead, 0 = cable)
    contradicts their name."""
    bad = lines[(lines["cable"] & (lines["cohl_"] == 1))
                | (~lines["cable"] & (lines["cohl_"] == 0))]
    return sorted(bad["type"].unique())


# ---------------------------------------------------------------------------
# Step-up transformers
# ---------------------------------------------------------------------------

def step_up_data(app) -> pd.DataFrame:
    """For each bus with in-service synchronous generators: total S of the
    generators, total S of the transformers connected to that bus and their
    ratio."""
    gens = {}
    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        if not _in_service(g):
            continue
        t = _terminal(get(g, "bus1"))
        s = (get(get(g, "typ_id"), "sgn", 0.0) or 0.0) * (get(g, "ngnum", 1) or 1)
        d = gens.setdefault(name_of(t), {"term": t, "gens": [], "S_gen": 0.0})
        d["gens"].append(g.loc_name)
        d["S_gen"] += s

    rows = []
    for bus, d in gens.items():
        transformers, s_tr = [], 0.0
        for tr in app.GetCalcRelevantObjects("*.ElmTr2"):
            if not _in_service(tr):
                continue
            if d["term"] in (_terminal(get(tr, "bushv")), _terminal(get(tr, "buslv"))):
                transformers.append(tr.loc_name)
                s_tr += ((get(get(tr, "typ_id"), "strn", 0.0) or 0.0)
                         * (get(tr, "ntnum", 1) or 1))
        rows.append({"bus": bus, "generators": ", ".join(d["gens"]),
                     "S_gen_MVA": d["S_gen"], "transformers": ", ".join(transformers),
                     "S_trafo_MVA": s_tr,
                     "ratio": s_tr / d["S_gen"] if d["S_gen"] else float("nan")})
    return pd.DataFrame(rows, columns=["bus", "generators", "S_gen_MVA", "transformers",
                                       "S_trafo_MVA", "ratio"])


# ---------------------------------------------------------------------------
# Full check
# ---------------------------------------------------------------------------

@dataclass
class DesignResult:
    table: pd.DataFrame
    lines: pd.DataFrame
    corridors: pd.DataFrame
    step_ups: pd.DataFrame
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.table["status"].eq(FAIL).any()


def _row(requirement, value, limit, ok, detail="", warning=False):
    status = OK if ok else (WARN if warning else FAIL)
    return {"requirement": requirement, "value": value, "limit": limit,
            "status": status, "detail": detail}


def check_design(app, req: Design | None = None,
                 spec: Demand | None = None) -> DesignResult:
    """Check the requirements of `req` that are set (those at None are
    skipped). The tables of lines, corridors and step-up transformers are
    always returned."""
    req, spec = req or Design(), spec or Demand()
    rows, warnings = [], []

    # Buses
    n_buses = len(app.GetCalcRelevantObjects("*.ElmTerm"))
    if req.max_buses is not None:
        rows.append(_row("Buses", n_buses, f"<= {req.max_buses}",
                         n_buses <= req.max_buses,
                         "at the limit: a new bus requires removing another"
                         if n_buses == req.max_buses else ""))

    # Lines and corridors
    lines = line_data(app, req)
    corr = corridors(lines)
    if req.min_corridor_km is not None and req.corridor_kv is not None:
        ck = corr[corr["kV"] == req.corridor_kv]
        km = float(ck["km"].sum())
        km_ohl = float(ck.loc[~ck["cable"], "km"].sum())
        rows.append(_row(f"{req.corridor_kv:g} kV corridors (km)", round(km, 1),
                         f">= {req.min_corridor_km:.0f}", km >= req.min_corridor_km,
                         f"OHL {km_ohl:.1f} km + cable {km - km_ohl:.1f} km"))
    if req.min_cable_km is not None:
        km_cable = float(corr.loc[corr["cable"], "km"].sum())
        rows.append(_row("Cable, all voltage levels (km)", round(km_cable, 1),
                         f">= {req.min_cable_km:.0f}", km_cable >= req.min_cable_km))
    if req.min_line_km is not None:
        short = lines[lines["km"] < req.min_line_km]
        rows.append(_row("Lines shorter than node spacing", len(short),
                         f"none < {req.min_line_km:.0f} km", short.empty,
                         ", ".join(f"{r.line} ({r.km:.2f} km)" for r in short.itertuples()),
                         warning=True))
    bad = mislabelled_types(lines)
    if bad:
        warnings.append("Line types whose overhead/cable flag (cohl_) does not match "
                        "their name: " + ", ".join(bad))

    # Step-up transformers
    step_ups = step_up_data(app)
    if req.min_step_up_ratio is not None:
        low = step_ups[step_ups["ratio"] < req.min_step_up_ratio]
        rows.append(_row("Step-up transformer S / generator S", len(low),
                         f"all >= {req.min_step_up_ratio:.0%}", low.empty,
                         ", ".join(f"{r.bus} {r.ratio:.0%}" for r in low.itertuples())))

    # Nodes with load
    load_terminals = {}
    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        if _in_service(ld):
            cat = classify(ld.loc_name, spec)
            load_terminals.setdefault(cat, set()).add(name_of(_terminal(get(ld, "bus1"))))
    n_res = len(load_terminals.get(RESIDENTIAL, set()))
    n_ind = len(load_terminals.get(INDUSTRIAL, set()))
    if req.min_residential_nodes is not None:
        rows.append(_row("Residential load nodes", n_res, f">= {req.min_residential_nodes}",
                         n_res >= req.min_residential_nodes))
    if req.min_industrial_nodes is not None:
        rows.append(_row("Industrial load nodes", n_ind, f">= {req.min_industrial_nodes}",
                         n_ind >= req.min_industrial_nodes))

    # Loads and generators on different buses
    if req.separate_load_and_generation:
        with_load = set().union(*load_terminals.values()) if load_terminals else set()
        with_gen = {name_of(_terminal(get(g, "bus1")))
                    for cls in ("ElmSym", "ElmGenstat")
                    for g in app.GetCalcRelevantObjects(f"*.{cls}") if _in_service(g)}
        shared = sorted(with_load & with_gen)
        rows.append(_row("Buses with both load and generation", len(shared), "0",
                         not shared, ", ".join(shared)))

    # Interconnections
    if req.n_interconnections is not None:
        n_xnet = len(app.GetCalcRelevantObjects("*.ElmXnet"))
        rows.append(_row("Interconnections (ElmXnet)", n_xnet, str(req.n_interconnections),
                         n_xnet == req.n_interconnections))

    return DesignResult(pd.DataFrame(rows, columns=COLUMNS), lines, corr, step_ups, warnings)
