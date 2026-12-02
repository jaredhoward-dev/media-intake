#!/usr/bin/env python3
"""Checksum-verified, resumable copies of a source's files into a batch's staging folder (intake stage).

Each file is read once from the source and hashed (sha256) while it is read, written under a temporary name in
<batch>/stage-part/ (never inside raw/, so plan, scan and apply can't see it), fsynced, dropped from the page
cache where the OS allows it, then read back and hashed again. Only when the two hashes and the sizes agree is it
renamed into raw/<rel> (one rename on the same filesystem: a staged file is always whole). On a mismatch, a short
read or an I/O error the temporary copy (and any stale copy at raw/<rel>) is removed and the file is reported as
failed: it is never staged, so it is not in the manifest and nothing downstream sees it. The source is only read.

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

Copies run on a small thread pool (config `drive.copy_workers`, default 2) for drive and folder sources; a phone
(MTP) or camera is copied one file at a time.
"""
import concurrent.futures, contextlib, errno, hashlib, json, os, stat, threading

PART_DIR = "stage-part"
JOURNAL = "stage-verified.jsonl"
FAILED = "stage-failed.json"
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


def copy_verified(src, dst, part_dir):
    """Copy src to dst through a temporary file in part_dir. Returns the sha256. Raises CopyFailed or OSError;
    then nothing is left at the temporary name."""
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
            sha = copy_verified(path, dst, self.part)
        except (CopyFailed, OSError):
            with contextlib.suppress(FileNotFoundError, IsADirectoryError):
                os.remove(dst)  # a stale or wrong copy of ours: a file that did not verify is never staged
            raise
        sd = os.stat(dst)
        # The copy's time is the source's (copy_verified set it before the read-back hash); a later write would
        # have moved it, and then plan is not told to trust the line.
        self._record(rel, st, sha, sd if sd.st_mtime_ns == st.st_mtime_ns else None)
        return sha, False


def stage_files(files, raw, batch_dir, workers=1, tick=None):
    """Stage [(path, rel)] into raw/. Returns (shas {rel: sha256}, failed {rel: reason}, skipped count).
    failed is also written to <batch>/stage-failed.json (removed when nothing failed)."""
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
    fp = os.path.join(batch_dir, FAILED)
    if failed:
        tmp = fp + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            json.dump(dict(sorted(failed.items())), f, indent=1, ensure_ascii=False)
        os.replace(tmp, fp)
    else:
        try:
            os.remove(fp)
        except FileNotFoundError:
            pass
    return shas, failed, skipped
