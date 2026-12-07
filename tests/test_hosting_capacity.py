"""Tests of pfauto.analysis.hosting_capacity (no PowerFactory)."""

from contextlib import contextmanager
from types import SimpleNamespace

import pandas as pd
import pytest

from pfauto import config
from pfauto.analysis import hosting_capacity as hc
from fake_pf import App, Obj

VCOLS = ["element", "type", "value", "unit", "status"]


def threshold(limit_mw, text="OVERLOAD L1"):
    """check(P): OK up to limit_mw; records the levels tried."""
    tried = []

    def check(p):
        tried.append(p)
        return hc.Check(True) if p <= limit_mw else hc.Check(False, [text])
    check.tried = tried
    return check


def test_search_finds_limit_within_step():
    res = hc.search_capacity(threshold(123.0), max_mw=500, step_mw=5)
    assert res.status == hc.OK
    assert 118.0 <= res.hc_mw <= 123.0
    assert res.limited_by == "OVERLOAD L1"


def test_search_result_is_never_above_the_limit():
    for limit in (1.0, 49.9, 50.0, 50.1, 333.3, 499.0):
        res = hc.search_capacity(threshold(limit), max_mw=500, step_mw=1)
        assert limit - 1.0 <= res.hc_mw <= limit


def test_search_above_max():
    check = threshold(1e9)
    res = hc.search_capacity(check, max_mw=200, step_mw=5, coarse_steps=4)
    assert (res.status, res.hc_mw, res.limited_by) == (hc.ABOVE_MAX, 200, "")
    assert check.tried == [50, 100, 150, 200]


def test_search_none_fits():
    res = hc.search_capacity(threshold(0.5), max_mw=100, step_mw=1)
    assert res.status == hc.NONE_FITS
    assert res.hc_mw == 0.0


def test_search_number_of_evaluations_is_small():
    check = threshold(277.0)
    res = hc.search_capacity(check, max_mw=1000, step_mw=1, coarse_steps=10)
    assert res.evaluations == len(check.tried) <= 10 + 7


def test_search_rejects_bad_step():
    with pytest.raises(ValueError):
        hc.search_capacity(threshold(10), max_mw=100, step_mw=0)


def violations(rows):
    return pd.DataFrame(rows, columns=VCOLS)


def test_new_violations_ignore_existing_and_probe():
    base = hc.violation_keys(violations([("Bus A", "bus", 0.94, "pu", "LOW")]))
    now = violations([
        ("Bus A", "bus", 0.93, "pu", "LOW"),              # existed: ignored
        ("Bus B", "bus", 1.06, "pu", "HIGH"),             # new
        ("L1", "line", 104.2, "%", "OVERLOAD"),           # new, more severe
        (hc.PROBE_NAME, "generator", 0.5, "cos_phi", "LOW_PF"),  # the probe: ignored
    ])
    assert hc.new_violations(now, base) == ["OVERLOAD L1 104.2 %", "HIGH Bus B 1.06 pu"]


def test_new_violations_empty():
    assert hc.new_violations(violations([]), set()) == []
    assert hc.violation_keys(violations([])) == set()


def test_candidate_buses():
    terms = [Obj("400 A", "ElmTerm", uknom=400.0, outserv=0, iUsage=0),
             Obj("132 B", "ElmTerm", uknom=132.0, outserv=0, iUsage=0),
             Obj("132 C", "ElmTerm", uknom=132.0, outserv=1, iUsage=0),
             Obj("J1", "ElmTerm", uknom=132.0, outserv=0, iUsage=1)]
    app = App(ElmTerm=terms)
    assert [t.loc_name for t in hc.candidate_buses(app)] == ["400 A", "132 B"]
    assert [t.loc_name for t in hc.candidate_buses(app, kv_levels=[132])] == ["132 B"]
    assert [t.loc_name for t in hc.candidate_buses(app, ["132 C"])] == ["132 C"]
    with pytest.raises(KeyError):
        hc.candidate_buses(app, ["missing"])


def test_config_defaults_and_values():
    assert config.hosting_capacity({}) == config.HostingCapacity()
    s = config.hosting_capacity({"hosting_capacity": {"max_mw": 300, "kv_levels": [132]}})
    assert (s.max_mw, s.step_mw, s.kv_levels) == (300, 5.0, [132.0])


def test_hosting_capacity_end_to_end(monkeypatch):
    """Fake grid: bus X takes 80 MW before L1 overloads; bus Y 230 MW before
    Bus Y rises above 1.05 pu; Bus Z already has an undervoltage that does
    not count; bus D is de-energised."""
    limits = {"X": (80.0, ("L1", "line", 101.0, "%", "OVERLOAD")),
              "Y": (230.0, ("Bus Y", "bus", 1.051, "pu", "HIGH"))}
    state = SimpleNamespace(bus=None, probe=None)
    base_row = ("Bus Z", "bus", 0.94, "pu", "LOW")

    def fake_lf(app, lim):
        rows = [base_row]
        if state.probe is not None:
            limit, row = limits.get(state.bus, (1e9, None))
            if state.probe.pgini > limit:
                rows.append(row)
        return SimpleNamespace(violations=violations(rows), deenergized=["D"])

    @contextmanager
    def fake_probe(app, bus, s_mva):
        state.bus, state.probe = bus.loc_name, SimpleNamespace(pgini=0.0)
        yield state.probe
        state.bus, state.probe = None, None

    monkeypatch.setattr(hc, "analyze_load_flow", fake_lf)
    monkeypatch.setattr(hc, "probe_generator", fake_probe)
    buses = [Obj(n, "ElmTerm", uknom=132.0) for n in ("X", "Y", "W", "D")]
    res = hc.hosting_capacity(App(), buses=buses, max_mw=400, step_mw=2, progress=None)

    t = res.table.set_index("bus")
    assert 78 <= t.loc["X", "hc_mw"] <= 80 and t.loc["X", "status"] == hc.OK
    assert t.loc["X", "limited_by"] == "OVERLOAD L1 101 %"
    assert 228 <= t.loc["Y", "hc_mw"] <= 230
    assert t.loc["Y", "limited_by"] == "HIGH Bus Y 1.051 pu"
    assert (t.loc["W", "hc_mw"], t.loc["W", "status"]) == (400, hc.ABOVE_MAX)
    assert t.loc["D", "status"] == hc.SKIPPED
    assert not res.clean_start and res.base_violations == ["LOW Bus Z 0.94 pu"]
    assert list(res.table.columns) == hc.COLUMNS
    assert state.probe is None                      # the probe was removed


def test_probe_generator_is_deleted_even_on_error(monkeypatch):
    deleted = []
    monkeypatch.setattr("pfauto.project.delete_for_good",
                        lambda app, obj: deleted.append(obj.loc_name) or 0)

    class Holder(Obj):
        def CreateObject(self, cls, name):
            return Obj(name, cls)

    grid = Holder("Grid", "ElmNet")
    bus = Holder("X", "ElmTerm")
    bus.GetParent = lambda: grid
    with pytest.raises(ValueError):
        with hc.probe_generator(App(), bus, 100.0) as gen:
            assert (gen.pgini, gen.qgini, gen.av_mode) == (0.0, 0.0, "constq")
            assert gen.bus1.loc_name == f"Cub_{hc.PROBE_NAME}"
            raise ValueError
    assert deleted == [hc.PROBE_NAME, f"Cub_{hc.PROBE_NAME}"]


def test_hosting_capacity_n1(monkeypatch):
    """N allows 300 MW at X; N-1 only 120 MW (L2 overloads when L1 trips)."""
    probe = SimpleNamespace(pgini=0.0)

    @contextmanager
    def fake_probe(app, bus, s_mva):
        probe.pgini = 0.0
        yield probe

    def fake_lf(app, lim):
        rows = [("L1", "line", 101.0, "%", "OVERLOAD")] if probe.pgini > 300 else []
        return SimpleNamespace(violations=violations(rows), deenergized=[])

    def fake_n1(app, lim, cnts, base_n1):
        if probe.pgini > 120:
            return hc.Check(False, ["OVERLOAD L1 out: L2 104 %"])
        return hc.Check(True)

    monkeypatch.setattr(hc, "analyze_load_flow", fake_lf)
    monkeypatch.setattr(hc, "probe_generator", fake_probe)
    monkeypatch.setattr(hc, "n1_check", fake_n1)
    monkeypatch.setattr(hc, "n1_keys", lambda app, lim, cnts: set())
    monkeypatch.setattr("pfauto.calculations.contingencies.prepare_contingencies",
                        lambda app: ["L1 out"])
    res = hc.hosting_capacity(App(), buses=[Obj("X", "ElmTerm", uknom=132.0)],
                              max_mw=500, step_mw=2, n1=True, progress=None)
    row = res.table.iloc[0]
    assert 298 <= row["hc_mw"] <= 300 and row["status"] == hc.OK
    assert 118 <= row["hc_n1_mw"] <= 120 and row["status_n1"] == hc.OK
    assert row["limited_by_n1"] == "OVERLOAD L1 out: L2 104 %"
