"""Grid reinforcements: add lines and transformers or move an element to
another bus.

They do not create buses (useful when the licence limits their number).
Each new element is connected with new cubicles (StaCubic) at the existing
buses, as in the two-bus case.

The functions are idempotent: if an element with that name already exists
connected to the same buses, they do nothing; if it exists but connected to
other buses, they raise an error.

Beware: elements are created with outserv = 0. outserv is a scenario
attribute: if a scenario is active, save it afterwards
(project.save_active_scenario).
"""

from __future__ import annotations

from pfauto.attributes import get

SIDES = {"ElmLne": ("bus1", "bus2"), "ElmTr2": ("bushv", "buslv")}


def find(app, cls: str, name: str):
    """Calculation-relevant element with that name, or None."""
    for obj in app.GetCalcRelevantObjects(f"*.{cls}"):
        if obj.loc_name == name:
            return obj
    return None


def find_required(app, cls: str, name: str):
    obj = find(app, cls, name)
    if obj is None:
        raise KeyError(f"{cls} '{name}' does not exist")
    return obj


def buses(obj) -> tuple:
    """Names of the buses of a line or transformer, in the order of SIDES."""
    return tuple(get(get(obj, side), "cterm").loc_name
                 for side in SIDES[obj.GetClassName()])


def _existing(app, cls, name, expected_buses):
    obj = find(app, cls, name)
    if obj is None:
        return None
    if sorted(buses(obj)) != sorted(expected_buses):
        raise RuntimeError(f"{cls} '{name}' already exists between {buses(obj)}, "
                           f"not between {expected_buses}")
    return obj


def _connect(obj, terminals, name):
    for side, term in zip(SIDES[obj.GetClassName()], terminals):
        cub = term.CreateObject("StaCubic", f"Cub_{name}")
        if cub is None:
            raise RuntimeError(f"Could not create the cubicle of '{name}' at {term.loc_name}")
        obj.SetAttribute(side, cub)
    obj.outserv = 0


def duplicate(app, cls: str, original: str, name: str):
    """Parallel circuit: copy `original` (type, length, taps...) with the name
    `name`, between the same buses. Returns (object, created)."""
    ref = find_required(app, cls, original)
    terminals = [get(get(ref, side), "cterm") for side in SIDES[cls]]
    existing = _existing(app, cls, name, [t.loc_name for t in terminals])
    if existing is not None:
        return existing, False
    copy = ref.GetParent().AddCopy(ref, name)
    if copy is None:
        raise RuntimeError(f"Could not copy '{original}'")
    _connect(copy, terminals, name)
    return copy, True


def new_line(app, name: str, from_bus: str, to_bus: str, type_from: str, km: float):
    """New line between two existing buses, with the type (TypLne) of the
    line `type_from` and length `km`. Returns (object, created)."""
    t1 = find_required(app, "ElmTerm", from_bus)
    t2 = find_required(app, "ElmTerm", to_bus)
    existing = _existing(app, "ElmLne", name, [from_bus, to_bus])
    if existing is not None:
        return existing, False
    ref = find_required(app, "ElmLne", type_from)
    line = ref.GetParent().CreateObject("ElmLne", name)
    if line is None:
        raise RuntimeError(f"Could not create line '{name}'")
    line.typ_id = ref.typ_id
    line.dline = float(km)
    _connect(line, (t1, t2), name)
    return line, True


def change_type(obj, type_from) -> bool:
    """Give `obj` the type of `type_from`. True if it changed."""
    if obj.typ_id == type_from.typ_id:
        return False
    obj.typ_id = type_from.typ_id
    return True


def delete_empty_cubicle(cub) -> bool:
    """Delete a cubicle (and its switch) if no element is connected to it."""
    if cub is None or get(cub, "obj_id") is not None:
        return False
    cub.Delete()
    return True


def empty_cubicles(app, bus: str) -> list:
    """Cubicles without a connected element at a bus."""
    term = find_required(app, "ElmTerm", bus)
    return [c for c in term.GetContents("*.StaCubic") if get(c, "obj_id") is None]


def move(app, cls: str, name: str, to_bus: str) -> tuple:
    """Connect a single-connection element (bus1: SVS, load...) to another
    bus and delete the cubicle it leaves empty. Returns (previous bus,
    moved).

    The single-line diagram does not change: the symbol is still drawn at
    the original bus and has to be deleted by hand (only the graphic
    object)."""
    obj = find_required(app, cls, name)
    old = get(obj, "bus1")
    previous = get(old, "cterm").loc_name
    if previous == to_bus:
        return previous, False
    term = find_required(app, "ElmTerm", to_bus)
    obj.bus1 = term.CreateObject("StaCubic", f"Cub_{name}")
    delete_empty_cubicle(old)
    return previous, True


def delete(app, cls: str, name: str) -> bool:
    """Delete a line or transformer and the cubicles it leaves empty. False if
    it does not exist. Delete() sends it to the PF recycle bin."""
    obj = find(app, cls, name)
    if obj is None:
        return False
    cubs = [get(obj, side) for side in SIDES[cls]]
    obj.Delete()
    for cub in cubs:
        delete_empty_cubicle(cub)
    return True
