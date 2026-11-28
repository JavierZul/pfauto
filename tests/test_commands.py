"""Tests of the `pfauto` command dispatcher (pfauto.__main__, pfauto.commands).

None of them connects to PowerFactory: --help and wrong options stop in
argparse before any connection.
"""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pfauto import __main__ as dispatcher
from pfauto import __version__, cli, commands

COMMANDS_DIR = Path(commands.__file__).parent


def test_every_module_is_a_command_and_back():
    modules = {p.stem for p in COMMANDS_DIR.glob("*.py") if p.stem != "__init__"}
    assert {name.replace("-", "_") for name in commands.COMMANDS} == modules


def test_command_and_module_names():
    assert commands.module_name("run-n1") == "pfauto.commands.run_n1"
    assert cli.command_name("pfauto.commands.validate_two_bus") == "validate-two-bus"
    parser = cli.command_parser("pfauto.commands.check_limits", "First line.\n\nMore text.")
    assert parser.prog == "pfauto check-limits"
    assert parser.description == "First line."


def test_load_rejects_unknown_command():
    with pytest.raises(KeyError):
        commands.load("not-a-command")


@pytest.mark.parametrize("command", list(commands.COMMANDS))
def test_command_help(command, capsys):
    module = commands.load(command)
    with pytest.raises(SystemExit) as exc:
        module.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith(f"usage: pfauto {command} ")
    # The description is the first line of the module docstring.
    assert module.__doc__.splitlines()[0][:40] in " ".join(out.split())


def test_help_lists_every_command(capsys):
    assert dispatcher.main(["--help"]) == 0
    out = capsys.readouterr().out
    for command in commands.COMMANDS:
        assert f"  {command} " in out


def test_no_arguments_shows_usage_with_exit_2(capsys):
    assert dispatcher.main([]) == 2
    assert "usage: pfauto <command>" in capsys.readouterr().err


def test_version(capsys):
    assert dispatcher.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"pfauto {__version__}"


def test_unknown_command_suggests_close_ones(capsys):
    assert dispatcher.main(["check-limit", "--project", "X"]) == 2
    err = capsys.readouterr().err
    assert "unknown command 'check-limit'" in err
    assert "check-limits" in err


def test_arguments_and_exit_code_go_through(monkeypatch):
    calls = []

    def fake_load(command):
        return SimpleNamespace(main=lambda argv: calls.append((command, argv)) or 2)

    monkeypatch.setattr(dispatcher, "load", fake_load)
    assert dispatcher.main(["run-n1", "--project", "P", "--no-native"]) == 2
    # The old script names (with "_" and even ".py") are accepted.
    assert dispatcher.main(["run_n1.py", "--project", "P"]) == 2
    assert calls == [("run-n1", ["--project", "P", "--no-native"]),
                     ("run-n1", ["--project", "P"])]


def test_wrong_options_of_a_command_exit_2(capsys):
    with pytest.raises(SystemExit) as exc:
        dispatcher.main(["check-limits"])          # --project is required
    assert exc.value.code == 2
    assert "--project" in capsys.readouterr().err


def test_python_dash_m_pfauto():
    src = str(Path(dispatcher.__file__).parents[1])
    env = {**os.environ, "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    result = subprocess.run([sys.executable, "-m", "pfauto", "--version"],
                            capture_output=True, text=True, env=env, check=False)
    assert result.returncode == 0
    assert result.stdout.strip() == f"pfauto {__version__}"


def test_export_pfd_copy_name_fits_in_40_characters():
    from pfauto.commands.export_pfd import NAME_MAX, copy_name

    assert copy_name("Grid") == "Grid - pfd import test"
    long = copy_name("A project with a rather long name")
    assert len(long) == NAME_MAX and long.endswith(" - pfd import test")
    with pytest.raises(ValueError):          # the copy would replace the project itself
        copy_name("x" * (NAME_MAX - 18) + " - pfd import test")
