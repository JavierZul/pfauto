"""Tests of the operation scenarios (pfauto.project) with fake objects."""

import pytest

from pfauto.config import Protection, protection
from pfauto.project import (
    activate_scenario, check_write_allowed, iter_scenarios, list_scenarios,
    save_active_scenario)
from fake_pf import Obj


class Scenario(Obj):
    def __init__(self, name, app):
        super().__init__(name)
        self._app = app
        self.saves = 0

    def Activate(self):
        if self._app.active is self:     # like PowerFactory: error if already active
            return 1
        self._app.active = self
        return 0

    def Deactivate(self):
        self._app.active = None
        return 0

    def Save(self):
        self.saves += 1


class Folder:
    def __init__(self, contents):
        self._contents = contents

    def GetContents(self, pattern, recursive=0):
        return self._contents


class ScenarioApp:
    def __init__(self, names, active=None):
        self.scenarios = [Scenario(n, self) for n in names]
        self.active = next((e for e in self.scenarios if e.loc_name == active), None)

    def GetProjectFolder(self, key):
        return Folder(self.scenarios) if key == "scen" else None

    def GetActiveScenario(self):
        return self.active


def test_list_and_activate():
    app = ScenarioApp(["Low scenario", "High scenario"])
    assert [e.loc_name for e in list_scenarios(app)] == ["Low scenario", "High scenario"]
    activate_scenario(app, "High scenario")
    assert app.active.loc_name == "High scenario"


def test_missing_scenario_lists_the_available_ones():
    app = ScenarioApp(["Low scenario"])
    with pytest.raises(RuntimeError, match="Available: Low scenario"):
        activate_scenario(app, "Mid scenario")


def test_iterate_all_and_restore_the_active_one():
    app = ScenarioApp(["A", "B", "C"], active="B")
    seen = [app.GetActiveScenario().loc_name for _ in iter_scenarios(app)]
    assert seen == ["A", "B", "C"]
    assert app.active.loc_name == "B"


def test_iterate_starting_with_the_active_one():
    """Real case: the scenario active on opening is the first in the list."""
    app = ScenarioApp(["A", "B"], active="A")
    seen = [app.GetActiveScenario().loc_name for _ in iter_scenarios(app)]
    assert seen == ["A", "B"]
    assert app.active.loc_name == "A"


def test_activating_the_active_one_does_not_fail():
    app = ScenarioApp(["A"], active="A")
    assert activate_scenario(app, "A").loc_name == "A"


def test_iterate_restores_even_on_error():
    app = ScenarioApp(["A", "B"], active="A")
    with pytest.raises(ValueError):
        for scen in iter_scenarios(app):
            if scen.loc_name == "B":
                raise ValueError("failure halfway")
    assert app.active.loc_name == "A"


def test_iterate_without_initial_active_leaves_none_active():
    app = ScenarioApp(["A", "B"])
    list(iter_scenarios(app, ["B"]))
    assert app.active is None


def test_save_active_scenario():
    app = ScenarioApp(["A"])
    assert save_active_scenario(app) is False
    activate_scenario(app, "A")
    assert save_active_scenario(app) is True
    assert app.active.saves == 1


def test_check_write_allowed():
    prot = protection({"protection": {"never": ["Original"], "confirm": ["Work"],
                                      "diagrams": ["Base diagram"]}})
    assert prot == Protection(("Original",), ("Work",), ("Base diagram",))
    check_write_allowed(prot, "Copy")                        # not protected: does not fail
    check_write_allowed(prot, "Work", confirmed=True)
    for args in (("Original", True), ("Work", False)):
        with pytest.raises(PermissionError):
            check_write_allowed(prot, *args)
    with pytest.raises(PermissionError, match="Base diagram"):
        check_write_allowed(prot, "Copy", diagram="Base diagram")
    check_write_allowed(protection({}), "Original")          # without the section nothing is protected


class Node(Obj):
    """Fake object with children and Delete()."""

    def __init__(self, name, cls=None, children=(), parent=None):
        super().__init__(name, cls)
        self.children = list(children)
        self.parent = parent
        for c in self.children:
            c.parent = self

    def GetContents(self, pattern="*"):
        name, _, cls = pattern.partition(".")
        return [c for c in self.children
                if (name in ("*", c.loc_name)) and (not cls or c.GetClassName() == cls)]

    def Delete(self):
        self.parent.children.remove(self)
        return 0


def test_purge_from_recycle_bin_only_touches_that_project():
    from pfauto.project import purge_from_recycle_bin

    def entry(prj_name):
        return Node("2026.11.29", "IntRecycle", [Node(prj_name, "IntPrj")])
    rb = Node("RecBin", "IntFolder", [entry("Validation"), entry("Other"), entry("Validation")])
    user = Node("User", "IntUser", [rb])

    class UserApp:
        def GetCurrentUser(self):
            return user

    assert purge_from_recycle_bin(UserApp(), "Validation") == 2
    assert [e.GetContents()[0].loc_name for e in rb.children] == ["Other"]
    assert purge_from_recycle_bin(UserApp(), "Validation") == 0


def test_delete_for_good_only_removes_the_new_entry():
    from pfauto.project import delete_for_good

    rb = Node("RecBin", "IntFolder", [
        Node("old", "IntRecycle", [Node("Copy", "IntPrj")]),       # an older copy: kept
        Node("user", "IntRecycle", [Node("Mine", "IntPrj")]),      # the user's: kept
    ])
    user = Node("User", "IntUser", [rb])

    class RecycledNode(Node):
        """Delete() moves the object to a new recycle-bin entry, as PF does."""

        def Delete(self):
            self.parent.children.remove(self)
            entry = Node(f"entry {len(rb.children)}", "IntRecycle", [self])
            entry.parent = rb
            rb.children.append(entry)
            return 0

    copy = RecycledNode("Copy", "IntPrj")
    cmd = Node("cmd", "CompfdExport")            # deleted directly, no entry
    for o in (copy, cmd):
        o.parent = user
        user.children.append(o)

    class UserApp:
        def GetCurrentUser(self):
            return user

    assert delete_for_good(UserApp(), copy) == 1
    assert [e.loc_name for e in rb.children] == ["old", "user"]
    assert copy not in user.children
    assert delete_for_good(UserApp(), cmd) == 0
    assert [e.loc_name for e in rb.children] == ["old", "user"]
