#!/usr/bin/env python3
"""Checksum-verified, resumable, parallel copies into staging (stage_copy.py, intake stage), on a synthetic tree.

  python3 -I -m unittest discover -s tests -p test_drive_copy_verify.py

The source is a fake drive in a throwaway HOME (MEDIA_INTAKE_TEST_MOUNT/UUID stand in for findmnt); the files
are random bytes with media extensions, never real media.
"""
import hashlib, json, os, shutil, stat, subprocess, sys, tempfile, threading, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

support.check_hermetic()
import config  # noqa: E402
import stage_copy  # noqa: E402

INTAKE = os.path.join(support.PKG, "intake.py")


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def tree(root, n=6):
    files = []
    for i in range(n):
        rel = f"{2018 + i % 2}/IMG_{i:04d}.jpg"
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(os.urandom(3000 + 1000 * i))
        files.append((p, rel))
    return files


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="drive-copy-test-")
        self.src = os.path.join(self.tmp, "src")
        self.batch = os.path.join(self.tmp, "batch")
        self.raw = os.path.join(self.batch, "raw")
        os.makedirs(self.raw)
        self.files = tree(self.src)
        self.before = {p: (sha(p), os.stat(p).st_mtime_ns) for p, _ in self.files}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def source_untouched(self):
        for p, (h, m) in self.before.items():
            self.assertEqual((sha(p), os.stat(p).st_mtime_ns), (h, m), "the source is only read")

    def test_copies_verify_and_keep_mtime(self):
        shas, failed, skipped = stage_copy.stage_files(self.files, self.raw, self.batch, workers=3)
        self.assertEqual((failed, skipped), ({}, 0))
        for p, rel in self.files:
            dst = os.path.join(self.raw, rel)
            self.assertEqual(shas[rel], sha(p))
            self.assertEqual(sha(dst), sha(p))
            self.assertEqual(os.stat(dst).st_mtime_ns, os.stat(p).st_mtime_ns)
        self.assertFalse(os.path.exists(os.path.join(self.batch, stage_copy.PART_DIR)), "no temp folder left")
        self.assertFalse(os.path.exists(os.path.join(self.batch, stage_copy.FAILED)))
        j = os.path.join(self.batch, stage_copy.JOURNAL)
        self.assertEqual(stat.S_IMODE(os.stat(j).st_mode), 0o600)
        self.assertEqual({r: v["sha"] for r, v in stage_copy.load_journal(self.batch).items()}, shas)
        self.source_untouched()

    def test_mismatch_removes_the_copy_and_records_failure(self):
        bad = self.files[2][1]
        real = stage_copy.file_sha256

        def corrupt_then_hash(p):  # the bytes that reached the disk differ from the bytes read
            if p.endswith(".part") and os.path.getsize(p) == os.path.getsize(self.files[2][0]):
                with open(p, "r+b") as f:
                    f.seek(10)
                    f.write(b"\xff\x00\xff")
            return real(p)

        with mock.patch.object(stage_copy, "file_sha256", corrupt_then_hash):
            shas, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch, workers=2)
        self.assertEqual(list(failed), [bad])
        self.assertIn("checksum mismatch", failed[bad])
        self.assertNotIn(bad, shas)
        self.assertFalse(os.path.exists(os.path.join(self.raw, bad)), "a copy that did not verify is never staged")
        self.assertFalse(os.path.exists(os.path.join(self.batch, stage_copy.PART_DIR)), "the partial copy is gone")
        with open(os.path.join(self.batch, stage_copy.FAILED)) as f:
            self.assertEqual(list(json.load(f)), [bad])
        self.assertNotIn(bad, stage_copy.load_journal(self.batch))
        # a rerun retries only the failed file, and clears the failure list
        calls = []
        orig = stage_copy.copy_verified
        with mock.patch.object(stage_copy, "copy_verified", lambda s, d, p, m=None: calls.append(s) or orig(s, d, p, m)):
            shas, failed, skipped = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual((failed, skipped, calls), ({}, len(self.files) - 1, [self.files[2][0]]))
        self.assertEqual(sha(os.path.join(self.raw, bad)), sha(self.files[2][0]))
        self.assertFalse(os.path.exists(os.path.join(self.batch, stage_copy.FAILED)))
        self.source_untouched()

    def test_read_error_is_a_failure_not_a_crash(self):
        p, rel = self.files[0]
        real_open = open

        def flaky(path, *a, **k):
            if path == p:
                raise OSError(5, "Input/output error")
            return real_open(path, *a, **k)

        with mock.patch("builtins.open", flaky):
            _, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual(failed, {rel: "EIO error"})
        self.assertFalse(os.path.exists(os.path.join(self.raw, rel)))

    def test_source_changed_while_copying_fails(self):
        p, rel = self.files[1]
        real = os.stat
        n = {"calls": 0}

        def stat_grows(path, *a, **k):
            st = real(path, *a, **k)
            if path == p:
                n["calls"] += 1
                if n["calls"] >= 3:  # the stat after the copy sees a different size
                    return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                                           st.st_size + 1, st.st_atime, st.st_mtime, st.st_ctime))
            return st

        with mock.patch.object(stage_copy.os, "stat", stat_grows):
            _, failed, _ = stage_copy.stage_files([(p, rel)], self.raw, self.batch)
        self.assertIn("changed", failed[rel])
        self.assertFalse(os.path.exists(os.path.join(self.raw, rel)))

    def test_resume_skips_verified_copies_without_reading_the_source(self):
        stage_copy.stage_files(self.files, self.raw, self.batch)
        read = []
        real = stage_copy.file_sha256
        with mock.patch.object(stage_copy, "file_sha256", lambda x: read.append(x) or real(x)), \
                mock.patch.object(stage_copy, "copy_verified", side_effect=AssertionError("copied again")):
            shas, failed, skipped = stage_copy.stage_files(self.files, self.raw, self.batch, workers=4)
        self.assertEqual((failed, skipped), ({}, len(self.files)))
        self.assertFalse([x for x in read if x.startswith(self.src)], "the drive is not read again")
        self.assertEqual(len(read), len(self.files), "each staged copy is re-hashed")

    def test_same_size_wrong_content_is_recopied(self):
        stage_copy.stage_files(self.files, self.raw, self.batch)
        p, rel = self.files[3]
        dst = os.path.join(self.raw, rel)
        with open(dst, "r+b") as f:
            f.write(b"\x00" * 16)  # same size, other bytes
        shas, failed, skipped = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual((failed, skipped), ({}, len(self.files) - 1))
        self.assertEqual(sha(dst), sha(p))

    def test_unrecorded_copy_is_kept_only_if_it_matches_the_source(self):
        good, bad = self.files[0], self.files[1]
        for p, rel in (good, bad):
            os.makedirs(os.path.dirname(os.path.join(self.raw, rel)), exist_ok=True)
            shutil.copyfile(p, os.path.join(self.raw, rel))
        with open(os.path.join(self.raw, bad[1]), "r+b") as f:
            f.write(b"\x01" * 8)
        _, failed, skipped = stage_copy.stage_files([good, bad], self.raw, self.batch)
        self.assertEqual((failed, skipped), ({}, 1))
        self.assertEqual(sha(os.path.join(self.raw, bad[1])), sha(bad[0]))
        self.assertEqual(set(stage_copy.load_journal(self.batch)), {good[1], bad[1]})

    def test_partial_is_never_taken_as_complete(self):
        """A killed copy leaves only a *.part in stage-part/; the next stage removes it and copies again."""
        p, rel = self.files[0]
        part = os.path.join(self.batch, stage_copy.PART_DIR)
        os.makedirs(part)
        with open(os.path.join(part, "deadbeef.part"), "wb") as f:
            f.write(b"half")
        keep = os.path.join(part, "not-ours.txt")
        open(keep, "w").close()
        self.assertFalse(os.path.exists(os.path.join(self.raw, rel)))
        _, failed, skipped = stage_copy.stage_files([(p, rel)], self.raw, self.batch)
        self.assertEqual((failed, skipped), ({}, 0))
        self.assertEqual(os.listdir(part), ["not-ours.txt"], "only the tool's own .part files are removed")
        self.assertEqual(sha(os.path.join(self.raw, rel)), sha(p))

    def test_killed_mid_copy_leaves_nothing_in_raw(self):
        p, rel = self.files[5]

        def die(fd):
            raise KeyboardInterrupt

        with mock.patch.object(stage_copy.os, "fsync", die):
            with self.assertRaises(KeyboardInterrupt):
                stage_copy.copy_verified(p, os.path.join(self.raw, rel), stage_copy.clear_parts(self.batch))
        self.assertFalse(os.path.exists(os.path.join(self.raw, rel)))
        self.assertEqual(os.listdir(os.path.join(self.batch, stage_copy.PART_DIR)), [])

    def test_torn_journal_line_is_ignored(self):
        stage_copy.stage_files(self.files[:2], self.raw, self.batch)
        with open(os.path.join(self.batch, stage_copy.JOURNAL), "a") as f:
            f.write('{"rel": "x.jpg", "si')
        self.assertEqual(set(stage_copy.load_journal(self.batch)), {r for _, r in self.files[:2]})

    def test_parallel_pool_is_bounded(self):
        live, peak, lock = [0], [0], threading.Lock()
        orig = stage_copy.copy_verified

        def counted(s, d, part, mode=None):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            try:
                return orig(s, d, part, mode)
            finally:
                with lock:
                    live[0] -= 1

        with mock.patch.object(stage_copy, "copy_verified", counted):
            _, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch, workers=2)
        self.assertEqual(failed, {})
        self.assertLessEqual(peak[0], 2)


class Config(unittest.TestCase):
    def cfg(self, text):
        d = tempfile.mkdtemp(prefix="drive-copy-cfg-")
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "c.toml")
        with open(p, "w") as f:
            f.write(text)
        return config.load(p)

    def test_copy_workers(self):
        self.assertEqual(self.cfg("")["copy_workers"], 2)
        for ok in (1, 4, 8):
            self.assertEqual(self.cfg(f"[drive]\ncopy_workers = {ok}\n")["copy_workers"], ok)
        for bad in ("0", "9", "-1", "true", "false", '"2"', "1.5"):
            with self.subTest(bad=bad), self.assertRaises(config.ConfigError):
                self.cfg(f"[drive]\ncopy_workers = {bad}\n")


class Stage(unittest.TestCase):
    """intake stage --kind drive end to end: verified, resumable, the failure exit."""

    KEYS = ("HOME", "MEDIA_INTAKE_STATE", "PHOTO_LIBRARY", "PERSONAL_FOOTAGE", "MEDIA_INTAKE_CONFIG",
            "MEDIA_INTAKE_TEST_MOUNT", "MEDIA_INTAKE_TEST_UUID")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="drive-copy-stage-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.mount = os.path.join(self.tmp, "drive")
        self.root = os.path.join(self.mount, "Old photos")
        os.makedirs(self.home)
        self.files = tree(self.root, 5)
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

    def test_stage_verifies_and_resumes(self):
        r = self.stage()
        self.assertEqual(r.returncode, 0, r.stderr)
        b = os.path.join(self.state, "batches", "b1")
        with open(os.path.join(b, "manifest.json")) as f:
            man = json.load(f)
        self.assertEqual(set(man["files"]), {rel for _, rel in self.files})
        for p, rel in self.files:
            self.assertEqual(sha(os.path.join(b, "raw", rel)), sha(p))
        self.assertEqual(len(stage_copy.load_journal(b)), len(self.files))
        r = self.stage()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(5 already staged and verified)", r.stdout)

    def test_failed_copy_exits_nonzero_and_is_left_out(self):
        b = os.path.join(self.state, "batches", "b1")
        os.makedirs(os.path.join(b, "raw"))
        p, rel = self.files[0]
        os.chmod(p, 0)  # unreadable on the drive: a read error
        if os.access(p, os.R_OK):
            self.skipTest("running as root: chmod does not stop reads")
        r = self.stage()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("1 file failed the checksum-verified copy and was not staged", r.stderr)
        self.assertNotIn(os.path.basename(rel), r.stderr, "the stop line names no file")
        with open(os.path.join(b, "manifest.json")) as f:
            self.assertNotIn(rel, json.load(f)["files"])
        with open(os.path.join(b, stage_copy.FAILED)) as f:
            self.assertEqual(list(json.load(f)), [rel])
        os.chmod(p, 0o644)
        r = self.stage()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("(4 already staged and verified)", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(b, stage_copy.FAILED)))


if __name__ == "__main__":
    unittest.main()
