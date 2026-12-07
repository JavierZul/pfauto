"""Export of the network of the active study case to JSON.

It exports buses (with GPS coordinates), lines, two-winding transformers,
synchronous and static generators, loads, SVS, shunts (with type, rated
voltage and steps) and external grids, and then three-winding transformers
(`transformers_3w`), series reactors (`series_reactors`, ElmSind) and series
capacitors (`series_capacitors`, ElmScap). It only includes
calculation-relevant objects of the active study case
(GetCalcRelevantObjects). Attribute names: docs/verified_attributes.md.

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
            entry = {
                "name": name_of(obj), "bus": terminal_of(get(obj, "bus1")),
                "out_of_service": get(obj, "outserv"),
            }
            if key == "shunts":
                entry.update(shunt_ratings(obj))
            data[key].append(entry)

    # Keys added after the first version go at the end, so that consumers of
    # the earlier keys are not affected.
    data["transformers_3w"] = []
    for tr in app.GetCalcRelevantObjects("*.ElmTr3"):
        typ = get(tr, "typ_id")
        data["transformers_3w"].append({
            "name": name_of(tr),
            "hv_bus": terminal_of(get(tr, "bushv")),
            "mv_bus": terminal_of(get(tr, "busmv")),
            "lv_bus": terminal_of(get(tr, "buslv")),
            "parallel": get(tr, "nt3nm"),
            "type": name_of(typ),
            "MVA_hv": get(typ, "strn3_h"), "MVA_mv": get(typ, "strn3_m"),
            "MVA_lv": get(typ, "strn3_l"),
            "kV_hv": get(typ, "utrn3_h"), "kV_mv": get(typ, "utrn3_m"),
            "kV_lv": get(typ, "utrn3_l"),
            "out_of_service": get(tr, "outserv"),
        })

    data["series_reactors"] = []
    for s in app.GetCalcRelevantObjects("*.ElmSind"):
        data["series_reactors"].append({
            **_series_common(s),
            "R_ohm": get(s, "rrea"), "X_ohm": get(s, "xrea"),
            "out_of_service": get(s, "outserv"),
        })

    data["series_capacitors"] = []
    for c in app.GetCalcRelevantObjects("*.ElmScap"):
        data["series_capacitors"].append({
            **_series_common(c),
            "X_ohm": get(c, "xcap"), "bypassed": get(c, "ibypassed"),
            "out_of_service": get(c, "outserv"),
        })

    return data


# ElmShnt.shtype -> text (verified 2026-12-07; 3 and 4 are not identified
# and are exported as the raw number).
SHUNT_TYPES = {0: "R-L-C", 1: "reactor", 2: "capacitor"}


def shunt_ratings(sh) -> dict:
    """Type, rated voltage and steps of a shunt (ElmShnt).

    Mvar_per_step is `qcapn` for a capacitor and `qrean` for a reactor; for
    other types it is None. Q = steps_active x Mvar_per_step (at rated
    voltage).
    """
    raw = get(sh, "shtype")
    kind = SHUNT_TYPES.get(raw, raw)
    per_step = {"capacitor": "qcapn", "reactor": "qrean"}.get(kind)
    return {
        "type": kind, "kV": get(sh, "ushnm"),
        "Mvar_per_step": get(sh, per_step) if per_step else None,
        "steps_max": get(sh, "ncapx"), "steps_active": get(sh, "ncapa"),
    }


def _series_common(obj) -> dict:
    """Fields shared by series reactors and capacitors."""
    return {
        "name": name_of(obj),
        "from": terminal_of(get(obj, "bus1")),
        "to": terminal_of(get(obj, "bus2")),
        "kV": get(obj, "ucn"), "rated_kA": get(obj, "Curn"),
    }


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
