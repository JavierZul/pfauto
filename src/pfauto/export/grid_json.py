"""Export of the network of the active study case to JSON.

It exports buses (with GPS coordinates), lines, two-winding transformers,
synchronous and static generators, loads, SVS, shunts and external grids.
It only includes calculation-relevant objects of the active study case
(GetCalcRelevantObjects).

It works the same in engine mode and inside the GUI: it only needs `app`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pfauto.attributes import get, name_of, terminal_of


def export_grid(app) -> dict:
    """Return a dict with the lists of elements of the active network."""
    data = {"buses": [], "lines": [], "transformers": [], "sync_gens": [],
            "static_gens": [], "loads": [], "svs": [], "shunts": [],
            "ext_grids": []}

    for t in app.GetCalcRelevantObjects("*.ElmTerm"):
        data["buses"].append({
            "name": name_of(t), "kV": get(t, "uknom"),
            "lat": get(t, "GPSlat"), "lon": get(t, "GPSlon"),
            "out_of_service": get(t, "outserv"),
        })

    for ln in app.GetCalcRelevantObjects("*.ElmLne"):
        typ = get(ln, "typ_id")
        data["lines"].append({
            "name": name_of(ln),
            "from": terminal_of(get(ln, "bus1")),
            "to": terminal_of(get(ln, "bus2")),
            "length_km": get(ln, "dline"), "parallel": get(ln, "nlnum"),
            "type": name_of(typ), "type_kV": get(typ, "uline"),
            "rated_kA": get(typ, "sline"),
            "ohl_or_cable": get(typ, "cohl_"),  # 1 = overhead, 0 = cable
            "out_of_service": get(ln, "outserv"),
        })

    for tr in app.GetCalcRelevantObjects("*.ElmTr2"):
        typ = get(tr, "typ_id")
        data["transformers"].append({
            "name": name_of(tr),
            "hv_bus": terminal_of(get(tr, "bushv")),
            "lv_bus": terminal_of(get(tr, "buslv")),
            "parallel": get(tr, "ntnum"),
            "type": name_of(typ), "MVA": get(typ, "strn"),
            "kV_hv": get(typ, "utrn_h"), "kV_lv": get(typ, "utrn_l"),
            "out_of_service": get(tr, "outserv"),
        })

    for g in app.GetCalcRelevantObjects("*.ElmSym"):
        typ = get(g, "typ_id")
        data["sync_gens"].append({
            "name": name_of(g), "bus": terminal_of(get(g, "bus1")),
            "MVA": get(typ, "sgn"), "parallel": get(g, "ngnum"),
            "P_MW": get(g, "pgini"), "Q_Mvar": get(g, "qgini"),
            "out_of_service": get(g, "outserv"),
        })

    for g in app.GetCalcRelevantObjects("*.ElmGenstat"):
        data["static_gens"].append({
            "name": name_of(g), "bus": terminal_of(get(g, "bus1")),
            "MVA": get(g, "sgn"), "P_MW": get(g, "pgini"),
            "out_of_service": get(g, "outserv"),
        })

    for ld in app.GetCalcRelevantObjects("*.ElmLod"):
        data["loads"].append({
            "name": name_of(ld), "bus": terminal_of(get(ld, "bus1")),
            "P_MW": get(ld, "plini"), "Q_Mvar": get(ld, "qlini"),
            "out_of_service": get(ld, "outserv"),
        })

    for key, cls in (("svs", "ElmSvs"), ("shunts", "ElmShnt"), ("ext_grids", "ElmXnet")):
        for obj in app.GetCalcRelevantObjects(f"*.{cls}"):
            data[key].append({
                "name": name_of(obj), "bus": terminal_of(get(obj, "bus1")),
                "out_of_service": get(obj, "outserv"),
            })

    return data


def save_json(data: dict, path: str | os.PathLike) -> Path:
    """Write the dict to `path` (creating the folder if missing)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return path


def summary(data: dict) -> list[str]:
    """Text lines with the number of elements per type."""
    return [f"  {k}: {len(v)}" for k, v in data.items()]


def buses_without_gps(data: dict) -> list[str]:
    """Buses without coordinates (PowerFactory stores 0 when there is no value)."""
    return [b["name"] for b in data["buses"] if not b["lat"] and not b["lon"]]
