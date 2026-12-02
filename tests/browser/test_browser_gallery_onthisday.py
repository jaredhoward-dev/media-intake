#!/usr/bin/env python3
"""The gallery's On this day view, in headless Chromium.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_onthisday.py

A throwaway library holds photos named for today's date in two past years, one from this year and one from
another day (on_this_day.py's rules; tests/test_on_this_day.py covers Feb 29 and the sidecar's date). The sidebar
entry counts and opens the view, the tiles are grouped under a heading per year, newest first, and Library goes
back to the whole library. Fails on an uncaught page error. Needs no exiftool.
"""
import datetime, os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper, img)


class GalleryOnThisDayBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-onthisday-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        state = os.path.join(home, ".local/share/media-intake")
        lib = os.path.join(home, "Pictures/library")
        os.makedirs(state, mode=0o700)
        env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=state, PHOTO_LIBRARY=lib,
                   PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                   MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(home, "Videos/demo-footage")))
        env.pop("MEDIA_REVIEW_INTAKE", None)
        now = datetime.date.today()
        step = 4 if (now.month, now.day) == (2, 29) else 1  # a past year that has today's date
        self.years = [now.year - step, now.year - 2 * step - (8 if step == 4 else 0)]
        other = now + datetime.timedelta(days=-40)
        for k, name in enumerate([f"IMG_{self.years[0]}{now:%m%d}_120000.jpg",
                                  f"IMG_{self.years[1]}{now:%m%d}_090000.jpg",
                                  f"IMG_{now:%Y%m%d}_080000.jpg",
                                  f"IMG_{other.year - 1}{other:%m%d}_080000.jpg"]):
            G.img(os.path.join(lib, "misc", name), (40 * k, 200 - 40 * k, 90))
        self.server = G.Server(env)
        self.addCleanup(self.server.stop)
        self.errors = []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))

    def test_view_counts_groups_by_year_and_goes_back(self):
        ctx = self.browser.new_context()
        ctx.set_default_timeout(B.STEP_MS)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, self.server)
        B.expect(page.locator("#c-day")).to_have_text("2")
        page.locator('.nv[data-v="day"]').click()
        B.expect(page.locator("#vtitle")).to_have_text("On this day")
        B.expect(page.locator('.nv[data-v="day"]')).to_have_attribute("aria-current", "page")
        B.expect(page.locator("#list h2.month")).to_have_text([str(y) for y in self.years])
        B.expect(page.locator(".tile")).to_have_count(2)
        page.locator('.nv[data-v="lib"]').click()
        B.expect(page.locator(".tile")).to_have_count(4)


if __name__ == "__main__":
    import unittest
    unittest.main()
