// Torrent API for the rest of the app. Two halves:
//   * the SERVER only does what a browser cannot: search the public index sites and fetch a .torrent file for us
//     (/api/torrent/search, /resolve, /metafile). It stores nothing and downloads nothing.
//   * everything else (adding, progress, peers, files, playing, saving) runs ON THIS DEVICE in btclient.js.
// No UI and no player imports, so any module can use it.
import { api, backend, ensureBackend, ApiFail } from './api.js';
import { store } from './util.js';
import * as bt from './btclient.js';
import * as eng from './tengine.js';

const keyParam = () => { const k = store.get('ytp.torrentKey', ''); return k ? { key: k } : {}; };
export const setKey = (k) => store.set('ytp.torrentKey', String(k || '').trim());
export const hasKey = () => !!store.get('ytp.torrentKey', '');
export const capabilities = () => ({ ...bt.capabilities(), server: engineOn(), serverFfmpeg: engineFfmpeg(), via: via() });

let statusCache = null;
/** What the server offers (search sources, trackers) plus what this browser can do. */
export async function status(force = false) {
  if (!statusCache || force) {
    statusCache = await api('/api/torrent/status', {}, { timeout: 15000 });
    bt.configure({ trackers: statusCache.trackers, stun: statusCache.stun });
  }
  return { ...statusCache, device: bt.capabilities() };
}

export const search = (q, { sources = '', all = false, signal } = {}) =>
  api('/api/torrent/search', { q, sources, all: all ? 1 : '', ...keyParam() }, { timeout: 40000, signal });

export const resolve = (source, ref) => api('/api/torrent/resolve', { source, ref, ...keyParam() }, { timeout: 25000 });

/** A .torrent behind a URL: the server only relays the few KB (sites do not allow browsers to read them), then it is forgotten. */
export async function metafile(url) {
  if (!(await ensureBackend())) throw new ApiFail('offline', 'The server could not be reached.');
  const qs = new URLSearchParams({ url, ...keyParam() });
  const res = await fetch(`${backend.base}/api/torrent/metafile?${qs}`, { cache: 'no-store' });
  if (!res.ok) {
    let data = null;
    try { data = await res.json(); } catch { /* not json */ }
    throw new ApiFail(data?.code || `http_${res.status}`, data?.error || `Could not fetch that .torrent file (${res.status}).`, { status: res.status });
  }
  return new Uint8Array(await res.arrayBuffer());
}

const wrap = async (fn) => {
  try { return await fn(); } catch (err) { throw err instanceof bt.BtError ? new ApiFail(err.code, err.message) : err; }
};

// ------------------------------------------------------------- where does a torrent live? --
// Two engines can hold a torrent: the SERVER's (libtorrent, reaches the normal BitTorrent swarm; only when the server has it)
// and THIS BROWSER's (WebTorrent, WebRTC peers and web seeds only). The setting "ytp.torrentVia" picks the order:
//   auto (default): server first, then the browser   |   server: server only   |   browser: browser first, server as the last resort
export const via = () => store.get('ytp.torrentVia', 'auto');
export const setVia = (v) => store.set('ytp.torrentVia', ['auto', 'server', 'browser'].includes(v) ? v : 'auto');
const where = new Map();             // hash -> 'server' | 'browser'
const plans = new Map();             // hash -> { order, src, tried }
const engineOn = () => !!statusCache?.engine?.available;
const engineFfmpeg = () => !!statusCache?.engine?.ffmpeg;

function orderFor() {
  const cap = bt.capabilities();
  const browserOk = cap.webrtc && cap.secure;
  const server = engineOn();
  const v = via();
  if (v === 'server' && server) return ['server'];
  if (v === 'browser') return browserOk ? (server ? ['browser', 'server'] : ['browser']) : (server ? ['server'] : ['browser']);
  return server ? (browserOk ? ['server', 'browser'] : ['server']) : ['browser'];
}
const homeOf = (id) => where.get(id) || (bt.hasLocal(id) ? 'browser' : (engineOn() ? 'server' : 'browser'));
const brief = (id, w) => {
  if (w === 'browser') { const s = bt.snapshot(id); return { id, name: s?.name || '', state: s?.state || 'metadata', has_metadata: !!s?.has_metadata, where: w }; }
  return { id, name: '', state: 'metadata', has_metadata: false, where: w };
};

async function addTo(w, src, keep) {
  if (w === 'server') return eng.add({ magnet: src.magnet, url: src.url, data: src.data, keep });
  if (src.url && !src.magnet && !src.data) return bt.add({ data: await metafile(src.url), keep });
  return bt.add({ magnet: src.magnet, data: src.data, keep });
}
const dropFrom = (w, id) => (w === 'server' ? eng.remove(id) : bt.remove(id, { deleteData: true })).catch?.(() => null);

/** Open a torrent from a magnet link, a .torrent URL or raw .torrent bytes, on the first engine that accepts it. */
export const add = async ({ magnet, url, data, keep = false }) => {
  await status().catch(() => {});          // learn the server's trackers / STUN / engine first (a direct link may be the very first thing opened)
  const src = { magnet, url, data };
  const order = orderFor();
  let lastErr = null;
  for (let i = 0; i < order.length; i++) {
    try {
      const id = await addTo(order[i], src, keep);
      where.set(id, order[i]);
      plans.set(id, { order, src, keep, idx: i });
      return brief(id, order[i]);
    } catch (err) { lastErr = err instanceof bt.BtError ? new ApiFail(err.code, err.message) : err; }
  }
  throw lastErr || new ApiFail('no_engine', 'No torrent engine is available.');
};
export const addFile = (file, keep = false) => file.arrayBuffer().then((buf) => add({ data: new Uint8Array(buf), keep }));
export const want = (id, file, keep = false) => wrap(() => (homeOf(id) === 'server' ? eng.want(id, file, keep) : bt.want(id, [file], { keep })));
export const wantAll = (id, files = [], keep = true) => wrap(() => (homeOf(id) === 'server' ? eng.wantAll(id, files, keep) : bt.want(id, files, { keep })));
export const pause = (id, paused = true) => wrap(async () => (homeOf(id) === 'server' ? eng.pause() : bt.pause(id, paused)));
export const remove = (id, opts) => wrap(async () => { const w = homeOf(id); where.delete(id); plans.delete(id); return w === 'server' ? eng.remove(id) : bt.remove(id, opts); });
export const info = async (id) => {
  if (homeOf(id) === 'server') {
    try { return { ...(await eng.info(id)), where: 'server' }; } catch (err) { if (err.status !== 404 && err.code !== 'no_torrent') throw err; }
  }
  const s = bt.snapshot(id);
  if (!s) throw new ApiFail('no_torrent', 'This torrent is not on this device.', { status: 404 });
  return { ...s, where: 'browser' };
};
export const list = async () => {
  const items = bt.list().map((s) => ({ ...s, where: 'browser' }));
  if (engineOn()) { try { items.push(...(await eng.list()).map((s) => ({ ...s, where: 'server' }))); } catch { /* the browser's own list is still shown */ } }
  return { items };
};
export const subtitleUrl = (id, file) => wrap(() => (homeOf(id) === 'server' ? eng.subtitleBlobUrl(id, file) : bt.subtitleBlobUrl(id, file)));
export const streamUrl = (id, file) => wrap(() => (homeOf(id) === 'server' ? eng.streamUrl(id, file, { ffmpeg: engineFfmpeg() }) : bt.streamUrl(id, file)));
export const downloadUrl = (id, file) => wrap(() => (homeOf(id) === 'server' ? eng.downloadUrl(id, file) : bt.downloadUrl(id, file)));
export const zipUrl = (id, files = [], name = 'torrent') => wrap(() => {
  if (homeOf(id) === 'server') throw new ApiFail('unsupported', 'A .zip of a torrent held by the server is not available: save the files one by one instead.');
  return bt.zipUrl(id, files, name);
});
/** The bytes of one file, from `from` (waits for the pieces that are still coming). */
export const fileStream = (id, file, { from = 0 } = {}) => wrap(() => (homeOf(id) === 'server' ? eng.openRead(id, file, { from }) : bt.openRead(id, file, { from })));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function readyOn(w, id, { budget, onProgress, signal }) {
  if (w === 'browser') return bt.whenReady(id, { timeout: budget, onProgress, signal });
  const started = Date.now();
  for (;;) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const inf = await eng.info(id);
    onProgress?.({ ...inf, no_peers: !inf.has_metadata && !inf.peers && Date.now() - started > 15000 });
    if (inf.state === 'error' || inf.state === 'too_big') throw new ApiFail(inf.state === 'too_big' ? 'too_big' : 'torrent_error', inf.error || 'The server could not open this torrent.');
    if (inf.has_metadata && inf.files.length) return inf;
    if (Date.now() - started > budget) throw new ApiFail('no_peers', 'The server found no peers for this torrent yet.');
    await sleep(inf.has_metadata ? 100 : 250);
  }
}

/** Wait until a torrent's file list is known. A magnet link has to find peers first; if the engine holding it cannot
 *  find any in its share of the time, the next engine in the order takes over (server -> browser, or browser -> server). */
export const whenReady = async (id, { timeout = 90000, onProgress, signal } = {}) => {
  const plan = plans.get(id);
  if (!plan || plan.order.length < 2) return wrap(() => readyOn(homeOf(id), id, { budget: timeout, onProgress, signal }));
  const started = Date.now();
  let lastErr = null;
  for (let i = plan.idx; i < plan.order.length; i++) {
    const w = plan.order[i];
    const last = i === plan.order.length - 1;
    const left = Math.max(5000, timeout - (Date.now() - started));
    try {
      if (i !== plan.idx) {                                    // hand over to the next engine
        const prev = plan.order[plan.idx];
        await addTo(w, plan.src, plan.keep);
        where.set(id, w); plan.idx = i;
        dropFrom(prev, id);
      }
      const res = await wrap(() => readyOn(w, id, { budget: last ? left : Math.min(left * 0.3, 25000), onProgress, signal }));
      return res;
    } catch (err) {
      if (err?.name === 'AbortError') throw err;
      lastErr = err;
      if (last) break;
    }
  }
  throw lastErr || new ApiFail('no_peers', 'No peers answered.');
};

export function itemFor(inf, file, extra = {}) {
  const f = inf.files.find((x) => x.index === file);
  if (!f) return null;
  return {
    kind: 'torrent', id: `bt${inf.id}_${file}`, title: f.name.replace(/\.[^.]+$/, '').replace(/[._]/g, ' ') || f.name,
    channel: inf.name || 'Torrent', duration: null, thumbnail: '',
    torrent: { hash: inf.id, file, magnet: inf.magnet || extra.magnet || `magnet:?xt=urn:btih:${inf.id}`, name: inf.name || '', size: f.size },
    ...extra.item,
  };
}

export const fmtBytes = (n) => {
  n = Number(n) || 0;
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return `${n >= 100 || i === 0 ? n.toFixed(0) : n.toFixed(1)} ${u[i]}`;
};
export const fmtRate = (n) => `${fmtBytes(n)}/s`;
export const fmtEta = (sec) => {
  if (!isFinite(sec) || sec <= 0) return '';
  if (sec < 60) return `${Math.ceil(sec)} s`;
  if (sec < 3600) return `${Math.floor(sec / 60)} min ${Math.floor(sec % 60)} s`;
  return `${Math.floor(sec / 3600)} h ${Math.floor((sec % 3600) / 60)} min`;
};
