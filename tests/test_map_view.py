#!/usr/bin/env python3
"""The gallery's Map view (map_view.py): the projection, the clusters and their boxes, the graticule, the bbox
filter, and the page wiring (no tiles, no external URL, the CSP still allowing only this server). Made-up points
in mid-ocean only, throwaway HOME for the gallery parts.

  python3 -I -m unittest discover -s tests -p test_map_view.py
"""
import json, math, os, re, subprocess, sys, tempfile, shutil, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import map_view as M  # noqa: E402
import review_ui  # noqa: E402

support.check_hermetic()
P = (12.53717, -40.48263)  # a made-up spot in the middle of the Atlantic (not round: graticule labels are)


def north(pt, metres):
    return pt[0] + math.degrees(metres / 6371008.8), pt[1]


class ProjectionTest(unittest.TestCase):
    def test_mercator_round_trip_and_clamp(self):
        for lat in (-80, -12.5, 0, 33.3, 80):
            self.assertAlmostEqual(M.merc_lat(M.merc_y(lat)), lat, places=9)
        self.assertEqual(M.merc_y(90), M.merc_y(M.LAT_MAX))
        self.assertAlmostEqual(M.merc_y(0), 0)

    def test_frame_fits_every_point_inside_the_padding(self):
        pts = [P, (13.1, -41.0), (12.6, -40.3), (-5.2, -30.1)]
        f = M.Frame(pts)
        xs, ys = zip(*(f.xy(*p) for p in pts))
        self.assertGreaterEqual(min(xs), M.PAD - 1e-6)
        self.assertLessEqual(max(xs), M.WIDTH - M.PAD + 1e-6)
        self.assertGreaterEqual(min(ys), M.PAD - 1e-6)
        self.assertLessEqual(max(ys), M.HEIGHT - M.PAD + 1e-6)
        self.assertTrue(math.isclose(max(xs) - min(xs), M.WIDTH - 2 * M.PAD) or
                        math.isclose(max(ys) - min(ys), M.HEIGHT - 2 * M.PAD), "fitted on one axis")
        self.assertLess(f.xy(13.1, -41.0)[1], f.xy(-5.2, -30.1)[1], "north is up")
        self.assertLess(f.xy(13.1, -41.0)[0], f.xy(-5.2, -30.1)[0], "west is left")
        for x, y in ((0, 0), (500, 300), (999, 599)):
            lat, lon = f.lat_at(y), f.lon_at(x)
            self.assertTrue(all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(f.xy(lat, lon), (x, y))))

    def test_one_point_is_centred_not_blown_up(self):
        f = M.Frame([P])
        self.assertEqual(tuple(round(v, 6) for v in f.xy(*P)), (M.WIDTH / 2, M.HEIGHT / 2))
        self.assertLessEqual(f.k, (M.HEIGHT - 2 * M.PAD) / M.MIN_SPAN + 1e-9)
        with self.assertRaises(ValueError):
            M.Frame([])

    def test_antimeridian_wraps_instead_of_spanning_the_world(self):
        f = M.Frame([(10, 179.9), (10.2, -179.8)])
        self.assertTrue(f.wrap)
        (x1, _), (x2, _) = f.xy(10, 179.9), f.xy(10.2, -179.8)
        self.assertLess(x1, x2, "east of 180 is drawn to the right")
        self.assertTrue(M.Frame([(10, 170), (10, -170.5)]).wrap)
        self.assertFalse(M.Frame([(0, -10), (0, 10)]).wrap)


class ClusterTest(unittest.TestCase):
    def test_close_points_merge_far_ones_dont(self):
        pts = [P, north(P, 50), north(P, 100), (13.1, -41.0), (12.6, -40.3)]
        f = M.Frame(pts)
        cs = M.cluster(pts, f)
        self.assertEqual(sorted(c["n"] for c in cs), [1, 1, 3])
        self.assertEqual(cs[0]["n"], 3, "biggest first")
        self.assertEqual(sum(c["n"] for c in cs), len(pts))
        self.assertGreater(cs[0]["r"], cs[-1]["r"], "a dot grows with its count")

    def test_radius_grows_and_is_capped(self):
        self.assertEqual(M.radius(1), 6)
        self.assertLess(M.radius(2), M.radius(8))
        self.assertEqual(M.radius(10 ** 9), M.CELL / 2)

    def test_each_box_holds_exactly_its_clusters_points(self):
        pts = [P, north(P, 40), north(P, 3000), north(P, 9000), (12.55, -40.45), (12.7, -40.9), (12.51, -40.6)]
        f = M.Frame(pts)
        for c in M.cluster(pts, f):
            inside = [p for p in pts if M.inside_box(p, c["box"])]
            self.assertEqual(len(inside), c["n"], c)

    def test_box_across_the_antimeridian(self):
        pts = [(10, 179.99), (10.001, -179.995), (10.3, -179.6)]
        f = M.Frame(pts)
        cs = M.cluster(pts, f)
        self.assertEqual(sum(c["n"] for c in cs), 3)
        for c in cs:
            self.assertEqual(sum(M.inside_box(p, c["box"]) for p in pts), c["n"], c)
        self.assertTrue(any(M.parse_box(c["box"])[1] > M.parse_box(c["box"])[3] for c in cs),
                        "a cell across 180 has west > east")

    def test_box_never_states_a_point(self):
        """A cluster's box is its cell's edges, never a point's own coordinates."""
        pts = [P, (13.1, -41.0), (12.6, -40.3)]
        f = M.Frame(pts)
        for c in M.cluster(pts, f):
            for v in M.parse_box(c["box"]):
                for lat, lon in pts:
                    self.assertNotAlmostEqual(v, lat, places=4)
                    self.assertNotAlmostEqual(v, lon, places=4)


class BoxTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(M.parse_box("1,2,3,4"), (1.0, 2.0, 3.0, 4.0))
        self.assertEqual(M.parse_box("1,170,3,-170"), (1.0, 170.0, 3.0, -170.0))
        for bad in ("", "1,2,3", "1,2,3,4,5", "x,2,3,4", "nan,2,3,4", "3,2,1,4", "-91,0,0,1", "0,-181,1,1",
                    "0,0,1,inf", None):
            self.assertIsNone(M.parse_box(bad), bad)

    def test_inside(self):
        self.assertTrue(M.inside_box((2, 3), "1,2,3,4"))
        self.assertTrue(M.inside_box((1, 2), "1,2,3,4"), "edges count")
        self.assertFalse(M.inside_box((0.9, 3), "1,2,3,4"))
        self.assertFalse(M.inside_box((2, 4.1), "1,2,3,4"))
        self.assertTrue(M.inside_box((2, 179), "1,170,3,-170"))
        self.assertTrue(M.inside_box((2, -175), "1,170,3,-170"))
        self.assertFalse(M.inside_box((2, 0), "1,170,3,-170"))
        self.assertFalse(M.inside_box(None, "1,2,3,4"), "no GPS: never inside")
        self.assertFalse(M.inside_box((2, 3), "junk"), "a bad box matches nothing")


class GraticuleTest(unittest.TestCase):
    def test_step(self):
        self.assertEqual(M.step_for(1.0), 0.2)
        self.assertEqual(M.step_for(0.003), 0.0005)
        self.assertEqual(M.step_for(400), 90)

    def test_labels(self):
        self.assertEqual(M.label(12.6, 0.2, "N", "S"), "12.6°N")
        self.assertEqual(M.label(-40.5, 0.5, "E", "W"), "40.5°W")
        self.assertEqual(M.label(0, 1, "N", "S"), "0°")
        self.assertEqual(M.label(30, 15, "N", "S"), "30°N")
        self.assertEqual(M.label(12.0005, 0.0005, "N", "S"), "12.0005°N")

    def test_lines_inside_the_box_and_few(self):
        f = M.Frame([P, (13.1, -41.0)])
        g = M.graticule(f)
        vert = [l for l in g if l["x1"] == l["x2"]]
        horiz = [l for l in g if l["y1"] == l["y2"]]
        self.assertTrue(vert and horiz)
        self.assertLessEqual(len(vert), M.GRID_LINES + 1)
        self.assertLessEqual(len(horiz), M.GRID_LINES + 1)
        for l in vert:
            self.assertTrue(0 <= l["x1"] <= M.WIDTH and l["label"].endswith("W"), l)
        for l in horiz:
            self.assertTrue(0 <= l["y1"] <= M.HEIGHT and l["label"].endswith("N"), l)


class BuildTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(M.build([]), dict(width=M.WIDTH, height=M.HEIGHT, n=0, clusters=[], places=[], grid=[]))

    def test_places_in_frame_only_and_no_coordinates_out(self):
        pts = [P, north(P, 80), (13.13371, -41.02791)]
        d = M.build(pts, [("Zebracove", *P), ("Faraway", 50.0, 50.0)])
        self.assertEqual([p["name"] for p in d["places"]], ["Zebracove"])
        self.assertEqual(d["n"], 3)
        self.assertEqual(set(d["places"][0]), {"name", "x", "y"})
        self.assertEqual({k for c in d["clusters"] for k in c}, {"x", "y", "r", "n", "box"}, "no ids, no points")
        raw = json.dumps(d)
        for lat, lon in pts:
            for v in (lat, lon):
                self.assertNotIn(f"{abs(v):.4f}", raw, "no point's coordinate")


# ---------------------------------------------------------------- the gallery: page, matches, /api/map's body
EXTERNAL = re.compile(r"(?:https?:)?//[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+[/:]|\{z\}/\{x\}/\{y\}", re.I)


class PageTest(unittest.TestCase):
    def setUp(self):
        import gallery
        self.g = gallery
        self.page = gallery.PAGE

    def test_no_external_url_or_tiles(self):
        hits = [m.group(0) for m in EXTERNAL.finditer(self.page)]
        self.assertEqual(hits, [], "the page names no remote server and no tile template")
        self.assertNotRegex(self.page, r"https?://", "no absolute URL at all (the SVG namespace comes from the DOM)")
        js = self.page[self.page.index("function renderMap"):]
        js = js[:js.index("\n// ------")]
        self.assertNotRegex(js, r"https?:|\bsrc\b|<img|url\(|\{z\}|/tiles?/", "the map draws, it never loads")
        self.assertIn('api("/api/map")', js)

    def test_csp_forbids_remote_fetches(self):
        csp = dict(d.strip().split(" ", 1) for d in review_ui.CSP.split(";"))
        self.assertEqual(csp["default-src"], "'none'")
        for k in ("img-src", "connect-src", "media-src"):
            self.assertEqual(csp[k], "'self'", k)
        self.assertNotIn("http", review_ui.CSP)
        self.assertNotIn("*", review_ui.CSP)

    def test_wiring(self):
        p = self.page
        self.assertIn('data-v="map"', p)
        self.assertLess(p.index('<div id="plsec">'), p.index('data-v="map"'), "the Map sits in Places")
        self.assertLess(p.index('data-v="map"'), p.index('<div id="pllist">'))
        self.assertIn('"bbox"]', p[p.index("const ACTIVE="):p.index("\n", p.index("const ACTIVE="))])
        self.assertIn('if(v==="map"){renderMap(P);return}', p)
        self.assertEqual(self.g.WORDS["view"]["map"], "Map")
        self.assertIn("bbox", self.g.WORDS["filter"])
        self.assertIn("p.name)", p[p.index("function renderMap"):], "a place's name goes in as text")
        self.assertNotIn("innerHTML", p[p.index("function renderMap"):p.index("function renderMap") + 3000])


DRIVER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import gallery
def item(path, gps, gone=False):
    return dict(path=path, gps=gps, gone=gone, tags=[], media="photo", project="", source="", place="",
                myplaces=[], labels=[], mine=[], date="2026-11-08", ctime=0, fav=False, ai_trash=None,
                ai_keep=False, used=[])
pts = json.loads(sys.argv[2])
items = [item(f"/lib/{n}.jpg", tuple(g) if g else None, gone) for n, g, gone in pts]
app = gallery.App(items)
class St: places = {"a": dict(name="Zebracove", lat=12.53717, lon=-40.48263, radius=150)}
app.place_store = lambda quiet=False: St
d = app.map_data()
out = dict(map=d, matches={})
for c in d["clusters"]:
    out["matches"][c["box"]] = sorted(it["path"] for it in items if app.matches(it, {"bbox": c["box"]}))
out["kind"] = sorted(it["path"] for it in items if app.matches(it, {"bbox": d["clusters"][0]["box"], "kind": "video"}))
out["bad"] = sum(app.matches(it, {"bbox": "nonsense"}) for it in items)
print(json.dumps(out))
"""


class GalleryMapTest(unittest.TestCase):
    def test_map_data_and_bbox_filter(self):
        home = tempfile.mkdtemp(prefix="map-view-")
        self.addCleanup(shutil.rmtree, home, True)
        env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=os.path.join(home, "state"),
                   PHOTO_LIBRARY=os.path.join(home, "lib"))
        pts = [["a", P, False], ["b", north(P, 60), False], ["far", (13.13371, -41.02791), False],
               ["gone", north(P, 30), True], ["nogps", None, False]]
        r = subprocess.run([sys.executable, "-I", "-c", DRIVER, support.PKG, json.dumps(pts)], env=env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        d = out["map"]
        self.assertEqual((d["n"], d["without"]), (3, 1), "a gone item is never drawn or counted")
        self.assertEqual([p["name"] for p in d["places"]], ["Zebracove"])
        self.assertEqual(sorted(c["n"] for c in d["clusters"]), [1, 2])
        self.assertEqual(sorted(out["matches"].values()), [["/lib/a.jpg", "/lib/b.jpg"], ["/lib/far.jpg"]],
                         "a dot's box lists its live items, never the gone one or one without GPS")
        self.assertEqual(out["kind"], [], "bbox narrows with every other filter")
        self.assertEqual(out["bad"], 0)
        raw = json.dumps(d)
        self.assertNotIn("/lib/", raw, "no path on the map")
        for v in (P[0], abs(P[1]), 13.1337, 41.0279):
            self.assertNotIn(f"{v:.4f}", raw, "no item's or place's coordinate")


if __name__ == "__main__":
    unittest.main()
