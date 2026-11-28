"""Report of every operation scenario in one step.

Usage (GUI closed, licence available):

    python scripts/scenario_report.py --project "MyProject" [--scenario "..."]... [--n1] [--output folder]

For each scenario (default: all of them): load flow, limits, losses,
interconnection, demand composition and, with --n1, the N-1 (slow; it
regenerates the study case's ComOutage, like run_n1.py). It does not modify
the network or the scenarios.

It writes to output/report_<project>_<date>/: report.xlsx, report.html and
one CSV per sheet. Exit code 0 if every scenario complies, 2 otherwise.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import cli, config  # noqa: E402
from pfauto.export import report  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: all")
    parser.add_argument("--n1", action="store_true", help="include the N-1 of each scenario")
    cli.add_output_arg(parser, help="output folder")
    args = parser.parse_args()

    cfg = config.load()
    output = cli.output_path(
        args, cfg, f"report_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(f"Analysing the scenarios of '{args.project}'...")
    data = report.collect_scenarios(app, config.limits(cfg), args.scenario,
                                    config.demand(cfg), config.res(cfg), args.n1,
                                    technologies=config.technologies(cfg))

    sheets = report.sheets(data)
    report.write_excel(sheets, output / "report.xlsx")
    report.write_html(sheets, output / "report.html", f"Scenario report - {args.project}")
    for name, table in sheets.items():
        table.to_csv(output / f"{cli.safe_name(name).lower()}.csv", index=False)

    summary = sheets["Summary"]
    columns = [c for c in ["scenario", "status", "violations", "losses_MW", "u_min_pu",
                           "u_max_pu", "max_loading_pct", "interconnection_MW",
                           "interconnection_Mvar", "n1_secure", "n1_contingencies"]
               if c in summary]
    print("\n" + summary[columns].to_string(index=False))
    print(f"\nReport in: {output / 'report.html'} (and report.xlsx)")
    return 0 if all(report.status(d) == report.SCENARIO_OK for d in data) else 2


if __name__ == "__main__":
    sys.exit(main())
