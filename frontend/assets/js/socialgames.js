// Party games for the whole room: Draw and Guess, Sketch Phone, Last Card, Word Agents, Dumb Charades and Imposter
// (see backend/social.py). The server sends each browser only what that person may know.
//
// Unlike the boards, these screens are not drawn anew on every update: somebody may be typing a guess or drawing a line
// while other people's news comes in. The frame stays, and slot() replaces only the parts whose content changed.
import { h, icon } from './util.js';
import { on } from './state.js';
import { R, sendGame, sendGameDraw, serverNow, memberName } from './room.js';
import { toast } from './toast.js';
import { picture as art, confetti, svg } from './gameart.js';
import { createPad, picture as drawing } from './drawpad.js';
import { botControls, botRemove, isBot } from './botcontrols.js';
import { remoteStreams, localStreams, toggleCam } from './rtc.js';

export const SOCIAL = [
  ['draw', 'Draw and Guess', 'One draws, the rest race to guess'],
  ['charades', 'Dumb Charades', 'Act on camera or with emojis'],
  ['lastcard', 'Last Card', 'UNO-style, with computer players'],
  ['agents', 'Word Agents', 'Two teams, one-word clues'],
  ['phone', 'Sketch Phone', 'Write, draw, describe, laugh'],
  ['imposter', 'Imposter', 'One of you does not know the word'],
];
export const SOCIAL_RULES = {
  draw: ['One player picks a word and draws it. Everybody else types guesses.', 'The faster you guess, the more points. The artist scores for everyone who gets it.', 'No letters or numbers in the drawing.'],
  charades: ['One player picks a film or an action and acts it out on camera, without a word.', 'No camera? Give clues with emojis and signs instead.', 'Type your guess, or shout it in the call: the actor can tap your name.'],
  lastcard: ['Play a card with the same colour, number or symbol. If you cannot, draw one.', 'Wild cards let you choose the colour. Wild +4 is only allowed when you have nothing of the current colour.', 'Press "Last card!" before you play your second last card. If you forget, others can catch you: two extra cards.'],
  agents: ['Each team has a clue giver who sees which words belong to whom.', 'A clue is one word and a number: how many words it fits. The team may open one more than that.', 'Open the black word and you lose at once. First team to open all its words wins.'],
  phone: ['Everybody writes a sentence. The next player draws it, the one after describes the drawing, and so on.', 'At the end you look through every book together.'],
  imposter: ['Everybody sees the same secret word, except the imposter, who only sees the category.', 'Take turns saying something about the word. Do not make it too easy.', 'Then vote. A caught imposter can still steal the round by guessing the word.'],
};
const HUES = ['#e5484d', '#2f7fdb', '#2f9e5b', '#e09a12', '#9142b8', '#0f9d8f', '#e0569b', '#7d8f1e', '#5a63d6', '#c2622b', '#3a9ec2', '#7a6a86'];
const OPTION_TEXT = {
  rounds: ['Rounds'], laps: ['Clues each'], pages: ['Pages in a book'], hand: ['Cards to start with'],
  secs: ['Time', (v, kind) => (v ? `${v} s` : kind === 'agents' ? 'No limit' : 'Off')],
  hints: ['Letter hints', (v) => (v ? 'On' : 'Off')],
  stack: ['Pile up +2 and +4', (v) => (v ? 'Yes' : 'No')],
  words: ['Words', (v) => ({ mix: 'A mix', easy: 'Easy', hard: 'Hard', silly: 'Silly mixes', own: 'My own', hindi: 'Hindi films', bengali: 'Bengali films', english: 'English films', act: 'Actions', things: 'Animals, jobs' })[v]],
};
const EMOJI = '😀😂😍😎😭😡😱😴🤔🤫🤢🥶😇🤡👻💀👽🤖👶👦👧👨👩👴👵👮👷🤴👸🧙🧛🧜🧟🕺💃🏃🚶🧎👀👂👃👄👅💪👍👎👏🙏👊✋👉👈👆👇❤️💔💍👑🎩👓👗👠🐶🐱🐯🦁🐘🐵🐍🐟🦈🐦🦅🐝🐄🐎🍎🍌🍕🍔🍚☕🍺🎂🔥💧❄️☀️🌙⭐☁️🌈⚡🌊🌳🌹🏠🏰🏥🏫⛪🕌🚗🚌🚂✈️🚀🚢🚲📱💻📺📷🎬🎵🎸🥁⚽🏏🥊🏆💰💣🔫🔪🔑🚪🛏️🚿📖✏️⏰❌✅❓➕➖🔁⬆️⬇️⬅️➡️';
const emojis = () => ('Segmenter' in Intl ? [...new Intl.Segmenter('en', { granularity: 'grapheme' }).segment(EMOJI)].map((x) => x.segment) : [...EMOJI].filter((x) => x !== '\ufe0f'));
const SIGNS = { film: 'It is a film', one: '1st word', two: '2nd word', three: '3rd word', four: '4th word', short: 'Short word', long: 'Long word', sounds: 'Sounds like', opposite: 'The opposite', almost: 'Almost!', wrong: 'Wrong way' };

const el = (tag, cls, ...kids) => h(tag, cls ? { class: cls } : null, ...kids);
const button = (label, fn, cls = '', more = {}) => h('button', { type: 'button', class: `btn ${cls}`, onClick: fn, ...more }, label);
// A button that is replaced between pressing and letting go never gets its click. So a part with a finger on it waits.
let pressed = null, held = false, again = null;
document.addEventListener('pointerdown', (e) => { pressed = e.target; }, true);
for (const t of ['pointerup', 'pointercancel']) document.addEventListener(t, () => setTimeout(() => { pressed = null; if (held) { held = false; again?.(); } }, 0), true);

function slot(node, sig, build) {
  const key = typeof sig === 'string' ? sig : JSON.stringify(sig);
  if (node.__sig === key) return false;
  if (pressed && node.contains(pressed)) { held = true; return false; }
  node.__sig = key;
  const kids = [build()].flat(3).filter((x) => x != null && x !== false && x !== '');
  node.replaceChildren(...kids);
  node.hidden = !kids.length;
  return true;
}
const say = (r) => { if (r && r.ok === false && r.message) toast(r.message); return r; };
const move = (a, more = {}) => sendGame('move', { move: { a, ...more } }).then(say);
const op = (name, more = {}) => sendGame(name, more).then(say);
const nameOf = (g, s) => (g.seats[s] ? g.names[s] || memberName(g.seats[s]) : 'Somebody');
const me_ = (g) => g.seats.indexOf(R.mid);
const list = (names) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`);

// ------------------------------------------------- live drawing, kept while the sheet is closed --
let pad = null, padKey = '', outbox = [], sending = false;
async function pump() {
  if (sending) return;
  sending = true;
  while (outbox.length) {
    const key = padKey, ops = outbox.splice(0, 50);
    const r = await sendGameDraw(ops);
    if (padKey !== key) { outbox = []; break; }
    if (!r) break;                                                            // no connection: the snapshot after reconnecting puts it right
    await new Promise((f) => setTimeout(f, 45));
  }
  sending = false;
}
function thePad() {
  if (!pad) {
    pad = createPad({ onOp(o) {
      const last = outbox[outbox.length - 1];
      if (o.o === 'add' && (last?.o === 'add' || last?.o === 'new') && last.p.length + o.p.length <= 500) last.p.push(...o.p);
      else outbox.push({ ...o, ...(o.p ? { p: [...o.p] } : {}) });
      setTimeout(pump, 30);
    } });
  }
  return pad;
}
function syncPad(g) {
  if (g?.kind !== 'draw' || !g.state) return;
  const key = `${g.id}:${g.state.turnNo}`;
  if (key !== padKey) { padKey = key; outbox = []; thePad().set([]); }
  if (g.state.ink) { thePad().set(g.state.ink); outbox = []; }
}
export function initSocial() {
  on('room:game', syncPad);
  on('room:gdraw', (d) => { for (const o of d.ops || []) if (`${o.id}:${o.t}` === padKey) thePad().apply(o); });
}

// ------------------------------------------------------------------ the frame --
let F = null;                        // the mounted frame
let clock = null;

function frame(g) {
  const f = { id: g.id, kind: g.kind, over: el('div', 'sg-over'), body: el('div', 'sg-body'), data: {} };
  for (const k of ['players', 'head', 'act', 'feed', 'ctl', 'rules']) f[k] = el('div', `sg-${k}`);
  f.time = h('div', { class: 'sg-time', role: 'timer', hidden: true }, h('b'), h('i'));
  f.title = el('div', 'sg-title');
  f.head.append(f.title, f.time);
  f.stage = el('div', 'sg-stage', f.body, f.over);
  f.play = el('div', `sg k-${g.kind}`, f.players, f.head, f.stage, f.act, f.feed, f.ctl, f.rules);
  f.wait = el('div', 'sg-wait');
  f.root = el('div', 'sg-root', f.play, f.wait);
  return f;
}

/** Show the party game inside `host`. Called by games.js on every update. */
export function socialView(host, g, cx) {
  if (!F || F.id !== g.id || F.root.parentNode !== host) {
    F = frame(g);
    host.replaceChildren(F.root);
    host.scrollTop = 0;
  }
  const f = F, me = me_(g);
  f.g = g;
  again = () => { if (F === f && f.root.isConnected) socialView(host, f.g, cx); };
  syncPad(g);
  const waiting = g.status === 'waiting';
  if (f.wasWaiting !== waiting) { host.scrollTop = 0; f.wasWaiting = waiting; }
  f.play.hidden = waiting; f.wait.hidden = !waiting;
  if (waiting) waitingRoom(f, g, me, cx);
  else {
    f.play.classList.toggle('my-turn', g.status === 'playing' && g.turn === me);
    players(f, g, me);
    GAMES[g.kind](f, g, me, cx);
    controls(f, g, me, cx);
    slot(f.rules, String(cx.showRules), () => cx.rules(g));
  }
  clearInterval(clock);
  clock = setInterval(tick, 200);
  tick();
}
export function socialGone() { clearInterval(clock); clock = null; F = null; again = null; }

const GRACE = { phone: 3000 };
function tick() {
  if (!F?.root.isConnected) return;
  const f = F, g = f.g;
  const left = g.ends ? g.ends - (GRACE[g.kind] || 0) - serverNow() : null;
  f.time.hidden = left == null || g.status !== 'playing';
  if (left != null) {
    const s = Math.max(0, Math.ceil(left / 1000));
    if (f.time.firstChild.textContent !== String(s)) f.time.firstChild.textContent = s;
    const part = Math.max(0, Math.min(1, left / (g.span * 1000 - (GRACE[g.kind] || 0))));
    f.time.style.setProperty('--p', part.toFixed(3));
    f.time.classList.toggle('low', s <= 10);
  }
  f.onTick?.(left);
}

function chip(g, s, me, { value = '', tag = '', cls = '', color = HUES[s] } = {}) {
  return h('div', { class: `sg-chip ${cls}${s === me ? ' me' : ''}`, style: `--c:${color}` }, el('i'), el('span', 'sg-name', s === me ? `${nameOf(g, s)} (you)` : nameOf(g, s)), tag, value !== '' ? el('b', '', value) : '');
}

function players(f, g, me) {
  const st = g.state;
  if (g.kind === 'agents') { f.players.hidden = true; return; }
  const seats = g.seats.map((m, s) => (m ? s : -1)).filter((s) => s >= 0);
  const scores = st.scores;
  const order = scores ? [...seats].sort((a, b) => scores[b] - scores[a] || a - b) : seats;
  const shown = order.map((s) => {
    const o = { value: scores ? scores[s] ?? 0 : '', cls: '', tag: '' };
    if (g.kind === 'draw' || g.kind === 'charades') {
      if (g.status === 'playing' && s === st.actor) { o.cls = 'turn'; o.tag = [g.kind === 'draw' ? 'pencil' : 'video', g.kind === 'draw' ? 'drawing' : 'acting']; }
      else if (st.got.includes(s)) { o.cls = 'ok'; o.tag = ['check', 'got it']; }
    } else if (g.kind === 'lastcard') {
      o.value = st.counts[s] ?? '';
      if (g.status === 'playing' && g.turn === s) o.cls = 'turn';
      if (st.counts[s] === 1) o.cls += ' hot';
    } else if (g.kind === 'phone') {
      if (g.phase === 'make' && st.done.includes(s)) { o.cls = 'ok'; o.tag = ['check', 'done']; }
    } else if (g.kind === 'imposter') {
      if (g.phase === 'clue' && st.queue[0] === s) o.cls = 'turn';
      else if (g.phase === 'vote' && st.voted.includes(s)) o.tag = ['check', 'voted'];
    }
    return [s, o];
  });
  slot(f.players, [shown, g.seats.map((m, s) => (m ? nameOf(g, s) : 0)), me], () => shown.map(([s, o]) => chip(g, s, me, { ...o, tag: o.tag ? h('span', { class: 'sg-tag', title: o.tag[1], 'aria-label': o.tag[1] }, icon(o.tag[0], 14)) : '' })));
}

function controls(f, g, me, cx) {
  slot(f.ctl, [g.status, me >= 0, cx.asking, g.late, g.host === me], () => {
    if (g.status === 'over') return [me >= 0 ? button('Play again', () => op('rematch'), 'btn-primary') : '', cx.backToGames()];
    if (me >= 0) return cx.confirmButton('leave', 'Leave game', 'Leave this game?', 'Yes, leave', () => op('resign'));
    return g.late ? button('Join this game', () => op('sit'), 'btn-primary') : el('span', 'muted small', 'You are watching. You can join the next game.');
  });
}

/** Everything about the result of a scored game. */
function podium(g, title) {
  const st = g.state;
  const seats = g.seats.map((m, s) => (m ? s : -1)).filter((s) => s >= 0).sort((a, b) => (st.scores[b] || 0) - (st.scores[a] || 0));
  const w = g.result?.winners || [];
  return el('div', 'sg-box', el('strong', '', title || (w.length ? `${list(w.map((s) => nameOf(g, s)))} ${w.length > 1 ? 'win' : 'wins'}!` : 'Game over')),
    h('ol', { class: 'sg-podium' }, ...seats.map((s) => h('li', { class: w.includes(s) ? 'win' : '' }, h('span', null, nameOf(g, s)), h('b', null, st.scores[s] || 0)))));
}
const cheer = (g, me) => (g.result?.winners?.includes(me) ? confetti(['#ff3366', '#ffd23f', '#55d6e8', '#3fb268']) : '');

// ------------------------------------------------------------- before the start --
function waitingRoom(f, g, me, cx) {
  const w = f.wait;
  if (!w.firstChild) {
    for (const k of ['pic', 'info', 'seats', 'opts', 'own', 'go', 'more', 'rules']) { w[`_${k}`] = el('div', `sg-w-${k}`); w.append(w[`_${k}`]); }
    slot(w._pic, g.kind, () => art(g.kind));
  }
  const seated = g.seats.filter(Boolean).length;
  const host = me >= 0 && g.host === me;
  const hostName = g.host != null ? nameOf(g, g.host) : '';
  const short = seated < g.min;
  slot(w._info, [me < 0, seated, host, hostName], () => [el('div', 'gm-status', me < 0 ? 'Join in' : short ? `${g.min - seated} more ${g.min - seated > 1 ? 'players' : 'player'} needed` : host ? 'Ready when you are' : `Waiting for ${hostName} to start`),
    el('p', 'muted small', `${g.min} to ${g.max} players. Everybody in the room can join${g.late ? ', also later' : ''}.`)]);
  const names = g.seats.map((m, s) => (m ? nameOf(g, s) : 0));
  slot(w._seats, [names, me, g.state, seated], () => {
    const join = me < 0 && seated < g.max ? button('Join the game', () => op('sit'), 'btn-primary btn-lg sg-join') : '';
    if (g.kind === 'agents') return [teams(g, me), join];
    return [el('div', 'sg-people', ...g.seats.map((m, s) => (m ? chip(g, s, me, { tag: botRemove(g, s), value: g.wins[s] ? `${g.wins[s]} won` : '' }) : ''))), join];
  });
  slot(w._opts, [host, g.opts, g.custom], () => Object.entries(g.choices).map(([k, vals]) => {
    const [label, fmt = String] = OPTION_TEXT[k];
    const show = (v) => fmt(v, g.kind);
    if (!host) return el('div', 'sg-opt', el('span', '', label), el('b', '', show(g.opts[k])));
    return h('label', { class: 'sg-opt' }, el('span', '', label), h('select', { class: 'field slim', 'aria-label': label, onChange: (e) => op('options', { options: { [k]: vals[e.target.selectedIndex] } }) }, ...vals.map((v) => h('option', { selected: v === g.opts[k] }, show(v)))));
  }));
  slot(w._own, [host && g.canCustom, host ? '' : g.custom], () => {
    if (!g.canCustom) return '';
    if (!host) return g.custom ? el('p', 'muted small', `${nameOf(g, g.host)} added ${g.custom} words.`) : '';
    const note = el('span', 'muted small');
    const box = h('textarea', { class: 'field', rows: 2, 'aria-label': 'Your own words', placeholder: 'Add your own words, with commas between them' });
    box.value = g.customText || '';
    const save = () => op('options', { options: { custom: box.value } }).then((r) => { if (r?.ok) note.textContent = r.game.custom ? `${r.game.custom} words saved. Choose “My own” to play only with these.` : ''; });
    let t; box.addEventListener('input', () => { clearTimeout(t); t = setTimeout(save, 700); });
    return [box, note];
  });
  slot(w._go, [host, short, seated, g.bots && seated < g.max], () => [g.bots && me >= 0 ? botControls(g, 'Add a computer player') : '',
    host ? button(short ? `Start (needs ${g.min} players)` : 'Start the game', () => op('begin'), 'btn-primary btn-lg gm-go', { disabled: short }) : '']);
  slot(w._more, [me >= 0], () => [me >= 0 ? button('Ask in the chat', () => cx.askRoom(g)) : '', me >= 0 ? button('Leave seat', () => op('stand')) : '', cx.backToGames()]);
  slot(w._rules, g.kind, () => cx.rules(g, true));
}

function teams(g, me) {
  const st = g.state;
  const host = me === g.host;
  return el('div', 'sg-teams', ...[0, 1].map((t) => {
    const side = g.seats.map((m, s) => (m && st.team[s] === t ? s : -1)).filter((s) => s >= 0);
    const mine = me >= 0 && st.team[me] === t;
    return el('div', `sg-team t${t}`, el('strong', '', t ? 'Blue team' : 'Red team'),
      ...side.map((s) => el('div', 'sg-member', el('span', '', `${nameOf(g, s)}${s === me ? ' (you)' : ''}`), st.lead[t] === s ? el('em', '', 'gives clues') : '')),
      me < 0 ? '' : mine ? button(st.lead[t] === me ? 'Guess instead' : 'Give the clues', () => move('team', { t, lead: st.lead[t] !== me }), '', { disabled: st.lead[t] === me && side.length < 2 }) : button('Switch to this team', () => move('team', { t })));
  }), host ? button('Mix the teams', () => move('mix'), 'sg-mix') : '');
}

// ------------------------------------------------------------- guessing by typing --
function guessForm(placeholder, send, { label = 'Guess', max = 80 } = {}) {
  const input = h('input', { class: 'field', type: 'text', maxlength: max, placeholder, 'aria-label': placeholder, autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'send' });
  return h('form', { class: 'sg-form', onSubmit: (e) => { e.preventDefault(); const v = input.value.trim(); if (!v) return; send(v, input); } }, input, h('button', { type: 'submit', class: 'btn btn-primary' }, label));
}

function feed(f, g) {
  const box = f.feed;
  if (!box.classList.contains('live')) { box.classList.add('live'); box.setAttribute('role', 'log'); box.setAttribute('aria-label', 'Guesses'); }
  const items = [...g.state.feed].reverse();                                  // newest first: right under the input, always in sight
  slot(box, [items.map((x) => x.n + x.k), g.state.turnNo], () => items.map((x) => {
    const n = h('b', { style: `--c:${HUES[x.seat]}` }, x.name);
    if (x.k === 'got') return el('p', 'got', n, ' guessed it!');
    if (x.k === 'close') return el('p', 'near', `“${x.text}” is close!`);
    return h('p', { class: x.k === 'secret' ? 'secret' : '', title: x.k === 'secret' ? 'Only those who know the word can read this' : null }, n, ' ', x.text);
  }));
}

function wordLine(f, g, me, verb) {
  const st = g.state;
  const mine = me >= 0 && me === st.actor;
  slot(f.title, [g.phase, st.word, st.mask, st.actor, st.round, mine, st.category], () => {
    const sub = el('small', '', `Round ${st.round} of ${st.rounds}${st.category && g.phase === 'play' ? `, ${st.category}` : ''}`);
    if (g.status === 'over') return [el('strong', '', 'Final score')];
    if (g.phase === 'pick') return [el('strong', '', mine ? 'Pick a word' : `${nameOf(g, st.actor)} is choosing`), sub];
    if (st.word) return [el('strong', 'sg-word', mine && g.phase === 'play' ? el('span', 'muted', `${verb} `) : '', st.word), sub];
    const words = [[]];
    (st.mask || []).forEach((c) => { if (c === ' ') words.push([]); else words[words.length - 1].push(c); });
    return [h('strong', { class: 'sg-mask', 'aria-label': `${words.map((x) => x.length).join(' and ')} letters` }, ...words.map((x) => el('span', '', ...x.map((c) => h('i', { class: c ? 'on' : '' }, c || '\u00a0')), h('sub', null, x.length)))), sub];
  });
}

function stageOver(f, g, me, { choosing }) {
  const st = g.state;
  slot(f.over, [g.phase, st.choices, st.turnNo, g.phase === 'reveal' ? [st.gain, st.word] : 0, g.status === 'over' ? [st.scores, g.result] : 0], () => {
    if (g.phase === 'pick') {
      if (st.choices) return el('div', 'sg-box', el('strong', '', choosing), ...st.choices.map((w, i) => h('button', { type: 'button', class: 'sg-choice', onClick: () => move('pick', { i }) }, w, st.kinds?.[i] ? el('small', '', st.kinds[i]) : '')));
      return el('div', 'sg-box', el('strong', '', `${nameOf(g, st.actor)} is choosing a word`), el('p', 'muted small', 'Get ready to guess.'));
    }
    if (g.phase === 'reveal') {
      const gains = Object.entries(st.gain).sort((a, b) => b[1] - a[1]);
      return el('div', 'sg-box', el('p', 'muted small', 'The word was'), el('strong', 'sg-answer', st.word), gains.length ? el('ol', 'sg-podium', ...gains.map(([s, p]) => h('li', null, h('span', null, nameOf(g, s)), h('b', null, `+${p}`)))) : el('p', '', 'Nobody got it this time.'));
    }
    return g.status === 'over' ? [podium(g), cheer(g, me)] : '';
  });
}

function guesser(f, g, me) {
  const st = g.state;
  const knows = st.got.includes(me);
  slot(f.act, ['guess', me >= 0, knows, st.turnNo, g.status], () => {
    if (me < 0 || g.status !== 'playing') return '';
    return guessForm(knows ? 'You got it! Chat with the others who know' : 'Type your guess', (text, input) => { input.value = ''; move('guess', { text }); }, { label: knows ? 'Send' : 'Guess' });
  });
}

function drawView(f, g, me) {
  const st = g.state, p = thePad();
  const mine = me >= 0 && me === st.actor && g.phase === 'play';
  if (f.body.firstChild !== p.canvas) f.body.replaceChildren(p.canvas);
  p.edit(mine);
  p.canvas.setAttribute('aria-label', mine ? 'Your drawing' : `Drawing by ${nameOf(g, st.actor)}`);
  wordLine(f, g, me, 'Draw');
  stageOver(f, g, me, { choosing: 'What do you want to draw?' });
  if (me >= 0 && me === st.actor && g.status === 'playing') slot(f.act, ['tools', g.phase], () => (g.phase === 'play' ? [p.tools, button('Skip this word', () => move('skip'), 'sg-skip')] : ''));
  else guesser(f, g, me);
  feed(f, g);
}

function charadesView(f, g, me) {
  const st = g.state;
  const mine = me >= 0 && me === st.actor && g.phase === 'play';
  if (!f.data.video) {
    f.data.video = h('video', { class: 'sg-video', autoplay: true, playsinline: true, muted: true });
    f.data.video.muted = true;
    f.data.hint = el('div', 'sg-nocam'); f.data.clues = h('div', { class: 'sg-clues', role: 'log', 'aria-label': 'Clues' });
    f.body.append(f.data.video, f.data.hint, f.data.clues);
  }
  f.onTick = () => {
    const mid = g.seats[st.actor];
    const own = mid === R.mid;
    const cam = R.members.find((m) => m.mid === mid)?.media?.cam;
    const stream = mid && !isBot(mid) && (own ? localStreams().camStream : cam ? remoteStreams(mid).camStream : null);
    const live = !!stream && stream.getVideoTracks().some((t) => t.readyState === 'live');
    if (live && f.data.video.srcObject !== stream) { f.data.video.srcObject = stream; f.data.video.play().catch(() => {}); }
    if (!live && f.data.video.srcObject) f.data.video.srcObject = null;
    f.data.video.hidden = !live;
    f.data.video.classList.toggle('own', own);
    slot(f.data.hint, [live, own, st.actor, g.status, F.g.state.clues.length > 0], () => (live || g.status === 'over' ? '' : own
      ? [el('p', '', 'Turn on your camera to act it out, or use the emojis below.'), button([icon('video', 18), 'Turn on camera'], () => toggleCam(), 'btn-primary')]
      : F.g.state.clues.length ? '' : el('p', '', `${nameOf(g, st.actor)} has no camera on. Watch for emoji clues.`)));
  };
  slot(f.data.clues, st.clues, () => st.clues.map((c) => (c.e ? el('span', 'e', c.e) : el('span', 's', SIGNS[c.s]))));
  wordLine(f, g, me, 'Act:');
  stageOver(f, g, me, { choosing: 'What will you act out?' });
  if (me >= 0 && me === st.actor && g.status === 'playing') {
    slot(f.act, ['actor', mine], () => {
      if (!mine) return '';
      const right = el('div', 'sg-award');
      f.data.right = right;
      return [right, el('div', 'sg-signs', ...Object.entries(SIGNS).map(([k, t]) => h('button', { type: 'button', onClick: () => move('sign', { s: k }) }, t))),
        h('div', { class: 'sg-emoji', role: 'group', 'aria-label': 'Emoji clues' }, ...emojis().map((x) => h('button', { type: 'button', onClick: () => move('emoji', { e: x }) }, x))),
        el('div', 'gm-row', button('Clear the clues', () => move('wipe')), button('Skip this one', () => move('skip')))];
    });
    if (mine && f.data.right) {
      const open = g.seats.map((m, s) => (m && s !== me && !st.got.includes(s) ? s : -1)).filter((s) => s >= 0);
      slot(f.data.right, [open, st.turnNo], () => [el('span', 'muted small', 'Someone said it aloud? Tap who:'), ...open.map((s) => button(nameOf(g, s), () => move('award', { seat: s })))]);
    }
  } else guesser(f, g, me);
  feed(f, g);
}

// ------------------------------------------------------------------ Last Card --
const SUIT = { r: ['Red', 'M12 4 21 20H3z'], g: ['Green', 'M4 4h16v16H4z'], b: ['Blue', 'M12 2.5a9.5 9.5 0 1 0 .01 0z'], y: ['Yellow', 'M12 2 22 12 12 22 2 12z'] };
const FACE = { skip: ['Skip', 'M12 3a9 9 0 1 0 .01 0zM5.7 5.7l12.6 12.6'], rev: ['Reverse', 'M7 4v13m0 0-4-4m4 4 4-4M17 20V7m0 0-4 4m4-4 4 4'] };
const mark = (c) => svg('svg', { viewBox: '0 0 24 24', 'aria-hidden': 'true' }, svg('path', { d: SUIT[c][1], fill: 'currentColor' }));
export const cardName = (c) => (c.c === 'w' ? (c.v === '+4' ? 'Wild plus four' : 'Wild') : `${SUIT[c.c][0]} ${FACE[c.v]?.[0].toLowerCase() || c.v}`);
function card(c, { tag = 'span', color, ...attrs } = {}) {
  const face = FACE[c.v] ? svg('svg', { viewBox: '0 0 24 24', class: 'sym', 'aria-hidden': 'true' }, svg('path', { d: FACE[c.v][1], fill: 'none', stroke: 'currentColor', 'stroke-width': 3, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }))
    : c.v === 'wild' ? el('span', 'four', ...['r', 'b', 'y', 'g'].map((x) => el('i', `c-${x}`))) : c.v;
  return h(tag, { ...attrs, class: `lc c-${c.c}${color && c.c === 'w' ? ` as-${color}` : ''} ${attrs.class || ''}`, 'aria-label': cardName(c) }, el('em', '', c.v === 'wild' ? '' : FACE[c.v] ? '' : c.v), el('b', c.v.length > 1 && !FACE[c.v] && c.v !== 'wild' ? 'two' : '', face), c.c !== 'w' ? el('u', '', mark(c.c)) : '');
}
function lastCardView(f, g, me) {
  const st = g.state;
  const mine = g.status === 'playing' && g.turn === me;
  if (!f.data.table) { f.data.table = el('div', 'lc-table'); f.data.hand = h('div', { class: 'lc-hand', role: 'group', 'aria-label': 'Your cards' }); f.body.append(f.data.table, f.data.hand); }
  const L = st.last;
  const who = L ? (L.seat === me ? 'You' : L.name) : '';
  const victim = (s) => (s === me ? 'you' : nameOf(g, s));
  const news = !L ? 'The first card is on the table.' : L.what === 'play' ? `${who} played ${cardName(L.card).toLowerCase()}${L.card.c === 'w' ? ` and chose ${SUIT[L.color][0].toLowerCase()}` : ''}${L.count ? `. ${L.count} cards for ${victim(L.victim)}` : L.skipped != null ? `. ${L.skipped === me ? 'You are' : `${nameOf(g, L.skipped)} is`} skipped` : ''}.`
    : { draw: `${who} drew a card.`, owed: `${who} picked up ${L.count} cards.`, pass: `${who} kept the card.`, call: `${who} said “Last card!”`, catch: `${who} caught ${victim(L.victim)}: two extra cards.` }[L.what];
  slot(f.title, [g.status, g.turn, me, st.color, st.owed], () => [h('strong', { class: mine ? 'mine' : '' }, g.status === 'over' ? 'Round over' : mine ? (st.owed ? `Play a +2 or +4, or take ${st.owed}` : 'Your turn') : `${nameOf(g, g.turn)} is playing`)]);
  slot(f.data.table, [st.top?.id, st.color, st.dir, st.stock > 0, mine, st.drawn, st.owed, L?.n, g.status], () => [
    h('div', { class: `lc-dir${st.dir < 0 ? ' back' : ''}`, role: 'img', 'aria-label': st.dir > 0 ? 'Play goes forward' : 'Play goes backward' }, icon('refresh', 20)),
    h('button', { type: 'button', class: 'lc lc-back', disabled: !mine || st.hasDrawn, 'data-go': mine && !st.legal.length && !st.hasDrawn ? '1' : null, 'aria-label': st.owed ? `Take ${st.owed} cards` : 'Draw a card', onClick: () => move('draw') }, el('span', '', st.owed ? `+${st.owed}` : 'Draw')),
    st.top ? card(st.top, { color: st.color, class: 'lc-top' }) : '',
    h('div', { class: `lc-color c-${st.color}` }, mark(st.color), SUIT[st.color][0]),
    h('p', { class: 'lc-news', 'aria-live': 'polite' }, news)]);
  const rank = (c) => 'rbygw'.indexOf(c.c) * 100 + (c.v === '+4' ? 60 : c.v === 'wild' ? 50 : c.v === '+2' ? 20 : c.v === 'rev' ? 21 : c.v === 'skip' ? 22 : +c.v);
  const hand = [...st.hand].sort((a, b) => rank(a) - rank(b) || a.id - b.id);
  slot(f.data.hand, [hand.map((c) => c.id), st.legal, st.drawn, mine], () => hand.map((c) => {
    const ok = st.legal.includes(c.id);
    return card(c, { tag: 'button', type: 'button', disabled: !ok, 'data-k': `c${c.id}`, class: `${ok ? 'ok' : mine ? 'no' : ''}${st.drawn === c.id ? ' fresh' : ''}`, onClick: () => { if (c.c === 'w') { f.data.wild = c.id; lastCardView(f, f.g, me); } else move('play', { card: c.id }); } });
  }));
  if (!mine || !st.legal.includes(f.data.wild)) f.data.wild = null;
  slot(f.over, [f.data.wild, g.status, me], () => {
    if (f.data.wild != null) return el('div', 'sg-box', el('strong', '', 'Which colour?'), el('div', 'lc-pick', ...['r', 'b', 'y', 'g'].map((c) => h('button', { type: 'button', class: `c-${c}`, onClick: () => { const id = f.data.wild; f.data.wild = null; move('play', { card: id, color: c }); } }, mark(c), SUIT[c][0]))), button('Cancel', () => { f.data.wild = null; lastCardView(f, f.g, me); }));
    if (g.status !== 'over') return '';
    const w = g.result.winners;
    return [el('div', 'sg-box', el('strong', '', w.length ? `${w[0] === me ? 'You win' : `${nameOf(g, w[0])} wins`}!` : 'Game over'),
      el('ol', 'sg-podium', ...Object.entries(st.counts).sort((a, b) => a[1] - b[1]).map(([s, n]) => h('li', { class: w.includes(+s) ? 'win' : '' }, h('span', null, nameOf(g, s)), h('b', null, `${n} ${n === 1 ? 'card' : 'cards'}`))))), cheer(g, me)];
  });
  const n = st.hand.length;
  const canCall = me >= 0 && g.status === 'playing' && !st.called.includes(me) && ((n === 2 && mine && st.legal.length) || (n === 1 && st.risk === me));
  const canCatch = me >= 0 && st.counts[me] != null && st.risk != null && st.risk !== me && g.status === 'playing';
  slot(f.act, [canCall, canCatch && st.risk, st.drawn != null, mine], () => [
    canCall ? button('Last card!', () => move('call'), 'btn-primary btn-lg gm-go sg-pulse') : '',
    canCatch ? button(`Catch ${nameOf(g, st.risk)}!`, () => move('catch'), 'btn-lg btn-danger gm-go') : '',
    mine && st.drawn != null ? button('Keep it, end turn', () => move('pass'), 'btn-lg') : '']);
}

// ---------------------------------------------------------------- Word Agents --
const SIDE = ['Red', 'Blue'];
function agentsView(f, g, me) {
  const st = g.state;
  const t = me >= 0 ? st.team[me] : null;
  const lead = me >= 0 && st.lead[t] === me;
  const giving = g.phase === 'clue' && lead && t === st.now;
  const guessing = g.phase === 'guess' && !lead && t === st.now && me >= 0;
  slot(f.title, [g.phase, st.now, st.clue, st.left, lead, t, st.won, st.tries], () => {
    const tries = st.clue ? (st.clue.n ? `${Math.max(0, st.clue.n + 1 - st.tries)} ${st.clue.n + 1 - st.tries === 1 ? 'try' : 'tries'} left` : 'as many as you like') : '';
    const line = g.status === 'over' ? (st.won == null ? 'Game over' : `${SIDE[st.won]} team wins${g.result.reason === 'assassin' ? ': the black word was opened' : ''}!`)
      : g.phase === 'clue' ? (giving ? 'Give your team a clue' : `${nameOf(g, st.lead[st.now])} is thinking of a clue`)
        : [h('span', { class: 'ag-clue' }, st.clue.word, ' ', h('b', null, st.clue.n || '∞'))];
    return [el('div', 'ag-left', h('b', { class: `t0${st.now === 0 && g.status === 'playing' ? ' now' : ''}`, 'aria-label': `Red has ${st.left[0]} words left` }, st.left[0]), h('b', { class: `t1${st.now === 1 && g.status === 'playing' ? ' now' : ''}`, 'aria-label': `Blue has ${st.left[1]} words left` }, st.left[1])),
      el('div', '', h('strong', { class: giving || guessing ? 'mine' : '' }, line), el('small', '', g.status === 'over' ? '' : g.phase === 'guess' ? `${SIDE[st.now]} is guessing, ${tries}` : `${SIDE[st.now]} team’s turn`))];
  });
  const marks = {};
  Object.entries(st.marks).forEach(([s, i]) => { (marks[i] = marks[i] || []).push(+s); });
  if (!f.data.grid) { f.data.grid = h('div', { class: 'ag-grid', role: 'group', 'aria-label': 'Words' }); f.body.append(f.data.grid); }
  slot(f.data.grid, [st.cards, marks, guessing, g.status], () => st.cards.map((c, i) => h('button', { type: 'button', 'data-k': `w${i}`, disabled: !guessing || c.open, 'aria-pressed': guessing ? String(st.marks[me] === i) : null,
    class: `ag${c.open ? ' open' : ''}${c.k != null ? ` k${c.k}` : ''}${st.marks[me] === i ? ' pick' : ''}`, style: `--l:${c.w.length}`, 'aria-label': `${c.w}${c.k != null ? `, ${['red', 'blue', 'nobody', 'black word'][c.k]}` : ''}${c.open ? ', open' : ''}`, onClick: () => move('mark', { i }) },
    el('span', '', c.w), marks[i] ? el('span', 'ag-marks', ...marks[i].map((s) => h('i', { style: `background:${HUES[s]}`, title: nameOf(g, s) }, nameOf(g, s).charAt(0).toUpperCase()))) : '')));
  const picked = guessing ? st.marks[me] : null;
  slot(f.act, [giving, guessing, picked, st.tries > 0, g.phase], () => {
    if (giving) {
      let n = 2;
      const num = h('select', { class: 'field ag-n', 'aria-label': 'How many words' }, ...[1, 2, 3, 4, 5, 6, 7, 8, 9, 0].map((v) => h('option', { value: v, selected: v === n }, v || '∞')));
      const form = guessForm('One word', (word) => move('clue', { word, n: +num.value }), { label: 'Give clue', max: 30 });
      form.insertBefore(num, form.lastChild);
      return form;
    }
    if (guessing) return [picked != null ? button(`Open “${st.cards[picked].w}”`, () => move('open', { i: picked }), 'btn-primary btn-lg gm-go') : el('div', 'gm-idle', 'Tap a word to suggest it to your team'), st.tries ? button('Stop guessing', () => move('stop'), 'btn-lg') : ''];
    return '';
  });
  slot(f.over, [g.status, me], () => (g.status === 'over' ? cheer(g, me) : ''));
  slot(f.feed, [st.team, st.lead, st.log, me, g.seats.map((m, s) => (m ? nameOf(g, s) : 0))], () => [
    el('div', 'ag-teams', ...[0, 1].map((k) => el('div', `sg-team t${k}`, el('strong', '', `${SIDE[k]} team`), ...g.seats.map((m, s) => (m && st.team[s] === k ? el('div', 'sg-member', el('span', '', `${nameOf(g, s)}${s === me ? ' (you)' : ''}`), st.lead[k] === s ? el('em', '', 'gives clues') : '') : ''))))),
    st.log.length ? el('ol', 'ag-log', ...[...st.log].reverse().map((x) => h('li', { class: `t${x.t}` }, h('b', null, `${x.word} ${x.n || '∞'}`), ' ', ...x.hits.map((y) => h('span', { class: `k${y.k}` }, y.w))))) : '']);
}

// ---------------------------------------------------------------- Sketch Phone --
const shots = new Map();                           // drawings already painted, by book and page
let asked = '';
function shot(g, key, page) {
  const id = `${g.id}:${key}`;
  if (page.ink && !shots.has(id)) { if (shots.size > 160) shots.clear(); shots.set(id, drawing(page.ink)); }
  return shots.get(id) || null;
}
function peek(g, key, more = {}) {
  const k = `${g.id}:${key}`;
  if (asked === k) return;
  asked = k;
  sendGame('peek', more).then((r) => { if (!r?.ok) asked = ''; });
}
function phoneView(f, g, me) {
  const st = g.state;
  if (g.phase === 'make') makePage(f, g, me, st);
  else showBook(f, g, me, st);
  slot(f.over, 'none', () => '');
}
function makePage(f, g, me, st) {
  const task = st.task;
  const key = `${g.id}:${st.step}`;
  const pageNo = `Page ${st.step + 1} of ${st.steps}`;
  if (f.data.step !== key) { f.data.step = key; f.data.text = ''; f.data.sent = false; f.data.pad = null; }
  const write = () => { const text = (f.data.input?.value || '').trim(); f.data.sent = true; return move('write', { step: st.step, text }); };
  const sketch = () => { f.data.sent = true; return move('sketch', { step: st.step, ink: f.data.pad.ink }); };
  f.onTick = (left) => {                                                        // time is up: hand in what is there
    const t = F?.g.state?.task;
    if (left == null || left > 0 || f.data.sent || !t || t.done || F.g.phase !== 'make' || `${F.g.id}:${F.g.state.step}` !== key) return;
    if (t.type === 'draw') sketch(); else if (f.data.input?.value.trim()) write(); else f.data.sent = true;
  };
  if (!task) {
    slot(f.title, ['w', st.step], () => [el('strong', '', 'Everybody is busy'), el('small', '', pageNo)]);
    slot(f.body, 'watch', () => el('div', 'sg-card', el('p', '', 'The players are writing and drawing. The books are opened at the end.')));
    slot(f.act, 'none', () => ''); slot(f.feed, 'none', () => '');
    return;
  }
  const img = task.from?.drawing ? shot(g, task.key, task.from) : null;
  if (task.from?.drawing && !img) peek(g, task.key);
  if (task.done) {
    slot(f.title, ['done', st.step], () => [el('strong', '', 'Handed in'), el('small', '', pageNo)]);
    slot(f.body, ['done', key], () => el('div', 'sg-card', el('strong', '', 'Nice. Now wait for the others.'), el('p', 'muted', 'You can still change it until everybody is done.')));
    slot(f.act, ['done', key], () => button('Change it', () => { f.data.sent = false; move('edit'); }, 'btn-lg'));
    slot(f.feed, [st.done.length], () => el('p', 'muted small', `${st.done.length} of ${st.of} are done.`));
    return;
  }
  slot(f.feed, 'none', () => '');
  if (task.type === 'write') {
    slot(f.title, ['write', key], () => [el('strong', '', 'Write a sentence for somebody to draw'), el('small', '', pageNo)]);
    slot(f.body, ['write', key], () => {
      f.data.input = h('textarea', { class: 'field sg-big', maxlength: 120, rows: 3, 'aria-label': 'Your sentence', placeholder: task.idea });
      f.data.input.value = f.data.text;
      f.data.input.addEventListener('input', () => { f.data.text = f.data.input.value; });
      return el('div', 'sg-card', f.data.input, el('p', 'muted small', 'Leave it empty to use the idea shown.'));
    });
    if (f.data.input) f.data.input.placeholder = task.idea;
    slot(f.act, ['write', key], () => [button('Done', write, 'btn-primary btn-lg gm-go'), button('Another idea', () => { f.data.input.value = f.data.text = ''; move('idea'); }, 'btn-lg')]);
  } else if (task.type === 'draw') {
    if (!f.data.pad) { f.data.pad = createPad(); f.data.pad.edit(true); f.data.pad.canvas.setAttribute('aria-label', 'Your drawing'); }
    slot(f.title, ['draw', key], () => [el('strong', 'sg-word', el('span', 'muted', 'Draw '), task.from.text), el('small', '', pageNo)]);
    slot(f.body, ['draw', key], () => f.data.pad.canvas);
    slot(f.act, ['draw', key], () => [f.data.pad.tools, button('Done', sketch, 'btn-primary btn-lg gm-go')]);
  } else {
    slot(f.title, ['desc', key], () => [el('strong', '', 'What is this?'), el('small', '', pageNo)]);
    slot(f.body, ['desc', key, !!img], () => img || el('div', 'sg-card', el('p', 'muted', 'Fetching the drawing…')));
    slot(f.act, ['desc', key], () => {
      const form = guessForm('Describe the drawing', write, { label: 'Done', max: 120 });
      f.data.input = form.querySelector('input'); f.data.input.value = f.data.text;
      f.data.input.addEventListener('input', () => { f.data.text = f.data.input.value; });
      return form;
    });
  }
}
function showBook(f, g, me, st) {
  f.onTick = null;
  const host = me >= 0 && g.host === me;
  if (!st.pages) {
    slot(f.title, 'over', () => el('strong', '', 'Game over')); slot(f.body, 'over', () => el('div', 'sg-card', el('p', '', 'Too few players were left to finish the books.'))); slot(f.act, 'none', () => ''); slot(f.feed, 'none', () => '');
    return;
  }
  const over = g.status === 'over';
  const missing = st.pages.some((p, i) => p.drawing && !shot(g, `${st.book}.${i}`, p));
  if (missing) peek(g, `show${st.book}.${st.page}`, { book: st.book });
  slot(f.title, [st.book, st.page, over], () => [el('strong', '', `${st.owner}’s book`), el('small', '', over ? 'All books are open. Have another look.' : `Book ${st.book + 1} of ${st.bookCount}, page ${st.page + 1} of ${st.steps}`)]);
  const grew = slot(f.body, [st.book, st.page, missing, over], () => el('div', 'sg-book', ...st.pages.map((p, i) => h('figure', { class: `${p.drawing ? 'pic' : 'txt'}${i % 2 ? ' right' : ''}`, style: `--c:${HUES[p.seat]}` },
    h('figcaption', null, p.auto ? `${p.name || 'Somebody'} (ran out of time)` : p.name), p.drawing ? shot(g, `${st.book}.${i}`, p) || el('div', 'sg-blank') : h('blockquote', null, p.text)))));
  if (grew) { const b = f.body.firstChild; requestAnimationFrame(() => { b.scrollTop = over ? 0 : b.scrollHeight; }); }
  const lastPage = st.book === st.bookCount - 1 && st.page === st.steps - 1;
  slot(f.act, [host, over, st.book, st.page > 0, lastPage, st.page === st.steps - 1], () => {
    if (over) return el('div', 'sg-tabs', ...st.owners.map((n, i) => h('button', { type: 'button', class: i === st.book ? 'on' : '', 'aria-pressed': String(i === st.book), onClick: () => { asked = ''; sendGame('peek', { book: i }); } }, n)));
    if (!host) return el('div', 'gm-idle', `${nameOf(g, g.host)} turns the pages`);
    return [button(lastPage ? 'Finish' : st.page === st.steps - 1 ? 'Next book' : 'Turn the page', () => move('turn_page'), 'btn-primary btn-lg gm-go', { 'data-go': '1' }), st.page || st.book ? button('Back', () => move('turn_page', { back: true }), 'btn-lg') : ''];
  });
  slot(f.feed, 'none', () => '');
}

// -------------------------------------------------------------------- Imposter --
function imposterView(f, g, me) {
  const st = g.state;
  const turn = st.queue[0];
  const mine = g.phase === 'clue' && turn === me && me >= 0;
  slot(f.title, [g.phase, turn, st.round, me], () => [h('strong', { class: mine ? 'mine' : '' }, { clue: mine ? 'Your turn: say something about the word' : `${nameOf(g, turn)} is giving a clue`, vote: 'Who is the imposter?', steal: `${nameOf(g, st.fake)} was caught, and gets one guess`, reveal: 'The answer', over: 'Final score' }[g.phase]),
    g.status === 'over' ? '' : el('small', '', `Round ${st.round} of ${st.rounds}`)]);
  const seats = g.seats.map((m, s) => (m ? s : -1)).filter((s) => s >= 0);
  const votesFor = (s) => Object.entries(st.votes).filter(([, v]) => v === s).map(([a]) => +a);
  slot(f.body, [g.phase, st.word, st.you, st.category, st.clues, st.votes, st.voted, turn, me, st.fake, seats.map((s) => nameOf(g, s)), st.round], () => {
    const secret = st.you === 'imposter' ? [el('span', '', 'You are the imposter'), el('b', '', `Category: ${st.category}`)] : st.word ? [el('span', '', st.category), el('b', '', st.word)] : [el('span', '', 'You are watching'), el('b', '', `Category: ${st.category}`)];
    const pick = g.phase === 'vote' && me >= 0;
    return [el('div', `im-secret${st.you === 'imposter' ? ' bad' : ''}`, ...secret), el('div', 'im-list', ...seats.map((s) => {
      const said = st.clues.filter((c) => c.seat === s);
      const v = ['steal', 'reveal'].includes(g.phase) ? votesFor(s) : [];
      const inner = [h('i', { style: `background:${HUES[s]}` }), el('span', 'sg-name', `${nameOf(g, s)}${s === me ? ' (you)' : ''}`), el('span', 'im-said', ...said.map((c) => (c.text ? el('q', '', c.text) : el('em', '', 'said nothing')))), v.length ? el('small', '', `Votes: ${list(v.map((x) => nameOf(g, x)))}`) : ''];
      const cls = `im-row${g.phase === 'clue' && s === turn ? ' turn' : ''}${st.votes[me] === s && pick ? ' voted' : ''}${st.fake === s ? ' fake' : ''}`;
      return pick && s !== me ? h('button', { type: 'button', class: cls, 'aria-pressed': String(st.votes[me] === s), onClick: () => move('vote', { seat: s }) }, ...inner) : el('div', cls, ...inner);
    }))];
  });
  slot(f.over, [g.phase, g.phase === 'reveal' ? [st.end, st.gain] : 0, me === g.host, st.scores], () => {
    if (g.phase === 'reveal') {
      const n = nameOf(g, st.fake);
      const text = { escaped: `${n} was the imposter and got away!`, stolen: `${n} was caught, but guessed the word!`, caught: `${n} was the imposter. Well spotted!`, left: 'The imposter left the game.' }[st.end.how];
      return el('div', 'sg-box', el('p', 'muted small', 'The word was'), el('strong', 'sg-answer', st.word), el('p', '', text), st.end.said ? el('p', 'muted small', `The guess: “${st.end.said}”`) : '',
        Object.keys(st.gain).length ? el('ol', 'sg-podium', ...Object.entries(st.gain).map(([s, p]) => h('li', null, h('span', null, nameOf(g, s)), h('b', null, `+${p}`)))) : '', me === g.host && me >= 0 ? button('Go on', () => move('next'), 'btn-primary', { 'data-go': '1' }) : '');
    }
    return g.status === 'over' ? [podium(g), cheer(g, me)] : '';
  });
  slot(f.act, [g.phase, mine, me === st.fake, st.voted.includes(me), st.round], () => {
    if (mine) return guessForm('A word or a short hint', (text) => move('clue', { text }), { label: 'Say it', max: 40 });
    if (g.phase === 'steal' && me === st.fake && me >= 0) return guessForm('What was the word?', (text) => move('steal', { text }), { label: 'Guess', max: 40 });
    if (g.phase === 'vote' && me >= 0) return el('div', 'gm-idle', st.voted.includes(me) ? 'Voted. You can still change your mind.' : 'Tap the player you suspect');
    return '';
  });
  slot(f.feed, 'none', () => '');
}

const GAMES = { draw: drawView, charades: charadesView, lastcard: lastCardView, agents: agentsView, phone: phoneView, imposter: imposterView };

/** Ctrl+Z while drawing. */
export function socialUndo() {
  const p = F?.g.kind === 'draw' ? pad : F?.data.pad;
  if (!p) return false;
  p.undo();
  return true;
}
