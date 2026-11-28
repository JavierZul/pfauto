"""Optimal power flow (ComOpf) of the active study case.

Verified in PowerFactory 2026 SP3 (docs/verified_attributes.md):
`run_opf(app)` sets `LOSS_OPTIONS` (AC, minimum losses, generator P and Q
controls, loading, voltage and P/Q limit constraints; no taps) and restores
the study case options at the end; `iopt_trf` = taps. Besides, each element has its own flags, all 0 by default:
`ictpg`/`ictqg` (controls P/Q), `Pmin_uc`/`Pmax_uc` + `iOPFCPmin`/
`iOPFCPmax`, `q_min`/`q_max` + `iOPFCQmin`/`iOPFCQmax`; `maxload` (%) on
lines and transformers; `vmin`/`vmax` on buses. `Execute()` returns 1 if it
finds no feasible solution.

`opf_by_levels` tries, for one hour, wider and wider sets of controls
(LEVELS) and returns the first level with a solution. All changes go into
temporary logs (models.temporary): the model is left as it was.

For safety, `run_opf` takes a snapshot of the setpoints
(`models.temporary.snapshot`) and, at the end, restores any the OPF wrote
to the model and returns them in `model_changes`. The OPF results stay in
memory, to be read with `analysis.limits.read_lf_results` until the next
calculation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from pfauto.attributes import get
from pfauto.models.temporary import snapshot, restore_snapshot

# AC OPF minimising losses with generator P and generator/SVS Q as controls
# (no taps, no shunts), within loading, voltage and generator P/Q limits.
LOSS_OPTIONS: dict = {
    "iopt_ACDC": 0,        # 0 AC (interior point), 1 DC (linear program)
    "iopt_obj": "los",     # objective: minimum losses
    "iopt_pd": 1,          # controls: generator active power
    "iopt_qd": 1,          # controls: generator/SVS reactive power
    "iopt_trf": 0,         # controls: transformer taps (off)
    "iopt_sht": 0,         # controls: switchable shunts (off)
    "iopt_brnch": 1,       # constraints: branch loading
    "iopt_bus": 1,         # constraints: bus voltages
    "iopt_genP": 1,        # constraints: generator P limits
    "iopt_genQ": 1,        # constraints: generator/SVS Q limits
    "iopt_add": 0,         # constraints: boundary flows (off)
}


@dataclass
class OPFResult:
    code: int
    model_changes: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.code == 0


def run_opf(app, options: dict | None = None) -> OPFResult:
    """Run the ComOpf with `options` (attribute -> value), then restore its
    options and any model setpoint that changed."""
    opf = app.GetFromStudyCase("ComOpf")
    if opf is None:
        raise RuntimeError("The study case has no ComOpf")
    options = LOSS_OPTIONS if options is None else options
    previous = {a: get(opf, a) for a in options}
    snap = snapshot(app)
    try:
        for a, v in options.items():
            opf.SetAttribute(a, v)
        code = opf.Execute()
    finally:
        for a, v in previous.items():
            if v is not None:
                opf.SetAttribute(a, v)
        changes = restore_snapshot(app, snap)
    return OPFResult(code, changes)


def compare_dispatches(manual: pd.DataFrame, optimal: pd.DataFrame) -> pd.DataFrame:
    """Units (tables of `export.tables.dispatch_table`) side by side: P and Q
    of the manual dispatch and of the OPF, and the difference."""
    cols = ["unit", "kind", "P_MW", "Q_Mvar"]
    m = manual[cols].rename(columns={"P_MW": "P_manual_MW", "Q_Mvar": "Q_manual_Mvar"})
    o = optimal[["unit", "P_MW", "Q_Mvar"]].rename(
        columns={"P_MW": "P_opf_MW", "Q_Mvar": "Q_opf_Mvar"})
    t = m.merge(o, on="unit", how="outer")
    t["dP_MW"] = (t["P_opf_MW"] - t["P_manual_MW"]).round(1)
    t["dQ_Mvar"] = (t["Q_opf_Mvar"] - t["Q_manual_Mvar"]).round(1)
    return t.sort_values("dP_MW", key=lambda s: -s.abs(), ignore_index=True)


# ---------------------------------------------------------------------------
# OPF by levels of controls (for the hours that do not comply)
# ---------------------------------------------------------------------------

LEVELS = {
    "A": "P of committed units (within P_min-P_max) + Q of machines and SVS",
    "B": "A + transformer taps",
    "C": "B + RES reactive power (cos phi >= cosphi_min)",
    "D": "C + different unit commitment (chosen by the OPF, then re-run with minimum technical limits)",
    "E": "D + RES curtailment (loss-minimising OPF: overstates the curtailment)",
}


def prepare_limits(t, app, lim) -> None:
    """OPF constraints according to `lim` (temporary log `t`): loading of
    lines and transformers, voltage of each bus, P and Q of the external grid
    (`Pmin_uc`/`Pmax_uc` and `cQ_min`/`cQ_max`, its operating limits; `q_min`/
    `q_max` of ElmXnet are something else) and Q limits of the machines."""
    for c in ("ElmLne", "ElmTr2", "ElmTr3"):
        for o in app.GetCalcRelevantObjects(f"*.{c}"):
            t.set("opf", o, "maxload", lim.loading_max_pct)
    for b in app.GetCalcRelevantObjects("*.ElmTerm"):
        lo, hi = lim.voltage_range(get(b, "uknom"))
        t.set("opf", b, "vmin", lo)
        t.set("opf", b, "vmax", hi)
    p_x, q_x = lim.interconnection_p_mw, lim.interconnection_q_mvar
    for x in app.GetCalcRelevantObjects("*.ElmXnet"):
        values = []
        if p_x is not None:
            values += [("Pmin_uc", -p_x), ("Pmax_uc", p_x), ("iOPFCPmin", 1), ("iOPFCPmax", 1)]
        if q_x is not None:
            values += [("cQ_min", -q_x), ("cQ_max", q_x), ("iOPFCQmin", 1), ("iOPFCQmax", 1),
                       ("ictqg", 1)]
        for a, v in values:
            t.set("opf", x, a, v)
    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        if not get(g, "outserv", 0):
            for a in ("ictqg", "iOPFCQmin", "iOPFCQmax"):
                t.set("opf", g, a, 1)
    # SVS: their Q limits are not flagged (iOPFCQmin/max): with them the OPF
    # never converges (checked); it already sees their physical limits.


def configure_level(t, app, level: str, gens: dict, p_units: dict, p_limits: pd.DataFrame,
                    res: dict, p_res: dict, cosphi_min: float = 0.95,
                    free_commitment: bool | None = None) -> None:
    """Controls of the level (A-E) for one hour.

    `gens`: name -> in-service ElmSym; `p_units`: dispatched P (0 = not
    committed); `p_limits`: index = unit, columns P_min_MW and P_max_MW;
    `res`: name -> ElmGenstat; `p_res`: available P of each RES.
    `free_commitment`: None = according to the level (D and E); False = E with
    the commitment of `p_units` and its minimum technical limits."""
    free = level >= "D" if free_commitment is None else free_commitment
    for n, g in gens.items():
        committed = p_units.get(n, 0.0) > 0
        controls = free or committed
        t.set("opf", g, "ictpg", 1 if controls else 0)
        if not controls:                 # not committed: condenser (P = 0)
            t.set("opf", g, "pgini", 0.0)
        if controls:
            t.set("opf", g, "Pmin_uc", 0.0 if free else float(p_limits.at[n, "P_min_MW"]))
            t.set("opf", g, "Pmax_uc", float(p_limits.at[n, "P_max_MW"]))
            t.set("opf", g, "iOPFCPmin", 1)
            t.set("opf", g, "iOPFCPmax", 1)
    t.set("opf", app.GetFromStudyCase("ComOpf"), "iopt_trf", 1 if level >= "B" else 0)
    tan = math.tan(math.acos(cosphi_min))
    for n, g in res.items():
        p = float(p_res.get(n, 0.0))
        if level >= "C":
            q = tan * p / get(g, "sgn") if p > 0 else 0.0
            for a, v in (("q_min", -q), ("q_max", q), ("iOPFCQmin", 1), ("iOPFCQmax", 1),
                         ("ictqg", 1)):
                t.set("opf", g, a, v)
        if level >= "E":
            for a, v in (("ictpg", 1), ("Pmin_uc", 0.0), ("Pmax_uc", p), ("iOPFCPmin", 1),
                         ("iOPFCPmax", 1)):
                t.set("opf", g, a, v)


def opf_by_levels(app, gens, p_units, p_limits, res, p_res, lim, levels="ABCDE",
                  cosphi_min: float = 0.95, free_commitment: bool | None = None) -> dict:
    """Run the OPF with each level until one has a solution without
    violations (checked with `analysis.limits` and `lim`; generator cos phi
    does not count). Returns a dict with the level ('' if none), the
    remaining violations, P of each unit and RES and a few indicators.
    Must be called with `prepare_limits` already applied."""
    from pfauto.analysis.limits import LOW_PF, read_lf_results
    from pfauto.models.temporary import temporary_changes
    out = {"level": "", "violations": None}
    for level in levels:
        with temporary_changes() as t:
            configure_level(t, app, level, gens, p_units, p_limits, res, p_res, cosphi_min,
                            free_commitment)
            r = run_opf(app, {})
            if not r.ok:
                continue
            lf = read_lf_results(app, lim)
            viol = lf.violations
            viol = viol[viol["status"] != LOW_PF]
            x = lf.interconnections.iloc[0] if not lf.interconnections.empty else None
            p_g = {n: get(g, "m:P:bus1") or 0.0 for n, g in gens.items()}
            p_r = {n: get(g, "m:P:bus1") or 0.0 for n, g in res.items()}
            worst = "" if viol.empty else f"{viol.iloc[0]['status']} {viol.iloc[0]['element']}"
            out = {"level": level if viol.empty else "", "violations": len(viol),
                   "worst_violation": worst,
                   "u_min_pu": lf.buses["u_pu"].min(), "u_max_pu": lf.buses["u_pu"].max(),
                   "max_loading_pct": lf.branches["loading_pct"].max(),
                   "interconnection_MW": None if x is None else x["P_MW"],
                   "interconnection_Mvar": None if x is None else x["Q_Mvar"],
                   "res_MW": sum(p_r.values()),
                   "curtailment_MW": sum(p_res.values()) - sum(p_r.values()),
                   "below_min_technical": ", ".join(
                       n for n, p in p_g.items()
                       if 1.0 < p < float(p_limits.at[n, "P_min_MW"]) - 1.0),
                   **{f"P {n}": round(p, 1) for n, p in p_g.items()}}
            if viol.empty:
                if (level >= "D" and free_commitment is None) and out["below_min_technical"]:
                    return repair_commitment(app, gens, p_g, p_limits, res, p_res, lim, level,
                                             cosphi_min, out)
                return out
    return out


def repair_commitment(app, gens, p_opf, p_limits, res, p_res, lim, level, cosphi_min,
                      out) -> dict:
    """Levels D/E leave P free from 0 to P_max and the OPF may leave units
    below their minimum technical limit. The commitment is fixed from its
    solution (every unit producing > 1 MW, or only those reaching the
    minimum; the rest stay as condensers, P = 0) and the OPF is repeated (up
    to level C) with the minimum technical limits. `out["commitment"]`:
    "repaired" (there is a solution with minimum technical limits) or
    "relaxed" (only without them: RES curtailment, a more flexible unit or a
    grid reinforcement would be needed).

    The minimum RES curtailment is not computed: the OPF's own curtailment
    (level E) minimises losses and curtails much more than needed, and a
    bisection on the RES fraction does not work because feasibility is not
    monotonic (with little RES the committed units cannot cover the demand;
    with a lot, the grid cannot evacuate it)."""
    candidates = [
        {n: 1.0 for n, p in p_opf.items() if p > 1.0},
        {n: 1.0 for n, p in p_opf.items() if p >= float(p_limits.at[n, "P_min_MW"]) - 1.0},
    ]
    for commitment in candidates:
        if not commitment:
            continue
        r = opf_by_levels(app, gens, commitment, p_limits, res, p_res, lim, "C",
                          cosphi_min, free_commitment=False)
        if r["level"]:
            r["level"] = level
            r["commitment"] = "repaired"
            r["committed_units"] = ", ".join(sorted(commitment))
            return r
    out["commitment"] = "relaxed"
    return out
