"""Comparison of PowerFactory results with reference values."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Check:
    quantity: str
    pf_value: float
    ref_value: float
    tolerance: float

    @property
    def error(self) -> float:
        return abs(self.pf_value - self.ref_value)

    @property
    def ok(self) -> bool:
        return self.error <= self.tolerance


def compare(checks: list[Check], show: bool = True) -> bool:
    """Return True if every check is within tolerance.

    With show=True, print a table with the result of each one.
    """
    if show:
        print(f"\n{'Quantity':<28}{'PowerFactory':>15}{'Reference':>15}"
              f"{'Error':>13}   Status")
        print("-" * 88)
        for c in checks:
            print(f"{c.quantity:<28}{c.pf_value:>15.5f}{c.ref_value:>15.5f}"
                  f"{c.error:>13.2e}   {'OK' if c.ok else 'FAIL'}")
    return all(c.ok for c in checks)
