"""Three-phase short circuit at every bus against the breaking capacity.

Usage (GUI closed, licence available):

    pfauto run-short-circuit --project "MyProject" [--scenario "..."]... [--output folder]

For each scenario (default: the active one): the study case's ComShc set to
IEC 60909, maximum currents, at every bus, and a table per bus (Ik'', Sk'',
ip, Ib) with the assumed breaking capacity of
[short_circuit] in config/settings.toml. It does not modify the network or
the scenarios (the ComShc options that are changed are restored).

It writes output/shc_<project>_<date>/shc_<scenario>.csv. Exit code 2 if
any bus exceeds the breaking capacity.
"""

import sys
from datetime import datetime
from pathlib import Path

from pfauto import cli, config
from pfauto.analysis.short_circuit import OVER_BREAKING, short_circuit_table
from pfauto.calculations.short_circuit import run_short_circuit


def analyse(app, sc, name: str, output: Path) -> bool:
    run_short_circuit(app)
    table = short_circuit_table(app, sc)
    table.to_csv(output / f"shc_{cli.safe_name(name)}.csv", index=False)
    bad = table[table["status"] == OVER_BREAKING]
    print(f"\n{name}: max Ik'' {table['Ikss_kA'].max():.2f} kA "
          f"({table.iloc[0]['bus'] if not table.empty else '-'}), "
          f"{len(bad)} buses above the breaking capacity")
    print(table.head(10).to_string(index=False))
    return bad.empty


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    cli.add_output_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    sc = config.short_circuit(cfg)
    output = cli.output_path(
        args, cfg, f"shc_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    ok = True
    for scenario in cli.each_scenario(app, args):
        # Without --scenario and without an active scenario, scenario is None.
        ok &= analyse(app, sc, scenario.loc_name if scenario else "active", output)
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
