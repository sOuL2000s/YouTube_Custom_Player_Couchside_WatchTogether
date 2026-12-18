// "Save to my device": exports a torrent's files from this device's own copy to a place you choose, like a desktop
// client's "save as". The torrent itself is downloaded by this browser (btclient.js); nothing comes from a server.
//
//   * Chrome / Edge / Opera on a computer: you pick where to save (a file, or a whole folder), the bytes are streamed
//     straight to that place with live progress, speed and time left, pause / resume and automatic retry.
//   * Every other browser (phones, Firefox, Safari): the browser's own download manager takes over, fed by the
//     service worker from the pieces on this device. A whole folder is delivered as one streamed .zip.
//   * If you chose a folder for torrents (Transfers -> Storage), the files are already written there as they arrive:
//     "Save" then just makes sure they are downloaded completely.
//
// Finished and started downloads are remembered (History tab on the Transfers page).
import { store, uid } from './util.js';
import { emit } from './state.js';
import * as T from './tapi.js';
import * as BT from './btclient.js';

export const supportsPicker = () => typeof window.showSaveFilePicker === 'function' && window.isSecureContext;
export const supportsFolderPicker = () => typeof window.showDirectoryPicker === 'function' && window.isSecureContext;

const jobs = new Map();                       // id -> job (this page only)
const KEY = 'ytp.devDownloads';
export const listJobs = () => [...jobs.values()];
export const activeCount = () => listJobs().filter((j) => ['queued', 'starting', 'downloading', 'retrying', 'paused'].includes(j.state)).length;
export const deviceHistory = () => store.get(KEY, []);

function remember(job, state) {
  const rec = { id: job.id, name: job.name, size: job.size, hash: job.hash, file: job.file, at: Date.now(), state, via: job.via };
  const list = [rec, ...deviceHistory().filter((x) => x.id !== job.id)].slice(0, 100);
  store.set(KEY, list);
}
export function clearDeviceHistory() { store.set(KEY, []); emit('devdl'); }

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const changed = () => emit('devdl');

/** The browser's own download (phones, Firefox, Safari...). */
function anchorDownload(href, name) {
  const a = document.createElement('a');
  a.href = href;
  a.download = name || '';
  a.rel = 'noopener';
  a.style.display = 'none';
  document.body.append(a);
  a.click();
  setTimeout(() => a.remove(), 2000);
}

function makeJob({ hash, file, name, size, magnet, via }) {
  return { id: uid(), hash, file, name, size: size || 0, magnet: magnet || `magnet:?xt=urn:btih:${hash}`, via, state: 'queued', done: 0, speed: 0, error: '', started: Date.now(), ctl: null, handle: null, gate: null, canceled: false };
}

// ----------------------------------------------------------------- one file --
/** True when the torrent already writes straight into the folder the person chose: there is nothing to export. */
const inChosenFolder = (hash) => !!BT.snapshot(hash)?.folder;

/** Save one torrent file. Must be called from a click (the browser asks where to save). */
export async function saveFile({ hash, file, name, size, magnet }) {
  T.want(hash, file, true).catch(() => {});                   // fetch all of it, at full speed, and keep it (not awaited: the save dialog needs the click)
  if (inChosenFolder(hash)) {
    const job = makeJob({ hash, file, name, size, magnet, via: 'folder' });
    job.state = 'done'; job.done = job.size;
    remember(job, 'done');
    changed();
    return null;
  }
  if (!supportsPicker()) {
    anchorDownload(await T.downloadUrl(hash, file), name);
    const job = makeJob({ hash, file, name, size, magnet, via: 'browser' });
    job.state = 'browser';
    remember(job, 'browser');
    changed();
    return job;
  }
  let handle;
  try {
    const ext = (/\.([A-Za-z0-9]{1,8})$/.exec(name) || [])[1];
    handle = await window.showSaveFilePicker({ suggestedName: name, ...(ext ? { types: [{ description: `${ext.toUpperCase()} file`, accept: { 'application/octet-stream': [`.${ext}`] } }] } : {}) });
  } catch (err) {
    if (err?.name === 'AbortError') return null;       // the person closed the dialog
    anchorDownload(await T.downloadUrl(hash, file), name);   // anything odd: let the browser do it
    return null;
  }
  const job = makeJob({ hash, file, name: handle.name || name, size, magnet, via: 'picker' });
  job.handle = handle;
  jobs.set(job.id, job);
  changed();
  run(job);
  return job;
}

/** Save several files. With a folder picker they land in a folder (keeping the torrent's own sub-folders), else as one .zip. */
export async function saveMany({ hash, files, name, magnet }) {
  T.wantAll(hash, files.map((f) => f.index), true).catch(() => {});
  const total = files.reduce((a, f) => a + (f.size || 0), 0);
  if (inChosenFolder(hash)) {
    const job = makeJob({ hash, file: -1, name: name || 'torrent', size: total, magnet, via: 'folder' });
    job.state = 'done'; job.done = total;
    remember(job, 'done');
    changed();
    return [];
  }
  if (!supportsFolderPicker()) {
    anchorDownload(await T.zipUrl(hash, files.length === 0 ? [] : files.map((f) => f.index), name || 'torrent'), `${name || 'torrent'}.zip`);
    const job = makeJob({ hash, file: -1, name: `${name || 'torrent'}.zip`, size: total, magnet, via: 'browser' });
    job.state = 'browser';
    remember(job, 'browser');
    changed();
    return [job];
  }
  let dir;
  try { dir = await window.showDirectoryPicker({ mode: 'readwrite' }); } catch (err) { if (err?.name === 'AbortError') return null; anchorDownload(await T.zipUrl(hash, files.map((f) => f.index), name || 'torrent'), `${name || 'torrent'}.zip`); return null; }
  const made = [];
  for (const f of files) {
    const parts = String(f.path || f.name).split(/[\\/]+/).filter(Boolean);
    const leaf = parts.pop();
    let d = dir;
    try {
      for (const part of parts) d = await d.getDirectoryHandle(part, { create: true });
      const handle = await d.getFileHandle(leaf, { create: true });
      const job = makeJob({ hash, file: f.index, name: f.path || leaf, size: f.size, magnet, via: 'picker' });
      job.handle = handle;
      jobs.set(job.id, job);
      made.push(job);
    } catch (err) {
      const job = makeJob({ hash, file: f.index, name: f.path || leaf, size: f.size, magnet, via: 'picker' });
      job.state = 'error'; job.error = err.message || 'Could not create the file there.';
      jobs.set(job.id, job);
    }
  }
  changed();
  pump();
  return made;
}

// ------------------------------------------------------------------- queue --
const MAX_PARALLEL = 2;
function pump() {
  const running = listJobs().filter((j) => j.running).length;
  let slots = MAX_PARALLEL - running;
  for (const j of listJobs()) {
    if (slots <= 0) break;
    if (j.state === 'queued' && !j.running) { slots--; run(j); }
  }
}

async function run(job) {
  if (job.running) return;
  job.running = true;
  job.state = 'starting';
  changed();
  let writable = null;
  try {
    writable = await job.handle.createWritable();
  } catch (err) {
    fail(job, err.message || 'Could not write to that location.');
    return;
  }
  job.writable = writable;
  let pos = 0;
  job.done = 0;
  let attempt = 0;
  let lastTick = performance.now(), lastBytes = pos;
  try {
    for (;;) {
      if (job.canceled) throw new DOMException('cancel', 'AbortError');
      if (job.state === 'paused') { await new Promise((r) => { job.gate = r; }); job.gate = null; continue; }
      let reader = null;
      job.ctl = { abort: () => { try { reader?.cancel(); } catch { /* already closed */ } } };
      try {
        job.state = 'downloading';
        changed();
        const stream = await T.fileStream(job.hash, job.file, { from: pos });      // this device's own copy; waits for pieces still arriving
        reader = stream.getReader();
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          await writable.write({ type: 'write', position: pos, data: value });
          pos += value.byteLength;
          job.done = pos;
          attempt = 0;
          const now = performance.now();
          if (now - lastTick >= 700) {
            const inst = ((pos - lastBytes) / (now - lastTick)) * 1000;
            job.speed = job.speed ? job.speed * 0.6 + inst * 0.4 : inst;
            lastTick = now; lastBytes = pos;
            changed();
          }
        }
        if (job.canceled) throw new DOMException('cancel', 'AbortError');
        if (job.state === 'paused') continue;                        // we stopped the reader ourselves
        if (!job.size || pos >= job.size) break;                    // complete
        throw new Error('The torrent stopped early.');
      } catch (err) {
        if (job.canceled) throw new DOMException('cancel', 'AbortError');
        if (job.state === 'paused') continue;
        attempt++;
        if (attempt > 40) throw err;
        job.state = 'retrying';
        job.error = err.message || 'Connection lost';
        job.speed = 0;
        changed();
        await sleep(Math.min(20000, 1000 * 1.6 ** Math.min(attempt, 8)));
      }
    }
    await writable.close();
    job.writable = null;
    job.done = job.size || pos;
    job.state = 'done';
    job.speed = 0; job.error = '';
    remember(job, 'done');
    changed();
  } catch (err) {
    try { await writable.abort(); } catch { /* already closed */ }
    job.writable = null;
    if (job.canceled || err?.name === 'AbortError') { job.state = 'canceled'; remember(job, 'canceled'); changed(); }
    else fail(job, err.message || 'The download failed.');
  } finally {
    job.running = false;
    pump();
  }
}

function fail(job, message) {
  job.running = false;
  job.state = 'error';
  job.error = message;
  job.speed = 0;
  remember(job, 'error');
  changed();
}

// ---------------------------------------------------------------- controls --
export function pauseJob(job) {
  if (!['downloading', 'retrying', 'starting'].includes(job.state)) return;
  job.state = 'paused';
  job.speed = 0;
  try { job.ctl?.abort(); } catch { /* ignore */ }
  changed();
}
export function resumeJob(job) {
  if (job.state !== 'paused') return;
  job.state = 'downloading';
  job.gate?.();
  changed();
}
export function cancelJob(job) {
  job.canceled = true;
  try { job.ctl?.abort(); } catch { /* ignore */ }
  job.gate?.();
  if (!job.running) { job.state = 'canceled'; changed(); }
}
export function dismissJob(job) { jobs.delete(job.id); changed(); }
export function retryJob(job) {
  if (job.state !== 'error' && job.state !== 'canceled') return;
  job.canceled = false; job.error = ''; job.state = 'queued'; job.done = 0;
  changed();
  pump();
}

window.addEventListener('beforeunload', (e) => {
  if (listJobs().some((j) => j.running && j.state !== 'paused')) { e.preventDefault(); e.returnValue = ''; }
});
