// Application state + persistence (queue, playlist context, history, saved, settings).
import { emitter, store, uid, thumbFor } from './util.js';

export const bus = emitter();
export const on = bus.on;
export const emit = bus.emit;

const DEFAULT_SETTINGS = {
  autoplay: true, shuffle: false, loop: 'off', volume: 100, muted: false, rate: 1,
  theme: 'dark', sidebar: true, theater: false, miniHidden: false, mode: 'yt', spotifyVia: 'spotify',
};

export const S = {
  settings: { ...DEFAULT_SETTINGS, ...(store.get('ytp.settings', {}) || {}) },
  current: null,          // the video loaded in the player
  ctx: null,              // playlist / mix being played through: {id,title,items[],index,hasMore,nextStart,isMix,native}
  queue: [],              // manual "up next" queue
  history: [],            // newest first
  saved: [],              // watch later
  recent: [],             // recent searches
  related: { for: null, items: [] },
  back: [],               // session "previous track" stack
  queueCur: null,         // qid of the queue item that is playing now
  ui: { state: -1, time: 0, dur: 0, seeking: false, route: 'home', playerReady: false, mode: 'yt', lastPage: '/' },
};

// ------------------------------------------------------------- item shape --
export function normItem(x) {
  if (!x) return null;
  const id = x.id || x.video_id;
  if (!id) return null;
  return {
    kind: x.kind || 'video',
    id,
    title: x.title || '',
    channel: x.channel ?? x.uploader ?? x.author ?? '',
    channel_id: x.channel_id || null,
    channel_handle: x.channel_handle || null,
    duration: x.duration ?? null,
    thumbnail: x.thumbnail || (x.kind === 'torrent' || x.kind === 'spotify' ? '' : thumbFor(id)),
    view_count: x.view_count ?? null,
    timestamp: x.timestamp ?? null,
    live_status: x.live_status || null,
    is_short: !!x.is_short,
    description: x.description || null,
    video_count: x.video_count ?? null,
    handle: x.handle || null,
    subscribers: x.subscribers ?? null,
    verified: !!x.verified,
    viewers: x.viewers ?? null,
    spotify: x.kind === 'spotify' && x.spotify ? { type: x.spotify.type, id: x.spotify.id, artists: x.spotify.artists || [], album: x.spotify.album || '' } : null,
    torrent: x.torrent && x.torrent.magnet ? { hash: x.torrent.hash, file: x.torrent.file, magnet: x.torrent.magnet, name: x.torrent.name || '', size: x.torrent.size || 0 } : null,
  };
}

/** A Spotify track / album / playlist / show. */
export const isSpotifyItem = (it) => !!it && it.kind === 'spotify';

export const isTorrent = (it) => !!it && (it.kind === 'torrent' || (typeof it.id === 'string' && it.id.startsWith('bt') && !!it.torrent));

const slim = (it) => ({
  kind: it.kind === 'torrent' || it.kind === 'spotify' ? it.kind : undefined, torrent: it.torrent || undefined, spotify: it.spotify || undefined,
  id: it.id, title: it.title, channel: it.channel, channel_id: it.channel_id, channel_handle: it.channel_handle,
  duration: it.duration, thumbnail: it.thumbnail, live_status: it.live_status, is_short: it.is_short,
  view_count: it.view_count, timestamp: it.timestamp,
});

// ------------------------------------------------------------ persistence --
let saveTimers = {};
function persistSoon(key, getter) {
  clearTimeout(saveTimers[key]);
  saveTimers[key] = setTimeout(() => store.set(key, getter()), 200);
}

export function saveSettings(patch = {}) {
  Object.assign(S.settings, patch);
  store.set('ytp.settings', S.settings);
  emit('settings', patch);
}

const queueSnapshot = () => S.queue.map((q) => ({ ...slim(q), qid: q.qid, played: !!q.played }));
// the queue is written at once (not debounced): nothing the person queued may be lost to a closing tab or a crash
const persistQueue = () => { if (!queueHook) store.set('ytp.queue', queueSnapshot()); };
window.addEventListener('pagehide', () => { if (!queueHook) store.set('ytp.queue', queueSnapshot()); });
const persistHistory = () => persistSoon('ytp.history', () => S.history.map((h) => ({ ...slim(h), at: h.at })));
const persistSaved = () => persistSoon('ytp.saved', () => S.saved.map(slim));
const persistRecent = () => persistSoon('ytp.recent', () => S.recent);
export function persistCtx() {
  persistSoon('ytp.ctx', () => (S.ctx && !S.ctx.native
    ? { ...S.ctx, items: S.ctx.items.slice(0, 400).map(slim) } : null));
}
export function persistCurrent(pos = null) {
  if (!S.current) { store.del('ytp.current'); return; }
  store.set('ytp.current', { item: slim(S.current), pos: pos ?? 0, start: S.current.start ?? null });
}

export function loadPersisted() {
  const q = store.get('ytp.queue') ?? store.get('yt_queue', []);          // yt_queue = pre-rewrite key
  S.queue = (Array.isArray(q) ? q : []).map((x) => (x && normItem(x) ? { ...normItem(x), qid: x.qid || uid(), played: !!x.played } : null)).filter(Boolean);
  const hist = store.get('ytp.history', []);
  S.history = (Array.isArray(hist) ? hist : []).map((x) => (normItem(x) ? { ...normItem(x), at: x.at || Date.now() } : null)).filter(Boolean);
  const saved = store.get('ytp.saved', []);
  S.saved = (Array.isArray(saved) ? saved : []).map(normItem).filter(Boolean);
  const recent = store.get('ytp.recent') ?? store.get('yt_recent_searches', []);
  S.recent = (Array.isArray(recent) ? recent : []).filter((s) => typeof s === 'string').slice(0, 10);
  const ctx = store.get('ytp.ctx', null);
  if (ctx && Array.isArray(ctx.items) && ctx.items.length) {
    S.ctx = { ...ctx, items: ctx.items.map(normItem).filter(Boolean) };
  }
  const cur = store.get('ytp.current') ?? (store.get('yt_current_video') ? { item: store.get('yt_current_video'), pos: 0 } : null);
  if (cur?.item && normItem(cur.item)) {
    S.current = { ...normItem(cur.item), start: cur.pos || 0, restored: true };
  }
  const legacyRate = parseFloat(store.get('yt_rate', 1));
  if (!store.get('ytp.settings') && legacyRate && legacyRate !== 1) S.settings.rate = legacyRate;
}

// ----------------------------------------------------------------- queue --
// The queue normally lives in this browser. Inside a Watch Together room it is the room's shared queue:
// room.js installs a hook, mutations are sent to the server (and applied optimistically), and the server's
// copy comes back through queue.setMirror(). The personal queue in localStorage is left untouched meanwhile.
let queueHook = null;
export const setQueueHook = (hook) => { queueHook = hook; };

export const queue = {
  add(items, { next = false } = {}) {
    const list = [items].flat().map(normItem).filter(Boolean).map((i) => ({ ...i, qid: uid(), played: false }));
    if (!list.length) return 0;
    emit('queue:add', list);                                  // (a taste signal: see taste.js)
    if (queueHook) { queueHook.add(list, next); return list.length; }
    if (next) {
      // "play next" goes right after whatever is playing now (before the first upcoming item), not in front of already-played ones
      const at = Math.max(0, S.queue.findIndex((q) => !q.played));
      S.queue.splice(S.queue.some((q) => !q.played) ? at : S.queue.length, 0, ...list);
    } else S.queue.push(...list);
    persistQueue();
    emit('queue');
    return list.length;
  },
  removeAt(i) {
    if (i < 0 || i >= S.queue.length) return null;
    const [gone] = S.queue.splice(i, 1);
    if (queueHook) queueHook.remove(gone.qid);
    else persistQueue();
    emit('queue');
    return gone;
  },
  /** An item started playing. It STAYS in the queue (marked as played) so nothing is ever lost. */
  markPlayed(i) {
    const it = S.queue[i];
    if (!it) return null;
    if (!it.played) {
      it.played = true;
      if (queueHook) queueHook.take(it.qid); else persistQueue();
    }
    S.queueCur = it.qid;
    emit('queue');
    return it;
  },
  /** Back to "upcoming" (loop, or the person wants it again). */
  unplay(qid = null) {
    let changed = false;
    S.queue.forEach((q) => { if ((qid == null || q.qid === qid) && q.played) { q.played = false; changed = true; } });
    if (!changed) return;
    if (queueHook) queueHook.unplay(qid); else persistQueue();
    emit('queue');
  },
  /** Everything not played yet, in order. */
  upcoming() { return S.queue.filter((q) => !q.played); },
  removePlayed() {
    const gone = S.queue.filter((q) => q.played);
    if (!gone.length) return 0;
    gone.forEach((g) => { const i = S.queue.indexOf(g); if (i >= 0) queue.removeAt(i); });
    return gone.length;
  },
  move(from, to) {
    if (from === to || from < 0 || from >= S.queue.length) return;
    to = Math.max(0, Math.min(S.queue.length - 1, to));
    const [it] = S.queue.splice(from, 1);
    S.queue.splice(to, 0, it);
    if (queueHook) queueHook.move(it.qid, to);
    else persistQueue();
    emit('queue');
  },
  clear() {
    const old = S.queue;
    S.queue = [];
    S.queueCur = null;
    if (queueHook) queueHook.clear();
    else persistQueue();
    emit('queue');
    return old;
  },
  restore(items) {
    S.queue = items;
    if (queueHook) { queueHook.clear(); queueHook.add(items.filter((q) => !q.played), false); } else persistQueue();
    emit('queue');
  },
  shuffle() {
    if (queueHook) return;                                   // the shared order is not ours to shuffle
    const up = S.queue.filter((q) => !q.played);
    for (let i = up.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [up[i], up[j]] = [up[j], up[i]];
    }
    let k = 0;
    S.queue = S.queue.map((q) => (q.played ? q : up[k++]));
    persistQueue();
    emit('queue');
  },
  /** The room's queue as the server has it (never written to localStorage). */
  setMirror(items) {
    S.queue = (Array.isArray(items) ? items : []).map((x) => (normItem(x) ? { ...normItem(x), qid: x.qid || uid(), by: x.by || '', by_mid: x.by_mid || null, played: !!x.played } : null)).filter(Boolean);
    emit('queue');
  },
  /** Back from a room: bring the personal queue back. */
  reloadPersonal() {
    const q = store.get('ytp.queue', []);
    S.queue = (Array.isArray(q) ? q : []).map((x) => (x && normItem(x) ? { ...normItem(x), qid: x.qid || uid(), played: !!x.played } : null)).filter(Boolean);
    emit('queue');
  },
};

// ------------------------------------------------------- history / saved --
export function addHistory(item) {
  const it = normItem(item);
  if (!it) return;
  S.history = [{ ...it, at: Date.now() }, ...S.history.filter((h) => h.id !== it.id)].slice(0, 200);
  persistHistory();
  emit('history');
}

export function updateHistoryMeta(id, patch) {
  const h = S.history.find((x) => x.id === id);
  if (h) { Object.assign(h, patch); persistHistory(); }
  const s = S.saved.find((x) => x.id === id);
  if (s) { Object.assign(s, patch); persistSaved(); }
}

export function removeHistory(id) {
  S.history = S.history.filter((h) => h.id !== id);
  persistHistory();
  emit('history');
}

export function clearHistory() {
  S.history = [];
  persistHistory();
  emit('history');
}

export const isSaved = (id) => S.saved.some((s) => s.id === id);

export function toggleSaved(item) {
  const it = normItem(item);
  if (!it) return false;
  if (isSaved(it.id)) {
    S.saved = S.saved.filter((s) => s.id !== it.id);
    persistSaved();
    emit('saved');
    return false;
  }
  S.saved = [it, ...S.saved];
  persistSaved();
  emit('saved');
  emit('saved:add', it);
  return true;
}

export function clearSaved() { S.saved = []; persistSaved(); emit('saved'); }

// --------------------------------------------------------- recent searches --
export function pushRecent(q) {
  q = String(q || '').trim();
  if (q.length < 2) return;
  S.recent = [q, ...S.recent.filter((s) => s.toLowerCase() !== q.toLowerCase())].slice(0, 10);
  persistRecent();
  emit('search', q);
}
export function removeRecent(q) { S.recent = S.recent.filter((s) => s !== q); persistRecent(); }
export function clearRecent() { S.recent = []; persistRecent(); }
