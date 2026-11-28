"""Tests of pfauto.calculations.opf (no PowerFactory)."""

import pandas as pd
import pytest

from pfauto.calculations import opf as O
from pfauto.calculations.opf import compare_dispatches, run_opf
from pfauto.config import Limits
from pfauto.models.temporary import temporary_changes
from fake_pf import App, Obj


def test_opf_restores_setpoints_and_options():
    g = Obj("G", "ElmSym", outserv=0, pgini=100.0)
    opf = Obj("opf", "ComOpf", iopt_obj="cst")

    def execute():                      # an OPF that writes to the model
        g.SetAttribute("pgini", 80.0)
        return 0
    opf.Execute = execute
    app = App(ElmSym=[g])
    app.GetFromStudyCase = lambda cls: opf
    r = run_opf(app, {"iopt_obj": "los"})
    assert r.ok and r.model_changes[0]["after"] == 80.0
    assert g.GetAttribute("pgini") == 100.0 and opf.GetAttribute("iopt_obj") == "cst"


def test_default_options_minimum_losses():
    """Without options: AC, minimum losses, generator P/Q controls, no taps;
    the study case options are restored afterwards."""
    assert O.LOSS_OPTIONS["iopt_ACDC"] == 0 and O.LOSS_OPTIONS["iopt_obj"] == "los"
    assert O.LOSS_OPTIONS["iopt_pd"] == O.LOSS_OPTIONS["iopt_qd"] == 1
    assert O.LOSS_OPTIONS["iopt_trf"] == 0
    opf = Obj("opf", "ComOpf", **{a: None for a in O.LOSS_OPTIONS})
    for a, v in O.LOSS_OPTIONS.items():          # study case with the opposite settings
        opf.SetAttribute(a, "cst" if isinstance(v, str) else 1 - v)
    before = {a: opf.GetAttribute(a) for a in O.LOSS_OPTIONS}
    seen = {}

    def execute():
        seen.update({a: opf.GetAttribute(a) for a in O.LOSS_OPTIONS})
        return 0
    opf.Execute = execute
    app = App()
    app.GetFromStudyCase = lambda cls: opf
    assert run_opf(app).ok
    assert seen == O.LOSS_OPTIONS
    assert {a: opf.GetAttribute(a) for a in O.LOSS_OPTIONS} == before


def test_compare_dispatches():
    manual = pd.DataFrame({"unit": ["A", "B"], "kind": ["generator"] * 2,
                           "P_MW": [100.0, 300.0], "Q_Mvar": [10.0, 20.0]})
    optimal = pd.DataFrame({"unit": ["A", "B"], "P_MW": [150.0, 240.0], "Q_Mvar": [0.0, 25.0]})
    t = compare_dispatches(manual, optimal)
    assert t["unit"].tolist() == ["B", "A"] and t["dP_MW"].tolist() == [-60.0, 50.0]


def _opf_grid():
    b1 = Obj("400 A", "ElmTerm", uknom=400.0, outserv=0)
    b2 = Obj("132 B", "ElmTerm", uknom=132.0, outserv=0)
    lne = Obj("L1", "ElmLne", maxload=100.0)
    xn = Obj("XN", "ElmXnet")
    g1 = Obj("G1", "ElmSym", outserv=0, ictpg=0, ictqg=0)
    g2 = Obj("G2", "ElmSym", outserv=0, ictpg=0, ictqg=0)
    w = Obj("W", "ElmGenstat", sgn=100.0, ictpg=0, ictqg=0)
    opf = Obj("opf", "ComOpf", iopt_trf=0)
    app = App(ElmTerm=[b1, b2], ElmLne=[lne], ElmXnet=[xn], ElmSym=[g1, g2], ElmGenstat=[w])
    app.GetFromStudyCase = lambda cls: opf
    lp = pd.DataFrame({"P_min_MW": [40.0, 10.0], "P_max_MW": [100.0, 50.0]}, index=["G1", "G2"])
    lim = Limits(loading_max_pct=80.0, interconnection_p_mw=800.0, interconnection_q_mvar=200.0)
    return app, opf, lim, b1, b2, lne, xn, g1, g2, w, lp


def test_prepare_limits_and_levels():
    app, opf, lim, b1, b2, lne, xn, g1, g2, w, lp = _opf_grid()
    with temporary_changes() as t:
        O.prepare_limits(t, app, lim)
        assert lne.GetAttribute("maxload") == 80.0
        assert (b2.GetAttribute("vmin"), b2.GetAttribute("vmax")) == (0.95, 1.05)
        assert (xn.GetAttribute("cQ_min"), xn.GetAttribute("Pmax_uc")) == (-200.0, 800.0)
        assert g1.GetAttribute("ictqg") == 1
        O.configure_level(t, app, "A", {"G1": g1, "G2": g2}, {"G1": 60.0, "G2": 0.0}, lp,
                          {"W": w}, {"W": 80.0})
        assert (g1.GetAttribute("ictpg"), g1.GetAttribute("Pmin_uc"), g2.GetAttribute("ictpg")) == (1, 40.0, 0)
        assert opf.GetAttribute("iopt_trf") == 0 and w.GetAttribute("ictqg") == 0
        O.configure_level(t, app, "E", {"G1": g1, "G2": g2}, {"G1": 60.0, "G2": 0.0}, lp,
                          {"W": w}, {"W": 80.0})
        assert (g2.GetAttribute("ictpg"), g2.GetAttribute("Pmin_uc")) == (1, 0.0)
        assert opf.GetAttribute("iopt_trf") == 1
        assert w.GetAttribute("q_max") == pytest.approx(0.8 * 0.32868, abs=1e-4)   # tan(acos 0.95)
        assert (w.GetAttribute("ictpg"), w.GetAttribute("Pmax_uc")) == (1, 80.0)
    assert lne.GetAttribute("maxload") == 100.0 and g2.GetAttribute("ictpg") == 0


def test_opf_by_levels_picks_the_first_that_complies():
    app, opf, lim, b1, b2, lne, xn, g1, g2, w, lp = _opf_grid()
    for b in (b1, b2):
        b.SetAttribute("ciEnergized", 1)
        b.SetAttribute("m:u", 1.0)
    lne.SetAttribute("outserv", 0)
    attempts = []

    def execute():                     # A does not converge; B converges overloaded; C complies
        level = "ABC"[len(attempts)]
        attempts.append(level)
        lne.SetAttribute("c:loading", 90.0 if level == "B" else 70.0)
        return 1 if level == "A" else 0
    opf.Execute = execute
    for g in (g1, g2):
        g.SetAttribute("m:P:bus1", 30.0)
    r = O.opf_by_levels(app, {"G1": g1, "G2": g2}, {"G1": 60.0}, lp, {}, {}, lim, "ABCD")
    assert attempts == ["A", "B", "C"] and r["level"] == "C" and r["violations"] == 0
    assert r["below_min_technical"] == "G1"           # 30 < 40 (informative only in A-C)
