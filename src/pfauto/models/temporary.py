"""Temporary changes to the PowerFactory model, undone at the end.

    with temporary_changes() as t:
        t.set("pruning", gen, "outserv", 1)
        ...                       # calculate with the change
    # here gen has its previous outserv again, even after an error

The previous values are restored **by writing them again**, in reverse
order. It is not trusted that PF discards the unsaved changes of a scenario
when switching scenarios: it does not do so reliably.

`keep()` inside the block makes the changes stay (to apply the result of a
pruning, for example); the log is still available in `table()` to save it
to output/ and be able to undo it.
"""

from __future__ import annotations

from contextlib import contextmanager

from pfauto.attributes import get
from pfauto.changes import Changes


class TemporaryChanges(Changes):
    """`Changes` that always applies and remembers the object to restore it.

    `first_only=True` logs only the first change of each (object,
    attribute) and writes the following ones without logging them: for time
    series, where the same attribute changes every hour and only the
    original value is needed to restore it.
    """

    def __init__(self, first_only: bool = False):
        super().__init__(apply=True)
        self._objects = []
        self._keep = False
        self._first_only = first_only
        self._logged = set()

    def set(self, scope, obj, attr, new):
        key = (id(obj), attr)
        if self._first_only and key in self._logged:
            obj.SetAttribute(attr, new)
            return
        before = len(self.rows)
        super().set(scope, obj, attr, new)
        if len(self.rows) > before:          # only if it really changed
            self._objects.append(obj)
            self._logged.add(key)

    def keep(self) -> None:
        self._keep = True

    def undo_last(self) -> None:
        """Restore only the last logged change."""
        if self.rows:
            row, obj = self.rows.pop(), self._objects.pop()
            obj.SetAttribute(row["attribute"], row["old"])
            self._logged.discard((id(obj), row["attribute"]))

    def undo(self) -> None:
        """Restore the previous values in reverse order and empty the log."""
        for obj, row in zip(reversed(self._objects), reversed(self.rows)):
            obj.SetAttribute(row["attribute"], row["old"])
        self._objects.clear()
        self.rows.clear()
        self._logged.clear()


@contextmanager
def temporary_changes(first_only: bool = False):
    t = TemporaryChanges(first_only)
    try:
        yield t
    finally:
        if not t._keep:
            t.undo()


# ---------------------------------------------------------------------------
# Snapshot of setpoints: for commands that might write to the model (OPF),
# check afterwards that nothing changed and, if something did, restore it.
# ---------------------------------------------------------------------------

SETPOINTS = {
    "ElmSym": ("outserv", "pgini", "qgini", "usetp", "av_mode"),
    "ElmGenstat": ("outserv", "pgini", "qgini", "usetp", "av_mode"),
    "ElmSvs": ("outserv", "usetp", "qsetp"),
    "ElmXnet": ("usetp", "phiini"),
    "ElmTr2": ("outserv", "nntap", "usetp", "ntrcn"),
    "ElmLod": ("outserv", "plini", "qlini"),
}


def snapshot(app, setpoints=SETPOINTS) -> dict:
    """{(class, name, attribute): (object, value)} of the attributes that exist."""
    out = {}
    for cls, attrs in setpoints.items():
        for obj in app.GetCalcRelevantObjects(f"*.{cls}"):
            for a in attrs:
                v = get(obj, a)
                if v is not None:
                    out[(cls, obj.loc_name, a)] = (obj, v)
    return out


def _different(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) > 1e-6 * max(1.0, abs(a))
    return a != b


def restore_snapshot(app, snap: dict, setpoints=SETPOINTS) -> list[dict]:
    """Write again the values of `snap` that changed. Returns the list of
    changes found (class, object, attribute, before, after)."""
    now = snapshot(app, setpoints)
    changes = []
    for key, (obj, v) in snap.items():
        current = now.get(key, (obj, None))[1]
        if current is not None and _different(v, current):
            changes.append({"class": key[0], "object": key[1], "attribute": key[2],
                            "before": v, "after": current})
            obj.SetAttribute(key[2], v)
    return changes
