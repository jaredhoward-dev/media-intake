#!/usr/bin/env python3
"""The gallery's Text in photos search box, in headless Chromium.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_text_search.py

The library is tests/test_gallery_text_search.py's (photo text and captions saying "receipt", one erased and
one trashed photo saying it most). With Text in photos ticked, the search box lists the text and caption
matches best first, never the erased or trashed photo, and its chip says so; unticked, the same words are a
plain search again. Fails on an uncaught page error.
"""
import os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper only)
import test_gallery_text_search as T  # noqa: E402  (the library)


class GalleryTextSearchBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-text-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env, _, _, _ = T.text_library(os.path.join(self.tmp, "home"))
        self.server = G.Server(self.env)
        self.addCleanup(self.server.stop)
        self.errors = []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))

    def test_text_in_photos_lists_text_and_caption_matches(self):
        ctx = self.browser.new_context()
        ctx.set_default_timeout(B.STEP_MS)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, self.server)
        tiles = page.locator("#list .tile")
        page.locator("#qtext").check()
        page.locator("#q").fill("receipt")
        B.expect(tiles).to_have_count(3)
        self.assertEqual([tiles.nth(i).get_attribute("data-item") for i in range(3)],
                         ["shop.jpg", "cafe.jpg", "cap.jpg"])
        B.expect(page.locator("#chips")).to_contain_text("Text in photos: receipt")
        page.locator("#qtext").uncheck()  # a plain search again: no name or tag says "receipt"
        B.expect(tiles).to_have_count(0)
        B.expect(page.locator("#chips")).to_contain_text("Search: receipt")


if __name__ == "__main__":
    import unittest
    unittest.main()
