"""End-to-end validation against PowerFactory.

Needs PowerFactory, a licence and the GUI closed. Skipped unless enabled
explicitly:

    $env:PFAUTO_PF = "1"; python -m pytest -m integration
"""

import math
import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("PFAUTO_PF") != "1",
                       reason="set PFAUTO_PF=1 to run with PowerFactory"),
]


@pytest.fixture(scope="module")
def app():
    # PowerFactory only allows one application per process: it is shared.
    from pfauto.connection import connect
    return connect()


def test_two_bus_validation(app):
    from pfauto.models.two_bus import validate

    assert validate(app)


def test_limits_in_two_bus_case(app):
    """Known result: Bus2 at 0.9397 pu (LOW) and the line loaded at the I/Inom
    of the analytic reference (Inom = 1 kA in the line type)."""
    from pfauto.analysis.limits import LOW, OK, analyze_load_flow
    from pfauto.config import Limits
    from pfauto.models.two_bus import TwoBusCase, build, reference

    case = TwoBusCase()
    build(app, case)
    res = analyze_load_flow(app, Limits())

    bus2 = res.buses.set_index("bus").loc["Bus2"]
    assert bus2["status"] == LOW
    assert math.isclose(bus2["u_pu"], reference(case)["u2_pu"], abs_tol=1e-4)

    line = res.branches.set_index("element").loc["Line_1_2"]
    expected_loading = reference(case)["current_a"] / 1000.0 * 100.0
    assert math.isclose(line["loading_pct"], expected_loading, abs_tol=0.1)
    assert line["status"] == OK
    assert not res.ok


def test_n1_in_two_bus_case(app):
    """Known result: the outage of Line_1_2 islands Bus2 (and its 50 MW
    load), so the contingency is not secure. At the end, the base case is in
    memory again."""
    from pfauto.analysis.n1 import ISLANDED_LOAD, analyze_n1
    from pfauto.calculations.contingencies import prepare_contingencies
    from pfauto.models.two_bus import TwoBusCase, build

    case = TwoBusCase()
    objects = build(app, case)
    contingencies = prepare_contingencies(app, ("ElmLne",))
    assert [c.loc_name for c in contingencies] == ["Line_1_2"]

    res = analyze_n1(app, contingencies=contingencies)
    row = res.summary.iloc[0]
    assert not res.secure
    assert row["islanding"] == ISLANDED_LOAD
    assert row["islanded_buses"] == "Bus2"
    assert math.isclose(row["lost_load_MW"], case.p_load_mw, abs_tol=1e-3)
    assert objects["bus2"].GetAttribute("ciEnergized") == 1


def test_parallel_circuit_removes_the_island(app):
    """With a second circuit (reinforcements.duplicate), the outage of one
    line no longer islands Bus2; duplicating again creates nothing."""
    from pfauto.analysis.n1 import analyze_n1
    from pfauto.calculations.contingencies import prepare_contingencies
    from pfauto.models import reinforcements
    from pfauto.models.two_bus import TwoBusCase, build

    build(app, TwoBusCase())
    line, created = reinforcements.duplicate(app, "ElmLne", "Line_1_2", "Line_1_2b")
    assert created
    assert sorted(reinforcements.buses(line)) == ["Bus1", "Bus2"]
    assert reinforcements.duplicate(app, "ElmLne", "Line_1_2", "Line_1_2b")[1] is False

    res = analyze_n1(app, contingencies=prepare_contingencies(app, ("ElmLne",)))
    assert len(res.summary) == 2
    assert (res.summary["islanding"] == "").all()
    assert (res.summary["lost_load_MW"] == 0).all()


def test_move_and_delete_remove_empty_cubicles(app):
    """move() leaves the load at the other bus without an empty cubicle at the
    original one; delete() removes the parallel line and its two cubicles."""
    from pfauto.models import reinforcements
    from pfauto.models.two_bus import TwoBusCase, build

    build(app, TwoBusCase())
    assert reinforcements.move(app, "ElmLod", "Load_B2", "Bus1") == ("Bus2", True)
    assert reinforcements.empty_cubicles(app, "Bus2") == []
    assert reinforcements.move(app, "ElmLod", "Load_B2", "Bus1") == ("Bus1", False)

    reinforcements.duplicate(app, "ElmLne", "Line_1_2", "Line_1_2b")
    assert reinforcements.delete(app, "ElmLne", "Line_1_2b")
    assert reinforcements.find(app, "ElmLne", "Line_1_2b") is None
    assert reinforcements.empty_cubicles(app, "Bus1") == []
    assert reinforcements.empty_cubicles(app, "Bus2") == []
    assert not reinforcements.delete(app, "ElmLne", "Line_1_2b")


def test_native_contingency_report(app):
    """The native tabular report comes out as text and leaves the command as
    it was."""
    from pfauto.calculations.contingencies import (native_report, prepare_contingencies,
                                                   run_full_analysis)
    from pfauto.models.two_bus import TwoBusCase, build

    build(app, TwoBusCase())
    prepare_contingencies(app, ("ElmLne",))
    run_full_analysis(app)
    rep = app.GetFromStudyCase("ComCntreport")
    mode = rep.iopt_mde
    lines = native_report(app, loading_pct=80.0, u_min=0.95, u_max=1.05)
    assert any("Maximum Loadings" in line for line in lines)
    assert rep.iopt_mde == mode


def test_short_circuit_in_two_bus_case(app):
    """run_short_circuit (IEC 60909, maximum, every bus) gives the analytic
    Ik'' (26.24 kA at Bus1, 3.004 kA at Bus2) and leaves the ComShc options
    as they were (a new study case uses VDE 0102, iopt_mde = 0)."""
    from pfauto.calculations.short_circuit import IEC_MAX_OPTIONS, run_short_circuit
    from pfauto.models.two_bus import TwoBusCase, build
    from pfauto.reference.analytic import ik_two_bus

    case = TwoBusCase()
    objects = build(app, case)
    shc = app.GetFromStudyCase("ComShc")
    before = {a: shc.GetAttribute(a) for a in IEC_MAX_OPTIONS}
    run_short_circuit(app)
    # External grid: snss = 5000 MVA (set by build), R/X = 0.1 (PF default rntxn)
    ref = ik_two_bus(case.u_nom_kv, 5000.0, 0.1, case.r_ohm, case.x_ohm)
    assert math.isclose(objects["bus1"].GetAttribute("m:Ikss"), ref["ikss1_ka"], rel_tol=1e-3)
    assert math.isclose(objects["bus2"].GetAttribute("m:Ikss"), ref["ikss2_ka"], rel_tol=1e-3)
    assert {a: shc.GetAttribute(a) for a in IEC_MAX_OPTIONS} == before
