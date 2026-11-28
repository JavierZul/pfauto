"""Copy the labels (names and result boxes) of a diagram to others with the
same layout (e.g. a diagram and its copies with some symbols hidden).

Usage:

    python scripts/copy_labels.py --project "MyProject" --source "Diagram" --target "Diagram copy" [--target ...] [--apply]
    python scripts/copy_labels.py --project "MyProject" --target "..." --restore output/diagram/copy_labels_<date>.csv

It only copies to the symbols of the same element that are at the same
position, rotation and size (pfauto.diagram.labels.copy_labels); it warns
about the rest. The projects and diagrams of [protection] in settings.toml
are not touched or need --confirm. The log is saved for --restore.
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
from pfauto.diagram.pf_diagram import find_diagram  # noqa: E402
from pfauto.project import activate_project, check_write_allowed  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--project", required=True)
    p.add_argument("--source")
    p.add_argument("--target", action="append", required=True)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--confirm", action="store_true",
                   help="needed for the projects of [protection].confirm")
    p.add_argument("--restore", type=Path)
    a = p.parse_args()
    cfg = config.load()
    if a.apply or a.restore:
        try:
            for d in a.target:
                check_write_allowed(config.protection(cfg), a.project, a.confirm, d)
        except PermissionError as exc:
            sys.exit(str(exc))
    app = connect(cfg)
    prj = activate_project(app, a.project)
    if a.restore:
        for d in a.target:
            print(f"{d}: restored {labels.restore_copy(find_diagram(prj, d), a.restore)} labels")
        return 0
    if not a.source:
        sys.exit("--source is missing")
    source = find_diagram(prj, a.source)
    rows, cache = [], {}
    for d in a.target:
        f, warnings = labels.copy_labels(app, source, find_diagram(prj, d), a.apply, cache)
        c = Counter(r["action"] for r in f)
        print(f"{d}: {c['create']} new labels, {c['set']} changed; {len(warnings)} warnings")
        for x in warnings:
            print(f"    WARNING {x}")
        rows += f
    if a.apply and rows:
        path = config.output_dir(cfg) / "diagram" / f"copy_labels_{datetime.now():%Y%m%d_%H%M%S}.csv"
        labels.save(rows, path, labels.COPY_FIELDS)
        print(f"Applied. Log for --restore: {path}")
    elif not a.apply:
        print("Preview only: use --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
