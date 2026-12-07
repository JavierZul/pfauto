"""Short circuit (ComShc) of the active study case.

`run_short_circuit(app)` without options computes the three-phase maximum
Ik'' at every bus according to IEC 60909 (`IEC_MAX_OPTIONS`, verified in
PowerFactory 2026 SP3; see docs/verified_attributes.md).
`run_short_circuit(app, shc_options("1ph", "min"))` computes other fault
types (`FAULT_TYPES`) and minimum currents. This matters: the
ComShc of a new study case uses VDE 0102 (`iopt_mde = 0`), not IEC 60909.

The options that are changed are restored at the end (as in
calculations.contingencies): the study case command is left as it was.
"""

from __future__ import annotations

from pfauto.attributes import get

# Three-phase short circuit, IEC 60909, maximum current, at every bus.
IEC_MAX_OPTIONS: dict = {
    "iopt_mde": 1,         # method: 0 VDE 0102, 1 IEC 60909, 2 ANSI, 3 complete, 4 IEC 61363
    "iopt_shc": "3psc",    # fault type: three-phase
    "iopt_cur": 0,         # 0 maximum, 1 minimum short-circuit currents
    "iopt_allbus": 1,      # fault location: 0 user selection, 1 busbars and junction nodes,
}                          # 2 all busbars


# Fault types: pfauto name -> ComShc `iopt_shc` string (verified 2026-12-07).
# PF accepts ANY string and then silently computes a three-phase fault, so
# never pass `iopt_shc` values that are not in this table.
FAULT_TYPES: dict[str, str] = {
    "3ph": "3psc",       # three-phase
    "2ph": "2psc",       # two-phase (line to line)
    "2ph-g": "2pgf",     # two-phase to ground
    "1ph": "spgf",       # single-phase to ground
}
CURRENTS = {"max": 0, "min": 1}   # `iopt_cur`


def shc_options(fault: str = "3ph", currents: str = "max") -> dict:
    """ComShc options for IEC 60909 at every bus with that fault type and
    maximum or minimum currents. `shc_options()` == IEC_MAX_OPTIONS."""
    if fault not in FAULT_TYPES:
        raise ValueError(f"Unknown fault type {fault!r}; use one of {sorted(FAULT_TYPES)}")
    if currents not in CURRENTS:
        raise ValueError(f"currents must be 'max' or 'min', not {currents!r}")
    return {**IEC_MAX_OPTIONS, "iopt_shc": FAULT_TYPES[fault], "iopt_cur": CURRENTS[currents]}


def run_short_circuit(app, options: dict | None = None):
    """Run the ComShc with `options` (attribute -> value) and leave it as it
    was. Raises RuntimeError if the calculation fails. Returns the command."""
    shc = app.GetFromStudyCase("ComShc")
    if shc is None:
        raise RuntimeError("The study case has no ComShc")
    options = IEC_MAX_OPTIONS if options is None else options
    previous = {a: get(shc, a) for a in options}
    try:
        for a, v in options.items():
            shc.SetAttribute(a, v)
        code = shc.Execute()
        if code != 0:
            raise RuntimeError(f"The short-circuit calculation failed (code {code})")
    finally:
        for a, v in previous.items():
            if v is not None:
                shc.SetAttribute(a, v)
    return shc
