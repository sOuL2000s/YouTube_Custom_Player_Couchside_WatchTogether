// "Download": save any song, video, playlist or the whole queue to the person's own device (mp3 / m4a / mp4, or a .zip of
// many). The server fetches and converts it (see backend/media_dl.py); this file asks for it, shows progress in a small
// tray, and hands the finished file to the browser's normal download. Torrents have their own "Save to device" (devdl.js).
import { h, icon, store, fmtDuration } from './util.js';
import { api, backend, ensureBackend, ApiFail } from './api.js';
import { toast } from './toast.js';
import { showMenu } from './ui.js';
import { isTorrent } from './state.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';

const YT_ID = /^[A-Za-z0-9_-]{11}$/;
const KEY = 'ytp.dlJobs';
const keyOf = () => store.get('ytp.torrentKey', '');
let jobs = store.get(KEY, []).filter((j) => j && j.id).slice(0, 12);     // newest first
let tray = null, timer = null, open = false;

const persist = () => store.set(KEY, jobs.slice(0, 12).map(({ id, title, fmt, state, error, filename, size, total, at, spec }) => ({ id, title, fmt, state, error, filename, size, total, at, spec: spec && spec.items && spec.items.length <= 200 ? spec : undefined })));

/** Can this thing be fetched by the server? (YouTube / YouTube Music videos and songs; torrents use "Save to device".) */
export const downloadable = (item) => !!item && item.kind !== 'spotify' && item.kind !== 'torrent' && item.kind !== 'channel' && item.kind !== 'artist' && YT_ID.test(String(item.id || '')) && item.live_status !== 'is_live';
export const isPlaylistLike = (item) => item && (item.kind === 'playlist' || item.kind === 'album' || item.kind === 'mplaylist');

// ------------------------------------------------------------------ server --
async function post(path, body) {
  if (!(await ensureBackend())) throw new ApiFail('offline', 'The server could not be reached.');
  const key = keyOf();
  const res = await fetch(`${backend.base}${path}`, { method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'text/plain;charset=UTF-8', ...(key ? { 'X-Torrent-Key': key } : {}) }, body: JSON.stringify({ ...body, ...(key ? { key } : {}) }) });
  let data = null;
  try { data = await res.json(); } catch { /* proxy page */ }
  if (!res.ok) throw new ApiFail(data?.code || `http_${res.status}`, data?.error || `Request failed (${res.status}).`, { status: res.status });
  return data;
}
export const fileUrl = (id) => `${backend.base || ''}/api/dl/file?job=${encodeURIComponent(id)}${keyOf() ? `&key=${encodeURIComponent(keyOf())}` : ''}`;

function saveToDevice(job) {
  const a = h('a', { href: fileUrl(job.id), download: job.filename || '' });
  a.style.display = 'none';
  document.body.append(a);
  a.click();
  setTimeout(() => a.remove(), 2000);
}

// ------------------------------------------------------------------ starting --
/**
 * spec: {items:[{id,title}], fmt:'mp3'|'m4a'|'mp4', quality?:'360'|'720'|'1080', title}. One item -> one file; several -> one .zip.
 */
export async function startDownload(spec) {
  const items = (spec.items || []).filter((i) => YT_ID.test(String(i.id || ''))).map((i) => ({ id: i.id, title: String(i.title || '').slice(0, 70) }));
  if (!items.length) { toast('Nothing here can be downloaded (only YouTube videos and songs).', { timeout: 3500 }); return null; }
  const many = items.length > 1;
  const label = spec.title || items[0].title || 'Download';
  const fmt = spec.fmt || 'mp3';
  const kind = fmt === 'mp4' ? 'video' : 'audio';
  try {
    const body = many ? { items, kind, fmt, quality: spec.quality || '', title: label, zip: true } : { id: items[0].id, kind, fmt, quality: spec.quality || '', title: spec.fileTitle || items[0].title || '' };
    const r = await post('/api/dl/start', body);
    let job = jobs.find((j) => j.id === r.job);
    if (!job) {
      job = { id: r.job, title: label, fmt: many ? `${fmt} zip` : fmt, state: 'queued', pct: 0, total: items.length, done: 0, at: Date.now(), spec: { ...spec, items }, saved: false };
      jobs.unshift(job);
    } else { job.saved = false; job.state = job.state === 'error' ? 'queued' : job.state; }
    persist();
    setOpen(true);
    poll(true);
    return job;
  } catch (err) {
    toast(err.message || 'Could not start the download.', { timeout: 5000 });
    return null;
  }
}

function poll(now = false) {
  clearTimeout(timer);
  const live = jobs.filter((j) => ['queued', 'working', 'processing'].includes(j.state));
  paint();
  if (!live.length) return;
  timer = setTimeout(async () => {
    await Promise.all(live.map(async (j) => {
      try {
        const s = await api('/api/dl/status', { job: j.id, ...(keyOf() ? { key: keyOf() } : {}) }, { timeout: 15000 });
        Object.assign(j, { state: s.state, pct: s.pct, speed: s.speed, eta: s.eta, done: s.done, total: s.total, skipped: s.skipped, error: s.error, filename: s.filename, size: s.size });
        if (s.state === 'done' && !j.saved) {
          j.saved = true;
          saveToDevice(j);
          toast(`Saved: ${j.filename || j.title}${s.skipped?.length ? ` (${s.skipped.length} skipped)` : ''}`, { timeout: 6000, action: { label: 'Save again', onClick: () => saveToDevice(j) } });
        } else if (s.state === 'error') open = true;               // the tray shows what went wrong and offers "Try again"
      } catch (err) {
        if (err.code === 'no_job') { j.state = 'error'; j.error = 'Expired on the server. Start it again.'; }
        else if (err.status === 401) { j.state = 'error'; j.error = 'This server needs an access key (Torrents → Transfers).'; }
        /* a network blip: try again next round */
      }
    }));
    persist();
    poll();
  }, now ? 300 : 1000);
}

const cancel = async (j) => { try { await post('/api/dl/cancel', { job: j.id }); } catch { /* gone */ } j.state = 'error'; j.error = 'Cancelled.'; persist(); poll(); };
const retry = (j) => { jobs = jobs.filter((x) => x !== j); persist(); startDownload(j.spec || { items: [] }); };
const dismiss = (j) => { jobs = jobs.filter((x) => x !== j); persist(); paint(); };

// ------------------------------------------------------------------ menus --
const VIDEO_Q = [['1080', 'Video · MP4 · up to 1080p'], ['720', 'Video · MP4 · 720p'], ['480', 'Video · MP4 · 480p'], ['360', 'Video · MP4 · 360p (smallest)']];
let lastAnchor = null;
export const rememberAnchor = (el) => { lastAnchor = el; };

function entriesFor(item) {
  const one = (fmt, quality) => () => startDownload({ items: [item], fmt, quality });
  const audio = [
    { icon: 'music', label: 'Audio · MP3', onClick: one('mp3') },
    { icon: 'music', label: 'Audio · M4A (original quality)', onClick: one('m4a') },
  ];
  const video = VIDEO_Q.map(([q, label]) => ({ icon: 'video', label, onClick: one('mp4', q) }));
  return [{ header: true, label: 'Download to your device', sub: item.title }, ...(item.music ? [...audio, '-', ...video.slice(0, 2)] : [...video, '-', ...audio])];
}

/** One song / video: pick a format. */
export function openDownloadMenu(item, anchor = lastAnchor) {
  if (isTorrent(item)) { const hash = item.torrent?.hash; if (hash) navigate(href(routes.torrents('t', hash))); return; }
  if (!downloadable(item)) { toast('Only YouTube videos and songs can be downloaded here.', { timeout: 3000 }); return; }
  showMenu(anchor || document.body, entriesFor(item));
}

/** Many items (queue, a loaded playlist or album): one .zip. */
export function openDownloadManyMenu({ title, items, anchor = lastAnchor, music = false }) {
  const list = (items || []).filter(downloadable);
  if (!list.length) { toast('Nothing in this list can be downloaded.', { timeout: 3000 }); return; }
  const go = (fmt, quality) => () => startDownload({ items: list, fmt, quality, title });
  showMenu(anchor || document.body, [
    { header: true, label: `Download ${list.length} ${list.length === 1 ? 'item' : 'items'} as a .zip`, sub: title },
    { icon: 'music', label: 'All as MP3', onClick: go('mp3') },
    { icon: 'music', label: 'All as M4A (original quality)', onClick: go('m4a') },
    ...(music ? [] : ['-', { icon: 'video', label: 'All as MP4 · 720p', onClick: go('mp4', '720') }, { icon: 'video', label: 'All as MP4 · 360p (smallest)', onClick: go('mp4', '360') }]),
  ]);
}

/** A playlist / album card that has not been opened: fetch its songs, then offer the same menu. */
export async function openPlaylistDownload(item, anchor = lastAnchor) {
  toast('Loading the list…', { timeout: 1800 });
  try {
    let items = [];
    const isMusic = item.kind === 'album' || item.kind === 'mplaylist' || item.music;
    if (isMusic) {
      const data = await api(item.kind === 'album' ? '/api/music/album' : '/api/music/playlist', { id: item.id, limit: 500 }, { timeout: 60000 });
      items = (data.items || []).map((i) => ({ id: i.id || i.videoId, title: i.title, music: true, kind: 'video' })).filter(downloadable);
    } else {
      let start = 1;
      for (let page = 0; page < 60; page++) {                              // every page of the playlist, however long it is
        const data = await api('/api/playlist', { list: item.id, start, limit: 100 }, { timeout: 60000 });
        items = items.concat((data.items || []).map((i) => ({ id: i.id, title: i.title, kind: 'video', live_status: i.live_status })).filter(downloadable));
        if (page === 1) toast(`Loading the list… ${items.length} so far`, { timeout: 1500 });
        if (!data.has_more || !data.next_start) break;
        start = data.next_start;
      }
    }
    openDownloadManyMenu({ title: item.title || 'Playlist', items, anchor, music: isMusic });
  } catch (err) { toast(err.message || 'Could not load that list.', { timeout: 4000 }); }
}

/** A small download button for rows, cards and the player bar. */
export function downloadButton(item, cls = '') {
  const b = h('button', { class: `icon-btn dl-btn ${cls}`.trim(), type: 'button', 'aria-label': 'Download', title: 'Download to your device' }, icon('download', 20));
  b.addEventListener('click', (e) => {
    e.preventDefault(); e.stopPropagation();
    if (isPlaylistLike(item)) openPlaylistDownload(item, b); else openDownloadMenu(item, b);
  });
  return b;
}
export const canShowButton = (item) => !!item && (isTorrent(item) ? !!item.torrent?.hash : isPlaylistLike(item) ? item.kind !== 'playlist' || /^[A-Za-z0-9_-]{10,}$/.test(item.id) : downloadable(item));

// -------------------------------------------------------------------- tray --
const fmtSpeed = (b) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB/s` : b > 1e3 ? `${Math.round(b / 1e3)} KB/s` : '');
function statusText(j) {
  if (j.state === 'queued') return 'Waiting…';
  if (j.state === 'working') return [j.total > 1 ? `${Math.min(j.done + 1, j.total)} of ${j.total}` : '', `${Math.round((j.pct || 0) * 100)}%`, fmtSpeed(j.speed), j.eta ? `${fmtDuration(j.eta)} left` : ''].filter(Boolean).join(' · ');
  if (j.state === 'processing') return j.total > 1 ? 'Packing the files…' : 'Converting…';
  if (j.state === 'done') return `Ready${j.size ? ` · ${(j.size / 1e6).toFixed(1)} MB` : ''}${j.skipped?.length ? ` · ${j.skipped.length} skipped` : ''}`;
  return j.error || 'Failed';
}

function paint() {
  if (!tray) {
    tray = h('div', { id: 'dlTray', class: 'dl-tray', hidden: true });
    document.body.append(tray);
  }
  tray.hidden = !jobs.length;
  if (!jobs.length) return;
  const active = jobs.filter((j) => ['queued', 'working', 'processing'].includes(j.state)).length;
  const pill = h('button', { class: 'dl-pill', type: 'button', 'aria-expanded': String(open), onClick: () => setOpen(!open) },
    icon('download', 18), h('span', null, active ? `${active} downloading` : 'Downloads'), icon(open ? 'chevronDown' : 'chevronUp', 16));
  const panel = h('div', { class: 'dl-panel', hidden: !open },
    jobs.map((j) => h('div', { class: `dl-job ${j.state}` },
      h('div', { class: 'dl-top' }, h('strong', { class: 'dl-name', title: j.title }, j.title || 'Download'), h('span', { class: 'dl-fmt' }, String(j.fmt || '').toUpperCase())),
      ['queued', 'working', 'processing'].includes(j.state) && h('div', { class: 'dl-bar' }, h('i', { style: `width:${Math.max(3, Math.round((j.pct || 0) * 100))}%` })),
      h('div', { class: 'dl-sub' }, h('span', { class: j.state === 'error' ? 'dl-err' : 'muted' }, statusText(j)),
        h('span', { class: 'dl-acts' },
          j.state === 'done' && h('button', { class: 'link-btn', onClick: () => saveToDevice(j) }, 'Save again'),
          j.state === 'error' && j.spec && h('button', { class: 'link-btn', onClick: () => retry(j) }, 'Try again'),
          ['queued', 'working', 'processing'].includes(j.state) ? h('button', { class: 'link-btn', onClick: () => cancel(j) }, 'Cancel') : h('button', { class: 'link-btn', 'aria-label': 'Dismiss', onClick: () => dismiss(j) }, 'Clear'))))),
    jobs.length > 1 && h('button', { class: 'link-btn dl-clear', onClick: () => { jobs = jobs.filter((j) => ['queued', 'working', 'processing'].includes(j.state)); persist(); paint(); } }, 'Clear finished'));
  tray.replaceChildren(panel, pill);
}
function setOpen(v) { open = v; paint(); }

export function initDownloads() {
  jobs.forEach((j) => { if (['queued', 'working', 'processing'].includes(j.state)) j.saved = false; else j.saved = true; });
  paint();
  poll();
}
