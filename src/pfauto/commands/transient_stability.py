"""Transient stability after a three-phase fault (RMS simulation).

Usage (GUI closed, licence available; better on a copy of the project):

    pfauto transient-stability --project "MyProject" --fault "400 North" [--clear-ms 100 150]
                               [--trip-line] [--cct] [--scenario "..."]... [--tstop 5]

A three-phase fault on a bus or a line (--fault, by name) at t = 0, cleared
after each --clear-ms (default 100 ms) by removing the fault, or, with
--trip-line (only for a line), by taking the faulted line out of service.
A case is unstable when a synchronous machine slips a pole (s:outofstep).
A run that did not converge ("No convergence" in the output window, or a
simulation that stopped early) gets the status NO_CONVERGENCE and is not
counted as stable. --cct also searches the critical clearing time by
bisection (one simulation per step; a run that did not converge counts as
unstable).

The RMS simulation uses its own events folder and result object in the
study case, deleted afterwards (also from the recycle bin); the ComInc and
ComSim options are restored and the scenario is not saved. Because objects
are created in the project, the projects of [protection] refuse it or need
--confirm. Machines without AVR/governor models keep excitation and turbine
power constant.

It writes output/transient_<project>_<date>/: summary_<scenario>.csv and the
signals of each run (signals_<scenario>_<ms>ms.csv). Exit code 2 if any case
is unstable or did not converge.
"""

import sys
from datetime import datetime

import pandas as pd

from pfauto import cli, config
from pfauto.analysis import dynamics as dy


def _warnings_text(n) -> str:
    """Number of "No convergence" messages, or why it is not known."""
    if n is None or n != n:          # None or NaN: the output window was not read
        return "output window not read"
    return f'{int(n)} "No convergence" message(s)'


def main(argv: list[str] | None = None) -> int:
    parser = cli.command_parser(__name__, __doc__)
    cli.add_project_args(parser)
    cli.add_scenario_args(parser, help="operation scenario (repeatable); default: the active one")
    parser.add_argument("--fault", required=True, help="bus or line where the fault happens")
    parser.add_argument("--location-pct", type=float, default=None,
                        help="fault position on a line, %% from bus 1 (default: PF's, 50)")
    parser.add_argument("--clear-ms", type=float, nargs="+", default=[100.0],
                        help="clearing times in ms (default 100)")
    parser.add_argument("--trip-line", action="store_true",
                        help="clear a line fault by taking the line out of service")
    parser.add_argument("--cct", action="store_true", help="search the critical clearing time")
    parser.add_argument("--tstop", type=float, default=None,
                        help="simulated seconds (default [dynamics] tstop_fault_s)")
    cli.add_output_arg(parser)
    cli.add_confirm_arg(parser)
    args = parser.parse_args(argv)

    cfg = config.load()
    cli.check_write(cfg, args, parser=parser)
    dyn = config.dynamics(cfg)
    if args.tstop is not None:
        from dataclasses import replace
        dyn = replace(dyn, tstop_fault_s=args.tstop)
    output = cli.output_path(
        args, cfg, f"transient_{cli.safe_name(args.project)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)

    app = cli.open_project(args, cfg)
    print(cli.banner(app, args.project))
    target = dy.find_element(app, args.fault)
    if args.trip_line and target.GetClassName() != "ElmLne":
        parser.error("--trip-line needs a line in --fault")
    trip = target if args.trip_line else None
    clears = [ms / 1000 for ms in args.clear_ms]

    ok = True
    for scenario in cli.each_scenario(app, args):
        name = scenario.loc_name if scenario else "active"
        table, signals = dy.transient_stability(app, target, clears, dyn, trip, args.location_pct)
        for row in table.itertuples():
            if row.simulation != dy.OK:
                since = ("" if row.t_first_no_convergence_s is None
                         or row.t_first_no_convergence_s != row.t_first_no_convergence_s
                         else f", first at t = {row.t_first_no_convergence_s:g} s")
                print(f"WARNING: {name}, {row.clear_ms:g} ms: the RMS simulation did not converge "
                      f"({_warnings_text(row.no_convergence_warnings)}{since}, last time step "
                      f"{row.t_end_s:g} s); its results are not reliable")
        for ms, df in signals.items():
            df.to_csv(output / f"signals_{cli.safe_name(name)}_{ms:g}ms.csv", index=False)
        if args.cct:
            b = dy.critical_clearing_time(app, target, dyn, trip=trip,
                                          location_pct=args.location_pct)
            table = pd.concat([table, pd.DataFrame([{
                "clear_ms": None if b.cct_s is None else round(b.cct_s * 1000, 1),
                "stable": b.status != "UNSTABLE_AT_MIN", "status": f"CCT_{b.status}"}])],
                ignore_index=True)
            cct = "unstable already at 50 ms" if b.cct_s is None else (
                f">= {b.cct_s * 1000:.0f} ms" if b.status == "ABOVE_MAX"
                else f"{b.cct_s * 1000:.0f} ms")
            print(f"  Critical clearing time: {cct} ({b.evaluations} simulations)")
        table.to_csv(output / f"summary_{cli.safe_name(name)}.csv", index=False)
        print(f"\n{name}: fault at {args.fault}")
        print(table.to_string(index=False))
        cases = table[~table["status"].astype(str).str.startswith("CCT_")]
        ok &= bool(cases["stable"].all())
    print(f"\nTables in: {output}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
