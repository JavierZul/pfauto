"""Check of the demand composition of the active case.

Checks, against config/settings.toml ([demand]) and only what is configured:
- that the total demand matches one of `scenarios_mw` or the requested value;
- the residential / industrial split (`residential_share`);
- the cos phi of each load (`cosphi_residential`, `cosphi_industrial`).

The category of each load comes from its name (`industrial_pattern`), not
from its cos phi: that way a wrongly entered cos phi is detected instead of
reclassifying the load.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.config import Demand

RESIDENTIAL = "residential"
INDUSTRIAL = "industrial"

OK = "OK"
COSPHI = "COSPHI_MISMATCH"

COLUMNS = ["load", "bus", "category", "P_MW", "Q_Mvar", "cos_phi",
           "cos_phi_expected", "status"]


def classify(name: str, spec: Demand) -> str:
    return INDUSTRIAL if spec.industrial_pattern in name else RESIDENTIAL


def cosphi(p: float, q: float) -> float:
    """Signed cos phi: negative if the load is capacitive (Q < 0)."""
    s = math.hypot(p, q)
    if s == 0:
        return float("nan")
    return math.copysign(p / s, q if q else 1.0)


def expected_cosphi(category: str, spec: Demand) -> float | None:
    return spec.cosphi_industrial if category == INDUSTRIAL else spec.cosphi_residential


def load_table(app, spec: Demand) -> pd.DataFrame:
    """One row per in-service load with its P, Q, cos phi and state."""
    rows = []
    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        if get(ld, "outserv", 0):
            continue
        p = get(ld, "plini", 0.0)
        q = get(ld, "qlini", 0.0)
        category = classify(ld.loc_name, spec)
        pf, pf_exp = cosphi(p, q), expected_cosphi(category, spec)
        ok = pf_exp is None or abs(pf - pf_exp) <= spec.tol_cosphi
        rows.append({"load": ld.loc_name, "bus": terminal_of(get(ld, "bus1")),
                     "category": category, "P_MW": p, "Q_Mvar": q,
                     "cos_phi": pf, "cos_phi_expected": pf_exp,
                     "status": OK if ok else COSPHI})
    table = pd.DataFrame(rows, columns=COLUMNS)
    return table.sort_values(["category", "load"], ignore_index=True)


@dataclass
class DemandResult:
    loads: pd.DataFrame
    p_total_mw: float
    q_total_mvar: float
    residential_share: float
    scenario_mw: float | None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def check_demand(app, spec: Demand | None = None,
                 demand_mw: float | None = None) -> DemandResult:
    """Check the demand composition of the active study case.

    demand_mw: expected scenario. If None, it is enough for the total to
    match one of spec.scenarios_mw (if there is none, the total is not
    checked).
    """
    spec = spec or Demand()
    loads = load_table(app, spec)
    p_total = float(loads["P_MW"].sum())
    q_total = float(loads["Q_Mvar"].sum())
    p_res = float(loads.loc[loads["category"] == RESIDENTIAL, "P_MW"].sum())
    share = p_res / p_total if p_total else float("nan")

    problems = []
    candidates = [demand_mw] if demand_mw is not None else list(spec.scenarios_mw)
    scenario = next((e for e in candidates if abs(p_total - e) <= spec.tol_mw), None)
    if candidates and scenario is None:
        target = (f"{demand_mw:.0f} MW" if demand_mw is not None else
                  " / ".join(f"{e:.0f}" for e in spec.scenarios_mw) + " MW")
        problems.append(f"Total demand {p_total:.1f} MW: does not match {target}")

    if (spec.residential_share is not None
            and not abs(share - spec.residential_share) <= spec.tol_share):
        problems.append(
            f"Residential/industrial split {share:.1%} / {1 - share:.1%}: "
            f"expected {spec.residential_share:.0%} / {1 - spec.residential_share:.0%}")

    for _, c in loads[loads["status"] == COSPHI].iterrows():
        problems.append(
            f"{c['load']}: cos phi {c['cos_phi']:.3f} (P = {c['P_MW']:.1f} MW, "
            f"Q = {c['Q_Mvar']:.2f} Mvar); expected {c['cos_phi_expected']:.2f} "
            f"({c['category']})")

    return DemandResult(loads, p_total, q_total, share, scenario, problems)


def fix_cosphi(app, spec: Demand | None = None) -> pd.DataFrame:
    """Set the expected cos phi on the loads that do not have it.

    Changes the input mode to 'PC' (P and cos phi, lagging) and keeps P.
    It MODIFIES the PowerFactory project. Returns a table with the previous
    values of each changed load, so that the change can be undone.
    It does not touch P or the split: that requires deciding which load to
    change. Without a cos phi configured for a category, its loads are not
    touched.
    """
    spec = spec or Demand()
    changes = []
    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        if get(ld, "outserv", 0):
            continue
        p, q = get(ld, "plini", 0.0), get(ld, "qlini", 0.0)
        pf_exp = expected_cosphi(classify(ld.loc_name, spec), spec)
        if pf_exp is None or abs(cosphi(p, q) - pf_exp) <= spec.tol_cosphi:
            continue
        changes.append({"load": ld.loc_name, "P_MW": p,
                        "old_mode_inp": get(ld, "mode_inp"), "old_Q_Mvar": q,
                        "old_cos_phi": cosphi(p, q), "new_cos_phi": pf_exp})
        ld.SetAttribute("mode_inp", "PC")
        ld.SetAttribute("coslini", pf_exp)
        ld.SetAttribute("pf_recap", 0)          # 0 = lagging
    return pd.DataFrame(changes, columns=["load", "P_MW", "old_mode_inp", "old_Q_Mvar",
                                          "old_cos_phi", "new_cos_phi"])
