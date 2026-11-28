"""Tests of pfauto.analysis.design with fake PowerFactory objects."""

import pandas as pd

from pfauto.analysis.design import (
    FAIL, OK, WARN, check_design, corridors, mislabelled_types)
from pfauto.config import Design, design
from fake_pf import App, Obj, cub


def bus(name, kv=132.0):
    return Obj(name, uknom=kv, outserv=0)


def line(name, b1, b2, km, typ, n=1):
    return Obj(name, bus1=cub(b1), bus2=cub(b2), dline=km, nlnum=n, outserv=0, typ_id=typ)


OHL = Obj("OHL Bluebird 132", cohl_=1)
CABLE = Obj("Land cable Cu 132", cohl_=0)


def grid(**changes):
    """Small grid that meets everything with reduced requirements."""
    a, b, c, g = bus("A"), bus("B"), bus("C"), bus("G20", 20.0)
    lines = [line("L1", a, b, 120, OHL), line("L1b", b, a, 120, OHL),   # double circuit
             line("L2", b, c, 90, CABLE)]
    gen = Obj("Gen", bus1=cub(g), outserv=0, ngnum=1, typ_id=Obj("TypSym", sgn=400.0))
    tr = Obj("TrG", bushv=cub(c), buslv=cub(g), outserv=0, ntnum=1,
             typ_id=Obj("TypTr2", strn=500.0))
    loads = [Obj("LoadResA", bus1=cub(a), outserv=0), Obj("LoadIndB", bus1=cub(b), outserv=0)]
    objs = dict(ElmTerm=[a, b, c, g], ElmLne=lines, ElmSym=[gen], ElmTr2=[tr],
                ElmLod=loads, ElmXnet=[Obj("XN", bus1=cub(a), outserv=0)])
    objs.update(changes)
    return App(**objs), dict(a=a, b=b, c=c, g=g)


SMALL_REQ = Design(max_buses=4, corridor_kv=132.0, min_corridor_km=200, min_cable_km=80,
                   min_line_km=15, min_step_up_ratio=1.2, min_residential_nodes=1,
                   min_industrial_nodes=1, separate_load_and_generation=True,
                   n_interconnections=1)


def status(res, requirement):
    return res.table.set_index("requirement").loc[requirement, "status"]


def test_grid_that_complies():
    app, _ = grid()
    res = check_design(app, SMALL_REQ)
    assert res.ok, res.table
    assert set(res.table["status"]) == {OK}


def test_double_circuit_counts_once():
    app, _ = grid()
    res = check_design(app, SMALL_REQ)
    row = res.table.set_index("requirement").loc["132 kV corridors (km)"]
    assert row["value"] == 210.0                       # 120 (once) + 90
    assert "OHL 120.0 km + cable 90.0 km" == row["detail"]


def test_corridors_group_regardless_of_direction():
    lines = pd.DataFrame([
        {"line": "L1", "from_bus": "A", "to_bus": "B", "kV": 132.0, "km": 50, "cable": False},
        {"line": "L2", "from_bus": "B", "to_bus": "A", "kV": 132.0, "km": 52, "cable": False}])
    c = corridors(lines)
    assert len(c) == 1 and c.iloc[0]["km"] == 52 and c.iloc[0]["lines"] == "L1, L2"


def test_small_step_up_transformer():
    app, b = grid()
    app._objs["ElmTr2"][0]._attrs["typ_id"] = Obj("TypTr2", strn=400.0)   # 100 %
    res = check_design(app, SMALL_REQ)
    assert status(res, "Step-up transformer S / generator S") == FAIL
    assert res.step_ups.iloc[0]["ratio"] == 1.0


def test_too_many_buses_and_too_few_km():
    app, _ = grid()
    res = check_design(app, Design(max_buses=3, corridor_kv=132.0, min_corridor_km=300,
                                   min_cable_km=100))
    assert status(res, "Buses") == FAIL
    assert status(res, "132 kV corridors (km)") == FAIL
    assert status(res, "Cable, all voltage levels (km)") == FAIL


def test_buses_right_at_the_limit_warn_in_the_detail():
    app, _ = grid()
    row = check_design(app, SMALL_REQ).table.set_index("requirement").loc["Buses"]
    assert row["status"] == OK and "at the limit" in row["detail"]


def test_short_line_is_a_warning_not_a_failure():
    app, b = grid()
    app._objs["ElmLne"].append(line("Lx", b["a"], b["c"], 0.0, CABLE))
    res = check_design(app, SMALL_REQ)
    assert status(res, "Lines shorter than node spacing") == WARN
    assert res.ok


def test_load_and_generation_on_the_same_bus():
    app, b = grid()
    app._objs["ElmLod"].append(Obj("LoadResG", bus1=cub(b["g"]), outserv=0))
    res = check_design(app, SMALL_REQ)
    assert status(res, "Buses with both load and generation") == FAIL


def test_too_few_load_nodes():
    app, _ = grid()
    res = check_design(app, Design(min_residential_nodes=8, min_industrial_nodes=4))
    assert status(res, "Residential load nodes") == FAIL      # 1 < 8
    assert status(res, "Industrial load nodes") == FAIL       # 1 < 4


def test_without_requirements_nothing_is_checked():
    app, b = grid()
    app._objs["ElmLod"].append(Obj("LoadResG", bus1=cub(b["g"]), outserv=0))
    res = check_design(app, Design())
    assert res.table.empty and res.ok
    assert len(res.corridors) == 2                           # the tables are still computed


def test_ohl_type_flagged_as_cable():
    app, b = grid()
    wrong = Obj("OHL Bluebird 132", cohl_=0)
    app._objs["ElmLne"].append(line("Lm", b["a"], b["c"], 20, wrong))
    res = check_design(app, SMALL_REQ)
    assert mislabelled_types(res.lines) == ["OHL Bluebird 132"]
    assert any("cohl_" in w for w in res.warnings)


def test_out_of_service_elements_do_not_count():
    app, b = grid()
    app._objs["ElmLod"].append(Obj("LoadResG", bus1=cub(b["g"]), outserv=1))
    assert check_design(app, SMALL_REQ).ok


def test_design_from_config():
    assert design({}) == Design()
    assert design({"design": {"max_buses": 50, "corridor_kv": 132.0}}) == Design(
        max_buses=50, corridor_kv=132.0)
