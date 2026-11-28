"""Inspect a single-line diagram (IntGrfnet) of the project. Read only.

Usage:

    python scripts/inspect_diagram.py --project "MyProject" --diagram "Diagram"

It lists the IntGrfnet of the project and dumps, for the given one, each
IntGrf (symbol) and its IntGrfcon (connections) with the attributes that
exist from a list of candidates. It writes
output/diagram/inspection_<date>.json and .csv.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.project import activate_project  # noqa: E402

CAND_NET = ["pDataFolder", "Format", "iFrmt", "sFormat", "rSizeX", "rSizeY",
            "iOrient", "rScale", "iDrwType", "iGrdTyp", "rGrid", "iSnap",
            "sizeX", "sizeY", "pFrmt", "aFrmt", "iBlkSize", "fScale"]
CAND_GRF = ["pDataObj", "sSymNam", "rCenterX", "rCenterY", "rSizeX", "rSizeY",
            "iRot", "iLevel", "iVis", "iCol", "iStyle", "rLength", "iFlip",
            "iConTyp", "iTerm", "sAttr", "rWidth", "rHeight", "iPos", "dir"]
CAND_CON = ["iDatConNr", "rX", "rY", "rXo", "rYo", "iStyle", "iLevel",
            "iVis", "nPoints", "pCon", "sSymNam", "iCol", "rWidth"]


def json_value(v):
    if v is None or isinstance(v, (int, float, str, bool)):
        return v
    if isinstance(v, (list, tuple)):
        return [json_value(x) for x in v]
    try:
        return f"<{v.GetClassName()}> {v.loc_name}"
    except Exception:
        return repr(v)


def dump(obj, candidates):
    out = {}
    for a in candidates:
        try:
            v = obj.GetAttribute(a)
        except Exception:
            continue
        out[a] = json_value(v)
    return out


def attribute_names(obj):
    """Try to list every attribute (not every version allows it)."""
    for method in ("GetAttributeNames", "GetAttributes"):
        f = getattr(obj, method, None)
        if f is None:
            continue
        try:
            return list(f())
        except Exception:
            pass
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--diagram", required=True)
    args = parser.parse_args()

    cfg = config.load()
    app = connect(cfg)
    prj = activate_project(app, args.project)

    grids = list(prj.GetContents("*.IntGrfnet", 1))
    print("IntGrfnet of the project:")
    for r in grids:
        print(f"  {r.loc_name!r:30s} in {r.GetParent().loc_name!r} "
              f"({len(r.GetContents('*.IntGrf', 0))} direct IntGrf)")
    chosen = [r for r in grids if r.loc_name == args.diagram]
    if len(chosen) != 1:
        print(f"There is not exactly one diagram '{args.diagram}'")
        return 1
    net = chosen[0]

    children = {}
    for o in net.GetContents("*", 0):
        children[o.GetClassName()] = children.get(o.GetClassName(), 0) + 1
    print(f"Direct contents of {net.loc_name}: {children}")

    data = {"diagram": net.loc_name, "net": dump(net, CAND_NET),
            "net_attrs": attribute_names(net), "grf": []}
    first_grf = first_con = None
    for g in net.GetContents("*.IntGrf", 1):
        d = {"loc_name": g.loc_name, "parent": g.GetParent().loc_name,
             **dump(g, CAND_GRF), "con": []}
        first_grf = first_grf or g
        for c in g.GetContents("*.IntGrfcon", 0):
            first_con = first_con or c
            d["con"].append({"loc_name": c.loc_name, **dump(c, CAND_CON)})
        others = {}
        for o in g.GetContents("*", 0):
            if o.GetClassName() != "IntGrfcon":
                others[o.GetClassName()] = others.get(o.GetClassName(), 0) + 1
        if others:
            d["other_children"] = others
        data["grf"].append(d)
    data["grf_attrs"] = attribute_names(first_grf) if first_grf else None
    data["con_attrs"] = attribute_names(first_con) if first_con else None

    output = config.output_dir(cfg) / "diagram"
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = output / f"inspection_{stamp}.json"
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")

    rows = ["loc_name;class;object;symbol;x;y;rot;sx;sy;ncon"]
    for d in data["grf"]:
        obj = d.get("pDataObj") or ""
        rows.append(";".join(str(v) for v in (
            d["loc_name"], obj.split(">")[0].strip("<") if obj else "",
            obj.split("> ", 1)[-1] if obj else "", d.get("sSymNam"),
            d.get("rCenterX"), d.get("rCenterY"), d.get("iRot"),
            d.get("rSizeX"), d.get("rSizeY"), len(d["con"]))))
    path.with_suffix(".csv").write_text("\n".join(rows), encoding="utf-8")

    print(f"{len(data['grf'])} IntGrf -> {path}")
    print("Network attributes:", data["net"])
    print("Attribute list available:", data["grf_attrs"] is not None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
