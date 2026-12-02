#!/usr/bin/env python3
"""The gallery's Live Photo guard in headless Chromium: Trash or Erase of one half of an iPhone Live Photo
(the still or its MOV) is refused in the confirm dialog, naming the other half, and starts no job; both
halves selected get the usual confirm dialog (cancelled here, so nothing is deleted).

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_live.py

Synthetic media in a throwaway HOME: a Pillow JPG still in the photo library and a short H.264 MOV in the
personal footage, each where intake files it, plus the plan.json intake would have written for them, each
row naming the other as its live_pair (as tests/test_live_photos.py's pair_plan does). A lone JPG beside
them is no Live Photo. The guard is live_photos.refusals() inside gallery.py's trash() and erase(); the
real intake.py would run the job, but none must start. Hooks: as tests/browser/test_browser_gallery_dialogs.py
(the confirm dialog [data-dialog=confirm], its refusal in its <pre>, data-job set once a job starts).

Today a pair shows as two tiles; pick() is the one place that selects halves, so a one-tile Live display
only changes that helper. Every test also fails on a native dialog or an uncaught page error, and checks
that the originals are unchanged.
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
        os.makedirs(b)
        with open(os.path.join(b, "plan.json"), "w") as f:
            __import__("json").dump([still, mov, lone], f)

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
    def pick(self, page, *halves):
        """Select the named halves of the pair (and any other file named). Today each half is its own tile with
        its own checkbox; when a Live Photo shows as one tile, this is the helper to change."""
        for n in halves:
            page.get_by_role("checkbox", name=f"select {n}", exact=True).click()
        B.expect(self.bar(page)).to_contain_text(f"{len(halves)} selected")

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

    def refused(self, page, path, go, half, partner, verb):
        """Click the dialog's go button and check the refusal: a 400 from path, its words in the dialog's <pre>
        naming the partner, the dialog still open with its button usable again, and no job."""
        dlg = self.dlg(page)
        with page.expect_response(lambda r: r.url.endswith(path)) as resp:
            go.click()
        self.assertEqual(resp.value.status, 400)
        out = dlg.locator("pre")
        B.expect(out).to_be_visible()
        B.expect(out).to_contain_text(f"Refused: not {verb} anything:")
        B.expect(out).to_contain_text("half of an iPhone Live Photo")
        B.expect(out).to_contain_text(f"{half} goes with {self.path[partner]}")
        B.expect(out).to_contain_text("Select both halves to delete the Live Photo whole.")
        B.expect(dlg).to_be_visible()
        B.expect(go).to_be_enabled()
        self.assert_no_job(page)
        dlg.get_by_role("button", name="Cancel").click()
        B.expect(dlg).to_be_hidden()
        self.assert_no_job(page)
        for n in self.path:  # every tile still there
            B.expect(page.locator(f'[data-item="{n}"]')).to_have_count(1)

    # ------------------------------------------------------------ one half: refused
    def test_trash_of_the_still_alone_is_refused_naming_the_mov(self):
        page = self.page()
        self.pick(page, STILL)
        page.keyboard.press("t")
        dlg = self.dlg(page)
        B.expect(dlg.get_by_role("heading")).to_have_text("Trash 1 file?")
        self.refused(page, "/api/trash", dlg.get_by_role("button", name="Trash 1 file"), STILL, MOV, "trashing")

    def test_erase_of_the_mov_alone_is_refused_naming_the_still(self):
        page = self.page()
        self.pick(page, MOV)
        page.keyboard.press("e")
        dlg = self.dlg(page)
        B.expect(dlg.get_by_role("heading")).to_have_text("Erase 1 file everywhere?")
        dlg.get_by_role("textbox", name="Type ERASE").fill("ERASE")
        self.refused(page, "/api/erase", dlg.get_by_role("button", name="Erase 1 file"), MOV, STILL, "erasing")

    def test_one_half_with_another_file_is_refused_too(self):
        """A lone photo in the selection doesn't let the half through: nothing of the three goes."""
        page = self.page()
        self.pick(page, LONE, MOV)
        page.keyboard.press("t")
        dlg = self.dlg(page)
        self.refused(page, "/api/trash", dlg.get_by_role("button", name="Trash 2 files"), MOV, STILL, "trashing")
        B.expect(dlg.locator("pre")).not_to_contain_text(LONE)

    # ------------------------------------------------------------ both halves: the usual dialog
    def test_both_halves_get_the_usual_confirm_dialogs(self):
        page = self.page()
        dlg = self.dlg(page)
        self.pick(page, STILL, MOV)
        for key, title, go, needs_type in (("t", "Trash 2 files?", "Trash 2 files", False),
                                           ("e", "Erase 2 files everywhere?", "Erase 2 files", True)):
            with self.subTest(action=title):
                page.keyboard.press(key)
                B.expect(dlg).to_be_visible()
                B.expect(dlg.get_by_role("heading")).to_have_text(title)
                B.expect(dlg.locator(".mnames")).to_contain_text(STILL)
                B.expect(dlg.locator(".mnames")).to_contain_text(MOV)
                button = dlg.get_by_role("button", name=go)
                if needs_type:
                    B.expect(button).to_be_disabled()
                    B.expect(dlg).to_contain_text("Type ERASE in capital letters to confirm")
                else:
                    B.expect(button).to_be_enabled()
                B.expect(dlg.locator("pre")).to_be_hidden()  # no refusal shown
                B.expect(dlg).not_to_contain_text("Live Photo")
                dlg.get_by_role("button", name="Cancel").click()
                B.expect(dlg).to_be_hidden()
                B.expect(self.bar(page)).to_contain_text("2 selected")  # Cancel keeps the selection
        self.assertFalse([u for u in self.posts if re.search(r"/api/(trash|erase)$", u)], self.posts)
        self.assert_no_job(page)
