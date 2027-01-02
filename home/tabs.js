// Jobs as tabs, the activity list, the red dot, the safety net's four dots, day and night.
// Classic scripts sharing one page, loaded in order by index.html: core, tabs, panels, pages, settings, pictures.
// ---- Jobs as tabs -------------------------------------------------------
let jobs = { tabs: [], current: null, agents: [] }, renaming = null, shownTab = null;
const agentName = (id) => (jobs.agents.find((a) => a.id === (id || '')) || { name: 'Claude' }).name;
const escT = (t) => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const curTab = () => jobs.tabs.find((t) => t.id === jobs.current);
const atTime = (ts) => new Date(ts * 1000).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
function drawTabs() {
  drawAgent();
  if (renaming) return;   // never pull the name field away while it is being typed
  const nav = $('jobTabs'), kept = $('jobScroll') ? $('jobScroll').scrollLeft : 0;
  nav.hidden = !(jobs.tabs.length > 1 || phase === 'working');
  nav.innerHTML = '<div class="jobscroll" id="jobScroll">' + (jobs.tabs.length > 1 || phase === 'working' ? jobs.tabs.map((t) => {
    const mark = t.status === 'running' ? 'run' : t.status === 'queued' ? 'queued' : t.unseen ? 'unseen' : 'idle';
    const extra = t.status === 'queued' && t.at ? `<small>${atTime(t.at)}</small>` : t.status === 'queued' && t.place ? `<small>${t.place}</small>` : '';
    const who = [t.agent ? agentName(t.agent) : '', t.anon ? 'anonymous' : ''].filter(Boolean).join(' · ');
    const busy = t.status === 'running' || t.status === 'queued' ? ' busy' : '';
    return `<span class="jobtab${t.id === jobs.current ? ' on' : ''}${busy}" data-tab="${t.id}" title="${escT(t.note || [t.title || 'New', who].filter(Boolean).join(' · '))}">` +
      `<i class="${mark}"></i><b>${escT(t.title || 'New')}</b>${extra}<button class="x" data-close="${t.id}" title="${t.anon ? 'Close and erase (Ctrl+W)' : busy ? 'Stop and close (Ctrl+W) · kept in Kiroku' : 'Close (Ctrl+W)'}"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 6l12 12M18 6L6 18"/></svg></button></span>`;
  }).join('') : '') + '</div>' +
    '<button class="jobplus" id="jobPlus" title="Another job, side by side (Ctrl+T)"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 5v14M5 12h14"/></svg></button>';
  // Redrawing keeps where the line was scrolled to; only a newly opened tab is brought into view,
  // with room for its × beside it (outside the faded edges).
  const sc = $('jobScroll'), on = nav.querySelector('.jobtab.on');
  sc.scrollLeft = kept;
  if (on && jobs.current !== shownTab) {
    const room = 56, l = on.offsetLeft - sc.offsetLeft, r = l + on.offsetWidth;
    if (l - room < sc.scrollLeft) sc.scrollLeft = Math.max(0, l - room);
    else if (r + room > sc.scrollLeft + sc.clientWidth) sc.scrollLeft = r + room - sc.clientWidth;
  }
  shownTab = jobs.current;
  tabFades();
  if (nativeDots) breathe(false);  // the dots move with their tabs, at once
  // The open tab waiting in line: why, and what can be done about it.
  const t = curTab(), waiting = phase === 'working' && t && t.status === 'queued';
  $('working').classList.toggle('waiting', !!waiting);
  $('queueRow').hidden = !waiting;
  if (waiting) {
    $('queueNote').textContent = t.at ? 'Starts at ' + atTime(t.at) : t.note || (t.place > 1 ? `Number ${t.place} in line` : 'Starting…');
    $('qFirst').classList.toggle('on', t.priority === 2);
    $('qNow').hidden = !t.at;
  }
}
// Who does the job: its name in the row under the line. A click on it, or on the red line, opens the choice.
const askWho = (id) => (id || '').startsWith('agent:') ? agentName(id) : 'Claude';
const AGENT_GROUPS = [['Model', (id) => !id || id.startsWith('model:')], ['Your agents', (id) => id.startsWith('agent:')], ['Another account', (id) => id.startsWith('acct:')]];
function drawAgent() {
  const t = curTab(), many = jobs.agents.length > 1, menu = $('agentMenu');
  if (!many || phase === 'working') menu.hidden = true;
  $('agentBtn').hidden = !many;
  $('agentBtn').textContent = agentName(t?.agent) + (t?.anon ? ' · anonymous' : '');
  $('agentBtn').setAttribute('aria-expanded', !menu.hidden);
  if (dictation === 'off') ask.placeholder = 'Ask ' + askWho(t?.agent);
  if (menu.hidden) return;
  const row = (a) => `<button data-agent="${escT(a.id)}" class="${a.id === (t?.agent || '') ? 'on' : ''}">${escT(a.name)}${a.about ? `<small>${escT(a.about)}</small>` : ''}</button>`;
  menu.innerHTML = AGENT_GROUPS.map(([name, mine]) => {
    const list = jobs.agents.filter((a) => mine(a.id));
    return list.length ? `<h4>${name}</h4>` + list.map(row).join('') : '';
  }).join('') +
    `<button data-anon class="anon${t?.anon ? ' on' : ''}">Anonymous${t?.anon ? ' · on' : ''}<small>not kept in Kiroku or any log; erased from this computer when the tab closes (Anthropic still processes it). Starts a fresh conversation.</small></button>`;
}
function toggleAgents(on = $('agentMenu').hidden) { $('agentMenu').hidden = !on; drawAgent(); place(); }
$('agentBtn').addEventListener('click', () => toggleAgents());
// A click anywhere else, or Escape, closes the choice before anything behind it.
document.addEventListener('click', (e) => {
  if (!$('agentMenu').hidden && !e.target.closest('#agentMenu, #agentBtn, #inputRow .line')) toggleAgents(false);
}, true);
window.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || $('agentMenu').hidden) return;
  e.preventDefault(); e.stopImmediatePropagation(); toggleAgents(false); focusInput();
}, true);
$('agentMenu').addEventListener('click', (e) => {
  if (e.target.closest('[data-anon]')) {
    $('agentMenu').hidden = true;
    tabDo('anon', jobs.current);
    const t = curTab(); if (t) t.anon = !t.anon;
    show('home'); drawTabs(); place(); return;
  }
  const b = e.target.closest('[data-agent]'); if (!b) return;
  $('agentMenu').hidden = true;
  tabDo('agent', jobs.current, { agent: b.dataset.agent });
  const t = curTab(); if (t) t.agent = b.dataset.agent;
  drawTabs(); place();
});
function startRename(id) {
  const b = document.querySelector(`.jobtab[data-tab="${id}"] b`), t = jobs.tabs.find((x) => x.id === id);
  if (!b || !t || renaming) return;
  renaming = id;
  const inp = document.createElement('input');
  inp.className = 'tabname'; inp.value = t.title || ''; inp.placeholder = 'Name'; inp.spellcheck = false;
  const fit = () => { inp.style.width = Math.max(40, Math.min(240, inp.value.length * 8 + 12)) + 'px'; };
  fit(); b.replaceWith(inp); inp.focus(); inp.select();
  let done = false;
  const finish = (save) => {
    if (done) return; done = true; renaming = null;
    const v = inp.value.trim();
    if (save && v !== (t.title || '')) { t.title = v || t.title; tabDo('rename', id, { title: v }); }
    drawTabs(); focusInput();
  };
  inp.addEventListener('input', fit);
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();   // Esc here must not stop Claude, Ctrl+W must not close the tab
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  inp.addEventListener('blur', () => finish(true));
  inp.addEventListener('click', (e) => e.stopPropagation());
}
window.setTabs = (j) => {
  const was = jobs.current; jobs = Object.assign({ agents: [] }, j);
  const t = curTab();
  if (was === jobs.current && t && phase === 'working' && t.status === 'idle' && !t.answer) { /* the answer arrives on its own */ }
  drawTabs(); drawHist();
};
// Each tab keeps its own view, its own typed text and its own prepared next message.
window.restoreTab = ({ id, status, question, activity, tokens, helpers, answer, draft, next }) => {
  if (id) jobs.current = id;
  clearTimeout(draftT); drawHist();
  const busy = status === 'running' || status === 'queued';
  $('nextText').value = ''; $('nextText').hidden = true; $('next').classList.remove('on');
  $('agentMenu').hidden = true;
  if (busy) {
    show('working', question);
    (activity || []).forEach((a) => addActivity(a));
    if (tokens) setTokens(tokens);
    helpersView = helpers || null; drawHelpers();
  } else if (answer) { answerAt = answers.findIndex((a) => a.time === answer.time && a.question === answer.question); renderAnswer(answer, true); }
  else show('home');
  ask.value = draft || ''; grow();
  if (next && busy) { $('nextText').value = next; $('nextText').hidden = false; $('next').classList.add('on'); }
  else if (next && !ask.value) { ask.value = next; grow(); }
  drawTabs(); focusInput();
};
// Leaving a tab takes what was typed there along, so it is waiting when you come back.
const tabDo = (action, id, extra) => {
  const leaving = action === 'new' || action === 'open' || action === 'close';
  if (leaving) clearTimeout(draftT);
  native(Object.assign({ type: 'tab', action, id }, leaving ? { draft: ask.value, next: $('nextText').value } : {}, extra || {}));
};
$('jobTabs').addEventListener('click', (e) => {
  const x = e.target.closest('[data-close]'); if (x) { e.stopPropagation(); return tabDo('close', x.dataset.close); }
  if (e.target.closest('#jobPlus')) return tabDo('new');
  const t = e.target.closest('[data-tab]'); if (!t) return;
  if (t.dataset.tab !== jobs.current) tabDo('open', t.dataset.tab);
  else if (e.target.closest('b')) startRename(t.dataset.tab);
});
// Tabs live on one line: the wheel scrolls it sideways, the edges fade where more tabs hide.
function tabFades() {
  const n = $('jobScroll'); if (!n) return;
  n.classList.toggle('less', n.scrollLeft > 1);
  n.classList.toggle('more', n.scrollLeft + n.clientWidth < n.scrollWidth - 1);
}
$('jobTabs').addEventListener('scroll', tabFades, { passive: true, capture: true });
window.addEventListener('resize', tabFades);
$('jobTabs').addEventListener('wheel', (e) => {
  const n = $('jobScroll'); if (!n) return;
  if (n.scrollWidth <= n.clientWidth || Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
  e.preventDefault(); n.scrollLeft += e.deltaY;
}, { passive: false });
$('jobTabs').addEventListener('dblclick', (e) => {
  const t = e.target.closest('[data-tab]'); if (t && t.dataset.tab === jobs.current) startRename(t.dataset.tab);
});
$('qFirst').addEventListener('click', () => tabDo('first', jobs.current));
$('qNow').addEventListener('click', () => tabDo('now', jobs.current));
$('qLeave').addEventListener('click', () => { native({ type: 'cancel' }); show('home'); });
document.addEventListener('keydown', (e) => {
  if (!e.ctrlKey || page || panel) return;
  if (e.key === 't') { e.preventDefault(); tabDo('new'); }
  else if (e.key === 'w' && (jobs.tabs.length > 1 || phase === 'working')) { e.preventDefault(); tabDo('close', jobs.current); }
  else if (e.key === 'Tab' && jobs.tabs.length > 1) {
    e.preventDefault();
    const i = jobs.tabs.findIndex((t) => t.id === jobs.current), n = jobs.tabs.length;
    tabDo('open', jobs.tabs[(i + (e.shiftKey ? n - 1 : 1)) % n].id);
  } else if (/^[1-9]$/.test(e.key) && jobs.tabs[+e.key - 1]) { e.preventDefault(); tabDo('open', jobs.tabs[+e.key - 1].id); }
});

window.resetConversation = () => { setAsk(''); show('home'); };
window.focusInput = () => { if (!renaming && phase !== 'working' && $('sheet').hidden && $('picks').hidden && $('drawing').hidden && !panel && !page) ask.focus(); };

// Escape empties the line, and Up brings what was there back.
function clearAsk() {
  if (ask.value.trim() && !history.includes(ask.value)) history.push(ask.value);
  historyAt = history.length; setAsk('');
}

ask.addEventListener('keydown', (e) => {
  const firstLine = !ask.value.slice(0, ask.selectionStart).includes('\n');
  const lastLine = !ask.value.slice(ask.selectionEnd).includes('\n');
  // Earlier questions come back with Up only in an empty line (or while looking through them):
  // Up never replaces what is being written, wherever the cursor is.
  const browsing = historyAt < history.length && ask.value === history[historyAt];
  if (e.key === 'ArrowUp' && history.length && firstLine && (browsing || !ask.value.trim())) {
    if (!browsing) pendingDraft = ask.value;
    historyAt = Math.max(0, historyAt - 1); setAsk(history[historyAt]); e.preventDefault(); return;
  }
  if (e.key === 'ArrowDown' && browsing && lastLine) {
    historyAt = Math.min(history.length, historyAt + 1);
    setAsk(historyAt < history.length ? history[historyAt] : pendingDraft); e.preventDefault(); return;
  }
  // Escape closes what is open first (a panel, a page, the menu); only then does it clear the line.
  if (e.key === 'Escape') { if (panel || page || !$('sheet').hidden) return; if (voice !== 'off') native({ type: 'voice', on: false }); else if (dictation === 'rec') toggleDictation(); else if (!ask.value && phase === 'answer') closeAnswer(); else clearAsk(); return; }
  if (e.key !== 'Enter' || e.shiftKey) return;
  e.preventDefault();
  if (!ask.value.trim() || dictation !== 'off') return;
  const q = ask.value.trim();
  history.push(q); historyAt = history.length;
  setAsk('');
  show('working', q);
  native({ type: 'ask', text: q });
});

document.addEventListener('keydown', (e) => {
  if (e.ctrlKey && e.code === 'Space') { e.preventDefault(); return talk(); }
  if (panel === 'calendar' && /^(ArrowLeft|ArrowRight|PageUp|PageDown)$/.test(e.key) && e.target.tagName !== 'INPUT') {
    return shiftCal(/Left|Up/.test(e.key) ? -1 : 1);
  }
  if (e.key !== 'Escape') return;
  if (panel === 'wifi' && wifi.open) { wifi.open = null; return renderWifi(); }
  if (page && !panel) return closePage();
  if (panel) return closePanel();
  if (!$('sheet').hidden) return closeMenu();
  if (!$('runs').hidden) return closeRuns();
  if (phase === 'working' && !$('answer').hidden) return closeAnswer();   // the chat first, never the work
  if (phase === 'working') { native({ type: 'cancel' }); show('home'); }
});

// Keep the cursor in the line whatever is clicked, except when selecting answer text.
document.addEventListener('mouseup', () => {
  if (!String(getSelection())) setTimeout(focusInput, 0);
});

// Four dots: the safety net.
function openMenu() { if (panel) closePanel(); closeRuns(); $('sheetCap').textContent = ''; $('sheet').hidden = false; $('scrim').hidden = false; $('menu').classList.add('open'); }
function closeMenu() { $('sheet').hidden = true; $('scrim').hidden = true; $('menu').classList.remove('open'); focusInput(); }
$('menu').addEventListener('click', () => page ? closePage() : $('sheet').hidden ? openMenu() : closeMenu());
$('scrim').addEventListener('click', () => { closeMenu(); closeRuns(); if (window.closeAppMenu) closeAppMenu(); });

// The red dot: what is open, and a way to close it.
const X_ICON = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 6l12 12M18 6L6 18"/></svg>';
function renderRuns() {
  $('runDot').hidden = !windows.length;
  document.body.classList.toggle('running', !!windows.length);
  if (!windows.length) { if (!$('runs').hidden) closeRuns(); return; }
  $('runs').innerHTML = '<h4>Open</h4>' + windows.map((w) =>
    `<div class="row" data-xid="${escWin(w.xid)}">` +
    (w.icon ? `<img src="${escWin(document.body.classList.contains('night') && w.iconNight ? w.iconNight : w.icon)}" alt="">` : `<span class="letter">${escWin((w.name || '?')[0].toUpperCase())}</span>`) +
    `<span class="name" title="${escWin(w.title || w.name)}">${escWin(w.name)}</span>` +
    `<button class="x" data-close="${escWin(w.xid)}" title="Close" aria-label="Close ${escWin(w.name)}">${X_ICON}</button></div>`).join('') +
    (windows.length > 1 ? '<button class="all" data-closeall>Close all</button>' : '');
}
window.openRuns = openRuns;
function openRuns() { closeMenu(); renderRuns(); $('runs').hidden = false; $('scrim').hidden = false; $('runDot').classList.add('open'); }
function closeRuns() { $('runs').hidden = true; $('scrim').hidden = !$('sheet').hidden ? false : true; $('runDot').classList.remove('open'); }
// The dot opens the same cards as a swipe up; the list is the fallback.
$('runDot').addEventListener('click', () => $('runs').hidden ? native({ type: 'overview' }) : closeRuns());
$('runs').addEventListener('click', (e) => {
  const x = e.target.closest('[data-close]');
  if (x) return native({ type: 'panel', action: 'close', xid: x.dataset.close });
  if (e.target.closest('[data-closeall]')) { closeRuns(); return windows.forEach((w) => native({ type: 'panel', action: 'close', xid: w.xid })); }
  const row = e.target.closest('.row');
  if (row) { closeRuns(); native({ type: 'panel', action: 'focus', xid: row.dataset.xid }); }
});
// A right click on an open app closes it, as its cross does.
$('runs').addEventListener('contextmenu', (e) => {
  const row = e.target.closest('.row'); if (!row) return;
  e.preventDefault();
  native({ type: 'panel', action: 'close', xid: row.dataset.xid });
});
$('sheet').addEventListener('mouseover', (e) => { const b = e.target.closest('button'); $('sheetCap').textContent = b ? b.title : ''; });
$('sheet').addEventListener('mouseleave', () => { $('sheetCap').textContent = ''; });
$('sheet').addEventListener('click', (e) => {
  const li = e.target.closest('button'); if (!li) return;
  closeMenu();
  const id = li.dataset.id;
  if (id === 'apps') return openPage('apps');
  if (id === 'settings' || id === 'sound' || id === 'display') return openPage('settings', id);
  if (id === 'network') return openPanel('wifi');
  native({ type: 'menu', id });
});

// Day, night or auto: chosen by clicking the time.
let light = { theme: 'day', choice: 'auto', from: 20, until: 7 };
window.setTheme = (t) => {
  light = typeof t === 'string' ? { ...light, theme: t } : { ...light, ...t };
  document.body.classList.toggle('night', light.theme === 'night');
  if (panel === 'light') renderLight();
};
// A choice (the guide's Controls): each word followed by its square, the chosen one filled with ink.
const LIGHT = [['day', 'Day'], ['night', 'Night'], ['auto', 'Auto']];
function renderLight() {
  $('panel').innerHTML = `<div class="light"><div class="opts choice">${LIGHT.map(([k, label]) =>
    `<button class="opt lopt${k === light.choice ? ' sel' : ''}" data-light="${k}" aria-pressed="${k === light.choice}">${label}</button>`).join('')}</div></div>`;
}
$('panel').addEventListener('click', (e) => {
  const b = e.target.closest('[data-light]'); if (!b) return;
  light.choice = b.dataset.light;
  native({ type: 'menu', id: 'theme-' + light.choice });
  renderLight();
});

// Who answers: the top bar's switcher. A Claude account is a mark of Kūhaku's (a house for a
// private one, a desk for work, or the one its set was given); another AI is its owner's mark, in one ink. A click opens the list.
let accts = { list: [] };
const switcher = () => accts.list || [];
const isWork = (name) => !/priv|person|home|own/i.test(name || '') && /work|team|company|office|job|org/i.test(name || '');
// The marks a set of accounts can wear (claude_accounts.py keeps the same list).
const MARKS = {
  home: ['House', '<path d="M7 9v10h10V9"/><path class="acc" d="M4 12l8-8 8 8"/>'],
  work: ['Desk', '<path d="M7 8v11M17 8v11"/><path class="acc" d="M4 8h16"/>'],
  case: ['Case', '<path d="M4 9h16v10H4z"/><path class="acc" d="M9 5h6"/>'],
  door: ['Door', '<path d="M6 20V4h12v16"/><path class="acc" d="M14 10v4"/>'],
  code: ['Code', '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4"/><path class="acc" d="M14.5 9.5l-5 5"/>'],
  pen: ['Pen', '<path d="M5 19L19 5"/><path class="acc" d="M12 19h8"/>'],
  book: ['Book', '<path d="M5 5h14v14H5z"/><path class="acc" d="M9 5v14"/>'],
  flag: ['Flag', '<path d="M6 4v16"/><path class="acc" d="M9 5h10v7H9z"/>'],
  cup: ['Cup', '<path d="M5 9h11v10H5zM16 11h4v5h-4"/><path class="acc" d="M8 5h5"/>'],
  steps: ['Steps', '<path d="M4 20h5v-5h5v-5h6"/><path class="acc" d="M4 10l6-6"/>'],
};
const setMark = (k, size = 16) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">${(MARKS[k] || MARKS.home)[1]}</svg>`;
const LOGOS = {
  codex: 'M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z',
  grok: 'M9.27 15.29l7.978-5.897c.391-.29.95-.177 1.137.272.98 2.369.542 5.215-1.41 7.169-1.951 1.954-4.667 2.382-7.149 1.406l-2.711 1.257c3.889 2.661 8.611 2.003 11.562-.953 2.341-2.344 3.066-5.539 2.388-8.42l.006.007c-.983-4.232.242-5.924 2.75-9.383.06-.082.12-.164.179-.248l-3.301 3.305v-.01L9.267 15.292M7.623 16.723c-2.792-2.67-2.31-6.801.071-9.184 1.761-1.763 4.647-2.483 7.166-1.425l2.705-1.25a7.808 7.808 0 00-1.829-1A8.975 8.975 0 005.984 5.83c-2.533 2.536-3.33 6.436-1.962 9.764 1.022 2.487-.653 4.246-2.34 6.022-.599.63-1.199 1.259-1.682 1.925l7.62-6.815',
  gemini: 'M12 24A14.3 14.3 0 0 0 0 12 14.3 14.3 0 0 0 12 0a14.3 14.3 0 0 0 12 12 14.3 14.3 0 0 0-12 12',
};
function aiMark(a, size = 16) {
  if (a.kind === 'claude') return setMark(a.mark || (isWork(a.name) ? 'work' : 'home'), size);
  if (LOGOS[a.kind]) return `<svg class="logo" width="${size}" height="${size}" viewBox="-1.5 -1.5 27 27" fill="currentColor" fill-rule="evenodd" aria-hidden="true"><path d="${LOGOS[a.kind]}"/></svg>`;
  return `<span class="letter" aria-hidden="true">${escT((a.label || a.kind || '?')[0].toUpperCase())}</span>`;
}
window.setAccount = (d) => {
  const b = $('acctBtn'), changed = accts.label && accts.label !== d.label,
    fresh = JSON.stringify((d.list || []).map((x) => x.usage)) !== JSON.stringify((accts.list || []).map((x) => x.usage));
  accts = d;
  b.hidden = !d.many;
  // Two accounts with the same company's mark are told apart by their set's mark beside it.
  const twins = d.kind !== 'claude' && (d.list || []).filter((x) => x.kind === d.kind && x.signedIn).length > 1;
  $('acctMark').innerHTML = aiMark(d) + (twins ? setMark(d.mark) : '');
  const on = (d.list || []).find((x) => x.on), used = on ? useLine(on.usage) : '';
  b.removeAttribute('title'); b.setAttribute('aria-label', `Who answers: ${d.label || d.name}${used ? '. ' + used : ''}. Click to choose`);
  if (changed) { b.classList.remove('flip'); void b.offsetWidth; b.classList.add('flip'); }
  if (panel === 'account') renderAccounts();
  if (!$('acctPeek').hidden) drawPeek();
  if (fresh && page === 'settings' && settingsCat === 'ai' && prefs && !dragging) renderSettings();
};
// How much of an account's plan is used, as its own tool last said (ai_usage.py). A window whose
// reset time has passed is empty again, whatever was last heard.
const USES = [['session', 'Session'], ['week', 'Week'], ['opus', 'Week · Opus'], ['sonnet', 'Week · Sonnet'], ['fable', 'Week · Fable']];
const usedNow = (w) => w.resets && new Date(w.resets) <= new Date() ? 0 : Math.round(w.percent);
// When a window starts again, short enough never to wrap: 15:00, Sat 15:00, and from six days on 8 Jan.
function resetAt(iso) {
  const t = new Date(iso), now = new Date(); if (!iso || !(t > now)) return '';
  const time = t.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  if (same(t, now)) return 'resets ' + time;
  return 'resets ' + (t - now < 6 * 864e5 ? DAYS[t.getDay()].slice(0, 3) + ' ' + time : `${t.getDate()} ${MONTHS[t.getMonth()].slice(0, 3)}`);
}
function useLine(u) {
  return [['session', 'Session'], ['week', 'Week']].filter(([k]) => u && u[k]).map(([k, n]) => `${n} ${usedNow(u[k])}%`).join(' · ');
}
// One line per window: its name, when it starts again, how much is used; a fine level under it.
// A model's share of the week starts again with the week, so the time is said once.
function useMeters(u) {
  let said = '';
  return USES.filter(([k]) => u && u[k]).map(([k, name]) => {
    const v = usedNow(u[k]), at = resetAt(u[k].resets), again = at === said ? '' : at; said = at;
    return `<div class="use"><div class="usew"><span class="usen">${name}</span><span class="uset">${again}</span><span class="usev">${v}%</span></div>` +
      `<div class="meter"><i style="width:${Math.min(100, v)}%"></i></div></div>`; }).join('');
}
// Resting the pointer on the switcher shows who answers and how much of that plan is used.
const APP_OF = { mail: 'Mail', dev: 'Tsukuru', notes: 'Notes', film: 'Films' };
let peekTimer;
function drawPeek() {
  const a = (accts.list || []).find((x) => x.on); if (!a) return;
  const also = (a.for || []).map((k) => APP_OF[k]).filter(Boolean);
  $('acctPeek').innerHTML = `<div class="peekn">${escT(a.label)}</div>${a.who ? `<div class="peekw">${escT(a.who)}</div>` : ''}` +
    (useMeters(a.usage) || `<div class="peekw">${a.tells ? 'Its use shows here once it has answered.' : 'It does not say how much is used.'}</div>`) +
    (also.length ? `<div class="peekw last">Also answers in ${also.join(', ')}.</div>` : '');
}
function hidePeek() { clearTimeout(peekTimer); $('acctPeek').hidden = true; }
$('acctBtn').addEventListener('mouseenter', () => {
  clearTimeout(peekTimer);
  peekTimer = setTimeout(() => {
    if (panel) return;
    drawPeek(); $('acctPeek').hidden = false;
    const r = $('acctBtn').getBoundingClientRect();
    $('acctPeek').style.right = Math.max(20, innerWidth - r.right - 24) + 'px';
    native({ type: 'panel', action: 'usage' });
  }, 250);
});
$('acctBtn').addEventListener('mouseleave', hidePeek);
$('acctBtn').addEventListener('click', hidePeek);
// One quiet line under a name: both windows in words, and a hairline filled by the fuller one.
function useRow(u) {
  const words = useLine(u); if (!words) return '';
  const top = ['session', 'week'].filter((k) => u[k]).sort((x, y) => usedNow(u[y]) - usedNow(u[x]))[0], v = usedNow(u[top]);
  return `<div class="aiuse"><div class="auw"><span>${words}</span><span>${v >= 80 ? resetAt(u[top].resets) : ''}</span></div><div class="meter"><i style="width:${Math.min(100, v)}%"></i></div></div>`;
}
function renderAccounts() {
  const rows = (accts.list || []).map((a) => {
    const state = a.signing ? 'Signing in…' : !a.signedIn ? 'Sign in' : a.on ? 'Answering' : '';
    return `<li class="net ai${a.on ? ' on' : ''}${a.signedIn ? '' : ' out'}" data-acct="${escT(a.id)}"><div class="top">` +
      `<span class="aimark">${aiMark(a)}</span><span class="n">${escT(a.label)}</span>` +
      (state ? `<span class="aistate">${state}</span>` : '') + '</div>' + (a.signedIn ? useRow(a.usage) : '') + '</li>';
  }).join('');
  $('panel').innerHTML = `<div class="p-head"><h2 class="p-title">Who answers</h2></div>` +
    `<p class="p-sub">For the open tab.</p><ul class="nets ais">${rows}</ul>`;
}
$('panel').addEventListener('click', (e) => {
  const r = panel === 'account' && e.target.closest('[data-acct]'); if (!r) return;
  const a = (accts.list || []).find((x) => x.id === r.dataset.acct); if (!a) return;
  native({ type: 'panel', action: 'account-pick', id: a.id });
  if (a.signedIn) closePanel();
  else { a.signing = true; renderAccounts(); }
});
window.setTablet = () => {};
// What needs you (kuhaku_needs.py): one quiet word in the bar; a click hands it to Claude as a new job.
let needs = [];
window.setNeeds = (list) => {
  needs = list || [];
  $('needBtn').hidden = !needs.length;
  if (!needs.length) return;
  $('needWord').textContent = needs.length > 1 ? `${needs[0].word} +${needs.length - 1}` : needs[0].word;
  $('needBtn').title = needs.map((n) => n.detail).join('\n') + '\nClick: Claude looks into it';
};
$('needBtn').addEventListener('click', () => {
  if (needs.length) native({ type: 'ask', text: needs.map((n) => n.ask).join('\n\n') });
});
window.setStatus = ({ battery, wifi, bt: btIcon, signal, vpn }) => {
  // A VPN in use: a thin line under the bars, and its name in the tooltip; the panel shows and switches it.
  $('wifi').classList.toggle('vpn', !!vpn);
  $('wifiBtn').title = 'Connections: Wi‑Fi, VPN, Bluetooth' + (vpn ? ` · VPN ${vpn.name}` : '');
  const bars = wifi === 'on' ? (signal >= 67 ? 3 : signal >= 34 ? 2 : 1) : 0;
  ['l1', 'l2', 'l3'].forEach((c, i) => $('wifi').querySelector('.' + c).classList.toggle('dim', i >= bars));
  // Bluetooth: dim when off or missing, full when on; a connected device keeps it full too.
  $('wifi').classList.toggle('bt', btIcon === 'connected');
  $('wifi').classList.toggle('off', wifi === 'off' && btIcon !== 'connected');
  if (!battery) { $('batteryWrap').hidden = true; return; }
  $('batteryWrap').hidden = false;
  $('batteryFill').setAttribute('width', Math.max(1.5, 18 * battery.level / 100).toFixed(1));
  // Charging earns no colour and no symbol: a 1px tick stands where charging will stop (the limit, 80%
  // normally) and the fill grows toward it; when they meet the bar looks as it does at rest.
  // Low and not charging: red, because then it needs you.
  const limit = Math.min(100, battery.limit || 100);
  $('batteryTick').setAttribute('x', Math.min(17, Math.round(18 * limit / 100)));
  $('batteryTick').setAttribute('visibility', battery.charging && battery.level < limit ? 'visible' : 'hidden');
  $('batteryFill').style.fill = !battery.charging && battery.level <= 15 ? 'var(--accent)' : '';
  // An <svg> has no .hidden property: setting it does nothing, so change the attribute itself.
  $('batteryWrap').title = battery.level + '%' + (battery.charging ? (battery.level < limit ? `, charging to ${limit}%` : ', plugged in') : '');
};

function tick() {
  const now = new Date();
  $('clock').textContent = now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  $('date').textContent = now.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' }).replace(',', '');
}
tick(); setInterval(tick, 5000);
