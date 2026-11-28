"""N-1 analysis with the PowerFactory contingency tool.

Usage (PowerFactory GUI closed, licence available):

    python scripts/run_n1.py --project "MyProject" [--scenario "Scenario A"]
                             [--study-case "..."] [--no-transformers] [--no-native] [--output folder]

It trips, one at a time, each in-service line, generator and transformer
(with --no-transformers, only lines and generators) and compares each
contingency with the N-1 limits of [limits] (Limits.n1()): voltage per
level, loading, interconnection and no island with load. Without
--scenario it uses the active operation scenario.

Effect on the project: it regenerates the list of contingencies (ComOutage)
of the study case's ComSimoutage (deleting any existing ones) and, unless
--no-native, runs the native Contingency Analysis to have its results in
the GUI. It does not modify the network or the scenarios.

It writes n1_summary.csv (one row per contingency), n1_violations.csv and,
with the native analysis, n1_native_report.txt (PF tabular report: worst
loadings, voltages out of range and non-converged cases) in
output/n1_<project>_<scenario>/ (or in --output).

Exit code: 0 if every contingency is secure, 2 if one is not, 1 on error.
"""

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.analysis.n1 import analyze_n1  # noqa: E402
from pfauto.attributes import name_of  # noqa: E402
from pfauto.calculations.contingencies import (N1_CLASSES,  # noqa: E402
                                               native_report,
                                               prepare_contingencies,
                                               run_full_analysis)
from pfauto.calculations.load_flow import run_load_flow  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project, iter_scenarios  # noqa: E402

CONSOLE_COLUMNS = ["contingency", "type", "islanding", "islanded_buses", "lost_load_MW",
                   "u_min_pu", "u_min_bus", "u_max_pu", "max_loading_pct",
                   "max_loading_element", "interconnection_MW", "violations"]


def _safe(text: str) -> str:
    """Name valid as a folder."""
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def analyse(app, lim, classes, native: bool, output: Path) -> bool:
    scenario = name_of(app.GetActiveScenario()) or "(none)"
    print(f"\n=== Operation scenario: {scenario} ===")

    contingencies = prepare_contingencies(app, classes)
    print(f"Contingencies: {len(contingencies)} ({', '.join(classes)} in service)")

    res = analyze_n1(app, lim, contingencies)

    output.mkdir(parents=True, exist_ok=True)
    res.summary.to_csv(output / "n1_summary.csv", index=False)
    res.detail.to_csv(output / "n1_violations.csv", index=False)

    r = res.summary
    print(f"Secure: {int(r['secure'].sum())} of {len(r)}")
    disconnected = r[r["islanding"] == "GENERATOR_DISCONNECTED"]
    if not disconnected.empty:
        print("Outages that disconnect a generator (computed tripping it too): "
              + ", ".join(disconnected["contingency"]))
    worst = r.sort_values("max_loading_pct", ascending=False).iloc[0]
    print(f"Worst N-1 loading: {worst['max_loading_pct']} % on {worst['max_loading_element']} "
          f"(contingency {worst['contingency']})")
    print(f"N-1 voltage: {r['u_min_pu'].min():.4f} - {r['u_max_pu'].max():.4f} pu")

    if res.secure:
        print("Every contingency is secure.")
    else:
        bad = res.insecure
        print(f"\nInsecure contingencies ({len(bad)}), from most to least severe:")
        print(bad[CONSOLE_COLUMNS].to_string(index=False))
        print("\nViolations:")
        detail = res.detail.set_index("contingency").loc[bad["contingency"]].reset_index()
        print(detail.to_string(index=False))

    if native:
        elmres = run_full_analysis(app)
        lines = native_report(app, lim.loading_max_pct, lim.u_min_pu, lim.u_max_pu)
        output.mkdir(parents=True, exist_ok=True)
        (output / "n1_native_report.txt").write_text("\n".join(lines), encoding="utf-8")
        print(f"\nNative PF Contingency Analysis run; results in {name_of(elmres)} "
              f"(study case). Native tabular report ({len(lines)} lines) in "
              "n1_native_report.txt")
        run_load_flow(app)   # leaves the base case in memory
    print(f"CSV in: {output}")
    return res.secure


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None,
                        help="study case (default: the last active one)")
    parser.add_argument("--scenario", default=None,
                        help="operation scenario (default: the active one)")
    parser.add_argument("--no-transformers", action="store_true",
                        help="trip only lines and generators")
    parser.add_argument("--no-native", action="store_true",
                        help="do not run the native PF Contingency Analysis")
    parser.add_argument("--output", default=None, help="output folder")
    args = parser.parse_args()

    cfg = config.load()
    lim = config.limits(cfg)
    classes = tuple(c for c in N1_CLASSES if not (args.no_transformers and c == "ElmTr2"))

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    print(f"Project: {args.project}  |  Study case: {app.GetActiveStudyCase().loc_name}")
    print(f"N-1 limits: {lim.n1().describe()}, no islands with load")

    def folder() -> Path:
        if args.output:
            return Path(args.output)
        sc = _safe(name_of(app.GetActiveScenario()) or "no_scenario")
        return config.output_dir(cfg) / f"n1_{_safe(args.project)}_{sc}"

    if args.scenario:
        secure = all(analyse(app, lim, classes, not args.no_native, folder())
                     for _ in iter_scenarios(app, [args.scenario]))
    else:
        secure = analyse(app, lim, classes, not args.no_native, folder())
    return 0 if secure else 2


if __name__ == "__main__":
    sys.exit(main())
