#!/usr/bin/env python3
"""Tests for backup_health.py (the gallery's Backup panel) on a synthetic library in a throwaway HOME.

  python3 -I -m unittest discover -s tests -p test_backup_health.py

The "media" are a few bytes with photo and video extensions. MEDIA_INTAKE_TEST_MOUNT/UUID stand in for
findmnt while `backup` itself runs; the summary must never ask findmnt anything (it reads records only).
"""
import json, os, sys, tempfile, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

import backup  # noqa: E402
import backup_health  # noqa: E402
import sources  # noqa: E402

KEYS = ("HOME", "MEDIA_INTAKE_STATE", "PHOTO_LIBRARY", "PERSONAL_FOOTAGE", "MEDIA_INTAKE_CONFIG",
        "MEDIA_INTAKE_TEST_MOUNT", "MEDIA_INTAKE_TEST_UUID")


def put(base, rel, data):
    p = os.path.join(base, rel)
    os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def snapshot(*bases):
    """Every path under bases with its size and mtime: the summary must leave it exactly as it was."""
    out = {}
    for base in bases:
        for r, ds, fs in os.walk(base):
            for n in ds + fs:
                p = os.path.join(r, n)
                st = os.lstat(p)
                out[p] = (st.st_size, st.st_mtime_ns, st.st_mode)
    return out


class BackupHealth(unittest.TestCase):
    def setUp(self):
        support.check_hermetic()
        self.env = {k: os.environ.get(k) for k in KEYS}
        self.d = tempfile.TemporaryDirectory()
        t = self.d.name
        self.home = os.path.join(t, "home")
        self.lib = os.path.join(self.home, "Pictures", "library")
        self.vids = os.path.join(self.home, "Videos", "personal")
        footage = os.path.join(self.home, "demo-footage")
        self.state = os.path.join(self.home, ".local", "share", "media-intake")
        self.mount_a = os.path.join(t, "Drive A")  # a space: the command must quote it
        self.mount_b = os.path.join(t, "driveb")
        for m in (self.mount_a, self.mount_b):
            os.makedirs(m, mode=0o700)
        os.environ.update(HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                          PERSONAL_FOOTAGE=self.vids, MEDIA_INTAKE_CONFIG=support.write_config(footage))
        os.environ.pop("MEDIA_INTAKE_TEST_MOUNT", None)
        os.environ.pop("MEDIA_INTAKE_TEST_UUID", None)
        put(self.lib, "2024/2024-05/IMG_0001.jpg", b"photo one")
        put(self.lib, "2024/2024-05/IMG_0001.jpg.xmp", b"<x:xmpmeta/>")
        put(self.lib, "2024/2024-06/IMG_0002.heic", b"photo two")
        put(self.vids, "2024/2024-05/VID_0001.mp4", b"video bytes")
        put(self.lib, "2024/2024-05/notes.txt", b"not media: never counted")
        self.n = 4

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.d.cleanup()

    def run_backup(self, mount, uuid):
        with mock.patch.dict(os.environ, MEDIA_INTAKE_TEST_MOUNT=mount, MEDIA_INTAKE_TEST_UUID=uuid):
            self.assertEqual(backup.backup(mount, out=lambda s: None), 0)
            return backup.manifest_path(mount)

    def summary(self, **kw):
        """The summary, with findmnt and the drive probes made to fail: it must not need them."""
        def no(*a, **k):
            raise AssertionError("backup health must not probe a drive")
        with mock.patch.object(sources, "_findmnt", no), mock.patch.object(sources, "drive_uuid", no), \
                mock.patch.object(sources, "drive_mount", no), mock.patch.object(backup, "drive_id", no), \
                mock.patch.object(backup, "check_dest", no):
            s = backup_health.summary(**kw)
        json.dumps(s)  # the gallery sends it as JSON
        return s

    def test_no_backup_ever(self):
        s = self.summary()
        self.assertEqual(s["drives"], [])
        self.assertIsNone(s["last"])
        self.assertEqual(s["unreadable"], [])
        self.assertEqual(s["library"], self.n)
        self.assertEqual(s["command"], "media-intake backup /run/media/$USER/<label>")
        self.assertFalse(os.path.exists(os.path.join(self.state, "backup")), "nothing created")

    def test_after_a_backup_then_new_and_changed_files(self):
        rec = self.run_backup(self.mount_a, "UUID-A")
        with open(rec) as f:
            r = json.load(f)
        self.assertEqual(r["mount"], self.mount_a)
        self.assertTrue(r["ran"].endswith("Z"))
        s = self.summary()
        d = s["last"]
        self.assertEqual((d["on"], d["changed"], d["missing"], d["todo"]), (self.n, 0, 0, 0))
        self.assertEqual(d["mount"], self.mount_a)
        self.assertEqual(d["label"], "Drive A")
        self.assertTrue(d["ran_exact"])
        self.assertEqual(d["age_days"], 0)
        self.assertEqual(d["command"], f"media-intake backup '{self.mount_a}'")
        self.assertEqual(s["command"], d["command"])
        put(self.lib, "2024/2024-07/IMG_0003.jpg", b"new since")
        p = os.path.join(self.lib, "2024/2024-06/IMG_0002.heic")
        os.utime(p, ns=(1, 1))  # edited in another tool since the backup
        d = self.summary()["last"]
        self.assertEqual((d["on"], d["changed"], d["missing"], d["todo"]), (self.n - 1, 1, 1, 2))
        self.assertEqual(self.summary()["library"], self.n + 1)

    def test_several_drives_newest_first(self):
        rec_a = self.run_backup(self.mount_a, "UUID-A")
        put(self.lib, "2024/2024-07/IMG_0003.jpg", b"new since A")
        rec_b = self.run_backup(self.mount_b, "UUID-B")
        for rec, ran in ((rec_a, "2026-01-01T10:00:00Z"), (rec_b, "2026-02-01T10:00:00Z")):
            with open(rec) as f:
                r = json.load(f)
            r["ran"] = ran
            with open(rec, "w") as f:
                json.dump(r, f)
        now = backup_health.datetime.datetime(2026, 2, 11, 10, tzinfo=backup_health.datetime.timezone.utc)
        s = self.summary(now=now.timestamp())
        self.assertEqual([d["mount"] for d in s["drives"]], [self.mount_b, self.mount_a])
        self.assertIs(s["last"], s["drives"][0])
        self.assertEqual([d["todo"] for d in s["drives"]], [0, 1])
        self.assertEqual([d["age_days"] for d in s["drives"]], [10, 41])
        self.assertEqual(s["command"], f"media-intake backup {self.mount_b}")

    def test_unreadable_records_are_reported_not_raised(self):
        self.run_backup(self.mount_a, "UUID-A")
        bdir = os.path.join(self.state, "backup")
        with open(os.path.join(bdir, "aaaa.json"), "w") as f:
            f.write("{not json")
        with open(os.path.join(bdir, "bbbb.json"), "w") as f:
            json.dump(dict(version=99, files={}), f)
        with open(os.path.join(bdir, "cccc.json"), "w") as f:
            json.dump([1, 2], f)
        s = self.summary()
        self.assertEqual(len(s["drives"]), 1)
        self.assertEqual(s["last"]["todo"], 0)
        why = {u["record"]: u["why"] for u in s["unreadable"]}
        self.assertEqual(set(why), {"aaaa.json", "bbbb.json", "cccc.json"})
        self.assertEqual(why["aaaa.json"], "not JSON")
        self.assertIn("version", why["bbbb.json"])

    def test_only_unreadable_records(self):
        bdir = os.path.join(self.state, "backup")
        os.makedirs(bdir)
        with open(os.path.join(bdir, "aaaa.json"), "w") as f:
            f.write("")
        s = self.summary()
        self.assertEqual((s["drives"], s["last"], s["library"]), ([], None, self.n))
        self.assertEqual([u["record"] for u in s["unreadable"]], ["aaaa.json"])
        self.assertIn("<label>", s["command"])

    def test_record_from_before_run_details_uses_file_time(self):
        rec = self.run_backup(self.mount_a, "UUID-A")
        with open(rec) as f:
            r = json.load(f)
        with open(rec, "w") as f:
            json.dump(dict(version=r["version"], files=r["files"]), f)
        os.utime(rec, (1_700_000_000, 1_700_000_000))
        d = self.summary()["last"]
        self.assertFalse(d["ran_exact"])
        self.assertEqual(d["ran"], "2023-11-14T22:13:20Z")
        self.assertIsNone(d["mount"])
        self.assertIn("<label>", d["command"])
        self.assertEqual(d["todo"], 0)

    def test_read_only(self):
        self.run_backup(self.mount_a, "UUID-A")
        with open(os.path.join(self.state, "backup", "aaaa.json"), "w") as f:
            f.write("{not json")
        before = snapshot(self.state, self.lib, self.vids, self.mount_a, self.mount_b)
        self.summary()
        self.assertEqual(snapshot(self.state, self.lib, self.vids, self.mount_a, self.mount_b), before)

    def test_prune_keeps_run_details(self):
        """erase's prune rewrites the record without run details: when and where the backup ran stay."""
        rec = self.run_backup(self.mount_a, "UUID-A")
        with open(rec) as f:
            r = json.load(f)
        backup.save_manifest(rec, {})
        with open(rec) as f:
            after = json.load(f)
        self.assertEqual((after["ran"], after["mount"], after["files"]), (r["ran"], r["mount"], {}))
        self.assertEqual(backup.load_manifest(rec, strict=True), {})

    def test_gallery_wires_the_panel(self):
        """The route and the sidebar block (the server itself is exercised by CI's gallery tests)."""
        with open(os.path.join(support.PKG, "gallery.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('path == "/api/backup"', src)
        self.assertIn("backup_health.summary()", src)
        self.assertIn('id="bkh"', src)
        self.assertIn('api("/api/backup")', src)
        # its own drive icon, not the share arrow
        self.assertRegex(src, r'<symbol id="i-drive" viewBox="0 0 24 24">')
        self.assertRegex(src, r'<details id="bkh"><summary[^>]*><svg class="ic"><use href="#i-drive"/>')


if __name__ == "__main__":
    unittest.main()
