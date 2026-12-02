#!/usr/bin/env python3
"""promote: library files move, each with its sidecar, into a configured project folder; records are rekeyed as
refile does; promote --undo puts them back; plugins hear of it (after_promote) and may choose the subfolder
(promote_target). docs/intake.md, "Promoting files into a project folder"; docs/plugins.md.

  python3 -I -m unittest discover -s tests -p test_promote.py

Synthetic bytes in a throwaway HOME; no exiftool needed (promote never reads a file's content).
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, types, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import support  # noqa: E402  (hermetic config)
sys.path.insert(0, support.PKG)
import intake  # noqa: E402
import library_lock  # noqa: E402
import plugins  # noqa: E402
import promote  # noqa: E402
import refile  # noqa: E402

support.check_hermetic()
PY = sys.executable
INTAKE = os.path.join(support.PKG, "intake.py")

# Records every call as one JSON line; PLUGIN_RAISE=<hook> makes that hook raise after recording;
# PLUGIN_SUB is what promote_target answers ("none": None).
PLUGIN = '''
import json, os

def _rec(**kw):
    with open(os.environ["PLUGIN_OUT"], "a") as f:
        f.write(json.dumps(kw) + "\\n")

def after_promote(moves):
    _rec(hook="after_promote", moves=moves, existing=[os.path.lexists(n) for _, n in moves])
    if os.environ.get("PLUGIN_RAISE") == "after_promote":
        raise RuntimeError("plugin bug naming /secret/path.jpg")

def promote_target(path, project):
    _rec(hook="promote_target", path=path, project=project)
    if os.environ.get("PLUGIN_RAISE") == "promote_target":
        raise RuntimeError("boom")
    sub = os.environ.get("PLUGIN_SUB", "none")
    return None if sub == "none" else sub
'''


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def read(p):
    with open(p, "rb") as f:
        return f.read()


def tree(*roots):
    out = {}
    for r in roots:
        for d, _, fs in os.walk(r):
            for n in fs:
                p = os.path.join(d, n)
                out[p] = hashlib.sha256(read(p)).hexdigest()
    return out


class Subfolder(unittest.TestCase):
    def test_only_relative_paths_inside_the_folder(self):
        self.assertEqual(promote.subfolder("2026-05-01-race/phone"), os.path.join("2026-05-01-race", "phone"))
        self.assertEqual(promote.subfolder("a/./b/"), os.path.join("a", "b"))
        self.assertEqual(promote.subfolder(""), "")
        self.assertEqual(promote.subfolder("a/../b"), "b")
        for bad in ("/abs", "..", "../x", "a/../../x", "a\0b", 3):
            with self.subTest(bad=bad):
                self.assertIsNone(promote.subfolder(bad))

    def test_promote_takes_the_library_lock(self):
        self.assertIn("promote", intake.LOCKED)
        self.assertNotIn("promote", intake.READ_ONLY)


class Plan(unittest.TestCase):
    """plan() in-process, the library, videos, project and state folders in a throwaway HOME."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="promote-plan-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lib, self.vids = os.path.join(self.tmp, "library"), os.path.join(self.tmp, "videos")
        self.proj, self.state = os.path.join(self.tmp, "project"), os.path.join(self.tmp, "state")
        for d in (self.lib, self.vids, self.proj, self.state):
            os.makedirs(d)
        projects = {"club": dict(key="club", name="Club", folder=self.proj, events=[], protect=True)}
        for name, v in (("LIBRARY", self.lib), ("VIDEOS", self.vids), ("STATE", self.state),
                        ("LIB_ROOTS", [self.lib, self.vids, self.proj]), ("PROJECTS", projects)):
            p = mock.patch.object(intake, name, v)
            p.start()
            self.addCleanup(p.stop)
        self.photo = write(os.path.join(self.lib, "2026", "2026-05", "IMG_0001.JPG"), b"synthetic photo")
        p = mock.patch.object(plugins, "_mods", [])
        p.start()
        self.addCleanup(p.stop)

    def test_an_unknown_project_or_an_escaping_into_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            promote.plan([self.photo], "nope", None, self.state)
        self.assertIn("no project 'nope'", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            promote.plan([self.photo], "club", "../outside", self.state)
        self.assertIn("--into", str(cm.exception))

    def test_moves_into_the_folder_or_subfolder_with_a_free_name(self):
        moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual((moves, refused), ([dict(src=self.photo, dst=os.path.join(self.proj, "IMG_0001.JPG"),
                                                  wanted=os.path.join(self.proj, "IMG_0001.JPG"))], {}))
        taken = write(os.path.join(self.proj, "day", "IMG_0001.JPG"), b"another")
        other = write(os.path.join(self.vids, "2026", "IMG_0001.JPG"), b"same name, other file")
        moves, refused = promote.plan([self.photo, other], "club", "day", self.state)
        self.assertEqual(refused, {})
        self.assertEqual([m["dst"] for m in moves], [os.path.join(self.proj, "day", "IMG_0001_1.JPG"),
                                                     os.path.join(self.proj, "day", "IMG_0001_2.JPG")])
        self.assertEqual(read(taken), b"another")

    def test_refusals(self):
        outside = write(os.path.join(self.tmp, "elsewhere", "a.jpg"), b"x")
        link = os.path.join(self.lib, "2026", "link.jpg")
        os.symlink(self.photo, link)
        side = write(intake.sidecar(self.photo), b"<x:xmpmeta/>")
        here = write(os.path.join(self.proj, "b.jpg"), b"b")
        gone = os.path.join(self.lib, "gone.jpg")
        moves, refused = promote.plan([outside, link, side, here, gone], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertEqual(set(refused), {outside, link, side, here, gone})
        self.assertIn("not in the library", refused[outside])
        self.assertIn("sidecar", refused[side])
        self.assertIn("already there", refused[here])

    def test_a_flagged_file_stays_put(self):
        with open(os.path.join(self.state, "erase-log.txt"), "w") as f:
            f.write(f"2026-11-19 10:00 b1 sha256:{hashlib.sha256(b'synthetic photo').hexdigest()} "
                    f"size:{os.path.getsize(self.photo)}\n")
        moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertIn("never touched", refused[self.photo])

    def test_another_drive_is_refused(self):
        with mock.patch.object(refile, "_dev_of", return_value=-1):
            moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertIn("another drive", refused[self.photo])

    def test_promote_target_picks_the_subfolder_and_a_bad_answer_refuses(self):
        m = types.ModuleType("chooser")
        m.promote_target = lambda path, key: f"{key}-picked"
        silent = types.ModuleType("silent")
        silent.promote_target = lambda path, key: None
        plugins._mods[:] = [silent, m]
        moves, _ = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(moves[0]["dst"], os.path.join(self.proj, "club-picked", "IMG_0001.JPG"))
        moves, _ = promote.plan([self.photo], "club", "given", self.state)
        self.assertEqual(moves[0]["dst"], os.path.join(self.proj, "given", "IMG_0001.JPG"), "--into wins")
        m.promote_target = lambda path, key: "../../etc"
        moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertIn("outside the project folder", refused[self.photo])

    def test_a_plugin_that_raises_refuses_that_file_and_is_logged(self):
        m = types.ModuleType("broken")

        def promote_target(path, key):
            raise RuntimeError("boom " + path)
        m.promote_target = promote_target
        plugins._mods[:] = [m]
        with mock.patch.object(plugins.config, "get", return_value={"state": self.state}):
            moves, refused = promote.plan([self.photo], "club", None, self.state)
        self.assertEqual(moves, [])
        self.assertIn("broken.promote_target failed (RuntimeError)", refused[self.photo])
        self.assertNotIn(self.photo, refused[self.photo])
        with open(os.path.join(self.state, plugins.ERROR_LOG)) as f:
            self.assertIn("boom", f.read())


class NotifyMoves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="promote-notify-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(plugins.config, "get", return_value={"state": self.tmp})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(setattr, plugins, "_mods", None)

    def test_every_plugin_gets_sorted_pairs_and_a_failure_is_counted(self):
        calls = []
        good, bad = types.ModuleType("good"), types.ModuleType("bad")
        good.after_promote = lambda moves: calls.append(("good", moves))

        def boom(moves):
            calls.append(("bad", moves))
            raise RuntimeError("x")
        bad.after_promote = boom
        plugins._mods = [bad, types.ModuleType("none"), good]
        with mock.patch("builtins.print"):
            n = plugins.notify_moves("after_promote", [("/b/2.jpg", "/p/2.jpg"), ("/b/1.jpg", "/p/1.jpg")])
        self.assertEqual(n, 1)
        want = [("/b/1.jpg", "/p/1.jpg"), ("/b/2.jpg", "/p/2.jpg")]
        self.assertEqual(calls, [("bad", want), ("good", want)])


class PromoteE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="promote-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        self.vids = os.path.join(self.home, "Videos/personal")
        self.proj = os.path.join(self.home, "Videos/demo-footage/originals")  # support's demo project
        os.makedirs(self.state, mode=0o700)
        os.makedirs(self.proj)
        pdir = os.path.join(self.tmp, "plugins")
        write(os.path.join(pdir, "hook_plugin.py"), PLUGIN.encode())
        cfg = support.write_config(os.path.join(self.home, "Videos/demo-footage"))
        with open(cfg, "a") as f:
            f.write(f'\n[plugins]\npaths = ["{pdir}"]\nmodules = ["hook_plugin"]\n')
        self.out = os.path.join(self.tmp, "plugin-out.jsonl")
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=self.vids, TZ="UTC", MEDIA_INTAKE_CONFIG=cfg, PLUGIN_OUT=self.out)
        for k in ("PLUGIN_RAISE", "PLUGIN_SUB", library_lock.FD_ENV):
            self.env.pop(k, None)
        self.photo = write(os.path.join(self.lib, "2026/2026-05/IMG_0001.JPG"), b"synthetic 0")
        self.video = write(os.path.join(self.vids, "2026/2026-05/gopro-x/GX010001.MP4"), b"synthetic 1")
        write(intake.sidecar(self.photo), b"<x:xmpmeta/>")
        with open(os.path.join(self.state, "index.json"), "w") as f:
            json.dump({self.photo: dict(sha="0" * 64, size=11), self.video: dict(sha="1" * 64, size=11)}, f)

    def run_cli(self, *args, ok=True, **env):
        r = subprocess.run([PY, "-I", INTAKE, "promote", *args], env=dict(self.env, **env), capture_output=True,
                           text=True, timeout=120)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def calls(self):
        if not os.path.exists(self.out):
            return []
        with open(self.out) as f:
            return [json.loads(line) for line in f]

    def snapshot(self):
        locks = os.path.join(self.state, "locks") + os.sep
        return {p: v for p, v in tree(self.home).items() if not p.startswith(locks)}

    def test_dry_run_changes_nothing_and_tells_no_plugin_after(self):
        before = self.snapshot()
        r = self.run_cli(self.photo, self.video, "--to", "demo", "--into", "2026-05-01-race")
        self.assertIn("2 files to move into project demo (dry run: nothing moved)", r.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual([c for c in self.calls() if c["hook"] == "after_promote"], [])

    def test_unknown_project_is_refused(self):
        r = self.run_cli(self.photo, "--to", "nope", "--yes", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no project 'nope'", r.stderr)
        self.assertTrue(os.path.isfile(self.photo))

    def test_yes_moves_rekeys_tells_plugins_and_undo_puts_back(self):
        photo_to = os.path.join(self.proj, "2026-05-01-race", "IMG_0001.JPG")
        video_to = os.path.join(self.proj, "2026-05-01-race", "GX010001.MP4")
        before = {p: read(p) for p in (self.photo, intake.sidecar(self.photo), self.video)}
        r = self.run_cli(self.photo, self.video, "--to", "demo", "--into", "2026-05-01-race", "--yes")
        self.assertIn("moved 2 files (promote ", r.stdout)
        self.assertEqual(read(photo_to), before[self.photo])
        self.assertEqual(read(intake.sidecar(photo_to)), before[intake.sidecar(self.photo)])
        self.assertEqual(read(video_to), before[self.video])
        self.assertFalse(os.path.lexists(self.photo))
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "2026")), "emptied folders go")
        with open(os.path.join(self.state, "index.json")) as f:
            self.assertEqual(set(json.load(f)), {photo_to, video_to})
        with open(refile.log_path(self.state)) as f:
            log = json.load(f)
        self.assertEqual([(r["kind"], r["project"]) for r in log["refiles"]], [("promote", "demo")])
        told = [c for c in self.calls() if c["hook"] == "after_promote"]
        self.assertEqual(len(told), 1)
        self.assertEqual(sorted(map(tuple, told[0]["moves"])), sorted([(self.photo, photo_to),
                                                                        (self.video, video_to)]))
        self.assertEqual(told[0]["existing"], [True, True], "called after the moves")

        r = subprocess.run([PY, "-I", INTAKE, "refile", "--undo"], env=self.env, capture_output=True, text=True,
                           timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refile: nothing to undo", r.stderr, "refile --undo never takes back a promote")

        r = self.run_cli("--undo")
        self.assertIn("dry run: nothing moved", r.stdout)
        self.assertTrue(os.path.isfile(photo_to))
        self.run_cli("--undo", "--yes")
        self.assertEqual({p: read(p) for p in before}, before)
        self.assertFalse(os.path.isdir(os.path.join(self.proj, "2026-05-01-race")))
        told = [c for c in self.calls() if c["hook"] == "after_promote"]
        self.assertEqual(sorted(map(tuple, told[-1]["moves"])), sorted([(photo_to, self.photo),
                                                                        (video_to, self.video)]))
        r = self.run_cli("--undo", ok=False)
        self.assertIn("promote: nothing to undo", r.stderr)

    def test_promote_target_chooses_and_a_failing_after_promote_never_undoes(self):
        r = self.run_cli(self.photo, "--to", "demo", "--yes", PLUGIN_SUB="picked", PLUGIN_RAISE="after_promote")
        dst = os.path.join(self.proj, "picked", "IMG_0001.JPG")
        self.assertTrue(os.path.isfile(dst))
        self.assertIn("hook_plugin.after_promote failed (RuntimeError)", r.stdout)
        self.assertNotIn("/secret/path.jpg", r.stdout)
        asked = [c for c in self.calls() if c["hook"] == "promote_target"]
        self.assertEqual(asked, [dict(hook="promote_target", path=self.photo, project="demo")])


if __name__ == "__main__":
    unittest.main()
