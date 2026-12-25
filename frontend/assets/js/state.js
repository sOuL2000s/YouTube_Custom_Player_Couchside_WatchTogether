// Application state + persistence (queue, playlist context, history, saved, settings).
import { emitter, store, uid, thumbFor } from './util.js';

export const bus = emitter();
export const on = bus.on;
export const emit = bus.emit;

const DEFAULT_SETTINGS = {
  autoplay: true, shuffle: false, loop: 'off', volume: 100, muted: false, rate: 1,
  theme: 'dark', sidebar: true, theater: false, miniHidden: false, mode: 'yt',
};

export const S = {
  settings: { ...DEFAULT_SETTINGS, ...(store.get('ytp.settings', {}) || {}) },
  current: null,          // the video loaded in the player
  ctx: null,              // playlist / mix being played through: {id,title,items[],index,hasMore,nextStart,isMix,native}
  queue: [],              // manual "up next" queue
  history: [],            // newest first
  saved: [],              // watch later
  playlists: [],          // the person's own playlists, newest first: {id,title,items[],at}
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
    thumbnail: x.thumbnail || (x.kind === 'torrent' || x.kind === 'link' ? '' : thumbFor(id)),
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
    music: !!x.music,                       // a song from YouTube Music (square cover art, artist / album links)
    artistId: x.artist_id || x.artistId || null,
    album: x.album || null,
    link: x.link && typeof x.link.url === 'string' && x.link.provider ? { provider: x.link.provider, url: x.link.url, ref: x.link.ref || '', kind: x.link.kind || 'page', ...(x.link.embeddable != null ? { embeddable: !!x.link.embeddable } : {}) } : null,
    torrent: x.torrent && x.torrent.magnet ? { hash: x.torrent.hash, file: x.torrent.file, magnet: x.torrent.magnet, name: x.torrent.name || '', size: x.torrent.size || 0 } : null,
  };
}

export const isLink = (it) => !!it && it.kind === 'link' && !!it.link;
export const isTorrent = (it) => !!it && (it.kind === 'torrent' || (typeof it.id === 'string' && it.id.startsWith('bt') && !!it.torrent));

const slim = (it) => ({
  kind: it.kind === 'torrent' || it.kind === 'link' ? it.kind : undefined, torrent: it.torrent || undefined, link: it.link || undefined,
  music: it.music || undefined, artistId: it.artistId || undefined, album: it.album || undefined,
  id: it.id, title: it.title, channel: it.channel, channel_id: it.channel_id, channel_handle: it.channel_handle,
  duration: it.duration, thumbnail: it.thumbnail, live_status: it.live_status, is_short: it.is_short,
  view_count: it.view_count, timestamp: it.timestamp,
});

// ------------------------------------------------------------ persistence --
const CTX_KEEP = 2000;          // songs of the playing list kept across a reload ("Shuffle all" of an artist can be very long)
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
window.addEventListener('pagehide', () => { if (!queueHook) store.set('ytp.queue', queueSnapshot()); flushNow(); });
window.addEventListener('beforeunload', () => flushNow());
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') flushNow(); });
/** Write everything that is debounced, right now (the tab may be about to go away). */
export function flushNow() {
  try {
    for (const k of Object.keys(saveTimers)) { clearTimeout(saveTimers[k]); delete saveTimers[k]; }
    store.set('ytp.history', S.history.map((h) => ({ ...slim(h), at: h.at })));
    store.set('ytp.saved', S.saved.map(slim));
    store.set('ytp.recent', S.recent);
    store.set('ytp.settings', S.settings);
    if (S.ctx && !S.ctx.native) store.set('ytp.ctx', { ...S.ctx, items: S.ctx.items.slice(0, CTX_KEEP).map(slim) });
    progDirty = true; flushProgress();
  } catch { /* storage is full or blocked: nothing more to do */ }
  emit('flush');
}
const persistHistory = () => persistSoon('ytp.history', () => S.history.map((h) => ({ ...slim(h), at: h.at })));
const persistSaved = () => persistSoon('ytp.saved', () => S.saved.map(slim));
const persistRecent = () => persistSoon('ytp.recent', () => S.recent);
export function persistCtx() {
  persistSoon('ytp.ctx', () => (S.ctx && !S.ctx.native
    ? { ...S.ctx, items: S.ctx.items.slice(0, CTX_KEEP).map(slim) } : null));
}
/**
 * What is playing, and where it is. A position of null NEVER means "from the start": it keeps the position that is
 * already saved for this video (metadata updates, retitles and the like used to overwrite it with 0, which is why
 * videos came back from the beginning after a reload).
 */
export function persistCurrent(pos = null) {
  if (!S.current) { store.del('ytp.current'); return; }
  const id = S.current.id;
  const keep = progress[id]?.done ? 0 : (progress[id]?.p ?? S.current.start ?? 0);
  const p = Number.isFinite(pos) && pos >= 0 ? pos : keep;
  store.set('ytp.current', { item: slim(S.current), pos: Math.floor(p), start: S.current.start ?? null, at: Date.now() });
}

// ------------------------------------------------- watch progress (resume) --
// id -> { p: position (s), d: duration (s), t: when, done?: 1 }. Every video, song and torrent file remembers where
// you stopped, so playing it again (from history, a link, a playlist, another day) continues there.
const PROG_KEY = 'ytp.progress';
const PROG_MAX = 800;
let progress = {};
let progDirty = false;
const flushProgress = () => {
  if (!progDirty) return;
  progDirty = false;
  const ids = Object.keys(progress);
  if (ids.length > PROG_MAX) {                               // forget the oldest
    ids.sort((a, b) => progress[a].t - progress[b].t).slice(0, ids.length - PROG_MAX).forEach((k) => delete progress[k]);
  }
  store.set(PROG_KEY, progress);
};

export function saveProgress(id, pos, dur = 0) {
  if (!id || !Number.isFinite(pos) || pos < 0) return;
  const old = progress[id];
  const d = dur > 0 ? Math.round(dur) : (old?.d || 0);
  const done = d > 0 && (d - pos < 12 || pos / d > 0.96);
  const next = done ? { p: 0, d, t: Date.now(), done: 1 } : { p: Math.floor(pos), d, t: Date.now() };
  if (old && old.p === next.p && old.done === next.done && old.d === next.d) return;
  progress[id] = next;
  progDirty = true;
  flushProgress();
}
export const getProgress = (id) => progress[id] || null;
/** Seconds to continue from, or 0 to start at the beginning (not started, nearly finished or watched to the end). */
export function resumePoint(id, maxAgeMs = 0) {
  const g = progress[id];
  if (!g || g.done || g.p < 10) return 0;
  if (maxAgeMs && Date.now() - (g.t || 0) > maxAgeMs) return 0;
  if (g.d > 0 && g.d - g.p < 15) return 0;
  return g.p;
}
/** 0..1 of the video already watched (1 when finished); 0 when unknown. */
export function watchedFraction(id) {
  const g = progress[id];
  if (!g) return 0;
  if (g.done) return 1;
  return g.d > 0 ? Math.min(1, g.p / g.d) : 0;
}
export function clearProgress(id = null) {
  if (id) delete progress[id]; else progress = {};
  progDirty = true;
  flushProgress();
  emit('progress', id);
}
export const allProgress = () => progress;

/** Ask the browser to keep our data (history, queue, positions) even when the device is short of space. */
export function requestPersistentStorage() {
  try { navigator.storage?.persist?.().catch(() => {}); } catch { /* optional */ }
}

// ---- backup / restore of everything this app keeps in the browser
export function exportData() {
  const out = {};
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && k.startsWith('ytp.') && k !== 'ytp.torrentKey' && k !== 'ytp.btDevice' && k !== 'ytp.btFolder' && k !== 'ytp.lyricsCache') out[k] = JSON.parse(localStorage.getItem(k));
    }
  } catch { /* ignore */ }
  return { app: 'couchside', version: 1, exported: new Date().toISOString(), data: out };
}
export function importData(blob) {
  if (!blob || blob.app !== 'couchside' || typeof blob.data !== 'object') throw new Error('That is not a Couchside backup file.');
  let n = 0;
  for (const [k, v] of Object.entries(blob.data)) {
    if (!k.startsWith('ytp.') || k === 'ytp.torrentKey' || k === 'ytp.btDevice' || k === 'ytp.btFolder' || k === 'ytp.lyricsCache') continue;
    store.set(k, v);
    n++;
  }
  return n;
}

export function loadPersisted() {
  const prog = store.get(PROG_KEY, {});
  progress = prog && typeof prog === 'object' && !Array.isArray(prog) ? prog : {};
  const q = store.get('ytp.queue') ?? store.get('yt_queue', []);          // yt_queue = pre-rewrite key
  S.queue = (Array.isArray(q) ? q : []).map((x) => (x && normItem(x) ? { ...normItem(x), qid: x.qid || uid(), played: !!x.played } : null)).filter(Boolean);
  const hist = store.get('ytp.history', []);
  S.history = (Array.isArray(hist) ? hist : []).map((x) => (normItem(x) ? { ...normItem(x), at: x.at || Date.now() } : null)).filter(Boolean);
  const saved = store.get('ytp.saved', []);
  S.saved = (Array.isArray(saved) ? saved : []).map(normItem).filter(Boolean);
  S.playlists = readPlaylists();
  const recent = store.get('ytp.recent') ?? store.get('yt_recent_searches', []);
  S.recent = (Array.isArray(recent) ? recent : []).filter((s) => typeof s === 'string').slice(0, 10);
  const ctx = store.get('ytp.ctx', null);
  if (ctx && Array.isArray(ctx.items) && ctx.items.length) {
    S.ctx = { ...ctx, items: ctx.items.map(normItem).filter(Boolean) };
  }
  const cur = store.get('ytp.current') ?? (store.get('yt_current_video') ? { item: store.get('yt_current_video'), pos: 0 } : null);
  if (cur?.item && normItem(cur.item)) {
    const ci = normItem(cur.item);
    const saved = progress[ci.id];
    const pos = saved && !saved.done && saved.t >= (cur.at || 0) ? saved.p : (cur.pos || saved?.p || 0);
    S.current = { ...ci, start: pos || 0, restored: true };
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

// ---------------------------------------------------------- own playlists --
// Made from the queue (see playlists.js). Written at once, like the queue. Every write says whether the browser really
// stored it, so the person can be told when it did not.
const PLAYLISTS_KEY = 'ytp.playlists';
export const MAX_PLAYLIST_NAME = 80;

function readPlaylists() {
  const raw = store.get(PLAYLISTS_KEY, []);
  return (Array.isArray(raw) ? raw : []).filter((p) => p && p.id && Array.isArray(p.items))
    .map((p) => ({ id: String(p.id), title: cleanName(p.title), at: p.at || Date.now(), items: p.items.map(normItem).filter(Boolean) }));
}
function writePlaylists() {
  const ok = store.set(PLAYLISTS_KEY, S.playlists.map((p) => ({ id: p.id, title: p.title, at: p.at, items: p.items.map(slim) })));
  emit('playlists');
  return ok;
}
const cleanName = (t) => String(t || '').replace(/\s+/g, ' ').trim().slice(0, MAX_PLAYLIST_NAME) || 'Untitled playlist';
const findPlaylist = (id) => S.playlists.find((p) => p.id === id);
// another tab changed them: take over its copy, so this tab never writes an old list over it
window.addEventListener('storage', (e) => { if (e.key === PLAYLISTS_KEY) { S.playlists = readPlaylists(); emit('playlists'); } });

export const playlists = {
  /** A new playlist holding copies of `items` (each video once). -> { playlist, added, skipped, ok } */
  create(title, items) {
    const playlist = { id: uid(), title: cleanName(title), at: Date.now(), items: [] };
    S.playlists = [playlist, ...S.playlists];
    return { playlist, ...playlists.addItems(playlist.id, items) };
  },
  addItems(id, items) {
    const p = findPlaylist(id);
    if (!p) return { added: 0, skipped: 0, ok: false };
    const known = new Set(p.items.map((i) => i.id));
    const list = items.map(normItem).filter(Boolean);
    const fresh = list.filter((i) => !known.has(i.id) && known.add(i.id));
    p.items.push(...fresh);
    return { added: fresh.length, skipped: list.length - fresh.length, ok: writePlaylists() };
  },
  rename(id, title) {
    const p = findPlaylist(id);
    if (!p) return false;
    p.title = cleanName(title);
    return writePlaylists();
  },
  /** Removals return a function that undoes them (null when there was nothing to remove). */
  remove(id) {
    const at = S.playlists.findIndex((p) => p.id === id);
    if (at < 0) return null;
    const [gone] = S.playlists.splice(at, 1);
    writePlaylists();
    return () => { if (!findPlaylist(id)) { S.playlists.splice(at, 0, gone); writePlaylists(); } };
  },
  removeItems(id, ids) {
    const p = findPlaylist(id);
    const gone = p ? p.items.map((it, i) => ({ it, i })).filter((x) => ids.includes(x.it.id)) : [];
    if (!gone.length) return null;
    p.items = p.items.filter((it) => !ids.includes(it.id));
    writePlaylists();
    return () => {
      const now = findPlaylist(id);
      if (!now) return;
      gone.forEach(({ it, i }) => { if (!now.items.some((x) => x.id === it.id)) now.items.splice(i, 0, it); });
      writePlaylists();
    };
  },
  /** Sort with `compare`; returns the undo. */
  sort(id, compare) {
    const p = findPlaylist(id);
    if (!p) return null;
    const before = p.items.map((i) => i.id);
    p.items = p.items.slice().sort(compare);
    writePlaylists();
    return () => {
      const now = findPlaylist(id);
      if (!now) return;
      const rank = (it) => { const k = before.indexOf(it.id); return k < 0 ? Infinity : k; };
      now.items = now.items.map((it) => [rank(it), it]).sort((x, y) => (x[0] === y[0] ? 0 : x[0] - y[0])).map((x) => x[1]);
      writePlaylists();
    };
  },
  /**
   * Put the videos of the playlists `ids` together (each video once), in a new playlist called `title` or at the end of
   * the playlist `into`. `removeSources` deletes the ones that were merged. -> { playlist, added, skipped, ok, undo }
   */
  merge(ids, { into = null, title = '', removeSources = false } = {}) {
    const sources = ids.map(findPlaylist).filter((p) => p && p.id !== into);
    const items = sources.flatMap((p) => p.items);
    const target = into ? findPlaylist(into) : null;
    if (into && !target) return { playlist: null, added: 0, skipped: 0, ok: false, undo: () => {} };
    const had = new Set(target ? target.items.map((i) => i.id) : []);
    const r = target ? { playlist: target, ...playlists.addItems(into, items) } : playlists.create(title, items);
    const added = new Set(r.playlist.items.map((i) => i.id).filter((x) => !had.has(x)));
    const removed = [];
    if (removeSources) {
      S.playlists.forEach((p, i) => { if (sources.includes(p)) removed.push({ p, i }); });
      S.playlists = S.playlists.filter((p) => !sources.includes(p));
      r.ok = writePlaylists();
    }
    const undo = () => {
      removed.forEach(({ p, i }) => { if (!findPlaylist(p.id)) S.playlists.splice(i, 0, p); });
      if (into) { const now = findPlaylist(into); if (now) now.items = now.items.filter((i) => !added.has(i.id)); }
      else S.playlists = S.playlists.filter((p) => p.id !== r.playlist.id);
      writePlaylists();
    };
    return { ...r, undo };
  },
  moveItem(id, from, to) {
    const p = findPlaylist(id);
    if (!p?.items[from] || to < 0 || to >= p.items.length) return;
    p.items.splice(to, 0, p.items.splice(from, 1)[0]);
    writePlaylists();
  },
};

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
