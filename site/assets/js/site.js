/* Saarthi site: theme, tabs, copy, video slots and the animated mock-ups. No dependencies. */
"use strict";

/* ------------------------------------------------------------------------------------------
   VIDEOS: when a real recording exists, set its slot to the file's base name in assets/video/.
   That's the one-line swap. For hero: "hero" the page loads
     assets/video/hero.webm, hero.mp4  (muted loop)     assets/video/hero.jpg  (poster)
     assets/video/hero.vtt             (captions)       assets/video/hero-full.mp4 (with sound; optional)
   See VIDEOS.md for the shot list and the ffmpeg commands.
   ------------------------------------------------------------------------------------------ */
const VIDEOS = {
  hero: null,    // the phone-to-Mac story
  phone: null,   // from your phone, anywhere
  ladder: null,  // the route ladder / receipt
  talk: null,    // live voice
  charge: null,  // countdown, approval, stop
};
const HAS_FULL = { hero: true };  // slots that also have a -full.mp4 with sound

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");

/* ---------- theme ---------- */
(function theme() {
  const btn = $("#theme-btn");
  const root = document.documentElement;
  const sysDark = matchMedia("(prefers-color-scheme: dark)");
  const current = () => root.dataset.theme || (sysDark.matches ? "dark" : "light");
  const label = () => btn.setAttribute("aria-label", current() === "dark" ? "Switch to light theme" : "Switch to dark theme");
  label();
  sysDark.addEventListener("change", label);
  btn.addEventListener("click", () => {
    const next = current() === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (_) { /* private mode */ }
    label();
  });
})();

/* ---------- scroll progress: the route travelled ---------- */
(function progress() {
  const bar = $(".route-progress span");
  let queued = false;
  const update = () => {
    queued = false;
    const max = document.documentElement.scrollHeight - innerHeight;
    bar.style.setProperty("--p", max > 0 ? Math.min(1, scrollY / max).toFixed(4) : 0);
  };
  addEventListener("scroll", () => { if (!queued) { queued = true; requestAnimationFrame(update); } }, { passive: true });
  update();
})();

/* ---------- copy buttons ---------- */
$$(".copy").forEach((b) => b.addEventListener("click", async () => {
  const text = $("#" + b.dataset.copy).innerText;
  try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch (_) { b.textContent = "Select and copy"; }
  setTimeout(() => { b.textContent = "Copy"; }, 1800);
}));

/* ---------- video slots ---------- */
function mountVideo(slot, name) {
  const base = `assets/video/${name}`;
  const wrap = document.createElement("div");
  wrap.className = "vvideo";
  const v = document.createElement("video");
  Object.assign(v, { muted: true, loop: true, playsInline: true, preload: "none", poster: `${base}.jpg` });
  v.setAttribute("muted", ""); v.setAttribute("playsinline", "");
  const mock = slot.querySelector("[aria-label]");
  v.setAttribute("aria-label", mock ? mock.getAttribute("aria-label").replace(/^Animated demo: /, "Video: ") : "Demo video");
  for (const [ext, type] of [["webm", "video/webm"], ["mp4", "video/mp4"]]) {
    const s = document.createElement("source"); s.src = `${base}.${ext}`; s.type = type; v.append(s);
  }
  const tr = document.createElement("track");
  Object.assign(tr, { kind: "captions", src: `${base}.vtt`, srclang: "en", label: "English" });
  v.append(tr);
  wrap.append(v);
  const btn = document.createElement("button");
  btn.type = "button"; btn.className = "watch"; btn.textContent = "▶ Watch with sound";
  btn.addEventListener("click", () => openFull(HAS_FULL[name] ? `${base}-full.mp4` : `${base}.mp4`, `${base}.vtt`));
  wrap.append(btn);
  slot.replaceChildren(wrap);
  const fig = slot.closest("figure");
  if (fig) { const c = fig.querySelector("figcaption"); if (c) c.textContent = ""; }
  // Plays only while on screen (and never by itself for reduced motion).
  new IntersectionObserver(([e]) => {
    if (e.isIntersecting && !reduceMotion.matches) { v.preload = "auto"; v.play().catch(() => {}); } else v.pause();
  }, { threshold: 0.35 }).observe(v);
}
function openFull(src, vtt) {
  const d = $("#video-dialog"), v = $("video", d);
  v.replaceChildren();
  const s = document.createElement("source"); s.src = src; s.type = "video/mp4"; v.append(s);
  const tr = document.createElement("track"); Object.assign(tr, { kind: "captions", src: vtt, srclang: "en", label: "English", default: true }); v.append(tr);
  v.load(); d.showModal(); v.play().catch(() => {});
  d.addEventListener("close", () => v.pause(), { once: true });
}
$$(".vslot").forEach((slot) => { const n = VIDEOS[slot.dataset.video]; if (n) mountVideo(slot, n); });

/* ---------- the demo player: pausable time, runs only on screen ---------- */
class Player {
  constructor(el, script) {
    this.el = el; this.script = script;
    this.visible = false; this.userPaused = reduceMotion.matches; this.waiters = [];
    this.started = false;
    new IntersectionObserver(([e]) => { this.visible = e.isIntersecting; this.sync(); }, { threshold: 0.2 }).observe(el);
    document.addEventListener("visibilitychange", () => this.sync());
    // Until it starts (or for reduced motion, for good) show a finished frame, never a blank one.
    // The hero starts at once, so it skips this to avoid flashing its last frame.
    if (reduceMotion.matches || el.dataset.demo !== "hero") script.final(el);
  }
  get live() { return this.visible && !this.userPaused && !document.hidden; }
  sync() {
    this.el.classList.toggle("paused-anim", !this.live);
    if (this.live) {
      if (!this.started) { this.started = true; this.loop(); }
      const w = this.waiters; this.waiters = []; w.forEach((f) => f());
    }
  }
  setPaused(p) { this.userPaused = p; this.sync(); }
  async gate() { while (!this.live) await new Promise((r) => this.waiters.push(r)); }
  async sleep(ms) {
    let left = ms;
    while (left > 0) {
      await this.gate();
      const t0 = performance.now();
      await new Promise((r) => setTimeout(r, Math.min(left, 120)));
      left -= performance.now() - t0;
    }
  }
  async frame() { await this.gate(); return new Promise((r) => requestAnimationFrame(r)); }
  async loop() {
    for (;;) {
      await this.gate();
      this.script.reset(this.el);
      await this.script.run(this.el, this);
      await this.sleep(1800);
    }
  }
}

const players = {};
function register(name, script) {
  const el = $(`[data-demo="${name}"]`);
  if (!el || !el.isConnected) return;
  players[name] = new Player(el, script);
}

/* Pause / Play buttons (WCAG 2.2.2). For reduced motion they start as Play. */
function wireToggle(btn, player) {
  const render = () => { btn.textContent = player.userPaused ? "Play" : "Pause"; btn.setAttribute("aria-pressed", String(player.userPaused)); };
  render();
  btn.addEventListener("click", () => { player.setPaused(!player.userPaused); render(); });
}

/* ---------- helpers ---------- */
async function typeInto(p, el, text, cps = 34) {
  el.textContent = "";
  for (const ch of text) { el.textContent += ch; await p.sleep(1000 / cps); }
}
function press(el) { el.classList.add("press"); setTimeout(() => el.classList.remove("press"), 220); }
function relBox(el, root) {
  const a = el.getBoundingClientRect(), b = root.getBoundingClientRect();
  return { x: a.left - b.left, y: a.top - b.top, w: a.width, h: a.height, cx: a.left - b.left + a.width / 2, cy: a.top - b.top + a.height / 2 };
}

/* ============================== HERO ============================== */
const hero = {
  steps: [],
  q(el, s) { return el.querySelector(s); },
  reset(el) {
    const q = (s) => el.querySelector(s);
    q(".p-typed").textContent = "";
    q(".phone-ui").classList.remove("sent");
    q(".p-steps").replaceChildren();
    q(".p-prompt").classList.remove("show");
    q(".p-result").classList.remove("show");
    q(".mail").classList.remove("show", "gone");
    for (const s of [".mail-to", ".mail-subj", ".mail-text"]) q(s).textContent = "";
    q(".chip-file").classList.remove("show");
    q(".ov-pill").classList.remove("show");
    q(".ov-box").classList.remove("show");
    q(".rider").classList.remove("show");
    q(".rider-badge").className = "rider-badge";
    q(".trail").classList.remove("fade");
    q(".trail .route").setAttribute("d", ""); q(".trail .ink").setAttribute("d", "");
    q(".file.target").classList.remove("on");
    q(".sent-toast").classList.remove("show");
    q(".p-mac").textContent = "Finder";
  },
  addStep(el, text, state = "run") {
    const li = document.createElement("li");
    li.className = state;
    const i = document.createElement("i"); i.textContent = state === "ok" ? "✓" : "◌";
    li.append(i, document.createTextNode(text));
    el.querySelector(".p-steps").append(li);
    return li;
  },
  done(li) { li.className = "ok"; li.firstChild.textContent = "✓"; },
  pill(el, text) { const p = el.querySelector(".ov-pill"); if (text) { p.textContent = text; p.classList.add("show"); } else p.classList.remove("show"); },
  box(el, target, label) {
    const desk = el.querySelector(".desk"), b = el.querySelector(".ov-box");
    if (!target) { b.classList.remove("show"); return; }
    const r = relBox(target, desk), pad = 4;
    Object.assign(b.style, { left: `${r.x - pad}px`, top: `${r.y - pad}px`, width: `${r.w + pad * 2}px`, height: `${r.h + pad * 2}px` });
    b.querySelector("span").textContent = label || "";
    b.classList.add("show");
  },
  ripple(el, x, y) {
    const r = el.querySelector(".ripple");
    Object.assign(r.style, { left: `${x}px`, top: `${y}px` });
    r.classList.remove("go"); void r.offsetWidth; r.classList.add("go");
  },
  placeRider(el, x, y) {
    const r = el.querySelector(".rider"), b = el.querySelector(".rider-badge");
    r.style.left = `${x}px`; r.style.top = `${y}px`;
    b.style.left = `${x}px`; b.style.top = `${y}px`;
  },
  // The chosen route appears as a gold dashed line; the pony rides it and leaves the blue overlay trail.
  async glide(el, p, from, to, ms) {
    const desk = el.querySelector(".desk"), svg = el.querySelector(".trail");
    const W = desk.clientWidth, H = desk.clientHeight;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    svg.classList.remove("fade");
    const route = svg.querySelector(".route"), ink = svg.querySelector(".ink");
    const bow = Math.min(W, H) * 0.22;
    const d = `M${from.x},${from.y} C${from.x - bow},${from.y + bow * 0.4} ${to.x + bow * 1.2},${to.y - bow * 1.1} ${to.x},${to.y}`;
    route.setAttribute("d", d); ink.setAttribute("d", "");
    const len = route.getTotalLength();
    this.placeRider(el, from.x, from.y);
    el.querySelector(".rider").classList.add("show");
    await p.sleep(350);
    let t = 0, last = performance.now(), pts = [];
    while (t < ms) {
      await p.frame();
      const now = performance.now(); t += Math.min(50, now - last); last = now;
      const k = Math.min(1, t / ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      const pt = route.getPointAtLength(e * len);
      pts.push(`${pt.x.toFixed(1)},${pt.y.toFixed(1)}`);
      ink.setAttribute("d", "M" + pts.join(" L"));
      this.placeRider(el, pt.x, pt.y);
    }
  },
  async run(el, p) {
    const q = (s) => el.querySelector(s);
    const desk = q(".desk");
    await p.sleep(500);
    await typeInto(p, q(".p-typed"), "find the project report and email it to Rahul", 26);
    await p.sleep(350);
    press(q(".p-run"));
    await p.sleep(300);
    q(".p-typed").textContent = "";
    q(".phone-ui").classList.add("sent");

    let s1 = this.addStep(el, "Finding the project report");
    this.pill(el, "Finding the project report");
    const W = desk.clientWidth;
    const start = { x: W * 0.9, y: desk.clientHeight * 0.06 };
    const file = relBox(q(".file.target"), desk);
    await this.glide(el, p, start, { x: file.cx, y: file.cy }, 1500);
    this.ripple(el, file.cx, file.cy);
    q(".file.target").classList.add("on");
    this.box(el, q(".file.target"), "Project-Report.pdf");
    await p.sleep(800);
    this.done(s1);
    this.box(el, null);
    q(".trail").classList.add("fade");

    const s2 = this.addStep(el, "Writing the email to Rahul");
    this.pill(el, "Writing the email to Rahul");
    q(".p-mac").textContent = "Mail";
    q(".mail").classList.add("show");
    await p.sleep(450);
    await typeInto(p, q(".mail-to"), "Rahul Verma", 30);
    await typeInto(p, q(".mail-subj"), "Project report", 30);
    q(".chip-file").classList.add("show");
    await typeInto(p, q(".mail-text"), "Hi Rahul, here's the project report. Talk soon.", 42);
    const send = relBox(q(".send"), desk);
    await this.glide(el, p, { x: file.cx, y: file.cy }, { x: send.cx, y: send.cy }, 1200);
    this.box(el, q(".send"), "Send");
    this.done(s2);

    // Waits for the phone: a risky step needs a tap.
    q(".rider-badge").className = "rider-badge wait";
    this.pill(el, "Waiting for your OK");
    q(".p-prompt").classList.add("show");
    await p.sleep(1700);
    const tap = q(".p-prompt .tap");
    tap.classList.remove("go"); void tap.offsetWidth; tap.classList.add("go");
    await p.sleep(250);
    press(q(".p-allow"));
    await p.sleep(400);
    q(".p-prompt").classList.remove("show");

    const s3 = this.addStep(el, "Sending the email");
    this.ripple(el, send.cx, send.cy);
    this.box(el, null);
    q(".rider-badge").className = "rider-badge";
    await p.sleep(350);
    q(".mail").classList.add("gone");
    q(".trail").classList.add("fade");
    this.pill(el, "Sent");
    q(".sent-toast").classList.add("show");
    q(".rider-badge").className = "rider-badge done";
    this.done(s3);
    await p.sleep(300);
    q(".phone-ui").classList.remove("sent");
    q(".p-result").classList.add("show");
    await p.sleep(3600);
    this.pill(el, null);
  },
  final(el) {
    this.reset(el);
    const q = (s) => el.querySelector(s);
    for (const t of ["Finding the project report", "Writing the email to Rahul", "Sending the email"]) this.addStep(el, t, "ok");
    q(".p-result").classList.add("show");
    q(".file.target").classList.add("on");
    q(".sent-toast").classList.add("show");
    q(".mail").classList.add("show");
    q(".mail-to").textContent = "Rahul Verma"; q(".mail-subj").textContent = "Project report";
    q(".mail-text").textContent = "Hi Rahul, here's the project report. Talk soon.";
    q(".chip-file").classList.add("show");
    q(".p-mac").textContent = "Mail";
    requestAnimationFrame(() => {
      const desk = q(".desk"), s = relBox(q(".send"), desk);
      this.placeRider(el, s.cx, s.cy);
      q(".rider").classList.add("show");
      q(".rider-badge").className = "rider-badge done";
    });
  },
};
register("hero", hero);

/* ============================== PHONE CARD ============================== */
register("phone", {
  reset(el) { this.show(el, "run"); },
  show(el, name) {
    $$(".scene", el).forEach((s) => s.classList.toggle("on", s.dataset.scene === name));
    $$(".scene-tabs li", el).forEach((s) => s.classList.toggle("on", s.dataset.scene === name));
  },
  async run(el, p) {
    for (const name of ["run", "approve", "watch", "hear"]) {
      this.show(el, name);
      if (name === "approve") {
        await p.sleep(1600);
        const tap = $(".scene.on .tap", el); tap.classList.remove("go"); void tap.offsetWidth; tap.classList.add("go");
        await p.sleep(250); press($(".scene.on .p-allow", el));
        await p.sleep(1600);
      } else await p.sleep(3200);
    }
  },
  final(el) { this.show(el, "approve"); },
});

/* ============================== LADDER ============================== */
register("ladder", {
  tasks: [
    { text: "volume 30", rung: 1, receipt: "rules · 0.4 s · no AI · no screenshots" },
    { text: "make a note called Groceries", rung: 3, receipt: "planner · reads the app · no screenshots" },
    { text: "draw a cat in Excalidraw", rung: 5, receipt: "screen · screenshots + mouse, for drawing" },
  ],
  reset(el) {
    $$(".ladder li", el).forEach((li) => { li.className = ""; });
    $$(".receipt", el).forEach((r) => r.classList.remove("show"));
  },
  async run(el, p) {
    for (const t of this.tasks) {
      this.reset(el);
      $(".tc-text", el).textContent = t.text;
      await p.sleep(700);
      for (const li of $$(".ladder li", el)) {
        const n = +li.dataset.rung;
        li.className = "check";
        await p.sleep(n === t.rung ? 380 : 300);
        if (n === t.rung) { li.className = "lit"; break; }
        li.className = "dim";
      }
      $$(".ladder li", el).forEach((li) => { if (+li.dataset.rung > t.rung) li.className = "dim"; });
      $(".r-good", el).textContent = t.receipt;
      $(".receipt.good", el).classList.add("show");
      await p.sleep(400);
      $(".receipt.slow", el).classList.add("show");
      await p.sleep(2600);
    }
  },
  final(el) {
    this.reset(el);
    $(".tc-text", el).textContent = this.tasks[0].text;
    $$(".ladder li", el).forEach((li) => { li.className = li.dataset.rung === "1" ? "lit" : "dim"; });
    $(".r-good", el).textContent = this.tasks[0].receipt;
    $$(".receipt", el).forEach((r) => r.classList.add("show"));
  },
});

/* ============================== TALK ============================== */
register("talk", {
  script: [
    ["listening", "you", "read my first 3 unread emails"],
    ["speaking", "saarthi", "Sure."],
    ["working on the task", "saarthi", "Getting your inbox."],
    ["speaking", "saarthi", "First one's from City Library, about your renewal."],
    ["listening", "you", "reply to the second one saying I'll call tomorrow"],
    ["thinking", "meant", "→ reply to Priya Shah: I'll call tomorrow"],
    ["waiting for your tap", "saarthi", "This one needs a tap; it's on your screen."],
    ["listening", "you", "volume to 40"],
    ["listening", "you", "a little more"],
    ["speaking", "meant", "→ volume 50 · no AI"],
  ],
  reset(el) { $(".chat", el).replaceChildren(); this.state(el, "listening"); },
  state(el, s) { const pill = $(".live-pill", el); pill.dataset.s = s; $(".lp-state", pill).textContent = s; },
  add(el, who, text) {
    const ol = $(".chat", el), li = document.createElement("li");
    li.className = who; li.textContent = text; ol.append(li);
    while (ol.children.length > 5) ol.firstElementChild.remove();
  },
  async run(el, p) {
    for (const [s, who, text] of this.script) {
      this.state(el, s);
      await p.sleep(who === "you" ? 900 : 700);
      this.add(el, who, text);
      await p.sleep(who === "meant" ? 900 : 1300);
    }
    await p.sleep(1500);
  },
  final(el) {
    this.reset(el);
    for (const [, who, text] of this.script.slice(3, 7)) this.add(el, who, text);
    this.state(el, "waiting for your tap");
  },
});

/* ============================== IN CHARGE ============================== */
register("charge", {
  reset(el) {
    const cd = $(".countdown-bar", el);
    cd.classList.remove("on"); cd.style.setProperty("--cd", 1);
    $(".cd-text", el).innerHTML = 'Heard you. Running in <b class="cd-n">3</b> s…';
    $(".ask", el).classList.remove("on");
  },
  async run(el, p) {
    const cd = $(".countdown-bar", el);
    cd.classList.add("on");
    for (let n = 3; n >= 1; n--) {
      $(".cd-n", el).textContent = n;
      for (let k = 0; k < 10; k++) { cd.style.setProperty("--cd", ((n - 1) + (10 - k) / 10) / 3); await p.sleep(n === 1 && k === 5 ? 0 : 100); if (n === 1 && k === 5) break; }
    }
    press($(".mbtn", cd));
    $(".cd-text", el).textContent = "Cancelled. Nothing ran.";
    await p.sleep(1600);
    cd.classList.remove("on");
    $(".ask", el).classList.add("on");
    await p.sleep(2200);
    press($(".ask .mbtn.primary", el));
    await p.sleep(900);
    press($(".stop-btn", el));
    await p.sleep(1600);
  },
  final(el) { this.reset(el); $(".countdown-bar", el).classList.add("on"); $(".ask", el).classList.add("on"); },
});

$$(".demo-toggle").forEach((b) => { const pl = players[b.dataset.for]; if (pl) wireToggle(b, pl); });
/* Small demos get a pause button too. */
for (const name of ["phone", "ladder", "talk", "charge"]) {
  const pl = players[name]; if (!pl) continue;
  const cap = document.createElement("p"); cap.className = "demo-cap";
  const b = document.createElement("button"); b.type = "button"; b.className = "demo-toggle";
  cap.append("Mock-up with made-up data.", b);
  pl.el.after(cap);
  wireToggle(b, pl);
}

/* ============================== TABS ============================== */
$$("[data-tabs]").forEach((root) => {
  const tabs = $$('[role="tab"]', root);
  const animateLog = (panel) => {
    const log = $(".log", panel);
    if (!log || reduceMotion.matches) return;
    const items = $$("li", log);
    log.classList.add("anim");
    items.forEach((li) => li.classList.remove("in"));
    items.forEach((li, i) => setTimeout(() => li.classList.add("in"), 120 + i * 380));
  };
  const select = (tab, focus) => {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
      $("#" + t.getAttribute("aria-controls")).hidden = !on;
    });
    if (focus) tab.focus();
    animateLog($("#" + tab.getAttribute("aria-controls")));
  };
  tabs.forEach((t, i) => {
    t.addEventListener("click", () => select(t, false));
    t.addEventListener("keydown", (e) => {
      const k = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
      if (k === undefined) return;
      e.preventDefault();
      select(tabs[(k + tabs.length) % tabs.length], true);
    });
  });
  // Animate the first panel's log the first time it scrolls into view.
  const first = $('[role="tabpanel"]:not([hidden])', root);
  new IntersectionObserver(([e], o) => { if (e.isIntersecting) { animateLog(first); o.disconnect(); } }, { threshold: 0.3 }).observe(first);
});
