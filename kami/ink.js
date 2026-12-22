// Drawings: one canvas per drawing, strokes in units of a sheet 1000 wide (kami_ink.py keeps them).
// A finger draws once the drawing is open, two fingers scroll; a pen draws at once, anywhere on the paper.
'use strict';
const SHEET = 1000, ROOM = 160;               // ROOM: how much paper is added under the last stroke
const PENS = { ink: 3, grey: 3, red: 3, mark: 26 };
const pen = { c: 'ink', fat: false, rub: false };
let penSeen = 0;                              // when the pen last touched: a hand resting beside it is not a finger

class Ink {
  constructor(fig, id, data, on) {
    this.fig = fig; this.id = id; this.data = data; this.on = on; this.cur = null; this.fingers = null;
    fig.innerHTML = '<div class="sheet"><canvas></canvas></div><div class="pens">' +
      '<button class="sw" data-pen="ink">Ink</button><button class="sw" data-pen="grey">Pencil</button>' +
      '<button class="sw" data-pen="red">Red</button><button class="sw" data-pen="mark">Marker</button>' +
      '<button data-fat>Thick</button><button data-rub>Rub out</button><span class="grow"></span>' +
      '<button data-undo>Undo</button><button data-read>Read</button><button data-big>Whole screen</button><button data-done class="first">Done</button></div>' +
      '<div class="take words"><button data-copy>Copy</button><button data-remove>Remove</button></div>';
    this.cv = fig.querySelector('canvas'); this.cx = this.cv.getContext('2d');
    this.base = document.createElement('canvas');
    fig.querySelector('.pens').addEventListener('click', (e) => this.tool(e.target.closest('button')));
    this.listen();
    this.seen = new ResizeObserver(() => requestAnimationFrame(() => { const s = fig.querySelector('.sheet'); if (s.clientWidth !== this.w || (this.big && s.clientHeight !== this.tall)) this.fit(); }));
    this.seen.observe(fig.querySelector('.sheet'));
  }
  get live() { return this.fig.classList.contains('live'); }
  get big() { return this.fig.classList.contains('big'); }

  // --- drawing it ---
  fit() {
    const sheet = this.fig.querySelector('.sheet'), w = sheet.clientWidth;
    if (!w) return;
    this.w = w; this.tall = sheet.clientHeight; this.k = w / SHEET;
    this.h = this.big ? Math.max(this.data.h, sheet.clientHeight / this.k - 1) : this.data.h;
    const r = Math.min(3, (window.devicePixelRatio || 1) * 1.12);
    this.cv.style.height = Math.round(this.h * this.k) + 'px';
    for (const c of [this.cv, this.base]) { c.width = Math.round(w * r); c.height = Math.min(16000, Math.round(this.h * this.k * r)); }
    this.r = this.cv.width / SHEET;
    this.redraw();
  }
  tone(c) {
    const s = getComputedStyle(document.body);
    return c === 'grey' ? '#8a8a8a' : s.getPropertyValue(c === 'ink' ? '--fg' : '--accent').trim();
  }
  stroke(cx, s) {
    const p = s.p;
    cx.lineCap = cx.lineJoin = 'round';
    cx.strokeStyle = this.tone(s.c);
    cx.globalAlpha = s.c === 'mark' ? .18 : 1;
    const at = (i) => s.w * (s.c === 'mark' ? 1 : .55 + .9 * p[i][2]);
    if (s.c === 'mark' || p.length < 3) {
      cx.lineWidth = at(0); cx.beginPath(); cx.moveTo(p[0][0], p[0][1]);
      for (let i = 1; i < p.length; i++) cx.lineTo(p[i][0], p[i][1]);
      if (p.length === 1) cx.lineTo(p[0][0] + .1, p[0][1]);
      cx.stroke();
    } else {
      let x = p[0][0], y = p[0][1];
      for (let i = 1; i < p.length; i++) {      // curves that meet halfway between the points
        const last = i === p.length - 1, mx = last ? p[i][0] : (p[i][0] + p[i + 1][0]) / 2, my = last ? p[i][1] : (p[i][1] + p[i + 1][1]) / 2;
        cx.lineWidth = at(i); cx.beginPath(); cx.moveTo(x, y); cx.quadraticCurveTo(p[i][0], p[i][1], mx, my); cx.stroke();
        x = mx; y = my;
      }
    }
    cx.globalAlpha = 1;
  }
  redraw() {
    const b = this.base.getContext('2d');
    b.setTransform(1, 0, 0, 1, 0, 0); b.clearRect(0, 0, this.base.width, this.base.height); b.setTransform(this.r, 0, 0, this.r, 0, 0);
    for (const s of this.data.strokes) this.stroke(b, s);
    this.show();
  }
  show() {
    const c = this.cx;
    c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, this.cv.width, this.cv.height);
    if (this.base.width && this.base.height) c.drawImage(this.base, 0, 0);
    c.setTransform(this.r, 0, 0, this.r, 0, 0);
    if (this.cur && !this.cur.rub) this.stroke(c, this.cur);
  }
  soon() { if (!this.due) this.due = requestAnimationFrame(() => { this.due = 0; this.show(); }); }

  // --- a stroke ---
  point(e, press) {
    const r = this.cv.getBoundingClientRect(), round = (v) => Math.round(v * 10) / 10;
    return [round((e.clientX - r.left) / this.k), round((e.clientY - r.top) / this.k), press];
  }
  // Pressure where the pen tells it; otherwise a line made quickly is a little thinner, as with a real pen.
  press(e, x, y) {
    if (e.pointerType === 'pen' && e.pressure > 0 && e.pressure !== .5) return Math.round(e.pressure * 100) / 100;
    const last = this.cur && this.cur.p[this.cur.p.length - 1];
    if (!last) return .5;
    const far = Math.hypot(x - last[0], y - last[1]);
    return Math.round((last[2] * .8 + Math.max(.3, .62 - far / 160) * .2) * 100) / 100;
  }
  begin(e) {
    this.cur = { c: pen.c, w: PENS[pen.c] * (pen.fat ? 2.4 : 1), p: [], rub: pen.rub || (e.buttons & 32) > 0, was: this.data.strokes };
    this.add(e);
  }
  add(e) {
    if (!this.cur) return;
    const q = this.point(e, .5), p = this.cur.p, last = p[p.length - 1];
    if (last && Math.hypot(q[0] - last[0], q[1] - last[1]) < 1.2) return;
    q[2] = this.press(e, q[0], q[1]);
    p.push(q);
    if (this.cur.rub) this.rub(q); else this.soon();
  }
  end() {
    const s = this.cur; this.cur = null;
    if (!s) return;
    if (s.rub) { if (this.data.strokes !== s.was) this.on.change(this); return; }
    const low = Math.max(...s.p.map((p) => p[1]));
    const strokes = [...this.data.strokes, { c: s.c, w: s.w, p: s.p }];
    const h = Math.max(this.data.h, Math.round(low + (low > this.data.h - 60 ? ROOM : 0)));
    const grew = h !== this.data.h;
    this.data = { ...this.data, h, strokes };
    if (grew) this.fit(); else { const b = this.base.getContext('2d'); this.stroke(b, s); this.show(); }
    this.on.change(this);
  }
  drop() { if (this.cur && this.cur.rub && this.data.strokes !== this.cur.was) this.data = { ...this.data, strokes: this.cur.was }; this.cur = null; this.redraw(); }
  rub([x, y]) {
    const near = (s) => s.p.some((p, i) => {
      const a = s.p[Math.max(0, i - 1)], dx = p[0] - a[0], dy = p[1] - a[1], l = dx * dx + dy * dy;
      const t = l ? Math.max(0, Math.min(1, ((x - a[0]) * dx + (y - a[1]) * dy) / l)) : 0;
      return Math.hypot(x - a[0] - t * dx, y - a[1] - t * dy) < 11 + s.w / 2;
    });
    const left = this.data.strokes.filter((s) => !near(s));
    if (left.length !== this.data.strokes.length) { this.data = { ...this.data, strokes: left }; this.redraw(); }
  }

  // --- fingers, pen, mouse ---
  listen() {
    const c = this.cv, touch = 'ontouchstart' in window;
    // Fingers. (Pointer events for touch are left alone where touch events exist, so nothing is drawn twice.)
    c.addEventListener('touchstart', (e) => {
      if (!this.live) return;
      e.preventDefault();
      if (Date.now() - penSeen < 1000 || (this.cur && this.cur.byPen)) return;
      if (e.targetTouches.length === 1) this.begin(e.targetTouches[0]);
      else { this.drop(); this.fingers = this.middle(e); }
    }, { passive: false });
    c.addEventListener('touchmove', (e) => {
      if (!this.live) return;
      e.preventDefault();
      if (this.fingers && e.targetTouches.length > 1) {
        const m = this.middle(e), box = this.big ? this.fig.querySelector('.sheet') : document.getElementById('scroll');
        box.scrollTop -= m - this.fingers; this.fingers = m;
      } else if (!this.fingers && this.cur && !this.cur.byPen) this.add(e.targetTouches[0]);
    }, { passive: false });
    const up = (e) => {
      if (!this.live) return;
      e.preventDefault();
      if (this.cur && !this.cur.byPen) this.end();
      if (!e.targetTouches.length) this.fingers = null;
    };
    c.addEventListener('touchend', up); c.addEventListener('touchcancel', up);
    c.addEventListener('pointerdown', (e) => {
      if (e.pointerType === 'touch' && touch) return;
      if (e.button > 0 && e.button !== 5) return;
      if (!this.live) { if (e.pointerType !== 'pen') return; this.on.wake(this); }
      e.preventDefault(); e.stopPropagation();
      this.follow(e);
    });
    c.addEventListener('mousedown', (e) => e.preventDefault());
    c.addEventListener('click', () => { if (!this.live) this.on.wake(this); });
  }
  middle(e) { return (e.targetTouches[0].clientY + e.targetTouches[1].clientY) / 2; }
  follow(e) {                                  // a pen or the mouse, until it is lifted
    const id = e.pointerId, isPen = e.pointerType === 'pen';
    if (isPen) penSeen = Date.now();
    this.begin(e); this.cur.byPen = true;
    const move = (m) => {
      if (m.pointerId !== id) return;
      if (isPen) penSeen = Date.now();
      const all = m.getCoalescedEvents ? m.getCoalescedEvents() : [];
      for (const q of all.length ? all : [m]) this.add(q);
    };
    const stop = (m) => {
      if (m.pointerId !== id) return;
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); window.removeEventListener('pointercancel', stop);
      document.body.classList.remove('inking');
      this.end();
    };
    document.body.classList.add('inking');
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', stop); window.addEventListener('pointercancel', stop);
  }

  // --- the row of pens ---
  tool(b) {
    if (!b) return;
    if (b.dataset.pen) { pen.c = b.dataset.pen; pen.rub = false; }
    else if ('fat' in b.dataset) pen.fat = !pen.fat;
    else if ('rub' in b.dataset) pen.rub = !pen.rub;
    else if ('undo' in b.dataset) this.on.undo();
    else if ('read' in b.dataset) this.on.read(this);
    else if ('big' in b.dataset) this.size(!this.big);
    else if ('done' in b.dataset) this.on.done(this);
    this.marks();
  }
  marks() {
    for (const b of this.fig.querySelectorAll('.pens button')) {
      b.classList.toggle('on', b.dataset.pen ? !pen.rub && b.dataset.pen === pen.c : 'fat' in b.dataset ? pen.fat : 'rub' in b.dataset ? pen.rub : 'big' in b.dataset ? this.big : false);
    }
  }
  size(big) { this.fig.classList.toggle('big', big); this.fit(); this.marks(); }
  open() { this.fig.classList.add('live'); this.marks(); this.fit(); }
  close() {                                    // the paper ends a little under the last stroke
    this.fig.classList.remove('live', 'big');
    const low = this.data.strokes.reduce((m, s) => s.p.reduce((n, p) => Math.max(n, p[1] + s.w), m), 0);
    const h = Math.max(80, Math.round(low + 24));
    const cut = this.data.strokes.length > 0 && h !== this.data.h;
    if (cut) this.data = { ...this.data, h };
    this.fit();
    return cut;
  }
  gone() { this.seen.disconnect(); }
}
