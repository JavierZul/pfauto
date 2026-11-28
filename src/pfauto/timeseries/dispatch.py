"""Simple hourly dispatch for the quasi-dynamic simulation (without PF).

For each hour:

1. Available RES = capacity factor x installed capacity.
2. If there is a surplus (RES > load + losses + maximum export), the RES is
   curtailed in the same proportion at every plant (without a maximum export,
   nothing is curtailed).
3. What is missing (load + losses - RES - target import) is covered by the
   conventional units in merit order (`order` of technologies; within each
   one, from largest to smallest P_max): units are committed until the need
   is covered and all committed units are loaded at the same fraction
   between P_min and P_max. If the need does not reach the sum of P_min, the
   committed units go to P_min and the rest is exported. No must-run units.

The external grid (slack in PF) absorbs the error of the loss estimate. It
is a deliberately simple dispatch rule: it shows how the grid behaves hour
by hour, it does not optimise.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from pfauto.timeseries.analysis import ramps


@dataclass(frozen=True)
class Hour:
    """Dispatch of one hour."""
    load_mw: float
    res_mw: pd.Series            # MW per RES plant (already curtailed)
    curtailment_mw: float        # total curtailed RES
    conventional_mw: pd.Series   # MW per unit (0 = not committed)

    @property
    def committed(self) -> list[str]:
        return [g for g, p in self.conventional_mw.items() if p > 0]


def merit_order_dispatch(need_mw: float, fleet: pd.DataFrame,
                         order: tuple[str, ...] = ("hydro", "coal")) -> pd.Series:
    """MW per unit to cover `need_mw`. `fleet`: columns generator, technology,
    P_max_MW, P_min_MW (like the generators.csv of scripts/export_tables.py)."""
    rank = {t: i for i, t in enumerate(order)}
    f = fleet[fleet["technology"].isin(order)].copy()
    f["_o"] = f["technology"].map(rank)
    f = f.sort_values(["_o", "P_max_MW"], ascending=[True, False])
    p = pd.Series(0.0, index=fleet["generator"].tolist())
    if need_mw <= 0 or f.empty:
        return p
    total, chosen = 0.0, []
    for row in f.itertuples():
        chosen.append(row)
        total += row.P_max_MW
        if total >= need_mw:
            break
    p_min = sum(e.P_min_MW for e in chosen)
    p_max = sum(e.P_max_MW for e in chosen)
    frac = 0.0 if need_mw <= p_min else min(1.0, (need_mw - p_min) / (p_max - p_min))
    for e in chosen:
        p[e.generator] = e.P_min_MW + frac * (e.P_max_MW - e.P_min_MW)
    return p


def dispatch_hour(load_mw: float, res_available: pd.Series, fleet: pd.DataFrame,
                  max_export_mw: float | None = None, import_mw: float = 0.0,
                  losses_pct: float = 2.0,
                  order: tuple[str, ...] = ("hydro", "coal")) -> Hour:
    """Dispatch of one hour (see the module docstring)."""
    demand = load_mw * (1.0 + losses_pct / 100.0)
    res_total = float(res_available.sum())
    res_cap = demand + (max_export_mw if max_export_mw is not None else float("inf"))
    curtailment = max(0.0, res_total - res_cap)
    res = (res_available * ((res_total - curtailment) / res_total) if res_total > 0
           else res_available)
    need = demand - (res_total - curtailment) - import_mw
    return Hour(load_mw, res, curtailment, merit_order_dispatch(need, fleet, order))


def representative_hours(load: pd.Series, net: pd.Series) -> dict[str, pd.Timestamp]:
    """Extreme hours of the year: maximum and minimum load and net demand, and
    the largest up and down ramps of the net demand."""
    r = ramps(net)
    return {"peak_load": load.idxmax(), "min_load": load.idxmin(),
            "max_net_load": net.idxmax(), "min_net_load": net.idxmin(),
            "max_ramp_up": r.idxmax(), "max_ramp_down": r.idxmin()}


def days_of(hours, index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Every hour of `index` that falls on the days of `hours` (no repeats)."""
    days = {pd.Timestamp(h).normalize() for h in hours}
    return index[index.normalize().isin(days)]


def continuous_periods(index: pd.DatetimeIndex, step: str = "h") -> list[tuple]:
    """Blocks of consecutive hours of `index` as (start, end) with the end
    excluded (start of the hour after the last one of the block)."""
    if len(index) == 0:
        return []
    dt = pd.Timedelta(1, unit=step)
    index = index.sort_values()
    cuts = [0] + [i for i in range(1, len(index)) if index[i] - index[i - 1] != dt] + [len(index)]
    return [(index[a], index[b - 1] + dt) for a, b in zip(cuts[:-1], cuts[1:])]


def cap_units(fleet: pd.DataFrame, max_mw: dict) -> pd.DataFrame:
    """Fleet with P_max = min(P_max, limit) for the units in `max_mw`
    (a dispatch that takes the grid into account). Units left with a limit
    below P_min are removed. Error if a unit not in the fleet is named."""
    missing = sorted(set(max_mw) - set(fleet["generator"]))
    if missing:
        raise KeyError(f"Units not in the fleet: {missing}")
    f = fleet.copy()
    cap = f["generator"].map(max_mw).fillna(f["P_max_MW"])
    f["P_max_MW"] = f["P_max_MW"].clip(upper=cap)
    return f[f["P_max_MW"] >= f["P_min_MW"]].reset_index(drop=True)
