"""Tests of pfauto.diagram.layout (without PowerFactory)."""

import itertools
import math

from pfauto.diagram import layout as d


def _bus(kv, lat, lon, point=False):
    return {"kv": kv, "lat": lat, "lon": lon, "point": point}


def _model():
    """4 sites: A (400/132 with transformers and load), B (132/20 with a
    generator), C (132, point bus, RES) and D (132 with load); 3 parallel
    lines A-B."""
    buses = {
        "400 A": _bus(400, 45.0, 17.0), "132 A": _bus(132, 45.0, 17.0),
        "132 B": _bus(132, 45.0, 18.0), "20 B": _bus(20, 45.0, 18.0),
        "132 C": _bus(132, 44.0, 17.0, point=True),
        "132 D": _bus(132, 44.0, 18.0),
    }
    el = {
        "TR400/132 A 1": ("trafo", ["400 A", "132 A"]),
        "TR400/132 A 2": ("trafo", ["400 A", "132 A"]),
        "TR132/20 B": ("trafo", ["132 B", "20 B"]),
        "Gen B": ("gen", ["20 B"]),
        "LoadRes A": ("load", ["132 A"]),
        "LoadRes D": ("load", ["132 D"]),
        "PV C": ("res", ["132 C"]),
        "OHL132 A-B 1": ("line", ["132 A", "132 B"]),
        "OHL132 A-B 2": ("line", ["132 A", "132 B"]),
        "OHL132 A-B 3": ("line", ["132 B", "132 A"]),   # bus order reversed
        "OHL132 A-C": ("line", ["132 A", "132 C"]),
        "OHL132 B-D": ("line", ["132 B", "132 D"]),
        "OHL132 C-D": ("line", ["132 C", "132 D"]),
        "OHL400 A-D": ("line", ["400 A", "132 D"]),
    }
    return {"diagram": "test", "buses": buses,
            "elements": {n: {"kind": k, "buses": b} for n, (k, b) in el.items()}}


def _segments(pos, name):
    out = []
    for pts in pos[name]["con"].values():
        for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
            out.append(((xa, ya), (xb, yb)))
    return out


def _cross(s1, s2):
    """Proper crossing between a horizontal and a vertical segment."""
    for h, v in ((s1, s2), (s2, s1)):
        (hx0, hy), (hx1, hy1) = h
        (vx, vy0), (vx1, vy1) = v
        if abs(hy - hy1) < 1e-9 and abs(vx - vx1) < 1e-9:
            if min(hx0, hx1) < vx < max(hx0, hx1) and min(vy0, vy1) < hy < max(vy0, vy1):
                return True
    return False


def test_isotonic():
    assert d._isotonic([1, 3, 2, 4], [1, 1, 1, 1]) == [1, 2.5, 2.5, 4]
    assert d._isotonic([5, 4, 3], [1, 1, 1]) == [4, 4, 4]


def test_all_strips_does_not_modify_the_original():
    m = _model()
    m2 = d.all_strips(m)
    assert m["buses"]["132 C"]["point"] is True
    assert m2["buses"]["132 C"]["point"] is False
    assert m2["buses"]["132 C"]["change_symbol"] == "TermStrip"


def test_route_group_without_internal_crossings():
    # Z (buses at different heights) and U (same height), towards both sides
    cases = [([0, 13.125, 26.25], 0.0, [100, 113.125, 126.25], 100.0),
             ([100, 113.125, 126.25], 0.0, [0, 13.125, 26.25], 100.0),
             ([0, 13.125, 26.25], 50.0, [100, 113.125, 126.25], 50.0)]
    for xs_a, ya, xs_b, yb in cases:
        routes = d._route_group(xs_a, ya, xs_b, yb, [], [])
        assert sorted(r[0] for r in routes) == sorted(xs_a)
        assert sorted(r[1] for r in routes) == sorted(xs_b)
        assert len({r[2] for r in routes}) == len(routes)      # one lane per line
        segs = [d._segments(xa, ya, xb, yb, ym) for xa, xb, ym in routes]
        for s1, s2 in itertools.combinations(segs, 2):
            for a in s1:
                for b in s2:
                    if a[0] != b[0]:
                        h, v = (a, b) if a[0] == "h" else (b, a)
                        assert not (min(h[2], h[3]) < v[1] < max(h[2], h[3])
                                    and min(v[2], v[3]) < h[1] < max(v[2], v[3]))


def test_full_layout():
    m = _model()
    pos = d.arrange(m, options=[(2, "quantiles")], report=False, improve_passes=0)
    # every symbol placed, and the point bus becomes a strip
    assert set(pos) == set(m["buses"]) | set(m["elements"])
    assert pos["132 C"]["sym"] == "TermStrip" and pos["132 C"]["sx"] > 0

    # bus positions and connections on the grid
    for b in m["buses"]:
        assert abs(pos[b]["y"] / d.GRID - round(pos[b]["y"] / d.GRID)) < 1e-6

    # each connection ends on its bus (within its length)
    for n, el in m["elements"].items():
        for k, b in enumerate(el["buses"]):
            x, y = pos[n]["con"][k][-1]
            pb = pos[b]
            assert abs(y - pb["y"]) < 1e-6
            assert abs(x - pb["x"]) <= pb["sx"] * d.HALF_BUS + 1e-6

    # the lines are orthogonal
    for n, el in m["elements"].items():
        if el["kind"] == "line":
            for (xa, ya), (xb, yb) in _segments(pos, n):
                assert abs(xa - xb) < 1e-6 or abs(ya - yb) < 1e-6

    # the 3 parallels A-B do not cross each other
    parallels = ["OHL132 A-B 1", "OHL132 A-B 2", "OHL132 A-B 3"]
    for p1, p2 in itertools.combinations(parallels, 2):
        for s1 in _segments(pos, p1):
            for s2 in _segments(pos, p2):
                assert not _cross(s1, s2)

    # no line hook x shared between buses of the same site
    hooks = {}
    for n, el in m["elements"].items():
        if el["kind"] != "line":
            continue
        for k, b in enumerate(el["buses"]):
            x = round(pos[n]["con"][k][-1][0], 6)
            other = hooks.setdefault((d.site_of(b), x), b)
            assert other == b, f"{b} and {other} share x={x}"

    # parallel transformers evenly spaced
    xs = sorted(pos[t]["x"] for t in ("TR400/132 A 1", "TR400/132 A 2"))
    assert math.isclose(xs[1] - xs[0], d.LOCAL_STEP)


def test_metrics_detect_crossing():
    m = {"buses": {}, "elements": {"L1": {"kind": "line", "buses": []},
                                   "L2": {"kind": "line", "buses": []}}}
    pos = {"L1": {"con": {0: [(0, 5), (10, 5)]}},
           "L2": {"con": {0: [(5, 0), (5, 10)]}}}
    assert d.metrics(pos, m)["crossings"] == 1


def test_route_lines_only_moves_those_lines():
    m = _model()
    pos = d.arrange(m, options=[(2, "quantiles")], report=False, improve_passes=0)
    # a new line drawn "by hand" diagonally between 132 B and 132 C
    m["elements"]["OHL132 B-C"] = {"kind": "line", "buses": ["132 B", "132 C"]}
    xb, yb = pos["132 B"]["x"], pos["132 B"]["y"]
    xc, yc = pos["132 C"]["x"], pos["132 C"]["y"]
    pos["OHL132 B-C"] = {"x": (xb + xc) / 2, "y": (yb + yc) / 2, "rot": 45, "sx": 1.0,
                         "con": {0: [((xb + xc) / 2, (yb + yc) / 2), (xb, yb)],
                                 1: [((xb + xc) / 2, (yb + yc) / 2), (xc, yc)]}}
    new = d.route_lines(pos, m, ["OHL132 B-C"])
    # only the line and, at most, its two buses (if they have to be extended)
    assert set(new) <= {"OHL132 B-C", "132 B", "132 C"}
    p = new["OHL132 B-C"]
    for k, b in enumerate(["132 B", "132 C"]):
        bus = new.get(b, pos[b])
        x, y = p["con"][k][-1]
        assert abs(y - bus["y"]) < 1e-6
        assert abs(x - bus["x"]) <= bus["sx"] * d.HALF_BUS + 1e-6
        assert p["con"][k][0] == (p["x"], p["y"])
    for pts in p["con"].values():
        for (xa, ya), (xb_, yb_) in zip(pts, pts[1:]):
            assert abs(xa - xb_) < 1e-6 or abs(ya - yb_) < 1e-6
    # it does not go through other buses
    total = dict(pos, **new)
    assert not any("over bus: OHL132 B-C" in a for a in d.review(total, m))


def test_extend_bus_on_one_side():
    p = {"x": 100.0, "y": 0.0, "sx": 2.0}
    assert d._extend(p, 100.0) is None
    q = d._extend(p, 100.0 + 2 * d.HALF_BUS + d.GRID)
    left = p["x"] - p["sx"] * d.HALF_BUS
    assert math.isclose(q["x"] - q["sx"] * d.HALF_BUS, left)   # the other end does not move
    assert q["x"] + q["sx"] * d.HALF_BUS >= 100.0 + 2 * d.HALF_BUS + d.GRID + d.BUS_MARGIN - 1e-6


def test_hidden():
    m = _model()
    assert d.hidden(m, ["OHL132 A-C"]) == ["OHL132 A-C"]
    hidden = d.hidden(m, ["OHL132 A-C", "OHL132 C-D"], res=True)
    # the RES, its lines and the bus left with nothing; not 132 A or 132 D
    assert hidden == sorted(["PV C", "OHL132 A-C", "OHL132 C-D", "132 C"])
