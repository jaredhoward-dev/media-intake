#!/usr/bin/env python3
"""A file stage --skip-failed skipped never keeps a manifest entry, so offload never deletes it from the drive.

  python3 -I -m unittest discover -s tests -p test_stage_skip_offload.py

The danger: a source staged, then changed in place to the same size, whose re-copy fails twice. Offload compares
a source with its manifest entry by size alone, so an entry kept from the first stage would let the changed source
be deleted while the library holds only the earlier version. Random bytes on a fake drive in a throwaway HOME;
offload runs without --yes (it only counts, then asks, and gets no answer). A failing read is mode 0 (skipped as
root).
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

support.check_hermetic()
from test_drive_copy_verify import INTAKE, tree  # noqa: E402


def fingerprint(p):
    with open(p, "rb") as f:
        data = f.read()
    st = os.stat(p)
    return hashlib.sha256(data).hexdigest(), st.st_size, st.st_mtime_ns


class SkippedNeverOffloaded(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="stage-skip-offload-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.mount = os.path.join(self.tmp, "drive")
        self.root = os.path.join(self.mount, "Old photos")
        os.makedirs(self.home)
        self.files = tree(self.root, 3)
        self.batch = os.path.join(self.state, "batches", "b1")
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")),
                        MEDIA_INTAKE_TEST_MOUNT=self.mount, MEDIA_INTAKE_TEST_UUID="1234-ABCD",
                        MEDIA_INTAKE_NEXT_HINT="0")

    def tearDown(self):
        for p, _ in self.files:
            if os.path.exists(p):
                os.chmod(p, 0o600)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def intake(self, *args):
        return subprocess.run([sys.executable, "-I", INTAKE, *args], env=self.env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)

    def stage(self, *extra):
        return self.intake("stage", self.root, "--kind", "drive", "--batch", "b1", *extra)

    def manifest(self):
        with open(os.path.join(self.batch, "manifest.json")) as f:
            return json.load(f)["files"]

    def test_a_source_changed_to_the_same_size_and_skipped_is_never_offloaded(self):
        r = self.stage()
        self.assertEqual(r.returncode, 0, r.stderr)
        p, rel = self.files[0]
        size = os.path.getsize(p)
        with open(p, "r+b") as f:  # changed in place, same size: offload's size check can't tell
            f.write(os.urandom(size))
        st = os.stat(p)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        want = fingerprint(p)
        os.chmod(p, 0)  # the re-copy fails, the same way both times
        if os.access(p, os.R_OK):
            self.skipTest("running as root: chmod does not stop reads")
        first = self.stage("--skip-failed")
        self.assertNotEqual(first.returncode, 0, "a first failure is never skipped")
        self.assertNotIn(rel, self.manifest(), "a changed source keeps no entry for its earlier version")
        second = self.stage("--skip-failed")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("failed the copy twice", second.stdout)
        man = self.manifest()
        self.assertNotIn(rel, man, "a skipped file is in no manifest")
        self.assertEqual(sorted(man), sorted(r for _, r in self.files[1:]))
        # Offload's targets: a plan that would let every staged file go (exact duplicates), then offload without
        # --yes, which counts what it would delete and asks; no answer deletes nothing.
        with open(os.path.join(self.batch, "plan.json"), "w") as f:
            json.dump([dict(rel=r, action="delete") for _, r in self.files], f)
        off = self.intake("offload", "b1", "--phone", self.root)
        self.assertIn("2 of 2 drive files have a checked copy", off.stdout, off.stdout + off.stderr)
        self.assertIn("nothing deleted", off.stderr)
        os.chmod(p, 0o600)
        self.assertEqual(fingerprint(p), want, "the source is untouched")
        for q, _ in self.files[1:]:
            self.assertTrue(os.path.exists(q))


if __name__ == "__main__":
    unittest.main()
