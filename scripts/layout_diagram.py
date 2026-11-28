"""Rearrange a single-line diagram by moving the symbols that already exist.

Usage:

    python scripts/layout_diagram.py --project "MyProject - copy" --diagram "Diagram"   # preview
    python scripts/layout_diagram.py --project "MyProject - copy" --diagram "Diagram" --apply
    python scripts/layout_diagram.py --project "..." --diagram "..." --restore output/diagram/positions_<date>.json
    python scripts/layout_diagram.py --model output/diagram/model_<date>.json   # without PF
    python scripts/layout_diagram.py --project "MyProject" --diagram "Diagram" \
        --route "OHL132 North-South 2"   # only those lines
    python scripts/layout_diagram.py --project "MyProject" --diagram "Diagram without RES" \
        --create-from "Diagram" --hide-res --hide lines.txt   # copy without those symbols

--route draws only the given lines (orthogonal route on the grid,
layout.route_lines) and moves nothing else, except extending a bus without
room. --hide FILE (one element name per line) and --hide-res (every RES)
delete from --diagram (a copy: needs --create-from) those symbols and those
of the buses that only have them; network data do not change.

Without --apply it only reads the diagram, saves the model in
output/diagram/model_<date>.json and draws the preview
output/diagram/preview_<date>.png (and that of the current diagram). With
--apply, before writing it saves the current positions in
output/diagram/positions_<date>.json (for --restore) and then modifies ONLY
graphic attributes of the diagram --diagram. The projects and diagrams of
[protection] in settings.toml are not touched or need --confirm.
Algorithm: pfauto/diagram/layout.py.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.diagram import layout, pf_diagram, preview  # noqa: E402
from pfauto.project import check_write_allowed  # noqa: E402

SHEETS = {"A1": (841.0, 594.0), "A2": (594.0, 420.0), "A3": (420.0, 297.0)}


def _sheet(text: str) -> tuple[float, float]:
    if text.upper() in SHEETS:
        return SHEETS[text.upper()]
    width, height = text.lower().split("x")
    return float(width), float(height)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project")
    parser.add_argument("--diagram", help="diagram (IntGrfnet) that is read or written")
    parser.add_argument("--model", help="model JSON already exported (no PF connection)")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore", help="JSON of positions to put back")
    parser.add_argument("--confirm", action="store_true",
                        help="needed for the projects of [protection].confirm")
    parser.add_argument("--create-from", metavar="DIAGRAM",
                        help="if --diagram does not exist, create it copying this one (with --apply)")
    parser.add_argument("--rows", type=int, nargs="+", help="numbers of rows to try")
    parser.add_argument("--mode", choices=["quantiles", "intervals"], nargs="+",
                        help="row splits to try")
    parser.add_argument("--no-improve", action="store_true", help="without local search")
    parser.add_argument("--compact", action="store_true",
                        help="minimum spacing (for small sheets); tighter labels")
    parser.add_argument("--sheet", default="A1",
                        help="sheet format (landscape): A1, A2, A3 or WIDTHxHEIGHT in mm")
    parser.add_argument("--rows-from", metavar="PROPOSAL_JSON",
                        help="keep the row split of a previous proposal")
    parser.add_argument("--improve", action="store_true",
                        help="with --rows-from: local search starting from that split")
    parser.add_argument("--route", nargs="+", metavar="LINE",
                        help="draw only these lines; nothing else moves")
    parser.add_argument("--hide", metavar="FILE",
                        help="delete the symbols of the elements in the file (one per line; "
                             "with --create-from: in the copy)")
    parser.add_argument("--hide-res", action="store_true",
                        help="also delete the symbols of every RES (ElmGenstat)")
    args = parser.parse_args()

    if args.project and not args.diagram:
        parser.error("--project needs --diagram")
    cfg = config.load()
    output = config.output_dir(cfg) / "diagram"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if args.apply or args.restore:
        if args.model or not args.project:
            parser.error("--apply/--restore need --project (and not --model)")
        try:
            check_write_allowed(config.protection(cfg), args.project, args.confirm, args.diagram)
        except PermissionError as exc:
            parser.error(str(exc))
    if (args.hide or args.hide_res) and not args.create_from:
        parser.error("--hide/--hide-res only work on a new copy: --create-from is needed")

    net = None
    if args.model:
        model = json.loads(Path(args.model).read_text(encoding="utf-8"))
    else:
        if not args.project:
            parser.error("--project or --model is needed")
        from pfauto.connection import connect
        from pfauto.project import activate_project
        app = connect(cfg)
        prj = activate_project(app, args.project)
        if args.create_from and args.apply:
            net = pf_diagram.copy_diagram(prj, args.create_from, args.diagram)
        elif args.create_from:
            net = pf_diagram.find_diagram(prj, args.create_from)   # preview
        else:
            net = pf_diagram.find_diagram(prj, args.diagram)
        model = pf_diagram.read_model(app, net)
        model["project"] = args.project
        print("Model:", pf_diagram.save_json(model, output / f"model_{stamp}.json"))

    if args.restore:
        pos = json.loads(Path(args.restore).read_text(encoding="utf-8"))
        backup = pf_diagram.current_positions(model)
        pf_diagram.save_json(backup, output / f"positions_{stamp}.json")
        n = pf_diagram.write(net, pos)
        print(f"Restored {n} symbols from {args.restore}")
        return 0

    if args.hide or args.hide_res:
        return hide(args, net, model, output, stamp)
    if args.route:
        return route(args, net, model, output, stamp)

    real_coords = cfg.get("series", {}).get("coordinates", {})
    if args.compact:
        layout.use_spacing("compact")
    options = None
    if args.rows_from:
        previous = json.loads(Path(args.rows_from).read_text(encoding="utf-8"))
        row = layout.rows_of(previous, model)
        options = [(max(row.values()) + 1, row)]
        args.no_improve = not args.improve
    elif args.rows or args.mode:
        options = [(f, m) for f in (args.rows or range(4, 9))
                   for m in (args.mode or ["intervals", "quantiles"])]
    pos = layout.arrange(model, real_coords, options=options, sheet=_sheet(args.sheet),
                         improve_passes=0 if args.no_improve else 3)
    missing = [n for g in ("buses", "elements") for n in model[g] if n not in pos]
    print(f"Layout: {len(pos)} symbols; not placed: {missing or 'none'}")
    xs = [p["x"] for p in pos.values()]
    ys = [p["y"] for p in pos.values()]
    print(f"Extent: x {min(xs):.0f}-{max(xs):.0f}, y {min(ys):.0f}-{max(ys):.0f}")
    print("Proposal metrics:", layout.metrics(pos, model))
    warnings = layout.review(pos, layout.all_strips(model))
    print(f"Review ({len(warnings)} warnings):")
    for w in warnings:
        print("  -", w)

    print("Preview:", preview.draw(model, pos, output / f"preview_{stamp}.png",
                                   f"Proposal - {model['diagram']}"))
    current = pf_diagram.current_positions(model)
    preview.draw(model, current, output / f"preview_current_{stamp}.png",
                 f"Current - {model['diagram']}")
    pf_diagram.save_json(pos, output / f"proposal_{stamp}.json")

    if not args.apply:
        print("Preview only: use --apply to write to the diagram.")
        return 0

    backup = pf_diagram.save_json(current, output / f"positions_{stamp}.json")
    print("Previous positions:", backup)
    n = pf_diagram.write(net, pos)
    print(f"Wrote {n} symbols to '{args.diagram}' of '{args.project}'")
    if args.sheet.upper() in SHEETS:
        previous_format = pf_diagram.set_page_format(net, args.sheet.upper())
        print(f"Sheet format: {previous_format} -> {args.sheet.upper()}")
    return 0


def route(args, net, model, output, stamp) -> int:
    missing = [n for n in args.route if n not in model["elements"]]
    if missing:
        raise SystemExit(f"They have no symbol in '{model['diagram']}': {missing}")
    current = pf_diagram.current_positions(model)
    for p in current.values():
        p["con"] = {int(k): v for k, v in p["con"].items()}
    new = layout.route_lines(current, model, args.route)
    pos = dict(current, **new)
    for n, p in new.items():
        if n in model["buses"]:
            print(f"  {n}: bus extended, sx {current[n]['sx']:.3f} -> {p['sx']:.3f}")
        else:
            print(f"  {n}: {len(p['con'][0]) + len(p['con'][1]) - 2} points")
    print("Metrics before:", layout.metrics(current, model))
    print("Metrics after: ", layout.metrics(pos, model))
    for w in layout.review(pos, layout.all_strips(model)):
        if any(n in w for n in args.route):
            print("  -", w)
    print("Preview:", preview.draw(model, pos, output / f"preview_{stamp}.png",
                                   f"Routing - {model['diagram']}"))
    if not args.apply:
        print("Preview only: use --apply to write to the diagram.")
        return 0
    backup = pf_diagram.save_json(current, output / f"positions_{stamp}.json")
    print("Previous positions:", backup)
    n = pf_diagram.write(net, new)
    print(f"Wrote {n} symbols to '{args.diagram}' of '{args.project}'")
    return 0


def read_names(path: str | None) -> list[str]:
    """Names from a text file, one per line (without empty lines or # comments)."""
    if not path:
        return []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [x.strip() for x in lines if x.strip() and not x.strip().startswith("#")]


def hide(args, net, model, output, stamp) -> int:
    names = read_names(args.hide)
    hidden = layout.hidden(model, names, res=args.hide_res)
    missing = sorted(set(names) - set(model["elements"]))
    if missing:
        print(f"  [warning] elements without a symbol: {missing}")
    print(f"{len(hidden)} symbols are hidden:")
    for n in hidden:
        print("  -", n)
    rest = {g: {n: d for n, d in model[g].items() if n not in hidden}
            for g in ("buses", "elements")}
    preview_model = dict(model, **rest)
    current = pf_diagram.current_positions(preview_model)
    print("Preview:", preview.draw(preview_model, current, output / f"preview_{stamp}.png",
                                   f"{args.diagram} (hidden symbols)"))
    if not args.apply:
        print("Preview only: use --apply to create the copy and delete the symbols.")
        return 0
    deleted = pf_diagram.delete_symbols(net, hidden)
    print(f"Deleted {len(deleted)} symbols from '{args.diagram}' (copy of '{args.create_from}')")
    not_found = sorted(set(hidden) - set(deleted))
    if not_found:
        print(f"  [warning] not found: {not_found}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
