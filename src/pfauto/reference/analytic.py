"""Analytic solutions of simple cases, without depending on PowerFactory."""

from __future__ import annotations

import cmath


def solve_two_bus(u_nom_kv: float, u_slack_pu: float, r_ohm: float,
                  x_ohm: float, p_mw: float, q_mvar: float,
                  tol: float = 1e-10, max_iter: int = 200) -> dict:
    """Exact load flow of a two-bus radial by fixed-point iteration.

    It works with per-phase (line-to-neutral) quantities and single-phase
    power, to avoid any ambiguity with sqrt(3) factors.

        V2 = V1 - Z * conj(S_phase / V2)

    The load is modelled as constant power, which is the default behaviour
    of ElmLod (without a type) in the PowerFactory load flow.
    """
    v1 = u_slack_pu * u_nom_kv * 1e3 / (3 ** 0.5)     # V, line-to-neutral
    z = complex(r_ohm, x_ohm)                          # ohm/phase
    s_phase = complex(p_mw, q_mvar) * 1e6 / 3.0        # VA/phase

    v2 = complex(v1, 0.0)
    for _ in range(max_iter):
        current = (s_phase / v2).conjugate()           # A, consumption positive
        v2_new = v1 - z * current
        if abs(v2_new - v2) < tol:
            v2 = v2_new
            break
        v2 = v2_new
    else:
        raise RuntimeError("The reference solver did not converge")

    current = (s_phase / v2).conjugate()
    losses_p = 3.0 * abs(current) ** 2 * r_ohm / 1e6      # MW
    losses_q = 3.0 * abs(current) ** 2 * x_ohm / 1e6      # Mvar

    return {
        "u2_pu": abs(v2) / (u_nom_kv * 1e3 / 3 ** 0.5),
        "u2_kv_ll": abs(v2) * 3 ** 0.5 / 1e3,
        "angle2_deg": cmath.phase(v2) * 180.0 / cmath.pi,
        "current_a": abs(current),
        "losses_p_mw": losses_p,
        "losses_q_mvar": losses_q,
        "p_slack_mw": p_mw + losses_p,
        "q_slack_mvar": q_mvar + losses_q,
    }


def ik_two_bus(u_nom_kv: float, s_k_grid_mva: float, rx_grid: float,
               r_line_ohm: float, x_line_ohm: float, c: float = 1.1) -> dict:
    """Initial three-phase short-circuit current Ik'' (IEC 60909) at the two
    buses of a radial fed by an external grid.

    External grid: Z_Q = c * Un^2 / Sk''_Q, with R_Q/X_Q = `rx_grid`.
    Ik'' = c * Un / (sqrt(3) * |Z|), with Z = Z_Q (bus 1) or Z_Q + Z_line
    (bus 2). Sk'' = sqrt(3) * Un * Ik''. Without load or capacitances (IEC
    60909 neglects them).
    """
    z_q = c * u_nom_kv ** 2 / s_k_grid_mva                # ohm
    x_q = z_q / (1.0 + rx_grid ** 2) ** 0.5
    zq = complex(rx_grid * x_q, x_q)
    z2 = zq + complex(r_line_ohm, x_line_ohm)
    ik1 = c * u_nom_kv / (3 ** 0.5 * abs(zq))             # kA
    ik2 = c * u_nom_kv / (3 ** 0.5 * abs(z2))
    return {"ikss1_ka": ik1, "ikss2_ka": ik2,
            "skss1_mva": 3 ** 0.5 * u_nom_kv * ik1,
            "skss2_mva": 3 ** 0.5 * u_nom_kv * ik2,
            "rx2": z2.real / z2.imag}
