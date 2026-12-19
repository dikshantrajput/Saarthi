const menu = document.getElementById('menu');
const mobileNav = document.getElementById('mobile-menu');
function showMenu(open) {
  mobileNav.hidden = !open;
  menu.setAttribute('aria-expanded', String(open));
}
menu.addEventListener('click', () => showMenu(mobileNav.hidden));
mobileNav.addEventListener('click', () => showMenu(false));
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !mobileNav.hidden) {
    showMenu(false);
    menu.focus();
  }
});
const remoteFilm = document.getElementById('remote-film');
const chapters = [...document.querySelectorAll('.remote-chapters button')];
for (const chapter of chapters) chapter.onclick = () => {
  if (window.innerWidth <= 850) remoteFilm.scrollIntoView({block:'center'});
  remoteFilm.currentTime = Number(chapter.dataset.at);
  remoteFilm.play().catch(() => {});
};
remoteFilm.addEventListener('timeupdate', () => {
  const current = chapters.filter(chapter => Number(chapter.dataset.at) <= remoteFilm.currentTime).pop();
  for (const chapter of chapters) chapter.setAttribute('aria-current', String(chapter === current));
});
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
let enteredFilm = false;
const filmObserver = new IntersectionObserver(([entry]) => {
  if (entry.intersectionRatio >= .4 && !enteredFilm) {
    enteredFilm = true;
    if (!reducedMotion.matches) remoteFilm.play().catch(() => {});
  } else if (!entry.isIntersecting && !remoteFilm.paused) remoteFilm.pause();
}, {threshold: [0, .4]});
filmObserver.observe(remoteFilm);

// The sketch is a sample of the requested canvas task.
const sketch = document.getElementById('cat-sketch').getContext('2d');
sketch.strokeStyle = '#625074';
sketch.fillStyle = '#625074';
sketch.lineWidth = 5;
sketch.lineCap = 'round';
sketch.lineJoin = 'round';
sketch.stroke(new Path2D('M152 109 L149 44 Q151 39 158 44 L209 77 Q248 61 291 77 L340 43 Q347 37 346 48 L342 115 Q368 174 316 200 Q259 231 193 206 Q135 186 152 109 Z M181 150 L110 134 M181 164 L107 166 M318 148 L392 128 M320 162 L397 166 M238 159 Q249 175 261 158 Z M249 172 Q241 189 230 179 M249 172 Q259 189 271 179'));
for (const x of [209,289]) {
  sketch.beginPath();
  sketch.ellipse(x,132,5,8,0,0,Math.PI*2);
  sketch.fill();
}

// A bounded voice demo: audio and microphone input select local, staged desktop examples.
const voiceDemo = document.getElementById('mac-demo');
const demoScreen = document.getElementById('vd-screen');
const demoDialog = document.getElementById('vd-dialog');
const playButton = document.getElementById('vd-play');
const micButton = document.getElementById('vd-mic');
const demoStatus = document.getElementById('vd-status');
const voiceExamples = {
  youtube: [['ad','Opening the mountain film'], ['play','Playing the film']],
  figure: [['canvas','Drawing the triangle'], ['drawing','Figure complete']],
  blog: [['article','Reading the passage'], ['highlight','Key passage highlighted and explained']],
  volume: [['sound','Adjusting output volume'], ['level','Output volume set to 40%']],
  report: [['finder', 'Selecting the report in Finder'], ['report', 'Report open in Preview']],
  draft: [['draft', 'Writing the email to Priya'], ['attachment', 'PDF attached · draft ready']],
  note: [['desktop', 'Opening TextEdit'], ['note', 'Design review note ready']]
};
const heroMediaVersions = {'report': 'c161fd5029', 'draft': '93d183a0fa', 'youtube': '64b6ef98f9'};
let activeExample = 'report';
const demoFilm = document.getElementById('vd-film');
const demoStage = voiceDemo.querySelector('.vd-stage');
const demoMonitor = voiceDemo.querySelector('.vd-monitor');
let recognizer;

function stopDemo() {
  demoFilm.pause();
  demoFilm.onplaying = null;
  demoFilm.ontimeupdate = null;
  demoFilm.onended = null;
  demoFilm.onerror = null;
  if (recognizer) { recognizer.abort(); recognizer = null; }
  voiceDemo.classList.remove('vd-playing');
  playButton.textContent = '▶ Play example';
  micButton.textContent = 'Use my voice';
}

function playExample(key, narrated = true) {
  stopDemo();
  activeExample = key;
  const option = voiceDemo.querySelector('input[value="'+key+'"]');
  option.checked = true;
  // On phones the pills are a swipeable row: bring the chosen one to the middle.
  const pill = option.parentElement, row = pill.parentElement;
  row.scrollTo({left: pill.offsetLeft - (row.clientWidth - pill.offsetWidth) / 2, behavior: reducedMotion.matches ? 'auto' : 'smooth'});
  for (const quote of voiceDemo.querySelectorAll('[data-quote]')) quote.setAttribute('aria-hidden', String(quote.dataset.quote !== key));
  const result = voiceExamples[key][1][1];
  const revision = heroMediaVersions[key] ? '?v=' + heroMediaVersions[key] : '';
  demoScreen.src = 'assets/voice-demo/' + key + '-poster.webp' + revision;
  demoScreen.alt = 'Saarthi menu-bar result: ' + result;
  demoScreen.hidden = false;
  demoFilm.hidden = true;
  voiceDemo.classList.add('vd-playing');
  playButton.textContent = '■ Stop example';
  const failure = () => {
    stopDemo();
    demoScreen.hidden = false;
    demoFilm.hidden = true;
    demoStatus.textContent = 'Playback unavailable. Try again.';
  };
  demoStatus.textContent = 'Opening Saarthi…';
  demoFilm.muted = !narrated;
  demoFilm.src = 'assets/voice-demo/' + key + '-run.mp4' + revision;
  demoFilm.onplaying = () => { demoFilm.hidden = false; demoScreen.hidden = true; };
  demoFilm.ontimeupdate = () => {
    const remaining = demoFilm.duration - demoFilm.currentTime;
    const status = demoFilm.currentTime < 2 ? 'Opening Saarthi…' : remaining > (['youtube','figure','blog','volume'].includes(key) ? 7 : 5.3) ? 'Listening to the request…' : remaining > 2 ? voiceExamples[key][0][1] : result;
    if (demoStatus.textContent !== status) demoStatus.textContent = status;
  };
  demoFilm.onended = () => { stopDemo(); demoScreen.hidden = false; demoFilm.hidden = true; demoStatus.textContent = result; };
  demoFilm.onerror = failure;
  demoFilm.play().catch(error => { if (error.name !== 'AbortError') failure(); });
}
for (const option of voiceDemo.querySelectorAll('[name="voice-example"]')) {
  option.addEventListener('change', () => playExample(option.value));
}
playButton.onclick = () => {
  if (voiceDemo.classList.contains('vd-playing')) { stopDemo(); demoStatus.textContent = 'Playback stopped'; }
  else playExample(activeExample);
};
document.getElementById('vd-expand').onclick = () => {
  const playing = !demoFilm.paused;
  demoDialog.append(demoStage);
  demoDialog.showModal();
  if (playing) demoFilm.play().catch(() => {});
};
document.getElementById('vd-close').onclick = () => demoDialog.close();
demoDialog.addEventListener('close', () => {
  const playing = !demoFilm.paused;
  demoMonitor.prepend(demoStage);
  if (playing) demoFilm.play().catch(() => {});
});

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Recognition && window.isSecureContext) {
  micButton.hidden = false;
  micButton.onclick = () => {
    if (recognizer) { stopDemo(); demoStatus.textContent = 'Microphone stopped'; return; }
    stopDemo();
    const session = new Recognition();
    recognizer = session;
    session.lang = 'en-US';
    micButton.textContent = 'Stop listening';
    demoStatus.textContent = 'Say the name of any example above.';
    session.onresult = event => {
      if (recognizer !== session) return;
      const words = event.results[0][0].transcript.toLowerCase();
      const key = /youtube|video|mountain/.test(words) ? 'youtube' : /draw|figure|triangle|circle/.test(words) ? 'figure' : /blog|passage|highlight|article|explain/.test(words) ? 'blog' : /volume|sound/.test(words) ? 'volume' : /mail|draft|attach/.test(words) ? 'draft' : /note|checklist/.test(words) ? 'note' : /find|report|quarter/.test(words) ? 'report' : null;
      if (key) playExample(key, false);
      else demoStatus.textContent = 'Try one of the seven example names above.';
    };
    session.onerror = () => {
      if (recognizer === session) demoStatus.textContent = 'Mic unavailable. Select an example to play it.';
    };
    session.onend = () => {
      if (recognizer !== session) return;
      recognizer = null;
      micButton.textContent = 'Use my voice';
      if (demoStatus.textContent.startsWith('Say ')) demoStatus.textContent = 'Listening ended';
    };
    try { session.start(); } catch { stopDemo(); demoStatus.textContent = 'Mic unavailable. Select an example.'; }
  };
}
