// macpilot phone page. Server text is only ever inserted with textContent (never innerHTML).
"use strict";

const $ = (id) => document.getElementById(id);
const state = { running: false, prompts: new Map(), live: null, shotUrl: null, es: null };

async function api(path, body) {
  const opts = body === undefined
    ? { credentials: "same-origin" }
    : { method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Macpilot": "1" }, body: JSON.stringify(body) };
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
  document.title = on ? "(!) macpilot" : "macpilot";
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
    node.querySelector(".label").textContent = ev.label;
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

// ---- voice (where the browser supports it; the keyboard's dictation key always works) --------

function setupMic() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return;
  const mic = $("mic");
  mic.hidden = false;
  let rec = null;
  mic.onclick = () => {
    if (rec) { rec.stop(); return; }
    rec = new SR();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    const before = $("task").value ? $("task").value.trim() + " " : "";
    rec.onresult = (e) => {
      $("task").value = before + Array.from(e.results).map((r) => r[0].transcript).join("");
    };
    rec.onend = () => { rec = null; mic.textContent = "🎤 Speak"; };
    rec.onerror = (e) => log(`voice: ${e.error}`, "err");
    mic.textContent = "● Listening… tap to stop";
    rec.start();
  };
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
  if (!task) return;
  $("run").disabled = true;
  const r = await api("/api/task", { task, auto: $("auto").checked, dry_run: $("dry").checked });
  if (r.status === 200) $("task").value = "";
  else { log(`not started: ${r.data.error || r.status}`, "err"); $("run").disabled = state.running; }
};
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

setupMic();
start();
