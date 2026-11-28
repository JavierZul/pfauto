"""PowerFactory projects, folders and operation scenarios."""

from __future__ import annotations


def project_folder(app, key: str, display_name: str, prj):
    """Standard folder of the active project ('netdat', 'study', 'equip'...).

    It is created if missing, because an IntPrj created by script does not
    always have the full structure.
    """
    folder = app.GetProjectFolder(key)
    if folder is None:
        folder = prj.CreateObject("IntPrjfolder", display_name)
        folder.iopt_typ = key
    return folder


RECYCLE_BIN = "RecBin"   # folder of the current user that holds the deleted objects


def purge_from_recycle_bin(app, name: str, cls: str = "IntPrj") -> int:
    """Permanently delete from the current user's recycle bin the entries that
    hold an object `name` of class `cls` (by default, a project). Returns how
    many entries were deleted.

    `Delete()` does not delete a project: it moves it to the recycle bin, inside
    an IntRecycle entry. Deleting that entry removes it for good. Only the
    entries holding exactly that object are touched.
    """
    bins = app.GetCurrentUser().GetContents(RECYCLE_BIN)
    if not bins:
        return 0
    n = 0
    for entry in bins[0].GetContents("*.IntRecycle"):
        if any(o.loc_name == name and o.GetClassName() == cls for o in entry.GetContents()):
            if entry.Delete() == 0:
                n += 1
    return n


def delete_for_good(app, obj) -> int:
    """Delete `obj` and remove from the recycle bin the entry that this
    deletion created, so that nothing is left behind. Returns how many
    recycle-bin entries were removed (0 if PowerFactory deleted it directly).

    Only entries that did not exist before the call and hold an object with
    the name and class of `obj` are touched: older entries (the user's own
    deleted objects, or older copies of `obj`) stay in the recycle bin.
    """
    name, cls = obj.loc_name, obj.GetClassName()
    user = app.GetCurrentUser()

    def entries():
        bins = user.GetContents(RECYCLE_BIN)
        return bins[0].GetContents("*.IntRecycle") if bins else []

    # Entries are compared by name (a time stamp, unique in the folder): the
    # Python objects PowerFactory returns are new on every call.
    before = {e.loc_name for e in entries()}
    if obj.Delete() != 0:
        raise RuntimeError(f"Could not delete {cls} '{name}'")
    n = 0
    for entry in entries():
        if entry.loc_name in before:
            continue
        if any(o.loc_name == name and o.GetClassName() == cls for o in entry.GetContents()):
            if entry.Delete() == 0:
                n += 1
    return n


def recreate_project(app, name: str, purge: bool = False):
    """Delete the project `name` of the current user (if it exists), create an
    empty one with that name and activate it.

    If the project to delete is active, it is deactivated first: PowerFactory
    does not allow deleting the active project. With `purge`, the deleted
    project (and any older copy of it) is also removed from the recycle bin.
    """
    active = app.GetActiveProject()
    if active is not None and active.loc_name == name:
        active.Deactivate()

    user = app.GetCurrentUser()
    for old in user.GetContents(f"{name}.IntPrj"):
        old.Delete()
    if purge:
        purge_from_recycle_bin(app, name)

    prj = user.CreateObject("IntPrj", name)
    prj.Activate()
    return prj


def activate_project(app, name: str, study_case: str | None = None):
    """Activate an existing project and, optionally, a study case."""
    if app.ActivateProject(name) != 0:
        raise RuntimeError(f"Could not activate project '{name}'")
    prj = app.GetActiveProject()

    if study_case is not None:
        folder = app.GetProjectFolder("study")
        found = folder.GetContents(f"{study_case}.IntCase", 1) if folder else []
        if not found:
            raise RuntimeError(f"Study case '{study_case}' does not exist in '{name}'")
        found[0].Activate()

    if app.GetActiveStudyCase() is None:
        raise RuntimeError(f"Project '{name}' has no active study case")
    return prj


# ---------------------------------------------------------------------------
# Operation scenarios (IntScenario)
#
# A scenario stores operational data (P/Q/cos phi of loads, generator
# dispatch, outserv...). Network data (line types, lengths, mode_inp of the
# loads...) are common to all of them. To know whether an attribute belongs
# to the scenario: app.IsScenarioAttribute(class, attribute).
#
# A change to a scenario attribute while a scenario is active is lost when it
# is deactivated unless scenario.Save() is called first.
# ---------------------------------------------------------------------------

def list_scenarios(app) -> list:
    """Operation scenarios of the active project, in folder order."""
    folder = app.GetProjectFolder("scen")
    return list(folder.GetContents("*.IntScenario", 1)) if folder else []


def find_scenario(app, name: str):
    for sc in list_scenarios(app):
        if sc.loc_name == name:
            return sc
    available = ", ".join(s.loc_name for s in list_scenarios(app)) or "none"
    raise RuntimeError(f"Scenario '{name}' does not exist. Available: {available}")


def _activate(app, sc):
    """Activate `sc`. PowerFactory returns an error if it is already active:
    that case is skipped."""
    if app.GetActiveScenario() == sc:
        return
    if sc.Activate() != 0:
        raise RuntimeError(f"Could not activate scenario '{sc.loc_name}'")


def activate_scenario(app, name: str):
    sc = find_scenario(app, name)
    _activate(app, sc)
    return sc


def save_active_scenario(app) -> bool:
    """Save the changes of the active scenario. False if no scenario is active."""
    sc = app.GetActiveScenario()
    if sc is None:
        return False
    sc.Save()
    return True


def iter_scenarios(app, names: list[str] | None = None):
    """Activate the scenarios one by one (all of them, or those in `names`)
    and yield each. When done, even after an error, the scenario that was
    active at the start is activated again.

    Changes must be saved with save_active_scenario() before moving to the
    next scenario. BEWARE: unsaved changes are NOT reliably discarded
    (checked in engine mode: the scenario kept the last written values); do
    not use this to "try without saving".
    """
    original = app.GetActiveScenario()
    selected = ([find_scenario(app, n) for n in names] if names
                else list_scenarios(app))
    try:
        for sc in selected:
            _activate(app, sc)
            yield sc
    finally:
        if original is not None:
            _activate(app, original)
        else:
            current = app.GetActiveScenario()
            if current is not None:
                current.Deactivate()


def check_write_allowed(prot, project: str, confirmed: bool = False,
                        diagram: str | None = None) -> None:
    """Raise PermissionError if a script must not write to `project` (or to
    its diagram `diagram`) according to `prot` (config.Protection):
    never in `prot.never`, only with `confirmed` (--confirm) in `prot.confirm`."""
    if project in prot.never:
        raise PermissionError(f"'{project}' is never modified ([protection].never)")
    if project in prot.confirm and not confirmed:
        raise PermissionError(f"Writing to '{project}' needs --confirm "
                              "(and a backup copy of the project first)")
    if diagram is not None and diagram in prot.diagrams:
        raise PermissionError(f"Diagram '{diagram}' is never modified ([protection].diagrams)")
