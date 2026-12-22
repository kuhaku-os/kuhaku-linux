// Notes as Markdown and as lines on the page, both ways. One block is one line of the file.
'use strict';
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const URLS = /^https?:\/\/[^\s<>"]*[^\s<>".,;:!?)\]'*]/;

// --- the words in a line ---
function closing(s, from, mark) {              // where this mark ends: not escaped, not glued to a space before it
  for (let i = from; i < s.length; i++) {
    if (s[i] === '\\') { i++; continue; }
    if (!s.startsWith(mark, i) || i === from || /\s/.test(s[i - 1])) continue;
    if (mark === '**') return s[i + 2] === '*' && s[i + 3] !== '*' ? i + 1 : i;
    if (mark === '*' && s[i + 1] === '*') { i++; continue; }
    return i;
  }
  return -1;
}
function inline(s) {                           // Markdown -> HTML
  let out = '';
  for (let i = 0; i < s.length;) {
    const c = s[i];
    if (c === '\\' && i + 1 < s.length && /[^\w\s]/.test(s[i + 1])) { out += esc(s[i + 1]); i += 2; continue; }
    if (c === '`') { const j = s.indexOf('`', i + 1); if (j > i + 1) { out += `<code>${esc(s.slice(i + 1, j))}</code>`; i = j + 1; continue; } }
    const m = s.startsWith('**', i) ? '**' : s.startsWith('~~', i) ? '~~' : c === '*' ? '*' : '';
    if (m && /\S/.test(s[i + m.length] || ' ')) {
      const j = closing(s, i + m.length, m);
      if (j > 0) { const t = { '**': 'strong', '~~': 's', '*': 'em' }[m]; out += `<${t}>${inline(s.slice(i + m.length, j))}</${t}>`; i = j + m.length; continue; }
    }
    if (m) { out += m; i += m.length; continue; }
    if (c === '[') {
      const l = /^\[((?:\\.|[^\]\\])*)\]\(((?:https?:|mailto:)[^)\s]*)\)/.exec(s.slice(i));
      if (l) { out += `<a href="${esc(l[2])}">${inline(l[1])}</a>`; i += l[0].length; continue; }
    }
    if (c === 'h' && !/\w/.test(s[i - 1] || ' ')) { const u = URLS.exec(s.slice(i)); if (u) { out += `<a href="${esc(u[0])}">${esc(u[0])}</a>`; i += u[0].length; continue; } }
    out += esc(c); i++;
  }
  return out;
}
const guard = (t) => t.replace(/[\\*`]|~~|\[(?=[^\]]*\]\()/g, (m) => (m === '~~' ? '\\~\\~' : '\\' + m));
function runs(node, st, out) {
  for (const n of node.childNodes) {
    if (n.nodeType === 3) { const t = n.data.replace(/[\n\u200b]/g, '').replace(/\u00a0/g, ' '); if (t) out.push({ ...st, t }); continue; }
    if (n.nodeType !== 1) continue;
    const s = { ...st }, w = n.style ? n.style.fontWeight : '';
    if (/^(B|STRONG)$/.test(n.tagName) || w === 'bold' || +w >= 500) s.b = 1;
    if (/^(I|EM)$/.test(n.tagName) || (n.style && n.style.fontStyle === 'italic')) s.i = 1;
    if (/^(S|STRIKE|DEL)$/.test(n.tagName) || (n.style && /line-through/.test(n.style.textDecoration))) s.s = 1;
    if (n.tagName === 'CODE') s.c = 1;
    if (n.tagName === 'A' && n.getAttribute('href')) s.a = n.getAttribute('href');
    runs(n, s, out);
  }
  return out;
}
const MARKS = [['s', '~~'], ['b', '**'], ['i', '*']];
function marked(list) {
  let out = '', on = [], gap = '';
  const shut = (keep) => { while (on.length > keep) out += on.pop()[1]; };
  for (const r of list) {
    if (!r.t.trim()) { gap += r.t; continue; }
    const lead = /^\s*/.exec(r.t)[0], tail = /\s*$/.exec(r.t)[0], body = r.t.slice(lead.length, r.t.length - tail.length);
    const want = MARKS.filter(([k]) => r[k]);
    let same = 0; while (same < on.length && want.includes(on[same])) same++;
    const keep = on.slice(0, same);
    shut(same); out += gap + lead; gap = tail;
    for (const m of want) if (!keep.includes(m)) { out += m[1]; on.push(m); }
    out += r.c && !body.includes('`') ? '`' + body + '`' : guard(body);
  }
  shut(0);
  return out + gap;
}
function lineMd(el) {                          // a line on the page -> Markdown
  const all = runs(el, {}, []);
  let out = '', part = [];
  for (let i = 0; i < all.length; i++) {       // links are kept whole; what is between them is marked as it is
    if (!all[i].a) { part.push(all[i]); continue; }
    const href = all[i].a, inside = [];
    while (i < all.length && all[i].a === href) inside.push({ ...all[i++], a: 0 });
    i--;
    out += marked(part); part = [];
    const text = inside.map((r) => r.t).join('');
    out += text === href ? href : `[${marked(inside).replace(/\]/g, '\\]')}](${href.replace(/[\s)]/g, encodeURIComponent)})`;
  }
  return out + marked(part);
}

// --- lines ---
const RULE = /^(?:-{3,}|\*{3,}|_{3,})\s*$/;
function parse(md) {                           // Markdown -> [{k, t, i, on}]
  const out = [], lines = md.replace(/\r/g, '').split('\n');
  for (let n = 0; n < lines.length; n++) {
    const l = lines[n];
    let m;
    if (/^```/.test(l)) {
      const code = []; let j = n + 1;
      while (j < lines.length && !/^```\s*$/.test(lines[j])) code.push(lines[j++]);
      if (j < lines.length) { out.push({ k: 'code', t: code.join('\n'), lang: l.slice(3).trim() }); n = j; continue; }
    }
    const deep = (s) => Math.min(4, Math.floor(s.replace(/\t/g, '  ').length / 2));
    if ((m = /^!\[((?:\\.|[^\]])*)\]\(kami:([^)\s]+)\)\s*$/.exec(l))) out.push({ k: 'fig', t: m[2], alt: m[1] });
    else if (RULE.test(l)) out.push({ k: 'hr', t: '' });
    else if ((m = /^(#{1,6}) (.*)$/.exec(l))) out.push({ k: out.length || m[1].length > 1 ? (m[1].length < 3 ? 'h' : 'h2') : 'title', t: m[2] });
    else if ((m = /^(\s*)[-*+] \[([ xX])\](?: (.*)|)$/.exec(l))) out.push({ k: 'todo', on: m[2] !== ' ', i: deep(m[1]), t: m[3] || '' });
    else if ((m = /^(\s*)[-*+] (.*)$/.exec(l))) out.push({ k: 'li', i: deep(m[1]), t: m[2] });
    else if ((m = /^(\s*)\d+[.)] (.*)$/.exec(l))) out.push({ k: 'num', i: deep(m[1]), t: m[2] });
    else if ((m = /^> ?(.*)$/.exec(l))) out.push({ k: 'quote', t: m[1] });
    else out.push({ k: 'p', t: l });
  }
  return out;
}
const HEAD = /^(#{1,6} |[-*+] |\d+[.)] |> ?|```|!\[|-{3,}\s*$|_{3,}\s*$)/;
function blockMd(el) {
  const k = el.dataset.k, pad = '  '.repeat(+el.dataset.i || 0);
  if (k === 'fig') return `![${el.dataset.alt || ''}](kami:${el.dataset.name})`;
  if (k === 'hr') return '---';
  if (k === 'code') return '```' + (el.dataset.lang || '') + '\n' + codeText(el) + '\n```';
  const t = lineMd(el);
  if (k === 'title') return '# ' + t;
  if (k === 'h') return '## ' + t;
  if (k === 'h2') return '### ' + t;
  if (k === 'li') return pad + '- ' + (/^\[[ xX]\]/.test(t) ? '\\' + t : t);
  if (k === 'num') return pad + (el.dataset.n || 1) + '. ' + t;
  if (k === 'todo') return pad + (el.dataset.on != null ? '- [x] ' : '- [ ] ') + t;
  if (k === 'quote') return '> ' + t;
  return t.replace(/^(\s*)([\s\S]*)$/, (_, s, r) => s + (HEAD.test(r) ? (/^\d/.test(r) ? r.replace(/[.)]/, '\\$&') : '\\' + r) : r));
}
function codeText(el) {
  let t = '';
  const walk = (n) => { for (const c of n.childNodes) { if (c.nodeType === 3) t += c.data; else if (c.tagName === 'BR') t += '\n'; else walk(c); } };
  walk(el);
  return t.replace(/\u200b/g, '').replace(/\n$/, '');
}
function make(b) {                             // {k, t, …} -> an element
  const el = document.createElement('div');
  el.dataset.k = b.k;
  if (b.i) { el.dataset.i = b.i; el.style.setProperty('--in', b.i); }
  if (b.on) el.dataset.on = '';
  if (b.lang) el.dataset.lang = b.lang;
  if (b.k === 'fig') { el.className = 'fig'; el.contentEditable = 'false'; el.dataset.name = b.t; if (b.alt) el.dataset.alt = b.alt; return el; }
  if (b.k === 'hr') { el.contentEditable = 'false'; return el; }
  if (b.k === 'code') el.textContent = b.t + '\n'; else el.innerHTML = inline(b.t) || '<br>';
  return el;
}
function number(els) {                         // 1. 2. 3., starting again after anything else
  const at = [];
  for (const el of els) {
    const i = +el.dataset.i || 0;
    if (el.dataset.k === 'num') { at.length = i + 1; at[i] = (at[i] || 0) + 1; if (el.dataset.n !== String(at[i])) el.dataset.n = at[i]; }
    else if (/^(li|todo)$/.test(el.dataset.k) && i) at.length = Math.min(at.length, i); else at.length = 0;
  }
}
// As words for another program: no marks, just what one sees.
function plainOf(els) {
  return els.map((el) => {
    const k = el.dataset.k, pad = '  '.repeat(+el.dataset.i || 0);
    if (k === 'fig') return '';
    if (k === 'hr') return '—';
    if (k === 'code') return codeText(el);
    const t = el.textContent.replace(/\u200b/g, '');
    return pad + ({ li: '• ', num: `${el.dataset.n}. `, todo: el.dataset.on != null ? '☑ ' : '☐ ' }[k] || '') + t;
  }).join('\n');
}
const fromPlain = (t) => t.replace(/^(\s*)• /gm, '$1- ').replace(/^(\s*)☐ /gm, '$1- [ ] ').replace(/^(\s*)☑ /gm, '$1- [x] ');
