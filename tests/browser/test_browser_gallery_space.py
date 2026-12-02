#!/usr/bin/env python3
"""The gallery's Free up space page, in headless Chromium.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_space.py

The library is test_space.py's synthetic one (fake bytes: only sizes matter): two videos, an exact copy pair, a
near-copy kept after apply set it aside, a Suggested junk photo, a kept one and a favorite with the same tag, a
flagged file and its copy (never listed), a review folder and a gallery cache. The sidebar entry opens the page:
every section shows its size, Largest videos, Exact copies and Near-copies each open the grid with a Free up space
chip and their files in size order, clearing the chip goes back to the whole library, Suggested junk opens that
view, review folders and the cache show their commands and no button. A section's list is titled Free up
space, and Library or Suggested junk in the sidebar leaves it (its filter doesn't come along). The page never sends a POST. Fails on an
uncaught page error. Needs no exiftool.

Hooks: body[data-ready], .nv[data-v=space|lib], #space section[data-sec], #chips .chip (.x), #note, #vtitle,
#list [data-item] tiles.
"""
import os, re, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper)
import test_space as TS  # noqa: E402  (the synthetic library; imported as a module so its tests don't run here)

LIBRARY = ["big.mp4", "copy-a.jpg", "copy-b.jpg", "fav.jpg", "junk.jpg", "kept.jpg", "near.jpg", "small.mp4"]


class GallerySpaceBrowserTest(B.BrowserCase):
    write = TS.SpaceTest.write

    def setUp(self):
        TS.SpaceTest.setUp(self)  # self.tmp (cleaned up), self.home, self.env and the library
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.server = G.Server(self.env)
        self.addCleanup(self.server.stop)
        self.errors, self.posts = [], []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))

    def page(self):
        page = self.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", lambda r: self.posts.append(r.url) if r.method == "POST" else None)
        self.open(page, self.server)
        B.expect(page.locator("#list [data-item]")).to_have_count(len(LIBRARY))
        return page

    def names(self, page):
        return page.locator("#list [data-item]").evaluate_all("ts => ts.map(t => t.dataset.item)")

    def to_space(self, page):
        page.locator('.nv[data-v="space"]').click()
        B.expect(page.locator("#vtitle")).to_have_text("Free up space")
        B.expect(page.locator('.nv[data-v="space"]')).to_have_attribute("aria-current", "page")
        B.expect(page.locator("#space section")).to_have_count(6)
        return page.locator("#space")

    def sec(self, page, sid):
        return page.locator(f'#space section[data-sec="{sid}"]')

    def test_page_shows_every_section_with_its_size(self):
        page = self.page()
        box = self.to_space(page)
        B.expect(box.locator("h2")).to_have_text("Free up space")
        B.expect(box.locator(":scope > p").first).to_contain_text(f"{len(LIBRARY)} files, 626.0 KB")
        B.expect(page.locator("#space section h3")).to_have_text(
            ["Largest videos", "Exact copies", "Near-copies kept in the library", "Suggested junk",
             "Review folders", "Gallery cache"])
        B.expect(self.sec(page, "videos")).to_contain_text("2 videos, 390.6 KB together.")
        B.expect(self.sec(page, "copies")).to_contain_text("1 set, 1 extra; keeping one of each frees 48.8 KB.")
        B.expect(self.sec(page, "near")).to_contain_text("1 file apply set aside as a near-duplicate and you kept since: 39.1 KB.")
        B.expect(self.sec(page, "junk")).to_contain_text("1 file at the default Junk score: 29.3 KB.")
        B.expect(self.sec(page, "review")).to_contain_text("2 files (near-duplicates and junk) set aside, 29.3 KB.")
        B.expect(self.sec(page, "review").locator("li")).to_have_text(
            ["media-intake purge-review phone-20261101 --yes (29.3 KB)"])
        B.expect(self.sec(page, "cache")).to_contain_text(re.compile(r"2 thumbnails and 1 video proxy, [0-9.]+ KB\. "
                                                                     r"prune-cache would free [0-9.]+ KB"))
        B.expect(self.sec(page, "cache").locator("code")).to_have_text(["media-intake prune-cache"])
        for sid in ("review", "cache"):  # not in the library: a command to run, no list to open
            B.expect(self.sec(page, sid).locator("button")).to_have_count(0)
        for sid in ("videos", "copies", "near", "junk"):
            B.expect(self.sec(page, sid).locator("button")).to_have_count(1)
        self.assertNotIn("flagged", page.locator("#space").inner_text())
        self.assertEqual(self.posts, [], "Free up space sent a POST")

    def test_each_section_opens_the_grid_with_its_chip_in_size_order(self):
        page = self.page()
        cases = [("videos", "Largest videos", ["big.mp4", "small.mp4"], "Largest first",
                  "Free up space: the library's videos, largest first."),
                 ("copies", "Exact copies", ["copy-a.jpg", "copy-b.jpg"], "Copies side by side, biggest saving first",
                  "Free up space: exact copies, each set side by side"),
                 ("near", "Near-copies kept in the library", ["near.jpg"], "Largest first",
                  "Free up space: files apply set aside as near-duplicates")]
        for sid, word, want, group, note in cases:
            with self.subTest(sid):
                self.to_space(page)
                self.sec(page, sid).locator("button").click()
                B.expect(page.locator("#space")).to_be_hidden()  # the grid again (#plugin hidden)
                chip = page.locator("#chips .chip")
                B.expect(chip).to_have_count(1)
                B.expect(chip).to_contain_text(f"Free up space: {word}")
                B.expect(page.locator("#note")).to_contain_text(note)
                B.expect(page.locator("#list [data-item]")).to_have_count(len(want))
                self.assertEqual(self.names(page), want)
                B.expect(page.locator("#list h2.month").first).to_have_text(group)
        # Clearing the chip (its ×) goes back to the whole library, no chip left.
        page.locator("#chips .chip .x").click()
        B.expect(page.locator("#chips .chip")).to_have_count(0)
        B.expect(page.locator("#vtitle")).to_have_text("Library")
        B.expect(page.locator('.nv[data-v="lib"]')).to_have_attribute("aria-current", "page")
        B.expect(page.locator("#list [data-item]")).to_have_count(len(LIBRARY))
        self.assertEqual(sorted(self.names(page)), LIBRARY)
        self.assertEqual(self.posts, [], "Free up space or its lists sent a POST")

    def test_clear_filters_also_leaves_the_section(self):
        page = self.page()
        self.to_space(page)
        self.sec(page, "videos").locator("button").click()
        B.expect(page.locator("#list [data-item]")).to_have_count(2)
        page.locator("#clear").click()
        B.expect(page.locator("#chips .chip")).to_have_count(0)
        B.expect(page.locator("#list [data-item]")).to_have_count(len(LIBRARY))

    def test_a_section_list_is_a_view_and_leaving_it_clears_it(self):
        page = self.page()
        for leave, title, count in (("lib", "Library", len(LIBRARY)), ("sug", "Suggested junk", 1)):
            with self.subTest(leave):
                self.to_space(page)
                self.sec(page, "videos").locator("button").click()
                B.expect(page.locator("#list [data-item]")).to_have_count(2)
                B.expect(page.locator("#vtitle")).to_have_text("Free up space")  # not "Library" with a filter on
                B.expect(page.locator('.nv[data-v="space"]')).to_have_attribute("aria-current", "page")
                page.locator(f'.nv[data-v="{leave}"]').click()
                B.expect(page.locator("#vtitle")).to_have_text(title)
                B.expect(page.locator("#chips .chip")).to_have_count(0)  # the space filter didn't come along
                B.expect(page.locator("#list [data-item]")).to_have_count(count)

    def test_suggested_junk_link_opens_that_view(self):
        page = self.page()
        self.to_space(page)
        self.sec(page, "junk").get_by_role("button", name="Open Suggested junk").click()
        B.expect(page.locator("#vtitle")).to_have_text("Suggested junk")
        B.expect(page.locator('.nv[data-v="sug"]')).to_have_attribute("aria-current", "page")
        B.expect(page.locator("#list [data-item]")).to_have_count(1)
        B.expect(page.locator('#list [data-item="junk.jpg"]')).to_be_visible()


if __name__ == "__main__":
    import unittest
    unittest.main()
