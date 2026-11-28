"""Quasi-dynamic simulation: hourly series of load and RES in PowerFactory.

Two engines:

- `simulate`: one load flow per hour written from Python. For each hour of
  the series the load, the RES output and the dispatch of the conventional
  units (`timeseries.dispatch.Hour`) are written to the active scenario, the
  load flow is run and the result is summarised (voltages, maximum loading,
  interconnection, losses, violations). It only uses verified attributes
  (`plini`/`qlini` of ElmLod, `pgini` and `outserv` of ElmSym/ElmGenstat).
- `simulate_qds`: native PF simulation (ComStatsim, see calculations/qds.py).

Everything runs inside `models.temporary.temporary_changes`: at the end
(even after an error) the original values are restored and the base case is
recomputed. Still, use a copy of the project.

Loads: all of them are scaled by the same factor (load of the hour / load of
the scenario). With `mode_inp = "PC"` only P is written (PF recomputes Q from
the cos phi); otherwise P and Q.

Uncommitted conventional units: with `stopped="condenser"`, those in
service in the scenario stay in service with P = 0 (synchronous condensers)
and the rest stay out; with `"off"`, all out of service.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from pfauto.analysis.limits import analyze_load_flow
from pfauto.attributes import get
from pfauto.calculations.load_flow import run_load_flow
from pfauto.config import Limits
from pfauto.export import tables as ap
from pfauto.models.temporary import temporary_changes
from pfauto.timeseries.dispatch import Hour

COLUMNS = ["time", "load_MW", "res_MW", "curtailment_MW", "conventional_MW",
           "units_committed", "converged", "status", "violations", "worst_violation",
           "u_min_pu", "u_min_bus", "u_max_pu", "u_max_bus", "max_loading_pct",
           "max_loading_element", "interconnection_MW", "interconnection_Mvar",
           "losses_MW"]


@dataclass
class Model:
    """Objects of the active scenario and their starting values."""
    loads: list             # (ElmLod, P0, Q0, mode_inp)
    res: dict               # name -> ElmGenstat
    gens: dict              # name -> ElmSym
    in_service: set         # names of the ElmSym in service at the start
    base_load_mw: float
    modes: dict = field(default_factory=dict)   # name -> av_mode (constv/constq) of those in service
    xnets: list = field(default_factory=list)   # ElmXnet


def read_model(app, res_names, gen_names) -> Model:
    """Objects of the active scenario. Error if a RES or unit is missing, or
    if a RES is out of service (use a scenario with the RES in service)."""
    loads = [(ld, get(ld, "plini", 0.0), get(ld, "qlini", 0.0), get(ld, "mode_inp"))
             for ld in app.GetCalcRelevantObjects("*.ElmLod") if not get(ld, "outserv", 0)]
    all_res = {g.loc_name: g for g in app.GetCalcRelevantObjects("*.ElmGenstat")}
    all_gens = {g.loc_name: g for g in app.GetCalcRelevantObjects("*.ElmSym")}
    missing = [n for n in res_names if n not in all_res] + \
              [n for n in gen_names if n not in all_gens]
    if missing:
        raise KeyError(f"Not found in the project: {', '.join(missing)}")
    off = [n for n in res_names if get(all_res[n], "outserv", 0)]
    if off:
        raise RuntimeError(f"RES out of service in this scenario: {', '.join(off)}. "
                           "Use a scenario with the RES in service.")
    gens = {n: all_gens[n] for n in gen_names}
    in_service = {n for n, g in gens.items() if not get(g, "outserv", 0)}
    return Model(loads=loads, res={n: all_res[n] for n in res_names}, gens=gens,
                 in_service=in_service, base_load_mw=sum(c[1] for c in loads),
                 modes={n: get(gens[n], "av_mode") for n in in_service},
                 xnets=list(app.GetCalcRelevantObjects("*.ElmXnet")))


def _fixed_q_input_mode(t, m: Model) -> list[str]:
    """Switch the fixed-Q machines (constq) to input mode "PQ" so that their Q
    is `qgini`: in mode "PC" with P = 0 the Q comes from S and cannot be
    scheduled (checked). Returns their names."""
    fixed = sorted(n for n, mode in m.modes.items() if mode == "constq")
    for n in fixed:
        t.set("qds", m.gens[n], "mode_inp", "PQ")
    return fixed


def apply_setpoints(t, m: Model, c) -> None:
    """Setpoints of one hour (row of `timeseries.setpoints.VoltageSchedule.
    evaluate`): `u_gen` on the constv machines, `q_fixed_mvar` on the constq
    ones (already in mode "PQ", see `_fixed_q_input_mode`) and `u_grid` on the
    external grid."""
    for n, mode in m.modes.items():
        if mode == "constv":
            t.set("qds", m.gens[n], "usetp", float(c["u_gen"]))
        elif mode == "constq":
            t.set("qds", m.gens[n], "qgini", float(c["q_fixed_mvar"]))
    for x in m.xnets:
        t.set("qds", x, "usetp", float(c["u_grid"]))


def apply_hour(t, m: Model, hour: Hour, stopped: str = "condenser") -> None:
    """Write the hour to the model with the temporary log `t`."""
    factor = hour.load_mw / m.base_load_mw
    for ld, p0, q0, mode in m.loads:
        t.set("qds", ld, "plini", p0 * factor)
        if mode != "PC":
            t.set("qds", ld, "qlini", q0 * factor)
    for name, p in hour.res_mw.items():
        t.set("qds", m.res[name], "pgini", float(p))
    for name, p in hour.conventional_mw.items():
        g = m.gens[name]
        if p > 0:
            t.set("qds", g, "outserv", 0)
            t.set("qds", g, "pgini", float(p))
        elif stopped == "condenser" and name in m.in_service:
            t.set("qds", g, "outserv", 0)
            t.set("qds", g, "pgini", 0.0)
        else:
            t.set("qds", g, "outserv", 1)


def _summary(app, lim: Limits, ts, hour: Hour) -> dict:
    row = {"time": ts, "load_MW": round(hour.load_mw, 1),
           "res_MW": round(float(hour.res_mw.sum()), 1),
           "curtailment_MW": round(hour.curtailment_mw, 1),
           "conventional_MW": round(float(hour.conventional_mw.sum()), 1),
           "units_committed": len(hour.committed)}
    try:
        lf = analyze_load_flow(app, lim)
    except RuntimeError:
        return {**row, "converged": False, "status": "NOT_CONVERGED", "violations": None}
    r = ap.scenario_summary(str(ts), ap.dispatch_table(app, str(ts)),
                             ap.loads_table(app, str(ts)), lf)
    viol = lf.violations
    row.update(converged=True, status="OK" if lf.ok else "VIOLATIONS", violations=len(viol),
               worst_violation=(f"{viol.iloc[0]['status']} {viol.iloc[0]['element']}"
                                if not viol.empty else ""),
               u_min_pu=r.get("u_min_pu"), u_max_pu=r.get("u_max_pu"),
               max_loading_pct=r.get("max_loading_pct"),
               max_loading_element=r.get("max_loading_element"),
               interconnection_MW=r["interconnection_MW"],
               interconnection_Mvar=r["interconnection_Mvar"], losses_MW=r["losses_MW"])
    if not lf.buses.empty:
        row.update(u_min_bus=lf.buses.iloc[0]["bus"], u_max_bus=lf.buses.iloc[-1]["bus"])
    return row


def simulate(app, m: Model, hours, lim: Limits | None = None, stopped: str = "condenser",
             progress=print, schedule=None) -> pd.DataFrame:
    """`hours`: iterable of (instant, Hour). One row per hour (COLUMNS).
    `schedule`: timeseries.setpoints.VoltageSchedule (None = scenario setpoints)."""
    lim = lim or Limits()
    hours = list(hours)
    setpoints = (schedule.evaluate(pd.Series([h.load_mw for _, h in hours],
                                             index=[ts for ts, _ in hours]))
                 if schedule is not None else None)
    rows = []
    try:
        with temporary_changes(first_only=True) as t:
            if setpoints is not None:
                _fixed_q_input_mode(t, m)
            for i, (ts, hour) in enumerate(hours, 1):
                apply_hour(t, m, hour, stopped)
                if setpoints is not None:
                    apply_setpoints(t, m, setpoints.loc[ts])
                rows.append(_summary(app, lim, ts, hour))
                if progress and (i % 24 == 0 or rows[-1]["status"] != "OK"):
                    f = rows[-1]
                    progress(f"  {ts}: {f['status']} (load {f['load_MW']:.0f} MW, "
                             f"RES {f['res_MW']:.0f} MW, {f['units_committed']} units)")
    finally:
        try:
            run_load_flow(app)
        except RuntimeError:
            pass
    return pd.DataFrame(rows, columns=COLUMNS)


# ---------------------------------------------------------------------------
# Native PF simulation (ComStatsim), see calculations/qds.py
# ---------------------------------------------------------------------------

@dataclass
class AnnualDispatch:
    """Hourly dispatch of the whole year (UTC index)."""
    load_mw: pd.Series
    res_mw: pd.DataFrame           # columns = RES plants (already curtailed)
    curtailment_mw: pd.Series
    conventional_mw: pd.DataFrame  # columns = units

    def hour(self, ts) -> Hour:
        return Hour(float(self.load_mw[ts]), self.res_mw.loc[ts],
                    float(self.curtailment_mw[ts]), self.conventional_mw.loc[ts])

    def table(self) -> pd.DataFrame:
        """Dispatch columns per hour (to join with the results)."""
        return pd.DataFrame({
            "load_MW": self.load_mw.round(1), "res_MW": self.res_mw.sum(axis=1).round(1),
            "curtailment_MW": self.curtailment_mw.round(1),
            "conventional_MW": self.conventional_mw.sum(axis=1).round(1),
            "units_committed": (self.conventional_mw > 0).sum(axis=1)})


def annual_dispatch(load: pd.Series, res_available: pd.DataFrame, fleet: pd.DataFrame,
                    **kw) -> AnnualDispatch:
    """`timeseries.dispatch.dispatch_hour` in every hour of `load`."""
    from pfauto.timeseries.dispatch import dispatch_hour
    hours = [dispatch_hour(float(load[t]), res_available.loc[t], fleet, **kw)
             for t in load.index]
    return AnnualDispatch(
        load_mw=load,
        res_mw=pd.DataFrame([h.res_mw for h in hours], index=load.index),
        curtailment_mw=pd.Series([h.curtailment_mw for h in hours], index=load.index),
        conventional_mw=pd.DataFrame([h.conventional_mw for h in hours], index=load.index))


def simulate_qds(app, m: Model, d: AnnualDispatch, periods, lim: Limits | None = None,
                 step_h: int = 1, progress=print, schedule=None, raw=None) -> pd.DataFrame:
    """Quasi-dynamic simulation with ComStatsim in each period (start, end) of
    `periods` (UTC instants, end excluded). The characteristics are created
    once for all periods and deleted at the end:

    - a common relative load factor on `plini` of every load (and on `qlini`
      if they are not in mode "PC");
    - absolute P of each RES and of each conventional unit in service in the
      scenario (P = 0 when not committed: synchronous condenser).

    `raw`: path of a CSV where every column of the ElmRes (loading of each
    branch, voltage of each bus...) is saved besides the summary.

    With `schedule` (timeseries.setpoints.VoltageSchedule), also: `usetp` of
    the constv machines and of the external grid and `qgini` of the constq
    ones (in mode "PQ" while the simulation lasts).

    PF does not accept characteristics on `outserv` (checked: the unit stays
    out): units out of service in the scenario cannot be dispatched; error if
    the dispatch gives them power.
    """
    from pfauto.calculations import qds as Q
    lim = lim or Limits()
    off = [g for g in d.conventional_mw
           if g not in m.in_service and d.conventional_mw[g].max() > 0]
    if off:
        raise RuntimeError(f"Dispatch with units out of service in the scenario: {off}. "
                           "Remove them from the fleet (ComStatsim cannot put them in service).")
    years = set(d.load_mw.index.year)
    if len(years) != 1:
        raise ValueError("The dispatch must cover a single year")
    year = years.pop()
    xnets = list(app.GetCalcRelevantObjects("*.ElmXnet"))
    grids = list(app.GetCalcRelevantObjects("*.ElmNet"))
    kv = {b.loc_name: get(b, "uknom") for b in app.GetCalcRelevantObjects("*.ElmTerm")}
    branches = [r.loc_name for c in ("ElmLne", "ElmTr2", "ElmTr3")
                for r in app.GetCalcRelevantObjects(f"*.{c}") if not get(r, "outserv", 0)]
    try:
        with temporary_changes() as T, Q.temporary_characteristics(app) as C:
            if schedule is not None:
                cs = schedule.evaluate(d.load_mw)
                u = C.series("u gen", Q.annual_vector(cs["u_gen"], year))
                q = C.series("q fixed", Q.annual_vector(cs["q_fixed_mvar"], year))
                for n in _fixed_q_input_mode(T, m):
                    C.assign(m.gens[n], "qgini", q)
                for n, mode in m.modes.items():
                    if mode == "constv":
                        C.assign(m.gens[n], "usetp", u)
                ux = C.series("u grid", Q.annual_vector(cs["u_grid"], year))
                for x in m.xnets:
                    C.assign(x, "usetp", ux)
            fc = C.series("load factor", Q.annual_vector(d.load_mw / m.base_load_mw, year),
                          Q.USAGE_RELATIVE)
            for ld, _p, _q, mode in m.loads:
                C.assign(ld, "plini", fc)
                if mode != "PC":
                    C.assign(ld, "qlini", fc)
            for n in d.res_mw:
                C.assign(m.res[n], "pgini", C.series(f"{n} P", Q.annual_vector(d.res_mw[n], year)))
            for n in d.conventional_mw:
                if n in m.in_service:
                    C.assign(m.gens[n], "pgini",
                             C.series(f"{n} P", Q.annual_vector(d.conventional_mw[n], year)))
            variables = [(x, "m:Q:bus1") for x in xnets] + \
                        [(r, v) for r in grids for v in ("c:LossP", "c:LoadP")]
            parts = []
            for i, (start, end) in enumerate(periods):
                parts.append(Q.read_results(
                    Q.run_qds(app, start, end, step_h, variables if i == 0 else ())))
                if progress:
                    progress(f"  ComStatsim {pd.Timestamp(start):%Y-%m-%d %H:%M} - "
                             f"{pd.Timestamp(end):%Y-%m-%d %H:%M}: {len(parts[-1])} instants")
            df = pd.concat(parts).sort_index()
            df = df[~df.index.duplicated()]
    finally:
        try:
            run_load_flow(app)
        except RuntimeError:
            pass
    if raw is not None:
        df.to_csv(raw)
    summary = Q.hourly_summary(df, kv, branches, [x.loc_name for x in xnets], lim,
                               grid=grids[0].loc_name if grids else None)
    table = d.table().join(summary, how="inner")
    table.index.name = "time"
    return table.reset_index()
