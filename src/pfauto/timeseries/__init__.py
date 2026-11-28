"""Hourly time series of load, wind and solar (without PowerFactory).

- `data`: download and cleaning of the series (ENTSO-E, PVGIS, Open-Meteo);
- `wind`: wind speed -> power with a generic curve;
- `analysis`: load scaling, RES generation, ramps and the conventional fleet;
- `dispatch`: hourly merit-order dispatch;
- `setpoints`: schedule of voltage setpoints as a function of the load.
"""
