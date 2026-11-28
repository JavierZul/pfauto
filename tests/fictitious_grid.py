"""Invented grid for the tests, with names that follow the pfauto convention
("<kV> <Site>", "Gen <Site>", "LoadRes/LoadInd <Site>"...) and belong to no
real grid.

    400 North --TR400/132 North 1-- 132 North --OHL132 North-South 1/2-- 132 South
        |                              |                                  |
    ExtGrid Neighbour           Gen Hydro North (stopped)     TR132/20 SouthGen -- 20 SouthGen
                                LoadRes North                 LoadInd South      Gen Coal South
                                                 132 East (SVS East, Wind East)

There are only objects and attributes: the tables are read as if PowerFactory
had already run a load flow (m:P:bus1, m:Q:bus1...).
"""

from fake_pf import App, Obj, cub

from pfauto.config import Res, ResSite, Technologies

TECHNOLOGIES = Technologies(prefixes={"Gen Coal": "coal", "Gen Hydro": "hydro", "Wind ": "wind"},
                            min_stable_fraction={"coal": 0.40, "hydro": 0.10})

BUSES = [("400 North", 400.0), ("132 North", 132.0), ("132 South", 132.0),
         ("132 East", 132.0), ("20 SouthGen", 20.0)]


def grid(with_res: bool = False):
    """(App, Res). Dispatch: Gen Coal South 300 MW / 100 Mvar, the external
    grid exports 95 MW and the loads add up to 200 MW, so losses are 5 MW.
    With `with_res`, also a synchronous condenser (Gen Coal North, P = 0) and
    100 MW of Wind East (200 MW installed)."""
    b = {n: Obj(n, "ElmTerm", uknom=kv, ciEnergized=1, **{"m:u": 1.0}) for n, kv in BUSES}
    typ = Obj("Gen 500MVA", "TypSym", sgn=500.0, cosn=0.9, ugn=20.0)
    coal = Obj("Gen Coal South", "ElmSym", typ_id=typ, bus1=cub(b["20 SouthGen"]), outserv=0,
               usetp=1.04, av_mode="constv", **{"m:P:bus1": 300.0, "m:Q:bus1": 100.0})
    hydro = Obj("Gen Hydro North", "ElmSym", typ_id=typ, bus1=cub(b["132 North"]), outserv=1,
                **{"m:P:bus1": 0.0})
    svs = Obj("SVS East", "ElmSvs", bus1=cub(b["132 East"]), outserv=0, usetp=1.0,
              **{"m:Q:bus1": -40.0})
    xnet = Obj("ExtGrid Neighbour", "ElmXnet", bus1=cub(b["400 North"]), outserv=0, usetp=1.0,
               **{"m:P:bus1": -95.0, "m:Q:bus1": 10.0})
    loads = [Obj("LoadRes North", "ElmLod", bus1=cub(b["132 North"]), outserv=0,
                 plini=150.0, qlini=30.0),
             Obj("LoadInd South", "ElmLod", bus1=cub(b["132 South"]), outserv=0,
                 plini=50.0, qlini=24.2)]
    objs = dict(ElmTerm=list(b.values()), ElmSym=[coal, hydro], ElmSvs=[svs],
                ElmXnet=[xnet], ElmLod=loads)
    res = None
    if with_res:
        objs["ElmSym"].append(Obj("Gen Coal North", "ElmSym", typ_id=typ, bus1=cub(b["132 North"]),
                                  outserv=0, usetp=1.02, av_mode="constv",
                                  **{"m:P:bus1": 0.0, "m:Q:bus1": 80.0}))
        objs["ElmGenstat"] = [Obj("Wind East", "ElmGenstat", bus1=cub(b["132 East"]), outserv=0,
                                  sgn=210.526, cosn=0.95, av_mode="constq", ngnum=1,
                                  **{"m:P:bus1": 100.0, "m:Q:bus1": 0.0})]
        res = Res(sites={"Wind East": ResSite("wind", 200.0)})
    return App(**objs), res
