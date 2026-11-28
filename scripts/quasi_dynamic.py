"""Quasi-dynamic simulation: hourly series of load and RES in PowerFactory.

Usage (GUI closed, licence available; on a copy of the project):

    python scripts/quasi_dynamic.py --project "MyProject - copy" --scenario "RES scenario"
        --generators output/tables_MyProject/generators.csv
        [--mode hours|days|range|year] [--start 2018-07-01 --end 2018-07-08]
        [--engine pf|python | --compare] [--import-mw 0] [--losses-pct 2]

It needs in settings.toml: [series] (year; load_csv or load_country;
mean_load_mw to scale the load; coordinates of each RES), [res] (sites with
their installed capacity) and [technologies] (to know which units to
dispatch). --generators is the generators.csv of scripts/export_tables.py
(P max and P min of each unit).

For each hour: load (scaled to [series].mean_load_mw if set), RES with the
capacity factors from PVGIS / Open-Meteo (cached in data/series/raw),
merit-order dispatch (timeseries.dispatch; [quasi_dynamic].merit_order,
by default hydro and then coal), load flow in PF and a summary (voltages,
maximum loading, interconnection, losses, violations). The starting
scenario must have the RES in service and gives the topology, the voltage
setpoints and which units can be condensers.

Engines: pf = native PowerFactory ComStatsim (default); python = one load
flow per hour written from Python; --compare runs both.
Setpoints: with [quasi_dynamic.voltage_schedule] in settings.toml, a
voltage schedule as a function of the load (timeseries.setpoints.
VoltageSchedule: voltage of the machines, Q of the fixed-Q ones and voltage
of the external grid); --no-schedule (or without that section) keeps those
of the scenario.
Dispatch: merit order, with the maximum P of some units capped if
[quasi_dynamic.max_mw] is set; --no-caps uses the pure merit order.
Only the units in service in the scenario are dispatched (ComStatsim cannot
change outserv); uncommitted ones stay as condensers (P = 0).

Modes: hours = the 6 extreme hours of the year; days = the days of those
hours (default, up to 144 h); range = --start/--end; year = every hour
(slow).

The model is left as it was (models.temporary). It writes to
output/quasi_dynamic_<scenario>_<date>/: hourly_<engine>.csv (summary),
raw_pf.csv (every column of the ElmRes), dispatch_year.csv,
setpoints_year.csv, representative_hours.csv and PNG figures.
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.calculations import quasi_dynamic as qd  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project, activate_scenario  # noqa: E402
from pfauto.timeseries import analysis as an  # noqa: E402
from pfauto.timeseries import data  # noqa: E402
from pfauto.timeseries import dispatch as dp  # noqa: E402
from pfauto.timeseries.setpoints import VoltageSchedule  # noqa: E402


def _safe(text: str) -> str:
    return re.sub(r"[^\w.-]+", "_", text).strip("_")


def figures(table: pd.DataFrame, lim, folder: Path, title: str) -> None:
    t = table.set_index("time")
    fig, ax = plt.subplots(3, 1, figsize=(11, 8), sharex=True)
    ax[0].plot(t.index, t["load_MW"], label="Load")
    ax[0].plot(t.index, t["res_MW"], label="RES (after curtailment)")
    ax[0].plot(t.index, t["conventional_MW"], label="Conventional")
    ax[0].plot(t.index, t["interconnection_MW"], label="Interconnection (import > 0)")
    ax[0].set_ylabel("MW")
    ax[0].legend(fontsize=8, ncol=2)
    ax[1].plot(t.index, t["u_min_pu"], label="U min")
    ax[1].plot(t.index, t["u_max_pu"], label="U max")
    for u in (lim.u_min_pu, lim.u_max_pu):
        ax[1].axhline(u, color="grey", ls="--", lw=0.8)
    ax[1].set_ylabel("pu")
    ax[1].legend(fontsize=8)
    ax[2].plot(t.index, t["max_loading_pct"], label="Max. branch loading")
    ax[2].axhline(lim.loading_max_pct, color="grey", ls="--", lw=0.8)
    ax[2].set_ylabel("%")
    ax[2].legend(fontsize=8)
    ax[0].set_title(title)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(folder / "fig_timeseries.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4))
    loading = t["max_loading_pct"].dropna().sort_values(ascending=False).reset_index(drop=True)
    ax.plot(100 * loading.index / max(len(loading), 1), loading)
    ax.axhline(lim.loading_max_pct, color="grey", ls="--", lw=0.8)
    ax.set_xlabel("% of simulated hours")
    ax.set_ylabel("Max. branch loading (%)")
    ax.set_title("Duration curve of the maximum branch loading")
    fig.tight_layout()
    fig.savefig(folder / "fig_loading_duration.png", dpi=150)
    plt.close(fig)


def compare(pf: pd.DataFrame, py: pd.DataFrame) -> pd.DataFrame:
    """Hour-by-hour differences between the native and the Python simulation."""
    cols = ["u_min_pu", "u_max_pu", "max_loading_pct", "interconnection_MW",
            "interconnection_Mvar", "losses_MW"]
    a, b = pf.set_index("time"), py.set_index("time")
    a.index, b.index = pd.to_datetime(a.index, utc=True), pd.to_datetime(b.index, utc=True)
    t = pd.DataFrame(index=a.index.intersection(b.index))
    for c in cols:
        t[f"{c}_pf"] = pd.to_numeric(a[c], errors="coerce")
        t[f"{c}_python"] = pd.to_numeric(b[c], errors="coerce")
        t[f"{c}_diff"] = t[f"{c}_pf"] - t[f"{c}_python"]
    t["status_pf"], t["status_python"] = a["status"], b["status"]
    return t


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--study-case", default=None)
    parser.add_argument("--scenario", required=True, help="starting scenario (with the RES)")
    parser.add_argument("--engine", choices=["pf", "python"], default="pf",
                        help="pf = native ComStatsim (default); python = one LF per hour")
    parser.add_argument("--compare", action="store_true",
                        help="run both engines and compare hour by hour")
    parser.add_argument("--mode", choices=["hours", "days", "range", "year"], default="days")
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    parser.add_argument("--no-schedule", action="store_true",
                        help="keep the scenario setpoints all year (no voltage schedule)")
    parser.add_argument("--no-caps", action="store_true",
                        help="pure merit-order dispatch, without [quasi_dynamic.max_mw]")
    parser.add_argument("--import-mw", type=float, default=0.0, help="target import in MW")
    parser.add_argument("--losses-pct", type=float, default=2.0)
    parser.add_argument("--generators", required=True,
                        help="generators.csv of scripts/export_tables.py")
    args = parser.parse_args()
    if args.mode == "range" and not (args.start and args.end):
        parser.error("--mode range needs --start and --end")

    cfg = config.load()
    s, res, lim = config.series(cfg), config.res(cfg), config.limits(cfg)
    options = cfg.get("quasi_dynamic", {})
    if s.year is None or not res.sites:
        parser.error("[series].year and [res.sites] are needed in settings.toml")
    fleet = an.Fleet.from_csv(Path(args.generators)).table
    if fleet.empty:
        parser.error(f"{args.generators} has no units with a technology: set "
                     "[technologies] in settings.toml and export the tables again")

    # --- Series and hours to simulate (without PF) ---
    if s.load_csv:
        load = data.csv_load(Path(s.load_csv), s.year)
    elif s.load_country:
        load = data.entsoe_load(s.data_path(), s.year, s.load_country)
    else:
        parser.error("[series].load_csv or [series].load_country is needed in settings.toml")
    if s.mean_load_mw:
        load = an.scale(load, s.mean_load_mw)
    mw = {n: st.mw for n, st in res.sites.items()}
    res_gen = an.res_generation(data.capacity_factors(s, res)[0], mw)
    net = load - res_gen.sum(axis=1)
    extremes = dp.representative_hours(load, net)
    if args.mode == "hours":
        index = pd.DatetimeIndex(sorted(set(extremes.values())))
    elif args.mode == "days":
        index = dp.days_of(extremes.values(), load.index)
    elif args.mode == "range":
        index = load.loc[pd.Timestamp(args.start, tz="UTC"):pd.Timestamp(args.end, tz="UTC")].index
    else:
        index = load.index

    output = config.output_dir(cfg) / (
        f"quasi_dynamic_{_safe(args.scenario)}_{datetime.now():%Y%m%d_%H%M%S}")
    output.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"case": k, "time": v, "load_MW": round(load[v], 1),
                   "res_MW": round(res_gen.loc[v].sum(), 1), "net_demand_MW": round(net[v], 1)}
                  for k, v in extremes.items()]).to_csv(output / "representative_hours.csv",
                                                        index=False)

    # --- PowerFactory: starting scenario and dispatch ---
    app = connect(cfg)
    activate_project(app, args.project, args.study_case)
    activate_scenario(app, args.scenario)
    model = qd.read_model(app, list(mw), fleet["generator"].tolist())
    # Only the units in service in the scenario: ComStatsim cannot change
    # outserv (and this way both engines dispatch the same).
    off = sorted(set(fleet["generator"]) - model.in_service)
    fleet = fleet[fleet["generator"].isin(model.in_service)]
    caps = {} if args.no_caps else options.get("max_mw", {})
    if caps:
        fleet = dp.cap_units(fleet, {k: v for k, v in caps.items() if k in set(fleet["generator"])})
        print(f"Dispatch caps (MW): {caps}")
    print(f"Available units: {len(fleet)} (out of service in the scenario: "
          f"{', '.join(off) or 'none'})")
    order = tuple(options.get("merit_order", ("hydro", "coal")))
    dispatch = qd.annual_dispatch(load, res_gen, fleet, max_export_mw=s.interconnection_mw,
                                  import_mw=args.import_mw, losses_pct=args.losses_pct,
                                  order=order)
    dispatch.table().join(dispatch.conventional_mw.round(2)).join(
        dispatch.res_mw.round(2)).to_csv(output / "dispatch_year.csv")
    print(f"{len(index)} hours to simulate ({args.mode}), starting scenario '{args.scenario}'")

    schedule = (None if args.no_schedule or "voltage_schedule" not in options
                else VoltageSchedule.from_config(options["voltage_schedule"]))
    if schedule is not None:
        print(f"Voltage schedule: {schedule}")
        schedule.evaluate(load).round(4).to_csv(output / "setpoints_year.csv")
    engines = ["pf", "python"] if args.compare else [args.engine]
    tables = {}
    for engine in engines:
        t0 = datetime.now()
        if engine == "pf":
            tables[engine] = qd.simulate_qds(app, model, dispatch, dp.continuous_periods(index),
                                             lim, schedule=schedule, raw=output / "raw_pf.csv")
        else:
            tables[engine] = qd.simulate(app, model, [(ts, dispatch.hour(ts)) for ts in index],
                                         lim, "condenser", schedule=schedule)
        seconds = (datetime.now() - t0).total_seconds()
        t = tables[engine]
        t.to_csv(output / f"hourly_{engine}.csv", index=False)
        figures(t.assign(time=pd.to_datetime(t["time"], utc=True)), lim, output,
                f"Quasi-dynamic simulation ({s.year}, base '{args.scenario}', {engine})")
        for f in ("fig_timeseries.png", "fig_loading_duration.png"):
            (output / f).replace(output / f.replace(".png", f"_{engine}.png"))
        bad = t[t["status"] != "OK"]
        print(f"\n[{engine}] {len(t)} hours in {seconds:.0f} s: {len(t) - len(bad)} OK, "
              f"{(t['status'] == 'VIOLATIONS').sum()} with violations, "
              f"{(t['status'] == 'NOT_CONVERGED').sum()} not converged")
        if not bad.empty:
            print(bad["worst_violation"].str.split(" ").str[:2].str.join(" ")
                  .value_counts().head(10).to_string())

    if args.compare:
        c = compare(tables["pf"], tables["python"])
        c.to_csv(output / "comparison_pf_python.csv")
        diff = c[[x for x in c.columns if x.endswith("_diff")]].abs().max()
        print("\nMaximum difference |pf - python| per quantity:\n" + diff.round(4).to_string())
        print(f"Hours with a different status: {(c['status_pf'] != c['status_python']).sum()}")
    print(f"\nResults in: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
