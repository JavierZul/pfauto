"""Wind speed -> wind power with a generic power curve.

Piecewise curve: 0 below the cut-in speed, cubic between cut-in and rated,
1 up to cut-out and 0 above. It is the usual shape of a modern IEC class II
turbine; the result is multiplied by (1 - losses) for wake, availability
and electrical losses.

Weather models (IFS, 9 km) smooth the mountain ridges where wind farms are
often located: the capacity factor comes out below the real one.
`scale_to_cf` multiplies the wind speed of each farm to reach a target
capacity factor ([series].wind_cf_target), keeping the hourly variability of
the model.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def power_curve(v, v_cut_in: float = 3.0, v_rated: float = 12.0, v_cut_out: float = 25.0):
    """Power in pu of rated for wind speeds `v` (m/s)."""
    v = np.asarray(v, dtype=float)
    p = np.clip((v**3 - v_cut_in**3) / (v_rated**3 - v_cut_in**3), 0.0, 1.0)
    p = np.where(v < v_cut_in, 0.0, p)
    return np.where(v >= v_cut_out, 0.0, p)


def wind_cf(wind: pd.Series, v_cut_in: float = 3.0, v_rated: float = 12.0,
            v_cut_out: float = 25.0, losses: float = 0.10) -> pd.Series:
    """Hourly capacity factor (0-1) from the wind speed at hub height."""
    p = power_curve(wind.to_numpy(), v_cut_in, v_rated, v_cut_out) * (1.0 - losses)
    return pd.Series(p, index=wind.index, name=wind.name)


def scale_to_cf(wind: pd.Series, cf_target: float, **kw) -> tuple[pd.Series, float]:
    """Multiply the wind speed by the factor that gives `cf_target` on average.

    Returns (hourly capacity factor, wind scale factor)."""
    lo, hi = 0.3, 4.0
    for _ in range(60):
        k = 0.5 * (lo + hi)
        if wind_cf(wind * k, **kw).mean() < cf_target:
            lo = k
        else:
            hi = k
    k = 0.5 * (lo + hi)
    return wind_cf(wind * k, **kw), k
