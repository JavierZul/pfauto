"""Short-circuit currents per bus against the breaking capacity.

After `calculations.short_circuit.run_short_circuit`, `short_circuit_table`
reads Ik'', Sk'', ip and Ib of each energised bus and compares Ik'' with the
assumed breaking capacity of its level (`config.ShortCircuit`). States: OK,
OVER_BREAKING (Ik'' > breaking capacity), NO_RATING (level without a
configured breaking capacity).

TO BE VERIFIED: the names in `ATTRS` (usual PF candidates);
`pfauto explore-commands` checks them on the two-bus case.
"""

from __future__ import annotations

import pandas as pd

from pfauto.attributes import attribute, get
from pfauto.config import ShortCircuit

OK = "OK"
OVER_BREAKING = "OVER_BREAKING"
NO_RATING = "NO_RATING"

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


def short_circuit_table(app, sc: ShortCircuit | None = None) -> pd.DataFrame:
    """One row per in-service bus with a result, from highest to lowest
    Ik''/breaking capacity."""
    sc = sc or ShortCircuit()
    rows = []
    for b in app.GetCalcRelevantObjects("*.ElmTerm"):
        if get(b, "outserv", 0):
            continue
        ik = get(b, ATTRS["Ikss_kA"])
        if ik is None:            # bus without a result (disconnected)
            continue
        kv = get(b, "uknom")
        breaking = sc.breaking_capacity(kv)
        row = {"bus": b.loc_name, "kV": kv,
               "Ikss_kA": round(float(attribute(b, ATTRS["Ikss_kA"])), 3)}
        for col in ("Skss_MVA", "ip_kA", "Ib_kA"):
            v = get(b, ATTRS[col])
            row[col] = None if v is None else round(float(v), 3)
        row.update(breaking_kA=breaking, margin_pct=margin_pct(row["Ikss_kA"], breaking),
                   status=status(row["Ikss_kA"], breaking))
        rows.append(row)
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return df
    return df.sort_values("margin_pct", na_position="last", ignore_index=True)
