"""Short circuit (ComShc) of the active study case.

`run_short_circuit(app)` without options computes the three-phase maximum
Ik'' at every bus according to IEC 60909 (`IEC_MAX_OPTIONS`, verified in
PowerFactory 2026 SP3; see docs/verified_attributes.md). This matters: the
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
