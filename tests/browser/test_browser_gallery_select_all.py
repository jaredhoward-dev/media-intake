#!/usr/bin/env python3
"""Select all in the gallery, in headless Chromium: the header's Select all button, Ctrl+A and Cmd+A, a
closed burst stack contributing its cover only, a filter respected, Ctrl+A in a text field left to the
field, Esc clearing, Trash and Erase keeping their confirmations on a select-all selection, and a grid
that has loaded only its first page saying how many more match, then Select all N matching taking every match;
on that selection Erase cancelled at its confirmation (nothing erased, the selection kept), the error when more
match than one action takes (/api/matching answered by the test, page.route: no library of 5,000 files), and a
new filter, or one made while /api/matching is still on its way, clearing the rows it fetched.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_select_all.py

The library is tests/test_gallery_bursts.py's BURST_LIBRARY in a throwaway HOME (a stack of three shots,
a near-copy and two shots of their own), with lone.jpg and early.jpg moved into an event by their
sidecars; the paged tests add 250 older files. No test here writes or deletes anything: Trash and Erase are
cancelled at their confirmations, no /api/erase or /api/trash request is sent,
and the originals' sha256 are checked unchanged. Every test also fails on an uncaught page error.
"""
import json, os, re, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (fixtures and the server wrapper only)
import test_gallery_bursts as GB  # noqa: E402  (the burst library)

COVER, REST = "IMG_0001.jpg", ("IMG_0002.jpg", "IMG_0003.jpg")
SHOWN = sorted(["lone.jpg", "copy.jpg", COVER, "early.jpg"])  # the grid with the stack closed
PICNIC = ["early.jpg", "lone.jpg"]


class GallerySelectAllBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-select-all-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        os.makedirs(self.state)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.path = GB.burst_library(self.lib, self.state)
        for n in PICNIC:
            G.raw_xmp(self.path[n], ["Project|Personal", "Event|picnic"])
        self.orig = {n: G.sha(p) for n, p in self.path.items()}
        self.servers = []
        self.errors = []
        self.addCleanup(lambda: [s.stop() for s in self.servers])

    def page(self):
        s = G.Server(self.env)
        self.servers.append(s)
        page = self.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, s)
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))
        return page

    def tile(self, page, n):
        return page.locator(f'[data-item="{n}"]')

    def selected(self, page):
        """The selected tiles' names, sorted (the event's sidecars carry no date, so grid order isn't asserted)."""
        return sorted(page.locator("[data-item].sel").evaluate_all("els => els.map(e => e.dataset.item)"))

    def bar(self, page):
        return page.get_by_role("toolbar", name="Selection actions")

    def assert_originals(self):
        for n, p in self.path.items():
            self.assertEqual(G.sha(p), self.orig[n], n)

    def test_button_and_keys_select_all_shown_with_a_closed_stack_as_its_cover(self):
        page = self.page()
        bar, ball = self.bar(page), page.get_by_role("button", name="Select all")
        B.expect(bar).to_be_hidden()
        B.expect(ball).to_be_visible()
        ball.click()
        B.expect(bar).to_contain_text("Selected 4 (all shown; closed stacks: cover only)")
        self.assertEqual(self.selected(page), SHOWN)  # the hidden shots are never selected
        page.keyboard.press("Escape")
        B.expect(bar).to_be_hidden()
        self.assertEqual(self.selected(page), [])
        # Ctrl+A from the page (focus on a tile), Cmd+A too
        self.tile(page, "lone.jpg").focus()
        page.keyboard.press("Control+a")
        B.expect(bar).to_contain_text("Selected 4 (all shown; closed stacks: cover only)")
        self.assertEqual(self.selected(page), SHOWN)
        page.keyboard.press("Escape")
        B.expect(bar).to_be_hidden()
        page.keyboard.press("Meta+a")
        B.expect(bar).to_contain_text("Selected 4 (all shown")
        page.keyboard.press("Escape")
        # an open stack: every shot is shown, so every shot is selected
        self.tile(page, COVER).locator(".x").click()
        for n in REST:
            B.expect(self.tile(page, n)).to_be_visible()
        page.keyboard.press("Control+a")
        B.expect(bar).to_contain_text("Selected 6 (all shown)")
        self.assertEqual(self.selected(page), sorted(GB.TIMELINE))
        # closing it unselects the hidden shots, as for any selection; the count is plain again
        self.tile(page, COVER).focus()
        page.keyboard.press("x")
        B.expect(bar).to_contain_text("4 selected")
        self.assertEqual(self.selected(page), SHOWN)
        # unticking one leaves a plain count, not "all shown"
        page.get_by_role("checkbox", name="select copy.jpg", exact=True).click()
        B.expect(bar).to_contain_text("3 selected")
        B.expect(bar).not_to_contain_text("all shown")
        self.assert_originals()

    def test_respects_the_filter(self):
        page = self.page()
        page.locator('#evlist [data-ev="picnic"]').click()
        B.expect(page.locator("#vtitle")).to_have_text("Picnic")  # the event's display name
        B.expect(page.locator("[data-item]")).to_have_count(2)
        page.get_by_role("button", name="Select all").click()
        B.expect(self.bar(page)).to_contain_text("Selected 2 (all shown)")
        self.assertEqual(self.selected(page), PICNIC)
        # clearing the filter reloads the grid and starts a new (empty) selection
        page.get_by_role("button", name="Library").click()
        B.expect(page.locator("[data-item]")).to_have_count(len(GB.TIMELINE))
        B.expect(self.bar(page)).to_be_hidden()

    def test_ctrl_a_in_a_text_field_stays_the_fields(self):
        page = self.page()
        q = page.locator("#q")
        q.fill("burst")
        q.focus()
        page.keyboard.press("Control+a")
        self.assertEqual(q.evaluate("i => [i.selectionStart, i.selectionEnd]"), [0, 5])  # the field's own
        B.expect(self.bar(page)).to_be_hidden()
        self.assertEqual(self.selected(page), [])

    def test_trash_and_erase_keep_their_confirmations(self):
        page = self.page()
        page.get_by_role("button", name="Select all").click()
        dlg = page.locator("[data-dialog=confirm]")
        page.keyboard.press("t")
        B.expect(dlg.get_by_role("heading")).to_have_text("Trash 4 files?")
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        self.bar(page).get_by_role("button", name="Erase").click()
        B.expect(dlg.get_by_role("heading")).to_have_text("Erase 4 files everywhere?")
        B.expect(dlg.get_by_label("Type ERASE")).to_be_visible()  # still typed, whatever the selection
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        B.expect(self.bar(page)).to_contain_text("Selected 4 (all shown")  # the selection stays
        for p in self.path.values():
            self.assertTrue(os.path.isfile(p), p)
        self.assert_originals()

    def test_a_paged_grid_says_how_many_more_match(self):
        for k in range(250):  # older than the burst library: the first page (240) ends before them
            G.img(os.path.join(self.lib, "2026/2026-10", f"many-{k:03d}.jpg"), (k, 40, 80))
        page = self.page()
        loaded, total = page.evaluate("() => [items.length, total]")
        self.assertEqual((loaded, total), (240, 256))
        page.keyboard.press("Control+a")
        bar = self.bar(page)
        B.expect(bar).to_contain_text(re.compile(r"Selected \d+ \(all shown; 16 more match below; "
                                                 r"closed stacks: cover only\)"))
        n = page.locator("[data-item].sel").count()
        self.assertEqual(n, 240 - len(REST))  # every loaded tile but the closed stack's hidden shots
        B.expect(bar).to_contain_text(f"Selected {n} (all shown")
        # Select all N matching: the true count, every match by id from the server, pages not loaded too
        match = bar.get_by_role("button", name="Select all 256 matching")
        B.expect(match).to_be_visible()
        match.click()
        everyone = 256 - len(REST)  # the closed stack still gives its cover only
        B.expect(bar).to_contain_text(f"All {everyone} matching selected (closed stacks: cover only)")
        B.expect(match).to_be_hidden()
        self.assertEqual(page.evaluate("() => [sel.size, items.length]"), [everyone, 240])
        # Trash asks with the true count, and its names reach past the loaded tiles; cancelled
        page.keyboard.press("t")
        dlg = page.locator("[data-dialog=confirm]")
        B.expect(dlg.get_by_role("heading")).to_have_text(f"Trash {everyone} files?")
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        # the next page loads already selected, and the line stays
        page.evaluate("() => scrollTo(0, document.body.scrollHeight)")
        B.expect(page.locator("[data-item]")).to_have_count(256)
        B.expect(page.locator("[data-item].sel")).to_have_count(everyone)
        B.expect(bar).to_contain_text(f"All {everyone} matching selected")
        page.keyboard.press("Escape")
        B.expect(bar).to_be_hidden()
        self.assertEqual(page.evaluate("() => sel.size"), 0)
        self.assert_originals()

    # ------------------------------------------------------------ Select all N matching on a paged grid
    def paged(self):
        """A grid whose first page (240) ends before the burst library: 256 match, 16 not loaded. Returns the page
        with every loaded tile selected (Ctrl+A), the requests that would write recorded in self.writes."""
        for k in range(250):
            G.img(os.path.join(self.lib, "2026/2026-10", f"many-{k:03d}.jpg"), (k, 40, 80))
        page = self.page()
        self.writes = []
        page.on("request", lambda r: self.writes.append(r.url)
                if re.search(r"/api/(erase|trash|forget)\b", r.url) else None)
        self.assertEqual(page.evaluate("() => [items.length, total]"), [240, 256])
        page.keyboard.press("Control+a")
        B.expect(self.bar(page)).to_contain_text("16 more match below")
        return page

    def select_matching(self, page):
        everyone = 256 - len(REST)  # a closed stack gives its cover only
        self.bar(page).get_by_role("button", name="Select all 256 matching").click()
        B.expect(self.bar(page)).to_contain_text(f"All {everyone} matching selected")
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size]"), [everyone, everyone])
        return everyone

    def assert_nothing_gone(self):
        self.assertEqual(self.writes, [])
        for p in self.path.values():
            self.assertTrue(os.path.isfile(p), p)
        self.assertEqual(len(os.listdir(os.path.join(self.lib, "2026/2026-10"))), 250)
        self.assert_originals()

    def test_erase_on_all_matching_cancelled_erases_nothing_and_keeps_the_selection(self):
        page = self.paged()
        everyone = self.select_matching(page)
        dlg = page.locator("[data-dialog=confirm]")
        self.bar(page).get_by_role("button", name="Erase").click()
        # the true count, past the loaded tiles, and still typed
        B.expect(dlg.get_by_role("heading")).to_have_text(f"Erase {everyone} files everywhere?")
        B.expect(dlg.get_by_label("Type ERASE")).to_be_visible()
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        # the selection is as it was: every match, the rows beyond the loaded pages kept
        B.expect(self.bar(page)).to_contain_text(f"All {everyone} matching selected")
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size, items.length]"), [everyone, everyone, 240])
        # Esc on the dialog cancels the same way
        self.bar(page).get_by_role("button", name="Erase").click()
        B.expect(dlg.get_by_role("heading")).to_have_text(f"Erase {everyone} files everywhere?")
        page.keyboard.press("Escape")
        B.expect(dlg).to_be_hidden()
        B.expect(self.bar(page)).to_contain_text(f"All {everyone} matching selected")
        self.assert_nothing_gone()

    def test_more_than_one_action_takes_says_so_and_keeps_the_selection(self):
        page = self.paged()
        n = page.locator("[data-item].sel").count()
        asked = []
        page.route("**/api/matching*", lambda r: (asked.append(r.request.url), r.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(dict(total=6000, items=[], too_many=True, most=5000)))))
        match = self.bar(page).get_by_role("button", name="Select all 256 matching")
        match.click()
        err = page.locator("#etoast")
        B.expect(err).to_be_visible()
        B.expect(err).to_contain_text(re.compile(r"6\D?000 match: one action takes up to 5\D?000\. "
                                                 r"Narrow the view, filters or search, then try again\."))
        self.assertEqual(len(asked), 1)
        # nothing more is selected; the shown tiles stay selected and the offer stays
        B.expect(self.bar(page)).to_contain_text(f"Selected {n} (all shown; 16 more match below")
        B.expect(self.bar(page)).not_to_contain_text("matching selected")
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size, total]"), [n, 0, 256])
        B.expect(match).to_be_visible()
        B.expect(match).to_be_enabled()
        err.get_by_role("button", name="Dismiss error").click()
        B.expect(err).to_be_hidden()
        self.assert_nothing_gone()

    def test_a_new_filter_clears_the_matching_rows(self):
        page = self.paged()
        self.select_matching(page)
        page.locator('#evlist [data-ev="picnic"]').click()
        B.expect(page.locator("#vtitle")).to_have_text("Picnic")
        B.expect(page.locator("[data-item]")).to_have_count(2)
        B.expect(self.bar(page)).to_be_hidden()
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size]"), [0, 0])
        # a select all here is the filter's own, and nothing more matches to offer
        page.get_by_role("button", name="Select all").click()
        B.expect(self.bar(page)).to_contain_text("Selected 2 (all shown)")
        self.assertEqual(self.selected(page), PICNIC)
        B.expect(self.bar(page).locator("#bmatch")).to_be_hidden()
        # back in the Library: a new, empty selection, not the old matching one
        page.get_by_role("button", name="Library").click()
        B.expect(page.locator("[data-item]")).to_have_count(240)
        B.expect(self.bar(page)).to_be_hidden()
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size]"), [0, 0])
        self.assert_nothing_gone()

    def test_a_filter_made_while_matching_is_on_its_way_wins(self):
        page = self.paged()
        held = []
        page.route("**/api/matching*", lambda r: held.append(r))  # held until the filter has changed
        self.bar(page).get_by_role("button", name="Select all 256 matching").click()
        for _ in range(200):  # each evaluate round trip delivers the routed request, if it has come
            if held:
                break
            page.evaluate("0")
        self.assertEqual(len(held), 1, "the matching request was not held")
        page.locator('#evlist [data-ev="picnic"]').click()
        B.expect(page.locator("[data-item]")).to_have_count(2)
        B.expect(self.bar(page)).to_be_hidden()
        held[0].continue_()  # the Library's 256 come back to a grid that has moved on
        page.unroute("**/api/matching*")
        page.wait_for_function("() => !document.querySelector('#bmatch').disabled")
        page.evaluate("0")
        B.expect(self.bar(page)).to_be_hidden()
        self.assertEqual(page.evaluate("() => [sel.size, matchRows.size]"), [0, 0])
        B.expect(page.locator("[data-item].sel")).to_have_count(0)
        self.assert_nothing_gone()
