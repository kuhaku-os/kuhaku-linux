// Eiga's page: draws what eiga_core.py sends (showFilms, showFilm, progress) and posts what you do.
'use strict';
const send = (m) => window.webkit.messageHandlers.eiga.postMessage(JSON.stringify(m));
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const clock = (t) => { t = Math.max(0, t || 0); return `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(Math.floor(t % 60)).padStart(2, '0')}`; };
const ext = (url, text) => url ? `<a class="ext" href="${esc(url)}" title="${esc(url)}">${esc(text)}</a>` : esc(text);
const len = (t) => { t = Math.round(t || 0); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`; };
const typing = () => /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '');
if (new URLSearchParams(location.search).get('theme') === 'night') document.body.classList.add('night');

let films = null;          // the Films list, when no film is open
let F = null;              // the open film, as eiga_core pushes it
let screen = 'films';
let learned = null;        // what Eiga learned, for the Learned screen
const ui = { pub: null, thumb: '', take: null, draft: null, filter: 'open', whole: false, details: false, newFilm: {}, brief: null, quality: '4k', captions: true };

// --- from Python -------------------------------------------------------------------------
window.showFilms = (d) => {
  films = d; F = null; screen = 'films';
  if (!d.setup_done && !ui.setupOffered) { ui.setupOffered = true; return send({ do: 'setup_open' }); }
  draw();
};
window.showFilm = (d) => {
  const first = !F || F.path !== d.path;
  F = d;
  if (first) { ui.scriptDrawn = false; ui.take = null; ui.draft = null; ui.brief = null; ui.pub = null; ui.thumb = ''; }
  if (d.screen === 'publish' && d.publish && d.publish.title && !(d.youtube && d.youtube.state)) ui.pub = null;
  if (d.screen) screen = d.screen;
  else if (first || screen === 'films' || screen === 'new') screen = d.takes.length ? 'takes' : 'script';
  const last = F.drafts[F.drafts.length - 1];
  if (d.screen === 'review' && last) ui.draft = last.n;
  draw();
};
window.progress = (list) => {
  for (const p of list) {
    if (p.take) {
      const row = document.querySelector(`[data-take="${p.take}"] .stepline`);
      if (row) row.innerHTML = `${esc(p.step || 'Waiting')}<div class="bar"><i style="width:${Math.round((p.p || 0) * 100)}%"></i></div>`;
    } else {
      const el = $(p.youtube ? 'ytProgress' : p.final ? 'finalProgress' : `draftProgress${p.draft}`);
      if (el) el.innerHTML = `<span class="pulse"></span>${esc(p.step || 'Waiting')} · ${Math.round((p.p || 0) * 100)} %`;
    }
  }
};
window.showLearned = (d) => { learned = d; if (screen === 'learned') draw(); };
window.toast = (d) => {
  const t = $('toast'); t.textContent = d.text; t.hidden = false;
  clearTimeout(window._toast); window._toast = setTimeout(() => { t.hidden = true; }, 5200);
};

// --- drawing -------------------------------------------------------------------------------
function draw() {
  const inFilm = !!F && screen !== 'films' && screen !== 'new' && screen !== 'setup' && !(screen === 'learned' && !F);
  document.body.classList.toggle('infilm', inFilm);
  $('rail').hidden = !inFilm;
  if (inFilm) {
    const ready = F.takes.some((t) => t.state === 'done' && !t.used_by);
    const draft = F.drafts.length > 0;
    for (const b of document.querySelectorAll('.rail [data-go]')) {
      const g = b.dataset.go;
      b.classList.toggle('on', g === screen);
      const final = F.final && F.final.state === 'done';
      b.classList.toggle('off', (g === 'cut' && !ready) || ((g === 'review' || g === 'finish') && !draft) || (g === 'publish' && !final));
    }
  }
  if (screen !== 'review') stopReview();
  if (screen !== 'script') ui.scriptDrawn = false;
  if (screen !== 'film' && ui.filmOn) { ui.filmOn = false; send({ do: 'film_close' }); }
  if (screen !== 'setup') ui.setupDrawn = false;
  $('assistFab').hidden = inFilm || !$('assist').hidden;
  ({ setup: drawSetup, films: drawFilms, new: drawNew, script: drawScript, takes: drawTakes, film: drawFilm, cut: drawCut, review: drawReview, finish: drawFinish, publish: drawPublish, learned: drawLearned })[screen]();
}

function drawFilms() {
  const rows = (films?.films || []).map((f) => `<div class="row${f.away ? ' away' : ''}" data-open="${esc(f.path)}"><span class="name">${esc(f.name)}</span><span class="state">${esc(f.state)}</span><span class="grow"></span>${f.away ? '' : `<button class="link" data-trashfilm="${esc(f.path)}">${ui.sure === 'film:' + f.path ? 'Click again to delete it' : 'Delete'}</button>`}</div>`).join('');
  $('main').innerHTML = `<div class="films">
    <div class="head"><h1>Films</h1><span class="grow"></span><button class="quiet" data-do="setup">Set up camera and sound</button><button class="act" data-do="newfilm">New film</button></div>
    ${rows || '<div class="empty">No films yet. A film starts from the takes you filmed.</div>'}
    <div class="where">Saved in ${esc(films?.root || '')} · <button class="link" data-go="learned">What Eiga learned about your taste</button></div></div>`;
}

function drawNew() {
  const n = ui.newFilm;
  n.length = n.length || { mode: 'between', min: 120, max: 240 };
  const L = n.length;
  const opt = (k, v, label) => `<button class="opt${L.mode === v ? ' on' : ''}" data-len="${v}">${label}</button>`;
  $('main').innerHTML = `<div class="form">
    <h1>New film</h1><p class="lead">Bring in the takes you filmed; Claude cuts from them and you review.</p>
    <label class="k">Name</label><input class="field" id="nName" placeholder="What the film is called" value="${esc(n.name || '')}">
    <label class="k">What it is for, and who it is for</label><textarea class="field" id="nPurpose" rows="2" placeholder="A launch film for people who …">${esc(n.purpose || '')}</textarea>
    <label class="k">Where you film</label><select class="pick" id="nPlace"><option value="">${K.places.length ? 'Choose later' : 'No places yet: set them up from Films'}</option>${K.places.map((p) => `<option${p.name === (n.place ?? K.place) ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}</select>
    <label class="k">Length of the film</label>
    <div class="opts">${opt('len', 'any', 'Don’t mind')}${opt('len', 'about', 'About')}${opt('len', 'between', 'Between')}</div>
    <div class="opts" style="margin-top:16px;${L.mode === 'any' ? 'display:none' : ''}">
      <span class="num">${len(L.min)}</span><button class="link" data-min="-30">−</button><button class="link" data-min="30">+</button>
      ${L.mode === 'between' ? `<span class="dim">to</span><span class="num">${len(L.max)}</span><button class="link" data-max="-30">−</button><button class="link" data-max="30">+</button>` : ''}
      <span class="dim">min</span></div>
    <div style="margin-top:44px;display:flex;gap:18px"><button class="act" data-do="createscript">Create and write the script</button><button class="quiet" data-do="create">Create and add footage</button><button class="quiet" data-do="cancelnew">Cancel</button></div>
  </div>`;
  setTimeout(() => $('nName')?.focus(), 30);
}

function takeRows() {
  return F.takes.map((t) => {
    const sel = ui.take === t.id ? ' sel' : '';
    if (t.used_by) {
      return `<tr class="pick mic${sel}" data-take="${t.id}"><td>${esc(t.name)}</td><td class="num">${len(t.duration)}</td><td colspan="2">Sound for ${esc(F.takes.find((x) => x.id === t.used_by)?.name || t.used_by)}</td><td></td></tr>`;
    }
    const work = t.state === 'working';
    const state = work ? `<td colspan="2" class="stepline dim">${esc(t.step || 'Waiting')}<div class="bar"><i style="width:${Math.round((t.p || 0) * 100)}%"></i></div></td>`
      : t.state === 'failed' ? `<td colspan="2" class="v-Redo">Could not read it: ${esc(t.error)}</td>`
      : `<td class="v-${esc(t.verdict)}">${esc(t.verdict)}</td><td class="dim">${esc(t.why)}</td>`;
    return `<tr class="pick${sel}" data-take="${t.id}"><td>${esc(t.name)}</td><td class="num">${len(t.duration)}</td>${state}<td class="dim">${t.mic ? 'own mic' : t.sound_only ? 'sound' : ''}</td></tr>`;
  }).join('');
}

function takeSide() {
  const t = F.takes.find((x) => x.id === ui.take) || F.takes.find((x) => !x.used_by) || F.takes[0];
  if (!t) return '<div class="dim" style="font-size:13.5px">Add your camera files and, if you had one, the separate mic’s recordings. Eiga lays each recording under its take by itself.</div>';
  const pic = t.proxy ? `<video class="pic" src="${t.proxy}" poster="${t.thumb}" controls preload="metadata"></video>` : t.thumb ? `<img class="pic" src="${t.thumb}">` : '<div class="pic"></div>';
  const mic = t.mic ? F.takes.find((x) => x.id === t.mic) : null;
  const wave = (t.wave || []).filter((_, i) => i % 8 === 0).map((v) => `<i style="height:${Math.max(1, v / 100 * 34)}px"></i>`).join('');
  return `${pic}<h2>${esc(t.name)}</h2><div class="${t.verdict ? 'v-' + esc(t.verdict) : 'dim'}" style="font-size:13.5px">${esc(t.verdict || t.step || '')}${t.why ? ` <span class="dim">· ${esc(t.why)}</span>` : ''}</div>
    <dl><dt>File</dt><dd>${esc(t.file)}</dd>
    ${t.camera ? `<dt>Picture</dt><dd>${esc(t.camera)}</dd>` : ''}
    <dt>Length</dt><dd class="num">${len(t.duration)}</dd>
    ${t.made ? `<dt>Made</dt><dd>${esc(t.made)}</dd>` : ''}
    ${mic ? `<dt>Sound</dt><dd>${esc(mic.name)}, laid under it (${esc(t.sync.split(', ')[1] || '')})</dd>` : ''}
    ${t.peak != null ? `<dt>Peak</dt><dd class="num">${t.peak} dBFS</dd><dt>Voice over room</dt><dd class="num">${t.gap} dB <span class="dim">· aim 35</span></dd>` : ''}
    ${t.words ? `<dt>Words</dt><dd class="num">${t.words}</dd>` : ''}</dl>
    ${wave ? `<div class="wave">${wave}</div>` : ''}
    ${t.text ? `<p class="said">${esc(t.text)}${t.words > 60 ? ' …' : ''}</p>` : ''}
    <div style="display:flex;gap:22px;margin-top:14px"><button class="link" data-remove="${t.id}">Remove from this film</button>
    <button class="link" data-deltake="${t.id}" style="${ui.sure === 'take:' + t.id ? 'color:var(--accent)' : ''}">${ui.sure === 'take:' + t.id ? 'Click again: to the trash' : 'Delete the recording'}</button></div>`;
}

function drawTakes() {
  const real = F.takes.filter((t) => !t.used_by);
  const ready = real.filter((t) => t.verdict === 'Ready').length;
  const working = F.takes.some((t) => t.state === 'working');
  $('main').innerHTML = `<div class="split"><div class="work"><div class="page">
    <div class="head"><h1>Takes</h1><span class="sub">${real.length} take${real.length === 1 ? '' : 's'}, ${ready} ready to cut</span><span class="grow"></span><button class="quiet" data-do="add">Add footage</button></div>
    <p class="lead">${esc(F.name)}${F.purpose ? ' · ' + esc(F.purpose) : ''}</p>
    ${F.takes.length ? `<table class="list"><tr><th>Take</th><th>Length</th><th>Verdict</th><th>Why</th><th></th></tr>${takeRows()}</table>` : '<div class="empty">No footage yet.<br><br><button class="act" data-do="add">Add footage</button></div>'}
    <div class="foot"><span class="note">${working ? 'Eiga is reading the footage. You can start the cut once a take is ready.' : 'Redo takes stay in; Claude simply prefers the better ones.'}</span><span class="grow"></span>
      <button class="act" data-go="cut" ${real.some((t) => t.state === 'done') ? '' : 'disabled'}>${F.drafts.length ? 'Cut again' : 'Start the cut'}</button></div>
  </div></div><div class="side" id="takeSide">${takeSide()}</div></div>`;
}

function drawCut() {
  if (!ui.brief) ui.brief = { length: 'brief', pace: 'calm', music: 'auto', ...F.brief };
  if (ui.brief.music === 'under') ui.brief.music = 'auto';
  const b = ui.brief;
  const L = F.length || {};
  const fromBrief = L.mode === 'between' ? `From the brief, ${len(L.min)}–${len(L.max)}` : L.mode === 'about' ? `From the brief, about ${len(L.min)}` : 'As the material needs';
  const o = (k, v, label) => `<button class="opt${b[k] === v ? ' on' : ''}" data-brief="${k}" data-v="${v}">${label}</button>`;
  const ready = F.takes.filter((t) => t.state === 'done' && !t.used_by).length;
  const rules = F.rules.length;
  $('main').innerHTML = `<div class="form">
    <h1>How should the ${F.drafts.length ? 'new' : 'first'} cut feel?</h1>
    <p class="lead">${ready} take${ready === 1 ? '' : 's'} to cut from. Answer what matters, skip the rest.</p>
    <label class="k">Length</label><div class="opts">${o('length', 'brief', fromBrief)}${o('length', 'shorter', 'Shorter')}${o('length', 'longer', 'Longer')}</div>
    <label class="k">Pace</label><div class="opts">${o('pace', 'calm', 'Calm')}${o('pace', 'steady', 'Steady')}${o('pace', 'lively', 'Lively')}</div>
    <label class="k">Music</label><div class="opts">${o('music', 'auto', 'Choose it for me')}${o('music', 'compose', 'Compose it')}${o('music', 'track', 'One track')}${o('music', 'none', 'No music')}</div>
    ${b.music === 'track' ? `<div style="margin-top:14px"><select class="pick" id="trackPick">${F.library.map((t) => `<option value="${esc(t.path)}"${t.path === b.track ? ' selected' : ''}>${esc(t.title)}${t.artist ? ' · ' + esc(t.artist) : ''}</option>`).join('')}</select></div>` : ''}
    ${b.music === 'compose' ? '<div style="margin-top:12px;font-size:12.5px" class="dim">An original score, made on this computer for this cut: nothing to license, nothing to be claimed.</div>' : ''}
    ${b.music !== 'none' && b.music !== 'compose' ? `<div style="margin-top:12px;font-size:12.5px" class="dim">${F.library.length} track${F.library.length === 1 ? '' : 's'} in your library · <button class="link" data-do="musicadd">Add music</button>${b.music === 'auto' ? ' · Claude picks per part, by your taste' : ''}</div>` : ''}
    <label class="k">Must keep</label><input class="field" data-text="keep" placeholder="A line, a shot, a moment" value="${esc(b.keep || '')}">
    <label class="k">Leave out</label><input class="field" data-text="leave" placeholder="Anything that must not be in it" value="${esc(b.leave || '')}">
    <label class="k">Anything else for this cut</label><textarea class="field" data-text="else" rows="2" placeholder="Open on the empty screen, not on my face.">${esc(b.else || '')}</textarea>
    <div style="margin-top:40px;display:flex;gap:18px;align-items:center">
      ${F.busy ? `<div class="busyline"><span class="pulse"></span>${esc(F.busy)}… this takes a minute or two.</div>` : `<button class="act" data-do="cut">Cut it</button><button class="quiet" data-do="justcut">Just cut it, use what you know</button>`}
    </div>
    <p class="dim" style="font-size:12.5px;margin-top:26px">Uses your ${rules} rule${rules === 1 ? '' : 's'}: ${F.rules.map(esc).join(' · ')}</p>
  </div>`;
}

// --- review ----------------------------------------------------------------------------------
let V = null;  // the review video element, kept across redraws so playback never restarts
function currentDraft() {
  return F.drafts.find((d) => d.n === ui.draft) || F.drafts[F.drafts.length - 1];
}
function stopReview() { if (V) { V.pause(); V = null; } }

function drawReview() {
  const d = currentDraft();
  if (!d) { screen = 'takes'; return draw(); }
  ui.draft = d.n;
  const keep = V && V.dataset.src === d.video && document.body.contains(V);
  if (!keep || !$('reviewStage')) {
    const opts = F.drafts.map((x) => `<option value="${x.n}"${x.n === d.n ? ' selected' : ''}>Draft ${x.n}</option>`).join('');
    $('main').innerHTML = `<div class="review"><div class="stage" id="reviewStage">
      <div class="top"><h1>${esc(F.name)}</h1><select id="draftPick">${opts}</select><span class="grow"></span>
        <button class="link" data-do="details">Details</button><button class="link" data-do="big" style="margin-left:18px">Big screen</button></div>
      <div class="screen" id="screen"></div>
      <div class="controls"><span class="num" id="time">00:00</span><span class="dim num">/ ${clock(d.length)}</span><span class="grow"></span>
        <button class="step" data-do="prevshot" title="Previous shot (Up)"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 5v14M18 5l-9 7 9 7z"/></svg></button>
        <button class="play" data-do="play" title="Play (Space)" id="playBtn"></button>
        <button class="step" data-do="nextshot" title="Next shot (Down)"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 5v14M6 5l9 7-9 7z"/></svg></button>
        <span class="grow"></span><span class="dim" style="font-size:12.5px">${d.shots.length} shots</span></div>
      <div class="tl" id="tl"></div>
    </div><div class="notes" id="notes"></div></div>`;
    const scr = $('screen');
    if (d.state === 'done' && d.video) {
      V = document.createElement('video');
      V.src = d.video; V.dataset.src = d.video; V.preload = 'auto';
      V.addEventListener('timeupdate', tickReview);
      V.addEventListener('play', playIcon); V.addEventListener('pause', playIcon);
      scr.appendChild(V);
      $('bigVideo').src = d.video;
    } else {
      V = null;
      scr.innerHTML = d.state === 'failed'
        ? `<div class="wait">The draft did not render: ${esc(d.error)}<br><br><button class="act" data-do="redraft">Render it again</button></div>`
        : `<div class="wait"><div class="busyline" id="draftProgress${d.n}" style="justify-content:center"><span class="pulse"></span>${d.state === 'composing' ? 'Composing the music for' : 'Rendering'} draft ${d.n}</div>
           ${d.summary ? `<p style="max-width:520px;margin:22px auto 0;font-size:14px;line-height:1.6">${esc(d.summary)}</p>` : ''}</div>`;
    }
    playIcon();
  }
  drawTimeline(d);
  drawNotes(d);
  tickReview();
}

function playIcon() {
  const b = $('playBtn'); if (!b) return;
  b.innerHTML = V && !V.paused
    ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>'
    : '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M7 4l13 8-13 8z"/></svg>';
}

function drawTimeline(d) {
  const tl = $('tl'); if (!tl) return;
  const total = d.length || 1;
  const shots = d.shots.map((s, i) => `<b data-shot="${i}" class="${s.over ? 'over' : ''}" style="width:${(s.end - s.start) / total * 100}%" title="Shot ${i + 1} · ${esc(s.name)}${s.over_name ? ' with ' + esc(s.over_name) + ' over it' : ''}"><span>${i + 1}</span></b>`).join('');
  const marks = F.comments.filter((c) => c.draft === d.n && c.shot).map((c) => `<i class="${c.state === 'open' ? 'open' : ''}" style="left:${c.t / total * 100}%"></i>`).join('');
  const w = d.wave || [];
  const step = Math.max(1, Math.floor(w.length / 400));
  const wave = w.filter((_, i) => i % step === 0).map((v) => `<i style="height:${Math.max(1, v / 100 * 34)}px"></i>`).join('');
  const music = (d.music || []).map((p) => { const a = d.shots[p.from].start, b = d.shots[p.to].end; return `<b style="left:${a / total * 100}%;width:${(b - a) / total * 100}%" title="${esc(p.title)}"><span>${esc(p.title)}</span></b>`; }).join('');
  tl.innerHTML = `<div class="marks">${marks}</div><div class="shots">${shots}</div><div class="wave2">${wave}</div><div class="music">${music}</div><div class="head2" id="head2"></div>
    <div class="times"><span>00:00</span><span>${clock(total / 2)}</span><span>${clock(total)}</span></div>`;
}

function shotIndex(d, t) {
  const i = d.shots.findIndex((s) => t >= s.start && t < s.end);
  return i < 0 ? d.shots.length - 1 : i;
}

function tickReview() {
  const d = currentDraft(); if (!d || !$('tl')) return;
  const t = V ? V.currentTime : 0;
  $('time').textContent = clock(t);
  $('head2').style.left = `${t / (d.length || 1) * 100}%`;
  const i = shotIndex(d, t);
  for (const b of document.querySelectorAll('.tl .shots b')) b.classList.toggle('on', +b.dataset.shot === i);
  const at = $('noteAt');
  if (at) at.textContent = ui.whole ? 'Whole film' : `${clock(t)} · Shot ${i + 1}`;
  if (ui.details && ui._shot !== i) { ui._shot = i; drawNotes(d); }
}

function drawNotes(d) {
  const box = $('notes'); if (!box) return;
  if (ui.details) {
    const t = V ? V.currentTime : 0;
    const i = shotIndex(d, t); ui._shot = i;
    const s = d.shots[i];
    box.innerHTML = `<div class="tabs"><button class="on">Shot ${i + 1}</button><span class="grow"></span><button data-do="details">Comments</button></div>
      <div class="details"><h2>Shot ${i + 1}</h2><div class="dim num" style="font-size:12.5px">${clock(s.start)} – ${clock(s.end)} · ${(s.end - s.start).toFixed(1)} s</div>
      <dl><dt>Voice</dt><dd>${esc(s.name)}, ${s.a.toFixed(2)} – ${s.b.toFixed(2)}</dd>
      <dt>Picture</dt><dd>${s.over ? esc(s.over_name) + ', from ' + s.over.at.toFixed(1) + ' s' : 'the same take'}</dd>
      ${s.why ? `<dt>Why</dt><dd>${esc(s.why)}</dd>` : ''}
      <dt>Music</dt><dd><select class="pick" id="shotMusic" data-shot="${i}">${musicOptions(d, i)}</select>${musicRights(d, i)}</dd></dl>
      <div class="words">${s.words.map((w) => `<i title="${w[0].toFixed(2)} s">${esc(w[2])}</i>`).join(' ') || '<span>No words: a picture or a pause.</span>'}</div></div>`;
    return;
  }
  const open = F.comments.filter((c) => c.state === 'open');
  if (ui.filter === 'open' && !open.length && F.comments.length) ui.filter = 'all';  // a round just ended: show the replies
  const list = F.comments.filter((c) => ui.filter === 'all' || (ui.filter === 'open' ? c.state === 'open' : c.state !== 'open'));
  const rounds = {};
  for (const c of list) (rounds[c.draft] = rounds[c.draft] || []).push(c);
  const groups = Object.keys(rounds).sort((a, b) => b - a).map((n) => {
    const cs = rounds[n];
    const doneIn = cs.find((c) => c.done_in)?.done_in;
    return `<div class="round"><b>Draft ${n}</b>${doneIn ? `done in draft ${doneIn}` : cs.some((c) => c.state === 'open') ? 'open' : ''}</div>` + cs.map((c) => `
      <div class="c" data-seek="${c.t}">${c.state === 'open' ? `<button class="x" data-uncomment="${c.id}">Remove</button>` : ''}
      <div class="at num">${c.shot ? `${clock(c.t)} · Shot ${c.shot}` : 'Whole film'} · You</div><div class="t">${esc(c.text)}</div>
      ${c.reply ? `<div class="r"><b>Claude</b>${esc(c.reply)}</div>` : ''}</div>`).join('');
  }).join('');
  const tab = (k, label) => `<button class="${ui.filter === k ? 'on' : ''}" data-filter="${k}">${label}</button>`;
  box.innerHTML = `<div class="tabs">${tab('open', `Open ${open.length || ''}`)}${tab('done', 'Done')}${tab('all', 'All')}</div>
    <div class="add"><div class="at num" id="noteAt"></div><textarea class="field" id="noteText" rows="1" placeholder="Comment on this moment (N)"></textarea>
      <div class="whole${ui.whole ? ' on' : ''}" data-do="whole"><i></i>About the whole film</div></div>
    <div class="list">${groups || '<div class="dim" style="font-size:13.5px;margin-top:18px">Watch, and when something is off, press N and say so. Notes wait here until you send them.</div>'}</div>
    <div class="send">${F.busy ? `<div class="busy"><span class="pulse"></span>${esc(F.busy)}…</div>` : `<button class="act" data-do="send" ${open.length ? '' : 'disabled'}>Send ${open.length || ''} comment${open.length === 1 ? '' : 's'}</button><button class="quiet" data-go="finish">Finish review</button>`}</div>`;
  const ta = $('noteText');
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); keepNote(ta.value); ta.value = ''; ta.blur(); }
    if (e.key === 'Escape') { ta.value = ''; ta.blur(); }
  });
  ta.addEventListener('focus', () => V && V.pause());
}

function keepNote(text, t) {
  if (!text.trim()) return;
  send({ do: 'comment', t: t ?? (V ? V.currentTime : 0), text, whole: ui.whole });
  ui.whole = false;
}

function seek(t) {
  if (!V) return;
  V.currentTime = Math.max(0, Math.min(V.duration || t, t));
  tickReview();
}

// --- big screen ------------------------------------------------------------------------------
function openBig() {
  const d = currentDraft(); if (!d || !V) return;
  const B = $('bigVideo');
  B.currentTime = V.currentTime; V.pause();
  $('big').hidden = false;
  B.play();
  B.ontimeupdate = () => { $('bigTime').textContent = clock(B.currentTime); const i = shotIndex(d, B.currentTime); $('bigShot').textContent = `Shot ${i + 1}`; };
}
function closeBig() {
  const B = $('bigVideo'); B.pause();
  $('big').hidden = true; $('bigNote').hidden = true;
  if (V) { V.currentTime = B.currentTime; tickReview(); }
}

// --- finish ----------------------------------------------------------------------------------
function drawFinish() {
  const d = F.drafts[F.drafts.length - 1];
  if (!d) { screen = 'takes'; return draw(); }
  const f = F.final || {};
  const open = F.comments.filter((c) => c.state === 'open').length;
  const q = (v, label) => `<button class="opt${ui.quality === v ? ' on' : ''}" data-quality="${v}">${label}</button>`;
  let body;
  if (f.state === 'working') {
    body = `<div class="busyline" id="finalProgress" style="margin-top:36px"><span class="pulse"></span>Rendering the final</div><p class="dim" style="font-size:13px">It runs on its own; you can close Eiga.</p>`;
  } else if (f.state === 'done') {
    body = `<div class="done">${f.video ? `<video src="${f.video}" controls preload="metadata"></video>` : ''}
      <div style="font-size:14px">${esc(f.path)}</div><p class="dim" style="font-size:13px">Draft ${f.draft}, ${f.quality === '4k' ? '4K' : '1080p'}, loudness set for streaming, captions beside it as a .srt file${f.record ? ', and “' + esc(f.record) + '”: which music plays where, its source and licence' : ''}.</p>
      <div style="display:flex;gap:18px;margin-top:22px"><button class="act" data-go="publish">Next: publish</button><button class="quiet" data-do="folder">Show the file</button><button class="quiet" data-do="render">Render again</button></div></div>`;
  } else {
    body = `${f.state === 'failed' ? `<p class="v-Redo" style="font-size:13.5px">The last render failed: ${esc(f.error)}</p>` : ''}
      <label class="k">Quality</label><div class="opts">${q('4k', '4K')}${q('1080p', '1080p')}</div>
      <label class="k">Captions</label><div class="opts"><button class="opt${ui.captions ? ' on' : ''}" data-captions="1">As a file beside the film</button><button class="opt${ui.captions ? '' : ' on'}" data-captions="0">None</button></div>
      <p class="dim" style="font-size:13px;margin-top:30px">Sound is set to streaming loudness; music stays under the voice.${open ? ` ${open} open comment${open === 1 ? ' stays' : 's stay'} open and ${open === 1 ? 'is' : 'are'} not applied.` : ''}</p>
      <div style="display:flex;gap:18px;margin-top:30px"><button class="act" data-do="render">Render final</button><button class="quiet" data-go="review">Back to review</button></div>`;
  }
  $('main').innerHTML = `<div class="form"><h1>Finish</h1><p class="lead">Draft ${d.n} · ${len(d.length)} · ${d.shots.length} shots</p>${body}</div>`;
}

// --- what you do ------------------------------------------------------------------------------
document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-step],[data-trashfilm],[data-deltake],[data-still],[data-title],[data-vis],[data-unrule],[data-go],[data-do],[data-open],[data-take],[data-len],[data-min],[data-max],[data-brief],[data-remove],[data-filter],[data-seek],[data-uncomment],[data-quality],[data-captions],.tl');
  if (!el) return;
  const ds = el.dataset;
  if (ds.step) { ui.step = +ds.step; ui.setupDrawn = false; return draw(); }
  if (ds.go && el.classList.contains('off')) {
    const why = { cut: 'Cut opens when a take is ready: film or add footage first.', review: 'Review opens after the first cut.', finish: 'Finish opens after the first cut.', publish: 'Publish opens when the final is rendered.' };
    return window.toast({ text: why[ds.go] || 'Not yet.' });
  }
  const was = ui.sure; ui.sure = '';
  if (ds.trashfilm) {
    e.stopPropagation();
    if (was === 'film:' + ds.trashfilm) return send({ do: 'film_trash', path: ds.trashfilm });
    ui.sure = 'film:' + ds.trashfilm; return draw();
  }
  if (ds.deltake) {
    if (was === 'take:' + ds.deltake) { ui.take = null; return send({ do: 'take_delete', id: ds.deltake }); }
    ui.sure = 'take:' + ds.deltake; $('takeSide').innerHTML = takeSide(); return;
  }
  if (was && screen === 'films') draw();
  if (ds.still) { keepPub(); ui.thumb = ds.still; return draw(); }
  if (ds.title) { keepPub(); ui.pub.title = ds.title; return draw(); }
  if (ds.vis) { keepPub(); ui.pub.visibility = ds.vis; return draw(); }
  if (ds.unrule) return send({ do: 'rule_remove', kind: ds.kind, i: +ds.unrule });
  if (el.classList.contains('tl')) {
    const d = currentDraft(); const r = el.getBoundingClientRect();
    return seek((e.clientX - r.left) / r.width * d.length);
  }
  if (ds.go) {
    if (ds.go === 'close') return send({ do: 'films' });
    if (ds.go === 'learned') { if (screen !== 'learned') ui.back = screen; send({ do: 'learned' }); }
    if (ds.go === 'back') { screen = F ? (ui.back && ui.back !== 'learned' ? ui.back : 'takes') : 'films'; return draw(); }
    screen = ds.go; return draw();
  }
  if (ds.open) return send({ do: 'open', path: ds.open });
  if (ds.remove) { send({ do: 'take_remove', id: ds.remove }); ui.take = null; return; }
  if (ds.uncomment) { e.stopPropagation(); return send({ do: 'comment_remove', id: ds.uncomment }); }
  if (ds.take) {
    ui.take = ds.take;
    for (const r of document.querySelectorAll('tr[data-take]')) r.classList.toggle('sel', r.dataset.take === ds.take);
    $('takeSide').innerHTML = takeSide();
    return;
  }
  if (ds.len) { ui.newFilm.length.mode = ds.len; return keepNewFields(); }
  if (ds.min) { const L = ui.newFilm.length; L.min = Math.max(30, L.min + +ds.min); L.max = Math.max(L.max, L.min + 30); return keepNewFields(); }
  if (ds.max) { const L = ui.newFilm.length; L.max = Math.max(L.min + 30, L.max + +ds.max); return keepNewFields(); }
  if (ds.brief) { keepBrief(); ui.brief[ds.brief] = ds.v; return draw(); }
  if (ds.filter) { ui.filter = ds.filter; return drawNotes(currentDraft()); }
  if (ds.seek) return seek(+ds.seek);
  if (ds.quality) { ui.quality = ds.quality; return draw(); }
  if (ds.captions) { ui.captions = ds.captions === '1'; return draw(); }
  switch (ds.do) {
    case 'newfilm': ui.newFilm = {}; screen = 'new'; return draw();
    case 'cancelnew': screen = 'films'; return draw();
    case 'create': {
      keepNewFields(false);
      const n = ui.newFilm;
      return send({ do: 'new', name: n.name, purpose: n.purpose, length: n.length, place: $('nPlace')?.value || '', footage: true });
    }
    case 'createscript': {
      keepNewFields(false);
      const n = ui.newFilm;
      return send({ do: 'new', name: n.name, purpose: n.purpose, length: n.length, place: $('nPlace')?.value || '' });
    }
    case 'prompter': return openPrompter();
    case 'setup': return send({ do: 'setup_open' });
    case 'assist': return toggleAssist();
    case 'assistsend': return askHelper();
    case 'assistforget': return send({ do: 'assist_forget' });
    case 'assistpics': return send({ do: 'assist_pictures' });
    case 'assistunpic': return send({ do: 'assist_picture_drop', file: ds.file });
    case 'tell': { const t = $('tellText'); if (!t.value.trim()) return; send({ do: 'assist', text: ds.prefix + t.value, screen }); t.value = ''; return openAssist(); }
    case 'kitadd': { const n = $('kitName'); if (!n.value.trim()) return; send({ do: 'kit_add', kind: $('kitKind').value, name: n.value }); n.value = ''; return; }
    case 'kitremove': return send({ do: 'kit_remove', name: ds.name });
    case 'placesave': { const n = $('placeName'); if (!n.value.trim()) return; send({ do: 'place_save', name: n.value, note: $('placeNote').value }); n.value = ''; $('placeNote').value = ''; return; }
    case 'placeuse': return send({ do: 'place_use', name: ds.name });
    case 'placeremove': return send({ do: 'place_remove', name: ds.name });
    case 'gainauto': return send({ do: 'gain_auto' });
    case 'phadd': return send({ do: 'place_photo_add', place: ds.place });
    case 'phcam': return send({ do: 'place_photo_camera', place: ds.place });
    case 'phphone': window.toast({ text: 'Asking the iPhone for a picture…' }); return send({ do: 'place_photo_phone', place: ds.place });
    case 'phremove': return send({ do: 'place_photo_remove', place: ds.place, file: ds.file });
    case 'placecheck': { const f = document.activeElement; if (f?.dataset?.phnote !== undefined) f.blur(); return send({ do: 'place_check', place: ds.place }); }
    case 'kitfix': return send({ do: 'kit_fix', kind: ds.kind, name: ds.name, old: ds.old || '' });
    case 'setupnext': ui.step = Math.min(SETUP_STEPS.length - 1, ui.step + 1); ui.setupDrawn = false; return draw();
    case 'setupback': ui.step = Math.max(0, ui.step - 1); ui.setupDrawn = false; return draw();
    case 'setupskip': return send({ do: 'setup_close' });
    case 'setupdone': return send({ do: 'setup_done', prompter: { speed: P.speed, size: P.size } });
    case 'setuplight': ui.light = { text: 'Looking…', busy: true }; drawLight(); return send({ do: 'setup_light' });
    case 'tryprompter': return openPrompter(SAMPLE);
    case 'scriptask': return askClaude();
    case 'scriptundo': return send({ do: 'script_undo' });
    case 'scriptforget': return send({ do: 'script_forget' });
    case 'add': return send({ do: 'add' });
    case 'cut': keepBrief(); return send({ do: 'cut', brief: ui.brief });
    case 'justcut': return send({ do: 'cut', brief: { length: 'brief', pace: 'calm', music: 'auto' } });
    case 'musicadd': if (screen === 'cut') keepBrief(); return send({ do: 'music_add' });
    case 'musicfolder': return send({ do: 'music_folder' });
    case 'plan': return send({ do: 'publish_plan' });
    case 'rec': return send({ do: (F.recording && F.recording.take) ? 'film_stop' : 'film_record' });
    case 'marker': return send({ do: 'film_marker' });
    case 'fullview': document.body.classList.toggle('fullview'); return;
    case 'card': ui.card = ds.path; ui.cardCid = !!(learned.library.find((t) => t.path === ds.path) || {}).content_id; return draw();
    case 'cardclose': ui.card = null; return draw();
    case 'cardcid': ui.cardCid = !ui.cardCid; el.classList.toggle('on', ui.cardCid); return;
    case 'cardsave': {
      const m = { do: 'music_card', path: ds.path, content_id: ui.cardCid };
      for (const f of document.querySelectorAll('[data-card]')) m[f.dataset.card] = f.value;
      ui.card = null; return send(m);
    }
    case 'stills': return send({ do: 'stills' });
    case 'upload': return upload();
    case 'publishgo': screen = 'publish'; return draw();
    case 'play': if (V) { if (V.paused) V.play(); else V.pause(); } return;
    case 'prevshot': case 'nextshot': return jumpShot(ds.do === 'nextshot' ? 1 : -1);
    case 'details': ui.details = !ui.details; return drawNotes(currentDraft());
    case 'whole': ui.whole = !ui.whole; el.classList.toggle('on', ui.whole); return tickReview();
    case 'big': return openBig();
    case 'send': return send({ do: 'send' });
    case 'redraft': return send({ do: 'redraft' });
    case 'render': return send({ do: 'final', quality: ui.quality, captions: ui.captions });
    case 'folder': return send({ do: 'folder', which: 'renders' });
  }
});

document.addEventListener('change', (e) => {
  if (e.target.id === 'shotMusic') {
    if (e.target.value === '__compose__') send({ do: 'compose' });
    else send({ do: 'music_set', shot: +e.target.dataset.shot, track: e.target.value });
    return;
  }
  if (e.target.id === 'placePick') { if (e.target.value === '__new__') return send({ do: 'setup_open' }); send({ do: 'place_use', name: e.target.value }); return; }
  if (e.target.id === 'nPlace') { ui.newFilm.place = e.target.value; return; }
  if (e.target.id === 'gain') { send({ do: 'gain', value: +e.target.value }); return; }
  if (e.target.id === 'setupCam') { S.camera = e.target.value; ui.light = null; drawLight(); send({ do: 'setup_device', camera: e.target.value }); return; }
  if (e.target.id === 'setupMic') { S.mic = e.target.value; send({ do: 'setup_device', mic: e.target.value }); return; }
  if (e.target.id === 'camPick') { send({ do: 'film_device', camera: e.target.value }); return; }
  if (e.target.id === 'micPick') { send({ do: 'film_device', mic: e.target.value }); return; }
  if (e.target.id === 'trackPick') { ui.brief.track = e.target.value; return; }
  if (e.target.id === 'draftPick') { ui.draft = +e.target.value; stopReview(); draw(); }
});

function keepNewFields(redraw = true) {
  ui.newFilm.name = $('nName')?.value ?? ui.newFilm.name;
  ui.newFilm.purpose = $('nPurpose')?.value ?? ui.newFilm.purpose;
  if (redraw) draw();
}
function keepBrief() {
  for (const f of document.querySelectorAll('[data-text]')) ui.brief[f.dataset.text] = f.value;
  if ($('trackPick')) ui.brief.track = $('trackPick').value;
  if (ui.brief.music === 'track' && !ui.brief.track && F.library[0]) ui.brief.track = F.library[0].path;
}
function jumpShot(dir) {
  const d = currentDraft(); if (!d || !V) return;
  const i = shotIndex(d, V.currentTime);
  const j = Math.max(0, Math.min(d.shots.length - 1, i + dir));
  seek(d.shots[j].start + 0.01);
}

document.addEventListener('keydown', (e) => {
  if (!$('prompter').hidden) return prompterKey(e);
  if (!$('big').hidden) {
    const B = $('bigVideo');
    if (!$('bigNote').hidden) {
      if (e.key === 'Enter') { keepNote($('bigNoteText').value, B.currentTime); $('bigNoteText').value = ''; $('bigNote').hidden = true; B.play(); }
      if (e.key === 'Escape') { $('bigNote').hidden = true; B.play(); }
      return;
    }
    if (e.key === 'Escape') closeBig();
    else if (e.key === ' ') { e.preventDefault(); if (B.paused) B.play(); else B.pause(); }
    else if (e.key === 'ArrowLeft') B.currentTime = Math.max(0, B.currentTime - 5);
    else if (e.key === 'ArrowRight') B.currentTime += 5;
    else if (e.key === 'n' || e.key === 'N') { e.preventDefault(); B.pause(); $('bigNote').hidden = false; $('bigNoteText').focus(); }
    return;
  }
  if (typing()) return;
  if ((e.key === 'c' || e.key === 'C') && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); return toggleAssist(); }
  if (screen === 'film') {
    if (e.key === 'r' || e.key === 'R') { e.preventDefault(); return send({ do: (F.recording && F.recording.take && !ui.stopping) ? 'film_stop' : 'film_record' }); }
    if (e.key === 'm' || e.key === 'M') return send({ do: 'film_marker' });
    if (e.key === 'f' || e.key === 'F') { document.body.classList.toggle('fullview'); return; }
    if ((e.key === 'p' || e.key === 'P') && (F.script || '').trim()) { e.preventDefault(); return openPrompter(); }
    if (e.key === 'Escape') { document.body.classList.remove('fullview'); return; }
  }
  if (F && screen !== 'new' && /^[1-7]$/.test(e.key)) {
    const go = ['script', 'film', 'takes', 'cut', 'review', 'finish', 'publish'][+e.key - 1];
    if (!document.querySelector(`.rail [data-go="${go}"]`)?.classList.contains('off')) { screen = go; draw(); }
    return;
  }
  if (screen === 'review' && V) {
    if (e.key === ' ' || e.key === 'k') { e.preventDefault(); if (V.paused) V.play(); else V.pause(); }
    else if (e.key === 'ArrowLeft') seek(V.currentTime - (e.shiftKey ? 10 : 2));
    else if (e.key === 'ArrowRight') seek(V.currentTime + (e.shiftKey ? 10 : 2));
    else if (e.key === ',') { V.pause(); seek(V.currentTime - 1 / 24); }
    else if (e.key === '.') { V.pause(); seek(V.currentTime + 1 / 24); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); jumpShot(-1); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); jumpShot(1); }
    else if (e.key === 'n' || e.key === 'N') { e.preventDefault(); $('noteText')?.focus(); }
    else if (e.key === 'f' || e.key === 'F') openBig();
    else if (e.key === 'd' || e.key === 'D') { ui.details = !ui.details; drawNotes(currentDraft()); }
    return;
  }
  if (screen === 'setup' && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
    ui.step = Math.max(0, Math.min(SETUP_STEPS.length - 1, (ui.step || 0) + (e.key === 'ArrowRight' ? 1 : -1)));
    ui.setupDrawn = false; return draw();
  }
  if (e.key === 'Escape' && screen === 'new') { screen = 'films'; draw(); }
});

// Drag a press along the timeline to scrub.
document.addEventListener('mousedown', (e) => {
  const tl = e.target.closest('.tl'); if (!tl || !V) return;
  const d = currentDraft(); const r = tl.getBoundingClientRect();
  const move = (ev) => seek(Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)) * d.length);
  const up = () => { window.removeEventListener('mousemove', move); window.removeEventListener('mouseup', up); };
  window.addEventListener('mousemove', move); window.addEventListener('mouseup', up);
});

draw();
try { send({ do: 'hello' }); } catch (e) { /* off-screen page check: no app behind it */ }

// --- music per shot --------------------------------------------------------------------------
function musicOptions(d, i) {
  const part = (d.music || []).find((p) => i >= p.from && i <= p.to);
  const now = part ? part.track : '';
  return `<option value=""${now ? '' : ' selected'}>No music</option><option value="__compose__">Compose a score for this cut…</option>` + F.library.map((t) => `<option value="${esc(t.path)}"${t.path === now ? ' selected' : ''}>${esc(t.title)}</option>`).join('');
}

function musicRights(d, i) {
  const part = (d.music || []).find((p) => i >= p.from && i <= p.to);
  const t = part && F.library.find((x) => x.path === part.track);
  if (!t) return '';
  return `<div class="dim" style="font-size:12px;margin-top:6px;line-height:1.5">${t.artist ? esc(t.artist) + ' · ' : ''}${t.source ? ext(t.source, 'source') : '<span class="cid">no source recorded</span>'} · ${t.licence ? esc(t.licence) : '<span class="cid">no licence recorded</span>'}${t.content_id ? ' · <span class="cid">Content ID</span>' : ''}</div>`;
}

// --- publish -----------------------------------------------------------------------------------
function keepPub() {
  if (!ui.pub) return;
  for (const f of document.querySelectorAll('[data-pub]')) ui.pub[f.dataset.pub] = f.value;
}
function upload() {
  keepPub();
  const p = ui.pub;
  send({ do: 'upload', title: p.title, description: p.description, tags: p.tags, visibility: p.visibility, thumbnail: ui.thumb });
}
function drawPublish() {
  const f = F.final || {};
  if (f.state !== 'done') { screen = 'finish'; return draw(); }
  const plan = F.publish || {};
  if (!ui.pub && plan.title) ui.pub = { title: plan.title, description: plan.description, tags: plan.tags, visibility: plan.visibility || 'PRIVATE' };
  if (!F.stills.length && !F.stills_busy && !ui._askedStills) { ui._askedStills = true; send({ do: 'stills' }); }
  if (!ui.thumb && F.stills.length) ui.thumb = F.stills[Math.min(1, F.stills.length - 1)].path;
  const y = F.youtube || {};
  const vis = (v, label) => `<button class="opt${ui.pub && ui.pub.visibility === v ? ' on' : ''}" data-vis="${v}">${label}</button>`;
  let left;
  if (!plan.title) {
    left = F.busy ? `<div class="busyline"><span class="pulse"></span>${esc(F.busy)}… title, description, tags and advice.</div>`
      : `<p class="lead">Claude reads the film and suggests a title, a description with chapters, tags, and what to watch out for before it goes out.</p><button class="act" data-do="plan">Prepare the upload</button>`;
  } else {
    const p = ui.pub;
    left = `
      <label class="k" style="margin-top:0">Title</label><input class="field" data-pub="title" value="${esc(p.title)}" maxlength="100">
      <div class="titles" style="margin-top:8px">${(plan.titles || []).filter((t) => t !== p.title).map((t) => `<button class="link" data-title="${esc(t)}" style="padding:4px 0">${esc(t)}</button>`).join('')}</div>
      <label class="k">Description</label><textarea class="field" data-pub="description" rows="10">${esc(p.description)}</textarea>
      <label class="k">Tags</label><textarea class="field" data-pub="tags" rows="2">${esc(p.tags)}</textarea>
      <label class="k">Thumbnail</label>
      <div class="stills">${F.stills.map((s) => `<img src="${s.url}" data-still="${esc(s.path)}" class="${s.path === ui.thumb ? 'on' : ''}">`).join('') || `<div class="dim" style="font-size:13px">${F.stills_busy ? 'Picking stills from the film…' : 'No stills yet.'}</div>`}</div>
      <label class="k">Who can watch</label><div class="opts">${vis('PRIVATE', 'Private')}${vis('UNLISTED', 'Unlisted')}${vis('PUBLIC', 'Public')}</div>
      <div style="margin-top:34px;display:flex;gap:18px;align-items:center">
        ${y.state === 'working' ? `<div class="busyline" id="ytProgress"><span class="pulse"></span>Uploading through YouTube Studio in Mado</div>`
          : `<button class="act" data-do="upload">${y.state === 'done' ? 'Upload again' : 'Upload to YouTube'}</button><button class="quiet" data-do="plan">Suggest again</button>`}
      </div>
      ${y.state === 'done' ? `<p style="font-size:14px;margin-top:18px">On YouTube${y.visibility ? ', ' + esc(y.visibility.toLowerCase()) : ''}: <span class="dim">${esc(y.url || 'see YouTube Studio')}</span></p>` : ''}
      ${y.state === 'failed' ? `<p class="v-Redo" style="font-size:13.5px;margin-top:18px">${esc(y.error)}</p>` : ''}
      <p class="dim" style="font-size:12.5px;margin-top:18px">Eiga fills in YouTube Studio in Mado, where you are signed in. Nothing is public unless you choose Public.</p>`;
  }
  const advice = (plan.advice || []).map((a) => `<li class="${a.kind === 'warn' ? 'warn' : ''}">${esc(a.text)}</li>`).join('');
  const right = `
    ${plan.when ? `<label class="k" style="margin-top:0">When</label><div style="font-size:14px;line-height:1.5">${esc(plan.when)}</div>` : ''}
    ${advice ? `<label class="k">Before it goes out</label><ul class="advice">${advice}</ul>` : ''}
    ${(F.used_music || []).length ? `<label class="k">Music and rights</label><ul class="advice">${F.used_music.map((m) => `<li class="${m.content_id || !m.licence ? 'warn' : ''}">${ext(m.source, m.original_title || m.title)}${m.artist ? ' · ' + esc(m.artist) : ''}<br><span class="dim">${m.licence ? ext(m.licence_url, m.licence) : 'licence not recorded'}${m.content_id ? ' · Content ID: may be claimed, ads money can go to the owner' : ''}</span></li>`).join('')}</ul><p class="dim" style="font-size:12px">Credits are in the description; the record is beside the film.</p>` : ''}
    ${(plan.shorts || []).length ? `<label class="k">Shorts from it</label><ul class="advice">${plan.shorts.map((s) => `<li>${esc(s.title)} <span class="dim num">${clock(s.start)}–${clock(s.end)}</span></li>`).join('')}</ul>` : ''}`;
  $('main').innerHTML = `<div class="wide"><div class="head"><h1>Publish</h1><span class="sub">${esc(F.name)} · ${esc(f.quality === '4k' ? '4K' : '1080p')}</span></div>
    <div class="cols" style="margin-top:30px"><div>${left}</div><div>${right}</div></div></div>`;
}

// --- what Eiga learned --------------------------------------------------------------------------
function drawLearned() {
  document.body.classList.toggle('infilm', !!F);
  $('rail').hidden = !F;
  const L = learned;
  if (!L) { $('main').innerHTML = '<div class="wide dim">Reading…</div>'; return; }
  const list = (rules, kind) => `<ul class="rules">${rules.map((r, i) => `<li><span>${esc(r)}</span><button class="link" data-unrule="${i}" data-kind="${kind}">Forget</button></li>`).join('')}</ul>
    <input class="field" data-addrule="${kind}" placeholder="Add one, Enter to keep">`;
  const lib = L.library.map((t, i) => ui.card === t.path ? `<tr><td colspan="6"><div class="card">
      <input class="field" data-card="title" value="${esc(t.title)}" placeholder="Title">
      <input class="field" data-card="artist" value="${esc(t.artist)}" placeholder="By">
      <input class="field" data-card="source" value="${esc(t.source)}" placeholder="Where it comes from (a link)">
      <input class="field" data-card="licence" value="${esc(t.licence)}" placeholder="Licence, e.g. Pixabay Content License, CC BY 4.0">
      <input class="field" data-card="licence_url" value="${esc(t.licence_url)}" placeholder="Link to the licence">
      <input class="field" data-card="credit" value="${esc(t.credit)}" placeholder="Credit line for the description">
      <label class="whole${t.content_id ? ' on' : ''}" data-do="cardcid"><i></i>Registered with Content ID (may be claimed)</label>
      <div style="display:flex;gap:18px;margin-top:14px"><button class="act" data-do="cardsave" data-path="${esc(t.path)}">Keep</button><button class="quiet" data-do="cardclose">Cancel</button></div></div></td></tr>`
    : `<tr><td>${ext(t.source, t.title)}${t.content_id ? ' <span class="cid">Content ID</span>' : ''}</td><td class="dim">${esc(t.artist)}</td><td class="dim">${t.licence ? ext(t.licence_url, t.licence) : '<span class="cid">licence not recorded</span>'}</td><td class="num dim">${t.bpm ? t.bpm + ' bpm' : t.heard ? '' : '…'}</td><td class="num dim">${len(t.duration)}</td><td><button class="link" data-do="card" data-path="${esc(t.path)}">Edit</button></td></tr>`).join('');
  $('main').innerHTML = `<div class="wide">
    <div class="head"><h1>What Eiga learned</h1><span class="grow"></span><button class="quiet" data-go="back">Back</button></div>
    <p class="lead">From your notes and changes. Claude follows these in every cut; after each finished film it tidies them.</p>
    <div class="cols"><div>
      <label class="k">How you cut</label>${list(L.rules, 'cut')}
      <label class="k" style="margin-top:44px">Your music</label>${list(L.music_rules, 'music')}
      ${L.music_log.length ? `<label class="k" style="margin-top:44px">Music you changed by hand</label><ul class="advice">${L.music_log.slice().reverse().map((x) => `<li class="dim">${esc(x)}</li>`).join('')}</ul>` : ''}
    </div><div>
      <label class="k" style="margin-top:0">Music library</label>
      <p class="dim" style="font-size:13px;line-height:1.5">${esc(L.folder)}${L.listening ? ' · listening to new tracks…' : ''}</p>
      <div style="display:flex;gap:18px"><button class="link" data-do="musicadd">Add music</button><button class="link" data-do="musicfolder">Open the folder</button></div>
    </div></div>
    <table class="list" style="margin-top:36px"><tr><th>Track</th><th>By</th><th>Licence</th><th>Tempo</th><th>Length</th><th></th></tr>${lib || '<tr><td colspan="6" class="dim">No music yet.</td></tr>'}</table>
  </div>`;
  for (const f of document.querySelectorAll('[data-addrule]')) {
    f.addEventListener('keydown', (e) => { if (e.key === 'Enter' && f.value.trim()) { send({ do: 'rule_add', kind: f.dataset.addrule, text: f.value }); f.value = ''; } });
  }
}

// --- filming -------------------------------------------------------------------------------------
let devices = null, lastLive = null;
window.showDevices = (d) => { devices = d; if (screen === 'film') drawFilm(); };
window.live = (d) => {
  lastLive = d;
  if (screen !== 'film' || !$('preview')) return;
  const cam = d.camera || {};
  const url = d.port ? `http://127.0.0.1:${d.port}/stream` : '';
  if (cam.dev && url && $('preview').dataset.src !== url) { $('preview').src = url; $('preview').dataset.src = url; }
  $('preview').hidden = !cam.dev;
  $('noCam').hidden = !!cam.dev;
  $('camMode').textContent = cam.error ? cam.error : cam.mode || '';
  const rec = d.recording > 0;
  document.body.classList.toggle('recording', rec);
  $('recTime').textContent = rec ? clock(d.recording) : '';
  $('recBtn').textContent = rec ? 'Stop (R)' : 'Record (R)';
  $('recWhat').textContent = rec ? `${d.take}${d.markers ? ' · ' + d.markers + ' marked' : ''}` : '';
  const s = d.sound || {};
  $('soundAdvice').textContent = s.advice || '';
  $('soundAdvice').className = s.ok === false ? 'v-Redo' : '';
  $('peak').textContent = s.peak != null ? `${s.peak} dBFS` : '–';
  $('gap').innerHTML = s.gap != null ? `${s.gap} dB <span class="dim">· aim 35</span>` : '<span class="dim">say something</span>';
  const lvl = Math.max(0, Math.min(1, ((s.now ?? -80) + 60) / 60));
  $('meter').style.width = `${lvl * 100}%`;
  $('meter').classList.toggle('hot', (s.peak ?? -99) > -1.5);
  const p = d.phone || {};
  $('phoneState').innerHTML = p.phone ? `Connected${p.state && p.state !== 'idle' ? ' · ' + esc(p.state) : ''}` : `Not connected. On the iPhone, open ${p.address ? `<b>${esc(p.address)}film</b>` : 'the camera page (set it up with Kūhaku’s eye)'} in Safari and turn the camera on.`;
  if ($('phonePic')) {
    $('phonePic').hidden = !p.phone;
    if (p.phone && devices && devices.phone_frame) $('phonePic').src = devices.phone_frame + '&t=' + Date.now();
  }
};

function drawFilm() {
  if (!ui.filmOn) { ui.filmOn = true; send({ do: 'film_open' }); }
  const filmed = F.takes.filter((t) => t.filmed || t.state === 'working').slice(-6).reverse();
  const camOpts = devices ? `<option value="">None: the camera records itself</option>` + devices.cameras.map((c) => `<option value="${esc(c.dev)}"${c.dev === devices.camera ? ' selected' : ''}>${esc(c.name)} · ${esc(c.mode)}</option>`).join('') : '<option>Looking…</option>';
  const micOpts = devices ? devices.mics.map((m) => `<option value="${esc(m.name)}"${m.name === devices.mic ? ' selected' : ''}>${esc(m.label)}</option>`).join('') : '<option>Looking…</option>';
  $('main').innerHTML = `<div class="filming"><div class="stage2">
      <div class="top"><h1>${esc(F.name)}</h1><span class="dim num" id="camMode"></span><span class="grow"></span><span class="rectime num" id="recTime"></span></div>
      <div class="viewer"><img id="preview" alt="" hidden><div class="dim" id="noCam" style="font-size:14px;text-align:center;max-width:420px;line-height:1.6">No camera here. Record on the camera (or the phone) and bring the files in with Add footage; Eiga still checks the sound and counts the takes.</div>
        <img id="phonePic" class="phonepic" alt="" hidden></div>
      <div class="controls"><button class="act rec" id="recBtn" data-do="rec">Record (R)</button><button class="quiet" data-do="marker">Mark a moment (M)</button>${(F.script || '').trim() ? '<button class="quiet" data-do="prompter">Prompter (P)</button>' : ''}<span id="recWhat" class="dim"></span><span class="grow"></span><button class="link" data-do="fullview">Full view (F)</button></div>
    </div><div class="side">
      <label class="k" style="margin-top:0">Where</label><select class="pick" id="placePick"><option value="">${K.places.length ? 'No place chosen' : 'No places yet'}</option>${K.places.map((p) => `<option${p.name === K.place ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}<option value="__new__">Set up a new place…</option></select>
      <label class="k">Camera</label><select class="pick" id="camPick">${camOpts}</select>
      <label class="k">Microphone</label><select class="pick" id="micPick">${micOpts}</select>
      ${gainHtml()}
      <label class="k">iPhone, a second angle</label><div id="phoneState" style="font-size:13px;line-height:1.5" class="dim">…</div>
      <label class="k">Sound</label><div class="meter"><i id="meter"></i></div>
      <dl><dt>Peak</dt><dd class="num" id="peak">–</dd><dt>Voice over room</dt><dd class="num" id="gap">–</dd></dl>
      <div id="soundAdvice" style="font-size:13.5px;line-height:1.5"></div>
      <label class="k">Takes</label>
      <table class="list">${filmed.map((t) => `<tr><td>${esc(t.name)}</td><td class="num dim">${len(t.duration)}</td><td class="${t.verdict ? 'v-' + esc(t.verdict) : 'dim'}">${esc(t.verdict || t.step || 'Reading')}</td></tr>`).join('') || '<tr><td class="dim">None yet.</td></tr>'}</table>
      <div style="margin-top:24px"><button class="act" data-go="cut" ${F.takes.some((t) => t.state === 'done' && !t.used_by) ? '' : 'disabled'}>Next: cut</button></div>
    </div></div>`;
  if (lastLive) window.live(lastLive);
}

// --- script --------------------------------------------------------------------------------------
const words = (t) => (t.match(/\S+/g) || []).length;
function scriptCount(t) {
  const n = words(t);
  return n ? `${n} words · about ${len(n / 140 * 60)} spoken` : '';
}
function chatHtml() {
  const msgs = (F.script_chat || []).map((c) => `<div class="m ${c.who === 'claude' ? 'claude' : ''}"><b>${c.who === 'claude' ? 'Claude' : 'You'}</b>${esc(c.text)}</div>`).join('')
    || '<div class="dim">Ask Claude to write it with you: “Write a first draft from the purpose”, “Make the opening shorter”, “Say it more like I talk”. Claude sees the script as it is now.</div>';
  return `<div class="askhead"><h2>Claude</h2><span class="grow"></span>${(F.script_chat || []).length ? '<button class="link" data-do="scriptforget">Start the talk again</button>' : ''}</div>
    <div class="msgs" id="msgs">${msgs}${F.busy ? `<div class="busy"><span class="pulse"></span>${esc(F.busy)}…</div>` : ''}</div>
    <div class="ask"><textarea class="askbox" id="askText" rows="3" placeholder="Ask Claude here, e.g. “Write a 2 minute script that shows off Kūhaku”"${F.busy ? ' disabled' : ''}></textarea>
    <div style="display:flex;gap:18px;margin-top:12px;align-items:center">${F.script_undo ? '<button class="link" data-do="scriptundo">Undo Claude’s change</button>' : ''}<span class="grow"></span><span class="dim" style="font-size:12px">Enter</span><button class="act" data-do="scriptask"${F.busy ? ' disabled' : ''}>Ask Claude</button></div></div>`;
}
function drawScript() {
  const ta = $('scriptText');
  if (ui.scriptDrawn && ta) {
    if (ui.scriptV !== F.script_v) { ta.value = F.script || ''; ui.scriptV = F.script_v; $('scriptCount').textContent = scriptCount(ta.value); }
    const draft = $('askText')?.value || '';
    $('chat').innerHTML = chatHtml();
    if ($('askText')) { $('askText').value = draft; if (!F.busy && ui.askFocus) $('askText').focus(); }
    $('msgs').scrollTop = 1e9;
    return;
  }
  ui.scriptDrawn = true; ui.scriptV = F.script_v;
  $('main').innerHTML = `<div class="scriptpage"><div class="work">
      <div class="head"><h1>Script</h1><span class="sub">${esc(F.name)}</span><span class="grow"></span><button class="quiet" data-do="prompter">Prompter</button></div>
      <p class="lead" style="margin-bottom:14px">What you will say. Write it here, or ask Claude on the right to write or change it. It is kept as you type.</p>
      <textarea class="script" id="scriptText" placeholder="Your words, as you will say them. To have Claude write them, ask in the box on the right."></textarea>
      <div class="foot"><span class="note num" id="scriptCount"></span><span class="grow"></span><button class="act" data-go="film">Next: film it</button></div>
    </div><div class="chat" id="chat"></div></div>`;
  const t = $('scriptText');
  t.value = F.script || '';
  $('scriptCount').textContent = scriptCount(t.value);
  t.addEventListener('input', () => {
    F.script = t.value; $('scriptCount').textContent = scriptCount(t.value);
    clearTimeout(ui.scriptSave); ui.scriptSave = setTimeout(() => send({ do: 'script_save', text: t.value }), 600);
  });
  $('chat').innerHTML = chatHtml();
  $('msgs').scrollTop = 1e9;
}
function askClaude() {
  const a = $('askText'); if (!a || !a.value.trim() || F.busy) return;
  clearTimeout(ui.scriptSave);
  ui.askFocus = true;
  send({ do: 'script_ask', text: a.value, script: $('scriptText') ? $('scriptText').value : F.script });
  a.value = '';
}
document.addEventListener('keydown', (e) => {
  if (e.target.id === 'askText' && e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); askClaude(); }
}, true);

// --- prompter --------------------------------------------------------------------------------------
const P = { on: false, speed: 40, size: 46, last: 0, y: 0 };
function openPrompter(sample) {
  const text = sample || ($('scriptText') ? $('scriptText').value : F.script) || '';
  const keep = (F || films || {}).prompter || {};
  if (!P.opened) { P.opened = true; P.speed = keep.speed || P.speed; P.size = keep.size || P.size; }
  if (!text.trim()) return window.toast({ text: 'Write the script first.' });
  $('ptext').textContent = text;
  $('prompter').hidden = false;
  P.on = false; P.y = 0; $('ptext').scrollTop = 0;
  document.documentElement.style.setProperty('--psize', P.size + 'px');
  promptBar();
  requestAnimationFrame(promptRun);
}
function closePrompter() {
  P.on = false; $('prompter').hidden = true;
  send({ do: 'prompter_keep', speed: P.speed, size: P.size });
  if (screen === 'setup') { ui.setupDrawn = false; draw(); }
}
function promptBar() {
  $('pSpeed').textContent = P.speed;
  $('pRec').textContent = (lastLive && lastLive.recording > 0) ? clock(lastLive.recording) : '';
}
function promptRun(now) {
  if ($('prompter').hidden) return;
  const dt = P.last ? Math.min(0.1, (now - P.last) / 1000) : 0; P.last = now;
  const box = $('ptext');
  if (P.on) { P.y += P.speed * dt; box.scrollTop = P.y; if (box.scrollTop + 1 < Math.floor(P.y) - 2) P.on = false; }
  else P.y = box.scrollTop;
  promptBar();
  requestAnimationFrame(promptRun);
}
function prompterKey(e) {
  const k = e.key;
  if (k === 'Escape') closePrompter();
  else if (k === ' ') P.on = !P.on;
  else if (k === 'ArrowUp') P.speed = Math.min(200, P.speed + 5);
  else if (k === 'ArrowDown') P.speed = Math.max(5, P.speed - 5);
  else if (k === '+' || k === '=') P.size = Math.min(96, P.size + 4);
  else if (k === '-') P.size = Math.max(24, P.size - 4);
  else if (k === 'PageUp' || k === 'ArrowLeft') { $('ptext').scrollTop -= 120; }
  else if (k === 'PageDown' || k === 'ArrowRight') { $('ptext').scrollTop += 120; }
  else if ((k === 'r' || k === 'R') && F && screen === 'film') send({ do: (F.recording && F.recording.take) ? 'film_stop' : 'film_record' });
  else if ((k === 'm' || k === 'M') && F && screen === 'film') send({ do: 'film_marker' });
  else return;
  e.preventDefault();
  document.documentElement.style.setProperty('--psize', P.size + 'px');
  promptBar();
}

// --- the setup assistant ---------------------------------------------------------------------------
const SETUP_STEPS = ['Your kit', 'Where you film', 'Camera', 'Light', 'Microphone', 'iPhone', 'Prompter'];
const SAMPLE = 'This is how the prompter reads.\n\nThe words move up by themselves while you talk.\n\nSpace starts and stops them. The arrows up and down change the speed; plus and minus change the size.\n\nRead along the red line, and look into the camera now and then.\n\nWhen it feels right, press Escape.';
let S = null, setupLast = null;
window.showSetup = (d) => { S = d; const k = d.prompter || {}; P.size = k.size || P.size; P.speed = k.speed || P.speed; P.opened = true; ui.step = 0; ui.light = null; screen = 'setup'; F = null; ui.setupDrawn = false; draw(); };
window.setupLive = (d) => { setupLast = d; if (screen === 'setup') liveSetup(); };
window.setupLight = (d) => { ui.light = d; drawLight(); };

function drawSetup() {
  if (!S) { $('main').innerHTML = '<div class="form dim">Looking for the camera and microphones…</div>'; return; }
  if (ui.setupDrawn) return liveSetup();
  ui.setupDrawn = true;
  const step = ui.step || 0;
  const dots = SETUP_STEPS.map((n, i) => `<button class="${i === step ? 'on' : i < step ? 'past' : ''}" data-step="${i}">${n}</button>`).join('');
  const camOpts = `<option value="">None: my camera records by itself</option>` + S.cameras.map((c) => `<option value="${esc(c.dev)}"${c.dev === S.camera ? ' selected' : ''}>${esc(c.name)} · ${esc(c.mode)}</option>`).join('');
  const micOpts = S.mics.map((m) => `<option value="${esc(m.name)}"${m.name === S.mic ? ' selected' : ''}>${esc(m.label)}</option>`).join('') || '<option value="">No microphone found</option>';
  const pic = '<div class="viewer"><img id="sPreview" alt="" hidden><div class="dim" id="sNoCam">No camera picture.</div></div>';
  let left = '', right = '';
  if (step === 0) {
    left = `<h1>What you film with</h1><p class="lead">Cameras, microphones, lights, stands. Eiga and Claude remember it and use it when they advise you. Add things one by one, or just tell Claude what you have.</p>
      <div class="addrow"><select class="pick" id="kitKind">${['camera', 'microphone', 'light', 'stand', 'other'].map((k) => `<option>${k}</option>`).join('')}</select><input class="field" id="kitName" placeholder="e.g. Rode Wireless GO, two LED panels"><button class="quiet" data-do="kitadd">Add</button></div>
      ${tellClaude('I have a Sony ZV-E10, a Rode clip-on mic, a ring light and a small softbox…', 'Add this to my kit: ')}`;
    right = '<div id="kitList"></div><div id="kitPics"></div>';
  } else if (step === 1) {
    left = `<h1>Where you film</h1><p class="lead">A place remembers its camera, microphone and level, so next time you just choose it. Describe it: windows, lamps, noise, what is behind you.</p>
      <input class="field" id="placeName" placeholder="Name, e.g. Desk at home">
      <textarea class="field" id="placeNote" rows="3" placeholder="Window on my left, white wall behind me, a bit of street noise"></textarea>
      <div style="margin-top:14px"><button class="quiet" data-do="placesave">Keep this place</button></div>
      ${tellClaude('I film at my desk, window to the left, bookshelf behind me…', 'Make this my filming place: ')}`;
    right = '<div id="placeList"></div>';
  } else if (step === 2) {
    left = `<h1>Your camera</h1><p class="lead">Choose what films you. A webcam or a camera in USB mode shows here and Eiga records it. A camera that records to its own card works too: you bring the files in after.</p>
      <label class="k">Camera</label><select class="pick" id="setupCam">${camOpts}</select>
      <p class="dim tip">Put it at eye height, about an arm and a half away. Eyes about a third down from the top, a little room above your head.</p>`;
    right = pic;
  } else if (step === 3) {
    left = `<h1>Light</h1><p class="lead">Sit where you will film, then let Eiga look.</p>
      <p class="dim tip">The best light is in front of you: face a window, or put a lamp beside the camera. A window behind you makes your face dark.</p>
      <button class="act" data-do="setuplight" style="margin-top:18px">Check the light</button><div id="lightOut" class="lightout"></div>`;
    right = pic;
  } else if (step === 4) {
    left = `<h1>Microphone</h1><p class="lead">Choose the microphone, stay quiet for a few seconds, then read the line below aloud, as you will talk in the film.</p>
      <label class="k">Microphone</label><select class="pick" id="setupMic">${micOpts}</select>
      ${gainHtml()}
      <p class="dim tip">Talk, then “Set the level for me”: it aims your loudest words at about −12 dBFS. The laptop’s own microphones hear the room too. A clip-on or USB mic close to your mouth sounds much better; it shows up here under its own name when you plug it in.</p>`;
    right = `<div class="readme">“Hello, this is a short test. I’m sitting where I will film, and I’m talking the way I’ll talk in the video.”</div>
      <label class="k">Level</label><div class="meter"><i id="sMeter"></i></div>
      <dl class="sdl"><dt>Peak</dt><dd class="num" id="sPeak">–</dd><dt>Voice over room</dt><dd class="num" id="sGap">–</dd></dl>
      <div id="sAdvice" class="advice1"></div>`;
  } else if (step === 5) {
    left = `<h1>iPhone, a second angle</h1><p class="lead">Optional. The iPhone can film from another side at the same time; Eiga starts and stops it with the laptop.</p>
      <p class="dim tip">On the iPhone, open the camera page in Safari and turn the camera on. Put it on a stand to the side of you.</p><div id="sPhone" class="phoneline"></div>`;
    right = '<div class="viewer"><img id="sPhonePic" alt="" hidden><div class="dim" id="sNoPhone">Not connected. You can skip this.</div></div>';
  } else {
    left = `<h1>Prompter</h1><p class="lead">Your script, in big words that move up while you talk. Try it and set the size and speed you like; Eiga keeps them.</p>
      <p class="dim tip">Read along the red line. Look into the camera at the end of a thought, not only at the words. Put the window with the prompter just under the camera.</p>
      <button class="act" data-do="tryprompter" style="margin-top:18px">Try the prompter</button>
      <p class="dim" style="font-size:13px;margin-top:18px">Size ${P.size} · speed ${P.speed}</p>`;
    right = `<div class="readme">That’s all. Next: a new film. Write the script with Claude, then film it with the prompter.</div>`;
  }
  const last = step === SETUP_STEPS.length - 1;
  $('main').innerHTML = `<div class="setup"><div class="steps">${dots}<span class="grow"></span><button class="link" data-do="setupskip">Close</button></div>
    <div class="cols2"><div>${left}</div><div>${right}</div></div>
    <div class="foot">${step ? '<button class="quiet" data-do="setupback">Back</button>' : ''}<span class="grow"></span>
      ${last ? '<button class="act" data-do="setupdone">Done</button>' : '<button class="act" data-do="setupnext">Next</button>'}</div></div>`;
  if (step === 3) drawLight();
  drawKitLists();
  liveSetup();
}
function drawLight() {
  const o = $('lightOut'); if (!o) return;
  const L = ui.light;
  o.innerHTML = !L ? '' : `<p>${esc(L.text)}</p>${L.claude ? `<p><b>Claude:</b> ${esc(L.claude)}</p>` : L.busy ? '<div class="busyline"><span class="pulse"></span>Claude is looking at the picture…</div>' : ''}`;
}
function liveSetup() {
  const d = setupLast; if (!d || !S) return;
  const img = $('sPreview');
  if (img) {
    const url = d.port ? `http://127.0.0.1:${d.port}/stream` : '';
    const on = !!(d.camera && d.camera.dev && url);
    if (on && img.dataset.src !== url) { img.src = url; img.dataset.src = url; }
    img.hidden = !on; $('sNoCam').hidden = on;
    if (!on) $('sNoCam').textContent = d.camera && d.camera.error ? d.camera.error : S.camera ? 'Starting the camera…' : 'No camera chosen: you will bring the files in.';
  }
  const s = d.sound || {};
  if ($('sMeter')) {
    $('sMeter').style.width = `${Math.max(0, Math.min(1, ((s.now ?? -80) + 60) / 60)) * 100}%`;
    $('sMeter').classList.toggle('hot', (s.peak ?? -99) > -1.5);
    $('sPeak').textContent = s.peak != null ? `${s.peak} dBFS` : '–';
    $('sGap').innerHTML = s.gap != null ? `${s.gap} dB <span class="dim">· aim 35</span>` : '<span class="dim">say something</span>';
    $('sAdvice').textContent = s.advice || ''; $('sAdvice').className = 'advice1' + (s.ok === false ? ' v-Redo' : '');
  }
  const p = d.phone || {};
  if ($('sPhone')) {
    $('sPhone').innerHTML = p.phone ? 'Connected.' : `Not connected yet.${p.address ? ` The page: <b>${esc(p.address)}film</b>` : ' Set up Kūhaku’s eye first to get the address.'}`;
    $('sPhonePic').hidden = !p.phone; $('sNoPhone').hidden = !!p.phone;
  }
}

// --- kit, places and the level ------------------------------------------------------------------
let K = { kit: [], places: [], place: '', gain: null, devices: {} };
window.showKit = (d) => {
  K = d;
  drawKitLists();
  const g = $('gain');
  if (g && d.gain != null && document.activeElement !== g) { g.value = d.gain; $('gainVal').textContent = d.gain + ' %'; }
  if (screen === 'film' && $('placePick') && !typing()) drawFilm();
};
function gainHtml() {
  const g = K.gain;
  return `<label class="k">Level</label><div class="gainrow"><input type="range" id="gain" min="5" max="150" step="1" value="${g ?? 100}"${g == null ? ' disabled' : ''}><span class="num" id="gainVal">${g == null ? '–' : g + ' %'}</span></div>
    <button class="link" data-do="gainauto" style="margin-top:8px">Set the level for me</button>`;
}
document.addEventListener('input', (e) => { if (e.target.id === 'gain') $('gainVal').textContent = e.target.value + ' %'; });
function tellClaude(example, prefix) {
  return `<label class="k">Or tell Claude</label><textarea class="askbox" id="tellText" rows="3" placeholder="${esc(example)}"></textarea>
    <div style="margin-top:10px"><button class="act" data-do="tell" data-prefix="${esc(prefix)}">Tell Claude</button></div>`;
}
function drawKitLists() {
  const kl = $('kitList');
  if (kl) {
    const groups = ['camera', 'microphone', 'light', 'stand', 'other'].map((k) => {
      const items = K.kit.filter((x) => x.kind === k);
      return items.length ? `<label class="k">${k === 'other' ? 'Other' : k[0].toUpperCase() + k.slice(1) + 's'}</label><ul class="kit">${items.map((x) => `<li><span>${esc(x.name)}${x.note ? ` <span class="dim">· ${esc(x.note)}</span>` : ''}</span><button class="link" data-do="kitremove" data-name="${esc(x.name)}">Remove</button></li>`).join('')}</ul>` : '';
    }).join('');
    kl.innerHTML = groups || '<div class="dim" style="font-size:14px;line-height:1.6">Nothing yet. Only the laptop’s camera and microphones are known.</div>';
  }
  const kp = $('kitPics');
  if (kp && K.kit_pictures && !(kp.contains(document.activeElement) && document.activeElement.tagName === 'INPUT')) kp.innerHTML = placePhotos(K.kit_pictures);
  const pl = $('placeList');
  if (pl && !(pl.contains(document.activeElement) && document.activeElement.tagName === 'INPUT')) {
    pl.innerHTML = K.places.length ? `<ul class="kit">${K.places.map((p) => `<li class="${p.name === K.place ? 'cur' : ''}"><span>${esc(p.name)}${p.name === K.place ? ' <span class="dim">· in use</span>' : ''}${p.note ? `<br><span class="dim">${esc(p.note)}</span>` : ''}</span>
      <span style="white-space:nowrap">${p.name === K.place ? '' : `<button class="link" data-do="placeuse" data-name="${esc(p.name)}">Use</button> · `}<button class="link" data-do="placeremove" data-name="${esc(p.name)}">Remove</button></span></li>`).join('')}</ul>
      ${placePhotos(K.places.find((p) => p.name === K.place))}`
      : placePhotos({ name: '', photos: [] });
  }
}

function placePhotos(p) {
  if (!p) return '';
  const n = esc(p.name);
  const title = p.name === 'Your kit' ? 'Pictures of your kit' : p.name ? `Pictures of ${n}` : 'Pictures of where you film';
  const help = p.name === 'Your kit' ? 'Photograph your camera, mics and lights (labels help), and say what each is. Claude checks them against the list.'
    : 'Show the room and your kit in it, and say on each picture what is there. Claude checks it against your kit list.';
  const photos = (p.photos || []).map((ph, i) => `<figure class="ph"><img src="${ph.url}" alt=""><span class="n">${i + 1}</span>
      <input class="field" data-phnote="${esc(ph.file)}" data-place="${n}" value="${esc(ph.note)}" placeholder="What is here, e.g. Godox SL60 on the left">
      <button class="link" data-do="phremove" data-place="${n}" data-file="${esc(ph.file)}">Remove</button></figure>`).join('');
  const c = p.check;
  const label = { confirmed: 'Seen, matches', looks_different: 'Looks different', not_seen: 'Not in the pictures', not_listed: 'Seen, not in your kit' };
  const kit = c && !c.error ? (c.kit || []).map((k) => `<li class="st-${k.status}"><span><b>${esc(k.name)}</b> <span class="dim">· ${label[k.status] || esc(k.status)}</span>
      ${k.suggest && k.status !== 'not_listed' ? `<br>Claude thinks: ${esc(k.suggest)}` : ''}${k.note ? `<br><span class="dim">${esc(k.note)}</span>` : ''}</span>
      ${k.status === 'not_listed' ? `<button class="link" data-do="kitfix" data-kind="${esc(k.kind)}" data-name="${esc(k.suggest || k.name)}">Add to kit</button>`
        : k.status === 'looks_different' && k.suggest ? `<button class="link" data-do="kitfix" data-kind="${esc(k.kind)}" data-old="${esc(k.name)}" data-name="${esc(k.suggest)}">Use this name</button>` : ''}</li>`).join('') : '';
  const result = p.checking ? '<div class="busyline" style="margin-top:16px"><span class="pulse"></span>Claude is looking at the pictures…</div>'
    : c && c.error ? `<p class="v-Redo" style="font-size:13.5px">${esc(c.error)}</p>`
    : c ? `<div class="check"><p>${esc(c.summary)}</p>${kit ? `<ul class="kit">${kit}</ul>` : ''}${c.advice ? `<label class="k">Before you film</label><p>${esc(c.advice)}</p>` : ''}
        ${(c.photos || []).length ? `<p class="dim" style="font-size:12.5px">${c.photos.map((x) => `${x.n}: ${esc(x.seen)}`).join(' · ')}</p>` : ''}<p class="dim" style="font-size:12px">Checked ${esc(c.at || '')}</p></div>` : '';
  return `<label class="k">${title}</label>
    <p class="dim" style="font-size:13px;line-height:1.5;margin:0 0 12px">${help}</p>
    <div class="phs">${photos}</div>
    <div style="display:flex;gap:18px;margin-top:12px;flex-wrap:wrap;align-items:center"><button class="${(p.photos || []).length ? 'quiet' : 'act'}" data-do="phadd" data-place="${n}">Add pictures…</button><button class="quiet" data-do="phcam" data-place="${n}">Take one with the camera</button><button class="quiet" data-do="phphone" data-place="${n}">From the iPhone</button></div>
    ${(p.photos || []).length ? `<div style="margin-top:18px"><button class="act" data-do="placecheck" data-place="${n}"${p.checking ? ' disabled' : ''}>${c ? 'Check again with Claude' : 'Check with Claude'}</button></div>` : ''}
    ${result}`;
}
document.addEventListener('focusout', (e) => {
  const f = e.target;
  if (f.dataset && f.dataset.phnote !== undefined) send({ do: 'place_photo_note', place: f.dataset.place, file: f.dataset.phnote, note: f.value });
});

// --- Claude, on every screen ------------------------------------------------------------------------
let A = { chat: [], busy: false };
window.showAssist = (d) => { A = d; if (!$('assist').hidden) drawAssist(); };
window.goTo = (d) => {
  const go = d.screen;
  if (F && ['script', 'film', 'takes', 'cut', 'review', 'finish', 'publish'].includes(go) && !document.querySelector(`.rail [data-go="${go}"]`)?.classList.contains('off')) { screen = go; draw(); }
};
function openAssist() { $('assist').hidden = false; document.body.classList.add('assisting'); drawAssist(); $('assistFab').hidden = true; setTimeout(() => $('assistText')?.focus(), 30); }
function toggleAssist() {
  if ($('assist').hidden) return openAssist();
  $('assist').hidden = true; document.body.classList.remove('assisting'); draw();
}
const HINTS = { films: 'Ask anything: “What do I need for a good talking-head video?”', setup: 'e.g. “I have two LED panels and a Rode mic”', script: 'e.g. “Make the opening punchier”', film: 'e.g. “Switch to the USB mic”, “Is my sound good?”', takes: 'e.g. “Which take is best?”', cut: 'e.g. “What length suits YouTube?”', review: 'e.g. “How do I leave a note?”', finish: 'Ask anything', publish: 'e.g. “Is this title good?”', new: 'e.g. “Help me name this film”' };
function drawAssist() {
  const box = $('assist');
  const draft = $('assistText')?.value || '';
  const msgs = A.chat.map((c) => `<div class="m ${c.who === 'claude' ? 'claude' : ''}"><b>${c.who === 'claude' ? 'Claude' : 'You'}</b>${(c.pictures || []).length ? `<div class="mpics">${c.pictures.map((u) => `<img src="${u}" alt="">`).join('')}</div>` : ''}${esc(c.text)}</div>`).join('')
    || '<div class="dim">I can see what screen you are on, your kit, your places, the camera and microphone, the sound right now and the open film. Ask, or tell me to switch something.</div>';
  box.innerHTML = `<div class="askhead"><h2>Claude</h2><span class="grow"></span>${A.chat.length ? '<button class="link" data-do="assistforget">Clear</button><span class="dim" style="margin:0 8px">·</span>' : ''}<button class="link" data-do="assist">Close</button></div>
    <div class="msgs" id="assistMsgs">${msgs}${A.busy ? '<div class="busy"><span class="pulse"></span>Thinking…</div>' : ''}</div>
    <div class="ask">${(A.pending || []).length ? `<div class="mpics pend">${A.pending.map((p) => `<span><img src="${p.url}" alt=""><button class="link" data-do="assistunpic" data-file="${esc(p.file)}">×</button></span>`).join('')}</div>` : ''}<textarea class="askbox" id="assistText" rows="3" placeholder="${esc(HINTS[screen] || 'Ask Claude')}"></textarea>
    <div style="display:flex;gap:14px;margin-top:10px;align-items:center"><button class="quiet" data-do="assistpics">Add pictures…</button><span class="grow"></span><span class="dim" style="font-size:12px">Enter</span><button class="act" data-do="assistsend"${A.busy ? ' disabled' : ''}>Ask</button></div></div>`;
  $('assistText').value = draft;
  $('assistMsgs').scrollTop = 1e9;
}
function askHelper() {
  const t = $('assistText'); if (!t || (!t.value.trim() && !(A.pending || []).length) || A.busy) return;
  send({ do: 'assist', text: t.value, screen }); t.value = '';
}
document.addEventListener('keydown', (e) => {
  if (e.target.id === 'assistText') {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); askHelper(); }
    if (e.key === 'Escape') { e.preventDefault(); toggleAssist(); }
  }
}, true);
