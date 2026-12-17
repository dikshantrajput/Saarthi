// saarthi phone page. Server text is only ever inserted with textContent (never innerHTML).
"use strict";

const $ = (id) => document.getElementById(id);
const state = { running: false, prompts: new Map(), live: null, shotUrl: null, es: null, steps: new Map(),
  result: null, dryRun: false, findings: [], viaVoice: false, offer: null, turns: [], memoryOn: false };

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
  $("session").hidden = !running;
  $("main").classList.toggle("task-active", !!running);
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
  if ($("screen-dialog").open) $("screen-dialog").close();
  const tpl = $(ev.type === "confirm" ? "confirm-tpl" : "verdict-tpl");
  const node = tpl.content.firstElementChild.cloneNode(true);
  const answer = async (payload) => {
    node.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    const error = node.querySelector(".answer-error");
    error.hidden = true;
    try {
      const r = await api("/api/answer", { pending: ev.pending, ...payload });
      if (r.status !== 200) throw new Error(r.data.error || "Answer was not accepted.");
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      node.querySelectorAll("button").forEach(b => { b.disabled = false; });
    }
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
    const skip = node.querySelector(".skip");
    const form = node.querySelector(".skip-form");
    const reason = node.querySelector(".skip-reason");
    skip.onclick = () => {
      form.hidden = false;
      skip.setAttribute("aria-expanded", "true");
      reason.focus();
    };
    node.querySelector(".cancel-skip").onclick = () => {
      form.hidden = true;
      skip.setAttribute("aria-expanded", "false");
      skip.focus();
    };
    form.onsubmit = (e) => {
      e.preventDefault();
      answer({ approved: false, reason: reason.value.trim() || "User said no" });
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
  $("session-status").textContent = "Waiting for your response";
  attention(true);
  node.scrollIntoView({ behavior: "smooth", block: "center" });
}

function removePrompt(id) {
  const p = state.prompts.get(id);
  if (!p) return;
  if (p.timer) clearInterval(p.timer);
  p.node.remove();
  state.prompts.delete(id);
  if (state.prompts.size === 0) { attention(false); $("session-status").textContent = "Working on your Mac"; }
}

// ---- steps in plain words, and how the task ended --------------------------------

const STEP_ICON = { run: "◌", ok: "✓", fail: "✗", skipped: "↷", dry: "👁" };

function onStep(ev) {
  let li = state.steps.get(ev.n);
  if (!li) {
    li = document.createElement("li");
    li.append(Object.assign(document.createElement("span"), { className: "i" }), document.createElement("span"));
    state.steps.set(ev.n, li);
    $("steps").appendChild(li);
    $("steps-empty").hidden = true;
  }
  if (state.running) $("session-step").textContent = ev.text;
  li.className = ev.state;
  li.firstChild.textContent = STEP_ICON[ev.state] || "·";
  li.lastChild.textContent = ev.state === "dry" ? `${ev.text} (dry run: not done)` : ev.text;
}

function clearSteps() {
  state.steps.clear();
  $("steps").textContent = "";
}

// The planner's small markdown, built from DOM nodes: server text never goes through innerHTML.
function inlineMarkdown(text) {
  const frag = document.createDocumentFragment();
  const re = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\[[^\]]+\]\([^)]*\)|\*[^*\s][^*]*\*)/g;
  let last = 0;
  for (const m of text.matchAll(re)) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    const t = m[0];
    let el;
    if (t.startsWith("**") || t.startsWith("__")) { el = document.createElement("strong"); el.textContent = t.slice(2, -2); }
    else if (t.startsWith("`")) { el = document.createElement("code"); el.textContent = t.slice(1, -1); }
    else if (t.startsWith("[")) { el = document.createElement("span"); el.textContent = t.slice(1, t.indexOf("]")); }  // no links
    else { el = document.createElement("em"); el.textContent = t.slice(1, -1); }
    frag.append(el);
    last = m.index + t.length;
  }
  if (last < text.length) frag.append(text.slice(last));
  return frag;
}

function renderMarkdown(md, into) {
  into.textContent = "";
  let list = null;
  let code = null;
  for (const raw of md.split("\n")) {
    if (raw.trim().startsWith("```")) {
      if (code) { into.appendChild(code); code = null; } else { code = document.createElement("pre"); list = null; }
      continue;
    }
    if (code) { code.textContent += (code.textContent ? "\n" : "") + raw; continue; }
    const line = raw.trim();
    if (!line) { list = null; continue; }
    const bullet = /^([-*•+]|(\d{1,2})[.)])\s+(.*)$/.exec(line);
    if (bullet) {
      const tag = bullet[2] ? "ol" : "ul";
      if (!list || list.tagName.toLowerCase() !== tag) { list = document.createElement(tag); into.appendChild(list); }
      const li = document.createElement("li");
      li.appendChild(inlineMarkdown(bullet[3]));
      list.appendChild(li);
      continue;
    }
    list = null;
    const h = /^#{1,6}\s+(.*)$/.exec(line);
    const el = document.createElement(h ? "h4" : "p");
    el.appendChild(inlineMarkdown(h ? h[1] : line));
    into.appendChild(el);
  }
  if (code) into.appendChild(code);
}

function plainMarkdown(md) {
  const div = document.createElement("div");
  renderMarkdown(md, div);
  return [...div.querySelectorAll("p, li, h4, pre")].map((n) => n.textContent).join("\n");
}

function receipt(s) {
  const bits = [];
  const route = (s.route || "").includes("screen") ? "screen" : s.route;
  if (route) bits.push(route === "recipe" ? "saved recipe" : route);
  if (s.wall_secs != null) bits.push(s.wall_secs < 10 ? `${Number(s.wall_secs).toFixed(1)} s` : `${Math.round(s.wall_secs)} s`);
  if (s.model_calls != null) bits.push(s.model_calls === 0 ? "no AI" : `${s.model_calls} model call${s.model_calls === 1 ? "" : "s"}`);
  if (s.screenshots != null) bits.push(s.screenshots === 0 ? "no screenshots" : `${s.screenshots} screenshot${s.screenshots === 1 ? "" : "s"}`);
  if (state.dryRun || s.outcome === "dry-run") bits.push("dry run");
  return bits.join(" · ");
}

// Same as the Mac app's TaskResult.
function outcomeOf(s) {
  if (s.outcome === "finished" || s.outcome === "dry-run") return "finished";
  return ["stopped", "aborted", "rejected"].includes(s.outcome) ? "stopped" : "failed";
}

function showResult(ev) {
  const s = ev.summary || {};
  const kind = outcomeOf(s);
  const answer = (s.answer || "").trim();
  // A rule's log label ("set volume to 100") isn't for people: its spoken line is.
  let title = (s.route === "rules" && ev.spoken) ? ev.spoken : (s.final_text || "Done.");
  if (kind === "failed") title = ev.problem || s.final_text || "That didn't finish.";
  if (kind === "stopped") title = ev.problem || "Stopped.";
  state.result = { ev, answer, title, kind };
  const card = $("result");
  card.className = `card result ${kind}`;
  $("result-label").textContent = { finished: "Task completed", stopped: "Task stopped", failed: "Task failed" }[kind];
  $("result-title").textContent = `${kind === "failed" ? "⚠ " : kind === "finished" ? "✓ " : ""}${title}`;
  renderMarkdown(answer, $("result-answer"));
  $("result-resolved").hidden = !s.resolved_task;
  $("result-resolved").textContent = s.resolved_task ? `“${ev.task}” → ${s.resolved_task}` : "";
  $("result-fix").hidden = !(kind === "failed" && ev.fix);
  $("result-fix").textContent = ev.fix ? `Try: ${ev.fix}` : "";
  $("result-receipt").textContent = receipt(s);
  const f = kind === "finished" ? ev.followup : null;
  $("result-followup").hidden = !(f && f.text);
  // a clarifying question already shown as the answer: just the button
  $("result-followup-text").textContent = f && f.text && f.text !== answer ? f.text : "";
  $("result-followup-yes").hidden = !(f && f.task);
  state.offer = f && f.task ? f.task : null;
  card.hidden = false;
}

// ---- the conversation (saarthi/conversation.py) and remembered facts (saarthi/memory.py) ------

function renderThread() {
  let turns = state.turns || [];
  const r = state.result;
  // the last turn is the result card's task: the thread shows the ones before it
  if (r && !state.running && turns.length && turns[turns.length - 1].said === r.ev.task) turns = turns.slice(0, -1);
  const ol = $("thread-list");
  ol.textContent = "";
  for (const t of turns) {
    const li = document.createElement("li");
    const said = document.createElement("span");
    said.className = "said";
    said.textContent = `${(t.via || "").startsWith("phone") ? "" : "💻 "}“${t.said}”`;
    li.appendChild(said);
    if (t.resolved && t.resolved !== t.said) {
      const m = document.createElement("span");
      m.className = "meant";
      m.textContent = `→ ${t.resolved}`;
      li.appendChild(m);
    }
    const reply = (plainMarkdown(t.answer || "").split("\n").find((x) => x.trim()) || t.final_text || "").trim();
    if (reply) {
      const p = document.createElement("span");
      p.className = "reply";
      p.textContent = reply;
      li.appendChild(p);
    }
    ol.appendChild(li);
  }
  $("thread").hidden = !(state.turns || []).length;
  $("thread-list").hidden = !turns.length;
  $("thread-clear").disabled = state.running;
  ol.scrollTop = ol.scrollHeight;
  const n = (state.turns || []).length;
  $("conv-state").textContent = n ? `${n} recent task${n === 1 ? "" : "s"}` : "No conversation";
  $("conv-clear").disabled = !n || state.running;
}

function renderMemory(facts, result) {
  if (facts !== undefined) state.memoryOn = facts !== null;
  $("memory-form").hidden = !state.memoryOn;
  const ol = $("memory-list");
  ol.textContent = "";
  for (const f of facts || []) {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.textContent = f.text;
    const del = document.createElement("button");
    del.type = "button";
    del.className = "link";
    del.textContent = "forget";
    del.onclick = async () => {
      const r = await api("/api/memory", { op: "remove", id: f.id });
      if (r.status === 200) renderMemory(r.data.facts, r.data.result);
    };
    li.append(span, del);
    ol.appendChild(li);
  }
  $("memory-empty").hidden = !!(facts || []).length || !state.memoryOn;
  $("memory-msg").hidden = !(result && result.message);
  $("memory-msg").textContent = result && result.message ? result.message : "";
}

async function newConversation() {
  const r = await api("/api/conversation", { clear: true });
  if (r.status === 200) { state.turns = r.data.turns || []; renderThread(); }
}

// ---- what Saarthi says while it works (saarthi/narrator.py) -----------------------------------
// The engine decides what and when; this page shows every line and speaks the ones for tasks
// started here. Only one line waits behind the one being said: a newer one replaces it.

function onTell(ev) {
  if (!state.running || !ev.text) return;
  if (ev.kind === "finding") {  // the answer, growing, before the task ends
    state.findings.push(ev.text);
    const card = $("result");
    card.className = "card result running";
    $("result-label").textContent = "Working";
    $("result-title").textContent = "So far";
    renderMarkdown(state.findings.map((f) => `- ${f}`).join("\n"), $("result-answer"));
    $("result-fix").hidden = true;
    $("result-receipt").textContent = "";
    card.hidden = false;
  } else {  // milestones, slow steps, the long-task line: in the steps, so nothing is lost with the voice off
    const li = document.createElement("li");
    li.className = "note";
    li.append(Object.assign(document.createElement("span"), { className: "i", textContent: "»" }),
      Object.assign(document.createElement("span"), { textContent: ev.text }));
    $("steps").appendChild(li);
    $("steps-empty").hidden = true;
  }
}

// The speak rule (same as the Mac's SpeechPolicy): a line that isn't important is the chime and the
// screen, unless set to speak after every task (or the page is in the background).
function onSay(ev) {
  if (liveOn() || !(ev.via || "").startsWith("phone")) return;  // the voice model, or the Mac, says it
  if (ev.kind === "ack") chime();
  const quiet = ev.important === false && voice.mode !== "always" && !document.hidden;
  if (ev.kind === "final" && quiet) chime();
  if (voice.mode === "never" || !ev.text) return;
  if ((ev.kind === "final" || ev.kind === "followup") && quiet) return;
  if (ev.kind === "approval" || ev.kind === "final") voice.waiting = null;
  const text = ev.kind === "followup" ? { text: ev.text, pause: true } : ev.text;
  if (window.speechSynthesis && speechSynthesis.speaking) voice.waiting = text; else speak(text);
}

function chime() {
  try {
    voice.ctx = voice.ctx || new (window.AudioContext || window.webkitAudioContext)();
    const ctx = voice.ctx, o = ctx.createOscillator(), g = ctx.createGain(), t = ctx.currentTime;
    o.frequency.value = 880;
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.12, t + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.15);
    o.connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + 0.16);
  } catch (_) { /* no audio here */ }
}

// The person is talking (the mic is open): the engine says nothing, here or on the Mac.
function talking(on) { api("/api/narrator", { talking: on }).catch(() => {}); }

// live.js sets this while a live call is on.
function liveOn() { return !!(window.liveActive && window.liveActive()); }

// Events replay when the page reconnects: only speak what just happened.
function fresh(ev) { return Date.now() / 1000 - ev.ts < 10; }

// ---- event feed ---------------------------------------------------------------

function onEvent(ev) {
  switch (ev.type) {
    case "log": log(ev.text); break;
    case "step": onStep(ev); break;
    case "task_start":
      $("session-task").textContent = ev.task;
      $("session-step").textContent = "Starting…";
      $("submit-error").hidden = true;
      setRunning(true);
      state.dryRun = !!ev.dry_run;
      clearSteps();
      state.findings = [];
      $("result").hidden = true;
      $("task-resolved").hidden = true;
      if (fresh(ev)) stopSpeaking();  // whatever was being said is out of date
      log(`▶ ${ev.task}${ev.dry_run ? "  (dry run)" : ""}`, "task");
      break;
    case "task_end": {
      setRunning(false);
      const s = ev.summary || {};
      const parts = [s.outcome, s.route, s.wall_secs != null ? `${s.wall_secs}s` : null].filter(Boolean);
      log(`■ ${parts.join(" · ")}${s.final_text ? ` — ${s.final_text}` : ""}`, s.outcome === "finished" ? "end" : "err");
      for (const id of [...state.prompts.keys()]) removePrompt(id);
      for (const li of state.steps.values()) if (li.className === "run") li.className = outcomeOf(s) === "finished" ? "ok" : "fail";
      showResult(ev);  // the narrator's "say" (kind final) is what gets said
      $("task-resolved").hidden = true;
      renderThread();
      break;
    }
    case "resolved":
      if (state.running && ev.text) {
        $("task-resolved").textContent = `→ ${ev.text}`;
        $("task-resolved").hidden = false;
      }
      break;
    case "conversation":
      state.turns = ev.turns || [];
      renderThread();
      break;
    case "memory":
      renderMemory(ev.facts, ev.result);
      break;
    case "confirm":
    case "verdict": addPrompt(ev); break;
    case "tell": onTell(ev); break;
    case "say": if (fresh(ev)) onSay(ev); break;
    case "say_clear": stopSpeaking(); break;
    case "talk":
      $("talk-level").value = ev.level;
      if (ev.followups) $("followups").value = ev.followups;
      break;
    case "answered":
      removePrompt(ev.pending);
      if (ev.result === "timeout") log("(no answer in time: treated as no)", "err");
      break;
  }
  if (window.liveEvent) window.liveEvent(ev);  // live.js: notes for the voice model, calls ending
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

let liveGeneration = 0;
let shotPending = false;
$("expand-screen").onclick = () => {
  $("expanded-shot").src = $("screen").src;
  $("screen-dialog").showModal();
};
$("close-screen").onclick = () => $("screen-dialog").close();

async function refreshShot() {
  if (shotPending) return;
  const generation = liveGeneration;
  if (document.hidden) return;
  shotPending = true;
  try {
    const r = await fetch("/api/screen.jpg", { credentials: "same-origin", cache: "no-store" }).catch(() => null);
    if (generation !== liveGeneration) return;
    if (!r || !r.ok) {
      if ($("screen-dialog").open) $("screen-dialog").close();
      $("expand-screen").hidden = true;
      $("screen-note").textContent = r ? `Live view unavailable (${r.status}).` : "Live view: connection lost.";
      $("screen-note").hidden = false;
      return;
    }
    const url = URL.createObjectURL(await r.blob());
    if (generation !== liveGeneration) { URL.revokeObjectURL(url); return; }
    $("screen").src = url;
    if ($("screen-dialog").open) $("expanded-shot").src = url;
    $("expand-screen").hidden = false;
    if (state.shotUrl) URL.revokeObjectURL(state.shotUrl);
    state.shotUrl = url;
    $("screen").hidden = false;
    $("screen-note").hidden = true;
  } finally { shotPending = false; }
}

function setLive(on) {
  liveGeneration++;
  clearInterval(state.live);
  state.live = null;
  if (on) {
    refreshShot();
    state.live = setInterval(refreshShot, 1200);
  } else {
    if ($("screen-dialog").open) $("screen-dialog").close();
    $("expand-screen").hidden = true;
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
  countdown: null, muted: localStorage.getItem("saarthi-muted") === "1", unlocked: false,
  mode: localStorage.getItem("saarthi-speak") || "smart",   // smart | always | never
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

// ---- spoken replies: short things only (answers, approval questions, errors), never the log ----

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

function stopSpeaking() {
  voice.waiting = null;
  clearTimeout(voice.pause);
  voice.pause = null;
  if (window.speechSynthesis) speechSynthesis.cancel();
}

// asked: the Speak button was pressed, which works even when muted.
// text may be {text, pause}: a follow-up, said after a short pause so it doesn't run into the result.
function speak(text, asked = false) {
  if (text && typeof text === "object") {
    const line = text.text;
    voice.pause = setTimeout(() => { voice.pause = null; speak(line, asked); }, 600);
    return;
  }
  if ((voice.muted && !asked) || !text || !window.speechSynthesis) return;
  if (asked) speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  const v = pickVoice(text);
  if (v) { u.voice = v; u.lang = v.lang; } else { u.lang = "en-IN"; }
  u.onend = () => { const next = voice.waiting; voice.waiting = null; if (next) speak(next); };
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
  stopSpeaking();  // don't record our own voice
  talking(true);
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
  talking(false);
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
    if (voice.mode !== "never") speak("Sorry, I couldn't hear that.");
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
  if (voice.mode !== "never") speak(h.spoken || h.detail);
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
  state.viaVoice = true;  // a heard task: the narrator says "On it."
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
  if (s.talk) $("talk-level").value = s.talk;
  if (s.followups) $("followups").value = s.followups;
  if (!s.live_view) { $("live").disabled = true; $("screen-note").textContent = "Live view is turned off on the Mac."; }
  setMac(s);
  $("session-task").textContent = s.task || "Current task";
  setRunning(s.running);
  state.turns = s.conversation || [];
  renderThread();
  renderMemory(s.memory);
  setupMic(s);
  if (window.setupLive) window.setupLive(s);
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
  cancelCountdown();
  if (!task) return;
  unlockSpeech();  // iOS: the answer can only be spoken if speech was unlocked by a tap
  $("run").disabled = true;
  const via = state.viaVoice ? "voice" : "typed";
  state.viaVoice = false;
  $("submit-error").hidden = true;
  const r = await api("/api/task", { task, auto: $("auto").checked, dry_run: $("dry").checked, via })
    .catch(() => ({status: 0, data: {error: "Could not reach the Mac. Check the connection and retry."}}));
  if (r.status === 200) { $("task").value = ""; }
  else {
    $("submit-error").textContent = r.data.error || "Task could not start.";
    $("submit-error").hidden = false;
    log(`not started: ${r.data.error || r.status}`, "err");
    $("run").disabled = state.running;
    if (voice.mode !== "never") speak(`Not started. ${r.data.error || ""}`);
  }
};
// Editing a heard task cancels its countdown.
$("task").addEventListener("input", () => { cancelCountdown(); state.viaVoice = false; });
$("voice-cancel").onclick = () => { cancelCountdown(); $("task").focus(); };
$("voice-now").onclick = runVoiceTask;
$("mute").onclick = () => { unlockSpeech(); setMute(!voice.muted); };
setMute(voice.muted);
if (window.speechSynthesis) speechSynthesis.getVoices();  // voices load lazily in some browsers
$("task").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("task-form").requestSubmit(); }
});

$("stop").onclick = async () => {
  stopSpeaking();
  $("stop").textContent = "Stopping…";
  await api("/api/stop", {});
  setTimeout(() => { $("stop").textContent = "■ STOP"; }, 1500);
};
$("live").onchange = (e) => setLive(e.target.checked);
$("thread-clear").onclick = newConversation;
$("conv-clear").onclick = newConversation;
$("memory-form").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("memory-new").value.trim();
  if (!text) return;
  const r = await api("/api/memory", { op: "add", text });
  if (r.status === 200) {
    renderMemory(r.data.facts, r.data.result);
    if (r.data.result && r.data.result.ok) $("memory-new").value = "";
  }
};
$("clear").onclick = () => { $("log").textContent = ""; clearSteps(); $("steps-empty").hidden = false; };
$("talk-level").onchange = (e) => api("/api/narrator", { level: e.target.value });
$("followups").onchange = (e) => api("/api/narrator", { followups: e.target.value });
// "Yes, do it": the offered task runs like one typed here, with the usual approvals.
$("result-followup-yes").onclick = () => {
  if (!state.offer || state.running) return;
  $("task").value = state.offer;
  state.offer = null;
  $("result-followup-yes").hidden = true;
  $("task-form").requestSubmit();
};
$("speak-mode").value = voice.mode;
$("speak-mode").onchange = (e) => { voice.mode = e.target.value; localStorage.setItem("saarthi-speak", voice.mode); };
$("result-copy").onclick = async () => {
  const r = state.result;
  if (!r) return;
  const text = r.answer || r.title;
  try { await navigator.clipboard.writeText(text); }
  catch (_) {  // plain-HTTP LAN mode has no clipboard API
    const t = Object.assign(document.createElement("textarea"), { value: text });
    document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove();
  }
  $("result-copy").textContent = "✓";
  setTimeout(() => { $("result-copy").textContent = "⧉"; }, 1500);
};
$("result-speak").onclick = () => {
  const r = state.result;
  if (!r) return;
  unlockSpeech();
  speak(r.answer ? plainMarkdown(r.answer) : (r.kind === "failed" ? `${r.title} ${r.ev.fix || ""}` : r.title), true);
};
$("logout").onclick = async () => {
  if (!confirm("Log this phone out? You'll need a new pairing link.")) return;
  await api("/api/logout", {});
  location.reload();
};
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.live) refreshShot(); });

start();

const remoteViews = document.querySelectorAll("[data-view]");
const remoteNav = document.querySelector(".remote-nav");
remoteNav.addEventListener("click", (event) => {
  const button = event.target.closest("[data-open]");
  if (!button) return;
  for (const view of remoteViews) view.hidden = view.id !== button.dataset.open;
  for (const item of remoteNav.querySelectorAll("button")) {
    if (item === button) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  window.scrollTo(0, 0);
});
