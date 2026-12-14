// Client for the torrent endpoints (search, open, stream URLs). No UI and no player imports, so any module can use it.
import { api, backend, ensureBackend, ApiFail } from './api.js';
import { store } from './util.js';

const keyParam = () => { const k = store.get('ytp.torrentKey', ''); return k ? { key: k } : {}; };
export const setKey = (k) => store.set('ytp.torrentKey', String(k || '').trim());
export const hasKey = () => !!store.get('ytp.torrentKey', '');

let statusCache = null;
export async function status(force = false) {
  if (statusCache && !force) return statusCache;
  statusCache = await api('/api/torrent/status', {}, { timeout: 15000 });
  return statusCache;
}

export const search = (q, { sources = '', all = false, signal } = {}) =>
  api('/api/torrent/search', { q, sources, all: all ? 1 : '', ...keyParam() }, { timeout: 40000, signal });

export const resolve = (source, ref) => api('/api/torrent/resolve', { source, ref, ...keyParam() }, { timeout: 25000 });

async function post(path, body, opts = {}) {
  if (!(await ensureBackend())) throw new ApiFail('offline', 'The server could not be reached.');
  const key = store.get('ytp.torrentKey', '');
  const res = await fetch(`${backend.base}${path}${opts.query || ''}`, {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': opts.raw ? 'application/x-bittorrent' : 'text/plain;charset=UTF-8', ...(key ? { 'X-Torrent-Key': key } : {}) },
    body: opts.raw ? body : JSON.stringify({ ...body, ...(key ? { key } : {}) }),
  });
  let data = null;
  try { data = await res.json(); } catch { /* proxy page */ }
  if (!res.ok) throw new ApiFail(data?.code || `http_${res.status}`, data?.error || `Request failed (${res.status}).`, { status: res.status });
  return data;
}

export const add = ({ magnet, url, keep = false }) => post('/api/torrent/add', { magnet, url, keep });
export const addFile = (file, keep = false) => file.arrayBuffer().then((buf) => post('/api/torrent/upload', buf, { raw: true, query: keep ? '?keep=1' : '' }));
export const want = (id, file, keep = false) => post('/api/torrent/want', { id, file, keep });
export const wantAll = (id, files = [], keep = true) => post('/api/torrent/wantall', { id, files, keep });
export const pause = (id, paused = true) => post('/api/torrent/pause', { id, paused });
export const remove = (id) => post('/api/torrent/remove', { id });
export const info = (id) => api('/api/torrent/info', { id, ...keyParam() }, { timeout: 15000, retry: false });
export const list = () => api('/api/torrent/list', { ...keyParam() }, { timeout: 15000, retry: false });

const url = (path, params) => {
  const qs = new URLSearchParams({ ...params, ...keyParam() });
  return `${backend.base}${path}?${qs}`;
};
export const streamUrl = (id, file) => url('/api/torrent/stream', { id, file });
export const downloadUrl = (id, file) => url('/api/torrent/download', { id, file });
export const zipUrl = (id, files = []) => url('/api/torrent/zip', { id, ...(files.length ? { files: files.join(',') } : {}) });
/** A fetch of the file's bytes from a given offset (the server honours Range), used by the in-page download manager. */
export const fetchFile = (id, file, { from = 0, signal } = {}) =>
  fetch(url('/api/torrent/download', { id, file }), { headers: from > 0 ? { Range: `bytes=${from}-` } : {}, signal, cache: 'no-store' });
export const subtitleUrl = (id, file) => url('/api/torrent/subtitle', { id, file });
export const compatUrl = (id, file, t = 0, mode = 'remux') => url('/api/torrent/compat', { id, file, t: Math.floor(t), mode });

/** Wait until a torrent's file list is known (magnet links have to find peers first). */
export async function whenReady(id, { timeout = 150000, onProgress, signal } = {}) {
  const started = Date.now();
  for (;;) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    let inf = null;
    try { inf = await info(id); } catch (err) { if (err.code === 'no_torrent') throw err; }
    if (inf) {
      onProgress?.(inf);
      if (inf.has_metadata) return inf;
      if (inf.state === 'error') throw new ApiFail('torrent_error', inf.error || 'The torrent reported an error.');
    }
    if (Date.now() - started > timeout) throw new ApiFail('no_peers', 'No peers answered. The torrent may have no seeders right now.');
    await new Promise((r) => setTimeout(r, 1000));
  }
}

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
