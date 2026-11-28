"""Tests of the analytic solver (no PowerFactory needed)."""

import math

from pfauto.comparison import Check, compare
from pfauto.models.two_bus import TwoBusCase, reference
from pfauto.reference.analytic import ik_two_bus, solve_two_bus


def test_validated_case_matches_powerfactory():
    """Values obtained with PowerFactory 2026 SP3 in the validation."""
    ref = reference(TwoBusCase())
    assert math.isclose(ref["u2_pu"], 0.93970, abs_tol=1e-5)
    assert math.isclose(ref["u2_kv_ll"], 103.36657, abs_tol=1e-4)
    assert math.isclose(ref["angle2_deg"], -4.53991, abs_tol=1e-4)
    assert math.isclose(ref["losses_p_mw"], 1.35709, abs_tol=1e-5)
    assert math.isclose(ref["losses_q_mvar"], 5.42835, abs_tol=1e-5)


def test_power_balance():
    ref = solve_two_bus(110, 1.0, 5, 20, 50, 20)
    assert math.isclose(ref["p_slack_mw"], 50 + ref["losses_p_mw"])
    assert math.isclose(ref["q_slack_mvar"], 20 + ref["losses_q_mvar"])
    # Same current through R and X: Q_loss / P_loss = X / R
    assert math.isclose(ref["losses_q_mvar"] / ref["losses_p_mw"], 20 / 5)


def test_no_load_no_drop():
    ref = solve_two_bus(110, 1.02, 5, 20, 0, 0)
    assert math.isclose(ref["u2_pu"], 1.02)
    assert ref["losses_p_mw"] == 0


def test_compare():
    assert compare([Check("a", 1.0, 1.0 + 1e-6, 1e-5)], show=False)
    assert not compare([Check("a", 1.0, 1.1, 1e-5)], show=False)


def test_ik_two_bus():
    r = ik_two_bus(110, 5000, 0.1, 5, 20)
    # Bus 1: Sk'' = c * Sk''_Q / c = Sk''_Q -> Ik'' = 5000 / (sqrt(3) * 110)
    assert math.isclose(r["skss1_mva"], 5000.0)
    assert math.isclose(r["ikss1_ka"], 5000 / (math.sqrt(3) * 110))
    # Bus 2 by hand: Z_Q = 1.1*110^2/5000 = 2.662 ohm
    xq = 2.662 / math.sqrt(1.01)
    z2 = abs(complex(0.1 * xq + 5, xq + 20))
    assert math.isclose(r["ikss2_ka"], 1.1 * 110 / (math.sqrt(3) * z2))
    assert r["ikss2_ka"] < r["ikss1_ka"]
