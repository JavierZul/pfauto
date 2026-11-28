"""Copy the labels (names and result boxes) of a diagram to others with the
same layout (e.g. a diagram and its copies with some symbols hidden).

Usage:

    pfauto copy-labels --project "MyProject" --source "Diagram" --target "Diagram copy" [--target ...] [--apply]
    pfauto copy-labels --project "MyProject" --target "..." --restore output/diagram/copy_labels_<date>.csv

It only copies to the symbols of the same element that are at the same
position, rotation and size (pfauto.diagram.labels.copy_labels); it warns
about the rest. The projects and diagrams of [protection] in settings.toml
are not touched or need --confirm. The log is saved for --restore.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from pfauto import cli, config
from pfauto.diagram import labels
from pfauto.diagram.pf_diagram import find_diagram


def main(argv: list[str] | None = None) -> int:
    p = cli.command_parser(__name__, __doc__)
    cli.add_project_args(p, study_case=False)
    p.add_argument("--source")
    p.add_argument("--target", action="append", required=True)
    cli.add_apply_arg(p)
    cli.add_confirm_arg(p)
    p.add_argument("--restore", type=Path)
    a = p.parse_args(argv)
    cfg = config.load()
    if a.apply or a.restore:
        cli.check_write(cfg, a, a.target)
    app = cli.open_project(a, cfg)
    prj = app.GetActiveProject()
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
