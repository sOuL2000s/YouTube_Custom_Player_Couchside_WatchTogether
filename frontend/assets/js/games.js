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
import { partyView } from './partygames.js';
import { botControls } from './botcontrols.js';
import { openDiscover } from './discover.js';

const G = { open: false, built: false, sel: null, promo: null, lichess: null, busy: false, lastKind: null, unseen: false };
let el = {};

export const gamesOpen = () => G.open;
const mySeat = () => (R.game ? R.game.seats.indexOf(R.mid) : -1);

const BUILTIN = [
  ['chess', 'Chess', 'Full rules, any two people in the room play, everybody else watches.'],
  ['connect4', 'Connect Four', 'Drop discs, line up four.'],
  ['tictactoe', 'Tic-Tac-Toe', 'The quick one.'],
  ['reversi', 'Reversi', 'Flip your opponent’s discs. Corners win games.'],
  ['checkers', 'Checkers', 'Forced captures, multi-jumps and kings.'],
  ['dots', 'Dots and Boxes', 'Draw lines, close boxes, go again.'],
];
const TABLE = [
  ['ludo', 'Ludo', '2–4 players. Roll a six to leave home, capture, race to finish.'],
  ['business', 'Business', '2–6 players. Buy Indian cities, collect rent, build, trade, bankrupt your friends.'],
  ['snakes', 'Snakes and Ladders', '2–4 players. Climb the ladders, dodge the snakes, land exactly on 100.'],
];
const PARTY = [
  ['Ludo and more (Gamezop)', 'https://www.gamezop.com/en/game/ludo-with-friends/SkhljT2fdgb', 'Ludo with a private room code. Opens in its own tab.'],
  ['Foony', 'https://foony.com/games/ludo', 'Ludo and many other games with invite links.'],
  ['CrazyGames with friends', 'https://www.crazygames.com/t/with-friends', 'Hundreds of games you can play together by sharing a link.'],
  ['skribbl.io', 'https://skribbl.io/', 'Draw and guess. Make a private room, share its link.'],
  ['Gartic Phone', 'https://garticphone.com/', 'Telephone with drawings. Best with 4+ people.'],
  ['Codenames', 'https://codenames.game/', 'Two teams, one-word clues.'],
  ['Cards (playingcards.io)', 'https://playingcards.io/', 'Any card game on a shared table.'],
];
const PIECES = { K: '♔', Q: '♕', R: '♖', B: '♗', N: '♘', P: '♙', k: '♚', q: '♛', r: '♜', b: '♝', n: '♞', p: '♟' };

// ------------------------------------------------------------------- boards --
function chessBoard(g, me) {
  const st = g.state;
  const flip = me === 1;
  const rows = st.fen.split(' ')[0].split('/').map((r) => [...r].flatMap((c) => (/\d/.test(c) ? Array(+c).fill('') : [c])));
  const legal = new Map();
  for (const u of st.legal) { const a = legal.get(u.slice(0, 2)) || []; a.push(u); legal.set(u.slice(0, 2), a); }
  const myTurn = g.status === 'playing' && g.turn === me;
  const files = 'abcdefgh';
  const board = h('div', { class: 'gm-chess', role: 'grid', 'aria-label': 'Chess board' });
  for (let vr = 0; vr < 8; vr++) {
    for (let vc = 0; vc < 8; vc++) {
      const r = flip ? 7 - vr : vr, c = flip ? 7 - vc : vc;
      const name = files[c] + (8 - r);
      const piece = rows[r][c];
      const targets = G.sel ? (legal.get(G.sel) || []).filter((u) => u.slice(2, 4) === name) : [];
      const cls = ['gm-sq', (r + c) % 2 ? 'dark' : 'light'];
      if (G.sel === name) cls.push('sel');
      if (targets.length) cls.push(piece ? 'cap' : 'dest');
      if (st.last && (st.last[0] === name || st.last[1] === name)) cls.push('last');
      if (st.check === name) cls.push('check');
      const b = h('button', { type: 'button', class: cls.join(' '), 'aria-label': `${name}${piece ? ' ' + piece : ''}`, disabled: !myTurn,
        onClick: () => clickSquare(name, piece, legal, targets) }, piece ? h('span', { class: piece === piece.toUpperCase() ? 'pc w' : 'pc b' }, PIECES[piece]) : '');
      board.append(b);
    }
  }
  return board;
}

function clickSquare(name, piece, legal, targets) {
  if (targets.length) {
    if (targets.length > 1) { G.promo = targets; paint(); return; }                // pawn promotion: pick a piece
    G.sel = null;
    play(targets[0]);
    return;
  }
  G.sel = legal.has(name) ? name : null;
  paint();
}

function play(move) {
  G.sel = null; G.promo = null;
  sendGame('move', { move }).then((res) => { if (res && res.ok === false && res.message) toast(res.message); });
  paint();
}

function promoPicker() {
  const names = { q: 'Queen', r: 'Rook', b: 'Bishop', n: 'Knight' };
  return h('div', { class: 'gm-promo', role: 'dialog', 'aria-label': 'Promote to' },
    ...G.promo.map((u) => h('button', { type: 'button', class: 'btn', onClick: () => play(u) }, names[u[4]] || u[4])),
    h('button', { type: 'button', class: 'btn', onClick: () => { G.promo = null; G.sel = null; paint(); } }, 'Cancel'));
}

function connectBoard(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const win = new Set((st.win || []).map(([r, c]) => `${r},${c}`));
  const board = h('div', { class: 'gm-c4', role: 'grid', 'aria-label': 'Connect Four board' });
  for (let c = 0; c < 7; c++) {
    const col = h('button', { type: 'button', class: 'gm-col', disabled: !myTurn || !st.legal.includes(c), 'aria-label': `Drop in column ${c + 1}`, onClick: () => play(c) });
    for (let r = 0; r < 6; r++) {
      const v = st.grid[r][c];
      const last = st.last && st.last[0] === r && st.last[1] === c;
      col.append(h('i', { class: `gm-disc ${v === 'R' ? 'red' : v === 'Y' ? 'yel' : ''}${win.has(`${r},${c}`) ? ' win' : ''}${last ? ' last' : ''}` }));
    }
    board.append(col);
  }
  return board;
}

function tttBoard(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const win = new Set(st.win || []);
  return h('div', { class: 'gm-ttt', role: 'grid', 'aria-label': 'Tic-Tac-Toe board' },
    ...st.cells.map((v, i) => h('button', { type: 'button', class: `gm-cell${win.has(i) ? ' win' : ''}`, disabled: !myTurn || v !== '.', 'aria-label': `Square ${i + 1} ${v === '.' ? 'empty' : v}`, onClick: () => play(i) }, v === '.' ? '' : v)));
}

function reversiBoard(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const legal = new Set(st.legal);
  return h('div', { class: 'gm-rev', role: 'grid', 'aria-label': 'Reversi board' },
    ...st.cells.map((v, i) => h('button', { type: 'button', class: `gm-rsq${st.last === i ? ' last' : ''}`, disabled: !myTurn || !legal.has(i), 'aria-label': `Square ${i + 1}`, onClick: () => play(i) },
      v === 'B' ? h('i', { class: 'gm-disc blk' }) : v === 'W' ? h('i', { class: 'gm-disc wht' }) : (myTurn && legal.has(i) ? h('i', { class: 'gm-hint' }) : ''))));
}

function checkersBoard(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const flip = me === 1;
  const targets = new Map();
  for (const [a, b] of st.legal) { if (!targets.has(a)) targets.set(a, []); targets.get(a).push(b); }
  const sel = G.sel != null && targets.has(G.sel) ? G.sel : (st.chain != null ? st.chain : null);
  const goto_ = sel != null ? new Set(targets.get(sel) || []) : new Set();
  const board = h('div', { class: 'gm-chk', role: 'grid', 'aria-label': 'Checkers board' });
  for (let rr = 0; rr < 8; rr++) {
    for (let cc = 0; cc < 8; cc++) {
      const r = flip ? 7 - rr : rr, c = flip ? 7 - cc : cc;
      const i = r * 8 + c;
      const p = st.board[i];
      const dark = (r + c) % 2 === 1;
      const mine = myTurn && targets.has(i);
      board.append(h('button', { type: 'button', class: `gm-ksq${dark ? ' dark' : ''}${sel === i ? ' sel' : ''}${goto_.has(i) ? ' to' : ''}`, disabled: !(dark && myTurn && (mine || goto_.has(i))), 'aria-label': `Square ${i + 1}`,
        onClick: () => { if (goto_.has(i)) { G.sel = null; play({ from: sel, to: i }); } else if (mine) { G.sel = i; paint(); } } },
        p !== '.' ? h('i', { class: `gm-pc ${p.toLowerCase() === 'w' ? 'lt' : 'dk'}${p === p.toUpperCase() ? ' king' : ''}` }) : (goto_.has(i) ? h('i', { class: 'gm-hint' }) : '')));
    }
  }
  return board;
}

function dotsBoard(g, me) {
  const st = g.state;
  const myTurn = g.status === 'playing' && g.turn === me;
  const S = 56, M = 16, R = st.rows, C = st.cols;
  const NS = 'http://www.w3.org/2000/svg';
  const mk = (tag, attrs) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const root = mk('svg', { viewBox: `0 0 ${C * S + 2 * M} ${R * S + 2 * M}`, class: 'gm-dots', role: 'group', 'aria-label': 'Dots and Boxes board' });
  const cols = ['#1e88e5', '#e53935'];
  st.owner.forEach((o, i) => { if (o >= 0) root.append(mk('rect', { x: M + (i % C) * S + 3, y: M + Math.floor(i / C) * S + 3, width: S - 6, height: S - 6, fill: cols[o], opacity: 0.35, rx: 6 })); });
  const line = (t, r, c, drawn) => {
    const x1 = M + c * S, y1 = M + r * S, x2 = t === 'h' ? x1 + S : x1, y2 = t === 'h' ? y1 : y1 + S;
    const last = st.last && st.last[0] === t && st.last[1] === r && st.last[2] === c;
    root.append(mk('line', { x1, y1, x2, y2, stroke: drawn ? (last ? '#fb8c00' : '#37474f') : '#cfd8dc', 'stroke-width': drawn ? 6 : 3, 'stroke-linecap': 'round' }));
    if (!drawn && myTurn) {
      const hit = mk('line', { x1, y1, x2, y2, stroke: 'transparent', 'stroke-width': 22, class: 'gm-dline', 'stroke-linecap': 'round' });
      hit.addEventListener('click', () => play({ t, r, c }));
      root.append(hit);
    }
  };
  for (let r = 0; r <= R; r++) for (let c = 0; c < C; c++) line('h', r, c, st.h[r][c]);
  for (let r = 0; r < R; r++) for (let c = 0; c <= C; c++) line('v', r, c, st.v[r][c]);
  for (let r = 0; r <= R; r++) for (let c = 0; c <= C; c++) root.append(mk('circle', { cx: M + c * S, cy: M + r * S, r: 5, fill: '#263238' }));
  return root;
}

const BOARDS = { chess: chessBoard, connect4: connectBoard, tictactoe: tttBoard, reversi: reversiBoard, checkers: checkersBoard, dots: dotsBoard };

// ------------------------------------------------------------------ the sheet --
function statusLine(g, me) {
  const label = (s) => `${g.labels[s]}${g.names[s] ? ` (${g.names[s]})` : ''}`;
  if (g.status === 'waiting') return me >= 0 ? 'Waiting for an opponent. Anyone in the room can take the other seat.' : 'Waiting for players. Take a seat to play.';
  if (g.status === 'over') {
    const r = g.result || {};
    const how = { checkmate: 'checkmate', stalemate: 'stalemate', insufficient: 'not enough pieces', repetition: 'repetition', fifty: '75-move rule', resigned: 'resignation',
      agreed: 'draw agreed', no_moves: 'no moves left', finished: 'game over', four: 'four in a row', three: 'three in a row', full: 'board full', count: 'on discs' }[r.reason] || r.reason;
    return r.winner == null ? `Draw — ${how}.` : `${label(r.winner)} wins — ${how}.`;
  }
  const extra = g.kind === 'reversi' && g.state.passed != null ? ` (${g.labels[g.state.passed]} had to pass)` : '';
  if (g.turn === me) return `Your turn${g.kind === 'chess' && g.state.check ? ' — you are in check' : ''}.${extra}`;
  return `${label(g.turn)} to move${extra}.`;
}

function gameView() {
  const g = R.game;
  const me = mySeat();
  if (g.party) return partyView(g, me, paint);
  const playing = g.status === 'playing';
  const over = g.status === 'over';
  const seat = (s) => h('div', { class: `gm-seat${g.status === 'playing' && g.turn === s ? ' turn' : ''}${me === s ? ' me' : ''}` },
    h('span', { class: 'gm-seatlabel' }, g.labels[s]),
    g.seats[s] ? h('strong', null, `${g.names[s] || memberName(g.seats[s])}${me === s ? ' (you)' : ''}`)
      : h('button', { type: 'button', class: 'btn btn-primary', disabled: me >= 0, onClick: () => sendGame('sit', { seat: s }).then((r) => r && r.ok === false && toast(r.message || 'Could not sit down.')) }, 'Sit here'),
    h('span', { class: 'muted small' }, g.wins[s] ? `${g.wins[s]} win${g.wins[s] > 1 ? 's' : ''}` : ''));

  const controls = h('div', { class: 'gm-controls' });
  if (playing && me >= 0) {
    controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('resign') }, 'Resign'));
    if (g.kind === 'chess' && g.drawOffer == null) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => { sendGame('draw'); toast('Draw offered.'); } }, 'Offer draw'));
    if (g.drawOffer != null && g.drawOffer !== me) controls.append(h('span', { class: 'gm-offer' }, 'Draw offered ',
      h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('draw_answer', { accept: true }) }, 'Accept'),
      h('button', { type: 'button', class: 'btn', onClick: () => sendGame('draw_answer', { accept: false }) }, 'Decline')));
    if (g.drawOffer === me) controls.append(h('span', { class: 'muted small' }, 'Draw offered, waiting…'));
  }
  if (over && me >= 0) controls.append(h('button', { type: 'button', class: 'btn btn-primary', onClick: () => sendGame('rematch') }, 'Rematch (swap sides)'));
  if (!playing) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('close') }, 'Back to games'));
  if (!playing) controls.append(botControls(g));
  if (!playing && me >= 0 && !over) controls.append(h('button', { type: 'button', class: 'btn', onClick: () => sendGame('stand') }, 'Leave seat'));

  const bottom = me === 1 ? 1 : 0;                    // my side is at the bottom; spectators see White at the bottom
  const board = BOARDS[g.kind](g, me);
  const hist = g.kind === 'chess' && g.state.history.length ? h('ol', { class: 'gm-hist', 'aria-label': 'Moves' }, ...pairs(g.state.history)) : '';
  const extraScore = g.kind === 'reversi' ? h('div', { class: 'muted small' }, `Black ${g.state.score[0]} — White ${g.state.score[1]}`)
    : g.kind === 'dots' ? h('div', { class: 'muted small' }, `Blue ${g.state.score[0]} — Red ${g.state.score[1]}`) : '';
  return h('div', { class: 'gm-play' },
    h('div', { class: 'gm-main' }, seat(1 - bottom), h('div', { class: 'gm-boardwrap' }, board, G.promo ? promoPicker() : ''), seat(bottom)),
    h('div', { class: 'gm-side' }, h('div', { class: 'gm-status', role: 'status', 'aria-live': 'polite' }, statusLine(g, me)), extraScore, controls, hist));
}

function pairs(hist) {
  const out = [];
  for (let i = 0; i < hist.length; i += 2) out.push(h('li', null, h('span', null, hist[i]), h('span', null, hist[i + 1] || '')));
  return out;
}

function lobbyView() {
  const builtin = BUILTIN.map(([kind, title, text]) => h('button', { type: 'button', class: 'gm-card', onClick: () => start(kind) }, h('strong', null, title), h('span', { class: 'muted small' }, text)));
  const table = TABLE.map(([kind, title, text]) => h('button', { type: 'button', class: 'gm-card', onClick: () => start(kind) }, h('strong', null, title), h('span', { class: 'muted small' }, text)));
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
  const chess = h('div', { class: 'gm-ext' },
    h('strong', null, 'Chess.com'),
    h('span', { class: 'muted small' }, 'Chess.com has no way for another site to create games. Open its friend-challenge page, make the game, and paste the invite link into the chat.'),
    h('div', { class: 'gm-row' },
      h('a', { class: 'btn', href: 'https://www.chess.com/play/online/friend', target: '_blank', rel: 'noopener noreferrer' }, 'Open Chess.com'),
      h('button', { type: 'button', class: 'btn', onClick: () => { sendChat('Chess.com: https://www.chess.com/play/online/friend  (make a challenge and paste the invite link here)'); toast('Posted in the room chat.'); } }, 'Tell the room')));
  const party = PARTY.map(([t, url, text]) => h('div', { class: 'gm-ext small-row' },
    h('div', null, h('strong', null, t), h('div', { class: 'muted small' }, text)),
    h('div', { class: 'gm-row' },
      h('a', { class: 'btn', href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open'),
      h('button', { type: 'button', class: 'btn', onClick: () => { sendChat(`Let's play ${t}: ${url}`); toast('Posted in the room chat.'); } }, 'Invite room'))));
  return h('div', { class: 'gm-lobby' },
    h('h3', null, 'Play here'), h('p', { class: 'muted small' }, 'Pick a game. The first person to start sits down; anyone else in the room can take the other seat or just watch.'),
    h('div', { class: 'gm-cards' }, ...builtin),
    h('h3', null, 'Board games for the whole table'), h('p', { class: 'muted small' }, 'Three to six people can sit down; everybody else watches. The person in the first seat starts the game.'),
    h('div', { class: 'gm-cards' }, ...table),
    h('h3', null, 'Lichess'), h('p', { class: 'muted small' }, 'Free, no account needed. You get one link per colour: open yours, send the other one to your friend.'),
    h('div', { class: 'gm-row' }, minutes, make), lichessOut,
    h('h3', null, 'Chess.com'), chess,
    h('button', { type: 'button', class: 'btn', onClick: () => { closeGames(); openDiscover('web'); } }, 'Browse free browser games (itch.io and more) and old classics'),
    h('h3', null, 'Other sites (open in their own tab)'), h('div', { class: 'gm-cards one' }, ...party));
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

function paint() {
  if (!G.built) return;
  el.title.textContent = R.game ? R.game.title : 'Games';
  el.body.replaceChildren(R.game ? gameView() : lobbyView());
}

// ---------------------------------------------------------------- open / close --
function build() {
  if (G.built) return;
  G.built = true;
  el.title = h('span', null, 'Games');
  el.close = h('button', { class: 'icon-btn', type: 'button', title: 'Close games (Esc)', 'aria-label': 'Close games', onClick: closeGames }, icon('x', 22));
  el.body = h('div', { class: 'gm-body' });
  el.root = h('section', { id: 'games', class: 'board games', hidden: true, role: 'dialog', 'aria-label': 'Games' },
    h('div', { class: 'board-top' }, h('strong', { class: 'board-title' }, icon('gamepad', 18), el.title), h('span', { class: 'spacer' }), el.close), el.body);
  document.body.append(el.root);
  window.addEventListener('keydown', (e) => { if (G.open && e.key === 'Escape') { e.stopPropagation(); closeGames(); } }, true);
}

export function openGames() {
  if (!R.code) return;
  build();
  G.open = true; G.unseen = false;
  document.body.classList.add('board-open');           // same full-screen treatment as the whiteboard (hides page scroll, keeps the call dock reachable)
  el.root.hidden = false;
  emit('ui:drawer', 'none');
  emit('games:state');
  paint();
  el.close.focus({ preventScroll: true });
}

export function closeGames() {
  if (!G.open) return;
  G.open = false; G.sel = null; G.promo = null;
  document.body.classList.remove('board-open');
  el.root.hidden = true;
  emit('games:state');
  document.getElementById('btnGames')?.focus({ preventScroll: true });
}

export const toggleGames = () => (G.open ? closeGames() : openGames());

let wired = false;
export function initGames() {
  if (wired) return;
  wired = true;
  on('room:game', (g) => {
    const lastKind = G.lastKind;
    G.lastKind = g?.id;
    if (!g || g.id !== lastKind) { G.sel = null; G.promo = null; }
    if (G.open) paint();
    else if (g && g.id !== lastKind && g.status !== 'over') { G.unseen = true; emit('games:state'); }
  });
  on('room:left', () => { if (G.open) closeGames(); G.lichess = null; G.sel = null; G.promo = null; G.unseen = false; emit('games:state'); });
}
export const gamesUnseen = () => !!G.unseen && !G.open;
