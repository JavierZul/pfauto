"""The `pfauto` commands: one module per command, each with main(argv) -> int.

`pfauto check-limits ...` runs pfauto.commands.check_limits.main(["..."]).
The module name is the command with "_" instead of "-". COMMANDS lists them
with a one-line summary for `pfauto --help`; the modules are only imported
when their command runs, so `pfauto --help` is fast and a command that needs
an optional package (pandapower) does not break the others.
"""

from __future__ import annotations

import importlib
from types import ModuleType

# Command -> summary shown by `pfauto --help`, grouped as in the README.
COMMANDS: dict[str, str] = {
    # Validation
    "validate-two-bus": "validate the engine-mode chain with the two-bus case (exit 0 = passed)",
    "explore-commands": "explore the short-circuit, OPF and quasi-dynamic commands of PF",
    # Analysis
    "check-limits": "load flow + voltages, loadings, cos phi, interconnection vs [limits]",
    "run-n1": "N-1 with the PF contingency tool (exit 2 = some not secure)",
    "run-short-circuit": "short circuit (3ph, 2ph, 1ph; max or min) at every bus vs breaking capacity",
    "grid-strength": "short-circuit ratio (SCR) at the connection points of the RES",
    "scenario-report": "LF, limits, losses, demand (+N-1) of every scenario -> HTML + Excel",
    "check-demand": "check the demand composition of [demand] (--fix writes to the model)",
    "check-design": "check the grid design requirements of [design]",
    "hosting-capacity": "how many MW of new generation fit at each bus (N and N-1)",
    "transient-stability": "RMS: three-phase fault, clearing times and critical clearing time",
    "frequency-response": "RMS: loss of a generator, frequency nadir, RoCoF and final value",
    "pv-curve": "PV curve: how much the demand can grow before voltage collapse",
    "qv-curve": "QV curve: reactive power margin at a bus before voltage collapse",
    "prune": "which elements can be removed without violations",
    "run-opf": "optimal power flow (minimum losses) against the manual dispatch",
    "quasi-dynamic": "quasi-dynamic simulation with hourly load and RES series",
    "opf-hours": "OPF in the hours that do not comply in a quasi-dynamic simulation",
    # Export
    "export-grid": "export the network to JSON",
    "export-tables": "tables of grid components and dispatch (and N-1) -> Excel",
    "export-pandapower": "export the network to pandapower and compare its LF with PF",
    "export-pfd": "export the project to .pfd, re-import it and compare the LF",
    # Single-line diagram
    "layout-diagram": "rearrange a diagram by moving the existing symbols",
    "inspect-diagram": "inspect a single-line diagram (read only)",
    "fit-labels": "widen the name labels so that PF does not cut them",
    "copy-labels": "copy the labels of a diagram to other diagrams",
    # Model edits
    "rename-elements": "rename elements from a CSV table (--table x.csv)",
}


def module_name(command: str) -> str:
    """Module of a command: "run-n1" -> "pfauto.commands.run_n1"."""
    return f"{__name__}.{command.replace('-', '_')}"


def load(command: str) -> ModuleType:
    """Import the module of `command` (one of COMMANDS)."""
    if command not in COMMANDS:
        raise KeyError(command)
    return importlib.import_module(module_name(command))
