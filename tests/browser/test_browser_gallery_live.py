#!/usr/bin/env python3
"""The gallery's Live Photos in headless Chromium: a pair is one tile, the still's (data-live="1", a Live badge;
the MOV is no tile of its own). Trash and Erase on it confirm with the line saying its short video goes too
(p.livenote), cancelled here, so nothing is deleted; the large view's Play Live (#vlive) asks for the MOV. The
guard's refusal is reachable only when the gallery doesn't know the pair: here, the MOV moved out of the library
(the plan still names it), so Trash or Erase of the still is refused in the confirm dialog, naming the MOV and
saying it is outside the library, and no job starts.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_live.py

Synthetic media in a throwaway HOME: a Pillow JPG still in the photo library and a short H.264 MOV in the
personal footage, each where intake files it, plus the plan.json intake would have written for them, each
row naming the other as its live_pair (as tests/test_live_photos.py's pair_plan does). A lone JPG beside
them is no Live Photo. The guard is live_photos.refusals() inside gallery.py's trash() and erase(); the
real intake.py would run the job, but none must start. Hooks: as tests/browser/test_browser_gallery_dialogs.py
(the confirm dialog [data-dialog=confirm], its refusal in its <pre>, data-job set once a job starts), the tile's
data-live, p.livenote, #vlive (data-live: the MOV's id).

pick() is the one place that selects tiles. Every test also fails on a native dialog or an uncaught page error,
and checks that the originals are unchanged.
"""
import glob, os, re, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (fixtures and the server wrapper only)
import test_gallery_bursts as GB  # noqa: E402  (the plan entry helper)
from test_browser_gallery_media_kinds import clip  # noqa: E402  (a short H.264 clip; skips without an encoder)

STILL, MOV, LONE = "IMG_0042.JPG", "IMG_0042.MOV", "IMG_0050.JPG"
CID = "1F2E3D4C-0000-4000-8000-ABCDEF012345"


class GalleryLivePhotoBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-live-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        lib = os.path.join(self.home, "Pictures/library")
        vids = os.path.join(self.home, "Videos/personal")
        os.makedirs(self.state)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=lib,
                        PERSONAL_FOOTAGE=vids,
                        MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)  # the real intake.py (no job may start)
        self.path = {STILL: os.path.join(lib, "2026/2026-11", STILL),
                     MOV: os.path.join(vids, "2026/2026-11", MOV),
                     LONE: os.path.join(lib, "2026/2026-11", LONE)}
        G.img(self.path[STILL], (200, 30, 30), (400, 300))
        G.img(self.path[LONE], (30, 200, 30), (400, 300))
        clip(self.path[MOV], seconds=2)
        self.live_plan()
        self.orig = {n: G.sha(p) for n, p in self.path.items()}
        self.servers, self.native, self.errors, self.posts = [], [], [], []
        self.addCleanup(lambda: [s.stop() for s in self.servers])

    def live_plan(self):
        """The plan.json intake writes for a Live Photo: each half's live_pair names the other's rel, both carry
        Apple's content id; the MOV starts ~1.5 s before the still. The lone JPG has no partner."""
        still = GB.entry(self.path[STILL], "2026-11-08T07:15:01.500000", device="apple-iphone-15")
        mov = GB.entry(self.path[MOV], "2026-11-08T07:15:00", device="apple-iphone-15")
        lone = GB.entry(self.path[LONE], "2026-11-08T09:00:00", device="apple-iphone-15")
        still.update(live_pair=mov["rel"], content_id=CID)
        mov.update(live_pair=still["rel"], content_id=CID)
        lone.update(live_pair=None, content_id=None)
        b = os.path.join(self.state, "batches", "b1")
        os.makedirs(b, exist_ok=True)
        with open(os.path.join(b, "plan.json"), "w") as f:
            __import__("json").dump([still, mov, lone], f)

    def move_mov_out(self):
        """The MOV moved out of the library (a folder the gallery doesn't show); the plan names it there, so the
        guard still pairs it, but the gallery's scan doesn't: the still is a plain tile."""
        out = os.path.join(self.home, "elsewhere", MOV)
        os.makedirs(os.path.dirname(out))
        os.replace(self.path[MOV], out)
        self.path[MOV] = out
        self.live_plan()

    def page(self):
        s = G.Server(self.env)
        self.servers.append(s)
        page = self.new_page()
        page.on("dialog", lambda d: (self.native.append(f"{d.type}: {d.message}"), d.dismiss()))
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", lambda r: self.posts.append(r.url) if r.method == "POST" else None)
        self.open(page, s)
        self.addCleanup(lambda: self.assertEqual(self.native, [], "a native dialog fired"))
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))
        return page

    # ------------------------------------------------------------ hooks
    def pick(self, page, *names):
        """Select the named tiles: a Live Photo is one tile, the still's."""
        for n in names:
            page.get_by_role("checkbox", name=f"select {n}", exact=True).click()
        B.expect(self.bar(page)).to_contain_text(f"{len(names)} selected")

    def bar(self, page):
        return page.get_by_role("toolbar", name="Selection actions")

    def dlg(self, page):
        return page.locator("[data-dialog=confirm]")

    def assert_no_job(self, page):
        """Nothing deleted, no job started: no job status file, the dialog never in its job state, never polled."""
        B.expect(self.dlg(page)).not_to_have_attribute("data-job", re.compile(".*"))
        self.assertEqual(glob.glob(os.path.join(self.state, "jobs", "*.json")), [])
        self.assertFalse([u for u in self.posts if "/api/job" in u], self.posts)
        for n, p in self.path.items():
            self.assertTrue(os.path.isfile(p), n)
            self.assertEqual(G.sha(p), self.orig[n], n)

    def refused(self, page, path, go, verb):
        """Click the dialog's go button and check the refusal: a 400 from path, its words in the dialog's <pre>
        naming the MOV where it is now and saying it is outside the library (Select both halves can't be done
        here), the dialog still open with its button usable again, and no job."""
        dlg = self.dlg(page)
        with page.expect_response(lambda r: r.url.endswith(path)) as resp:
            go.click()
        self.assertEqual(resp.value.status, 400)
        out = dlg.locator("pre")
        B.expect(out).to_be_visible()
        B.expect(out).to_contain_text(f"not {verb} anything")
        B.expect(out).to_contain_text(f"{STILL} goes with {self.path[MOV]}")
        B.expect(out).to_contain_text("not in the gallery's library")
        B.expect(out).not_to_contain_text("Select both halves")
        B.expect(dlg).to_be_visible()
        B.expect(go).to_be_enabled()
        self.assert_no_job(page)
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        self.assert_no_job(page)
        for n in (STILL, LONE):  # every tile still there
            B.expect(page.locator(f'[data-item="{n}"]')).to_have_count(1)

    # ------------------------------------------------------------ one tile per pair
    def test_a_pair_is_one_tile_with_the_live_badge(self):
        page = self.page()
        B.expect(page.locator(f'#list [data-item="{STILL}"]')).to_have_attribute("data-live", "1")
        B.expect(page.locator(f'#list [data-item="{MOV}"]')).to_have_count(0)
        B.expect(page.locator(f'#list [data-item="{LONE}"]')).not_to_have_attribute("data-live", "1")

    def test_trash_and_erase_of_the_tile_say_the_video_goes_too(self):
        page = self.page()
        dlg = self.dlg(page)
        self.pick(page, STILL)
        for key, title, go, needs_type in (("t", "Trash 1 file?", "Trash 1 file", False),
                                           ("e", "Erase 1 file everywhere?", "Erase 1 file", True)):
            with self.subTest(action=title):
                page.keyboard.press(key)
                B.expect(dlg).to_be_visible()
                B.expect(dlg.get_by_role("heading")).to_have_text(title)
                B.expect(dlg.locator(".mnames")).to_contain_text(STILL)
                B.expect(dlg.locator("p.livenote")).to_have_text("It is a Live Photo: its short video goes with it.")
                button = dlg.get_by_role("button", name=go)
                if needs_type:
                    B.expect(button).to_be_disabled()
                else:
                    B.expect(button).to_be_enabled()
                B.expect(dlg.locator("pre")).to_be_hidden()  # no refusal shown
                dlg.get_by_role("button", name="Cancel").click()
                B.expect(dlg).to_be_hidden()
                B.expect(self.bar(page)).to_contain_text("1 selected")  # Cancel keeps the selection
        self.assertFalse([u for u in self.posts if re.search(r"/api/(trash|erase)$", u)], self.posts)
        self.assert_no_job(page)  # both files, the still and its MOV, untouched

    def test_a_lone_photo_with_the_pair_counts_the_pair_once(self):
        page = self.page()
        dlg = self.dlg(page)
        self.pick(page, STILL, LONE)
        page.keyboard.press("t")
        B.expect(dlg.get_by_role("heading")).to_have_text("Trash 2 files?")
        B.expect(dlg.locator("p.livenote")).to_have_text("1 of these is a Live Photo: the short video of each goes with it.")
        dlg.get_by_role("button", name="Cancel").click()
        self.assert_no_job(page)

    def test_play_live_asks_for_the_mov(self):
        page = self.page()
        page.locator(f'#list [data-item="{STILL}"]').focus()
        page.keyboard.press("Enter")
        b = page.locator("#vlive")
        B.expect(b).to_be_visible()
        B.expect(b).to_have_text("Play Live")
        mid = b.get_attribute("data-live")
        with page.expect_request(lambda r: r.url.endswith(f"/m/{mid}")):
            b.click()  # whether this Chromium decodes H.264 or not, the MOV is what it fetches
        self.assert_no_job(page)

    # ------------------------------------------------------------ the gallery doesn't know the pair: refused
    def test_trash_of_the_still_is_refused_with_the_mov_outside_the_library(self):
        self.move_mov_out()
        page = self.page()
        B.expect(page.locator(f'#list [data-item="{STILL}"]')).not_to_have_attribute("data-live", "1")
        self.pick(page, STILL)
        page.keyboard.press("t")
        dlg = self.dlg(page)
        B.expect(dlg.get_by_role("heading")).to_have_text("Trash 1 file?")
        self.refused(page, "/api/trash", dlg.get_by_role("button", name="Trash 1 file"), "trashing")

    def test_erase_with_another_file_is_refused_too(self):
        """A lone photo in the selection doesn't let the half through: nothing of the two goes."""
        self.move_mov_out()
        page = self.page()
        self.pick(page, LONE, STILL)
        page.keyboard.press("e")
        dlg = self.dlg(page)
        B.expect(dlg.get_by_role("heading")).to_have_text("Erase 2 files everywhere?")
        dlg.get_by_role("textbox", name="Type ERASE").fill("ERASE")
        self.refused(page, "/api/erase", dlg.get_by_role("button", name="Erase 2 files"), "erasing")
        B.expect(dlg.locator("pre")).not_to_contain_text(LONE)

