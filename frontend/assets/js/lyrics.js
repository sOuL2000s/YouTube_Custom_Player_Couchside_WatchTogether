// Lyrics client: asks the server for the best match (backend/lyrics.py scores LRCLIB / syncedlyrics candidates) and
// keeps what it learned, so a song that was opened once shows its lyrics instantly (and offline) afterwards.
import { api, ApiFail } from './api.js';
import { store } from './util.js';

const KEY = 'ytp.lyricsCache';
const MAX_CACHED = 40;
const mem = new Map();                  // in-flight and recent lookups, by cache key
let disk = null;

const loadDisk = () => { if (!disk) { const v = store.get(KEY, []); disk = Array.isArray(v) ? v : []; } return disk; };
const saveDisk = () => { try { store.set(KEY, disk.slice(-MAX_CACHED)); } catch { /* storage full: memory still works */ } };

/** What identifies a song for the lookup: its catalogue title and artist, the album and the length when known. */
export function queryFor(item, duration = 0) {
  if (!item) return null;
  const title = (item.title || '').trim();
  if (!title) return null;
  const artist = (item.artist || item.channel || '').split(/,|&/)[0].trim();
  const dur = Math.round(+item.duration || +duration || 0);
  return { title, artist, album: item.album || '', duration: dur || '' };
}

export const keyFor = (q) => `${q.title.toLowerCase()}|${q.artist.toLowerCase()}`;

/** Index of the line being sung at `time` (the last line whose stamp has passed), or -1 before the first line. */
export function activeIndex(lines, time) {
  let lo = 0, hi = lines.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (lines[mid].t <= time) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}

/** @returns {Promise<{found, synced, lines, plain, instrumental, source, title, artist}>} */
export function getLyrics(q, { force = false } = {}) {
  const key = keyFor(q);
  if (!force) {
    if (mem.has(key)) return mem.get(key);
    const hit = loadDisk().find((e) => e.key === key);
    if (hit) { const p = Promise.resolve(hit.data); mem.set(key, p); return p; }
  }
  const p = api('/api/music/lyrics', q, { timeout: 25000 }).then((data) => {
    if (data?.found) {
      disk = loadDisk().filter((e) => e.key !== key);
      disk.push({ key, data });
      saveDisk();
    } else mem.delete(key);              // a miss may be a provider hiccup: try again next time
    return data;
  }, (err) => { mem.delete(key); throw err instanceof ApiFail ? err : new ApiFail('lyrics', err?.message || 'Could not load lyrics.'); });
  mem.set(key, p);
  return p;
}
