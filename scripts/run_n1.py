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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import cli, config  # noqa: E402
from pfauto.analysis.n1 import analyze_n1  # noqa: E402
from pfauto.attributes import name_of  # noqa: E402
from pfauto.calculations.contingencies import (N1_CLASSES,  # noqa: E402
                                               native_report,
                                               prepare_contingencies,
                                               run_full_analysis)
from pfauto.calculations.load_flow import run_load_flow  # noqa: E402

CONSOLE_COLUMNS = ["contingency", "type", "islanding", "islanded_buses", "lost_load_MW",
                   "u_min_pu", "u_min_bus", "u_max_pu", "max_loading_pct",
                   "max_loading_element", "interconnection_MW", "violations"]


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
    cli.add_project_args(parser, study_case_help="study case (default: the last active one)")
    cli.add_scenario_args(parser, repeatable=False,
                          help="operation scenario (default: the active one)")
    parser.add_argument("--no-transformers", action="store_true",
                        help="trip only lines and generators")
    parser.add_argument("--no-native", action="store_true",
                        help="do not run the native PF Contingency Analysis")
    cli.add_output_arg(parser, help="output folder")
    args = parser.parse_args()

    cfg = config.load()
    lim = config.limits(cfg)
    classes = tuple(c for c in N1_CLASSES if not (args.no_transformers and c == "ElmTr2"))

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    print(f"N-1 limits: {lim.n1().describe()}, no islands with load")

    def folder() -> Path:
        sc = cli.safe_name(name_of(app.GetActiveScenario()) or "no_scenario")
        return cli.output_path(args, cfg, f"n1_{cli.safe_name(args.project)}_{sc}")

    secure = all([analyse(app, lim, classes, not args.no_native, folder())
                  for _ in cli.each_scenario(app, args)])
    return 0 if secure else 2


if __name__ == "__main__":
    sys.exit(main())
