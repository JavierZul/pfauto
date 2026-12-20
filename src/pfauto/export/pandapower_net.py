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
- ElmTr3    -> trafo3w (see `transformer_3w`). uk and copper losses per
  pair (PF `_h` = HV-MV, `_m` = MV-LV, `_l` = LV-HV, the same order as
  pandapower's `vk_hv/mv/lv_percent`), each referred to the smaller rated
  power of its pair. pandapower has one tap changer per trafo3w: the winding
  with a tap range is exported (HV first) and the others stay at neutral.
  The tap is exported at the terminals (pandapower `tap_at_star_point`
  False): it matches PF exactly when the type has the tap at the terminals
  (`TypTr3.itapos` = 1). With PF's default, the tap at the star point
  (`itapos` = 0), an off-neutral tap leaves a small difference (0.003 pu
  with +2 steps of 1.25 %; pandapower's own star-point tap was 0.025 pu off)
  and an `ExportWarning`. Where PF puts the magnetising branch (`i3loc`) is
  given by `trafo3w_losses(app)`, to pass to `runpp` (verified 2026-12-20).
- ElmShnt   -> shunt (see `shunt_values`): capacitor `-qcapn` and reactor
  `qrean` Mvar per step at the rated voltage `ushnm`, with `ncapa` of
  `ncapx` steps. Other shunt types (R-L-C) are taken from the PF load flow
  as one fixed step, or skipped with a warning if there is none.
- ElmSind / ElmScap -> impedance (series reactor R + jX; series capacitor
  -jX). A bypassed series capacitor (`ibypassed`) becomes a closed
  bus-bus switch.

Anything approximated or left out is reported with an `ExportWarning`
(`warnings.warn`), which `pfauto export-pandapower` prints.

The `poly_cost` costs are an assumption (`PPOptions.cost_mwh` per
technology) so that external dispatch tools (pandapower OPF) have something
to optimise; they do not come from the PF model.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field

import pandas as pd

from pfauto.attributes import get, terminal_of
from pfauto.config import Design, Limits, Res, Technologies
from pfauto.export.tables import technology


class ExportWarning(UserWarning):
    """Something of the PF model that the pandapower network approximates or
    leaves out."""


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


WINDINGS = {"h": "hv", "m": "mv", "l": "lv"}
TAP_AT_STAR_POINT = 0          # TypTr3.itapos: 0 = star point, 1 = terminals
# TypTr3.i3loc (position of the magnetising branch: "Star Point:HV-Side:
# MV-Side:LV-Side"; 0 verified) -> pandapower runpp(trafo3w_losses=...)
MAGNETISING_POSITION = {0: "star", 1: "hv", 2: "mv", 3: "lv"}


def trafo3w_losses(app) -> str:
    """Value of pandapower's `runpp(trafo3w_losses=...)` that matches where PF
    puts the magnetising branch of the three-winding transformers (`i3loc`
    of their types). pandapower takes one value for the whole network: if
    the types differ, the most common one; "hv" (pandapower's default) if
    there are none."""
    found = [MAGNETISING_POSITION.get(get(get(tr, "typ_id"), "i3loc"))
             for tr in app.GetCalcRelevantObjects("*.ElmTr3")]
    found = [f for f in found if f is not None]
    return max(set(found), key=found.count) if found else "hv"


def transformer_3w(tr) -> dict:
    """Keyword arguments of `pandapower.create_transformer3w_from_parameters`
    for an ElmTr3 (without buses, name, service state and loading limit).

    Attribute names: docs/verified_attributes.md (TypTr3/ElmTr3). The tap is
    the one computed by the PF load flow (`c:n3tap_<w>`) if there are
    results; otherwise the input `n3tap_<w>`.
    """
    typ = get(tr, "typ_id")
    sn = {w: _f(get(typ, f"strn3_{w}")) for w in WINDINGS}
    # PF pairs: _h = HV-MV, _m = MV-LV, _l = LV-HV
    ref = {"h": min(sn["h"], sn["m"]), "m": min(sn["m"], sn["l"]), "l": min(sn["l"], sn["h"])}
    kw = {f"vn_{p}_kv": _f(get(typ, f"utrn3_{w}")) for w, p in WINDINGS.items()}
    kw.update({f"sn_{p}_mva": sn[w] for w, p in WINDINGS.items()})
    kw.update({f"vk_{p}_percent": _f(get(typ, f"uktr3_{w}")) for w, p in WINDINGS.items()})
    kw.update({f"vkr_{p}_percent": vkr_pct(_f(get(typ, f"pcut3_{w}")), ref[w])
               for w, p in WINDINGS.items()})
    kw.update(pfe_kw=_f(get(typ, "pfe")), i0_percent=_f(get(typ, "curm3")),
              shift_mv_degree=30.0 * _f(get(typ, "nt3ag_m")),
              shift_lv_degree=30.0 * _f(get(typ, "nt3ag_l")))

    with_range = [w for w in WINDINGS
                  if _f(get(typ, f"n3tmx_{w}")) != _f(get(typ, f"n3tmn_{w}"))]
    if not with_range:
        return kw
    w = with_range[0]

    def position(winding):
        pos = get(tr, f"c:n3tap_{winding}")
        return _f(get(tr, f"n3tap_{winding}")) if pos is None else float(pos)

    if position(w) != _f(get(typ, f"n3tp0_{w}")) and get(typ, "itapos") == TAP_AT_STAR_POINT:
        warnings.warn(f"{tr.loc_name}: PF models the tap at the star point (TypTr3 itapos 0); "
                      "pandapower gets it at the terminals, so voltages can differ by a few "
                      "thousandths of a pu", ExportWarning, stacklevel=2)
    for other in with_range[1:]:
        if position(other) != _f(get(typ, f"n3tp0_{other}")):
            warnings.warn(f"{tr.loc_name}: pandapower keeps one tap changer per three-winding "
                          f"transformer; the {WINDINGS[other].upper()} tap is left at neutral",
                          ExportWarning, stacklevel=2)
    kw.update(tap_side=WINDINGS[w], tap_pos=position(w),
              tap_neutral=_f(get(typ, f"n3tp0_{w}")), tap_min=_f(get(typ, f"n3tmn_{w}")),
              tap_max=_f(get(typ, f"n3tmx_{w}")), tap_step_percent=_f(get(typ, f"du3tp_{w}")),
              tap_changer_type="Ratio")
    return kw


# ElmShnt.shtype (docs/verified_attributes.md): 1 = R-L (reactor), 2 = C
# (capacitor); 0 = R-L-C and 3, 4 are not read from their data.
SHUNT_REACTOR, SHUNT_CAPACITOR = 1, 2


def shunt_values(sh) -> dict | None:
    """Keyword arguments of `pandapower.create_shunt` for an ElmShnt (without
    bus, name and service state), or None if it cannot be exported.

    pandapower: Q > 0 = absorbed (reactor), per step, at `vn_kv`. A capacitor
    gives `-qcapn` and a reactor `qrean`, with `ncapa` steps in service of
    `ncapx`. Other types are taken from the PF load flow (`m:P:bus1`,
    `m:Q:bus1` at the bus voltage, scaled to the rated voltage) as one step.
    """
    kind = get(sh, "shtype")
    vn = _f(get(sh, "ushnm"))
    steps = int(_f(get(sh, "ncapa"), 1.0))
    max_steps = max(int(_f(get(sh, "ncapx"), 1.0)), steps, 1)
    if kind == SHUNT_CAPACITOR:
        return dict(q_mvar=-_f(get(sh, "qcapn")), vn_kv=vn, step=steps, max_step=max_steps)
    if kind == SHUNT_REACTOR:
        return dict(q_mvar=_f(get(sh, "qrean")), vn_kv=vn, step=steps, max_step=max_steps)
    terminal = get(get(sh, "bus1"), "cterm")
    u, q = get(terminal, "m:u"), get(sh, "m:Q:bus1")
    if not u or q is None or not vn:
        return None
    scale = (vn / (float(u) * _f(get(terminal, "uknom")))) ** 2
    return dict(q_mvar=float(q) * scale, p_mw=_f(get(sh, "m:P:bus1")) * scale, vn_kv=vn,
                step=1, max_step=1)


def series_rated_mva(obj) -> float:
    """Rated power of a series reactor or capacitor, sqrt(3) * ucn * Curn
    (MVA); 100 if the ratings are missing (it is only the per-unit base)."""
    sn = math.sqrt(3) * _f(get(obj, "ucn")) * _f(get(obj, "Curn"))
    return sn or 100.0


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

    for tr in app.GetCalcRelevantObjects("*.ElmTr3"):
        i = pp.create_transformer3w_from_parameters(
            net, bus(get(tr, "bushv")), bus(get(tr, "busmv")), bus(get(tr, "buslv")),
            **transformer_3w(tr), name=tr.loc_name, in_service=active(tr),
            max_loading_percent=lim.loading_max_pct)
        open_branch(tr, i, "t3")
        if int(get(tr, "nt3nm", 1) or 1) > 1:
            warnings.warn(f"{tr.loc_name}: {get(tr, 'nt3nm')} parallel units in PF, one in "
                          "pandapower (trafo3w has no 'parallel')", ExportWarning, stacklevel=2)

    for s in app.GetCalcRelevantObjects("*.ElmSind"):
        pp.create_series_reactor_as_impedance(
            net, bus(get(s, "bus1")), bus(get(s, "bus2")), r_ohm=_f(get(s, "rrea")),
            x_ohm=_f(get(s, "xrea")), sn_mva=series_rated_mva(s), name=s.loc_name,
            in_service=active(s))

    for c in app.GetCalcRelevantObjects("*.ElmScap"):
        a, b = bus(get(c, "bus1")), bus(get(c, "bus2"))
        if get(c, "ibypassed", 0) and active(c):
            pp.create_switch(net, a, b, et="b", closed=True, name=f"{c.loc_name} (bypassed)")
            continue
        pp.create_series_reactor_as_impedance(
            net, a, b, r_ohm=0.0, x_ohm=-_f(get(c, "xcap")), sn_mva=series_rated_mva(c),
            name=c.loc_name, in_service=active(c))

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

    skipped = []
    for sh in app.GetCalcRelevantObjects("*.ElmShnt"):
        values = shunt_values(sh)
        if values is None:
            skipped.append(sh.loc_name)
            continue
        pp.create_shunt(net, bus(get(sh, "bus1")), **values, name=sh.loc_name,
                        in_service=active(sh))
    if skipped:
        warnings.warn(f"Shunts of a type other than capacitor or reactor, without load-flow "
                      f"results, left out: {skipped}", ExportWarning, stacklevel=2)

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
    """P losses (MW) in lines, transformers (two and three windings) and
    series elements after `runpp`."""
    return float(sum(net[f"res_{table}"].pl_mw.sum()
                     for table in ("line", "trafo", "trafo3w", "impedance")
                     if f"res_{table}" in net))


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
                  for cls in ("ElmLne", "ElmTr2", "ElmTr3", "ElmSind", "ElmScap")
                  for o in app.GetCalcRelevantObjects(f"*.{cls}")}
    parts = [
        net.line[["name"]].join(net.res_line[["loading_percent"]]).assign(type="line"),
        net.trafo[["name"]].join(net.res_trafo[["loading_percent"]]).assign(type="transformer"),
    ]
    if len(net.trafo3w):
        parts.append(net.trafo3w[["name"]].join(net.res_trafo3w[["loading_percent"]])
                     .assign(type="transformer_3w"))
    if len(net.impedance):
        # PF c:loading of a series element = I / Curn
        rated_ka = {o.loc_name: _f(get(o, "Curn"))
                    for cls in ("ElmSind", "ElmScap")
                    for o in app.GetCalcRelevantObjects(f"*.{cls}")}
        imp = net.impedance[["name"]].join(net.res_impedance[["i_from_ka", "i_to_ka"]])
        ka = imp["name"].map(rated_ka)
        imp["loading_percent"] = (100 * imp[["i_from_ka", "i_to_ka"]].max(axis=1)
                                  / ka.where(ka > 0))
        parts.append(imp[["name", "loading_percent"]].assign(type="series"))
    branches = pd.concat(parts, ignore_index=True)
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
