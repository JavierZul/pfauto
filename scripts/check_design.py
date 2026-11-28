"""Check the grid design requirements (buses, km, step-up transformers, nodes).

Usage (PowerFactory GUI closed, licence available):

    python scripts/check_design.py --project "MyProject" [--study-case "Case"] [--scenario "Scenario A"]

It only reads data; it does not modify the project or run load flows. Loads
and generators out of service in the active scenario do not count. The
requirements come from [design] of config/settings.toml (only those set).

It writes design_checks.csv, lines.csv, corridors.csv and
step_up_transformers.csv in output/design_<project>_<scenario>/.

Exit code: 0 if every requirement is met, 2 if one fails, 1 on error.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.analysis.design import check_design  # noqa: E402
from pfauto.attributes import name_of  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project, activate_scenario  # noqa: E402


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", default=None,
                        help="operation scenario to use (default: the active one)")
    args = parser.parse_args()

    cfg = config.load()
    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    if args.scenario:
        activate_scenario(app, args.scenario)
    scenario = name_of(app.GetActiveScenario()) or "no_scenario"
    print(f"Project: {args.project}  |  Study case: {app.GetActiveStudyCase().loc_name}"
          f"  |  Scenario: {scenario}\n")

    res = check_design(app, config.design(cfg), config.demand(cfg))

    output = config.output_dir(cfg) / f"design_{_safe(args.project)}_{_safe(scenario)}"
    output.mkdir(parents=True, exist_ok=True)
    res.table.to_csv(output / "design_checks.csv", index=False)
    res.lines.to_csv(output / "lines.csv", index=False)
    res.corridors.to_csv(output / "corridors.csv", index=False)
    res.step_ups.to_csv(output / "step_up_transformers.csv", index=False)

    if res.table.empty:
        print("No requirements in [design] of settings.toml: only the tables are exported.")
    else:
        print(res.table.to_string(index=False))
    print("\nStep-up transformers:")
    print(res.step_ups.to_string(index=False, float_format=lambda x: f"{x:.2f}"))
    for w in res.warnings:
        print("\nWARNING: " + w)
    print(f"\nCSV in: {output}")
    return 0 if res.ok else 2


if __name__ == "__main__":
    sys.exit(main())
