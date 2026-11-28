"""Tests of pfauto.analysis.pruning and pfauto.models.temporary (no PowerFactory)."""

import pandas as pd
import pytest

from pfauto.analysis import pruning
from pfauto.models.temporary import restore_snapshot, snapshot, temporary_changes
from fake_pf import App, Obj


def gens():
    return [Obj(n, "ElmSym", outserv=0, pgini=0.0) for n in ("A", "B", "C")]


def fake_criterion(objs):
    """OK if at least 2 remain in service and B is still in service."""
    def evaluate(_app):
        on = [o.loc_name for o in objs if not o.GetAttribute("outserv")]
        viol = []
        if "B" not in on:
            viol.append({"element": "Bus X", "type": "bus", "value": 0.93, "unit": "pu",
                         "status": "LOW"})
        if len(on) < 2:
            viol.append({"element": "L1", "type": "line", "value": 91.0, "unit": "%",
                         "status": "OVERLOAD"})
        return pruning.Evaluation(not viol, pd.DataFrame(viol, columns=pruning.VIOLATION_COLUMNS))
    return evaluate


def test_temporary_restores_even_on_error():
    g = Obj("G", "ElmSym", outserv=0, pgini=100.0)
    with pytest.raises(ValueError):
        with temporary_changes() as t:
            t.set("x", g, "outserv", 1)
            t.set("x", g, "pgini", 0.0)
            raise ValueError
    assert (g.GetAttribute("outserv"), g.GetAttribute("pgini")) == (0, 100.0)


def test_temporary_keep():
    g = Obj("G", "ElmSym", outserv=0)
    with temporary_changes() as t:
        t.set("x", g, "outserv", 1)
        t.keep()
    assert g.GetAttribute("outserv") == 1
    assert t.table().iloc[0][["object", "old", "new"]].tolist() == ["G", 0, 1]


def test_one_by_one():
    objs = gens()
    initial, table = pruning.try_one_by_one(App(), objs, fake_criterion(objs), progress=None)
    assert initial.ok
    t = table.set_index("element")
    assert t["removable"].to_dict() == {"A": True, "B": False, "C": True}
    assert t.loc["B", "worst_violation"] == "LOW Bus X 0.93 pu"
    assert all(o.GetAttribute("outserv") == 0 for o in objs)


def test_one_by_one_skips_those_already_out():
    objs = gens()
    objs[0].SetAttribute("outserv", 1)
    _, table = pruning.try_one_by_one(App(), objs, fake_criterion(objs), progress=None)
    assert table.iloc[0]["worst_violation"] == "already out of service"
    assert objs[0].GetAttribute("outserv") == 1


def test_greedy_restores_by_default():
    objs = gens()
    steps, log = pruning.greedy_prune(App(), objs, fake_criterion(objs), progress=None)
    assert steps["removed"].tolist() == [True, False, False]   # not C: only B would remain
    assert steps.iloc[2]["worst_violation"].startswith("OVERLOAD L1")
    assert log["object"].tolist() == ["A"]
    assert all(o.GetAttribute("outserv") == 0 for o in objs)


def test_greedy_apply():
    objs = gens()
    pruning.greedy_prune(App(), objs, fake_criterion(objs), apply=True, progress=None)
    assert [o.GetAttribute("outserv") for o in objs] == [1, 0, 0]


def test_find_candidates_and_condensers():
    g1 = Obj("Gen 1", "ElmSym", outserv=0, pgini=1e-10)
    g2 = Obj("Gen 2", "ElmSym", outserv=0, pgini=300.0)
    g3 = Obj("Gen 3", "ElmSym", outserv=1, pgini=0.0)
    lne = Obj("L1", "ElmLne", outserv=0)
    app = App(ElmSym=[g1, g2, g3], ElmLne=[lne])
    assert pruning.synchronous_condensers(app) == [g1]
    assert pruning.find_candidates(app, ["L1", "Gen 2"]) == [lne, g2]
    with pytest.raises(KeyError, match="Not found: X"):
        pruning.find_candidates(app, ["X"])


def test_lf_criterion_does_not_converge():
    app = App()
    app.ldf.Execute = lambda: 1
    ev = pruning.lf_criterion()(app)
    assert not ev.ok and ev.worst == "NOT_CONVERGED base case"


def test_snapshot_detects_and_restores():
    g = Obj("G", "ElmSym", outserv=0, pgini=100.0, usetp=1.02)
    app = App(ElmSym=[g])
    snap = snapshot(app)
    g.SetAttribute("pgini", 150.0)
    changes = restore_snapshot(app, snap)
    assert [(c["attribute"], c["before"], c["after"]) for c in changes] == [("pgini", 100.0, 150.0)]
    assert g.GetAttribute("pgini") == 100.0
    assert restore_snapshot(app, snap) == []


def test_first_only_records_the_original():
    g = Obj("G", "ElmSym", pgini=100.0)
    with temporary_changes(first_only=True) as t:
        t.set("x", g, "pgini", 100.0)      # unchanged: not recorded
        t.set("x", g, "pgini", 120.0)
        t.set("x", g, "pgini", 130.0)
        assert len(t.rows) == 1 and g.GetAttribute("pgini") == 130.0
    assert g.GetAttribute("pgini") == 100.0
