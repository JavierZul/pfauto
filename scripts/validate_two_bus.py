"""Validate the PowerFactory engine-mode chain with the two-bus case.

Usage (PowerFactory GUI closed, licence available):

    python scripts/validate_two_bus.py

Exit code 0 if the validation passes, 1 otherwise.
"""

import sys
from pathlib import Path

# Allows running without installing the package (not needed with pip install -e .).
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pfauto.connection import connect  # noqa: E402
from pfauto.models.two_bus import TwoBusCase, reference, validate  # noqa: E402


def main() -> int:
    print("=" * 88)
    print("Validation of the PowerFactory engine-mode chain")
    print("=" * 88)

    case = TwoBusCase()

    # The reference does not depend on PowerFactory: if what follows fails,
    # the problem is in the connection or the model, not here.
    ref = reference(case)
    print(f"\nAnalytic reference: U2 = {ref['u2_kv_ll']:.3f} kV "
          f"({ref['u2_pu']:.5f} pu), losses = {ref['losses_p_mw']:.4f} MW")

    print("\nConnecting to PowerFactory...")
    app = connect()
    app.ClearOutputWindow()

    print("Building the model, running the load flow and comparing...")
    ok = validate(app, case)

    print("\n" + "=" * 88)
    if ok:
        print("VALIDATION PASSED. The chain is reliable for larger cases.")
    else:
        print("VALIDATION FAILED. Check, in this order:")
        print("  1. C' and B' of the line type (must be zero).")
        print("  2. Line length against R'/X' per km.")
        print("  3. Voltage dependence of the load (must be constant P and Q).")
        print("  4. Voltage setpoint and angle of the slack.")
        print("  5. Attribute names (docs/verified_attributes.md).")
    print("=" * 88)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
