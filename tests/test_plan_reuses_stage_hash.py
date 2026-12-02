#!/usr/bin/env python3
"""plan takes each staged file's sha256 from stage's stage-verified.jsonl (stage_copy.logged_sha) instead of
hashing it again, but only while the staged file is exactly as logged (size, mtime, inode); otherwise, and for a
line it can't parse or an older line without the staged_* fields, plan hashes the file itself. The gain is
measured by counting plan's hash calls, never by timing.

  python3 -I -m unittest discover -s tests -p test_plan_reuses_stage_hash.py

Synthetic photos in a throwaway HOME, staged from a fake phone folder; never real media.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402

support.check_hermetic()
import stage_copy  # noqa: E402
from test_intake import INTAKE, PY, pattern, save_jpg  # noqa: E402

# Runs intake.main() with intake.sha256 wrapped: every path plan hashes is appended to $HASH_LOG.
LAUNCHER = """import os, sys
sys.path.insert(0, {pkg!r})
import intake
_real = intake.sha256
def counted(p):
    with open(os.environ["HASH_LOG"], "a") as f:
        f.write(os.path.abspath(p) + "\\n")
    return _real(p)
intake.sha256 = counted
intake.main()
"""


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class LoggedSha(unittest.TestCase):
    """stage_copy.logged_sha on its own: trust only a record that describes the file exactly."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plan-hash-unit-")
        self.p = os.path.join(self.tmp, "a.jpg")
        with open(self.p, "wb") as f:
            f.write(os.urandom(2000))
        st = os.stat(self.p)
        self.rec = dict(rel="a.jpg", size=st.st_size, mtime_ns=st.st_mtime_ns, sha=sha(self.p),
                        staged_mtime_ns=st.st_mtime_ns, staged_ino=st.st_ino)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exact_record_is_trusted(self):
        self.assertEqual(stage_copy.logged_sha(self.rec, self.p), self.rec["sha"])

    def test_anything_else_is_not(self):
        st = os.stat(self.p)
        cases = {
            "no record": None,
            "older line without staged fields": {k: v for k, v in self.rec.items() if not k.startswith("staged_")},
            "other size": dict(self.rec, size=st.st_size + 1),
            "other mtime": dict(self.rec, staged_mtime_ns=st.st_mtime_ns + 1),
            "other inode": dict(self.rec, staged_ino=st.st_ino + 1),
            "sha not hex": dict(self.rec, sha="z" * 64),
            "sha too short": dict(self.rec, sha=self.rec["sha"][:40]),
            "sha not a string": dict(self.rec, sha=None),
            "mtime not a number": dict(self.rec, staged_mtime_ns="soon"),
            "not a dict": ["a.jpg"],
        }
        for why, rec in cases.items():
            with self.subTest(why):
                self.assertIsNone(stage_copy.logged_sha(rec, self.p))
        with self.subTest("missing file"):
            self.assertIsNone(stage_copy.logged_sha(self.rec, self.p + ".gone"))
        with self.subTest("a link to the file"):
            link = os.path.join(self.tmp, "link.jpg")
            os.symlink(self.p, link)
            self.assertIsNone(stage_copy.logged_sha(self.rec, link))

    def test_replaced_file_with_same_size_and_time_is_not_trusted(self):
        """New bytes in a new inode with the old size and mtime put back: the inode tells them apart."""
        st = os.stat(self.p)
        keep = os.path.join(self.tmp, "keep")  # holds the old inode, so the new file can't reuse its number
        os.link(self.p, keep)
        tmp = self.p + ".new"
        with open(tmp, "wb") as f:
            f.write(os.urandom(st.st_size))
        os.utime(tmp, ns=(st.st_mtime_ns, st.st_mtime_ns))
        os.replace(tmp, self.p)
        self.assertIsNone(stage_copy.logged_sha(self.rec, self.p))


class StageWritesStagedFields(unittest.TestCase):
    """stage_copy's log: new lines carry the staged copy's time and inode; old lines stay readable."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plan-hash-stage-")
        self.batch = os.path.join(self.tmp, "batch")
        self.raw = os.path.join(self.batch, "raw")
        os.makedirs(self.raw)
        self.files = []
        for i in range(3):
            p = os.path.join(self.tmp, "src", f"IMG_{i}.jpg")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(os.urandom(1500 + 100 * i))
            self.files.append((p, f"IMG_{i}.jpg"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def journal_lines(self):
        with open(os.path.join(self.batch, stage_copy.JOURNAL)) as f:
            return [json.loads(ln) for ln in f]

    def test_new_copies_are_trusted(self):
        shas, failed, _ = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual(failed, {})
        log = stage_copy.load_journal(self.batch)
        for _, rel in self.files:
            self.assertEqual(stage_copy.logged_sha(log[rel], os.path.join(self.raw, rel)), shas[rel])

    def test_old_lines_still_resume_and_are_upgraded(self):
        stage_copy.stage_files(self.files, self.raw, self.batch)
        old = [{k: v for k, v in r.items() if not k.startswith("staged_")} for r in self.journal_lines()]
        with open(os.path.join(self.batch, stage_copy.JOURNAL), "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in old)
        log = stage_copy.load_journal(self.batch)
        self.assertEqual(set(log), {rel for _, rel in self.files}, "an older log is still read")
        for _, rel in self.files:
            self.assertIsNone(stage_copy.logged_sha(log[rel], os.path.join(self.raw, rel)))
        _, failed, skipped = stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual((failed, skipped), ({}, len(self.files)), "old lines still drive the resume")
        log = stage_copy.load_journal(self.batch)
        for p, rel in self.files:
            self.assertEqual(stage_copy.logged_sha(log[rel], os.path.join(self.raw, rel)), sha(p))
        # A third run appends nothing: every line already describes its copy.
        n = len(self.journal_lines())
        stage_copy.stage_files(self.files, self.raw, self.batch)
        self.assertEqual(len(self.journal_lines()), n)

    def test_unrecorded_copy_gets_staged_fields(self):
        p, rel = self.files[0]
        shutil.copyfile(p, os.path.join(self.raw, rel))  # staged by an older version: no line, its own mtime
        stage_copy.stage_files([self.files[0]], self.raw, self.batch)
        r = stage_copy.load_journal(self.batch)[rel]
        self.assertEqual(stage_copy.logged_sha(r, os.path.join(self.raw, rel)), sha(p))


class PlanHashCalls(unittest.TestCase):
    """stage then plan through the CLI; a launcher counts every file plan hashes."""

    N = 4

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plan-hash-e2e-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.phone = os.path.join(self.tmp, "phone", "Internal storage")
        self.hash_log = os.path.join(self.tmp, "hashed.txt")
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")),
                        MEDIA_INTAKE_NO_LOCALSEARCH="1", MEDIA_INTAKE_NEXT_HINT="0", HASH_LOG=self.hash_log)
        for i in range(self.N):
            save_jpg(pattern(20 + i), os.path.join(self.phone, "DCIM/Camera", f"20261020_1300{i:02d}.jpg"),
                     f"2026:10:20 13:00:{i:02d}")
        self.launcher = os.path.join(self.tmp, "intake_counted.py")
        with open(self.launcher, "w") as f:
            f.write(LAUNCHER.format(pkg=os.path.dirname(INTAKE)))
        self.batch = "2026-12-02-planhash"
        self.bd = os.path.join(self.state, "batches", self.batch)
        self.raw = os.path.join(self.bd, "raw")
        self.run_intake("stage", self.phone, "--kind", "phone", "--batch", self.batch)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_intake(self, *args):
        r = subprocess.run([PY, "-I", self.launcher, *args], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, f"{args}\n{r.stdout}\n{r.stderr}")
        return r

    def plan(self):
        """Run plan; returns (raw paths plan hashed, {rel: sha} from plan.json)."""
        if os.path.exists(self.hash_log):
            os.remove(self.hash_log)
        self.run_intake("plan", self.batch)
        hashed = set()
        if os.path.exists(self.hash_log):
            with open(self.hash_log) as f:
                hashed = {ln.rstrip("\n") for ln in f}
        with open(os.path.join(self.bd, "plan.json")) as f:
            return hashed, {r["rel"]: r["sha"] for r in json.load(f)}

    def rels(self):
        with open(os.path.join(self.bd, "manifest.json")) as f:
            return sorted(json.load(f)["files"])

    def assert_true_shas(self, shas):
        rels = self.rels()
        self.assertEqual(len(rels), self.N)
        self.assertEqual(shas, {rel: sha(os.path.join(self.raw, rel)) for rel in rels})

    def test_plan_hashes_nothing_stage_verified(self):
        hashed, shas = self.plan()
        self.assertEqual(hashed, set(), "every sha256 came from stage's log")
        self.assert_true_shas(shas)

    def test_touched_or_replaced_files_are_hashed_again(self):
        rels = self.rels()
        touched = os.path.join(self.raw, rels[0])
        st = os.stat(touched)
        os.utime(touched, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        replaced = os.path.join(self.raw, rels[1])  # same size, same mtime put back, other bytes, new inode
        st = os.stat(replaced)
        keep = os.path.join(self.tmp, "old-inode")
        os.link(replaced, keep)
        with open(replaced + ".new", "wb") as f:
            f.write(os.urandom(st.st_size))
        os.utime(replaced + ".new", ns=(st.st_mtime_ns, st.st_mtime_ns))
        os.replace(replaced + ".new", replaced)
        hashed, shas = self.plan()
        self.assertEqual(hashed, {os.path.abspath(touched), os.path.abspath(replaced)})
        self.assert_true_shas(shas)

    def test_unparseable_and_older_lines_mean_hashing(self):
        rels = self.rels()
        jp = os.path.join(self.bd, stage_copy.JOURNAL)
        with open(jp) as f:
            lines = [json.loads(ln) for ln in f]
        out = []
        for r in lines:
            if r["rel"] == rels[0]:
                out.append(json.dumps(r)[:-7])  # torn: can't be parsed, so no line for this file
            elif r["rel"] == rels[1]:
                out.append(json.dumps({k: v for k, v in r.items() if not k.startswith("staged_")}))  # older format
            else:
                out.append(json.dumps(r))
        with open(jp, "w") as f:
            f.writelines(ln + "\n" for ln in out)
        hashed, shas = self.plan()
        self.assertEqual(hashed, {os.path.abspath(os.path.join(self.raw, r)) for r in rels[:2]})
        self.assert_true_shas(shas)

    def test_no_log_hashes_everything(self):
        os.remove(os.path.join(self.bd, stage_copy.JOURNAL))
        hashed, shas = self.plan()
        self.assertEqual(hashed, {os.path.abspath(os.path.join(self.raw, r)) for r in self.rels()})
        self.assert_true_shas(shas)


if __name__ == "__main__":
    unittest.main()
