"""The `pfauto` command: `pfauto <command> [options]` or `python -m pfauto <command>`.

The first argument chooses the command (pfauto.commands.COMMANDS); the rest
go unchanged to that command's main(), so every command keeps its own
options, --help and exit codes (0 = OK, 2 = violations or wrong options,
1 = error).
"""

from __future__ import annotations

import difflib
import sys

from pfauto import __version__
from pfauto.commands import COMMANDS, load


def usage() -> str:
    """Text of `pfauto --help`: the list of commands."""
    width = max(map(len, COMMANDS))
    lines = ["usage: pfauto <command> [options]",
             "       pfauto <command> --help    (options of a command)",
             "",
             "Automation of DIgSILENT PowerFactory through its Python API.",
             "",
             "commands:"]
    lines += [f"  {name:<{width}}  {summary}" for name, summary in COMMANDS.items()]
    lines += ["", "options:",
              "  -h, --help     show this message and exit",
              "  --version      show the pfauto version and exit"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(usage(), file=sys.stderr)
        return 2
    first, rest = args[0], args[1:]
    if first in ("-h", "--help", "help"):
        print(usage())
        return 0
    if first == "--version":
        print(f"pfauto {__version__}")
        return 0

    # "check_limits" (the old script name) is accepted as "check-limits".
    command = first.removesuffix(".py").replace("_", "-")
    if command not in COMMANDS:
        message = f"pfauto: unknown command '{first}'"
        close = difflib.get_close_matches(command, COMMANDS, n=3)
        if close:
            message += ". Did you mean: " + ", ".join(close) + "?"
        print(message + "\nSee: pfauto --help", file=sys.stderr)
        return 2
    return load(command).main(rest)


if __name__ == "__main__":
    sys.exit(main())
