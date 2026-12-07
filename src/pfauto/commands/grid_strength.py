"""Short-circuit ratio (SCR) at the connection points of the RES.

Usage (GUI closed, licence available):

    pfauto grid-strength --project "MyProject" [--scenario "..."]... [--scr-min 3]
                         [--include-own] [--output folder]

For each scenario (default: the active one), for each bus where in-service
static generators (ElmGenstat) connect: their rated P (sgn · cosn · ngnum),
Sk'' of a three-phase IEC 60909 short circuit with maximum and with minimum
currents, and SCR = Sk'' / rated P. A bus whose SCR with minimum currents is
below --scr-min ([short_circuit] scr_min, default 3) is WEAK.

The plants' own contribution (Ikss3PF/Ikss1PF/Ikss2PF of the ElmGenstat) is
left out, as usual for the SCR: it is set to 0 during the calculation and
restored afterwards (--include-own keeps it). Nothing is saved; writing those
values temporarily is refused in the projects of [protection] (or needs
--confirm), and only happens when some generator has a contribution entered.

It writes output/grid_strength_<project>_<date>/scr_<scenario>.csv. Exit code
2 if any connection point is weak.
"""

import sys
from datetime import datetime

from pfauto import cli, config
from pfauto.analysis import grid_strength as gs


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--scr-min", type=float, default=None,
                        help="SCR below this is a weak grid (default [short_circuit] scr_min)")
    parser.add_argument("--include-own", action="store_true",
                        help="keep the short-circuit contribution of the RES themselves")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    scr_min = args.scr_min if args.scr_min is not None else config.short_circuit(cfg).scr_min
    output = cli.output_path(
        args, cfg, f"grid_strength_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    if not args.include_own and gs.has_contributions(app):
        cli.check_write(cfg, args, parser=parser)
    ok = True
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        table = gs.grid_strength(app, scr_min, exclude_own=not args.include_own)
        table.to_csv(output / f"scr_{cli.safe_name(name)}.csv", index=False)
        weak = table[table["status"] == gs.WEAK]
        print(f"\n{name}: {len(table)} connection points, {len(weak)} weak (SCR min < {scr_min:g})")
        if not table.empty:
            print(table.to_string(index=False))
        ok &= weak.empty
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
