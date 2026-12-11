// Your taste, learned from what you watch and listen to. It lives in this browser only (localStorage "ytp.taste").
//
// What counts as a signal (weights fade with a 30-day half-life, so the feed follows what you like NOW):
//   watched / listened for a while ...... channel (or artist) + the words of the title go up, more when you finish it
//   skipped within seconds .............. the channel goes down a little
//   saved, queued, searched for ......... up
//   "Not interested" / "Don't recommend" . strongly down, and the video / channel never comes back
// A short summary (top channels, top words, a few recent videos) goes to POST /api/foryou to get candidates and a ranking;
// the server keeps nothing but a few-minute cache.
import { h, icon, store } from './util.js';
import { S, on, emit, saveSettings, normItem } from './state.js';
import { apiPost } from './api.js';
import { toast } from './toast.js';
import { chip, videoCard, videoRow, skeletonGrid, errorBox, emptyState } from './ui.js';

const KEY = 'ytp.taste';
const HALF_LIFE = 30 * 86400000;
const STOP = new Set(('a an and are as at be but by for from has have how i in is it its me my of on or our so than that the their them then there ' +
  'these they this to us was we were what when where which who why will with you your official video videos new full hd 4k live part episode ep ' +
  'vs via feat ft amp lyrics lyric audio trailer').split(' '));

export const INTERESTS = [
  ['music', 'Music', 'music'], ['gaming', 'Gaming', 'gaming'], ['programming', 'Programming', 'programming'], ['science', 'Science', 'science'],
  ['news', 'News', 'news'], ['sports', 'Sports', 'sports'], ['movies', 'Movies & TV', 'movie'], ['cooking', 'Cooking', 'cooking'],
  ['podcasts', 'Podcasts', 'podcast'], ['lofi', 'Lo-fi', 'lofi'], ['tech', 'Tech', 'tech'], ['comedy', 'Comedy', 'comedy'],
];

const blank = () => ({ v: 1, on: true, ch: {}, terms: {}, artists: {}, dismissed: {}, blocked: {}, interests: [], plays: 0, seeded: false });
let T = (() => { const t = store.get(KEY, null); return t && t.v === 1 ? { ...blank(), ...t } : blank(); })();
const save = () => { store.set(KEY, T); };
let saveTimer = null;
const saveSoon = () => { clearTimeout(saveTimer); saveTimer = setTimeout(save, 600); };

// --------------------------------------------------------------------- maths --
const now = () => Date.now();
const fade = (e, t = now()) => (e ? e.w * 0.5 ** ((t - e.t) / HALF_LIFE) : 0);

function bump(map, key, delta, meta = {}, t = now()) {
  if (!key) return;
  const cur = map[key];
  const w = Math.max(0, fade(cur, t) + delta);
  if (w < 0.05) { delete map[key]; return; }
  map[key] = { ...(cur || {}), ...meta, w, t };
  const keys = Object.keys(map);
  if (keys.length > 400) {                                     // keep it small: drop the weakest
    keys.sort((a, b) => fade(map[a]) - fade(map[b])).slice(0, keys.length - 300).forEach((k) => delete map[k]);
  }
}

export function tokens(text) {
  const out = [];
  for (const w of String(text || '').toLowerCase().match(/[\p{L}]{3,}|[a-z]+\d*/gu) || []) if (!STOP.has(w) && !out.includes(w)) out.push(w);
  return out;
}

const isYt = (it) => it && (it.kind === 'video' || !it.kind) && typeof it.id === 'string' && it.id.length === 11;
const chKey = (it) => it.channel_id || (it.channel ? `n:${it.channel.trim().toLowerCase()}` : null);

/** Artists of a song: "A, B" -> ["A", "B"]; only the first one has a known YouTube Music id. */
function artistsOf(it) {
  return String(it?.channel || '').split(/,|&/).map((s) => s.trim()).filter(Boolean).slice(0, 3);
}
const artistKey = (name, id) => id || String(name || '').trim().toLowerCase();

/** Apply a signal about one item. `strength` scales it (1 = a normal listen). */
function learn(it, strength, t = now()) {
  if (!it) return;
  if (it.music) {                                                // a song: it teaches us about the artist (not the video feed)
    artistsOf(it).forEach((a, i) => bump(T.artists, artistKey(a, i ? null : it.artistId), strength * (i ? 0.4 : 1), { name: a, id: i ? null : it.artistId || null }, t));
    return;
  }
  if (!isYt(it)) return;
  const k = chKey(it);
  if (k) bump(T.ch, k, strength, { id: it.channel_id || null, name: it.channel || '' }, t);
  tokens(it.title).slice(0, 8).forEach((w) => bump(T.terms, w, strength * 0.45, {}, t));
}

// ------------------------------------------------------------------- signals --
let sess = null;                                               // what is playing now: { item, watched, counted, startedAt, last }

function endSession() {
  const s = sess;
  sess = null;
  if (!s || !T.on) return;
  const dur = s.item.duration || 0;
  const frac = dur > 0 ? Math.min(1, s.watched / dur) : 0;
  if (s.counted) {
    const finished = frac >= 0.8 || (dur === 0 && s.watched > 120);
    learn(s.item, finished ? 2.5 : frac >= 0.4 ? 1.2 : 0.4);
  } else if (s.watched < 8 && now() - s.startedAt < 45000 && s.item.music) {
    artistsOf(s.item).slice(0, 1).forEach((a) => bump(T.artists, artistKey(a, s.item.artistId), -0.8, { name: a, id: s.item.artistId || null }));
  } else if (s.watched < 8 && now() - s.startedAt < 45000) {
    const k = chKey(s.item);
    if (k) bump(T.ch, k, -0.8, { id: s.item.channel_id || null, name: s.item.channel || '' });       // dropped within seconds
  }
  saveSoon();
}

function startSession(item) {
  endSession();
  if (!item || !item.id || item.kind === 'torrent') return;
  sess = { item, watched: 0, counted: false, startedAt: now(), last: now() };
}

function onTick({ state }) {
  if (!sess) return;
  const t = now();
  const dt = Math.min(1, (t - sess.last) / 1000);
  sess.last = t;
  if (state !== 1 || !T.on) return;
  sess.watched += dt;
  if (!sess.counted && sess.watched >= 15) {                  // 15 seconds of real watching: it is a play
    sess.counted = true;
    T.plays++;
    learn(sess.item, 0.8);
    saveSoon();
    emit('taste');
  }
}

export function initTaste() {
  seedFromHistory();
  let lastId = null;
  on('current', (c) => {
    const id = c?.id || null;
    if (id === lastId) {
      if (sess && c) sess.item = { ...sess.item, ...c };      // metadata arrived (title, channel)
      return;
    }
    lastId = id;
    startSession(c ? { ...c } : null);
  });
  on('tick', onTick);
  window.addEventListener('pagehide', () => { endSession(); save(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) { save(); } });
  on('saved:add', (it) => { if (!T.on) return; learn(it, 2.5); saveSoon(); emit('taste'); });
  on('queue:add', (list) => { if (!T.on) return; (list || []).forEach((it) => learn(it, 1.2)); saveSoon(); emit('taste'); });
  on('search', (q) => {
    if (!T.on) return;
    tokens(q).slice(0, 5).forEach((w) => bump(T.terms, w, 1.4));
    saveSoon();
  });
}

/** First run with existing history: start with what the person already watched instead of an empty feed. */
function seedFromHistory() {
  if (T.seeded) return;
  T.seeded = true;
  if (!Object.keys(T.ch).length && S.history.length) {
    S.history.slice(0, 120).forEach((it) => learn(it, 0.9, Math.min(now(), it.at || now())));
    T.plays = Math.max(T.plays, Math.min(S.history.length, 20));
  }
  save();
}

// ------------------------------------------------------------------- control --
export const tasteOn = () => !!T.on;
export function setTasteOn(v) { T.on = !!v; save(); emit('taste'); }
export const plays = () => T.plays;
export const hasInterests = () => T.interests.length > 0;
export const interests = () => T.interests.slice();
export function setInterest(id, on_) {
  const has = T.interests.includes(id);
  const topic = INTERESTS.find((x) => x[0] === id);
  if (!topic) return;
  if (on_ && !has) { T.interests.push(id); bump(T.terms, topic[2], 4); }
  else if (!on_ && has) { T.interests = T.interests.filter((x) => x !== id); delete T.terms[topic[2]]; }
  save();
  emit('taste');
}
export function resetTaste() { T = { ...blank(), seeded: true }; sess = null; save(); try { localStorage.removeItem('ytp.foryou'); localStorage.removeItem('ytp.musicforyou'); } catch { /* ignore */ } memo = null; emit('taste'); }
export function notInterested(item) {
  T.dismissed[item.id] = now();
  const k = chKey(item);
  if (k) bump(T.ch, k, -4, { id: item.channel_id || null, name: item.channel || '' });
  tokens(item.title).slice(0, 6).forEach((w) => bump(T.terms, w, -0.8));
  save();
}
export function blockChannel(item) {
  const k = chKey(item);
  if (!k) return;
  T.blocked[k] = { name: item.channel || '', id: item.channel_id || null, t: now() };
  delete T.ch[k];
  save();
}

/** What is sent to the server. */
export function summary() {
  const t = now();
  const top = (map, n) => Object.entries(map).map(([k, e]) => ({ k, e, w: fade(e, t) })).filter((x) => x.w > 0.15).sort((a, b) => b.w - a.w).slice(0, n);
  const seeds = S.history.filter((i) => isYt(i) && !i.music && t - (i.at || 0) < 21 * 86400000).slice(0, 5).map((i) => ({ id: i.id, title: i.title, channel: i.channel }));
  const blocked = Object.values(T.blocked).flatMap((b) => [b.name, b.id]).filter(Boolean);
  return {
    channels: top(T.ch, 12).map((x) => ({ id: x.e.id || null, name: x.e.name || '', w: +x.w.toFixed(2) })),
    terms: top(T.terms, 12).map((x) => ({ t: x.k, w: +x.w.toFixed(2) })),
    seeds,
    seen: S.history.filter(isYt).slice(0, 300).map((i) => i.id),
    dismissed: Object.entries(T.dismissed).filter(([, ts]) => t - ts < 90 * 86400000).map(([id]) => id).slice(0, 150),
    blocked_channels: blocked.slice(0, 100),
    plays: T.plays,
  };
}

/** Your most listened-to artists (merged by name, so an artist known by id and by name counts once). */
export function topArtists(n = 3) {
  const byName = new Map();
  for (const e of Object.values(T.artists)) {
    const w = fade(e);
    if (w <= 0.3 || !e.name) continue;
    const k = e.name.toLowerCase();
    const cur = byName.get(k);
    if (!cur) byName.set(k, { name: e.name, id: e.id || null, w });
    else { cur.w = Math.max(cur.w, w); cur.id = cur.id || e.id || null; }
  }
  return [...byName.values()].sort((a, b) => b.w - a.w).slice(0, n);
}

/** What the music feed sends to POST /api/music/foryou: the same privacy model as the video feed. */
export function musicSummary() {
  const t = now();
  const music = S.history.filter((i) => i.music);
  const blocked = Object.values(T.blocked).filter((b) => b.artist).flatMap((b) => [b.name, b.id]).filter(Boolean);
  return {
    artists: topArtists(12).map((a) => ({ id: a.id, name: a.name, w: +a.w.toFixed(2) })),
    seeds: music.filter((i) => t - (i.at || 0) < 21 * 86400000).slice(0, 4).map((i) => ({ id: i.id, title: i.title, channel: i.channel })),
    seen: music.slice(0, 300).map((i) => i.id),
    dismissed: Object.entries(T.dismissed).filter(([, ts]) => t - ts < 90 * 86400000).map(([id]) => id).slice(0, 150),
    blocked_artists: blocked.slice(0, 100),
    plays: T.plays,
  };
}
export function dismissSong(item) {
  T.dismissed[item.id] = now();
  artistsOf(item).slice(0, 1).forEach((a) => bump(T.artists, artistKey(a, item.artistId), -3, { name: a, id: item.artistId || null }));
  save();
}
export function blockArtist(item) {
  const name = artistsOf(item)[0];
  if (!name) return;
  T.blocked[`a:${name.toLowerCase()}`] = { name, id: item.artistId || null, t: now(), artist: true };
  Object.keys(T.artists).forEach((k) => { if ((T.artists[k].name || '').toLowerCase() === name.toLowerCase()) delete T.artists[k]; });
  save();
}
export function unblockArtist(item) { const name = artistsOf(item)[0]; if (name) { delete T.blocked[`a:${name.toLowerCase()}`]; save(); } }
export function undismissSong(id) { delete T.dismissed[id]; save(); }
export const musicPlays = () => Object.keys(T.artists).length;

// ----------------------------------------------------------------- the feed --
let memo = null;                                               // { at, items } for this visit

export async function loadForYou({ force = false } = {}) {
  if (!force && memo && now() - memo.at < 5 * 60000) return memo;
  const r = await apiPost('/api/foryou', { profile: summary(), limit: 30 }, { timeout: 70000 });
  const items = (r.items || []).map((x) => ({ ...normItem(x), reason: x.reason })).filter((x) => x.id);
  memo = { at: now(), items, cold: !!r.cold };
  try { localStorage.setItem('ytp.foryou', JSON.stringify({ at: memo.at, items: items.slice(0, 24) })); } catch { /* storage full */ }
  return memo;
}

function cachedForYou() {
  try { const c = JSON.parse(localStorage.getItem('ytp.foryou') || 'null'); return c && Array.isArray(c.items) ? c : null; } catch { return null; }
}

/** The "For you" tab on the home page. Returns a cleanup function. */
export function renderForYouFeed(container) {
  let dead = false, run = 0;
  const controls = h('div', { class: 'fy-controls' });
  const grid = h('div', { class: 'grid' });
  const status = h('div', { class: 'list-status' });
  container.replaceChildren(controls, grid, status);

  const dismiss = (item, card, block) => {
    notInterested(item);
    if (block) blockChannel(item);
    card.classList.add('fy-gone');
    setTimeout(() => card.remove(), 250);
    memo = memo && { ...memo, items: memo.items.filter((i) => i.id !== item.id && !(block && chKey(i) === chKey(item))) };
    toast(block ? `You won't see ${item.channel || 'that channel'} here` : "Got it. We'll show less like this", {
      timeout: 5000, action: { label: 'Undo', onClick: () => { delete T.dismissed[item.id]; if (block) delete T.blocked[chKey(item)]; save(); paint(true); } },
    });
  };
  const card = (item) => {
    const c = videoCard(item, { showAvatar: true, extraEntries: [
      '-',
      { icon: 'x', label: 'Not interested', onClick: () => dismiss(item, c, false) },
      item.channel && { icon: 'trash', label: `Don't recommend ${item.channel.slice(0, 28)}`, onClick: () => dismiss(item, c, true) },
    ] });
    if (item.reason) c.querySelector('.card-text')?.append(h('div', { class: 'fy-reason', title: 'Why you are seeing this' }, icon('info', 12), item.reason));
    return c;
  };

  const paintControls = () => {
    const n = T.plays;
    controls.replaceChildren(
      h('div', { class: 'fy-note muted small' }, T.on
        ? (n >= 3 ? `Picked from what you watch and listen to (${n} plays so far). This stays on this device; the server only sees a short summary to find videos.`
          : 'Pick a few interests, or just watch some videos. The feed learns from what you play, save and search. It stays on this device.')
        : 'The personalised feed is off. Nothing is being learned.'),
      T.on && n < 3 && h('div', { class: 'chips' }, INTERESTS.map(([id, label]) => chip(label, { active: T.interests.includes(id), onClick: () => { setInterest(id, !T.interests.includes(id)); paintControls(); clearTimeout(refreshTimer); refreshTimer = setTimeout(() => paint(true), 900); } }))),
      h('div', { class: 'fy-actions' },
        h('button', { class: 'btn', onClick: () => paint(true) }, icon('refresh', 16), 'Refresh'),
        h('label', { class: 'fy-switch' }, h('input', { type: 'checkbox', checked: T.on, onChange: (e) => { setTasteOn(e.target.checked); paintControls(); paint(true); } }), 'Personalise'),
        h('button', { class: 'btn', onClick: () => { if (confirm('Forget everything the feed has learned about you?')) { resetTaste(); paintControls(); paint(true); toast('Taste reset'); } } }, icon('trash', 16), 'Reset taste')));
  };
  let refreshTimer = null;

  async function paint(force = false) {
    const my = ++run;
    if (!T.on) {
      grid.replaceChildren(); status.replaceChildren(emptyState('info', 'Personalised feed is off', 'Turn on “Personalise” to get videos picked for you, or use the other tabs.'));
      return;
    }
    if (!force && !grid.children.length) {
      const c = cachedForYou();
      if (c) { grid.replaceChildren(...c.items.map((i) => card(normItem(i) && { ...normItem(i), reason: i.reason }))); }
    }
    if (!grid.children.length) status.replaceChildren(skeletonGrid(8)); else status.replaceChildren();
    try {
      const r = await loadForYou({ force });
      if (dead || my !== run) return;
      grid.replaceChildren(...r.items.map(card));
      status.replaceChildren(r.items.length ? '' : emptyState('search', 'Nothing yet', 'Watch a few videos and come back.'));
    } catch (err) {
      if (dead || my !== run) return;
      if (grid.children.length) { status.replaceChildren(); return; }
      status.replaceChildren(errorBox(err, { retry: () => paint(true) }));
    }
  }
  paintControls();
  paint();
  const off = on('taste', () => { if (!dead) paintControls(); });
  return () => { dead = true; clearTimeout(refreshTimer); off && off(); };
}
