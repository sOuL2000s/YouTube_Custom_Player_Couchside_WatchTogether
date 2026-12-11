// YouTube Music: API calls and small helpers. Songs are ordinary YouTube videos (they play in the normal player);
// this is the catalogue: search, artists, albums, playlists, radio. See backend/ytmusic.py.
import { api } from './api.js';
import { normItem } from './state.js';

export const mSearch = (q, type = 'all', token = null) => api('/api/music/search', { q, type, token }, { timeout: 30000 });
export const mHome = () => api('/api/music/home', {}, { timeout: 30000 });
export const mNew = () => api('/api/music/new', {}, { timeout: 25000 });
export const mArtist = (id) => api('/api/music/artist', { id }, { timeout: 30000 });
export const mArtistSongs = (id) => api('/api/music/songs', { id }, { timeout: 60000, wait: true });
export const mAlbum = (id) => api('/api/music/album', { id }, { timeout: 30000 });
export const mPlaylist = (id) => api('/api/music/playlist', { id }, { timeout: 40000 });
export const mRadio = (id) => api('/api/music/radio', { id }, { timeout: 30000 });

/** Songs from the API as player items (keeps the square cover, artist id and album). */
export const songs = (list) => (list || []).map((x) => normItem({ ...x, music: true })).filter((x) => x && x.kind === 'video');

/** A shuffled copy (Fisher-Yates). */
export function shuffled(list, rnd = Math.random) {
  const a = list.slice();
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

/**
 * music.youtube.com / youtube.com links that point at an artist, album or playlist -> { type, id } (null for anything else).
 * Songs ("watch?v=") are left to the normal link handling.
 */
export function parseMusicLink(text) {
  let s = String(text || '').trim();
  if (!s) return null;
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
    if (!/^(?:www\.)?(?:music\.)?youtube\.com\//i.test(s)) return null;
    s = `https://${s}`;
  }
  let url;
  try { url = new URL(s); } catch { return null; }
  if (!/^(?:www\.|m\.)?(?:music\.)?youtube\.com$/i.test(url.hostname) || !/^music\./i.test(url.hostname.replace(/^(www|m)\./, ''))) return null;
  const segs = url.pathname.split('/').filter(Boolean);
  if ((segs[0] === 'channel' || segs[0] === 'browse') && segs[1]) {
    if (/^UC[\w-]{20,30}$/.test(segs[1]) || /^MPLA[\w-]+$/.test(segs[1])) return { type: 'artist', id: segs[1] };
    if (/^MPREb_[\w-]+$/.test(segs[1])) return { type: 'album', id: segs[1] };
    if (/^VL[\w-]+$/.test(segs[1])) return { type: 'playlist', id: segs[1].slice(2) };
  }
  if (segs[0] === 'playlist' && /^[\w-]{10,80}$/.test(url.searchParams.get('list') || '')) return { type: 'playlist', id: url.searchParams.get('list') };
  return null;
}

/** "3:45" style for a total of seconds. */
export function total(items) {
  const sec = items.reduce((n, i) => n + (i.duration || 0), 0);
  if (!sec) return '';
  const h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  return h ? `${h} hr ${m} min` : `${m} min`;
}
