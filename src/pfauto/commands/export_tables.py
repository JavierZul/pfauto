"""Tables of the grid components and dispatch (and N-1 if given).

Usage (PowerFactory GUI closed, licence available):

    pfauto export-tables --project "MyProject"
    pfauto export-tables --project "MyProject" --scenario "Scenario A" \
        --scenario "Scenario B" --n1 output/n1_MyProject_Scenario_A/n1_summary.csv

Without --scenario it uses every operation scenario of the project (or the
current state if there are none). For each scenario it runs the load flow
and reads the dispatch, loads and shunts; the components (lines, two- and
three-winding transformers, series reactors and capacitors, generators,
SVS, external grid) are read once (they are common). The
technology of each generator comes from [technologies] of settings.toml.
With --n1 (the n1_summary.csv of pfauto run-n1) it is added as the
"N-1" sheet.

It writes output/tables_<project>/tables.xlsx (one sheet per table) and one
CSV per table. Read only: it does not modify the project.
"""

import sys

import pandas as pd

from pfauto import cli, config
from pfauto.analysis.limits import analyze_load_flow
from pfauto.export import tables


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: all")
    parser.add_argument("--n1", default=None, help="n1_summary.csv of pfauto run-n1 (N-1 sheet)")
    cli.add_output_arg(parser, help="output folder")
    args = parser.parse_args(argv)

    cfg = config.load()
    lim, dem, des = config.limits(cfg), config.demand(cfg), config.design(cfg)
    res, tech = config.res(cfg), config.technologies(cfg)
    output = cli.output_path(args, cfg, f"tables_{cli.safe_name(args.project)}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)

    dispatches, loads, shunts, summaries = [], [], [], []
    for sc in cli.each_scenario(app, args, default="all"):
        lf = analyze_load_flow(app, lim)
        d = tables.dispatch_table(app, sc.loc_name, res, tech)
        c = tables.loads_table(app, sc.loc_name, dem)
        dispatches.append(d)
        loads.append(c)
        shunts.append(tables.shunts_table(app, sc.loc_name))
        summaries.append(tables.scenario_summary(sc.loc_name, d, c, lf, tech))
        print(f"{sc.loc_name}: {summaries[-1]['generation_MW']} MW generated "
              f"(RES {summaries[-1]['res_MW']} MW), losses {summaries[-1]['losses_MW']} MW")

    # The components are read with the original scenario active again.
    sheets = {
        "Scenario summary": pd.DataFrame(summaries),
        "Dispatch": pd.concat(dispatches, ignore_index=True),
        "Loads": pd.concat(loads, ignore_index=True),
        "Shunts": pd.concat(shunts, ignore_index=True),
        "Lines": tables.lines_table(app, des),
        "Transformers": tables.transformers_table(app),
        "Transformers 3W": tables.transformers_3w_table(app),
        "Series elements": tables.series_elements_table(app),
        "Generators": tables.generators_table(app, res, tech),
        "SVS": tables.svs_table(app),
        "External grid": tables.external_grid_table(app),
    }
    if args.n1:
        sheets["N-1"] = pd.read_csv(args.n1)

    with pd.ExcelWriter(output / "tables.xlsx") as xlsx:
        for name, table in sheets.items():
            table.to_excel(xlsx, sheet_name=name, index=False)
            table.to_csv(output / f"{cli.safe_name(name).lower()}.csv", index=False)
    print("\n" + sheets["Scenario summary"].to_string(index=False))
    print(f"\nTables in: {output / 'tables.xlsx'} (+ one CSV per sheet)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
