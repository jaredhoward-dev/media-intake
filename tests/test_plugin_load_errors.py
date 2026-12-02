#!/usr/bin/env python3
"""A plugin that fails to load (a SyntaxError, a RuntimeError raised at import) never escapes the after-delete
hooks: after_erase, after_trash and after_promote count and log it like a hook that raises, and erase still
verifies and writes its coverage report.

  python3 -I -m unittest discover -s tests -p test_plugin_load_errors.py

Synthetic only: toy plugin modules and random bytes in a throwaway HOME.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import plugins  # noqa: E402

support.check_hermetic()
INTAKE = os.path.join(support.PKG, "intake.py")
PY = sys.executable
BROKEN = {
    "SyntaxError": "def after_erase(shas, paths)\n    pass\n",  # the colon is missing
    "RuntimeError": "raise RuntimeError('plugin bug naming /secret/path.jpg')\n",
}
LEFT_KEY = "plugins that failed after_erase (their own records may keep the files)"


def read(p):
    with open(p) as f:
        return f.read()


class Notify(unittest.TestCase):
    """plugins.notify / notify_moves in-process, with a real module on a plugin path that fails to import."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plugin-load-")
        self.state = os.path.join(self.tmp, "state")
        self.pdir = os.path.join(self.tmp, "plugins")
        os.makedirs(self.pdir)
        self.path0 = list(sys.path)
        plugins._mods = None

    def tearDown(self):
        plugins._mods = None
        sys.path[:] = self.path0
        for n in [n for n in sys.modules if n.startswith("broken_plugin_")]:
            del sys.modules[n]
        shutil.rmtree(self.tmp, ignore_errors=True)

    def broken(self, err):
        name = f"broken_plugin_{err.lower()}"
        with open(os.path.join(self.pdir, name + ".py"), "w") as f:
            f.write(BROKEN[err])
        return mock.patch.object(plugins.config, "get", return_value={
            "state": self.state, "plugin_paths": [self.pdir], "plugin_modules": [name]})

    def test_every_hook_counts_a_module_that_fails_at_import(self):
        for err in BROKEN:
            for hook, call in (("after_erase", lambda: plugins.notify("after_erase", ["a" * 64], ["/x/1.jpg"])),
                               ("after_trash", lambda: plugins.notify("after_trash", ["a" * 64], ["/x/1.jpg"])),
                               ("after_promote", lambda: plugins.notify_moves("after_promote",
                                                                              [("/x/1.jpg", "/p/1.jpg")]))):
                with self.subTest(err=err, hook=hook), self.broken(err), mock.patch("builtins.print") as out:
                    plugins._mods = None
                    self.assertEqual(call(), 1)
                    said = " ".join(str(c.args[0]) for c in out.call_args_list)
                    self.assertIn(f"plugins not told ({hook})", said)
                    self.assertIn(err, said)
                    self.assertNotIn("/secret/path.jpg", said, "stdout never names a file")
                    self.assertIn(err, read(os.path.join(self.state, plugins.ERROR_LOG)))
                    self.assertIsNone(plugins._mods, "a failed load is not cached as a shorter list")


class Commands(unittest.TestCase):
    """erase and trash with a plugin that fails at import: the deletes, the verify and the report all happen."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="plugin-load-cli-")
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        os.makedirs(self.state)
        self.pdir = os.path.join(self.tmp, "plugins")
        os.makedirs(self.pdir)
        self.cfg = support.write_config(os.path.join(self.home, "Videos/demo-footage"))
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state,
                        PHOTO_LIBRARY=os.path.join(self.home, "Pictures/library"),
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=self.cfg)
        self.data = os.urandom(4096)
        self.sha = hashlib.sha256(self.data).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def use(self, err):
        name = f"broken_{err.lower()}"
        with open(os.path.join(self.pdir, name + ".py"), "w") as f:
            f.write(BROKEN[err])
        with open(self.cfg, "a") as f:
            f.write(f'\n[plugins]\npaths = ["{self.pdir}"]\nmodules = ["{name}"]\n')

    def intake(self, *args):
        r = subprocess.run([PY, "-I", INTAKE, *args], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, f"{args}\n{r.stdout}\n{r.stderr}")
        return r.stdout

    def put(self, p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(self.data)
        return p

    def test_erase_with_a_syntax_error_plugin_still_reports_coverage(self):
        self.use("SyntaxError")
        batch = "2026-12-02-load"
        quar = os.path.join(self.state, "quarantine", batch)
        q = self.put(os.path.join(quar, "DCIM/Camera/clip.mp4"))
        with open(os.path.join(quar, "quarantine.json"), "w") as f:
            json.dump({"DCIM/Camera/clip.mp4": {"reasons": ["nudity"], "sha": self.sha, "size": len(self.data),
                                                "dst": None}}, f)
        out = self.intake("erase", batch, "--yes")
        self.assertFalse(os.path.lexists(q))
        self.assertIn("plugins not told (after_erase)", out)
        log = [ln for ln in read(os.path.join(self.state, "erase-log.txt")).splitlines() if " coverage " in ln]
        self.assertTrue(log, "the coverage report is written after a plugin that fails to load")
        self.assertEqual(json.loads(log[-1].split(" coverage ", 1)[1])["left"].get(LEFT_KEY), 1)

    def test_trash_with_a_plugin_that_raises_at_import_finishes(self):
        self.use("RuntimeError")
        a = self.put(os.path.join(self.home, "Pictures/library/2026/2026-11/a.mp4"))
        with open(os.path.join(self.state, "index.json"), "w") as f:
            json.dump({a: {"sha": self.sha, "size": len(self.data)}}, f)
        out = self.intake("trash", a, "--yes")
        self.assertFalse(os.path.exists(a))
        self.assertIn("plugins not told (after_trash)", out)
        self.assertNotIn("/secret/path.jpg", out)


if __name__ == "__main__":
    unittest.main()
