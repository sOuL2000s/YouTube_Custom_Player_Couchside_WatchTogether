// Torrent API for the rest of the app. Two halves:
//   * the SERVER only does what a browser cannot: search the public index sites and fetch a .torrent file for us
//     (/api/torrent/search, /resolve, /metafile). It stores nothing and downloads nothing.
//   * everything else (adding, progress, peers, files, playing, saving) runs ON THIS DEVICE in btclient.js.
// No UI and no player imports, so any module can use it.
import { api, backend, ensureBackend, ApiFail } from './api.js';
import { store } from './util.js';
import * as bt from './btclient.js';

const keyParam = () => { const k = store.get('ytp.torrentKey', ''); return k ? { key: k } : {}; };
export const setKey = (k) => store.set('ytp.torrentKey', String(k || '').trim());
export const hasKey = () => !!store.get('ytp.torrentKey', '');
export const capabilities = bt.capabilities;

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
const brief = (id) => { const s = bt.snapshot(id); return { id, name: s?.name || '', state: s?.state || 'metadata', has_metadata: !!s?.has_metadata }; };

/** Open a torrent on this device from a magnet link, a .torrent URL or raw .torrent bytes. */
export const add = ({ magnet, url, data, keep = false }) => wrap(async () => {
  await status().catch(() => {});          // learn the server's WebRTC trackers / STUN first (a direct link may be the very first thing opened)
  let id;
  if (url && !magnet && !data) id = await bt.add({ data: await metafile(url), keep });
  else id = await bt.add({ magnet, data, keep });
  return brief(id);
});
export const addFile = (file, keep = false) => file.arrayBuffer().then((buf) => add({ data: new Uint8Array(buf), keep }));
export const want = (id, file, keep = false) => wrap(() => bt.want(id, [file], { keep }));
export const wantAll = (id, files = [], keep = true) => wrap(() => bt.want(id, files, { keep }));
export const pause = (id, paused = true) => wrap(async () => bt.pause(id, paused));
export const remove = (id, opts) => wrap(() => bt.remove(id, opts));
export const info = async (id) => {
  const s = bt.snapshot(id);
  if (!s) throw new ApiFail('no_torrent', 'This torrent is not on this device.', { status: 404 });
  return s;
};
export const list = async () => ({ items: bt.list() });
export const subtitleUrl = (id, file) => wrap(() => bt.subtitleBlobUrl(id, file));
export const streamUrl = (id, file) => wrap(() => bt.streamUrl(id, file));
export const downloadUrl = (id, file) => wrap(() => bt.downloadUrl(id, file));
export const zipUrl = (id, files = [], name = 'torrent') => wrap(() => bt.zipUrl(id, files, name));
/** The bytes of one file, from `from`, read from this device's own copy (waits for the pieces that are still coming). */
export const fileStream = (id, file, { from = 0 } = {}) => wrap(() => bt.openRead(id, file, { from }));

/** Wait until a torrent's file list is known (a magnet link has to find peers first). */
export const whenReady = (id, opts) => wrap(() => bt.whenReady(id, opts));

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
