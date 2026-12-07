"""Short circuit at every bus against the breaking capacity.

Usage (GUI closed, licence available):

    pfauto run-short-circuit --project "MyProject" [--scenario "..."]... [--output folder]
                             [--fault 3ph|2ph|2ph-g|1ph]... [--minimum]

For each scenario (default: the active one): the study case's ComShc set to
IEC 60909 at every bus, and a table per bus (Ik'', Sk'', ip, Ib) with the
assumed breaking capacity of [short_circuit] in config/settings.toml. It
does not modify the network or the scenarios (the ComShc options that are
changed are restored).

--fault chooses the fault type (repeatable; default three-phase): 3ph,
2ph (line to line), 2ph-g (two-phase to ground), 1ph (single-phase to
ground; needs zero-sequence data in the model). --minimum computes minimum
currents instead (for protection settings; not compared with the breaking
capacity).

It writes output/shc_<project>_<date>/shc_<scenario>.csv for the
three-phase maximum and shc_<scenario>_<fault>[_min].csv for the others.
Exit code 2 if any bus exceeds the breaking capacity.
"""

import sys
from datetime import datetime
from pathlib import Path

from pfauto import cli, config
from pfauto.analysis.short_circuit import OVER_BREAKING, short_circuit_table
from pfauto.calculations.short_circuit import FAULT_TYPES, run_short_circuit, shc_options


def file_name(name: str, fault: str = "3ph", currents: str = "max") -> str:
    """shc_<scenario>.csv for the three-phase maximum (as before), else with suffixes."""
    suffix = "" if fault == "3ph" else f"_{fault}"
    suffix += "_min" if currents == "min" else ""
    return f"shc_{cli.safe_name(name)}{suffix}.csv"


def analyse(app, sc, name: str, output: Path, fault: str = "3ph",
            currents: str = "max") -> bool:
    run_short_circuit(app, shc_options(fault, currents))
    table = short_circuit_table(app, sc, fault, currents)
    table.to_csv(output / file_name(name, fault, currents), index=False)
    bad = table[table["status"] == OVER_BREAKING]
    label = f"{fault} {'minimum' if currents == 'min' else 'maximum'}"
    if table.empty:
        print(f"\n{name} ({label}): no bus with a result")
        return True
    i = table["Ikss_kA"].idxmin() if currents == "min" else table["Ikss_kA"].idxmax()
    line = (f"\n{name} ({label}): {'min' if currents == 'min' else 'max'} Ik'' "
            f"{table.at[i, 'Ikss_kA']:.2f} kA ({table.at[i, 'bus']})")
    if currents == "max":
        line += f", {len(bad)} buses above the breaking capacity"
    print(line)
    print(table.head(10).to_string(index=False))
    return bad.empty


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    cli.add_output_arg(parser)
    parser.add_argument("--fault", action="append", choices=sorted(FAULT_TYPES), default=None,
                        help="fault type (repeatable); default 3ph")
    parser.add_argument("--minimum", action="store_true",
                        help="minimum short-circuit currents (not compared with the breaking capacity)")
    args = parser.parse_args(argv)
    faults = list(dict.fromkeys(args.fault or ["3ph"]))
    currents = "min" if args.minimum else "max"

    cfg = config.load()
    sc = config.short_circuit(cfg)
    output = cli.output_path(
        args, cfg, f"shc_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    ok = True
    for scenario in cli.each_scenario(app, args):
        # Without --scenario and without an active scenario, scenario is None.
        for fault in faults:
            ok &= analyse(app, sc, scenario.loc_name if scenario else "active", output,
                          fault, currents)
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
