# Videos to record for the site

Every demo slot on the page shows an animated HTML mock-up until its video exists. To swap one in:

1. Put the files in `site/assets/video/` (names below).
2. In `site/assets/js/site.js`, set the slot in `VIDEOS`, e.g. `hero: "hero",`. That's the only code change.

Each slot loads:

| File | What it is |
|---|---|
| `NAME.webm`, `NAME.mp4` | the short muted loop (WebM first, MP4 for Safari) |
| `NAME.jpg` | poster frame, shown before it plays |
| `NAME.vtt` | captions for the loop (what's happening, plus any speech) |
| `NAME-full.mp4` | optional: the full version with sound, opened by "Watch with sound". Hero only, unless you add the slot to `HAS_FULL` in `site.js` |

The loop plays muted and inline on iPhone, only while it's on screen, and never by itself for people who
turn on Reduce Motion. They get the poster and can press play.

## Before any recording

**Never show real personal data.** Use only the invented names the site already uses:

| Who / what | Use |
|---|---|
| Email contacts | Rahul Verma, Priya Shah, Kabir, City Library, Bank alerts |
| Files | `Project-Report.pdf`, `GST-Invoice-Nov.pdf`, `Budget-2026.xlsx`, `Notes.txt`, `Slides.key` |
| Calendar | 10:00 Design review, 1:30 Lunch with Meera, 6:00 Badminton |
| Addresses | `@example.com` in anything on screen |

Setup, once:

- **A clean Mac user.** System Settings → Users & Groups → Add User ("Demo"). Plain wallpaper, nothing on the
  Desktop but the demo files, Dock trimmed to Finder, Chrome, Mail/Notes, System Settings. Install Saarthi
  there, grant its permissions, and add your API key.
- **A demo Gmail account** (a new Google account, not yours) signed in to Chrome in the Demo user. Send it
  4 emails from a second demo account, matching the site: City Library "Your renewal is due Friday",
  Priya Shah "Dinner on Friday?" ("Does 8 work?"), Kabir "Photos from the trip", Bank alerts "Statement
  ready". Rename the second account's display name to "Rahul Verma" so emails "to Rahul" go there and
  never to a real person. In Saarthi, say once: "remember that Rahul is" followed by that address.
- **Demo files** in Documents and Downloads with the names above (any content).
- **Turn on Recording mode** in Saarthi: Settings → General → Recording mode. Without it, screen recordings
  don't capture the trail, the click ripples, the highlight boxes or the live pill. That's the whole point
  of these videos. Turn it off again afterwards, because with it on, the model's screenshots can show them too.
- **Quiet everything:** Do Not Disturb on the Mac and the phone, notifications hidden, menu-bar clock
  showing a tidy time, battery and Wi-Fi icons as they are.
- **Phone:** pair it with the Demo user's Saarthi (Settings → Phone, scan the QR code), add the page to the
  Home Screen, set the phone to Light or Dark once and keep it for every take.
- **Speak replies:** Settings → Voice → Speak: *when it matters*. Talk while working: *Normal*.

## How to record

- **Mac:** QuickTime Player → File → New Screen Recording, or ⌘⇧5 → Record Selected Portion. Record at the
  display's native resolution, then crop. For sound (the hero film), choose the microphone in ⌘⇧5 →
  Options, and wear headphones so Saarthi's voice doesn't echo.
- **iPhone:** Control Center → Screen Recording (long-press it to turn the microphone on for the hero film).
  The file lands in Photos; AirDrop it to the Mac.
- **Phone and Mac together:** record both at once. Before each take, tap Run on the phone at the same time as
  you clap. That's your sync point for editing.
- Do several takes. The model's wording changes a little between runs; keep the one that reads best.
- **What must be visible** in every Mac shot: the trail as the pointer moves, a click ripple, the orange
  highlight box on what it's about to press, the status pill at the top, and the popover's **receipt line**
  at the end (route · time · model calls · screenshots).

## The clips

Each loop should be 6–20 s, cut so the last frame leads back into the first.

### 1. `hero`: the phone-to-Mac story (the most important one)

- **Goal:** in 10 seconds on a phone screen, someone sees a phone tell a Mac to do something real, and the Mac do it.
- **Loop, 15–20 s, phone and Mac side by side** (phone left, Mac right, like the mock-up):
  1. Phone: type `find the project report and email it to Rahul`, tap Run.
  2. Mac: the trail moves to `Project-Report.pdf`, then a new email to Rahul Verma is written with it attached.
  3. Phone: the ⚠ card "Send the email to Rahul with Project-Report.pdf attached?". Tap **Allow**.
  4. Mac: the email sends. Phone: the result card and receipt.
- **`hero-full.mp4`, 60–90 s with sound, the bus story:**
  1. Phone first, outdoors or on a bus (only your hands and the phone; no faces, no street signs, no number plates). Earbuds in.
  2. Tap **〰 Live** and say: "Saarthi, find the project report and email it to Rahul."
  3. Cut to the Mac at home doing it: trail, highlight, the email being written.
  4. Back to the phone: Saarthi says "this one needs a tap", the ⚠ card shows, you tap **Allow**.
  5. Mac: sent. Phone: Saarthi says it's done; the receipt is on screen.
  6. End card: the pony, "You say where. It drives.", the download link.
- **Captions:** what you say, what Saarthi says, and short notes for what happens ("Your Mac, at home").

### 2. `phone`: from your phone, anywhere (8–12 s)

Phone only. Four beats, about 3 s each: run `what's on my calendar today`; an approval ⚠ card and a tap on
Allow (use `delete old-notes.txt from my Desktop` with that file in place); turn on **Live** under Screen and
show the Mac's screen; the answer card with 🔈 reading it out (keep the sound in `phone-full.mp4` if you want one).

### 3. `ladder`: fast because it doesn't look (8–12 s)

Mac popover, close up. Run `volume 30`: it's done instantly and the receipt says `rules · … · no AI · no
screenshots`. Then `make a note called Groceries with milk and eggs`: the steps, then a receipt with
`planner` and `no screenshots`. Crop so the receipt line is readable on a phone.

### 4. `talk`: talk to it like a person (12–20 s, record with sound for a -full version)

Mac, live voice (⌥⇧Space). Show the floating pill changing state. Say: "read my first 3 unread emails". Let
it say a milestone and the first finding. Interrupt with "no wait". Then "reply to the second one saying
I'll call tomorrow". It says it needs a tap. End on "volume to 40", "a little more".

### 5. `charge`: you stay in charge (8–12 s)

Mac popover. Hold ⌥Space and say "turn on do not disturb": the "Heard you. Running in 3 s…" bar with
**Cancel** and **Run now** shows; press Cancel. Then a risky step (the delete test from `phone`) shows the ⚠
card; click **Allow**. Last, start a long task and press **Stop** (or ⌘.).

## Still images to capture on the Mac

The page uses real phone screenshots already (made with a headless browser against the real phone page; see
`site/README.md`). These need the real Mac app; save them as PNG at 2× and send them over, or put them in
`site/assets/img/shots/` with these names:

| File | What |
|---|---|
| `mac-popover-result.png` | the popover after "read my first 3 unread emails and tell me": result card, follow-up, receipt |
| `mac-popover-approval.png` | the popover with a ⚠ approval card ("Send the email to Rahul…?") |
| `mac-countdown.png` | the "Heard you. Running in 3 s…" bar with Cancel and Run now |
| `mac-strip.png` | the floating strip at the top right while a task runs, with Stop |
| `mac-live-pill.png` | the live pill (recording mode on) |
| `mac-setup.png` | the Set up Saarthi window with all lines green |
| `mac-settings-phone.png` | Settings → Phone with the pairing QR code (blur or cover the code itself) |
| `gatekeeper-dialog.png` | the "Saarthi can't be opened" dialog on a fresh download |
| `gatekeeper-open-anyway.png` | Privacy & Security with **Open Anyway** next to Saarthi |
| `menubar.png` | the menu bar with the pony and its coloured dot |

The install section shows HTML illustrations of the two Gatekeeper screens until the real ones exist.

## Compress

Aim for **2–4 MB per loop**, 1280 px wide (the page never shows them larger), no audio. Run from `site/assets/video/`.

```bash
# Trim and crop first if needed: -ss start -to end, crop=w:h:x:y
IN=raw.mov; NAME=hero

# MP4 (H.264): plays everywhere, including iPhone. Raise -crf (26 → 30) if it's over 4 MB.
ffmpeg -i "$IN" -an -vf "scale=1280:-2:flags=lanczos,fps=30" \
  -c:v libx264 -preset slow -crf 26 -profile:v high -pix_fmt yuv420p -movflags +faststart "$NAME.mp4"

# WebM (VP9): smaller for Chrome and Firefox. Raise -crf (36 → 40) if needed.
ffmpeg -i "$IN" -an -vf "scale=1280:-2:flags=lanczos,fps=30" \
  -c:v libvpx-vp9 -b:v 0 -crf 36 -row-mt 1 -deadline good -cpu-used 2 "$NAME.webm"

# Poster: a frame that tells the story on its own (here at 9 s), as a JPEG.
ffmpeg -ss 9 -i "$IN" -frames:v 1 -vf "scale=1280:-2:flags=lanczos" -q:v 4 "$NAME.jpg"

# The full version with sound (hero only), 1280 wide, AAC audio.
ffmpeg -i full.mov -vf "scale=1280:-2:flags=lanczos" -c:v libx264 -preset slow -crf 24 \
  -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart "$NAME-full.mp4"

ls -lh "$NAME".*
```

**Phone and Mac side by side** (after trimming both to the clap):

```bash
# phone.mov and mac.mov, both starting at the clap. Phone scaled to the Mac's height, phone on the left.
ffmpeg -i phone.mov -i mac.mov -filter_complex \
  "[1:v]scale=-2:1080[m];[0:v]scale=-2:1080[p];[p][m]hstack=inputs=2,scale=1280:-2" -an raw.mov
```

**Captions** (`NAME.vtt`), plain text, a line per beat:

```
WEBVTT

00:00.000 --> 00:03.000
On the phone: “find the project report and email it to Rahul”

00:03.000 --> 00:08.000
The Mac finds Project-Report.pdf and writes the email

00:08.000 --> 00:12.000
Sending needs a tap: Allow

00:12.000 --> 00:16.000
Sent. The receipt: planner, no screenshots
```

## Also refresh the stills and the share image

`site/assets/img/stills/` holds three frames of the hero mock-up, and `site/assets/img/og.png` is the
1200×630 share image. When the hero video exists, replace the stills with frames from it (the ffmpeg poster
command), and update `site/tools/og.html` to use one if it reads better. `node tools/render-og.mjs` renders
both again (see `site/README.md`).
