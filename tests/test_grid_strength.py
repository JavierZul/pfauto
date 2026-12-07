"""Tests of pfauto.analysis.grid_strength (no PowerFactory)."""

import pytest

from pfauto.analysis import grid_strength as gs
from fake_pf import App, Obj, cub


def grid():
    a = Obj("132 A", "ElmTerm", uknom=132.0, outserv=0)
    b = Obj("400 B", "ElmTerm", uknom=400.0, outserv=0)
    gens = [
        Obj("Wind A1", "ElmGenstat", bus1=cub(a), sgn=100.0, cosn=0.95, ngnum=2, outserv=0,
            Ikss3PF=0.4),
        Obj("PV A2", "ElmGenstat", bus1=cub(a), sgn=50.0, cosn=1.0, ngnum=1, outserv=0),
        Obj("Wind B", "ElmGenstat", bus1=cub(b), sgn=1000.0, cosn=0.9, ngnum=1, outserv=0),
        Obj("Old", "ElmGenstat", bus1=cub(b), sgn=500.0, cosn=1.0, ngnum=1, outserv=1),
    ]
    return a, b, gens


def test_rated_p_and_points():
    a, b, gens = grid()
    assert gs.rated_p(gens[0]) == pytest.approx(190.0)
    points = gs.res_points(App(ElmGenstat=gens))
    assert [(p.bus, p.p_rated_mw, p.generators) for p in points] == [
        ("400 B", 900.0, ["Wind B"]), ("132 A", 240.0, ["PV A2", "Wind A1"])]
    assert points[1].kv == 132.0
    assert gs.has_contributions(App(ElmGenstat=gens))
    assert not gs.has_contributions(App(ElmGenstat=gens[1:]))


def test_scr_table_status_and_order():
    points = [gs.ResPoint("400 B", 400.0, ["Wind B"], 900.0),
              gs.ResPoint("132 A", 132.0, ["Wind A1"], 240.0)]
    t = gs.scr_table(points, {"400 B": 6000.0, "132 A": 720.0},
                     {"400 B": 5400.0, "132 A": 600.0}, scr_min=3.0)
    assert t["bus"].tolist() == ["132 A", "400 B"]            # weakest first
    assert t.iloc[0][["SCR_max", "SCR_min", "status"]].tolist() == [3.0, 2.5, gs.WEAK]
    assert t.iloc[1][["SCR_max", "SCR_min", "status"]].tolist() == [6.67, 6.0, gs.OK]
    assert list(t.columns) == gs.COLUMNS


def test_grid_strength_zeroes_own_contribution_and_restores(monkeypatch):
    a, b, gens = grid()
    runs = []

    def fake_run(app, options):
        own = gens[0].GetAttribute("Ikss3PF")
        runs.append((options["iopt_cur"], own))
        sk = {0: (1000.0, 8000.0), 1: (900.0, 7000.0)}[options["iopt_cur"]]
        a.SetAttribute("m:Skss", sk[0])
        b.SetAttribute("m:Skss", sk[1])
    monkeypatch.setattr(gs, "run_short_circuit", fake_run)
    t = gs.grid_strength(App(ElmGenstat=gens, ElmTerm=[a, b]), scr_min=4.0).set_index("bus")
    assert runs == [(0, 0.0), (1, 0.4)]          # contribution 0 during the max run only
    assert gens[0].GetAttribute("Ikss3PF") == 0.4
    assert t.loc["132 A", "SCR_min"] == 3.75 and t.loc["132 A", "status"] == gs.WEAK
    assert t.loc["400 B", "Skss_max_MVA"] == 8000.0
