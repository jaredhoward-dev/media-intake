#!/usr/bin/env python3
"""The gallery grid's one keyboard model in headless Chromium, in Library and Suggested junk alike.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_keyboard.py

The grid is one Tab stop (a roving tabindex: the tile focused last has tabindex 0, every other tile and every
button on a tile -1); on a tile, Left / Right move focus to the previous / next tile, Up / Down to the nearest
tile in the row above / below (across a month heading), Home / End to the first / last one loaded; Enter opens
the focused tile and Space ticks it, as before. The stop and focus survive the grid being loaded again and a
tile leaving (dropItems, what a Trash that went well calls: called here directly, so nothing is trashed). In
Suggested junk the outline is the focused tile, and K moves both on.

Hooks: body[data-ready], #list .tile (id "t<item id>", data-n, data-item), .tile.cur, #viewer[data-current],
#q. Synthetic images in a throwaway HOME; originals are compared by sha256 at the end. Every test fails on an
uncaught page error.
"""
import os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (fixtures and the server wrapper only)

DESKTOP = dict(viewport={"width": 1440, "height": 900})
# two months, so Up / Down cross a heading; four suggested as junk
OCTOBER = [f"oct-{k:02d}.jpg" for k in range(14)]
SEPTEMBER = [f"sep-{k:02d}.jpg" for k in range(5)]
JUNK = {"oct-00.jpg", "oct-01.jpg", "oct-02.jpg", "sep-00.jpg"}

FOCUSED = "() => { const a = document.activeElement; return a && a.classList.contains('tile') ? a.dataset.item : null }"
STOPS = "() => [...document.querySelectorAll('#list .tile')].filter(t => t.tabIndex === 0).map(t => t.dataset.item)"
# buttons and checkboxes inside the grid that Tab would stop on
INNER_STOPS = """() => [...document.querySelectorAll('#list .tile button, #list .tile input')]
  .filter(e => e.tabIndex >= 0).map(e => e.closest('.tile').dataset.item)"""
BOX = "e => { const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top] }"


class GalleryKeyboardBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-keyboard-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        state = os.path.join(home, ".local/share/media-intake")
        lib = os.path.join(home, "Pictures/library")
        os.makedirs(state)
        self.env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=state, PHOTO_LIBRARY=lib,
                        PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.path = {}
        for month, names in (("2026/2026-10", OCTOBER), ("2026/2026-09", SEPTEMBER)):
            for k, n in enumerate(names):
                p = self.path[n] = os.path.join(lib, month, n)
                G.img(p, (12 * k, 90, 160 if month.endswith("10") else 60))
                G.raw_xmp(p, ["Project|Personal"] + (["Review|maybe-trash"] if n in JUNK else []))
        self.orig = {n: G.sha(p) for n, p in self.path.items()}
        self.addCleanup(self.assert_originals)
        self.errors = []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))

    def assert_originals(self):
        for n, p in self.path.items():
            self.assertEqual(G.sha(p), self.orig[n], f"{n} was written or deleted")

    def page(self):
        s = G.Server(self.env)
        self.addCleanup(s.stop)
        ctx = self.browser.new_context(**DESKTOP)
        ctx.set_default_timeout(B.STEP_MS)
        self.addCleanup(ctx.close)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, s)
        return page

    def tiles(self, page):
        return page.locator("#list .tile:not([hidden])")

    def order(self, page):
        return self.tiles(page).evaluate_all("els => els.map(e => e.dataset.item)")

    def tile(self, page, n):
        return page.locator(f'#list .tile[data-item="{n}"]')

    def focused(self, page):
        return page.evaluate(FOCUSED)

    def assert_focus(self, page, n):
        B.expect(self.tile(page, n)).to_be_focused()
        self.assertEqual(page.evaluate(STOPS), [n], "one Tab stop in the grid: the focused tile")

    def test_library_arrows_one_tab_stop(self):
        page = self.page()
        B.expect(self.tiles(page)).to_have_count(len(OCTOBER) + len(SEPTEMBER))
        o = self.order(page)
        # before any focus: the first tile is the grid's one stop, and no button on a tile is a stop
        self.assertEqual(page.evaluate(STOPS), [o[0]])
        self.assertEqual(page.evaluate(INNER_STOPS), [])
        self.tile(page, o[0]).focus()
        self.assert_focus(page, o[0])
        page.keyboard.press("ArrowRight")
        self.assert_focus(page, o[1])
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("ArrowLeft")  # stays on the first
        self.assert_focus(page, o[0])
        # Down: the tile in the next row nearest below; Up comes back
        page.keyboard.press("ArrowRight")
        x0, y0 = self.tile(page, o[1]).evaluate(BOX)
        page.keyboard.press("ArrowDown")
        below = self.focused(page)
        self.assertIsNotNone(below)
        x1, y1 = self.tile(page, below).evaluate(BOX)
        self.assertGreater(y1, y0, "ArrowDown went to a lower row")
        self.assertLess(abs(x1 - x0), 2, "ArrowDown kept the column")
        page.keyboard.press("ArrowUp")
        self.assert_focus(page, o[1])
        page.keyboard.press("End")
        self.assert_focus(page, o[-1])
        page.keyboard.press("ArrowRight")  # stays on the last
        self.assert_focus(page, o[-1])
        # Down from the first month's last tile crosses the heading into the other month
        first = o[0][:3]
        self.assertNotEqual(o[-1][:3], first, "both months are listed, one after the other")
        self.tile(page, o[max(i for i, n in enumerate(o) if n[:3] == first)]).focus()
        page.keyboard.press("ArrowDown")
        self.assertNotEqual(self.focused(page)[:3], first, "ArrowDown crossed into the next month")
        page.keyboard.press("Home")
        self.assert_focus(page, o[0])
        # Tab leaves the grid in one step; Shift+Tab comes back to the tile focused last
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Tab")
        self.assertIsNone(self.focused(page), "Tab left the grid")
        page.keyboard.press("Shift+Tab")
        self.assert_focus(page, o[2])
        # Enter opens the focused tile, Esc puts focus back on it; Space ticks it
        viewer = page.get_by_role("dialog", name="Item", exact=True)
        page.keyboard.press("Enter")
        B.expect(viewer).to_have_attribute("data-current", o[2])
        page.keyboard.press("Escape")
        self.assert_focus(page, o[2])
        page.keyboard.press(" ")
        B.expect(page.get_by_role("checkbox", name="select " + o[2])).to_be_checked()
        page.keyboard.press("Escape")

    def test_focus_survives_reload_and_removal(self):
        page = self.page()
        B.expect(self.tiles(page)).to_have_count(len(OCTOBER) + len(SEPTEMBER))
        o = self.order(page)
        self.tile(page, o[3]).focus()
        # the grid drawn again from the server: the same item keeps the stop and focus
        page.evaluate("reset()")
        B.expect(self.tiles(page)).to_have_count(len(o))
        self.assert_focus(page, o[3])
        # a focused tile leaving (as after a Trash): the tile now in its place takes focus and the stop
        tid = int(self.tile(page, o[3]).get_attribute("id")[1:])
        page.evaluate(f"dropItems([{tid}])")
        B.expect(self.tile(page, o[3])).to_have_count(0)
        self.assert_focus(page, o[4])
        # the last tile leaving: the one before it
        self.tile(page, o[-1]).focus()
        tid = int(self.tile(page, o[-1]).get_attribute("id")[1:])
        page.evaluate(f"dropItems([{tid}])")
        self.assert_focus(page, o[-2])
        # a tile focused while a dialog took focus and was then closed: focus comes back to the tile in its place
        self.tile(page, o[5]).focus()
        page.keyboard.press("?")
        keys = page.get_by_role("dialog", name="Keyboard shortcuts")
        B.expect(keys).to_be_visible()
        tid = int(self.tile(page, o[5]).get_attribute("id")[1:])
        page.evaluate(f"dropItems([{tid}])")
        page.keyboard.press("Escape")
        B.expect(keys).to_be_hidden()
        self.assert_focus(page, o[6])

    def test_suggested_junk_outline_is_focus(self):
        page = self.page()
        page.get_by_role("navigation", name="Views").get_by_role("button", name="Suggested junk").click()
        B.expect(page.locator("#vtitle")).to_have_text("Suggested junk")
        B.expect(self.tiles(page)).to_have_count(len(JUNK))
        o = self.order(page)
        # entering the view focuses the first tile; its Keep and Trash are no Tab stops
        self.assert_focus(page, o[0])
        self.assertEqual(page.evaluate(INNER_STOPS), [])
        page.keyboard.press("ArrowRight")
        self.assert_focus(page, o[1])
        B.expect(page.locator("#list .tile.cur")).to_have_attribute("data-item", o[1])
        page.keyboard.press("End")
        self.assert_focus(page, o[-1])
        page.keyboard.press("Home")
        self.assert_focus(page, o[0])
        # K marks the outlined tile and moves outline and focus on
        page.keyboard.press("k")
        B.expect(self.tile(page, o[0]).locator(".mark")).to_have_text("Keep")
        self.assert_focus(page, o[1])
        B.expect(page.locator("#list .tile.cur")).to_have_attribute("data-item", o[1])
        # J moves on too
        page.keyboard.press("j")
        self.assert_focus(page, o[2])
        # with focus elsewhere on the page, the arrows still move the outline and focus stays where it was
        page.get_by_role("navigation", name="Views").get_by_role("button", name="Suggested junk").focus()
        page.keyboard.press("ArrowRight")
        B.expect(page.locator("#list .tile.cur")).to_have_attribute("data-item", o[3])
        self.assertIsNone(self.focused(page))
        self.assertEqual(page.evaluate(STOPS), [o[3]])
        # Enter on the focused tile opens it
        self.tile(page, o[3]).focus()
        page.keyboard.press("Enter")
        B.expect(page.get_by_role("dialog", name="Item", exact=True)).to_have_attribute("data-current", o[3])
        page.keyboard.press("Escape")
        self.assert_focus(page, o[3])


if __name__ == "__main__":
    import unittest
    unittest.main()
