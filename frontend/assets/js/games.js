// Games for the room: Chess, Connect Four, Tic-Tac-Toe and Reversi played inside Couchside (the server is the referee,
// see backend/games.py), plus one-tap starters for games that live elsewhere: Lichess (a ready-made game link for each
// player), Chess.com, and a few browser party games.
//
// The browser never decides anything: it draws what the server says, and sends the one move you picked. The server
// sends the list of legal moves with every position, so illegal moves cannot even be tried.
import { h, icon } from './util.js';
import { on, emit } from './state.js';
import { R, sendGame, sendChat, memberName } from './room.js';
import { apiPost } from './api.js';
import { toast } from './toast.js';
import { partyView, escapeParty, resetParty } from './partygames.js';
import { botControls, botRemove } from './botcontrols.js';
import { NS, man, crown, picture, play as motion, slideFrom, confetti } from './gameart.js';
import { openDiscover } from './discover.js';
import { SOCIAL, SOCIAL_RULES, socialView, socialGone, initSocial, socialUndo } from './socialgames.js';

const G = { open: false, built: false, sel: null, promo: null, ask: null, rules: false, lichess: null, busy: false, lastKind: null, unseen: false, dragged: false };
let el = {};

export const gamesOpen = () => G.open;
const mySeat = () => (R.game ? R.game.seats.indexOf(R.mid) : -1);

const BUILTIN = [
  ['chess', 'Chess', 'Full rules, checked by the server'],
  ['connect4', 'Connect Four', 'Drop discs, line up four'],
  ['tictactoe', 'Tic-Tac-Toe', 'Over in a minute'],
  ['reversi', 'Reversi', 'Trap discs to flip them'],
  ['checkers', 'Checkers', 'Jump, chain, get a king'],
  ['dots', 'Dots and Boxes', 'Close a box, go again'],
];
const TABLE = [
  ['ludo', 'Ludo', '2–4 players'],
  ['business', 'Business', '2–6 players'],
  ['snakes', 'Snakes and Ladders', '2–4 players'],
];
const RULES = {
  chess: ['Tap a piece, then tap a marked square. You can also drag it.', 'Checkmate the king to win. You can offer a draw at any time.'],
  connect4: ['Tap a column to drop your disc.', 'First to line up four wins, in any direction.'],
  tictactoe: ['Tap an empty square.', 'Three in a row wins.'],
  reversi: ['Tap a marked square. Every disc trapped in a line between the new disc and another of yours flips.', 'If you cannot move, your turn is skipped. Most discs at the end wins.'],
  checkers: ['Tap a piece, then a marked square. You can also drag it.', 'If you can capture, you must. Keep jumping with the same piece while it can.', 'Reach the far side to get a king, which also moves backwards.'],
  dots: ['Tap between two dots to draw a line.', 'Close a box to score it and go again. Most boxes wins.'],
  ludo: ['Roll a six to bring a token out. Six, a capture or getting home gives another roll.', 'Land on someone to send them back. Star and start squares are safe.', 'Three sixes in a row lose the turn. The last roll home must be exact.'],
  snakes: ['Roll and move. Ladders take you up, snakes take you down.', 'A six rolls again. You must land exactly on 100.'],
  business: ['Buy the cities you land on and collect rent from visitors.', 'Own a full colour to charge double and build houses. Tap any square to see its card.', 'Trade on your turn. The last player with money wins, or everybody votes to end and the richest wins.'],
  ...SOCIAL_RULES,
};
const PARTY = [
  ['Ludo and more (Gamezop)', 'https://www.gamezop.com/en/game/ludo-with-friends/SkhljT2fdgb', 'Ludo with a private room code. Opens in its own tab.'],
  ['Foony', 'https://foony.com/games/ludo', 'Ludo and many other games with invite links.'],
  ['CrazyGames with friends', 'https://www.crazygames.com/t/with-friends', 'Hundreds of games you can play together by sharing a link.'],
  ['skribbl.io', 'https://skribbl.io/', 'Draw and guess. Make a private room, share its link.'],
  ['Gartic Phone', 'https://garticphone.com/', 'Telephone with drawings. Best with 4+ people.'],
  ['Codenames', 'https://codenames.game/', 'Two teams, one-word clues.'],
  ['Cards (playingcards.io)', 'https://playingcards.io/', 'Any card game on a shared table.'],
];

// --------------------------------------------------- what changed since last --
// The boards are drawn from scratch on every update. To show a move as a movement, the previous position is kept here.
const seen = { id: null, sig: '', prev: null, cur: null, t0: 0 };
let after = [];                                                    // things to do once the new board is on the page
function track(g) {
  const sig = JSON.stringify([g.status, g.state]);
  if (seen.id !== g.id) Object.assign(seen, { id: g.id, sig, prev: null, cur: g.state, t0: 0 });
  else if (seen.sig !== sig) Object.assign(seen, { sig, prev: seen.cur, cur: g.state, t0: performance.now() });
  return { prev: seen.prev, elapsed: performance.now() - seen.t0 };
}

// ------------------------------------------------------------------- boards --
const isMyTurn = (g, me) => g.status === 'playing' && g.turn === me;
const at = (board, k) => board.querySelector(`[data-k="${k}"]`);

function chessBoard(g, me, ch) {
  const st = g.state;
  const flip = me === 1;
  const rows = st.fen.split(' ')[0].split('/').map((r) => [...r].flatMap((c) => (/\d/.test(c) ? Array(+c).fill('') : [c])));
  const legal = new Map();
  for (const u of st.legal) { const a = legal.get(u.slice(0, 2)) || []; a.push(u); legal.set(u.slice(0, 2), a); }
  const myTurn = isMyTurn(g, me);
  const files = 'abcdefgh';
  const board = h('div', { class: 'gm-chess', role: 'grid', 'aria-label': 'Chess board' });
  for (let vr = 0; vr < 8; vr++) {
    for (let vc = 0; vc < 8; vc++) {
      const r = flip ? 7 - vr : vr, c = flip ? 7 - vc : vc;
      const name = files[c] + (8 - r);
      const piece = rows[r][c];
      const targets = G.sel ? (legal.get(G.sel) || []).filter((u) => u.slice(2, 4) === name) : [];
      const movable = myTurn && legal.has(name);
      const cls = ['gm-sq', (r + c) % 2 ? 'dark' : 'light'];
      if (G.sel === name) cls.push('sel');
      if (targets.length) cls.push(piece ? 'cap' : 'dest');
      if (movable) cls.push('mv');
      if (st.last && (st.last[0] === name || st.last[1] === name)) cls.push('last');
      if (st.check === name) cls.push('check');
      board.append(h('button', { type: 'button', class: cls.join(' '), 'data-k': name, 'aria-label': `${name}${piece ? ' ' + piece : ''}`, disabled: !myTurn,
        onClick: () => clickSquare(name, piece, legal, targets) },
        vc === 0 ? h('i', { class: 'gm-rank', 'aria-hidden': 'true' }, 8 - r) : '', vr === 7 ? h('i', { class: 'gm-file', 'aria-hidden': 'true' }, files[c]) : '',
        piece ? h('span', { class: piece === piece.toUpperCase() ? 'pc w' : 'pc b' }, man(piece)) : ''));
    }
  }
  if (myTurn) dragging(board, (k) => (legal.get(k) || []).map((u) => u.slice(2, 4)), '.pc');
  if (ch.prev && st.last && !G.dragged) after.push(() => { const to = at(board, st.last[1]); slideFrom(to?.querySelector('.pc'), at(board, st.last[0]), to, { elapsed: ch.elapsed }); });
  return board;
}

function clickSquare(name, piece, legal, targets) {
  if (targets.length) {
    if (targets.length > 1) { G.promo = targets; paint(); return; }                // pawn promotion: pick a piece
    G.sel = null;
    play(targets[0]);
    return;
  }
  G.sel = legal.has(name) && G.sel !== name ? name : null;
  paint();
}

/** Pick a piece up with mouse or finger and drop it on a marked square. Tapping keeps working as before. */
function dragging(board, targetsOf, pieceSel) {
  board.addEventListener('pointerdown', (e) => {
    const from = e.target.closest('.mv');
    if (!from || e.button > 0) return;
    const piece = from.querySelector(pieceSel);
    const key = from.dataset.k;
    const goals = targetsOf(key).map(String);
    let ghost = null, over = null;
    const move = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      if (!ghost) {
        if (Math.hypot(ev.clientX - e.clientX, ev.clientY - e.clientY) < 7) return;
        const box = piece.getBoundingClientRect();
        ghost = piece.cloneNode(true);
        ghost.classList.add('gm-ghost');
        Object.assign(ghost.style, { width: `${box.width}px`, height: `${box.height}px` });
        document.body.append(ghost);
        board.querySelectorAll('.sel, .dest, .cap, .to').forEach((x) => x.classList.remove('sel', 'dest', 'cap', 'to'));
        from.classList.add('sel', 'lifted');
        goals.forEach((k) => { const t = at(board, k); t?.classList.add(t.querySelector(pieceSel) ? 'cap' : 'dest'); });
      }
      ghost.style.transform = `translate(${ev.clientX}px, ${ev.clientY}px) translate(-50%, ${ev.pointerType === 'touch' ? '-85%' : '-50%'}) scale(1.15)`;
      const t = document.elementFromPoint(ev.clientX, ev.clientY)?.closest('[data-k]');
      if (t !== over) { over?.classList.remove('over'); over = t && goals.includes(t.dataset.k) ? t : null; over?.classList.add('over'); }
    };
    const stop = (ev) => {
      if (ev.pointerId !== e.pointerId) return;
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', stop); window.removeEventListener('pointercancel', stop);
      if (!ghost) return;
      ghost.remove();
      const goal = ev.type === 'pointerup' && board.isConnected ? over?.dataset.k : null;
      window.addEventListener('click', swallow, true);                  // the click a browser may send after a drag
      setTimeout(() => window.removeEventListener('click', swallow, true), 0);
      const k = R.game?.kind === 'checkers' ? Number(key) : key;
      G.sel = k;
      if (goal) { G.dragged = true; dropOn(k, goal); } else paint();
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', stop); window.addEventListener('pointercancel', stop);
  });
}
const swallow = (e) => { e.stopPropagation(); e.preventDefault(); };
function dropOn(from, goal) {
  if (R.game.kind === 'checkers') { play({ from, to: Number(goal) }); return; }
  const moves = R.game.state.legal.filter((u) => u.slice(0, 4) === from + goal);
  if (moves.length > 1) { G.promo = moves; paint(); } else if (moves.length) play(moves[0]);
}

function play(move) {
  G.sel = null; G.promo = null; G.ask = null;
  sendGame('move', { move }).then((res) => { if (res && res.ok === false && res.message) toast(res.message); });
  paint();
}

function promoPicker(me) {
  const names = { q: 'Queen', r: 'Rook', b: 'Bishop', n: 'Knight' };
  return h('div', { class: 'gm-over', role: 'dialog', 'aria-label': 'Promote to' }, h('div', { class: 'gm-box' },
    h('strong', null, 'Promote your pawn'),
    h('div', { class: 'gm-promo' }, ...G.promo.map((u) => h('button', { type: 'button', onClick: () => play(u) }, h('span', { class: me === 1 ? 'pc b' : 'pc w' }, man(u[4])), names[u[4]] || u[4]))),
    h('button', { type: 'button', class: 'btn', onClick: () => { G.promo = null; G.sel = null; paint(); } }, 'Cancel')));
}

function connectBoard(g, me, ch) {
  const st = g.state;
  const myTurn = isMyTurn(g, me);
  const win = new Set((st.win || []).map(([r, c]) => `${r},${c}`));
  const board = h('div', { class: `gm-c4${me === 1 ? ' as-yel' : ' as-red'}`, role: 'grid', 'aria-label': 'Connect Four board' });
  for (let c = 0; c < 7; c++) {
    const col = h('button', { type: 'button', class: 'gm-col', 'data-k': c, disabled: !myTurn || !st.legal.includes(c), 'aria-label': `Drop in column ${c + 1}`, onClick: () => play(c) });
    let landing = -1;
    for (let r = 0; r < 6; r++) if (st.grid[r][c] !== 'R' && st.grid[r][c] !== 'Y') landing = r;
    for (let r = 0; r < 6; r++) {
      const v = st.grid[r][c];
      const last = st.last && st.last[0] === r && st.last[1] === c;
      const d = h('i', { class: `gm-disc ${v === 'R' ? 'red' : v === 'Y' ? 'yel' : r === landing ? 'land' : ''}${win.has(`${r},${c}`) ? ' win' : ''}${last ? ' last' : ''}` });
      col.append(h('span', { class: 'gm-hole' }, d));
      if (last && ch.prev) after.push(() => motion(d, [{ transform: `translateY(-${(r + 1) * 115}%)` }, { transform: 'none', offset: 0.75 }, { transform: 'translateY(-14%)', offset: 0.87 }, { transform: 'none' }], { duration: 220 + r * 55, elapsed: ch.elapsed, easing: 'ease-in' }));
    }
    board.append(col);
  }
  return board;
}

const mark = (v) => {
  const n = document.createElementNS(NS, 'svg');
  n.setAttribute('viewBox', '0 0 40 40'); n.setAttribute('class', `gm-mark ${v === 'X' ? 'x' : 'o'}`); n.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(NS, 'path');
  p.setAttribute('d', v === 'X' ? 'M11 11 29 29M29 11 11 29' : 'M20 9.5a10.5 10.5 0 1 1-.01 0z');
  p.setAttribute('pathLength', '1');
  n.append(p);
  return n;
};
function tttBoard(g, me, ch) {
  const st = g.state;
  const myTurn = isMyTurn(g, me);
  const win = new Set(st.win || []);
  return h('div', { class: 'gm-ttt', role: 'grid', 'aria-label': 'Tic-Tac-Toe board' },
    ...st.cells.map((v, i) => {
      const m = v === '.' ? '' : mark(v);
      if (m && ch.prev && ch.prev.cells[i] === '.') after.push(() => motion(m.firstChild, [{ strokeDasharray: '1', strokeDashoffset: 1 }, { strokeDasharray: '1', strokeDashoffset: 0 }], { duration: 260, elapsed: ch.elapsed }));
      return h('button', { type: 'button', class: `gm-cell${win.has(i) ? ' win' : ''}`, 'data-k': i, disabled: !myTurn || v !== '.', 'aria-label': `Square ${i + 1} ${v === '.' ? 'empty' : v}`, onClick: () => play(i) }, m);
    }));
}

function reversiBoard(g, me, ch) {
  const st = g.state;
  const myTurn = isMyTurn(g, me);
  const legal = new Set(st.legal);
  return h('div', { class: 'gm-rev', role: 'grid', 'aria-label': 'Reversi board' },
    ...st.cells.map((v, i) => {
      let d = '';
      if (v === 'B' || v === 'W') {
        d = h('i', { class: `gm-disc ${v === 'B' ? 'blk' : 'wht'}` });
        const was = ch.prev?.cells[i];
        if (was === 'B' || was === 'W') { if (was !== v) after.push(() => motion(d, [{ transform: 'rotateY(180deg)', filter: 'invert(1)' }, { transform: 'rotateY(90deg)', filter: 'invert(1)', offset: 0.49 }, { transform: 'rotateY(90deg)', filter: 'none', offset: 0.5 }, { transform: 'none', filter: 'none' }], { duration: 340, delay: 60, elapsed: ch.elapsed, easing: 'ease-in-out' })); }
        else if (was) after.push(() => motion(d, [{ transform: 'scale(1.35)', opacity: 0.3 }, { transform: 'none', opacity: 1 }], { duration: 170, elapsed: ch.elapsed }));
      } else if (myTurn && legal.has(i)) d = h('i', { class: 'gm-hint' });
      return h('button', { type: 'button', class: `gm-rsq${st.last === i ? ' last' : ''}`, 'data-k': i, disabled: !myTurn || !legal.has(i), 'aria-label': `Square ${i + 1}${v === 'B' ? ' black' : v === 'W' ? ' white' : ''}`, onClick: () => play(i) }, d);
    }));
}

function checkersBoard(g, me, ch) {
  const st = g.state;
  const myTurn = isMyTurn(g, me);
  const flip = me === 1;
  const targets = new Map();
  for (const [a, b] of st.legal) { if (!targets.has(a)) targets.set(a, []); targets.get(a).push(b); }
  const sel = G.sel != null && targets.has(G.sel) ? G.sel : (st.chain != null ? st.chain : null);
  const goto_ = sel != null && myTurn ? new Set(targets.get(sel) || []) : new Set();
  const board = h('div', { class: 'gm-chk', role: 'grid', 'aria-label': 'Checkers board' });
  for (let rr = 0; rr < 8; rr++) {
    for (let cc = 0; cc < 8; cc++) {
      const r = flip ? 7 - rr : rr, c = flip ? 7 - cc : cc;
      const i = r * 8 + c;
      const p = st.board[i];
      const dark = (r + c) % 2 === 1;
      const mine = myTurn && targets.has(i);
      const side = { w: 'light piece', b: 'dark piece' }[p.toLowerCase()] || (p === '.' ? '' : 'dark piece');
      board.append(h('button', { type: 'button', class: `gm-ksq${dark ? ' dark' : ''}${sel === i ? ' sel' : ''}${goto_.has(i) ? ' to' : ''}${mine ? ' mv' : ''}`, 'data-k': i, disabled: !(dark && myTurn && (mine || goto_.has(i))), 'aria-label': `Square ${i + 1}${side ? ` ${side}` : ''}`,
        onClick: () => { if (goto_.has(i)) { G.sel = null; play({ from: sel, to: i }); } else if (mine) { G.sel = G.sel === i ? null : i; paint(); } } },
        p !== '.' ? h('i', { class: `gm-pc ${p.toLowerCase() === 'w' ? 'lt' : 'dk'}${p === p.toUpperCase() ? ' king' : ''}` }, p === p.toUpperCase() ? crown() : '') : (goto_.has(i) ? h('i', { class: 'gm-hint' }) : '')));
    }
  }
  if (myTurn) dragging(board, (k) => targets.get(Number(k)) || [], '.gm-pc');
  if (ch.prev && ch.prev.board && !G.dragged) {                       // find the piece that moved: same colour, one square emptied, one filled
    const was = ch.prev.board, now = st.board;
    const same = (a, b) => a !== '.' && b !== '.' && a.toLowerCase() === b.toLowerCase();
    let from = -1, to = -1;
    for (let i = 0; i < 64; i++) if (was[i] === '.' && now[i] !== '.') to = i;
    for (let i = 0; i < 64; i++) if (to >= 0 && now[i] === '.' && same(was[i], now[to])) from = i;
    if (from >= 0) after.push(() => { const b = at(board, to); slideFrom(b?.querySelector('.gm-pc'), at(board, from), b, { elapsed: ch.elapsed }); });
  }
  return board;
}

function dotsBoard(g, me, ch) {
  const st = g.state;
  const myTurn = isMyTurn(g, me);
  const S = 56, M = 18, Rn = st.rows, C = st.cols;
  const mk = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const root = mk('svg', { viewBox: `0 0 ${C * S + 2 * M} ${Rn * S + 2 * M}`, class: `gm-dots s${me === 1 ? 1 : 0}`, role: 'group', 'aria-label': 'Dots and Boxes board' });
  st.owner.forEach((o, i) => {
    if (o < 0) return;
    const x = M + (i % C) * S, y = M + Math.floor(i / C) * S;
    const box = mk('g', { class: `gm-dbox s${o}` });
    const letter = mk('text', { x: x + S / 2, y: y + S / 2 + 8, 'text-anchor': 'middle' });
    letter.textContent = String(g.names[o] || g.labels[o]).trim().charAt(0).toUpperCase();
    box.append(mk('rect', { x: x + 4, y: y + 4, width: S - 8, height: S - 8, rx: 6 }), letter);
    root.append(box);
    if (ch.prev && ch.prev.owner && ch.prev.owner[i] < 0) after.push(() => motion(box, [{ opacity: 0 }, { opacity: 1 }], { duration: 350, delay: 120, elapsed: ch.elapsed }));
  });
  const line = (t, r, c, drawn) => {
    const x1 = M + c * S, y1 = M + r * S, x2 = t === 'h' ? x1 + S : x1, y2 = t === 'h' ? y1 : y1 + S;
    const last = st.last && st.last[0] === t && st.last[1] === r && st.last[2] === c;
    const vis = mk('line', { x1, y1, x2, y2, class: `gm-dl${drawn ? ' on' : ''}${last ? ' last' : ''}` });
    if (!drawn && myTurn) {
      const hit = mk('line', { x1, y1, x2, y2, class: 'gm-dline', 'data-k': `${t}${r}${c}`, tabindex: 0, role: 'button', 'aria-label': `Draw ${t === 'h' ? 'horizontal' : 'vertical'} line, row ${r + 1}, column ${c + 1}` });
      hit.addEventListener('click', () => play({ t, r, c }));
      hit.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); play({ t, r, c }); } });
      root.append(hit);
    }
    root.append(vis);
    if (last && ch.prev) { vis.setAttribute('pathLength', '1'); after.push(() => motion(vis, [{ strokeDasharray: '1', strokeDashoffset: 1 }, { strokeDasharray: '1', strokeDashoffset: 0 }], { duration: 200, elapsed: ch.elapsed })); }
  };
  for (const on of [0, 1]) {                                                    // drawn lines last, so they lie on top
    for (let r = 0; r <= Rn; r++) for (let c = 0; c < C; c++) if (+!!st.h[r][c] === on) line('h', r, c, !!on);
    for (let r = 0; r < Rn; r++) for (let c = 0; c <= C; c++) if (+!!st.v[r][c] === on) line('v', r, c, !!on);
  }
  for (let r = 0; r <= Rn; r++) for (let c = 0; c <= C; c++) root.append(mk('circle', { cx: M + c * S, cy: M + r * S, r: 5.5, class: 'gm-dot' }));
  return root;
}

const BOARDS = { chess: chessBoard, connect4: connectBoard, tictactoe: tttBoard, reversi: reversiBoard, checkers: checkersBoard, dots: dotsBoard };

// ------------------------------------------------------------------ the sheet --
const who = (g, s) => g.names[s] || (g.seats[s] ? memberName(g.seats[s]) : g.labels[s]);

function statusLine(g, me) {
  const label = (s) => `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}`;
  if (g.status === 'waiting') return me >= 0 ? 'Waiting for an opponent' : 'Take a seat to play';
  if (g.status === 'over') {
    const r = g.result || {};
    const how = { checkmate: 'checkmate', stalemate: 'stalemate', insufficient: 'not enough pieces', repetition: 'repetition', fifty: '75-move rule', resigned: 'resignation',
      agreed: 'draw agreed', no_moves: 'no moves left', finished: 'game over', four: 'four in a row', three: 'three in a row', full: 'board full', count: 'most discs' }[r.reason] || r.reason;
    return r.winner == null ? `Draw: ${how}` : `${label(r.winner)} wins: ${how}`;
  }
  const extra = g.kind === 'reversi' && g.state.passed != null ? ` (${g.labels[g.state.passed]} had to pass)` : '';
  if (g.turn === me) return `Your turn${g.kind === 'chess' && g.state.check ? ', you are in check' : ''}${extra}`;
  return `${label(g.turn)} to move${extra}`;
}

/** Ask twice before giving up a running game, right where the button is. */
function confirmButton(key, label, question, yes, action) {
  if (G.ask !== key) return h('button', { type: 'button', class: 'btn', onClick: () => { G.ask = key; paint(); } }, label);
  return h('span', { class: 'gm-ask', role: 'group', 'aria-label': question }, h('span', null, question),
    h('button', { type: 'button', class: 'btn btn-danger', onClick: () => { G.ask = null; action(); paint(); } }, yes),
    h('button', { type: 'button', class: 'btn', onClick: () => { G.ask = null; paint(); } }, 'Keep playing'));
}

const askRoom = (g) => { sendChat(`Who wants to play ${g.title}? Open Games (press g) and take a seat.`); toast('Asked in the room chat.'); };
const backToGames = () => h('button', { type: 'button', class: 'btn', onClick: () => sendGame('close') }, 'Back to games');

const SWATCH = { chess: ['wht', 'blk'], connect4: ['red', 'yel'], reversi: ['blk', 'wht'], checkers: ['lt', 'dk'], dots: ['s0', 's1'], tictactoe: ['x', 'o'] };
const VALUE = { p: 1, n: 3, b: 3, r: 5, q: 9 };
/** Chess: the men this side has captured, and how far ahead it is. */
function captured(g, s) {
  const count = (side) => { const m = { p: 0, n: 0, b: 0, r: 0, q: 0 }; for (const c of g.state.fen.split(' ')[0]) { const l = c.toLowerCase(); if (l in m && (side === 0) === (c !== l)) m[l]++; } return m; };
  const full = { p: 8, n: 2, b: 2, r: 2, q: 1 };
  const theirs = count(1 - s), mine = count(s);
  const lead = Object.keys(VALUE).reduce((t, k) => t + VALUE[k] * (mine[k] - theirs[k]), 0);
  const taken = ['q', 'r', 'b', 'n', 'p'].flatMap((k) => Array(Math.max(0, full[k] - theirs[k])).fill(k));
  return h('span', { class: `gm-taken pc ${s === 0 ? 'b' : 'w'}`, title: 'Captured' }, ...taken.map((k) => man(k)), lead > 0 ? h('b', null, `+${lead}`) : '');
}

function gameView() {
  const g = R.game;
  const me = mySeat();
  const ch = track(g);
  if (g.party) return partyView(g, me, { paint, ch, after, confirmButton, askRoom, backToGames, rules: rulesCard });
  const playing = g.status === 'playing';
  const over = g.status === 'over';
  const winner = over && g.result ? g.result.winner : null;
  const seat = (s, area) => h('div', { class: `gm-seat ${area}${playing && g.turn === s ? ' turn' : ''}${me === s ? ' me' : ''}${winner === s ? ' won' : ''}` },
    h('i', { class: `gm-chip ${SWATCH[g.kind][s]}`, 'aria-hidden': 'true' }, g.kind === 'tictactoe' ? mark(s ? 'O' : 'X') : ''),
    h('span', { class: 'gm-who' },
      g.seats[s] ? h('strong', null, `${who(g, s)}${me === s ? ' (you)' : ''}`) : h('strong', { class: 'muted' }, 'Empty seat'),
      h('span', { class: 'gm-seatlabel' }, g.labels[s])),
    g.kind === 'chess' && g.state.history.length ? captured(g, s) : '',
    playing && g.turn === s && me !== s ? h('span', { class: 'gm-think', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')) : '',
    g.wins[s] ? h('span', { class: 'gm-wins' }, `${g.wins[s]} win${g.wins[s] > 1 ? 's' : ''}`) : '',
    !g.seats[s] ? h('button', { type: 'button', class: 'btn btn-primary', disabled: me >= 0, hidden: me >= 0, onClick: () => sendGame('sit', { seat: s }).then((r) => r && r.ok === false && toast(r.message || 'Could not sit down.')) }, 'Sit here') : '',
    botRemove(g, s));

  const controls = h('div', { class: 'gm-controls' });
  if (playing && me >= 0) {
    if (g.drawOffer != null && g.drawOffer !== me) controls.append(h('span', { class: 'gm-ask' }, h('span', null, `${who(g, g.drawOffer)} offers a draw`),
      h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('draw_answer', { accept: true }) }, 'Accept'),
      h('button', { type: 'button', class: 'btn', onClick: () => sendGame('draw_answer', { accept: false }) }, 'Decline')));
    if (g.kind === 'chess' && g.drawOffer == null && G.ask !== 'resign') controls.append(h('button', { type: 'button', class: 'btn', onClick: () => { sendGame('draw'); toast('Draw offered.'); } }, 'Offer draw'));
    if (g.drawOffer === me) controls.append(h('span', { class: 'muted small' }, 'Draw offered, waiting for an answer'));
    controls.append(confirmButton('resign', 'Resign', 'Give up this game?', 'Yes, resign', () => sendGame('resign')));
  }
  if (over && me >= 0) controls.append(h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('rematch') }, 'Rematch'));
  if (!playing) controls.append(backToGames());
  if (g.status === 'waiting' && me >= 0) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('stand') }, 'Leave seat'));

  const bottom = me === 1 ? 1 : 0;                    // my side is at the bottom; spectators see White at the bottom
  const hist = g.kind === 'chess' && g.state.history.length ? h('ol', { class: 'gm-hist', 'aria-label': 'Moves' }, ...pairs(g.state.history)) : '';
  const sc = g.state.score;
  const score = g.kind === 'reversi' || g.kind === 'dots' ? h('div', { class: `gm-score ${g.kind}` },
    h('span', null, `${g.labels[0]} ${sc[0]}`), h('i', { 'aria-hidden': 'true' }, h('b', { style: `flex-grow:${sc[0]}` }), h('b', { style: `flex-grow:${sc[1]}` })), h('span', null, `${g.labels[1]} ${sc[1]}`)) : '';
  const waiting = g.status === 'waiting' ? h('div', { class: 'gm-over' }, h('div', { class: 'gm-box' },
    h('strong', null, me >= 0 ? 'Who are you playing?' : 'Take a seat to play'),
    h('p', { class: 'muted small' }, me >= 0 ? 'Anyone in the room can take the other seat.' : 'Everybody else can watch.'),
    me >= 0 ? h('button', { type: 'button', class: 'btn btn-primary', onClick: () => askRoom(g) }, 'Ask in the chat') : '',
    botControls(g))) : '';
  return h('div', { class: `gm-play gm-table k-${g.kind}` },
    seat(1 - bottom, 'top'),
    h('div', { class: 'gm-boardwrap' }, BOARDS[g.kind](g, me, ch), G.promo ? promoPicker(me) : waiting, winner != null && winner === me && ch.elapsed < 4000 ? confetti(['#ff3366', '#ffd23f', '#55d6e8', '#3fb268']) : ''),
    seat(bottom, 'bottom'),
    h('div', { class: 'gm-side' }, h('div', { class: `gm-status${playing && g.turn === me ? ' mine' : ''}`, role: 'status', 'aria-live': 'polite' }, statusLine(g, me)), controls, score, hist, rulesCard(g)));
}

function rulesCard(g, always = false) {
  if (!G.rules && !always) return '';
  return h('div', { class: 'gm-rules' }, h('strong', null, 'How to play'), h('ul', null, ...(RULES[g.kind] || []).map((x) => h('li', null, x))));
}

function pairs(hist) {
  const out = [];
  for (let i = 0; i < hist.length; i += 2) out.push(h('li', null, h('span', null, hist[i]), h('span', null, hist[i + 1] || '')));
  return out;
}

function lobbyView() {
  const card = ([kind, title, text]) => h('button', { type: 'button', class: 'gm-card', onClick: () => start(kind) }, picture(kind), h('strong', null, title), h('span', { class: 'muted small' }, text));
  const minutes = h('select', { class: 'field slim', 'aria-label': 'Lichess time control' },
    ...[['1+0', 'Bullet 1+0'], ['3+0', 'Blitz 3+0'], ['5+3', 'Blitz 5+3'], ['10+0', 'Rapid 10+0'], ['15+10', 'Rapid 15+10'], ['30+0', 'Classical 30+0']].map(([v, t]) => h('option', { value: v, selected: v === '10+0' }, t)));
  const lichessOut = h('div', { class: 'gm-lichess-out' });
  paintLichess(lichessOut);
  const make = h('button', { type: 'button', class: 'btn btn-primary', onClick: async () => {
    if (G.busy) return;
    G.busy = true; make.disabled = true;
    const [m, i] = minutes.value.split('+').map(Number);
    try { G.lichess = await apiPost('/api/game/lichess', { minutes: m, increment: i }); }
    catch (err) { G.lichess = null; toast(err?.message || 'Lichess could not be reached. Try again in a moment.'); }
    G.busy = false; make.disabled = false;
    paintLichess(lichessOut);
  } }, 'Create Lichess game');
  const site = (name, text, url, chat, open = 'Open') => h('div', { class: 'gm-ext' },
    h('div', { class: 'gm-exttext' }, h('strong', null, name), h('div', { class: 'muted small' }, text)),
    h('div', { class: 'gm-row' },
      h('a', { class: 'btn', href: url, target: '_blank', rel: 'noopener noreferrer' }, open),
      h('button', { type: 'button', class: 'btn', onClick: () => { sendChat(chat); toast('Posted in the room chat.'); } }, 'Tell the room')));
  return h('div', { class: 'gm-lobby' },
    h('h2', null, 'Pick a game'), h('p', { class: 'muted' }, 'It opens for everyone in the room. Play a friend or the computer; the rest can watch.'),
    h('h3', null, 'For two'),
    h('div', { class: 'gm-cards' }, ...BUILTIN.map(card)),
    h('h3', null, 'Party games'),
    h('div', { class: 'gm-cards' }, ...SOCIAL.map(card)),
    h('h3', null, 'Board games for the whole room'),
    h('div', { class: 'gm-cards table' }, ...TABLE.map(card)),
    h('h3', null, 'On other sites'), h('p', { class: 'muted small' }, 'These open in their own tab. Share the invite link they give you in the chat.'),
    h('div', { class: 'gm-exts' },
      h('div', { class: 'gm-ext wide' }, h('div', { class: 'gm-exttext' }, h('strong', null, 'Lichess'), h('div', { class: 'muted small' }, 'Free, no account needed. You get one link per colour: open yours, send the other.')),
        h('div', { class: 'gm-row' }, minutes, make), lichessOut),
      site('Chess.com', 'Create a friend challenge there, then paste its link here.', 'https://www.chess.com/play/online/friend', 'Chess.com: https://www.chess.com/play/online/friend  (make a challenge and paste the invite link here)', 'Open Chess.com'),
      ...PARTY.map(([t, url, text]) => site(t, text, url, `Let's play ${t}: ${url}`))),
    h('button', { type: 'button', class: 'btn gm-more', onClick: () => { closeGames(); openDiscover('web'); } }, 'Browse free browser games'));
}

function paintLichess(out) {
  out.replaceChildren();
  const l = G.lichess;
  if (!l) return;
  const row = (label, url) => h('div', { class: 'gm-row wrap' }, h('strong', null, label),
    h('a', { class: 'btn btn-primary', href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open'),
    h('button', { type: 'button', class: 'btn', onClick: () => { sendChat(`Lichess game (${l.clock}) — you play ${label.replace(' link', '')}: ${url}`); toast('Posted in the room chat.'); } }, 'Send to room'));
  out.append(h('div', { class: 'gm-lichess' }, row('White link', l.white), row('Black link', l.black), h('div', { class: 'muted small' }, 'Whoever opens a link takes that colour. Everybody else can watch from the game page.')));
}

function start(kind) { sendGame('start', { kind }).then((r) => r && r.ok === false && toast(r.message || 'Could not start the game.')); }

/** How to find the focused control again after everything was drawn anew. */
function focusKey(root) {
  const a = document.activeElement;
  if (!a || !root.contains(a)) return null;
  if (a.dataset?.k != null) return (r) => r.querySelector(`[data-k="${CSS.escape(a.dataset.k)}"]`);
  const label = a.getAttribute('aria-label'), text = a.textContent, tag = a.tagName;
  return (r) => [...r.querySelectorAll(tag)].find((x) => (label ? x.getAttribute('aria-label') === label : x.textContent === text));
}

function paint() {
  if (!G.built) return;
  const g = R.game;
  const find = focusKey(el.body);
  const view = `${g ? g.id : 'lobby'}:${g ? g.status : ''}`;
  const top = view === G.view ? el.body.scrollTop : 0;
  G.view = view;
  el.title.textContent = g ? g.title : 'Games';
  el.help.hidden = !g;
  el.help.classList.toggle('on', G.rules);
  el.help.setAttribute('aria-expanded', String(G.rules));
  after = [];
  el.body.classList.toggle('social', !!g?.social);
  if (g?.social) {                                                  // these keep their frame: somebody may be typing or drawing
    socialView(el.body, g, { confirmButton, askRoom, backToGames, rules: rulesCard, showRules: G.rules, asking: G.ask });
    return;
  }
  socialGone();
  el.body.replaceChildren(g ? gameView() : lobbyView());
  el.body.scrollTop = top;
  const hist = el.body.querySelector('.gm-hist');
  if (hist) { hist.scrollTop = hist.scrollHeight; hist.scrollLeft = hist.scrollWidth; }
  after.forEach((fn) => fn());
  if (find) {
    const again = find(el.body);
    if (again && !again.disabled) again.focus({ preventScroll: true }); else el.root.focus({ preventScroll: true });
  }
}

// ---------------------------------------------------------------- open / close --
/** Arrow keys walk over the squares of a board that has more than one square to choose from. */
function arrows(e) {
  const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
  const from = document.activeElement?.closest?.('.gm-boardwrap [data-k]');
  if (!step || !from) return false;
  const a = from.getBoundingClientRect();
  const mid = (b) => [b.left + b.width / 2, b.top + b.height / 2];
  const [x, y] = mid(a);
  let best = null, score = Infinity;
  for (const c of from.closest('.gm-boardwrap').querySelectorAll('[data-k]')) {
    if (c === from || c.disabled) continue;
    const [cx, cy] = mid(c.getBoundingClientRect());
    const along = (cx - x) * step[0] + (cy - y) * step[1], off = Math.abs((cx - x) * step[1]) + Math.abs((cy - y) * step[0]);
    if (along > 4 && along + off * 3 < score) { score = along + off * 3; best = c; }
  }
  best?.focus({ preventScroll: true });
  return true;
}

function onKey(e) {
  if (G.open && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !/^(INPUT|TEXTAREA)$/.test(e.target.tagName)) { if (socialUndo()) e.preventDefault(); return; }
  if (!G.open || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Escape') {                                   // first close what lies on top, then the games
    e.stopPropagation();
    if (G.promo || G.sel != null || G.ask || escapeParty()) { G.promo = null; G.sel = null; G.ask = null; paint(); } else closeGames();
    return;
  }
  if (arrows(e)) { e.preventDefault(); return; }
  if (e.key === ' ' && (document.activeElement === el.root || document.activeElement === document.body)) {     // space: roll the dice / end the turn
    const go = el.body.querySelector('[data-go]:not([disabled])');
    if (go) { e.preventDefault(); go.click(); }
  }
}

function build() {
  if (G.built) return;
  G.built = true;
  el.title = h('span', null, 'Games');
  el.close = h('button', { class: 'icon-btn', type: 'button', title: 'Close games (Esc)', 'aria-label': 'Close games', onClick: closeGames }, icon('x', 22));
  el.help = h('button', { class: 'btn gm-help', type: 'button', hidden: true, onClick: () => { G.rules = !G.rules; paint(); if (G.rules) el.body.querySelector('.gm-rules')?.scrollIntoView({ block: 'nearest' }); } }, 'Rules');
  el.body = h('div', { class: 'gm-body' });
  el.root = h('section', { id: 'games', class: 'board games', hidden: true, role: 'dialog', 'aria-label': 'Games', tabindex: '-1' },
    h('div', { class: 'board-top' }, h('strong', { class: 'board-title' }, icon('gamepad', 18), el.title), h('span', { class: 'spacer' }), el.help, el.close), el.body);
  document.body.append(el.root);
  window.addEventListener('keydown', onKey, true);
}

export function openGames() {
  if (!R.code) return;
  build();
  G.open = true; G.unseen = false;
  document.body.classList.add('board-open', 'games-open');      // board-open: same full-screen treatment as the whiteboard (hides page scroll, keeps the call dock reachable)
  el.root.hidden = false;
  emit('ui:drawer', 'none');
  emit('games:state');
  paint();
  el.root.focus({ preventScroll: true });
}

export function closeGames() {
  if (!G.open) return;
  G.open = false; G.sel = null; G.promo = null; G.ask = null;
  document.body.classList.remove('board-open', 'games-open');
  el.root.hidden = true;
  emit('games:state');
  document.getElementById('btnGames')?.focus({ preventScroll: true });
}

export const toggleGames = () => (G.open ? closeGames() : openGames());

let wired = false;
let wasMine = false;
export function initGames() {
  if (wired) return;
  wired = true;
  initSocial();
  on('room:game', (g) => {
    const lastKind = G.lastKind;
    G.lastKind = g?.id;
    if (!g || g.id !== lastKind) { G.sel = null; G.promo = null; G.ask = null; resetParty(); }
    if (g && g.status !== 'playing') G.ask = null;
    const mine = !!g && g.status === 'playing' && g.turn === g.seats.indexOf(R.mid);
    if (G.open) paint();
    else if (g && ((g.id !== lastKind && g.status !== 'over') || (mine && !wasMine))) { G.unseen = true; emit('games:state'); }     // a new game, or the others are waiting for me
    wasMine = mine;
    G.dragged = false;
  });
  on('room:left', () => { if (G.open) closeGames(); G.lichess = null; G.sel = null; G.promo = null; G.ask = null; G.unseen = false; emit('games:state'); });
}
export const gamesUnseen = () => !!G.unseen && !G.open;
