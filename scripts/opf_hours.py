"""OPF in the hours that do not comply in a quasi-dynamic simulation.

Usage (GUI closed, licence available; on a copy of the project):

    python scripts/opf_hours.py --project "MyProject - copy" --scenario "RES scenario"
        --generators output/tables_MyProject/generators.csv
        [--results output/quasi_dynamic_...] [--levels ABCD] [--max-hours N]

--scenario and --generators: the same as in scripts/quasi_dynamic.py.

It reads from the results folder of scripts/quasi_dynamic.py (default: the
latest one) the hours with violations or without convergence, the dispatch
of each hour (dispatch_year.csv: P of each unit and of each RES) and its
setpoints (setpoints_year.csv). In each hour it sets those values, runs the
OPF with wider and wider controls (calculations.opf.LEVELS) and records the
first level with a solution:

  A  P of the committed units (P_min-P_max) + Q of machines and SVS
  B  A + transformer taps
  C  B + Q of the RES (cos phi >= [res].cosphi_min_q)
  D  C + different commitment: the OPF chooses which units produce (P from
     0 to P_max) and then it is repeated with that commitment respecting the
     minimum technical limits (column commitment: repaired = there is a
     solution with minimum technical limits; relaxed = only without them)
  E  D + RES curtailment (only with --levels ABCDE: the OPF minimises losses
     and curtails much more than needed; not valid to measure curtailment)

Constraints: those of config/settings.toml ([limits]): voltage, loading of
lines and transformers, P and Q of the interconnection. The model is left
as it was. It writes <results>/opf_hours.csv.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.calculations import opf  # noqa: E402
from pfauto.calculations import quasi_dynamic as qd  # noqa: E402
from pfauto.calculations.load_flow import run_load_flow  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.models.temporary import temporary_changes  # noqa: E402
from pfauto.project import activate_project, activate_scenario  # noqa: E402
from pfauto.timeseries import analysis as an  # noqa: E402
from pfauto.timeseries.dispatch import Hour  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", required=True, help="the one of quasi_dynamic.py")
    parser.add_argument("--results", default=None,
                        help="folder of quasi_dynamic.py (default: the latest)")
    parser.add_argument("--levels", default="ABCD")
    parser.add_argument("--max-hours", type=int, default=None)
    parser.add_argument("--generators", required=True,
                        help="generators.csv of export_tables.py (the one of quasi_dynamic.py)")
    args = parser.parse_args()

    cfg = config.load()
    lim, res = config.limits(cfg), config.res(cfg)
    folder = Path(args.results) if args.results else sorted(
        config.output_dir(cfg).glob("quasi_dynamic_*"))[-1]
    hours = pd.read_csv(folder / "hourly_pf.csv", parse_dates=["time"]).set_index("time")
    dispatch = pd.read_csv(folder / "dispatch_year.csv", index_col=0, parse_dates=True)
    setpoints = pd.read_csv(folder / "setpoints_year.csv", index_col=0, parse_dates=True)
    bad = hours[hours["status"] != "OK"].index
    if args.max_hours:
        bad = bad[:args.max_hours]
    p_limits = an.Fleet.from_csv(Path(args.generators)).table.set_index("generator")
    units = [c for c in dispatch.columns if c in p_limits.index]
    plants = [c for c in dispatch.columns if c in res.sites]
    if not plants:
        raise SystemExit(f"{folder / 'dispatch_year.csv'} has no P for each RES: run "
                         "scripts/quasi_dynamic.py again")
    print(f"{folder.name}: {len(bad)} hours that do not comply")

    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    activate_scenario(app, args.scenario)
    m = qd.read_model(app, plants, units)
    gens = {n: m.gens[n] for n in sorted(m.in_service)}
    rows, t0 = [], time.time()
    try:
        with temporary_changes(first_only=True) as T:
            qd._fixed_q_input_mode(T, m)
            opf.prepare_limits(T, app, lim)
            for i, ts in enumerate(bad, 1):
                d = dispatch.loc[ts]
                hour = Hour(float(d["load_MW"]), d[plants].astype(float),
                            float(d["curtailment_MW"]), d[units].astype(float))
                qd.apply_hour(T, m, hour)
                qd.apply_setpoints(T, m, setpoints.loc[ts])
                try:
                    run_load_flow(app)
                except RuntimeError:
                    pass
                r = opf.opf_by_levels(app, gens, hour.conventional_mw.to_dict(), p_limits, m.res,
                                      hour.res_mw.to_dict(), lim, args.levels, res.cosphi_min_q)
                rows.append({"time": ts, "load_MW": hour.load_mw,
                             "res_available_MW": float(hour.res_mw.sum()),
                             "status_qds": hours.at[ts, "status"],
                             "worst_violation_qds": hours.at[ts, "worst_violation"], **r})
                if i % 10 == 0 or i == len(bad):
                    lv = pd.Series([f["level"] or "-" for f in rows]).value_counts().to_dict()
                    print(f"  {i}/{len(bad)} ({time.time() - t0:.0f} s) levels: {lv}", flush=True)
    finally:
        try:
            run_load_flow(app)
        except RuntimeError:
            pass
    table = pd.DataFrame(rows)
    table.to_csv(folder / "opf_hours.csv", index=False)
    print("\nFirst level with a solution (- = none):")
    for n, k in table["level"].replace("", "-").value_counts().sort_index().items():
        print(f"  {n}: {k:4d} h  {opf.LEVELS.get(n, 'no solution even curtailing RES')}")
    if "commitment" in table:
        c = table["commitment"].fillna("").value_counts().to_dict()
        print(f"Commitment in the D/E hours: {c.get('repaired', 0)} h with a solution respecting "
              f"the minimum technical limits, {c.get('relaxed', 0)} h only without them")
    if "curtailment_MW" in table:
        e = table[table["level"] == "E"]
        if not e.empty:
            print(f"RES curtailment in the level E hours: {e['curtailment_MW'].sum() / 1000:.1f} GWh "
                  f"(mean {e['curtailment_MW'].mean():.0f} MW)")
    print(f"\nTable in: {folder / 'opf_hours.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
