"""Tests of pfauto.export.report (no PowerFactory)."""

import pandas as pd

from pfauto.analysis.limits import LoadFlowResult, read_lf_results
from pfauto.analysis.n1 import N1Result
from pfauto.config import Limits
from pfauto.export import report
from pfauto.export import tables as tb
from fake_pf import App, Obj, cub


def grid(u2=1.0, line_loading=50.0):
    b1 = Obj("B1", "ElmTerm", uknom=132.0, ciEnergized=1, **{"m:u": 1.0})
    b2 = Obj("B2", "ElmTerm", uknom=132.0, ciEnergized=1, **{"m:u": u2})
    typ = Obj("TypG", "TypSym", sgn=500.0, cosn=0.9, ugn=20.0)
    gen = Obj("Gen Coal South", "ElmSym", typ_id=typ, bus1=cub(b1), outserv=0,
              av_mode="constv", usetp=1.0, **{"m:P:bus1": 300.0, "m:Q:bus1": 100.0})
    lne = Obj("L12", "ElmLne", bus1=cub(b1), bus2=cub(b2), outserv=0,
              **{"c:loading": line_loading})
    xnet = Obj("XN", "ElmXnet", bus1=cub(b1), outserv=0, usetp=1.0,
               **{"m:P:bus1": -95.0, "m:Q:bus1": 10.0})
    loads = [Obj("LoadResA", "ElmLod", bus1=cub(b2), outserv=0, plini=200.0, qlini=40.0)]
    return App(ElmTerm=[b1, b2], ElmSym=[gen], ElmLne=[lne], ElmXnet=[xnet], ElmLod=loads)


def data(name, app, **kw):
    lf = read_lf_results(app, Limits(loading_max_pct=80.0))
    return report.ScenarioData(name, lf, dispatch=tb.dispatch_table(app, name),
                               loads=tb.loads_table(app, name), **kw)


def test_summary_states_and_losses():
    good = data("Low", grid())
    bad = data("High", grid(u2=0.93, line_loading=85.0), demand_issues=["x"])
    broken = report.ScenarioData("Mid", None, error="The load flow did not converge")
    sheets = report.sheets([good, bad, broken])
    s = sheets["Summary"].set_index("scenario")
    assert s.loc["Low", "status"] == "OK" and s.loc["Low", "violations"] == 0
    assert s.loc["Low", "losses_MW"] == 5.0             # 300 - 95 - 200
    assert s.loc["High", "status"] == "VIOLATIONS" and s.loc["High", "violations"] == 2
    assert s.loc["High", "demand_check"] == "1 issue(s)"
    assert s.loc["Mid", "status"] == "NOT_CONVERGED"
    v = sheets["Violations"]
    assert set(v["scenario"]) == {"High"}
    assert set(v["status"]) == {"LOW", "OVERLOAD"}
    assert list(sheets["Buses"].columns)[0] == "scenario"
    assert "N-1" not in sheets


def test_n1_in_summary():
    n1 = N1Result(
        summary=pd.DataFrame({"contingency": ["a", "b"], "secure": [True, False],
                              "max_loading_pct": [70.0, 101.0]}),
        detail=pd.DataFrame({"contingency": ["b"], "element": ["L12"], "type": ["line"],
                             "value": [101.0], "unit": ["%"], "status": ["OVERLOAD"]}))
    sheets = report.sheets([data("High", grid(), n1=n1)])
    s = sheets["Summary"].iloc[0]
    assert (s["n1_contingencies"], s["n1_secure"], s["n1_max_loading_pct"]) == (2, 1, 101.0)
    assert len(sheets["N-1 violations"]) == 1


def test_write_html_and_excel(tmp_path):
    sheets = report.sheets([data("Low", grid()), data("High", grid(u2=0.93))])
    html = report.write_html(sheets, tmp_path / "r.html", "Report <test>").read_text("utf-8")
    assert "Report &lt;test&gt;" in html
    assert 'class="bad">VIOLATIONS' in html and 'class="good">OK' in html
    report.write_excel(sheets, tmp_path / "r.xlsx")
    assert set(pd.ExcelFile(tmp_path / "r.xlsx").sheet_names) >= {"Summary", "Violations"}


def test_empty_result():
    lf = LoadFlowResult(buses=pd.DataFrame(columns=["bus", "kV", "u_pu", "status"]),
                        branches=pd.DataFrame(columns=["element", "type", "from_bus", "to_bus",
                                                       "loading_pct", "status"]))
    sheets = report.sheets([report.ScenarioData("X", lf)])
    assert sheets["Summary"].iloc[0]["status"] == "OK"
    assert sheets["Violations"].empty
