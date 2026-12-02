#!/usr/bin/env python3
"""The gallery's Live Photo pairs (docs/gallery.md, "Live Photos"): one tile per pair, the still's, with a Live
badge (lp); its MOV is never a tile, a count or a match of its own while the still is in the library; Trash,
Erase, Share and Keep on the still's tile take the MOV too, so the deletion guard (live_photos.refusals) never
refuses a normal selection; the large view's Play Live (live_detail) names the MOV. The pairs come from plan.json
(live_photos.library_groups), as the guard's do. Placeholder files in a throwaway state folder; no server, no
exiftool, no media is read.

  python3 -I -m unittest discover -s tests -p test_gallery_live.py
"""
import json, os, shutil, sys, tempfile, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402,F401  (hermetic config; puts media_intake/ on sys.path)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "media_intake"))
import gallery  # noqa: E402
import live_photos  # noqa: E402


def touch(p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(b"x")
    return p


class LiveHome(unittest.TestCase):
    """A library month with IMG_1.HEIC + IMG_1.MOV (a Live Photo, by plan.json's live_pair) and IMG_2.HEIC alone."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-live-")
        self.state = os.path.join(self.tmp, "state")
        self.lib = os.path.join(self.tmp, "lib")
        month = os.path.join(self.lib, "2026", "2026-11")
        self.heic, self.mov = touch(os.path.join(month, "IMG_1.HEIC")), touch(os.path.join(month, "IMG_1.MOV"))
        self.other = touch(os.path.join(month, "IMG_2.HEIC"))
        self.plan([dict(rel="DCIM/IMG_1.HEIC", action="file", dst=self.heic, live_pair="DCIM/IMG_1.MOV"),
                   dict(rel="DCIM/IMG_1.MOV", action="file", dst=self.mov, live_pair="DCIM/IMG_1.HEIC"),
                   dict(rel="DCIM/IMG_2.HEIC", action="file", dst=self.other, live_pair=None)])
        for p in (mock.patch.object(gallery, "STATE", self.state), mock.patch.object(gallery, "ROOTS", [self.lib]),
                  mock.patch.object(gallery.intake, "LIB_ROOTS", [self.lib]),
                  mock.patch.object(gallery.intake, "STATE", self.state)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan(self, rows, batch="b1"):
        b = os.path.join(self.state, "batches", batch)
        os.makedirs(b, exist_ok=True)
        with open(os.path.join(b, "plan.json"), "w") as f:
            json.dump(rows, f)

    def item(self, path, day=1):
        media = "video" if path.lower().endswith(".mov") else "photo"
        it = dict(path=path, root=self.lib, tags=[], tagslist=[], pick="", rating="", gone=False, media=media,
                  show="video" if media == "video" else "image", date=f"2026-11-{day:02d} 10:00", size=1,
                  burst=None, burst_pos=None, ext=os.path.splitext(path)[1].lower())
        gallery.facts(it)
        return it

    def app(self, paths=None):
        items = [self.item(p, day=k + 1) for k, p in enumerate(paths or (self.heic, self.mov, self.other))]
        gallery.attach_live(items, self.state)
        return gallery.App(items)


class LibraryGroupsTest(LiveHome):
    def test_a_pair_names_each_other_and_a_lone_still_nothing(self):
        g = live_photos.library_groups([self.heic, self.mov, self.other], self.state)
        self.assertEqual(g, {self.heic: [self.mov], self.mov: [self.heic]})

    def test_a_half_alone_in_the_library_is_in_no_group(self):
        self.assertEqual(live_photos.library_groups([self.heic, self.other], self.state), {})

    def test_a_heic_and_its_jpg_export_share_the_mov(self):
        jpg = touch(os.path.join(self.lib, "2026", "2026-11", "IMG_1.JPG"))
        self.plan([dict(rel="DCIM/IMG_1.JPG", action="file", dst=jpg, live_pair="DCIM/IMG_1.MOV"),
                   dict(rel="DCIM/IMG_1.MOV", action="file", dst=self.mov, live_pair="DCIM/IMG_1.JPG")], "b2")
        g = live_photos.library_groups([self.heic, self.mov, jpg], self.state)
        self.assertEqual(g[self.heic], sorted([self.mov, jpg]))
        self.assertEqual(g[self.mov], sorted([self.heic, jpg]))

    def test_a_released_file_pairs_by_its_library_place_and_links_resolve(self):
        rel_still = touch(os.path.join(self.lib, "2026", "2026-11", "IMG_9.HEIC"))
        rel_mov = touch(os.path.join(self.lib, "2026", "2026-11", "IMG_9.MOV"))
        review = os.path.join(self.state, "review")
        self.plan([dict(rel="a/IMG_9.HEIC", action="review", dst=os.path.join(review, "IMG_9.HEIC"),
                        lib_dst=rel_still, live_pair="a/IMG_9.MOV"),
                   dict(rel="a/IMG_9.MOV", action="review", dst=os.path.join(review, "IMG_9.MOV"),
                        lib_dst=rel_mov, live_pair="a/IMG_9.HEIC")], "b3")
        link = os.path.join(self.tmp, "lib-link")
        os.symlink(self.lib, link)
        via = [os.path.join(link, os.path.relpath(p, self.lib)) for p in (rel_still, rel_mov)]
        self.assertEqual(live_photos.library_groups(via, self.state), {via[0]: [via[1]], via[1]: [via[0]]})

    def test_no_state_or_a_broken_plan_pairs_nothing(self):
        self.assertEqual(live_photos.library_groups([self.heic], os.path.join(self.tmp, "none")), {})
        with open(os.path.join(self.state, "batches", "b1", "plan.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(live_photos.library_groups([self.heic, self.mov], self.state), {})


class ListingTest(LiveHome):
    def test_attach_live_marks_the_mov_hidden_and_both_halves_linked(self):
        items = [self.item(p) for p in (self.heic, self.mov, self.other)]
        self.assertEqual(gallery.attach_live(items, self.state), 2)
        self.assertEqual([it["live"] for it in items], [[1], [0], []])
        self.assertEqual([it["live_hide"] for it in items], [False, True, False])

    def test_a_pair_is_one_tile_the_still_with_lp(self):
        app = self.app()
        out = app.listing({})
        self.assertEqual(out["total"], 2)  # a pair counts once
        rows = {r["n"]: r for r in out["items"]}
        self.assertEqual(sorted(rows), ["IMG_1.HEIC", "IMG_2.HEIC"])
        self.assertIs(rows["IMG_1.HEIC"].get("lp"), True)
        self.assertNotIn("lp", rows["IMG_2.HEIC"])

    def test_the_videos_filter_does_not_list_a_live_photos_mov(self):
        self.assertEqual(self.app().listing({"kind": "video"})["total"], 0)

    def test_a_search_matching_only_the_mov_lists_nothing_for_the_pair(self):
        self.assertEqual(self.app().listing({"q": "IMG_1.MOV"})["total"], 0)

    def test_matching_carries_lp(self):
        rows = {r["n"]: r for r in self.app().matching({})["items"]}
        self.assertTrue(rows["IMG_1.HEIC"]["lp"])

    def test_with_the_still_gone_the_mov_is_a_plain_tile(self):
        app = self.app()
        app.items[0]["gone"] = True
        rows = app.listing({})["items"]
        self.assertEqual(sorted(r["n"] for r in rows), ["IMG_1.MOV", "IMG_2.HEIC"])
        self.assertFalse(any(r.get("lp") for r in rows))

    def test_live_detail_names_the_mov_for_play_live(self):
        app = self.app()
        self.assertEqual(app.live_detail(app.items[0]), dict(id=1, src="/m/1", name="IMG_1.MOV"))
        self.assertIsNone(app.live_detail(app.items[1]))  # the MOV itself plays as a video
        self.assertIsNone(app.live_detail(app.items[2]))
        app.items[1]["show"] = "none"  # no browser preview for it: the large view shows no Play Live
        self.assertIsNone(app.live_detail(app.items[0])["src"])

    def test_facets_count_a_pair_once(self):
        f = self.app().facets()
        self.assertEqual(f["total"], 2)
        self.assertEqual(f["counts"].get("kind:video", 0), 0)
        self.assertEqual(f["counts"]["kind:photo"], 2)


class ActionsTest(LiveHome):
    def started(self, app):
        jobs = []
        app.start_job = lambda label_, argsets, ids, hold=True: jobs.append((label_, argsets, ids)) or "job1"
        return jobs

    def test_trash_and_erase_of_the_still_take_the_mov_and_are_not_refused(self):
        for name, confirm in (("trash", True), ("erase", "ERASE")):
            with self.subTest(name):
                app = self.app()
                jobs = self.started(app)
                msg = getattr(app, name)([0], confirm)
                self.assertIn(" 1", msg)  # a pair counts once
                (label_, argsets, ids), = jobs
                self.assertEqual(ids, [0, 1])
                self.assertIn(self.heic, argsets[0])
                self.assertIn(self.mov, argsets[0])

    def test_the_mov_already_deleted_is_not_added(self):
        app = self.app()
        jobs = self.started(app)
        os.remove(self.mov)
        app.trash([0], True)
        self.assertEqual(jobs[0][2], [0])

    def test_share_copies_both_halves(self):
        app = self.app()
        jobs = self.started(app)
        app.share_out = os.path.join(self.tmp, "share")
        with mock.patch.object(gallery.label, "refused", return_value=[]):
            app.share([0])
        (label_, argsets, ids), = jobs
        self.assertEqual(ids, [0, 1])
        self.assertEqual([os.path.basename(p) for p in argsets[0][1:3]], ["IMG_1.HEIC", "IMG_1.MOV"])

    def test_keep_writes_both_sidecars_and_counts_the_pair_once(self):
        app = self.app()
        blocks = []
        with mock.patch.object(app, "ensure_sidecar", side_effect=lambda it: it["path"] + ".xmp"), \
                mock.patch.object(app, "run_exiftool", side_effect=blocks.extend), \
                mock.patch.object(app, "snapshots", return_value={}), \
                mock.patch.object(app, "refresh"), \
                mock.patch.object(app, "journal", side_effect=lambda kind, before, msg: msg):
            msg = app.keep([0])
        self.assertEqual([b[-1] for b in blocks], [self.heic + ".xmp", self.mov + ".xmp"])
        self.assertTrue(msg.startswith("Kept 1."), msg)

    def test_a_lone_photo_is_unchanged(self):
        app = self.app()
        jobs = self.started(app)
        self.assertEqual(app.trash([2], True), "trashing 1")
        self.assertEqual(jobs[0][2], [2])


if __name__ == "__main__":
    unittest.main()
