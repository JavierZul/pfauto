"""Tables of the components and the dispatch of a grid.

- Component summary (common to all scenarios): lines, two- and
  three-winding transformers, series reactors and capacitors, generators,
  SVS and external grid.
- Per scenario, after a load flow: P/Q dispatch of generators (synchronous
  and RES), SVS and external grid, loads, shunts (steps in service and Q),
  and a summary row (demand, conventional and RES generation,
  interconnection, losses, voltages and maximum loading).

PF signs: P/Q of generators, SVS and external grid > 0 = injected into the
grid; the SVS gives Q < 0 when it injects (docs/verified_attributes.md), so
its sign is changed for every "Q_Mvar" column to mean injection.
"""

from __future__ import annotations

import math

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.config import Demand, Design, Res, Technologies
from pfauto.export.grid_json import shunt_ratings


def technology(gen_name: str, res: Res | None = None, technologies: Technologies | None = None,
               static: bool = False) -> str | None:
    """Technology of a generator.

    Order: the RES of [res] (`res.sites`), then the first prefix of
    `technologies.prefixes` the name starts with. If there is none, "RES"
    for an ElmGenstat (`static`) and None for the rest."""
    if res is not None and gen_name in res.sites:
        return res.sites[gen_name].technology
    for prefix, tech in (technologies or Technologies()).prefixes.items():
        if gen_name.startswith(prefix):
            return tech
    return "RES" if static else None


def _r(x, n=3):
    return None if x is None else round(float(x), n)


def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


# ---------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------

def lines_table(app, design: Design | None = None) -> pd.DataFrame:
    """Lines and cables. OHL/cable from the type name (`design.cable_pattern`):
    the cohl_ attribute of the type is not always set correctly."""
    pattern = (design or Design()).cable_pattern.lower()
    rows = []
    for ln in app.GetCalcRelevantObjects("*.ElmLne"):
        typ = get(ln, "typ_id")
        kv, ka = get(typ, "uline"), get(typ, "sline")
        rows.append({
            "line": ln.loc_name, "from_bus": terminal_of(get(ln, "bus1")),
            "to_bus": terminal_of(get(ln, "bus2")), "kV": kv,
            "type": typ.loc_name if typ else None,
            "kind": "cable" if typ and pattern in typ.loc_name.lower() else "OHL",
            "length_km": _r(get(ln, "dline"), 2), "circuits": get(ln, "nlnum", 1),
            "R_ohm_per_km": _r(get(typ, "rline"), 4),
            "X_ohm_per_km": _r(get(typ, "xline"), 4),
            "B_uS_per_km": _r(get(typ, "bline"), 3),
            "I_rated_kA": _r(ka, 3),
            "S_rated_MVA": _r(math.sqrt(3) * kv * ka, 0) if kv and ka else None,
        })
    return pd.DataFrame(rows).sort_values(["kV", "line"], ascending=[False, True],
                                          ignore_index=True)


def transformers_table(app) -> pd.DataFrame:
    rows = []
    for tr in app.GetCalcRelevantObjects("*.ElmTr2"):
        typ = get(tr, "typ_id")
        rows.append({
            "transformer": tr.loc_name, "hv_bus": terminal_of(get(tr, "bushv")),
            "lv_bus": terminal_of(get(tr, "buslv")),
            "type": typ.loc_name if typ else None,
            "S_rated_MVA": _r(get(typ, "strn"), 1),
            "kV_hv": get(typ, "utrn_h"), "kV_lv": get(typ, "utrn_l"),
            "uk_pct": _r(get(typ, "uktr"), 2),
            "Pcu_kW": _r(get(typ, "pcutr"), 1),
            "tap_step_pct": _r(get(typ, "dutap"), 3),
            "tap_min": get(typ, "ntpmn"), "tap_max": get(typ, "ntpmx"),
            "units": get(tr, "ntnum", 1),
        })
    return pd.DataFrame(rows).sort_values(["kV_lv", "transformer"], ignore_index=True)


def generators_table(app, res: Res | None = None,
                     technologies: Technologies | None = None) -> pd.DataFrame:
    """Synchronous machines (with their type) and RES (ElmGenstat, installed
    capacity). P min = minimum stable fraction of its technology
    (`technologies.min_stable_fraction`) * P max."""
    techs = technologies or Technologies()
    rows = []
    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        typ = get(g, "typ_id")
        sn, cosn = get(typ, "sgn"), get(typ, "cosn")
        tech = technology(g.loc_name, res, techs)
        p_max = sn * cosn if sn and cosn else None
        minimum = techs.min_stable_fraction.get(tech)
        rows.append({
            "generator": g.loc_name, "bus": terminal_of(get(g, "bus1")),
            "technology": tech, "S_rated_MVA": _r(sn, 1), "cos_phi_rated": _r(cosn, 3),
            "kV": get(typ, "ugn"), "units": get(g, "ngnum", 1),
            "P_max_MW": _r(p_max, 1),
            "P_min_MW": _r(minimum * p_max, 1) if minimum and p_max else None,
            "Q_max_pu": _r(get(g, "q_max"), 3), "Q_min_pu": _r(get(g, "q_min"), 3),
        })
    for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
        sn, cosn = get(g, "sgn"), get(g, "cosn")
        rows.append({
            "generator": g.loc_name, "bus": terminal_of(get(g, "bus1")),
            "technology": technology(g.loc_name, res, techs, static=True),
            "S_rated_MVA": _r(sn, 1), "cos_phi_rated": _r(cosn, 3),
            "units": get(g, "ngnum", 1),
            "P_max_MW": _r(sn * cosn, 1) if sn and cosn else None, "P_min_MW": 0.0,
        })
    return pd.DataFrame(rows).sort_values("generator", ignore_index=True)


TRANSFORMER_3W_COLUMNS = [
    "transformer", "hv_bus", "mv_bus", "lv_bus", "type",
    "S_hv_MVA", "S_mv_MVA", "S_lv_MVA", "kV_hv", "kV_mv", "kV_lv",
    "uk_hv_mv_pct", "uk_mv_lv_pct", "uk_lv_hv_pct",
    "Pcu_hv_mv_kW", "Pcu_mv_lv_kW", "Pcu_lv_hv_kW", "units"]


def transformers_3w_table(app) -> pd.DataFrame:
    """Three-winding transformers. uk and copper losses per pair of windings
    (TypTr3 `_h` = HV-MV, `_m` = MV-LV, `_l` = LV-HV)."""
    rows = []
    for tr in app.GetCalcRelevantObjects("*.ElmTr3"):
        typ = get(tr, "typ_id")
        row = {"transformer": tr.loc_name, "hv_bus": terminal_of(get(tr, "bushv")),
               "mv_bus": terminal_of(get(tr, "busmv")), "lv_bus": terminal_of(get(tr, "buslv")),
               "type": typ.loc_name if typ else None, "units": get(tr, "nt3nm", 1)}
        for w, side in (("h", "hv"), ("m", "mv"), ("l", "lv")):
            row[f"S_{side}_MVA"] = _r(get(typ, f"strn3_{w}"), 1)
            row[f"kV_{side}"] = get(typ, f"utrn3_{w}")
        for w, pair in (("h", "hv_mv"), ("m", "mv_lv"), ("l", "lv_hv")):
            row[f"uk_{pair}_pct"] = _r(get(typ, f"uktr3_{w}"), 2)
            row[f"Pcu_{pair}_kW"] = _r(get(typ, f"pcut3_{w}"), 1)
        rows.append(row)
    return pd.DataFrame(rows, columns=TRANSFORMER_3W_COLUMNS).sort_values(
        "transformer", ignore_index=True)


SERIES_COLUMNS = ["element", "kind", "from_bus", "to_bus", "kV", "I_rated_kA",
                  "S_rated_MVA", "R_ohm", "X_ohm", "bypassed"]


def series_elements_table(app) -> pd.DataFrame:
    """Series reactors (ElmSind) and series capacitors (ElmScap). X_ohm is
    the reactance as entered in PF (`xrea` or `xcap`, positive for both);
    `kind` tells them apart."""
    rows = []
    for cls, kind, x_attr in (("ElmSind", "reactor", "xrea"), ("ElmScap", "capacitor", "xcap")):
        for s in app.GetCalcRelevantObjects(f"*.{cls}"):
            kv, ka = get(s, "ucn"), get(s, "Curn")
            rows.append({
                "element": s.loc_name, "kind": kind,
                "from_bus": terminal_of(get(s, "bus1")), "to_bus": terminal_of(get(s, "bus2")),
                "kV": kv, "I_rated_kA": _r(ka, 3),
                "S_rated_MVA": _r(math.sqrt(3) * kv * ka, 1) if kv and ka else None,
                "R_ohm": _r(get(s, "rrea"), 4) if cls == "ElmSind" else None,
                "X_ohm": _r(get(s, x_attr), 4),
                "bypassed": bool(get(s, "ibypassed", 0)) if cls == "ElmScap" else None,
            })
    return pd.DataFrame(rows, columns=SERIES_COLUMNS).sort_values(
        ["kind", "element"], ignore_index=True)


def svs_table(app) -> pd.DataFrame:
    rows = []
    for s in app.GetCalcRelevantObjects("*.ElmSvs"):
        qmin, ncap = get(s, "qmin", 0.0) or 0.0, get(s, "nxcap", 0) or 0
        rows.append({
            "svs": s.loc_name, "bus": terminal_of(get(s, "bus1")),
            "Q_inductive_max_Mvar": _r(get(s, "qmax"), 1),
            "Q_capacitive_max_Mvar": _r(abs(qmin) * ncap, 1),
            "control": "voltage" if get(s, "i_ctrl") == 1 else get(s, "i_ctrl"),
        })
    return pd.DataFrame(rows, columns=["svs", "bus", "Q_inductive_max_Mvar",
                                       "Q_capacitive_max_Mvar", "control"]).sort_values(
        "svs", ignore_index=True)


def external_grid_table(app) -> pd.DataFrame:
    rows = [{"external_grid": x.loc_name, "bus": terminal_of(get(x, "bus1")),
             "type": get(x, "bustp"), "S_sc_MVA": _r(get(x, "snss"), 0)}
            for x in app.GetCalcRelevantObjects("*.ElmXnet")]
    return pd.DataFrame(rows)


def load_category(load_name: str, demand: Demand | None = None) -> str:
    pattern = (demand or Demand()).industrial_pattern
    return "industrial" if pattern in load_name else "residential"


# ---------------------------------------------------------------------------
# Scenario (after the load flow)
# ---------------------------------------------------------------------------

def dispatch_table(app, scenario: str, res: Res | None = None,
                   technologies: Technologies | None = None) -> pd.DataFrame:
    """P/Q injected by generators (synchronous and RES), SVS and external grid.

    An in-service synchronous machine with P ~ 0 is a synchronous condenser."""
    rows = []
    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        on = _in_service(g)
        p = (get(g, "m:P:bus1", 0.0) or 0.0) if on else 0.0
        q = (get(g, "m:Q:bus1", 0.0) or 0.0) if on else 0.0
        sn = get(get(g, "typ_id"), "sgn")
        mode = get(g, "av_mode")          # constv = voltage, constq = fixed Q
        v_control = mode == "constv"
        rows.append({
            "scenario": scenario, "unit": g.loc_name, "kind": "generator",
            "technology": technology(g.loc_name, res, technologies),
            "bus": terminal_of(get(g, "bus1")),
            "in_service": on, "P_MW": _r(p, 1), "Q_Mvar": _r(q, 1),
            "cos_phi": _r(p / math.hypot(p, q), 3) if on and abs(p) >= 1 else None,
            "loading_pct": _r(100 * math.hypot(p, q) / sn, 1) if on and sn else None,
            "control": ("V" if v_control else "Q") if on else None,
            "voltage_setpoint_pu": _r(get(g, "usetp"), 3) if on and v_control else None,
            "synchronous_condenser": bool(on and abs(p) < 1.0),
        })
    for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
        on = _in_service(g)
        p = (get(g, "m:P:bus1", 0.0) or 0.0) if on else 0.0
        q = (get(g, "m:Q:bus1", 0.0) or 0.0) if on else 0.0
        sn = get(g, "sgn")
        fixed_q = get(g, "av_mode") == "constq"
        rows.append({
            "scenario": scenario, "unit": g.loc_name, "kind": "generator",
            "technology": technology(g.loc_name, res, technologies, static=True),
            "bus": terminal_of(get(g, "bus1")),
            "in_service": on, "P_MW": _r(p, 1), "Q_Mvar": _r(q, 1),
            "cos_phi": _r(p / math.hypot(p, q), 3) if on and abs(p) >= 1 else None,
            "loading_pct": _r(100 * math.hypot(p, q) / sn, 1) if on and sn else None,
            "control": ("Q" if fixed_q else "V") if on else None,
            "voltage_setpoint_pu": _r(get(g, "usetp"), 3) if on and not fixed_q else None,
            "synchronous_condenser": False,
        })
    for s in app.GetCalcRelevantObjects("*.ElmSvs"):
        on = _in_service(s)
        q = -(get(s, "m:Q:bus1", 0.0) or 0.0) if on else 0.0
        rows.append({"scenario": scenario, "unit": s.loc_name, "kind": "SVS",
                     "bus": terminal_of(get(s, "bus1")), "in_service": on,
                     "P_MW": 0.0, "Q_Mvar": _r(q, 1),
                     "voltage_setpoint_pu": _r(get(s, "usetp"), 3) if on else None})
    for x in app.GetCalcRelevantObjects("*.ElmXnet"):
        on = _in_service(x)
        rows.append({"scenario": scenario, "unit": x.loc_name, "kind": "external grid",
                     "bus": terminal_of(get(x, "bus1")), "in_service": on,
                     "P_MW": _r(get(x, "m:P:bus1", 0.0) if on else 0.0, 1),
                     "Q_Mvar": _r(get(x, "m:Q:bus1", 0.0) if on else 0.0, 1),
                     "voltage_setpoint_pu": _r(get(x, "usetp"), 3) if on else None})
    return pd.DataFrame(rows)


def loads_table(app, scenario: str, demand: Demand | None = None) -> pd.DataFrame:
    rows = []
    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        on = _in_service(ld)
        p = get(ld, "plini", 0.0) if on else 0.0
        q = get(ld, "qlini", 0.0) if on else 0.0
        rows.append({"scenario": scenario, "load": ld.loc_name,
                     "bus": terminal_of(get(ld, "bus1")),
                     "category": load_category(ld.loc_name, demand),
                     "P_MW": _r(p, 1), "Q_Mvar": _r(q, 1),
                     "cos_phi": _r(p / math.hypot(p, q), 3) if p else None})
    return pd.DataFrame(rows).sort_values("load", ignore_index=True)


SHUNT_COLUMNS = ["scenario", "shunt", "bus", "type", "kV", "Mvar_per_step", "steps_max",
                 "steps_active", "in_service", "Q_Mvar"]


def shunts_table(app, scenario: str) -> pd.DataFrame:
    """Shunts of the scenario: type, rated voltage, steps and the Q of the
    load flow, positive = injected (capacitor). PF gives `m:Q:bus1` < 0 for
    a capacitor, so the sign is changed (as for the SVS)."""
    rows = []
    for sh in app.GetCalcRelevantObjects("*.ElmShnt"):
        on = _in_service(sh)
        q = -(get(sh, "m:Q:bus1", 0.0) or 0.0) if on else 0.0
        rows.append({"scenario": scenario, "shunt": sh.loc_name,
                     "bus": terminal_of(get(sh, "bus1")), **shunt_ratings(sh),
                     "in_service": on, "Q_Mvar": _r(q, 1)})
    return pd.DataFrame(rows, columns=SHUNT_COLUMNS).sort_values("shunt", ignore_index=True)


def scenario_summary(scenario: str, dispatch: pd.DataFrame, loads: pd.DataFrame,
                     lf=None, technologies: Technologies | None = None) -> dict:
    """Balance of the scenario. Losses = generation + external grid - demand
    (the SVS give no P). `lf`: optional LoadFlowResult for voltages and
    loading. The technologies of `technologies.res` count as RES."""
    gen = dispatch[dispatch["kind"] == "generator"]
    is_res = gen["technology"].isin((technologies or Technologies()).res)
    conv = gen[~is_res]
    xnet = dispatch[dispatch["kind"] == "external grid"]
    p_dem, q_dem = loads["P_MW"].sum(), loads["Q_Mvar"].sum()
    p_gen = gen["P_MW"].sum()
    p_res = gen.loc[is_res, "P_MW"].sum()
    p_x = xnet["P_MW"].sum()
    condenser = (conv["synchronous_condenser"].astype("boolean").fillna(False).astype(bool)
                 if "synchronous_condenser" in conv else pd.Series(False, index=conv.index))
    row = {"scenario": scenario, "demand_MW": _r(p_dem, 1), "demand_Mvar": _r(q_dem, 1),
           "generation_MW": _r(p_gen, 1), "generation_Mvar": _r(gen["Q_Mvar"].sum(), 1),
           "conventional_MW": _r(conv["P_MW"].sum(), 1), "res_MW": _r(p_res, 1),
           "res_share_pct": _r(100 * p_res / p_dem, 1) if p_dem else None,
           "units_in_service": int((conv["in_service"].astype(bool) & ~condenser).sum()),
           "synchronous_condensers": int(condenser.sum()),
           "interconnection_MW": _r(p_x, 1),
           "interconnection_Mvar": _r(xnet["Q_Mvar"].sum(), 1),
           "svs_Mvar": _r(dispatch.loc[dispatch["kind"] == "SVS", "Q_Mvar"].sum(), 1),
           "losses_MW": _r(p_gen + p_x - p_dem, 1),
           "losses_pct": _r(100 * (p_gen + p_x - p_dem) / p_dem, 2) if p_dem else None}
    if lf is not None and not lf.buses.empty:
        row.update(u_min_pu=_r(lf.buses["u_pu"].min(), 4),
                   u_max_pu=_r(lf.buses["u_pu"].max(), 4))
    if lf is not None and not lf.branches.empty:
        row.update(max_loading_pct=_r(lf.branches["loading_pct"].iloc[0], 1),
                   max_loading_element=lf.branches["element"].iloc[0])
    return row
