"""Time-series analysis with synthetic data (no network nor PowerFactory)."""

import numpy as np
import pandas as pd
import pytest

from pfauto import config
from pfauto.timeseries import analysis as an
from pfauto.timeseries import data, wind


def _series(values, start="2018-01-01"):
    idx = pd.date_range(start, periods=len(values), freq="h", tz="UTC")
    return pd.Series(np.asarray(values, dtype=float), index=idx)


def test_scale_gives_the_requested_mean():
    c = _series([1000, 1500, 2000, 1500])
    s = an.scale(c, 4000.0)
    assert s.mean() == pytest.approx(4000.0)
    assert s.max() / s.min() == pytest.approx(2.0)   # the shape does not change


def test_ramps_of_1_and_3_hours():
    s = _series([0, 100, 300, 600, 500])
    assert list(an.ramps(s)) == [100, 200, 300, -100]
    assert list(an.ramps(s, 3)) == [600, 400]


def test_res_generation_and_missing_plant():
    cf = pd.DataFrame({"A": [0.5, 1.0], "B": [0.0, 0.2]})
    g = an.res_generation(cf, {"A": 100.0, "B": 50.0})
    assert list(g["A"]) == [50.0, 100.0] and list(g["B"]) == [0.0, 10.0]
    with pytest.raises(KeyError):
        an.res_generation(cf, {"C": 1.0})


def test_wind_power_curve():
    p = wind.power_curve([0, 2.9, 3, 12, 20, 25, 30])
    assert list(p) == pytest.approx([0, 0, 0, 1, 1, 0, 0])
    mid = wind.power_curve([7.5])[0]
    assert 0 < mid < 1


def test_scale_to_cf_reaches_the_target():
    rng = np.random.default_rng(0)
    v = _series(rng.weibull(2.0, 2000) * 5.0)
    cf, k = wind.scale_to_cf(v, 0.30)
    assert cf.mean() == pytest.approx(0.30, abs=1e-3) and k > 1


def test_fill_interpolates_short_gaps_and_fails_with_long_ones():
    idx = data.year_index(2018)
    s = pd.Series(1.0, index=idx).drop(idx[5:8])
    assert data.fill(s, 2018).isna().sum() == 0
    with pytest.raises(ValueError):
        data.fill(pd.Series(1.0, index=idx).drop(idx[100:200]), 2018)


def test_fleet_from_csv(tmp_path):
    path = tmp_path / "generators.csv"
    path.write_text("generator,technology,P_max_MW,P_min_MW\n"
                    "C,coal,1000,400\nH,hydro,500,50\nW,wind,200,0\nX,,10,0\n", encoding="utf-8")
    assert an.Fleet.from_csv(path).table["generator"].tolist() == ["C", "H"]
    assert an.Fleet.from_csv(path, ["hydro"]).table["generator"].tolist() == ["H"]


def test_series_config_from_toml(tmp_path):
    path = tmp_path / "settings.toml"
    path.write_text("""
[series]
year = 2020
[series.coordinates]
"Wind East" = [45.0, 10.0]
""", encoding="utf-8")
    s = config.series(config.load(path))
    assert s.year == 2020 and s.coordinates == {"Wind East": (45.0, 10.0)}
