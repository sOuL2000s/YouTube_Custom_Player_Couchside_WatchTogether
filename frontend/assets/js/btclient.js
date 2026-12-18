// The torrent client that lives ON THE PERSON'S DEVICE.
//
// Nothing about a torrent touches the server except the search scrapers: the swarm is joined from this browser
// (WebTorrent: peers over WebRTC, plus HTTP web seeds), the pieces are written to this device's own file storage
// (the browser's private file system, or a real folder the person picked on Chrome / Edge), progress, speed, peers and
// the file list are read from the client that runs here, and playback streams straight from those pieces through the
// service worker (see sw.js: "/__bt/..." URLs). Several people in a Watch Together room each download on their own
// device and trade pieces with each other.
//
// What a browser can NOT do: talk to ordinary BitTorrent peers (TCP / uTP / DHT). It only meets peers that also use
// WebRTC, and web seeds. Torrents nobody shares over WebRTC (most of what the big index sites list) find no peers
// here; the UI says so plainly instead of waiting forever.
import { store } from './util.js';
import { emit } from './state.js';

// ---------------------------------------------------------------- constants --
const REG_KEY = 'ytp.btDevice';                 // what is on this device: { [infoHash]: record }
const FOLDER_KEY = 'ytp.btFolder';              // { name } of the folder the person picked (the handle itself lives in IndexedDB)
export const DEFAULT_TRACKERS = [
  'wss://tracker.openwebtorrent.com', 'wss://tracker.webtorrent.dev', 'wss://tracker.btorrent.xyz', 'wss://tracker.files.fm:7073/announce',
];
const DEFAULT_STUN = ['stun:stun.l.google.com:19302', 'stun:stun1.l.google.com:19302', 'stun:stun.cloudflare.com:3478'];
const KEEP_UNPINNED_MS = 3 * 24 * 3600e3;       // torrents that were only watched are cleaned up after this long unused
const CHUNK = 512 * 1024;                       // what is handed to the service worker per request
const VIDEO_EXT = /\.(mp4|m4v|webm|mkv|mov|avi|ts|m2ts|mpg|mpeg|ogv|wmv|flv|3gp)$/i;
const AUDIO_EXT = /\.(mp3|m4a|aac|flac|wav|ogg|oga|opus|wma|weba)$/i;
const SUB_EXT = /\.(srt|vtt|ass|ssa|sub)$/i;
const NATIVE_EXT = /\.(mp4|m4v|webm|mov|ogv|mkv|mp3|m4a|aac|flac|wav|ogg|oga|opus|weba)$/i;   // what browsers usually decode without help
const MIME = {
  mp4: 'video/mp4', m4v: 'video/mp4', webm: 'video/webm', mkv: 'video/x-matroska', mov: 'video/quicktime', ogv: 'video/ogg', avi: 'video/x-msvideo',
  ts: 'video/mp2t', mpg: 'video/mpeg', mpeg: 'video/mpeg', mp3: 'audio/mpeg', m4a: 'audio/mp4', aac: 'audio/aac', flac: 'audio/flac', wav: 'audio/wav',
  ogg: 'audio/ogg', oga: 'audio/ogg', opus: 'audio/ogg', weba: 'audio/webm', srt: 'application/x-subrip', vtt: 'text/vtt',
};

export const fileKind = (name) => (VIDEO_EXT.test(name) ? 'video' : AUDIO_EXT.test(name) ? 'audio' : SUB_EXT.test(name) ? 'subtitle' : 'other');
export const mimeFor = (name) => MIME[(/\.([A-Za-z0-9]+)$/.exec(name) || [])[1]?.toLowerCase()] || 'application/octet-stream';

export class BtError extends Error {
  constructor(code, message) { super(message); this.name = 'BtError'; this.code = code; }
}

// ------------------------------------------------------------- capabilities --
/** What this browser can do, so the UI can explain instead of failing. */
export function capabilities() {
  const secure = !!window.isSecureContext;
  const opfs = !!(navigator.storage?.getDirectory && globalThis.FileSystemFileHandle?.prototype?.createWritable);
  return {
    secure,
    webrtc: typeof RTCPeerConnection === 'function',
    serviceWorker: 'serviceWorker' in navigator && secure,
    persistent: opfs,                                           // pieces survive a reload (otherwise they only live in memory)
    folder: typeof window.showDirectoryPicker === 'function' && secure,
    savePicker: typeof window.showSaveFilePicker === 'function' && secure,
  };
}

// ------------------------------------------------------------ small storage --
let dbPromise = null;
const memIdb = new Map();
function db() {
  if (!dbPromise) {
    dbPromise = new Promise((resolve) => {
      try {
        const req = indexedDB.open('couchside-bt', 1);
        req.onupgradeneeded = () => { req.result.createObjectStore('meta'); req.result.createObjectStore('dirs'); };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => resolve(null);
      } catch { resolve(null); }
    });
  }
  return dbPromise;
}
async function idb(storeName, mode, fn) {
  const d = await db();
  if (!d) return fn(null);
  return new Promise((resolve, reject) => {
    try {
      const tx = d.transaction(storeName, mode);
      const out = fn(tx.objectStore(storeName));
      tx.oncomplete = () => resolve(out && 'result' in out ? out.result : undefined);
      tx.onerror = () => reject(tx.error);
    } catch (err) { reject(err); }
  });
}
const idbGet = async (s, k) => { try { return await idb(s, 'readonly', (st) => (st ? st.get(k) : { result: memIdb.get(`${s}:${k}`) })); } catch { return undefined; } };
const idbPut = async (s, k, v) => { try { await idb(s, 'readwrite', (st) => { if (st) st.put(v, k); else memIdb.set(`${s}:${k}`, v); }); } catch { /* private mode */ } };
const idbDel = async (s, k) => { try { await idb(s, 'readwrite', (st) => { if (st) st.delete(k); else memIdb.delete(`${s}:${k}`); }); } catch { /* ignore */ } };

// ---------------------------------------------------------------- registry --
// One small record per torrent on this device. It lets the list show torrents that are not running right now, and lets
// a reload carry on (the .torrent bytes are kept in IndexedDB, so no peers are needed to see the files or play what is done).
let registry = (() => { const r = store.get(REG_KEY, {}); return r && typeof r === 'object' ? r : {}; })();
const saveRegistry = () => store.set(REG_KEY, registry);
const rec = (hash) => registry[hash] || null;
function patchRec(hash, patch) {
  registry[hash] = { hash, addedAt: Date.now(), keep: false, paused: false, ...(registry[hash] || {}), ...patch };
  saveRegistry();
  return registry[hash];
}

// ------------------------------------------------------------------ helpers --
const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
/** The 40-character info hash of a magnet link (or of a bare hash). null when there is none. */
export function parseHash(text) {
  const m = /xt=urn:btih:([A-Za-z0-9]+)/i.exec(String(text || '')) || /^([0-9a-f]{40})$/i.exec(String(text || '').trim());
  if (!m) return null;
  const h = m[1];
  if (/^[0-9a-f]{40}$/i.test(h)) return h.toLowerCase();
  if (h.length === 32 && /^[A-Za-z2-7]+$/.test(h)) {
    let bits = '';
    for (const c of h.toUpperCase()) bits += B32.indexOf(c).toString(2).padStart(5, '0');
    let hex = '';
    for (let i = 0; i + 4 <= bits.length && hex.length < 40; i += 4) hex += parseInt(bits.slice(i, i + 4), 2).toString(16);
    return hex.slice(0, 40);
  }
  return null;
}
const once = (emitter, ev, ms = 0) => new Promise((resolve, reject) => {
  const t = ms ? setTimeout(() => reject(new BtError('timeout', 'Timed out.')), ms) : null;
  emitter.once(ev, (...a) => { clearTimeout(t); resolve(a[0]); });
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ------------------------------------------------------------------ the client --
let config = { trackers: DEFAULT_TRACKERS, stun: DEFAULT_STUN };
/** The server may know better trackers / STUN servers than the built-in ones (it only hands out two short lists, nothing else). */
export function configure({ trackers, stun } = {}) {
  if (Array.isArray(trackers) && trackers.length) config.trackers = trackers.filter((u) => /^wss?:\/\//i.test(u));
  if (Array.isArray(stun) && stun.length) config.stun = stun;
}
let WT = null;
let client = null;
let starting = null;
const entries = new Map();                        // infoHash -> { hash, t, source, error, addedAt, playing:Set, streams:number, noPeers }

/** Load WebTorrent (once, only when a torrent is really opened) and start the client. */
export function start() {
  if (client) return Promise.resolve(client);
  if (starting) return starting;
  starting = (async () => {
    const cap = capabilities();
    if (!cap.webrtc) throw new BtError('no_webrtc', 'This browser has no WebRTC, which torrents in the browser need.');
    WT = (await import('../vendor/webtorrent.min.js')).default;
    client = new WT({ tracker: { rtcConfig: { iceServers: [{ urls: config.stun }] } }, dht: false, lsd: false, utp: false });
    client.on('error', (err) => console.warn('[torrent client]', err?.message || err));
    installBridge();
    return client;
  })().catch((err) => { starting = null; throw err; });
  return starting;
}

// ------------------------------------------------------------ chosen folder --
export const folderName = () => (store.get(FOLDER_KEY, null) || {}).name || '';
/** Let the person pick a real folder on this device (Chrome / Edge). New torrents are then stored there as ordinary files. */
export async function chooseFolder() {
  if (!capabilities().folder) throw new BtError('no_folder', 'This browser cannot save into a folder you choose. Torrents are kept in the browser\'s own storage instead.');
  const handle = await window.showDirectoryPicker({ id: 'couchside-torrents', mode: 'readwrite' });
  await idbPut('dirs', 'root', handle);
  store.set(FOLDER_KEY, { name: handle.name });
  emit('torrent:storage');
  return handle.name;
}
export async function useBrowserStorage() { await idbDel('dirs', 'root'); store.set(FOLDER_KEY, null); emit('torrent:storage'); }
/** The folder handle, if the browser still lets us use it. Needs a click when the permission has lapsed (call from a button). */
export async function folderHandle({ ask = false } = {}) {
  const h = await idbGet('dirs', 'root');
  if (!h) return null;
  try {
    let perm = await h.queryPermission({ mode: 'readwrite' });
    if (perm !== 'granted' && ask) perm = await h.requestPermission({ mode: 'readwrite' });
    return perm === 'granted' ? h : 'denied';
  } catch { return null; }
}

// -------------------------------------------------------- adding / loading --
const announceList = () => config.trackers.slice();

async function openOpts(hash) {
  const opts = { announce: announceList(), deselect: true, noPeersIntervalTime: 15, destroyStoreOnDestroy: false };
  const r = rec(hash);
  if (r?.folder) {
    const h = await folderHandle();
    if (!h || h === 'denied') throw new BtError('folder_permission', `Allow Couchside to use the folder "${folderName() || 'you picked'}" again to open this torrent.`);
    opts.rootDir = h;
  }
  return opts;
}

function track(entry) {
  const t = entry.t;
  const hash = () => t.infoHash;
  t.on('infoHash', () => { if (!entry.hash) { entry.hash = t.infoHash; entries.set(entry.hash, entry); } });
  t.on('metadata', async () => {
    const files = t.files.slice(0, 500).map((f, i) => ({ index: i, name: f.name, path: f.path, size: f.length, kind: fileKind(f.name) }));
    patchRec(hash(), { name: t.name, size: t.length, files, magnet: t.magnetURI, dir: `${t.name} - ${t.infoHash.slice(0, 8)}`, used: Date.now() });
    if (t.torrentFile) idbPut('meta', hash(), new Uint8Array(t.torrentFile));
    applySelection(entry);
    emit('torrent:changed');
  });
  t.on('ready', () => { applySelection(entry); emit('torrent:changed'); });
  t.on('wire', () => { entry.noPeers = false; });
  t.on('noPeers', () => { if (!t.numPeers) entry.noPeers = true; });
  t.on('done', () => {
    const r = rec(hash());
    if (r && !r.complete) { patchRec(hash(), { complete: true }); if (r.keep) emit('torrent:done', { hash: hash(), name: t.name }); }
    emit('torrent:changed');
  });
  t.on('error', (err) => { entry.error = err?.message || String(err); emit('torrent:changed'); });
  t.on('close', () => { entry.t = null; });
}

/** Make sure the torrent is running in this tab. `source` is a magnet link or .torrent bytes; without one the stored copy is used. */
async function load(hash, source = null) {
  let entry = entries.get(hash);
  if (entry?.t) return entry;
  const c = await start();
  // the .torrent kept on this device beats any magnet: it already holds the file list, so what is on disk is recognised at once
  const stored = (await idbGet('meta', hash)) || source || rec(hash)?.magnet || `magnet:?xt=urn:btih:${hash}`;
  const opts = await openOpts(hash);
  if (rec(hash)?.paused) opts.paused = true;
  entry = entry || { hash, t: null, error: '', addedAt: Date.now(), playing: new Set(), streams: 0, noPeers: false };
  entry.error = '';
  entry.addedAt = Date.now();
  entry.t = c.add(stored, opts);
  entries.set(hash, entry);
  track(entry);
  patchRec(hash, { used: Date.now() });
  return entry;
}

/**
 * Open a torrent on this device. `magnet` (text) or `data` (.torrent bytes). `keep` = download all of it and keep it;
 * otherwise only what is played / saved is fetched and the rest is cleaned up later.
 * Resolves as soon as the torrent is known (its file list may still be coming from the swarm).
 */
export async function add({ magnet, data, keep = false } = {}) {
  let hash = magnet ? parseHash(magnet) : null;
  if (magnet && !hash) throw new BtError('bad_magnet', 'That is not a valid magnet link.');
  const c = await start();
  let entry = hash ? entries.get(hash) : null;
  if (entry?.t) {
    if (keep && !rec(hash)?.keep) patchRec(hash, { keep: true, wanted: 'all' });
    applySelection(entry);
    emit('torrent:changed');
    return hash;
  }
  const folder = !!folderName() && (await folderHandle()) && capabilities().folder;
  if (data) {
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data);
    if (bytes[0] !== 0x64) throw new BtError('bad_torrent', 'That does not look like a .torrent file.');
    entry = { hash: null, t: null, error: '', addedAt: Date.now(), playing: new Set(), streams: 0, noPeers: false };
    const opts = { announce: announceList(), deselect: true, noPeersIntervalTime: 15 };
    if (folder && folder !== 'denied') opts.rootDir = folder;
    entry.t = c.add(bytes, opts);
    track(entry);
    if (!entry.t.infoHash) await once(entry.t, 'infoHash', 8000).catch(() => { throw new BtError('bad_torrent', 'That .torrent file could not be read.'); });
    hash = entry.t.infoHash;
    entry.hash = hash;
    entries.set(hash, entry);
    patchRec(hash, { magnet: entry.t.magnetURI || `magnet:?xt=urn:btih:${hash}`, folder: !!(folder && folder !== 'denied'), keep, wanted: keep ? 'all' : undefined });
  } else {
    patchRec(hash, { magnet, keep: keep || !!rec(hash)?.keep, folder: !!(folder && folder !== 'denied'), wanted: keep ? 'all' : rec(hash)?.wanted });
    await load(hash, magnet);
  }
  emit('torrent:changed');
  return hash;
}

/** Wait until the file list is known. Rejects after `timeout` ms with a clear "no peers" error. */
export async function whenReady(hash, { timeout = 90000, onProgress, signal } = {}) {
  const started = Date.now();
  for (;;) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const e = entries.get(hash);
    if (e?.error) throw new BtError('torrent_error', e.error);
    const snap = snapshot(hash);
    if (snap) {
      onProgress?.(snap);
      if (snap.has_metadata && e?.t?.files?.length) return snap;
    }
    if (!e?.t) await load(hash).catch((err) => { throw err; });
    if (Date.now() - started > timeout) throw new BtError('no_peers', noPeersMessage());
    await sleep(500);
  }
}

export const noPeersMessage = () =>
  'No peers answered. A browser can only reach peers that use WebRTC (and web seeds); this torrent may have none, even if it lists many seeders. Try another result or another source.';

// --------------------------------------------------------------- selection --
/** Decide which files download: everything for "kept" torrents, otherwise only what is playing / being saved. */
function applySelection(entry) {
  const t = entry.t;
  if (!t || !t.files?.length || t.destroyed) return;
  const r = rec(t.infoHash) || {};
  const all = r.keep && (r.wanted === 'all' || r.wanted == null);
  const wanted = new Set(Array.isArray(r.wanted) ? r.wanted : []);
  t.files.forEach((f, i) => {
    if ((all || wanted.has(i) || entry.playing.has(i)) && !r.paused) f.select(); else f.deselect();
  });
}

/** Download these files fully (all of them when `files` is empty). `keep` marks the torrent to be kept. */
export async function want(hash, files = [], { keep = true } = {}) {
  const e = entries.get(hash) || await load(hash);
  const r = rec(hash) || {};
  const wanted = files.length ? [...new Set([...(Array.isArray(r.wanted) ? r.wanted : []), ...files])] : 'all';
  patchRec(hash, { keep: keep || r.keep, wanted: r.wanted === 'all' ? 'all' : wanted, paused: false, used: Date.now() });
  if (e.t?.paused) e.t.resume();
  applySelection(e);
  emit('torrent:changed');
}

/** The file being played / saved is fetched with priority and keeps downloading after the first bytes. */
function markPlaying(entry, index) {
  if (!entry.t?.files?.[index]) return;
  entry.playing.add(index);
  entry.t.files[index].select();
  patchRec(entry.t.infoHash, { used: Date.now() });
}

export function pause(hash, paused = true) {
  const e = entries.get(hash);
  patchRec(hash, { paused });
  if (e?.t) { if (paused) e.t.pause(); else { e.t.resume(); applySelection(e); } }
  else if (!paused) load(hash).catch(() => {});
  emit('torrent:changed');
}

async function deleteStored(r) {
  if (!r) return;
  try {
    const root = r.folder ? await folderHandle() : await navigator.storage.getDirectory();
    if (root && root !== 'denied' && r.dir) await root.removeEntry(r.dir, { recursive: true }).catch(() => {});
    if (!r.folder && r.dir) { const chunks = await (await navigator.storage.getDirectory()).getDirectoryHandle('chunks').catch(() => null); chunks?.removeEntry(r.dir, { recursive: true }).catch(() => {}); }
  } catch { /* nothing stored */ }
}

/** Stop and forget a torrent. With `deleteData` its files are removed from this device (always, for the browser's own storage). */
export async function remove(hash, { deleteData = true } = {}) {
  const e = entries.get(hash);
  const r = rec(hash);
  const wipe = deleteData || !r?.folder;                       // browser storage cannot be browsed by the person: never leave it behind
  if (e?.t) await new Promise((resolve) => { try { e.t.destroy({ destroyStore: wipe }, () => resolve()); } catch { resolve(); } });
  entries.delete(hash);
  if (wipe && !e?.t) await deleteStored(r);
  delete registry[hash];
  saveRegistry();
  await idbDel('meta', hash);
  emit('torrent:changed');
  return true;
}

// ---------------------------------------------------------------- snapshots --
/** The same shape the old server API answered with, so every screen keeps working: everything here is read from this device. */
export function snapshot(hash) {
  const e = entries.get(hash);
  const r = rec(hash);
  if (!e && !r) return null;
  const t = e?.t && !e.t.destroyed ? e.t : null;
  const has = !!(t?.files?.length) || !!r?.files?.length;
  const files = t?.files?.length
    ? t.files.map((f, i) => ({ index: i, name: f.name, path: f.path, size: f.length, progress: t.ready || t.files.length < 400 ? Math.min(1, f.progress || 0) : 0,
        kind: fileKind(f.name), native: NATIVE_EXT.test(f.name), subtitle: SUB_EXT.test(f.name) }))
    : (r?.files || []).map((f) => ({ ...f, progress: r?.complete ? 1 : 0, native: NATIVE_EXT.test(f.name), subtitle: SUB_EXT.test(f.name) }));
  let state;
  if (e?.error) state = 'error';
  else if (r?.paused) state = 'paused';
  else if (!t) state = r?.complete ? 'finished' : 'stopped';
  else if (!has) state = 'metadata';
  else if (t.done) state = 'finished';
  else state = t.progress > 0 || t.downloadSpeed > 0 ? 'downloading' : 'ready';
  const wires = t?.wires || [];
  const elapsed = e ? Date.now() - e.addedAt : 0;
  return {
    id: hash, name: t?.name || r?.name || '', state, error: e?.error || '', has_metadata: has, paused: !!r?.paused, keep: !!r?.keep, folder: !!r?.folder,
    magnet: t?.magnetURI || r?.magnet || `magnet:?xt=urn:btih:${hash}`,
    progress: t ? t.progress || 0 : r?.complete ? 1 : 0, done: t ? t.downloaded || 0 : r?.complete ? r.size || 0 : 0, total_size: t?.length || r?.size || 0,
    down: t ? t.downloadSpeed || 0 : 0, up: t ? t.uploadSpeed || 0 : 0, peers: t ? t.numPeers || 0 : 0, seeds: wires.filter((w) => w.isSeeder).length,
    no_peers: !!t && !t.numPeers && (e.noPeers || elapsed > 25000) && !(t.done),
    running: !!t, files, added_at: r?.addedAt || 0, used_at: r?.used || 0,
  };
}

/** Everything on this device (running or not), newest first. */
export function list() {
  const hashes = new Set([...Object.keys(registry), ...entries.keys()]);
  return [...hashes].map(snapshot).filter(Boolean).sort((a, b) => (b.used_at || b.added_at) - (a.used_at || a.added_at));
}

// ------------------------------------------------------- reading file bytes --
/** A ReadableStream of one file's bytes from `from` (waits for the pieces, downloading them first). */
export async function openRead(hash, index, { from = 0 } = {}) {
  const e = entries.get(hash) || await load(hash);
  if (!e.t?.files?.length) await whenReady(hash, { timeout: 60000 });
  const f = e.t.files[index];
  if (!f) throw new BtError('no_file', 'No such file in this torrent.');
  markPlaying(e, index);
  if (e.t.paused) e.t.resume();
  return f.stream(from > 0 ? { start: from } : undefined);
}

/** A small text file (a subtitle) as a string. */
export async function readText(hash, index, maxBytes = 3_000_000) {
  const snap = snapshot(hash);
  const size = snap?.files?.[index]?.size || 0;
  if (size > maxBytes) throw new BtError('too_large', 'That subtitle file is too large.');
  const buf = new Uint8Array(await new Response(await openRead(hash, index)).arrayBuffer());
  for (const enc of ['utf-8', 'utf-16le', 'windows-1252']) {
    try { return new TextDecoder(enc, { fatal: true }).decode(buf); } catch { /* try the next one */ }
  }
  return new TextDecoder('latin1').decode(buf);
}

export const srtToVtt = (text) => `WEBVTT\n\n${String(text).replace(/\r\n?/g, '\n').replace(/^\uFEFF/, '').replace(/(\d\d:\d\d:\d\d),(\d{3})/g, '$1.$2')}`;
export async function subtitleBlobUrl(hash, index) {
  const raw = await readText(hash, index);
  const vtt = raw.replace(/^\uFEFF/, '').startsWith('WEBVTT') ? raw : srtToVtt(raw);
  return URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
}

// ----------------------------------------------------- service worker bridge --
let swBase = null;
async function ensureController(wait = 4000) {
  if (!capabilities().serviceWorker) throw new BtError('no_sw', 'Playing torrents needs a secure page (https) and a browser with service workers.');
  if (navigator.serviceWorker.controller) return;
  await Promise.race([navigator.serviceWorker.ready, sleep(wait)]);
  const end = Date.now() + wait;
  while (!navigator.serviceWorker.controller && Date.now() < end) await sleep(100);
  if (!navigator.serviceWorker.controller) throw new BtError('no_sw', 'The page is not controlled by its service worker yet. Reload the page once and try again.');
}
/** Where the service worker answers: <scope>/__bt/ . */
async function bridgeBase() {
  if (swBase) return swBase;
  await ensureController();
  const reg = await navigator.serviceWorker.getRegistration();
  swBase = new URL('__bt/', reg?.scope || new URL('./', location.href)).href;
  return swBase;
}
const enc = (s) => encodeURIComponent(s);
/** URLs the service worker serves from this device's pieces (sync: the base is resolved when the engine starts). */
function bridgeUrl(kind, hash, index, name, size, type) {
  return `${swBase}${kind}/${hash}/${index}/${enc(name)}?size=${size}&type=${enc(type)}`;
}
export async function streamUrl(hash, index) {
  await bridgeBase();
  const f = snapshot(hash)?.files?.[index];
  if (!f) throw new BtError('no_file', 'No such file in this torrent.');
  return bridgeUrl('s', hash, index, f.name, f.size, mimeFor(f.name));
}
export async function downloadUrl(hash, index) {
  await bridgeBase();
  const f = snapshot(hash)?.files?.[index];
  if (!f) throw new BtError('no_file', 'No such file in this torrent.');
  return bridgeUrl('d', hash, index, f.name, f.size, 'application/octet-stream');
}
export async function zipUrl(hash, files = [], name = 'torrent') {
  const base = await bridgeBase();
  return `${base}z/${hash}/${enc(`${String(name).replace(/[\\/:*?"<>|]+/g, '_').slice(0, 80) || 'torrent'}.zip`)}${files.length ? `?files=${files.join(',')}` : ''}`;
}

let pingTimer = null;
let openStreams = 0;
function streamOpened() {
  openStreams++;
  if (!pingTimer) pingTimer = setInterval(() => { try { navigator.serviceWorker.controller?.postMessage({ type: 'bt-ping' }); } catch { /* ignore */ } }, 8000);
}
function streamClosed() {
  openStreams = Math.max(0, openStreams - 1);
  if (!openStreams && pingTimer) { clearInterval(pingTimer); pingTimer = null; }
}

/** The service worker asks this page for bytes (a range of one file, or a whole .zip) and pulls them one chunk at a time. */
function installBridge() {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.addEventListener('message', (ev) => {
    const m = ev.data;
    if (!m || (m.type !== 'bt-read' && m.type !== 'bt-zip') || !ev.ports?.[0]) return;
    serveBridge(m, ev.ports[0]).catch((err) => { try { ev.ports[0].postMessage({ error: String(err?.message || err) }); ev.ports[0].close(); } catch { /* gone */ } });
  });
}

async function serveBridge(m, port) {
  const entry = entries.get(m.hash);
  if (!entry?.t?.files?.length) { port.postMessage({ ok: false, error: 'not-open' }); return; }       // another tab may have it
  let reader;
  if (m.type === 'bt-read') {
    const f = entry.t.files[m.file];
    if (!f) { port.postMessage({ ok: false, error: 'no-file' }); return; }
    markPlaying(entry, m.file);
    if (entry.t.paused) entry.t.resume();
    reader = f.stream({ start: m.start, end: m.end }).getReader();
  } else {
    const { downloadZip } = await import('../vendor/client-zip.js');
    const idx = (m.files?.length ? m.files : entry.t.files.map((_, i) => i).filter((i) => !SUB_EXT.test(entry.t.files[i].name) || entry.t.files.length < 50))
      .filter((i) => entry.t.files[i]);
    idx.forEach((i) => markPlaying(entry, i));
    async function* items() {
      for (const i of idx) {
        const f = entry.t.files[i];
        yield { name: f.path, input: f.stream(), size: f.length, lastModified: new Date() };
      }
    }
    reader = downloadZip(items()).body.getReader();
  }
  streamOpened();
  let left = null;
  let closed = false;
  const finish = () => { if (closed) return; closed = true; streamClosed(); try { port.close(); } catch { /* gone */ } };
  port.onmessage = async (ev) => {
    if (closed) return;
    if (ev.data === 'cancel') { try { await reader.cancel(); } catch { /* done */ } finish(); return; }
    if (ev.data !== 'next') return;
    try {
      if (!left || !left.length) {
        const { value, done } = await reader.read();
        if (done) { port.postMessage({ done: true }); finish(); return; }
        left = value;
      }
      const part = left.subarray(0, CHUNK);
      left = left.length > CHUNK ? left.subarray(CHUNK) : null;
      const copy = part.slice();
      port.postMessage({ chunk: copy.buffer }, [copy.buffer]);
    } catch (err) {
      port.postMessage({ error: String(err?.message || err) });
      finish();
    }
  };
  port.postMessage({ ok: true });
}

// ------------------------------------------------------------ housekeeping --
export async function storageInfo() {
  const out = { usage: 0, quota: 0, persisted: false, folder: folderName(), cap: capabilities() };
  try { const est = await navigator.storage.estimate(); out.usage = est.usage || 0; out.quota = est.quota || 0; } catch { /* unsupported */ }
  try { out.persisted = !!(await navigator.storage.persisted()); } catch { /* unsupported */ }
  return out;
}
/** Ask the browser not to evict the pieces under storage pressure. */
export async function persistStorage() { try { return !!(await navigator.storage.persist()); } catch { return false; } }

/** Torrents that were only watched are cleaned up when they have not been used for a few days, or when storage runs low. */
export async function cleanup() {
  const now = Date.now();
  let pressure = false;
  try { const est = await navigator.storage.estimate(); pressure = est.quota > 0 && est.usage / est.quota > 0.8; } catch { /* unsupported */ }
  const old = Object.values(registry).filter((r) => !r.keep && !entries.get(r.hash)?.t).sort((a, b) => (a.used || a.addedAt) - (b.used || b.addedAt));
  for (const r of old) {
    if (now - (r.used || r.addedAt || 0) > KEEP_UNPINNED_MS || (pressure && r === old[0])) await remove(r.hash, { deleteData: true });
  }
}

/** On startup: carry on with downloads the person asked to keep (only loads the torrent library when there is something to do). */
export async function resumeKept() {
  const pending = Object.values(registry).filter((r) => r.keep && !r.paused && !r.complete);
  cleanup().catch(() => {});
  if (!pending.length || !capabilities().webrtc) return 0;
  let n = 0;
  for (const r of pending.slice(0, 4)) { try { await load(r.hash); n++; } catch { /* folder permission / offline: the list explains it */ } }
  return n;
}

export const hasLocal = (hash) => !!rec(hash);
export const isLoaded = (hash) => !!entries.get(hash)?.t;
