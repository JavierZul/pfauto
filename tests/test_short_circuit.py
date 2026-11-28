"""Short-circuit tests (no PowerFactory)."""

import pandas as pd
import pytest

from pfauto.analysis import short_circuit as sc
from pfauto.calculations.short_circuit import IEC_MAX_OPTIONS, run_short_circuit
from pfauto.config import ShortCircuit, short_circuit
from fake_pf import App, Obj


def test_breaking_capacity_by_level():
    cfg = ShortCircuit()
    assert cfg.breaking_capacity(132.0) == 31.5 and cfg.breaking_capacity(400) == 50.0
    assert cfg.breaking_capacity(138.0) == 31.5          # within 10 %
    assert cfg.breaking_capacity(66.0) is None and cfg.breaking_capacity(None) is None
    cfg = short_circuit({"short_circuit": {"breaking_capacity_ka": {"132": 40}}})
    assert cfg.breaking_capacity(132) == 40.0 and cfg.breaking_capacity(400) is None


def test_table_states_and_order():
    buses = [
        Obj("132 A", "ElmTerm", uknom=132.0, outserv=0,
            **{"m:Ikss": 20.0, "m:Skss": 4573.0, "m:ip": 50.0, "m:Ib": 19.0}),
        Obj("132 B", "ElmTerm", uknom=132.0, outserv=0, **{"m:Ikss": 33.0}),
        Obj("66 C", "ElmTerm", uknom=66.0, outserv=0, **{"m:Ikss": 5.0}),
        Obj("132 D", "ElmTerm", uknom=132.0, outserv=0),            # no result
        Obj("132 E", "ElmTerm", uknom=132.0, outserv=1, **{"m:Ikss": 99.0}),
    ]
    t = sc.short_circuit_table(App(ElmTerm=buses))
    assert t["bus"].tolist() == ["132 B", "132 A", "66 C"]
    assert t["status"].tolist() == ["OVER_BREAKING", "OK", "NO_RATING"]
    assert t.iloc[0]["margin_pct"] == pytest.approx(-4.8)
    assert t.iloc[1]["Ib_kA"] == 19.0 and pd.isna(t.iloc[0]["ip_kA"])


def test_run_restores_options_and_fails_with_code():
    shc = Obj("shc", "ComShc", iopt_cur=0)
    shc.Execute = lambda: 0
    app = App()
    app.GetFromStudyCase = lambda cls: shc
    run_short_circuit(app, {"iopt_cur": 1})
    assert shc.GetAttribute("iopt_cur") == 0
    shc.Execute = lambda: 1
    with pytest.raises(RuntimeError, match="code 1"):
        run_short_circuit(app, {"iopt_cur": 1})
    assert shc.GetAttribute("iopt_cur") == 0


def test_default_options_iec_max_and_restored():
    """Without options: IEC 60909 (iopt_mde = 1, not the VDE 0102 of a new
    study case), three-phase, maximum currents, every bus; then restored."""
    assert IEC_MAX_OPTIONS == {"iopt_mde": 1, "iopt_shc": "3psc", "iopt_cur": 0,
                               "iopt_allbus": 1}
    shc = Obj("shc", "ComShc", iopt_mde=0, iopt_shc="spgf", iopt_cur=1, iopt_allbus=0)
    seen = {}

    def execute():
        seen.update({a: shc.GetAttribute(a) for a in IEC_MAX_OPTIONS})
        return 0
    shc.Execute = execute
    app = App()
    app.GetFromStudyCase = lambda cls: shc
    run_short_circuit(app)
    assert seen == IEC_MAX_OPTIONS
    assert [shc.GetAttribute(a) for a in IEC_MAX_OPTIONS] == [0, "spgf", 1, 0]
