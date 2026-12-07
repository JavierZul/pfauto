"""JSON export of the grid (no PowerFactory)."""

from pfauto.export.grid_json import SHUNT_TYPES, export_grid, shunt_ratings, summary
from fake_pf import App, Obj, cub

OLD_KEYS = ["buses", "lines", "transformers", "sync_gens", "static_gens", "loads",
            "svs", "shunts", "ext_grids"]
NEW_KEYS = ["transformers_3w", "series_reactors", "series_capacitors"]


def grid():
    a = Obj("132 A", "ElmTerm", uknom=132.0, GPSlat=0.0, GPSlon=0.0, outserv=0)
    b = Obj("132 B", "ElmTerm", uknom=132.0, GPSlat=55.7, GPSlon=12.5, outserv=0)
    c = Obj("33 C", "ElmTerm", uknom=33.0, outserv=0)
    d = Obj("11 D", "ElmTerm", uknom=11.0, outserv=0)
    t3 = Obj("Tr3 type", "TypTr3", strn3_h=50.0, strn3_m=30.0, strn3_l=20.0,
             utrn3_h=132.0, utrn3_m=33.0, utrn3_l=11.0)
    return App(
        ElmTerm=[a, b, c, d],
        ElmXnet=[Obj("Slack", "ElmXnet", bus1=cub(a), outserv=0)],
        ElmSvs=[Obj("SVS B", "ElmSvs", bus1=cub(b), outserv=0, qsetp=-5.0)],
        ElmShnt=[
            Obj("Cap B", "ElmShnt", bus1=cub(b), outserv=0, shtype=2, ushnm=132.0,
                qcapn=10.0, qrean=0.0, ncapx=2, ncapa=1),
            Obj("Reac B", "ElmShnt", bus1=cub(b), outserv=1, shtype=1, ushnm=132.0,
                qcapn=0.0, qrean=5.0, ncapx=1, ncapa=1),
        ],
        ElmTr3=[Obj("Tr3 A", "ElmTr3", typ_id=t3, bushv=cub(a), busmv=cub(c),
                    buslv=cub(d), nt3nm=1, outserv=0)],
        ElmSind=[Obj("SeriesL", "ElmSind", bus1=cub(a), bus2=cub(b), ucn=132.0,
                     Curn=0.5, rrea=0.1, xrea=10.0, outserv=0)],
        ElmScap=[Obj("SeriesC", "ElmScap", bus1=cub(b), bus2=cub(a), ucn=132.0,
                     Curn=0.5, xcap=20.0, ibypassed=1, outserv=0)],
    )


def test_keys_old_first_then_new():
    data = export_grid(grid())
    assert list(data) == OLD_KEYS + NEW_KEYS


def test_old_entries_unchanged():
    data = export_grid(grid())
    assert data["svs"] == [{"name": "SVS B", "bus": "132 B", "out_of_service": 0}]
    assert data["ext_grids"] == [{"name": "Slack", "bus": "132 A", "out_of_service": 0}]
    assert data["buses"][1] == {"name": "132 B", "kV": 132.0, "lat": 55.7, "lon": 12.5,
                                "out_of_service": 0}
    # The first three shunt fields are the same as before.
    assert list(data["shunts"][0])[:3] == ["name", "bus", "out_of_service"]


def test_shunt_ratings():
    cap, reac = export_grid(grid())["shunts"]
    assert cap == {"name": "Cap B", "bus": "132 B", "out_of_service": 0,
                   "type": "capacitor", "kV": 132.0, "Mvar_per_step": 10.0,
                   "steps_max": 2, "steps_active": 1}
    assert reac["type"] == "reactor" and reac["Mvar_per_step"] == 5.0
    assert reac["out_of_service"] == 1


def test_shunt_type_mapping():
    assert SHUNT_TYPES == {0: "R-L-C", 1: "reactor", 2: "capacitor"}
    rlc = shunt_ratings(Obj("F", "ElmShnt", shtype=0, ushnm=33.0, qcapn=1.0, qrean=2.0))
    assert rlc["type"] == "R-L-C" and rlc["Mvar_per_step"] is None
    other = shunt_ratings(Obj("X", "ElmShnt", shtype=4))
    assert other["type"] == 4 and other["kV"] is None and other["steps_max"] is None


def test_three_winding_transformers():
    (tr,) = export_grid(grid())["transformers_3w"]
    assert tr == {"name": "Tr3 A", "hv_bus": "132 A", "mv_bus": "33 C", "lv_bus": "11 D",
                  "parallel": 1, "type": "Tr3 type", "MVA_hv": 50.0, "MVA_mv": 30.0,
                  "MVA_lv": 20.0, "kV_hv": 132.0, "kV_mv": 33.0, "kV_lv": 11.0,
                  "out_of_service": 0}


def test_series_elements():
    data = export_grid(grid())
    assert data["series_reactors"] == [{"name": "SeriesL", "from": "132 A", "to": "132 B",
                                        "kV": 132.0, "rated_kA": 0.5, "R_ohm": 0.1,
                                        "X_ohm": 10.0, "out_of_service": 0}]
    assert data["series_capacitors"] == [{"name": "SeriesC", "from": "132 B", "to": "132 A",
                                          "kV": 132.0, "rated_kA": 0.5, "X_ohm": 20.0,
                                          "bypassed": 1, "out_of_service": 0}]


def test_empty_grid_has_all_keys():
    data = export_grid(App())
    assert list(data) == OLD_KEYS + NEW_KEYS and all(v == [] for v in data.values())
    assert "  transformers_3w: 0" in summary(data)
