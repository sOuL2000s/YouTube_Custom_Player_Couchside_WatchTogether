// Screens for the games with three or more seats: Ludo, Snakes and Ladders and Business (see backend/party.py).
// As everywhere in Couchside's games, the server is the referee and rolls the dice: this file only draws what it says
// and sends the one action you picked.
import { h } from './util.js';
import { sendGame, memberName } from './room.js';
import { toast } from './toast.js';
import { botControls } from './botcontrols.js';

const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}, ...kids) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) n.setAttribute(k, v);
  kids.flat().forEach((k) => k != null && k !== false && n.append(k));
  return n;
};
const COLORS = ['#e53935', '#43a047', '#f9a825', '#1e88e5', '#8e24aa', '#00897b'];
const act = (move) => sendGame('move', { move }).then((r) => { if (r && r.ok === false && r.message) toast(r.message); return r; });
const DICE = ['⚀', '⚁', '⚂', '⚃', '⚄', '⚅'];
const ui = { selSq: null, trade: null };                 // Business: the square looked at, the trade being put together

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

function ludoBoard(g, me) {
  const st = g.state;
  const root = svg('svg', { viewBox: '0 0 15 15', class: 'pg-ludo', role: 'img', 'aria-label': 'Ludo board' });
  root.append(svg('rect', { x: 0, y: 0, width: 15, height: 15, fill: '#fafafa', rx: 0.3 }));
  for (let s = 0; s < 4; s++) {
    const [r0, c0] = BASE_ORIGIN[s];
    root.append(svg('rect', { x: c0, y: r0, width: 6, height: 6, fill: COLORS[s], opacity: g.active.includes(s) ? 0.9 : 0.25 }));
    root.append(svg('rect', { x: c0 + 1, y: r0 + 1, width: 4, height: 4, fill: '#fff', rx: 0.5, opacity: 0.85 }));
  }
  TRACK.forEach(([r, c], i) => {
    const startOf = [0, 13, 26, 39].indexOf(i);
    root.append(svg('rect', { x: c, y: r, width: 1, height: 1, fill: startOf >= 0 ? COLORS[startOf] : '#fff', stroke: '#9e9e9e', 'stroke-width': 0.04 }));
    if (LUDO_SAFE.has(i) && startOf < 0) root.append(svg('text', { x: c + 0.5, y: r + 0.74, 'text-anchor': 'middle', 'font-size': 0.7, fill: '#757575' }, '★'));
  });
  for (let s = 0; s < 4; s++) for (let p = 51; p <= 55; p++) { const [r, c] = homeCell(s, p); root.append(svg('rect', { x: c, y: r, width: 1, height: 1, fill: COLORS[s], opacity: 0.7, stroke: '#9e9e9e', 'stroke-width': 0.04 })); }
  root.append(svg('polygon', { points: '6,6 9,6 7.5,7.5', fill: COLORS[1] }), svg('polygon', { points: '9,6 9,9 7.5,7.5', fill: COLORS[2] }),
    svg('polygon', { points: '9,9 6,9 7.5,7.5', fill: COLORS[3] }), svg('polygon', { points: '6,9 6,6 7.5,7.5', fill: COLORS[0] }));
  const myTurn = g.status === 'playing' && g.turn === me;
  const stack = new Map();
  for (const s of g.active) {
    (st.tokens[String(s)] || []).forEach((p, i) => {
      const [x, y] = ludoXY(s, p, i);
      const key = `${x.toFixed(1)},${y.toFixed(1)}`;
      const n = stack.get(key) || 0; stack.set(key, n + 1);
      const can = myTurn && s === me && st.legal.includes(i);
      const c = svg('circle', { cx: x + (n % 2 ? 0.18 : n ? -0.18 : 0), cy: y + (n > 1 ? 0.18 : 0), r: 0.36, fill: COLORS[s], stroke: can ? '#000' : '#fff', 'stroke-width': can ? 0.12 : 0.08, class: can ? 'pg-token can' : 'pg-token', 'aria-label': `${g.labels[s]} token ${i + 1}` });
      if (can) { c.setAttribute('tabindex', '0'); c.setAttribute('role', 'button'); c.addEventListener('click', () => act({ a: 'move', token: i })); c.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); act({ a: 'move', token: i }); } }); }
      root.append(c);
    });
  }
  return root;
}

function ludoPanel(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const last = st.last ? DICE[st.last.value - 1] : '';
  return h('div', { class: 'pg-panel' },
    h('div', { class: 'pg-dice', 'aria-live': 'polite' }, h('span', { class: 'pg-die', style: st.last ? `color:${COLORS[st.last.seat]}` : '' }, last || '🎲')),
    h('div', { class: 'muted small' }, st.log),
    myTurn && st.dice == null ? h('button', { type: 'button', class: 'btn btn-primary btn-lg', onClick: () => act({ a: 'roll' }) }, 'Roll the dice') : '',
    myTurn && st.dice != null ? h('div', { class: 'muted small' }, 'Tap one of your highlighted tokens to move it.') : '');
}

// ------------------------------------------------------- Snakes and Ladders --
const cellXY = (n) => {
  const r = Math.floor((n - 1) / 10);
  let c = (n - 1) % 10;
  if (r % 2) c = 9 - c;
  return [c * 10 + 5, (9 - r) * 10 + 5];
};

function snakesBoard(g) {
  const st = g.state;
  const root = svg('svg', { viewBox: '0 0 100 100', class: 'pg-snakes', role: 'img', 'aria-label': 'Snakes and Ladders board' });
  for (let n = 1; n <= 100; n++) {
    const [x, y] = cellXY(n);
    root.append(svg('rect', { x: x - 5, y: y - 5, width: 10, height: 10, fill: (Math.floor((n - 1) / 10) + ((n - 1) % 10)) % 2 ? '#fff3e0' : '#ffe0b2', stroke: '#e0c9a6', 'stroke-width': 0.2 }));
    root.append(svg('text', { x: x - 4.5, y: y - 2.6, 'font-size': 2.6, fill: '#8d6e63' }, String(n)));
  }
  for (const [a, b] of Object.entries(st.ladders)) {
    const [x1, y1] = cellXY(+a); const [x2, y2] = cellXY(b);
    const dx = y2 - y1, dy = x1 - x2, len = Math.hypot(dx, dy) || 1, ox = (dx / len) * 1.1, oy = (dy / len) * 1.1;
    root.append(svg('line', { x1: x1 + ox, y1: y1 + oy, x2: x2 + ox, y2: y2 + oy, stroke: '#6d4c41', 'stroke-width': 0.7 }), svg('line', { x1: x1 - ox, y1: y1 - oy, x2: x2 - ox, y2: y2 - oy, stroke: '#6d4c41', 'stroke-width': 0.7 }));
    for (let k = 1; k < 5; k++) { const t = k / 5; root.append(svg('line', { x1: x1 + ox + (x2 - x1) * t, y1: y1 + oy + (y2 - y1) * t, x2: x1 - ox + (x2 - x1) * t, y2: y1 - oy + (y2 - y1) * t, stroke: '#8d6e63', 'stroke-width': 0.6 })); }
  }
  for (const [a, b] of Object.entries(st.snakes)) {
    const [x1, y1] = cellXY(+a); const [x2, y2] = cellXY(b);
    const mx = (x1 + x2) / 2 + (y2 - y1) * 0.18, my = (y1 + y2) / 2 - (x2 - x1) * 0.18;
    root.append(svg('path', { d: `M${x1},${y1} Q${mx},${my} ${x2},${y2}`, fill: 'none', stroke: '#2e7d32', 'stroke-width': 1.6, 'stroke-linecap': 'round', opacity: 0.9 }), svg('circle', { cx: x1, cy: y1, r: 1.9, fill: '#1b5e20' }));
  }
  const stack = new Map();
  for (const s of g.active) {
    const n = st.pos[String(s)];
    if (!n) continue;
    const [x, y] = cellXY(n);
    const k = stack.get(n) || 0; stack.set(n, k + 1);
    root.append(svg('circle', { cx: x + (k % 2 ? 2 : -2), cy: y + (k > 1 ? 2.2 : 1.6), r: 2.1, fill: COLORS[s], stroke: '#fff', 'stroke-width': 0.5 }));
  }
  return root;
}

function snakesPanel(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const lines = g.active.map((s) => h('div', { class: 'pg-row' }, h('i', { class: 'pg-dot', style: `background:${COLORS[s]}` }), h('span', null, `${g.labels[s]}${g.names[s] ? ` — ${g.names[s]}` : ''}`), h('strong', null, st.pos[String(s)] || 'start')));
  return h('div', { class: 'pg-panel' },
    h('div', { class: 'pg-dice' }, h('span', { class: 'pg-die', style: st.last ? `color:${COLORS[st.last.seat]}` : '' }, st.last ? DICE[st.last.value - 1] : '🎲')),
    h('div', { class: 'muted small' }, st.log), ...lines,
    myTurn ? h('button', { type: 'button', class: 'btn btn-primary btn-lg', onClick: () => act({ a: 'roll' }) }, 'Roll the dice') : '');
}

// ---------------------------------------------------------------- Business --
const GROUP_COLORS = { brown: '#8d6e63', sky: '#4fc3f7', pink: '#f06292', orange: '#ff9800', red: '#e53935', yellow: '#fdd835', green: '#43a047', navy: '#3949ab' };
const sqCell = (i) => (i <= 10 ? [10, 10 - i] : i <= 19 ? [10 - (i - 10), 0] : i <= 30 ? [0, i - 20] : [i - 30, 10]);
const GLYPH = { station: '🚉', utility: '💡', luck: '❓', tax: '💸', go: '▶', jail: '⛓', free: '☕', gojail: '👮' };

function businessBoard(g, me) {
  const st = g.state;
  const grid = h('div', { class: 'pg-biz', role: 'grid', 'aria-label': 'Business board' });
  st.board.forEach((sq, i) => {
    const [r, c] = sqCell(i);
    const owner = st.owner[i];
    const pawns = g.active.filter((s) => st.pos[String(s)] === i);
    const sel = ui.selSq === i;
    const cell = h('button', { type: 'button', class: `pg-sq t-${sq.type}${sel ? ' sel' : ''}${st.mort[i] ? ' mort' : ''}${r === 10 || r === 0 ? ' row' : ' col'}`, style: `grid-row:${r + 1};grid-column:${c + 1}`, 'aria-label': `${sq.name}${owner != null ? `, owned by ${g.labels[owner]}` : ''}`, onClick: () => { ui.selSq = sel ? null : i; g.__repaint?.(); } },
      sq.group ? h('i', { class: 'pg-band', style: `background:${GROUP_COLORS[sq.group]}` }) : '',
      h('span', { class: 'pg-name' }, GLYPH[sq.type] && sq.type !== 'prop' ? `${GLYPH[sq.type]} ` : '', sq.name),
      sq.price ? h('span', { class: 'pg-price' }, sq.price) : sq.amount ? h('span', { class: 'pg-price' }, `−${sq.amount}`) : '',
      owner != null ? h('i', { class: 'pg-owner', style: `background:${COLORS[owner]}` }) : '',
      st.houses[i] ? h('span', { class: 'pg-houses' }, st.houses[i] === 5 ? '🏨' : '🏠'.repeat(st.houses[i])) : '',
      pawns.length ? h('span', { class: 'pg-pawns' }, ...pawns.map((s) => h('i', { class: 'pg-pawn', style: `background:${COLORS[s]}`, title: g.labels[s] }))) : '');
    grid.append(cell);
  });
  return grid;
}

function tradeForm(g, me, repaint) {
  const st = g.state;
  const t = ui.trade;
  const others = g.active.filter((s) => s !== me);
  if (!t.to || !others.includes(t.to)) t.to = others[0];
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

function businessPanel(g, me, repaint) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const nm = (s) => g.labels[s];
  const out = h('div', { class: 'pg-panel biz' });
  if (st.dice) out.append(h('div', { class: 'pg-dice' }, h('span', { class: 'pg-die' }, DICE[st.dice[0] - 1], DICE[st.dice[1] - 1])));
  out.append(h('div', { class: 'pg-players' }, ...g.active.map((s) => h('div', { class: `pg-prow${g.turn === s ? ' turn' : ''}` },
    h('i', { class: 'pg-dot', style: `background:${COLORS[s]}` }), h('span', null, `${nm(s)}${g.names[s] ? ` — ${g.names[s]}` : ''}${s === me ? ' (you)' : ''}${st.jail[String(s)] != null ? ' ⛓' : ''}`), h('strong', null, `₹${st.cash[String(s)]}`)))));
  out.append(h('ol', { class: 'pg-log', 'aria-live': 'polite' }, ...st.log.slice(-5).map((x) => h('li', null, x))));

  // an offer waiting for me (answerable at any time) or one I sent
  const tr = st.trade;
  if (tr) {
    const list = (arr) => arr.length ? arr.map((i) => st.board[i].name).join(', ') : 'nothing';
    const text = `${nm(tr.from)} gives ${list(tr.give)}${tr.gc ? ` + ₹${tr.gc}` : ''}  for  ${list(tr.take)}${tr.tc ? ` + ₹${tr.tc}` : ''} from ${nm(tr.to)}`;
    out.append(h('div', { class: 'pg-offer' }, h('strong', null, 'Trade offer'), h('div', { class: 'small' }, text),
      tr.to === me ? h('div', { class: 'gm-row' }, h('button', { type: 'button', class: 'btn btn-primary', onClick: () => act({ a: 'accept' }) }, 'Accept'), h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'decline' }) }, 'Decline'))
        : tr.from === me ? h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'cancel' }) }, 'Withdraw') : h('span', { class: 'muted small' }, 'Waiting for an answer…')));
  }

  if (myTurn) {
    const sq = st.board[st.pos[String(me)]];
    const row = h('div', { class: 'gm-row wrap' });
    if (st.phase === 'roll') {
      row.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg', onClick: () => act({ a: 'roll' }) }, st.jail[String(me)] != null ? 'Roll for doubles' : 'Roll the dice'));
      if (st.jail[String(me)] != null) row.append(h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'pay_jail' }) }, 'Pay ₹50 to get out'));
    } else if (st.phase === 'buy') {
      row.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg', onClick: () => act({ a: 'buy' }) }, `Buy ${sq.name} for ₹${sq.price}`), h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'pass' }) }, 'Skip'));
    } else if (st.phase === 'debt') {
      row.append(h('div', { class: 'pg-debt' }, `You owe ₹${st.debt.amount}${st.debt.to != null ? ` to ${nm(st.debt.to)}` : ''}. Sell houses or mortgage properties (tap a square), or give up.`),
        h('button', { type: 'button', class: 'btn', onClick: () => act({ a: 'bankrupt' }) }, 'Declare bankruptcy'));
    } else if (st.phase === 'end') {
      row.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg', onClick: () => act({ a: 'end' }) }, 'End turn'));
    }
    out.append(row);
    if (['roll', 'end'].includes(st.phase) && !tr && g.active.length > 1) out.append(h('button', { type: 'button', class: 'btn', onClick: () => { ui.trade = { to: null, give: [], take: [], gc: 0, tc: 0 }; repaint(); } }, 'Offer a trade'));
  } else if (g.status === 'playing') {
    out.append(h('div', { class: 'muted small' }, `${nm(g.turn)} is playing…`));
  }
  if (ui.trade && myTurn) out.append(tradeForm(g, me, repaint));

  const i = ui.selSq;
  if (i != null) {
    const sq = st.board[i];
    const o = st.owner[i];
    const info = h('div', { class: 'pg-info' }, h('strong', null, sq.name), h('div', { class: 'small muted' }, o != null ? `Owned by ${nm(o)}${st.mort[i] ? ' (mortgaged)' : ''}` : (sq.price ? 'Not owned' : '')));
    if (sq.rent) info.append(h('div', { class: 'small' }, `Rent: ${sq.rent.map((r, k) => `${k === 0 ? 'plain' : k === 5 ? 'hotel' : `${k}🏠`} ${r}`).join(' · ')}`), h('div', { class: 'small muted' }, `A house costs ₹${sq.house}. Mortgage value ₹${sq.price / 2}.`));
    else if (sq.type === 'station') info.append(h('div', { class: 'small' }, 'Rent 25 · 50 · 100 · 200 for 1–4 stations owned.'));
    else if (sq.type === 'utility') info.append(h('div', { class: 'small' }, 'Rent 4× the dice (10× with both utilities).'));
    if (g.status === 'playing' && o === me && myTurn && ['roll', 'end', 'debt'].includes(st.phase)) {
      const b = (label, a) => h('button', { type: 'button', class: 'btn', onClick: () => act({ a, sq: i }) }, label);
      const r = h('div', { class: 'gm-row wrap' });
      if (sq.group) { r.append(b('Build', 'build'), b('Sell house', 'sell')); }
      r.append(st.mort[i] ? b('Unmortgage', 'unmortgage') : b('Mortgage', 'mortgage'));
      info.append(r);
    }
    out.append(info);
  }
  if (g.status === 'playing' && me >= 0) {
    const voted = st.votes.includes(me);
    out.append(h('button', { type: 'button', class: 'btn small', disabled: voted, title: 'When everybody agrees the richest player wins', onClick: () => act({ a: 'vote_end' }) }, voted ? `Waiting for the others (${st.votes.length}/${g.active.length})` : 'End the game (richest wins)'));
  }
  return out;
}

// ------------------------------------------------------------ the table view --
const BOARD_FOR = { ludo: ludoBoard, snakes: snakesBoard, business: businessBoard };
const PANEL_FOR = { ludo: ludoPanel, snakes: snakesPanel, business: businessPanel };

function summary(g) {
  const label = (s) => `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}`;
  const r = g.result;
  if (g.status === 'over' && r) return r.winner == null ? 'Game over.' : `${label(r.winner)} wins!`;
  return '';
}

export function partyView(g, me, repaint) {
  g.__repaint = repaint;
  const seats = h('div', { class: 'pg-seats' }, ...g.seats.map((m, s) => {
    const inGame = g.status === 'waiting' || g.active.includes(s);
    return h('div', { class: `pg-seat${g.status === 'playing' && g.turn === s ? ' turn' : ''}${me === s ? ' me' : ''}${inGame ? '' : ' gone'}` },
      h('i', { class: 'pg-dot', style: `background:${COLORS[s]}` }), h('span', { class: 'gm-seatlabel' }, g.labels[s]),
      m ? h('strong', null, `${g.names[s] || memberName(m)}${me === s ? ' (you)' : ''}`)
        : g.status === 'waiting' ? h('button', { type: 'button', class: 'btn', disabled: me >= 0, onClick: () => sendGame('sit', { seat: s }).then((r) => r && r.ok === false && toast(r.message || 'Could not sit down.')) }, 'Sit here') : h('span', { class: 'muted small' }, 'empty'),
      g.wins[s] ? h('span', { class: 'muted small' }, `${g.wins[s]}★`) : '');
  }));
  const controls = h('div', { class: 'gm-controls' });
  const seated = g.seats.filter(Boolean).length;
  let status = '';
  if (g.status === 'waiting') {
    if (me >= 0 && g.host === me) {
      controls.append(h('button', { type: 'button', class: 'btn btn-primary btn-lg', disabled: seated < g.min, onClick: () => sendGame('begin').then((r) => r && r.ok === false && toast(r.message || 'Could not start.')) }, seated < g.min ? `Start (needs ${g.min} players)` : 'Start the game'));
    }
    status = me < 0 ? 'Take a colour to join in.' : g.host === me ? `${seated} at the table. Start whenever everybody is here.` : 'Waiting for the first player to start the game.';
    controls.append(botControls(g));
    if (me >= 0) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('stand') }, 'Leave seat'));
    controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('close') }, 'Back to games'));
    return h('div', { class: 'pg-wrap' }, h('div', { class: 'gm-status', role: 'status' }, status), seats, controls,
      h('p', { class: 'muted small' }, g.kind === 'business' ? 'Up to six players. Buy cities, collect rent, build houses, trade, and bankrupt everyone else.' : 'Up to four players. The first person at the table starts the game.'));
  }
  const playing = g.status === 'playing';
  if (playing && me >= 0 && g.active.includes(me)) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => { if (window.confirm('Leave this game? Your pieces go back to the bank.')) sendGame('resign'); } }, 'Leave game'));
  if (g.status === 'over') {
    if (me >= 0) controls.append(h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('rematch') }, 'Play again'));
    controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('close') }, 'Back to games'));
  }
  status = g.status === 'over' ? summary(g) : g.turn === me ? 'Your turn.' : `${g.labels[g.turn]}${g.names[g.turn] ? ` (${g.names[g.turn]})` : ''} is playing.`;
  const board = BOARD_FOR[g.kind](g, me);
  const panel = PANEL_FOR[g.kind](g, me, repaint);
  return h('div', { class: `pg-wrap pg-${g.kind}` }, seats,
    h('div', { class: 'pg-main' }, h('div', { class: 'pg-boardwrap' }, board), h('div', { class: 'pg-side' }, h('div', { class: 'gm-status', role: 'status', 'aria-live': 'polite' }, status), panel, controls)));
}
