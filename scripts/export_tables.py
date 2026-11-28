"""Tables of the grid components and dispatch (and N-1 if given).

Usage (PowerFactory GUI closed, licence available):

    python scripts/export_tables.py --project "MyProject"
    python scripts/export_tables.py --project "MyProject" --scenario "Scenario A" \
        --scenario "Scenario B" --n1 output/n1_MyProject_Scenario_A/n1_summary.csv

Without --scenario it uses every operation scenario of the project (or the
current state if there are none). For each scenario it runs the load flow
and reads the dispatch; the components are read once (they are common). The
technology of each generator comes from [technologies] of settings.toml.
With --n1 (the n1_summary.csv of scripts/run_n1.py) it is added as the
"N-1" sheet.

It writes output/tables_<project>/tables.xlsx (one sheet per table) and one
CSV per table. Read only: it does not modify the project.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.analysis.limits import analyze_load_flow  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.export import tables  # noqa: E402
from pfauto.project import activate_project, iter_scenarios  # noqa: E402


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", action="append", default=None,
                        help="operation scenario (repeatable); default: all")
    parser.add_argument("--n1", default=None, help="n1_summary.csv of run_n1.py (N-1 sheet)")
    parser.add_argument("--output", default=None, help="output folder")
    args = parser.parse_args()

    cfg = config.load()
    lim, dem, des = config.limits(cfg), config.demand(cfg), config.design(cfg)
    res, tech = config.res(cfg), config.technologies(cfg)
    output = Path(args.output) if args.output else (
        config.output_dir(cfg) / f"tables_{_safe(args.project)}")
    output.mkdir(parents=True, exist_ok=True)

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)

    dispatches, loads, summaries = [], [], []
    for sc in iter_scenarios(app, args.scenario):
        lf = analyze_load_flow(app, lim)
        d = tables.dispatch_table(app, sc.loc_name, res, tech)
        c = tables.loads_table(app, sc.loc_name, dem)
        dispatches.append(d)
        loads.append(c)
        summaries.append(tables.scenario_summary(sc.loc_name, d, c, lf, tech))
        print(f"{sc.loc_name}: {summaries[-1]['generation_MW']} MW generated "
              f"(RES {summaries[-1]['res_MW']} MW), losses {summaries[-1]['losses_MW']} MW")

    # The components are read with the original scenario active again.
    sheets = {
        "Scenario summary": pd.DataFrame(summaries),
        "Dispatch": pd.concat(dispatches, ignore_index=True),
        "Loads": pd.concat(loads, ignore_index=True),
        "Lines": tables.lines_table(app, des),
        "Transformers": tables.transformers_table(app),
        "Generators": tables.generators_table(app, res, tech),
        "SVS": tables.svs_table(app),
        "External grid": tables.external_grid_table(app),
    }
    if args.n1:
        sheets["N-1"] = pd.read_csv(args.n1)

    with pd.ExcelWriter(output / "tables.xlsx") as xlsx:
        for name, table in sheets.items():
            table.to_excel(xlsx, sheet_name=name, index=False)
            table.to_csv(output / f"{_safe(name).lower()}.csv", index=False)
    print("\n" + sheets["Scenario summary"].to_string(index=False))
    print(f"\nTables in: {output / 'tables.xlsx'} (+ one CSV per sheet)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
