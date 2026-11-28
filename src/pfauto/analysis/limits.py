"""Limit checks after a load flow.

Bus voltages (p.u.) and loadings of lines and transformers (%), classified
against the limits of config/settings.toml ([limits]).

The tables are pandas DataFrames with columns and states in English.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.calculations.load_flow import run_load_flow
from pfauto.config import Limits

# States
OK = "OK"
LOW = "LOW"
HIGH = "HIGH"
OVERLOAD = "OVERLOAD"
LOW_PF = "LOW_PF"
OVER_P = "OVER_P"
OVER_Q = "OVER_Q"

BUS_COLUMNS = ["bus", "kV", "u_pu", "status"]
BRANCH_COLUMNS = ["element", "type", "from_bus", "to_bus", "loading_pct", "status"]
GENERATOR_COLUMNS = ["generator", "bus", "P_MW", "Q_Mvar", "cos_phi", "status"]
INTERCONNECTION_COLUMNS = ["interconnection", "bus", "P_MW", "Q_Mvar", "status"]
P_MIN_GEN_MW = 1.0   # below it, cos phi makes no sense (stopped machine)

# Attributes verified in PowerFactory 2026 SP3 (docs/verified_attributes.md)
ATTR_VOLTAGE = "m:u"             # ElmTerm, pu
ATTR_ENERGIZED = "ciEnergized"   # ElmTerm, 1 = energised after the LF
ATTR_LOADING = "c:loading"       # ElmLne / ElmTr2 / ElmTr3, %


# ---------------------------------------------------------------------------
# Classification (pure functions)
# ---------------------------------------------------------------------------

def voltage_status(u_pu: float, lim: Limits, kv: float | None = None) -> str:
    """LOW/HIGH/OK according to the range of `lim` for the voltage level `kv`."""
    u_min, u_max = lim.voltage_range(kv)
    if u_pu < u_min:
        return LOW
    if u_pu > u_max:
        return HIGH
    return OK


def loading_status(loading_pct: float, lim: Limits) -> str:
    """OVERLOAD above `lim.loading_max_pct` (the limit itself is valid).

    For N-1, pass `lim.n1()`.
    """
    if loading_pct > lim.loading_max_pct:
        return OVERLOAD
    return OK


# ---------------------------------------------------------------------------
# Reading results
# ---------------------------------------------------------------------------

def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


def bus_table(app, lim: Limits) -> tuple[pd.DataFrame, list[str]]:
    """Voltage of each energised bus.

    Returns (table, deenergized). A bus out of service, without voltage after
    the load flow (ciEnergized = 0) or with zero voltage goes to `deenergized`
    and not to the table, so that it does not show up as a false
    undervoltage.
    """
    rows, deenergized = [], []
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        energized = _in_service(t) and get(t, ATTR_ENERGIZED, 1)
        u = get(t, ATTR_VOLTAGE) if energized else None
        if not u:
            deenergized.append(t.loc_name)
            continue
        kv = get(t, "uknom")
        rows.append({"bus": t.loc_name, "kV": kv,
                     "u_pu": u, "status": voltage_status(u, lim, kv)})
    table = pd.DataFrame(rows, columns=BUS_COLUMNS)
    return table.sort_values("u_pu", ignore_index=True), deenergized


def _branch_row(obj, kind, from_bus, to_bus, lim):
    loading = get(obj, ATTR_LOADING)
    if loading is None:
        raise AttributeError(
            f"{obj.loc_name}: could not read '{ATTR_LOADING}'; check the "
            "loading attribute in docs/verified_attributes.md")
    return {"element": obj.loc_name, "type": kind, "from_bus": from_bus,
            "to_bus": to_bus, "loading_pct": loading,
            "status": loading_status(loading, lim)}


def branch_table(app, lim: Limits, exclude=()) -> pd.DataFrame:
    """% loading of in-service lines and transformers (2 and 3 windings).

    `exclude`: names of elements that are not read. In a contingency, the
    tripped element keeps outserv = 0 but has no `c:loading`.
    """
    exclude = set(exclude)

    def include(obj) -> bool:
        return _in_service(obj) and obj.loc_name not in exclude

    rows = []
    for ln in app.GetCalcRelevantObjects("*.ElmLne"):
        if include(ln):
            rows.append(_branch_row(ln, "line",
                                    terminal_of(get(ln, "bus1")),
                                    terminal_of(get(ln, "bus2")), lim))
    for tr in app.GetCalcRelevantObjects("*.ElmTr2"):
        if include(tr):
            rows.append(_branch_row(tr, "transformer",
                                    terminal_of(get(tr, "bushv")),
                                    terminal_of(get(tr, "buslv")), lim))
    for tr in app.GetCalcRelevantObjects("*.ElmTr3"):
        if include(tr):
            to_bus = (f"{terminal_of(get(tr, 'busmv'))} / "
                      f"{terminal_of(get(tr, 'buslv'))}")
            rows.append(_branch_row(tr, "transformer_3w",
                                    terminal_of(get(tr, "bushv")), to_bus, lim))
    table = pd.DataFrame(rows, columns=BRANCH_COLUMNS)
    return table.sort_values("loading_pct", ascending=False, ignore_index=True)


def generator_table(app, lim: Limits) -> pd.DataFrame:
    """P, Q and cos phi of each in-service generator producing P.

    Synchronous (ElmSym): cos phi >= `lim.cosphi_gen_min` (lagging or
    leading). The reactive limits of the model only guarantee it at rated
    power; at partial load it has to be checked here.
    RES (ElmGenstat): cos phi >= `lim.cosphi_res_min`. With the limit set to
    None, every generator of that class is OK.
    """
    rows = []
    for cls, minimum in (("ElmSym", lim.cosphi_gen_min), ("ElmGenstat", lim.cosphi_res_min)):
        for g in app.GetCalcRelevantObjects(f"*.{cls}"):
            if not _in_service(g):
                continue
            p = get(g, "m:P:bus1", 0.0) or 0.0
            q = get(g, "m:Q:bus1", 0.0) or 0.0
            if p < P_MIN_GEN_MW:
                continue
            pf = p / math.hypot(p, q)
            rows.append({"generator": g.loc_name, "bus": terminal_of(get(g, "bus1")),
                         "P_MW": p, "Q_Mvar": q, "cos_phi": pf,
                         "status": OK if minimum is None or pf >= minimum - 1e-6 else LOW_PF})
    return pd.DataFrame(rows, columns=GENERATOR_COLUMNS)


def interconnection_table(app, lim: Limits) -> pd.DataFrame:
    """P and Q through each in-service external grid (ElmXnet) against its
    limits.

    PF sign: P < 0 = the external grid absorbs (export). The limit is
    symmetric (`lim.interconnection_p_mw`, `lim.interconnection_q_mvar`), so
    the absolute value is compared; a limit set to None is not checked.
    State: OK, OVER_P, OVER_Q or "OVER_P+OVER_Q".
    """
    rows = []
    for xnet in app.GetCalcRelevantObjects("*.ElmXnet"):
        if not _in_service(xnet):
            continue
        p = get(xnet, "m:P:bus1", 0.0) or 0.0
        q = get(xnet, "m:Q:bus1", 0.0) or 0.0
        failures = [s for s, limit, value in ((OVER_P, lim.interconnection_p_mw, p),
                                              (OVER_Q, lim.interconnection_q_mvar, q))
                    if limit is not None and abs(value) > limit]
        rows.append({"interconnection": xnet.loc_name, "bus": terminal_of(get(xnet, "bus1")),
                     "P_MW": p, "Q_Mvar": q, "status": "+".join(failures) or OK})
    return pd.DataFrame(rows, columns=INTERCONNECTION_COLUMNS)


# ---------------------------------------------------------------------------
# Full analysis
# ---------------------------------------------------------------------------

@dataclass
class LoadFlowResult:
    buses: pd.DataFrame
    branches: pd.DataFrame
    deenergized: list[str] = field(default_factory=list)
    generators: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=GENERATOR_COLUMNS))
    interconnections: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=INTERCONNECTION_COLUMNS))

    def _interconnection_violations(self) -> pd.DataFrame:
        """One row per quantity that exceeds its limit (P in MW, Q in Mvar)."""
        rows = []
        for r in self.interconnections.itertuples():
            if OVER_P in r.status:
                rows.append((r.interconnection, "interconnection", r.P_MW, "MW", OVER_P))
            if OVER_Q in r.status:
                rows.append((r.interconnection, "interconnection", r.Q_Mvar, "Mvar", OVER_Q))
        return pd.DataFrame(rows, columns=["element", "type", "value", "unit", "status"])

    @property
    def violations(self) -> pd.DataFrame:
        """Rows with a state other than OK from every table, in a single one."""
        buses = self.buses[self.buses["status"] != OK].assign(
            element=lambda d: d["bus"], type="bus", value=lambda d: d["u_pu"],
            unit="pu")
        branches = self.branches[self.branches["status"] != OK].assign(
            value=lambda d: d["loading_pct"], unit="%")
        gens = self.generators[self.generators["status"] != OK].assign(
            element=lambda d: d["generator"], type="generator",
            value=lambda d: d["cos_phi"], unit="cos_phi")
        columns = ["element", "type", "value", "unit", "status"]
        parts = [d[columns] for d in (buses, branches, gens, self._interconnection_violations())
                 if not d.empty]
        if not parts:
            return pd.DataFrame(columns=columns)
        return pd.concat(parts, ignore_index=True)

    @property
    def ok(self) -> bool:
        """True if there are no voltages out of range, overloads, generators
        with low cos phi or exchange above the interconnection limit."""
        return (self.buses["status"].eq(OK).all()
                and self.branches["status"].eq(OK).all()
                and self.generators["status"].eq(OK).all()
                and self.interconnections["status"].eq(OK).all())


def read_lf_results(app, lim: Limits | None = None, exclude_branches=()) -> LoadFlowResult:
    """Tables of voltages, loadings, generators and interconnection of the
    calculation in memory (load flow or contingency), without running anything."""
    lim = lim or Limits()
    buses, deenergized = bus_table(app, lim)
    return LoadFlowResult(buses=buses, branches=branch_table(app, lim, exclude_branches),
                          deenergized=deenergized,
                          generators=generator_table(app, lim),
                          interconnections=interconnection_table(app, lim))


def analyze_load_flow(app, lim: Limits | None = None) -> LoadFlowResult:
    """Run the load flow of the active study case and return the tables of
    voltages and loadings with their state against `lim`."""
    run_load_flow(app)
    return read_lf_results(app, lim)
