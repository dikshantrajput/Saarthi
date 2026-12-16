// saarthi phone page. Server text is only ever inserted with textContent (never innerHTML).
"use strict";

const $ = (id) => document.getElementById(id);
const state = { running: false, prompts: new Map(), live: null, shotUrl: null, es: null };

async function api(path, body) {
  const opts = body === undefined
    ? { credentials: "same-origin" }
    : { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Saarthi": "1" }, body: JSON.stringify(body) };
  const r = await fetch(path, opts);
  let data = {};
  try { data = await r.json(); } catch (_) { /* empty body */ }
  return { status: r.status, data };
}

function log(text, cls) {
  const li = document.createElement("li");
  li.textContent = text;
  if (cls) li.className = cls;
  const ol = $("log");
  const atBottom = ol.scrollTop + ol.clientHeight >= ol.scrollHeight - 30;
  ol.appendChild(li);
  while (ol.children.length > 400) ol.removeChild(ol.firstChild);
  if (atBottom) ol.scrollTop = ol.scrollHeight;
}

function setRunning(running) {
  state.running = running;
  $("stop").hidden = !running;
  $("run").disabled = running;
  $("run").textContent = running ? "Running…" : "Run";
}

function setMac(s) {
  const bits = [];
  if (s.locked) bits.push("🔒 Mac is locked");
  else if (s.frontmost) bits.push(s.frontmost);
  $("mac").textContent = bits.join(" · ") || "ready";
  $("mac").classList.toggle("warn", !!s.locked);
}

// ---- prompts (approvals and "did it work?") ---------------------------------

function attention(on) {
  document.title = on ? "(!) saarthi" : "saarthi";
  if (on && navigator.vibrate) navigator.vibrate([120, 60, 120]);
}

function addPrompt(ev) {
  if (state.prompts.has(ev.pending)) return;
  const tpl = $(ev.type === "confirm" ? "confirm-tpl" : "verdict-tpl");
  const node = tpl.content.firstElementChild.cloneNode(true);
  const answer = async (payload) => {
    node.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    const r = await api("/api/answer", { pending: ev.pending, ...payload });
    if (r.status !== 200) log(`answer not accepted: ${r.data.error || r.status}`, "err");
  };
  let timer = null;
  if (ev.type === "confirm") {
    node.querySelector(".risk").textContent = ev.risk ? `⚠ ${ev.risk}` : "";
    node.querySelector(".intent").textContent = ev.intent || "Allow this action?";
    node.querySelector(".label").textContent = ev.label;
    node.querySelector(".voice-hint").textContent = ev.risk
      ? "Risky step: tap Allow or Stop task. Voice can't approve it."
      : "Or say “yes” or “no” with the mic.";
    node.querySelector(".allow").onclick = () => answer({ approved: true });
    node.querySelector(".skip").onclick = () => {
      const reason = prompt("Why? (the AI will try another way)", "Don't do that") || "User said no";
      answer({ approved: false, reason });
    };
    node.querySelector(".deny").onclick = () => answer({ approved: false });
    const deadline = (ev.ts + ev.timeout) * 1000;
    const cd = node.querySelector(".countdown");
    const tick = () => {
      const left = Math.max(0, Math.round((deadline - Date.now()) / 1000));
      cd.textContent = `No answer in ${left}s = not allowed`;
    };
    tick();
    timer = setInterval(tick, 1000);
  } else {
    node.querySelector(".v-y").onclick = () => answer({ verdict: "y" });
    node.querySelector(".v-partial").onclick = () => answer({ verdict: "partial" });
    node.querySelector(".v-n").onclick = () => answer({ verdict: "n" });
  }
  state.prompts.set(ev.pending, { node, timer });
  $("prompts").appendChild(node);
  attention(true);
  if (voice.byVoice && Date.now() / 1000 - ev.ts < 10) speak(ev.spoken);
  node.scrollIntoView({ behavior: "smooth", block: "center" });
}

function removePrompt(id) {
  const p = state.prompts.get(id);
  if (!p) return;
  if (p.timer) clearInterval(p.timer);
  p.node.remove();
  state.prompts.delete(id);
  if (state.prompts.size === 0) attention(false);
}

// ---- event feed ---------------------------------------------------------------

function onEvent(ev) {
  switch (ev.type) {
    case "log": log(ev.text); break;
    case "task_start":
      setRunning(true);
      log(`▶ ${ev.task}${ev.dry_run ? "  (dry run)" : ""}`, "task");
      break;
    case "task_end": {
      setRunning(false);
      const s = ev.summary || {};
      const parts = [s.outcome, s.route, s.wall_secs != null ? `${s.wall_secs}s` : null].filter(Boolean);
      log(`■ ${parts.join(" · ")}${s.final_text ? ` — ${s.final_text}` : ""}`, s.outcome === "finished" ? "end" : "err");
      for (const id of [...state.prompts.keys()]) removePrompt(id);
      if (voice.byVoice && Date.now() / 1000 - ev.ts < 10) speak(ev.spoken);
      voice.byVoice = false;
      break;
    }
    case "confirm":
    case "verdict": addPrompt(ev); break;
    case "answered":
      removePrompt(ev.pending);
      if (ev.result === "timeout") log("(no answer in time: treated as no)", "err");
      break;
  }
}

function connect() {
  if (state.es) state.es.close();
  const es = new EventSource("/api/events?since=0");
  state.es = es;
  es.onopen = () => { $("dot").className = "dot on"; };
  es.onmessage = (m) => { try { onEvent(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  es.onerror = async () => {
    $("dot").className = "dot off";
    const r = await api("/api/state").catch(() => null);
    if (r && r.status === 401) { es.close(); showPair(); }
  };
}

// ---- live screen ---------------------------------------------------------------

async function refreshShot() {
  if (document.hidden) return;
  const r = await fetch("/api/screen.jpg", { credentials: "same-origin", cache: "no-store" }).catch(() => null);
  if (!r || !r.ok) {
    $("screen-note").textContent = r ? `Live view unavailable (${r.status}).` : "Live view: connection lost.";
    $("screen-note").hidden = false;
    return;
  }
  const url = URL.createObjectURL(await r.blob());
  $("screen").src = url;
  if (state.shotUrl) URL.revokeObjectURL(state.shotUrl);
  state.shotUrl = url;
  $("screen").hidden = false;
  $("screen-note").hidden = true;
}

function setLive(on) {
  clearInterval(state.live);
  state.live = null;
  if (on) {
    refreshShot();
    state.live = setInterval(refreshShot, 1200);
  } else {
    $("screen").hidden = true;
    $("screen-note").hidden = false;
    $("screen-note").textContent = "Turn on Live to see the Mac's screen (about one frame a second).";
  }
}

// ---- voice ---------------------------------------------------------------------------------
// The page records with MediaRecorder and uploads to /api/voice; the Mac transcribes (the API key
// stays there) and decides what was meant: a task (shown here first, then run unless cancelled),
// "stop", or yes / no to a SAFE approval. Risky approvals always need a tap, whatever is said.

const voice = {
  rec: null, stream: null, chunks: [], started: 0, downAt: 0, ignoreUp: false, limit: null,
  countdown: null, byVoice: false, muted: localStorage.getItem("saarthi-muted") === "1", unlocked: false,
};
const MAX_RECORDING_MS = 30000;
const RUN_DELAY_S = 3;

function micSupported() {
  return window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder;
}

function pickMime() {
  const types = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];
  if (!MediaRecorder.isTypeSupported) return "";
  return types.find((t) => MediaRecorder.isTypeSupported(t)) || "";
}

function setMic(mode) {
  const mic = $("mic");
  mic.classList.toggle("rec", mode === "rec");
  mic.classList.toggle("busy", mode === "busy");
  mic.disabled = mode === "busy";
  mic.textContent = mode === "rec" ? "● Listening… release or tap to send"
    : mode === "busy" ? "Transcribing…" : "🎤 Hold or tap to talk";
}

// ---- spoken replies: short things only (results, approval questions, errors), never the log ----

function setMute(muted) {
  voice.muted = muted;
  localStorage.setItem("saarthi-muted", muted ? "1" : "0");
  $("mute").textContent = muted ? "🔇" : "🔈";
  $("mute").setAttribute("aria-pressed", String(muted));
  if (muted && window.speechSynthesis) speechSynthesis.cancel();
}

function pickVoice(text) {
  const want = /[ऀ-ॿ]/.test(text) ? "hi-IN" : "en-IN";  // Devanagari: a Hindi voice
  const voices = window.speechSynthesis ? speechSynthesis.getVoices() : [];
  const norm = (l) => (l || "").replace("_", "-");
  return voices.find((v) => norm(v.lang) === want) || voices.find((v) => norm(v.lang).startsWith("en-")) || null;
}

function speak(text) {
  if (voice.muted || !text || !window.speechSynthesis) return;
  const u = new SpeechSynthesisUtterance(text);
  const v = pickVoice(text);
  if (v) { u.voice = v; u.lang = v.lang; } else { u.lang = "en-IN"; }
  speechSynthesis.speak(u);
}

// iOS only speaks after speechSynthesis was first used inside a tap.
function unlockSpeech() {
  if (voice.unlocked || !window.speechSynthesis) return;
  voice.unlocked = true;
  const u = new SpeechSynthesisUtterance(" ");
  u.volume = 0;
  speechSynthesis.speak(u);
}

// ---- recording ------------------------------------------------------------------------------

async function startRecording() {
  unlockSpeech();
  if (window.speechSynthesis) speechSynthesis.cancel();  // don't record our own voice
  cancelCountdown();
  try {
    voice.stream = await navigator.mediaDevices.getUserMedia(
      { audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  } catch (e) {
    log(`microphone: ${e.name === "NotAllowedError" ? "permission denied (Settings > Safari > Microphone)" : e.message}`, "err");
    return;
  }
  const mime = pickMime();
  voice.chunks = [];
  voice.rec = new MediaRecorder(voice.stream, mime ? { mimeType: mime } : undefined);
  voice.rec.ondataavailable = (e) => { if (e.data && e.data.size) voice.chunks.push(e.data); };
  voice.rec.onstop = upload;
  voice.rec.start();
  voice.started = Date.now();
  voice.limit = setTimeout(stopRecording, MAX_RECORDING_MS);
  setMic("rec");
}

function stopRecording() {
  clearTimeout(voice.limit);
  if (voice.rec && voice.rec.state === "recording") voice.rec.stop();
}

async function upload() {
  const rec = voice.rec;
  voice.rec = null;
  if (voice.stream) voice.stream.getTracks().forEach((t) => t.stop());  // the mic is off between recordings
  voice.stream = null;
  const secs = (Date.now() - voice.started) / 1000;
  if (secs < 0.5 || !voice.chunks.length) { setMic("idle"); log("(too short: hold while you speak)", "err"); return; }
  const type = (rec && rec.mimeType) || voice.chunks[0].type || "audio/webm";
  const blob = new Blob(voice.chunks, { type });
  setMic("busy");
  let r = null;
  try {
    r = await fetch("/api/voice", {
      method: "POST", credentials: "same-origin", body: blob,
      headers: { "Content-Type": type.split(";")[0], "X-Saarthi": "1", "X-Audio-Seconds": secs.toFixed(1) },
    });
  } catch (_) { /* network */ }
  setMic("idle");
  let data = {};
  try { data = r ? await r.json() : {}; } catch (_) { /* empty */ }
  if (!r || r.status !== 200) {
    const why = data.error || (r ? r.status : "no connection");
    log(`voice: ${why}`, "err");
    speak("Sorry, I couldn't hear that.");
    return;
  }
  onHeard(data);
}

function onHeard(h) {
  if (h.action === "task") {
    $("task").value = h.text;
    startCountdown();
    return;
  }
  log(`🎤 “${h.text || ""}” — ${h.detail}`, h.action === "refused" || h.action === "error" ? "err" : "");
  speak(h.spoken || h.detail);
}

// ---- show what was heard before it runs, so a misheard task can be cancelled ----------------

function startCountdown() {
  cancelCountdown();
  let left = RUN_DELAY_S;
  const bar = $("voicebar");
  const tick = () => { $("voicebar-text").textContent = `Heard you. Running in ${left}s…`; };
  tick();
  bar.hidden = false;
  voice.countdown = setInterval(() => {
    left -= 1;
    if (left <= 0) { runVoiceTask(); } else { tick(); }
  }, 1000);
}

function cancelCountdown() {
  clearInterval(voice.countdown);
  voice.countdown = null;
  $("voicebar").hidden = true;
}

function runVoiceTask() {
  cancelCountdown();
  voice.byVoice = true;
  $("task-form").requestSubmit();
}

function setupMic(s) {
  const mic = $("mic");
  if (!micSupported()) {
    $("mic-note").hidden = false;
    $("mic-note").textContent = window.isSecureContext
      ? "This browser can't record audio; use the keyboard's dictation key."
      : "The microphone needs HTTPS (Tailscale). On plain-HTTP LAN mode, use the keyboard's dictation key.";
    return;
  }
  if (!s.voice) {
    $("mic-note").hidden = false;
    $("mic-note").textContent = "Voice needs an OpenAI API key on the Mac.";
    return;
  }
  mic.hidden = false;
  // Hold to talk (release sends), or tap to start and tap again to send.
  mic.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    if (voice.rec) { voice.ignoreUp = true; stopRecording(); return; }
    voice.downAt = Date.now();
    startRecording();
  });
  mic.addEventListener("pointerup", () => {
    if (voice.ignoreUp) { voice.ignoreUp = false; return; }
    if (voice.rec && Date.now() - voice.downAt > 600) stopRecording();  // it was a hold
  });
  mic.addEventListener("contextmenu", (e) => e.preventDefault());  // long-press menu on phones
}

// ---- pairing and startup ------------------------------------------------------------

function showPair() {
  $("main").hidden = true;
  $("pair").hidden = false;
  $("mac").textContent = "not paired";
}

async function start() {
  const r = await api("/api/state").catch(() => null);
  if (!r) { $("mac").textContent = "can't reach the Mac"; setTimeout(start, 3000); return; }
  if (r.status === 401 || r.status === 403) { showPair(); return; }
  const s = r.data;
  $("pair").hidden = true;
  $("main").hidden = false;
  $("version").textContent = `v${s.version}`;
  $("auto").checked = !!s.default_auto;
  if (!s.live_view) { $("live").disabled = true; $("screen-note").textContent = "Live view is turned off on the Mac."; }
  setMac(s);
  setRunning(s.running);
  setupMic(s);
  connect();
  setInterval(async () => {
    const t = await api("/api/state").catch(() => null);
    if (t && t.status === 200) setMac(t.data);
  }, 10000);
}

$("pair-form").onsubmit = (e) => {
  e.preventDefault();
  const raw = $("pair-code").value.trim();
  let code = raw;
  try { code = new URL(raw).searchParams.get("code") || raw; } catch (_) { /* plain code */ }
  if (code) location.href = `/pair?code=${encodeURIComponent(code)}`;
};

$("task-form").onsubmit = async (e) => {
  e.preventDefault();
  const task = $("task").value.trim();
  const byVoice = voice.byVoice;
  cancelCountdown();
  if (!task) return;
  $("run").disabled = true;
  const r = await api("/api/task", { task, auto: $("auto").checked, dry_run: $("dry").checked });
  if (r.status === 200) { $("task").value = ""; voice.byVoice = byVoice; }
  else {
    log(`not started: ${r.data.error || r.status}`, "err");
    $("run").disabled = state.running;
    if (byVoice) speak(`Not started. ${r.data.error || ""}`);
    voice.byVoice = false;
  }
};
// Typing or tapping Run yourself means the task isn't a voice one; editing a heard task cancels its countdown.
$("run").addEventListener("click", () => { voice.byVoice = false; });
$("task").addEventListener("input", cancelCountdown);
$("voice-cancel").onclick = () => { cancelCountdown(); $("task").focus(); };
$("voice-now").onclick = runVoiceTask;
$("mute").onclick = () => { unlockSpeech(); setMute(!voice.muted); };
setMute(voice.muted);
if (window.speechSynthesis) speechSynthesis.getVoices();  // voices load lazily in some browsers
$("task").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("task-form").requestSubmit(); }
});

$("stop").onclick = async () => {
  $("stop").textContent = "Stopping…";
  await api("/api/stop", {});
  setTimeout(() => { $("stop").textContent = "■ STOP"; }, 1500);
};
$("live").onchange = (e) => setLive(e.target.checked);
$("clear").onclick = () => { $("log").textContent = ""; };
$("logout").onclick = async () => {
  if (!confirm("Log this phone out? You'll need a new pairing link.")) return;
  await api("/api/logout", {});
  location.reload();
};
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.live) refreshShot(); });

start();
