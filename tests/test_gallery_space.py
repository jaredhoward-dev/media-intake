#!/usr/bin/env python3
"""The gallery's Free up space page (App.space, GET /api/space) and its grid lists (the space filter), on the same
synthetic library as test_space.py, in a throwaway HOME.

  python3 -I -m unittest discover -s tests -p test_gallery_space.py

No server: a small driver runs in a subprocess with HOME and the library set, builds the gallery's App over
gallery.scan_library() and calls App.space() and App.listing() directly, printing JSON. Every file under HOME is
compared byte for byte before and after, since the page must change nothing.
"""
import json, os, subprocess, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import test_space as TS  # noqa: E402  (the synthetic library; imported as a module so its tests don't run twice)

support.check_hermetic()

# ops: ["space"] -> the page; ["list", {filters}] -> the listed file names; ["gone", path] -> as a finished Trash
# marks it (App.sync); ["page"] -> whether the sidebar has the entry
DRIVER = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import gallery
items, _ = gallery.scan_library()
app = gallery.App(items)
out = []
for op in json.loads(sys.argv[2]):
    if op[0] == "space":
        out.append(app.space())
    elif op[0] == "list":
        j = app.listing(dict(op[1], limit="500"))
        out.append(dict(names=[os.path.basename(app.items[r["id"]]["path"]) for r in j["items"]],
                        ranked=j["ranked"], note=j["note"], total=j["total"]))
    elif op[0] == "gone":
        app.items[app.by_path[op[1]]]["gone"] = True
        out.append(None)
    elif op[0] == "page":
        p = gallery.page(app)
        out.append('data-v="space"' in p and "function renderSpace" in p)
print(json.dumps(out))
"""


class GallerySpaceTest(unittest.TestCase):
    setUp = TS.SpaceTest.setUp
    write = TS.SpaceTest.write

    def run_ops(self, *ops):
        before = TS.snapshot(self.home)
        r = subprocess.run([sys.executable, "-I", "-c", DRIVER, support.PKG, json.dumps(ops)], env=self.env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(TS.snapshot(self.home), before, "Free up space changed a file")
        return json.loads(r.stdout)

    def names(self, **f):
        return self.run_ops(["list", f])[0]["names"]

    def test_page_agrees_with_the_space_report(self):
        page, = self.run_ops(["space"])
        r = subprocess.run([sys.executable, "-I", os.path.join(support.PKG, "cli.py"), "space", "--json", "--top", "0"],
                           env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = json.loads(r.stdout)
        self.assertEqual((page["videos"]["files"], page["videos"]["bytes"]), (rep["videos"]["files"], rep["videos"]["bytes"]))
        self.assertEqual({k: page["copies"][k] for k in ("sets", "extra", "frees")},
                         {k: rep["copies"][k] for k in ("sets", "extra", "frees")})
        for k in ("near", "junk"):
            self.assertEqual((page[k]["files"], page[k]["frees"]), (rep[k]["files"], rep[k]["frees"]), k)
        self.assertEqual([{k: x[k] for k in ("batch", "files", "bytes")} for x in page["review"]["list"]], rep["review"]["list"])
        self.assertEqual(page["cache"]["prune"], rep["cache"]["prune"])
        self.assertEqual(page["library"]["files"], rep["library"]["files"])
        for k in ("videos", "copies", "near", "junk", "review"):
            self.assertIsInstance(page[k]["size"], str, k)  # sizes as words, for the page
        self.assertNotIn("flagged", json.dumps(page))

    def test_sections_list_in_the_grid_largest_first(self):
        v, c, n = self.run_ops(["list", {"space": "videos"}], ["list", {"space": "copies"}], ["list", {"space": "near"}])
        self.assertEqual(v["names"], ["big.mp4", "small.mp4"])
        self.assertTrue(v["ranked"], "size order, not months")
        self.assertIn("Free up space", v["note"])
        self.assertEqual(c["names"], ["copy-a.jpg", "copy-b.jpg"])  # never the flagged file's copy
        self.assertEqual(n["names"], ["near.jpg"])

    def test_filters_narrow_a_section(self):
        self.assertEqual(self.names(space="videos", kind="photo"), [])
        self.assertEqual(self.names(space="videos", q="small"), ["small.mp4"])

    def test_unknown_section_lists_nothing(self):
        self.assertEqual(self.names(space="everything"), [])

    def test_trashed_files_leave_and_a_lone_copy_drops(self):
        _, _, c, v = self.run_ops(["space"], ["gone", self.copy_b], ["list", {"space": "copies"}],
                                  ["list", {"space": "videos"}])
        self.assertEqual(c["names"], [], "one file left of the set: not a copy any more")
        _, _, v = self.run_ops(["space"], ["gone", self.big], ["list", {"space": "videos"}])
        self.assertEqual(v["names"], ["small.mp4"])
        page, = self.run_ops(["gone", self.big], ["space"])[1:]
        self.assertEqual(page["videos"]["files"], 1)

    def test_listing_without_opening_the_page_first(self):
        self.assertEqual(self.names(space="near"), ["near.jpg"])

    def test_sidebar_entry(self):
        self.assertTrue(self.run_ops(["page"])[0])


if __name__ == "__main__":
    unittest.main()
