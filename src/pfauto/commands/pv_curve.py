"""PV curve: how much the demand can grow before voltage collapse.

Usage (GUI closed, licence available; better on a copy of the project):

    pfauto pv-curve --project "MyProject" [--scenario "..."]... [--load "Ind*"]...
                    [--dispatch slack|proportional] [--bus "132 North"]...
                    [--step 0.05] [--max-factor 3] [--tolerance 0.005]

Every load in service (or those of --load, a name pattern such as "Ind*")
is multiplied by a loading factor lambda, P and Q together, from 1.0 (the
case as it is) upwards, until the load flow no longer converges: that last
point is the nose of the PV curve, the maximum loadability. The extra demand
is taken by the slack (--dispatch slack) or shared among the generators in
service in proportion to their P (--dispatch proportional).

Two margins are reported: up to the nose (voltage collapse) and up to the
first violation against [limits] that the starting case did not have
(usually a voltage below its band), which is what limits operation. Both
are located to --tolerance by bisection.

Near the nose the Newton-Raphson load flow does not always fail at one
clear factor (tap changers, reactive limits): a factor can fail and a
slightly larger one converge, so the nose found can move by a few
tolerances with another --step. A failed factor is tried twice.

Loads and generator setpoints are restored by writing the old values back
and the scenario is not saved. The projects of [protection] refuse it or
need --confirm, because the setpoints are changed during the run.

It writes output/pv_curve_<project>_<date>/: pv_<scenario>.csv (one row per
point: lambda, demand, slack P, new violations and the voltage of every
bus), pv_<scenario>.png (voltage of the weakest buses against demand) and
pv_summary.csv. Exit code 0; 2 if a margin is below [voltage_stability]
pv_margin_min_pct or the starting case does not converge; 1 on error.
"""

import math
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from pfauto import cli, config  # noqa: E402
from pfauto.analysis import voltage_stability as vs  # noqa: E402
from pfauto.analysis.hosting_capacity import candidate_buses  # noqa: E402


def figure(res: vs.PvResult, path: Path, title: str, n_buses: int = 5) -> None:
    t = res.table.sort_values("lambda")
    fig, ax = plt.subplots(figsize=(9, 5.5))
    for bus in vs.weakest_buses(t, res.bus_columns, n_buses):
        ax.plot(t["load_MW"], t[bus], marker=".", label=bus)
    s = res.summary
    if not math.isnan(s.p_max_mw):
        ax.axvline(s.p_max_mw, color="grey", ls="--", lw=1,
                   label=f"nose: {s.p_max_mw:.0f} MW (lambda {s.lambda_max:.3f})")
    if s.lambda_limits < s.lambda_max:
        p_lim = s.p0_mw + s.margin_limits_mw
        ax.axvline(p_lim, color="tab:red", ls=":", lw=1,
                   label=f"first violation: {p_lim:.0f} MW")
    ax.set_xlabel("Scaled demand [MW]")
    ax.set_ylabel("Voltage [pu]")
    ax.set_title(title)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--load", action="append", default=None,
                        help="loads to scale, by name pattern (repeatable, e.g. 'Ind*'); "
                             "default: every load in service")
    parser.add_argument("--dispatch", choices=vs.DISPATCH, default="slack",
                        help="who supplies the extra demand (default: slack)")
    parser.add_argument("--bus", action="append", default=None,
                        help="bus whose voltage is recorded (repeatable); default: every "
                             "busbar in service")
    parser.add_argument("--step", type=float, default=None,
                        help="step of the loading factor (default [voltage_stability] pv_step)")
    parser.add_argument("--max-factor", type=float, default=None,
                        help="largest loading factor tried (default pv_max_factor)")
    parser.add_argument("--tolerance", type=float, default=None,
                        help="resolution of the nose (default pv_tolerance)")
    parser.add_argument("--plot-buses", type=int, default=5,
                        help="number of buses drawn in the figure (the weakest; default 5)")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    cli.check_write(cfg, args, parser=parser)
    lim = config.limits(cfg)
    st = config.voltage_stability(cfg)
    step = args.step if args.step is not None else st.pv_step
    max_factor = args.max_factor if args.max_factor is not None else st.pv_max_factor
    tolerance = args.tolerance if args.tolerance is not None else st.pv_tolerance
    if step <= 0 or tolerance <= 0 or max_factor <= 1:
        parser.error("--step and --tolerance must be positive and --max-factor above 1")

    output = cli.output_path(
        args, cfg, f"pv_curve_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    print(f"Loads: {', '.join(args.load) if args.load else 'all'}  |  dispatch: "
          f"{args.dispatch}  |  lambda 1-{max_factor:g}, step {step:g}, "
          f"tolerance {tolerance:g}")

    rows, failed = [], False
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        print(f"\n{name}")
        buses = candidate_buses(app, args.bus)
        try:
            res = vs.pv_curve(app, lim, args.load, buses, args.dispatch, step, max_factor,
                              tolerance)
        except RuntimeError as exc:
            print(f"  {exc}")
            rows.append({"scenario": name, "status": vs.BASE_NOT_CONVERGED})
            failed = True
            continue
        if res.base_violations:
            print(f"  Note: the starting case already has {len(res.base_violations)} "
                  f"violations (they do not limit the margin): "
                  f"{'; '.join(res.base_violations[:5])}")
        table = res.table.assign(new_violations=res.table["new_violations"].map("; ".join))
        table.to_csv(output / f"pv_{cli.safe_name(name)}.csv", index=False)
        if not res.table.empty:
            figure(res, output / f"pv_{cli.safe_name(name)}.png", f"PV curve - {name}",
                   args.plot_buses)
        s = res.summary
        row = {"scenario": name, **asdict(s), "loads": res.loads, "generators": res.generators}
        too_low = (st.pv_margin_min_pct is not None
                   and (s.lambda_limits - 1) * 100 < st.pv_margin_min_pct)
        row["margin_ok"] = not too_low
        failed |= too_low
        rows.append(row)
        print(f"  Nose: lambda {s.lambda_max:.3f} = {s.p_max_mw:.1f} MW "
              f"(+{s.margin_mw:.1f} MW, +{s.margin_pct:.1f} %; {s.status}); "
              f"weakest bus {s.weakest_bus} at {s.u_weakest_pu:.3f} pu")
        print(f"  Without new violations: lambda {s.lambda_limits:.3f} "
              f"(+{s.margin_limits_mw:.1f} MW)"
              + (f", then {s.limited_by}" if s.limited_by else ""))

    if rows:
        pd.DataFrame(rows).to_csv(output / "pv_summary.csv", index=False)
    print(f"\nTables in: {output}")
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
