"""Tests of pfauto.analysis.n1 with a fake PowerFactory grid.

Grid: X (external grid) --L1-- A --L2/L2b-- B (load 100 MW)
                               A --L3------ C (load 50 MW, radial)
                               A --L4------ E (empty, radial)
                               A --T1------ G20 (generator GEN, 200 MW)

The fake "runner" applies on top of the base case the results PF would give
for each contingency; the fake load flow restores the base case.
"""

import copy

import pytest

from pfauto.analysis.limits import LOW, OVERLOAD
from pfauto.analysis.n1 import (GENERATOR_DISCONNECTED, ISLANDED_LOAD,
                                NOT_CONVERGED, analyze_n1)
from pfauto.calculations.contingencies import isolated_generators, run_contingency
from pfauto.config import Limits
from fake_pf import App, Obj, cub


def bus(name, kv, u=1.0):
    return Obj(name, "ElmTerm", **{"m:u": u, "uknom": kv, "outserv": 0,
                                   "ciEnergized": 1, "b:ipat": 1})


def branch(name, cls, a, b, loading):
    sides = ("bus1", "bus2") if cls == "ElmLne" else ("bushv", "buslv")
    return Obj(name, cls, **{"c:loading": loading, sides[0]: cub(a),
                             sides[1]: cub(b), "outserv": 0})


class FakeGrid(App):
    def __init__(self):
        self.b = {n: bus(n, kv) for n, kv in
                  (("X", 400), ("A", 132), ("B", 132), ("C", 132), ("E", 132), ("G20", 20))}
        b = self.b
        self.branches = {
            "L1": branch("L1", "ElmLne", b["X"], b["A"], 50.0),
            "L2": branch("L2", "ElmLne", b["A"], b["B"], 50.0),
            "L2b": branch("L2b", "ElmLne", b["A"], b["B"], 50.0),
            "L3": branch("L3", "ElmLne", b["A"], b["C"], 30.0),
            "L4": branch("L4", "ElmLne", b["A"], b["E"], 1.0),
            "T1": branch("T1", "ElmTr2", b["A"], b["G20"], 60.0),
        }
        self.gen = Obj("GEN", "ElmSym", **{"bus1": cub(b["G20"]), "m:P:bus1": 200.0,
                                           "m:Q:bus1": 20.0, "outserv": 0})
        self.loads = [Obj("LB", "ElmLod", **{"bus1": cub(b["B"]), "m:P:bus1": 100.0, "outserv": 0}),
                      Obj("LC", "ElmLod", **{"bus1": cub(b["C"]), "m:P:bus1": 50.0, "outserv": 0})]
        self.xnet = Obj("XN", "ElmXnet", **{"bus1": cub(b["X"]), "m:P:bus1": -50.0,
                                            "m:Q:bus1": 10.0, "outserv": 0})
        super().__init__(ElmTerm=list(b.values()),
                         ElmLne=[r for r in self.branches.values() if r._cls == "ElmLne"],
                         ElmTr2=[self.branches["T1"]], ElmSym=[self.gen],
                         ElmLod=self.loads, ElmXnet=[self.xnet])
        everything = [o for objs in self._objs.values() for o in objs]
        self._base = {id(o): copy.copy(o._attrs) for o in everything}
        self._everything = everything
        self.base_flows = 0
        self.ldf.Execute = self._base_flow

    def _base_flow(self):
        self.base_flows += 1
        for o in self._everything:
            o._attrs = copy.copy(self._base[id(o)])
        return 0

    def apply(self, changes):
        """changes: {object: {attribute: value}}; value None = no result."""
        self._base_flow()
        self.base_flows -= 1
        for obj, attrs in changes.items():
            for a, v in attrs.items():
                if v is None:
                    obj._attrs.pop(a, None)
                else:
                    obj._attrs[a] = v


class FakeRunner:
    def __init__(self, grid, effects, not_converging=()):
        self.grid, self.effects, self.not_converging = grid, effects, set(not_converging)
        self.equivalents = []
        self.cleaned = False

    def contingency(self, cnt):
        if cnt.loc_name in self.not_converging:
            raise RuntimeError("does not converge")
        self.grid.apply(self.effects.get(cnt.loc_name, {}))

    def elements(self, elms):
        key = tuple(sorted(e.loc_name for e in elms))
        self.equivalents.append(key)
        self.grid.apply(self.effects[key])

    def cleanup(self):
        self.cleaned = True


def cnt(name, element):
    return Obj(name, "ComOutage", Elms=[element])


@pytest.fixture
def case():
    grid = FakeGrid()
    b, r = grid.b, grid.branches
    effects = {
        # parallel loaded to 90 %: valid in N-1 (<= 100 %), not in the base case
        "L2": {r["L2"]: {"c:loading": None}, r["L2b"]: {"c:loading": 90.0}},
        # the other parallel exceeds 100 % and B (132 kV) drops below 0.90
        "L2b": {r["L2b"]: {"c:loading": None}, r["L2"]: {"c:loading": 105.0},
                b["B"]: {"m:u": 0.89}},
        # C is left without voltage: island with load
        "L3": {r["L3"]: {"c:loading": None},
               b["C"]: {"ciEnergized": 0, "m:u": 0.0, "b:ipat": 2}},
        # E is left without voltage, but it is empty
        "L4": {r["L4"]: {"c:loading": None},
               b["E"]: {"ciEnergized": 0, "m:u": 0.0, "b:ipat": 2}},
        # step-up: PF leaves G20 energised in another island and does not share the loss
        "T1": {r["T1"]: {"c:loading": None}, b["G20"]: {"b:ipat": 2, "m:u": 1.04}},
        # equivalent: step-up + generator tripped
        ("GEN", "T1"): {r["T1"]: {"c:loading": None},
                        b["G20"]: {"b:ipat": 2, "m:u": 0.0},
                        grid.gen: {"m:P:bus1": None, "m:Q:bus1": None},
                        grid.xnet: {"m:P:bus1": 150.0}},
        "GEN": {grid.gen: {"m:P:bus1": None, "m:Q:bus1": None},
                grid.xnet: {"m:P:bus1": 150.0}},
    }
    conts = [cnt("L2", r["L2"]), cnt("L2b", r["L2b"]), cnt("L3", r["L3"]),
             cnt("L4", r["L4"]), cnt("T1", r["T1"]), cnt("GEN", grid.gen),
             cnt("LX", r["L1"])]
    runner = FakeRunner(grid, effects, not_converging={"LX"})
    res = analyze_n1(grid, Limits(), conts, runner=runner)
    return grid, runner, res


def row(res, name):
    return res.summary.set_index("contingency").loc[name]


def test_loading_between_80_and_100_is_secure_in_n1(case):
    _, _, res = case
    f = row(res, "L2")
    assert f["secure"] and f["max_loading_pct"] == 90.0
    assert f["max_loading_element"] == "L2b"
    assert (f["element"], f["type"]) == ("L2", "line")


def test_overload_and_undervoltage(case):
    _, _, res = case
    assert not row(res, "L2b")["secure"]
    d = res.detail[res.detail["contingency"] == "L2b"]
    assert set(zip(d["element"], d["status"])) == {("L2", OVERLOAD), ("B", LOW)}


def test_island_with_load_is_a_violation(case):
    _, _, res = case
    f = row(res, "L3")
    assert not f["secure"]
    assert (f["islanding"], f["islanded_buses"], f["lost_load_MW"]) == (ISLANDED_LOAD, "C", 50.0)
    d = res.detail[res.detail["contingency"] == "L3"]
    assert list(d["status"]) == [ISLANDED_LOAD]


def test_empty_island_is_ignored(case):
    _, _, res = case
    f = row(res, "L4")
    assert f["secure"] and f["islanding"] == "" and f["islanded_buses"] == "E"


def test_step_up_outage_is_judged_as_losing_the_generator(case):
    _, runner, res = case
    f = row(res, "T1")
    assert f["secure"]
    assert f["islanding"] == GENERATOR_DISCONNECTED
    assert f["lost_generation_MW"] == 200.0
    assert f["interconnection_MW"] == 150.0        # result of the equivalent
    assert runner.equivalents == [("GEN", "T1")]


def test_generator_outage(case):
    _, _, res = case
    f = row(res, "GEN")
    assert f["secure"] and f["type"] == "generator"
    assert (f["lost_generation_MW"], f["interconnection_MW"]) == (200.0, 150.0)


def test_non_convergence(case):
    _, _, res = case
    f = row(res, "LX")
    assert not f["converged"] and not f["secure"]
    d = res.detail[res.detail["contingency"] == "LX"]
    assert list(d["status"]) == [NOT_CONVERGED]


def test_insecure_sorted_by_severity(case):
    _, _, res = case
    assert not res.secure
    assert list(res.insecure["contingency"]) == ["L3", "LX", "L2b"]


def test_base_case_recomputed_and_auxiliary_deleted(case):
    grid, runner, _ = case
    assert runner.cleaned
    assert grid.base_flows == 2                       # at the start and at the end
    assert grid.b["C"].GetAttribute("ciEnergized") == 1
    assert grid.branches["L2"].GetAttribute("c:loading") == 50.0


def test_secure_grid():
    grid = FakeGrid()
    r = grid.branches
    runner = FakeRunner(grid, {"L2": {r["L2"]: {"c:loading": None},
                                      r["L2b"]: {"c:loading": 70.0}}})
    res = analyze_n1(grid, Limits(), [cnt("L2", r["L2"])], runner=runner)
    assert res.secure and res.insecure.empty and res.detail.empty


def test_low_cos_phi_does_not_count_in_n1():
    grid = FakeGrid()
    r = grid.branches
    # GEN at its maximum Q: cos phi = 200 / hypot(200, 150) = 0.8
    runner = FakeRunner(grid, {"L2": {r["L2"]: {"c:loading": None},
                                      grid.gen: {"m:Q:bus1": 150.0}}})
    res = analyze_n1(grid, Limits(), [cnt("L2", r["L2"])], runner=runner)
    assert res.secure and res.detail.empty


@pytest.mark.parametrize("bus_name, u, bad", [
    ("B", 0.92, False),     # 132 kV: N-1 allows 0.90-1.10
    ("B", 1.08, False),
    ("B", 0.899, True),
    ("X", 0.92, False),     # 400 kV: 0.90-1.05
    ("X", 1.06, True),
])
def test_n1_voltage_bands_by_level(bus_name, u, bad):
    grid = FakeGrid()
    r = grid.branches
    runner = FakeRunner(grid, {"L2": {r["L2"]: {"c:loading": None}, grid.b[bus_name]: {"m:u": u}}})
    res = analyze_n1(grid, Limits(), [cnt("L2", r["L2"])], runner=runner)
    assert res.secure is not bad


def test_isolated_generators_only_single_step_up():
    grid = FakeGrid()
    # T1 is the only path of G20: its outage leaves GEN alone
    assert [g.loc_name for g in isolated_generators(grid, grid.branches["T1"])] == ["GEN"]
    # with a second step-up in service it is no longer isolated
    t1b = branch("T1b", "ElmTr2", grid.b["A"], grid.b["G20"], 60.0)
    grid._objs["ElmTr2"].append(t1b)
    assert isolated_generators(grid, grid.branches["T1"]) == []
    # a second step-up out of service does not count
    t1b._attrs["outserv"] = 1
    assert [g.loc_name for g in isolated_generators(grid, grid.branches["T1"])] == ["GEN"]


def test_step_up_contingency_that_already_includes_the_generator():
    """With the generator already in the contingency (prepare_contingencies),
    nothing is recomputed and it is flagged GENERATOR_DISCONNECTED."""
    grid = FakeGrid()
    r = grid.branches
    effect = {r["T1"]: {"c:loading": None}, grid.b["G20"]: {"b:ipat": 2, "m:u": 0.0},
              grid.gen: {"m:P:bus1": None, "m:Q:bus1": None}, grid.xnet: {"m:P:bus1": 150.0}}
    runner = FakeRunner(grid, {"T1": effect})
    c = Obj("T1", "ComOutage", Elms=[r["T1"], grid.gen])
    res = analyze_n1(grid, Limits(), [c], runner=runner)
    f = res.summary.iloc[0]
    assert f["secure"] and f["islanding"] == GENERATOR_DISCONNECTED
    assert f["lost_generation_MW"] == 200.0 and f["interconnection_MW"] == 150.0
    assert runner.equivalents == []


@pytest.mark.parametrize("code, valid, converges", [
    (0, 1, True),
    (0, 0, False),   # PF 2026 SP3: Execute() = 0 even if the LF does not converge
    (1, 1, False),
])
def test_run_contingency_checks_is_ldf_valid(code, valid, converges):
    app = App()
    app.IsLdfValid = lambda: valid
    c = Obj("L1", "ComOutage")
    c.Execute = lambda: code
    if converges:
        run_contingency(app, c)
    else:
        with pytest.raises(RuntimeError, match="did not converge"):
            run_contingency(app, c)
