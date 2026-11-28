"""Width and position of the labels of single-line diagrams.

PF cuts the name of an element in its label to `chars` characters and adds
".." (e.g. "OHL132 No.." with the default 9 of lines). Structure verified in
PF 2026 SP3 (docs/verified_attributes.md):

- The name label is a SetVitxt "Label<symbol>" (Labeld_lin, LabelTermStrip,
  Labeld_tr2...) with format Grf\\Label; the result boxes (ResElm...) are
  other SetVitxt.
- The default label is in the symbol definition,
  \\Sys\\Lib\\Grf\\Symbols\\SGL\\<symbol>.IntSym. A SetVitxt child of the
  IntGrf with the same name replaces it (PF creates it when the label is
  edited by hand).

To fit the name: if the IntGrf already has its own label, `chars` is
increased; otherwise, if the name does not fit, the default label of the
symbol is copied (same position, rotation and format) and only `chars` is
changed. It is never shortened.
"""

from __future__ import annotations

import ast
import csv
from pathlib import Path

SYMBOLS_PATH = r"\Sys\Lib\Grf\Symbols\SGL"
FIELDS = ["diagram", "graphic", "object", "label", "chars_before", "chars_after", "created"]


def label_name(symbol: str) -> str:
    return f"Label{symbol}"


def default_label(app, symbol: str, cache: dict, name: str | None = None):
    """SetVitxt `name` (by default, the name label) of the symbol definition
    (None if it has none). Also works for the result boxes (ResElmLne1d_lin,
    ResElmTermTermStrip...)."""
    if name is not None and name != label_name(symbol):
        key = (symbol, name)
        if key not in cache:
            default_label(app, symbol, cache)      # loads the IntSym
            sym = cache.get(("sym", symbol))
            children = sym.GetContents(f"{name}.SetVitxt", 0) if sym else []
            cache[key] = children[0] if children else None
        return cache[key]
    if symbol not in cache:
        # SearchObject belongs to the objects, not to the application: search
        # from the database root (parent of the global library)
        root = app.GetGlobalLibrary().GetParent()
        sym = root.SearchObject(f"{SYMBOLS_PATH}\\{symbol}.IntSym")
        if sym is None:
            cand = [s for s in root.GetContents(f"{symbol}.IntSym", 1)
                    if "\\Symbols\\SGL\\" in s.GetFullName()]
            sym = cand[0] if cand else None
        cache[("sym", symbol)] = sym
        children = sym.GetContents(f"{label_name(symbol)}.SetVitxt", 0) if sym else []
        cache[symbol] = children[0] if children else None
    return cache[symbol]


def fit_diagram(app, net, apply: bool, cache: dict | None = None) -> list[dict]:
    """Widen the name labels of `net` (IntGrfnet) so that the whole name
    fits. Returns one row per label changed (or that would change)."""
    cache = {} if cache is None else cache
    rows = []
    for g in net.GetContents("*.IntGrf", 1):
        obj = g.GetAttribute("pDataObj")
        symbol = g.GetAttribute("sSymNam")
        if obj is None or not symbol:
            continue
        n = len(obj.loc_name)
        label = label_name(symbol)
        local = g.GetContents(f"{label}.SetVitxt", 0)
        if local:
            t = local[0]
            before = int(t.GetAttribute("chars"))
            if before >= n:
                continue
            if apply:
                t.SetAttribute("chars", n)
            created = False
        else:
            d = default_label(app, symbol, cache)
            if d is None or int(d.GetAttribute("chars")) >= n:
                continue
            before = int(d.GetAttribute("chars"))
            if apply:
                new = g.AddCopy(d)
                if new is None:
                    raise RuntimeError(f"Could not copy {label} into {g.loc_name}")
                new.SetAttribute("chars", n)
            created = True
        rows.append({"diagram": net.loc_name, "graphic": g.loc_name, "object": obj.loc_name,
                     "label": label, "chars_before": before, "chars_after": n,
                     "created": created})
    return rows


COPY_ATTRS = ["chars", "center_x", "center_y", "rotate", "do_rot", "iKeepPos", "iBoxRefPt",
              "iParRefPt", "iHorAlignPar", "iVerAlignPar", "iOrient", "iLines", "vlpos", "anr"]
COPY_FIELDS = ["diagram", "graphic", "object", "label", "action", "before"]


def _pos(g):
    return (round(float(g.GetAttribute("rCenterX")), 3), round(float(g.GetAttribute("rCenterY")), 3),
            int(g.GetAttribute("iRot")), round(float(g.GetAttribute("rSizeX")), 3))


def copy_labels(app, source, target, apply: bool,
                cache: dict | None = None) -> tuple[list[dict], list[str]]:
    """Copy the labels (SetVitxt: name and results) of each symbol of
    `source` to the symbol of the same element in `target`, if it is at the
    same position, rotation and size. Local labels of the target that use
    the symbol's label in the source go back to the symbol's. Returns (log,
    warnings)."""
    cache = {} if cache is None else cache
    by_obj = {}
    for g in source.GetContents("*.IntGrf", 1):
        obj = g.GetAttribute("pDataObj")
        if obj is not None:
            by_obj[(obj.loc_name, g.GetAttribute("sSymNam"))] = g
    rows, warnings = [], []
    for gd in target.GetContents("*.IntGrf", 1):
        obj = gd.GetAttribute("pDataObj")
        if obj is None:
            continue
        sym = gd.GetAttribute("sSymNam")
        go = by_obj.get((obj.loc_name, sym))
        if go is None:
            warnings.append(f"{obj.loc_name}: not in {source.loc_name}")
            continue
        if _pos(go) != _pos(gd):
            warnings.append(f"{obj.loc_name}: different position ({_pos(go)} / {_pos(gd)}), "
                            "not copied")
            continue
        src = {t.loc_name: t for t in go.GetContents("*.SetVitxt", 0)}
        dst = {t.loc_name: t for t in gd.GetContents("*.SetVitxt", 0)}
        for name in sorted(set(src) | set(dst)):
            model = src.get(name) or default_label(app, sym, cache, name)
            if model is None:
                continue
            t = dst.get(name)
            if t is not None:
                before = {a: t.GetAttribute(a) for a in COPY_ATTRS}
                new = {a: model.GetAttribute(a) for a in COPY_ATTRS}
                if all(_equal(before[a], new[a]) for a in COPY_ATTRS):
                    continue
                action = "set"
            elif name in src:
                before, action = None, "create"
            else:
                continue
            if apply:
                if action == "create":
                    gd.AddCopy(model)
                else:
                    for a in COPY_ATTRS:
                        t.SetAttribute(a, model.GetAttribute(a))
            rows.append({"diagram": target.loc_name, "graphic": gd.loc_name,
                         "object": obj.loc_name, "label": name, "action": action,
                         "before": "" if before is None else repr(before)})
    return rows, warnings


def _equal(a, b) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return abs(float(a) - float(b)) < 1e-6
    return a == b


def restore_copy(net, path: Path) -> int:
    """Undo a log of copy_labels(): delete the created labels and restore the
    attributes."""
    grfs = {g.loc_name: g for g in net.GetContents("*.IntGrf", 1)}
    n = 0
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            g = grfs.get(r["graphic"])
            if g is None or r["diagram"] != net.loc_name:
                continue
            for t in g.GetContents(f"{r['label']}.SetVitxt", 0):
                if r["action"] == "create":
                    t.Delete()
                else:
                    for a, v in ast.literal_eval(r["before"]).items():
                        t.SetAttribute(a, v)
                n += 1
    return n


def save(rows: list[dict], path: Path, fields: list[str] = FIELDS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def restore(diagrams: dict, path: Path) -> int:
    """Undo a log of `save` (fit_diagram): delete the created labels and put
    `chars` back to its previous value. `diagrams`: diagram name -> IntGrfnet."""
    n = 0
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            net = diagrams.get(r["diagram"])
            if net is None:
                continue
            grfs = [g for g in net.GetContents("*.IntGrf", 1) if g.loc_name == r["graphic"]]
            for g in grfs:
                for t in g.GetContents(f"{r['label']}.SetVitxt", 0):
                    if r["created"] == "True":
                        t.Delete()
                    else:
                        t.SetAttribute("chars", int(r["chars_before"]))
                    n += 1
    return n
