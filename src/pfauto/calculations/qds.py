"""Native PowerFactory quasi-dynamic simulation (ComStatsim).

Verified in PowerFactory 2026 SP3 (docs/verified_attributes.md):

- Series are given as time characteristics `ChaTime` in the project's
  characteristics folder (`app.GetProjectFolder("chars")`): `source = 0`
  (table), `repeat = 3` (yearly), `cunit = 0` + `stepSize = 1` (hourly) ->
  `vector` of 8784 values (leap year; PF fixes the length and
  `SetAttribute("vector", list)` only accepts that length).
  `usage`: 0 = relative in %, 1 = relative (factor), 2 = absolute.
- They are assigned to a parameter with a `ChaRef` inside the element, named
  after the parameter (`plini`, `pgini`...) with `typ_id` = the
  characteristic.
- Hourly index: PF evaluates the hour of the year in fixed local time UTC+1
  (no daylight saving): the UTC instant t uses vector[hour_of_year(t) + 1].
  `annual_vector` already accounts for it (`OFFSET_H`).
- ComStatsim: `calcPeriod = 4` (user period), `startTime`/`endTime` in
  seconds since 1970 (UTC; the end is excluded), `stepSize` + `stepUnit`
  (2 = hours). It writes to `results` (ElmRes); by default it stores m:u of
  the buses, c:loading of the branches, P of the external grid and c:umin,
  c:umax, c:Maxloading, c:LoadP of each grid. `ElmRes.AddVariable(obj, var)`
  adds columns. `b:noconv` marks the non-converged instants.
- After running, PF leaves the study case time (`IntCase.iStudyTime`) at the
  last instant, and the characteristics stay active in any later load flow:
  `temporary_characteristics` deletes them and restores the time at the end.
"""

from __future__ import annotations

from contextlib import contextmanager

import pandas as pd

from pfauto.attributes import get

OFFSET_H = 1            # PF: fixed local time UTC+1 (verified)
YEAR_LENGTH = 8784      # vector of a yearly hourly ChaTime
USAGE_PERCENT, USAGE_RELATIVE, USAGE_ABSOLUTE = 0, 1, 2
PREFIX = "pfauto "
CALC_USER = 4           # ComStatsim.calcPeriod: startTime-endTime period
UNIT_HOURS = 2          # ComStatsim.stepUnit
_NO_VALUE = 1e30        # ElmRes returns ~1e35 where there is no result


# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------

def epoch(ts) -> int:
    """Seconds since 1970 (UTC) of an instant (naive = UTC)."""
    t = pd.Timestamp(ts)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return int(t.timestamp())


def annual_vector(series: pd.Series, year: int, offset_h: int = OFFSET_H,
                  length: int = YEAR_LENGTH) -> list[float]:
    """Vector of a yearly hourly ChaTime from an hourly series with a UTC
    index. Position k is the one PF uses at the UTC instant 1-Jan-`year` + k
    - `offset_h` hours. What the series does not cover (the hour of the
    previous year at the start and the padding up to 8784) is filled with
    the nearest value."""
    if series.index.tz is None:
        series = series.tz_localize("UTC")
    instants = (pd.date_range(f"{year}-01-01", periods=length, freq="h", tz="UTC")
                - pd.Timedelta(hours=offset_h))
    v = series.reindex(instants).ffill().bfill()
    if v.isna().any():
        raise ValueError("The series has no values in the requested year")
    return [float(x) for x in v.to_numpy()]


def results_table(times: list[float], columns: dict[str, list[float]]) -> pd.DataFrame:
    """DataFrame with a UTC index and one column per "object|variable"; the
    values without a PF result (~1e35) become NaN."""
    df = pd.DataFrame(columns, index=pd.to_datetime(times, unit="s", utc=True))
    df.index.name = "time"
    return df.mask(df.abs() > _NO_VALUE)


# ---------------------------------------------------------------------------
# Characteristics
# ---------------------------------------------------------------------------

class Characteristics:
    """Creates ChaTime and ChaRef and remembers them to delete them later."""

    def __init__(self, app):
        self.app = app
        self.folder = app.GetProjectFolder("chars")
        if self.folder is None:
            raise RuntimeError("The project has no characteristics folder")
        self.created, self.refs = [], []

    def series(self, name: str, values: list[float], usage: int = USAGE_ABSOLUTE):
        """Yearly hourly ChaTime `PREFIX + name` (replaced if it exists)."""
        name = PREFIX + name
        for old in self.folder.GetContents(f"{name}.ChaTime"):
            old.Delete()
        cha = self.folder.CreateObject("ChaTime", name)
        cha.source, cha.usage, cha.repeat, cha.cunit, cha.stepSize = 0, usage, 3, 0, 1
        n = cha.GetAttributeLength("vector")
        if len(values) != n:
            cha.Delete()
            raise ValueError(f"{name}: {len(values)} values; PF expects {n}")
        cha.SetAttribute("vector", list(values))
        self.created.append(cha)
        return cha

    def assign(self, obj, parameter: str, cha):
        """ChaRef `parameter` in `obj`. Error if it already has a
        characteristic on that parameter (nothing of the user is overwritten)."""
        if obj.GetContents(f"{parameter}.ChaRef"):
            raise RuntimeError(f"{obj.loc_name} already has a characteristic on '{parameter}'")
        ref = obj.CreateObject("ChaRef", parameter)
        ref.typ_id = cha
        self.refs.append(ref)
        return ref

    def cleanup(self) -> None:
        for o in self.refs + self.created:
            try:
                o.Delete()
            except Exception:
                pass
        self.refs.clear()
        self.created.clear()


@contextmanager
def temporary_characteristics(app):
    """Characteristics deleted at the end; it also restores the study case
    time, which ComStatsim leaves at its last instant."""
    case = app.GetActiveStudyCase()
    time = get(case, "iStudyTime")
    c = Characteristics(app)
    try:
        yield c
    finally:
        c.cleanup()
        if time is not None:
            case.SetAttribute("iStudyTime", time)


# ---------------------------------------------------------------------------
# Running and reading
# ---------------------------------------------------------------------------

_OPTIONS = ("calcPeriod", "startTime", "endTime", "stepSize", "stepUnit")


def run_qds(app, start, end, step_h: int = 1, variables=()):
    """Run ComStatsim from `start` to `end` (UTC instants; `end` is excluded)
    with a step of `step_h` hours. `variables`: (object, variable) to add to
    the ElmRes. Restores the command options. Returns the ElmRes."""
    qds = app.GetFromStudyCase("ComStatsim")
    if qds is None:
        raise RuntimeError("The study case has no ComStatsim")
    previous = {a: get(qds, a) for a in _OPTIONS}
    try:
        qds.calcPeriod, qds.stepSize, qds.stepUnit = CALC_USER, step_h, UNIT_HOURS
        if variables:
            if qds.results is None:          # the ElmRes is created on the first run
                qds.startTime = qds.endTime = epoch(start)
                qds.Execute()
            for obj, var in variables:
                qds.results.AddVariable(obj, var)
        qds.startTime, qds.endTime = epoch(start), epoch(end)
        code = qds.Execute()
        if code != 0:
            raise RuntimeError(f"The quasi-dynamic simulation failed (code {code})")
    finally:
        for a, v in previous.items():
            if v is not None:
                qds.SetAttribute(a, v)
    return qds.results


def read_results(res) -> pd.DataFrame:
    """Every column of the ElmRes as a DataFrame ("object|variable")."""
    res.Load()
    try:
        rows = res.GetNumberOfRows()
        times = [res.GetValue(r, -1)[1] for r in range(rows)]
        columns = {}
        for c in range(res.GetNumberOfColumns()):
            obj = res.GetObject(c)
            name = f"{obj.loc_name if obj is not None else '?'}|{res.GetVariable(c)}"
            if name in columns and obj is not None:
                name += f"|{obj.GetClassName()}"
            columns[name] = [res.GetValue(r, c)[1] for r in range(rows)]
    finally:
        res.Release()
    return results_table(times, columns)


# ---------------------------------------------------------------------------
# Hourly summary (pure)
# ---------------------------------------------------------------------------

SUMMARY_COLUMNS = ["converged", "status", "violations", "worst_violation", "u_min_pu",
                   "u_min_bus", "u_max_pu", "u_max_bus", "max_loading_pct",
                   "max_loading_element", "interconnection_MW", "interconnection_Mvar",
                   "losses_MW", "load_MW_pf"]
DEENERGIZED_U = 0.1   # pu: below it, a bus without voltage (not counted as undervoltage)


def _arg(df: pd.DataFrame, method: str) -> pd.Series:
    """idxmin/idxmax per row; None in rows without any value."""
    return df.apply(lambda r: getattr(r, method)() if r.notna().any() else None, axis=1)


def hourly_summary(df: pd.DataFrame, bus_kv: dict, branches: list[str], xnets: list[str],
                   lim, grid: str | None = None) -> pd.DataFrame:
    """One row per instant from the ElmRes columns.

    - Voltages: columns "<bus>|m:u" of `bus_kv` (nominal kV), against
      `lim.voltage_range(kV)`; buses without voltage are ignored.
    - Loading: "<branch>|c:loading" of `branches` (lines and transformers),
      against `lim.loading_max_pct`. (c:Maxloading of the grid is not used: it
      includes other elements and does not match the maximum loading of lines
      and transformers.)
    - Interconnection: "<xnet>|m:P:bus1" and "m:Q:bus1" (sum), against the
      limits of `lim`.
    - Losses and load: "<grid>|c:LossP" and "c:LoadP" of `grid` (the first
      ElmNet that appears if None).
    Generator cos phi is not checked.
    """
    idx = df.index
    out = pd.DataFrame(index=idx, columns=SUMMARY_COLUMNS)
    noconv = [c for c in df.columns if c.endswith("|b:noconv")]
    out["converged"] = ~(df[noconv[0]].fillna(0) > 0) if noconv else True

    cols_u = {b: f"{b}|m:u" for b in bus_kv if f"{b}|m:u" in df}
    u = df[list(cols_u.values())].rename(columns={v: k for k, v in cols_u.items()})
    u = u.mask(u < DEENERGIZED_U)
    ranges = pd.DataFrame([lim.voltage_range(bus_kv[b]) for b in u.columns],
                          index=u.columns, columns=["lo", "hi"])
    viol_u_lo = u.lt(ranges["lo"], axis=1)
    viol_u_hi = u.gt(ranges["hi"], axis=1)

    cols_c = {r: f"{r}|c:loading" for r in branches if f"{r}|c:loading" in df}
    loading = df[list(cols_c.values())].rename(columns={v: k for k, v in cols_c.items()})
    viol_c = loading.gt(lim.loading_max_pct)

    p = sum((df[f"{x}|m:P:bus1"] for x in xnets if f"{x}|m:P:bus1" in df),
            pd.Series(0.0, index=idx))
    q = sum((df[f"{x}|m:Q:bus1"] for x in xnets if f"{x}|m:Q:bus1" in df),
            pd.Series(0.0, index=idx))

    out["u_min_pu"], out["u_min_bus"] = u.min(axis=1), _arg(u, "idxmin")
    out["u_max_pu"], out["u_max_bus"] = u.max(axis=1), _arg(u, "idxmax")
    out["max_loading_pct"] = loading.max(axis=1)
    out["max_loading_element"] = _arg(loading, "idxmax")
    out["interconnection_MW"], out["interconnection_Mvar"] = p, q
    grids = [c.split("|")[0] for c in df.columns if c.endswith("|c:LossP")]
    grid = grid or (grids[0] if grids else None)
    out["losses_MW"] = df.get(f"{grid}|c:LossP")
    out["load_MW_pf"] = df.get(f"{grid}|c:LoadP")

    no_limit = pd.Series(False, index=idx)
    p_max, q_max = lim.interconnection_p_mw, lim.interconnection_q_mvar
    over_p = p.abs() > p_max if p_max is not None else no_limit
    over_q = q.abs() > q_max if q_max is not None else no_limit
    n = viol_u_lo.sum(axis=1) + viol_u_hi.sum(axis=1) + viol_c.sum(axis=1) + over_p + over_q
    out["violations"] = n.astype(int)

    def worst(t):
        if not out.at[t, "converged"]:
            return "NOT_CONVERGED"
        if viol_c.loc[t].any():
            e = loading.loc[t][viol_c.loc[t]].idxmax()
            return f"OVERLOAD {e} {loading.at[t, e]:.1f} %"
        if viol_u_lo.loc[t].any():
            b = u.loc[t][viol_u_lo.loc[t]].idxmin()
            return f"LOW {b} {u.at[t, b]:.3f} pu"
        if viol_u_hi.loc[t].any():
            b = u.loc[t][viol_u_hi.loc[t]].idxmax()
            return f"HIGH {b} {u.at[t, b]:.3f} pu"
        if over_q.loc[t]:
            return f"OVER_Q interconnection {q.at[t]:.0f} Mvar"
        if over_p.loc[t]:
            return f"OVER_P interconnection {p.at[t]:.0f} MW"
        return ""
    out["worst_violation"] = [worst(t) for t in idx]
    out["status"] = ["NOT_CONVERGED" if not c else ("OK" if v == 0 else "VIOLATIONS")
                     for c, v in zip(out["converged"], out["violations"])]
    return out
