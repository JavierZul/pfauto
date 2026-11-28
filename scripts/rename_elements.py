"""Rename buses, lines, transformers, generators, loads, SVS, external grids
and types of the project from a CSV table (class, current, new; see
models/renaming.py).

Usage:

    python scripts/rename_elements.py --project "MyProject" --table names.csv   # preview only
    python scripts/rename_elements.py --project "MyProject" --table names.csv \
        --apply --backup "MyProject - backup"                                   # copy and write

With --apply it MODIFIES the project and leaves in output/renaming_<date>.csv
each old and new name. With --backup, before touching anything it copies the
whole project with that name (it fails if it already exists). The N-1
contingencies carry the element name: regenerate them afterwards with
scripts/run_n1.py.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pandas as pd  # noqa: E402

from pfauto import config  # noqa: E402
from pfauto.connection import connect  # noqa: E402
from pfauto.models import renaming  # noqa: E402
from pfauto.project import activate_project  # noqa: E402


def copy_project(app, project: str, copy_name: str):
    user = app.GetCurrentUser()
    if user.GetContents(f"{copy_name}.IntPrj"):
        raise RuntimeError(f"Project '{copy_name}' already exists")
    prj = app.GetActiveProject()
    if prj is not None:
        prj.Deactivate()
    source = user.GetContents(f"{project}.IntPrj")
    if len(source) != 1:
        raise RuntimeError(f"Project '{project}' not found")
    copy = user.AddCopy(source[0], copy_name)
    if copy is None or copy.loc_name != copy_name:
        raise RuntimeError("Could not copy the project")
    print(f"Backup copy: '{copy_name}'")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True)
    parser.add_argument("--table", required=True, help="CSV with columns class, current, new")
    parser.add_argument("--apply", action="store_true", help="write the changes")
    parser.add_argument("--backup", help="name of the backup copy made first")
    args = parser.parse_args()

    cfg = config.load()
    app = connect(cfg)
    if args.apply and args.backup:
        copy_project(app, args.project, args.backup)
    prj = activate_project(app, args.project)

    table = renaming.read_table(Path(args.table))
    classes = sorted({c for c, _, _ in table})
    actions = renaming.plan(renaming.project_objects(prj, classes), table)

    print(pd.Series([a.status for a in actions]).value_counts().to_string())
    bad = [a for a in actions if a.status in (renaming.MISSING, renaming.CONFLICT)]
    for a in bad:
        print(f"  {a.status}: {a.cls} '{a.current}' -> '{a.new}'")
    if bad:
        print("There are unresolved rows: nothing is applied.")
        return 1

    if not args.apply:
        for a in actions:
            if a.status == renaming.RENAME:
                print(f"  {a.cls:10s} {a.current!r:30s} -> {a.new!r}")
        print("Preview only: use --apply to write.")
        return 0

    done = renaming.apply(actions)
    output = config.output_dir(cfg)
    path = output / f"renaming_{datetime.now():%Y%m%d_%H%M%S}.csv"
    pd.DataFrame([{"class": a.cls, "current": a.current, "new": a.new} for a in done]
                 ).to_csv(path, index=False, encoding="utf-8")
    print(f"Renamed {len(done)}; log in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
