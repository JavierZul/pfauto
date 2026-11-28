"""Two-bus validation case.

    ElmXnet (slack, 1.0 pu)  ---[ line R=5, X=20, C=0 ]---  Load 50 MW + 20 Mvar
          Bus1 (110 kV)                                        Bus2 (110 kV)

It checks the whole chain (connection, model, calculation, reading the
results) against pfauto.reference.analytic.solve_two_bus.
"""

from __future__ import annotations

from dataclasses import dataclass

from pfauto.attributes import attribute
from pfauto.calculations.load_flow import run_load_flow
from pfauto.comparison import Check, compare
from pfauto.project import project_folder, recreate_project
from pfauto.reference.analytic import solve_two_bus


@dataclass(frozen=True)
class TwoBusCase:
    project: str = "pfauto_validation_two_bus"
    u_nom_kv: float = 110.0       # nominal voltage of the buses (line-to-line)
    u_slack_pu: float = 1.0       # voltage setpoint of the slack
    r_ohm: float = 5.0            # total resistance of the line
    x_ohm: float = 20.0           # total reactance of the line
    length_km: float = 1.0        # 1 km so that R'/X' are the total R/X
    p_load_mw: float = 50.0
    q_load_mvar: float = 20.0

    # Comparison tolerances
    tol_voltage_pu: float = 1e-4
    tol_angle_deg: float = 1e-2
    tol_power_mw: float = 1e-3


def build(app, case: TwoBusCase) -> dict:
    """Create the project, grid and elements from scratch. Returns the objects."""
    # A clean project on every run: a validation case must not carry state
    # from the previous run. The old one is purged from the recycle bin so
    # that repeated validations do not fill it with copies.
    prj = recreate_project(app, case.project, purge=True)

    f_grid = project_folder(app, "netdat", "Network Model", prj)
    f_cases = project_folder(app, "study", "Study Cases", prj)
    f_types = project_folder(app, "equip", "Equipment Type Library", prj)

    grid = f_grid.CreateObject("ElmNet", "Grid")
    grid.frnom = 50.0

    study_case = f_cases.CreateObject("IntCase", "Base Case")
    study_case.Activate()
    grid.Activate()

    # --- Buses ------------------------------------------------------------
    bus1 = grid.CreateObject("ElmTerm", "Bus1")
    bus1.uknom = case.u_nom_kv
    bus1.iUsage = 0              # 0 = busbar

    bus2 = grid.CreateObject("ElmTerm", "Bus2")
    bus2.uknom = case.u_nom_kv
    bus2.iUsage = 0

    # --- Line type --------------------------------------------------------
    # C' and B' set to zero: otherwise PowerFactory adds capacitive
    # susceptance and the result is no longer comparable with a pure series
    # impedance.
    line_type = f_types.CreateObject("TypLne", "Line_110kV")
    line_type.uline = case.u_nom_kv
    line_type.sline = 1.0                               # kA
    line_type.nlnph = 3
    line_type.nneutral = 0
    line_type.rline = case.r_ohm / case.length_km       # ohm/km
    line_type.xline = case.x_ohm / case.length_km
    line_type.cline = 0.0                               # uF/km
    line_type.bline = 0.0                               # uS/km

    # --- Line -------------------------------------------------------------
    line = grid.CreateObject("ElmLne", "Line_1_2")
    line.typ_id = line_type
    line.dline = case.length_km
    line.bus1 = bus1.CreateObject("StaCubic", "Cub_Line_B1")
    line.bus2 = bus2.CreateObject("StaCubic", "Cub_Line_B2")

    # --- External grid (slack) --------------------------------------------
    slack = grid.CreateObject("ElmXnet", "External_Grid")
    slack.bus1 = bus1.CreateObject("StaCubic", "Cub_Slack")
    slack.bustp = "SL"
    slack.usetp = case.u_slack_pu
    slack.phiini = 0.0
    slack.snss = 5000.0          # short-circuit MVA, irrelevant for the LF

    # --- Load -------------------------------------------------------------
    load = grid.CreateObject("ElmLod", "Load_B2")
    load.bus1 = bus2.CreateObject("StaCubic", "Cub_Load")
    load.plini = case.p_load_mw
    load.qlini = case.q_load_mvar

    return {"grid": grid, "bus1": bus1, "bus2": bus2, "line": line,
            "slack": slack, "load": load}


def read_results(objects: dict, case: TwoBusCase) -> dict:
    """Read the results of the load flow already run.

    Attribute names verified in PowerFactory 2026 SP3
    (docs/verified_attributes.md).
    """
    bus2 = objects["bus2"]
    line = objects["line"]

    u2_pu = attribute(bus2, "m:u")
    ang2 = attribute(bus2, "m:phiu")

    # The losses come from the power balance at both ends.
    p_b1 = attribute(line, "m:P:bus1")
    p_b2 = attribute(line, "m:P:bus2")
    q_b1 = attribute(line, "m:Q:bus1")
    q_b2 = attribute(line, "m:Q:bus2")

    return {
        "u2_pu": u2_pu,
        "u2_kv_ll": u2_pu * case.u_nom_kv,
        "angle2_deg": ang2,
        "losses_p_mw": p_b1 + p_b2,
        "losses_q_mvar": q_b1 + q_b2,
        "p_slack_mw": p_b1,
        "q_slack_mvar": q_b1,
    }


def reference(case: TwoBusCase) -> dict:
    """Analytic solution of the case."""
    return solve_two_bus(case.u_nom_kv, case.u_slack_pu, case.r_ohm,
                         case.x_ohm, case.p_load_mw, case.q_load_mvar)


def checks(pf_res: dict, ref: dict, case: TwoBusCase) -> list[Check]:
    tol_p = case.tol_power_mw
    return [
        Check("Bus 2 voltage [pu]", pf_res["u2_pu"], ref["u2_pu"], case.tol_voltage_pu),
        Check("Bus 2 voltage [kV]", pf_res["u2_kv_ll"], ref["u2_kv_ll"],
              case.tol_voltage_pu * case.u_nom_kv),
        Check("Bus 2 angle [deg]", pf_res["angle2_deg"], ref["angle2_deg"],
              case.tol_angle_deg),
        Check("Active losses [MW]", pf_res["losses_p_mw"], ref["losses_p_mw"], tol_p),
        Check("Reactive losses [Mvar]", pf_res["losses_q_mvar"], ref["losses_q_mvar"], tol_p),
        Check("Slack P injected [MW]", pf_res["p_slack_mw"], ref["p_slack_mw"], tol_p),
        Check("Slack Q injected [Mvar]", pf_res["q_slack_mvar"], ref["q_slack_mvar"], tol_p),
    ]


def validate(app, case: TwoBusCase | None = None, show: bool = True) -> bool:
    """Build the case, run the load flow and compare it with the analytic
    reference. Returns True if everything is within tolerance."""
    case = case or TwoBusCase()
    ref = reference(case)
    objects = build(app, case)
    run_load_flow(app)
    pf_res = read_results(objects, case)
    return compare(checks(pf_res, ref, case), show=show)
