#!/usr/bin/env python3
"""The gallery's picture of a RAW photo (DNG, GoPro GPR): the preview JPEG the file already embeds.

A browser can't show a RAW file, and Pillow and ffmpeg read little of one. Cameras and phones embed a
full-size or large JPEG rendering in the file (exiftool's PreviewImage, JpgFromRaw or OtherImage). This
module asks exiftool for those (an argv list, never a shell string), keeps the largest valid JPEG, turns it
upright by the RAW's own Orientation, scales it to at most PREVIEW_PX and caches it as
intake.gallery_raw_preview_path(sha): ~/.cache/media-intake/thumbs/<sha256>-raw.jpg (folder 0700, file
0600, no metadata carried over). The gallery's thumbnail and large-view preview are made from that file.

The raw sensor data is never decoded and the original is only read. Keyed by content, so trash, forget,
erase (intake.gallery_thumb_forget), verify-gone and prune-cache cover it like any thumbnail. No exiftool,
or no embedded JPEG: preview() returns None and the gallery keeps what it showed before.
"""
import base64, io, json, os, re, shutil, subprocess, sys, threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import intake  # noqa: E402  (IMG, THUMBS, gallery_raw_preview_path)

RAW_EXT = {".dng", ".gpr"} & intake.IMG  # the RAW kinds intake accepts
TAGS = ("PreviewImage", "JpgFromRaw", "OtherImage")  # embedded renderings, any of which may be the largest
PREVIEW_PX = 1600
TIMEOUT = 60


def is_raw(path):
    return os.path.splitext(path)[1].lower() in RAW_EXT


def embedded_jpegs(path):
    """The JPEGs exiftool finds embedded in path, and its EXIF orientation: ([bytes, ...], orientation).
    ([], 1) when exiftool is missing, fails or finds none."""
    if not shutil.which("exiftool"):
        return [], 1
    # An absolute path never starts with "-", so exiftool can't read it as an option.
    argv = ["exiftool", "-j", "-b", "-Orientation#", *(f"-{t}" for t in TAGS), os.path.abspath(path)]
    try:
        r = subprocess.run(argv, capture_output=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
        rows = json.loads(r.stdout or b"[]")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return [], 1
    row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    out = []
    for t in TAGS:
        v = row.get(t)
        if isinstance(v, str) and v.startswith("base64:"):
            try:
                data = base64.b64decode(v[7:], validate=True)
            except ValueError:
                continue
            if data[:2] == b"\xff\xd8":
                out.append(data)
    o = row.get("Orientation")
    return out, o if isinstance(o, int) and 1 <= o <= 8 else 1


def render(jpegs, orientation, px=PREVIEW_PX):
    """JPEG bytes of the largest decodable one, upright, at most px; None when none decodes."""
    from PIL import Image, ImageOps
    for data in sorted(jpegs, key=len, reverse=True):
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.format != "JPEG":
                    continue
                im.draft("RGB", (px * 2, px * 2))
                im = im.convert("RGB")
        except Exception:
            continue
        im.thumbnail((px, px), Image.LANCZOS)
        if orientation != 1:  # the RAW's orientation, not the preview's own (it rarely has one)
            im.getexif()[274] = orientation
            im = ImageOps.exif_transpose(im)
        b = io.BytesIO()
        im.save(b, "JPEG", quality=85)
        return b.getvalue()
    return None


_lock = threading.Lock()


def preview(path, sha):
    """Path of the cached preview of RAW file path (content sha), made on first use; None when path is not a
    RAW kind, sha isn't a sha256, or no embedded JPEG could be had (no exiftool: the caller keeps its fallback)."""
    if not is_raw(path) or not re.fullmatch(r"[0-9a-f]{64}", sha or ""):
        return None
    dst = intake.gallery_raw_preview_path(sha)
    if os.path.isfile(dst) and not os.path.islink(dst):
        return dst
    jpegs, orientation = embedded_jpegs(path)
    data = render(jpegs, orientation) if jpegs else None
    if not data:
        return None
    with _lock:
        for d in (os.path.dirname(intake.THUMBS), intake.THUMBS):
            os.makedirs(d, mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        tmp = f"{dst}.{os.getpid()}.{threading.get_ident()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dst)
    return dst
