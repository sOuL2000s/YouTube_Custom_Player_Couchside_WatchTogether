// Screens for the games with three or more seats: Ludo, Snakes and Ladders and Business (see backend/party.py).
// As everywhere in Couchside's games, the server is the referee and rolls the dice: this file only draws what it says
// and sends the one action you picked.
import { h, icon } from './util.js';
import { sendGame, memberName } from './room.js';
import { toast } from './toast.js';
import { botControls, botRemove } from './botcontrols.js';
import { svg, die, symbol, picture, play, confetti } from './gameart.js';

const LUDO_COLORS = ['#e5484d', '#2f9e5b', '#f2ab1d', '#2f7fdb'];
const BIZ_COLORS = ['#f08c1a', '#0f9d8f', '#9142b8', '#7d8f1e', '#f0525f', '#56708a'];         // Saffron, Teal, Plum, Olive, Coral, Slate
const colorsOf = (g) => (g.kind === 'business' ? BIZ_COLORS : LUDO_COLORS);
const act = (move) => sendGame('move', { move }).then((r) => { if (r && r.ok === false && r.message) toast(r.message); return r; });
const ui = { selSq: null, trade: null };                 // Business: the square looked at, the trade being put together

/** Esc: put away the card or the trade form first. True when there was something to put away. */
export function escapeParty() {
  if (ui.selSq == null && !ui.trade) return false;
  ui.selSq = null; ui.trade = null;
  return true;
}
export function resetParty() { ui.selSq = null; ui.trade = null; }

const rollButton = (label = 'Roll the dice') => h('button', { type: 'button', class: 'btn btn-primary btn-lg gm-go', 'data-go': '1', onClick: (e) => {
  const b = e.currentTarget;
  b.disabled = true;                                       // one tap, one roll; the next drawing brings a fresh button
  act({ a: 'roll' }).then((r) => { if (!r || r.ok === false) b.disabled = false; });
} }, label);

// -------------------------------------------------------------------- Ludo --
const TRACK = [];
{
  const p = (r, c) => TRACK.push([r, c]);
  for (let c = 1; c <= 5; c++) p(6, c);
  for (let r = 5; r >= 0; r--) p(r, 6);
  p(0, 7); p(0, 8);
  for (let r = 1; r <= 5; r++) p(r, 8);
  for (let c = 9; c <= 14; c++) p(6, c);
  p(7, 14); p(8, 14);
  for (let c = 13; c >= 9; c--) p(8, c);
  for (let r = 9; r <= 14; r++) p(r, 8);
  p(14, 7); p(14, 6);
  for (let r = 13; r >= 9; r--) p(r, 6);
  for (let c = 5; c >= 0; c--) p(8, c);
  p(7, 0); p(6, 0);
}
const LUDO_SAFE = new Set([0, 13, 26, 39, 8, 21, 34, 47]);
const BASE_ORIGIN = [[0, 0], [0, 9], [9, 9], [9, 0]];                              // top-left of each 6x6 base: seat -> [row, col]
const BASE_SPOTS = [[1.8, 1.8], [1.8, 4.2], [4.2, 1.8], [4.2, 4.2]];
function homeCell(seat, p) {                                                      // p 51..55
  const k = p - 50;
  return [[7, k], [k, 7], [7, 14 - k], [14 - k, 7]][seat];
}
function ludoXY(seat, p, i) {
  if (p === -1) { const [r0, c0] = BASE_ORIGIN[seat]; const [dr, dc] = BASE_SPOTS[i]; return [c0 + dc, r0 + dr]; }
  if (p === 56) return [7.5 + [-0.7, 0, 0.7, 0][seat], 7.5 + [0, -0.7, 0, 0.7][seat]];
  const [r, c] = p <= 50 ? TRACK[(13 * seat + p) % 52] : homeCell(seat, p);
  return [c + 0.5, r + 0.5];
}


function ludoBoard(g, me, { ch, after }) {
  const st = g.state;
  const COLORS = LUDO_COLORS;
  const root = svg('svg', { viewBox: '-0.25 -0.25 15.5 15.5', class: 'pg-ludo', role: 'group', 'aria-label': 'Ludo board' });
  root.append(svg('rect', { x: -0.25, y: -0.25, width: 15.5, height: 15.5, rx: 0.7, fill: '#fffdf8' }));
  for (let s = 0; s < 4; s++) {
    const [r0, c0] = BASE_ORIGIN[s];
    const on = g.active.includes(s);
    const yard = svg('g', { opacity: on ? 1 : 0.35 }, svg('rect', { x: c0 + 0.08, y: r0 + 0.08, width: 5.84, height: 5.84, rx: 0.55, fill: COLORS[s] }),
      svg('rect', { x: c0 + 0.95, y: r0 + 0.95, width: 4.1, height: 4.1, rx: 0.9, fill: '#fffdf8' }),
      BASE_SPOTS.map(([dr, dc]) => svg('circle', { cx: c0 + dc, cy: r0 + dr, r: 0.66, fill: COLORS[s], opacity: 0.22 })));
    if (g.status === 'playing' && g.turn === s) yard.append(svg('rect', { x: c0 + 0.95, y: r0 + 0.95, width: 4.1, height: 4.1, rx: 0.9, class: 'pg-yard', stroke: COLORS[s] }));
    root.append(yard);
  }
  const square = (r, c, fill) => svg('rect', { x: c + 0.04, y: r + 0.04, width: 0.92, height: 0.92, rx: 0.14, fill });
  TRACK.forEach(([r, c], i) => {
    const startOf = [0, 13, 26, 39].indexOf(i);
    root.append(square(r, c, startOf >= 0 ? COLORS[startOf] : '#ece7dc'));
    if (LUDO_SAFE.has(i)) root.append(svg('path', { d: 'M0-.34.1-.11.34-.1.15.06.21.3 0 .16-.21.3-.15.06-.34-.1-.1-.11z', transform: `translate(${c + 0.5} ${r + 0.52})`, fill: startOf >= 0 ? '#fff' : '#a59c89' }));
  });
  for (let s = 0; s < 4; s++) for (let p = 51; p <= 55; p++) { const [r, c] = homeCell(s, p); root.append(square(r, c, COLORS[s])); }
  root.append(svg('polygon', { points: '6,6 9,6 7.5,7.5', fill: COLORS[1] }), svg('polygon', { points: '9,6 9,9 7.5,7.5', fill: COLORS[2] }),
    svg('polygon', { points: '9,9 6,9 7.5,7.5', fill: COLORS[3] }), svg('polygon', { points: '6,9 6,6 7.5,7.5', fill: COLORS[0] }),
    svg('path', { d: 'M6 6l3 3M9 6 6 9', stroke: '#fffdf8', 'stroke-width': 0.08 }));

  const myTurn = g.status === 'playing' && g.turn === me;
  const cells = new Map();                                          // tokens that share a square stand side by side
  for (const s of g.active) (st.tokens[String(s)] || []).forEach((p, i) => {
    const [x, y] = ludoXY(s, p, i);
    const key = `${x.toFixed(1)},${y.toFixed(1)}`;
    if (!cells.has(key)) cells.set(key, []);
    cells.get(key).push({ s, i, p, x, y });
  });
  const tokens = [];
  for (const list of cells.values()) list.forEach((t, k) => {
    const n = list.length;
    const [dx, dy] = n === 1 ? [0, 0] : n === 2 ? [[-0.2, 0], [0.2, 0]][k] : [[-0.2, -0.2], [0.2, -0.2], [-0.2, 0.2], [0.2, 0.2]][k % 4];
    const { s, i, p } = t;
    const can = myTurn && s === me && st.legal.includes(i);
    const x = t.x + dx, y = t.y + dy, size = n === 1 ? 1 : n === 2 ? 0.76 : 0.66;
    const body = svg('g', { class: 'pg-tokbody', transform: `scale(${size})` }, can ? svg('circle', { r: 0.62, class: 'pg-ring' }) : null,
      svg('circle', { cy: 0.07, r: 0.45, fill: 'rgba(0,0,0,.28)' }), svg('circle', { r: 0.43, fill: '#fffdf8' }), svg('circle', { r: 0.35, fill: COLORS[s] }), svg('circle', { r: 0.17, fill: '#fffdf8', opacity: 0.55 }));
    const mover = svg('g', {}, body);
    const tok = svg('g', { transform: `translate(${x} ${y})`, class: can ? 'pg-token can' : 'pg-token', role: can ? 'button' : null, tabindex: can ? 0 : null, 'data-k': can ? `t${i}` : null, 'aria-label': `${g.labels[s]} token ${i + 1}${can ? ', can move' : ''}` }, mover);
    if (can) {
      tok.prepend(svg('circle', { r: 0.85, fill: 'transparent' }));                    // a finger-sized target
      const go = () => act({ a: 'move', token: i });
      tok.addEventListener('click', go);
      tok.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    }
    tokens.push([can ? 1 : 0, tok]);
    const was = ch.prev?.tokens?.[String(s)]?.[i];
    if (was == null || was === p) return;
    const from = (q) => { const [a, b] = ludoXY(s, q, i); return { transform: `translate(${(a - x).toFixed(3)}px, ${(b - y).toFixed(3)}px)` }; };
    if (p > was) {                                                   // walk square by square
      const path = was === -1 ? [from(-1), { transform: 'none' }] : [...Array.from({ length: p - was }, (_, k2) => from(was + k2)), { transform: 'none' }];
      after.push(() => play(mover, path, { duration: Math.max(260, 110 * (path.length - 1)), elapsed: ch.elapsed, easing: 'linear' }));
    } else after.push(() => play(mover, [from(was), { transform: 'none' }], { duration: 380, delay: 450, elapsed: ch.elapsed, easing: 'ease-in' }));   // captured: back to base
  });
  tokens.sort((a, b) => a[0] - b[0]).forEach(([, t]) => root.append(t));               // the ones you can move lie on top
  return root;
}

/** The die, what just happened, and the button: the same strip for Ludo and Snakes and Ladders. */
function dicePanel(g, me, { ch }, hint) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const before = ch.prev;
  const rolled = !!st.last && ch.elapsed < 700 && !!before && st.log !== before.log && (/rolled|reached/.test(st.log));
  return h('div', { class: 'pg-panel' },
    h('div', { class: 'pg-now' }, die(st.last?.value, { color: st.last ? LUDO_COLORS[st.last.seat] : '#8b8b95', rolled }), h('div', { class: 'pg-said' }, turnLine(g, me), h('div', { class: 'muted small', 'aria-live': 'polite' }, hint || st.log))),
    g.status === 'playing' && me >= 0 ? h('div', { class: 'pg-act' }, myTurn && st.dice == null ? rollButton() : h('div', { class: 'gm-idle' }, myTurn ? 'Tap a glowing token' : 'Waiting for your turn')) : '');
}
const ludoPanel = (g, me, cx) => dicePanel(g, me, cx, g.status === 'playing' && g.turn === me && g.state.dice != null ? `You rolled ${g.state.dice}. Pick the token to move.` : null);

// ------------------------------------------------------- Snakes and Ladders --
const cellXY = (n) => {
  const r = Math.floor((n - 1) / 10);
  let c = (n - 1) % 10;
  if (r % 2) c = 9 - c;
  return [c * 10 + 5, (9 - r) * 10 + 5];
};


const SNAKE_INK = [['#2f8f57', '#8ddba8'], ['#b0418a', '#f0a8d6'], ['#3d6fc4', '#a9c8fb'], ['#c2572b', '#fbc09f']];
function snakesBoard(g, me, { ch, after }) {
  const st = g.state;
  const root = svg('svg', { viewBox: '0 0 100 100', class: 'pg-snakes', role: 'img', 'aria-label': 'Snakes and Ladders board' });
  for (let n = 1; n <= 100; n++) {
    const [x, y] = cellXY(n);
    const row = Math.floor((n - 1) / 10), col = (x - 5) / 10;
    root.append(svg('rect', { x: x - 5, y: y - 5, width: 10.05, height: 10.05, fill: n === 100 ? '#ffd76a' : (row + col) % 2 ? '#fff4dc' : '#fbdca8' }));
    root.append(svg('text', { x: x - 4.3, y: y - 1.9, 'font-size': 2.7, 'font-weight': 700, fill: '#8a6238' }, String(n)));
  }
  for (const [a, b] of Object.entries(st.ladders)) {
    const [x1, y1] = cellXY(+a); const [x2, y2] = cellXY(b);
    const len = Math.hypot(x2 - x1, y2 - y1), rungs = Math.max(2, Math.round(len / 4.2));
    const lad = svg('g', { transform: `translate(${x1} ${y1}) rotate(${Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI})`, class: 'pg-ladder' });
    for (let k = 1; k < rungs; k++) lad.append(svg('path', { d: `M${(len * k) / rungs}-1.5v3` }));
    lad.append(svg('path', { d: `M-1.2-1.5H${len + 1.2}M-1.2 1.5H${len + 1.2}`, class: 'rail' }));
    root.append(lad);
  }
  Object.entries(st.snakes).forEach(([a, b], idx) => {
    const [x1, y1] = cellXY(+a); const [x2, y2] = cellXY(b);
    const [ink, spots] = SNAKE_INK[idx % SNAKE_INK.length];
    const len = Math.hypot(x2 - x1, y2 - y1), waves = Math.max(2, Math.round(len / 13)), amp = Math.min(3.2, len / 9) * (idx % 2 ? 1 : -1);
    let d = 'M0 0';
    for (let k = 0; k < waves; k++) { const w = len / waves; d += `Q${w * (k + 0.5)} ${(k % 2 ? -2 : 2) * amp} ${w * (k + 1)} 0`; }
    const turnDeg = Math.atan2(y2 - y1, x2 - x1) * 180 / Math.PI;
    root.append(svg('g', { transform: `translate(${x1} ${y1}) rotate(${turnDeg})` },
      svg('path', { d, fill: 'none', stroke: 'rgba(60,35,10,.22)', 'stroke-width': 2.9, 'stroke-linecap': 'round', transform: 'translate(.3 .5)' }),
      svg('path', { d, fill: 'none', stroke: ink, 'stroke-width': 2.4, 'stroke-linecap': 'round' }),
      svg('path', { d, fill: 'none', stroke: spots, 'stroke-width': 0.8, 'stroke-linecap': 'round', 'stroke-dasharray': '.1 2.3' }),
      svg('path', { d: 'M-2.2 0h-1.5l-.8-.6m.8.6-.8.6', fill: 'none', stroke: '#d23b4a', 'stroke-width': 0.35, 'stroke-linecap': 'round' }),
      svg('ellipse', { rx: 2.4, ry: 1.9, fill: ink }), svg('circle', { cx: -0.8, cy: -0.85, r: 0.6, fill: '#fff' }), svg('circle', { cx: -0.8, cy: 0.85, r: 0.6, fill: '#fff' }), svg('circle', { cx: -1, cy: -0.85, r: 0.3, fill: '#111' }), svg('circle', { cx: -1, cy: 0.85, r: 0.3, fill: '#111' })));
  });
  const here = new Map();
  for (const s of g.active) { const n = st.pos[String(s)]; if (n) here.set(n, [...(here.get(n) || []), s]); }
  for (const [n, seats] of here) seats.forEach((s, k) => {
    const [cx, cy] = cellXY(n);
    const [dx, dy] = seats.length === 1 ? [0.6, 1] : [[-2, -1.2], [2, -1.2], [-2, 2.2], [2, 2.2]][k];
    const x = cx + dx, y = cy + dy, r = seats.length === 1 ? 3 : 2.1;
    const turn = g.status === 'playing' && g.turn === s;
    const mover = svg('g', {}, turn ? svg('circle', { r: r + 1, class: 'pg-ring thin' }) : null, svg('circle', { cy: 0.5, r: r + 0.1, fill: 'rgba(0,0,0,.35)' }), svg('circle', { r, fill: '#fffdf8' }), svg('circle', { r: r * 0.8, fill: LUDO_COLORS[s] }), svg('circle', { r: r * 0.36, fill: '#fffdf8', opacity: 0.55 }));
    root.append(svg('g', { transform: `translate(${x} ${y})`, class: 'pg-token' }, mover));
    const was = ch.prev?.pos?.[String(s)];
    if (was == null || was === n || st.last?.seat !== s) return;
    const land = Math.min(100, st.last.from + st.last.value);
    const pts = [];
    for (let q = Math.max(1, st.last.from); q <= land; q++) pts.push(cellXY(q));
    const px = ([a, b]) => ({ transform: `translate(${(a - x).toFixed(2)}px, ${(b - y).toFixed(2)}px)` });
    const walk = 110 * pts.length, slide = land === n ? 0 : 480, total = walk + slide;
    const frames = pts.map((q, i) => ({ ...px(q), offset: pts.length === 1 ? 0 : ((i / (pts.length - 1)) * walk) / total }));
    if (slide || pts.length === 1) frames.push({ transform: 'none', offset: 1 }); else frames[frames.length - 1] = { transform: 'none', offset: 1 };
    after.push(() => play(mover, frames, { duration: total, delay: 250, elapsed: ch.elapsed, easing: 'linear' }));
  });
  return root;
}
const snakesPanel = (g, me, cx) => dicePanel(g, me, cx);

// ---------------------------------------------------------------- Business --
const GROUP_COLORS = { brown: '#8d6e63', sky: '#4fc3f7', pink: '#f06292', orange: '#ff9800', red: '#e53935', yellow: '#fdd835', green: '#43a047', navy: '#3949ab' };
const sqCell = (i) => (i <= 10 ? [10, 10 - i] : i <= 19 ? [10 - (i - 10), 0] : i <= 30 ? [0, i - 20] : [i - 30, 10]);
const sideOf = (i) => (i % 10 === 0 ? 'corner' : i < 10 ? 'south' : i < 20 ? 'west' : i < 30 ? 'north' : 'east');
const CODES = { Bengaluru: 'BLR', Chandigarh: 'CHD' };                        // what a square says on a phone; tap it for the whole card
const shortName = (sq) => CODES[sq.name] || sq.name.slice(0, 3).toUpperCase();
const NSQ = 40;                                              // squares on the ring
const DEEP = 1.6;                                            // how deep the ring is, in square widths (games.css uses the same number)
const UNIT = 100 / (9 + 2 * DEEP);                           // one square width, in % of the board
const line = (k) => (k === 0 ? DEEP / 2 : k === 10 ? 9 + DEEP * 1.5 : DEEP + k - 0.5) * UNIT;
const sqXY = (i) => { const [r, c] = sqCell(i); return [line(c), line(r)]; };
const STACK = [[-0.26, -0.3], [0.26, -0.3], [-0.26, 0.3], [0.26, 0.3], [0, 0], [0, 0.55]];   // where up to six pieces stand on one square
const WALK_MS = 150;                                         // time per square while a piece walks

// Piece positions survive redraws, so a piece can walk from where it was to where the server says it is.
const biz = {
  game: null, shown: new Map(), goal: new Map(), walk: new Map(), els: new Map(), layer: null,
  cash: new Map(), delta: new Map(), owners: [], fresh: new Map(), diceKey: null, rolledAt: 0,
};

function resetBiz(gameId) {
  for (const t of biz.walk.values()) clearTimeout(t);
  Object.assign(biz, { game: gameId, shown: new Map(), goal: new Map(), walk: new Map(), cash: new Map(), delta: new Map(), owners: [], fresh: new Map(), diceKey: null, rolledAt: 0 });
}

/** Put every piece on the square it is showing right now, fanning out pieces that share a square. */
function layoutTokens() {
  const bySq = new Map();
  for (const s of biz.els.keys()) {
    const i = biz.shown.get(s);
    if (i == null) continue;
    if (!bySq.has(i)) bySq.set(i, []);
    bySq.get(i).push(s);
  }
  for (const [i, seats] of bySq) {
    const [x, y] = sqXY(i);
    seats.sort((a, b) => a - b).forEach((s, k) => {
      const [dx, dy] = seats.length === 1 ? [0, 0] : STACK[k % STACK.length];
      const el = biz.els.get(s);
      el.style.left = `${(x + dx * UNIT).toFixed(3)}%`;
      el.style.top = `${(y + dy * UNIT).toFixed(3)}%`;
    });
  }
}

/** Walk a piece forward one square at a time. Long jumps (jail, cards) just appear on the new square. */
function walkTo(s, target) {
  clearTimeout(biz.walk.get(s));
  const from = biz.shown.get(s);
  if (from === target) return;
  if ((target - from + NSQ) % NSQ > 12) {
    biz.shown.set(s, target);
    biz.walk.delete(s);
    return;
  }
  const tick = () => {
    const cur = biz.shown.get(s);
    if (cur == null || cur === target) { biz.walk.delete(s); return; }
    biz.shown.set(s, (cur + 1) % NSQ);
    layoutTokens();
    biz.walk.set(s, setTimeout(tick, WALK_MS));
  };
  biz.walk.set(s, setTimeout(tick, WALK_MS));
}

/** The card of one square, shown in the middle of the board. */
function deed(g, me, i, buying) {
  const st = g.state;
  const sq = st.board[i];
  const o = st.owner[i];
  const myTurn = g.status === 'playing' && g.turn === me;
  const color = sq.group ? GROUP_COLORS[sq.group] : '#4a5a63';
  const card = h('div', { class: `pg-info${buying ? ' buying' : ''}` },
    h('div', { class: `pg-deed${sq.group === 'yellow' || sq.group === 'sky' ? ' dark' : ''}`, style: `background:${color}` }, sq.type === 'prop' ? '' : symbol(sq.type), h('strong', null, sq.name),
      buying ? '' : h('button', { type: 'button', class: 'pg-x', 'aria-label': 'Close card', onClick: () => { ui.selSq = null; g.__repaint?.(); } }, icon('x', 16))));
  const body = h('div', { class: 'pg-deedbody' });
  if (sq.price) body.append(h('div', { class: 'pg-facts' }, h('span', null, `₹${sq.price}`), h('span', null, o != null ? [h('i', { class: 'pg-dot', style: `background:${BIZ_COLORS[o]}` }), `${g.labels[o]}${st.mort[i] ? ', mortgaged' : ''}`] : 'For sale')));
  if (sq.rent) {
    body.append(h('ol', { class: 'pg-rents', 'aria-label': 'Rent' }, ...sq.rent.map((r, k) => h('li', { class: o != null && st.houses[i] === k ? 'now' : '' }, h('span', null, k === 0 ? 'Rent' : k === 5 ? 'Hotel' : `${k} house${k > 1 ? 's' : ''}`), h('b', null, `₹${r}`)))),
      h('div', { class: 'pg-fine' }, `House ₹${sq.house}, mortgage ₹${sq.price / 2}`));
  } else {
    body.append(h('p', null, { station: 'Rent ₹25, 50, 100 or 200 for one to four stations owned.', utility: 'Rent is 4 times the dice, or 10 times when one player owns both.', luck: 'Draw a card: money, a trip, or jail.', tax: `Pay ₹${sq.amount} to the bank.`,
      go: 'Collect ₹200 each time you pass.', jail: 'Just visiting, unless you were sent here. Roll doubles or pay ₹50 to leave.', free: 'Nothing happens. Take a breath.', gojail: 'Go straight to jail.' }[sq.type] || ''));
  }
  if (myTurn && o === me && ['roll', 'end', 'debt'].includes(st.phase)) {
    const b = (label, a) => h('button', { type: 'button', class: 'btn', onClick: () => act({ a, sq: i }) }, label);
    body.append(h('div', { class: 'pg-deedacts' }, sq.group ? [b('Build', 'build'), st.houses[i] ? b('Sell house', 'sell') : ''] : '', st.mort[i] ? b('Unmortgage', 'unmortgage') : b('Mortgage', 'mortgage')));
  }
  card.append(body);
  return card;
}

function businessBoard(g, me) {
  const st = g.state;
  const COLORS = BIZ_COLORS;
  if (biz.game !== g.id) resetBiz(g.id);
  const now = Date.now();

  // a square that got an owner since the last drawing pops once
  if (biz.owners.length) st.owner.forEach((o, i) => { if (o != null && biz.owners[i] == null) biz.fresh.set(i, now + 1400); });
  biz.owners = st.owner.slice();

  const grid = h('div', { class: 'pg-biz', role: 'group', 'aria-label': 'Business board' });
  st.board.forEach((sq, i) => {
    const [r, c] = sqCell(i);
    const owner = st.owner[i];
    const sel = ui.selSq === i;
    const fresh = (biz.fresh.get(i) || 0) > now;
    const houses = st.houses[i];
    grid.append(h('button', { type: 'button', 'data-k': `q${i}`, class: `pg-sq t-${sq.type} ${sideOf(i)}${sel ? ' sel' : ''}${st.mort[i] ? ' mort' : ''}${fresh ? ' fresh' : ''}${owner != null ? ' owned' : ''}`, style: `grid-row:${r + 1};grid-column:${c + 1};${owner != null ? `--own:${COLORS[owner]}` : ''}`, title: sq.name, 'aria-label': `${sq.name}${sq.price ? `, ${sq.price}` : ''}${owner != null ? `, owned by ${g.labels[owner]}` : ''}${houses ? `, ${houses === 5 ? 'hotel' : `${houses} houses`}` : ''}`, onClick: () => { ui.selSq = sel ? null : i; g.__repaint?.(); } },
      sq.group ? h('i', { class: 'pg-band', style: `background:${GROUP_COLORS[sq.group]}` }, houses ? h('span', { class: 'pg-houses' }, ...(houses === 5 ? [h('b', { class: 'hotel' })] : Array.from({ length: houses }, () => h('b')))) : '') : '',
      h('span', { class: 'pg-face' },
        sq.type !== 'prop' ? symbol(sq.type) : '',
        h('span', { class: 'pg-name' }, sq.name), sq.type === 'prop' ? h('span', { class: 'pg-code' }, shortName(sq)) : '',
        sq.price ? h('span', { class: 'pg-price' }, sq.price) : sq.amount ? h('span', { class: 'pg-price' }, `−${sq.amount}`) : ''),
      owner != null ? h('i', { class: 'pg-owner' }) : ''));
  });

  // the middle of the board: the dice and what just happened, or the card of a square
  const diceKey = st.dice ? `${st.dice.join('')}|${st.pos[String(g.turn)]}|${g.turn}` : null;
  if (diceKey && diceKey !== biz.diceKey) biz.rolledAt = now;             // only a new roll tumbles the dice, not every redraw
  biz.diceKey = diceKey;
  const buying = st.phase === 'buy' && g.status === 'playing' ? st.pos[String(g.turn)] : null;
  const card = ui.selSq != null ? ui.selSq : buying;
  const middle = h('div', { class: 'pg-center' });
  if (card != null) middle.append(deed(g, me, card, ui.selSq == null));
  else {
    middle.append(h('div', { class: 'pg-word', 'aria-hidden': 'true' }, 'Business'),
      h('div', { class: 'pg-dice' }, ...(st.dice || [null, null]).map((v) => die(v, { color: '#23232b', rolled: now - biz.rolledAt < 700 }))),
      h('ol', { class: 'pg-log', 'aria-live': 'polite' }, ...st.log.slice(-3).map((x) => h('li', null, x))));
  }

  // the pieces: one element per player, kept on a layer above the squares
  const layer = h('div', { class: 'pg-tokens', 'aria-hidden': 'true' });
  biz.layer = layer;
  biz.els = new Map();
  for (const s of g.active) {
    const target = st.pos[String(s)];
    if (target == null) continue;
    if (!biz.shown.has(s)) biz.shown.set(s, target);
    if (biz.goal.get(s) !== target) { biz.goal.set(s, target); walkTo(s, target); }
    const turn = g.status === 'playing' && g.turn === s;
    const tok = h('div', { class: `pg-piece${turn ? ' turn' : ''}`, style: `background-color:${COLORS[s]}`, title: `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}` },
      h('span', null, String(g.names[s] || g.labels[s] || '?').charAt(0).toUpperCase()));
    biz.els.set(s, tok);
    layer.append(tok);
  }
  layoutTokens();
  return h('div', { class: 'pg-bizwrap' }, grid, middle, layer);
}

function tradeForm(g, me, repaint) {
  const st = g.state;
  const t = ui.trade;
  const others = g.active.filter((s) => s !== me);
  if (t.to == null || !others.includes(t.to)) t.to = others[0];
  const mine = st.owner.map((o, i) => (o === me ? i : -1)).filter((i) => i >= 0);
  const theirs = st.owner.map((o, i) => (o === t.to ? i : -1)).filter((i) => i >= 0);
  const pick = (list, key) => h('div', { class: 'pg-picks' }, list.length ? list.map((i) => h('label', { class: 'pg-pick' },
    h('input', { type: 'checkbox', checked: t[key].includes(i), onChange: (e) => { t[key] = e.target.checked ? [...t[key], i] : t[key].filter((x) => x !== i); } }), ` ${st.board[i].name}`)) : h('span', { class: 'muted small' }, 'Nothing'));
  const num = (key) => h('input', { class: 'field slim', type: 'number', min: 0, value: t[key], 'aria-label': key === 'gc' ? 'Cash you give' : 'Cash you ask for', onInput: (e) => { t[key] = Math.max(0, parseInt(e.target.value, 10) || 0); } });
  return h('div', { class: 'pg-trade' },
    h('strong', null, 'Offer a trade'),
    h('label', { class: 'small' }, 'With ', h('select', { class: 'field slim', onChange: (e) => { t.to = +e.target.value; t.take = []; repaint(); } }, ...others.map((s) => h('option', { value: s, selected: s === t.to }, `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}`)))),
    h('div', { class: 'small' }, 'You give:'), pick(mine, 'give'), h('label', { class: 'small' }, 'plus cash ', num('gc')),
    h('div', { class: 'small' }, 'You get:'), pick(theirs, 'take'), h('label', { class: 'small' }, 'plus cash ', num('tc')),
    h('div', { class: 'gm-row' },
      h('button', { type: 'button', class: 'btn btn-primary', onClick: () => act({ a: 'offer', to: t.to, give: t.give, take: t.take, gc: t.gc, tc: t.tc }).then((r) => { if (r && r.ok !== false) { ui.trade = null; repaint(); } }) }, 'Send offer'),
      h('button', { type: 'button', class: 'btn', onClick: () => { ui.trade = null; repaint(); } }, 'Cancel')));
}

function businessPanel(g, me, cx) {
  const st = g.state;
  const repaint = cx.paint;
  const myTurn = g.status === 'playing' && g.turn === me;
  const nm = (s) => g.labels[s];
  const out = h('div', { class: 'pg-panel biz' }, h('div', { class: 'pg-said' }, turnLine(g, me)));

  // an offer waiting for me (answerable at any time) or one I sent
  const tr = st.trade;
  if (tr) {
    const list = (arr, cash) => [...arr.map((i) => st.board[i].name), ...(cash ? [`₹${cash}`] : [])].join(', ') || 'nothing';
    out.append(h('div', { class: 'pg-offer' }, h('strong', null, `${nm(tr.from)} offers ${nm(tr.to)} a trade`),
      h('dl', null, h('dt', null, `${nm(tr.from)} gives`), h('dd', null, list(tr.give, tr.gc)), h('dt', null, `${nm(tr.to)} gives`), h('dd', null, list(tr.take, tr.tc))),
      tr.to === me ? h('div', { class: 'gm-row' }, h('button', { type: 'button', class: 'btn btn-primary', onClick: () => act({ a: 'accept' }) }, 'Accept'), h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'decline' }) }, 'Decline'))
        : tr.from === me ? h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'cancel' }) }, 'Withdraw offer') : ''));
  }

  if (myTurn) {
    const sq = st.board[st.pos[String(me)]];
    const row = h('div', { class: 'pg-act' });
    const inJail = st.jail[String(me)] != null;
    if (st.phase === 'roll') {
      row.append(rollButton(inJail ? 'Roll for doubles' : 'Roll the dice'));
      if (inJail) row.append(h('button', { type: 'button', class: 'btn btn-lg', onClick: () => act({ a: 'pay_jail' }) }, 'Pay ₹50 to get out'));
    } else if (st.phase === 'buy') {
      row.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg gm-go', onClick: () => act({ a: 'buy' }) }, `Buy ${sq.name} for ₹${sq.price}`), h('button', { type: 'button', class: 'btn btn-lg', onClick: () => act({ a: 'pass' }) }, 'Skip'));
    } else if (st.phase === 'debt') {
      out.append(h('div', { class: 'pg-debt' }, `You owe ₹${st.debt.amount}${st.debt.to != null ? ` to ${nm(st.debt.to)}` : ''}. Tap your squares to sell houses or mortgage them, or give up.`));
      row.append(cx.confirmButton('bankrupt', 'Declare bankruptcy', 'Lose everything and leave?', 'Yes, give up', () => act({ a: 'bankrupt' })));
    } else if (st.phase === 'end') {
      row.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg gm-go', 'data-go': '1', onClick: () => act({ a: 'end' }) }, 'End turn'));
    }
    if (['roll', 'end'].includes(st.phase) && !inJail && !tr && !ui.trade && g.active.length > 1) row.append(h('button', { type: 'button', class: 'btn btn-lg', onClick: () => { ui.trade = { to: null, give: [], take: [], gc: 0, tc: 0 }; repaint(); } }, 'Trade'));
    out.append(row);
  } else if (g.status === 'playing' && me >= 0) out.append(h('div', { class: 'pg-act' }, h('div', { class: 'gm-idle' }, g.active.includes(me) ? 'Waiting for your turn' : 'You are out. Enjoy the show.')));
  if (ui.trade && myTurn) out.append(tradeForm(g, me, repaint));

  const mine = st.owner.map((o, i) => (o === me && me >= 0 ? i : -1)).filter((i) => i >= 0);
  if (mine.length) {
    out.append(h('div', { class: 'pg-mine' }, h('span', { class: 'muted small' }, 'Your properties'), h('div', null, ...mine.map((i) => h('button', { type: 'button', class: `pg-prop${st.mort[i] ? ' mort' : ''}${ui.selSq === i ? ' sel' : ''}`, onClick: () => { ui.selSq = ui.selSq === i ? null : i; repaint(); } },
      h('i', { style: `background:${GROUP_COLORS[st.board[i].group] || '#8a98a0'}` }), st.board[i].name)))));
  }
  return out;
}

// ------------------------------------------------------------ the table view --
const BOARD_FOR = { ludo: ludoBoard, snakes: snakesBoard, business: businessBoard };
const PANEL_FOR = { ludo: ludoPanel, snakes: snakesPanel, business: businessPanel };

/** One bold line: whose turn it is, or who won. */
function turnLine(g, me) {
  const label = (s) => `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}`;
  const r = g.result;
  const text = g.status === 'over' ? (r && r.winner != null ? `${label(r.winner)} wins!` : 'Game over') : g.turn === me ? 'Your turn' : `${label(g.turn)} is playing`;
  return h('div', { class: `gm-status${g.status === 'playing' && g.turn === me ? ' mine' : ''}`, role: 'status', 'aria-live': 'polite' }, text);
}

/** What a seat has to show for itself: money, the square it stands on, or tokens that are home. */
function standing(g, s) {
  const st = g.state;
  if (!st || !g.active.includes(s)) return '';
  if (g.kind === 'snakes') return h('b', { class: 'pg-amt' }, st.pos[String(s)] || 'Start');
  if (g.kind === 'ludo') return h('b', { class: 'pg-amt' }, `${st.tokens[String(s)].filter((p) => p === 56).length}/4 home`);
  const cash = st.cash[String(s)];
  const now = Date.now();
  if (biz.game === g.id) {
    const prev = biz.cash.get(s);
    if (prev != null && prev !== cash) biz.delta.set(s, { d: cash - prev, until: now + 1800 });
    biz.cash.set(s, cash);
  }
  const dl = biz.delta.get(s);
  return h('b', { class: 'pg-amt' }, `₹${cash}`, dl && dl.until > now ? h('em', { class: `pg-delta ${dl.d > 0 ? 'up' : 'down'}` }, `${dl.d > 0 ? '+' : '−'}₹${Math.abs(dl.d)}`) : '');
}

function seatStrip(g, me) {
  const waiting = g.status === 'waiting';
  const COLORS = colorsOf(g);
  const shown = g.seats.map((m, s) => s).filter((s) => waiting || g.seats[s] || g.active.includes(s));
  return h('div', { class: `pg-seats pg-players${waiting ? ' waiting' : ''}`, style: `--n:${shown.length}` }, ...shown.map((s) => {
    const m = g.seats[s];
    const inGame = waiting || g.active.includes(s);
    const jailed = g.kind === 'business' && g.state?.jail?.[String(s)] != null;
    return h('div', { class: `pg-seat${g.status === 'playing' && g.turn === s ? ' turn' : ''}${me === s ? ' me' : ''}${inGame ? '' : ' gone'}${g.status === 'over' && g.result?.winner === s ? ' won' : ''}`, style: `--c:${COLORS[s]}` },
      h('i', { class: 'pg-dot' }),
      h('span', { class: 'gm-who' }, m ? h('strong', null, `${g.names[s] || memberName(m)}${me === s ? ' (you)' : ''}`) : h('strong', { class: 'muted' }, waiting ? 'Empty seat' : 'Left'),
        h('span', { class: 'gm-seatlabel' }, `${g.labels[s]}${jailed ? ', in jail' : ''}${g.wins[s] ? `, ${g.wins[s]} won` : ''}`)),
      standing(g, s),
      !m && waiting ? h('button', { type: 'button', class: 'btn btn-primary', hidden: me >= 0, disabled: me >= 0, onClick: () => sendGame('sit', { seat: s }).then((r) => r && r.ok === false && toast(r.message || 'Could not sit down.')) }, 'Sit here') : '',
      waiting ? botRemove(g, s) : '');
  }));
}

export function partyView(g, me, cx) {
  g.__repaint = cx.paint;
  const seated = g.seats.filter(Boolean).length;
  const leaveSeat = () => h('button', { type: 'button', class: 'btn', onClick: () => sendGame('stand') }, 'Leave seat');
  if (g.status === 'waiting') {
    const host = me >= 0 && g.host === me;
    return h('div', { class: 'pg-wait' }, h('div', { class: 'pg-waitart' }, picture(g.kind)),
      h('div', { class: 'gm-status', role: 'status' }, me < 0 ? 'Pick a colour to join in' : host ? (seated < g.min ? 'Find someone to play with' : `${seated} players at the table`) : 'Waiting for the first player to start'),
      seatStrip(g, me), botControls(g, 'Add a computer player'),
      host ? h('button', { type: 'button', class: 'btn btn-primary btn-lg gm-go', disabled: seated < g.min, onClick: () => sendGame('begin').then((r) => r && r.ok === false && toast(r.message || 'Could not start.')) }, seated < g.min ? `Start (needs ${g.min} players)` : 'Start the game') : '',
      h('div', { class: 'gm-controls' }, me >= 0 ? h('button', { type: 'button', class: 'btn', onClick: () => cx.askRoom(g) }, 'Ask in the chat') : '', me >= 0 ? leaveSeat() : '', cx.backToGames()), cx.rules(g));
  }
  const controls = h('div', { class: 'gm-controls' });
  if (g.status === 'playing' && me >= 0 && g.active.includes(me)) {
    if (g.kind === 'business') {
      const voted = g.state.votes.includes(me);
      controls.append(h('button', { type: 'button', class: 'btn', disabled: voted, title: 'When everybody agrees, the richest player wins', onClick: () => act({ a: 'vote_end' }) }, voted ? `Voted to end (${g.state.votes.length} of ${g.active.length})` : 'End the game'));
    }
    controls.append(cx.confirmButton('leave', 'Leave game', 'Leave this game for good?', 'Yes, leave', () => sendGame('resign')));
  }
  if (g.status === 'over') {
    if (me >= 0) controls.append(h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('rematch') }, 'Play again'));
    controls.append(cx.backToGames());
  }
  const board = BOARD_FOR[g.kind](g, me, cx);
  const won = g.status === 'over' && g.result?.winner != null && cx.ch.elapsed < 4000;
  return h('div', { class: `gm-table party pg-is-${g.kind}` }, seatStrip(g, me),
    h('div', { class: 'gm-boardwrap' }, board, won ? confetti(colorsOf(g)) : ''),
    h('div', { class: 'pg-side' }, PANEL_FOR[g.kind](g, me, cx), controls, cx.rules(g)));
}
