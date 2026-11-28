"""Short circuit (ComShc) of the active study case.

TO BE VERIFIED in PowerFactory 2026 SP3 (scripts/explore_commands.py): the
names of the options in `IEC_MAX_OPTIONS` and their encoding. Until then,
`run_short_circuit(app)` without options uses those of the study case's
ComShc. Once confirmed, record them in docs/verified_attributes.md.

The options that are changed are restored at the end (as in
calculations.contingencies): the study case command is left as it was.
"""

from __future__ import annotations

from pfauto.attributes import get

# Three-phase short circuit, IEC 60909, maximum current, at every bus.
# Candidates to verify (see docstring).
IEC_MAX_OPTIONS: dict = {}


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
