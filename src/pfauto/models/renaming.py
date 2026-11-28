"""Renaming the elements of a project from a table (class, current, new).

The table is a CSV with columns class, current, new. Naming convention
assumed by other modules (diagram, analysis.demand):

- buses: "<kV> <Site>" ("132 North", "400 Neighbour");
- lines: "<OHL|CAB><kV> <A>-<B> [n]", sites without spaces and in
  alphabetical order; n only if there are parallel circuits of the same type;
- transformers: "TR<HV kV>/<LV kV> <Site> [n]";
- synchronous machines "Gen <Site> [n]", RES "Wind <Site>" / "PV <Site>",
  loads "LoadRes <Site>" / "LoadInd <Site>" (analysis.demand uses the
  "Ind"), "SVS <Site>", "ExtGrid <Site>"; transformer and generator types.

Only loc_name changes: references between objects (cubicles, scenarios,
contingencies, diagram) are pointers and do not break. It is idempotent:
whatever already has the new name is skipped.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

RENAME = "rename"
DONE = "already renamed"
UNCHANGED = "unchanged"
MISSING = "not found"
CONFLICT = "conflict"


@dataclass
class Action:
    cls: str
    current: str
    new: str
    status: str
    obj: object = None


def read_table(path: Path) -> list[tuple[str, str, str]]:
    with Path(path).open(newline="", encoding="utf-8") as f:
        return [(r["class"], r["current"], r["new"]) for r in csv.DictReader(f)]


def plan(objects_by_class: dict[str, list], table) -> list[Action]:
    """Decide what to do with each row. `objects_by_class`: {class: [obj, ...]}.

    Conflict if the current name is repeated in the class or if the new one
    is already used by another object that is not going to be renamed.
    """
    actions = []
    renamed = {(c, cur) for c, cur, n in table if cur != n}
    for cls, current, new in table:
        objs = objects_by_class.get(cls, [])
        with_current = [o for o in objs if o.loc_name == current]
        with_new = [o for o in objs if o.loc_name == new]
        if current == new:
            status, obj = (UNCHANGED, with_current[0]) if len(with_current) == 1 else (MISSING, None)
        elif len(with_current) > 1:
            status, obj = CONFLICT, None
        elif len(with_current) == 1:
            taken = with_new and (cls, new) not in renamed
            status, obj = (CONFLICT, None) if taken else (RENAME, with_current[0])
        elif len(with_new) == 1:
            status, obj = DONE, with_new[0]
        else:
            status, obj = MISSING, None
        actions.append(Action(cls, current, new, status, obj))
    return actions


def apply(actions: list[Action]) -> list[Action]:
    """Rename the RENAME actions. Error if PF does not accept the name."""
    done = []
    for a in actions:
        if a.status != RENAME:
            continue
        a.obj.loc_name = a.new
        if a.obj.loc_name != a.new:
            raise RuntimeError(f"PowerFactory renamed {a.cls} '{a.current}' "
                               f"to '{a.obj.loc_name}' instead of '{a.new}'")
        done.append(a)
    return done


def project_objects(prj, classes) -> dict[str, list]:
    return {c: list(prj.GetContents(f"*.{c}", 1)) for c in classes}
