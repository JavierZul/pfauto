"""QV curve: reactive power margin at a bus before voltage collapse.

Usage (GUI closed, licence available; better on a copy of the project):

    pfauto qv-curve --project "MyProject" --bus "132 North" [--bus ...]
                    [--scenario "..."]... [--v-min 0.6] [--v-max 1.2] [--v-step 0.01]

At each bus a temporary static generator with P = 0 and a very large
reactive range controls the voltage. Its setpoint is swept from the
operating voltage down to --v-min and up to --v-max, and at each point the
reactive power it has to inject is read. The lowest point of the curve is
the limit of voltage stability; the reactive margin is minus that Q: the
Mvar of reactive load the bus can still take. A negative margin means the
bus already lacks reactive power.

Automatic tap changers are locked at their present tap during the sweep
(they would fight the probe); --free-taps leaves them free. A bus whose
voltage a generator controls is skipped (CONTROLLED_BUS), and so is one
controlled by an SVS unless --freeze-controllers, which holds the SVS at
its present Q (the margin is then the reactive power needed beyond it).

States: STABLE (minimum found), NO_MARGIN (negative margin),
BOTTOM_NOT_REACHED (Q still falling at the lowest voltage that converged:
the margin is at least the value shown), NOT_CONVERGED, CONTROLLED_BUS.

The probe is deleted at the end, also from the PowerFactory recycle bin,
taps and SVS are restored by writing the old values back, and the scenario
is not saved. The projects of [protection] refuse it or need
--confirm, because the probe is created inside the project.

It writes output/qv_curve_<project>_<date>/: qv_<scenario>.csv (every point
of every bus), qv_<scenario>.png and qv_summary.csv. Exit code 0; 2 if a
margin is below [voltage_stability] qv_margin_min_mvar or negative, or a
curve did not converge (a skipped bus does not count); 1 on error.
"""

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


def figure(results: list[vs.QvResult], path: Path, title: str) -> None:
    fig, ax = plt.subplots(figsize=(9, 5.5))
    for r in results:
        c = r.curve[r.curve["converged"]]
        if c.empty:
            continue
        line, = ax.plot(c["v_pu"], c["q_mvar"], marker=".",
                        label=f"{r.bus}: margin {r.summary.q_margin_mvar:.0f} Mvar")
        ax.plot([r.summary.v_at_min_pu], [-r.summary.q_margin_mvar], "o",
                color=line.get_color(), mfc="none", ms=10)
    ax.axhline(0, color="grey", lw=1)
    ax.set_xlabel("Voltage setpoint [pu]")
    ax.set_ylabel("Q injected at the bus [Mvar]")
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
    parser.add_argument("--bus", action="append", required=True,
                        help="bus where the curve is computed (repeatable)")
    parser.add_argument("--v-min", type=float, default=None,
                        help="lowest voltage setpoint [pu] (default [voltage_stability] "
                             "qv_v_min_pu)")
    parser.add_argument("--v-max", type=float, default=None,
                        help="highest voltage setpoint [pu] (default qv_v_max_pu)")
    parser.add_argument("--v-step", type=float, default=None,
                        help="voltage step [pu] (default qv_v_step_pu)")
    parser.add_argument("--free-taps", action="store_true",
                        help="leave automatic tap changers free during the sweep")
    parser.add_argument("--freeze-controllers", action="store_true",
                        help="hold an SVS that controls the bus at its present Q "
                             "instead of skipping the bus")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    cli.check_write(cfg, args, parser=parser)
    lim = config.limits(cfg)
    st = config.voltage_stability(cfg)
    v_min = args.v_min if args.v_min is not None else st.qv_v_min_pu
    v_max = args.v_max if args.v_max is not None else st.qv_v_max_pu
    v_step = args.v_step if args.v_step is not None else st.qv_v_step_pu
    if not 0 < v_min < v_max or v_step <= 0:
        parser.error("need 0 < --v-min < --v-max and a positive --v-step")

    output = cli.output_path(
        args, cfg, f"qv_curve_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    print(f"Voltage sweep {v_min:g}-{v_max:g} pu, step {v_step:g} pu")

    rows, failed = [], False
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        print(f"\n{name}")
        results = []
        for bus_name in args.bus:
            bus = vs.find_bus(app, bus_name)
            try:
                res = vs.qv_curve(app, bus, v_min, v_max, v_step, lim,
                                  freeze_taps=not args.free_taps,
                                  freeze_controllers=args.freeze_controllers)
            except RuntimeError as exc:
                print(f"  {bus_name}: {exc}")
                rows.append({"scenario": name, "bus": bus_name, "status": vs.NOT_CONVERGED})
                failed = True
                continue
            s = res.summary
            row = {"scenario": name, "bus": res.bus, **asdict(s), "margin_ok": None,
                   "notes": "; ".join(res.notes)}
            if s.status != vs.CONTROLLED_BUS:
                results.append(res)
                row["margin_ok"] = s.status != vs.NOT_CONVERGED and s.q_margin_mvar >= (
                    st.qv_margin_min_mvar if st.qv_margin_min_mvar is not None else 0.0)
                failed |= not row["margin_ok"]
            rows.append(row)
        if results:
            curves = pd.concat([r.curve.assign(bus=r.bus) for r in results], ignore_index=True)
            curves[["bus", "v_pu", "u_pu", "q_mvar", "converged"]].to_csv(
                output / f"qv_{cli.safe_name(name)}.csv", index=False)
            if any(r.curve["converged"].any() for r in results):
                figure(results, output / f"qv_{cli.safe_name(name)}.png",
                       f"QV curves - {name}")

    if rows:
        pd.DataFrame(rows).to_csv(output / "qv_summary.csv", index=False)
    print(f"\nTables in: {output}")
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
