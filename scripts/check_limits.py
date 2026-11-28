"""Load flow + check of voltage and loading limits.

Usage (PowerFactory GUI closed, licence available):

    python scripts/check_limits.py --project "MyProject" [--study-case "Case"] [--output folder]
    python scripts/check_limits.py --project "MyProject" --scenario "Scenario A"
    python scripts/check_limits.py --project "MyProject" --all-scenarios

It writes buses.csv, branches.csv, generators.csv, interconnection.csv and
violations.csv per scenario in output/lf_<project>_<scenario>/ (or in
--output). With several scenarios it also writes summary.csv with one row
per scenario. The limits come from [limits] of config/settings.toml.

Exit code: 0 without violations, 2 with voltages out of range, overloads or
other violations in some scenario, 1 on error.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.analysis.demand import check_demand  # noqa: E402
from pfauto.analysis.limits import analyze_load_flow  # noqa: E402
from pfauto.attributes import name_of  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project, iter_scenarios  # noqa: E402


def _safe(text: str) -> str:
    """Name valid as a folder."""
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def analyse(app, cfg, lim, output: Path) -> dict:
    """Analyse the active scenario, write the CSV files and return a summary."""
    scenario = name_of(app.GetActiveScenario()) or "(none)"
    print(f"\n=== Operation scenario: {scenario} ===")

    # An error in the load data invalidates the analysis: warn first.
    dem = check_demand(app, config.demand(cfg))
    print(f"Demand: {dem.p_total_mw:.1f} MW / {dem.q_total_mvar:.1f} Mvar")
    if not dem.ok:
        print("WARNING: the demand composition does not match; the results may "
              "not be valid (see scripts/check_demand.py):")
        for p in dem.problems:
            print("  - " + p)

    res = analyze_load_flow(app, lim)

    output.mkdir(parents=True, exist_ok=True)
    res.buses.to_csv(output / "buses.csv", index=False)
    res.branches.to_csv(output / "branches.csv", index=False)
    res.generators.to_csv(output / "generators.csv", index=False)
    res.interconnections.to_csv(output / "interconnection.csv", index=False)
    res.violations.to_csv(output / "violations.csv", index=False)

    print(f"Buses: {len(res.buses)} energised, {len(res.deenergized)} without voltage"
          f" | Branches: {len(res.branches)} in service")
    summary = {"scenario": scenario, "demand_MW": round(dem.p_total_mw, 1),
               "demand_Mvar": round(dem.q_total_mvar, 1), "demand_ok": dem.ok,
               "u_min_pu": None, "u_min_bus": None, "u_max_pu": None, "u_max_bus": None,
               "max_loading_pct": None, "max_loading_element": None,
               "interconnection_MW": None, "interconnection_Mvar": None,
               "violations": len(res.violations), "ok": res.ok}
    if not res.interconnections.empty:
        x = res.interconnections.iloc[0]
        summary.update(interconnection_MW=round(x["P_MW"], 1),
                       interconnection_Mvar=round(x["Q_Mvar"], 1))
        print(f"Interconnection: P = {x['P_MW']:.0f} MW (< 0 = export), "
              f"Q = {x['Q_Mvar']:.0f} Mvar -> {x['status']}")
    if not res.buses.empty:
        bmin, bmax = res.buses.iloc[0], res.buses.iloc[-1]
        summary.update(u_min_pu=round(bmin["u_pu"], 4), u_min_bus=bmin["bus"],
                       u_max_pu=round(bmax["u_pu"], 4), u_max_bus=bmax["bus"])
        print(f"Voltage min/max: {bmin['u_pu']:.4f} ({bmin['bus']}) / "
              f"{bmax['u_pu']:.4f} pu ({bmax['bus']})")
    if not res.branches.empty:
        worst = res.branches.iloc[0]
        summary.update(max_loading_pct=round(worst["loading_pct"], 1),
                       max_loading_element=worst["element"])
        print(f"Most loaded branch: {worst['element']} ({worst['loading_pct']:.1f} %)")
    if res.deenergized:
        print("Buses without voltage: " + ", ".join(res.deenergized))
    if res.violations.empty:
        print("No violations.")
    else:
        print("Violations:")
        print(res.violations.to_string(index=False))
    print(f"CSV in: {output}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None,
                        help="study case (default: the last active one)")
    parser.add_argument("--scenario", action="append", default=None,
                        help="operation scenario to analyse (repeatable)")
    parser.add_argument("--all-scenarios", action="store_true",
                        help="analyse every operation scenario of the project")
    parser.add_argument("--output", default=None,
                        help="output folder (with several scenarios, one subfolder each)")
    args = parser.parse_args()

    cfg = config.load()
    lim = config.limits(cfg)

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    print(f"Project: {args.project}  |  Study case: {app.GetActiveStudyCase().loc_name}")
    print(f"Limits: {lim.describe()}")

    several = bool(args.all_scenarios or (args.scenario and len(args.scenario) > 1))
    base = Path(args.output) if args.output else config.output_dir(cfg)

    def folder() -> Path:
        sc = _safe(name_of(app.GetActiveScenario()) or "no_scenario")
        if args.output and not several:
            return base
        if args.output:
            return base / sc
        return base / f"lf_{_safe(args.project)}_{sc}"

    if args.scenario or args.all_scenarios:
        summaries = [analyse(app, cfg, lim, folder())
                     for _ in iter_scenarios(app, args.scenario)]
    else:
        summaries = [analyse(app, cfg, lim, folder())]

    if several:
        table = pd.DataFrame(summaries)
        target = base if args.output else base / f"lf_{_safe(args.project)}_summary"
        target.mkdir(parents=True, exist_ok=True)
        table.to_csv(target / "summary.csv", index=False)
        print("\n=== Summary ===")
        print(table[["scenario", "demand_MW", "demand_Mvar", "u_min_pu", "u_min_bus",
                     "u_max_pu", "max_loading_pct", "max_loading_element",
                     "interconnection_MW", "interconnection_Mvar",
                     "violations"]].to_string(index=False))
        print(f"Summary in: {target / 'summary.csv'}")

    return 0 if all(r["ok"] for r in summaries) else 2


if __name__ == "__main__":
    sys.exit(main())
