#!/usr/bin/env python3
"""promote's write paths: a name taken only by letter case, a run where one move fails, a second run, an undo
of a refile's id, and quarantined or staged files (docs/intake.md, "Promoting files into a project folder").

  python3 -I -m unittest discover -s tests -p test_promote_guards.py

Synthetic bytes in a throwaway HOME (test_promote's setups); no exiftool needed.
"""
import argparse, json, os, sys, types, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_promote as T  # noqa: E402  (its setups, plugin and helpers; hermetic config)
import intake  # noqa: E402
import plugins  # noqa: E402
import promote  # noqa: E402
import refile  # noqa: E402

real_lexists = os.path.lexists


def lexists_ignoring_case(p):
    """os.path.lexists as on a case-insensitive drive (exFAT, FAT32): any name in the folder that differs only
    by letter case counts."""
    if real_lexists(p):
        return True
    d, n = os.path.split(p)
    try:
        return any(x.lower() == n.lower() for x in os.listdir(d))
    except OSError:
        return False


class InProcess(unittest.TestCase):
    """plan() and cmd_promote in-process, on test_promote.Plan's throwaway library and project (its setUp only,
    so its own tests are not run twice)."""

    def setUp(self):
        T.Plan.setUp(self)
        self.told = []
        m = types.ModuleType("listener")
        m.after_promote = lambda moves: self.told.append(sorted(map(tuple, moves)))
        plugins._mods[:] = [m]

    def args(self, *files, **kw):
        return argparse.Namespace(files=list(files), to=kw.get("to", "club"), into=kw.get("into"),
                                  yes=kw.get("yes", True), undo=kw.get("undo"))

    def test_a_name_taken_only_by_letter_case_gets_a_free_name_and_replaces_nothing(self):
        other = T.write(os.path.join(self.proj, "img_0001.jpg"), b"the project's own file")
        # On a case-sensitive disk the names differ: the move goes to its own name and leaves the other alone.
        moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual((refused, moves[0]["dst"]), ({}, os.path.join(self.proj, "IMG_0001.JPG")))
        # On a case-insensitive drive the name is taken: a free one, never the existing file.
        with mock.patch("os.path.lexists", lexists_ignoring_case):
            moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(refused, {})
        self.assertEqual(moves[0]["dst"], os.path.join(self.proj, "IMG_0001_1.JPG"))
        done, failed, _ = refile.run_moves([(moves[0]["src"], moves[0]["dst"])])
        self.assertEqual((len(done), failed), (1, {}))
        self.assertEqual(T.read(other), b"the project's own file", "the existing file is never replaced")
        self.assertEqual(T.read(moves[0]["dst"]), b"synthetic photo")

    def test_one_failed_move_is_reported_its_source_kept_and_only_moved_files_logged_and_told(self):
        second = T.write(os.path.join(self.lib, "2026", "2026-05", "IMG_0002.JPG"), b"second photo")
        real = refile._move

        def flaky(src, dst):
            if src == second:
                raise PermissionError(13, "Permission denied", src)
            return real(src, dst)
        with mock.patch.object(refile, "_move", flaky), mock.patch("builtins.print") as out:
            with self.assertRaises(SystemExit) as cm:
                promote.cmd_promote(self.args(self.photo, second))
        self.assertEqual(cm.exception.code, 1, "a failed move fails the run")
        printed = "\n".join(" ".join(map(str, c.args)) for c in out.call_args_list)
        self.assertIn("not moved", printed)
        self.assertIn("IMG_0002.JPG", printed)
        self.assertEqual(T.read(second), b"second photo", "the failed file stays where it was")
        moved = os.path.join(self.proj, "IMG_0001.JPG")
        self.assertTrue(os.path.isfile(moved))
        self.assertFalse(os.path.lexists(os.path.join(self.proj, "IMG_0002.JPG")))
        log = refile.load_log(self.state)
        self.assertEqual([r["moves"] for r in log["refiles"]], [[{"from": self.photo, "to": moved}]])
        self.assertEqual(self.told, [[(self.photo, moved)]], "plugins hear only of the moved file")

    def test_quarantined_and_staged_files_are_refused(self):
        for p in (os.path.join(self.state, "quarantine", "minor", "a.jpg"),
                  os.path.join(self.state, "batches", "b1", "raw", "DCIM", "b.jpg")):
            with self.subTest(p=os.path.relpath(p, self.state)):
                T.write(p, b"x")
                moves, refused = promote.plan([p], "club", None, self.state)
                self.assertEqual(moves, [])
                self.assertIn(p, refused)
                self.assertTrue(os.path.isfile(p))

    def test_files_inside_the_library_but_flagged_by_a_batch_root_are_refused(self):
        # label.refused's own rule: anything resolving into state's quarantine/ or batches/, even via the library.
        q = T.write(os.path.join(self.state, "quarantine", "minor", "c.jpg"), b"y")
        link_dir = os.path.join(self.lib, "2026", "q")
        os.symlink(os.path.dirname(q), link_dir)
        p = os.path.join(link_dir, "c.jpg")
        moves, refused = promote.plan([p], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertIn(p, refused)
        self.assertTrue(os.path.isfile(q))


class Cli(unittest.TestCase):
    """The CLI on test_promote.PromoteE2E's throwaway HOME (its setUp and helpers only)."""

    setUp, run_cli, snapshot = T.PromoteE2E.setUp, T.PromoteE2E.run_cli, T.PromoteE2E.snapshot

    def test_a_second_promote_duplicates_nothing(self):
        self.run_cli(self.photo, self.video, "--to", "demo", "--yes")
        after = self.snapshot()
        r = self.run_cli(self.photo, self.video, "--to", "demo", "--yes", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("0 files to move", r.stdout)
        self.assertEqual(self.snapshot(), after, "nothing moved or copied the second time")
        self.assertEqual(sorted(os.listdir(self.proj)), ["GX010001.MP4", "IMG_0001.JPG", "IMG_0001.JPG.xmp"])
        with open(refile.log_path(self.state)) as f:
            self.assertEqual(len(json.load(f)["refiles"]), 1)

    def test_undo_with_a_refile_runs_id_is_refused(self):
        moved = os.path.join(self.lib, "2026/2026-06/IMG_0001.JPG")
        os.makedirs(os.path.dirname(moved))
        os.rename(self.photo, moved)
        log = dict(version=refile.VERSION, refiles=[dict(id="abcd1234", kind="refile", at="2026-11-30T10:00:00",
                                                         undone=None, moves=[{"from": self.photo, "to": moved}])])
        with open(refile.log_path(self.state), "w") as f:
            json.dump(log, f)
        r = self.run_cli("--undo", "abcd1234", "--yes", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("promote: no promote 'abcd1234'", r.stderr)
        self.assertTrue(os.path.isfile(moved), "the refile's move stays")
        self.assertFalse(os.path.lexists(self.photo))
        with open(refile.log_path(self.state)) as f:
            self.assertIsNone(json.load(f)["refiles"][0]["undone"])


if __name__ == "__main__":
    unittest.main()
