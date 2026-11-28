"""Check the demand composition (total, residential/industrial split, cos phi).

Usage (PowerFactory GUI closed, licence available):

    python scripts/check_demand.py --project "MyProject" [--study-case "Case"] [--demand 6000]
    python scripts/check_demand.py --project "MyProject" --scenario "Scenario A"
    python scripts/check_demand.py --project "MyProject" --all-scenarios [--fix]

Without --scenario or --all-scenarios the active scenario is checked. What
is checked comes from [demand] of config/settings.toml (only what is set).

--fix sets the expected cos phi on the loads that do not have it, saves the
scenario (it MODIFIES the project) and leaves the previous values in
output/demand_fixes_<date>.csv so that it can be undone.

Exit code: 0 if everything matches, 2 if there are problems, 1 on error.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.analysis.demand import check_demand, fix_cosphi  # noqa: E402
from pfauto.attributes import name_of  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import (  # noqa: E402
    activate_project, iter_scenarios, save_active_scenario)


def show(res, detail: bool) -> None:
    if detail:
        print(res.loads.to_string(index=False, float_format=lambda x: f"{x:.3f}"))
    scenario = f"{res.scenario_mw:.0f} MW" if res.scenario_mw else "none"
    print(f"Total: P = {res.p_total_mw:.1f} MW, Q = {res.q_total_mvar:.1f} Mvar "
          f"| demand scenario: {scenario} | split "
          f"{res.residential_share:.1%} residential / {1 - res.residential_share:.1%} industrial")
    if res.ok:
        print("Demand composition correct.")
    else:
        print("PROBLEMS:")
        for p in res.problems:
            print("  - " + p)


def review(app, spec, args, detail: bool) -> tuple[bool, pd.DataFrame]:
    """Check (and, if requested, fix) the active scenario."""
    print(f"\n=== Operation scenario: {name_of(app.GetActiveScenario()) or '(none)'} ===")
    res = check_demand(app, spec, args.demand)
    show(res, detail)
    changes = pd.DataFrame()
    if args.fix and not res.ok:
        changes = fix_cosphi(app, spec)
        if not changes.empty:
            saved = save_active_scenario(app)
            changes.insert(0, "scenario", name_of(app.GetActiveScenario()))
            print(f"FIXED {len(changes)} loads"
                  + (" and scenario saved." if saved else " (no active scenario)."))
            res = check_demand(app, spec, args.demand)
            show(res, detail=False)
    return res.ok, changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", action="append", default=None,
                        help="operation scenario to check (repeatable)")
    parser.add_argument("--all-scenarios", action="store_true",
                        help="check every operation scenario of the project")
    parser.add_argument("--demand", type=float, default=None,
                        help="expected demand in MW (default: any of [demand].scenarios_mw)")
    parser.add_argument("--fix", action="store_true",
                        help="fix the cos phi of the loads that do not match and save")
    args = parser.parse_args()

    cfg = config.load()
    spec = config.demand(cfg)
    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    print(f"Project: {args.project}  |  Study case: {app.GetActiveStudyCase().loc_name}")

    results, changes = [], []
    if args.scenario or args.all_scenarios:
        for _ in iter_scenarios(app, args.scenario):
            ok, c = review(app, spec, args, detail=False)
            results.append(ok)
            changes.append(c)
    else:
        ok, c = review(app, spec, args, detail=True)
        results.append(ok)
        changes.append(c)

    changes = [c for c in changes if not c.empty]
    if changes:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log = config.output_dir(cfg) / f"demand_fixes_{stamp}.csv"
        pd.concat(changes, ignore_index=True).to_csv(log, index=False)
        print(f"\nPrevious values of the fixed loads in: {log}")

    print(f"\n{sum(results)}/{len(results)} scenarios correct.")
    return 0 if all(results) else 2


if __name__ == "__main__":
    sys.exit(main())
