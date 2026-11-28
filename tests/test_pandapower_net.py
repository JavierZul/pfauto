"""PF -> pandapower conversion with fake objects (no PowerFactory)."""

import math
import warnings

import pytest

pp = pytest.importorskip("pandapower")

from fake_pf import App, Obj, cub  # noqa: E402

from pfauto.export.pandapower_net import (PPOptions, c_nf_per_km,  # noqa: E402
                                          build_net, open_switches,
                                          pp_losses, vkr_pct)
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
