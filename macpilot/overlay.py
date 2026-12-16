"""
Visual overlay for the agents: a transparent, click-through window over the main display that draws
  - the mouse trail while the agent moves the cursor (fades out)
  - a ripple where it clicks
  - highlight boxes with labels (annotations)
  - a status pill at the top showing the current action

It is excluded from screen capture (sharingType = none) so the model's screenshots stay clean.
MACPILOT_OVERLAY_RECORDABLE=1 (the app's recording mode) leaves it capturable, for screen recordings.
Started automatically by overlay_client.py; listens on UDP 127.0.0.1:47821 for JSON messages.
Quits after 10 idle minutes. Run by hand to try it:  python -m macpilot.overlay   then   python -m macpilot.overlay_client
"""

from __future__ import annotations

import json
import math
import os
import socket
import threading
import time
from collections import deque

from AppKit import (
    NSApplication,
    NSBackingStoreBuffered,
    NSBezierPath,
    NSColor,
    NSEvent,
    NSFont,
    NSFontAttributeName,
    NSForegroundColorAttributeName,
    NSScreen,
    NSScreenSaverWindowLevel,
    NSTimer,
    NSView,
    NSWindow,
)
from Foundation import NSMakePoint, NSMakeRect, NSString

PORT = 47821
IDLE_QUIT_SECS = 600
TRAIL_SECS = 1.6
RIPPLE_SECS = 0.7

inbox: deque = deque()
state = {
    "trail": [],          # (x, y, t)
    "track_until": 0.0,   # record the real cursor until this time
    "ripples": [],        # (x, y, t0, color)
    "boxes": [],          # dict(x, y, w, h, label, until, color)
    "status": ("", 0.0),  # (text, until)
    "last_msg": time.time(),
}

COLORS = {
    "blue": (0.15, 0.55, 1.0), "red": (1.0, 0.25, 0.3), "orange": (1.0, 0.6, 0.1),
    "green": (0.2, 0.85, 0.4), "purple": (0.7, 0.4, 1.0), "yellow": (1.0, 0.85, 0.1),
}


def rgba(name: str, a: float):
    r, g, b = COLORS.get(name, COLORS["orange"])
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(r, g, b, max(0.0, min(1.0, a)))


def listen() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", PORT))
    while True:
        data, addr = sock.recvfrom(65536)
        try:
            msg = json.loads(data.decode())
        except ValueError:
            continue
        if msg.get("t") == "ping":
            sock.sendto(b"pong", addr)
            continue
        inbox.append(msg)


class OverlayView(NSView):
    def isFlipped(self):  # top-left origin, same as pyautogui
        return True

    def screenHeight(self):
        return self.frame().size.height

    def tick_(self, _timer):
        now = time.time()
        while inbox:
            self.handle_(inbox.popleft())
            state["last_msg"] = now
        if now < state["track_until"]:
            p = NSEvent.mouseLocation()
            pt = (p.x, self.screenHeight() - p.y)
            if not state["trail"] or state["trail"][-1][:2] != pt:
                state["trail"].append((pt[0], pt[1], now))
        state["trail"] = [p for p in state["trail"] if now - p[2] < TRAIL_SECS]
        state["ripples"] = [r for r in state["ripples"] if now - r[2] < RIPPLE_SECS]
        state["boxes"] = [b for b in state["boxes"] if b["until"] > now]
        self.setNeedsDisplay_(True)
        idle = not (state["trail"] or state["ripples"] or state["boxes"] or state["status"][1] > now)
        if idle and now - state["last_msg"] > IDLE_QUIT_SECS:
            NSApplication.sharedApplication().terminate_(None)

    def handle_(self, m: dict) -> None:
        t, now = m.get("t"), time.time()
        if t == "track":
            state["track_until"] = max(state["track_until"], now + float(m.get("secs", 0.6)))
        elif t == "click":
            state["ripples"].append((float(m["x"]), float(m["y"]), now, m.get("color", "red")))
        elif t == "box":
            state["boxes"].append(dict(x=float(m["x"]), y=float(m["y"]), w=float(m["w"]), h=float(m["h"]),
                                       label=str(m.get("label", "")), color=m.get("color", "orange"),
                                       until=now + float(m.get("secs", 6))))
        elif t == "status":
            state["status"] = (str(m.get("text", ""))[:120], now + float(m.get("secs", 3)))
        elif t == "clear":
            state.update(trail=[], ripples=[], boxes=[], status=("", 0.0))
        elif t == "quit":
            NSApplication.sharedApplication().terminate_(None)

    def drawText_at_color_size_(self, text, pt, color, size):
        attrs = {NSFontAttributeName: NSFont.boldSystemFontOfSize_(size), NSForegroundColorAttributeName: color}
        NSString.stringWithString_(text).drawAtPoint_withAttributes_(pt, attrs)

    def textWidth_size_(self, text, size):
        attrs = {NSFontAttributeName: NSFont.boldSystemFontOfSize_(size)}
        return NSString.stringWithString_(text).sizeWithAttributes_(attrs).width

    def drawRect_(self, _rect):
        now = time.time()

        # trail: fading segments
        pts = state["trail"]
        for (x0, y0, _), (x1, y1, t1) in zip(pts, pts[1:], strict=False):
            a = 1 - (now - t1) / TRAIL_SECS
            rgba("blue", 0.85 * a).setStroke()
            path = NSBezierPath.bezierPath()
            path.setLineWidth_(4)
            path.setLineCapStyle_(1)
            path.moveToPoint_(NSMakePoint(x0, y0))
            path.lineToPoint_(NSMakePoint(x1, y1))
            path.stroke()
        if now < state["track_until"] and pts:  # halo around the agent-driven cursor
            x, y, _ = pts[-1]
            rgba("blue", 0.35).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 14, y - 14, 28, 28)).fill()

        # click ripples
        for x, y, t0, color in state["ripples"]:
            k = (now - t0) / RIPPLE_SECS
            r = 8 + 34 * k
            rgba(color, 1 - k).setStroke()
            ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - r, y - r, 2 * r, 2 * r))
            ring.setLineWidth_(3)
            ring.stroke()
            rgba(color, 0.9 * (1 - k)).setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 5, y - 5, 10, 10)).fill()

        # highlight boxes + labels
        for b in state["boxes"]:
            fade = min(1.0, (b["until"] - now) / 0.4)
            pulse = 0.5 + 0.5 * math.sin(now * 5)
            rect = NSMakeRect(b["x"] - 4, b["y"] - 4, b["w"] + 8, b["h"] + 8)
            rgba(b["color"], 0.12 * fade).setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 8, 8).fill()
            rgba(b["color"], (0.7 + 0.3 * pulse) * fade).setStroke()
            border = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 8, 8)
            border.setLineWidth_(4)
            border.stroke()
            if b["label"]:
                w = self.textWidth_size_(b["label"], 14) + 16
                ly = b["y"] - 34 if b["y"] > 40 else b["y"] + b["h"] + 10
                pill = NSMakeRect(b["x"] - 4, ly, w, 26)
                rgba(b["color"], 0.95 * fade).setFill()
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(pill, 6, 6).fill()
                self.drawText_at_color_size_(b["label"], NSMakePoint(b["x"] + 4, ly + 4),
                                             NSColor.colorWithCalibratedWhite_alpha_(0.05, fade), 14)

        # status pill, top centre (below the menu bar)
        text, until = state["status"]
        if text and until > now:
            fade = min(1.0, (until - now) / 0.4)
            w = self.textWidth_size_(text, 13) + 28
            x = (self.frame().size.width - w) / 2
            pill = NSMakeRect(x, 34, w, 28)
            NSColor.colorWithCalibratedWhite_alpha_(0.08, 0.82 * fade).setFill()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(pill, 14, 14).fill()
            self.drawText_at_color_size_(text, NSMakePoint(x + 14, 39),
                                         NSColor.colorWithCalibratedWhite_alpha_(1.0, fade), 13)


def main() -> None:
    threading.Thread(target=listen, daemon=True).start()
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # accessory: no Dock icon, never steals focus

    frame = NSScreen.screens()[0].frame()  # primary display (pyautogui's coordinate space)
    win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(frame, 0, NSBackingStoreBuffered, False)
    win.setOpaque_(False)
    win.setBackgroundColor_(NSColor.clearColor())
    win.setIgnoresMouseEvents_(True)
    win.setHasShadow_(False)
    win.setLevel_(NSScreenSaverWindowLevel)
    win.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 8))  # all spaces, stationary, fullscreen aux
    if os.environ.get("MACPILOT_OVERLAY_RECORDABLE") != "1":  # recording mode: let screen recordings see it
        win.setSharingType_(0)  # NSWindowSharingNone: keep it out of screenshots
    view = OverlayView.alloc().initWithFrame_(NSMakeRect(0, 0, frame.size.width, frame.size.height))
    win.setContentView_(view)
    win.orderFrontRegardless()

    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(1 / 60, view, "tick:", None, True)
    app.run()


if __name__ == "__main__":
    main()
