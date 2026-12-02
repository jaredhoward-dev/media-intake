#!/usr/bin/env python3
"""Checksum-verified, resumable copies of a source's files into a batch's staging folder (intake stage).

Each file is read once from the source and hashed (sha256) while it is read, written under a temporary name in
<batch>/stage-part/ (never inside raw/, so plan, scan and apply can't see it), fsynced, dropped from the page
cache where the OS allows it, then read back and hashed again. Only when the two hashes and the sizes agree is it
renamed into raw/<rel> (one rename on the same filesystem: a staged file is always whole), with the mode a
plain copy gets (0666 less the umask; the temporary copy is 0600 while in flight). On a mismatch, a short read or
an I/O error the temporary copy (and any stale copy at raw/<rel>) is removed and the file is reported as failed:
this run did not stage it. A copy at raw/<rel> that a stage-verified.jsonl line records (a good copy of the
source's earlier version, re-copied because the source changed) is kept in raw/, but stage drops its manifest
entry unless the source still has the size and mtime that line records (source_matches): offload compares a
source with its entry by size alone, so an entry for an earlier version could let a changed source be deleted.
The source is only read.

Resume: every verified copy appends a line to <batch>/stage-verified.jsonl (rel, size, mtime_ns, sha256 of the
source, and the staged copy's own mtime and inode as staged_mtime_ns, staged_ino). A file whose staged copy has
the recorded size and sha256, while the source still has that size and mtime, is skipped without reading the
source again. A staged copy without a record (staged before this module, or the record was lost) is kept only
when its size and sha256 equal the source's. Anything left in stage-part/ is an interrupted copy and is removed
at the start of the next stage.

Plan reuses a logged sha256 (logged_sha) instead of hashing the staged file again, but only while that file's
size, mtime and inode are exactly the ones logged. A line without the staged_* fields (written before they
existed) still drives stage's resume, but plan hashes that file itself; stage's next run, which re-hashes the
staged copy anyway, appends a line with them.

Skip after a repeated failure (opt-in, skip_failed): every failure is counted in <batch>/stage-attempts.json by
rel with the source's size and mtime (a changed source starts again at one). With skip_failed, a file that fails
for the second time with the same size and mtime (a bad sector, say) is moved to <batch>/stage-skipped.json
(its source path, size, mtime, reason) instead of failing the stage: it is never staged, so it is in no
manifest and nothing downstream (plan, apply, offload) ever sees it. A later verified copy of it takes it off
both lists. Without skip_failed nothing is skipped: every failure fails the stage, as before.

Copies run on a small thread pool (config `drive.copy_workers`, default 2) for drive and folder sources; a phone
(MTP) or camera is copied one file at a time.
"""
import concurrent.futures, contextlib, errno, hashlib, json, os, stat, threading

PART_DIR = "stage-part"
JOURNAL = "stage-verified.jsonl"
FAILED = "stage-failed.json"
ATTEMPTS = "stage-attempts.json"
SKIPPED = "stage-skipped.json"
SKIP_AFTER = 2  # failed attempts of the same file (same size and mtime) before skip_failed may skip it
CHUNK = 1 << 20


class CopyFailed(Exception):
    """A copy that did not verify. str() is a short reason without any path or file name."""


def file_sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def _drop_cache(fd):
    """Ask the kernel to forget the written pages, so the read-back comes from the disk, not from memory."""
    if hasattr(os, "posix_fadvise"):
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass


def _reason(e):
    if isinstance(e, CopyFailed):
        return str(e)
    return f"{'read or write' if not e.errno else errno.errorcode.get(e.errno, e.errno)} error"


def file_mode():
    """The mode a plain copy would get (0o666 less the umask, usually 0644). Read once per stage, before any
    copy thread starts: os.umask can only be read by setting it."""
    um = os.umask(0o077)
    os.umask(um)
    return 0o666 & ~um


def copy_verified(src, dst, part_dir, mode=None):
    """Copy src to dst through a temporary file in part_dir. Returns the sha256. Raises CopyFailed or OSError;
    then nothing is left at the temporary name. The temporary file is 0600 while in flight; mode (default
    file_mode()) is set just before the rename, so the staged file, and the library file apply moves it to,
    get the modes a plain copy gets."""
    st = os.stat(src)
    tmp = os.path.join(part_dir, os.urandom(8).hex() + ".part")
    h, n = hashlib.sha256(), 0
    try:
        with open(src, "rb") as inp:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as out:
                for b in iter(lambda: inp.read(CHUNK), b""):
                    h.update(b)
                    out.write(b)
                    n += len(b)
                out.flush()
                os.fsync(out.fileno())
                _drop_cache(out.fileno())
        sha = h.hexdigest()
        os.utime(tmp, ns=(st.st_mtime_ns, st.st_mtime_ns))  # before the read-back: the hash postdates every change
        st2 = os.stat(src)
        if n != st.st_size or (st2.st_size, st2.st_mtime_ns) != (st.st_size, st.st_mtime_ns):
            raise CopyFailed("the source changed or was cut short while it was copied")
        if os.path.getsize(tmp) != n or file_sha256(tmp) != sha:
            raise CopyFailed("checksum mismatch: the written copy differs from what was read")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.chmod(tmp, file_mode() if mode is None else mode)
        os.replace(tmp, dst)
        return sha
    except BaseException:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise


def load_journal(batch_dir):
    """{rel: record} from stage-verified.jsonl; the last line for a rel wins and a torn line is ignored."""
    out = {}
    try:
        with open(os.path.join(batch_dir, JOURNAL), encoding="utf-8", errors="surrogateescape") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    out[r["rel"]] = r
                except (ValueError, KeyError, TypeError):
                    continue
    except FileNotFoundError:
        pass
    return out


def logged_sha(record, path):
    """The sha256 a stage-verified.jsonl record gives for the staged file at path, or None (hash it yourself).
    Only a record that describes the file exactly is trusted: it has the staged_* fields, and path is still a
    regular file (not a link) with the logged size, mtime_ns and inode."""
    try:
        sha = record["sha"]
        want = (int(record["size"]), int(record["staged_mtime_ns"]), int(record["staged_ino"]))
        st = os.lstat(path)
    except (KeyError, TypeError, ValueError, OSError):
        return None
    if not (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
        return None
    if not stat.S_ISREG(st.st_mode) or (st.st_size, st.st_mtime_ns, st.st_ino) != want:
        return None
    return sha


def source_matches(record, path):
    """True when the source at path still has the size and mtime_ns a stage-verified.jsonl record gives: the
    staged copy that record describes is a copy of the source as it is now."""
    try:
        st = os.stat(path)
        return (st.st_size, st.st_mtime_ns) == (int(record["size"]), int(record["mtime_ns"]))
    except (KeyError, TypeError, ValueError, OSError):
        return False


def clear_parts(batch_dir):
    """Remove interrupted temporary copies (only this module's own *.part files). Returns the folder."""
    part = os.path.join(batch_dir, PART_DIR)
    os.makedirs(part, mode=0o700, exist_ok=True)
    for n in os.listdir(part):
        p = os.path.join(part, n)
        if n.endswith(".part") and os.path.isfile(p) and not os.path.islink(p):
            os.remove(p)
    return part


class Stager:
    def __init__(self, raw, batch_dir):
        self.raw, self.batch_dir = raw, batch_dir
        self.part = clear_parts(batch_dir)
        self.mode = file_mode()  # here, before the copy threads: reading the umask briefly changes it
        self.journal = load_journal(batch_dir)
        self.lock = threading.Lock()
        jp = os.path.join(batch_dir, JOURNAL)
        fd = os.open(jp, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        self.jf = os.fdopen(fd, "a", encoding="utf-8", errors="surrogateescape")

    def close(self):
        self.jf.close()
        try:
            os.rmdir(self.part)
        except OSError:
            pass

    def _record(self, rel, st, sha, staged=None):
        """st is the source's stat; staged the staged copy's, taken before it was last hashed (None: unknown)."""
        r = dict(rel=rel, size=st.st_size, mtime_ns=st.st_mtime_ns, sha=sha)
        if staged is not None and staged.st_size == st.st_size:
            r.update(staged_mtime_ns=staged.st_mtime_ns, staged_ino=staged.st_ino)
        line = json.dumps(r, ensure_ascii=False)
        with self.lock:
            self.jf.write(line + "\n")
            self.jf.flush()

    def verified(self, rel, dst):
        """True when dst is the copy a stage-verified.jsonl line records (its size and sha256): a good copy of
        the source as it was then, which a failed re-copy of a changed source must not remove."""
        r = self.journal.get(rel)
        if not r or not os.path.isfile(dst) or os.path.islink(dst):
            return False
        try:
            if os.path.getsize(dst) != r.get("size"):
                return False
            return (logged_sha(r, dst) or file_sha256(dst)) == r.get("sha")
        except OSError:
            return False

    def one(self, path, rel):
        """Stage one file. Returns (sha, skipped)."""
        dst = os.path.join(self.raw, rel)
        st = os.stat(path)
        if os.path.isfile(dst) and not os.path.islink(dst) and os.path.getsize(dst) == st.st_size:
            r = self.journal.get(rel)
            sd = os.stat(dst)  # before the hash: a change while it is read leaves a record plan won't trust
            if r and (r.get("size"), r.get("mtime_ns")) == (st.st_size, st.st_mtime_ns):
                if file_sha256(dst) == r.get("sha"):
                    if logged_sha(r, dst) is None:  # an older line, or the copy's inode or time moved
                        self._record(rel, st, r["sha"], sd)
                    return r["sha"], True
            else:  # no record of a verified copy: compare with the source itself
                sha = file_sha256(dst)
                if file_sha256(path) == sha:
                    self._record(rel, st, sha, sd)
                    return sha, True
        try:
            sha = copy_verified(path, dst, self.part, self.mode)
        except (CopyFailed, OSError):
            if not self.verified(rel, dst):  # a stale or wrong copy of ours: a file that did not verify is never staged
                with contextlib.suppress(FileNotFoundError, IsADirectoryError):
                    os.remove(dst)
            raise  # a verified copy of the source's earlier version stays; the failure is still reported
        sd = os.stat(dst)
        # The copy's time is the source's (copy_verified set it before the read-back hash); a later write would
        # have moved it, and then plan is not told to trust the line.
        self._record(rel, st, sha, sd if sd.st_mtime_ns == st.st_mtime_ns else None)
        return sha, False


def _load_json(p):
    try:
        with open(p, encoding="utf-8", errors="surrogateescape") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save_json(p, obj):
    """Write obj to p (0600) in one rename; an empty obj removes p."""
    if not obj:
        with contextlib.suppress(FileNotFoundError):
            os.remove(p)
        return
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
        json.dump(dict(sorted(obj.items())), f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def load_skipped(batch_dir):
    """{rel: {src, size, mtime_ns, reason, attempts}} of the files stage skipped after repeated failures."""
    return _load_json(os.path.join(batch_dir, SKIPPED))


def _settle(files, shas, failed, batch_dir, skip_failed):
    """Count this run's failures per file and source version; with skip_failed move each file that failed
    SKIP_AFTER times, the source unchanged, from failed to the skipped record. Returns the new skipped dict."""
    attempts = _load_json(os.path.join(batch_dir, ATTEMPTS))
    skipped = load_skipped(batch_dir)
    paths = dict((rel, path) for path, rel in files)
    for rel in shas:  # copied and verified now: no longer failing or skipped
        attempts.pop(rel, None)
        skipped.pop(rel, None)
    for rel in list(failed):
        try:
            st = os.stat(paths[rel])
            ver = (st.st_size, st.st_mtime_ns)
        except OSError:
            ver = None  # the source is gone or unreadable: no version to compare, never skipped
        prev = attempts.get(rel) or {}
        n = prev.get("count", 0) + 1 if ver and (prev.get("size"), prev.get("mtime_ns")) == ver else 1
        attempts[rel] = dict(size=ver and ver[0], mtime_ns=ver and ver[1], count=n, reason=failed[rel])
        if skip_failed and ver and n >= SKIP_AFTER:
            skipped[rel] = dict(src=paths[rel], size=ver[0], mtime_ns=ver[1], reason=failed.pop(rel), attempts=n)
        else:
            skipped.pop(rel, None)  # failing now without the skip: a failure again, as by default
    _save_json(os.path.join(batch_dir, ATTEMPTS), attempts)
    _save_json(os.path.join(batch_dir, SKIPPED), skipped)
    return skipped


def stage_files(files, raw, batch_dir, workers=1, tick=None, skip_failed=False):
    """Stage [(path, rel)] into raw/. Returns (shas {rel: sha256}, failed {rel: reason}, skipped count).
    failed is also written to <batch>/stage-failed.json (removed when nothing failed). With skip_failed a file
    that failed again, its source unchanged, goes to <batch>/stage-skipped.json (load_skipped) instead of failed."""
    s = Stager(raw, batch_dir)
    shas, failed, skipped = {}, {}, 0
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(workers))) as ex:
            futs = {ex.submit(s.one, path, rel): rel for path, rel in files}
            for fut in concurrent.futures.as_completed(futs):
                rel = futs[fut]
                try:
                    shas[rel], sk = fut.result()
                    skipped += sk
                except (CopyFailed, OSError) as e:
                    failed[rel] = _reason(e)
                if tick:
                    tick()
    finally:
        s.close()
    _settle(files, shas, failed, batch_dir, skip_failed)
    _save_json(os.path.join(batch_dir, FAILED), failed)
    return shas, failed, skipped
