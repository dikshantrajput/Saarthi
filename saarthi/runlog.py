"""Per-run logs: runs/<timestamp>/ with screenshots, actions.jsonl and summary.json,
plus one line per run in runs/results.jsonl (read by `saarthi-report`)."""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw


def describe(name: str, inp: dict) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in inp.items() if v is not None)
    return f"{name}({args})"


def record(runs_dir: Path, summary: dict, run_name: str | None = None) -> None:
    runs_dir.mkdir(parents=True, exist_ok=True)
    with (runs_dir / "results.jsonl").open("a") as f:
        f.write(json.dumps({"run": run_name or datetime.now().strftime("%Y%m%d-%H%M%S"), **summary}) + "\n")


class RunLog:
    def __init__(self, runs_dir: Path, task: str, model: str):
        self.root = runs_dir
        self.dir = runs_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._actions = (self.dir / "actions.jsonl").open("a")
        self._img: Image.Image | None = None
        self._img_idx = 0
        self._shots = 0
        self._marks: list[str] = []      # what was done on the current screenshot, for its caption
        self._sent = 0                   # the last screenshot handed to on_frame
        # on_frame(jpeg bytes, n, caption): each finished screenshot with its marks drawn on it, e.g.
        # to the phone (session.RemoteIO.frame). Set by the pipeline; None = only saved to disk.
        self.on_frame = None
        (self.dir / "task.txt").write_text(f"{model}\n{task}\n")

    def action(self, **rec) -> None:
        self._actions.write(json.dumps(rec, default=str) + "\n")
        self._actions.flush()

    # ---- screenshots with click markers (screen route) ------------------ #

    def screenshot(self, b64_jpeg: str) -> None:
        """Remember the latest screenshot so the next clicks can be drawn on it."""
        self.flush_markers()
        self._img = Image.open(io.BytesIO(base64.b64decode(b64_jpeg))).convert("RGB")
        self._shots += 1
        self._img_idx = self._shots

    def mark(self, name: str, inp: dict) -> None:
        if self._img is None:
            return
        self._marks.append(name.replace("_", " "))
        d = ImageDraw.Draw(self._img)
        for x, y in [inp[k] for k in ("start_coordinate", "coordinate") if k in inp]:
            d.ellipse((x - 9, y - 9, x + 9, y + 9), outline="red", width=3)
            d.line((x - 14, y, x + 14, y), fill="red", width=1)
            d.line((x, y - 14, x, y + 14), fill="red", width=1)
            d.text((x + 12, y + 8), name, fill="red")
        if "region" in inp:
            d.rectangle(inp["region"], outline="blue", width=3)

    def flush_markers(self) -> None:
        if self._img is not None:
            self._img.save(self.dir / f"step_{self._img_idx:03d}.png")
            if self.on_frame is not None and self._sent != self._img_idx:
                self._sent = self._img_idx
                buf = io.BytesIO()
                self._img.save(buf, format="JPEG", quality=70)
                caption = ", ".join(dict.fromkeys(self._marks)) or "looked"
                try:
                    self.on_frame(buf.getvalue(), self._img_idx, caption)
                except Exception:
                    pass  # a phone that went away never breaks the run
            self._marks = []

    @property
    def screenshots(self) -> int:
        """How many screenshots this run took (only the screen route takes any)."""
        return self._shots

    def finish(self, summary: dict) -> None:
        self.flush_markers()
        (self.dir / "summary.json").write_text(json.dumps(summary, indent=2))
        record(self.root, summary, self.dir.name)
        self.close()

    def close(self) -> None:
        self._actions.close()
