"""One look at the screen from inside the planner, instead of handing the whole task to screenshots.

`look` takes one screenshot of an app's front window (downscaled like the screen route's) and
gives it to the planner's model as an image; `click_at` clicks a point in that image. Then the
planner goes back to get_ui / read_text / type_text. A task gets at most MAX_LOOKS looks.
"""

from __future__ import annotations

from dataclasses import dataclass

from saarthi import overlay_client as fx
from saarthi.screen import MEDIA_TYPE, fit, img_b64, shot_to_points

MAX_LOOKS = 3
NO_LOOKS_LEFT = (f"No looks left: this task already used {MAX_LOOKS}. Go on with get_ui, read_text and type_text, "
                 "or hand over with use_screen if the task can't be done without seeing it.")
NO_LOOK_YET = "click_at needs a look first: its x and y are pixels of the latest look's screenshot."


@dataclass
class Shot:
    b64: str                                   # JPEG, base64
    size: tuple[int, int]                      # the image the model sees
    region: tuple[float, float, float, float]  # what it shows, in global screen points
    app: str

    def to_points(self, x: float, y: float) -> tuple[float, float]:
        return shot_to_points([x, y], self.size, self.region)


class Looker:
    """Takes the screenshots and does the clicks. Tests swap it for a fake."""

    def __init__(self, long_edge: int = 1280):
        self.long_edge = long_edge
        self.last: Shot | None = None

    def capture(self, region: tuple[float, float, float, float]):
        """The region (points) as a PIL image, from whichever display it is on."""
        import mss
        from PIL import Image
        x, y, w, h = region
        with mss.mss() as sct:
            raw = sct.grab({"left": int(round(x)), "top": int(round(y)),
                            "width": max(1, int(round(w))), "height": max(1, int(round(h)))})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    def take(self, ax, app: str | None) -> Shot:
        from PIL import Image
        name, region = ax.window_rect(app)
        size = fit(region[2], region[3], self.long_edge)
        img = self.capture(region).resize(size, Image.LANCZOS)  # Retina pixels -> the size the model sees
        self.last = Shot(img_b64(img), size, region, name)
        return self.last

    def click(self, x: float, y: float) -> tuple[float, float]:
        """Click a point of the latest look; returns the screen point clicked."""
        import pyautogui
        if self.last is None:
            raise ValueError(NO_LOOK_YET)
        px, py = self.last.to_points(x, y)
        fx.glide(px, py)
        pyautogui.click()
        fx.click(px, py)
        return px, py


def look_output(shot: Shot, question: str, looks_left: int) -> list:
    """The function_call_output for a look: a line of text and the image (Responses API input_image)."""
    w, h = shot.size
    text = (f"Screenshot of {shot.app}'s front window, {w}x{h} pixels. You asked: {question}\n"
            f"To click something in it, call click_at with x, y in these pixels. Then go back to get_ui / "
            f"read_text / type_text. Looks left for this task: {looks_left}.")
    return [{"type": "input_text", "text": text},
            {"type": "input_image", "image_url": f"data:{MEDIA_TYPE};base64,{shot.b64}"}]
