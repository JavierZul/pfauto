"""Short-circuit currents per bus against the breaking capacity.

After `calculations.short_circuit.run_short_circuit`, `short_circuit_table`
reads Ik'', Sk'', ip and Ib of each energised bus and compares Ik'' with the
assumed breaking capacity of its level (`config.ShortCircuit`). States: OK,
OVER_BREAKING (Ik'' > breaking capacity), NO_RATING (level without a
configured breaking capacity), NOT_CHECKED (minimum currents: they are
not compared with the breaking capacity; they are for protection settings).

Unbalanced faults (verified in PF 2026 SP3, docs/verified_attributes.md):
PF faults phase A for single-phase faults and phases B and C for two-phase
ones, and the attributes without a suffix are phase A. So for `2ph` and
`2ph-g` the faulted phase with the larger current (`m:Ikss:B`/`:C`, same
for ip and Ib) is read. PF gives Sk'' of unbalanced faults per phase
(Un·Ik''/√3); the table always shows √3·Un·Ik'', like the three-phase one.
"""

from __future__ import annotations

import math

import pandas as pd

from pfauto.attributes import attribute, get
from pfauto.config import ShortCircuit

OK = "OK"
OVER_BREAKING = "OVER_BREAKING"
NO_RATING = "NO_RATING"
NOT_CHECKED = "NOT_CHECKED"

# Faulted phases whose attributes are read, per fault type ("" = no suffix)
FAULTED_PHASES = {"3ph": ("",), "1ph": ("",), "2ph": (":B", ":C"), "2ph-g": (":B", ":C")}

# Column -> ElmTerm attribute after the ComShc
ATTRS = {"Ikss_kA": "m:Ikss", "Skss_MVA": "m:Skss", "ip_kA": "m:ip", "Ib_kA": "m:Ib"}
COLUMNS = ["bus", "kV", "Ikss_kA", "Skss_MVA", "ip_kA", "Ib_kA", "breaking_kA",
           "margin_pct", "status"]


def status(ikss_ka: float, breaking_ka: float | None) -> str:
    if breaking_ka is None:
        return NO_RATING
    return OVER_BREAKING if ikss_ka > breaking_ka else OK


def margin_pct(ikss_ka: float, breaking_ka: float | None) -> float | None:
    """(breaking - Ik'') / breaking in %; negative if exceeded."""
    if breaking_ka is None or not breaking_ka:
        return None
    return round(100.0 * (breaking_ka - ikss_ka) / breaking_ka, 1)


def _read(b, attr: str, phases) -> float | None:
    """Largest value of `attr` over the faulted phases (None if missing)."""
    values = [get(b, attr + ph) for ph in phases]
    values = [float(v) for v in values if v is not None]
    return max(values) if values else None


def short_circuit_table(app, sc: ShortCircuit | None = None, fault: str = "3ph",
                        currents: str = "max") -> pd.DataFrame:
    """One row per in-service bus with a result, from highest to lowest
    Ik''/breaking capacity. `fault` and `currents` must be those of the
    short circuit just run (calculations.short_circuit.shc_options)."""
    if fault not in FAULTED_PHASES:
        raise ValueError(f"Unknown fault type {fault!r}")
    sc = sc or ShortCircuit()
    phases = FAULTED_PHASES[fault]
    rows = []
    for b in app.GetCalcRelevantObjects("*.ElmTerm"):
        if get(b, "outserv", 0):
            continue
        if get(b, ATTRS["Ikss_kA"] + phases[0]) is None:   # bus without a result
            continue
        if phases == ("",):
            ik = float(attribute(b, ATTRS["Ikss_kA"]))     # strict: a result must exist
        else:
            ik = _read(b, ATTRS["Ikss_kA"], phases)
        kv = get(b, "uknom")
        row = {"bus": b.loc_name, "kV": kv, "Ikss_kA": round(ik, 3)}
        for col in ("ip_kA", "Ib_kA"):
            v = _read(b, ATTRS[col], phases)
            row[col] = None if v is None else round(v, 3)
        if fault == "3ph":
            v = get(b, ATTRS["Skss_MVA"])
            row["Skss_MVA"] = None if v is None else round(float(v), 3)
        else:
            row["Skss_MVA"] = None if kv is None else round(math.sqrt(3) * kv * ik, 3)
        if currents == "max":
            breaking = sc.breaking_capacity(kv)
            row.update(breaking_kA=breaking, margin_pct=margin_pct(row["Ikss_kA"], breaking),
                       status=status(row["Ikss_kA"], breaking))
        else:
            row.update(breaking_kA=None, margin_pct=None, status=NOT_CHECKED)
        rows.append(row)
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return df
    if currents == "min":
        return df.sort_values("Ikss_kA", ignore_index=True)
    return df.sort_values("margin_pct", na_position="last", ignore_index=True)
