"""Log of changes made to a PowerFactory model.

`Changes.set` writes an attribute only if it changes and keeps the old
value, so that the change can be undone. Without `apply` it only records
what would be done.
"""

from __future__ import annotations

import math

import pandas as pd

from pfauto.attributes import get

COLUMNS = ["scope", "class", "object", "attribute", "old", "new"]


class Changes:
    def __init__(self, apply: bool):
        self.apply = apply
        self.rows = []

    def set(self, scope, obj, attr, new):
        old = get(obj, attr)
        # PF stores many reals in single precision (0.436 -> 0.43599999)
        # and a zero pgini as 1e-10
        if old == new or (isinstance(old, (int, float)) and isinstance(new, float)
                          and math.isclose(old, new, rel_tol=1e-6, abs_tol=1e-6)):
            return
        self.rows.append({"scope": scope, "class": obj.GetClassName(),
                          "object": obj.loc_name, "attribute": attr,
                          "old": old, "new": new})
        if self.apply:
            obj.SetAttribute(attr, new)

    def table(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=COLUMNS)
