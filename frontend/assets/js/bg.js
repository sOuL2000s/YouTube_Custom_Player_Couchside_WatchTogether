// Background playback: keep songs and videos going when the app is minimised, the screen is locked or the tab is hidden,
// and give the phone's notification / lock-screen controls something real to talk to.
//
// What a web app can and cannot do (be honest about it, the browser decides in the end):
//  * Torrent video plays in a real <video> element. Browsers let that keep playing audio in the background, and allow a
//    true picture-in-picture window, which we open automatically when you leave the app (see autoPip below).
//  * YouTube plays in YouTube's own iframe. YouTube pauses it when the page is hidden (outside YouTube's own apps), and a
//    cross-origin iframe can never be turned into an OS picture-in-picture window. So for YouTube we do three things:
//      1. hold a silent, looping audio element while you listen. That makes Chrome / Android treat the page as a media
//         player: it is not frozen or throttled in the background, and the notification shows OUR title, artwork and
//         buttons (play, pause, next, previous, seek) instead of nothing;
//      2. when YouTube pauses itself because the page was hidden, press play again a few times, quietly (the pause is
//         never reported to a Watch Together room);
//      3. keep the Media Session (title, artwork, position, play state) up to date for lock screens and headsets.
//    On iPhone / iPad the system suspends YouTube's iframe in the background and nothing a page does changes that.
import { S, on } from './state.js';
import { bgHooks, getYT, isReady, isH5, pause, seekBy, seekTo, toggleNativePip, nativePipSupported, PLAYING, BUFFERING, ENDED } from './player.js';

const MAX_RESUMES = 10;               // per time the page is hidden; never fight the browser forever
const GRACE = 12000;                  // keep holding the audio session this long after playback stops by itself (next track loading ...)

let intent = 'pause';                 // what the person wants: 'play' | 'pause' (system pauses never change it)
let userPauseAt = 0;                  // a pause that we caused (lock screen, our buttons) within the last 2 s
let hiddenAt = 0;
let resumes = 0;
let resumeTimers = [];
let graceUntil = 0;
let keeper = null;
let keeperUrl = '';
let autoPipOn = false;
let lastPosState = 0;

const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const hasSession = () => 'mediaSession' in navigator;
const playingState = (st) => st === PLAYING || st === BUFFERING;
const wanted = () => intent === 'play' && !!S.current?.id;

// ----------------------------------------------------------- silent audio --
/** 10 s of silence as a WAV (Chrome ignores media shorter than 5 s when deciding to show media controls). */
function silentWavUrl() {
  const rate = 8000, n = rate * 10;
  const buf = new ArrayBuffer(44 + n);
  const v = new DataView(buf);
  const tag = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  tag(0, 'RIFF'); v.setUint32(4, 36 + n, true); tag(8, 'WAVE'); tag(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate, true); v.setUint16(32, 1, true); v.setUint16(34, 8, true);
  tag(36, 'data'); v.setUint32(40, n, true);
  new Uint8Array(buf, 44).fill(128);                         // 8-bit PCM: 128 is silence
  return URL.createObjectURL(new Blob([buf], { type: 'audio/wav' }));
}

function ensureKeeper() {
  if (keeper) return keeper;
  keeperUrl = silentWavUrl();
  keeper = new Audio(keeperUrl);
  keeper.loop = true;
  keeper.preload = 'auto';
  keeper.volume = 0.01;                                      // not zero: some engines treat a muted element as "not playing"
  keeper.setAttribute('playsinline', '');
  keeper.setAttribute('aria-hidden', 'true');
  keeper.dataset.role = 'background-keeper';
  return keeper;
}

/** The silent loop is for the YouTube iframe only: a torrent <video> is already a real media element, and iOS may let a
 *  second element interrupt the iframe, so there we stay out of the way. */
const keeperAllowed = () => !isIOS() && !isH5();

function hold(on) {
  if (on && !keeperAllowed()) on = false;
  if (!on && !keeper) return;
  const k = ensureKeeper();
  if (on) { if (k.paused) k.play().catch(() => { /* needs a tap first: unlocked below */ }); }
  else if (!k.paused) k.pause();
}

/** A browser only lets audio start after the person has touched the page once; do that "touch" for the keeper too. */
function unlockOnFirstGesture() {
  if (isIOS()) return;
  const unlock = () => {
    ['pointerdown', 'touchend', 'keydown'].forEach((e) => window.removeEventListener(e, unlock, true));
    if (!keeperAllowed()) return;
    const k = ensureKeeper();
    k.play().then(() => { if (!(wanted() && playingState(S.ui.state))) k.pause(); }).catch(() => {});
  };
  ['pointerdown', 'touchend', 'keydown'].forEach((e) => window.addEventListener(e, unlock, { capture: true, passive: true }));
}

// ------------------------------------------------------------ media session --
function setState(st) {
  if (!hasSession()) return;
  const next = !S.current?.id ? 'none' : playingState(st) ? 'playing' : 'paused';
  try { if (navigator.mediaSession.playbackState !== next) navigator.mediaSession.playbackState = next; } catch { /* ignore */ }
}

function setPosition() {
  if (!hasSession() || !navigator.mediaSession.setPositionState) return;
  const now = Date.now();
  if (now - lastPosState < 1000) return;
  lastPosState = now;
  const dur = S.ui.dur, pos = S.ui.time;
  try {
    if (!S.current?.id || S.ui.live || !(dur > 0) || !isFinite(dur)) { navigator.mediaSession.setPositionState(); return; }
    navigator.mediaSession.setPositionState({ duration: dur, playbackRate: S.settings.rate || 1, position: Math.max(0, Math.min(pos || 0, dur)) });
  } catch { /* out-of-range values are ignored by some engines and throw in others */ }
}

function bindSession() {
  if (!hasSession()) return;
  const set = (name, fn) => { try { navigator.mediaSession.setActionHandler(name, fn); } catch { /* not supported here */ } };
  set('stop', () => pause());
  set('seekbackward', (d) => seekBy(-(d?.seekOffset || 10)));
  set('seekforward', (d) => seekBy(d?.seekOffset || 10));
  set('seekto', (d) => { if (d?.seekTime != null) seekTo(d.seekTime); });
  // Chrome / Edge call this when you leave the app while a video plays: the page may open picture-in-picture without a tap
  set('enterpictureinpicture', () => { if (isH5() && !document.pictureInPictureElement) toggleNativePip(); });
}

// -------------------------------------------------- resume after a system pause --
function clearResume() { resumeTimers.forEach(clearTimeout); resumeTimers = []; }

function resumeNow() {
  if (!wanted() || !isReady() || isH5()) return;
  const st = S.ui.state;
  if (playingState(st) || st === ENDED) return;
  if (resumes >= MAX_RESUMES) return;
  resumes++;
  try { getYT().playVideo(); } catch { /* the player is busy */ }
}

/** After the page is hidden YouTube may pause a moment later; look a few times and press play if it did. */
function scheduleResume() {
  clearResume();
  if (isH5()) return;
  [200, 700, 1500, 3000, 6000, 12000].forEach((ms) => {
    resumeTimers.push(setTimeout(() => { if (document.hidden) resumeNow(); }, ms));
  });
}

// ------------------------------------------------------------------ pip --
/** Torrent video: leaving the app opens a real picture-in-picture window (where the browser allows it). */
async function autoPip() {
  if (!isH5() || !wanted() || !nativePipSupported() || document.pictureInPictureElement) return;
  const ok = await toggleNativePip().catch(() => false);
  autoPipOn = !!ok && !!document.pictureInPictureElement;
}
function leavePip() {
  if (autoPipOn && document.pictureInPictureElement) { try { document.exitPictureInPicture(); } catch { /* ignore */ } }
  autoPipOn = false;
}

// ------------------------------------------------------------------ main --
function onHidden() {
  hiddenAt = Date.now();
  resumes = 0;
  if (!wanted()) return;
  graceUntil = Date.now() + GRACE;
  hold(true);
  autoPip();
  scheduleResume();
}

function onVisible() {
  hiddenAt = 0;
  clearResume();
  leavePip();
  if (wanted() && !playingState(S.ui.state) && S.ui.state !== ENDED) setTimeout(resumeNow, 400);   // we may have failed while hidden
}

/** Decide what to do with the audio session on every tick (4 times a second). */
function reconcile(st) {
  setState(st);
  const holding = wanted() && (playingState(st) || Date.now() < graceUntil);
  hold(holding);
  setPosition();
}

export function initBackground() {
  // player.js asks us about every state change before telling the rest of the app
  bgHooks.userPlay = () => { intent = 'play'; userPauseAt = 0; };
  bgHooks.userPause = () => { intent = 'pause'; userPauseAt = Date.now(); clearResume(); hold(false); };
  bgHooks.reset = () => { intent = 'pause'; clearResume(); hold(false); setState(-1); };
  bgHooks.intercept = (st) => {
    if (playingState(st)) {
      if (st === PLAYING) { intent = 'play'; resumes = 0; }
      return false;
    }
    if (st === 2) {                                                        // PAUSED
      const forced = document.hidden || (hiddenAt && Date.now() - hiddenAt < 1500);
      if (forced && intent === 'play' && Date.now() - userPauseAt > 2000 && S.current?.id) {
        graceUntil = Date.now() + GRACE;
        resumeTimers.push(setTimeout(resumeNow, 150));
        return true;                                                       // swallow it: the room, the UI and the saved position never see a pause
      }
      if (!document.hidden) intent = 'pause';
    } else if (st === ENDED || st === -1) {
      graceUntil = Date.now() + GRACE;
    }
    return false;
  };

  bindSession();
  unlockOnFirstGesture();
  document.addEventListener('visibilitychange', () => (document.hidden ? onHidden() : onVisible()));
  window.addEventListener('pagehide', () => { if (!wanted()) hold(false); });
  on('tick', ({ state }) => reconcile(state));
  on('current', () => { if (!S.current?.id) { intent = 'pause'; hold(false); } setState(S.ui.state); });
  // the YouTube iframe must be allowed to use picture-in-picture / autoplay when the person starts it
  on('player:ready', () => {
    try {
      const f = getYT()?.getIframe?.();
      if (f) f.setAttribute('allow', 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share; fullscreen');
    } catch { /* ignore */ }
  });
}

