// The line and the answer: the pulsing dots, dictation and talk, pictures, answers, drafts.
// Classic scripts sharing one page, loaded in order by index.html: core, tabs, panels, pages, settings, pictures.
const $ = (id) => document.getElementById(id);
// Two fingers on the touch screen never zoom the home screen (kuhaku.py stops the touchpad's pinch).
document.addEventListener('touchmove', (e) => { if (e.touches && e.touches.length > 1 && e.cancelable) e.preventDefault(); }, { passive: false });
// The pulsing dots breathe at 12 frames a second, not 60: every frame redraws the whole
// screen, and a CSS animation kept the processor and X busy the whole time Claude worked.
// In Kūhaku itself (nativeDots, set by kuhaku.py) the page draws no frames at all: its dots
// turn clear and GTK breathes them over the page (kuhaku_dots.py), told here where they are.
// While something on the page moves (an entrance animation), the page breathes them itself.
// Nothing breathing (or the screen hidden under an app): it looks again only twice a second.
let nativeDots = false, sentDots = '', movingUntil = 0;
const pulseFrom = performance.now();
document.addEventListener('animationstart', (e) => {
  if (getComputedStyle(e.target).animationIterationCount !== 'infinite') movingUntil = performance.now() + 450;
}, true);
// Drawn over the page, a dot knows nothing of what covers or cuts it. So GTK gets only a dot that is
// wholly in sight; one hidden (its tab scrolled away, a page over it) rests, and one in the faded
// edge of the tabs, or on a zoomed page, is breathed by the page, which cuts and moves it rightly.
function dotPlace(d, r) {
  if (document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) !== d) return 'hidden';
  if (window.visualViewport && Math.abs(visualViewport.scale - 1) > 0.001) return 'page';
  const sc = d.closest('.jobscroll');
  if (!sc) return 'over';
  const b = sc.getBoundingClientRect(), fade = 48;
  return (sc.classList.contains('less') && r.left < b.left + fade) || (sc.classList.contains('more') && r.right > b.right - fade)
    || r.left < b.left || r.right > b.right ? 'page' : 'over';
}
function breathe(again = true) {
  let shown = false, paged = false;
  const rects = [], now = performance.now(), here = nativeDots && now > movingUntil;
  if (!document.hidden) {
    const o = (0.575 + 0.425 * Math.cos((now - pulseFrom) / 1400 * 2 * Math.PI)).toFixed(2);
    document.querySelectorAll('span.dot, .rdot, .jobtab i.run').forEach((d) => {
      if (d.offsetParent === null) return;
      shown = true;
      const cs = here && getComputedStyle(d);
      // A ring (a tab waiting in line) has no fill to draw: the page breathes it itself.
      const r = here && d.getBoundingClientRect(), at = here && dotPlace(d, r);
      if (at === 'hidden') { if (d.style.opacity !== '1') d.style.opacity = '1'; }
      else if (at === 'over' && !/^(transparent|rgba\(.*, 0\))$/.test(cs.backgroundColor)) {
        if (r.width && r.height) rects.push([+r.x.toFixed(1), +r.y.toFixed(1), +r.width.toFixed(1), +r.height.toFixed(1), parseFloat(cs.borderTopLeftRadius) || 0, cs.backgroundColor]);
        if (d.style.opacity !== '0') d.style.opacity = '0';
      } else { paged = true; if (d.style.opacity !== o) d.style.opacity = o; }
    });
  }
  if (nativeDots) {
    const k = JSON.stringify(rects);
    if (k !== sentDots) { sentDots = k; native({ type: 'dots', dots: rects }); }
  }
  if (again) setTimeout(breathe, !shown ? 500 : paged ? 83 : 250);
}
// A dot that moves (a scroll of the tabs, a new size) is followed at once, not at the next look.
window.addEventListener('scroll', () => nativeDots && breathe(false), { capture: true, passive: true });
window.addEventListener('resize', () => nativeDots && breathe(false));
const ask = $('ask');
const native = (msg) => {
  try { window.webkit.messageHandlers.kuhaku.postMessage(JSON.stringify(msg)); }
  catch (e) { if (msg.type === 'ask') setTimeout(() => showAnswer({ question: msg.text, answer: 'Kūhaku is not connected to Claude here.' }), 1200); }
};
breathe();

let pendingDraft = '', phase = 'home', hintTimer, history = [], historyAt = 0, showActivity = false, dictation = 'off';

// Growing the line measures it at height auto for a moment: the page around it shrinks, and a
// scrolled answer above would lose its place. Every scrolled box keeps its place across it.
// Out of sight (Claude works) there is nothing to measure, and a height of 0 would stay: show() measures it again.
function grow() {
  if (!ask.offsetParent) { ask.style.height = ''; return; }
  const boxes = ['answerText', 'answerChat', 'answerList'].map($).filter((b) => b && b.scrollTop);
  const kept = boxes.map((b) => b.scrollTop), root = document.scrollingElement, top = root.scrollTop;
  ask.style.height = 'auto'; ask.style.height = ask.scrollHeight + 'px';
  if (typeof place === 'function') place();
  boxes.forEach((b, i) => { if (b.scrollTop !== kept[i]) b.scrollTop = kept[i]; });
  if (root.scrollTop !== top) root.scrollTop = top;
}
function setAsk(v) { ask.value = v; grow(); if (typeof keepDraft === "function") keepDraft(); }
ask.addEventListener('input', grow);

// The pulsing line opens a quiet list of what Claude is doing, with a way to stop it.
$('dot').addEventListener('click', () => {
  showActivity = !showActivity;
  $('activity').hidden = !showActivity || phase !== 'working';
  $('tokens').hidden = $('activity').hidden || !$('tokens').textContent;
  $('stopRow').hidden = $('activity').hidden;
});
$('stopBtn').addEventListener('click', () => { native({ type: 'cancel' }); show('home'); });
const fmt = (n) => n < 1000 ? String(n) : n < 1e6 ? (n / 1e3).toFixed(n < 1e4 ? 1 : 0) + 'k' : (n / 1e6).toFixed(1) + 'M';
let tok = null, limits = null;
function drawTokens() {
  const parts = [];
  if (tok) parts.push(`${fmt(tok.context)} in context`, `${fmt(tok.written)} written`, `${tok.steps} ${tok.steps === 1 ? 'step' : 'steps'}`);
  if (limits?.session) parts.push(`session ${Math.round(limits.session.percent)}% used`);
  $('tokens').textContent = parts.join('  ·  ');
  $('tokens').hidden = !showActivity || phase !== 'working' || !parts.length;
}
window.setTokens = (t) => { if (t && t.tab && t.tab !== jobs.current) return; tok = t; drawTokens(); };
window.setLimits = (l) => { if (l) limits = l; drawTokens(); };
window.addActivity = ({ kind, text, tab }) => {
  if (phase !== 'working' || (tab && tab !== jobs.current)) return;
  const li = document.createElement('li');
  li.className = kind; li.textContent = text;
  $('activity').append(li);
  $('activity').scrollTop = $('activity').scrollHeight;
};

// Claude's helpers at work: always shown while a tab waits for them, so a quiet tab is never a
// mystery. Claude's words so far, how many are done, a guess of the time left, and each helper.
let helpersView = null;
function drawHelpers() {
  const box = $('helpers'), v = helpersView;
  box.replaceChildren();
  box.hidden = phase !== 'working' || !v || !v.items || !v.items.length;
  if (box.hidden) return;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };
  if (v.said) box.append(el('p', 'said', v.said));
  const done = v.items.filter((h) => h.state === 'done').length, working = v.items.filter((h) => h.state === 'working').length;
  const sum = [`${done} of ${v.items.length} ${v.items.length === 1 ? 'helper' : 'helpers'} done`];
  if (working && v.left > 0) sum.push(`about ${v.left} min left`);
  else if (working && v.left === 0) sum.push('taking longer than usual');
  if (working && v.said) sum.push('then Claude goes on by itself');
  box.append(el('p', 'sum', sum.join('  ·  ')));
  const ul = el('ul');
  const word = { working: 'working', done: 'done', stopped: 'stopped', failed: 'did not finish' };
  v.items.forEach((h) => {
    const li = el('li', h.state);
    li.append(el('span', 'name', h.name));
    const meta = [word[h.state] || h.state, `${h.minutes} min`];
    if (h.steps) meta.push(`${h.steps} ${h.steps === 1 ? 'step' : 'steps'}`);
    li.append(el('span', 'meta', meta.join(' · ')));
    if (h.state === 'working' && h.now) li.append(el('span', 'now', h.now));
    ul.append(li);
  });
  box.append(ul);
}
window.setHelpers = (v) => { if (v && v.tab && v.tab !== jobs.current) return; helpersView = v; drawHelpers(); };

// Dictation: recorded and transcribed offline by Kūhaku, text lands in the line.
function setMic(state) {
  dictation = state;
  $('mic').className = 'mic' + (state === 'rec' ? ' rec' : state === 'busy' ? ' busy' : '');
  ask.placeholder = state === 'rec' ? 'Listening…' : state === 'busy' ? 'Writing it down…' : 'Ask ' + askWho(curTab()?.agent);
}
function toggleDictation() {
  if (dictation === 'off') { setMic('rec'); native({ type: 'dictate', on: true }); }
  else if (dictation === 'rec') { setMic('busy'); native({ type: 'dictate', on: false }); }
}
// The mic, as chosen in Settings: talk with Claude in the Claude app (a voice conversation),
// or dictation: recorded and turned into text here, offline, then sent like typing.
let micMode = 'talk';
window.setMicMode = (m) => {
  if (m === micMode) return;
  if (dictation === 'rec') toggleDictation();
  micMode = m === 'dictate' ? 'dictate' : 'talk';
  const t = micMode === 'dictate' ? 'Dictate (Ctrl+Space)' : 'Talk with Claude (Ctrl+Space)';
  $('mic').title = t; $('mic').setAttribute('aria-label', t.replace(/ \(.*/, ''));
  if (micMode === 'dictate' && voice !== 'off') native({ type: 'voice', on: false });
  $('mic').querySelector('svg').innerHTML = micMode === 'dictate' ? '<path d="M10 4h4v9h-4zM6.5 10.5a5.5 5.5 0 0 0 11 0M12 16v4"/>' : '<path d="M7 9v6M12 5v14M17 9v6"/>';
};
// Talk: a spoken conversation here. Claude listens until you pause, answers aloud, then listens again.
// The same button (or Ctrl+Space, or Escape) ends it; twenty quiet seconds end it too.
let voice = 'off';
window.voiceState = (st) => {
  const state = typeof st === 'string' ? st : st.state;
  voice = state === 'error' ? 'off' : state;
  $('mic').className = 'mic' + (voice === 'off' ? '' : ' voice ' + (voice === 'hearing' ? 'listening' : voice));
  const words = { listening: 'Listening…', hearing: 'Listening…', thinking: 'Thinking…', speaking: 'Speaking… (click to stop)' };
  if (state === 'error') { ask.placeholder = st.error || 'Voice failed.'; setTimeout(() => setMic(dictation), 3000); }
  else if (words[voice]) ask.placeholder = words[voice];
  else setMic(dictation);
};
window.voiceHeard = ({ text }) => {
  if (!text) return;
  history.push(text); historyAt = history.length;
  show('working', text);
  native({ type: 'ask', text, voice: true });
};
function talk() {
  if (micMode === 'dictate') return dictation === 'busy' ? null : toggleDictation();
  // Talk with Claude: the Claude app's own voice chat (a new chat, its mic ready).
  if (voice !== 'off') return native({ type: 'voice', on: false });   // a conversation here still on: end it
  native({ type: 'panel', action: 'talk' });
}
$('mic').addEventListener('click', talk);
// Files for Claude: picked pictures are copied into ~/Pictures/ForClaude; every file is named in the line.
$('pic').addEventListener('click', (e) => { e.preventDefault(); openPictures(); });
window.picturesAdded = ({ files, pictures, error }) => {
  if (error) { ask.placeholder = error; setTimeout(() => setMic(dictation), 3000); return; }
  if (!files || !files.length) { focusInput(); return; }
  const note = (pictures ? (files.length > 1 ? 'Pictures: ' : 'Picture: ') : (files.length > 1 ? 'Files: ' : 'File: ')) + files.join(', ');
  setAsk((ask.value.trim() ? ask.value.replace(/\s*$/, '\n') : '') + note + '\n');
  focusInput();
  ask.setSelectionRange(ask.value.length, ask.value.length);
};
window.dictationDone = ({ text, error }) => {
  setMic('off');
  if (text) setAsk((ask.value.trim() ? ask.value.replace(/\s*$/, ' ') : '') + text);
  else if (error) { ask.placeholder = error; setTimeout(() => setMic('off'), 3000); }
  focusInput();
  ask.setSelectionRange(ask.value.length, ask.value.length);
};

function show(next, question) {
  const was = phase;
  phase = next;
  $('working').hidden = next !== 'working';
  $('next').hidden = next !== 'working';
  if (was === 'working' && next !== 'working') {
    // The prepared message moves into the line, ready to send.
    const draft = $('nextText').value.trim();
    $('nextText').value = ''; $('nextText').hidden = true; $('next').classList.remove('on');
    if (draft) setAsk(draft);
  }
  $('answer').hidden = next !== 'answer';
  $('answer').classList.remove('glance');
  $('inputRow').hidden = $('tools').hidden = next === 'working';
  $('activity').hidden = next !== 'working' || !showActivity;
  $('tokens').hidden = next !== 'working' || !showActivity || !$('tokens').textContent;
  $('stopRow').hidden = next !== 'working' || !showActivity;
  if (next !== 'working') helpersView = null;
  drawHelpers();
  drawTabs();
  if (next === 'working') { $('activity').textContent = ''; $('tokens').textContent = ''; tok = null; }
  if (question !== undefined) { $('askedWorking').textContent = question; linkifyAsked($('askedAnswer'), question); }
  clearTimeout(hintTimer);
  $('hint').classList.remove('show');
  if (next !== 'working') { focusInput(); grow(); }
  place();
}

// The column's top stays at one fixed height and it grows downwards, so typing or switching tabs never makes it jump.
// A long message under an answer lifts the column instead, so the answer keeps room to be read.
function place() {
  const reading = !$('answer').hidden, base = Math.max(110, Math.round(innerHeight * 0.26));
  const extra = reading ? Math.max(0, ask.offsetHeight - 36) : 0;
  document.querySelector('.column').classList.toggle('reading', reading);
  document.querySelector('.stage').style.setProperty('--top', Math.max(48, base - extra) + 'px');
}
addEventListener('resize', place);

// The wheel anywhere on the page scrolls the answer, unless it is over something that scrolls itself
// or was already used (the row of tabs).
document.querySelector('.stage').addEventListener('wheel', (e) => {
  if ($('answer').hidden || e.ctrlKey || e.defaultPrevented) return;
  if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;  // a sideways swipe belongs to what is under it (the tabs)
  for (let el = e.target; el && el !== e.currentTarget; el = el.parentElement)
    if (el.scrollHeight > el.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(el).overflowY)) return;
  const box = ['answerChat', 'answerList', 'answerText'].map($).find((el) => !el.hidden);
  if (box) { box.scrollTop += e.deltaMode === 1 ? e.deltaY * 30 : e.deltaY; e.preventDefault(); }
}, { passive: false });

// Claude is asked for plain text, but strip any markdown that slips through.
function plain(text) {
  return String(text || '')
    .replace(/```[a-z]*\n?([\s\S]*?)```/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.+?)\*\*/g, '$1').replace(/__(.+?)__/g, '$1')
    .replace(/(^|[^*])\*(?!\s)(.+?)\*/g, '$1$2')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '$1 ($2)')
    .replace(/^\s*[-*]\s+/gm, '·  ')
    .trim();
}

function linkify(el, text) {
  el.textContent = '';
  const re = /https?:\/\/[^\s)]*[^\s).,;:!?'"]/g;  // a full stop or comma after a link is the sentence's, not the link's
  let last = 0, m;
  while ((m = re.exec(text))) {
    el.append(text.slice(last, m.index));
    const a = document.createElement('a');
    a.href = m[0]; a.textContent = m[0];
    el.append(a);
    last = m.index + m[0].length;
  }
  el.append(text.slice(last));
}
// A question shows its pictures and files ("Picture: ~/Pictures/…") as links: one click opens each, as the system opens it.
function linkifyAsked(el, text) {
  el.textContent = '';
  (text || '').split('\n').forEach((line, n) => {
    if (n) el.append('\n');
    const m = /^((?:Pictures?|Files?): )(.+)$/.exec(line);
    if (!m) { el.append(line); return; }
    el.append(m[1]);
    m[2].split(/, (?=~\/|\/)/).forEach((path, k) => {
      if (k) el.append(', ');
      if (!/^(~\/|\/)/.test(path)) { el.append(path); return; }
      const a = document.createElement('a');
      a.href = 'kuhaku://open?app=&u=' + encodeURIComponent(path);
      a.textContent = path; a.title = 'Open ' + path.split('/').pop();
      el.append(a);
    });
  });
}

// Every answer is kept; the arrows above an answer step through them.
let answers = [], answerAt = -1;
function when(t) {
  if (!t) return '';
  const d = new Date(t * 1000), now = new Date();
  const time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === now.toDateString()) return time;
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ', ' + time;
}
function showAt(i, anim = true) {
  if (i < 0 || i >= answers.length) return;
  answerAt = i;
  const e = answers[i];
  if (phase !== 'working') return renderAnswer(e, anim);
  fillAnswer(e, false); linkifyAsked($('askedAnswer'), e.question);   // looked at while Claude works; the work stays in sight
  glance(true);
}
function drawNav() {
  const n = answers.length, i = answerAt;
  $('answerNav').style.visibility = '';
  $('prevAnswer').disabled = i <= 0;
  $('nextAnswer').disabled = i < 0 || i >= n - 1;
  $('prevAnswer').hidden = $('nextAnswer').hidden = i < 0;
  $('chatBtn').hidden = phase === 'working' && !tabAnswers().length;
  $('answerPos').textContent = i < 0 && phase === 'working' ? 'All answers' : n > 1 && i >= 0 ? `${i + 1} of ${n}` : '';
  $('answerWhen').textContent = i >= 0 ? when(answers[i].time) : '';
}
window.setAnswers = ({ answers: list, show: visible }) => {
  answers = list || []; drawHist();
  if (visible && answers.length && phase === 'home' && !ask.value) showAt(answers.length - 1, false);
};
window.showAnswer = (entry) => {
  if (entry.tab && entry.tab !== jobs.current) { if (!entry.error) answers.push(entry); return; }  // its tab shows a red dot
  if (!entry.error) { answers.push(entry); answerAt = answers.length - 1; }
  else answerAt = -1;
  drawHist();
  renderAnswer(entry, true);
};
function closeAnswer() {
  if (phase === 'working') return peekChat(false);   // the chat looked at while Claude works; the work goes on
  if (!$('answerList').hidden) return listAnswers(false);   // Esc or × leaves the overview first
  if (!$('answerChat').hidden && answerAt >= 0) return chatAnswers(false);   // then the chat, back to the one answer
  native({ type: 'dismiss' }); show('home');
}
// Clicking "177 of 182" shows every answer, newest first; clicking one opens it.
function listAnswers(on) {
  const list = $('answerList');
  list.hidden = !on;
  $('answer').classList.toggle('listing', on);
  $('askedAnswer').hidden = on; $('answerText').hidden = on; $('answerOpened').classList.toggle('off', on);
  if (on) chatAnswers(false, true);
  if (!on) return;
  list.innerHTML = '';
  for (let i = answers.length - 1; i >= 0; i--) {
    const e = answers[i], b = document.createElement('button');
    b.className = i === answerAt ? 'here' : '';
    const t = document.createElement('span'); t.className = 't'; t.textContent = when(e.time);
    const q = document.createElement('span'); q.className = 'lq'; q.textContent = e.question || '';
    const a = document.createElement('span'); a.className = 'la'; a.textContent = plain(e.answer || '').replace(/\s+/g, ' ').slice(0, 300);
    b.append(t, q, a);
    b.addEventListener('click', () => showAt(i));
    list.append(b);
  }
  list.scrollTop = 0;
  const here = list.querySelector('.here');
  if (here) here.scrollIntoView({ block: 'nearest' });
}
// The history button: this tab's questions and answers as one quiet chat, oldest first, the newest at the bottom.
const tabAnswers = () => {
  const mine = answers.filter((e) => e.tab && e.tab === jobs.current);
  return mine.length ? mine : answers.filter((e) => !e.tab).slice(-30);
};
// While Claude works the button is there in a new tab too: it opens all answers instead.
function drawHist() { $('histBtn').hidden = !tabAnswers().length; $('peekBtn').hidden = !answers.length; }
function chatAnswers(on, quiet) {
  const chat = $('answerChat');
  chat.hidden = !on;
  $('answer').classList.toggle('chatting', on);
  if (!quiet) { $('askedAnswer').hidden = on; $('answerText').hidden = on; $('answerOpened').classList.toggle('off', on); }
  if (!on) return;
  if (!$('answerList').hidden) { $('answerList').hidden = true; $('answer').classList.remove('listing'); }
  chat.innerHTML = '';
  const cur = answers[answerAt];
  let last = '';
  for (const e of tabAnswers()) {
    const day = e.time ? new Date(e.time * 1000).toDateString() : '';
    const m = document.createElement('div'); m.className = 'msg' + (e === cur ? ' here' : '');
    const q = document.createElement('p'); q.className = 'cq'; linkifyAsked(q, e.question);
    const t = document.createElement('span'); t.className = 't'; t.textContent = day === last ? when(e.time).slice(-5) : when(e.time);
    last = day;
    const a = document.createElement('p'); a.className = 'ca'; linkify(a, plain(e.answer || ''));
    m.append(t, q, a); chat.append(m);
  }
  chat.scrollTop = chat.scrollHeight;
}
// While Claude works the line is gone, so earlier answers open under the pulsing dot, and closing them changes nothing else:
// this tab's chat, or all answers when the tab has none yet. From either, any answer can be opened.
function glance(on) {
  $('answer').hidden = !on;
  $('answer').classList.toggle('glance', on);
  drawNav(); place();
}
function peekChat(on) {
  answerAt = -1;
  listAnswers(on && !tabAnswers().length);
  chatAnswers(on && !!tabAnswers().length, $('answerList').hidden === false);
  glance(on);
}
function openChat() {
  if (phase === 'working') return peekChat($('answer').hidden || ($('answerChat').hidden && !!tabAnswers().length));
  if (phase !== 'answer') {
    const mine = tabAnswers();
    if (!mine.length) return;
    showAt(answers.lastIndexOf(mine[mine.length - 1]), false);
  }
  chatAnswers($('answerChat').hidden);
}
$('chatBtn').addEventListener('click', openChat);
$('peekBtn').addEventListener('click', openChat);
$('histBtn').addEventListener('click', (e) => { e.preventDefault(); openChat(); });
$('answerPos').addEventListener('click', () => {
  const on = $('answerList').hidden;
  if (!on && phase === 'working' && answerAt < 0) return peekChat(!!tabAnswers().length);   // no one answer to go back to
  listAnswers(on);
});
$('prevAnswer').addEventListener('click', () => showAt(answerAt - 1));
$('nextAnswer').addEventListener('click', () => showAt(answerAt + 1));
// The × on a conversation closes its tab too, when there are tabs; Esc only steps back to home.
$('closeAnswer').addEventListener('click', () => {
  const quiet = phase === 'working' || !$('answerList').hidden || (!$('answerChat').hidden && answerAt >= 0);
  if (!quiet && jobs.tabs.length > 1) { native({ type: 'dismiss' }); return tabDo('close', jobs.current); }
  closeAnswer();
});
// The red line opens the choice of model under it; again closes it. Earlier messages have their own button.
document.querySelector('#inputRow .line').addEventListener('click', (e) => { e.preventDefault(); toggleAgents(); });
// From home, the left arrow on an empty line brings the last answer back.
document.addEventListener('keydown', (e) => {
  if (!e.altKey || page || panel) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); !$('answer').hidden && answerAt >= 0 ? showAt(answerAt - 1) : showAt(answers.length - 1); }
  if (e.key === 'ArrowRight' && !$('answer').hidden && answerAt >= 0) { e.preventDefault(); showAt(answerAt + 1); }
});

// What Claude put on screen during the job (a page, a file, a folder, an app) or made as a file,
// as quiet links under the answer: one click opens it again, in the same app.
const APP_NAMES = { mado: 'Mado', miru: 'Miru', tegami: 'Tegami', tsukuru: 'Tsukuru', kansei: 'Kansei', kiroku: 'Kiroku', eiga: 'Eiga', kami: 'Kami' };
const undo = (u) => { try { return decodeURI(u); } catch (e) { return u; } };
const appName = (a) => APP_NAMES[a] || (a ? a[0].toUpperCase() + a.slice(1) : '');
function drawOpened(list) {
  const box = $('answerOpened');
  box.textContent = '';
  box.hidden = !(list && list.length);
  for (const o of list || []) {
    const { app, url } = typeof o === 'string' ? { app: 'mado', url: o } : o;   // older answers: Mado links only
    const a = document.createElement('a');
    a.href = 'kuhaku://open?app=' + encodeURIComponent(app || '') + '&u=' + encodeURIComponent(url || '');
    let name = url ? url : appName(app);
    try {
      const x = new URL(url);
      name = x.protocol === 'file:' ? decodeURIComponent(x.pathname.replace(/\/$/, '').split('/').pop()) || '/' : x.host.replace(/^www\./, '') + (x.pathname.length > 1 ? x.pathname : '');
    } catch (e) { /* an app on its own: its name */ }
    a.textContent = name.length > 60 ? name.slice(0, 59) + '…' : name;
    a.title = url ? (app ? 'Open in ' + appName(app) + ': ' : 'Open: ') + undo(url.replace(/^file:\/\//, '')) : 'Open ' + appName(app);
    box.append(a);
  }
}

function fillAnswer({ answer, error, opened }, anim) {
  const text = plain(answer);
  const el = $('answerText');
  el.className = 'a' + (text.length > 600 ? ' long' : text.length > 200 ? ' medium' : '') + (error ? ' error' : '');
  linkify(el, text);
  if (error && /went wrong|unexpectedly/.test(text)) {   // one click to what happened, instead of a shortcut
    const a = document.createElement('a');
    a.href = 'kuhaku://details'; a.textContent = 'See what happened';
    el.append(' ', a);
  }
  drawOpened(opened);
  el.scrollTop = 0;
  listAnswers(false); chatAnswers(false);
  if (anim) { $('answer').style.animation = 'none'; void $('answer').offsetWidth; $('answer').style.animation = ''; }
}
function renderAnswer(entry, anim) {
  fillAnswer(entry, anim);
  show('answer', entry.question);
  drawNav();
}

$('nextPlus').addEventListener('click', () => {
  const t = $('nextText'); t.hidden = false; $('next').classList.add('on'); t.focus();
  if (!$('answer').hidden) peekChat(false);
});
$('nextText').addEventListener('input', () => { const t = $('nextText'); t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; });
$('nextText').addEventListener('keydown', (e) => {
  e.stopPropagation();  // Esc here must not stop Claude
  if (e.key === 'Escape') { $('nextText').value = ''; $('nextText').hidden = true; $('next').classList.remove('on'); $('nextText').blur(); }
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('nextText').blur(); }
});

// Drafts survive restarts: whatever is in the line (or prepared as next) is kept by Kūhaku.
var draftT;
function keepDraft() {
  clearTimeout(draftT);
  const d = { type: 'draft', tab: jobs.current, text: ask.value, next: $('nextText').value };   // for the tab it was typed in
  draftT = setTimeout(() => native(d), 400);
}
ask.addEventListener('input', keepDraft);
$('nextText').addEventListener('input', keepDraft);
window.setDraft = ({ text, next }) => {
  if (text && !ask.value) setAsk(text);
  if (next) {
    if (phase === 'working') { $('nextText').value = next; $('nextText').hidden = false; $('next').classList.add('on'); }
    else if (!ask.value) setAsk(next);
  }
};

// The whole screen by keyboard: F6 jumps to the top bar's left (menu and apps), again to its right
// (connections, battery, date, time), again back to the Ask line. In the bar, Left and Right move
// between its buttons, Enter or Space presses one, Escape goes back to the Ask line.
const barButtons = (sel) => [...document.querySelectorAll(sel + ' button')].filter((b) => !b.hidden && b.offsetParent);
const BARS = ['.lead', '.status'];
document.addEventListener('keydown', (e) => {
  const here = BARS.findIndex((s) => document.activeElement && document.activeElement.closest(s));
  if (e.key === 'F6' && !e.ctrlKey && !e.altKey) {
    e.preventDefault();
    let next = e.shiftKey ? (here === -1 ? BARS.length - 1 : here - 1) : here + 1;
    while (next >= 0 && next < BARS.length && !barButtons(BARS[next]).length) next += e.shiftKey ? -1 : 1;
    if (next < 0 || next >= BARS.length) { document.activeElement && document.activeElement.blur(); focusInput(); return; }
    barButtons(BARS[next])[0].focus({ focusVisible: true });
    return;
  }
  if (here === -1) return;
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const all = [...barButtons(BARS[0]), ...barButtons(BARS[1])];
    const i = all.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    all[(i + (e.key === 'ArrowLeft' ? all.length - 1 : 1)) % all.length].focus({ focusVisible: true });
  } else if (e.key === 'Escape' && !panel && !page) {
    document.activeElement.blur(); focusInput();
  }
});
