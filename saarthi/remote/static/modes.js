// saarthi phone page: the three modes (saarthi/modes.py), the one-time card, Screen control's
// step-by-step screenshots, and the "Switch to Screen control" offer when the Mac asks for app
// permission. Loaded after app.js and live.js; it sees every event through window.liveEvent.
// Server text is only ever inserted with textContent.
"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const m = {
    mode: "fast", modes: [], card: null, running: false, task: null, taskMode: null,
    liveByUs: false, frames: [], lastTask: null, opts: {},
  };

  async function post(path, body) {
    const r = await fetch(path, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Saarthi": "1" }, body: JSON.stringify(body),
    });
    let data = {};
    try { data = await r.json(); } catch (_) { /* empty */ }
    return { status: r.status, data };
  }

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  const nameOf = (id) => (m.modes.find((x) => x.id === id) || {}).name || id;

  // ---- the chip and the sheet ------------------------------------------------------------------

  const chip = el("button", "mode-chip");
  chip.type = "button";
  chip.title = "How Saarthi works on the Mac";
  chip.setAttribute("aria-haspopup", "dialog");

  const sheet = el("dialog", "mode-sheet");
  sheet.setAttribute("aria-label", "How Saarthi works");

  function renderChip() {
    chip.textContent = `${nameOf(m.mode)} ▾`;
    chip.dataset.mode = m.mode;
  }

  function renderSheet() {
    sheet.textContent = "";
    sheet.append(el("h2", null, "How Saarthi works"));
    sheet.append(el("p", "muted", "For tasks from this phone. The Mac keeps its own setting."));
    for (const x of m.modes) {
      const b = el("button", `mode-option${x.id === m.mode ? " on" : ""}`);
      b.type = "button";
      b.setAttribute("aria-pressed", x.id === m.mode ? "true" : "false");
      const head = el("span", "mode-name", x.name);
      if (x.recommended) head.append(el("small", null, " recommended on the phone"));
      b.append(head, el("span", "mode-why", x.why));
      b.onclick = () => choose(x.id);
      sheet.append(b);
    }
    const close = el("button", "secondary", "Close");
    close.type = "button";
    close.onclick = () => sheet.close();
    sheet.append(close);
  }

  async function choose(mode) {
    const r = await post("/api/mode", { mode }).catch(() => null);
    if (r && r.status === 200) apply(r.data);
    if (sheet.open) sheet.close();
  }

  chip.onclick = () => {
    renderSheet();
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute("open", "");
  };
  sheet.addEventListener("click", (e) => { if (e.target === sheet) sheet.close(); });  // tap outside

  // ---- the one-time card -------------------------------------------------------------------------

  const card = el("section", "card mode-card");
  card.hidden = true;

  function renderCard() {
    card.textContent = "";
    if (!m.card) { card.hidden = true; return; }
    card.append(el("p", null, m.card));
    const row = el("div", "row");
    const use = el("button", "primary", "Use Screen control");
    const keep = el("button", "secondary", `Keep ${nameOf(m.mode)}`);
    use.type = keep.type = "button";
    use.onclick = () => choose("screen");
    keep.onclick = async () => {
      const r = await post("/api/mode", { card: "seen" }).catch(() => null);
      if (r && r.status === 200) apply(r.data);
    };
    row.append(use, keep);
    card.append(row);
    card.hidden = false;
  }

  function apply(s) {
    if (!s || !s.modes) return;
    m.modes = s.modes;
    m.mode = s.mode || "fast";
    m.card = s.mode_card || null;
    renderChip();
    renderCard();
  }

  // ---- Screen control: live view during the task, and an annotated screenshot per step ---------

  const steps = el("section", "card frames");
  steps.hidden = true;
  const stepsHead = el("div", "row space");
  const stepsTitle = el("h3", null, "Step by step");
  const stepsNote = el("span", "muted");
  stepsHead.append(stepsTitle, stepsNote);
  const big = el("img", "frame-big");
  big.alt = "What Saarthi saw and did at this step";
  const caption = el("p", "frame-caption");
  const strip = el("ol", "frame-strip");
  steps.append(stepsHead, big, caption, strip);

  function showFrame(f) {
    big.src = f.url;
    caption.textContent = `Step ${f.n}${f.caption ? ` · ${f.caption}` : ""}`;
    for (const li of strip.children) li.classList.toggle("on", li.dataset.n === String(f.n));
  }

  function onFrame(ev) {
    const f = { url: ev.url, n: ev.n, caption: ev.caption || "" };
    m.frames.push(f);
    const li = el("li");
    li.dataset.n = String(f.n);
    const img = el("img");
    img.src = f.url;
    img.alt = `Step ${f.n}`;
    img.loading = "lazy";
    img.onerror = () => li.remove();  // the Mac keeps the last 40
    li.append(img);
    li.onclick = () => showFrame(f);
    strip.append(li);
    stepsNote.textContent = `${m.frames.length} screenshot${m.frames.length === 1 ? "" : "s"}`;
    showFrame(f);
    steps.hidden = false;
  }

  function resetFrames() {
    m.frames = [];
    strip.textContent = "";
    big.removeAttribute("src");
    caption.textContent = "";
    stepsNote.textContent = "";
    steps.hidden = true;
  }

  function setLiveView(on) {
    const box = byId("live");
    if (!box || box.disabled) return;
    if (on && !box.checked) {
      box.checked = true;
      box.dispatchEvent(new Event("change"));
      m.liveByUs = true;
    } else if (!on && m.liveByUs) {
      m.liveByUs = false;
      if (box.checked) {
        box.checked = false;
        box.dispatchEvent(new Event("change"));
      }
    }
  }

  // ---- "Switch to Screen control" when the Mac asks for (or refuses) app permission ----------

  const perm = el("section", "card prompt permission-card");
  perm.hidden = true;

  async function switchToScreen(btn, err) {
    btn.disabled = true;
    let r = await post("/api/switch", { mode: "screen" }).catch(() => null);
    if (r && r.status === 409 && m.lastTask) {  // it already ended: run it again in Screen control
      r = await post("/api/task", { ...m.opts, task: m.lastTask, mode: "screen", via: "switch" }).catch(() => null);
    }
    if (r && r.status === 200) {
      perm.hidden = true;
      return;
    }
    btn.disabled = false;
    err.textContent = (r && r.data && r.data.error) || "Couldn't reach the Mac.";
    err.hidden = false;
  }

  function showPermission(text, app, asking) {
    perm.textContent = "";
    perm.append(el("p", "approval-heading", asking ? "The Mac is waiting" : "Permission needed"));
    perm.append(el("h3", null, text));
    if (!asking) {
      perm.append(el("p", "muted",
        `On the Mac: System Settings → Privacy & Security → Automation → Saarthi → ${app}.`));
    }
    const err = el("p", "answer-error");
    err.setAttribute("role", "alert");
    err.hidden = true;
    const row = el("div", "row");
    const sw = el("button", "primary", m.running ? "Switch to Screen control" : "Run it in Screen control");
    const no = el("button", "secondary", "Dismiss");
    sw.type = no.type = "button";
    sw.onclick = () => switchToScreen(sw, err);
    no.onclick = () => { perm.hidden = true; };
    row.append(sw, no);
    perm.append(row, err);
    perm.hidden = false;
    if (navigator.vibrate) navigator.vibrate(120);
  }

  // ---- events ----------------------------------------------------------------------------------

  function receiptLine(s) {
    const r = byId("result-receipt");
    if (!r || !s.receipt) return;
    // the mode's own receipt ("Screen control · 6 steps · 48 s") first, then the rest
    const rest = r.textContent;
    r.textContent = rest ? `${s.receipt} — ${rest}` : s.receipt;
  }

  // the stream replays recent events on load: only new ones turn live view on or ask anything
  const fresh = (ev) => !ev.ts || Date.now() / 1000 - ev.ts < 10;

  function onEvent(ev) {
    switch (ev.type) {
      case "task_start":
        m.running = true;
        m.lastTask = ev.task;
        m.taskMode = null;
        perm.hidden = true;
        resetFrames();
        break;
      case "mode":  // the mode this task runs in, before its first step
        m.taskMode = ev.mode;
        if (ev.mode === "screen" && m.running && fresh(ev)) {
          setLiveView(true);
          }
        break;
      case "frame":
        if (m.running) onFrame(ev);
        break;
      case "permission":
        if (m.running && fresh(ev)) showPermission(ev.text, ev.app, ev.state === "asking");
        break;
      case "task_end": {
        m.running = false;
        const s = ev.summary || {};
        setLiveView(false);
        receiptLine(s);
        if (s.permission && s.mode !== "screen" && fresh(ev)) {
          showPermission(`Saarthi needs permission to control ${s.permission}.`, s.permission, false);
        } else {
          perm.hidden = true;
        }
        break;
      }
    }
  }

  const previous = window.liveEvent;
  window.liveEvent = (ev) => {
    try { onEvent(ev); } catch (e) { console.error(e); }
    if (previous) previous(ev);
  };

  // remember the composer's options, for "Run it in Screen control" after a task has ended
  const form = byId("task-form");
  if (form) {
    form.addEventListener("submit", () => {
      m.opts = { auto: !!(byId("auto") || {}).checked, dry_run: !!(byId("dry") || {}).checked };
    }, true);
  }

  // ---- placing it on the page -----------------------------------------------------------------

  async function mount() {
    const right = document.querySelector("header .right");
    if (right) right.prepend(chip);
    document.body.append(sheet);
    if (form) form.before(card);
    const prompts = byId("prompts");
    if (prompts) prompts.after(perm, steps);
    const r = await fetch("/api/state", { credentials: "same-origin" }).catch(() => null);
    if (!r || !r.ok) { chip.hidden = true; return; }  // not paired yet: app.js shows pairing
    const s = await r.json().catch(() => null);
    apply(s);
    m.running = !!(s && s.running);
    if (s && s.task) m.lastTask = s.task;
  }

  // after pairing, app.js reloads the page, so this runs once with a session
  mount();
})();
