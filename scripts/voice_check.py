"""Check transcription on real audio: English, Hindi and Hinglish phrases with names in them.

    python scripts/voice_check.py --list          # show the phrases, make the audio, call nothing
    python scripts/voice_check.py                 # transcribe them with OpenAI (costs about $0.002)
    python scripts/voice_check.py my-recording.m4a another.wav   # your own recordings

The phrases are spoken by macOS's Indian voices (`say -v Rishi` / `-v Lekha`), which is a weak
stand-in for a real person: record yourself too. It uses saarthi.voice.transcribe, the same call
the app and the phone make, and prints each transcript, the languages detected, what the API
reported as usage, and the estimated cost, plus the cost per minute over all of them.
Needs OPENAI_API_KEY (in your shell or .env).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

# (voice, text to speak, names that must come out intact)
PHRASES = [
    ("Rishi", "Open WhatsApp and send Rahul the file report dot pdf", ["Rahul", "WhatsApp", "report.pdf"]),
    ("Rishi", "Rahul ko report dot pdf WhatsApp pe bhej do", ["Rahul", "WhatsApp", "report.pdf"]),
    ("Rishi", "Mummy ko call karo FaceTime pe", ["Mummy", "FaceTime"]),
    ("Rishi", "Spotify pe Arijit Singh ke gaane chalao", ["Spotify", "Arijit Singh"]),
    ("Rishi", "Notes mein ek note banao Groceries naam ka", ["Notes", "Groceries"]),
    ("Lekha", "प्रिया को ईमेल भेजो कि मीटिंग कल है", ["Priya"]),
    ("Lekha", "वॉल्यूम तीस कर दो", []),
    ("Rishi", "haan", []),
    ("Rishi", "ruko", []),
]


def make_audio(folder: Path) -> list[tuple[Path, str, list[str]]]:
    out = []
    for i, (voice, text, names) in enumerate(PHRASES, 1):
        aiff = folder / f"p{i}.aiff"
        wav = folder / f"p{i}.wav"
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
        # 16 kHz mono 16-bit WAV: what the Mac app records
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
        out.append((wav, text, names))
    return out


def wav_seconds(p: Path) -> float | None:
    try:
        with wave.open(str(p)) as w:
            return w.getnframes() / w.getframerate()
    except (wave.Error, EOFError):
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path, help="your own recordings (default: the built-in phrases)")
    ap.add_argument("--list", action="store_true", help="make the audio and show it, but call no API")
    ap.add_argument("--words", default="Rahul, report.pdf, Mummy, Priya, Arijit Singh",
                    help="names to keep exact (sent as keywords), comma-separated")
    args = ap.parse_args()

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from saarthi.cli import load_env
    from saarthi.voice import model, transcribe
    load_env()

    tmp = Path(tempfile.mkdtemp(prefix="saarthi-voice-"))
    items = [(f, "", []) for f in args.files] if args.files else make_audio(tmp)
    words = [w.strip() for w in args.words.split(",") if w.strip()]
    total_secs = total_cost = 0.0
    for path, said, names in items:
        secs = wav_seconds(path)
        print(f"\n{path.name}  ({secs:.1f} s)" if secs else f"\n{path.name}")
        if said:
            print(f"  said:  {said}")
        if args.list:
            continue
        t = transcribe(path.read_bytes(), path.name, secs, keywords=words)
        missing = [n for n in names if n.lower() not in t.text.lower()]
        print(f"  heard: {t.text}")
        print(f"  languages {t.languages}, usage {t.usage}, est ${t.cost_usd}, {t.api_secs}s"
              + (f"  MISSING NAMES: {missing}" if missing else ""))
        total_secs += t.seconds or 0
        total_cost += t.cost_usd or 0
    if not args.list and total_secs:
        print(f"\n{model()}: {total_secs:.1f} s of audio, est ${total_cost:.5f} "
              f"= ${total_cost / total_secs * 60:.4f} per minute. Compare with the Usage page on "
              "platform.openai.com the next day for the billed figure.")
    print(f"\nAudio files: {tmp}")


if __name__ == "__main__":
    main()
