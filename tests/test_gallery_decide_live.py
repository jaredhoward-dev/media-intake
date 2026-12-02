#!/usr/bin/env python3
"""Suggested junk's Apply (App.decide) and Live Photos: a still marked Trash goes with its MOV; a favourite or kept
mark on either half skips the pair ("Skipped N"); a Trash the guard would refuse is refused before Keep writes a
sidecar, so Apply never half-applies. Placeholder files in a throwaway state folder (test_gallery_live's LiveHome);
no server, no exiftool, no media is read.

  python3 -I -m unittest discover -s tests -p test_gallery_decide_live.py
"""
import os, sys, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_gallery_live as TL  # noqa: E402  (LiveHome: IMG_1.HEIC + IMG_1.MOV paired, IMG_2.HEIC alone)

gallery = TL.gallery


class DecideLiveTest(TL.LiveHome):
    def setUp(self):
        super().setUp()
        self.a = self.app()
        for it in self.a.items:
            it["fav"], it["kept"] = False, False
        self.jobs, self.kept = [], []
        self.a.start_job = lambda label_, argsets, ids, hold=True: self.jobs.append((label_, argsets, ids)) or "j"
        self.a.keep = lambda ids: self.kept.append(list(ids)) or dict(result=f"Kept {len(ids)}.")
        p = mock.patch.object(self.a, "refresh")  # the marks below stand for what the sidecars say
        p.start()
        self.addCleanup(p.stop)

    def test_a_live_still_marked_trash_takes_its_mov(self):
        r = self.a.decide([2], [0], True)
        (label_, argsets, ids), = self.jobs
        self.assertEqual(ids, [0, 1])
        self.assertIn(self.mov, argsets[0])
        self.assertEqual(r["trashed"], [0])
        self.assertEqual(r["result"], "Kept 1. Trashing 1.")

    def test_a_kept_or_starred_mov_skips_the_pair(self):
        for mark in ("kept", "fav"):
            with self.subTest(mark):
                self.jobs.clear()
                self.a.items[1][mark] = True
                r = self.a.decide([], [0, 2], True)
                self.a.items[1][mark] = False
                (label_, argsets, ids), = self.jobs
                self.assertEqual(ids, [2])  # the lone still goes; neither half of the pair does
                self.assertNotIn(self.heic, argsets[0])
                self.assertNotIn(self.mov, argsets[0])
                self.assertEqual(r["result"], "Trashing 1. Skipped 1: favorite/kept.")
                self.assertEqual(r["trashed"], [2])

    def test_a_refused_trash_writes_no_keep(self):
        refuse = [("IMG_1.HEIC", ["IMG_1.MOV"])]
        with mock.patch.object(gallery.intake.live_photos, "refusals", return_value=refuse), \
                mock.patch.object(gallery.intake.live_photos, "refusal_message", return_value="half a Live Photo"):
            with self.assertRaisesRegex(ValueError, "half a Live Photo"):
                self.a.decide([2], [0], True)
        self.assertEqual(self.kept, [], "Keep was written though Trash was refused")
        self.assertEqual(self.jobs, [])

    def test_not_a_library_file_writes_no_keep(self):
        with mock.patch.object(gallery.intake, "trash_allowed", return_value=False):
            with self.assertRaisesRegex(ValueError, "not library files"):
                self.a.decide([2], [0], True)
        self.assertEqual((self.kept, self.jobs), ([], []))

    def test_all_skipped_still_writes_keep(self):
        self.a.items[0]["fav"] = True
        r = self.a.decide([2], [0], True)
        self.assertEqual(self.kept, [[2]])
        self.assertEqual(self.jobs, [])
        self.assertEqual(r["result"], "Kept 1. Skipped 1: favorite/kept.")


class RefusalWordsTest(TL.LiveHome):
    """A refusal in the gallery means the other half is not in its library (a tile takes the half it knows), so the
    words say so instead of "Select both halves", which can't be done there."""

    def test_trash_and_erase_refusals_say_the_half_is_outside_the_library(self):
        outside = os.path.join(self.tmp, "elsewhere", "IMG_1.MOV")
        for name, confirm, verb in (("trash", True, "trashing"), ("erase", "ERASE", "erasing")):
            with self.subTest(name):
                a = self.app([self.heic, self.other])  # the gallery doesn't know the pair: no MOV in it
                a.start_job = mock.Mock()
                with mock.patch.object(gallery.intake.live_photos, "refusals", return_value=[(self.heic, outside)]):
                    with self.assertRaises(ValueError) as cm:
                        getattr(a, name)([0], confirm)
                msg = str(cm.exception)
                self.assertIn(f"not {verb} anything", msg)
                self.assertIn(outside, msg)
                self.assertIn("not in the gallery's library", msg)
                self.assertNotIn("Select both halves", msg)
                a.start_job.assert_not_called()


class SpaceTextTest(TL.LiveHome):
    """Free up space with Text in photos on: the section's files whose photo text matches (text_hits), not the ones
    whose file name or tags do, as the chip "Text in photos: q" says."""

    def test_text_in_photos_narrows_a_space_section_by_photo_text(self):
        a = self.app()
        with mock.patch.object(a, "space_ids", return_value=[0, 2]), \
                mock.patch.object(a, "text_hits", return_value=([2], "Text in photos: IMG_1")):
            out = a.listing({"space": "videos", "q": "IMG_1", "qtext": "1"})
            self.assertEqual([r["n"] for r in out["items"]], ["IMG_2.HEIC"])  # by its text, not its name
            plain = a.listing({"space": "videos", "q": "IMG_1"})
            self.assertEqual([r["n"] for r in plain["items"]], ["IMG_1.HEIC"])  # by its name, without the box

    def test_an_unreadable_text_index_says_so(self):
        a = self.app()
        with mock.patch.object(a, "space_ids", return_value=[0, 2]), \
                mock.patch.object(a, "text_hits", return_value=([], "The text index can't be read (x)")):
            out = a.listing({"space": "videos", "q": "word", "qtext": "1"})
        self.assertEqual(out["total"], 0)
        self.assertIn("can't be read", out["note"])


if __name__ == "__main__":
    unittest.main()
