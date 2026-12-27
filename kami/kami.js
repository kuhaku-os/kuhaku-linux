// Kami's page: the list, the paper one writes on, and the card the assistant answers with.
'use strict';
const $ = (id) => document.getElementById(id);
const send = (type, m = {}) => window.webkit.messageHandlers.kami.postMessage(JSON.stringify({ type, ...m }));
if (new URLSearchParams(location.search).get('theme') === 'night') document.body.classList.add('night');
const paper = $('paper');
let base = '', list = { place: 'all', query: '', folders: [], notes: [] };
let note = null;                               // the open note: {id, folder, title, deleted, …}
let inks = {}, dirtyInks = new Set(), figs = new Map();   // drawings: data by name, unsaved ones, their Ink
let dirty = false, busy = false, saveIn = 0, saveN = 0, leaving = false, shutting = false, view = 'nothing';
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');

// ---------------------------------------------------------------- a word at the bottom
let toastOff = 0;
function toast(text, word, act) {
  const t = $('toast');
  t.textContent = text;
  if (word) { const b = document.createElement('button'); b.textContent = word; b.onclick = () => { t.classList.remove('on'); act(); }; t.append(b); }
  t.classList.add('on');
  clearTimeout(toastOff); toastOff = setTimeout(() => t.classList.remove('on'), word ? 7000 : 2600);
}
window.trouble = (m) => { if (m.type === 'save') { busy = false; dirty = true; } toast(m.text); };
window.exported = (m) => toast(`${m.name} is in Downloads`, 'Show', () => send('showFile', { path: m.path.replace(/\/[^/]*$/, '') }));

// ---------------------------------------------------------------- the list
function ask4list(place = list.place, query = $('find').value) { send('list', { place, query }); }
function whenOf(n) {
  const d = new Date(n.changed * 1000);
  return d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
}
window.setBase = (b) => { base = b; };
const placeName = (p) => (p === 'all' ? 'All notes' : p === 'deleted' ? 'Deleted' : p.slice(7));
let openNext = '';                             // the note that just went: the first other one takes its place
window.setList = (l) => {
  list = l;
  if (!$('places').querySelector('input')) {
    $('places').innerHTML = `<button data-where title="Folders">${esc(placeName(l.place))}</button>` + (l.todo ? `<button data-todos class="${view === 'todos' ? 'on' : ''}">To do<small>${l.todo}</small></button>` : '');
  }
  const held = document.activeElement.closest?.('#list [data-id]')?.dataset.id;   // the arrows keep their place
  $('list').innerHTML = l.notes.map((n, i) => {
    const line = i && l.notes[i - 1].pinned && !n.pinned ? '<hr>' : '';
    const more = [whenOf(n), n.snippet || (n.ink ? 'Drawing' : '')].filter(Boolean).join(' · ');
    return `${line}<button data-id="${n.id}" title="${esc(more)}" class="${note && note.id === n.id && view === 'note' ? 'on' : ''}">${esc(n.title || 'New note')}</button>`;
  }).join('') || `<p>${l.query ? 'Nothing found' : 'Nothing here'}</p>`;
  if (held) $('list').querySelector(`[data-id="${held}"]`)?.focus();
  if (openNext && l.place !== 'deleted' && view === 'nothing') {
    const n = l.notes.find((x) => x.id !== openNext && !x.deleted);
    openNext = '';
    if (n) openNote(n.id); else newNote();
  } else if (view === 'nothing' && !note && l.notes.length === 0 && l.place === 'all' && !l.query) newNote();
};
const narrow = matchMedia('(max-width:560px)');   // as in kami.css
function listed(on) { $('side').hidden = !on; document.body.classList.toggle('listed', on); $('sideBtn').setAttribute('aria-expanded', on); }
function openSide(find) {
  if ($('side').hidden) { listed(true); $('list').querySelector('.on')?.scrollIntoView({ block: 'nearest' }); }
  if (find) { $('find').focus(); $('find').select(); }
}
function closeSide() {
  if ($('side').hidden) return;
  const typing = $('side').contains(document.activeElement);
  listed(false);
  if ($('find').value) { $('find').value = ''; ask4list(); }
  if (typing) toPaper();
}
function toPaper() { if (view === 'note' && note && !note.deleted) paper.focus(); }
// The list stays while notes are chosen from it; only a window too narrow for both gives itself back to the note.
function chose() { if (narrow.matches) closeSide(); else if ($('side').contains(document.activeElement)) toPaper(); }
$('list').addEventListener('click', (e) => { const b = e.target.closest('[data-id]'); if (b) openNote(b.dataset.id); });
$('list').addEventListener('contextmenu', (e) => {
  const b = e.target.closest('[data-id]'), n = b && list.notes.find((x) => x.id === b.dataset.id);
  if (n) { e.preventDefault(); openMenu(noteMenu(n), e.clientX, e.clientY); }
});
$('side').addEventListener('keydown', (e) => {   // the arrows walk from Find through the titles
  if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
  const all = [$('find'), ...$('list').querySelectorAll('button')], i = all.indexOf(document.activeElement);
  if (i < 0) return;
  e.preventDefault();
  all[Math.max(0, Math.min(all.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))].focus();
});
$('places').addEventListener('click', (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if ('todos' in b.dataset) { flush(); show('todos'); send('todos'); if (narrow.matches) closeSide(); return ask4list(); }
  const r = b.getBoundingClientRect(); openMenu(placeMenu(), r.left - 6, r.bottom);
});
function placeMenu() {                         // where one is, and what can be done with that folder
  const go = (p) => [placeName(p), () => ask4list(p)], name = list.place.startsWith('folder:') ? list.place.slice(7) : '';
  return [...['all', ...list.folders.map((f) => 'folder:' + f), ...(list.deleted ? ['deleted'] : [])].filter((p) => p !== list.place).map(go), null,
    ['New folder', () => nameFolder('', (to) => send('folderAdd', { name: to }))],
    ...(name ? [[`Rename ${name}`, () => nameFolder(name, (to) => send('folderRename', { old: name, name: to }))],
      [`Remove ${name}`, () => { send('folderRemove', { name }); toast('The folder is gone; its notes are under All notes'); }]] : [])];
}
function nameFolder(was, done) {
  const i = document.createElement('input');
  i.value = was; i.placeholder = 'Folder name';
  let over = false;
  const end = (ok) => { if (over) return; over = true; const v = i.value.trim(); i.remove(); if (ok && v && v !== was) done(v); else setList(list); };
  i.onkeydown = (e) => { e.stopPropagation(); if (e.key === 'Enter') end(true); if (e.key === 'Escape') end(false); };
  i.onblur = () => end(true);
  $('places').replaceChildren(i); i.focus(); i.select();
}
let findIn = 0;
$('find').addEventListener('input', () => { clearTimeout(findIn); findIn = setTimeout(() => ask4list(), 120); });
$('find').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && list.notes[0]) openNote(list.notes[0].id);
});

// ---------------------------------------------------------------- opening, saving
function show(v) {
  view = v;
  paper.hidden = v !== 'note'; $('todos').hidden = v !== 'todos'; $('nothing').hidden = v !== 'nothing';
  const gone = !!(note && note.deleted);
  $('tools').hidden = (v !== 'note' && v !== 'todos') || gone;
  $('gone').hidden = v !== 'note' || !gone;
  for (const b of $('tools').children) b.hidden = v === 'todos' && b.dataset.do !== 'ask';
  if (v !== 'note') $('nothing').textContent = '';
}
function openNote(id) {
  flush(); chose();
  if (note && note.id === id && view === 'note') return;
  send('open', { id });
}
window.showNote = (n) => {
  if (!n) { toast('That note is gone.'); return; }
  const same = note && note.id === n.id;
  if (same && (dirty || busy)) return;         // written in meanwhile: the save keeps both versions
  send('have', { id: n.id, rev: n.rev });
  const at = same ? where() : null, y = $('scroll').scrollTop;
  note = n; inks = n.inks || {}; dirtyInks.clear(); dirty = false;
  paper.contentEditable = n.deleted ? 'false' : 'true';
 
  draw(parse(n.md));
  past = [state()]; future = []; if (!same) hideCard();
  show('note');
  $('scroll').scrollTop = same ? y : 0;
  if (at) put(at);
  setList(list);
};
function newNote(title = '') {
  flush(); chose();
  if ($('find').value) { $('find').value = ''; ask4list(); }
  note = { id: newId(), folder: list.place.startsWith('folder:') ? list.place.slice(7) : '', title: '', fresh: true };
  inks = {}; dirtyInks.clear(); dirty = false;
  paper.contentEditable = 'true';
  draw([{ k: 'title', t: '' }]);
  if (title) paper.firstChild.textContent = title;
  past = [state()]; future = [];
  hideCard(); show('note'); setList(list); $('scroll').scrollTop = 0;
  paper.focus(); put({ b: 0, o: title.length });
  if (title) changed();
}
const markdown = () => [...paper.children].map(blockMd).join('\n');
function changed() { dirty = true; clearTimeout(saveIn); saveIn = setTimeout(flush, 500); }
function flush() {
  clearTimeout(saveIn);
  if (!dirty || !note || note.deleted) return;
  if (busy) { saveIn = setTimeout(flush, 100); return; }      // one at a time, so versions never cross
  const md = markdown();
  if (note.fresh && !paper.textContent.trim() && !paper.querySelector('.fig')) { dirty = false; return; }   // nothing written: no file
  const some = {}; for (const id of dirtyInks) if (inks[id]) some[id] = inks[id];
  dirtyInks.clear(); dirty = false; busy = true; note.fresh = false;
  send('save', { id: note.id, folder: note.folder, md, inks: some, n: ++saveN });
}
window.saved = (e) => {
  busy = false;
  if (note && note.id === e.id) note = { ...note, ...e };
  if (leaving) goodbye();
};
window.outside = (ids) => { if (note && !dirty && !busy && ids.includes(note.id) && !paper.querySelector('.live')) send('open', { id: note.id }); };
// Closing. On a busy computer keys already pressed may still be on their way here, one at a time, each
// sent only when the one before is done; the word to close overtakes them. So the page asks the window
// back and forth: a key that waits arrives before the answer. Two answers with no key between: all are here.
let keysSeen = 0, quiet = 0, keysThen = 0;
for (const e of ['keydown', 'input']) window.addEventListener(e, () => { keysSeen++; }, true);
window.bye = () => { if (shutting) return; shutting = true; quiet = 0; keysThen = keysSeen; send('still'); };
window.still = () => {
  quiet = keysSeen === keysThen ? quiet + 1 : 0; keysThen = keysSeen;
  if (quiet < 2) send('still'); else { leaving = true; goodbye(); }
};
function goodbye() { flush(); if (!busy) send('bye'); }
window.begin = (m) => {
  if (m.open) openNote(m.open); else if ('new' in m) newNote(m.new); else if (!note && list.notes[0]) openNote(list.notes[0].id);
};
window.addEventListener('blur', flush);

// ---------------------------------------------------------------- lines on the paper
function draw(blocks) {
  for (const f of figs.values()) f.gone();
  figs.clear();
  let i = blocks.findIndex((b) => b.k !== 'p' || b.t.trim());           // the first line is the title
  if (i < 0) blocks = [{ k: 'title', t: '' }]; else { blocks = blocks.slice(i); if (blocks[0].k === 'p') blocks[0].k = 'title'; }
  if (!/^(title|h|h2|li|num|todo|quote)$/.test(blocks[0].k)) blocks.unshift({ k: 'title', t: '' });
  paper.replaceChildren(...blocks.map(make));
  tidy();
}
function hang(fig) {                           // a drawing or a picture, in its place
  if (figs.has(fig) || fig.dataset.up) return;
  const name = fig.dataset.name;
  if (inks[name]) {
    figs.set(fig, new Ink(fig, name, inks[name], {
      change: (k) => { inks[name] = k.data; dirtyInks.add(name); keep(true); changed(); },
      wake: (k) => wake(k), done: (k) => sleep(k), undo: () => undo(), read: (k) => { if (sleep(k)) ask('read'); },
    }));
    return;
  }
  fig.dataset.up = '1';
  fig.innerHTML = `<img src="${esc(base + name)}" alt=""><div class="take words"><button data-copy>Copy</button><button data-remove>Remove</button></div>`;
  fig.querySelector('img').onerror = (e) => { e.target.outerHTML = '<div class="off">This picture is not on the computer.</div>'; };
}
function tidy() {                              // after any change: every line is a line
  for (const n of [...paper.childNodes]) {
    if (n.nodeType === 1 && n.dataset.k) continue;
    if (n.nodeType === 1 && n.tagName === 'BR' && paper.children.length > 1) { n.remove(); continue; }
    const d = make({ k: 'p', t: '' });
    if (n.nodeType === 3 || (n.nodeType === 1 && n.tagName !== 'BR')) { d.textContent = ''; n.before(d); d.append(n); } else n.replaceWith(d);
  }
  if (!paper.children.length) paper.append(make({ k: 'title', t: '' }));
  for (const b of paper.children) {
    if (b.dataset.k === 'fig') hang(b); else if (b.dataset.k !== 'hr' && !b.firstChild) b.append(document.createElement('br'));
  }
  for (const [f, k] of figs) if (!f.isConnected) { k.gone(); figs.delete(f); }
  number(paper.children);
}
const lineOf = (n) => { while (n && n.parentNode !== paper) n = n.parentNode; return n && n.nodeType === 1 ? n : null; };
const isText = (b) => b && b.dataset.k !== 'fig' && b.dataset.k !== 'hr';
const range = () => { const s = getSelection(); return s.rangeCount && paper.contains(s.getRangeAt(0).commonAncestorContainer) ? s.getRangeAt(0) : null; };
function ends(r) {                             // the first and the last line of a selection
  let a = lineOf(r.startContainer), b = lineOf(r.endContainer);
  if (r.startContainer === paper) a = paper.children[Math.min(r.startOffset, paper.children.length - 1)];
  if (r.endContainer === paper) b = paper.children[Math.max(0, Math.min(r.endOffset, paper.children.length) - (r.collapsed ? 0 : 1))] || paper.lastChild;
  return a && b ? [a, b] : null;
}
function chosen() {
  const r = range(), e = r && ends(r);
  if (!e) return [];
  const all = [...paper.children]; return all.slice(all.indexOf(e[0]), all.indexOf(e[1]) + 1);
}
function offset(line, node, off) { const r = document.createRange(); r.selectNodeContents(line); try { r.setEnd(node, off); } catch (e) { return 0; } return r.toString().length; }
function where() {                             // the caret, as line and letter
  const r = range(); if (!r) return null;
  const l = lineOf(r.startContainer); if (!l) return null;
  return { b: [...paper.children].indexOf(l), o: offset(l, r.startContainer, r.startOffset) };
}
function put({ b, o }) {
  const l = paper.children[Math.min(b, paper.children.length - 1)];
  if (!l) return;
  const r = document.createRange();
  let left = o, done = false;
  const w = document.createTreeWalker(l, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) { if (left <= n.length) { r.setStart(n, left); done = true; break; } left -= n.length; }
  if (!done) { r.selectNodeContents(l); r.collapse(o === 0); }
  r.collapse(true);
  const s = getSelection(); s.removeAllRanges(); s.addRange(r);
  const y = l.getBoundingClientRect(), box = $('scroll').getBoundingClientRect();
  if (y.bottom > box.bottom - 20 || y.top < box.top) l.scrollIntoView({ block: 'nearest' });
}
const caret = (l, o = 0) => put({ b: [...paper.children].indexOf(l), o });
function turn(l, k, keepIn) {                  // a line becomes another kind of line
  if (!isText(l) || l.dataset.k === k) return l;
  if (l.dataset.k === 'code' || k === 'code') {
    const parts = l.dataset.k === 'code' ? codeText(l).split('\n').map((t) => { const d = make({ k, t: '' }); if (t) d.textContent = t; return d; }) : [make({ k, t: l.textContent })];
    l.replaceWith(...parts); return parts[0];
  }
  l.dataset.k = k; delete l.dataset.on; delete l.dataset.n;
  if (!keepIn) { delete l.dataset.i; l.style.removeProperty('--in'); }
  return l;
}
function indent(l, by) {
  const i = Math.max(0, Math.min(4, (+l.dataset.i || 0) + by));
  if (i) { l.dataset.i = i; l.style.setProperty('--in', i); } else { delete l.dataset.i; l.style.removeProperty('--in'); }
}
const isList = (l) => l && /^(li|num|todo)$/.test(l.dataset.k);

// Cutting out what is selected, across lines and drawings. Leaves the caret where it was.
function cut() {
  const r = range(), e = r && !r.collapsed && ends(r);
  if (!e) return;
  const [a, b] = e;
  if (a === b && isText(a)) { r.deleteContents(); if (!a.textContent && !a.querySelector('br')) a.innerHTML = '<br>'; return caretFix(a, r); }
  const o = isText(a) ? (a.contains(r.startContainer) ? offset(a, r.startContainer, r.startOffset) : 0) : 0;
  let tail = null;
  if (isText(b)) { const q = document.createRange(); q.selectNodeContents(b); if (b.contains(r.endContainer)) { q.setStart(r.endContainer, r.endOffset); tail = q.extractContents(); } }
  if (isText(a) && a.contains(r.startContainer)) { const q = document.createRange(); q.selectNodeContents(a); q.setStart(r.startContainer, r.startOffset); q.deleteContents(); } else if (isText(a)) a.textContent = '';
  for (let n = a.nextSibling; n && n !== b;) { const x = n.nextSibling; n.remove(); n = x; }
  if (a !== b) b.remove();
  let l = a;
  if (!isText(a)) { l = make({ k: 'p', t: '' }); a.replaceWith(l); }
  if (tail && tail.textContent) { if (!l.textContent) l.textContent = ''; l.append(tail); }
  if (!l.textContent) l.innerHTML = '<br>';
  tidy(); caret(l, o);
}
function caretFix(l, r) { const s = getSelection(); if (!l.textContent) return caret(l, 0); s.removeAllRanges(); r.collapse(true); s.addRange(r); }
function type(text) {                          // plain words at the caret
  const r = range(); if (!r) return;
  const l = lineOf(r.startContainer);
  if (l && !l.textContent) { l.textContent = text; return caret(l, text.length); }
  const n = document.createTextNode(text); r.insertNode(n);
  const o = l ? offset(l, n, n.length) : 0; if (l) { l.normalize(); caret(l, o); }
}
function insert(blocks) {                      // lines at the caret (or at the end)
  const r = range();
  if (r && !r.collapsed) cut();
  let l = range() ? lineOf(range().startContainer) : null;
  if (!l) l = paper.lastChild;
  if (blocks.length === 1 && blocks[0].k === 'p' && isText(l) && range()) return type(new DOMParser().parseFromString(inline(blocks[0].t), 'text/html').body.textContent);
  let rest = null;
  if (range() && isText(l) && l.textContent) {
    const q = document.createRange(), at = range(); q.selectNodeContents(l); q.setStart(at.startContainer, at.startOffset);
    const f = q.extractContents();
    if (f.textContent) { rest = make({ k: l.dataset.k === 'title' ? 'p' : l.dataset.k, t: '' }); rest.textContent = ''; rest.append(f); if (isList(l) && l.dataset.i) indent(rest, +l.dataset.i); }
  }
  const els = blocks.map(make);
  l.after(...els, ...(rest ? [rest] : []));
  if (isText(l) && !l.textContent && l !== paper.firstChild) l.remove();
  tidy();
  const last = els[els.length - 1];
  if (isText(last)) caret(last, last.textContent.length); else { if (!last.nextSibling) { last.after(make({ k: 'p', t: '' })); tidy(); } caret(last.nextSibling, 0); }
}

// ---------------------------------------------------------------- undo: whole states, drawings included
let past = [], future = [], keptAt = 0;
const state = () => ({ md: markdown(), inks: { ...inks }, at: where() });
function keep(step) {
  const s = state(), last = past[past.length - 1], now = Date.now();
  if (last && last.md === s.md && Object.keys(s.inks).every((k) => s.inks[k] === last.inks[k])) { last.at = s.at || last.at; return; }
  if (!step && past.length > 1 && now - keptAt < 900) past[past.length - 1] = s; else { past.push(s); if (past.length > 300) past.shift(); keptAt = now; }
  if (step) keptAt = 0;
  future = [];
}
function goTo(s) {
  const y = $('scroll').scrollTop, liveOne = paper.querySelector('.live')?.dataset.name, big = !!paper.querySelector('.big');
  for (const k in s.inks) if (s.inks[k] !== inks[k]) dirtyInks.add(k);
  inks = { ...inks, ...s.inks };
  draw(parse(s.md));
  $('scroll').scrollTop = y;
  const f = liveOne && [...figs].find(([el]) => el.dataset.name === liveOne);
  if (f) { f[1].open(); if (big) f[1].size(true); } else if (s.at) put(s.at);
  changed();
}
function undo() { keep(); if (past.length < 2) return; future.push(past.pop()); goTo(past[past.length - 1]); }
function redo() { const s = future.pop(); if (s) { past.push(s); goTo(s); } }
function did(step) { tidy(); keep(step); changed(); }

// ---------------------------------------------------------------- writing
paper.addEventListener('beforeinput', (e) => {
  const t = e.inputType, r = range();
  if (!r || (note && note.deleted)) return;
  const wide = !r.collapsed && (([a, b]) => a !== b || !isText(a))(ends(r) || [paper, paper]);
  if (t === 'historyUndo' || t === 'historyRedo') { e.preventDefault(); return t === 'historyUndo' ? undo() : redo(); }
  if (t === 'insertParagraph' || t === 'insertLineBreak') { e.preventDefault(); enter(); return did(true); }
  if (t === 'insertFromDrop') { e.preventDefault(); return; }             // 'drop' does it
  if (/^delete/.test(t)) {
    if (wide) { e.preventDefault(); cut(); return did(true); }
    if (r.collapsed && /Backward/.test(t) && back()) { e.preventDefault(); return did(true); }
    if (r.collapsed && /Forward/.test(t) && forward()) { e.preventDefault(); return did(true); }
    return;
  }
  if (t === 'insertText' && wide) { e.preventDefault(); cut(); type(e.data || ''); return did(true); }
});
paper.addEventListener('input', (e) => {
 
  if (!e.isComposing && e.inputType === 'insertText' && e.data === ' ') shortcut();
  did(false);
});
function shortcut() {                          // "- ", "1. ", "[] ", "# ", "> " at the start of a line
  const at = where(), l = at && paper.children[at.b];
  if (!l || at.o > 5 || l.dataset.k !== 'p') return;
  const m = /^(#{1,3}|[-*]|\d+[.)]|\[ ?\]|>)[ \u00a0]/.exec(l.textContent);
  if (!m || m[0].length !== at.o) return;
  const k = m[1][0] === '#' ? (m[1].length < 3 ? 'h' : 'h2') : /^[-*]/.test(m[1]) ? 'li' : m[1][0] === '[' ? 'todo' : m[1] === '>' ? 'quote' : 'num';
  const r = document.createRange(), end = range(); r.setStart(l, 0); r.setEnd(end.startContainer, end.startOffset); r.deleteContents();
  if (!l.textContent) l.innerHTML = '<br>';
  turn(l, k); tidy(); caret(l, 0);
}
function enter() {
  if (!range().collapsed) cut();
  const r = range(), l = r && lineOf(r.startContainer);
  if (!l) return;
  const k = l.dataset.k;
  if (!isText(l)) { const p = make({ k: 'p', t: '' }); l.after(p); return caret(p); }
  if (k === 'code') {                          // Enter on an empty last line leaves the code
    const t = codeText(l), o = offset(l, r.startContainer, r.startOffset);
    if (o >= t.length && t.endsWith('\n')) { l.textContent = t.slice(0, -1) + '\n'; const p = make({ k: 'p', t: '' }); l.after(p); return caret(p); }
    l.textContent = t.slice(0, o) + '\n' + t.slice(o) + '\n'; return caret(l, o + 1);
  }
  if ((isList(l) || k === 'quote') && !l.textContent) { if (+l.dataset.i) indent(l, -1); else turn(l, 'p'); return caret(l); }
  const q = document.createRange(); q.selectNodeContents(l); q.setStart(r.startContainer, r.startOffset);
  const rest = q.extractContents(), n = make({ k: isList(l) || k === 'quote' ? k : 'p', t: '' });
  if (isList(l) && l.dataset.i) indent(n, +l.dataset.i);
  if (rest.textContent) { n.textContent = ''; n.append(rest); }
  if (!l.textContent) l.innerHTML = '<br>';
  l.after(n); tidy(); caret(n, 0);
}
function join(a, b) {                          // b's words go to the end of a
  const o = a.textContent.length;
  if (a.dataset.k === 'code' || b.dataset.k === 'code') return false;
  if (!o) a.textContent = '';
  if (b.textContent) a.append(...b.childNodes);
  if (!a.textContent) a.innerHTML = '<br>';
  b.remove(); caret(a, o); return true;
}
function back() {
  const at = where(), l = at && paper.children[at.b];
  if (!l || at.o > 0) return false;
  if (isList(l) && +l.dataset.i) { indent(l, -1); return true; }
  if (/^(li|num|todo|quote|h|h2)$/.test(l.dataset.k) && at.b) { turn(l, 'p'); caret(l); return true; }
  const prev = l.previousSibling;
  if (!prev) return l.dataset.k !== 'title' ? (turn(l, 'title'), true) : false;
  if (!isText(prev)) { if (prev.dataset.k === 'hr') prev.remove(); else if (!l.textContent && l.nextSibling) { l.remove(); pick(prev); } else pick(prev); return true; }
  return join(prev, l) || at.o === 0 && !l.textContent && (l.remove(), caret(prev, 1e9), true);
}
function forward() {
  const at = where(), l = at && paper.children[at.b], next = l && l.nextSibling;
  if (!next || !isText(l) || l.dataset.k === 'code' || at.o < l.textContent.length) return false;
  if (!isText(next)) { if (next.dataset.k === 'hr') next.remove(); else pick(next); return true; }
  return join(l, next);
}
function pick(fig) { for (const f of paper.querySelectorAll('.sel')) f.classList.remove('sel'); if (fig) { fig.classList.add('sel'); getSelection().removeAllRanges(); } }

// Copy: other programs get what one sees; coming back into Kami it is the note's own lines again.
let copied = { plain: '', md: '' };
function onCopy(e) {
  const r = range(), els = chosen();
  if (!r || r.collapsed || !els.length) return;
  let mine = els;
  const box = document.createElement('div');
  if (els.length === 1 && isText(els[0])) { box.append(r.cloneContents()); mine = [make({ k: 'p', t: '' })]; mine[0].replaceChildren(...box.childNodes); } else {
    mine = els.map((el) => el.cloneNode(isText(el)));
    const trim = (i, start) => { const el = els[i], n = start ? r.startContainer : r.endContainer, o = start ? r.startOffset : r.endOffset; if (!isText(el) || !el.contains(n)) return; const q = document.createRange(); q.selectNodeContents(el); if (start) q.setStart(n, o); else q.setEnd(n, o); mine[i].replaceChildren(q.cloneContents()); };
    trim(0, true); trim(els.length - 1, false);
  }
  copied = { plain: plainOf(mine), md: mine.map(blockMd).join('\n') };
  e.clipboardData.setData('text/plain', copied.plain);
  e.clipboardData.setData('text/html', mine.filter(isText).map((el) => { const k = el.dataset.k, tag = { title: 'h1', h: 'h2', h2: 'h3', li: 'li', num: 'li', todo: 'li', quote: 'blockquote', code: 'pre' }[k] || 'p'; return `<${tag}>${k === 'todo' ? (el.dataset.on != null ? '☑ ' : '☐ ') : ''}${el.innerHTML}</${tag}>`; }).join(''));
  e.preventDefault();
  if (e.type === 'cut') { cut(); did(true); }
}
paper.addEventListener('copy', onCopy); paper.addEventListener('cut', onCopy);
paper.addEventListener('paste', (e) => {
  e.preventDefault();
  if (pictureFrom(e.clipboardData)) return;
  const text = e.clipboardData.getData('text/plain');
  if (!text) return;
  const l = lineOf(range()?.startContainer);
  if (l && l.dataset.k === 'code') { if (!range().collapsed) cut(); type(text); return did(true); }
  bring(text === copied.plain ? copied.md : asWritten(text));
});
const asWritten = (t) => fromPlain(t.replace(/\r/g, '').replace(/\n+$/, ''));
function bring(md) {
  const blocks = parse(md).map((b) => (b.k === 'title' ? { ...b, k: 'h' } : b));
  insert(blocks); did(true);
}
function pictureFrom(data) {
  const files = [...(data?.files || [])].filter((f) => /^image\//.test(f.type));
  for (const f of files) { const r = new FileReader(); r.onload = () => send('pastePicture', { data: r.result }); r.readAsDataURL(f); }
  return files.length > 0;
}
paper.addEventListener('dragover', (e) => e.preventDefault());
paper.addEventListener('drop', (e) => {
  e.preventDefault();
  const r = document.caretRangeFromPoint(e.clientX, e.clientY);
  if (r && paper.contains(r.startContainer)) { const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
  if (pictureFrom(e.dataTransfer)) return;
  const t = e.dataTransfer.getData('text/plain'); if (t && range()) bring(asWritten(t));
});
window.addPictures = (names) => { if (!note || note.deleted) return; insert(names.map((t) => ({ k: 'fig', t }))); did(true); };

// ---------------------------------------------------------------- clicks on the paper
paper.addEventListener('click', (e) => {
  const a = e.target.closest('a'); if (a) { e.preventDefault(); return send('link', { url: a.getAttribute('href') }); }
  const l = lineOf(e.target); if (!l) return;
  if (l.dataset.k === 'fig') {
    const b = e.target.closest('button');
    if (b && 'copy' in b.dataset) return send('copyPicture', { name: l.dataset.name, ink: inks[l.dataset.name] });
    if (b && 'remove' in b.dataset && !note.deleted) { l.remove(); return did(true); }
    if (!figs.has(l)) pick(l);
    return;
  }
  pick(null);
  if (l.dataset.k === 'todo' && !note.deleted && e.clientX < l.getBoundingClientRect().left + 28 + (+l.dataset.i || 0) * 26) {
    if (l.dataset.on != null) delete l.dataset.on; else l.dataset.on = '';
    did(true);
  }
});
$('scroll').addEventListener('mousedown', (e) => {   // under the last line: go on writing there
  const last = paper.lastElementChild;
  if (view !== 'note' || note.deleted || !last || e.button || paper.querySelector('.live') || (e.target !== paper && e.target !== $('scroll')) || e.clientY < last.getBoundingClientRect().bottom) return;
  e.preventDefault();
  if (!isText(last) || (last.dataset.k === 'code')) { last.after(make({ k: 'p', t: '' })); tidy(); }
  paper.focus(); caret(paper.lastElementChild, 1e9);
});

// ---------------------------------------------------------------- drawing
function wake(k) {
  if (note.deleted) return;
  for (const o of figs.values()) if (o !== k && o.live) sleep(o);
  getSelection().removeAllRanges(); paper.blur(); pick(null); k.open();
}
function sleep(k) {                            // false when nothing was drawn: then it is taken away
  if (!k.data.strokes.length) { k.fig.remove(); did(true); return false; }
  if (k.close()) { inks[k.id] = k.data; dirtyInks.add(k.id); keep(true); changed(); }
  return true;
}
function newInk(after, h = 320) {
  const name = newId() + '.svg';
  inks[name] = { w: SHEET, h, strokes: [] };
  const fig = make({ k: 'fig', t: name });
  if (after) after.after(fig); else paper.append(fig);
  if (isText(after) && !after.textContent && after !== paper.firstChild) after.remove();
  if (!fig.nextSibling) fig.after(make({ k: 'p', t: '' }));
 
  tidy();
  const k = figs.get(fig); wake(k); return k;
}
function startDrawing() {
  const live = [...figs.values()].find((k) => k.live);
  if (live) return sleep(live);
  const k = newInk(range() ? lineOf(range().startContainer) : paper.lastElementChild);
  k.fig.scrollIntoView({ block: 'nearest' });
}
// The pen on the words' own paper: a tap puts the caret there, a line starts a drawing right there.
paper.addEventListener('pointerdown', (e) => {
  if (e.pointerType !== 'pen' || !note || note.deleted || lineOf(e.target)?.dataset.k === 'fig') return;
  e.preventDefault();
  const from = e, move = (m) => {
    if (m.pointerId !== from.pointerId || Math.hypot(m.clientX - from.clientX, m.clientY - from.clientY) < 7) return;
    off();
    let after = paper.firstElementChild;
    for (const l of paper.children) if (l.getBoundingClientRect().bottom <= from.clientY + 4) after = l;
    const top = after.getBoundingClientRect().bottom, unit = SHEET / after.clientWidth;
    const k = newInk(after, Math.max(280, Math.round((from.clientY - top) * unit + 220)));
    k.follow(from); k.add(m);
  };
  const up = (m) => { if (m.pointerId !== from.pointerId) return; off(); const r = document.caretRangeFromPoint(m.clientX, m.clientY); if (r) { paper.focus(); const s = getSelection(); s.removeAllRanges(); s.addRange(r); } };
  const off = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); };
  window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
});
new MutationObserver(() => { for (const k of figs.values()) k.fit(); }).observe(document.body, { attributes: true, attributeFilter: ['class'] });

// ---------------------------------------------------------------- the words at the top
function style(k) {
  let ls = chosen().filter(isText);
  if (!ls.length) { const l = paper.lastElementChild; if (!isText(l)) return; ls = [l]; paper.focus(); caret(l, 1e9); }
  const at = where(), all = ls.every((l) => l.dataset.k === k);
  ls = ls.map((l) => (l === paper.firstElementChild && ls.length === 1 && l.dataset.k === 'title' && k !== 'title' && l.textContent
    ? (() => { const n = make({ k: k === 'p' ? 'p' : k, t: '' }); l.after(n); return n; })() : turn(l, all ? 'p' : k, isList(l) && isList({ dataset: { k } }))));
  tidy();
  if (ls.length === 1 && at && paper.children[at.b] !== ls[0]) caret(ls[0], 0); else if (at) put(at);
  did(true);
}
function mark(cmd) {
  const r = range(); if (!r) return;
  if (cmd === 'code') {
    if (r.collapsed || chosen().length !== 1) return;
    const inCode = (r.startContainer.nodeType === 1 ? r.startContainer : r.startContainer.parentNode).closest('code');
    if (inCode) inCode.replaceWith(document.createTextNode(inCode.textContent)); else { const c = document.createElement('code'); c.textContent = r.toString(); r.deleteContents(); r.insertNode(c); }
  } else { document.execCommand('styleWithCSS', false, false); document.execCommand(cmd); }
  did(true);
}
function noteMenu(n) {
  if (n.deleted) return [['Put back', () => putBack(n)]];
  const moves = [...(n.folder ? [['Out of ' + n.folder, () => move(n, '')]] : []), ...list.folders.filter((f) => f !== n.folder).map((f) => ['Move to ' + f, () => move(n, f)])];
  return [[n.pinned ? 'Unpin' : 'Pin to the top', () => { flush(); send('pin', { id: n.id, on: !n.pinned }); if (note && note.id === n.id) note.pinned = !n.pinned; }],
    ...(moves.length > 2 ? [['Move', () => openMenu(moves, parseFloat($('menu').style.left), parseFloat($('menu').style.top)), '›']] : moves), ['Delete', () => remove(n)]];
}
// A note put back is the note one goes on with.
function putBack(n) { send('putBack', { id: n.id }); ask4list('all', ''); send('open', { id: n.id }); chose(); toast('Put back'); }
function move(n, folder) { flush(); send('move', { id: n.id, folder }); if (note && note.id === n.id) note.folder = folder; toast(folder ? `Moved to ${folder}` : 'Moved'); }
function closeNote() { openNext = note.id; note = null; dirty = false; clearTimeout(saveIn); draw([]); show('nothing'); }
function remove(n) {
  flush();
  if (note && note.id === n.id) { const fresh = note.fresh; closeNote(); if (fresh) return ask4list(); }
  send('delete', { id: n.id });
  toast('Deleted', 'Undo', () => { send('putBack', { id: n.id }); send('open', { id: n.id }); });
}
const MENUS = {
  style: () => [['Heading', () => style('h')], ['Small heading', () => style('h2')], ['Text', () => style('p')], null,
    ['List', () => style('li')], ['Numbers', () => style('num')], ['To do', () => style('todo')], null,
    ['Bold', () => mark('bold'), 'Ctrl+B'], ['Italic', () => mark('italic'), 'Ctrl+I'], ['Struck out', () => mark('strikeThrough')], null, ['Quote', () => style('quote')], ['Code', () => (range() && !range().collapsed && chosen().length === 1 ? mark('code') : style('code'))]],
  take: () => [['Copy the words', () => { send('copy', { text: plainOf([...paper.children]).trim() }); toast('Copied'); }],
    ['Copy as Markdown', () => { send('copy', { text: markdown() }); toast('Copied'); }], null,
    ['Take out to-dos', () => ask('todos')], ['Sum up', () => ask('short')], null,
    ['Save as PDF', () => { flushThen(() => send('export', { id: note.id, as: 'pdf' })); }], ['Save as Markdown', () => flushThen(() => send('export', { id: note.id, as: 'md' }))],
    ['Show the notes folder', () => send('showFile')]],
  more: () => [['To do', () => style('todo'), 'Ctrl+Shift+L'], ['Picture', () => send('picture')], ['Style', () => inside('style'), '›'], null,
    ['Take out', () => inside('take'), '›'], null, ...noteMenu(note)],
};
function flushThen(f) { for (const k of [...figs.values()]) if (k.live) sleep(k); flush(); if (note.fresh) return toast('Nothing written yet'); const go = () => (busy || dirty ? setTimeout(go, 60) : f()); go(); }
// One menu inside another takes its place, under the same word.
function inside(name) { const b = $('bar').querySelector('[data-menu]'); under(b, MENUS[name]()); }
function under(b, items) { const r = b.getBoundingClientRect(); openMenu(items, r.left - 22, r.bottom + 2, b); }
let menuFor = null;
function openMenu(items, x, y, from = null) {
  const m = $('menu');
  while (items.length && !items[items.length - 1]) items.pop();
  m.replaceChildren(...items.map((it) => {
    if (!it) return document.createElement('hr');
    const b = document.createElement('button'); b.append(it[0]);
    if (it[2]) { const s = document.createElement('small'); s.textContent = it[2]; b.append(s); }
    b.onpointerdown = (e) => e.preventDefault(); b.onmousedown = (e) => e.preventDefault();   // the selection stays
    b.onclick = () => { closeMenu(); it[1](); };
    return b;
  }));
  m.hidden = false; menuFor = from;
  m.style.left = Math.max(8, Math.min(x, innerWidth - m.offsetWidth - 12)) + 'px';
  m.style.top = Math.max(8, Math.min(y, innerHeight - m.offsetHeight - 12)) + 'px';
}
function closeMenu() { $('menu').hidden = true; menuFor = null; }
document.addEventListener('pointerdown', (e) => { if (!$('menu').hidden && !e.target.closest('#menu') && !(menuFor && menuFor.contains(e.target))) closeMenu(); }, true);
$('bar').addEventListener('mousedown', (e) => { if (e.target.closest('button')) e.preventDefault(); });   // the caret stays in the note, and no ring is left on what was clicked
const DO = {
  draw: startDrawing, ask: () => openAsk(),
  putBack: () => putBack(note),
  throwAway: () => { send('throwAway', { id: note.id }); toast('In the Trash'); closeNote(); ask4list('all', ''); },
};
$('bar').addEventListener('click', (e) => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.id === 'sideBtn') return $('side').hidden ? openSide() : closeSide();
  if (b.id === 'newBtn') return newNote();
  if (b.dataset.do) return DO[b.dataset.do]();
  if (b.dataset.menu) { if (menuFor === b) return closeMenu(); under(b, MENUS[b.dataset.menu]()); }
});

// ---------------------------------------------------------------- everything to do
window.showTodos = (all) => {
  if (view !== 'todos') return;
  $('todos').innerHTML = '<h1>To do</h1>' + (all.map((n) => `<h2 data-open="${n.id}">${esc(n.title)}</h2>` + n.items.map((i) => `<button data-tick="${n.id}" data-line="${i.line}"><i></i><span>${esc(i.text)}</span></button>`).join('')).join('') || '<p>Nothing to do.</p>');
};
$('todos').addEventListener('click', (e) => {
  const h = e.target.closest('[data-open]'); if (h) { note = null; return openNote(h.dataset.open); }
  const b = e.target.closest('[data-tick]'); if (!b) return;
  const on = b.classList.toggle('on');
  send('tick', { id: b.dataset.tick, line: +b.dataset.line, text: b.querySelector('span').textContent, on });
  if (note && note.id === b.dataset.tick) { note = null; draw([]); }   // read again when it is opened
});

// ---------------------------------------------------------------- the assistant
let scope = 'note', asked = null, askN = 0;
function openAsk() { $('ask').hidden = false; setScope(view === 'note' ? scope : 'all'); $('askText').focus(); }
function closeAsk() { if (asked) send('askStop'); asked = null; $('ask').classList.remove('busy'); hideCard(); $('ask').hidden = true; }
function hideCard() { $('card').hidden = true; }
function setScope(s) {
  scope = s;
  for (const b of $('quick').querySelectorAll('[data-scope]')) { b.classList.toggle('on', b.dataset.scope === s); b.hidden = b.dataset.scope === 'note' && view !== 'note'; }
  for (const b of $('quick').querySelectorAll('[data-ask]')) b.hidden = s === 'all' || (b.dataset.ask === 'read' && !paper.querySelector('.fig'));
  $('askText').placeholder = s === 'all' ? 'Ask all your notes' : 'Ask about this note';
}
function ask(request) {
  if (asked || !request.trim()) return;
  if ($('ask').hidden) { $('ask').hidden = false; }
  for (const k of [...figs.values()]) if (k.live) sleep(k);
  const everything = scope === 'all' && !/^(tidy|short|todos|read)$/.test(request);
  if (!everything) setScope('note');
  flush();
  // What is selected (more than a caret), or the whole note.
  const r = range(), some = r && !r.collapsed ? chosen() : [], els = some.length ? some : [...paper.children];
  const drawn = {}; for (const el of els) if (el.dataset.k === 'fig' && inks[el.dataset.name]) drawn[el.dataset.name] = inks[el.dataset.name];
  asked = { n: ++askN, els, part: some.length > 0, id: note && note.id, md: els.map(blockMd).join('\n') };
  $('ask').classList.add('busy'); hideCard();
  $('askText').placeholder = 'Reading';
  send('ask', { request, everything, md: everything ? '' : asked.md, inks: everything ? {} : drawn, n: askN });
}
window.answer = (a) => {
  if (!asked || a.n !== asked.n) return;
  const was = asked; asked = null;
  $('ask').classList.remove('busy'); setScope(scope);
  const blocks = parse(a.error ? `The assistant could not answer: ${a.error}` : a.text || 'Nothing.');
  $('cardText').replaceChildren(...blocks.map((b) => { const el = make(b); el.contentEditable = 'false'; return el; })); number($('cardText').children);
  $('cardFrom').innerHTML = (a.sources || []).map((s) => `<button data-from="${s.id}">${esc(s.title || 'New note')}</button>`).join('');
  const here = !a.error && note && note.id === was.id && view === 'note' && !note.deleted, does = [];
  if (here && a.kind === 'replace') does.push([was.part ? 'Replace the selection' : 'Replace the note', () => replace(was, blocks)]);
  if (here) does.push([a.kind === 'answer' ? 'Put in the note' : 'Add below', () => below(was, blocks)]);
  if (!a.error) does.push(['New note', () => { newNote(); draw([{ k: 'title', t: '' }, ...blocks]); caret(paper.firstChild); did(true); hideCard(); }], ['Copy', () => { send('copy', { text: plainOf([...$('cardText').children]) }); toast('Copied'); }]);
  does.push(['Hide', hideCard]);
  $('cardDo').replaceChildren(...does.map(([w, f], i) => { const b = document.createElement('button'); b.textContent = w; b.className = i ? '' : 'first'; b.onclick = f; return b; }));
  $('card').hidden = false;
};
function replace(was, blocks) {
  if (was.els.some((el) => !el.isConnected)) return below(was, blocks);           // written over meanwhile: never lose it
  if (was.els.map(blockMd).join('\n') !== was.md) { toast('The note changed meanwhile; added below instead'); return below(was, blocks); }
  const kept = new Set(blocks.filter((b) => b.k === 'fig').map((b) => b.t));       // drawings always stay
  const extra = was.els.filter((el) => el.dataset.k === 'fig' && !kept.has(el.dataset.name)).map((el) => ({ k: 'fig', t: el.dataset.name }));
  const els = [...blocks, ...extra].map(make), first = was.els[0] === paper.firstElementChild;
  if (els.length && first && els[0].dataset.k !== 'fig') turn(els[0], 'title');
  was.els[0].before(...els); for (const el of was.els) el.remove();
  did(true); hideCard(); toast('Replaced', 'Undo', undo);
}
function below(was, blocks) {
  const live = was.els.filter((el) => el.isConnected);
  let at = was.part && live.length ? live[live.length - 1] : paper.lastElementChild;
  while (at.previousElementSibling && isText(at) && !at.textContent && !was.part) at = at.previousElementSibling;
  at.after(...blocks.map((b) => make(b.k === 'title' ? { ...b, k: 'h' } : b)));
  did(true); hideCard(); toast('Added', 'Undo', undo);
}
$('quick').addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; if (b.dataset.scope) { setScope(b.dataset.scope); $('askText').focus(); } else ask(b.dataset.ask); });
$('quick').addEventListener('mousedown', (e) => e.preventDefault());
$('askText').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { ask($('askText').value); if (asked) $('askText').value = ''; } });
$('askClose').onclick = closeAsk;
$('cardFrom').addEventListener('click', (e) => { const b = e.target.closest('[data-from]'); if (b) openNote(b.dataset.from); });

// ---------------------------------------------------------------- keys
document.addEventListener('keydown', (e) => {
  const c = e.ctrlKey || e.metaKey, k = e.key.toLowerCase(), live = [...figs.values()].find((f) => f.live);
  const on = (f) => { e.preventDefault(); f(); };
  if (e.key === 'Escape') {
    if (!$('menu').hidden) return on(closeMenu);
    if (!$('side').hidden && $('side').contains(document.activeElement)) return on(closeSide);
    if (live) return on(() => (live.big ? live.size(false) : sleep(live)));
    if (!$('ask').hidden) return on(closeAsk);
    return;
  }
  const inPaper = view === 'note' && note && !note.deleted && (document.activeElement === paper || live || document.activeElement === document.body);
  if (c && k === 'n') return on(() => newNote());
  if (c && k === 'f') return on(() => openSide(true));
  if (c && k === 'j') return on(openAsk);
  if (c && k === '\\') return on(() => ($('side').hidden ? openSide(true) : closeSide()));
  if (!inPaper) return;
  if (c && k === 'z') return on(e.shiftKey ? redo : undo);
  if (c && k === 'y') return on(redo);
  if (c && k === 'd') return on(startDrawing);
  if (c && k === 'b') return on(() => mark('bold'));
  if (c && k === 'i') return on(() => mark('italic'));
  if (c && e.shiftKey && k === 'l') return on(() => style('todo'));
  const sel = paper.querySelector('.sel');
  if (sel && (k === 'backspace' || k === 'delete')) return on(() => { const n = sel.nextElementSibling || sel.previousElementSibling; sel.remove(); did(true); paper.focus(); if (n) caret(n, 0); });
  if (e.key === 'Tab') return on(() => { const ls = chosen(); for (const l of ls) if (isList(l)) indent(l, e.shiftKey ? -1 : 1); if (ls.length === 1 && ls[0].dataset.k === 'code') type('  '); did(true); });
});
show('nothing');
