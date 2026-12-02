#!/usr/bin/env python3
"""The gallery grid's one keyboard model, read from the page's own code (gallery.PAGE, no server or browser):
a roving tabindex (one Tab stop for the grid, kept by item through a reload and a tile leaving), the arrows,
Home and End moving focus on a tile in Library and Suggested junk alike, no Tab stop on a tile's own buttons,
and the shortcut list and docs naming the keys. The behaviour itself is
tests/browser/test_browser_gallery_keyboard.py's; this file also checks the page's script parses (with node,
when it is installed).

  python3 -I -m unittest discover -s tests -p test_gallery_keyboard.py
"""
import os, re, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402,F401  (hermetic config)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class GridKeyboardPageTest(unittest.TestCase):
    def setUp(self):
        import gallery
        self.page = gallery.PAGE

    def script(self):
        start = self.page.rindex('<script>\n"use strict"')
        return self.page[start + len("<script>"):self.page.index("</script>", start)]

    def test_one_tab_stop(self):
        p = self.page
        # a new tile is a stop only when it is the item that has the stop; the rest are -1
        self.assertIn("t.tabIndex=it.id===roveId?0:-1;", p)
        self.assertNotIn("t.tabIndex=0;", p)
        # every repaint puts the one stop back (pages loading, a reload, tiles leaving)
        self.assertRegex(p, r'document\.body\.classList\.toggle\("selecting",sel\.size>0\);fixRove\(\);')
        # a Suggested junk tile's Keep and Trash are no Tab stops (K and T do what they do)
        self.assertIn('const b=el("button","btn "+k,l);b.type="button";b.tabIndex=-1;', p)

    def test_arrows_home_end_on_a_tile_in_both_views(self):
        p = self.page
        self.assertIn('const GRIDKEYS=["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End"];', p)
        # the tile's own handler, with no "!sug" condition: Library and Suggested junk alike
        self.assertIn("else if(GRIDKEYS.includes(ev.key)&&!ev.ctrlKey&&!ev.metaKey&&!ev.altKey&&!ev.shiftKey)"
                      "{ev.preventDefault();ev.stopPropagation();const g=gridStep(t,ev.key);if(g)gridGo(g);", p)
        # Suggested junk's keys off the grid step the same way (by row, not by one for Up / Down)
        self.assertIn('g=f?gridStep(f,k==="j"?"ArrowRight":k):null', p)
        self.assertNotIn("cur=Math.max(0,cur-1)", p)

    def test_focus_survives_a_tile_leaving(self):
        p = self.page
        # a gone tile hands the stop to the one in its place; a dialog's return to a gone tile goes there too
        self.assertIn("L.find(x=>+x.dataset.n>=roveN)||L[L.length-1]", p)
        self.assertIn('function refocus(r){if(r&&!r.isConnected&&r.classList&&r.classList.contains("tile"))r=roveTile();', p)
        self.assertIn("if(gridFocus&&(!a||a===document.body)&&vi<0&&!topDialog())t.focus({preventScroll:true})", p)
        # a reload of the grid with focus on it keeps the item; from elsewhere (a filter, a view) it starts over
        self.assertIn("function reset(){gen++;if(!gridFocus){roveId=null;roveN=0}", p)

    def test_shortcut_list_and_docs_name_the_keys(self):
        keys = self.page[self.page.index('<div class="modal" id="keys"'):]
        grid = keys[keys.index("<h4>Grid</h4>"):keys.index("<h4>Sidebar</h4>")]
        for k in ("←", "→", "↑", "↓", "Home", "End", "Enter", "Space"):
            self.assertIn(f"<kbd>{k}</kbd>", grid)
        with open(os.path.join(ROOT, "docs", "gallery.md")) as f:
            doc = f.read()
        sec = doc[doc.index("- **Grid** (Library and Suggested junk alike)"):doc.index("- **Sidebar**")]
        for words in ("one Tab stop", "Home / End", "↑ / ↓", "after a Trash"):
            self.assertIn(words, sec)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_page_script_parses(self):
        with tempfile.TemporaryDirectory(prefix="gallery-keyboard-") as d:
            js = os.path.join(d, "page.js")
            with open(js, "w") as f:
                f.write(self.script())
            r = subprocess.run(["node", "--check", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, re.sub(r"\s+", " ", r.stderr)[:400])


if __name__ == "__main__":
    unittest.main()
