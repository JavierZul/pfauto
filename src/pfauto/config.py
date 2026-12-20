"""Reading config/settings.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

# src/pfauto/config.py -> repository root. Valid when running from the
# repository or with an editable install (pip install -e .).
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "config" / "settings.toml"
EXAMPLE_PATH = ROOT / "config" / "settings.example.toml"


def load(path: str | os.PathLike | None = None) -> dict:
    """Load the configuration.

    Priority: the `path` argument, the PFAUTO_CONFIG environment variable,
    config/settings.toml in the repository and, if that local file does not
    exist (fresh clone), the versioned config/settings.example.toml.
    """
    path = path or os.environ.get("PFAUTO_CONFIG")
    if path is None:
        path = DEFAULT_PATH if DEFAULT_PATH.exists() else EXAMPLE_PATH
    path = Path(path)
    with open(path, "rb") as f:
        return tomllib.load(f)


def output_dir(cfg: dict) -> Path:
    """Results folder, created if it does not exist."""
    path = Path(cfg["paths"]["output"])
    if not path.is_absolute():
        path = ROOT / path
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass(frozen=True)
class Limits:
    """Operating limits (section [limits]).

    `loading_max_pct` is the loading limit of lines and transformers in normal
    operation; `loading_max_n1_pct`, the one allowed in N-1 contingencies.
    Limits set to None are not checked (generator cos phi and
    interconnection, by default).

    Voltage: `u_min_pu`/`u_max_pu` apply to every bus except those of
    `kv_ehv` kV or more when `u_min_ehv_pu`/`u_max_ehv_pu` are not None. In
    N-1 (`n1()`) the *_n1_* ranges are used; by default, the unlimited-time
    ranges of the SO GL (Regulation (EU) 2017/1485, annex II, Continental
    Europe): 0.90-1.118 pu at 110-300 kV (0.90-1.10 is used below `kv_ehv`)
    and 0.90-1.05 pu at 300-400 kV.
    """
    u_min_pu: float = 0.95
    u_max_pu: float = 1.05
    loading_max_pct: float = 100.0     # above: overload (base case)
    loading_max_n1_pct: float = 100.0  # above: overload (N-1)
    cosphi_gen_min: float | None = None   # synchronous (ElmSym); None = not checked
    cosphi_res_min: float | None = None   # RES (ElmGenstat); None = not checked
    interconnection_p_mw: float | None = None    # max |P| through each external grid
    interconnection_q_mvar: float | None = None  # max |Q| through each external grid
    kv_ehv: float = 300.0                # from here on, "extra high voltage" limits
    u_min_ehv_pu: float | None = None    # None = those of u_min_pu / u_max_pu
    u_max_ehv_pu: float | None = None
    u_min_n1_pu: float = 0.90            # N-1, buses < kv_ehv
    u_max_n1_pu: float = 1.10
    u_min_n1_ehv_pu: float = 0.90        # N-1, buses >= kv_ehv
    u_max_n1_ehv_pu: float = 1.05

    def voltage_range(self, kv: float | None) -> tuple[float, float]:
        """(U min, U max) in pu for a bus of `kv` kV."""
        if kv is not None and kv >= self.kv_ehv:
            return (self.u_min_ehv_pu if self.u_min_ehv_pu is not None else self.u_min_pu,
                    self.u_max_ehv_pu if self.u_max_ehv_pu is not None else self.u_max_pu)
        return self.u_min_pu, self.u_max_pu

    def n1(self) -> "Limits":
        """N-1 limits: N-1 loading and N-1 voltage ranges per level."""
        return replace(self, loading_max_pct=self.loading_max_n1_pct,
                       u_min_pu=self.u_min_n1_pu, u_max_pu=self.u_max_n1_pu,
                       u_min_ehv_pu=self.u_min_n1_ehv_pu,
                       u_max_ehv_pu=self.u_max_n1_ehv_pu)

    def describe(self) -> str:
        """One-line text with the limits that are checked."""
        low, high = self.voltage_range(None), self.voltage_range(self.kv_ehv)
        parts = [f"U {low[0]}-{low[1]} pu"]
        if high != low:
            parts[0] += (f" (< {self.kv_ehv:.0f} kV), {high[0]}-{high[1]} pu"
                         f" (>= {self.kv_ehv:.0f} kV)")
        parts.append(f"loading <= {self.loading_max_pct} %")
        if self.cosphi_gen_min is not None:
            parts.append(f"synchronous cos phi >= {self.cosphi_gen_min}")
        if self.cosphi_res_min is not None:
            parts.append(f"RES cos phi >= {self.cosphi_res_min}")
        if self.interconnection_p_mw is not None:
            parts.append(f"external grid |P| <= {self.interconnection_p_mw:.0f} MW")
        if self.interconnection_q_mvar is not None:
            parts.append(f"external grid |Q| <= {self.interconnection_q_mvar:.0f} Mvar")
        return ", ".join(parts)


def limits(cfg: dict) -> Limits:
    """Limits of section [limits]; missing values take the default."""
    return Limits(**cfg.get("limits", {}))


@dataclass(frozen=True)
class Demand:
    """Expected composition of the demand (section [demand]).

    Each check is done only if its value is set: `scenarios_mw` (the total
    demand must be one of them), `residential_share` (residential /
    industrial split) and `cosphi_residential`/`cosphi_industrial`
    (inductive cos phi of each load). The category of a load comes from its
    name: it is industrial if it contains `industrial_pattern`.
    """
    scenarios_mw: tuple[float, ...] = ()
    residential_share: float | None = None
    cosphi_residential: float | None = None
    cosphi_industrial: float | None = None
    industrial_pattern: str = "Ind"
    tol_mw: float = 1.0
    tol_share: float = 0.005
    tol_cosphi: float = 0.005


def demand(cfg: dict) -> Demand:
    """Demand composition of section [demand]; missing values take the default."""
    values = dict(cfg.get("demand", {}))
    if "scenarios_mw" in values:
        values["scenarios_mw"] = tuple(values["scenarios_mw"])
    return Demand(**values)


@dataclass(frozen=True)
class Design:
    """Grid design requirements (section [design]).

    Each requirement is checked only if it is set (None or False = no).
    `cable_pattern` decides whether a line is a cable from its type name.
    """
    max_buses: int | None = None
    corridor_kv: float | None = None       # voltage level of the corridors added up
    min_corridor_km: float | None = None   # km of corridors at corridor_kv (multiple circuits once)
    min_cable_km: float | None = None      # km of cable, all levels
    cable_pattern: str = "cable"
    min_line_km: float | None = None       # minimum distance between nodes (warning)
    min_step_up_ratio: float | None = None   # S of step-up transformer / S of generators
    min_residential_nodes: int | None = None
    min_industrial_nodes: int | None = None
    separate_load_and_generation: bool = False   # no bus with both load and generation
    n_interconnections: int | None = None   # exact number of ElmXnet


def design(cfg: dict) -> Design:
    """Requirements of section [design]; missing values take the default."""
    return Design(**cfg.get("design", {}))


@dataclass(frozen=True)
class Protection:
    """Projects and diagrams the commands must not modify (section
    [protection]). `never`: projects that are never written; `confirm`:
    projects that need --confirm; `diagrams`: single-line diagrams
    (IntGrfnet) that are never modified in any project."""
    never: tuple = ()
    confirm: tuple = ()
    diagrams: tuple = ()


def protection(cfg: dict) -> Protection:
    """Protection of section [protection]; without the section nothing is protected."""
    return Protection(**{k: tuple(v) for k, v in cfg.get("protection", {}).items()})


@dataclass(frozen=True)
class Technologies:
    """Technology of each generator (section [technologies]).

    `prefixes`: start of the name -> technology ("Gen Coal" -> "coal").
    `min_stable_fraction`: technology -> minimum stable generation as a
    fraction of P max (Sn * rated cos phi). `res`: technologies counted as
    renewable in the balances. Without the section no generator has a
    technology, except ElmGenstat, which count as "RES".
    """
    prefixes: dict = field(default_factory=dict)
    min_stable_fraction: dict = field(default_factory=dict)
    res: tuple = ("wind", "solar", "RES")


def technologies(cfg: dict) -> Technologies:
    """Technologies of section [technologies]; missing values take the default."""
    values = dict(cfg.get("technologies", {}))
    if "res" in values:
        values["res"] = tuple(values["res"])
    return Technologies(**values)


@dataclass(frozen=True)
class ResSite:
    technology: str                  # "wind" or "solar"
    mw: float                        # installed capacity


@dataclass(frozen=True)
class Res:
    """RES of the grid (section [res]): installed capacity and technology of
    each ElmGenstat, and the minimum cos phi they may operate at."""
    sites: dict = field(default_factory=dict)            # name -> ResSite
    cosphi_min_q: float = 0.95


def res(cfg: dict) -> Res:
    """RES of section [res]; without the section, an empty Res."""
    values = dict(cfg.get("res", {}))
    values["sites"] = {n: ResSite(**s) for n, s in values.get("sites", {}).items()}
    return Res(**values)


@dataclass(frozen=True)
class Series:
    """Hourly time series (section [series]).

    `year`: year of the series. Load: `load_csv` (own CSV with columns time
    and load_MW) or, otherwise, `load_country` (ENTSO-E). `mean_load_mw`
    scales the load to that mean (None = no scaling). `interconnection_mw`:
    maximum export in the dispatch (None = no limit)."""
    year: int | None = None
    data_dir: str = "data/series"
    load_country: str | None = None
    load_csv: str | None = None
    mean_load_mw: float | None = None
    interconnection_mw: float | None = None
    v_cut_in_ms: float = 3.0
    v_rated_ms: float = 12.0
    v_cut_out_ms: float = 25.0
    wind_losses: float = 0.10
    wind_cf_target: float | None = None   # None = not calibrated
    pv_losses_pct: float = 14.0
    coordinates: dict = field(default_factory=dict)   # name -> (lat, lon)

    def data_path(self) -> Path:
        path = Path(self.data_dir)
        return path if path.is_absolute() else ROOT / path


def series(cfg: dict) -> Series:
    """Configuration of section [series]; missing values take the default."""
    values = dict(cfg.get("series", {}))
    values["coordinates"] = {n: tuple(c) for n, c in values.get("coordinates", {}).items()}
    return Series(**values)


@dataclass(frozen=True)
class ShortCircuit:
    """Assumed breaking capacity per voltage level (section [short_circuit]).

    If the real ones are not known, typical switchgear values are used (an
    assumption). Keys = nominal kV.
    """
    breaking_capacity_ka: dict = field(
        default_factory=lambda: {20.0: 100.0, 132.0: 31.5, 400.0: 50.0})
    tol_kv_pct: float = 10.0         # a 135 kV bus uses the breaking capacity of 132
    scr_min: float = 3.0             # pfauto grid-strength: below = weak grid

    def breaking_capacity(self, kv: float | None) -> float | None:
        """kA of the level closest to `kv` (within `tol_kv_pct`), or None."""
        if kv is None or not self.breaking_capacity_ka:
            return None
        level = min(self.breaking_capacity_ka, key=lambda n: abs(n - kv))
        within = abs(level - kv) <= level * self.tol_kv_pct / 100
        return self.breaking_capacity_ka[level] if within else None


def short_circuit(cfg: dict) -> ShortCircuit:
    """Configuration of [short_circuit]; missing values take the default."""
    values = dict(cfg.get("short_circuit", {}))
    if "breaking_capacity_ka" in values:
        values["breaking_capacity_ka"] = {float(k): float(v)
                                          for k, v in values["breaking_capacity_ka"].items()}
    return ShortCircuit(**values)


@dataclass(frozen=True)
class HostingCapacity:
    """Search settings of `pfauto hosting-capacity` (section [hosting_capacity]).

    `max_mw`: largest injection tried at a bus; `step_mw`: resolution of the
    result; `kv_levels`: nominal kV of the buses evaluated when no bus is
    named (None = every busbar in service).
    """
    max_mw: float = 500.0
    step_mw: float = 5.0
    kv_levels: list | None = None


def hosting_capacity(cfg: dict) -> HostingCapacity:
    """Configuration of [hosting_capacity]; missing values take the default."""
    values = dict(cfg.get("hosting_capacity", {}))
    if values.get("kv_levels") is not None:
        values["kv_levels"] = [float(v) for v in values["kv_levels"]]
    return HostingCapacity(**values)


@dataclass(frozen=True)
class VoltageStability:
    """Settings of `pfauto pv-curve` and `pfauto qv-curve` (section
    [voltage_stability]).

    PV: the loads are scaled from 1.0 in steps of `pv_step` up to
    `pv_max_factor`; the nose is located to `pv_tolerance`. A loadability
    margin below `pv_margin_min_pct` (% of the scaled demand) is reported as
    a violation. QV: the voltage of the bus is swept between `qv_v_min_pu`
    and `qv_v_max_pu` in steps of `qv_v_step_pu`; a reactive margin below
    `qv_margin_min_mvar` is a violation. None disables a check.
    """
    pv_step: float = 0.05
    pv_max_factor: float = 3.0
    pv_tolerance: float = 0.005
    pv_margin_min_pct: float | None = None
    qv_v_min_pu: float = 0.6
    qv_v_max_pu: float = 1.2
    qv_v_step_pu: float = 0.01
    qv_margin_min_mvar: float | None = None


def voltage_stability(cfg: dict) -> VoltageStability:
    """Configuration of [voltage_stability]; missing values take the default."""
    return VoltageStability(**cfg.get("voltage_stability", {}))


@dataclass(frozen=True)
class Dynamics:
    """RMS simulation settings and frequency limits (section [dynamics]).

    The frequency limits default to Continental Europe practice (50 Hz):
    nadir >= 49.2 Hz, |RoCoF| <= 1 Hz/s over 0.5 s and quasi-steady state
    >= 49.8 Hz. None disables a check.
    """
    dt_s: float = 0.01                 # integration step
    tstop_fault_s: float = 5.0         # simulated time after a fault
    tstop_frequency_s: float = 20.0    # simulated time after a generator trip
    rocof_window_s: float = 0.5
    f_nadir_min_hz: float | None = 49.2
    rocof_max_hz_s: float | None = 1.0
    f_steady_min_hz: float | None = 49.8


def dynamics(cfg: dict) -> Dynamics:
    """Configuration of [dynamics]; missing values take the default."""
    return Dynamics(**cfg.get("dynamics", {}))
