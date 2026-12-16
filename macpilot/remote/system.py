"""Mac-side helpers for remote use: staying awake, Tailscale, push alerts and phone screenshots."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import urllib.request

TAILSCALE_PATHS = ["/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/usr/local/bin/tailscale",
                   "/opt/homebrew/bin/tailscale"]


# ---- staying awake --------------------------------------------------------- #

def keep_system_awake() -> subprocess.Popen | None:
    """While the server runs: no idle sleep (the display may still turn off).
    A closed lid still sleeps unless the Mac is on power with an external display."""
    try:
        return subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    except OSError:
        return None


@contextlib.contextmanager
def display_awake():
    """During a task: wake the display and keep it on, so clicks and screenshots work."""
    proc = None
    try:
        proc = subprocess.Popen(["caffeinate", "-d", "-i", "-u", "-t", "86400"])
    except OSError:
        pass
    try:
        yield
    finally:
        if proc:
            proc.terminate()


# ---- network ------------------------------------------------------------- #

def lan_ip() -> str | None:
    """This Mac's address on the local network (the interface used to reach the internet).
    Connecting a UDP socket sends no packets; it only picks the route."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET address: never actually contacted
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith("127.") else ip


# ---- Tailscale ------------------------------------------------------------- #

def tailscale_bin() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    return next((p for p in TAILSCALE_PATHS if os.path.exists(p)), None)


def tailscale_hostname(ts: str) -> str | None:
    """This Mac's MagicDNS name, e.g. 'my-mac.tail1234.ts.net'."""
    try:
        out = subprocess.run([ts, "status", "--json"], capture_output=True, text=True, timeout=10).stdout
        return (json.loads(out).get("Self", {}).get("DNSName") or "").rstrip(".") or None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def tailscale_serve(ts: str, port: int) -> tuple[bool, str]:
    """Publish 127.0.0.1:port on this Mac's tailnet name over HTTPS (tailnet only, not the internet)."""
    p = subprocess.run([ts, "serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"],
                       capture_output=True, text=True, timeout=30)
    return p.returncode == 0, (p.stdout + p.stderr).strip()


def tailscale_unserve(ts: str) -> None:
    subprocess.run([ts, "serve", "--https=443", "off"], capture_output=True, text=True, timeout=15)


# ---- push alerts (optional) -------------------------------------------------- #

def make_notifier(url: str | None, click_url: str | None, details: bool):
    """Push alerts through ntfy (https://ntfy.sh or your own server): set MACPILOT_NTFY_URL to
    https://ntfy.sh/<long-random-topic> and subscribe to that topic in the ntfy phone app.
    Only a generic title is sent unless details=True, since a public ntfy server can read it."""
    if not url:
        return None

    def notify(title: str, body: str) -> None:
        msg = body if details else "Open macpilot."
        req = urllib.request.Request(url, data=msg.encode(), method="POST",
                                     headers={"Title": title, "Priority": "high", "Tags": "computer"})
        if click_url:
            req.add_header("Click", click_url)
        try:
            urllib.request.urlopen(req, timeout=5).close()
        except OSError:
            pass  # alerts are best-effort; the page still shows everything
    return notify


# ---- screenshots for the phone --------------------------------------------- #

def screenshot_jpeg(long_edge: int = 1100, quality: int = 60) -> bytes:
    """A small JPEG of the main display. Needs Screen Recording permission, otherwise
    macOS returns only the wallpaper."""
    import mss
    from PIL import Image
    with mss.mss() as sct:
        raw = sct.grab(sct.monitors[1])
    img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    img.thumbnail((long_edge, long_edge))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def print_qr(url: str) -> None:
    """Show the pairing link as a QR code in the terminal when the `qrcode` package is installed."""
    try:
        import qrcode
    except ImportError:
        return
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.print_ascii(invert=True)
