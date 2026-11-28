"""Analysis of hourly load and RES series (without PowerFactory).

Conventions:
- pandas series with an hourly index; MW (hourly means) and MWh;
- net demand = load - RES;
- ramp over h hours at t = x(t) - x(t - h). Positive = the net demand rises
  and the conventional units / imports have to follow.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


def scale(load: pd.Series, mean_mw: float) -> pd.Series:
    """Load scaled linearly so that its mean is `mean_mw`."""
    return load * (mean_mw / load.mean())


def res_generation(cf: pd.DataFrame, mw: dict) -> pd.DataFrame:
    """MW per plant: capacity factor (columns = plants) x installed capacity."""
    missing = sorted(set(mw) - set(cf.columns))
    if missing:
        raise KeyError(f"No capacity factor for {missing}")
    return cf[list(mw)].mul(pd.Series(mw))


def ramps(series: pd.Series, hours: int = 1) -> pd.Series:
    """Change over `hours` consecutive hours (without the first, NaN, values)."""
    return series.diff(hours).dropna()


# --- Conventional fleet --------------------------------------------------------

@dataclass(frozen=True)
class Fleet:
    """Conventional fleet by technology (from the generators.csv of
    scripts/export_tables.py)."""
    table: pd.DataFrame          # columns: generator, technology, P_max_MW, P_min_MW

    @classmethod
    def from_csv(cls, path, technologies=None, res=("wind", "solar", "RES")) -> "Fleet":
        """Generators of `technologies` (by default, all those that have a
        technology that is not in `res`)."""
        df = pd.read_csv(path)
        if technologies is None:
            keep = df["technology"].notna() & ~df["technology"].isin(res)
        else:
            keep = df["technology"].isin(technologies)
        return cls(df[keep].reset_index(drop=True))

