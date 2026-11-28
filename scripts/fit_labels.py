"""Widen the name labels of single-line diagrams so that PF does not cut the
names ("OHL132 No.." -> "OHL132 North-South 1").

Usage:

    python scripts/fit_labels.py --project "MyProject" --diagram "Diagram" [--diagram ...] [--apply]
    python scripts/fit_labels.py --project "MyProject" --prefix "Schematics" --apply [--confirm]
    python scripts/fit_labels.py --project "MyProject" --restore output/diagram/labels_<date>.csv

It handles the diagrams of --diagram (repeatable) or every IntGrfnet whose
name starts with --prefix (do not include the geographic diagram). Without
--apply it only shows what would change. The projects of [protection] in
settings.toml are not touched or need --confirm.

It only touches name labels (SetVitxt "Label<symbol>"): it raises `chars`
to the length of the name or, if the symbol uses the default label, copies
that label from the symbol and changes only `chars` (pfauto.diagram.labels).
It moves nothing and does not touch network data. It saves what changes in
output/diagram/labels_<date>.csv for --restore.

In engine mode there is no graphics board: the result is seen by opening the
diagram in the GUI (and exporting the PDF from there).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto import config  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.diagram import labels  # noqa: E402
from pfauto.project import activate_project, check_write_allowed  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--project", required=True)
    p.add_argument("--diagram", action="append", help="diagram to handle (repeatable)")
    p.add_argument("--prefix", help="handle every diagram whose name starts with this")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--confirm", action="store_true",
                   help="needed for the projects of [protection].confirm")
    p.add_argument("--restore", type=Path)
    args = p.parse_args()

    if not (args.diagram or args.prefix or args.restore):
        p.error("give --diagram or --prefix")
    cfg = config.load()
    prot = config.protection(cfg)
    if args.apply or args.restore:
        try:
            check_write_allowed(prot, args.project, args.confirm)
            for d in args.diagram or []:
                check_write_allowed(prot, args.project, args.confirm, d)
        except PermissionError as exc:
            sys.exit(str(exc))

    app = connect(cfg)
    prj = activate_project(app, args.project)
    diagrams = {r.loc_name: r for r in prj.GetContents("*.IntGrfnet", 1)}
    if args.restore:
        n = labels.restore(diagrams, args.restore)
        print(f"Restored {n} labels from {args.restore}")
        return 0

    names = args.diagram or sorted(n for n in diagrams if n.startswith(args.prefix)
                                   and n not in prot.diagrams)
    missing = [n for n in names if n not in diagrams]
    if missing:
        sys.exit(f"Not found: {missing}. Diagrams: {sorted(diagrams)}")

    rows, cache = [], {}
    for n in names:
        f = labels.fit_diagram(app, diagrams[n], args.apply, cache)
        c = Counter(r["created"] for r in f)
        print(f"{n}: {len(f)} labels ({c[True]} new from the symbol, {c[False]} widened)")
        for r in f:
            print(f"    {r['object']:30s} {r['label']:16s} {r['chars_before']:>3} -> "
                  f"{r['chars_after']:>3}" + ("  (new)" if r["created"] else ""))
        rows += f

    if args.apply and rows:
        path = config.output_dir(cfg) / "diagram" / f"labels_{datetime.now():%Y%m%d_%H%M%S}.csv"
        labels.save(rows, path)
        print(f"\nApplied. Log for --restore: {path}")
    elif not args.apply:
        print("\nPreview only: use --apply to write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
