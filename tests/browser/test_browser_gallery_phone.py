#!/usr/bin/env python3
"""The gallery on a phone in headless Chromium: a tap at a tile's centre opens it, the month heading above the
checkboxes, two columns in Suggested junk.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_phone.py

On a 390 px phone with touch (and a 360 px one at the smallest thumbnail size): every tile is at least 96 px
wide, so its corner taps (the checkbox, the star and Share, ×N; 44 px each) leave its centre clear; a tap at
the centre lands on the photo and opens the large view without ticking the tile, and the checkbox's corner
still ticks it without opening anything. The month heading: at rest it ends above the first row's checkboxes,
and scrolled, it sticks under the header and paints over the checkboxes of the tiles passing beneath it (a
tile is its own stacking context). Suggested junk lays its tiles out in two columns, each tile's Keep and
Trash inside it.

Synthetic images in a throwaway HOME (tests/test_gallery_bursts.py's BURST_LIBRARY, a month of plain fillers
so the grid scrolls, two more suggested as junk); originals are compared by sha256 at the end. Every test also
fails on an uncaught page error.
"""
import os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (fixtures and the server wrapper only)
import test_gallery_bursts as GB  # noqa: E402  (the burst library)

PHONE = dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
SMALL_PHONE = dict(viewport={"width": 360, "height": 740}, is_mobile=True, has_touch=True)
JUNK = ("junk-a.jpg", "junk-b.jpg")
FILLERS = 30
MIN_TILE = 96

# What lies at the tile's centre and 8 px from it each way: the selector of anything there that is a control of
# its own (the checkbox's hit area, a button) or not inside the tile; [] when every point is on the photo.
CENTRE_HITS = """t => { const r = t.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, d = 8;
  return [[0, 0], [-d, 0], [d, 0], [0, -d], [0, d], [-d, -d], [d, -d], [-d, d], [d, d]].map(([x, y]) => {
    const h = document.elementFromPoint(cx + x, cy + y);
    if (!h || !t.contains(h)) return 'outside the tile at ' + [x, y];
    const c = h.closest('.ckw,button,input,a');
    return c && t.contains(c) ? (c.className || c.tagName) + ' at ' + [x, y] : null }).filter(Boolean) }"""


def dated_filler(p, colour, date):
    G.img(p, colour)
    G.raw_xmp(p, ["Project|Personal"])
    with open(p + ".xmp") as f:
        x = f.read()
    with open(p + ".xmp", "w") as f:
        f.write(x.replace("<rdf:Description rdf:about=''", "<rdf:Description rdf:about='' "
                          f"xmlns:exif='http://ns.adobe.com/exif/1.0/' exif:DateTimeOriginal='{date}'", 1))


class GalleryPhoneBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-phone-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        self.state = os.path.join(home, ".local/share/media-intake")
        self.lib = os.path.join(home, "Pictures/library")
        os.makedirs(self.state)
        self.env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.errors = []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))
        self.path = GB.burst_library(self.lib, self.state)
        for k in range(FILLERS):  # the newest month, tall enough to scroll under its heading
            n = f"fill-{k:02d}.jpg"
            p = self.path[n] = os.path.join(self.lib, "2026/2026-12", n)
            dated_filler(p, (20 + 7 * k, 120, 80), f"2026-12-01T{10 + k // 60:02d}:{k % 60:02d}:00")
        for k, n in enumerate(JUNK):
            p = self.path[n] = os.path.join(self.lib, "2026/2026-10", n)
            G.img(p, (200, 40 + 60 * k, 40))
            G.raw_xmp(p, ["Project|Personal", "Review|maybe-trash"])
        self.orig = {n: G.sha(p) for n, p in self.path.items()}
        self.addCleanup(self.assert_originals)
        self.srv = G.Server(self.env)
        self.addCleanup(self.srv.stop)

    def assert_originals(self):
        for n, p in self.path.items():
            self.assertEqual(G.sha(p), self.orig[n], f"{n} was written or deleted")

    def page(self, size):
        ctx = self.browser.new_context(**size)
        ctx.set_default_timeout(B.STEP_MS)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, self.srv)
        return page

    def tile(self, page, n):
        return page.locator(f'[data-item="{n}"]')

    def assert_centres_clear(self, page, what):
        tiles = page.locator("[data-item]:visible")
        B.expect(tiles.first).to_be_visible()
        for t in tiles.all()[:8]:
            n = t.get_attribute("data-item")
            with self.subTest(size=what, tile=n):
                t.scroll_into_view_if_needed()
                self.assertGreaterEqual(t.bounding_box()["width"], MIN_TILE - 0.5, f"{n}: a tile narrower than {MIN_TILE} px")
                self.assertEqual(t.evaluate(CENTRE_HITS), [], f"{n}: a corner control reaches the tile's centre")

    # ------------------------------------------------------------ a tap at the centre opens
    def test_a_tap_at_the_centre_opens_and_the_corner_ticks(self):
        page = self.page(PHONE)
        self.assert_centres_clear(page, "390 px")
        t = self.tile(page, "lone.jpg")
        t.scroll_into_view_if_needed()
        box = t.bounding_box()
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        viewer = page.get_by_role("dialog", name="Item")
        B.expect(viewer).to_have_attribute("data-current", "lone.jpg")
        B.expect(t.locator(".ck")).not_to_be_checked()
        B.expect(page.get_by_role("toolbar", name="Selection actions")).to_be_hidden()
        page.keyboard.press("Escape")
        B.expect(viewer).to_be_hidden()
        # the checkbox's corner still ticks it, and opens nothing
        box = t.locator(".ckw").bounding_box()
        page.touchscreen.tap(box["x"] + 6, box["y"] + 6)
        B.expect(t.locator(".ck")).to_be_checked()
        B.expect(viewer).to_be_hidden()
        B.expect(page.get_by_role("toolbar", name="Selection actions")).to_be_visible()

    def test_the_smallest_tiles_on_a_small_phone_keep_their_centre_clear(self):
        page = self.page(SMALL_PHONE)
        page.locator("#tsize").fill("80")  # the slider's least
        self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--tile').trim()"), "80px")
        self.assert_centres_clear(page, "360 px at 80")

    # ------------------------------------------------------------ the month heading
    def test_the_month_heading_sits_above_the_checkboxes(self):
        page = self.page(PHONE)
        h = page.locator("h2.month").first
        B.expect(h).to_be_visible()
        first = page.locator("[data-item]:visible").first
        # at rest: the heading ends above the first row's checkboxes
        self.assertLessEqual(h.bounding_box()["y"] + h.bounding_box()["height"],
                             first.locator(".ckw").bounding_box()["y"] + 0.5, "the heading overlaps the first checkboxes")
        # scrolled: a row of the month passes beneath the stuck heading, which stays on top of its checkboxes
        hh = page.evaluate("parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--hh'))")
        hb = h.bounding_box()
        row = page.locator("[data-item]:visible").nth(9)  # the fourth row at three columns, the fifth at two
        top = page.evaluate("t => t.getBoundingClientRect().top + scrollY", row.element_handle())
        mid = hh + hb["height"] / 2
        page.evaluate("y => scrollTo(0, y)", top - mid + 10)
        B.expect(h).to_be_in_viewport()
        got = page.evaluate("""([h, hh, mid]) => { const r = h.getBoundingClientRect();
          const xs = [...document.querySelectorAll('[data-item] .ckw')].map(c => c.getBoundingClientRect())
            .filter(c => c.top <= mid && c.bottom >= mid).map(c => c.left + c.width / 2);
          return {top: r.top, pos: getComputedStyle(h).position, under: xs.length,
            over: xs.filter(x => { const e = document.elementFromPoint(x, mid); return !(e && h.contains(e)) }).map(Math.round),
            header: (() => { const e = document.elementFromPoint(r.left + 4, r.top + 2); return !!(e && e.closest('#top')) })()} }""",
                            [h.element_handle(), hh, mid])
        self.assertEqual(got["pos"], "sticky")
        self.assertAlmostEqual(got["top"], hh, delta=1, msg="the stuck heading isn't right under the header")
        self.assertFalse(got["header"], "the header covers the heading")
        self.assertGreater(got["under"], 0, "no checkbox passed beneath the heading: the test scrolled too far or too little")
        self.assertEqual(got["over"], [], "a checkbox paints over the month heading")

    # ------------------------------------------------------------ Suggested junk
    def test_suggested_junk_shows_two_columns(self):
        for size in (PHONE, SMALL_PHONE):
            with self.subTest(width=size["viewport"]["width"]):
                page = self.page(size)
                page.get_by_role("navigation", name="Views").get_by_role("button", name="Suggested junk").tap()
                B.expect(page.locator("#vtitle")).to_have_text("Suggested junk")
                grid = page.locator("#list .grid").first
                B.expect(grid).to_be_visible()
                cols = grid.evaluate("g => getComputedStyle(g).gridTemplateColumns.split(' ').length")
                self.assertEqual(cols, 2)
                a, b = (t.bounding_box() for t in page.locator("[data-item]:visible").all()[:2])
                self.assertAlmostEqual(a["y"], b["y"], delta=1, msg="the first two tiles are not on one row")
                self.assertLess(a["x"] + a["width"], b["x"] + 0.5)
                for t in page.locator("[data-item]:visible").all()[:2]:
                    tb = t.bounding_box()
                    for btn in t.locator(".dec .btn").all():
                        bb = btn.bounding_box()
                        self.assertGreaterEqual(bb["height"], 44 - 0.5)
                        self.assertGreaterEqual(bb["x"], tb["x"] - 0.5)
                        self.assertLessEqual(bb["x"] + bb["width"], tb["x"] + tb["width"] + 0.5, "Keep / Trash outside the tile")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), size["viewport"]["width"],
                                     "the view scrolls sideways")


if __name__ == "__main__":
    import unittest
    unittest.main()
