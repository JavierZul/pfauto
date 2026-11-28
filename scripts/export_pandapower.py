"""Export the PowerFactory network to pandapower (JSON) and validate it against PF.

Usage (PowerFactory GUI closed, licence available):

    python scripts/export_pandapower.py --project "MyProject" --scenario "Scenario A"
    python scripts/export_pandapower.py --project "MyProject" --scenario "Scenario A" \
        --exclude "TR400/132 North 2" --exclude "OHL132 North-South 2" --suffix "no reinforcements"

For each scenario: load flow in PF, conversion (pfauto.export.
pandapower_net), `pandapower.runpp` and comparison of voltages, loadings,
losses and exchange with the external grid. With --exclude, the given
elements are left out of service only in pandapower (variants without
touching the PF model); the comparison with PF then makes no sense and is
not done.

It writes to output/pandapower/: <scenario>.json (pandapower network),
validation_<scenario>_buses.csv / _branches.csv and validation_summary.csv.
Read only: it does not modify the project.

Exit 0 if every conversion converges and (without --exclude) is within the
tolerances; 2 otherwise.
"""

import argparse
import re
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.calculations.load_flow import run_load_flow  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.export.pandapower_net import PPOptions, build_net, compare_with_pf  # noqa: E402
from pfauto.project import activate_project, iter_scenarios  # noqa: E402

TOL_U_PU = 0.005
TOL_LOSSES = 0.02     # relative


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", action="append", required=True,
                        help="operation scenario (repeatable)")
    parser.add_argument("--exclude", action="append", default=[],
                        help="element left out of service in pandapower (repeatable)")
    parser.add_argument("--suffix", default="", help="added to the file and network names")
    parser.add_argument("--net-name", default=None,
                        help="network name in pandapower (default: the project name)")
    parser.add_argument("--output", default=None)
    args = parser.parse_args()

    import pandapower as pp

    cfg = config.load()
    lim, des, res = config.limits(cfg), config.design(cfg), config.res(cfg)
    output = Path(args.output) if args.output else config.output_dir(cfg) / "pandapower"
    output.mkdir(parents=True, exist_ok=True)

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)

    rows, ok = [], True
    for sc in iter_scenarios(app, args.scenario):
        name = f"{sc.loc_name} {args.suffix}".strip()
        try:
            run_load_flow(app)
        except RuntimeError as exc:
            print(f"{name}: {exc}; skipped")
            ok = False
            continue
        net = build_net(app, PPOptions(name=f"{args.net_name or args.project} - {name}",
                                       exclude=tuple(args.exclude), lim=lim, design=des,
                                       res=res, technologies=config.technologies(cfg)))
        row = {"scenario": name, "removed": "; ".join(args.exclude)}
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                pp.runpp(net, calculate_voltage_angles=True, enforce_q_lims=True,
                         init="dc", max_iteration=50)
        except Exception as exc:   # LoadflowNotConverged or others
            print(f"{name}: runpp does not converge ({exc})")
            row["converged"] = False
            rows.append(row)
            ok = False
            continue
        row["converged"] = True
        path = output / f"{_safe(name)}.json"
        pp.to_json(net, str(path))

        buses, branches, summary = compare_with_pf(app, net)
        row.update(summary)
        if not args.exclude:
            buses.to_csv(output / f"validation_{_safe(name)}_buses.csv", index=False)
            branches.to_csv(output / f"validation_{_safe(name)}_branches.csv", index=False)
            dp = abs(summary["losses_pp_MW"] - summary["losses_pf_MW"]) / summary["losses_pf_MW"]
            row["within_tolerance"] = bool(summary["max_abs_du_pu"] <= TOL_U_PU
                                           and dp <= TOL_LOSSES)
            ok &= row["within_tolerance"]
            print(f"{name}: losses pp {summary['losses_pp_MW']} / PF {summary['losses_pf_MW']} MW, "
                  f"max |dU| {summary['max_abs_du_pu']} pu, max |d loading| "
                  f"{summary['max_abs_dloading_pct']} %, external grid pp "
                  f"{summary['ext_grid_pp_MW']} MW / {summary['ext_grid_pp_Mvar']} Mvar "
                  f"(PF {summary['ext_grid_pf_MW']} / {summary['ext_grid_pf_Mvar']})")
            print("   worst branches:\n" + branches.head(5).to_string(index=False))
        else:
            print(f"{name}: U {summary['u_min_pp_pu']}-{summary['u_max_pp_pu']} pu, max loading "
                  f"{summary['max_loading_pp_pct']} %, losses {summary['losses_pp_MW']} MW "
                  "(not compared: the network differs from PF's)")
            print("   most loaded branches:\n" + net.line[["name"]].join(net.res_line.loading_percent)
                  .rename(columns={"loading_percent": "loading"})
                  ._append(net.trafo[["name"]].join(net.res_trafo.loading_percent)
                           .rename(columns={"loading_percent": "loading"}))
                  .sort_values("loading", ascending=False).head(6).to_string(index=False))
        print(f"   -> {path}")
        rows.append(row)

    summary_csv = output / "validation_summary.csv"
    new = pd.DataFrame(rows)
    if summary_csv.exists():
        old = pd.read_csv(summary_csv)
        new = pd.concat([old[~old["scenario"].isin(new["scenario"])], new], ignore_index=True)
    new.to_csv(summary_csv, index=False)
    print(f"\nSummary: {summary_csv}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
