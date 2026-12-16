// saarthi phone page: live voice. A conversation with Saarthi over OpenAI's Realtime API (WebRTC).
//
// The Mac mints a short-lived client key (POST /api/live/start) with Saarthi's instructions and
// tools inside it; the real API key never leaves the Mac. The voice model's tool calls arrive on
// the data channel and go to the same endpoints as the buttons: /api/task, /api/stop, /api/answer
// (a spoken answer never approves a risky step), /api/state. What the engine does comes back
// over the event feed as "live_note" events, which go into the conversation as system messages.
// Nothing is recorded: the transcript lives in this page only.
"use strict";

const lv = {
  call: null, pc: null, dc: null, mic: null, audio: null, ctx: null, micLevel: null, outLevel: null,
  state: "off", muted: false, lastActivity: 0, speaking: false, responding: false, wantResponse: false,
  tools: new Map(), hangupAfterReply: null, timers: [], wake: null, silenceSecs: 60, starting: false,
  stopAt: 0, latencies: [],
};

window.liveActive = () => !!lv.call;

// ---- what the person sees ---------------------------------------------------------------------

const LIVE_STATES = {
  connecting: "Connecting…", listening: "Listening", thinking: "Thinking…", working: "Working on the task",
  speaking: "Speaking", tap: "Waiting for your tap", muted: "Mic muted",
};

function liveState(s) {
  lv.state = s;
  $("live-state").textContent = LIVE_STATES[s] || s;
  $("live-dot").className = `dot ${s}`;
}

// What's going on, from the call and the engine: waiting for a tap beats everything.
function refreshLiveState() {
  if (!lv.call) return;
  const risky = [...document.querySelectorAll("#prompts .prompt .risk")].some((n) => n.textContent);
  if (risky) liveState("tap");
  else if (lv.speaking) liveState("speaking");
  else if (lv.muted) liveState("muted");
  else if (lv.responding) liveState("thinking");
  else if (state.running) liveState("working");
  else liveState("listening");
}

function transcript(text, who) {
  const li = document.createElement("li");
  li.className = who;
  li.textContent = text;
  const ol = $("live-transcript");
  ol.appendChild(li);
  while (ol.children.length > 60) ol.removeChild(ol.firstChild);
  ol.scrollTop = ol.scrollHeight;
  return li;
}

function liveError(text) {
  const p = $("live-error");
  p.textContent = text;
  p.hidden = !text;
}

function showTotals(t) {
  if (!t || t.call_minutes == null) return;
  const usd = (n) => `$${Number(n || 0).toFixed(n < 0.1 ? 3 : 2)}`;
  $("live-cost").textContent = `This call ${t.call_minutes.toFixed(1)} min, ${usd(t.call_cost)} · today ` +
    `${t.today_minutes.toFixed(1)} of ${t.cap_minutes} min, ${usd(t.today_cost)}`;
}

// ---- short sounds: started, hung up, a step needs a tap ----------------------------------------

function earcon(kind) {
  const ctx = lv.ctx;
  if (!ctx) return;
  const notes = { start: [523, 784], end: [784, 523], tap: [880, 880, 880], lost: [440, 330] }[kind] || [660];
  notes.forEach((f, i) => {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    const t = ctx.currentTime + i * 0.13;
    o.frequency.value = f;
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.18, t + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
    o.connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + 0.13);
  });
}

// ---- the waveform ------------------------------------------------------------------------------

function analyser(stream) {
  const a = lv.ctx.createAnalyser();
  a.fftSize = 256;
  lv.ctx.createMediaStreamSource(stream).connect(a);
  const data = new Uint8Array(a.fftSize);
  return () => {
    a.getByteTimeDomainData(data);
    let sum = 0;
    for (const v of data) sum += ((v - 128) / 128) ** 2;
    return Math.sqrt(sum / data.length);
  };
}

function drawWave() {
  const bars = $("live-wave").children;
  const level = Math.max(lv.micLevel && !lv.muted ? lv.micLevel() : 0, lv.outLevel ? lv.outLevel() : 0);
  for (let i = 0; i < bars.length; i++) {
    const shape = 0.5 + 0.5 * Math.sin(Date.now() / 120 + i);
    bars[i].style.height = `${Math.max(3, Math.min(28, level * 160 * shape))}px`;
  }
}

// ---- keep the screen awake: Wake Lock, or a silent video as the fallback -----------------------

async function keepAwake(on) {
  if (!on) {
    if (lv.wake) { lv.wake.release().catch(() => {}); lv.wake = null; }
    const v = $("keep-awake");
    v.pause();
    v.srcObject = null;
    return;
  }
  try {
    if (navigator.wakeLock) { lv.wake = await navigator.wakeLock.request("screen"); return; }
  } catch (_) { /* refused: fall back */ }
  try {  // a playing video keeps older iOS awake; a canvas stream needs no file
    const c = document.createElement("canvas");
    c.width = c.height = 2;
    const v = $("keep-awake");
    v.srcObject = c.captureStream(1);
    await v.play();
  } catch (_) {
    transcript("This browser can't keep the screen on: Auto-Lock will end the call.", "note");
  }
}

// ---- starting and ending -----------------------------------------------------------------------

async function liveStart() {
  if (lv.call || lv.starting) return;
  lv.starting = true;
  liveError("");
  unlockSpeech();
  lv.ctx = lv.ctx || new (window.AudioContext || window.webkitAudioContext)();  // inside the tap (iOS)
  lv.ctx.resume();
  $("live-panel").hidden = false;
  $("live-transcript").textContent = "";
  $("live-cost").textContent = "";
  liveState("connecting");
  try {
    await connectLive();
  } catch (e) {
    teardown();
    liveError(e.message || String(e));
    if (voice.mode !== "never") speak(e.spoken || "Live didn't start.");
  } finally {
    lv.starting = false;
  }
}

function fail(text, spoken) { return Object.assign(new Error(text), { spoken }); }

async function connectLive() {
  let mic;
  try {
    mic = await navigator.mediaDevices.getUserMedia(
      { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  } catch (e) {
    throw fail(e.name === "NotAllowedError"
      ? "The microphone is blocked for this page. iPhone: Settings > Safari > Microphone (or the aA menu > Website Settings), then try again. Push to talk needs it too; typing always works."
      : `Couldn't open the microphone: ${e.message}`, "I can't use the microphone.");
  }
  lv.mic = mic;
  const r = await api("/api/live/start", {});
  if (r.status !== 200) {
    mic.getTracks().forEach((t) => t.stop());
    lv.mic = null;
    const why = r.data.error || `the Mac said ${r.status}`;
    throw fail(r.status === 429 && r.data.cap_reached ? why : `Live didn't start: ${why}`,
      r.data.cap_reached ? "Today's live minutes are used up. Push to talk still works." : "Live didn't start.");
  }
  const start = r.data;
  lv.call = start.call;
  lv.silenceSecs = start.silence_secs || 60;
  showTotals(start);

  const pc = new RTCPeerConnection();
  lv.pc = pc;
  lv.audio = new Audio();
  lv.audio.autoplay = true;
  pc.ontrack = (e) => {
    lv.audio.srcObject = e.streams[0];
    lv.outLevel = analyser(e.streams[0]);
  };
  pc.addTrack(mic.getAudioTracks()[0], mic);
  lv.micLevel = analyser(mic);
  const dc = pc.createDataChannel("oai-events");
  lv.dc = dc;
  dc.onmessage = (m) => { try { onRealtime(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  pc.onconnectionstatechange = () => {
    if (!lv.call) return;
    if (pc.connectionState === "failed") lost();
    if (pc.connectionState === "disconnected") {  // often comes back on its own within a few seconds
      setTimeout(() => { if (lv.pc === pc && pc.connectionState === "disconnected") lost(); }, 6000);
    }
  };

  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  let resp;
  try {
    resp = await fetch("https://api.openai.com/v1/realtime/calls", {
      method: "POST", body: offer.sdp,
      headers: { Authorization: `Bearer ${start.client_secret}`, "Content-Type": "application/sdp" },
    });
  } catch (_) {
    endOnMac("error");
    throw fail("Can't reach OpenAI from this phone. Check the connection, or use push to talk.", "I can't reach OpenAI.");
  }
  if (!resp.ok) {
    endOnMac("error");
    const body = await resp.text().catch(() => "");
    const msg = {
      401: "OpenAI refused the key. Check the API key in Saarthi Settings on the Mac.",
      403: "This OpenAI project can't use the live voice model. Pick the other model in Saarthi Settings > Live.",
      404: "The live voice model isn't available right now. Pick the other model in Saarthi Settings > Live, or use push to talk.",
      429: "OpenAI says the account is over its limit or out of credits. Check billing on the OpenAI dashboard.",
    }[resp.status] || `OpenAI couldn't start the call (${resp.status}). Try again in a minute, or use push to talk.`;
    console.warn("realtime/calls", resp.status, body.slice(0, 300));
    throw fail(msg, "Live didn't start.");
  }
  await pc.setRemoteDescription({ type: "answer", sdp: await resp.text() });

  $("live-start").classList.add("on");
  $("live-start").textContent = "〰 Live on";
  $("live-wave").textContent = "";
  for (let i = 0; i < 7; i++) $("live-wave").appendChild(document.createElement("i"));
  lv.lastActivity = Date.now();
  lv.timers.push(setInterval(drawWave, 80));
  lv.timers.push(setInterval(heartbeat, 20000));
  lv.timers.push(setInterval(checkSilence, 1000));
  keepAwake(true);
  earcon("start");
  refreshLiveState();
}

async function heartbeat(extra) {
  if (!lv.call) return;
  const r = await api("/api/live/usage", { call: lv.call, ...(extra || {}) }).catch(() => null);
  if (!r || r.status !== 200) return;
  if (r.data.ended) { hangUp("moved", false); return; }
  showTotals(r.data);
}

function checkSilence() {
  if (!lv.call) return;
  const busy = state.running || lv.speaking || lv.responding || state.prompts.size > 0;
  if (busy) { lv.lastActivity = Date.now(); return; }
  if (Date.now() - lv.lastActivity > lv.silenceSecs * 1000) hangUp("silence");
}

function endOnMac(reason) {
  if (!lv.call) return;
  const call = lv.call;
  fetch("/api/live/end", {
    method: "POST", credentials: "same-origin", keepalive: true,
    headers: { "Content-Type": "application/json", "X-Saarthi": "1" }, body: JSON.stringify({ call, reason }),
  }).catch(() => {});
}

const ENDED = {
  silence: "Hung up after a minute of quiet.", moved: "Live moved to your Mac.", cap: "Today's live minutes are used up.",
  lost: "Lost the connection. Push to talk still works.", hangup: "", hidden: "The call ended when the page was hidden.",
};

function hangUp(reason = "hangup", tellMac = true) {
  if (!lv.call) return;
  if (tellMac) endOnMac(reason);
  earcon(reason === "lost" ? "lost" : "end");
  teardown();
  if (ENDED[reason]) liveError(ENDED[reason]);
}

function lost() {
  if (!lv.call) return;
  hangUp("lost");
  if (voice.mode !== "never") speak("Lost the connection. You can still use push to talk.");
}

function teardown() {
  lv.timers.forEach(clearInterval);
  lv.timers = [];
  if (lv.dc) try { lv.dc.close(); } catch (_) { /* closed */ }
  if (lv.pc) try { lv.pc.close(); } catch (_) { /* closed */ }
  if (lv.mic) lv.mic.getTracks().forEach((t) => t.stop());   // the mic is off whenever live is off
  if (lv.audio) lv.audio.srcObject = null;
  Object.assign(lv, { call: null, pc: null, dc: null, mic: null, audio: null, micLevel: null, outLevel: null,
    speaking: false, responding: false, wantResponse: false, hangupAfterReply: null, muted: false });
  lv.tools.clear();
  keepAwake(false);
  $("live-panel").hidden = true;
  $("live-mute").textContent = "🎙 Mute";
  $("live-start").classList.remove("on");
  $("live-start").textContent = "〰 Live";
  liveState("off");
}

// ---- the Realtime conversation -----------------------------------------------------------------

function send(obj) {
  if (lv.dc && lv.dc.readyState === "open") lv.dc.send(JSON.stringify(obj));
}

function askForReply() {
  if (lv.responding || lv.tools.size) { lv.wantResponse = true; return; }  // one reply at a time
  lv.responding = true;
  send({ type: "response.create" });
  refreshLiveState();
}

function onRealtime(ev) {
  switch (ev.type) {
    case "input_audio_buffer.speech_started":
      lv.lastActivity = Date.now();
      if (!lv.tools.size) lv.wantResponse = false;  // a progress line that was waiting never comes back
      talking(true);  // the narrator drops what was waiting
      break;  // the server cuts its own reply off (barge-in); a running task is never touched
    case "input_audio_buffer.speech_stopped":
      lv.stopAt = performance.now();
      talking(false);
      break;
    case "conversation.item.input_audio_transcription.completed":
      if (ev.transcript && ev.transcript.trim()) transcript(ev.transcript.trim(), "you");
      if (ev.usage) heartbeat({ transcription: ev.usage });
      break;
    case "response.created":
      lv.responding = true;
      refreshLiveState();
      break;
    case "output_audio_buffer.started":
      lv.speaking = true;
      lv.lastActivity = Date.now();
      if (lv.stopAt) {
        const ms = Math.round(performance.now() - lv.stopAt);
        lv.latencies.push(ms);
        console.info(`live: first audio ${ms} ms after you stopped talking`);
        lv.stopAt = 0;
      }
      refreshLiveState();
      break;
    case "output_audio_buffer.stopped":
    case "output_audio_buffer.cleared":
      lv.speaking = false;
      lv.lastActivity = Date.now();
      refreshLiveState();
      if (lv.hangupAfterReply && !lv.responding) hangUp(lv.hangupAfterReply);
      break;
    case "response.output_audio_transcript.done":
      if (ev.transcript) transcript(ev.transcript, "saarthi");
      break;
    case "response.function_call_arguments.done":
      lv.tools.set(ev.call_id, runTool(ev.name, ev.arguments, ev.call_id));
      break;
    case "response.done": {
      lv.responding = false;
      const usage = ev.response && ev.response.usage;
      if (usage) heartbeat({ usage });
      const pending = [...lv.tools.values()];
      if (pending.length) {
        Promise.all(pending).then(() => { lv.tools.clear(); lv.wantResponse = false; askForReply(); });
      } else if (lv.wantResponse) {
        lv.wantResponse = false;
        askForReply();
      } else if (lv.hangupAfterReply && !lv.speaking) {
        hangUp(lv.hangupAfterReply);
      }
      refreshLiveState();
      break;
    }
    case "error":
      console.warn("realtime error", ev.error);
      if (ev.error && ev.error.code !== "response_cancel_not_active") transcript(`(${ev.error.message || "error"})`, "note");
      break;
  }
}

// The four tools, on the endpoints the buttons use. Whatever the Mac answers is what the model hears.
async function runTool(name, rawArgs, callId) {
  let args = {};
  try { args = JSON.parse(rawArgs || "{}"); } catch (_) { /* empty */ }
  let out;
  try {
    if (name === "run_task") {
      out = (await api("/api/task", { task: args.task || "", when: args.when || "now", via: "live",
        auto: $("auto").checked })).data;
      if (out.ok) transcript(out.queued ? `Next: ${args.task}` : `Task: ${args.task}`, "note");
    } else if (name === "stop_task") {
      out = (await api("/api/stop", { via: "live" })).data;
    } else if (name === "answer_approval") {
      out = (await api("/api/answer", { pending: args.id, approved: !!args.approved, reason: args.reason || "",
        via: "voice", live: true })).data;
    } else if (name === "status") {
      const r = await api("/api/state");
      out = r.status === 200 ? r.data.live.status : { ok: false, error: "can't reach the Mac" };
    } else {
      out = { ok: false, error: `unknown tool ${name}` };
    }
  } catch (_) {
    out = { ok: false, error: "The Mac didn't answer. Check the connection." };
  }
  send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: callId, output: JSON.stringify(out) } });
  lv.lastActivity = Date.now();
}

// ---- engine events: notes for the model, and calls that end elsewhere --------------------------

window.liveEvent = (ev) => {
  if (!lv.call) return;
  if (ev.type === "live") {
    // Starting live on the Mac ends it here, so two voices never talk over each other.
    if ((ev.on && ev.call !== lv.call) || (!ev.on && ev.call === lv.call)) {
      hangUp(ev.reason === "cap" ? "cap" : ev.reason === "lost" ? "lost" : "moved", false);
    }
    return;
  }
  if (ev.type === "live_note" && ev.call === lv.call && fresh(ev)) {
    send({ type: "conversation.item.create",
      item: { type: "message", role: "system", content: [{ type: "input_text", text: ev.text }] } });
    if (ev.hangup) lv.hangupAfterReply = ev.hangup;
    if (ev.respond) askForReply();
    lv.lastActivity = Date.now();
  }
  if (ev.type === "confirm" && ev.risk && fresh(ev)) earcon("tap");
  if (["confirm", "answered", "task_start", "task_end"].includes(ev.type)) setTimeout(refreshLiveState, 50);
};

// ---- buttons -----------------------------------------------------------------------------------

window.setupLive = (s) => {
  const btn = $("live-start");
  if (!s.live || !micSupported() || !window.RTCPeerConnection) return;
  btn.hidden = false;
  if (!s.live.available) {
    btn.disabled = true;
    btn.title = "Live voice needs an OpenAI API key on the Mac.";
  }
  btn.onclick = () => (lv.call ? hangUp() : liveStart());
};

$("live-hangup").onclick = () => hangUp();
$("live-mute").onclick = () => {
  if (!lv.mic) return;
  lv.muted = !lv.muted;
  lv.mic.getAudioTracks().forEach((t) => { t.enabled = !lv.muted; });
  $("live-mute").textContent = lv.muted ? "🎙 Unmute" : "🎙 Mute";
  refreshLiveState();
};
$("live-panel").addEventListener("click", (e) => { if (e.target.tagName !== "BUTTON") window.scrollTo(0, 0); });

// iOS stops the microphone when the phone locks or Safari goes to the background: end cleanly
// instead of leaving a call that hears nothing. Elsewhere the call goes on in the background.
const IOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
document.addEventListener("visibilitychange", () => {
  if (document.hidden && lv.call && IOS) hangUp("hidden");
  else if (!document.hidden && lv.call && navigator.wakeLock && !lv.wake) keepAwake(true);
});
window.addEventListener("pagehide", () => { if (lv.call) hangUp("hidden"); });
