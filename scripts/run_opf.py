"""Optimal power flow (minimum losses) against the manual dispatch.

Usage (GUI closed, licence available; on a copy of the project):

    python scripts/run_opf.py --project "MyProject - copy" --scenario "Scenario A" [--scenario ...]

For each scenario: load flow with the manual dispatch, the study case's OPF
and a comparison (losses, voltages, maximum loading, interconnection and
P/Q of each unit). The optimal dispatch is NOT written to the model: if the
OPF changed a setpoint, it is restored and reported.

Needs the OPF module in the licence (scripts/explore_commands.py checks it).
It writes output/opf_<project>_<date>/: summary.csv and units_<scenario>.csv.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import cli, config  # noqa: E402
from pfauto.analysis.limits import analyze_load_flow, read_lf_results  # noqa: E402
from pfauto.calculations.load_flow import run_load_flow  # noqa: E402
from pfauto.calculations.opf import compare_dispatches, run_opf  # noqa: E402
from pfauto.export import tables  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, required=True)
    args = parser.parse_args()

    cfg = config.load()
    lim, res, tech = config.limits(cfg), config.res(cfg), config.technologies(cfg)
    output = (config.output_dir(cfg)
              / f"opf_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    summary = []
    for sc in cli.each_scenario(app, args):
        n = sc.loc_name
        lf = analyze_load_flow(app, lim)
        d_man = tables.dispatch_table(app, n, res, tech)
        c = tables.loads_table(app, n)
        r_man = tables.scenario_summary(n, d_man, c, lf, tech)
        r_man.update(case="manual", violations=len(lf.violations))

        r = run_opf(app)
        if r.model_changes:
            print(f"  Warning: the OPF wrote {len(r.model_changes)} setpoints to the model; restored")
            pd.DataFrame(r.model_changes).to_csv(output / f"opf_wrote_{cli.safe_name(n)}.csv",
                                                 index=False)
        if not r.ok:
            print(f"{n}: the OPF failed (code {r.code})")
            summary += [r_man, {"scenario": n, "case": "opf", "error": f"code {r.code}"}]
            continue
        lf_opf = read_lf_results(app, lim)
        d_opf = tables.dispatch_table(app, n, res, tech)
        r_opf = tables.scenario_summary(n, d_opf, c, lf_opf, tech)
        r_opf.update(case="opf", violations=len(lf_opf.violations))
        summary += [r_man, r_opf]
        compare_dispatches(d_man, d_opf).to_csv(output / f"units_{cli.safe_name(n)}.csv",
                                                index=False)
        print(f"{n}: losses {r_man['losses_MW']} -> {r_opf['losses_MW']} MW "
              f"(violations {r_man['violations']} -> {r_opf['violations']})")
        run_load_flow(app)       # leave the result of the manual dispatch in memory

    table = pd.DataFrame(summary)
    table.to_csv(output / "summary.csv", index=False)
    cols = [c for c in ["scenario", "case", "losses_MW", "u_min_pu", "u_max_pu", "max_loading_pct",
                        "interconnection_MW", "interconnection_Mvar", "violations", "error"]
            if c in table]
    print("\n" + table[cols].to_string(index=False))
    print(f"\nResults in: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
