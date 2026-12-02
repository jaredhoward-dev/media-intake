#!/usr/bin/env python3
"""The gallery's Backup panel (the sidebar foot, GET /api/backup, backup_health.py), in headless Chromium.

  .venv-browser/bin/python -I -m unittest discover -s tests/browser -t tests -p test_browser_gallery_backup.py

A throwaway library of three photos. The backup records are synthetic <state>/backup/<drive id>.json files in the
format backup.py writes (save_manifest: version, ran, mount, files {library-relative path: {sha, src, dst}}); no
drive is mounted and `backup` never runs. The panel with no record says so with the placeholder command and counts
"none"; with one record it names the drive, its age and what is not on it yet (changed included), with the exact
command, and its Copy button puts that command on the clipboard; a record that can't be read is named with why
while the readable one still shows. Opening the panel sends no POST. Fails on an uncaught page error. Needs no
exiftool.

Hooks: body[data-ready], #bkh (details) and its summary, #bkhb, #c-bkh, #toast.
"""
import datetime, json, os, shutil, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser_support as B  # noqa: E402  (puts tests/ on sys.path, hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper, img)

MOUNT = "/media/test-user/Backup Drive"  # a space: the command must quote it
COMMAND = "media-intake backup '/media/test-user/Backup Drive'"
PLACEHOLDER = "media-intake backup /run/media/$USER/<label>"
DRIVE = "0123456789abcdef"  # backup.drive_id's shape: 16 hex digits


class GalleryBackupBrowserTest(B.BrowserCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-backup-browser-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        self.state = os.path.join(home, ".local/share/media-intake")
        self.lib = os.path.join(home, "Pictures/library")
        os.makedirs(self.state, mode=0o700)
        env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                   PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                   MEDIA_INTAKE_CONFIG=B.write_config(os.path.join(home, "Videos/demo-footage")))
        env.pop("MEDIA_REVIEW_INTAKE", None)
        self.photos = []
        for k, name in enumerate(["IMG_20261101_080000.jpg", "IMG_20261102_080000.jpg", "IMG_20261103_080000.jpg"]):
            p = os.path.join(self.lib, "2026/2026-11", name)
            G.img(p, (60 * k, 200 - 60 * k, 90))
            self.photos.append(p)
        self.server = G.Server(env)
        self.addCleanup(self.server.stop)
        self.errors, self.posts = [], []
        self.addCleanup(lambda: self.assertEqual(self.errors, [], "uncaught errors on the page"))

    def record(self, name, data):
        """A record as backup.save_manifest leaves it: a private folder, the file 0600."""
        d = os.path.join(self.state, "backup")
        os.makedirs(d, mode=0o700, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))
        os.chmod(p, 0o600)

    def entry(self, path, changed=False):
        """{library-relative path: {sha, src, dst}} as backup.backup records a copied file; changed: the library
        file's size no longer matches the record (the next run compares or copies it)."""
        st = os.stat(path)
        src = [st.st_size + (1 if changed else 0), st.st_mtime_ns]
        return {os.path.join("library", os.path.relpath(path, self.lib)): dict(sha="0" * 64, src=src, dst=list(src))}

    def one_record(self, days=3):
        ran = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days, hours=1)) \
            .replace(microsecond=0).isoformat().replace("+00:00", "Z")
        files = {}
        files.update(self.entry(self.photos[0]))
        files.update(self.entry(self.photos[1], changed=True))  # photos[2]: never copied
        self.record(f"{DRIVE}.json", dict(version=1, ran=ran, mount=MOUNT, files=files))
        return ran

    def page(self, **ctx):
        c = self.browser.new_context(**ctx)
        c.set_default_timeout(B.STEP_MS)
        self.addCleanup(c.close)
        page = c.new_page()
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", lambda r: self.posts.append(r.url) if r.method == "POST" else None)
        self.open(page, self.server)
        return page

    def open_panel(self, page):
        B.expect(page.locator("#c-bkh")).to_have_text("")  # read only when opened
        with page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/backup")) as resp:
            page.locator("#bkh summary").click()
        self.assertEqual(resp.value.status, 200)
        B.expect(page.locator("#bkh")).to_have_attribute("open", "")
        body = page.locator("#bkhb")
        B.expect(body).not_to_contain_text("Reading the backup records")
        return body

    def test_no_backup_yet(self):
        page = self.page()
        body = self.open_panel(page)
        B.expect(body).to_contain_text("No backup has run yet (3 library files).")
        B.expect(body).to_contain_text("Plug in a drive and run:")
        B.expect(body.locator("code")).to_have_text([PLACEHOLDER])
        B.expect(page.locator("#c-bkh")).to_have_text("none")
        self.assertEqual(self.posts, [], "the Backup panel sent a POST")

    def test_one_record_counts_and_command(self):
        ran = self.one_record()
        page = self.page()
        body = self.open_panel(page)
        B.expect(body).to_contain_text(f"Backup Drive: last backup 3 days ago ({ran.replace('T', ' ').replace('Z', ' UTC')}).")
        B.expect(body).to_contain_text("2 of 3 library files not on it yet (1 changed since).")
        B.expect(body).to_contain_text("To copy them, plug it in and run:")
        B.expect(body.locator("code")).to_have_text([COMMAND])
        B.expect(page.locator("#c-bkh")).to_have_text("2")
        B.expect(body).not_to_contain_text("Can't read")
        self.assertEqual(self.posts, [], "the Backup panel sent a POST")

    def test_everything_on_the_drive(self):
        files = {}
        for p in self.photos:
            files.update(self.entry(p))
        self.record(f"{DRIVE}.json", dict(version=1, ran="2026-01-02T03:04:05Z", mount=MOUNT, files=files))
        page = self.page()
        body = self.open_panel(page)
        B.expect(body).to_contain_text("Every library file is on it.")
        B.expect(body).to_contain_text("To check it, plug it in and run:")
        B.expect(page.locator("#c-bkh")).to_have_text("")  # nothing to do: no count

    def test_copy_button_puts_the_command_on_the_clipboard(self):
        self.one_record()
        page = self.page(permissions=["clipboard-read", "clipboard-write"])
        body = self.open_panel(page)
        body.get_by_role("button", name="Copy").click()
        B.expect(page.locator("#toast")).to_contain_text("Copied: " + COMMAND)
        self.assertEqual(page.evaluate("() => navigator.clipboard.readText()"), COMMAND)
        self.assertEqual(self.posts, [], "Copy sent a POST")

    def test_unreadable_record_is_named_and_the_rest_still_shows(self):
        self.one_record()
        self.record("fedcba9876543210.json", "{not json")
        self.record("00000000000000ff.json", dict(version=99, files={}))
        page = self.page()
        body = self.open_panel(page)
        B.expect(body).to_contain_text("Can't read the backup record fedcba9876543210.json (not JSON)")
        B.expect(body).to_contain_text("Can't read the backup record 00000000000000ff.json "
                                       "(not a backup record of this version)")
        B.expect(body).to_contain_text("Backup Drive: last backup 3 days ago")
        B.expect(body.locator("code")).to_have_text([COMMAND])
        B.expect(page.locator("#c-bkh")).to_have_text("2")

    def test_reopening_reads_the_records_again(self):
        page = self.page()
        body = self.open_panel(page)
        B.expect(body).to_contain_text("No backup has run yet")
        page.locator("#bkh summary").click()  # close
        B.expect(page.locator("#bkh")).not_to_have_attribute("open", "")
        self.one_record()
        with page.expect_response(lambda r: r.url.split("?")[0].endswith("/api/backup")):
            page.locator("#bkh summary").click()
        B.expect(body).to_contain_text("2 of 3 library files not on it yet")
        B.expect(page.locator("#c-bkh")).to_have_text("2")


if __name__ == "__main__":
    import unittest
    unittest.main()
