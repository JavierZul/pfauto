"""Automatic layout of the single-line diagram, without PowerFactory.

Input: the model of pf_diagram.read_model (buses with kV and GPS; elements
with the bus of each connection). Output: {name: {"x","y","rot","sx","con"}}
in PF coordinates (y upwards; north up). Internally the calculation uses
screen coordinates (y downwards); to_pf() converts at the end.

1. Sites: buses grouped by the name "<kV> <Site>", with their GPS (or the
   real coordinates of their RES). Every bus is drawn as a strip (point buses
   become TermStrip).
2. Inside each site, a tree of buses joined by transformers (the highest
   voltage on top); transformers between parent and child bus, loads and
   generators hanging below and the external grid above, all in multiples
   of the grid. Lines hook on the sides, each with its own x in the whole
   site (inside those that do not cross the other bus of the site).
3. Sites in rows by latitude; in each row, from west to east as close as
   possible to their longitude without overlapping (isotonic regression),
   with the 132 kV buses aligned. Several numbers of rows are tried plus a
   local search (each site to the neighbouring row) with metrics().
4. Orthogonal lines (vertical-horizontal-vertical). Parallels between the
   same buses are routed together, in adjacent lanes and without crossing;
   the lane is chosen penalising going through buses or symbols, overlaps,
   crossings and length.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

GRID = 4.375
HALF_BUS = 13.125            # half width of a TermStrip per unit of rSizeX
LINE_STEP = 3 * GRID         # distance between lines on a bus (labels)
LOCAL_STEP = 4 * GRID        # distance between transformers/loads/generators (labels)
DY_LEVEL = 6 * GRID          # vertical distance between parent and child bus
DY_HANGING = 3 * GRID        # centre of a load/generator below the bus
TERMINAL = GRID              # distance from the symbol centre to its terminal
STUB = 2 * GRID              # vertical stub of a line when leaving the bus
STRAIGHT_GAP = 2 * GRID      # minimum to the neighbouring hook when straightening a line
BUS_MARGIN = GRID
SX_MIN = 4 / 6

HANGING_KINDS = ("load", "gen", "res", "svs")

# Compact spacing (small sheets, e.g. A2): everything at the minimum grid that
# still leaves room for the symbols (terminals at +-GRID). Labels are tight:
# only when the page format requires it.
SPACINGS = {
    "normal": {"LINE_STEP": 3 * GRID, "LOCAL_STEP": 4 * GRID, "DY_LEVEL": 6 * GRID,
               "DY_HANGING": 3 * GRID, "STUB": 2 * GRID, "SITE_GAP": 6 * GRID,
               "ROW_GAP": 4 * GRID},
    "compact": {"LINE_STEP": 2 * GRID, "LOCAL_STEP": 3 * GRID, "DY_LEVEL": 4 * GRID,
                "DY_HANGING": 2 * GRID, "STUB": GRID, "SITE_GAP": 4 * GRID,
                "ROW_GAP": 3 * GRID},
}


def use_spacing(name: str) -> None:
    """Change the spacing of the module ('normal' or 'compact')."""
    globals().update(SPACINGS[name])


def site_of(bus: str) -> str:
    m = re.match(r"^(\d+(?:\.\d+)?) (.+)$", bus)
    return m.group(2) if m else bus


def snap(v: float) -> float:
    return round(v / GRID) * GRID


@dataclass
class Hook:
    """A connection that reaches a bus."""
    element: str
    n: int                   # iDatConNr
    kind: str                # line / trafo_up / trafo_down / hanging / grid
    remote: str | None = None  # for lines: bus at the other end
    x: float = 0.0           # relative to the site centre


@dataclass
class Site:
    name: str
    buses: list[str]
    lat: float = 0.0
    lon: float = 0.0
    x: float = 0.0
    y: float = 0.0
    # relative to the site centre
    bus_pos: dict = field(default_factory=dict)      # bus -> (x, y)
    bus_span: dict = field(default_factory=dict)     # bus -> (xmin, xmax)
    box: tuple = (0.0, 0.0, 0.0, 0.0)               # xmin, ymin, xmax, ymax


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def build_sites(model: dict, real_coords: dict | None = None) -> dict[str, Site]:
    groups = defaultdict(list)
    for b in model["buses"]:
        groups[site_of(b)].append(b)
    sites = {}
    for s, bs in groups.items():
        ll = [(model["buses"][b]["lat"], model["buses"][b]["lon"]) for b in bs
              if model["buses"][b].get("lat")]
        lat = sum(p[0] for p in ll) / len(ll) if ll else 0.0
        lon = sum(p[1] for p in ll) / len(ll) if ll else 0.0
        sites[s] = Site(s, sorted(bs, key=lambda b: -(model["buses"][b]["kv"] or 0)),
                        lat, lon)
    for name, (lat, lon) in (real_coords or {}).items():
        el = model["elements"].get(name)
        if el and el["buses"][0]:
            s = sites[site_of(el["buses"][0])]
            s.lat, s.lon = lat, lon
    return sites


# ---------------------------------------------------------------------------
# Layout inside a site
# ---------------------------------------------------------------------------

def _tree(s: Site, model: dict, trafos: list[str]):
    """Parent of each bus of the site (through internal transformers) and
    order of the children."""
    kv = {b: model["buses"][b]["kv"] or 0 for b in s.buses}
    neighbours = defaultdict(list)
    for t in trafos:
        a, b = model["elements"][t]["buses"]
        neighbours[a].append(b)
        neighbours[b].append(a)
    parent, children, roots, seen = {}, defaultdict(list), [], set()
    for r in sorted(s.buses, key=lambda b: (-kv[b], b)):
        if r in seen:
            continue
        roots.append(r)
        seen.add(r)
        queue = [r]
        while queue:
            u = queue.pop(0)
            for v in sorted(set(neighbours[u]), key=lambda b: (-kv[b], b)):
                if v not in seen:
                    seen.add(v)
                    parent[v] = u
                    children[u].append(v)
                    queue.append(v)
    return parent, children, roots


def _order_lines(lines: list[Hook], side: str, dirs: dict) -> list[Hook]:
    """From inside (next to the local part) outwards.

    More vertical inside, more horizontal outside; those that go in a U to
    the same row, at the end with the farthest inside. Ties (parallels) by
    name, so that in x they are always in alphabetical order at both buses
    and do not cross.
    """
    names = sorted(e.element for e in lines)
    rank = {n: i for i, n in enumerate(names)}

    def key(e):
        dx, dy = dirs[e.element, e.n]
        horizontality = abs(dx) / (math.hypot(dx, dy) or 1.0)
        r = rank[e.element]
        # in a U (other end in the same row): the farthest inside and the
        # nearest outside, so that the U's are nested without crossing
        in_u = abs(dy) < 2 * DY_LEVEL
        return (round(horizontality, 3) if not in_u else 2.0,
                -round(abs(dx), 3) if in_u else 0.0, r if side == "right" else -r)
    return sorted(lines, key=key)


def place_site(s: Site, model: dict, hooks: dict, dirs: dict) -> None:
    """Place the buses and hooks of the site in relative coordinates.

    hooks: bus -> [Hook]; dirs: (line, n) -> (dx, dy) towards the other end
    (to decide the side and the order).
    """
    inner_trafos = sorted({e.element for b in s.buses for e in hooks[b]
                           if e.kind.startswith("trafo")})
    parent, children, roots = _tree(s, model, inner_trafos)

    def trafos_between(p, h):
        return sorted(t for t in inner_trafos
                      if set(model["elements"][t]["buses"]) == {p, h})

    lines = {b: [e for e in hooks[b] if e.kind == "line"] for b in s.buses}
    sides = {}
    for b in s.buses:
        # side per group of parallels (same remote bus), with the mean
        # direction: if each line decided on its own, with the other end
        # almost vertical, the parallels could end up one on each side
        dx_group = defaultdict(list)
        for e in lines[b]:
            dx_group[e.remote].append(dirs[e.element, e.n][0])
        left = [e for e in lines[b]
                if sum(dx_group[e.remote]) / len(dx_group[e.remote]) < 0]
        right = [e for e in lines[b] if e not in left]
        sides[b] = (_order_lines(left, "left", dirs), _order_lines(right, "right", dirs))

    # Width of the local part (transformers, loads, generators) of each subtree
    width = {}

    def subtree_width(b):
        hanging = [e for e in hooks[b] if e.kind == "hanging"]
        rows = [max(len(trafos_between(b, h)) * LOCAL_STEP, subtree_width(h))
                for h in children[b]]
        local = sum(rows) + len(hanging) * LOCAL_STEP + max(len(rows) - 1, 0) * LOCAL_STEP
        width[b] = max(local, LOCAL_STEP)
        return width[b]

    for r in roots:
        subtree_width(r)

    pos = {}

    def place(b, xc, y):
        """Local part: children (with their transformers above) and then the
        hanging elements. All in multiples of the grid: snapped base + k * step."""
        pos[b] = (xc, y)
        cur = snap(xc - width[b] / 2)
        for h in children[b]:
            w = max(len(trafos_between(b, h)) * LOCAL_STEP, width[h])
            ts = trafos_between(b, h)
            hc = snap(cur + w / 2)
            t0 = snap(hc - (len(ts) - 1) * LOCAL_STEP / 2)
            for i, t in enumerate(ts):
                for e in hooks[b] + hooks[h]:
                    if e.element == t:
                        e.x = t0 + i * LOCAL_STEP
            place(h, t0 + (len(ts) - 1) * LOCAL_STEP / 2 if ts else hc, y + DY_LEVEL)
            cur = snap(cur + w + LOCAL_STEP)
        for e in (e for e in hooks[b] if e.kind == "hanging"):
            e.x = cur + LOCAL_STEP / 2
            cur += LOCAL_STEP
        for e in hooks[b]:
            if e.kind == "grid":
                e.x = snap(xc)

    cur = 0.0
    for r in roots:
        place(r, cur + width[r] / 2, 0.0)
        cur = snap(cur + width[r] + LOCAL_STEP)

    # Lines: hooks of the WHOLE site on the sides of the local part, each one
    # with its own x (never two lines of different buses on the same
    # vertical). From inside outwards: first those that do not cross the
    # other bus (lower bus downwards, upper bus upwards), then those of the
    # upper bus that go down and finally those of the lower bus that go up.
    locals_x = [e.x for b in s.buses for e in hooks[b] if e.kind != "line"]
    lmin = snap(min(locals_x)) if locals_x else 0.0
    lmax = snap(max(locals_x)) if locals_x else 0.0
    upper = {b for b in s.buses if children[b]}
    single = len(s.buses) == 1

    def rank(b, e):
        if single:
            return 0
        goes_up = dirs[e.element, e.n][1] < 0
        if b in upper:
            return 1 if goes_up else 2
        return 3 if goes_up else 0

    for side, sign, base in (("left", -1, lmin), ("right", 1, lmax)):
        all_hooks = []
        for b in s.buses:
            lst = sides[b][0 if side == "left" else 1]
            all_hooks += [(rank(b, e), s.buses.index(b), i, e) for i, e in enumerate(lst)]
        # the outer group does not cross the other bus; the inner one does:
        # the larger one goes outside (upper bus going down or lower going up)
        n2 = sum(1 for t in all_hooks if t[0] == 2)
        n3 = sum(1 for t in all_hooks if t[0] == 3)
        rank_order = {0: 0, 1: 1, 2: 3, 3: 2} if n2 > n3 else {0: 0, 1: 1, 2: 2, 3: 3}
        all_hooks = [(rank_order[t[0]],) + t[1:] for t in all_hooks]
        for k, (_, _, _, e) in enumerate(sorted(all_hooks, key=lambda t: t[:3])):
            e.x = base + sign * (k + 1) * LINE_STEP

    ends = {}
    for b in s.buses:
        xs = [e.x for e in hooks[b]] or [pos[b][0]]
        ends[b] = (min(xs), max(xs))

    s.bus_pos = pos
    s.bus_span = ends
    ys = [p[1] for p in pos.values()]
    xs = [v for ex in ends.values() for v in ex]
    has_grid = any(e.kind == "grid" for b in s.buses for e in hooks[b])
    s.box = (min(xs) - BUS_MARGIN - GRID,
             min(ys) - (DY_HANGING + 2 * GRID if has_grid else STUB + GRID),
             max(xs) + BUS_MARGIN + GRID, max(ys) + DY_HANGING + 2 * GRID)


# ---------------------------------------------------------------------------
# All together
# ---------------------------------------------------------------------------

def _hooks(model: dict, site_of_bus: dict) -> dict:
    hooks = defaultdict(list)
    for name, el in sorted(model["elements"].items()):
        bs = el["buses"]
        if None in bs:
            continue
        if el["kind"] == "line":
            if site_of_bus[bs[0]] == site_of_bus[bs[1]]:
                # line inside a site: treated like a transformer
                hooks[bs[0]].append(Hook(name, 0, "trafo_down"))
                hooks[bs[1]].append(Hook(name, 1, "trafo_up"))
            else:
                hooks[bs[0]].append(Hook(name, 0, "line", bs[1]))
                hooks[bs[1]].append(Hook(name, 1, "line", bs[0]))
        elif el["kind"] == "trafo":
            hooks[bs[0]].append(Hook(name, 0, "trafo_down"))
            hooks[bs[1]].append(Hook(name, 1, "trafo_up"))
        elif el["kind"] == "grid":
            hooks[bs[0]].append(Hook(name, 0, "grid"))
        else:
            hooks[bs[0]].append(Hook(name, 0, "hanging"))
    return hooks


def _abs_bus(sites, site_of_bus, b):
    s = sites[site_of_bus[b]]
    return s.x + s.bus_pos[b][0], s.y + s.bus_pos[b][1]


SHEET_A1 = (841.0, 594.0)     # sheet format (A1 landscape, diagram units)
SHEET_MARGIN = 15.0


def _extent(pos: dict) -> tuple[float, float]:
    xs = [p["x"] - (p.get("sx") or 0) * HALF_BUS for p in pos.values()]
    xs += [p["x"] + (p.get("sx") or 0) * HALF_BUS for p in pos.values()]
    ys = [p["y"] for p in pos.values()]
    for p in pos.values():
        for pts in p["con"].values():
            xs += [q[0] for q in pts]
            ys += [q[1] for q in pts]
    return max(xs) - min(xs), max(ys) - min(ys)


SITE_GAP = 6 * GRID      # minimum distance between sites of a row
ROW_GAP = 4 * GRID       # corridor between rows


def score(m: dict, excess: float) -> float:
    """Lower is better. Leaving the sheet weighs more than everything else."""
    return (30 * m["segments_over_buses"] + 10 * m["crossings"] + 3 * m["bends"]
            + 8 * m.get("short_bends", 0) + 60 * m.get("overlaps", 0)
            + 0.06 * m["line_length"] + 2000 * max(excess - 1, 0))


def arrange(model: dict, real_coords: dict | None = None,
            sheet: tuple = SHEET_A1, margin: float = SHEET_MARGIN,
            options: list | None = None, report: bool = True,
            improve_passes: int = 3) -> dict:
    """The best layout in rows (by score) among several options.

    The sites are spread in rows by latitude; in each row they are placed
    from west to east as close as possible to their longitude (without
    overlapping) and with their 132 kV buses aligned. Several numbers of
    rows and two splits (by latitude intervals and by quantiles) are tried
    and the one with fewer segments over buses, crossings and length among
    those that fit is chosen. Then a local search: each site to the
    neighbouring row if it improves.
    """
    usable_x, usable_y = sheet[0] - 2 * margin, sheet[1] - 2 * margin
    model = all_strips(model)
    if options is None:
        options = [(f, mode) for f in range(4, 9) for mode in ("intervals", "quantiles")]

    def evaluar(option):
        pos = _arrange_box(model, real_coords, margin, option)
        w, h = _extent(pos)
        excess = max(w / usable_x, h / usable_y)
        m = metrics(pos, model)
        return score(m, excess), pos, m, excess

    best = None
    for rows, mode in options:
        p, pos, m, excess = evaluar((rows, mode, usable_x))
        if report:
            print(f"  {rows} rows ({mode}): {m}, sheet {excess:.0%} -> {p:.0f}")
        if best is None or p < best[0]:
            best = (p, pos, (rows, mode), excess, m)
    if report:
        print(f"  chosen {best[2][0]} rows ({best[2][1]}), sheet {best[3]:.0%}")
    if improve_passes:
        best = _local_search(model, real_coords, best, evaluar, usable_x,
                             improve_passes, report)
    return best[1]


def _local_search(model, real_coords, best, evaluate, usable_x, passes, report):
    """Move each site to the row above or below if the score improves."""
    rows, mode = best[2]
    row = (dict(mode) if isinstance(mode, dict)
           else assign_rows(build_sites(model, real_coords), rows, mode))
    p_now = best[0]
    for _ in range(passes):
        changes = 0
        for n in sorted(row):
            for d in (-1, 1):
                new = row[n] + d
                if not 0 <= new < rows:
                    continue
                trial = {**row, n: new}
                p, pos, m, excess = evaluate((rows, trial, usable_x))
                if p < p_now - 1e-9:
                    row, p_now, best = trial, p, (p, pos, (rows, mode), excess, m)
                    changes += 1
                    if report:
                        print(f"  improvement: {n} -> row {new}: {m}, sheet {excess:.0%} -> {p:.0f}")
                    break
        if not changes:
            break
    return best


def all_strips(model: dict) -> dict:
    """Copy of the model in which the point buses (PointTerm) become strip
    buses (TermStrip): in the output they carry "sym": "TermStrip"."""
    buses = {}
    for b, d in model["buses"].items():
        d = dict(d)
        if d.get("point"):
            d["point"] = False
            d["change_symbol"] = "TermStrip"
        buses[b] = d
    return {**model, "buses": buses}


def assign_rows(sites: dict[str, Site], rows: int, mode: str) -> dict:
    """{site: row} (0 = north). mode: latitude 'intervals' or 'quantiles'."""
    order = sorted(sites, key=lambda n: (-sites[n].lat, n))
    if mode == "quantiles":
        return {n: min(i * rows // len(order), rows - 1) for i, n in enumerate(order)}
    lats = [s.lat for s in sites.values()]
    dlat = (max(lats) - min(lats)) or 1.0
    return {n: round((max(lats) - sites[n].lat) / dlat * (rows - 1)) for n in order}


def _isotonic(target: list[float], weight: list[float]) -> list[float]:
    """Weighted isotonic (non-decreasing) regression: pool adjacent violators."""
    blocks = []   # [weighted sum, weight, n]
    for t, w in zip(target, weight):
        blocks.append([t * w, w, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s2, w2, n2 = blocks.pop()
            blocks[-1][0] += s2
            blocks[-1][1] += w2
            blocks[-1][2] += n2
    out = []
    for s_, w_, n_ in blocks:
        out += [s_ / w_] * n_
    return out


def _reference_y(s: Site, model: dict, kv_reference: tuple = (100, 300)) -> float:
    """Relative y of the bus aligned in the row: the one whose voltage is in
    `kv_reference` (by default 100-300 kV, i.e. 132 kV), if there is one."""
    lo, hi = kv_reference
    for b in s.buses:
        kv = model["buses"][b]["kv"] or 0
        if lo <= kv < hi:
            return s.bus_pos[b][1]
    return s.bus_pos[s.buses[0]][1]


def _place_row(sites, members, target_centre, usable_width) -> None:
    """x of the sites of a row (sorted): as close as possible to
    target_centre[n] (centre of the box) without overlapping or leaving."""
    left = [0.0]
    for a in members[:-1]:
        left.append(left[-1] + sites[a].box[2] - sites[a].box[0] + SITE_GAP)
    total = left[-1] + sites[members[-1]].box[2] - sites[members[-1]].box[0]
    target = [target_centre[n] - (sites[n].box[2] - sites[n].box[0]) / 2 - offset
              for n, offset in zip(members, left)]
    base = _isotonic(target, [1.0] * len(members))
    lo, hi = 0.0, max(usable_width - total, 0.0)
    base = _isotonic([min(max(b, lo), hi) for b in base], [1.0] * len(base))
    for n, offset, b0 in zip(members, left, base):
        sites[n].x = b0 + offset - sites[n].box[0]


def place_in_rows(sites: dict[str, Site], row: dict, model: dict,
                  usable_width: float, links: list | None = None,
                  align_passes: int = 4) -> None:
    """x: as close as possible to the longitude (scaled to the usable width)
    without overlapping inside the row; y: 132 kV buses of the row aligned.

    links = [(site_a, x_rel_a, site_b, x_rel_b)] of the lines between
    different rows. If given, after placing by GPS each site moves towards
    the x that would put its hooks vertically above those of the other end
    (so that straighten() can remove bends), while keeping the order and the
    spacing of the row.
    """
    lons = [s.lon for s in sites.values()]
    dlon = (max(lons) - min(lons)) or 1.0
    n_rows = max(row.values()) + 1
    rows = [sorted((n for n in row if row[n] == f), key=lambda n: (sites[n].lon, n))
            for f in range(n_rows)]
    gps = {n: (sites[n].lon - min(lons)) / dlon * usable_width for n in sites}
    for members in rows:
        if members:
            _place_row(sites, members, gps, usable_width)

    for _ in range(align_passes if links else 0):
        delta = defaultdict(list)
        for sa, xa, sb, xb in links:
            d = (sites[sb].x + xb) - (sites[sa].x + xa)
            delta[sa].append(d)
            delta[sb].append(-d)
        for members in rows:
            if not members:
                continue
            centre = {}
            for n in members:
                c = sites[n].x + (sites[n].box[0] + sites[n].box[2]) / 2
                ds = delta.get(n)
                # median: aligns with most links even if one pulls far away
                centre[n] = c + 0.7 * sorted(ds)[len(ds) // 2] if ds else c
            _place_row(sites, members, centre, usable_width)

    above = [0.0] * n_rows
    below = [0.0] * n_rows
    for f, members in enumerate(rows):
        for n in members:
            ref = _reference_y(sites[n], model)
            above[f] = max(above[f], ref - sites[n].box[1])
            below[f] = max(below[f], sites[n].box[3] - ref)
    yc, y = [], 0.0
    for f in range(n_rows):
        yc.append(y + above[f])
        y += above[f] + below[f] + (ROW_GAP if above[f] + below[f] else 0)
    for n, f in row.items():
        sites[n].y = yc[f] - _reference_y(sites[n], model)


def _arrange_box(model: dict, real_coords: dict | None, margin: float,
                 option: tuple) -> dict:
    """Layout in rows; option = (rows, mode, usable width)."""
    rows, mode, usable_width = option
    sites = build_sites(model, real_coords)
    site_of_bus = {b: s.name for s in sites.values() for b in s.buses}
    # mode: split ('intervals'/'quantiles') or an already made {site: row}
    row = dict(mode) if isinstance(mode, dict) else assign_rows(sites, rows, mode)
    lons = [s.lon for s in sites.values()]
    for n, s in sites.items():   # provisional, to decide the sides of the lines
        s.x = (s.lon - min(lons)) / ((max(lons) - min(lons)) or 1.0) * usable_width
        s.y = row[n] * 100.0
    hooks = _hooks(model, site_of_bus)
    for b in model["buses"]:
        hooks.setdefault(b, [])

    remote = {(e.element, e.n): o for b, lst in hooks.items() for e in lst
              if e.kind == "line" for o in hooks[e.remote]
              if o.element == e.element and o.n != e.n}

    def direction(b, e, initial):
        sa, sb = sites[site_of_bus[b]], sites[site_of_bus[e.remote]]
        if initial or b not in sa.bus_pos or e.remote not in sb.bus_pos:
            return (sb.x - sa.x, sb.y - sa.y)          # centres of the sites
        # current hook of the other end relative to the centre of the own bus
        # (not of the site: a long bus can shift the centre)
        xr = sb.x + remote[e.element, e.n].x
        yr = sb.y + sb.bus_pos[e.remote][1]
        return (xr - (sa.x + sa.bus_pos[b][0]), yr - (sa.y + sa.bus_pos[b][1]))

    for pass_no in range(3):
        # site by site (Gauss-Seidel): each one decides its sides with the
        # CURRENT position of the others' hooks; if all decided at once with
        # the previous pass, the two ends of a line could chase each other
        # and both end up on the opposite side
        dirs = {}
        for s_ in sorted(sites.values(), key=lambda s_: s_.name):
            for b in s_.buses:
                for e in hooks[b]:
                    if e.kind == "line":
                        dirs[e.element, e.n] = direction(b, e, pass_no == 0)
            place_site(s_, model, hooks, dirs)
        links = [(site_of_bus[b], e.x, site_of_bus[e.remote],
                  next(o.x for o in hooks[e.remote] if o.element == e.element))
                 for b, lst in hooks.items() for e in lst
                 if e.kind == "line" and e.n == 0
                 and row[site_of_bus[b]] != row[site_of_bus[e.remote]]]
        place_in_rows(sites, row, model, usable_width, links)

    for s in sites.values():
        s.x, s.y = snap(s.x), snap(s.y)
    return to_pf(build_output(model, sites, site_of_bus, hooks), model, margin)


def _rot(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, -dy)) % 360


def to_pf(pos: dict, model: dict, margin: float = 40.0) -> dict:
    """From screen coordinates (y downwards) to PF coordinates (y upwards).

    It flips y (the minimum ends at `margin`, on the grid) and recomputes iRot
    with the PF convention: two ports = atan2(dx, -dy) towards connection 1;
    one port = that formula on the terminal + 180.
    """
    all_y = [p["y"] for p in pos.values()]
    all_y += [q[1] for p in pos.values() for pts in p["con"].values() for q in pts]
    top = snap(max(all_y) + margin)
    xs = [p["x"] - (p.get("sx") or 0) * HALF_BUS for p in pos.values()]
    xs += [q[0] for p in pos.values() for pts in p["con"].values() for q in pts]
    dx0 = snap(margin - min(xs))
    out = {}
    for name, p in pos.items():
        con = {n: [(q[0] + dx0, top - q[1]) for q in pts] for n, pts in p["con"].items()}
        x, y = p["x"] + dx0, top - p["y"]
        rot = p["rot"]
        if name in model["elements"]:
            if 1 in con:
                # first point of connection 1 different from the centre
                ref = next((q for q in con[1]
                            if abs(q[0] - x) > 1e-6 or abs(q[1] - y) > 1e-6), con[1][-1])
                rot = _rot(ref[0] - x, ref[1] - y)
            else:
                t = con[0][0]
                rot = (_rot(t[0] - x, t[1] - y) + 180) % 360
        out[name] = {"x": x, "y": y, "rot": round(rot) % 360, "sx": p.get("sx"), "con": con}
        if p.get("sym"):
            out[name]["sym"] = p["sym"]
    return out


# ---------------------------------------------------------------------------
# Orthogonal routing of the lines between sites
# ---------------------------------------------------------------------------

PEN_OBSTACLE = 100.0    # going through a bus or a symbol
PEN_OVERLAP = 15.0      # per unit of length overlapped with another line (worse than crossing a bus)
PEN_CROSSING = 4.0      # crossing another line
PEN_LENGTH = 0.3
ROUTE_SLACK = 12 * GRID


def _cuts_box(seg, box) -> bool:
    """seg = ('v', x, y1, y2) or ('h', y, x1, x2); box = (x0, y0, x1, y1)."""
    o, c, a, b = seg
    a, b = min(a, b), max(a, b)
    x0, y0, x1, y1 = box
    if o == "v":
        return x0 < c < x1 and a < y1 and b > y0
    return y0 < c < y1 and a < x1 and b > x0


def _segments_cost(segs, obstacles, used) -> float:
    cost = 0.0
    for seg in segs:
        o, c, a, b = seg
        a, b = min(a, b), max(a, b)
        if b - a < 1e-9:
            continue
        cost += PEN_LENGTH * (b - a)
        cost += PEN_OBSTACLE * sum(1 for box in obstacles if _cuts_box(seg, box))
        for o2, c2, a2, b2 in used:
            a2, b2 = min(a2, b2), max(a2, b2)
            if o2 == o:
                if abs(c2 - c) < LINE_STEP * 0.9:   # lanes too close (labels)
                    overlap = min(b, b2) - max(a, a2)
                    if overlap > 0:
                        cost += PEN_OVERLAP * overlap
            elif a2 < c < b2 and a < c2 < b:
                cost += PEN_CROSSING
    return cost


def _segments(xa, ya, xb, yb, ym):
    return [("v", xa, ya, ym), ("h", ym, xa, xb), ("v", xb, ym, yb)]


def straighten(model, sites, site_of_bus, hooks) -> int:
    """Align vertically the hooks of the lines between buses at different
    heights when both buses share a span in x: the line goes down straight,
    without bends. It only uses x positions free in both sites (without
    getting close to another hook) within the current length of the buses,
    and checks that the vertical does not go through buses or symbols.
    Returns how many lines it moves.
    """
    def abs_x(b, e):
        return sites[site_of_bus[b]].x + e.x

    def bus_y(b):
        return _abs_bus(sites, site_of_bus, b)[1]

    # vertical obstacles: buses (of every site) and symbol areas
    obst = []
    for b in model["buses"]:
        s = sites[site_of_bus[b]]
        x0, x1 = s.bus_span[b]
        y = bus_y(b)
        obst.append((b, s.x + x0 - BUS_MARGIN, y - 2, s.x + x1 + BUS_MARGIN, y + 2))
        for e in hooks[b]:
            if e.kind == "hanging":
                obst.append((None, abs_x(b, e) - 6, y, abs_x(b, e) + 6, y + DY_HANGING + 6))
            elif e.kind == "grid":
                obst.append((None, abs_x(b, e) - 6, y - DY_HANGING - 6, abs_x(b, e) + 6, y))
            elif e.kind == "trafo_down":
                obst.append((None, abs_x(b, e) - 6, y, abs_x(b, e) + 6, y + DY_LEVEL))

    def vertical_free(x, ya, yb, ba, bb, unavoidable=()):
        """unavoidable: buses the current route already crosses anyway."""
        lo, hi = min(ya, yb), max(ya, yb)
        for b, x0, y0, x1, y1 in obst:
            if b in (ba, bb) or b in unavoidable:
                continue
            if x0 < x < x1 and y0 < hi and y1 > lo:
                return False
        return True

    def unavoidable_crossings(ba, bb, xs):
        """Buses of both sites, between the two heights, that cover all the
        current hooks: they are crossed the same with a bend as straight."""
        lo, hi = sorted((bus_y(ba), bus_y(bb)))
        out = set()
        for b in sites[site_of_bus[ba]].buses + sites[site_of_bus[bb]].buses:
            if b in (ba, bb) or not lo < bus_y(b) < hi:
                continue
            s_ = sites[site_of_bus[b]]
            x0, x1 = s_.x + s_.bus_span[b][0], s_.x + s_.bus_span[b][1]
            if all(x0 - BUS_MARGIN < x < x1 + BUS_MARGIN for x in xs):
                out.add(b)
        return out

    used = defaultdict(list)    # site -> [absolute x of hooks]
    for b, lst in hooks.items():
        for e in lst:
            used[site_of_bus[b]].append(abs_x(b, e))

    groups = defaultdict(list)
    for b, lst in hooks.items():
        for e in lst:
            if e.kind == "line":
                groups[tuple(sorted((b, e.remote)))].append((b, e))
    moved = 0
    for (ba, bb), ends in sorted(groups.items()):
        if abs(bus_y(ba) - bus_y(bb)) < 1e-6:
            continue
        ea = sorted((e for b, e in ends if b == ba), key=lambda e: e.x)
        eb = sorted((e for b, e in ends if b == bb), key=lambda e: e.x)
        n = len(ea)
        if n != len(eb) or n == 0:
            continue
        sa, sb = sites[site_of_bus[ba]], sites[site_of_bus[bb]]
        xs_a_old = [abs_x(ba, e) for e in ea]
        xs_b_old = [abs_x(bb, e) for e in eb]
        if all(abs(p - q) < 1e-6 for p, q in zip(xs_a_old, xs_b_old)):
            continue
        # each bus may be extended by up to one step if that makes the line straight
        ext = LINE_STEP
        lo = max(sa.x + sa.bus_span[ba][0], sb.x + sb.bus_span[bb][0]) - ext
        hi = min(sa.x + sa.bus_span[ba][1], sb.x + sb.bus_span[bb][1]) + ext
        if hi - lo < (n - 1) * LINE_STEP - 1e-6:
            continue
        others_a = list(used[sa.name])
        for x in xs_a_old:
            others_a.remove(x)
        others_b = list(used[sb.name])
        for x in xs_b_old:
            others_b.remove(x)
        # each line of the group, in order, to the free x closest to its
        # current hooks (they do not need to be exactly one step apart: being
        # all straight they cannot cross); only if they all fit
        candidates = []
        x = snap(lo)
        unavoidable = unavoidable_crossings(ba, bb, xs_a_old + xs_b_old)
        while x <= hi + 1e-6:
            if x >= lo - 1e-6 and vertical_free(x, bus_y(ba), bus_y(bb), ba, bb, unavoidable):
                candidates.append(x)
            x += GRID
        free = [x for x in candidates
                if all(abs(x - o) >= STRAIGHT_GAP - 1e-6 for o in others_a + others_b)]
        # every combination of n free positions (there are few); the lines, in
        # order, to the positions in order; the one with the least shift
        best = None
        if len(free) <= 24:
            for xs in itertools.combinations(free, n):
                if any(b - a < LINE_STEP - 1e-6 for a, b in zip(xs, xs[1:])):
                    continue
                cost = sum(abs(x - p) + abs(x - q) for x, p, q in zip(xs, xs_a_old, xs_b_old))
                if best is None or cost < best[0] - 1e-9:
                    best = (cost, list(xs))
        if best is None:
            continue
        for e, x in zip(ea, best[1]):
            e.x = x - sa.x
        for e, x in zip(eb, best[1]):
            e.x = x - sb.x
        used[sa.name] = others_a + best[1]
        used[sb.name] = others_b + best[1]
        moved += n
    # length of the buses with the new hooks (they can only shrink)
    for s in sites.values():
        for b in s.buses:
            xs = [e.x for e in hooks[b]] or [s.bus_pos[b][0]]
            s.bus_span[b] = (min(xs), max(xs))
    return moved


def build_output(model, sites, site_of_bus, hooks) -> dict:
    straighten(model, sites, site_of_bus, hooks)
    out = {}
    bus_boxes = {}
    # buses
    for b, d in model["buses"].items():
        s = sites[site_of_bus[b]]
        bx, by = _abs_bus(sites, site_of_bus, b)
        xmin, xmax = s.bus_span[b]
        if d["point"]:
            out[b] = {"x": bx, "y": by, "rot": 0, "sx": None, "con": {}}
            bus_boxes[b] = (s.x + xmin - 1, by - 3, s.x + xmax + 1, by + 3)
            continue
        half = max((xmax - xmin) / 2 + BUS_MARGIN, SX_MIN * HALF_BUS)
        sx = math.ceil(half / HALF_BUS * 6 - 1e-9) / 6
        cx = s.x + (xmin + xmax) / 2
        out[b] = {"x": cx, "y": by, "rot": 0, "sx": sx, "con": {}}
        if d.get("change_symbol"):
            out[b]["sym"] = d["change_symbol"]
        bus_boxes[b] = (cx - sx * HALF_BUS - 1, by - 3, cx + sx * HALF_BUS + 1, by + 3)

    def bus_point(b, e):
        s = sites[site_of_bus[b]]
        return s.x + e.x, s.y + s.bus_pos[b][1]

    def close(b, pts):
        """On point buses, horizontal stretch from the hook to the point."""
        if model["buses"][b]["point"]:
            px, py = out[b]["x"], out[b]["y"]
            if abs(pts[-1][0] - px) > 1e-6:
                pts = pts + [(px, py)]
        return pts

    by_element = defaultdict(dict)
    for b, lst in hooks.items():
        for e in lst:
            by_element[e.element][e.n] = (b, e)

    lines = []
    for name, ends in by_element.items():
        kind = model["elements"][name]["kind"]
        if kind == "line" and ends[0][1].kind == "line":
            lines.append(name)
        elif kind in ("trafo", "line"):
            (b0, e0), (b1, e1) = ends[0], ends[1]
            x0, y0 = bus_point(b0, e0)
            x1, y1 = bus_point(b1, e1)
            up, down = (0, 1) if y0 <= y1 else (1, 0)
            ya, yb = min(y0, y1), max(y0, y1)
            cx, cy = x0, (ya + yb) / 2
            bus = {0: b0, 1: b1}
            if kind == "line":
                con = {0: [(cx, cy), (cx, y0)], 1: [(cx, cy), (cx, y1)]}
            else:
                con = {up: [(cx, cy - TERMINAL), (cx, ya)],
                       down: [(cx, cy + TERMINAL), (cx, yb)]}
            out[name] = {"x": cx, "y": cy, "rot": 0,
                         "con": {n: close(bus[n], p) for n, p in con.items()}}
        else:
            b, e = ends[0]
            x, y = bus_point(b, e)
            if e.kind == "grid":
                cy = y - DY_HANGING
                con = [(x, cy + TERMINAL), (x, y)]
            else:
                cy = y + DY_HANGING
                con = [(x, cy - TERMINAL), (x, y)]
            out[name] = {"x": x, "y": cy, "rot": 0, "con": {0: close(b, con)}}

    # obstacles: buses and symbols (not lines) already placed
    symbol_obst = [(p["x"] - 5, p["y"] - 6, p["x"] + 5, p["y"] + 6)
                   for n, p in out.items() if n in model["elements"]]
    used = []
    for p in out.values():
        for pts in p["con"].values():
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                used.append(("v", xa, ya, yb) if abs(xa - xb) < 1e-9 else ("h", ya, xa, xb))

    def end(name, n):
        b, e = by_element[name][n]
        return b, bus_point(b, e)

    def length(name):
        (_, (xa, ya)), (_, (xb, yb)) = end(name, 0), end(name, 1)
        return abs(xa - xb) + abs(ya - yb)

    # Groups of parallels (same pair of buses), the short ones first. Each
    # group is routed together: adjacent lanes and no crossings between them.
    groups = defaultdict(list)
    for n in lines:
        groups[tuple(sorted(model["elements"][n]["buses"]))].append(n)
    for (ba, bb), group in sorted(groups.items(),
                                  key=lambda kv: (min(length(n) for n in kv[1]), kv[0])):
        side_a = {}   # line -> connection number at bus ba
        for n in group:
            side_a[n] = 0 if model["elements"][n]["buses"][0] == ba else 1
        xs_a = sorted(end(n, side_a[n])[1][0] for n in group)
        xs_b = sorted(end(n, 1 - side_a[n])[1][0] for n in group)
        ya = end(group[0], side_a[group[0]])[1][1]
        yb = end(group[0], 1 - side_a[group[0]])[1][1]
        obst = [c for k, c in bus_boxes.items() if k not in (ba, bb)] + symbol_obst
        routes = _route_group(xs_a, ya, xs_b, yb, obst, used)
        # each line keeps its hook on ba; those on bb are shared out according
        # to the route (they are interchangeable: same bus)
        by_xa = {round(r[0], 6): r for r in routes}
        for n in group:
            xa = end(n, side_a[n])[1][0]
            _, xb, ym = by_xa[round(xa, 6)]
            used += _segments(xa, ya, xb, yb, ym)
            cx = (xa + xb) / 2
            pa = close(ba, _clean([(cx, ym), (xa, ym), (xa, ya)]))
            pb = close(bb, _clean([(cx, ym), (xb, ym), (xb, yb)]))
            out[n] = {"x": cx, "y": ym, "rot": 0,
                      "con": {side_a[n]: pa, 1 - side_a[n]: pb}}
    return out


def _route_group(xs_a, ya, xs_b, yb, obstacles, used):
    """V-H-V routes of a group of parallels between two buses: [(xa, xb, ym)].

    For each possible base lane a layout without internal crossings is built
    and the cheapest is chosen:
    - Z (lanes between the two buses): same order in x at both buses; the line
      on the side the group goes to turns first (lane closer to the upper bus).
    - U (lanes above or below both buses): reversed order (nested); the outer
      pair takes the farthest lane.
    """
    n = len(xs_a)
    step = LINE_STEP
    lo, hi = min(ya, yb) - ROUTE_SLACK, max(ya, yb) + ROUTE_SLACK
    top_y, bottom_y = min(ya, yb), max(ya, yb)
    best = None
    y0 = snap(lo)
    while y0 <= hi:
        routes = None
        if top_y + STUB <= y0 and y0 + (n - 1) * step <= bottom_y - STUB and ya != yb:
            # Z: lanes y0, y0 + step, ... (from the upper bus to the lower one)
            lanes = [y0 + k * step for k in range(n)]
            xt, xo = (xs_a, xs_b) if ya < yb else (xs_b, xs_a)   # upper / lower
            to_right = sum(xo) > sum(xt)
            order = list(range(n - 1, -1, -1)) if to_right else list(range(n))
            lane_of = [None] * n
            for k, i in enumerate(order):
                lane_of[i] = lanes[k]
            routes = []
            for i in range(n):
                xa, xb = (xt[i], xo[i]) if ya < yb else (xo[i], xt[i])
                routes.append((xa, xb, lane_of[i]))
        elif y0 <= top_y - STUB or y0 >= bottom_y + STUB:
            # U: lanes moving away from the buses from y0
            sgn = -1 if y0 < top_y else 1
            lanes = [y0 + sgn * k * step for k in range(n)]
            a_left = sum(xs_a) <= sum(xs_b)
            routes = []
            for i in range(n):
                xa, xb = xs_a[i], xs_b[n - 1 - i]
                outer = i if a_left else n - 1 - i   # 0 = outer pair
                routes.append((xa, xb, lanes[n - 1 - outer]))
        if routes is not None:
            c = sum(_segments_cost(_segments(xa, ya, xb, yb, ym), obstacles, used)
                    for xa, xb, ym in routes)
            if best is None or c < best[0] - 1e-9:
                best = (c, routes)
        y0 += GRID
    return best[1]


def _clean(pts):
    """Remove consecutive repeated points (the first one, the centre, is kept)."""
    out = [pts[0]]
    for q in pts[1:]:
        if abs(q[0] - out[-1][0]) > 1e-9 or abs(q[1] - out[-1][1]) > 1e-9:
            out.append(q)
    if len(out) == 1:
        out.append(pts[-1])
    return out


def metrics(pos: dict, model: dict) -> dict:
    """Quality of a layout (in PF coordinates): length of the lines,
    crossings between connections of different elements, segments that go
    through other buses and overlaps between bus boxes."""
    segs = []   # (element, orient, c, a, b)
    length = 0.0
    for n, p in pos.items():
        if n not in model["elements"]:
            continue
        for pts in p["con"].values():
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                if abs(xa - xb) < 1e-9:
                    segs.append((n, "v", xa, min(ya, yb), max(ya, yb)))
                elif abs(ya - yb) < 1e-9:
                    segs.append((n, "h", ya, min(xa, xb), max(xa, xb)))
                if model["elements"][n]["kind"] == "line":
                    length += math.hypot(xb - xa, yb - ya)
    crossings = 0
    hs = [s for s in segs if s[1] == "h"]
    vs = [s for s in segs if s[1] == "v"]
    for h in hs:
        for v in vs:
            if h[0] != v[0] and h[3] < v[2] < h[4] and v[3] < h[2] < v[4]:
                crossings += 1
    buses = {}
    for b in model["buses"]:
        p = pos[b]
        half = (p.get("sx") or 0) * HALF_BUS
        buses[b] = (p["x"] - half, p["y"] - 1, p["x"] + half, p["y"] + 1)
    over_buses = 0
    for n, o, c, a, bb in segs:
        own = set(model["elements"][n]["buses"])
        for b, box in buses.items():
            if b not in own and _cuts_box((o, c, a, bb), box):
                over_buses += 1
    bends = sum(1 for n, p in pos.items()
                if n in model["elements"] and model["elements"][n]["kind"] == "line"
                and any(abs(a[1] - b[1]) < 1e-9 and abs(a[0] - b[0]) > 1e-9
                        for pts in p["con"].values() for a, b in zip(pts, pts[1:])))
    # overlaps: segments of different elements on the same straight line
    overlaps = 0
    for lst in (hs, vs):
        lst = sorted(lst, key=lambda t: t[2])
        for i, a in enumerate(lst):
            for b in lst[i + 1:]:
                if b[2] - a[2] > 1.0:
                    break
                if a[0] != b[0] and min(a[4], b[4]) - max(a[3], b[3]) > 1.0:
                    overlaps += 1
    # short bends: Z with a short horizontal segment (it could almost be straight)
    short_bends = 0
    for n, p in pos.items():
        if n in model["elements"] and model["elements"][n]["kind"] == "line":
            pts = [q for c in p["con"].values() for q in c]
            xs = {round(q[0], 6) for q in pts}
            if 1 < len(xs) and max(xs) - min(xs) < 30:
                short_bends += 1
    # apparent T junctions between lines (a corner of one on another)
    t_junctions = set()
    line_names = {n for n, el in model["elements"].items() if el["kind"] == "line"}
    line_segs = [t for t in segs if t[0] in line_names]
    for n in line_names:
        if n not in pos:
            continue
        for pts in pos[n]["con"].values():
            for x, y in pts:
                for t in line_segs:
                    if t[0] == n:
                        continue
                    _, o, c, a, b = t
                    if ((o == "v" and abs(x - c) < 1e-6 and a - 1e-6 <= y <= b + 1e-6)
                            or (o == "h" and abs(y - c) < 1e-6 and a - 1e-6 <= x <= b + 1e-6)):
                        t_junctions.add(tuple(sorted((n, t[0]))))
    # lines that leave their bus on the side opposite to their other end
    wrong_side = 0
    for n in line_names:
        if n not in pos or len(pos[n]["con"]) != 2:
            continue
        for k, b in enumerate(model["elements"][n]["buses"]):
            xb, xo = pos[n]["con"][k][-1][0], pos[n]["con"][1 - k][-1][0]
            centre = pos[b]["x"]
            half = (pos[b].get("sx") or 0) * HALF_BUS
            if (xb - centre) * (xo - centre) < 0 and abs(xo - centre) > half:
                wrong_side += 1
    return {"line_length": round(length), "crossings": crossings,
            "segments_over_buses": over_buses, "bends": bends,
            "short_bends": short_bends, "overlaps": overlaps, "t_junctions": len(t_junctions),
            "wrong_side": wrong_side}


def review(pos: dict, model: dict) -> list[str]:
    """List of specific defects of a layout (PF coordinates), to review it
    line by line: lines that leave on the side opposite to their other end,
    avoidable short bends, overlaps and segments over other buses."""
    warnings = []
    buses = {b: pos[b] for b in model["buses"]}
    lines = [n for n, el in model["elements"].items() if el["kind"] == "line"]
    for n in lines:
        el = model["elements"][n]
        p = pos[n]
        ends = {k: p["con"][k][-1] for k in p["con"]}
        if len(ends) != 2:
            continue
        for k, b in enumerate(el["buses"]):
            xb, xo = ends[k][0], ends[1 - k][0]
            centre = buses[b]["x"]
            # the hook is on one side of the centre of its bus and the other
            # end on the other side, beyond the bus itself
            half = (buses[b].get("sx") or 0) * HALF_BUS
            if (xb - centre) * (xo - centre) < 0 and abs(xo - centre) > half:
                warnings.append(f"side: {n} leaves {b} on the opposite side "
                                f"(hook {xb:.0f}, other end {xo:.0f})")
        xs = {round(q[0], 6) for c in p["con"].values() for q in c}
        if 1 < len(xs) and max(xs) - min(xs) < 30:
            warnings.append(f"short bend: {n} (offset {max(xs) - min(xs):.1f})")
    segs = []
    for n in lines:
        for pts in pos[n]["con"].values():
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                if abs(xa - xb) < 1e-9 and abs(ya - yb) > 1e-9:
                    segs.append((n, "v", xa, min(ya, yb), max(ya, yb)))
                elif abs(ya - yb) < 1e-9 and abs(xa - xb) > 1e-9:
                    segs.append((n, "h", ya, min(xa, xb), max(xa, xb)))
    seen = set()
    for i, a in enumerate(segs):
        for b in segs[i + 1:]:
            if (a[0] != b[0] and a[1] == b[1] and abs(a[2] - b[2]) < 1.0
                    and min(a[4], b[4]) - max(a[3], b[3]) > 1.0):
                pair = tuple(sorted((a[0], b[0])))
                if pair not in seen:
                    seen.add(pair)
                    warnings.append(f"overlap: {pair[0]} / {pair[1]}")
    junctions = set()
    for n in lines:
        for pts in pos[n]["con"].values():
            for x, y in pts:
                for m_, o, c, a, b in segs:
                    if m_ != n and ((o == "v" and abs(x - c) < 1e-6 and a - 1e-6 <= y <= b + 1e-6)
                                    or (o == "h" and abs(y - c) < 1e-6 and a - 1e-6 <= x <= b + 1e-6)):
                        junctions.add(tuple(sorted((n, m_))))
    warnings += [f"T junction: {a} / {b}" for a, b in sorted(junctions)]
    for n, o, c, a, b in segs:
        own = set(model["elements"][n]["buses"])
        for bb, p in buses.items():
            half = (p.get("sx") or 0) * HALF_BUS
            box = (p["x"] - half, p["y"] - 1, p["x"] + half, p["y"] + 1)
            if bb not in own and _cuts_box((o, c, a, b), box):
                warnings.append(f"over bus: {n} crosses {bb}")
    return warnings


def rows_of(pos: dict, model: dict) -> dict:
    """{site: row} of an existing layout (PF coordinates): rows by the y of
    the reference bus (132 kV if there is one), from north to south."""
    ref = {}
    for b, d in model["buses"].items():
        s = site_of(b)
        kv = d["kv"] or 0
        if 100 <= kv < 300 or s not in ref:
            if s not in ref or 100 <= kv < 300:
                ref[s] = pos[b]["y"]
    levels = sorted({round(y, 3) for y in ref.values()}, reverse=True)
    return {s: levels.index(round(y, 3)) for s, y in ref.items()}


# ---------------------------------------------------------------------------
# Route only some lines on an existing layout
# ---------------------------------------------------------------------------

PEN_T_JUNCTION = 2 * PEN_CROSSING   # bend or end resting on another connection


def _segs_of(pts):
    out = []
    for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
        if abs(xa - xb) < 1e-9:
            out.append(("v", xa, ya, yb))
        elif abs(ya - yb) < 1e-9:
            out.append(("h", ya, xa, xb))
    return out


def _touches(point, used) -> bool:
    x, y = point
    for o, c, a, b in used:
        a, b = min(a, b), max(a, b)
        if o == "v" and abs(x - c) < 1e-6 and a - 1e-6 <= y <= b + 1e-6:
            return True
        if o == "h" and abs(y - c) < 1e-6 and a - 1e-6 <= x <= b + 1e-6:
            return True
    return False


def free_hooks(pos: dict, bus: str, exclude=(), step: float = LINE_STEP,
               extend: float = 0.0) -> list[float]:
    """Grid x positions inside a TermStrip bus (PF coordinates) at `step` or
    more from any existing hook (last point of each connection that ends at
    the bus), except those of `exclude`. With `extend`, also up to that
    distance outside the ends (extending the bus)."""
    p = pos[bus]
    half = (p.get("sx") or 0) * HALF_BUS
    x0 = p["x"] - half + BUS_MARGIN - extend
    x1 = p["x"] + half - BUS_MARGIN + extend
    taken = [pts[-1][0] for n, q in pos.items() if n not in exclude and n != bus
             for pts in q.get("con", {}).values()
             if pts and abs(pts[-1][1] - p["y"]) < 1e-3
             and p["x"] - half - 1e-6 <= pts[-1][0] <= p["x"] + half + 1e-6]
    xs = []
    x = math.ceil(x0 / GRID - 1e-9) * GRID
    while x <= x1 + 1e-9:
        if all(abs(x - o) >= step - 1e-6 for o in taken):
            xs.append(x)
        x += GRID
    return xs


def _extend(p: dict, x: float) -> dict | None:
    """TermStrip bus `p` extended so that the hook x is inside with
    BUS_MARGIN (sx in sixths, as in build_output); None if it already fits."""
    half = (p.get("sx") or 0) * HALF_BUS
    a, b = p["x"] - half, p["x"] + half
    if a + BUS_MARGIN - 1e-6 <= x <= b - BUS_MARGIN + 1e-6:
        return None
    a, b = min(a, x - BUS_MARGIN), max(b, x + BUS_MARGIN)
    sx = math.ceil((b - a) / 2 / HALF_BUS * 6 - 1e-9) / 6
    # extended only on the side of the hook: the other end does not move
    cx = a + sx * HALF_BUS if x > p["x"] else b - sx * HALF_BUS
    return dict(p, x=cx, sx=sx)


PEN_EXTEND = 2.0    # per unit of length a bus is extended
PEN_BEND = 6.0      # per bend of a route on the grid


def _grid_route(sources, targets, obstacles, used, bounds):
    """Cheapest orthogonal path on the grid (Dijkstra).

    sources / targets: {(i, j): cost} start and end nodes (the end of the
    vertical stub that leaves the bus); paths leave and arrive vertically.
    Cost: PEN_LENGTH per unit, PEN_OBSTACLE per edge that goes through a box,
    PEN_CROSSING when crossing an existing connection, PEN_OVERLAP per unit
    in parallel closer than LINE_STEP to another, PEN_BEND per bend and
    PEN_T_JUNCTION per bend resting on another connection. Returns the list
    of nodes.
    """
    import heapq
    g = GRID
    i0, i1, j0, j1 = bounds
    blocked_h, blocked_v = set(), set()   # edges (i, j) -> (i+1, j) / (i, j) -> (i, j+1)
    for x0, y0, x1, y1 in obstacles:
        for j in range(max(j0, math.floor(y0 / g)), min(j1, math.ceil(y1 / g)) + 1):
            if y0 < j * g < y1:
                for i in range(max(i0, math.floor(x0 / g) - 1), min(i1, math.ceil(x1 / g)) + 1):
                    if i * g < x1 and (i + 1) * g > x0:
                        blocked_h.add((i, j))
        for i in range(max(i0, math.floor(x0 / g)), min(i1, math.ceil(x1 / g)) + 1):
            if x0 < i * g < x1:
                for j in range(max(j0, math.floor(y0 / g) - 1), min(j1, math.ceil(y1 / g)) + 1):
                    if j * g < y1 and (j + 1) * g > y0:
                        blocked_v.add((i, j))
    on_v, on_h = set(), set()         # nodes on vertical / horizontal connections
    near_v, near_h = set(), set()     # parallel edges too close
    r = int(LINE_STEP * 0.9 / g)
    for o, c, a, b in used:
        a, b = min(a, b), max(a, b)
        k = round(c / g)
        ka, kb = math.ceil(a / g - 1e-6), math.floor(b / g + 1e-6)
        for t in range(ka, kb + 1):
            (on_v if o == "v" else on_h).add((k, t) if o == "v" else (t, k))
        for d in range(-r, r + 1):
            for t in range(ka, kb):
                (near_v if o == "v" else near_h).add((k + d, t) if o == "v" else (t, k + d))
    unit = PEN_LENGTH * g

    def edge(i, j, di, dj):
        if di:
            a = (min(i, i + di), j)
            c = unit + PEN_OBSTACLE * (a in blocked_h) + PEN_OVERLAP * g * (a in near_h)
            return c + PEN_CROSSING * ((i + di, j) in on_v)
        a = (i, min(j, j + dj))
        c = unit + PEN_OBSTACLE * (a in blocked_v) + PEN_OVERLAP * g * (a in near_v)
        return c + PEN_CROSSING * ((i, j + dj) in on_h)

    dist, prev, queue = {}, {}, []
    for n, c in sources.items():
        state = (n[0], n[1], 1)
        dist[state] = c
        heapq.heappush(queue, (c, state))
    best = None
    while queue:
        c, state = heapq.heappop(queue)
        if c > dist.get(state, math.inf) or (best and c >= best[0]):
            continue
        i, j, d = state
        if d == 1 and (i, j) in targets:
            total = c + targets[(i, j)]
            if best is None or total < best[0]:
                best = (total, state)
        neighbours = []
        for s in (-1, 1):
            di, dj = (s, 0) if d == 0 else (0, s)
            ni, nj = i + di, j + dj
            if i0 <= ni <= i1 and j0 <= nj <= j1:
                neighbours.append(((ni, nj, d), c + edge(i, j, di, dj)))
        turn = PEN_BEND + PEN_T_JUNCTION * ((i, j) in on_v or (i, j) in on_h)
        neighbours.append(((i, j, 1 - d), c + turn))
        for e, ce in neighbours:
            if ce < dist.get(e, math.inf):
                dist[e], prev[e] = ce, state
                heapq.heappush(queue, (ce, e))
    if best is None:
        raise RuntimeError("no route on the grid")
    nodes, state = [], best[1]
    while state is not None:
        if not nodes or nodes[-1] != state[:2]:
            nodes.append(state[:2])
        state = prev.get(state)
    return nodes[::-1]


def _corners(pts):
    """Remove the aligned intermediate points of an orthogonal polyline."""
    out = [pts[0]]
    for k in range(1, len(pts) - 1):
        a, b, c = out[-1], pts[k], pts[k + 1]
        if not ((abs(a[0] - b[0]) < 1e-9 and abs(b[0] - c[0]) < 1e-9)
                or (abs(a[1] - b[1]) < 1e-9 and abs(b[1] - c[1]) < 1e-9)):
            out.append(b)
    out.append(pts[-1])
    return out


def route_lines(pos: dict, model: dict, names, extend: float = 2 * LINE_STEP) -> dict:
    """Route only the lines `names` on an existing layout (PF coordinates)
    without moving anything else: cheapest orthogonal route on the grid
    (_grid_route) between free hooks of their two buses, with a vertical
    stub of STUB when leaving each bus. If a bus has no room it may be
    extended by up to `extend` at one end (PEN_EXTEND per unit; the new
    stretch cannot touch anything). Returns {name: position} (lines and
    extended buses) in the format of pf_diagram.write().
    """
    def distance(n):
        b0, b1 = model["elements"][n]["buses"]
        return abs(pos[b0]["x"] - pos[b1]["x"]) + abs(pos[b0]["y"] - pos[b1]["y"])

    names = sorted(names, key=distance)   # the short ones first
    fixed = {n: p for n, p in pos.items() if n not in names}
    used = [s for n, p in fixed.items() if n in model["elements"]
            for pts in p["con"].values() for s in _segs_of(pts)]
    bus_boxes = {}
    for b in model["buses"]:
        p = pos[b]
        half = (p.get("sx") or 0) * HALF_BUS
        bus_boxes[b] = (p["x"] - half - 1, p["y"] - 3, p["x"] + half + 1, p["y"] + 3)
    symbol_obst = [(p["x"] - 5, p["y"] - 6, p["x"] + 5, p["y"] + 6)
                   for n, p in fixed.items()
                   if n in model["elements"] and model["elements"][n]["kind"] != "line"]
    all_xs = [q[0] for p in fixed.values() for pts in p.get("con", {}).values() for q in pts]
    all_ys = [q[1] for p in fixed.values() for pts in p.get("con", {}).values() for q in pts]
    all_xs += [c[0] for c in bus_boxes.values()] + [c[2] for c in bus_boxes.values()]
    all_ys += [p["y"] for p in fixed.values()]
    g = GRID
    bounds = (math.floor(min(all_xs) / g) - 6, math.ceil(max(all_xs) / g) + 6,
              math.floor(min(all_ys) / g) - 6, math.ceil(max(all_ys) / g) + 6)
    out = {}
    for n in names:
        ba, bb = model["elements"][n]["buses"]
        taken = dict(fixed, **out)
        obst = list(bus_boxes.values()) + symbol_obst

        def end_cost(b, x):
            q = _extend(taken[b], x)
            if q is None:
                return 0.0
            half0 = (taken[b].get("sx") or 0) * HALF_BUS
            a0, b0 = taken[b]["x"] - half0, taken[b]["x"] + half0
            a1, b1 = q["x"] - q["sx"] * HALF_BUS, q["x"] + q["sx"] * HALF_BUS
            stretch = ("h", q["y"], a1, a0) if a1 < a0 else ("h", q["y"], b0, b1)
            others = [c for k, c in bus_boxes.items() if k != b] + symbol_obst
            clashes = sum(1 for box in others if _cuts_box(stretch, box))
            clashes += sum(1 for o, c, y0, y1 in used
                           if o == "v" and min(stretch[2], stretch[3]) < c < max(stretch[2], stretch[3])
                           and min(y0, y1) < q["y"] < max(y0, y1))
            return PEN_EXTEND * abs(stretch[3] - stretch[2]) + PEN_OBSTACLE * clashes

        def exits(b):
            """{node at the end of the stub: (cost, x)} of the hooks of b."""
            y = taken[b]["y"]
            others = [o for o in obst if o != bus_boxes[b]]
            res = {}
            for x in free_hooks(taken, b, exclude=names, extend=extend):
                base = end_cost(b, x)
                for s in (-1, 1):
                    yt = y + s * STUB
                    c = base + _segments_cost([("v", x, y, yt)], others, used)
                    node = (round(x / g), round(yt / g))
                    if node not in res or c < res[node][0]:
                        res[node] = (c, x)
            if not res:
                raise RuntimeError(f"{n}: no free hooks on {b}")
            return res

        exits_a, exits_b = exits(ba), exits(bb)
        # on the grid, the other buses with slack: no segment closer than STUB
        # to them (do not stick to the bus or to its hooks)
        padded = [(c[0] - GRID, c[1] - STUB + 3.5, c[2] + GRID, c[3] + STUB - 3.5)
                  for k, c in bus_boxes.items() if k not in (ba, bb)]
        own = [c for k, c in bus_boxes.items() if k in (ba, bb)]
        nodes = _grid_route({k: v[0] for k, v in exits_a.items()},
                            {k: v[0] for k, v in exits_b.items()},
                            padded + own + symbol_obst, used, bounds)
        xa, xb = exits_a[nodes[0]][1], exits_b[nodes[-1]][1]
        for b, x in ((ba, xa), (bb, xb)):
            q = _extend(taken[b], x)
            if q is not None:
                out[b] = q
                half = q["sx"] * HALF_BUS
                bus_boxes[b] = (q["x"] - half - 1, q["y"] - 3, q["x"] + half + 1, q["y"] + 3)
        pts = ([(xa, taken[ba]["y"])] + [(i * g, j * g) for i, j in nodes]
               + [(xb, taken[bb]["y"])])
        pts = _corners(pts)
        # symbol centre: grid point halfway along the route
        stretches = [abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(pts, pts[1:])]
        half_len, acc, k = sum(stretches) / 2, 0.0, 0
        while acc + stretches[k] < half_len:
            acc += stretches[k]
            k += 1
        p, q = pts[k], pts[k + 1]
        t = snap(half_len - acc) / stretches[k] if stretches[k] else 0
        centre = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
        con = {0: _clean([centre] + pts[:k + 1][::-1]),
               1: _clean([centre] + pts[k + 1:])}
        ref = next((r for r in con[1] if abs(r[0] - centre[0]) > 1e-6
                    or abs(r[1] - centre[1]) > 1e-6), con[1][-1])
        out[n] = {"x": centre[0], "y": centre[1],
                  "rot": round(_rot(ref[0] - centre[0], ref[1] - centre[1])) % 360,
                  "sx": pos[n].get("sx"), "con": con}
        used += _segs_of(con[0]) + _segs_of(con[1])
    return out


def hidden(model: dict, names=(), res: bool = False) -> list[str]:
    """Symbols to remove from a diagram: the elements `names`, the RES (kind
    'res') if `res` is True, and the buses reached only by those elements
    (they would be left loose)."""
    names = set(names)
    out = {n for n, el in model["elements"].items()
           if (res and el["kind"] == "res") or n in names}
    for b in model["buses"]:
        connected = [n for n, el in model["elements"].items() if b in el["buses"]]
        if connected and all(n in out for n in connected):
            out.add(b)
    return sorted(out)
