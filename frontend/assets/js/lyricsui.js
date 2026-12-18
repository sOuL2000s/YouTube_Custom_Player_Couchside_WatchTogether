// The Song | Lyrics switch for music, and the lyrics screen itself (a layer inside the player shell, so it follows the
// watch page, the theatre mode and the fullscreen button exactly like the video does).
//   * time-synced lyrics highlight the line being sung, scroll with it, and a tap on a line seeks to it;
//   * plain (unsynced) lyrics are shown as simple text; instrumental tracks and misses say so;
//   * the screen remembers its font size, and each song its own timing nudge (+/- 0.5 s) while the page is open.
import { $, h, icon, store, clear } from './util.js';
import { S, on, emit } from './state.js';
import { seekTo, syncShell } from './player.js';
import { queryFor, getLyrics, activeIndex } from './lyrics.js';

const VIEW_KEY = 'ytp.lyricsView';
const SIZE_KEY = 'ytp.lyricsSize';
const SIZES = [0.85, 1, 1.2, 1.5];

let layer, tabs, body, head, status, btn;
let view = store.get(VIEW_KEY, 'song') === 'lyrics' ? 'lyrics' : 'song';
let sizeIdx = Math.min(SIZES.length - 1, Math.max(0, +store.get(SIZE_KEY, 1)));
let data = null;                   // the current song's lyrics response
let forId = null;                  // video id the layer was built for
let lineEls = [];
let activeIdx = -2;
let userScrollUntil = 0;
let loadSeq = 0;
const nudges = new Map();          // video id -> seconds added to every timestamp

const isMusic = () => !!S.current?.music && !!S.current?.id;
const inWatch = () => S.ui.route === 'watch' && !S.ui.pip;
const wantLyrics = () => view === 'lyrics' && isMusic();

export function initLyricsUI() {
  const shell = $('#playerShell');
  if (!shell) return;
  status = h('div', { class: 'ly-status', role: 'status' });
  const sizeBtn = (d, label, text) => h('button', { class: 'ly-btn', 'aria-label': label, title: label, onClick: () => setSize(sizeIdx + d) }, text);
  const nudge = (d, label, text) => h('button', { class: 'ly-btn', 'aria-label': label, title: label, onClick: () => nudgeBy(d) }, text);
  head = h('div', { class: 'ly-head' },
    h('div', { class: 'ly-song' }, h('b', { class: 'ly-title' }), h('span', { class: 'ly-artist' })),
    h('div', { class: 'ly-tools' },
      nudge(-0.5, 'Lyrics show too late: move them earlier', '−0.5s'),
      nudge(+0.5, 'Lyrics show too early: move them later', '+0.5s'),
      sizeBtn(-1, 'Smaller text', 'A−'), sizeBtn(+1, 'Larger text', 'A+')));
  body = h('div', { class: 'ly-body', tabindex: 0, 'aria-label': 'Lyrics' });
  layer = h('div', { id: 'lyricsLayer', class: 'ly', hidden: true }, head, body, status);
  tabs = h('div', { id: 'lyTabs', class: 'ly-tabs', role: 'tablist', 'aria-label': 'What to show for this song', hidden: true },
    h('button', { role: 'tab', 'data-v': 'song', onClick: () => setView('song') }, icon('music', 16), h('span', null, 'Song')),
    h('button', { role: 'tab', 'data-v': 'lyrics', onClick: () => setView('lyrics') }, icon('lyrics', 16), h('span', null, 'Lyrics')));
  shell.append(layer, tabs);

  btn = $('#btnLyrics');
  btn?.addEventListener('click', () => {
    if (!isMusic()) return;
    if (!inWatch()) { setView('lyrics'); import('./player.js').then((m) => m.openWatchPage()); return; }
    setView(view === 'lyrics' ? 'song' : 'lyrics');
  });

  // a tap/drag on the lyrics means "let me read": pause the auto-scroll for a moment
  const hold = () => { userScrollUntil = Date.now() + 4500; };
  body.addEventListener('wheel', hold, { passive: true });
  body.addEventListener('touchstart', hold, { passive: true });
  body.addEventListener('pointerdown', hold, { passive: true });
  body.addEventListener('keydown', hold);

  on('current', onCurrent);
  on('tick', onTick);
  on('lyrics:toggle', () => isMusic() && inWatch() && setView(view === 'lyrics' ? 'song' : 'lyrics'));
  on('route:soft', refreshChrome);
  on('pip', refreshChrome);
  window.addEventListener('resize', () => { if (wantLyrics()) syncSlot(); }, { passive: true });
  setInterval(refreshChrome, 700);        // cheap safety net: route changes happen outside the player
  refreshChrome();
  onCurrent();
}

function setView(v) {
  if (v === view) { refreshChrome(); return; }
  view = v;
  store.set(VIEW_KEY, v);
  refreshChrome();
  if (v === 'lyrics') load();
}

function setSize(i) {
  sizeIdx = Math.min(SIZES.length - 1, Math.max(0, i));
  store.set(SIZE_KEY, sizeIdx);
  layer.style.setProperty('--ly-scale', SIZES[sizeIdx]);
  activeIdx = -2;
  scrollToActive(true);
}

function nudgeBy(d) {
  const id = S.current?.id;
  if (!id) return;
  nudges.set(id, Math.round(((nudges.get(id) || 0) + d) * 10) / 10);
  activeIdx = -2;
  const v = nudges.get(id);
  showStatus(`Timing ${v > 0 ? '+' : ''}${v}s`, 1600);
}

let statusTimer = null;
function showStatus(text, ms = 0) {
  clearTimeout(statusTimer);
  status.textContent = text || '';
  status.classList.toggle('on', !!text);
  if (text && ms) statusTimer = setTimeout(() => { status.classList.remove('on'); }, ms);
}

/** Show or hide the tabs/layer/slot height to match the route, the song and the chosen view. */
function refreshChrome() {
  if (!layer) return;
  const music = isMusic(), watching = inWatch();
  const showTabs = music && watching;
  const showLayer = showTabs && view === 'lyrics';
  tabs.hidden = !showTabs;
  layer.hidden = !showLayer;
  tabs.querySelectorAll('[data-v]').forEach((b) => { const on = b.dataset.v === view; b.setAttribute('aria-selected', String(on)); b.classList.toggle('on', on); });
  if (btn) { btn.hidden = !music; btn.setAttribute('aria-pressed', String(music && view === 'lyrics' && watching)); btn.classList.toggle('on', music && view === 'lyrics' && watching); }
  document.body.classList.toggle('lyrics-open', showLayer);
  layer.style.setProperty('--ly-scale', SIZES[sizeIdx]);
  syncSlot();
  if (showLayer && forId !== S.current.id) load();
}

/** On a narrow screen the 16:9 slot is a thin strip: give the lyrics room, then let the shell follow the slot. */
function syncSlot() {
  const slot = $('#playerSlot');
  if (!slot) return;
  const tall = wantLyrics() && inWatch();
  if (slot.classList.contains('lyrics-tall') !== tall) { slot.classList.toggle('lyrics-tall', tall); requestAnimationFrame(() => syncShell()); }
}

function onCurrent() {
  refreshChrome();
  if (!isMusic()) { data = null; forId = null; return; }
  if (forId !== S.current.id) { data = null; lineEls = []; activeIdx = -2; clear(body); paintHeader(); if (view === 'lyrics') load(); }
}

function paintHeader() {
  const c = S.current || {};
  head.querySelector('.ly-title').textContent = c.title || '';
  head.querySelector('.ly-artist').textContent = c.channel ? ` · ${c.channel}` : '';
}

async function load(force = false) {
  const item = S.current;
  if (!item?.id || !item.music) return;
  const my = ++loadSeq;
  forId = item.id;
  paintHeader();
  clear(body);
  const q = queryFor(item, S.ui.dur);
  if (!q) { empty('This song has no title to look up.'); return; }
  body.append(h('div', { class: 'ly-msg' }, h('span', { class: 'spinner' }), 'Finding the lyrics…'));
  try {
    const res = await getLyrics(q, { force });
    if (my !== loadSeq || S.current?.id !== item.id) return;
    data = res;
    render();
  } catch (err) {
    if (my !== loadSeq) return;
    data = null;
    clear(body);
    body.append(h('div', { class: 'ly-msg' }, err.retryable || err.code === 'offline' ? 'The server could not be reached.' : 'Lyrics are not available right now.',
      h('button', { class: 'btn', onClick: () => load(true) }, 'Try again')));
  }
}

function empty(text) { clear(body); body.append(h('div', { class: 'ly-msg' }, text)); }

function render() {
  clear(body);
  lineEls = [];
  activeIdx = -2;
  if (!data?.found) {
    body.append(h('div', { class: 'ly-msg' }, icon('music', 28), h('p', null, 'No lyrics found for this song.'),
      h('button', { class: 'btn', onClick: () => load(true) }, 'Search again')));
    return;
  }
  if (data.instrumental && !data.lines.length && !data.plain.length) { body.append(h('div', { class: 'ly-msg' }, icon('music', 28), h('p', null, 'This one is instrumental.'))); return; }
  const wrap = h('div', { class: `ly-lines${data.synced ? ' synced' : ' plain'}` });
  if (data.synced) {
    data.lines.forEach((l, i) => {
      const el = h('p', { class: `ly-line${l.text ? '' : ' gap'}`, 'data-i': i, onClick: () => { if (l.text) seekTo(Math.max(0, l.t - (nudges.get(S.current.id) || 0))); } }, l.text || '♪');
      lineEls.push(el);
      wrap.append(el);
    });
  } else {
    wrap.append(h('p', { class: 'ly-note' }, 'These lyrics are not time-synced.'));
    data.plain.forEach((t) => wrap.append(h('p', { class: `ly-line${t ? '' : ' gap-plain'}` }, t || '\u00a0')));
  }
  wrap.append(h('p', { class: 'ly-credit' }, `Lyrics from ${data.source === 'lrclib' ? 'LRCLIB' : 'a lyrics provider'}${data.title ? ` · matched “${data.title}”${data.artist ? ` by ${data.artist}` : ''}` : ''}`));
  body.append(wrap);
  body.scrollTop = 0;
}

function onTick({ time }) {
  if (!data?.synced || layer.hidden || !lineEls.length) return;
  const t = (time || 0) + (nudges.get(S.current?.id) || 0) + 0.12;           // a hair early reads better than a hair late
  const idx = activeIndex(data.lines, t);
  if (idx === activeIdx) return;
  const prev = activeIdx;
  activeIdx = idx;
  lineEls.forEach((el, i) => { el.classList.toggle('on', i === idx); el.classList.toggle('past', i < idx); });
  // a skipped line or two is a seek, not a flow: jump without the slow glide
  scrollToActive(prev < 0 || Math.abs(idx - prev) > 3);
}

function scrollToActive(instant = false) {
  if (activeIdx < 0 || Date.now() < userScrollUntil) return;
  const el = lineEls[activeIdx];
  if (!el) return;
  const target = el.offsetTop - body.clientHeight * 0.38 + el.offsetHeight / 2;
  body.scrollTo({ top: Math.max(0, target), behavior: instant ? 'auto' : 'smooth' });
}
