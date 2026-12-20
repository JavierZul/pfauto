"""PF -> pandapower conversion with fake objects (no PowerFactory)."""

import math
import warnings

import pytest

pp = pytest.importorskip("pandapower")

from fake_pf import App, Obj, cub  # noqa: E402

from pfauto.export.pandapower_net import (ExportWarning, PPOptions,  # noqa: E402
                                          build_net, c_nf_per_km, compare_with_pf,
                                          open_switches,
                                          pp_losses, shunt_values, trafo3w_losses,
                                          transformer_3w,
                                          vkr_pct)
from pfauto.reference.analytic import solve_two_bus  # noqa: E402

KV, KM, R, X, P, Q = 132.0, 40.0, 0.061, 0.389, 120.0, 40.0


def _two_bus_grid(**extra):
    b1 = Obj("B1", "ElmTerm", uknom=KV, outserv=0)
    b2 = Obj("B2", "ElmTerm", uknom=KV, outserv=0)
    typ = Obj("Curlew", "TypLne", rline=R, xline=X, cline=0.0, bline=0.0, gline=0.0,
              sline=1.15, frnom=50.0)
    line = Obj("L1", "ElmLne", typ_id=typ, bus1=cub(b1), bus2=cub(b2), dline=KM,
               nlnum=1, fline=1.0, outserv=0)
    load = Obj("Load", "ElmLod", bus1=cub(b2), plini=P, qlini=Q, outserv=0)
    xnet = Obj("Xnet", "ElmXnet", bus1=cub(b1), usetp=1.0, phiini=0.0, outserv=0)
    objs = dict(ElmTerm=[b1, b2], ElmLne=[line], ElmLod=[load], ElmXnet=[xnet])
    objs.update(extra)
    return App(**objs), (b1, b2, line)


def _runpp(net):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pp.runpp(net, calculate_voltage_angles=True)


def test_vkr_and_capacitance():
    assert vkr_pct(900.0, 300.0) == pytest.approx(0.3)      # 400/132 kV, 300 MVA: R = 0.003 pu
    assert c_nf_per_km(0.011714, None) == pytest.approx(11.714)
    assert c_nf_per_km(None, 3.68) == pytest.approx(3.68 / (2 * math.pi * 50) * 1000)
    assert c_nf_per_km(None, None) == 0.0


def test_two_bus_matches_the_analytic_solution():
    app, _ = _two_bus_grid()
    net = build_net(app)
    _runpp(net)
    ref = solve_two_bus(KV, 1.0, R * KM, X * KM, P, Q)
    assert net.res_bus.vm_pu.iloc[1] == pytest.approx(ref["u2_pu"], abs=1e-6)
    assert pp_losses(net) == pytest.approx(ref["losses_p_mw"], rel=1e-4)
    assert net.res_ext_grid.p_mw.iloc[0] == pytest.approx(ref["p_slack_mw"], rel=1e-5)


def test_open_switch_disconnects_the_branch():
    app, (b1, b2, line) = _two_bus_grid()
    sw = Obj("Switch", "StaSwitch", on_off=0)
    line_cub = Obj("Cub", None, cterm=b2, obj_id=line)
    sw.GetParent = lambda: line_cub
    app._objs["StaSwitch"] = [sw]
    assert open_switches(app) == {("ElmLne", "L1"): {"B2"}}
    net = build_net(app)
    assert len(net.switch) == 1 and not net.switch.closed.iloc[0]
    assert net.switch.et.iloc[0] == "l"


def test_exclude_puts_out_of_service_and_warns_about_missing_names():
    app, _ = _two_bus_grid()
    net = build_net(app, PPOptions(exclude=("L1",)))
    assert not net.line.in_service.iloc[0]
    with pytest.raises(ValueError, match="do not exist"):
        build_net(app, PPOptions(exclude=("DoesNotExist",)))


def test_svs_changes_the_pf_sign():
    """PF: SVS Q > 0 = absorbs; pandapower: gen Q > 0 = injects."""
    app, (_, b2, _) = _two_bus_grid()
    svs = Obj("SVS", "ElmSvs", bus1=cub(b2), usetp=1.0, outserv=0,
              **{"c:Qmin": -50.0, "c:Qmax": 40.0})
    app._objs["ElmSvs"] = [svs]
    net = build_net(app)
    row = net.gen.iloc[0]
    assert (row.min_q_mvar, row.max_q_mvar) == (-40.0, 50.0)
    assert row.type == "SVS"


# ---------------------------------------------------------------------------
# Three-winding transformers, shunts and series elements
# ---------------------------------------------------------------------------

def _tr3_type(**extra):
    attrs = dict(strn3_h=100.0, strn3_m=60.0, strn3_l=40.0,
                 utrn3_h=132.0, utrn3_m=33.0, utrn3_l=11.0,
                 uktr3_h=12.0, uktr3_m=8.0, uktr3_l=15.0,
                 pcut3_h=300.0, pcut3_m=120.0, pcut3_l=200.0,
                 pfe=0.0, curm3=0.0, nt3ag_m=0.0, nt3ag_l=0.0,
                 n3tmn_h=0, n3tmx_h=0, n3tmn_m=0, n3tmx_m=0, n3tmn_l=0, n3tmx_l=0)
    attrs.update(extra)
    return Obj("TR3 type", "TypTr3", **attrs)


def test_transformer_3w_pairs_and_reference_power():
    """PF _h/_m/_l = HV-MV/MV-LV/LV-HV, as pandapower's hv/mv/lv; copper
    losses over the smaller rated power of each pair."""
    tr = Obj("T3", "ElmTr3", typ_id=_tr3_type())
    kw = transformer_3w(tr)
    assert (kw["vk_hv_percent"], kw["vk_mv_percent"], kw["vk_lv_percent"]) == (12.0, 8.0, 15.0)
    assert kw["vkr_hv_percent"] == pytest.approx(0.5)     # 300 kW / 60 MVA
    assert kw["vkr_mv_percent"] == pytest.approx(0.3)     # 120 kW / 40 MVA
    assert kw["vkr_lv_percent"] == pytest.approx(0.5)     # 200 kW / 40 MVA
    assert "tap_side" not in kw                           # no tap range


def test_transformer_3w_tap_from_the_load_flow_and_warning_for_a_second_tap():
    typ = _tr3_type(n3tmn_h=-8, n3tmx_h=8, n3tp0_h=0, du3tp_h=1.25,
                    n3tmn_m=-2, n3tmx_m=2, n3tp0_m=0)
    tr = Obj("T3", "ElmTr3", typ_id=typ, n3tap_h=1, n3tap_m=1, **{"c:n3tap_h": 3})
    with pytest.warns(ExportWarning, match="MV tap is left at neutral"):
        kw = transformer_3w(tr)
    assert (kw["tap_side"], kw["tap_pos"], kw["tap_min"], kw["tap_max"]) == ("hv", 3.0, -8.0, 8.0)
    assert kw["tap_step_percent"] == 1.25


def test_transformer_3w_hv_mv_equals_a_two_winding_transformer():
    """With the LV winding unloaded, HV -> MV behaves like a two-winding
    transformer with uk_h and Pcu_h on min(S_hv, S_mv)."""
    hv = Obj("HV", "ElmTerm", uknom=132.0, outserv=0)
    mv = Obj("MV", "ElmTerm", uknom=33.0, outserv=0)
    lv = Obj("LV", "ElmTerm", uknom=11.0, outserv=0)
    xnet = Obj("Xnet", "ElmXnet", bus1=cub(hv), usetp=1.0, phiini=0.0, outserv=0)
    load = Obj("Load", "ElmLod", bus1=cub(mv), plini=40.0, qlini=15.0, outserv=0)
    tr3 = Obj("T3", "ElmTr3", typ_id=_tr3_type(), bushv=cub(hv), busmv=cub(mv),
              buslv=cub(lv), outserv=0, nt3nm=1)
    net3 = build_net(App(ElmTerm=[hv, mv, lv], ElmTr3=[tr3], ElmXnet=[xnet], ElmLod=[load]))
    typ2 = Obj("TR2", "TypTr2", strn=60.0, utrn_h=132.0, utrn_l=33.0, uktr=12.0, pcutr=300.0,
               pfe=0.0, curmg=0.0, nt2ag=0.0, nntap0=0, ntpmn=0, ntpmx=0, dutap=0.0)
    tr2 = Obj("T2", "ElmTr2", typ_id=typ2, bushv=cub(hv), buslv=cub(mv), outserv=0, ntnum=1)
    net2 = build_net(App(ElmTerm=[hv, mv], ElmTr2=[tr2], ElmXnet=[xnet], ElmLod=[load]))
    _runpp(net3)
    _runpp(net2)
    assert net3.res_bus.vm_pu.iloc[1] == pytest.approx(net2.res_bus.vm_pu.iloc[1], abs=1e-6)
    assert pp_losses(net3) == pytest.approx(pp_losses(net2), rel=1e-4)


def test_shunts_capacitor_reactor_and_from_the_load_flow():
    b = Obj("B", "ElmTerm", uknom=132.0, outserv=0, **{"m:u": 1.02})
    cap = Obj("Cap", "ElmShnt", bus1=cub(b), shtype=2, ushnm=132.0, qcapn=10.0,
              ncapx=3, ncapa=2, outserv=0)
    rea = Obj("Rea", "ElmShnt", bus1=cub(b), shtype=1, ushnm=132.0, qrean=25.0,
              ncapx=1, ncapa=1, outserv=0)
    rlc = Obj("RLC", "ElmShnt", bus1=cub(b), shtype=0, ushnm=132.0, outserv=0,
              **{"m:Q:bus1": -20.808, "m:P:bus1": 0.1})
    assert shunt_values(cap) == dict(q_mvar=-10.0, vn_kv=132.0, step=2, max_step=3)
    assert shunt_values(rea)["q_mvar"] == 25.0
    assert shunt_values(rlc)["q_mvar"] == pytest.approx(-20.0)     # -20.808 / 1.02^2
    assert shunt_values(Obj("RLC2", "ElmShnt", bus1=cub(b), shtype=0, ushnm=132.0)) is None

    app, (_, b2, _) = _two_bus_grid()
    cap = Obj("Cap", "ElmShnt", bus1=cub(b2), shtype=2, ushnm=132.0, qcapn=10.0,
              ncapx=3, ncapa=2, outserv=0)
    lost = Obj("Lost", "ElmShnt", bus1=cub(b2), shtype=0, ushnm=132.0, outserv=0)
    app._objs["ElmShnt"] = [cap, lost]
    with pytest.warns(ExportWarning, match="Lost"):
        net = build_net(app)
    assert list(net.shunt.name) == ["Cap"]
    _runpp(net)
    u = net.res_bus.vm_pu.iloc[1]
    assert net.res_shunt.q_mvar.iloc[0] == pytest.approx(-20.0 * u ** 2, rel=1e-6)


def test_series_reactor_equals_a_line_and_bypassed_capacitor_is_a_switch():
    app, (b1, b2, line) = _two_bus_grid()
    reference = build_net(app)
    _runpp(reference)
    rea = Obj("SR", "ElmSind", bus1=cub(b1), bus2=cub(b2), rrea=R * KM, xrea=X * KM,
              ucn=132.0, Curn=1.0, outserv=0)
    app._objs["ElmLne"] = []
    app._objs["ElmSind"] = [rea]
    net = build_net(app)
    _runpp(net)
    assert net.res_bus.vm_pu.iloc[1] == pytest.approx(reference.res_bus.vm_pu.iloc[1], abs=1e-6)
    assert pp_losses(net) == pytest.approx(pp_losses(reference), rel=1e-5)

    cap = Obj("SC", "ElmScap", bus1=cub(b1), bus2=cub(b2), xcap=10.0, ucn=132.0, Curn=1.0,
              outserv=0, ibypassed=1)
    app._objs["ElmLne"] = [line]
    app._objs["ElmSind"] = []
    app._objs["ElmScap"] = [cap]
    net = build_net(app)
    assert net.impedance.empty
    assert net.switch.et.iloc[0] == "b" and net.switch.closed.iloc[0]
    cap._attrs["ibypassed"] = 0
    net = build_net(app)
    assert net.impedance.xft_pu.iloc[0] < 0               # capacitive


def test_comparison_includes_series_elements():
    app, (b1, b2, _) = _two_bus_grid()
    rea = Obj("SR", "ElmSind", bus1=cub(b1), bus2=cub(b2), rrea=1.0, xrea=10.0,
              ucn=132.0, Curn=0.5, outserv=0, **{"c:loading": 50.0})
    app._objs["ElmSind"] = [rea]
    net = build_net(app)
    _runpp(net)
    for b in (b1, b2):
        b._attrs["m:u"] = 1.0
    _, branches, _ = compare_with_pf(app, net)
    row = branches.set_index("element").loc["SR"]
    i_ka = max(net.res_impedance.i_from_ka.iloc[0], net.res_impedance.i_to_ka.iloc[0])
    assert row["type"] == "series"
    assert row["loading_pp_pct"] == pytest.approx(100 * i_ka / 0.5)


def test_star_point_tap_warns_and_magnetising_position():
    typ = _tr3_type(n3tmn_h=-8, n3tmx_h=8, n3tp0_h=0, du3tp_h=1.25, itapos=0, i3loc=0)
    tr = Obj("T3", "ElmTr3", typ_id=typ, n3tap_h=2)
    with pytest.warns(ExportWarning, match="star point"):
        transformer_3w(tr)
    typ._attrs["itapos"] = 1                     # tap at the terminals: exact, no warning
    with warnings.catch_warnings():
        warnings.simplefilter("error", ExportWarning)
        transformer_3w(tr)
    assert trafo3w_losses(App(ElmTr3=[tr])) == "star"
    assert trafo3w_losses(App()) == "hv"
