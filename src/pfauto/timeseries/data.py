"""Download and cleaning of hourly load, solar and wind series.

Sources (no token; the requests only carry coordinates, country and year):
- Load: ENTSO-E "Monthly Hourly Load Values" statistics
  (MHLV_data-2015-2019.xlsx, UTC time; `entsoe_load`, 2015 to 2019 and with
  gaps for some countries) or an own CSV (`csv_load`).
- Solar: PVGIS 5.3 (JRC, SARAH3), `seriescalc` with optimal angles, 1 kWp:
  P in W per kWp -> capacity factor = P / 1000.
- Wind: wind speed at 100 m from the ECMWF IFS model (9 km grid; Open-Meteo
  historical archive, since 2017) or ERA5 (30 km). In mountainous terrain
  the models do not see the ridges and the resource comes out short: it can
  be calibrated to a target capacity factor (`wind.scale_to_cf`).

Everything is saved in `<data_dir>/raw` and not downloaded again if it
exists. Every series is returned with an hourly UTC index of 8760 (or 8784)
hours.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

URL_MHLV = ("https://eepublicdownloads.entsoe.eu/clean-documents/Publications/"
            "Statistics/MHLV_data-2015-2019.xlsx")
URL_PVGIS = "https://re.jrc.ec.europa.eu/api/v5_3/seriescalc"
URL_OPEN_METEO = "https://archive-api.open-meteo.com/v1/archive"
USER_AGENT = "pfauto/0.2"


def _download(url: str, target: Path, timeout: float = 300.0) -> Path:
    """Download `url` to `target` unless it already exists."""
    if target.exists() and target.stat().st_size > 0:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as r:
        content = r.read()
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(content)
    tmp.replace(target)
    return target


def year_index(year: int) -> pd.DatetimeIndex:
    """Every UTC hour of the year."""
    return pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="h",
                         inclusive="left", tz="UTC")


def fill(series: pd.Series, year: int, max_gap_h: int = 6) -> pd.Series:
    """Reindex to the hours of the year and interpolate gaps of up to
    `max_gap_h` hours.

    Fails if gaps remain: no data is invented for long periods."""
    series = series[~series.index.duplicated(keep="first")].sort_index()
    series = series.reindex(year_index(year))
    series = series.interpolate(limit=max_gap_h, limit_area="inside")
    series = series.bfill(limit=max_gap_h).ffill(limit=max_gap_h)
    if series.isna().any():
        raise ValueError(f"{series.name}: {int(series.isna().sum())} hours without data in {year}")
    return series


# --- Load --------------------------------------------------------------------

def entsoe_load(data_dir: Path, year: int, country: str) -> pd.Series:
    """Real hourly load (MW) of `country` (ENTSO-E two-letter ISO code: "BA",
    "ES"...) in `year` (2015-2019), UTC index."""
    raw = data_dir / "raw"
    csv = raw / f"load_{country}_entsoe_mhlv.csv"
    if not csv.exists():
        xlsx = _download(URL_MHLV, raw / "MHLV_data-2015-2019.xlsx", timeout=900)
        parts = []
        for sheet in pd.ExcelFile(xlsx).sheet_names:
            df = pd.read_excel(xlsx, sheet, usecols=["DateUTC", "CountryCode", "Value"])
            parts.append(df[df["CountryCode"] == country])
        pd.concat(parts)[["DateUTC", "Value"]].to_csv(csv, index=False)
    df = pd.read_csv(csv, parse_dates=["DateUTC"])
    s = pd.Series(df["Value"].to_numpy(dtype=float),
                  index=pd.DatetimeIndex(df["DateUTC"]).tz_localize("UTC"), name="load_MW")
    return fill(s[s.index.year == year], year)


def csv_load(path: Path, year: int, time_column: str = "time",
             column: str = "load_MW") -> pd.Series:
    """Hourly load (MW) from an own CSV with a time column (UTC, or with a
    time zone) and a load column."""
    df = pd.read_csv(path, parse_dates=[time_column])
    t = pd.DatetimeIndex(df[time_column])
    t = t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")
    s = pd.Series(df[column].to_numpy(dtype=float), index=t, name="load_MW")
    return fill(s[s.index.year == year], year)


# --- Solar -------------------------------------------------------------------

def solar_cf(data_dir: Path, name: str, lat: float, lon: float, year: int,
             losses_pct: float = 14.0) -> pd.Series:
    """Hourly capacity factor (0-1) of a fixed PV plant (PVGIS)."""
    params = {"lat": lat, "lon": lon, "startyear": year, "endyear": year,
              "pvcalculation": 1, "peakpower": 1, "loss": losses_pct,
              "optimalangles": 1, "outputformat": "json"}
    target = data_dir / "raw" / f"pvgis_{_file_name(name)}_{year}.json"
    _download(f"{URL_PVGIS}?{urllib.parse.urlencode(params)}", target)
    rows = json.loads(target.read_text(encoding="utf-8"))["outputs"]["hourly"]
    # "20180101:0010": UTC hour with the minute of the mean radiation instant.
    t = pd.to_datetime([r["time"] for r in rows], format="%Y%m%d:%H%M", utc=True).floor("h")
    s = pd.Series([r["P"] / 1000.0 for r in rows], index=t, name=name).clip(0.0, 1.0)
    return fill(s, year)


# --- Wind --------------------------------------------------------------------

def wind_100m(data_dir: Path, name: str, lat: float, lon: float, year: int,
              model: str = "ecmwf_ifs") -> pd.Series:
    """Wind speed at 100 m (m/s) from Open-Meteo.

    `model`: "ecmwf_ifs" (9 km, default) or "era5" (30 km reanalysis,
    continuous; useful to check the sensitivity of the ramps). The IFS
    archive splices forecasts: at 00 and 12 UTC the mean change of the wind
    is ~30 % larger than in the neighbouring hours."""
    params = {"latitude": lat, "longitude": lon, "start_date": f"{year}-01-01",
              "end_date": f"{year}-12-31", "hourly": "wind_speed_100m",
              "wind_speed_unit": "ms", "timezone": "GMT", "models": model}
    target = data_dir / "raw" / f"{model}_{_file_name(name)}_{year}.json"
    _download(f"{URL_OPEN_METEO}?{urllib.parse.urlencode(params)}", target)
    h = json.loads(target.read_text(encoding="utf-8"))["hourly"]
    s = pd.Series(h["wind_speed_100m"], index=pd.to_datetime(h["time"], utc=True),
                  name=name, dtype=float)
    return fill(s, year)


def _file_name(name: str) -> str:
    """ASCII file name (without the most common letters with diacritics)."""
    table = str.maketrans("šŠčČćĆžŽđĐ", "sScCcCzZdD")
    return name.translate(table)


# --- All together --------------------------------------------------------------

def capacity_factors(s, res, wind_model: str = "ecmwf_ifs") -> tuple[pd.DataFrame, dict]:
    """Hourly capacity factor of each plant of [res.sites].

    `s`: config.Series; `res`: config.Res. Returns (DataFrame with one
    column per plant, {plant: wind scale factor}; 1 for solar)."""
    from pfauto.timeseries import wind

    if s.year is None:
        raise ValueError("[series]: year is missing")
    d = s.data_path()
    missing = sorted(set(res.sites) - set(s.coordinates))
    if missing:
        raise KeyError(f"[series.coordinates]: missing {missing}")
    cf, scale = {}, {}
    for n, site in res.sites.items():
        lat, lon = s.coordinates[n]
        if site.technology == "solar":
            cf[n], scale[n] = solar_cf(d, n, lat, lon, s.year, s.pv_losses_pct), 1.0
            continue
        v = wind_100m(d, n, lat, lon, s.year, wind_model)
        kw = dict(v_cut_in=s.v_cut_in_ms, v_rated=s.v_rated_ms,
                  v_cut_out=s.v_cut_out_ms, losses=s.wind_losses)
        if s.wind_cf_target:
            cf[n], scale[n] = wind.scale_to_cf(v, s.wind_cf_target, **kw)
        else:
            cf[n], scale[n] = wind.wind_cf(v, **kw), 1.0
    return pd.DataFrame(cf), scale
