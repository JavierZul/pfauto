"""Hosting capacity: how many MW of new generation fit at each bus.

Usage (GUI closed, licence available; better on a copy of the project):

    pfauto hosting-capacity --project "MyProject" [--bus "132 North"]... [--kv 132 400]
                            [--scenario "..."]... [--n1] [--max-mw 500] [--step-mw 5]

For each bus (--bus; otherwise every busbar in service, or those of --kv or
[hosting_capacity] kv_levels in config/settings.toml) a temporary static
generator with cos phi = 1 is connected and its P is raised until a
violation appears that the starting case did not have (voltage, loading or
interconnection against [limits], or no convergence). The slack balances the
extra power. With --n1 the search is repeated requiring a secure N-1 (slow:
a full N-1 per step; it regenerates the study case's contingencies).

The probe generator is deleted at the end, also from the PowerFactory
recycle bin; nothing else is written and the scenario is not saved. The
projects of [protection] refuse it or need --confirm, because the probe is
created inside the project.

It writes output/hosting_capacity_<project>_<date>/hc_<scenario>.csv and a
summary of every scenario (hc_summary.csv). Exit code 0, 1 on error.
"""

import sys
from datetime import datetime

import pandas as pd

from pfauto import cli, config
from pfauto.analysis import hosting_capacity as hc


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--bus", action="append", default=None,
                        help="bus to evaluate (repeatable); default: every busbar in service")
    parser.add_argument("--kv", type=float, nargs="+", default=None,
                        help="only buses of these nominal kV (ignored with --bus)")
    parser.add_argument("--n1", action="store_true", help="also search with a secure N-1")
    parser.add_argument("--max-mw", type=float, default=None,
                        help="largest injection tried (default [hosting_capacity] max_mw)")
    parser.add_argument("--step-mw", type=float, default=None,
                        help="resolution of the result (default [hosting_capacity] step_mw)")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    cli.check_write(cfg, args, parser=parser)
    lim = config.limits(cfg)
    settings = config.hosting_capacity(cfg)
    max_mw = args.max_mw if args.max_mw is not None else settings.max_mw
    step_mw = args.step_mw if args.step_mw is not None else settings.step_mw
    if max_mw <= 0 or step_mw <= 0 or step_mw > max_mw:
        parser.error("--max-mw and --step-mw must be positive, with step <= max")
    kv_levels = args.kv or settings.kv_levels

    output = cli.output_path(
        args, cfg,
        f"hosting_capacity_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    print(f"Limits: {lim.describe()}")
    print(f"Search: 0-{max_mw:g} MW, step {step_mw:g} MW{', with N-1' if args.n1 else ''}")

    summaries = []
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        buses = hc.candidate_buses(app, args.bus, None if args.bus else kv_levels)
        print(f"\n{name}: {len(buses)} buses")
        res = hc.hosting_capacity(app, lim, buses, max_mw, step_mw, n1=args.n1)
        if not res.clean_start:
            print(f"  Note: the starting case already has {len(res.base_violations)} "
                  f"violations (they do not limit the capacity): "
                  f"{'; '.join(res.base_violations[:5])}")
        if args.n1 and res.base_n1_violations:
            print(f"  Note: the starting case already has {res.base_n1_violations} N-1 "
                  "violations (they do not limit the capacity; a low N-1 result means "
                  "that the injection adds new ones)")
        table = res.table.assign(scenario=name)
        table.to_csv(output / f"hc_{cli.safe_name(name)}.csv", index=False)
        summaries.append(table)
        shown = table.sort_values("hc_mw", na_position="last")
        print(shown[["bus", "kV", "hc_mw", "status", "limited_by"]
                    + (["hc_n1_mw", "limited_by_n1"] if args.n1 else [])]
              .head(15).to_string(index=False))

    if summaries:
        pd.concat(summaries, ignore_index=True).to_csv(output / "hc_summary.csv", index=False)
    print(f"\nTables in: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
