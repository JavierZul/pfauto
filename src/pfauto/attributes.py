"""Reading attributes of PowerFactory objects.

The names verified in each PowerFactory version are recorded in
docs/verified_attributes.md.
"""

from __future__ import annotations


def get(obj, attr: str, default=None):
    """Read an attribute without failing if the object is None or the
    attribute does not exist.

    Meant for exports, where a missing value must not stop the process.
    Beware: it also hides misspelt attribute names.
    """
    if obj is None:
        return default
    try:
        return obj.GetAttribute(attr)
    except Exception:
        return default


def attribute(obj, attr: str):
    """Read an attribute that must exist; otherwise raise with context.

    For calculation results, where a missing value invalidates the analysis.
    """
    try:
        value = obj.GetAttribute(attr)
    except Exception as exc:
        raise AttributeError(
            f"{obj.loc_name}: could not read '{attr}' ({exc})"
        ) from exc
    if value is None:
        raise AttributeError(f"{obj.loc_name}: '{attr}' returned None")
    return value


def first_attribute(obj, candidates, label: str = ""):
    """Return the first attribute of the list that exists and report which.

    Useful to explore a new PowerFactory version. Once the name is
    confirmed, replace it with `attribute()` and record it in
    docs/verified_attributes.md.
    """
    for attr_name in candidates:
        try:
            value = obj.GetAttribute(attr_name)
        except Exception:
            continue
        if value is not None:
            print(f"    [attr] {label or obj.loc_name}: used '{attr_name}'")
            return value
    raise AttributeError(
        f"None of these attributes exists in {obj.loc_name}: {candidates}"
    )


def name_of(obj):
    """loc_name of the object, or None."""
    return obj.loc_name if obj is not None else None


def terminal_of(cubicle):
    """Name of the bus (ElmTerm) a cubicle is connected to."""
    return name_of(get(cubicle, "cterm"))
