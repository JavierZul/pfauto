"""Helpers shared by the `pfauto` commands (pfauto.commands).

Every command used to repeat the same argparse options, the connection to
PowerFactory, the loop over the operation scenarios and a small function to
turn a name into a valid folder name. They live here so that all commands
behave the same way.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from pfauto import config
from pfauto.connection import connect
from pfauto.project import activate_project, check_write_allowed, iter_scenarios


# ---------------------------------------------------------------------------
# Command-line options
# ---------------------------------------------------------------------------

def command_name(module_name: str) -> str:
    """Command of a module of pfauto.commands: "pfauto.commands.run_n1" -> "run-n1"."""
    return module_name.rsplit(".", 1)[-1].replace("_", "-")


def command_parser(module_name: str, doc: str) -> argparse.ArgumentParser:
    """Parser of a command: shown as "pfauto <command>" in its usage, with the
    first line of the module docstring as description.

    Call it as command_parser(__name__, __doc__) from a module of pfauto.commands.
    """
    return argparse.ArgumentParser(prog=f"pfauto {command_name(module_name)}",
                                   description=doc.splitlines()[0])


def add_project_args(parser: argparse.ArgumentParser, *, study_case: bool = True,
                     project_help: str | None = None,
                     study_case_help: str | None = None) -> None:
    """Add --project (required) and, unless `study_case` is False, --study-case."""
    parser.add_argument("--project", required=True, help=project_help)
    if study_case:
        parser.add_argument("--study-case", default=None, help=study_case_help)


def add_scenario_args(parser: argparse.ArgumentParser, *, help: str | None = None,
                      repeatable: bool = True, required: bool = False,
                      all_scenarios_help: str | None = None) -> None:
    """Add --scenario and, if `all_scenarios_help` is given, --all-scenarios.

    repeatable=True: --scenario can be given several times (a list of names);
    repeatable=False: a single name. Without --scenario the value is None.
    """
    if repeatable:
        parser.add_argument("--scenario", action="append", required=required,
                            default=None, help=help)
    else:
        parser.add_argument("--scenario", required=required, default=None, help=help)
    if all_scenarios_help is not None:
        parser.add_argument("--all-scenarios", action="store_true", help=all_scenarios_help)


def add_output_arg(parser: argparse.ArgumentParser, help: str | None = None) -> None:
    """Add --output (a file or folder; None = the script's default)."""
    parser.add_argument("--output", default=None, help=help)


def add_apply_arg(parser: argparse.ArgumentParser, help: str | None = None) -> None:
    """Add --apply: without it, commands that write to the model only preview."""
    parser.add_argument("--apply", action="store_true", help=help)


def add_confirm_arg(parser: argparse.ArgumentParser) -> None:
    """Add --confirm, needed to write to the projects of [protection].confirm."""
    parser.add_argument("--confirm", action="store_true",
                        help="needed for the projects of [protection].confirm")


# ---------------------------------------------------------------------------
# Using the parsed options
# ---------------------------------------------------------------------------

def safe_name(text: str) -> str:
    """`text` turned into a valid file or folder name ("Scenario A/B" -> "Scenario_A_B")."""
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def output_path(args: argparse.Namespace, cfg: dict, default: str) -> Path:
    """--output if given; otherwise `default` inside the output folder of settings.toml.

    The output folder is only looked up (and created) when --output is missing.
    """
    if args.output:
        return Path(args.output)
    return config.output_dir(cfg) / default


def check_write(cfg: dict, args: argparse.Namespace, diagrams: Sequence[str | None] = (None,),
                parser: argparse.ArgumentParser | None = None) -> None:
    """Stop the script if [protection] forbids writing to args.project.

    Each entry of `diagrams` is checked (None = only the project). The script
    stops through parser.error() (exit code 2, with the usage) if `parser` is
    given, or with sys.exit(message) (exit code 1) otherwise.
    """
    prot = config.protection(cfg)
    try:
        for diagram in diagrams:
            check_write_allowed(prot, args.project, args.confirm, diagram)
    except PermissionError as exc:
        if parser is not None:
            parser.error(str(exc))
        sys.exit(str(exc))


def open_project(args: argparse.Namespace, cfg: dict | None = None):
    """Connect to PowerFactory, activate args.project (and args.study_case if
    the script has that option) and return the application object."""
    app = connect(cfg)
    activate_project(app, args.project, getattr(args, "study_case", None))
    return app


def banner(app, project: str) -> str:
    """"Project: X  |  Study case: Y" for the start of a script's output."""
    return f"Project: {project}  |  Study case: {app.GetActiveStudyCase().loc_name}"


def selected_scenarios(args: argparse.Namespace) -> list[str] | None:
    """Names given with --scenario as a list (None if none was given)."""
    names = getattr(args, "scenario", None)
    if names is None:
        return None
    return [names] if isinstance(names, str) else list(names)


def scenarios_requested(args: argparse.Namespace) -> bool:
    """True if the command line chose scenarios (--scenario or --all-scenarios)."""
    return bool(getattr(args, "scenario", None) or getattr(args, "all_scenarios", False))


def each_scenario(app, args: argparse.Namespace, default: str = "active") -> Iterator:
    """Yield the operation scenarios chosen on the command line, each one
    active in turn (project.iter_scenarios: the original one is restored at
    the end).

    --scenario -> those; --all-scenarios -> all of them. With neither, it
    depends on `default`: "active" yields the active scenario once (None if
    there is none) without activating anything; "all" goes through all.
    """
    if default not in ("active", "all"):
        raise ValueError(f"default must be 'active' or 'all', not {default!r}")
    if scenarios_requested(args) or default == "all":
        yield from iter_scenarios(app, selected_scenarios(args))
    else:
        yield app.GetActiveScenario()
