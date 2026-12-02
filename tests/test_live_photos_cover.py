#!/usr/bin/env python3
"""Tests for the Live Photo guard's edges (live_photos.py): plans from before live_pair, a refile, a broken
plan.json, and erase of a quarantined half.

  python3 -I -m unittest discover -s tests -p test_live_photos_cover.py

Synthetic only: a throwaway HOME and state folder whose plan.json names placeholder files (no media is read).
"""
import json, os, sys, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_live_photos as tlp  # noqa: E402  (its Home; imported as a module so its tests don't run twice)

import live_photos  # noqa: E402


T0, at, touch = tlp.T0, tlp.at, tlp.touch


class CoverHome(tlp.Home):
    def month(self):
        return os.path.join(self.lib, "2026", "2026-11")

    def write_plan(self, rows, batch="b1", text=None):
        b = os.path.join(self.state, "batches", batch)
        os.makedirs(b, exist_ok=True)
        with open(os.path.join(b, "plan.json"), "w") as f:
            f.write(text if text is not None else json.dumps(rows))
        return b


class OldPlanTest(CoverHome):
    """A plan written before plan recorded live_pair (no key): the pair is found from the plan's own rows."""

    def old_rows(self, heic, mov, **mov_extra):
        return [dict(rel="DCIM/IMG_1.HEIC", action="file", dst=heic, lib_dst=heic, date=T0, device="d1"),
                dict(dict(rel="DCIM/IMG_1.MOV", action="file", dst=mov, lib_dst=mov, date=at(-1.5), device="d1"),
                     **mov_extra)]

    def test_old_plan_pairs_by_name_and_clock(self):
        heic, mov = touch(os.path.join(self.month(), "IMG_1.HEIC")), touch(os.path.join(self.month(), "IMG_1.MOV"))
        self.write_plan(self.old_rows(heic, mov))
        self.assertEqual(live_photos.refusals([heic], self.state), [(heic, mov)])
        self.assertEqual(live_photos.refusals([mov], self.state), [(mov, heic)])
        self.assertEqual(live_photos.refusals([heic, mov], self.state), [])

    def test_old_plan_pairs_by_content_id_whatever_the_names(self):
        heic, mov = touch(os.path.join(self.month(), "IMG_1.HEIC")), touch(os.path.join(self.month(), "x.MOV"))
        rows = self.old_rows(heic, mov, rel="DCIM/IMG_9.MOV", date=at(60))
        rows[0]["content_id"] = rows[1]["content_id"] = "CID-1"
        self.write_plan(rows)
        self.assertEqual(live_photos.refusals([heic], self.state), [(heic, mov)])

    def test_old_plan_far_apart_is_no_pair_and_a_recorded_null_is_kept(self):
        heic, mov = touch(os.path.join(self.month(), "IMG_1.HEIC")), touch(os.path.join(self.month(), "IMG_1.MOV"))
        self.write_plan(self.old_rows(heic, mov, date=at(30)))
        self.assertEqual(live_photos.refusals([heic], self.state), [])
        rows = self.old_rows(heic, mov)  # a plan that recorded live_pair: null means not a pair
        for r in rows:
            r["live_pair"] = None
        self.write_plan(rows)
        self.assertEqual(live_photos.refusals([heic], self.state), [])

    def test_trash_of_one_half_from_an_old_plan_is_refused(self):
        heic, mov = touch(os.path.join(self.month(), "IMG_1.HEIC")), touch(os.path.join(self.month(), "IMG_1.MOV"))
        self.write_plan(self.old_rows(heic, mov))
        out = self.intake("trash", heic, code=1)
        self.assertIn(mov, out)
        self.assertTrue(os.path.exists(heic) and os.path.exists(mov))


class RefileTest(CoverHome):
    def test_pair_follows_a_refile(self):
        """refile rekeys plan.json's dst and lib_dst: the guard finds the moved half at its new place."""
        import refile
        heic, mov, _ = self.pair_plan()
        new = os.path.join(self.lib, "2025", "2025-03", "IMG_1.MOV")
        os.makedirs(os.path.dirname(new))
        os.replace(mov, new)
        with mock.patch.object(refile.intake, "STATE", self.state):
            n, _why = refile._rekey_plans({mov: new})
        self.assertEqual(n, 2)
        self.assertEqual(live_photos.refusals([heic], self.state), [(heic, new)])
        self.assertEqual(live_photos.refusals([new], self.state), [(new, heic)])


class BrokenPlanTest(CoverHome):
    def break_plan(self):
        self.write_plan(None, batch="b9", text="{not json")

    def test_a_broken_plan_refuses_a_still_or_mov_and_names_the_plan(self):
        self.break_plan()
        heic = touch(os.path.join(self.lib, "x.HEIC"))
        with self.assertRaises(live_photos.Unreadable) as cm:
            live_photos.refusals([heic], self.state)
        self.assertIn(os.path.join("b9", "plan.json"), str(cm.exception))
        self.assertEqual(live_photos.refusals([touch(os.path.join(self.lib, "x.PNG"))], self.state), [])

    def test_a_plan_that_is_not_a_list_is_broken_and_a_missing_one_is_not(self):
        self.write_plan({"rel": "x"}, batch="b8")
        self.assertEqual(live_photos.scan(self.state)[1], [os.path.join(self.state, "batches", "b8", "plan.json")])
        os.makedirs(os.path.join(self.state, "batches", "b7"))  # staged, not planned: nothing filed
        self.assertEqual(len(live_photos.scan(self.state)[1]), 1)

    def test_trash_refuses_then_the_split_flag_goes_ahead(self):
        self.break_plan()
        heic = touch(os.path.join(self.lib, "x.HEIC"))
        out = self.intake("trash", heic, code=1)
        self.assertIn("cannot read", out)
        self.assertIn("--split-live-photo", out)
        self.assertTrue(os.path.exists(heic))
        out = self.intake("trash", heic, "--split-live-photo")  # the dry run, past the check
        self.assertIn("check was skipped", out)
        self.assertTrue(os.path.exists(heic))


class BrokenPlanGalleryTest(CoverHome):
    run_action = tlp.GalleryGuardTest.run_action

    def test_gallery_trash_and_erase_refuse_with_a_broken_plan(self):
        os.makedirs(os.path.join(self.state, "batches", "b9"))
        with open(os.path.join(self.state, "batches", "b9", "plan.json"), "w") as f:
            f.write("[")
        heic = touch(os.path.join(self.lib, "x.HEIC"))
        for name, confirm in (("trash", True), ("erase", "ERASE")):
            with self.subTest(name):
                err, started = self.run_action(name, [heic], confirm)
                self.assertIn("plan.json", err or "")
                self.assertEqual(started, [])


class QuarantineTest(CoverHome):
    """erase BATCH takes its quarantined files: one half of a pair there, the other filed, is refused."""

    def quarantine(self, rels):
        quar = os.path.join(self.state, "quarantine", "b1")
        q = {}
        for rel in rels:
            touch(os.path.join(quar, rel))
            q[rel] = dict(reasons=["id"], sha=rel, size=64, dst=None)
        with open(os.path.join(quar, "quarantine.json"), "w") as f:
            json.dump(q, f)
        return quar, q

    def plan(self, heic, mov):
        rows = [dict(rel="DCIM/IMG_1.HEIC", sha="DCIM/IMG_1.HEIC", action="file", dst=heic, lib_dst=heic,
                     live_pair="DCIM/IMG_1.MOV"),
                dict(rel="DCIM/IMG_1.MOV", sha="DCIM/IMG_1.MOV", action="file", dst=mov, lib_dst=mov,
                     live_pair="DCIM/IMG_1.HEIC")]
        self.write_plan(rows)
        return rows

    def test_quarantine_refusals(self):
        heic, mov = os.path.join(self.month(), "IMG_1.HEIC"), touch(os.path.join(self.month(), "IMG_1.MOV"))
        rows = self.plan(heic, mov)  # the still was quarantined (never filed), the MOV was filed
        quar, q = self.quarantine(["DCIM/IMG_1.HEIC"])
        self.assertEqual(live_photos.quarantine_refusals(rows, q, quar),
                         [(os.path.join(quar, "DCIM/IMG_1.HEIC"), mov)])
        quar, q = self.quarantine(["DCIM/IMG_1.HEIC", "DCIM/IMG_1.MOV"])  # both in quarantine: erased whole
        self.assertEqual(live_photos.quarantine_refusals(rows, q, quar), [])
        os.remove(mov)
        quar, q = self.quarantine(["DCIM/IMG_1.HEIC"])  # the partner is already gone
        self.assertEqual(live_photos.quarantine_refusals(rows, q, quar), [])
        with self.assertRaises(live_photos.Unreadable):
            live_photos.quarantine_refusals({"x": 1}, q, quar)

    def test_erase_of_one_quarantined_half_is_refused_before_it_asks(self):
        heic, mov = os.path.join(self.month(), "IMG_1.HEIC"), touch(os.path.join(self.month(), "IMG_1.MOV"))
        self.plan(heic, mov)
        quar, _ = self.quarantine(["DCIM/IMG_1.HEIC"])
        for args in (("b1",), ("b1", "--yes")):
            out = self.intake("erase", *args, code=1)
            self.assertIn("not erasing anything", out)
            self.assertIn(mov, out)
            self.assertIn("media-intake forget", out)
            self.assertNotIn("Type ERASE", out)
            self.assertTrue(os.path.exists(os.path.join(quar, "DCIM/IMG_1.HEIC")) and os.path.exists(mov))

    def test_erase_split_flag_names_the_partner_then_asks(self):
        heic, mov = os.path.join(self.month(), "IMG_1.HEIC"), touch(os.path.join(self.month(), "IMG_1.MOV"))
        self.plan(heic, mov)
        quar, _ = self.quarantine(["DCIM/IMG_1.HEIC"])
        out = self.intake("erase", "b1", "--split-live-photo", code=1)  # no terminal: the ERASE prompt says no
        self.assertIn("IMG_1.HEIC: its Live Photo half", out)
        self.assertIn("Type ERASE", out)
        self.assertIn("nothing erased", out)
        self.assertTrue(os.path.exists(os.path.join(quar, "DCIM/IMG_1.HEIC")) and os.path.exists(mov))

    def test_erase_with_a_broken_plan_refuses(self):
        self.write_plan(None, text="{not json")
        quar, _ = self.quarantine(["DCIM/IMG_1.HEIC"])
        out = self.intake("erase", "b1", "--yes", code=1)
        self.assertIn("cannot be read", out)
        self.assertTrue(os.path.exists(os.path.join(quar, "DCIM/IMG_1.HEIC")))


if __name__ == "__main__":
    unittest.main()
