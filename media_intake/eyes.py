#!/usr/bin/env python3
"""Eyes open, for best-shot: a heuristic from the YuNet face detector `media-intake people` already uses.

No new model and no download: YuNet (face_detection_yunet_2023mar.onnx, fetched and sha256-pinned by
`bash setup.sh --recognition`, media_intake/pins.json) gives each face a box and five landmarks, the first two
being the eye centres. When the model is missing, its checksum is wrong, or cv2 / numpy are not importable,
scorer() returns None and best-shot ranks as before (sharpness and exposure only).

Signal (per face): the grey-level standard deviation of a small patch around each eye landmark (half the
distance between the eyes wide, a quarter of it high), divided by the standard deviation of the whole face box.
An open eye puts dark iris and pupil next to white sclera, so its patch has more contrast than the face around
it; a closed lid is mostly skin, so the ratio drops. The two eyes are averaged; a frame's value is its LOWEST
face (one person blinking spoils a group shot). Dividing by the face's own contrast keeps a dim or soft frame
comparable with a bright, sharp one of the same scene.

Limits (it is a heuristic, not a blink classifier): glasses with glare, heavy shadow over the eyes, squinting
or laughing, eyes looking down, profile faces, very small faces (under MIN_FACE_PX) and heavy eye make-up can
all move the ratio the wrong way. It only compares frames of one set with each other; the absolute value means
nothing. best-shot uses it only when every scored frame of a set has a face (best_shot.py).

The photo is read in memory (recog.load_rgb, EXIF-rotated, at most MAX_SIDE px); nothing is written or kept.
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MAX_SIDE = 1600         # read size; YuNet then runs at people.SCALES
PATCH_W, PATCH_H = 0.5, 0.25   # eye patch size as a share of the distance between the two eyes
MIN_EYE_DIST = 6.0      # px in the read image: closer landmarks give a patch too small to mean anything
EPS = 1e-6


def eye_patch_std(grey, x, y, d):
    """Standard deviation of the grey patch centred on (x, y), PATCH_W*d wide and PATCH_H*d high, clipped to the
    image; None when the patch is empty."""
    H, W = grey.shape[:2]
    hw, hh = max(1, round(PATCH_W * d / 2)), max(1, round(PATCH_H * d / 2))
    x0, x1 = max(0, round(x) - hw), min(W, round(x) + hw + 1)
    y0, y1 = max(0, round(y) - hh), min(H, round(y) + hh + 1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return float(grey[y0:y1, x0:x1].std())


def face_openness(grey, box, landmarks):
    """Eye-openness of one face: mean of both eye patches' std over the face box's std. landmarks: the YuNet
    row's 10 values (right eye x, y, left eye x, y, nose, mouth corners); only the first four are used. None when
    the eyes are too close together or a patch falls outside the image."""
    rx, ry, lx, ly = (float(v) for v in landmarks[:4])
    d = ((rx - lx) ** 2 + (ry - ly) ** 2) ** 0.5
    if d < MIN_EYE_DIST:
        return None
    H, W = grey.shape[:2]
    x, y, w, h = box
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x + w) + 1), min(H, int(y + h) + 1)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    face = float(grey[y0:y1, x0:x1].std())
    eyes = [eye_patch_std(grey, rx, ry, d), eye_patch_std(grey, lx, ly, d)]
    if None in eyes:
        return None
    return (sum(eyes) / 2.0) / (face + EPS)


def frame_openness(grey, faces):
    """The lowest face_openness of a frame's faces [(box, score, landmarks)], or None when no face gives one."""
    vals = [v for v in (face_openness(grey, f[0], f[2]) for f in faces) if v is not None]
    return min(vals) if vals else None


def grey_of(rgb):
    import numpy as np
    a = np.asarray(rgb, dtype=np.float32)
    return a[:, :, 0] * 0.299 + a[:, :, 1] * 0.587 + a[:, :, 2] * 0.114


class LandmarkDetector:
    """YuNet through cv2.FaceDetectorYN, at people.SCALES and score threshold, merged across scales by people.nms.
    detect(rgb) -> [(box, score, landmarks)] in the input image's pixels."""

    def __init__(self, cv2, yunet):
        import people
        self.cv2, self.people = cv2, people
        self.det = cv2.FaceDetectorYN.create(yunet, "", (320, 320), people.SCORE_MIN, people.NMS_IOU, 5000,
                                             cv2.dnn.DNN_BACKEND_OPENCV, cv2.dnn.DNN_TARGET_CPU)

    def detect(self, rgb):
        import numpy as np
        cv2, people = self.cv2, self.people
        H, W = rgb.shape[:2]
        bgr = np.ascontiguousarray(rgb[:, :, ::-1])
        found = []
        for side in people.SCALES:
            s = min(1.0, side / max(H, W))
            img = bgr if s == 1.0 else cv2.resize(bgr, (max(1, round(W * s)), max(1, round(H * s))),
                                                  interpolation=cv2.INTER_AREA)
            self.det.setInputSize((img.shape[1], img.shape[0]))
            _, det = self.det.detect(img)
            for row in (det if det is not None else []):
                x, y, w, h = (float(v) for v in row[:4])
                score = float(row[14])  # row: x, y, w, h, 5 landmarks (x, y), score
                if score < people.SCORE_MIN or min(w, h) < people.MIN_FACE_PX:
                    continue
                found.append(((x / s, y / s, w / s, h / s), score, [float(v) / s for v in row[4:14]]))
            if s == 1.0:
                break
        return people.nms(found)


def make_scorer(detector, load=None):
    """path -> frame_openness, or None (unreadable, or no face). load: path -> rgb array or None."""
    if load is None:
        import recog
        load = lambda p: recog.load_rgb(p, MAX_SIDE)  # noqa: E731

    def score(path):
        try:
            rgb = load(path)
            if rgb is None:
                return None
            return frame_openness(grey_of(rgb), detector.detect(rgb))
        except Exception:  # noqa: BLE001  a frame that fails is just not weighed
            return None
    return score


def scorer(state=None):
    """make_scorer() over YuNet, or None when it can't run here: cv2 or numpy missing, or the model not installed
    or failing its pinned sha256 (`bash setup.sh --recognition`). Never downloads anything."""
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        import label
        import people
    except Exception:  # noqa: BLE001  the recognition extras are optional
        return None
    what, path, want = people.model_files(state)[0]
    try:
        if not os.path.isfile(path) or label._sha(path) != want:
            return None
        return make_scorer(LandmarkDetector(cv2, path))
    except Exception:  # noqa: BLE001  a model OpenCV can't load: rank as before
        return None
