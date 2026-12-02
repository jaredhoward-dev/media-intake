#!/usr/bin/env python3
"""The gallery's Map view: where your photos were taken, drawn on a plain SVG with no map tiles at all.

No tile server, no vector tiles, no download and no network: the page gets a frame (a Web-Mercator projection
fitted to the points' bounds), a latitude / longitude graticule, the points clustered into dots sized by how
many items each holds, and your named places (places.py) as labelled markers. Nothing else is drawn, so
nothing about a private photo's location ever leaves the machine.

What the page gets is screen positions (a viewBox of WIDTH x HEIGHT), each cluster's count and its cell's
box ("south,west,north,east", rounded outward to BOX_DECIMALS) for the grid's `bbox=` filter, and the
graticule's labels. Never an item's or a place's own coordinates, nor which ids a cluster holds.

Pure functions, stdlib only; gallery.py calls build() for GET /api/map and inside_box() in App.matches.
docs/gallery.md ("Map"), docs/places.md ("In the gallery").
"""
import functools, math

WIDTH, HEIGHT = 1000, 600  # the SVG's viewBox
PAD = 44  # viewBox units kept clear round the points (not a multiple of CELL: an outer point never sits on a cell edge)
CELL = 40  # viewBox units: the points in one CELL x CELL square make one cluster
MIN_SPAN = 0.01  # degrees: the smallest span drawn, so one spot (or a few metres) isn't blown up to fill the map
LAT_MAX = 85.05112878  # Web Mercator's edge
BOX_DECIMALS = 5  # a cluster box's precision (about a metre), rounded outward so it holds every point it drew
GRID_LINES = 6  # at most this many graticule lines each way
STEPS = (0.0001, 0.0002, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 45, 90)


# ---------------------------------------------------------------- projection
def merc_y(lat):
    """Web-Mercator northing in degree units (equal to longitude's scale at the equator)."""
    lat = max(-LAT_MAX, min(LAT_MAX, lat))
    return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def merc_lat(y):
    return math.degrees(2 * math.atan(math.exp(math.radians(y))) - math.pi / 2)


def norm_lon(lon):
    """A longitude in -180..180 (180 stays 180)."""
    return lon if -180 <= lon <= 180 else (lon + 180) % 360 - 180


class Frame:
    """A Web-Mercator projection fitted to points (lat, lon): equal scale both ways, centred in the viewBox.

    When the points sit either side of the 180th meridian (the span is shorter going across it), longitudes
    are unwrapped to 0..360 so the map isn't stretched round the whole world."""

    def __init__(self, points, width=WIDTH, height=HEIGHT, pad=PAD):
        if not points:
            raise ValueError("a frame needs at least one point")
        self.width, self.height = width, height
        lons = [lon for _, lon in points]
        east = [lon % 360 for lon in lons]
        self.wrap = max(east) - min(east) < max(lons) - min(lons)
        xs = east if self.wrap else lons
        ys = [merc_y(lat) for lat, _ in points]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        sx, sy = max(x1 - x0, MIN_SPAN), max(y1 - y0, MIN_SPAN)
        self.k = min((width - 2 * pad) / sx, (height - 2 * pad) / sy)  # viewBox units per degree

    def unwrap(self, lon):
        return lon % 360 if self.wrap else lon

    def xy(self, lat, lon):
        return (self.width / 2 + (self.unwrap(lon) - self.cx) * self.k,
                self.height / 2 - (merc_y(lat) - self.cy) * self.k)

    def lon_at(self, x):
        """The unwrapped longitude at x (0..360 when wrapped; norm_lon() for a real one)."""
        return self.cx + (x - self.width / 2) / self.k

    def lat_at(self, y):
        return merc_lat(self.cy - (y - self.height / 2) / self.k)

    def shows(self, lat, lon):
        x, y = self.xy(lat, lon)
        return 0 <= x <= self.width and 0 <= y <= self.height


# ---------------------------------------------------------------- clusters
def radius(n):
    """A dot's radius for n items: 6 for one, growing with log2(n), never more than half a cell."""
    return round(min(CELL / 2, 6 + 3 * math.log2(max(1, n))), 1)


def _down(v):
    return math.floor(v * 10 ** BOX_DECIMALS) / 10 ** BOX_DECIMALS


def _up(v):
    return math.ceil(v * 10 ** BOX_DECIMALS) / 10 ** BOX_DECIMALS


def fmt_box(s, w, n, e):
    return ",".join(f"{v:.{BOX_DECIMALS}f}".rstrip("0").rstrip(".") for v in (s, w, n, e))


def cell_box(frame, cx, cy):
    """The box ("s,w,n,e") of the cell at column cx, row cy, rounded outward. West > east: it crosses 180."""
    x0, x1 = cx * CELL, (cx + 1) * CELL
    y0, y1 = cy * CELL, (cy + 1) * CELL
    s, n = max(-90.0, _down(frame.lat_at(y1))), min(90.0, _up(frame.lat_at(y0)))
    w, e = frame.lon_at(x0), frame.lon_at(x1)
    if e - w >= 360:
        w, e = -180.0, 180.0
    elif frame.wrap:  # 0..360 back to -180..180: a cell across 180 comes out with west > east
        w, e = max(-180.0, _down(norm_lon(w))), min(180.0, _up(norm_lon(e)))
    else:  # a frame that doesn't wrap holds no point past +-180: the cell stops there
        w, e = max(-180.0, _down(w)), min(180.0, _up(e))
    return fmt_box(s, w, n, e)


def cluster(points, frame):
    """[dict(x, y, r, n, box)]: points (lat, lon) grouped by CELL x CELL square, each dot at its points' mean
    position; biggest first (then top to bottom, left to right), so small dots draw over big ones."""
    cells = {}
    for lat, lon in points:
        x, y = frame.xy(lat, lon)
        c = cells.setdefault((math.floor(x / CELL), math.floor(y / CELL)), [0, 0.0, 0.0])
        c[0] += 1
        c[1] += x
        c[2] += y
    out = [dict(x=round(sx / n, 1), y=round(sy / n, 1), r=radius(n), n=n, box=cell_box(frame, cx, cy))
           for (cx, cy), (n, sx, sy) in cells.items()]
    out.sort(key=lambda c: (-c["n"], c["y"], c["x"]))
    return out


# ---------------------------------------------------------------- the grid filter (bbox=)
@functools.lru_cache(maxsize=64)
def parse_box(text):
    """"s,w,n,e" in degrees as a tuple, or None (not four numbers, out of range, or south above north).
    West greater than east is a box across the 180th meridian."""
    try:
        v = tuple(float(x) for x in str(text).split(","))
    except ValueError:
        return None
    if len(v) != 4 or not all(math.isfinite(x) for x in v):
        return None
    s, w, n, e = v
    if not (-90 <= s <= n <= 90 and -180 <= w <= 180 and -180 <= e <= 180):
        return None
    return v


def inside_box(gps, text):
    """True when gps (lat, lon) is inside the box (edges included). No GPS, or a bad box: False."""
    box = parse_box(text)
    if gps is None or box is None:
        return False
    s, w, n, e = box
    lat, lon = gps
    if not s <= lat <= n:
        return False
    return w <= lon <= e if w <= e else (lon >= w or lon <= e)


# ---------------------------------------------------------------- graticule
def step_for(span):
    """The smallest STEPS value giving at most GRID_LINES lines over span degrees."""
    for s in STEPS:
        if span / s <= GRID_LINES:
            return s
    return STEPS[-1]


def label(v, step, pos, neg):
    d = max(0, -math.floor(math.log10(step) + 1e-9)) if step < 1 else 0
    v = round(v, d)
    if v == 0:
        return f"{0:.{d}f}°"
    return f"{abs(v):.{d}f}°{pos if v > 0 else neg}"


def graticule(frame):
    """[dict(x1, y1, x2, y2, tx, ty, label)]: meridians and parallels at a round step, labelled at the edges."""
    out = []
    w, h = frame.width, frame.height
    west, east = frame.lon_at(0), frame.lon_at(w)
    st = step_for(east - west)
    i = math.ceil(west / st - 1e-9)
    while i * st <= east + 1e-9:
        v = i * st
        x = round((v - frame.cx) * frame.k + w / 2, 1)
        out.append(dict(x1=x, y1=0, x2=x, y2=h, tx=round(x + 3, 1), ty=h - 4, label=label(norm_lon(v), st, "E", "W")))
        i += 1
    south, north = frame.lat_at(h), frame.lat_at(0)
    st = step_for(north - south)
    i = math.ceil(south / st - 1e-9)
    while i * st <= north + 1e-9:
        v = i * st
        if abs(v) <= LAT_MAX:
            y = round(frame.xy(v, frame.cx)[1], 1)
            out.append(dict(x1=0, y1=y, x2=w, y2=y, tx=4, ty=round(y - 3, 1), label=label(v, st, "N", "S")))
        i += 1
    return out


# ---------------------------------------------------------------- the page's map
def build(points, places=()):
    """GET /api/map's body: points [(lat, lon)] (the items to draw), places [(name, lat, lon)] (your named
    places; only those inside the frame are drawn). dict(width, height, n, clusters, places, grid)."""
    pts = [(lat, lon) for lat, lon in points]
    if not pts:
        return dict(width=WIDTH, height=HEIGHT, n=0, clusters=[], places=[], grid=[])
    frame = Frame(pts)
    marks = []
    for name, lat, lon in places:
        if frame.shows(lat, lon):
            x, y = frame.xy(lat, lon)
            marks.append(dict(name=name, x=round(x, 1), y=round(y, 1)))
    marks.sort(key=lambda m: (m["y"], m["x"], m["name"]))
    return dict(width=WIDTH, height=HEIGHT, n=len(pts), clusters=cluster(pts, frame), places=marks,
                grid=graticule(frame))
