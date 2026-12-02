#!/usr/bin/env python3
"""Tests for skipping a file whose checksum-verified copy keeps failing (stage --skip-failed,
queue run --skip-failed), on synthetic files in a throwaway HOME and fake drive.

  python3 -I -m unittest discover -s tests -p test_queue_skip_failed.py

A failing read is a source file with mode 0 (skipped when running as root, where chmod does not stop reads).
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402,F401  (hermetic config)
import test_drive_queue as tdq  # noqa: E402  (its synthetic drive, fake steps and helpers)

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "media_intake")
sys.path.insert(0, HERE)
import stage_copy  # noqa: E402

INTAKE = os.path.join(HERE, "intake.py")


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def unreadable(test, p):
    os.chmod(p, 0)
    if os.access(p, os.R_OK):
        os.chmod(p, 0o600)
        test.skipTest("running as root: chmod does not stop reads")


def fingerprint(p):
    """What the source must keep: content, size and mtime (read with the mode restored for a moment)."""
    mode = os.stat(p).st_mode & 0o777
    os.chmod(p, 0o600)
    st = os.stat(p)
    out = (sha(p), st.st_size, st.st_mtime_ns)
    os.chmod(p, mode)
    return out


class StageCopySkip(unittest.TestCase):
    """stage_copy.stage_files: a failure is counted per file and source version; skip_failed skips the second."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="skip-failed-copy-")
        self.src = os.path.join(self.tmp, "src")
        self.batch = os.path.join(self.tmp, "batch")
        self.raw = os.path.join(self.batch, "raw")
        os.makedirs(self.raw)
        self.files = []
        for i in range(3):
            rel = f"d/f{i}.jpg"
            p = os.path.join(self.src, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(os.urandom(5000 + i))
            self.files.append((p, rel))
        self.bad, self.bad_rel = self.files[0]

    def tearDown(self):
        for p, _ in self.files:
            if os.path.exists(p):
                os.chmod(p, 0o600)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_stage(self, skip=False):
        return stage_copy.stage_files(self.files, self.raw, self.batch, workers=2, skip_failed=skip)

    def jload(self, name):
        with open(os.path.join(self.batch, name)) as f:
            return json.load(f)

    def test_first_failure_is_never_skipped(self):
        unreadable(self, self.bad)
        _, failed, _ = self.run_stage(skip=True)
        self.assertEqual(list(failed), [self.bad_rel])
        self.assertEqual(stage_copy.load_skipped(self.batch), {})
        self.assertEqual(self.jload(stage_copy.ATTEMPTS)[self.bad_rel]["count"], 1)

    def test_second_failure_is_skipped_only_with_the_flag(self):
        unreadable(self, self.bad)
        before = fingerprint(self.bad)
        self.run_stage()
        _, failed, _ = self.run_stage()  # the default: still a failure, however often
        self.assertEqual(list(failed), [self.bad_rel])
        self.assertEqual(stage_copy.load_skipped(self.batch), {})
        shas, failed, _ = self.run_stage(skip=True)
        self.assertEqual(failed, {})
        self.assertFalse(os.path.exists(os.path.join(self.batch, stage_copy.FAILED)))
        sk = stage_copy.load_skipped(self.batch)
        self.assertEqual(list(sk), [self.bad_rel])
        self.assertEqual(sk[self.bad_rel]["src"], self.bad)
        self.assertEqual(sk[self.bad_rel]["attempts"], 3)
        self.assertTrue(sk[self.bad_rel]["reason"])
        self.assertNotIn(self.bad_rel, shas)
        self.assertFalse(os.path.exists(os.path.join(self.raw, self.bad_rel)), "never staged")
        self.assertEqual(os.stat(os.path.join(self.batch, stage_copy.SKIPPED)).st_mode & 0o777, 0o600)
        self.assertEqual(fingerprint(self.bad), before, "the source is never changed")
        self.assertEqual(sorted(os.listdir(os.path.join(self.raw, "d"))), ["f1.jpg", "f2.jpg"])

    def test_changed_source_starts_counting_again(self):
        unreadable(self, self.bad)
        self.run_stage()
        os.utime(self.bad, ns=(1, 10**18))  # a different version of the file: the earlier failure does not count
        _, failed, _ = self.run_stage(skip=True)
        self.assertEqual(list(failed), [self.bad_rel])
        self.assertEqual(stage_copy.load_skipped(self.batch), {})
        _, failed, _ = self.run_stage(skip=True)
        self.assertEqual(failed, {})
        self.assertEqual(list(stage_copy.load_skipped(self.batch)), [self.bad_rel])

    def test_later_good_copy_clears_the_records(self):
        unreadable(self, self.bad)
        self.run_stage()
        self.run_stage(skip=True)
        os.chmod(self.bad, 0o600)
        shas, failed, _ = self.run_stage()
        self.assertEqual((failed, set(shas)), ({}, {r for _, r in self.files}))
        self.assertEqual(stage_copy.load_skipped(self.batch), {})
        for name in (stage_copy.SKIPPED, stage_copy.ATTEMPTS, stage_copy.FAILED):
            self.assertFalse(os.path.exists(os.path.join(self.batch, name)), name)

    def test_skipped_then_failing_without_the_flag_fails_again(self):
        unreadable(self, self.bad)
        self.run_stage()
        self.run_stage(skip=True)
        _, failed, _ = self.run_stage()
        self.assertEqual(list(failed), [self.bad_rel])
        self.assertEqual(stage_copy.load_skipped(self.batch), {})


class StageCli(unittest.TestCase):
    """intake stage --skip-failed: exits 0 once the only failure repeated; the manifest leaves it out."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="skip-failed-stage-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.mount = os.path.join(self.tmp, "drive")
        self.root = os.path.join(self.mount, "Old photos")
        os.makedirs(self.home)
        self.files = []
        for i in range(3):
            rel = f"2019/IMG_{i:04d}.jpg"
            tdq.picture(os.path.join(self.root, rel), i + 1, f"2019:0{i + 1}:10 12:00:00")
            self.files.append((os.path.join(self.root, rel), rel))
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")),
                        MEDIA_INTAKE_TEST_MOUNT=self.mount, MEDIA_INTAKE_TEST_UUID="1234-ABCD",
                        MEDIA_INTAKE_NEXT_HINT="0")

    def tearDown(self):
        for p, _ in self.files:
            os.chmod(p, 0o600)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stage(self, *extra):
        return subprocess.run([sys.executable, "-I", INTAKE, "stage", self.root, "--kind", "drive", "--batch", "b1",
                               *extra], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def test_skip_failed_on_the_second_attempt(self):
        p, rel = self.files[0]
        unreadable(self, p)
        r = self.stage("--skip-failed")
        self.assertNotEqual(r.returncode, 0, "the first failure stops, even with --skip-failed")
        r = self.stage("--skip-failed")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("skipped 1 failed the copy twice", r.stdout)
        self.assertNotIn("IMG_0000", r.stdout + r.stderr, "names no file")
        b = os.path.join(self.state, "batches", "b1")
        with open(os.path.join(b, "manifest.json")) as f:
            man = json.load(f)["files"]
        self.assertEqual(set(man), {r for _, r in self.files[1:]})
        self.assertEqual(list(stage_copy.load_skipped(b)), [rel])


class QueueSkipFailed(unittest.TestCase):
    """queue run --skip-failed on test_drive_queue's synthetic drive (real stage, plan, apply, offload)."""

    setUp, tearDown = tdq.Queue.setUp, tdq.Queue.tearDown
    fake_run, qrun, status_json, state_q = tdq.Queue.fake_run, tdq.Queue.qrun, tdq.Queue.status_json, \
        tdq.Queue.state_q

    def bad_file(self):
        rel = "2019/IMG_0002.jpg"
        p = os.path.join(self.root, rel)
        unreadable(self, p)
        self.addCleanup(lambda: os.path.exists(p) and os.chmod(p, 0o600))
        return p, rel

    def test_default_stops_at_stage(self):
        self.qrun("add", self.root, "--label", "d")
        self.bad_file()
        for _ in range(2):
            with self.assertRaises(SystemExit) as e:
                self.qrun("run")
            self.assertIn("[d] stopped at stage", str(e.exception))
        ch = self.state_q()["sources"]["d"]["chunks"]["1"]
        self.assertNotIn("stage", ch["steps"])
        self.assertEqual(self.status_json()["sources"][0]["skipped"], [])

    def test_skip_failed_goes_past_a_repeating_failure(self):
        self.qrun("add", self.root, "--label", "d")
        p, rel = self.bad_file()
        before = fingerprint(p)
        out = self.qrun("run", "--skip-failed")
        self.assertEqual(sum(1 for c in self.calls if c[0] == "stage"), 2, "tried once more, then skipped")
        ch = self.state_q()["sources"]["d"]["chunks"]["1"]
        self.assertTrue(ch.get("done"))
        self.assertEqual(ch["skipped"], 1)
        self.assertIn("stage: done; 1 skipped after failing twice", out)
        b = os.path.join(self.state, "batches", ch["batch"])
        with open(os.path.join(b, "manifest.json")) as f:
            self.assertNotIn(rel, json.load(f)["files"])
        plan = tdq.jload(os.path.join(b, "plan.json"))
        self.assertNotIn(rel, {x["rel"] for x in plan})
        # durable record, status (paths in --json, counts and the list's path in text), later runs
        rec = tdq.jload(os.path.join(self.state, "queue", "d", "skipped.json"))
        self.assertEqual([(r["rel"], r["path"], r["chunk"]) for r in rec], [(rel, p, 1)])
        self.assertEqual(self.status_json()["sources"][0]["skipped"], [p])
        st = self.qrun("status")
        self.assertIn("Skipped (failed the copy twice", st)
        self.assertIn("d: 1 files, listed in", st)
        self.assertNotIn("IMG_", st)
        self.calls = []
        out = self.qrun("run")  # without the flag: nothing redone, the skip still reported
        self.assertEqual(self.calls, [])
        self.assertIn("[d] 1 files skipped after failing the copy twice", out)
        # offload deletes the verified copies' originals only: the skipped file stays on the drive
        self.qrun("offload", "d", "--yes")
        self.assertFalse(os.path.exists(os.path.join(self.root, "2019", "IMG_0001.jpg")))
        self.assertTrue(os.path.exists(p), "a skipped file is never offloaded")
        self.assertEqual(fingerprint(p), before, "the source is never changed")

    def test_skip_failed_still_stops_on_a_changing_failure(self):
        """The retry fails a file whose source changed in between: no skip, the run stops as by default."""
        self.qrun("add", self.root, "--label", "d")
        p, _ = self.bad_file()
        real = self.fake_run
        seen = []

        def touch_between(cmd, log):
            if "stage" in cmd:
                seen.append(1)
                if len(seen) == 2:
                    os.utime(p, ns=(1, 10**18))
            return real(cmd, log)
        self.q.run_cmd = touch_between
        with self.assertRaises(SystemExit) as e:
            self.qrun("run", "--skip-failed")
        self.assertIn("[d] stopped at stage", str(e.exception))
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.status_json()["sources"][0]["skipped"], [])


if __name__ == "__main__":
    unittest.main()
