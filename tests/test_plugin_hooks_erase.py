#!/usr/bin/env python3
"""Plugin hooks after a delete: after_erase (erase, forget, sweep-erased --yes) and after_trash (trash --yes).

  python3 -I -m unittest discover -s tests -p test_plugin_hooks_erase.py

Each hook is called once per command, after the deletes, never on a dry run; a plugin that raises never stops
or undoes the delete, and erase counts it as "left" in its coverage report. Synthetic only: random bytes stand in
for media, in a throwaway HOME; a toy plugin writes what it was given to a JSON file.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, types, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import plugins  # noqa: E402

support.check_hermetic()
INTAKE = os.path.join(support.PKG, "intake.py")
PY = sys.executable

# Records every call as one JSON line (hook, shas, paths, whether each path still existed); PLUGIN_RAISE makes
# that hook raise after recording.
PLUGIN = '''
import json, os

def _rec(hook, shas, paths):
    with open(os.environ["PLUGIN_OUT"], "a") as f:
        f.write(json.dumps(dict(hook=hook, shas=shas, paths=paths,
                                existing=[p for p in paths if os.path.lexists(p)])) + "\\n")
    if os.environ.get("PLUGIN_RAISE") == hook:
        raise RuntimeError("plugin bug naming /secret/path.jpg")

def after_erase(shas, paths):
    _rec("after_erase", shas, paths)

def after_trash(shas, paths):
    _rec("after_trash", shas, paths)
'''
LEFT_KEY = "plugins that failed after_erase (their own records may keep the files)"


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def read(p):
    with open(p) as f:
        return f.read()


class Notify(unittest.TestCase):
    """plugins.notify in-process: who is called, with what, and what a failure does."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plugin-notify-")
        self.state = os.path.join(self.tmp, "state")
        self.cfg = mock.patch.object(plugins.config, "get", return_value={"state": self.state})
        self.cfg.start()
        self.calls = []

    def tearDown(self):
        self.cfg.stop()
        plugins._mods = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mod(self, name, fail=None):
        m = types.ModuleType(name)

        def after_erase(shas, paths):
            self.calls.append((name, shas, paths))
            if fail:
                raise fail
        m.after_erase = after_erase
        return m

    def test_every_plugin_gets_sorted_unique_shas_and_absolute_paths(self):
        plugins._mods = [self.mod("one"), types.ModuleType("no_hooks"), self.mod("two")]
        n = plugins.notify("after_erase", {"b" * 64, "a" * 64}, ["/x/2.jpg", "/x/1.jpg", "/x/2.jpg"])
        self.assertEqual(n, 0)
        want = (["a" * 64, "b" * 64], ["/x/1.jpg", "/x/2.jpg"])
        self.assertEqual(self.calls, [("one", *want), ("two", *want)])

    def test_a_plugin_that_raises_is_counted_logged_and_the_rest_still_run(self):
        plugins._mods = [self.mod("bad", RuntimeError("boom /x/1.jpg")), self.mod("good"),
                         self.mod("quits", SystemExit(3))]
        with mock.patch("builtins.print") as out:
            n = plugins.notify("after_erase", ["a" * 64], ["/x/1.jpg"])
        self.assertEqual(n, 2)
        self.assertEqual([c[0] for c in self.calls], ["bad", "good", "quits"])
        said = " ".join(str(c.args[0]) for c in out.call_args_list)
        self.assertIn("bad.after_erase failed (RuntimeError)", said)
        self.assertNotIn("/x/1.jpg", said, "stdout never names a file: the message goes to the log")
        log = os.path.join(self.state, plugins.ERROR_LOG)
        self.assertIn("boom /x/1.jpg", read(log))
        self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)

    def test_a_plugin_that_no_longer_imports_counts_as_one_failure(self):
        plugins._mods = None
        with mock.patch.object(plugins, "modules", side_effect=SystemExit("plugin gone: No module named 'gone'")), \
                mock.patch("builtins.print"):
            self.assertEqual(plugins.notify("after_trash", ["a" * 64], ["/x/1.jpg"]), 1)
        self.assertIn("No module named", read(os.path.join(self.state, plugins.ERROR_LOG)))

    def test_no_plugins_no_calls(self):
        plugins._mods = []
        self.assertEqual(plugins.notify("after_erase", ["a" * 64], ["/x"]), 0)


class Commands(unittest.TestCase):
    """The CLI: erase, forget, sweep-erased and trash call the hooks after deleting, never on a dry run."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plugin-hooks-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        os.makedirs(self.state)
        pdir = os.path.join(self.tmp, "plugins")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "hook_plugin.py"), "w") as f:
            f.write(PLUGIN)
        cfg = support.write_config(os.path.join(self.home, "Videos/demo-footage"))
        with open(cfg, "a") as f:
            f.write(f'\n[plugins]\npaths = ["{pdir}"]\nmodules = ["hook_plugin"]\n')
        self.out = os.path.join(self.tmp, "plugin-out.jsonl")
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=cfg, PLUGIN_OUT=self.out)
        self.env.pop("PLUGIN_RAISE", None)
        self.data = os.urandom(4096)
        self.sha = hashlib.sha256(self.data).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def H(self, *p):
        return os.path.join(self.home, *p)

    def intake(self, *args, code=0):
        r = subprocess.run([PY, "-I", INTAKE, *args], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}\n{r.stdout}\n{r.stderr}")
        return r.stdout

    def calls(self):
        if not os.path.exists(self.out):
            return []
        return [json.loads(ln) for ln in read(self.out).splitlines()]

    def library_file(self, name="clip.mp4"):
        p = write(self.H("Pictures/library/2026/2026-11", name), self.data)
        with open(os.path.join(self.state, "index.json"), "w") as f:
            json.dump({p: {"sha": self.sha, "size": len(self.data)}}, f)
        return p

    def coverage(self):
        lines = [ln for ln in read(os.path.join(self.state, "erase-log.txt")).splitlines() if " coverage " in ln]
        return json.loads(lines[-1].split(" coverage ", 1)[1])

    def test_trash_calls_after_trash_once_after_the_delete_and_never_on_a_dry_run(self):
        a = self.library_file("a.mp4")
        bdata = os.urandom(2048)
        b = write(self.H("Pictures/library/2026/2026-11/b.mp4"), bdata)
        self.intake("trash", a, b)  # dry run
        self.assertEqual(self.calls(), [])
        self.intake("trash", a, b, "--yes")
        calls = self.calls()
        self.assertEqual(len(calls), 1, calls)
        c = calls[0]
        self.assertEqual(c["hook"], "after_trash")
        self.assertEqual(c["paths"], sorted([a, b]))
        self.assertEqual(c["shas"], sorted([self.sha, hashlib.sha256(bdata).hexdigest()]))
        self.assertEqual(c["existing"], [], "called after the files were deleted")

    def test_a_failing_after_trash_never_stops_the_trash(self):
        self.env["PLUGIN_RAISE"] = "after_trash"
        a = self.library_file()
        out = self.intake("trash", a, "--yes")
        self.assertFalse(os.path.exists(a))
        self.assertIn("hook_plugin.after_trash failed (RuntimeError)", out)
        self.assertNotIn("/secret/path.jpg", out)
        self.assertIn("/secret/path.jpg", read(os.path.join(self.state, plugins.ERROR_LOG)))

    def test_forget_calls_after_erase_once_with_the_library_path(self):
        a = self.library_file()
        dl = write(self.H("Downloads/IMG-1.mp4"), self.data)
        self.intake("forget", a, "--yes")
        calls = self.calls()
        self.assertEqual([c["hook"] for c in calls], ["after_erase"])
        self.assertEqual(calls[0]["shas"], [self.sha])
        self.assertIn(a, calls[0]["paths"])
        self.assertIn(dl, calls[0]["paths"], "the home sweep's copies are listed too")
        self.assertEqual(calls[0]["existing"], [])
        self.assertNotIn(LEFT_KEY, self.coverage()["left"])

    def test_erase_with_a_failing_plugin_still_erases_and_reports_it_left(self):
        self.env["PLUGIN_RAISE"] = "after_erase"
        batch = "2026-11-30-hooks"
        quar = os.path.join(self.state, "quarantine", batch)
        q = write(os.path.join(quar, "DCIM/Camera/clip.mp4"), self.data)
        with open(os.path.join(quar, "quarantine.json"), "w") as f:
            json.dump({"DCIM/Camera/clip.mp4": {"reasons": ["nudity"], "sha": self.sha, "size": len(self.data),
                                                "dst": None}}, f)
        out = self.intake("erase", batch, "--yes")
        self.assertFalse(os.path.lexists(q))
        self.assertFalse(os.path.isdir(quar))
        calls = self.calls()
        self.assertEqual([c["hook"] for c in calls], ["after_erase"])
        self.assertIn(q, calls[0]["paths"])
        self.assertIn("hook_plugin.after_erase failed (RuntimeError)", out)
        self.assertNotIn("/secret/path.jpg", out)
        self.assertEqual(self.coverage()["left"].get(LEFT_KEY), 1)
        self.assertIn(f"sha256:{self.sha}", read(os.path.join(self.state, "erase-log.txt")))

    def test_sweep_erased_calls_after_erase_only_when_it_deletes(self):
        with open(os.path.join(self.state, "erase-log.txt"), "w") as f:
            f.write(f"2026-11-16 10:00 b1 sha256:{self.sha} size:{len(self.data)}\n")
        dl = write(self.H("Downloads/again.mp4"), self.data)
        self.intake("sweep-erased")  # dry run
        self.assertEqual(self.calls(), [])
        self.intake("sweep-erased", "--yes")
        calls = self.calls()
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual((calls[0]["hook"], calls[0]["shas"], calls[0]["paths"]), ("after_erase", [self.sha], [dl]))
        self.intake("sweep-erased", "--yes")  # nothing left to delete: no call
        self.assertEqual(len(self.calls()), 1)


if __name__ == "__main__":
    unittest.main()
