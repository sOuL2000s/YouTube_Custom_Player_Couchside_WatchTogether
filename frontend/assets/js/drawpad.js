// The drawing sheet of the party games (Draw and Guess, Sketch Phone). A drawing is a list of strokes {c, s, p} and
// fills {f, c} on an 800 x 600 sheet; every browser paints the same list at the same resolution, so everybody sees the same.
import { h, icon } from './util.js';
import { svg } from './gameart.js';

export const W = 800, H = 600;
const K = 2;                                            // painted at twice the size, so it stays sharp on big screens
export const INKS = ['#1d1b22', '#ffffff', '#8a8a94', '#7a4a2b', '#e5383b', '#ff7a1a', '#ffc400', '#8fd14f', '#1f9d55', '#19b5c9', '#2f6fed', '#1c3a8a', '#8b3fd1', '#ff5fa2', '#f5c9a6', '#a9d8f5'];
const SIZES = [3, 8, 16, 32];

function segment(ctx, st, from) {
  const p = st.p;
  ctx.strokeStyle = ctx.fillStyle = st.c;
  ctx.lineWidth = st.s; ctx.lineCap = ctx.lineJoin = 'round';
  if (from === 0) { ctx.beginPath(); ctx.arc(p[0], p[1], st.s / 2, 0, Math.PI * 2); ctx.fill(); }
  // piece by piece, never as one path: the soft edges must come out the same however the points were bundled on the way here
  for (let k = Math.max(2, from); k < p.length; k += 2) { ctx.beginPath(); ctx.moveTo(p[k - 2], p[k - 1]); ctx.lineTo(p[k], p[k + 1]); ctx.stroke(); }
}

/** Bucket: colour the area around a point, up to the lines that close it off. */
function flood(ctx, st) {
  const w = W * K, hh = H * K;
  const x0 = Math.min(w - 1, Math.max(0, Math.round(st.f[0] * K))), y0 = Math.min(hh - 1, Math.max(0, Math.round(st.f[1] * K)));
  const img = ctx.getImageData(0, 0, w, hh);
  const px = new Uint32Array(img.data.buffer), d = img.data;
  const at = (y0 * w + x0) * 4;
  const r = d[at], g = d[at + 1], b = d[at + 2];
  const n = parseInt(st.c.slice(1), 16);
  const ink = (255 << 24) | ((n & 255) << 16) | (((n >> 8) & 255) << 8) | (n >> 16);
  const like = (i) => Math.abs(d[i * 4] - r) + Math.abs(d[i * 4 + 1] - g) + Math.abs(d[i * 4 + 2] - b) < 96;
  const seen = new Uint8Array(w * hh);
  const stack = [y0 * w + x0];
  while (stack.length) {
    let i = stack.pop();
    if (seen[i]) continue;
    const y = (i / w) | 0;
    let l = i, e = i;
    while (l > y * w && !seen[l - 1] && like(l - 1)) l--;
    while (e < y * w + w - 1 && !seen[e + 1] && like(e + 1)) e++;
    for (i = l; i <= e; i++) seen[i] = 1;
    for (const row of [-w, w]) {
      if ((row < 0 && y === 0) || (row > 0 && y === hh - 1)) continue;
      let open = false;
      for (i = l + row; i <= e + row; i++) {
        const ok = !seen[i] && like(i);
        if (ok && !open) stack.push(i);
        open = ok;
      }
    }
  }
  for (let i = 0; i < seen.length; i++) {                                   // one pixel further, so no pale rim stays along the lines
    if (seen[i] || (i % w && seen[i - 1]) || ((i + 1) % w && seen[i + 1]) || (i >= w && seen[i - w]) || (i < seen.length - w && seen[i + w])) px[i] = ink;
  }
  ctx.putImageData(img, 0, 0);
}

function sheet() {
  const canvas = h('canvas', { class: 'sg-canvas', width: W * K, height: H * K });
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const wipe = () => { ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, W * K, H * K); ctx.setTransform(K, 0, 0, K, 0, 0); };
  wipe();
  return { canvas, ctx, wipe, one: (st) => (st.f ? flood(ctx, st) : segment(ctx, st, 0)) };
}

/** A finished drawing, to look at. */
export function picture(ink, label = 'Drawing') {
  const s = sheet();
  (ink || []).forEach(s.one);
  s.canvas.setAttribute('role', 'img');
  s.canvas.setAttribute('aria-label', label);
  return s.canvas;
}

/**
 * A sheet to draw on. `onOp` hears every small step ({o: new|add|fill|undo|clear, ...}); apply() plays the steps of somebody else.
 */
export function createPad({ onOp = () => {} } = {}) {
  const s = sheet();
  let ink = [], editable = false, tool = 'pen', color = INKS[0], size = SIZES[1], active = null;
  const redraw = () => { s.wipe(); ink.forEach(s.one); };
  const apply = (op) => {
    if (op.o === 'new') { ink.push({ c: op.c, s: op.s, p: [...op.p] }); segment(s.ctx, ink[ink.length - 1], 0); }
    else if (op.o === 'add') { const st = ink[ink.length - 1]; if (st?.p) { const n = st.p.length; st.p.push(...op.p); segment(s.ctx, st, n); } }
    else if (op.o === 'fill') { ink.push({ f: op.p, c: op.c }); flood(s.ctx, ink[ink.length - 1]); }
    else if (op.o === 'undo') { ink.pop(); redraw(); }
    else if (op.o === 'clear') { ink = []; s.wipe(); }
  };
  const mine = (op) => { apply(op); onOp(op); };
  const spot = (e) => {
    const r = s.canvas.getBoundingClientRect();
    return [Math.round(((e.clientX - r.left) / r.width) * W), Math.round(((e.clientY - r.top) / r.height) * H)].map((v) => Math.max(-100, Math.min(900, v)));
  };
  const c = s.canvas;
  c.addEventListener('pointerdown', (e) => {
    if (!editable || active != null || e.button > 0) return;
    e.preventDefault();
    const p = spot(e);
    if (tool === 'fill') { mine({ o: 'fill', p, c: color }); return; }
    active = e.pointerId;
    try { c.setPointerCapture(active); } catch { /* the pointer is already gone */ }
    mine({ o: 'new', p, c: tool === 'eraser' ? '#ffffff' : color, s: tool === 'eraser' ? Math.min(80, size * 2) : size });
  });
  c.addEventListener('pointermove', (e) => {
    if (e.pointerId !== active) return;
    const st = ink[ink.length - 1];
    if (!st?.p) return;
    const p = [];
    let [lx, ly] = st.p.slice(-2);
    for (const ev of (e.getCoalescedEvents?.().length ? e.getCoalescedEvents() : [e])) {
      const [x, y] = spot(ev);
      if (Math.hypot(x - lx, y - ly) >= 2) { p.push(x, y); lx = x; ly = y; }
    }
    if (p.length) mine({ o: 'add', p });
  });
  const stop = (e) => { if (e.pointerId === active) active = null; };
  for (const t of ['pointerup', 'pointercancel', 'lostpointercapture']) c.addEventListener(t, stop);

  const tools = h('div', { class: 'sg-tools', role: 'toolbar', 'aria-label': 'Drawing tools' });
  const bucket = () => svg('svg', { viewBox: '0 0 24 24', width: 20, height: 20, fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' },
    svg('path', { d: 'm11 3 9 9-8 8a2 2 0 0 1-3 0l-6-6a2 2 0 0 1 0-3zM4 12h15M8 6 5 3' }), svg('path', { d: 'M21 15s2 2.5 2 4a2 2 0 0 1-4 0c0-1.5 2-4 2-4z', fill: 'currentColor', stroke: 'none' }));
  const paintTools = () => {
    const btn = (on, label, body, fn, cls = '') => h('button', { type: 'button', class: `sg-tool ${cls}${on ? ' on' : ''}`, 'aria-pressed': on == null ? null : String(!!on), 'aria-label': label, title: label, onClick: fn }, body);
    const pick = (t) => () => { tool = t; paintTools(); };
    tools.replaceChildren(
      h('div', { class: 'sg-toolrow' },
        btn(tool === 'pen', 'Pen', icon('pencil', 20), pick('pen')), btn(tool === 'fill', 'Fill an area', bucket(), pick('fill')), btn(tool === 'eraser', 'Eraser', icon('eraser', 20), pick('eraser')),
        h('span', { class: 'sg-gap' }), ...SIZES.map((v) => btn(size === v, `Line width ${v}`, h('i', { style: `width:${4 + v * 0.55}px;height:${4 + v * 0.55}px` }), () => { size = v; if (tool === 'fill') tool = 'pen'; paintTools(); }, 'dot')),
        h('span', { class: 'sg-gap' }), btn(null, 'Undo', icon('undo', 20), () => ink.length && mine({ o: 'undo' })), btn(null, 'Clear the sheet', icon('trash', 20), () => ink.length && mine({ o: 'clear' }))),
      h('div', { class: 'sg-inks', role: 'group', 'aria-label': 'Colours' }, ...INKS.map((x) => h('button', { type: 'button', class: x === color && tool !== 'eraser' ? 'on' : '', style: `background:${x}`, 'aria-label': `Colour ${x}`, onClick: () => { color = x; if (tool === 'eraser') tool = 'pen'; paintTools(); } }))));
  };
  paintTools();
  return {
    canvas: c, tools, apply,
    get ink() { return ink; },
    set(list) { ink = (list || []).map((x) => (x.p ? { ...x, p: [...x.p] } : x)); active = null; redraw(); },
    edit(on) { editable = on; if (!on) active = null; c.classList.toggle('edit', on); },
    undo() { if (editable && ink.length) mine({ o: 'undo' }); },
  };
}
