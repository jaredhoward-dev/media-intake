#!/usr/bin/env python3
"""Tests for live_photos.py: iPhone Live Photo pairs (still + MOV) and the guard that keeps them together.

  python3 -I -m unittest discover -s tests -p test_live_photos.py

Pairing runs on synthetic records and synthetic read_meta() rows (no file is read). The guard runs on a
throwaway state folder whose plan.json names placeholder files, and through the real intake.py (trash,
forget) in a throwaway HOME. One test plans a staged folder end to end (a Pillow JPG and a placeholder MOV).
"""
import datetime, json, os, shutil, subprocess, sys, tempfile, unittest, zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config; puts media_intake/ on sys.path)
from test_intake import INTAKE, PY, pattern, save_jpg  # noqa: E402

import dates  # noqa: E402
import live_photos  # noqa: E402

T0 = "2026-11-08T07:15:00"


def rec(rel, date=T0, device="apple-iphone-15", content_id=None):
    return dict(rel=rel, date=date, device=device, content_id=content_id)


def at(secs):
    return (datetime.datetime.fromisoformat(T0) + datetime.timedelta(seconds=secs)).isoformat()


class PairsTest(unittest.TestCase):
    def test_content_identifier_pairs_whatever_the_names(self):
        cid = "1F2E3D4C-0000-4000-8000-ABCDEF012345"
        rs = [rec("DCIM/100APPLE/IMG_0001.HEIC", content_id=cid),
              rec("DCIM/100APPLE/IMG_0002.MOV", at(40), content_id=cid.lower()),  # case-insensitive, any gap
              rec("DCIM/100APPLE/IMG_0003.HEIC")]
        self.assertEqual(live_photos.pairs(rs), {"DCIM/100APPLE/IMG_0001.HEIC": "DCIM/100APPLE/IMG_0002.MOV",
                                                 "DCIM/100APPLE/IMG_0002.MOV": "DCIM/100APPLE/IMG_0001.HEIC"})

    def test_two_stills_with_one_id_both_name_the_mov(self):
        """A HEIC and a JPG export of it share the id: both name the MOV, which names its own stem."""
        rs = [rec("a/IMG_0001.JPG", content_id="X-1"), rec("b/IMG_0001.HEIC", content_id="X-1"),
              rec("b/IMG_0001.MOV", content_id="X-1")]
        p = live_photos.pairs(rs)
        self.assertEqual(p["a/IMG_0001.JPG"], "b/IMG_0001.MOV")
        self.assertEqual(p["b/IMG_0001.HEIC"], "b/IMG_0001.MOV")
        self.assertEqual(p["b/IMG_0001.MOV"], "b/IMG_0001.HEIC")

    def test_two_movs_with_one_id_are_not_paired_by_id(self):
        rs = [rec("x/IMG_1.HEIC", content_id="X-1"), rec("x/IMG_1.MOV", content_id="X-1"),
              rec("y/IMG_9.MOV", at(30), content_id="X-1")]
        self.assertEqual(live_photos.pairs(rs), {"x/IMG_1.HEIC": "x/IMG_1.MOV", "x/IMG_1.MOV": "x/IMG_1.HEIC"})

    def test_fallback_same_stem_and_close_capture_time(self):
        rs = [rec("d/IMG_1234.HEIC"), rec("d/img_1234.mov", at(-1.5)), rec("d/IMG_1235.JPG"),
              rec("d/IMG_1235.MOV", at(3))]  # the gap boundary is inclusive
        p = live_photos.pairs(rs)
        self.assertEqual(p["d/IMG_1234.HEIC"], "d/img_1234.mov")
        self.assertEqual(p["d/IMG_1235.MOV"], "d/IMG_1235.JPG")

    def test_fallback_refuses_far_apart_other_folder_other_device_or_other_id(self):
        cases = [[rec("d/IMG_1.HEIC"), rec("d/IMG_1.MOV", at(3.5))],
                 [rec("d/IMG_1.HEIC"), rec("e/IMG_1.MOV")],
                 [rec("d/IMG_1.HEIC"), rec("d/IMG_1.MOV", device="other-phone")],
                 [rec("d/IMG_1.HEIC", content_id="A"), rec("d/IMG_1.MOV", content_id="B")],
                 [rec("d/IMG_1.HEIC"), rec("d/IMG_1.JPG"), rec("d/IMG_1.MOV")],  # which still: unknown
                 [rec("d/IMG_1.HEIC", date=None), rec("d/IMG_1.MOV")],
                 [rec("d/IMG_1.PNG"), rec("d/IMG_1.MOV")],  # not a Live Photo still
                 [rec("d/IMG_1.HEIC"), rec("d/IMG_1.MP4")]]  # not a Live Photo video
        for rs in cases:
            with self.subTest(rs=[r["rel"] for r in rs]):
                self.assertEqual(live_photos.pairs(rs), {})

    def test_fallback_with_one_side_id_and_unknown_device(self):
        rs = [rec("d/IMG_1.HEIC", content_id="A", device=None), rec("d/IMG_1.MOV", at(1))]
        self.assertEqual(live_photos.pairs(rs), {"d/IMG_1.HEIC": "d/IMG_1.MOV", "d/IMG_1.MOV": "d/IMG_1.HEIC"})

    def test_script_prints_pairs(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.json")
            with open(p, "w") as f:
                json.dump([rec("d/IMG_1.HEIC"), rec("d/IMG_1.MOV")], f)
            r = subprocess.run([sys.executable, "-I", os.path.join(support.PKG, "live_photos.py"), p],
                               capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(r.stdout), {"d/IMG_1.HEIC": "d/IMG_1.MOV", "d/IMG_1.MOV": "d/IMG_1.HEIC"})


class ContentIdTest(unittest.TestCase):
    def test_tags_read(self):
        self.assertIn("ContentIdentifier", dates.TAGS)
        self.assertIn("MediaGroupUUID", dates.TAGS)

    def test_first_plain_token_wins(self):
        self.assertEqual(dates.content_id({"ContentIdentifier": " AB-1 ", "MediaGroupUUID": "CD-2"}), "AB-1")
        self.assertEqual(dates.content_id({"MediaGroupUUID": "CD-2"}), "CD-2")
        self.assertEqual(dates.content_id({"ContentIdentifier": 1234}), "1234")
        self.assertIsNone(dates.content_id({"ContentIdentifier": "bad id; rm"}))
        self.assertIsNone(dates.content_id({"ContentIdentifier": True}))
        self.assertIsNone(dates.content_id({}))

    def test_resolve_carries_it_beside_the_burst_id(self):
        meta = {"DateTimeOriginal": "2026:11:08 07:15:00", "ContentIdentifier": "AB-1", "BurstUUID": "B-1"}
        d = dates.resolve("/x/IMG_1.HEIC", meta, now=datetime.datetime(2026, 12, 1))
        self.assertEqual((d.content_id, d.burst_id), ("AB-1", "B-1"))
        self.assertIsNone(dates.resolve("/x/IMG_2.HEIC", {}, now=datetime.datetime(2026, 12, 1)).content_id)


def touch(p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(os.urandom(64))
    return p


class Home(unittest.TestCase):
    """A throwaway HOME with a library and a state folder whose plan pairs IMG_1.HEIC with IMG_1.MOV."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="live-photos-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        self.vids = os.path.join(self.home, "Videos/personal")
        self.footage = os.path.join(self.home, "Videos/demo-footage")
        os.makedirs(self.home)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=self.vids, MEDIA_INTAKE_CONFIG=support.write_config(self.footage),
                        TZ="America/New_York", MEDIA_INTAKE_NO_LOCALSEARCH="1")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def intake(self, *args, code=0):
        r = subprocess.run([PY, "-I", INTAKE, *args], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}\n{r.stdout}\n{r.stderr}")
        return r.stdout + r.stderr

    def pair_plan(self, still_action="file"):
        month = os.path.join(self.lib, "2026", "2026-11")
        heic, mov = touch(os.path.join(month, "IMG_1.HEIC")), touch(os.path.join(month, "IMG_1.MOV"))
        other = touch(os.path.join(month, "IMG_2.HEIC"))
        b = os.path.join(self.state, "batches", "b1")
        os.makedirs(b)
        rows = [dict(rel="DCIM/IMG_1.HEIC", action="file", dst=heic, lib_dst=heic, live_pair="DCIM/IMG_1.MOV"),
                dict(rel="DCIM/IMG_1.MOV", action="file", dst=mov, lib_dst=mov, live_pair="DCIM/IMG_1.HEIC"),
                dict(rel="DCIM/IMG_2.HEIC", action="file", dst=other, lib_dst=other, live_pair=None)]
        with open(os.path.join(b, "plan.json"), "w") as f:
            json.dump(rows, f)
        return heic, mov, other


class GuardTest(Home):
    def test_refusals_name_the_partner_left_behind(self):
        heic, mov, other = self.pair_plan()
        self.assertEqual(live_photos.refusals([heic], self.state), [(heic, mov)])
        self.assertEqual(live_photos.refusals([mov], self.state), [(mov, heic)])
        self.assertEqual(live_photos.refusals([heic, mov, other], self.state), [])
        self.assertEqual(live_photos.refusals([other], self.state), [])
        os.remove(mov)  # the partner is already gone: nothing to keep together
        self.assertEqual(live_photos.refusals([heic], self.state), [])
        msg = live_photos.refusal_message([(heic, mov)], "trashing", "--split-live-photo")
        self.assertIn("IMG_1.HEIC goes with " + mov, msg)
        self.assertIn("--split-live-photo", msg)

    def test_a_broken_plan_fails_safe(self):
        """A plan.json it cannot read refuses a still or MOV (test_live_photos_cover.py has the rest)."""
        os.makedirs(os.path.join(self.state, "batches", "b1"))
        with open(os.path.join(self.state, "batches", "b1", "plan.json"), "w") as f:
            f.write("{not json")
        with self.assertRaises(live_photos.Unreadable):
            live_photos.refusals([touch(os.path.join(self.lib, "x.HEIC"))], self.state)
        self.assertEqual(live_photos.partners(os.path.join(self.tmp, "no-state")), {})

    def test_trash_one_half_is_refused_before_anything_goes(self):
        heic, mov, _ = self.pair_plan()
        for args in ((heic,), (heic, "--yes")):
            out = self.intake("trash", *args, code=1)
            self.assertIn("Live Photo", out)
            self.assertIn(mov, out)
            self.assertTrue(os.path.exists(heic) and os.path.exists(mov))

    def test_trash_both_halves_is_not_refused(self):
        heic, mov, _ = self.pair_plan()
        out = self.intake("trash", heic, mov)  # the dry run: nothing goes
        self.assertNotIn("Live Photo", out)
        self.assertTrue(os.path.exists(heic) and os.path.exists(mov))

    def test_split_flag_names_the_partner_and_keeps_it(self):
        heic, mov, _ = self.pair_plan()
        out = self.intake("trash", mov, "--split-live-photo")  # the dry run, with the flag
        self.assertIn("IMG_1.MOV: its Live Photo half", out)
        self.assertIn("--split-live-photo --yes", out)  # the command to copy keeps the flag
        self.assertTrue(os.path.exists(mov))

    def test_forget_one_half_is_refused_before_it_asks(self):
        heic, mov, _ = self.pair_plan()
        out = self.intake("forget", heic, code=1)
        self.assertIn("not erasing anything", out)
        self.assertIn(mov, out)
        self.assertNotIn("Type ERASE", out)
        self.assertTrue(os.path.exists(heic) and os.path.exists(mov))


class GalleryGuardTest(Home):
    """The gallery's Trash and Erase refuse one half before a job starts (no server is started here)."""

    def run_action(self, name, paths, confirm):
        import threading, types
        import unittest.mock as mock
        import gallery
        started = []
        fake = types.SimpleNamespace(lock=threading.RLock(), items=[dict(path=p) for p in paths], drive=None,
                                     targets=lambda ids: list(ids), start_job=lambda *a: started.append(a),
                                     # no pair known to the gallery: the guard is the last line (test_gallery_live)
                                     with_live=lambda ids: list(ids), tiles=len)
        with mock.patch.object(gallery, "STATE", self.state), mock.patch.object(gallery, "ROOTS", [self.lib]), \
                mock.patch.object(gallery.intake, "LIB_ROOTS", [self.lib]), \
                mock.patch.object(gallery.intake, "STATE", self.state):
            try:
                fake.trash_paths = lambda ids: gallery.App.trash_paths(fake, ids)  # Trash's checks, the real code
                getattr(gallery.App, name)(fake, list(range(len(paths))), confirm)
            except ValueError as e:
                return str(e), started
        return None, started

    def test_trash_and_erase_of_one_half_never_start_a_job(self):
        heic, mov, other = self.pair_plan()
        for name, confirm in (("trash", True), ("erase", "ERASE")):
            with self.subTest(name):
                err, started = self.run_action(name, [heic], confirm)
                self.assertIn(mov, err or "")
                self.assertEqual(started, [])
                err, started = self.run_action(name, [heic, mov, other], confirm)
                self.assertIsNone(err)
                self.assertEqual(len(started), 1)


class PlanTest(Home):
    def test_plan_records_live_pair_and_content_id(self):
        """A JPG and its MOV, one stem, 1 s apart: plan.json pairs them (the name-and-clock fallback, as a
        file with no readable ContentIdentifier gets); a lone JPG gets live_pair null."""
        src = os.path.join(self.home, "import", "DCIM", "100APPLE")
        dt = datetime.datetime(2026, 11, 8, 7, 15, 0)
        save_jpg(pattern(1, (400, 300)), os.path.join(src, "IMG_0001.JPG"), f"{dt:%Y:%m:%d %H:%M:%S}")
        save_jpg(pattern(2, (400, 300)), os.path.join(src, "IMG_0002.JPG"), "2026:11:08 07:20:00")
        mov = touch(os.path.join(src, "IMG_0001.MOV"))  # placeholder bytes: dated by its file time
        t = (dt - datetime.timedelta(seconds=1)).replace(tzinfo=zoneinfo.ZoneInfo(self.env["TZ"])).timestamp()
        os.utime(mov, (t, t))
        self.intake("stage", os.path.dirname(os.path.dirname(src)), "--kind", "folder", "--batch", "b1")
        self.intake("plan", "b1")
        with open(os.path.join(self.state, "batches", "b1", "plan.json")) as f:
            plan = {os.path.basename(p["rel"]): p for p in json.load(f)}
        self.assertEqual(os.path.basename(plan["IMG_0001.JPG"]["live_pair"]), "IMG_0001.MOV")
        self.assertEqual(os.path.basename(plan["IMG_0001.MOV"]["live_pair"]), "IMG_0001.JPG")
        self.assertIsNone(plan["IMG_0002.JPG"]["live_pair"])
        self.assertIn("content_id", plan["IMG_0001.JPG"])


if __name__ == "__main__":
    unittest.main()
