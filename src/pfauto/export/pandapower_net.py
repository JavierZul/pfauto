"""Conversion of the active PowerFactory network to pandapower.

It lets the network be used with pandapower-based tools (for example, LLM
assistants that accept the JSON of `pandapower.to_json`).

Model (active scenario; PF 2026 SP3, docs/verified_attributes.md):
- ElmTerm   -> bus (nominal kV, GPS and voltage limits).
- ElmLne    -> line (R/X/C per km of the TypLne, `nlnum` -> parallel,
  `fline` -> df). Type "cs" if the type name contains `cable_pattern`,
  otherwise "ol".
- ElmTr2    -> trafo (uk, Pcu, phase shift of the vector group, taps). The
  tap is the one computed by the PF load flow (`c:nntap`) if there are
  results; otherwise `nntap`. In pandapower it stays fixed: the automatic
  PF tap controllers are not exported.
- ElmSym    -> gen with Q limits `c:Qmin`/`c:Qmax` (Mvar) if it controls
  voltage; sgen with fixed Q (`qgini`) if it is `constq` (for example,
  synchronous condensers with fixed Q).
- ElmGenstat (RES) -> sgen with fixed Q, or gen if it controls voltage
  (variable cos phi).
- ElmSvs    -> gen with P = 0 and limits `c:Qmin`/`c:Qmax`. In PF the Q of
  an SVS depends on U^2; in pandapower the limit is fixed (that of the PF
  operating point), so away from that point it is approximate.
- Voltage setpoint of gens and SVS: see `voltage_setpoint`.
- Open cubicle switches (StaSwitch, per scenario): open switch on branches
  and out of service for the rest.
- ElmLod    -> load (constant P and Q, `plini`/`qlini`).
- ElmXnet   -> ext_grid (slack), with the interconnection limits.

The `poly_cost` costs are an assumption (`PPOptions.cost_mwh` per
technology) so that external dispatch tools (pandapower OPF) have something
to optimise; they do not come from the PF model.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.config import Design, Limits, Res, Technologies
from pfauto.export.tables import technology


def _f(x, default=0.0) -> float:
    return default if x is None else float(x)


def _in_service(obj) -> bool:
    return not get(obj, "outserv", 0)


def vkr_pct(pcu_kw: float, sn_mva: float) -> float:
    """Resistive part of the short-circuit voltage (%) from the copper
    losses: uk_r = Pcu / Sn."""
    return 100.0 * pcu_kw / (sn_mva * 1000.0) if sn_mva else 0.0


def c_nf_per_km(cline_uf: float | None, bline_us: float | None, f_hz: float = 50.0) -> float:
    """Capacitance in nF/km: `cline` (uF/km) if present; otherwise from
    B = 2 pi f C."""
    if cline_uf:
        return cline_uf * 1000.0
    if bline_us:
        return bline_us / (2 * math.pi * f_hz) * 1000.0
    return 0.0


def _q_limits(g, sn_mva: float, n: int) -> tuple[float, float]:
    """(Qmin, Qmax) in Mvar: those of the PF LF (`c:Qmin`/`c:Qmax`) or,
    without results, `q_min`/`q_max` in pu of Sn."""
    qmin, qmax = get(g, "c:Qmin"), get(g, "c:Qmax")
    if qmin is not None and qmax is not None:
        return float(qmin), float(qmax)
    return (_f(get(g, "q_min"), -1.0) * sn_mva * n,
            _f(get(g, "q_max"), 1.0) * sn_mva * n)


def voltage_setpoint(obj) -> float:
    """Voltage setpoint for pandapower: the PF voltage at the equipment's bus
    if there are LF results; otherwise `usetp`.

    It matches `usetp` except for equipment that PF left at its Q limit.
    With `usetp`, `runpp(enforce_q_lims=True)` fixes in the first pass the
    limit that is violated and does not revise it: with several nearby
    controllers (an SVS at 1.0 and a nearby generator at 1.05) it may end at
    the opposite limit from PF. With the PF voltage the operating point is the
    same and the equipment keeps controlling in the contingencies."""
    u = get(get(get(obj, "bus1"), "cterm"), "m:u")
    return float(u) if u else _f(get(obj, "usetp"), 1.0)


def open_switches(app) -> dict[tuple[str, str], set[str]]:
    """(class, element name) -> buses where its cubicle switch (StaSwitch) is
    open. Switches belong to the scenario: a scenario may disconnect step-up
    transformers or machines this way instead of with `outserv`."""
    opened: dict[tuple[str, str], set[str]] = {}
    for sw in app.GetCalcRelevantObjects("*.StaSwitch"):
        if get(sw, "on_off", 1):
            continue
        cub = sw.GetParent()
        elm, term = get(cub, "obj_id"), terminal_of(cub)
        if elm is not None and term is not None:
            opened.setdefault((elm.GetClassName(), elm.loc_name), set()).add(term)
    return opened


@dataclass
class PPOptions:
    """Options of the conversion. `exclude`: names of elements left out of
    service in pandapower (variants without touching the PF model).
    Costs in EUR/MWh (assumptions): `cost_mwh` per technology,
    `default_cost_mwh` for the others and `import_cost_mwh` for the external
    grid."""
    name: str = "PowerFactory export"
    exclude: tuple[str, ...] = ()
    lim: Limits | None = None
    design: Design | None = None
    res: Res | None = None
    technologies: Technologies | None = None
    cost_mwh: dict = field(default_factory=dict)
    default_cost_mwh: float = 50.0
    import_cost_mwh: float = 90.0


def build_net(app, options: PPOptions | None = None):
    """pandapower network equivalent to that of the active PF scenario.

    If there is a load flow in memory, its taps and Q limits are used.
    Returns the `pandapowerNet` (without running `runpp`).
    """
    import pandapower as pp   # deferred import: optional dependency [pp]

    op = options or PPOptions()
    lim = op.lim or Limits()
    cable_pattern = (op.design or Design()).cable_pattern.lower()
    exclude = set(op.exclude)
    used: set[str] = set()
    opened = open_switches(app)

    def active(obj) -> bool:
        """In service, not excluded and, for a single-connection element
        (generator, load...), with its switch closed."""
        if obj.loc_name in exclude:
            used.add(obj.loc_name)
            return False
        return _in_service(obj) and (obj.GetClassName(), obj.loc_name) not in opened

    def open_branch(obj, index: int, et: str):
        """Open switches of a branch -> open switches in pandapower."""
        for terminal in opened.get((obj.GetClassName(), obj.loc_name), ()):
            pp.create_switch(net, buses[terminal], index, et=et, closed=False,
                             name=f"{obj.loc_name} @ {terminal}")

    net = pp.create_empty_network(name=op.name, f_hz=50.0, sn_mva=100.0)
    buses: dict[str, int] = {}
    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        kv = _f(get(t, "uknom"))
        lat, lon = get(t, "GPSlat"), get(t, "GPSlon")
        geo = (float(lon), float(lat)) if lat and lon else None
        u_min, u_max = lim.voltage_range(kv)
        buses[t.loc_name] = pp.create_bus(
            net, vn_kv=kv, name=t.loc_name, geodata=geo, in_service=active(t),
            min_vm_pu=u_min, max_vm_pu=u_max)

    def bus(cubicle) -> int:
        return buses[terminal_of(cubicle)]

    for ln in app.GetCalcRelevantObjects("*.ElmLne"):
        typ = get(ln, "typ_id")
        f_hz = _f(get(typ, "frnom"), 50.0)
        is_cable = typ is not None and cable_pattern in typ.loc_name.lower()
        i = pp.create_line_from_parameters(
            net, bus(get(ln, "bus1")), bus(get(ln, "bus2")),
            length_km=_f(get(ln, "dline")),
            r_ohm_per_km=_f(get(typ, "rline")), x_ohm_per_km=_f(get(typ, "xline")),
            c_nf_per_km=c_nf_per_km(get(typ, "cline"), get(typ, "bline"), f_hz),
            g_us_per_km=_f(get(typ, "gline")),
            max_i_ka=_f(get(typ, "sline")), name=ln.loc_name,
            type="cs" if is_cable else "ol", pf_type=typ.loc_name if typ else None,
            in_service=active(ln), parallel=int(get(ln, "nlnum", 1) or 1),
            df=_f(get(ln, "fline"), 1.0), max_loading_percent=lim.loading_max_pct)
        open_branch(ln, i, "l")

    for tr in app.GetCalcRelevantObjects("*.ElmTr2"):
        typ = get(tr, "typ_id")
        sn = _f(get(typ, "strn"))
        tap = get(tr, "c:nntap")
        if tap is None:
            tap = get(tr, "nntap", 0)
        i = pp.create_transformer_from_parameters(
            net, bus(get(tr, "bushv")), bus(get(tr, "buslv")),
            sn_mva=sn, vn_hv_kv=_f(get(typ, "utrn_h")), vn_lv_kv=_f(get(typ, "utrn_l")),
            vkr_percent=vkr_pct(_f(get(typ, "pcutr")), sn), vk_percent=_f(get(typ, "uktr")),
            pfe_kw=_f(get(typ, "pfe")), i0_percent=_f(get(typ, "curmg")),
            shift_degree=30.0 * _f(get(typ, "nt2ag")),
            vector_group=get(typ, "vecgrp"),
            tap_side="lv" if get(typ, "tap_side") == 1 else "hv",
            tap_neutral=_f(get(typ, "nntap0")), tap_min=_f(get(typ, "ntpmn")),
            tap_max=_f(get(typ, "ntpmx")), tap_step_percent=_f(get(typ, "dutap")),
            tap_pos=float(tap), tap_changer_type="Ratio",
            in_service=active(tr), name=tr.loc_name,
            parallel=int(get(tr, "ntnum", 1) or 1),
            max_loading_percent=lim.loading_max_pct)
        open_branch(tr, i, "t")

    def cost(index: int, element: str, tech: str | None):
        pp.create_poly_cost(net, index, element,
                            cp1_eur_per_mw=op.cost_mwh.get(tech, op.default_cost_mwh))

    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        typ = get(g, "typ_id")
        n = int(get(g, "ngnum", 1) or 1)
        sn = _f(get(typ, "sgn")) * n
        p = _f(get(g, "pgini"))
        p = 0.0 if abs(p) < 1e-6 else p
        tech = technology(g.loc_name, op.res, op.technologies)
        kind = "condenser" if abs(p) < 1.0 else tech
        p_max = sn * _f(get(typ, "cosn"), 1.0)
        if get(g, "av_mode") == "constv":
            qmin, qmax = _q_limits(g, _f(get(typ, "sgn")), n)
            i = pp.create_gen(net, bus(get(g, "bus1")), p_mw=p,
                              vm_pu=voltage_setpoint(g), sn_mva=sn, name=g.loc_name,
                              min_q_mvar=qmin, max_q_mvar=qmax, min_p_mw=0.0, max_p_mw=p_max,
                              type=kind, in_service=active(g), controllable=True)
            cost(i, "gen", tech)
        else:
            pp.create_sgen(net, bus(get(g, "bus1")), p_mw=p,
                           q_mvar=_f(get(g, "qgini")), sn_mva=sn, name=g.loc_name,
                           type=kind, in_service=active(g), min_p_mw=0.0,
                           max_p_mw=p_max, controllable=False)

    for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
        n = int(get(g, "ngnum", 1) or 1)
        sgn = _f(get(g, "sgn"))
        sn = sgn * n
        p = _f(get(g, "pgini"))
        tech = technology(g.loc_name, op.res, op.technologies, static=True)
        p_max = sn * _f(get(g, "cosn"), 1.0)
        if get(g, "av_mode") == "constv":
            qmin, qmax = _q_limits(g, sgn, n)
            pp.create_gen(net, bus(get(g, "bus1")), p_mw=p,
                          vm_pu=voltage_setpoint(g), sn_mva=sn, name=g.loc_name,
                          min_q_mvar=qmin, max_q_mvar=qmax, min_p_mw=0.0, max_p_mw=p_max,
                          type=tech, in_service=active(g), controllable=False)
        else:
            pp.create_sgen(net, bus(get(g, "bus1")), p_mw=p,
                           q_mvar=_f(get(g, "qgini")), sn_mva=sn, name=g.loc_name,
                           type=tech, in_service=active(g), min_p_mw=0.0, max_p_mw=p_max,
                           controllable=False)

    for s in app.GetCalcRelevantObjects("*.ElmSvs"):
        qmin, qmax = get(s, "c:Qmin"), get(s, "c:Qmax")
        if qmin is None or qmax is None:
            # Without LF: capacitive = nxcap * |qmin|, inductive = qmax (Mvar)
            cap = abs(_f(get(s, "qmin"))) * int(get(s, "nxcap", 1) or 1)
            qmin, qmax = -_f(get(s, "qmax")), cap
        else:
            # PF convention for the SVS: Q > 0 absorbs; in pandapower, gen Q > 0 injects.
            qmin, qmax = -float(qmax), -float(qmin)
            qmin, qmax = min(qmin, qmax), max(qmin, qmax)
        pp.create_gen(net, bus(get(s, "bus1")), p_mw=0.0,
                      vm_pu=voltage_setpoint(s), name=s.loc_name,
                      min_q_mvar=qmin, max_q_mvar=qmax, min_p_mw=0.0, max_p_mw=0.0,
                      type="SVS", in_service=active(s), controllable=False)

    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        pp.create_load(net, bus(get(ld, "bus1")), p_mw=_f(get(ld, "plini")),
                       q_mvar=_f(get(ld, "qlini")), name=ld.loc_name,
                       in_service=active(ld), controllable=False)

    p_x = lim.interconnection_p_mw if lim.interconnection_p_mw is not None else math.nan
    q_x = lim.interconnection_q_mvar if lim.interconnection_q_mvar is not None else math.nan
    for x in app.GetCalcRelevantObjects("*.ElmXnet"):
        i = pp.create_ext_grid(
            net, bus(get(x, "bus1")), vm_pu=_f(get(x, "usetp"), 1.0),
            va_degree=_f(get(x, "phiini")), name=x.loc_name, in_service=active(x),
            s_sc_max_mva=get(x, "snss"),
            max_p_mw=p_x, min_p_mw=-p_x, max_q_mvar=q_x, min_q_mvar=-q_x)
        pp.create_poly_cost(net, i, "ext_grid", cp1_eur_per_mw=op.import_cost_mwh)

    missing = exclude - used
    if missing:
        raise ValueError(f"Excluded elements that do not exist in the network: {sorted(missing)}")
    return net


# ---------------------------------------------------------------------------
# Comparison with the PF load flow
# ---------------------------------------------------------------------------

def pp_losses(net) -> float:
    """P losses (MW) in lines and transformers after `runpp`."""
    return float(net.res_line.pl_mw.sum() + net.res_trafo.pl_mw.sum())


def compare_with_pf(app, net) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Compare a `runpp` already run with the PF load flow in memory.

    Returns (buses, branches, summary).
    """
    u_pf = {t.loc_name: get(t, "m:u") for t in app.GetCalcRelevantObjects("*.ElmTerm")}
    b = net.bus[["name"]].join(net.res_bus[["vm_pu"]])
    b["u_pf_pu"] = b["name"].map(u_pf)
    b = b.dropna(subset=["u_pf_pu", "vm_pu"])
    b["du_pu"] = b["vm_pu"] - b["u_pf_pu"]
    buses = b.rename(columns={"name": "bus", "vm_pu": "u_pp_pu"})

    loading_pf = {o.loc_name: get(o, "c:loading")
                  for cls in ("ElmLne", "ElmTr2")
                  for o in app.GetCalcRelevantObjects(f"*.{cls}")}
    branches = pd.concat([
        net.line[["name"]].join(net.res_line[["loading_percent"]]).assign(type="line"),
        net.trafo[["name"]].join(net.res_trafo[["loading_percent"]]).assign(type="transformer"),
    ], ignore_index=True)
    branches["loading_pf_pct"] = branches["name"].map(loading_pf)
    branches = branches.dropna(subset=["loading_pf_pct", "loading_percent"])
    branches["dloading_pct"] = branches["loading_percent"] - branches["loading_pf_pct"]
    branches = branches.rename(columns={"name": "element", "loading_percent": "loading_pp_pct"})

    losses_pf = None
    for grid in app.GetCalcRelevantObjects("*.ElmNet"):
        losses_pf = get(grid, "c:LossP", losses_pf)
    x = net.res_ext_grid
    xpf = [(get(o, "m:P:bus1"), get(o, "m:Q:bus1"))
           for o in app.GetCalcRelevantObjects("*.ElmXnet") if _in_service(o)]
    summary = {
        "losses_pp_MW": round(pp_losses(net), 2),
        "losses_pf_MW": None if losses_pf is None else round(float(losses_pf), 2),
        "max_abs_du_pu": round(float(buses["du_pu"].abs().max()), 4),
        "max_abs_dloading_pct": round(float(branches["dloading_pct"].abs().max()), 2),
        "u_min_pp_pu": round(float(buses["u_pp_pu"].min()), 4),
        "u_max_pp_pu": round(float(buses["u_pp_pu"].max()), 4),
        "max_loading_pp_pct": round(float(branches["loading_pp_pct"].max()), 1),
        "ext_grid_pp_MW": round(float(x.p_mw.sum()), 1),
        "ext_grid_pp_Mvar": round(float(x.q_mvar.sum()), 1),
        "ext_grid_pf_MW": round(sum(_f(p) for p, _ in xpf), 1),
        "ext_grid_pf_Mvar": round(sum(_f(q) for _, q in xpf), 1),
    }
    return (buses.sort_values("du_pu", key=abs, ascending=False, ignore_index=True),
            branches.sort_values("dloading_pct", key=abs, ascending=False, ignore_index=True),
            summary)
