"""Screen capture and coordinate mapping between screenshots and the real screen."""

from __future__ import annotations

import base64
import io
import math
import time

from PIL import Image, ImageChops, ImageStat

MEDIA_TYPE = "image/jpeg"


def img_b64(img: Image.Image) -> str:
    """JPEG: ~10x faster to encode and ~half the upload of PNG; text stays legible."""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode()


def shot_to_points(xy, shot_size: tuple[int, int], region: tuple[float, float, float, float]) -> tuple[float, float]:
    """A point in a screenshot the model saw -> global screen points (what pyautogui clicks).

    shot_size: the image the model saw (after downscaling). region: what it shows, in points
    (x, y, w, h); x and y can be negative on a display left of or above the main one. The
    capture's pixel density (2x on Retina) doesn't matter: the image was resized from it."""
    sw, sh = shot_size
    x = min(max(xy[0], 0), sw - 1)
    y = min(max(xy[1], 0), sh - 1)
    rx, ry, rw, rh = region
    return rx + x * rw / sw, ry + y * rh / sh


def fit(w: float, h: float, long_edge: int) -> tuple[int, int]:
    """(w, h) scaled down so the long edge is at most long_edge (never scaled up)."""
    scale = min(1.0, long_edge / max(w, h))
    return max(1, round(w * scale)), max(1, round(h * scale))


MAX_SCROLL_SCREENS = 3   # one scroll action moves at most this many screens
LONG_TEXT = 20           # typing at least this many chars is checked against the focused field first
ALREADY_TYPED = "Not typed again: the focused field already holds this text."


def clamp_scroll(amount: float, screen: float) -> float:
    """A scroll of at most MAX_SCROLL_SCREENS screens either way (the model once asked for -29756 px)."""
    limit = MAX_SCROLL_SCREENS * screen
    return max(-limit, min(limit, amount))


def _squash(s: str) -> str:
    return " ".join((s or "").split())


def already_typed(text: str, value: str | None, selected: str = "") -> bool:
    """True when a long text is already in the focused field, so typing it would double it.
    Never with a selection: then typing replaces it, which is what the model meant."""
    if value is None or selected or len(text.strip()) < LONG_TEXT:
        return False
    return _squash(text) in _squash(value)


def skip_retype(text: str) -> bool:
    """Ask the accessibility tree whether `text` is already there. False when it can't tell."""
    try:
        from saarthi.accessibility import AX
        value, selected = AX().focused_text()
    except Exception:
        return False
    return already_typed(text, value, selected)


class Screen:
    """Maps between the screenshot the model sees and pyautogui's logical points.

    On a Retina Mac, mss captures physical pixels (e.g. 3024x1964) while pyautogui
    works in logical points (1512x982). The model sees a resized image (e.g. 1280x831),
    and every coordinate it returns is in that image's space.
    """

    def __init__(self, target_long_edge: int):
        import mss
        import pyautogui
        self.logical_w, self.logical_h = pyautogui.size()
        self.shot_w, self.shot_h = fit(self.logical_w, self.logical_h, target_long_edge)
        # Claude computer toolset limits: 2576 px long edge, 4784 visual tokens (28 px tiles)
        tokens = math.ceil(self.shot_w / 28) * math.ceil(self.shot_h / 28)
        if max(self.shot_w, self.shot_h) > 2576 or tokens > 4784:
            raise ValueError(f"Screenshot {self.shot_w}x{self.shot_h} exceeds image limits; lower --width")
        self.sct = mss.mss()

    def _raw(self) -> Image.Image:
        raw = self.sct.grab(self.sct.monitors[1])  # main display only
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def grab(self) -> Image.Image:
        return self._raw().resize((self.shot_w, self.shot_h), Image.LANCZOS)

    def grab_settled(self, max_wait: float) -> Image.Image:
        """Screenshot as soon as the screen stops changing (two near-identical frames),
        or after max_wait seconds for pages that keep moving."""
        deadline = time.time() + max_wait
        time.sleep(0.08)
        img = self.grab()
        prev = img.convert("L").resize((96, 62))
        while time.time() < deadline:
            time.sleep(0.08)
            img = self.grab()
            small = img.convert("L").resize((96, 62))
            if ImageStat.Stat(ImageChops.difference(small, prev)).mean[0] < 0.6:
                break
            prev = small
        return img

    def grab_region(self, region: list[int]) -> Image.Image:
        """Zoom: crop a region (screenshot coords) from a full-resolution capture."""
        img = self._raw()
        fx, fy = img.width / self.shot_w, img.height / self.shot_h
        x0, y0, x1, y1 = region
        crop = img.crop((int(x0 * fx), int(y0 * fy), int(x1 * fx), int(y1 * fy)))
        f = min(self.shot_w / crop.width, self.shot_h / crop.height)
        return crop.resize((max(1, round(crop.width * f)), max(1, round(crop.height * f))), Image.LANCZOS)

    def to_logical(self, xy: list[int]) -> tuple[float, float]:
        return shot_to_points(xy, (self.shot_w, self.shot_h), (0, 0, self.logical_w, self.logical_h))

    def to_shot(self, x: float, y: float) -> tuple[int, int]:
        return round(x * self.shot_w / self.logical_w), round(y * self.shot_h / self.logical_h)
