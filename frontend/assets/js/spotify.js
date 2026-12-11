// Spotify: link parsing, item helpers, API calls and the playback engine (Spotify's official embedded player).
//
// The embed is wrapped in the same API as the YouTube player (see h5.js for the same trick with torrents), so the
// control bar, queue, miniplayer and Watch Together need no special cases for it.
// What the embed cannot do (volume, speed) is simply not offered while a Spotify item is playing.
import { api } from './api.js';
import { S } from './state.js';

export const TYPES = ['track', 'album', 'playlist', 'artist', 'show', 'episode'];
const ID = '[A-Za-z0-9]{22}';
const URI_RE = new RegExp(`^spotify:(?:user:[^:]+:)?(${TYPES.join('|')}):(${ID})$`, 'i');
const ITEM_RE = new RegExp(`^sp_(${TYPES.join('|')})_(${ID})$`);

/** 'https://open.spotify.com/intl-de/track/ID?si=…' | 'spotify:album:ID' -> { type, id } | null (mirrors backend/spotify.py) */
export function parseSpotify(text) {
  let s = String(text || '').trim();
  if (!s) return null;
  let m = URI_RE.exec(s);
  if (m) return { type: m[1].toLowerCase(), id: m[2] };
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
    if (!/^(?:www\.)?(?:open|play)\.spotify\.com\//i.test(s)) return null;
    s = `https://${s}`;
  }
  let url;
  try { url = new URL(s); } catch { return null; }
  const host = url.hostname.toLowerCase();
  if (!['open.spotify.com', 'play.spotify.com', 'www.open.spotify.com', 'spotify.link'].includes(host)) return null;
  let segs = url.pathname.split('/').filter(Boolean).map((x) => { try { return decodeURIComponent(x); } catch { return x; } });
  while (segs.length && (/^intl-[a-z]{2}(?:-[a-z]{2})?$/i.test(segs[0]) || ['embed', 'embed-podcast'].includes(segs[0]))) segs.shift();
  if (segs.length >= 3 && segs[0] === 'user' && segs[2] === 'playlist') segs = segs.slice(2);
  if (segs.length >= 2 && TYPES.includes(segs[0].toLowerCase()) && new RegExp(`^${ID}$`).test(segs[1])) return { type: segs[0].toLowerCase(), id: segs[1] };
  return null;
}

export const isSpotify = (it) => !!it && (it.kind === 'spotify' || (typeof it.id === 'string' && ITEM_RE.test(it.id)));
export const splitId = (id) => { const m = ITEM_RE.exec(id || ''); return m ? { type: m[1], id: m[2] } : null; };
export const spotifyUri = (id) => { const p = splitId(id); return p ? `spotify:${p.type}:${p.id}` : null; };
export const itemIdFor = (type, id) => `sp_${type}_${id}`;
export const openUrl = (id) => { const p = splitId(id); return p ? `https://open.spotify.com/${p.type}/${p.id}` : null; };
export const isCollection = (it) => ['album', 'playlist', 'artist', 'show'].includes(splitId(it?.id)?.type);

// ------------------------------------------------------------------ API --
let statusCache = null;
export async function spotifyStatus(force = false) {
  if (statusCache && !force) return statusCache;
  try { statusCache = await api('/api/spotify/status', {}, { timeout: 40000 }); } catch { return { configured: false, unknown: true }; }     // a failure is not remembered
  return statusCache;
}
export const spSearch = (q, types, limit = 12) => api('/api/spotify/search', { q, types, limit }, { timeout: 20000 });
export const spResolve = (id) => api('/api/spotify/resolve', { id }, { timeout: 20000 });
export const spCollection = (id) => api('/api/spotify/collection', { id }, { timeout: 25000 });
export const spNew = () => api('/api/spotify/new', {}, { timeout: 20000 });
export const spArtist = (q) => api('/api/spotify/artist', { q }, { timeout: 15000 });
export const spMatch = (item) => api('/api/spotify/match', {
  title: item.title, artists: (item.spotify?.artists || [item.channel]).filter(Boolean).join(','), duration: item.duration || '',
}, { timeout: 45000, wait: true });

/** The YouTube video that is the same recording as this Spotify track, as a normal player item (or null). */
export async function youtubeFor(item) {
  if (splitId(item?.id)?.type !== 'track') return null;
  try {
    const r = await spMatch(item);
    const m = r?.match;
    if (!m?.id) return null;
    return { ...m, kind: 'video', title: m.title || item.title, channel: item.channel || m.channel };
  } catch { return null; }
}

// --------------------------------------------------------------- the engine --
const API_URL = 'https://open.spotify.com/embed/iframe-api/v1';
let apiPromise = null;
function loadApi() {
  if (apiPromise) return apiPromise;
  apiPromise = new Promise((resolve, reject) => {
    if (window.__spotifyIFrameAPI) return resolve(window.__spotifyIFrameAPI);
    const prev = window.onSpotifyIframeApiReady;
    window.onSpotifyIframeApiReady = (IFrameAPI) => { window.__spotifyIFrameAPI = IFrameAPI; if (prev) prev(IFrameAPI); resolve(IFrameAPI); };
    const s = document.createElement('script');
    s.src = API_URL;
    s.async = true;
    s.onerror = () => { apiPromise = null; reject(new Error('blocked')); };
    document.head.append(s);
    setTimeout(() => { if (!window.__spotifyIFrameAPI) { apiPromise = null; reject(new Error('timeout')); } }, 15000);
  });
  return apiPromise;
}

/**
 * host: the element the iframe is created in. Callbacks: onState({data}), onError(kind), onPreview(), onMeta({duration}).
 * States follow YouTube's numbering: -1 unstarted, 0 ended, 1 playing, 2 paused, 3 buffering, 5 cued.
 */
export function createSpotify(host, { onState = () => {}, onError = () => {}, onPreview = () => {}, onMeta = () => {} } = {}) {
  let controller = null;
  let wanted = null;                                  // { uri, autoplay, start } waiting for the controller
  let mount = null;
  let seq = 0;                                        // invalidates loads that were superseded
  let state = -1;
  let pos = 0, dur = 0, stamp = 0;                    // seconds; stamp = when pos was last reported
  let started = false;
  let maxPos = 0, endTimer = null;                    // maxPos: furthest point reached in the current track
  let previewTold = false;
  let type = 'track';
  let loadedAt = 0;

  const set = (st) => { if (st !== state) { state = st; onState({ data: st }); } };
  const clearEnd = () => { clearTimeout(endTimer); endTimer = null; };

  function onUpdate(e) {
    const d = e?.data || {};
    const newPos = (d.position || 0) / 1000;
    const newDur = (d.duration || 0) / 1000;
    const wasPlaying = state === 1;
    if (newDur > 0 && Math.abs(newDur - dur) > 0.5) { dur = newDur; maxPos = 0; onMeta({ duration: dur }); }
    const backToStart = newPos < 1 && pos > 3;
    pos = newPos; stamp = Date.now();
    if (newPos > maxPos) maxPos = newPos;
    if (endTimer && d.isPaused) return;                // a song just ended: wait and see whether the next one starts
    if (d.isBuffering) { set(3); return; }
    if (!d.isPaused) {
      started = true;
      clearEnd();
      set(1);
      // 30 s clips are what the embed plays when nobody is logged in to Spotify in this browser
      if (!previewTold && type === 'track' && dur >= 28 && dur <= 31.5 && Date.now() - loadedAt > 1000) { previewTold = true; onPreview(); }
      return;
    }
    // paused. A song that ended looks like "paused at (or reset to) the start right after playing to the end"
    const finished = started && dur > 0 && ((wasPlaying || state === 3) && (backToStart || newPos >= dur - 0.6) && maxPos >= dur - 4);
    if (finished) {
      clearEnd();
      // an album moves on by itself: only count it as ended when nothing follows. (The state is left alone meanwhile,
      // so that "the song ended" never looks like "someone paused" to a Watch Together room.)
      endTimer = setTimeout(() => { endTimer = null; started = false; set(0); }, 1200);
      return;
    }
    if (state !== 0) set(started ? 2 : state === -1 ? -1 : 5);
  }

  function attach(c) {
    c.addListener('ready', () => {
      const w = wanted; wanted = null;
      if (w && w.seq === seq) { if (w.start > 0) { try { c.seek(w.start); } catch { /* ignore */ } } if (w.autoplay) { try { c.play(); } catch { /* ignore */ } } else set(5); }
    });
    c.addListener('playback_update', onUpdate);
    c.addListener('playback_started', () => { started = true; });
    c.addListener('autoplay_failed', () => onError('autoplay'));
  }

  const api = {
    isSpotify: true,
    /** uri: 'spotify:track:…'; opts: { start, autoplay } */
    async load(uri, { start = 0, autoplay = true, kind = 'track' } = {}) {
      const mine = ++seq;
      type = kind;
      started = false; pos = 0; dur = 0; maxPos = 0; previewTold = false; loadedAt = Date.now();
      clearEnd();
      set(-1);
      let IFrameAPI;
      try { IFrameAPI = await loadApi(); } catch { if (mine === seq) onError('blocked'); return; }
      if (mine !== seq) return;
      if (controller) {
        wanted = { uri, autoplay, start, seq: mine };
        try {
          controller.loadUri(uri);
          // loadUri on an existing controller does not fire 'ready' again
          setTimeout(() => {
            if (mine !== seq || !wanted) return;
            wanted = null;
            if (start > 0) { try { controller.seek(start); } catch { /* ignore */ } }
            if (autoplay) { try { controller.play(); } catch { /* ignore */ } } else set(5);
          }, 700);
        } catch { onError('failed'); }
        return;
      }
      mount = document.createElement('div');
      host.replaceChildren(mount);
      wanted = { uri, autoplay, start, seq: mine };
      IFrameAPI.createController(mount, { uri, width: '100%', height: '100%', theme: 0 }, (c) => {
        if (mine !== seq && !controller) { try { c.destroy(); } catch { /* ignore */ } return; }
        controller = c;
        attach(c);
      });
    },
    unload() {
      seq++; wanted = null; clearEnd();
      if (controller) { try { controller.pause(); } catch { /* ignore */ } try { controller.destroy(); } catch { /* ignore */ } controller = null; }
      host.replaceChildren();
      mount = null; started = false; pos = 0; dur = 0; maxPos = 0;
      set(-1);
    },

    playVideo() { if (!controller) return; try { started ? controller.resume() : controller.play(); } catch { /* ignore */ } },
    pauseVideo() { try { controller?.pause(); } catch { /* ignore */ } set(started ? 2 : state); },
    stopVideo() { api.pauseVideo(); },
    seekTo(sec) { try { controller?.seek(Math.max(0, +sec || 0)); pos = Math.max(0, +sec || 0); stamp = Date.now(); } catch { /* ignore */ } },
    getCurrentTime() { return state === 1 ? Math.min(dur || 1e9, pos + (Date.now() - stamp) / 1000) : pos; },
    getDuration() { return dur; },
    getPlayerState() { return state; },
    getVideoLoadedFraction() { return 0; },

    // the embed has no volume / speed API: report what the app already has so nothing tries to "fix" it
    getVolume() { return S.settings.volume; },
    setVolume() {},
    isMuted() { return !!S.settings.muted; },
    mute() {},
    unMute() {},
    setPlaybackRate() {},
    getPlaybackRate() { return 1; },
    getAvailablePlaybackRates() { return [1]; },
    getVideoData() { return { video_id: '', title: '', author: '', isLive: false }; },
  };
  return api;
}
