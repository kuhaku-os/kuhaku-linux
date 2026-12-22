// Drawing for Claude: a sheet over the home screen, drawn on with a finger, a pen or the mouse (kami/ink.js, as in Kami).
// Add keeps it as a picture in ~/Pictures/ForClaude and names it in the line. Close keeps the sheet as it is for next time.
// Classic scripts sharing one page, loaded in order by index.html: core … pictures, kami/ink.js, draw.
const sketch = { ink: null, past: [], at: 0, path: '', adding: false };
const PAPER = { ink: '#111111', grey: '#8a8a8a', red: '#e0301e', mark: '#e0301e' };   // the picture is always on white, day or night
const newSheet = () => ({ w: SHEET, h: 320, strokes: [] });
const drawingOpen = () => !$('drawing').hidden;

function sheetIs(data) { sketch.ink.data = data; sketch.ink.fit(); sheetWords(); }
function sheetWords() {
  const box = $('drawing'), drawn = sketch.ink.data.strokes.length > 0;
  box.querySelector('[data-undo]').disabled = !sketch.at;
  box.querySelector('[data-clear]').disabled = !drawn;
  box.querySelector('[data-done]').disabled = !drawn;
}
function sheetStep(by) {
  const to = sketch.at + by;
  if (sketch.ink.cur || to < 0 || to >= sketch.past.length) return;
  sketch.at = to; sheetIs(sketch.past[to]);
}
function sheetKeep() { sketch.past = [...sketch.past.slice(0, sketch.at + 1), sketch.ink.data]; sketch.at++; sheetWords(); }

function makeSheet() {
  const box = $('drawing');
  sketch.ink = new Ink(box, 'home', newSheet(), {
    change: sheetKeep, wake: () => {}, read: () => {}, undo: () => sheetStep(-1), done: addDrawing,
  });
  // Kami's row of pens, with the words a question needs.
  box.querySelectorAll('[data-read], [data-big], .take').forEach((b) => b.remove());
  const word = (name, text, act) => { const b = document.createElement('button'); b.dataset[name] = ''; b.textContent = text; b.onclick = act; return b; };
  const done = box.querySelector('[data-done]');
  done.textContent = 'Add';
  done.before(word('clear', 'Clear', () => { sheetIs(newSheet()); sheetKeep(); }), word('close', 'Close', closeDrawing));
  sketch.past = [sketch.ink.data];
}
function openDrawing() {
  if (drawingOpen()) return;
  if (panel) closePanel();
  closeMenu();
  document.body.classList.add('picking');
  $('drawing').hidden = false;
  if (!sketch.ink) makeSheet();
  // One already added and still in the line goes on; one that was sent makes room for a new sheet.
  if (sketch.path && !ask.value.includes(sketch.path)) {
    sketch.path = ''; sketch.past = [newSheet()]; sketch.at = 0; sketch.ink.data = sketch.past[0];
  }
  $('drawing').classList.add('big');
  sketch.ink.open(); sheetWords();
  ask.blur();
  native({ type: 'drawing', action: 'open' });   // the pen draws here now, instead of writing type
}
function closeDrawing() {
  if (!drawingOpen()) return;
  if (sketch.ink.cur) sketch.ink.drop();
  $('drawing').hidden = true;
  document.body.classList.remove('picking');
  native({ type: 'drawing', action: 'close' });
  focusInput();
}
// Only the part that was drawn on, with a little paper around it, large enough to read handwriting.
function sheetPicture() {
  const k = sketch.ink, all = k.data.strokes;
  let l = Infinity, t = Infinity, r = -Infinity, b = -Infinity;
  for (const s of all) for (const [x, y] of s.p) { l = Math.min(l, x - s.w); t = Math.min(t, y - s.w); r = Math.max(r, x + s.w); b = Math.max(b, y + s.w); }
  l -= 30; t -= 30; r += 30; b += 30;
  const scale = Math.min(1.6, 2000 / (r - l), 2000 / (b - t));
  const cv = document.createElement('canvas'), cx = cv.getContext('2d');
  cv.width = Math.ceil((r - l) * scale); cv.height = Math.ceil((b - t) * scale);
  cx.fillStyle = '#ffffff'; cx.fillRect(0, 0, cv.width, cv.height);
  cx.setTransform(scale, 0, 0, scale, -l * scale, -t * scale);
  k.tone = (c) => PAPER[c];
  try { for (const s of all) k.stroke(cx, s); } finally { delete k.tone; }
  return cv.toDataURL('image/png');
}
function addDrawing() {
  if (sketch.adding || sketch.ink.cur || !sketch.ink.data.strokes.length) return;
  sketch.adding = true;
  native({ type: 'drawing', action: 'add', png: sheetPicture() });
}
window.drawingAdded = ({ file, error }) => {
  sketch.adding = false;
  closeDrawing();   // a sheet that could not be kept is still there when it is opened again
  if (error) return picturesAdded({ error });
  const was = sketch.path; sketch.path = file;
  if (was && ask.value.includes(was)) { setAsk(ask.value.replace(was, () => file)); focusInput(); } else picturesAdded({ files: [file], pictures: true });
};

$('draw').addEventListener('click', (e) => { e.preventDefault(); openDrawing(); });
// While the sheet is open the keys are its own; nothing behind it hears them.
window.addEventListener('keydown', (e) => {
  const cmd = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
  if (!drawingOpen()) {
    if (cmd && !e.altKey && !e.shiftKey && k === 'd' && phase !== 'working' && !page && $('picks').hidden) { e.preventDefault(); e.stopImmediatePropagation(); openDrawing(); }
    return;
  }
  e.stopImmediatePropagation();
  if (k === 'escape') closeDrawing();
  else if (k === 'enter') addDrawing();
  else if (cmd && k === 'z') sheetStep(e.shiftKey ? 1 : -1);
  else if (cmd && k === 'y') sheetStep(1);
  else return;
  e.preventDefault();
}, true);
