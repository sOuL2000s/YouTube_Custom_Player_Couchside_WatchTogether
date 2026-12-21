// The playback engine: wraps the YouTube IFrame player and owns "what plays next".
import { $, h, icon, clear, clamp, watchUrl, thumbFor, uid, fmtDuration } from './util.js';
import { S, emit, on, queue, addHistory, saveSettings, normItem, persistCurrent, persistCtx, updateHistoryMeta, isTorrent, isLink, saveProgress, resumePoint } from './state.js';
import { createExternal, loadScript } from './extplayers.js';
import { api, getMeta } from './api.js';
import { createH5 } from './h5.js';
import * as tapi from './tapi.js';
import { toast } from './toast.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';

const ENDED = 0, PLAYING = 1, PAUSED = 2, BUFFERING = 3, CUED = 5;

let yt = null;                 // the ACTIVE engine: the YouTube IFrame player or the HTML5 adapter (same API)
let ytPlayer = null;           // the IFrame player itself
let ytReady = false;
let h5 = null;                 // HTML5 <video> adapter, used for torrents and direct media links
let ext = null;                // adapter for Spotify / SoundCloud / Vimeo / Twitch / web-page links (extplayers.js)
let ready = false;             // is the active engine usable?
let pendingLoad = null;
let tLoad = 0;                 // counter that invalidates a torrent load that has been superseded
let tCtl = null;               // { id, file, info, timer } of the torrent that is loaded now
let els = {};
let stallTimer = null;
let skipTimer = null;
let relatedTimer = null;
let lastPosSave = 0;
let armedFor = null;
let good = null;               // {id, t}: the last position this video was really playing at (restart watchdog)
let lastLoadAt = 0, lastInputAt = 0, recovering = 0, lastSeekAt = 0, seekTarget = null;           // id of the video whose position the player is really reporting (never save a position before that)
let rateAppliedFor = null;

// ------------------------------------------------ position cache (temporary) --
// id -> { t: seconds, at: when }. The last spot each video was really at in this browser session. It survives a reload
// (sessionStorage) and is only ever moved forward by normal playback or by a seek we know about, so when the embed
// silently starts a video over (minimise / maximise, iframe reload, stream restart ...) we still know where it was and
// can put it back. A finished video, and "Start over", clear it.
const POS_KEY = 'ytp.posCache';
const POS_MAX = 40;
let posCache = {};
try { posCache = JSON.parse(sessionStorage.getItem(POS_KEY) || '{}') || {}; } catch { posCache = {}; }
let posWritten = 0;
function writePosCache(force = false) {
  const now = Date.now();
  if (!force && now - posWritten < 1500) return;
  posWritten = now;
  const ids = Object.keys(posCache);
  if (ids.length > POS_MAX) ids.sort((a, b) => posCache[a].at - posCache[b].at).slice(0, ids.length - POS_MAX).forEach((k) => delete posCache[k]);
  try { sessionStorage.setItem(POS_KEY, JSON.stringify(posCache)); } catch { /* private mode / full */ }
}
function cachePosition(id, t) { posCache[id] = { t: Math.floor(t), at: Date.now() }; writePosCache(); }
function forgetPosition(id) { if (id && posCache[id]) { delete posCache[id]; writePosCache(true); } }
export const cachedPosition = (id) => posCache[id]?.t || 0;
/** Call when something other than playback moves the playhead on purpose (a room sync, a number key ...). */
export function markSeek() { lastSeekAt = Date.now(); seekTarget = null; }
const unplayable = new Set();          // ids that errored this session, skipped by auto-advance

export const isReady = () => ready;
export const getYT = () => yt;
export const isH5 = () => yt === h5 && !!h5;
export const isExt = () => yt === ext && !!ext;
export const getTorrentCtl = () => tCtl;

/** Switch the active engine. Only one of them is ever shown and playing. */
function useEngine(kind) {
  const shell = els.shell;
  const next = kind === 'h5' ? h5 : kind === 'ext' ? ext : ytPlayer;
  // whatever played before must be silent now
  if (yt && yt !== next) {
    try {
      if (yt === ytPlayer) { if (ytReady) ytPlayer.pauseVideo(); }
      else if (yt === h5) h5.unload();
      else if (yt === ext) ext.unload();
    } catch { /* ignore */ }
  }
  if (kind === 'h5') { yt = h5; ready = true; }
  else if (kind === 'ext') { yt = ext; ready = true; }
  else { stopTorrentWatch(); yt = ytPlayer; ready = ytReady; }
  if (shell) shell.dataset.engine = kind;
  document.body.dataset.engine = kind;
}

/**
 * Watch Together plugs in here (see room.js) so that this file stays free of networking code.
 * Every hook is optional; with no room active nothing below changes behaviour.
 */
export const hooks = { active: () => false, load: null, ended: null, detach: null, reattach: null };

/**
 * Background playback (bg.js) plugs in here. `intercept(state)` runs before the rest of the app hears about a player
 * state change and returns true to swallow it (a pause forced by the system while the page was hidden is resumed
 * quietly instead of being treated as the person pausing). The other hooks tell it what the person asked for.
 */
export const bgHooks = { intercept: () => false, userPlay: () => {}, userPause: () => {}, reset: () => {} };

// ------------------------------------------------------------- bootstrap --
function loadYouTubeApi() {
  return new Promise((resolve, reject) => {
    if (window.YT && window.YT.Player) return resolve();
    const previous = window.onYouTubeIframeAPIReady;
    window.onYouTubeIframeAPIReady = () => { if (previous) previous(); resolve(); };
    const s = document.createElement('script');
    s.src = 'https://www.youtube.com/iframe_api';
    s.async = true;
    s.onerror = () => reject(new Error('blocked'));
    document.head.append(s);
    setTimeout(() => { if (!(window.YT && window.YT.Player)) reject(new Error('timeout')); }, 15000);
  });
}

export function initPlayer() {
  els = { shell: $('#playerShell'), host: $('#ytHost'), overlay: $('#playerOverlay'), video: $('#h5Video'), ext: $('#extHost') };
  if (els.ext) {
    ext = createExternal(els.ext, {
      onState: (e) => { if (yt === ext) onStateChange(e); },
      onError: onExtError,
      onMeta: ({ duration }) => { if (yt === ext && S.current && duration > 0 && S.current.duration !== Math.round(duration)) { S.current.duration = Math.round(duration); emit('current', S.current); } },
      onPreview: () => toast('Spotify is playing a 30-second preview. Sign in to Spotify in this browser for full songs.', { timeout: 7000 }),
    });
  }
  if (els.video) {
    h5 = createH5(els.video, {
      onState: onStateChange,
      onRate: (e) => { saveSettings({ rate: e.data }); emit('player:rate', e.data); },
      onError: onH5Error,
    });
  }
  loadYouTubeApi().then(createPlayer).catch(() => {
    showOverlay({
      icon: 'alert', title: "The YouTube player couldn't load",
      text: 'Check your connection, or whether an ad-blocker / firewall is blocking youtube.com. Search and browsing still work.',
      actions: [{ label: 'Reload page', primary: true, onClick: () => location.reload() }],
    });
  });
  setInterval(tick, 250);
  // the position is written whenever the page may go away (tab hidden, closed, phone locked, app switched)
  window.addEventListener('pagehide', () => { flushPosition(); writePosCache(true); });
  for (const ev of ['pointerdown', 'keydown', 'wheel', 'touchstart']) window.addEventListener(ev, () => { lastInputAt = Date.now(); }, { capture: true, passive: true });
  window.addEventListener('blur', () => { lastInputAt = Date.now(); lastSeekAt = Date.now(); });                  // a click inside YouTube's own controls moves focus into the iframe
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') { lastInputAt = 0; setTimeout(() => { if (ready && S.ui.state === -1) maybeRecover('visible'); }, 1500); } });
  window.addEventListener('pageshow', (e) => { if (e.persisted) setTimeout(() => { if (ready && S.ui.state === -1) maybeRecover('pageshow'); }, 1500); });
  window.addEventListener('beforeunload', () => flushPosition());
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') { flushPosition(); writePosCache(true); } });
  window.addEventListener('freeze', () => flushPosition());
  bindMediaSession();
  on('settings', applyNativeFlags);
  keepShortcutsAlive();
}

/**
 * Clicking the video moves keyboard focus into YouTube's cross-origin iframe, and from then on none of our
 * shortcuts (i, k, j, l, f, m ...) would reach this page. Hand the focus back shortly after the click; the
 * click itself has already been delivered to the player by then.
 */
function keepShortcutsAlive() {
  window.addEventListener('blur', () => {
    setTimeout(() => {
      const a = document.activeElement;
      if (a && a.tagName === 'IFRAME' && els.shell?.contains(a)) { a.blur(); window.focus(); }
    }, 250);
  });
}

function createPlayer() {
  const playerVars = {
    playsinline: 1, rel: 0, modestbranding: 1, enablejsapi: 1, iv_load_policy: 3, fs: 1,
    hl: (navigator.language || 'en').split('-')[0],
  };
  if (location.protocol.startsWith('http')) playerVars.origin = location.origin;   // required for reliable embeds
  ytPlayer = new window.YT.Player('ytHost', {
    width: '100%', height: '100%', playerVars,
    events: { onReady, onStateChange: onYtState, onError: (e) => { if (yt === ytPlayer) onError(e); }, onPlaybackRateChange: (e) => { if (yt !== ytPlayer) return; saveSettings({ rate: e.data }); emit('player:rate', e.data); } },
  });
}

function onReady() {
  ytReady = true;
  if (yt !== h5 && yt !== ext) { yt = ytPlayer; ready = true; }
  S.ui.playerReady = true;
  try {
    ytPlayer.setVolume(S.settings.volume);
    if (S.settings.muted) ytPlayer.mute();
  } catch { /* ignore */ }
  if (pendingLoad) {
    const p = pendingLoad;
    pendingLoad = null;
    p();
  } else if (S.current?.restored && !isTorrent(S.current)) {
    try { ytPlayer.cueVideoById({ videoId: S.current.id, startSeconds: S.current.start || 0 }); } catch { /* ignore */ }
  }
  emit('player:ready');
}

// ------------------------------------------------------------ player events --
function onYtState(e) { if (yt === ytPlayer) onStateChange(e); }
function onStateChange(e) {
  const st = e.data;
  S.ui.state = st;
  if (bgHooks.intercept(st)) return;                      // a pause forced by the OS while the page was hidden: resumed quietly
  emit('player:state', st);
  if ((st === -1 || st === CUED) && maybeRecover('state')) return;
  if (st === PLAYING) {
    clearTimeout(stallTimer);
    clearOverlay();
    armedFor = S.current?.id || null;
    onPlaying();
  } else if (st === PAUSED) {
    flushPosition();                                    // paused: remember exactly where
  } else if (st === ENDED) {
    good = null;
    forgetPosition(S.current?.id);
    finishProgress();
    onEnded();
  }
  applyNativeFlags();
}

function onPlaying() {
  syncFromPlayer();
  if (S.current && rateAppliedFor !== S.current.id) {
    rateAppliedFor = S.current.id;
    try { if (S.settings.rate !== 1) yt.setPlaybackRate(S.settings.rate); } catch { /* ignore */ }
  }
}

/** The IFrame player knows the canonical title / channel; adopt them. */
function syncFromPlayer() {
  let d;
  try { d = yt.getVideoData && yt.getVideoData(); } catch { return; }
  if (!d || !d.video_id) return;
  if (!S.current || d.video_id !== S.current.id) {
    if (S.native) adoptNativeTrack(d);
    return;
  }
  const patch = {};
  const keepMusic = !!S.current.music && !!S.current.title;          // a song keeps its catalogue title and artist (YouTube's channel would say "Band - Topic" / "BandVEVO")
  if (d.title && d.title !== S.current.title && !keepMusic) patch.title = d.title;
  if (d.author && d.author !== S.current.channel && !(S.current.music && S.current.channel)) patch.channel = d.author;
  let dur = 0;
  try { dur = yt.getDuration() || 0; } catch { /* ignore */ }
  if (dur > 0 && !d.isLive && S.current.duration !== Math.round(dur)) patch.duration = Math.round(dur);
  if (d.isLive && S.current.live_status !== 'is_live') patch.live_status = 'is_live';
  if (Object.keys(patch).length) {
    Object.assign(S.current, patch);
    updateHistoryMeta(S.current.id, patch);
    persistCurrent();
    emit('current', S.current);
  }
}

function onEnded() {
  if (S.native) return nativeEnded();
  if (hooks.active() && hooks.ended) { hooks.ended(); return; }       // in a room the host (or a fallback timer) advances
  playNext({ auto: true });
}

const ERRORS = {
  2: { title: 'This video link looks invalid', text: 'The video ID is not valid.', skip: true },
  5: { title: 'The player hit an error', text: 'YouTube reported an HTML5 player error.', retry: true },
  100: { title: 'Video unavailable', text: 'This video was removed, made private, or does not exist.', skip: true },
  101: { title: "Can't be played here", text: 'The owner has disabled playback on other websites. You can still watch it on YouTube.', skip: true, yt: true },
  150: { title: "Can't be played here", text: 'The owner has disabled playback on other websites (or it is age-restricted). You can still watch it on YouTube.', skip: true, yt: true },
  153: { title: 'Player configuration error', text: 'YouTube could not verify this site. Reload the page; if it persists, open the video on YouTube.', yt: true },
};
let errorRetries = 0;

function onError(e) {
  const code = e.data;
  const info = ERRORS[code] || { title: 'Playback error', text: `YouTube returned error ${code}.`, skip: true, yt: true };
  const id = S.current?.id;
  if (info.retry && errorRetries < 1 && id) {
    errorRetries++;
    setTimeout(() => { if (S.current?.id === id) loadNow({ id, start: S.ui.time || 0, autoplay: true }); }, 1200);
    return;
  }
  if (id) unplayable.add(id);
  emit('player:error', { code, id });

  const actions = [];
  if (info.yt) actions.push({ label: 'Watch on YouTube', primary: true, onClick: () => openOnYouTube() });
  if (info.skip && hasNext()) {
    let n = 6;
    const skipBtn = { label: `Skip now`, onClick: () => { clearOverlay(); playNext({ auto: true }); } };
    const cancel = { label: 'Stay here', onClick: () => { clearInterval(skipTimer); const c = els.overlay.querySelector('.ov-count'); if (c) c.remove(); } };
    actions.push(skipBtn, cancel);
    showOverlay({ icon: 'alert', title: info.title, text: info.text, actions, countdown: `Skipping to the next track in ${n}s` });
    clearInterval(skipTimer);
    skipTimer = setInterval(() => {
      n -= 1;
      const c = els.overlay.querySelector('.ov-count');
      if (n <= 0) { clearInterval(skipTimer); clearOverlay(); playNext({ auto: true }); }
      else if (c) c.textContent = `Skipping to the next track in ${n}s`;
    }, 1000);
  } else {
    if (info.retry) actions.push({ label: 'Try again', primary: true, onClick: () => { clearOverlay(); errorRetries = 0; loadNow({ id, start: 0, autoplay: true }); } });
    showOverlay({ icon: 'alert', title: info.title, text: info.text, actions });
  }
}

// ------------------------------------------------------------- the overlay --
export function showOverlay({ icon: ic = 'info', title, text, actions = [], countdown = null }) {
  if (!els.overlay) return;
  clear(els.overlay);
  els.overlay.append(h('div', { class: 'ov-card' },
    icon(ic, 36),
    h('h3', null, title),
    text && h('p', null, text),
    countdown && h('p', { class: 'ov-count' }, countdown),
    h('div', { class: 'ov-actions' }, actions.map((a) => h('button', { class: `btn ${a.primary ? 'btn-primary' : ''}`, onClick: a.onClick }, a.label)))));
  els.overlay.hidden = false;
}

export function clearOverlay() {
  clearInterval(skipTimer);
  if (!els.overlay) return;
  els.overlay.hidden = true;
  clear(els.overlay);
}

export function openOnYouTube(item = S.current) {
  if (!item || isTorrent(item)) return;
  if (isLink(item)) { window.open(item.link.url, '_blank', 'noopener,noreferrer'); return; }
  let t = 0;
  try { t = ready ? yt.getCurrentTime() : 0; } catch { /* ignore */ }
  window.open(watchUrl(item.id, t > 5 ? t : 0), '_blank', 'noopener');
}

// ----------------------------------------------------------------- loading --
function loadNow({ id, start = 0, end = null, autoplay = true }) {
  lastLoadAt = Date.now();
  if (!good || good.id !== id) good = null;
  if (isTorrent(S.current) && S.current.id === id) return loadTorrent(S.current, { start, autoplay });
  if (isLink(S.current) && S.current.id === id) return loadLink(S.current, { start, autoplay });
  tLoad++;                                              // a torrent that is still connecting must not take over
  const run = () => {
    if (yt !== ytPlayer || !ready) useEngine('yt');
    clearOverlay();
    const args = { videoId: id };
    if (start) args.startSeconds = start;
    if (end) args.endSeconds = end;
    if (autoplay) bgHooks.userPlay(); else bgHooks.userPause();
    try {
      if (autoplay) yt.loadVideoById(args); else yt.cueVideoById(args);
    } catch (err) {
      console.error('load failed', err);
    }
    clearTimeout(stallTimer);
    if (autoplay) {
      stallTimer = setTimeout(() => {
        if (S.current?.id !== id) return;
        let st = -1;
        try { st = yt.getPlayerState(); } catch { /* ignore */ }
        if (st === PLAYING || st === BUFFERING || st === PAUSED) return;
        showOverlay({
          icon: 'play', title: 'Press play to start',
          text: 'Your browser blocked autoplay, or YouTube is slow to respond.',
          actions: [
            { label: 'Play', primary: true, onClick: () => { clearOverlay(); try { yt.playVideo(); } catch { /* ignore */ } } },
            { label: 'Open on YouTube', onClick: () => openOnYouTube() },
          ],
        });
      }, 7000);
    }
  };
  if (!ytReady) pendingLoad = run; else run();
}

function isGeneric(title) { return !title || title === 'YouTube video'; }

async function ensureMeta(id) {
  if (isTorrent(S.current) || isLink(S.current)) return;
  const m = await getMeta(id);
  if (!m || S.current?.id !== id) return;
  const patch = {};
  if (isGeneric(S.current.title) && m.title) patch.title = m.title;
  if (!S.current.channel && m.channel) patch.channel = m.channel;
  if (Object.keys(patch).length) {
    Object.assign(S.current, patch);
    updateHistoryMeta(id, patch);
    persistCurrent();
    emit('current', S.current);
  }
}

/**
 * Play a video. opts: start/end seconds, keepCtx (stay inside the current playlist), fromBack, autoplay.
 */
export function playItem(raw, opts = {}) {
  const item = normItem(raw);
  if (!item) return;
  let { start = null } = opts;
  const { end = null, keepCtx = false, fromBack = false, autoplay = true } = opts;
  const basis = S.current?.id || null;

  if (S.native) { leaveNative(); }
  const restoredTorrent = !!S.current?.restored && isTorrent(S.current) && !tCtl && S.current.id === item.id;   // a torrent from the last visit: nothing is loaded in the player yet
  if (S.current && S.current.id === item.id && !opts.force && !restoredTorrent) {
    // already loaded: never reload. Only an explicit, meaningful jump seeks; re-opening the page (miniplayer on/off) must not rewind.
    if (start != null && start > 0 && Math.abs((S.ui.time || 0) - start) > 2 && opts.explicitStart) seekTo(start);
    if (autoplay && ready && [-1, ENDED, CUED].includes(S.ui.state)) { try { yt.playVideo(); } catch { /* ignore */ } }
    return;
  }
  if (S.current && S.current.id !== item.id && !fromBack) {
    S.back.push(S.current);
    if (S.back.length > 60) S.back.shift();
  }
  const inCtx = syncCtxIndex(item.id);
  if (S.ctx && !inCtx && !keepCtx) setCtx(null);

  // continue where it was left off (a link with an explicit time, a room, or a "start over" request wins)
  let resumed = 0;
  if (start == null && !opts.fromRoom && !opts.noResume && !hooks.active() && canResume(item)) {
    resumed = resumePoint(item.id, item.music ? 3 * 3600e3 : 0);          // a song only picks up where it was left within a few hours; a video always does
    const spot = cachedPosition(item.id);                                  // this session's last known spot: covers short positions and ones not saved yet
    if (spot >= 3 && spot > resumed && !(item.duration && item.duration - spot < 15)) resumed = spot;
    if (resumed > 0) start = resumed;
  }
  if (start == null && restoredTorrent) start = S.current.start || null;

  errorRetries = 0;
  rateAppliedFor = null;
  armedFor = null;
  if (start >= 3) cachePosition(item.id, start); else forgetPosition(item.id);          // this load decides where it begins; the cache follows (a room or "start over" must not be undone)
  S.current = { ...item, start, end };
  S.ui.time = 0;
  S.ui.dur = item.duration || 0;
  addHistory(item);
  persistCurrent(start || 0);
  loadNow({ id: item.id, start: start || 0, end, autoplay });
  emit('current', S.current);
  if (resumed > 0 && !opts.auto) {
    toast(`Continuing from ${fmtDuration(resumed)}`, { timeout: 6000, action: { label: 'Start over', onClick: () => { seekTo(0); saveProgress(item.id, 0, S.ui.dur); } } });
  }
  updateMediaSession();
  if (isGeneric(item.title) && !isTorrent(item) && !isLink(item)) ensureMeta(item.id);
  scheduleRelated();
  if (!opts.fromRoom && hooks.active() && hooks.load) {
    hooks.load(S.current, { start: start || 0, auto: !!opts.auto, basis, autoplay });
  }
}

// ---------------------------------------------------------------- controls --
export function play() { bgHooks.userPlay(); if (ready && S.current) { try { yt.playVideo(); } catch { /* ignore */ } } }
export function pause() { bgHooks.userPause(); if (ready) { try { yt.pauseVideo(); } catch { /* ignore */ } } }

export function togglePlay() {
  if (!ready || !S.current) return;
  let st = -1;
  try { st = yt.getPlayerState(); } catch { return; }
  if (st === PLAYING || st === BUFFERING) { bgHooks.userPause(); yt.pauseVideo(); }
  else if (st === ENDED) { bgHooks.userPlay(); yt.seekTo(0, true); yt.playVideo(); }
  else { bgHooks.userPlay(); yt.playVideo(); }
}

export function seekTo(sec) {
  if (!ready) return;
  lastInputAt = Date.now();
  lastSeekAt = Date.now();
  seekTarget = sec;
  if (S.current?.id) { if (sec < 1) forgetPosition(S.current.id); else cachePosition(S.current.id, sec); }
  if (good && S.current?.id === good.id) good.t = Math.max(0, sec);
  try { yt.seekTo(Math.max(0, sec), true); } catch { /* ignore */ }
  clearTimeout(seekFlush);
  seekFlush = setTimeout(flushPosition, 700);                 // after a jump (also while paused) remember the new spot
}
let seekFlush = null;
export function seekBy(delta) {
  if (!ready) return;
  try { seekTo(clamp(yt.getCurrentTime() + delta, 0, (yt.getDuration() || 1e9))); } catch { /* ignore */ }
}

export function setVolume(v) {
  v = clamp(Math.round(v), 0, 100);
  if (ready) {
    try {
      yt.setVolume(v);
      if (v > 0 && yt.isMuted()) yt.unMute();
    } catch { /* ignore */ }
  }
  saveSettings({ volume: v, muted: v === 0 });
}

export function toggleMute() {
  if (!ready) return;
  try {
    if (yt.isMuted()) {
      yt.unMute();
      saveSettings({ muted: false });
      if (S.settings.volume === 0) setVolume(50);
    } else {
      yt.mute();
      saveSettings({ muted: true });
    }
  } catch { /* ignore */ }
}

export function availableRates() {
  try { const r = yt.getAvailablePlaybackRates(); if (r && r.length) return r; } catch { /* ignore */ }
  return [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
}
export function setRate(rate) {
  if (ready) { try { yt.setPlaybackRate(rate); } catch { /* ignore */ } }
  saveSettings({ rate });
}

export function toggleFullscreen() {
  const el = els.shell;
  if (!el) return;
  const fsEl = document.fullscreenElement || document.webkitFullscreenElement;
  if (fsEl) { (document.exitFullscreen || document.webkitExitFullscreen)?.call(document); return; }
  if (el.requestFullscreen) { el.requestFullscreen().catch(() => {}); return; }
  if (el.webkitRequestFullscreen) { el.webkitRequestFullscreen(); return; }
  const v = els.video;                                                    // iPhone Safari only goes fullscreen with the <video> itself
  if (isH5() && v?.webkitEnterFullscreen) { try { v.webkitEnterFullscreen(); } catch { /* ignore */ } }
}

/** Real picture-in-picture (an OS window) for torrent video: unlike YouTube's iframe, a <video> element is allowed to do it. */
export async function toggleNativePip() {
  const v = els.video;
  if (!isH5() || !v) return false;
  try {
    if (document.pictureInPictureElement) await document.exitPictureInPicture();
    else if (document.pictureInPictureEnabled && v.requestPictureInPicture) await v.requestPictureInPicture();
    else if (v.webkitSetPresentationMode) v.webkitSetPresentationMode(v.webkitPresentationMode === 'picture-in-picture' ? 'inline' : 'picture-in-picture');
    else return false;
    return true;
  } catch { return false; }
}
export const nativePipSupported = () => !!(document.pictureInPictureEnabled || els.video?.webkitSetPresentationMode);

// -------------------------------------------------------- ticking / progress --
/** Live streams start over; everything else (videos, songs, torrents, shorts) is remembered and continues where it stopped. */
function canResume(item) {
  if (!item || item.kind === 'spotify') return false;
  if (item.kind === 'link' && !['soundcloud', 'vimeo', 'media'].includes(item.link?.provider)) return false;       // embeds without a clock (Spotify, web pages, Twitch) always start fresh
  if (item.live_status === 'is_live' || item.live_status === 'is_upcoming') return false;
  return true;
}

/** Save where the playing video is (history, "continue watching" and the reload-safe copy). Cheap and safe to call often. */
export function flushPosition() {
  const c = S.current;
  if (!c?.id || !ready || S.native || armedFor !== c.id || !canResume(c)) return;
  let cur = 0, dur = 0;
  try {
    if (yt === ytPlayer) {                                               // never write the previous video's time under the new id
      const vd = yt.getVideoData && yt.getVideoData();
      if (vd?.video_id && vd.video_id !== c.id) return;
      if (vd?.isLive) return;
    }
    cur = yt.getCurrentTime() || 0;
    dur = yt.getDuration() || 0;
  } catch { return; }
  if (!(cur >= 0)) return;
  lastPosSave = Date.now();
  saveProgress(c.id, cur, dur);
  persistCurrent(cur);
}

/**
 * Restart watchdog. YouTube's embed can silently start the video over (the iframe was reloaded after the page was
 * hidden or restored, a state change re-created it ...). We always know where it really was; if it jumps back to the
 * beginning without the person asking for it, put it back. A person's own seek (keyboard, our bar, YouTube's bar,
 * dragging) is recognised by recent input and never undone.
 */
function watchPosition(cur, st) {
  const c = S.current;
  if (!c?.id || S.native || S.ui.live || !canResume(c)) return;
  const now = Date.now();
  if (now - lastLoadAt < 3500) return;                                  // still loading: the reported time is not this video's yet
  if (st !== PLAYING && st !== PAUSED && st !== BUFFERING) return;
  if (yt === ytPlayer) {                                                // never trust a time that belongs to another video
    try { const vd = yt.getVideoData && yt.getVideoData(); if (vd?.video_id && vd.video_id !== c.id) return; } catch { return; }
  }
  const e = posCache[c.id];
  if (seekTarget != null && now - lastSeekAt > 900 && Math.abs(cur - seekTarget) < 2.5) { lastSeekAt = 0; seekTarget = null; }   // the jump has landed: later drops are not ours
  const intended = now - lastSeekAt < 4000;                             // a seek we know about (our bar, keys, a room, YouTube's own bar)
  if (!intended && e && e.t >= 8 && cur < 3) { if (maybeRecover('jump')) return; }
  if (cur >= 1 && (!e || intended || cur >= e.t - 12 || cur >= 20)) {          // a sudden drop to the very start is held back until it is dealt with
    cachePosition(c.id, cur);
    if (!good || good.id !== c.id) good = { id: c.id, t: cur }; else good.t = cur;
  }
}

/** The video started over by itself: put it back where the cache says it was. */
function maybeRecover(why) {
  const c = S.current;
  if (!c?.id || S.native || isLink(c)) return false;                    // embeds from other sites are never reloaded behind the person's back
  const e = posCache[c.id];
  const at = e && e.t >= 8 ? e.t : 0;
  if (!at) return false;
  const now = Date.now();
  if (now - lastLoadAt < 3500 || now - lastSeekAt < 4000 || recovering > 4) return false;
  let dur = 0; try { dur = yt.getDuration() || S.ui.dur || c.duration || 0; } catch { dur = S.ui.dur || c.duration || 0; }
  if (dur && dur - at < 10) return false;                              // it had really finished
  recovering++;
  setTimeout(() => { recovering = Math.max(0, recovering - 1); }, 30000);
  toast(`Picked up again at ${fmtDuration(at)}`, { timeout: 2500 });
  const live = [PLAYING, PAUSED, BUFFERING].includes(S.ui.state);
  if (isTorrent(c)) {
    if (ready && isH5() && live) { seekTo(at); return true; }          // the file is loaded: just move the playhead
    return false;                                                      // still connecting: the load itself starts at the right place
  }
  if (live && yt === ytPlayer) { seekTo(at); return true; }            // iframe alive: no reload needed
  loadNow({ id: c.id, start: at, end: c.end || null, autoplay: S.ui.state !== PAUSED });
  return true;
}

function finishProgress() {
  const c = S.current;
  if (!c?.id || armedFor !== c.id) return;
  let dur = 0;
  try { dur = yt.getDuration() || S.ui.dur || 0; } catch { dur = S.ui.dur || 0; }
  if (dur > 0) saveProgress(c.id, dur, dur);
}

function tick() {
  if (!ready || !yt.getPlayerState) return;
  let st, cur, dur, vol, muted, live = false;
  try {
    st = yt.getPlayerState();
    cur = yt.getCurrentTime() || 0;
    dur = yt.getDuration() || 0;
    vol = yt.getVolume();
    muted = yt.isMuted();
    live = !!(yt.getVideoData && yt.getVideoData().isLive);
  } catch { return; }
  S.ui.state = st;
  S.ui.time = cur;
  S.ui.dur = dur;
  S.ui.live = live || S.current?.live_status === 'is_live';
  watchPosition(cur, st);
  if (S.ui.state === PLAYING && Date.now() - lastPosSave > 2500) flushPosition();
  // the native YouTube controls can change volume / mute: stay in sync
  if (typeof vol === 'number' && (vol !== S.settings.volume || muted !== S.settings.muted)) {
    S.settings.volume = vol;
    S.settings.muted = muted;
    saveSettings({});
  }
  emit('tick', { state: st, time: cur, dur, live: S.ui.live });
}

// ------------------------------------------------------- playlist context --
export function setCtx(ctx) {
  S.ctx = ctx;
  persistCtx();
  emit('ctx');
}

/** Find id in the playlist context and move its pointer; returns whether it is part of it. */
function syncCtxIndex(id) {
  const c = S.ctx;
  if (!c) return false;
  let idx = c.items.findIndex((it, i) => i >= Math.max(0, c.index) && it.id === id);
  if (idx < 0) idx = c.items.findIndex((it) => it.id === id);
  if (idx < 0) return false;
  if (c.index !== idx) { c.index = idx; persistCtx(); emit('ctx'); }
  (c.played ||= []).push(idx);
  if (c.played.length > 500) c.played.shift();
  return true;
}

function ctxFromData(data) {
  return {
    id: data.id, title: data.title, channel: data.channel, thumbnail: data.thumbnail,
    items: data.items.map(normItem).filter(Boolean), index: -1, played: [],
    hasMore: !!data.has_more, nextStart: data.next_start, isMix: !!data.is_mix, total: data.count ?? null,
  };
}

/** Start playing a playlist payload from /api/playlist. */
export function startPlaylist(data, { index = 0, shuffle = false } = {}) {
  const ctx = ctxFromData(data);
  if (!ctx.items.length) { toast('That playlist has no playable videos.'); return; }
  if (shuffle) {
    saveSettings({ shuffle: true });
    index = Math.floor(Math.random() * ctx.items.length);
  }
  index = clamp(index, 0, ctx.items.length - 1);
  ctx.index = index;
  setCtx(ctx);
  playItem(ctx.items[index], { keepCtx: true, force: true });
  toast(`Playing "${ctx.title}"`);
}

/** Make `listId` the active context without interrupting what is playing (deep links). */
export async function openPlaylistContext(listId, { seed = null, index = null } = {}) {
  if (S.ctx && S.ctx.id === listId && !S.ctx.native) { if (seed) syncCtxIndex(seed); return S.ctx; }
  try {
    const data = await api('/api/playlist', { list: listId, v: seed, limit: 100 });
    const ctx = ctxFromData(data);
    if (!ctx.items.length) return null;
    const at = seed ? ctx.items.findIndex((i) => i.id === seed) : -1;
    ctx.index = at >= 0 ? at : (index != null ? clamp(index - 1, 0, ctx.items.length - 1) : -1);
    setCtx(ctx);
    return ctx;
  } catch (err) {
    if (err?.name === 'AbortError') return null;
    toast("Couldn't load that playlist's tracks", {
      timeout: 7000,
      action: { label: "Use YouTube's playlist player", onClick: () => startNativePlaylist(listId, Math.max(0, (index || 1) - 1)) },
    });
    return null;
  }
}

export async function loadMoreCtx() {
  const c = S.ctx;
  if (!c || !c.hasMore || c.loading || c.native) return;
  c.loading = true;
  try {
    const data = await api('/api/playlist', { list: c.id, start: c.nextStart, limit: 100, v: c.isMix ? c.items[0]?.id : null });
    const known = new Set(c.items.map((i) => i.id));
    c.items.push(...data.items.map(normItem).filter((i) => i && !known.has(i.id)));
    c.hasMore = !!data.has_more;
    c.nextStart = data.next_start;
  } catch { c.hasMore = false; }
  finally {
    c.loading = false;
    persistCtx();
    emit('ctx');
  }
}

// ------------------------------------------------------ YouTube-native lists --
/** Fallback when the backend can't read a playlist: let YouTube's own player run it. */
export function startNativePlaylist(listId, index = 0) {
  const run = () => {
    S.native = { listId };
    S.current = { id: '', kind: 'video', title: 'YouTube playlist', channel: '', thumbnail: '', start: null };
    S.ctx = { id: listId, title: 'YouTube playlist', items: [], index: 0, native: true, played: [] };
    clearOverlay();
    try {
      yt.loadPlaylist({ listType: 'playlist', list: listId, index, startSeconds: 0 });
      applyNativeFlags();
    } catch (err) { console.error(err); }
    emit('current', S.current);
    emit('ctx');
  };
  if (!ready) pendingLoad = run; else run();
}

function leaveNative() {
  S.native = null;
  if (S.ctx?.native) S.ctx = null;
  emit('ctx');
}

function applyNativeFlags() {
  if (!ready || !S.native) return;
  try { yt.setShuffle(!!S.settings.shuffle); yt.setLoop(S.settings.loop === 'all'); } catch { /* ignore */ }
}

function adoptNativeTrack(d) {
  let ids = [], idx = 0;
  try { ids = yt.getPlaylist() || []; idx = yt.getPlaylistIndex(); } catch { /* ignore */ }
  const item = normItem({ id: d.video_id, title: d.title, channel: d.author });
  if (S.current?.id && S.current.id !== item.id) S.back.push(S.current);
  S.current = { ...item };
  addHistory(item);
  if (ids.length && (!S.ctx || S.ctx.items.length !== ids.length)) {
    S.ctx = {
      ...(S.ctx || {}), id: S.native?.listId, title: 'YouTube playlist', native: true, index: idx, played: [],
      items: ids.map((id) => ({ ...normItem({ id }), title: id === item.id ? item.title : '' })),
    };
    // fill in titles for the upcoming tracks in the background
    ids.slice(idx, idx + 12).forEach((id) => getMeta(id).then((m) => {
      const slot = S.ctx?.items.find((i) => i.id === id);
      if (slot && m && !slot.title) { slot.title = m.title; slot.channel = m.channel || ''; emit('ctx'); }
    }));
  } else if (S.ctx) {
    S.ctx.index = idx;
  }
  persistCurrent();
  emit('current', S.current);
  emit('ctx');
  updateMediaSession();
  scheduleRelated();
}

function nativeEnded() {
  let ids = [], idx = 0;
  try { ids = yt.getPlaylist() || []; idx = yt.getPlaylistIndex(); } catch { /* ignore */ }
  if (S.settings.loop === 'one') { seekTo(0); play(); return; }
  if (idx >= ids.length - 1 && S.settings.loop !== 'all') {      // last video: fall back to autoplay
    leaveNative();
    playNext({ auto: true });
  }
}

// --------------------------------------------------------------- next / prev --
function hasNext() {
  if (queue.upcoming().length || (S.queue.length && S.settings.loop === 'all')) return true;
  if (S.ctx && (S.ctx.index + 1 < S.ctx.items.length || S.ctx.hasMore || S.settings.loop === 'all')) return true;
  return !!S.settings.autoplay;
}

function pickShuffleIndex(c) {
  const played = new Set(c.played || []);
  let pool = c.items.map((_, i) => i).filter((i) => i !== c.index && !played.has(i));
  if (!pool.length && S.settings.loop === 'all') { c.played = []; pool = c.items.map((_, i) => i).filter((i) => i !== c.index); }
  return pool.length ? pool[Math.floor(Math.random() * pool.length)] : -1;
}

async function pickNext() {
  for (let attempts = 0; attempts < 6; attempts++) {
    let found = null;
    let upcoming = queue.upcoming();
    if (!upcoming.length && S.queue.length && S.settings.loop === 'all') {      // the whole queue has been played: go round again
      queue.unplay();
      upcoming = queue.upcoming();
    }
    if (upcoming.length) {
      const it = S.settings.shuffle ? upcoming[Math.floor(Math.random() * upcoming.length)] : upcoming[0];
      found = { item: it, qid: it.qid, keepCtx: true };
    } else if (S.ctx && S.ctx.items.length) {
      const c = S.ctx;
      let nextIdx = S.settings.shuffle ? pickShuffleIndex(c) : c.index + 1;
      if (nextIdx >= c.items.length && c.hasMore) {
        await loadMoreCtx();
        nextIdx = S.settings.shuffle ? pickShuffleIndex(c) : c.index + 1;
      }
      if (nextIdx < 0 || nextIdx >= c.items.length) {
        if (S.settings.loop === 'all') { nextIdx = 0; c.played = []; } else nextIdx = -1;
      }
      if (nextIdx >= 0) { c.index = nextIdx; found = { item: c.items[nextIdx], keepCtx: true }; }
    }
    if (!found && S.settings.autoplay) {
      const r = await nextRelated();
      if (r) found = { item: r, keepCtx: false };
    }
    if (!found) return null;
    if (unplayable.has(found.item.id)) {                  // skip things that already failed this session (they stay in the queue)
      if (found.qid) { const i = S.queue.findIndex((q) => q.qid === found.qid); if (i >= 0) queue.markPlayed(i); }
      continue;
    }
    return found;
  }
  return null;
}

export async function playNext({ auto = false } = {}) {
  if (S.native && !auto) { try { yt.nextVideo(); } catch { /* ignore */ } return true; }
  if (auto && S.settings.loop === 'one') { seekTo(0); play(); return true; }
  if (!auto) toast.last = null;
  const next = await pickNext();
  if (next) {
    // the queue item is MARKED played (it stays in the list), never removed
    if (next.qid) { const i = S.queue.findIndex((q) => q.qid === next.qid); if (i >= 0) queue.markPlayed(i); }
    playItem(next.item, { keepCtx: next.keepCtx, force: next.item.id === S.current?.id, auto });
    return true;
  }
  if (!auto) toast('Nothing queued next. Add something to the queue or turn on Autoplay.');
  return false;
}

export function playPrev() {
  if (S.native) { try { yt.previousVideo(); } catch { /* ignore */ } return; }
  let cur = 0;
  try { cur = ready ? yt.getCurrentTime() : 0; } catch { /* ignore */ }
  if (cur > 3) { seekTo(0); play(); return; }
  if (S.back.length) {
    playItem(S.back.pop(), { fromBack: true, keepCtx: true });
  } else if (S.ctx && S.ctx.index > 0) {
    playItem(S.ctx.items[S.ctx.index - 1], { keepCtx: true });
  } else {
    seekTo(0);
    play();
  }
}

export function playQueueAt(i) {
  const item = queue.markPlayed(i);
  if (item) playItem(item, { keepCtx: true, force: true });
}

export function playCtxAt(i) {
  const c = S.ctx;
  if (!c) return;
  if (c.native) { try { yt.playVideoAt(i); } catch { /* ignore */ } return; }
  if (c.items[i]) { c.index = i; playItem(c.items[i], { keepCtx: true, force: true }); }
}

/** Add to queue with feedback. */
/** Add songs to the end of the running list `id` (a list that is still being built, e.g. a converted Spotify playlist). */
export function appendCtxItems(id, items) {
  const c = S.ctx;
  if (!c || c.native || c.id !== id) return 0;
  const known = new Set(c.items.map((i) => i.id));
  const fresh = items.map(normItem).filter((i) => i && !known.has(i.id));
  if (!fresh.length) return 0;
  c.items.push(...fresh);
  persistCtx();
  emit('ctx');
  return fresh.length;
}

export function enqueue(items, { next = false } = {}) {
  const n = queue.add(items, { next });
  if (n) {
    toast(next ? 'Will play next' : (n > 1 ? `Added ${n} videos to the queue` : 'Added to queue'), {
      action: { label: 'View queue', onClick: () => emit('ui:openQueue') },
    });
  }
  return n;
}

// ------------------------------------------------------------------ related --
function scheduleRelated() {
  clearTimeout(relatedTimer);
  if (isTorrent(S.current) || isLink(S.current)) { S.related = { for: S.current.id, items: [] }; emit('related'); return; }
  relatedTimer = setTimeout(() => loadRelated(S.current), 1500);
}

export async function loadRelated(item, { force = false } = {}) {
  if (!item || !item.id || isTorrent(item) || isLink(item)) return;
  if (!force && S.related.for === item.id && !S.related.error) return;
  S.related = { for: item.id, items: [], loading: true };
  emit('related');
  try {
    const r = await api('/api/related', { id: item.id, title: item.title, uploader: item.channel, limit: 15 }, { wait: false, timeout: 40000 });
    if (S.current?.id !== item.id) return;
    S.related = { for: item.id, items: (r.items || []).map(normItem).filter(Boolean), source: r.source };
  } catch {
    if (S.current?.id !== item.id) return;
    S.related = { for: item.id, items: [], error: true };
  }
  emit('related');
}

async function nextRelated() {
  const cur = S.current;
  if (!cur || isTorrent(cur)) return null;
  if (!(S.related.for === cur.id && S.related.items.length)) {
    try {
      const r = await api('/api/related', { id: cur.id, title: cur.title, uploader: cur.channel, limit: 15 }, { timeout: 40000 });
      S.related = { for: cur.id, items: (r.items || []).map(normItem).filter(Boolean), source: r.source };
    } catch { return null; }
  }
  const recent = new Set(S.history.slice(0, 30).map((h2) => h2.id));
  const list = S.related.items.filter((i) => i.id !== cur.id && !unplayable.has(i.id));
  const pick = list.find((i) => !recent.has(i.id)) || list[0];
  if (pick) {
    S.related.items = S.related.items.filter((i) => i.id !== pick.id);
    emit('related');
  }
  return pick || null;
}

// ------------------------------------------------------------------ torrents --
// A torrent file is played through the same control bar as a YouTube video. The torrent runs ON THIS DEVICE (btclient.js):
// the pieces are downloaded by this browser and written to its own storage, and the service worker streams the file to
// the <video> element with Range support (pieces around the playhead come first). The HTML5 adapter exposes the IFrame API.
function stopTorrentWatch() {
  if (tCtl?.timer) clearInterval(tCtl.timer);
  if (tCtl?.subUrls) tCtl.subUrls.forEach((u) => URL.revokeObjectURL(u));
  tCtl = null;
}

function setTorrentStatus(text, sub = '') {
  emit('torrent:status', { text, sub, ctl: tCtl });
}

// ------------------------------------------------------------ links ---
let hlsInst = null;

/** Spotify, SoundCloud, Vimeo, Twitch, web pages (the ext engine) and plain audio / video files (the HTML5 engine). */
function loadLink(item, { start = 0, autoplay = true }) {
  tLoad++;                                                   // a torrent that is still connecting must not take over
  clearOverlay();
  clearTimeout(stallTimer);
  if (autoplay) bgHooks.userPlay(); else bgHooks.userPause();
  const l = item.link;
  if (l.provider === 'media') {
    useEngine('h5');
    loadMedia(item, { start, autoplay });
    return;
  }
  useEngine('ext');
  ext.load(item, { start, autoplay });
}

async function loadMedia(item, { start, autoplay }) {
  const my = tLoad;
  const url = item.link.url;
  els.video.removeAttribute('crossorigin');                  // files on other sites rarely send CORS headers; playing them does not need it
  const opts = { start, autoplay, duration: item.duration || 0 };
  if (/\.m3u8(\?|$)/i.test(url) && !els.video.canPlayType('application/vnd.apple.mpegurl')) {
    try { await loadScript(new URL('../vendor/hls.min.js', import.meta.url).href, () => !!window.Hls); } catch { /* handled below */ }
    if (my !== tLoad) return;
    if (!window.Hls?.isSupported()) { onExtError('failed', item); return; }
    opts.attach = (video) => {
      hlsInst = new window.Hls({ startPosition: start > 0 ? start : -1 });
      hlsInst.on(window.Hls.Events.ERROR, (_e, d) => { if (d.fatal) onExtError('failed', item); });
      hlsInst.loadSource(url);
      hlsInst.attachMedia(video);
      return () => { try { hlsInst?.destroy(); } catch { /* ignore */ } hlsInst = null; };
    };
  }
  h5.load(url, opts);
}

const EXT_ERRORS = {
  blocked: { title: "The player couldn't load", text: "This site's player was blocked (an ad-blocker or firewall?). You can still open it in its own tab." },
  autoplay: { title: 'Press play to start', text: 'Your browser blocked autoplay.', play: true },
  unavailable: { title: 'Not available here', text: 'The owner has not allowed this to be played on other websites, or it is private.' },
  offline: { title: 'This channel is offline', text: "It isn't live right now." },
  not_embeddable: { title: 'This page cannot be shown inside Couchside', text: 'The site does not allow itself to be embedded. Open it in a new tab: everyone in the room gets the same link.' },
  failed: { title: "This couldn't be played", text: 'The link did not load. Check that it works in its own tab.' },
};

function onExtError(kind, item = S.current) {
  const info = EXT_ERRORS[kind] || EXT_ERRORS.failed;
  const url = item?.link?.url;
  const actions = [];
  if (info.play) actions.push({ label: 'Play', primary: true, onClick: () => { clearOverlay(); try { yt.playVideo(); } catch { /* ignore */ } } });
  if (url) actions.push({ label: 'Open in a new tab', primary: !info.play, onClick: () => window.open(url, '_blank', 'noopener,noreferrer') });
  if (kind !== 'autoplay' && kind !== 'not_embeddable') actions.push({ label: 'Try again', onClick: () => { if (S.current && isLink(S.current)) { clearOverlay(); loadLink(S.current, { start: S.ui.time || 0, autoplay: true }); } } });
  showOverlay({ icon: 'alert', title: info.title, text: info.text, actions });
}

async function loadTorrent(item, { start = 0, autoplay = true }) {
  const my = ++tLoad;
  const t = item.torrent;
  useEngine('h5');
  clearOverlay();
  stopTorrentWatch();
  tCtl = { id: t.hash, file: t.file, info: null, timer: null, subUrls: [] };
  showOverlay({ icon: 'download', title: 'Connecting to peers…', text: 'Fetching the torrent details from other people sharing it. This can take a little while.', actions: [] });
  const progress = (inf) => {
    if (my !== tLoad) return;
    const bits = [];
    if (inf.peers != null) bits.push(`${inf.peers} peer${inf.peers === 1 ? '' : 's'}`);
    if (inf.down) bits.push(tapi.fmtRate(inf.down));
    setTorrentStatus(inf.has_metadata ? (S.ui.state === PLAYING ? 'Playing' : 'Buffering') : 'Looking for peers', bits.join(' · '));
    const c = els.overlay?.querySelector('p');
    if (c && !els.overlay.hidden && !inf.has_metadata) c.textContent = inf.no_peers ? 'No peers yet. Browsers only meet peers that use WebRTC, so some torrents never connect.' : (bits.length ? bits.join(' · ') : 'Looking for peers…');
  };
  try {
    await tapi.add({ magnet: t.magnet });
    const inf = await tapi.whenReady(t.hash, { onProgress: progress, timeout: 120000 });
    if (my !== tLoad) return;
    const file = inf.files.find((f) => f.index === t.file) || inf.files.find((f) => f.kind === 'video') || inf.files.find((f) => f.kind === 'audio') || inf.files[0];
    if (!file) throw new Error('This torrent has no files.');
    t.file = file.index;
    await tapi.want(t.hash, file.index, false);             // fetch the whole file behind the playhead, not just a buffer
    if (my !== tLoad) return;
    tCtl.info = inf;
    tCtl.file = file.index;
    {                                                         // now that the file list is known: a real title instead of "Torrent"
      const nm = file.name.replace(/\.[^.]+$/, '').replace(/[._]+/g, ' ').trim() || file.name;
      Object.assign(S.current, { title: nm, channel: inf.name || 'Torrent' });
      Object.assign(S.current.torrent, { name: inf.name || '', size: file.size, magnet: inf.magnet || t.magnet });
      updateHistoryMeta(S.current.id, { title: nm, channel: S.current.channel });
      persistCurrent();
      emit('current', S.current);
    }
    attachSubtitles(inf.files.filter((f) => f.subtitle), my);
    const url = await tapi.streamUrl(t.hash, file.index);
    if (my !== tLoad) return;
    clearOverlay();
    h5.load(url, { start, autoplay, duration: S.current?.duration || 0 });
    // the download progress shown next to the player: read from this device's own client, so it can be frequent
    tCtl.timer = setInterval(async () => {
      try {
        const cur = await tapi.info(t.hash);
        if (my !== tLoad || !tCtl) return;
        tCtl.info = cur;
        progress(cur);
        emit('torrent:info', cur);
      } catch { /* the torrent may be restarting; try again */ }
    }, 1000);
    // metadata may have found a duration we did not know yet
    setTimeout(() => { if (my === tLoad && !S.current.duration) { const d = h5.getDuration(); if (d > 0) { S.current.duration = Math.round(d); emit('current', S.current); } } }, 4000);
    stallTimer && clearTimeout(stallTimer);
  } catch (err) {
    if (my !== tLoad) return;
    showOverlay({
      icon: 'alert', title: err?.code === 'no_peers' ? 'No peers found' : "Couldn't start this torrent",
      text: err.message || 'The torrent could not be opened.',
      actions: [
        { label: 'Try again', primary: true, onClick: () => loadTorrent(item, { start, autoplay }) },
        ...(hasNext() ? [{ label: 'Skip', onClick: () => { clearOverlay(); playNext({ auto: true }); } }] : []),
      ],
    });
  }
}

/** Subtitle files of the torrent become <track>s (converted to WebVTT here, from the copy on this device). */
async function attachSubtitles(subs, my) {
  const v = els.video;
  if (!v) return;
  v.querySelectorAll('track').forEach((t) => t.remove());
  const picked = subs.filter((f) => f.size < 3_000_000).slice(0, 6);
  for (let i = 0; i < picked.length; i++) {
    const f = picked[i];
    let src;
    try { src = await tapi.subtitleUrl(tCtl?.id, f.index); } catch { continue; }
    if (my !== tLoad || !tCtl) { URL.revokeObjectURL(src); return; }
    tCtl.subUrls.push(src);
    const tr = document.createElement('track');
    tr.kind = 'subtitles';
    tr.label = f.name.replace(/\.[^.]+$/, '').slice(-40);
    tr.srclang = (/\b([a-z]{2})\b\.(srt|vtt)$/i.exec(f.name) || [])[1] || 'en';
    tr.src = src;
    tr.default = i === 0 && S.settings.subtitles !== false;
    v.append(tr);
  }
  emit('torrent:subs', picked);
}

/** The browser cannot decode this file (HEVC, AC3 audio, AVI ...). It stays on the device: offer to save it for a desktop player. */
function onH5Error(e) {
  if (!tCtl || !isTorrent(S.current)) return;
  const t = S.current.torrent;
  if (e.data === 'unsupported') {
    showOverlay({ icon: 'alert', title: "This browser can't play this file", text: 'Its video or audio format is not supported here. It is on your device, so you can save it and open it in a desktop player such as VLC.',
      actions: [{ label: 'Save to device', primary: true, onClick: async () => { try { const { saveFile } = await import('./devdl.js'); await saveFile({ hash: t.hash, file: t.file, name: tCtl?.info?.files?.find((f) => f.index === t.file)?.name || 'video', size: t.size, magnet: t.magnet }); clearOverlay(); } catch (err) { toast(err.message || 'Could not save it.'); } } }] });
  } else {
    toast('The torrent is slow or has stalled. It keeps trying in the background.', { timeout: 3500 });
  }
}

// ------------------------------------------------------------ closing the player --
/**
 * The miniplayer's X, the way YouTube and every music player does it: stop whatever is playing and empty the player
 * (current video / track, the queue, the playlist being played through). Undo brings it all back, paused.
 *
 * Inside a Watch Together room the video and the queue belong to everybody, so closing only stops it for *you*:
 * the shared queue is left alone, and "Rejoin" puts you back on the room's video.
 */
export function closePlayer() {
  const inRoom = hooks.active();
  if (!S.current?.id && !S.native) { saveSettings({ miniHidden: true }); syncShell(); return false; }
  flushPosition();
  const snap = {
    current: S.current ? { ...S.current } : null, pos: S.ui.time || 0,
    queue: inRoom ? null : S.queue.slice(), queueCur: S.queueCur, ctx: S.ctx, native: S.native, back: S.back.slice(),
  };

  // 1) nothing may start playing behind our back: pending loads, torrent connections, retry / skip timers
  bgHooks.reset();
  tLoad++;
  pendingLoad = null;
  clearTimeout(stallTimer); clearInterval(skipTimer); clearTimeout(relatedTimer);
  if (inRoom) hooks.detach?.();                       // before the player reports "paused": that must not pause the room

  // 2) silence every engine
  try { if (ytReady) ytPlayer.stopVideo(); } catch { /* ignore */ }
  try { h5?.unload(); } catch { /* ignore */ }
  try { ext?.unload(); } catch { /* ignore */ }
  stopTorrentWatch();
  emit('torrent:status', { text: '', sub: '', ctl: null });
  useEngine('yt');
  clearOverlay();

  // 3) empty the player
  S.current = null; S.native = null; S.ctx = null; S.back = []; S.queueCur = null;
  S.related = { for: null, items: [] };
  S.ui.state = -1; S.ui.time = 0; S.ui.dur = 0; S.ui.pip = false;
  rateAppliedFor = null;
  persistCurrent();
  persistCtx();
  if (!inRoom) queue.clear();
  emit('current', null);
  emit('ctx');
  emit('related');
  emit('player:state', -1);
  emit('pip', false);
  updateMediaSession();
  if (S.ui.route === 'watch') navigate(S.ui.lastPage && !/^\/(watch|play|torrents\/watch)/.test(S.ui.lastPage) ? S.ui.lastPage : '/', { replace: true });
  syncShell();

  toast(inRoom ? 'Stopped for you. The room keeps playing.' : (snap.queue?.length ? 'Player closed and queue cleared' : 'Player closed'), {
    timeout: 7000,
    action: {
      label: inRoom ? 'Rejoin' : 'Undo',
      onClick: () => {
        if (inRoom) { hooks.reattach?.(); return; }
        if (snap.ctx && !snap.ctx.native) setCtx(snap.ctx);
        S.back = snap.back;
        if (snap.current) playItem(snap.current, { start: snap.pos || null, autoplay: false, force: true, keepCtx: true });
        if (snap.queue?.length) { queue.restore(snap.queue); S.queueCur = snap.queueCur; emit('queue'); }
      },
    },
  });
  return true;
}

// ----------------------------------------------------------------- the shell --
const isNarrow = () => window.matchMedia('(max-width: 1000px)').matches;

/** The id of the playing list when it is a real YouTube playlist (our own lists, such as "all songs of an artist", have ids like ``mu:…`` that must not go into a URL). */
export const ytListId = () => (S.ctx && !S.ctx.native && /^[\w-]{2,80}$/.test(String(S.ctx.id || '')) ? S.ctx.id : null);

/** Route of the watch page for whatever is playing right now. */
export function currentWatchHref() {
  const c = S.current;
  if (!c?.id) return null;
  if (isTorrent(c)) return href(routes.torrents('watch', c.torrent.hash, c.torrent.file));
  if (isLink(c)) return href(routes.play(c.link.url, c.id));
  return href(routes.watch({
    id: c.id, list: ytListId(), index: ytListId() && S.ctx.index >= 0 ? S.ctx.index + 1 : null,
  }));
}

/** Leave the miniplayer and go to the full watch page. */
export function openWatchPage() {
  const to = currentWatchHref();
  if (!to) return;
  S.ui.pip = false;
  emit('pip', false);
  if (S.settings.miniHidden) saveSettings({ miniHidden: false });
  navigate(to);
}

/**
 * Miniplayer ("picture in picture") toggle - the button in the player bar, the button on the watch page and
 * the `i` key all end up here.
 *   - on the watch page the player floats into the corner while the page stays exactly where it is;
 *   - on every other page the player is already a floating miniplayer, so it goes back to the full view
 *     (or reappears if it had been hidden).
 */
export function togglePip(force) {
  if (!S.current?.id && !S.native) { toast('Start a video first, then pop it out with the miniplayer.', { timeout: 2500 }); return; }
  if (S.ui.route === 'watch') {
    if (force === false) return;                // already the full view
    // Turning the miniplayer on takes the whole watch page away: the player floats in the corner and the page that
    // was open before (search results, home, a channel ...) comes back. The video itself is never reloaded.
    S.ui.pip = true;
    if (S.settings.miniHidden) saveSettings({ miniHidden: false });
    emit('pip', true);
    navigate(S.ui.lastPage && !/^\/(watch|play)/.test(S.ui.lastPage) ? S.ui.lastPage : '/');
    return;
  }
  if (S.settings.miniHidden) { saveSettings({ miniHidden: false }); syncShell(); return; }
  if (force === true) return;                 // already floating
  openWatchPage();
}

export const isPip = () => !!S.ui.pip;

/** Position the single persistent player: over the watch-page slot, or as a floating mini player. */
export function syncShell() {
  const shell = els.shell;
  if (!shell || document.fullscreenElement || S.ui.dragging) return;
  shell.classList.toggle('empty', !S.current);
  const slot = S.ui.route === 'watch' && !S.ui.pip ? $('#playerSlot') : null;
  if (S.ui.route === 'watch' && !S.ui.pip && !slot) return;          // the page is still being built
  if (slot) {
    const rect = slot.getBoundingClientRect();
    shell.dataset.mode = 'watch';
    shell.classList.toggle('is-short', slot.classList.contains('short'));
    if (isNarrow()) {                                   // pinned under the header while the page scrolls (like mobile YouTube)
      const top = $('#topbar')?.offsetHeight || 56;
      Object.assign(shell.style, { position: 'fixed', top: `${top}px`, left: `${rect.left}px`, width: `${rect.width}px`, height: `${rect.height}px`, right: 'auto', bottom: 'auto' });
    } else {
      Object.assign(shell.style, { position: 'absolute', top: `${rect.top + window.scrollY}px`, left: `${rect.left + window.scrollX}px`, width: `${rect.width}px`, height: `${rect.height}px`, right: 'auto', bottom: 'auto' });
    }
  } else {
    shell.dataset.mode = S.settings.miniHidden || !S.current ? 'hidden' : 'mini';
    shell.dataset.corner = ['tl', 'tr', 'bl', 'br'].includes(S.settings.miniCorner) ? S.settings.miniCorner : 'br';
    shell.classList.remove('is-short');
    Object.assign(shell.style, { position: '', top: '', left: '', width: '', height: '', right: '', bottom: '' });
  }
}

// -------------------------------------------------------------- media session --
function updateMediaSession() {
  if (!('mediaSession' in navigator)) return;
  if (!S.current?.id) { try { navigator.mediaSession.metadata = null; navigator.mediaSession.playbackState = 'none'; } catch { /* ignore */ } return; }
  try {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: S.current.title || 'YouTube video', artist: S.current.channel || '',
      artwork: isTorrent(S.current) || (isLink(S.current) && !S.current.thumbnail) ? [] : S.current.music && S.current.thumbnail ? [{ src: S.current.thumbnail, sizes: '320x320' }] : [{ src: S.current.thumbnail || thumbFor(S.current.id), sizes: '320x180', type: 'image/jpeg' }],
    });
  } catch { /* ignore */ }
}

function bindMediaSession() {
  if (!('mediaSession' in navigator)) return;
  const set = (name, fn) => { try { navigator.mediaSession.setActionHandler(name, fn); } catch { /* unsupported */ } };
  set('play', play);
  set('pause', pause);
  set('previoustrack', playPrev);
  set('nexttrack', () => playNext());
  set('seekbackward', () => seekBy(-10));
  set('seekforward', () => seekBy(10));
  set('seekto', (d) => { if (d.seekTime != null) seekTo(d.seekTime); });
  on('current', updateMediaSession);
}

export { PLAYING, PAUSED, ENDED, BUFFERING, CUED, uid, isTorrent, isLink };
