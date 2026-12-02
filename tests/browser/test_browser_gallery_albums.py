#!/usr/bin/env python3
"""The gallery's Albums in headless Chromium, on synthetic media in a throwaway HOME (docs/gallery.md, Albums).

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_albums.py

Covered: Add to album… on a selection (More…) making a new album, a look-alike name joining it instead of making
a second one, and Undo of an add; the sidebar's Albums list and its counts; opening an album (its name as the
view's title, the album bar, Remove from album shown in More… only there); Remove from album taking one item out
and leaving its other tags; Rename… (a name that looks like another album refused in the dialog, nothing written)
and Merge into…; Share album starting the share job (its request names the album; the real intake.py share-copy,
which only reads the originals, makes the copies and the folder opens through a fake xdg-open); and an album
whose items were all trashed leaving the list. Every album write is checked in the sidecars (Album|<name>).

No native dialog: every test fails if alert(), confirm() or prompt() fires or the page throws.

Hooks (beside tests/browser/test_browser_gallery.py's): the sidebar's albums as #allist [data-al=<name>] with
the count in its .ct; the album bar as role=toolbar named "Album" with Rename…, Merge into… and Share album;
the selection's More… buttons "Add to album…" and #bunalbum ("Remove from album"); the dialog's field by its
label ("Album name", "New name", "Merge into"); the message as #toast with its #tundo.
Trash runs tests/test_gallery.py's GATED fake intake.py (no gate file: it deletes the files at once).
"""
import os, re, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (fixtures and the server wrapper only)


class GalleryAlbumsBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-albums-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        os.makedirs(self.state)
        fake = os.path.join(self.tmp, "gated_intake.py")
        with open(fake, "w") as f:
            f.write(G.GATED)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"), MEDIA_REVIEW_INTAKE=fake,
                        FAKE_GATE=os.path.join(self.tmp, "gate"),  # never made: the fake trashes at once
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.opened = B.fake_opener(self.tmp, self.env, G.FAKE_OPENER)  # a Share's folder: never really opened
        L = lambda *p: os.path.join(self.lib, *p)  # noqa: E731
        self.path = {"a.jpg": L("2026/2026-11/a.jpg"), "b.jpg": L("2026/2026-11/b.jpg"),
                     "c.png": L("2026/2026-11/c.png"), "d.jpg": L("2026/2026-10/d.jpg")}
        for p, col in zip(self.path.values(), ((200, 30, 30), (30, 200, 30), (30, 30, 200), (90, 90, 90))):
            G.img(p, col, (400, 300))
        self.servers = []
        self.native, self.errors = [], []

    def tearDown(self):
        for s in self.servers:
            s.stop()

    def start(self):
        s = G.Server(self.env)
        self.servers.append(s)
        return s

    def page_for(self, s):
        page = self.new_page()
        page.on("dialog", lambda d: (self.native.append(f"{d.type}: {d.message}"), d.dismiss()))
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.open(page, s)
        self.addCleanup(lambda: self.assertEqual(self.native, [], "a native dialog fired"))
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))
        return page

    # ------------------------------------------------------------ helpers
    def dlg(self, page):
        return page.locator("[data-dialog=confirm]")

    def box(self, page, n):
        return page.get_by_role("checkbox", name=f"select {n}", exact=True)

    def album(self, page, name):
        return page.locator(f'#allist [data-al="{name}"]')

    def albar(self, page):
        return page.get_by_role("toolbar", name="Album", exact=True)

    def tiles(self, page):
        return sorted(page.locator("[data-item]").evaluate_all("els => els.map(e => e.dataset.item)"))

    def albums_of(self, n):
        """The Album| tags in one item's sidecar."""
        return sorted(t for t in G.tags_of(self.path[n])[0] if t.startswith("Album|"))

    def toast(self, page, text):
        B.expect(page.locator("#toast")).to_contain_text(text)

    def clear(self, page):
        """Clear the selection, if there is one."""
        bar = page.get_by_role("toolbar", name="Selection actions")
        if bar.is_visible():
            page.get_by_role("button", name="Clear selection").click()
        B.expect(page.get_by_role("toolbar", name="Selection actions")).to_be_hidden()

    def add_to(self, page, name, count):
        """Add to album… on the current selection, with name typed in its field."""
        dlg = self.dlg(page)
        B.more(page, "Add to album…").click()
        B.expect(dlg.get_by_role("heading")).to_have_text(f"Add {count} file{'s' if count != 1 else ''} to an album?")
        field = dlg.get_by_label("Album name")
        B.expect(field).to_be_focused()
        self.assertEqual(field.get_attribute("list"), "alnames")  # the albums there are, as suggestions
        field.fill(name)
        with page.expect_response(lambda r: r.url.endswith("/api/album/add")) as resp:
            dlg.get_by_role("button", name="Confirm").click()
        self.assertEqual(resp.value.status, 200)
        B.expect(dlg).to_be_hidden()

    def open_album(self, page, name, members):
        self.album(page, name).click()
        B.expect(page.locator("[data-item]")).to_have_count(len(members))
        self.assertEqual(self.tiles(page), sorted(members))
        B.expect(page.locator("#vtitle")).to_have_text(name)
        B.expect(self.albar(page)).to_be_visible()
        B.expect(page.locator("#alname")).to_have_text("Album: " + name)
        B.expect(self.album(page, name)).to_have_attribute("aria-current", "page")

    # ------------------------------------------------------------ add, the list, open, remove, Undo
    def test_add_list_open_remove_and_undo(self):
        G.write_tags(self.path["a.jpg"], ["Trips|Spain"])  # a tag of mine: Remove from album leaves it
        s = self.start()
        page = self.page_for(s)
        B.expect(page.locator("#allist")).to_contain_text("No albums yet")
        # a new album from a selection of two
        self.box(page, "a.jpg").click()
        self.box(page, "b.jpg").click()
        self.add_to(page, "Trip", 2)
        self.toast(page, "added 2 to the album 'Trip'")
        B.expect(self.album(page, "Trip")).to_be_visible()
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("2")
        B.expect(page.locator("#allist")).not_to_contain_text("No albums yet")
        self.assertEqual(self.albums_of("a.jpg"), ["Album|Trip"])
        self.assertEqual(self.albums_of("b.jpg"), ["Album|Trip"])
        self.assertIn("Trips|Spain", G.tags_of(self.path["a.jpg"])[0])
        self.assertEqual(self.albums_of("c.png"), [])
        self.clear(page)
        # a look-alike name (case, spacing) joins Trip rather than making a second album that looks the same
        self.box(page, "c.png").click()
        self.add_to(page, "  trip ", 1)
        self.toast(page, "added 1 to the album 'Trip'")
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("3")
        B.expect(page.locator("#allist [data-al]")).to_have_count(1)
        self.assertEqual(self.albums_of("c.png"), ["Album|Trip"])
        # Undo of that add: only its Album| tag goes back
        page.locator("#tundo").click()
        self.toast(page, "undid the album change on 1")
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("2")
        self.assertEqual(self.albums_of("c.png"), [])
        self.assertEqual(self.albums_of("a.jpg"), ["Album|Trip"])
        self.clear(page)
        # Remove from album is offered only in an album's view
        self.box(page, "d.jpg").click()
        B.expect(B.more(page, "#bunalbum")).to_be_hidden()
        self.clear(page)
        # open the album: its title, its bar, only its items, no chip for it
        self.open_album(page, "Trip", ["a.jpg", "b.jpg"])
        B.expect(page.locator("#chips")).to_be_hidden()
        # Remove from album takes one out; the file and its other tags stay
        self.box(page, "a.jpg").click()
        rm = B.more(page, "Remove from album")
        B.expect(rm).to_be_visible()
        with page.expect_response(lambda r: r.url.endswith("/api/album/remove")) as resp:
            rm.click()
        self.assertEqual(resp.value.status, 200)
        self.assertEqual(resp.value.request.post_data_json["album"], "Trip")
        self.toast(page, "took 1 out of the album 'Trip'")
        B.expect(page.locator("[data-item]")).to_have_count(1)
        self.assertEqual(self.tiles(page), ["b.jpg"])
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("1")
        self.assertEqual(self.albums_of("a.jpg"), [])
        self.assertIn("Trips|Spain", G.tags_of(self.path["a.jpg"])[0])
        self.assertTrue(os.path.exists(self.path["a.jpg"]))
        self.assertEqual(self.albums_of("b.jpg"), ["Album|Trip"])

    # ------------------------------------------------------------ Rename… and Merge into…
    def test_rename_refuses_a_look_alike_then_merge(self):
        G.write_tags(self.path["a.jpg"], ["Album|Trip"])
        G.write_tags(self.path["b.jpg"], ["Album|Trip", "Album|Beach"])  # in both: written once on the merge
        G.write_tags(self.path["c.png"], ["Album|Beach"])
        s = self.start()
        page = self.page_for(s)
        dlg = self.dlg(page)
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("2")  # b counts in both
        B.expect(self.album(page, "Beach").locator(".ct")).to_have_text("2")
        self.open_album(page, "Trip", ["a.jpg", "b.jpg"])
        bar = self.albar(page)
        # Rename…: a name that looks like another album is refused in the dialog; nothing is written
        posts = []
        page.on("request", lambda r: posts.append(r.url) if r.url.endswith("/api/album/rename") else None)
        bar.get_by_role("button", name="Rename…").click()
        B.expect(dlg.get_by_role("heading")).to_have_text("Rename the album Trip?")
        field = dlg.get_by_label("New name")
        B.expect(field).to_have_value("Trip")
        field.fill("BEACH")
        dlg.get_by_role("button", name="Confirm").click()
        B.expect(dlg.locator("pre")).to_contain_text("Refused: another album already looks like that ('Beach')")
        B.expect(dlg).to_be_visible()
        self.assertEqual(len(posts), 1)
        self.assertEqual(self.albums_of("a.jpg"), ["Album|Trip"])
        # a new name: every member moves; the title, the list and the bar follow
        field.fill("Summer  Trip")
        with page.expect_response(lambda r: r.url.endswith("/api/album/rename")) as resp:
            dlg.get_by_role("button", name="Confirm").click()
        self.assertEqual(resp.value.status, 200)
        B.expect(dlg).to_be_hidden()
        self.toast(page, "renamed the album 'Trip' to 'Summer Trip': 2 sidecars")
        B.expect(page.locator("#vtitle")).to_have_text("Summer Trip")
        B.expect(self.album(page, "Trip")).to_have_count(0)
        B.expect(self.album(page, "Summer Trip").locator(".ct")).to_have_text("2")
        self.assertEqual(self.albums_of("a.jpg"), ["Album|Summer Trip"])
        self.assertEqual(self.albums_of("b.jpg"), ["Album|Beach", "Album|Summer Trip"])
        # Merge into…: Summer Trip's items move into Beach (b is written once) and Summer Trip is gone
        self.albar(page).get_by_role("button", name="Merge into…").click()
        B.expect(dlg.get_by_role("heading")).to_have_text("Merge Summer Trip into another album?")
        field = dlg.get_by_label("Merge into")
        self.assertEqual(field.get_attribute("list"), "alnames")
        field.fill("beach")  # a look-alike of an album that exists names it
        with page.expect_response(lambda r: r.url.endswith("/api/album/merge")) as resp:
            dlg.get_by_role("button", name="Confirm").click()
        self.assertEqual(resp.value.status, 200)
        self.assertEqual(resp.value.request.post_data_json, {"from": ["Summer Trip"], "into": "beach"})
        B.expect(dlg).to_be_hidden()
        self.toast(page, "merged 'Summer Trip' into 'Beach'")
        B.expect(page.locator("#vtitle")).to_have_text("Beach")
        B.expect(page.locator("[data-item]")).to_have_count(3)
        self.assertEqual(self.tiles(page), ["a.jpg", "b.jpg", "c.png"])
        B.expect(self.album(page, "Summer Trip")).to_have_count(0)
        B.expect(page.locator("#allist [data-al]")).to_have_count(1)
        B.expect(self.album(page, "Beach").locator(".ct")).to_have_text("3")
        for n in ("a.jpg", "b.jpg", "c.png"):
            self.assertEqual(self.albums_of(n), ["Album|Beach"], n)
        self.assertEqual(self.albums_of("d.jpg"), [])

    # ------------------------------------------------------------ Share album
    def test_share_album_starts_the_share_job(self):
        self.env.pop("MEDIA_REVIEW_INTAKE")  # share-copy runs the real intake.py, which only reads the originals
        G.write_tags(self.path["a.jpg"], ["Album|Trip"])
        G.write_tags(self.path["c.png"], ["Album|Trip"])
        before = {n: G.sha(p) for n, p in self.path.items()}
        s = self.start()
        page = self.page_for(s)
        dlg = self.dlg(page)
        share = os.path.join(self.home, "Pictures/share-safe")
        self.open_album(page, "Trip", ["a.jpg", "c.png"])
        bar = self.albar(page)
        # the dialog names how many and where; Cancel makes nothing
        bar.get_by_role("button", name="Share album").click()
        B.expect(dlg.get_by_role("heading")).to_have_text("Share the album Trip?")
        B.expect(dlg).to_contain_text("Makes copies of its 2 files without location (GPS)")
        B.expect(dlg).to_contain_text("~/Pictures/share-safe")
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        self.assertFalse(os.path.exists(share))
        # Share: one request naming the album, then the share job, its copies, and the folder opened
        bar.get_by_role("button", name="Share album").click()
        with page.expect_response(lambda r: r.url.endswith("/api/album/share")) as resp:
            dlg.get_by_role("button", name="Share", exact=True).click()
        self.assertEqual(resp.value.status, 200)
        self.assertEqual(resp.value.request.post_data_json, {"album": "Trip"})
        B.expect(dlg).to_have_attribute("data-job", "done")
        B.expect(dlg.get_by_role("heading")).to_have_text(
            re.compile(r"^Done: share-safe copies in ~/Pictures/share-safe/\d{4}-\d\d-\d\d-\d{6}$"))
        (sub,) = os.listdir(share)
        out = os.path.join(share, sub)
        self.assertEqual(sorted(os.listdir(out)), ["a.jpg", "c.png"])  # the album's items only
        B.until(lambda: B.opened(self.opened) == [out], "the share folder to open")
        self.assertEqual({n: G.sha(p) for n, p in self.path.items()}, before)  # originals only read
        self.assertEqual(self.albums_of("a.jpg"), ["Album|Trip"])  # sidecars only read

    # ------------------------------------------------------------ an album whose items all went
    def test_album_leaves_the_list_once_its_items_are_trashed(self):
        G.write_tags(self.path["a.jpg"], ["Album|Trip"])
        G.write_tags(self.path["b.jpg"], ["Album|Trip"])
        G.write_tags(self.path["d.jpg"], ["Album|Party"])
        s = self.start()
        page = self.page_for(s)
        dlg = self.dlg(page)
        B.expect(self.album(page, "Trip").locator(".ct")).to_have_text("2")
        self.open_album(page, "Trip", ["a.jpg", "b.jpg"])
        self.box(page, "a.jpg").click()
        self.box(page, "b.jpg").click()
        page.keyboard.press("t")
        B.expect(dlg.get_by_role("heading")).to_have_text("Trash 2 files?")
        dlg.get_by_role("button", name="Trash 2 files").click()
        B.expect(page.locator("#toast > span")).to_have_text("Done: 2 files trashed.")
        self.assertFalse(os.path.exists(self.path["a.jpg"]))
        self.assertFalse(os.path.exists(self.path["b.jpg"]))
        # Trip is no longer listed; Party, whose item is still here, is
        B.expect(self.album(page, "Trip")).to_have_count(0)
        B.expect(self.album(page, "Party").locator(".ct")).to_have_text("1")
        B.expect(page.locator("#allist [data-al]")).to_have_count(1)
        # and a reload agrees
        page.reload()
        B.expect(page.locator("body")).to_have_attribute("data-ready", "1")
        B.expect(self.album(page, "Trip")).to_have_count(0)
        B.expect(self.album(page, "Party")).to_be_visible()


if __name__ == "__main__":
    import unittest
    unittest.main()
