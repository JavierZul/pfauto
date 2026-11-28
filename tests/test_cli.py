"""Tests of the script helpers (pfauto.cli) with fake PowerFactory objects."""

import argparse

import pytest

from pfauto import cli
from fake_pf import Obj


# --- Fake PF application with a project, study cases and scenarios ---------

class Activatable(Obj):
    """Study case or scenario: Activate() makes it the active one in `app`."""

    def __init__(self, name, app, kind):
        super().__init__(name)
        self._app = app
        self._kind = kind

    def Activate(self):
        if getattr(self._app, self._kind) is self:    # PF: error if already active
            return 1
        setattr(self._app, self._kind, self)
        return 0

    def Deactivate(self):
        setattr(self._app, self._kind, None)
        return 0


class Folder:
    def __init__(self, contents):
        self._contents = contents

    def GetContents(self, pattern, recursive=0):
        name = pattern.split(".")[0]
        return [o for o in self._contents if name == "*" or o.loc_name == name]


class FakeApp:
    def __init__(self, projects=("Grid",), cases=("Base",), scenarios=(), active=None):
        self.projects = list(projects)
        self.project = None
        self.cases = [Activatable(n, self, "case") for n in cases]
        self.case = self.cases[0] if self.cases else None
        self.scenarios = [Activatable(n, self, "scenario") for n in scenarios]
        self.scenario = next((s for s in self.scenarios if s.loc_name == active), None)

    def ActivateProject(self, name):
        if name not in self.projects:
            return 1
        self.project = Obj(name)
        return 0

    def GetActiveProject(self):
        return self.project

    def GetProjectFolder(self, key):
        return Folder({"study": self.cases, "scen": self.scenarios}.get(key, []))

    def GetActiveStudyCase(self):
        return self.case

    def GetActiveScenario(self):
        return self.scenario


def parse(argv, *, scenarios=True, repeatable=True, all_scenarios=True):
    p = argparse.ArgumentParser()
    cli.add_project_args(p)
    if scenarios:
        cli.add_scenario_args(p, repeatable=repeatable,
                              all_scenarios_help="all" if all_scenarios else None)
    cli.add_output_arg(p)
    cli.add_apply_arg(p)
    cli.add_confirm_arg(p)
    return p.parse_args(argv)


# --- safe_name ---------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Scenario A", "Scenario_A"),
    ("High load / winter", "High_load_winter"),
    ("  (base)  ", "base"),
    ("v1.2-final", "v1.2-final"),
    ("Øresund 132 kV", "Øresund_132_kV"),
])
def test_safe_name(text, expected):
    assert cli.safe_name(text) == expected


# --- Options -----------------------------------------------------------------

def test_default_options():
    args = parse(["--project", "Grid"])
    assert args.project == "Grid"
    assert args.study_case is None
    assert args.scenario is None
    assert args.all_scenarios is False
    assert args.output is None
    assert args.apply is False and args.confirm is False


def test_project_is_required():
    with pytest.raises(SystemExit):
        parse([])


def test_repeatable_scenario_gives_a_list():
    args = parse(["--project", "Grid", "--scenario", "A", "--scenario", "B"])
    assert args.scenario == ["A", "B"]


def test_single_scenario_gives_a_string():
    args = parse(["--project", "Grid", "--scenario", "A"], repeatable=False)
    assert args.scenario == "A"


def test_without_all_scenarios_help_there_is_no_option():
    args = parse(["--project", "Grid"], all_scenarios=False)
    assert not hasattr(args, "all_scenarios")


def test_help_texts_and_required_flags():
    p = argparse.ArgumentParser()
    cli.add_project_args(p, study_case=False, project_help="the project")
    cli.add_scenario_args(p, required=True, help="a scenario")
    actions = {a.dest: a for a in p._actions}
    assert "study_case" not in actions
    assert actions["project"].help == "the project" and actions["project"].required
    assert actions["scenario"].help == "a scenario" and actions["scenario"].required


def test_selected_scenarios():
    assert cli.selected_scenarios(argparse.Namespace(scenario=None)) is None
    assert cli.selected_scenarios(argparse.Namespace(scenario="A")) == ["A"]
    assert cli.selected_scenarios(argparse.Namespace(scenario=["A", "B"])) == ["A", "B"]
    assert cli.selected_scenarios(argparse.Namespace()) is None


def test_scenarios_requested():
    assert not cli.scenarios_requested(argparse.Namespace(scenario=None, all_scenarios=False))
    assert cli.scenarios_requested(argparse.Namespace(scenario=["A"], all_scenarios=False))
    assert cli.scenarios_requested(argparse.Namespace(scenario=None, all_scenarios=True))
    assert not cli.scenarios_requested(argparse.Namespace())


# --- Scenarios ---------------------------------------------------------------

def names(app, args, **kw):
    return [sc.loc_name if sc else None for sc in cli.each_scenario(app, args, **kw)]


def test_each_scenario_without_options_yields_the_active_one():
    app = FakeApp(scenarios=["Low", "High"], active="High")
    assert names(app, parse(["--project", "Grid"])) == ["High"]
    assert app.scenario.loc_name == "High"


def test_each_scenario_without_active_scenario_yields_none():
    app = FakeApp(scenarios=["Low", "High"])
    assert names(app, parse(["--project", "Grid"])) == [None]


def test_each_scenario_with_names_activates_them_and_restores():
    app = FakeApp(scenarios=["Low", "Mid", "High"], active="Low")
    args = parse(["--project", "Grid", "--scenario", "High", "--scenario", "Mid"])
    seen = []
    for sc in cli.each_scenario(app, args):
        seen.append((sc.loc_name, app.scenario.loc_name))
    assert seen == [("High", "High"), ("Mid", "Mid")]
    assert app.scenario.loc_name == "Low"


def test_each_scenario_with_a_single_name():
    app = FakeApp(scenarios=["Low", "High"])
    args = parse(["--project", "Grid", "--scenario", "High"], repeatable=False)
    assert names(app, args) == ["High"]
    assert app.scenario is None


def test_each_scenario_all():
    app = FakeApp(scenarios=["Low", "High"])
    assert names(app, parse(["--project", "Grid", "--all-scenarios"])) == ["Low", "High"]
    assert names(app, parse(["--project", "Grid"]), default="all") == ["Low", "High"]


def test_each_scenario_rejects_unknown_default():
    with pytest.raises(ValueError):
        list(cli.each_scenario(FakeApp(), parse(["--project", "Grid"]), default="none"))


# --- Output, protection, project ---------------------------------------------

def test_output_path(tmp_path):
    cfg = {"paths": {"output": str(tmp_path / "out")}}
    args = parse(["--project", "Grid"])
    assert cli.output_path(args, cfg, "x.json") == tmp_path / "out" / "x.json"

    args = parse(["--project", "Grid", "--output", str(tmp_path / "mine")])
    assert cli.output_path(args, {"paths": {"output": str(tmp_path / "unused")}},
                           "x.json") == tmp_path / "mine"
    assert not (tmp_path / "unused").exists()     # the default folder is not created


PROTECTED = {"protection": {"never": ["Original"], "confirm": ["Shared"],
                            "diagrams": ["Geographic"]}}


def test_check_write_allowed_does_nothing():
    cli.check_write(PROTECTED, parse(["--project", "Copy"]), ["Diagram"])
    cli.check_write(PROTECTED, parse(["--project", "Shared", "--confirm"]))


@pytest.mark.parametrize("argv, diagrams, message", [
    (["--project", "Original"], (None,), "never modified"),
    (["--project", "Shared"], (None,), "needs --confirm"),
    (["--project", "Copy"], [None, "Geographic"], "Diagram 'Geographic'"),
])
def test_check_write_exits_with_the_message(argv, diagrams, message):
    with pytest.raises(SystemExit) as exc:
        cli.check_write(PROTECTED, parse(argv), diagrams)
    assert message in str(exc.value.code)


def test_check_write_with_parser_uses_parser_error(capsys):
    p = argparse.ArgumentParser()
    cli.add_project_args(p)
    cli.add_confirm_arg(p)
    with pytest.raises(SystemExit) as exc:
        cli.check_write(PROTECTED, p.parse_args(["--project", "Original"]), parser=p)
    assert exc.value.code == 2
    assert "never modified" in capsys.readouterr().err


def test_open_project_activates_project_and_study_case(monkeypatch):
    app = FakeApp(cases=["Base", "Winter"])
    received = []
    monkeypatch.setattr(cli, "connect", lambda cfg=None: received.append(cfg) or app)
    args = parse(["--project", "Grid", "--study-case", "Winter"])
    assert cli.open_project(args, {"x": 1}) is app
    assert received == [{"x": 1}]
    assert app.project.loc_name == "Grid"
    assert app.case.loc_name == "Winter"
    assert cli.banner(app, "Grid") == "Project: Grid  |  Study case: Winter"


def test_open_project_without_study_case_option(monkeypatch):
    app = FakeApp()
    monkeypatch.setattr(cli, "connect", lambda cfg=None: app)
    p = argparse.ArgumentParser()
    cli.add_project_args(p, study_case=False)
    cli.open_project(p.parse_args(["--project", "Grid"]))
    assert app.project.loc_name == "Grid" and app.case.loc_name == "Base"


def test_open_project_unknown_project(monkeypatch):
    monkeypatch.setattr(cli, "connect", lambda cfg=None: FakeApp())
    with pytest.raises(RuntimeError, match="Could not activate project 'Other'"):
        cli.open_project(parse(["--project", "Other"]))
