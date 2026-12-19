"""
Send drawing commands to overlay.py (auto-starts it). Every call is fire-and-forget and silently
does nothing if the overlay can't run, so the agent never fails because of it.
Disable with SAARTHI_OVERLAY=0 (AGENT_OVERLAY=0 also works). SAARTHI_SHOW_COMMANDS=0 hides only the
pill at the top that names each step (the app's "Debug mode" setting).

Also provides glide(): smooth, visible mouse movement with a trail.

Demo:  python -m saarthi.overlay_client
"""

from __future__ import annotations

import json
import math
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

PORT = 47821
ENABLED = os.environ.get("SAARTHI_OVERLAY", os.environ.get("AGENT_OVERLAY", "1")) != "0"
SHOW_COMMANDS = os.environ.get("SAARTHI_SHOW_COMMANDS", "1") != "0"
_sock: socket.socket | None = None
_ready: bool | None = None


def _ping(sock: socket.socket, timeout: float = 0.15) -> bool:
    sock.settimeout(timeout)
    try:
        sock.sendto(b'{"t":"ping"}', ("127.0.0.1", PORT))
        return sock.recvfrom(16)[0] == b"pong"
    except OSError:
        return False


def _ensure() -> bool:
    global _sock, _ready
    if _ready is not None:
        return _ready
    _ready = False
    if not ENABLED or sys.platform != "darwin":
        return False
    _sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if not _ping(_sock):
        try:
            subprocess.Popen([sys.executable, str(Path(__file__).with_name("overlay.py"))],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return False
        for _ in range(20):
            if _ping(_sock):
                break
            time.sleep(0.1)
        else:
            return False
    _ready = True
    return True


def send(**msg) -> None:
    if _ensure() and _sock is not None:
        try:
            _sock.sendto(json.dumps(msg).encode(), ("127.0.0.1", PORT))
        except OSError:
            pass


def status(text: str, secs: float = 3) -> None:
    if SHOW_COMMANDS:
        send(t="status", text=text, secs=secs)


def click(x: float, y: float, color: str = "red") -> None:
    send(t="click", x=x, y=y, color=color)


def box(x: float, y: float, w: float, h: float, label: str = "", secs: float = 6, color: str = "orange") -> None:
    send(t="box", x=x, y=y, w=w, h=h, label=label, secs=secs, color=color)


def clear() -> None:
    send(t="clear")


def glide(x: float, y: float, min_secs: float = 0.18, max_secs: float = 0.6) -> None:
    """Move the mouse smoothly (ease in/out) so it's visible, recording a trail on the overlay."""
    import pyautogui
    cx, cy = pyautogui.position()
    dist = math.hypot(x - cx, y - cy)
    secs = 0 if dist < 2 else min(max_secs, max(min_secs, dist / 2500))
    if secs:
        send(t="track", secs=secs + 0.25)
        pyautogui.moveTo(x, y, duration=secs, tween=pyautogui.easeInOutQuad)
    else:
        pyautogui.moveTo(x, y)


if __name__ == "__main__":
    import pyautogui
    w, h = pyautogui.size()
    status("overlay demo: trail, click ripple, highlight box", 6)
    start = pyautogui.position()
    glide(w * 0.3, h * 0.4)
    click(w * 0.3, h * 0.4)
    time.sleep(0.3)
    glide(w * 0.6, h * 0.5)
    click(w * 0.6, h * 0.5)
    box(w * 0.55, h * 0.45, 220, 80, "highlighted thing", secs=4)
    time.sleep(0.3)
    glide(*start)
    time.sleep(4.5)
