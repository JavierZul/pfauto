"""Hourly schedule of voltage setpoints as a function of the load (without PF).

With the setpoints of a single scenario all year (meant for the peak), at
low load there is usually too much reactive power: high Q through the
external grid and overvoltages. The schedule interpolates linearly, from
the load of each hour, three setpoints:

- `u_gen`: voltage of the machines in voltage control (constv);
- `q_fixed_mvar`: Q of the fixed-Q machines (constq), for example
  synchronous condensers;
- `u_grid`: voltage of the external grid.

The defaults (a single point: 1.0 pu, 0 Mvar, 1.0 pu) give constant
setpoints; those of each grid are tuned with a search over a few
representative hours and set in [quasi_dynamic.voltage_schedule] of
settings.toml (see scripts/quasi_dynamic.py).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class VoltageSchedule:
    load_mw: tuple[float, ...] = (0.0,)   # interpolation points (MW)
    u_gen: tuple[float, ...] = (1.0,)
    q_fixed_mvar: tuple[float, ...] = (0.0,)
    u_grid: tuple[float, ...] = (1.0,)

    @classmethod
    def from_config(cls, values: dict) -> "VoltageSchedule":
        """From a dict like [quasi_dynamic.voltage_schedule] (lists -> tuples)."""
        return cls(**{k: tuple(float(x) for x in v) for k, v in values.items()})

    def __post_init__(self):
        n = len(self.load_mw)
        if any(len(v) != n for v in (self.u_gen, self.q_fixed_mvar, self.u_grid)):
            raise ValueError("Every list must have as many values as load_mw")
        if list(self.load_mw) != sorted(self.load_mw):
            raise ValueError("load_mw must be in increasing order")

    def evaluate(self, load: pd.Series) -> pd.DataFrame:
        """Setpoints per hour (outside the range of `load_mw`, those of the end)."""
        x = load.to_numpy(dtype=float)
        return pd.DataFrame({
            "u_gen": np.interp(x, self.load_mw, self.u_gen),
            "q_fixed_mvar": np.interp(x, self.load_mw, self.q_fixed_mvar),
            "u_grid": np.interp(x, self.load_mw, self.u_grid)}, index=load.index)
