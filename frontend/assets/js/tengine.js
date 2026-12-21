// The OPTIONAL server-side torrent engine (backend/torrent_server.py), seen from the browser.
// It joins the normal BitTorrent swarm on the server and streams the file back over HTTP, so it reaches peers a browser
// never can. tapi.js tries it first when the server offers it and falls back to the in-browser client (btclient.js).
import { api, apiPost, backend, ApiFail } from './api.js';
import { store } from './util.js';

const keyParam = () => { const k = store.get('ytp.torrentKey', ''); return k ? { key: k } : {}; };
const b64 = (u8) => { let s = ''; for (let i = 0; i < u8.length; i += 0x8000) s += String.fromCharCode(...u8.subarray(i, i + 0x8000)); return btoa(s); };

export async function add({ magnet, url, data, keep = false } = {}) {
  const body = { keep, ...keyParam() };
  if (magnet) body.magnet = magnet; else if (url) body.url = url; else if (data) body.data = b64(data);
  const res = await apiPost('/api/torrent/add', body, { timeout: 30000 });
  return res.id;
}
export const info = (id) => api('/api/torrent/info', { id, ...keyParam() }, { timeout: 15000 });
export const list = async () => (await api('/api/torrent/list', keyParam(), { timeout: 15000 })).items || [];
export const want = (id, file, keep = false) => apiPost('/api/torrent/want', { id, file, keep, ...keyParam() });
export const wantAll = async (id, files, keep = true) => { for (const f of files) await want(id, f, keep); };
export const remove = (id) => apiPost('/api/torrent/remove', { id, ...keyParam() }).catch(() => null);
export const pause = async () => { /* the server engine keeps going until it is removed */ };

const qs = (o) => new URLSearchParams({ ...o, ...keyParam() }).toString();
export const url = (kind, id, file, extra = {}) => `${backend.base}/api/torrent/${kind}?${qs({ id, file, ...extra })}`;

/** A URL a <video> can play. Containers every browser plays go straight through; others (avi, wmv, ...) via the server's ffmpeg when it has one. */
export async function streamUrl(id, file, { ffmpeg = false } = {}) {
  if (ffmpeg) {
    try {
      const inf = await info(id);
      const f = inf.files.find((x) => x.index === file);
      if (f && f.kind !== 'subtitle' && !f.native) return url('compat', id, file, { mode: 'remux' });
    } catch { /* fall through to the plain stream */ }
  }
  return url('stream', id, file);
}
export const downloadUrl = (id, file) => url('download', id, file);

/** WebVTT text of a subtitle file as a blob: URL. */
export async function subtitleBlobUrl(id, file) {
  const res = await fetch(url('subtitle', id, file));
  if (!res.ok) throw new ApiFail('subtitle_failed', 'Could not load that subtitle file.');
  return URL.createObjectURL(await res.blob());
}

/** The bytes of one file from `from`, as a stream (used by "Save to device"). */
export async function openRead(id, file, { from = 0 } = {}) {
  const res = await fetch(url('stream', id, file), { headers: from ? { Range: `bytes=${from}-` } : {} });
  if (!res.ok && res.status !== 206) throw new ApiFail('read_failed', 'The server could not read that file yet.');
  return res.body;
}
