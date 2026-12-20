"""Frequency response after the loss of a generator (RMS simulation).

Usage (GUI closed, licence available; better on a copy of the project):

    pfauto frequency-response --project "MyProject" --trip "Gen North 1" [--scenario "..."]...
                              [--tstop 20]

The generator (ElmSym or ElmGenstat, by name) is taken out of service at
t = 0 and the frequency of every busbar is followed: nadir, time of the
nadir, RoCoF over [dynamics] rocof_window_s after the trip and the final
value, against the limits of [dynamics] (states LOW_NADIR, HIGH_ROCOF,
LOW_STEADY). The first row ("mean") is the average of the buses.

An external grid with the default inertia (ElmXnet tag = 999999) is an
infinite bus: the frequency then hardly moves and the command warns. The
response also depends on the governors in the model; without them only the
external grid's frequency bias (ElmXnet K) brings the frequency back.

Same housekeeping as transient-stability: own events and result object,
deleted afterwards; options restored; scenario not saved; [protection]
projects refuse it or need --confirm.

A run that did not converge ("No convergence" in the output window, e.g.
a frequency collapse in an island, or a simulation that stopped early) is
reported and its rows get the status NO_CONVERGENCE: the numbers are not
reliable (PF goes on after the first "No convergence" and can report
negative frequencies). Every row has the columns simulation,
no_convergence_warnings, t_first_no_convergence_s and t_end_s.

It writes output/frequency_<project>_<date>/: frequency_<scenario>.csv
(summary) and signals_<scenario>.csv. Exit code 2 if a limit is exceeded or
the simulation did not converge.
"""

import sys
from dataclasses import replace
from datetime import datetime

from pfauto import cli, config
from pfauto.analysis import dynamics as dy


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--trip", required=True, help="generator taken out of service at t = 0")
    parser.add_argument("--tstop", type=float, default=None,
                        help="simulated seconds (default [dynamics] tstop_frequency_s)")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    cli.check_write(cfg, args, parser=parser)
    dyn = config.dynamics(cfg)
    if args.tstop is not None:
        dyn = replace(dyn, tstop_frequency_s=args.tstop)
    output = cli.output_path(
        args, cfg, f"frequency_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    gen = dy.find_element(app, args.trip, ("ElmSym", "ElmGenstat"))
    infinite = dy.infinite_inertia_grids(app)
    if infinite:
        print(f"Note: external grid(s) with infinite inertia (tag >= {dy.INFINITE_TAG_S:g} s): "
              f"{', '.join(infinite)}. The frequency will hardly move.")

    ok = True
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        summary, signals, check = dy.frequency_response(app, gen, dyn)
        if check["simulation"] != dy.OK:
            since = ("" if check["t_first_no_convergence_s"] is None
                     else f" from t = {check['t_first_no_convergence_s']:g} s")
            print(f"WARNING: {name}: the RMS simulation did not converge ({check['problems']}); "
                  f"its results are not reliable{since}")
            if check["first_warning"]:
                print(f"  first message: {check['first_warning']}")
        summary.to_csv(output / f"frequency_{cli.safe_name(name)}.csv", index=False)
        signals.to_csv(output / f"signals_{cli.safe_name(name)}.csv", index=False)
        print(f"\n{name}: trip of {args.trip}")
        print(summary.head(10).to_string(index=False))
        ok &= bool(summary["status"].eq(dy.OK).all())
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
