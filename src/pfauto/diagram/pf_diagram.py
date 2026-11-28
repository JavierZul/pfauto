"""Reading and writing a PowerFactory single-line diagram (IntGrfnet).

It only moves symbols that already exist: it never creates or deletes
graphic objects from scratch (trying to create them did not work reliably).

Structure verified in PF 2026 SP3 (docs/verified_attributes.md):
- IntGrf: pDataObj, sSymNam, rCenterX, rCenterY, iRot, rSizeX (buses).
- IntGrfcon (children of the IntGrf): iDatConNr (0 = first cubicle) and
  points: the polyline [[x, y], ...] from the symbol's terminal to the bus.
  rX/rY are a view padded to 20 with -1; do not write them (they create
  (-1, -1) points).
- y grows UPWARDS; TermStrip bus: half width = rSizeX * 13.125.
- iRot: two ports (d_lin, d_tr2) = atan2(dx, -dy) of the direction towards
  connection 1; one port = that formula on the terminal + 180.

Model (dict, see `read_model`): {"diagram", "buses": {name: {kv, lat, lon,
point, current}}, "elements": {name: {kind, buses, current}}}, where
`current` is the current position {x, y, rot, sx, sym, con}.
"""

from __future__ import annotations

import json
from pathlib import Path

from pfauto.attributes import get

N_POINTS = 20
# Cubicle attribute per connection number (iDatConNr)
CUBICLES = {"ElmLne": ("bus1", "bus2"), "ElmTr2": ("bushv", "buslv")}
KIND = {"ElmLne": "line", "ElmTr2": "trafo", "ElmLod": "load", "ElmSym": "gen",
        "ElmGenstat": "res", "ElmSvs": "svs", "ElmXnet": "grid"}


def find_diagram(prj, name: str):
    grids = [r for r in prj.GetContents("*.IntGrfnet", 1) if r.loc_name == name]
    if len(grids) != 1:
        available = ", ".join(r.loc_name for r in prj.GetContents("*.IntGrfnet", 1))
        raise RuntimeError(f"There is not exactly one diagram '{name}' ({available})")
    return grids[0]


def copy_diagram(prj, source: str, name: str):
    """Copy the diagram `source` as `name` in the same folder (a copy of
    existing objects, not a creation from scratch). If it exists, return it."""
    existing = [r for r in prj.GetContents("*.IntGrfnet", 1) if r.loc_name == name]
    if existing:
        return existing[0]
    net = find_diagram(prj, source)
    copy = net.GetParent().AddCopy(net, name)
    if copy is None or copy.loc_name != name:
        raise RuntimeError(f"Could not copy '{source}' as '{name}'")
    return copy


def set_page_format(net, page_format: str) -> str:
    """Page format of the diagram (SetGrfpage.aDrwFrm, e.g. 'A1', 'A2').
    Returns the previous one."""
    fmt = net.GetContents("*.SetGrfpage", 1)
    if not fmt:
        raise RuntimeError(f"Diagram '{net.loc_name}' has no SetGrfpage")
    previous = fmt[0].GetAttribute("aDrwFrm")
    fmt[0].SetAttribute("aDrwFrm", page_format)
    return previous


def _points(con) -> list[tuple[float, float]]:
    return [(p[0], p[1]) for p in con.GetAttribute("points")
            if not (p[0] == -1 and p[1] == -1)]


def read_model(app, net) -> dict:
    """Model for layout.py + current positions of each symbol."""
    buses, elements = {}, {}
    for g in net.GetContents("*.IntGrf", 0):
        obj = get(g, "pDataObj")
        if obj is None:
            continue
        cls = obj.GetClassName()
        current = {"x": g.rCenterX, "y": g.rCenterY, "rot": g.iRot,
                   "sx": g.rSizeX, "sym": g.sSymNam,
                   "con": {int(c.iDatConNr): _points(c)
                           for c in g.GetContents("*.IntGrfcon", 0)}}
        if cls == "ElmTerm":
            buses[obj.loc_name] = {
                "kv": get(obj, "uknom"), "lat": get(obj, "GPSlat"),
                "lon": get(obj, "GPSlon"),
                "point": g.sSymNam != "TermStrip", "current": current}
        elif cls in KIND:
            attrs = CUBICLES.get(cls, ("bus1",))
            bs = [get(get(obj, a), "cterm") for a in attrs]
            elements[obj.loc_name] = {
                "kind": KIND[cls], "buses": [b.loc_name if b else None for b in bs],
                "current": current}
        else:
            print(f"  [warning] symbol of class {cls} ({obj.loc_name}) is not moved")
    return {"diagram": net.loc_name, "buses": buses, "elements": elements}


def save_json(data: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def write(net, positions: dict) -> int:
    """Apply {object_name: {"x","y","rot","sx"?,"con":{n: [(x,y),...]}}}.

    Returns the number of modified symbols. Graphic attributes only.
    """
    n = 0
    for g in net.GetContents("*.IntGrf", 0):
        obj = get(g, "pDataObj")
        if obj is None or obj.loc_name not in positions:
            continue
        p = positions[obj.loc_name]
        g.SetAttribute("rCenterX", float(p["x"]))
        g.SetAttribute("rCenterY", float(p["y"]))
        g.SetAttribute("iRot", int(round(p["rot"])) % 360)
        if p.get("sym") and p["sym"] != g.sSymNam:
            g.SetAttribute("sSymNam", p["sym"])   # e.g. PointTerm -> TermStrip
        if p.get("sx") is not None:
            g.SetAttribute("rSizeX", float(p["sx"]))
        for c in g.GetContents("*.IntGrfcon", 0):
            pts = p.get("con", {}).get(int(c.iDatConNr))
            if pts is None:
                pts = p.get("con", {}).get(str(int(c.iDatConNr)))
            if pts:
                if len(pts) > N_POINTS:
                    raise ValueError(f"{obj.loc_name}: polyline of {len(pts)} points")
                # 'points' is the real polyline (variable length); rX/rY are a
                # view padded with -1: writing them creates (-1, -1) points.
                c.SetAttribute("points", [[float(q[0]), float(q[1])] for q in pts])
        n += 1
    return n


def current_positions(model: dict) -> dict:
    """The 'current' positions of the model, in the format of write()."""
    out = {}
    for group in ("buses", "elements"):
        for name, d in model[group].items():
            out[name] = dict(d["current"])
    return out


def delete_symbols(net, names) -> list[str]:
    """Delete from the diagram `net` the symbols (IntGrf) of the objects
    `names`. Only the graphic object: network data are not touched. Returns
    the deleted ones."""
    names = set(names)
    deleted = []
    for g in net.GetContents("*.IntGrf", 0):
        obj = get(g, "pDataObj")
        if obj is not None and obj.loc_name in names:
            if g.Delete() != 0:
                raise RuntimeError(f"Could not delete the symbol of {obj.loc_name}")
            deleted.append(obj.loc_name)
    return deleted
