#!/usr/bin/env python3
"""The gallery's Map view (map_view.py, GET /api/map), in headless Chromium, on synthetic photos and made-up
points in mid-ocean in a throwaway HOME.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_map.py

Covered: the Map entry under Places draws a dot for the items with GPS (two close together as one dot of 2, one
4 km away as its own) and says how many have no location; a click on a dot (or Enter on it) opens the grid on
that dot's items with a Map chip, titled Map; clearing the chip, or Library in the sidebar, returns the whole
library. No request leaves 127.0.0.1 (every request is routed through a check that aborts any other host), no
native dialog, no page error. Needs exiftool (the sidecars' GPS is written with it, as test_places.py does).

Hooks: .nv[data-v=map|lib], #map svg g.mcl (role=button, aria-label "Show the N items here"), #chips .chip (.x),
#vtitle, #list [data-item] tiles.
"""
import os, shutil, sys, tempfile
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper)
import test_places as T  # noqa: E402  (sidecars with GPS, made-up points)

ALL = ["a.jpg", "b.jpg", "far.jpg", "n.jpg"]


class GalleryMapBrowserTest(B.BrowserCase):
    def setUp(self):
        if not shutil.which("exiftool"):
            self.skipTest("exiftool is not installed (the sidecars' GPS is written with it)")
        self.tmp = tempfile.mkdtemp(prefix="gallery-map-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        lib = os.path.join(self.home, "Pictures/library")
        os.makedirs(self.state)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=lib,
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        L = lambda n: os.path.join(lib, "2026/2026-11", n)  # noqa: E731
        T.sidecar(L("a.jpg"), [], gps=T.north(T.P, 10), date="2026:11:08 19:00:00")
        T.sidecar(L("b.jpg"), [], gps=T.north(T.P, 80), date="2026:11:08 18:00:00")
        T.sidecar(L("far.jpg"), [], gps=T.north(T.P, 4000), date="2026:11:08 12:00:00")
        T.sidecar(L("n.jpg"), [], date="2026:11:08 11:00:00")  # no GPS: never on the map
        self.server = G.Server(self.env)
        self.addCleanup(self.server.stop)
        self.native, self.errors, self.outside = [], [], []

    def page(self):
        page = self.new_page()
        page.route("**/*", self.only_here)
        page.on("dialog", lambda d: (self.native.append(d.message), d.dismiss()))
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.addCleanup(lambda: self.assertEqual(self.outside, [], "a request left 127.0.0.1"))
        self.addCleanup(lambda: self.assertEqual(self.native, [], "a native dialog fired"))
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))
        self.open(page, self.server)
        B.expect(page.locator("#list [data-item]")).to_have_count(len(ALL))
        return page

    def only_here(self, route):
        u = urlsplit(route.request.url)
        if u.scheme in ("http", "https", "ws", "wss") and u.hostname != "127.0.0.1":
            self.outside.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    def names(self, page):
        return sorted(page.locator("#list [data-item]").evaluate_all("ts => ts.map(t => t.dataset.item)"))

    def to_map(self, page):
        page.locator('.nv[data-v="map"]').click()
        box = page.locator("#map")
        B.expect(box.locator("h2")).to_have_text("Map")
        B.expect(page.locator('.nv[data-v="map"]')).to_have_attribute("aria-current", "page")
        return box

    def test_dots_for_the_items_with_gps(self):
        page = self.page()
        box = self.to_map(page)
        B.expect(box).to_contain_text("3 items with a location; 1 without one aren't shown.")
        B.expect(box).to_contain_text("no map tiles, nothing is fetched")
        dots = box.locator("svg g.mcl")
        B.expect(dots).to_have_count(2)
        B.expect(page.get_by_role("button", name="Show the 2 items here")).to_have_count(1)
        B.expect(page.get_by_role("button", name="Show the 1 item here")).to_have_count(1)
        B.expect(box.locator("image")).to_have_count(0)  # drawn, not tiles

    def test_a_dot_filters_the_grid_and_clearing_returns(self):
        page = self.page()
        self.to_map(page)
        page.get_by_role("button", name="Show the 2 items here").click()
        B.expect(page.locator("#map")).to_be_hidden()
        B.expect(page.locator("#list [data-item]")).to_have_count(2)
        self.assertEqual(self.names(page), ["a.jpg", "b.jpg"])
        chip = page.locator("#chips .chip")
        B.expect(chip).to_have_count(1)
        B.expect(chip).to_contain_text("Map: an area you picked")
        B.expect(page.locator("#vtitle")).to_have_text("Map")
        B.expect(page.locator('.nv[data-v="map"]')).to_have_attribute("aria-current", "page")
        chip.locator(".x").click()
        B.expect(page.locator("#chips .chip")).to_have_count(0)
        B.expect(page.locator("#vtitle")).to_have_text("Library")
        B.expect(page.locator("#list [data-item]")).to_have_count(len(ALL))

    def test_enter_on_a_dot_and_library_leaves_it(self):
        page = self.page()
        self.to_map(page)
        d = page.get_by_role("button", name="Show the 1 item here")
        d.focus()
        page.keyboard.press("Enter")
        B.expect(page.locator("#list [data-item]")).to_have_count(1)
        self.assertEqual(self.names(page), ["far.jpg"])
        page.locator('.nv[data-v="lib"]').click()  # leaving the Map's list clears its filter
        B.expect(page.locator("#vtitle")).to_have_text("Library")
        B.expect(page.locator("#chips .chip")).to_have_count(0)
        B.expect(page.locator("#list [data-item]")).to_have_count(len(ALL))


if __name__ == "__main__":
    import unittest
    unittest.main()
