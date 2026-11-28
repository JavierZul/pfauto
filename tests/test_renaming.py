from fake_pf import Obj

from pfauto.models import renaming as nm


def test_plan_and_apply():
    a, b, c = Obj("Line(1)"), Obj("OHL132 X-Y"), Obj("Line(2)")
    objs = {"ElmLne": [a, b, c]}
    table = [("ElmLne", "Line(1)", "OHL132 A-B"),   # renamed
             ("ElmLne", "Line(9)", "OHL132 X-Y"),   # already done
             ("ElmLne", "Line(2)", "Line(2)"),      # unchanged
             ("ElmLne", "Line(7)", "OHL132 Z-W")]   # does not exist
    actions = nm.plan(objs, table)
    assert [x.status for x in actions] == [nm.RENAME, nm.DONE, nm.UNCHANGED, nm.MISSING]
    assert [x.new for x in nm.apply(actions)] == ["OHL132 A-B"]
    assert a.loc_name == "OHL132 A-B"
    # Idempotent
    assert all(x.status != nm.RENAME for x in nm.plan(objs, table))


def test_conflict_if_the_new_name_is_taken():
    objs = {"ElmLne": [Obj("Line(1)"), Obj("OHL132 A-B")]}
    actions = nm.plan(objs, [("ElmLne", "Line(1)", "OHL132 A-B")])
    assert actions[0].status == nm.CONFLICT


def test_swap_allowed():
    # The new name belongs to another object that is also renamed
    objs = {"ElmLne": [Obj("A"), Obj("B")]}
    actions = nm.plan(objs, [("ElmLne", "A", "B"), ("ElmLne", "B", "C")])
    assert actions[0].status == nm.RENAME
