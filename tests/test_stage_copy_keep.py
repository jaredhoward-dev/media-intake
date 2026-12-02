#!/usr/bin/env python3
"""stage_copy: a staged file gets the mode a plain copy gets (not the 0600 of its temporary copy), and a failed
re-copy of a changed source keeps the earlier verified copy in raw/ (but stage drops its manifest entry, so
offload never trusts an entry for an earlier version).

  python3 -I -m unittest discover -s tests -p test_stage_copy_keep.py

Random bytes with media extensions in a throwaway HOME; never real media.
"""
import json, os, shutil, stat, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

support.check_hermetic()
import stage_copy  # noqa: E402
from test_drive_copy_verify import INTAKE, sha, tree  # noqa: E402


class Modes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stage-mode-")
        self.batch = os.path.join(self.tmp, "batch")
        self.raw = os.path.join(self.batch, "raw")
        os.makedirs(self.raw)
        self.files = tree(os.path.join(self.tmp, "src"), 2)
        self.umask = os.umask(0o022)

    def tearDown(self):
        os.umask(self.umask)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_staged_files_get_the_umask_mode(self):
        for um, want in ((0o022, 0o644), (0o027, 0o640)):
            with self.subTest(umask=oct(um)):
                shutil.rmtree(self.raw)
                os.makedirs(self.raw)
                with open(os.path.join(self.batch, stage_copy.JOURNAL), "w"):
                    pass
                os.umask(um)
                _, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch, workers=2)
                self.assertEqual(failed, {})
                for _, rel in self.files:
                    self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.raw, rel)).st_mode), want)
                self.assertEqual(os.umask(um), um, "reading the umask leaves it as it was")

    def test_the_temporary_copy_is_private_while_in_flight(self):
        seen = []
        real = stage_copy.file_sha256

        def look(p):
            if p.endswith(".part"):
                seen.append(stat.S_IMODE(os.stat(p).st_mode))
            return real(p)
        with mock.patch.object(stage_copy, "file_sha256", look):
            stage_copy.stage_files(self.files[:1], self.raw, self.batch)
        self.assertEqual(seen, [0o600])


class KeepVerified(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stage-keep-")
        self.batch = os.path.join(self.tmp, "batch")
        self.raw = os.path.join(self.batch, "raw")
        os.makedirs(self.raw)
        self.files = tree(os.path.join(self.tmp, "src"), 2)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def change(self, p):
        with open(p, "ab") as f:
            f.write(b"edited")
        os.utime(p, ns=(os.stat(p).st_mtime_ns + 10**9,) * 2)

    def test_a_failed_recopy_of_a_changed_source_keeps_the_verified_copy(self):
        stage_copy.stage_files(self.files, self.raw, self.batch)
        p, rel = self.files[0]
        dst = os.path.join(self.raw, rel)
        good = sha(dst)
        self.change(p)
        with mock.patch.object(stage_copy, "copy_verified", side_effect=OSError(5, "I/O error")):
            shas, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertIn(rel, failed, "the failure is still reported")
        self.assertNotIn(rel, shas)
        self.assertEqual(sha(dst), good, "the earlier verified copy stays")

    def test_an_unverified_copy_is_still_removed(self):
        p, rel = self.files[0]
        dst = os.path.join(self.raw, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            f.write(b"not a verified copy")
        with mock.patch.object(stage_copy, "copy_verified", side_effect=OSError(5, "I/O error")):
            _, failed, _ = stage_copy.stage_files(self.files[:1], self.raw, self.batch)
        self.assertIn(rel, failed)
        self.assertFalse(os.path.exists(dst))

    def test_a_copy_changed_since_its_line_is_removed(self):
        stage_copy.stage_files(self.files, self.raw, self.batch)
        p, rel = self.files[0]
        dst = os.path.join(self.raw, rel)
        with open(dst, "r+b") as f:  # same size, other bytes: not the copy the line records
            f.write(b"\x00\x01\x02")
        self.change(p)
        with mock.patch.object(stage_copy, "copy_verified", side_effect=OSError(5, "I/O error")):
            _, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertIn(rel, failed)
        self.assertFalse(os.path.exists(dst))


class StageManifest(unittest.TestCase):
    """intake stage: a failed re-copy of a changed source drops its manifest entry; the run still fails."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stage-keep-cli-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.mount = os.path.join(self.tmp, "drive")
        self.root = os.path.join(self.mount, "Old photos")
        os.makedirs(self.home)
        self.files = tree(self.root, 3)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")),
                        MEDIA_INTAKE_TEST_MOUNT=self.mount, MEDIA_INTAKE_TEST_UUID="1234-ABCD",
                        MEDIA_INTAKE_NEXT_HINT="0")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stage(self):
        return subprocess.run([sys.executable, "-I", INTAKE, "stage", self.root, "--kind", "drive", "--batch", "b1"],
                              env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def test_failed_restage_of_a_changed_source_drops_the_entry(self):
        self.assertEqual(self.stage().returncode, 0)
        b = os.path.join(self.state, "batches", "b1")
        with open(os.path.join(b, "manifest.json")) as f:
            before = json.load(f)["files"]
        p, rel = self.files[0]
        with open(p, "ab") as f:
            f.write(b"edited")
        os.chmod(p, 0)  # changed, then unreadable: the re-copy fails
        if os.access(p, os.R_OK):
            self.skipTest("running as root: chmod does not stop reads")
        try:
            r = self.stage()
        finally:
            os.chmod(p, 0o644)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 file failed the checksum-verified copy", r.stderr)
        with open(os.path.join(b, "manifest.json")) as f:
            after = json.load(f)["files"]
        self.assertNotIn(rel, after, "an entry for the earlier version would let offload delete the changed source")
        self.assertEqual({k: v for k, v in before.items() if k != rel}, after, "the other files stay staged")
        self.assertTrue(os.path.isfile(os.path.join(b, "raw", rel)), "the earlier verified copy stays in raw/")


class SourceMatches(unittest.TestCase):
    def test_only_the_recorded_size_and_mtime_match(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.jpg")
            with open(p, "wb") as f:
                f.write(b"x" * 10)
            st = os.stat(p)
            rec = dict(rel="a.jpg", size=st.st_size, mtime_ns=st.st_mtime_ns, sha="0" * 64)
            self.assertTrue(stage_copy.source_matches(rec, p))
            self.assertFalse(stage_copy.source_matches(dict(rec, mtime_ns=st.st_mtime_ns + 1), p))
            self.assertFalse(stage_copy.source_matches(dict(rec, size=11), p))
            for bad in (None, {}, dict(rec, size="x")):
                self.assertFalse(stage_copy.source_matches(bad, p))
            self.assertFalse(stage_copy.source_matches(rec, os.path.join(d, "gone.jpg")))


if __name__ == "__main__":
    unittest.main()
