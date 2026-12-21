// Players for links that are not YouTube: Spotify, SoundCloud, Vimeo, Twitch and plain web pages.
//
// Every one of them is wrapped in the same YouTube-like API that h5.js (torrents) and spotify.js already speak, so the
// control bar, queue, miniplayer and Watch Together's sync engine work with it unchanged:
//   getPlayerState / getCurrentTime / getDuration / seekTo / playVideo / pauseVideo / setVolume ...
// States follow YouTube's numbers: -1 unstarted, 0 ended, 1 playing, 2 paused, 3 buffering, 5 cued.
//
// What a provider's embed cannot do is honest about it: web pages and Twitch clips have no play/pause/seek, so they get
// a "stopwatch" (the room keeps one shared clock, nothing more) and `controllable` is false.
import { createSpotify } from './spotify.js';
import { S } from './state.js';

const scripts = new Map();
/** Load a provider's own API script once. Rejects (so the UI can say so) when a firewall or ad-blocker stops it. */
export function loadScript(src, ready) {
  if (ready()) return Promise.resolve();
  if (scripts.has(src)) return scripts.get(src);
  const p = new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = src;
    s.async = true;
    s.onload = () => (ready() ? resolve() : reject(new Error('missing')));
    s.onerror = () => { scripts.delete(src); reject(new Error('blocked')); };
    document.head.append(s);
    setTimeout(() => { if (!ready()) { scripts.delete(src); reject(new Error('timeout')); } }, 15000);
  });
  scripts.set(src, p);
  return p;
}

function frame(src, { allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture', title = 'Embedded player', sandbox = null } = {}) {
  const f = document.createElement('iframe');
  f.src = src;
  f.allow = allow;
  f.title = title;
  f.referrerPolicy = 'strict-origin-when-cross-origin';
  f.setAttribute('allowfullscreen', '');
  if (sandbox) f.setAttribute('sandbox', sandbox);
  f.style.cssText = 'width:100%;height:100%;border:0;display:block;background:#000';
  return f;
}

// ------------------------------------------------------------------ drivers --
// A driver is `(host, item, { start, autoplay }, cb) => Promise<handle>`. cb: { state(n), time(pos, dur), error(kind) }.
// handle: { play, pause, seek(sec), unload, time?(), setVolume?(0-100), setRate?(r), controllable }.

const drivers = {
  async soundcloud(host, item, { start, autoplay }, cb) {
    await loadScript('https://w.soundcloud.com/player/api.js', () => !!window.SC?.Widget);
    const q = new URLSearchParams({ url: item.link.url, auto_play: 'false', hide_related: 'true', show_comments: 'false', show_user: 'true', visual: 'true' });
    const f = frame(`https://w.soundcloud.com/player/?${q}`, { allow: 'autoplay', title: 'SoundCloud player' });
    host.replaceChildren(f);
    const w = window.SC.Widget(f);
    const E = window.SC.Widget.Events;
    const isSet = /\/sets\//.test(item.link.url);
    let endTimer = null;
    let lastPos = 0;
    w.bind(E.READY, () => {
      w.getDuration((ms) => { if (ms > 0) cb.time(0, ms / 1000); });
      if (start > 0) w.seekTo(start * 1000);
      if (autoplay) w.play(); else cb.state(5);
    });
    w.bind(E.PLAY, () => { clearTimeout(endTimer); cb.state(1); });
    w.bind(E.PAUSE, () => { if (!endTimer) cb.state(2); });
    w.bind(E.PLAY_PROGRESS, (e) => { lastPos = (e.currentPosition || 0) / 1000; cb.time(lastPos, 0); });
    w.bind(E.FINISH, () => {
      // a set plays its tracks one after another: only when nothing starts within a moment is the whole thing over
      if (!isSet) { cb.state(0); return; }
      endTimer = setTimeout(() => { endTimer = null; cb.state(0); }, 2500);
    });
    w.bind(E.ERROR, () => cb.error('failed'));
    return {
      controllable: true,
      play: () => w.play(), pause: () => w.pause(), seek: (s) => w.seekTo(s * 1000),
      setVolume: (v) => w.setVolume(v), unload: () => { clearTimeout(endTimer); try { w.pause(); } catch { /* ignore */ } host.replaceChildren(); },
    };
  },

  async vimeo(host, item, { start, autoplay }, cb) {
    await loadScript('https://player.vimeo.com/api/player.js', () => !!window.Vimeo?.Player);
    const [id, hash] = item.link.ref.split('/');
    const q = new URLSearchParams({ dnt: '1', playsinline: '1', ...(hash ? { h: hash } : {}) });
    const f = frame(`https://player.vimeo.com/video/${encodeURIComponent(id)}?${q}`, { title: 'Vimeo player' });
    host.replaceChildren(f);
    const p = new window.Vimeo.Player(f);
    p.on('loaded', () => {
      p.getDuration().then((d) => cb.time(0, d)).catch(() => {});
      if (start > 0) p.setCurrentTime(start).catch(() => {});
      if (autoplay) p.play().catch(() => cb.error('autoplay')); else cb.state(5);
    });
    p.on('play', () => cb.state(1));
    p.on('playing', () => cb.state(1));
    p.on('pause', () => cb.state(2));
    p.on('bufferstart', () => cb.state(3));
    p.on('bufferend', () => cb.state(1));
    p.on('ended', () => cb.state(0));
    p.on('timeupdate', (d) => cb.time(d.seconds, d.duration));
    p.on('error', (e) => cb.error(e?.name === 'PrivacyError' || e?.name === 'NotFoundError' ? 'unavailable' : 'failed'));
    return {
      controllable: true,
      play: () => p.play().catch(() => cb.error('autoplay')), pause: () => p.pause().catch(() => {}), seek: (s) => p.setCurrentTime(s).catch(() => {}),
      setVolume: (v) => p.setVolume(v / 100).catch(() => {}), setRate: (r) => p.setPlaybackRate(r).catch(() => {}),
      unload: () => { try { p.destroy(); } catch { /* ignore */ } host.replaceChildren(); },
    };
  },

  async twitch(host, item, { start, autoplay }, cb) {
    const parent = location.hostname || 'localhost';
    const [kind, ref] = item.link.ref.split(':');
    if (kind === 'clip') {                                                   // clips have no player API: shown, but not controllable
      host.replaceChildren(frame(`https://clips.twitch.tv/embed?clip=${encodeURIComponent(ref)}&parent=${encodeURIComponent(parent)}&autoplay=${autoplay ? 'true' : 'false'}`, { title: 'Twitch clip' }));
      return staticHandle(host, cb, autoplay, start);
    }
    await loadScript('https://player.twitch.tv/js/embed/v1.js', () => !!window.Twitch?.Player);
    const mount = document.createElement('div');
    mount.style.cssText = 'width:100%;height:100%';
    host.replaceChildren(mount);
    const opts = { width: '100%', height: '100%', parent: [parent], autoplay: !!autoplay, muted: false, ...(kind === 'channel' ? { channel: ref } : { video: `v${ref}`, time: start > 0 ? `${Math.floor(start)}s` : undefined }) };
    const t = new window.Twitch.Player(mount, opts);
    const E = window.Twitch.Player;
    t.addEventListener(E.READY, () => { if (!autoplay) cb.state(5); });
    t.addEventListener(E.PLAYING, () => cb.state(1));
    t.addEventListener(E.PLAY, () => cb.state(1));
    t.addEventListener(E.PAUSE, () => cb.state(2));
    t.addEventListener(E.ENDED, () => cb.state(0));
    t.addEventListener(E.OFFLINE, () => cb.error('offline'));
    const tick = setInterval(() => { try { cb.time(t.getCurrentTime() || 0, kind === 'video' ? t.getDuration() || 0 : 0); } catch { /* not ready */ } }, 500);
    return {
      controllable: true, live: kind === 'channel',
      play: () => t.play(), pause: () => t.pause(), seek: (s) => { if (kind === 'video') t.seek(s); },
      time: () => { try { return t.getCurrentTime() || 0; } catch { return 0; } },
      setVolume: (v) => t.setVolume(v / 100),
      unload: () => { clearInterval(tick); try { t.pause(); } catch { /* ignore */ } host.replaceChildren(); },
    };
  },

  async web(host, item, { start, autoplay }, cb) {
    if (!item.link.embeddable) { cb.error('not_embeddable'); return staticHandle(host, cb, false, 0); }
    // the page runs in a sandbox: it may use scripts, forms and popups, but is not treated as part of Couchside
    host.replaceChildren(frame(item.link.url, { allow: 'autoplay; fullscreen; clipboard-write', title: item.title || 'Web page', sandbox: 'allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-presentation' }));
    return staticHandle(host, cb, autoplay, start);
  },
};

/** For things that cannot be controlled: a clock that the room can share, so "playing" and "paused" still mean something. */
function staticHandle(host, cb, autoplay, start) {
  if (autoplay) cb.state(1); else cb.state(5);
  cb.time(start || 0, 0);
  return { controllable: false, play: () => cb.state(1), pause: () => cb.state(2), seek: (s) => cb.time(s, 0), unload: () => host.replaceChildren() };
}

/** Spotify keeps its own engine (spotify.js); this adapts it to the driver shape. */
function spotifyDriver(host, cb, hooks) {
  let sp = null;
  return async (item, { start, autoplay }) => {
    if (!sp) {
      sp = createSpotify(host, {
        onState: (e) => cb.state(e.data), onError: (k) => cb.error(k === 'blocked' ? 'blocked' : k === 'autoplay' ? 'autoplay' : 'failed'),
        onPreview: () => hooks.onPreview?.(), onMeta: ({ duration }) => cb.time(0, duration),
      });
    }
    const [type, id] = item.link.ref.split('/');
    await sp.load(`spotify:${type}:${id}`, { start, autoplay, kind: type });
    return {
      controllable: true,
      play: () => sp.playVideo(), pause: () => sp.pauseVideo(), seek: (s) => sp.seekTo(s), time: () => sp.getCurrentTime(),
      unload: () => { sp.unload(); sp = null; },
    };
  };
}

// ----------------------------------------------------------------- the wrapper --
/**
 * host: the element the embed lives in. hooks: onState({data}), onError(kind, item), onMeta({duration}), onPreview().
 * `load(item, {start, autoplay})` takes a normalised link item (see links.js).
 */
export function createExternal(host, hooks = {}) {
  const { onState = () => {}, onError = () => {}, onMeta = () => {} } = hooks;
  let handle = null;
  let state = -1;
  let pos = 0, dur = 0, stamp = 0;
  let seq = 0;
  let item = null;
  let volume = null;

  const set = (st) => {
    if (st === state) return;
    if (st === 1 || state === 1) { pos = api.getCurrentTime(); stamp = Date.now(); }       // keep the clock continuous across play / pause
    state = st;
    onState({ data: st });
  };

  const api = {
    isExternal: true,
    get controllable() { return !!handle?.controllable; },
    get live() { return !!handle?.live; },
    provider: () => item?.link?.provider || null,

    async load(it, { start = 0, autoplay = true } = {}) {
      const mine = ++seq;
      api.unload(true);
      item = it;
      pos = start || 0; dur = it.duration || 0; stamp = Date.now(); state = -1;
      onState({ data: -1 });
      const cb = {
        state: (n) => { if (mine === seq) set(n); },
        time: (p, d) => {
          if (mine !== seq) return;
          if (p != null) { pos = p; stamp = Date.now(); }
          if (d > 0 && Math.abs(d - dur) > 0.5) { dur = d; onMeta({ duration: d }); }
        },
        error: (kind) => { if (mine === seq) onError(kind, it); },
      };
      const provider = it.link?.provider;
      try {
        let h;
        if (provider === 'spotify') h = await spotifyDriver(host, cb, hooks)(it, { start, autoplay });
        else if (drivers[provider]) h = await drivers[provider](host, it, { start, autoplay }, cb);
        else throw new Error('unsupported');
        if (mine !== seq) { try { h.unload(); } catch { /* ignore */ } return; }
        handle = h;
        if (volume != null && h.setVolume) h.setVolume(volume);
      } catch (err) {
        if (mine === seq) onError(err?.message === 'blocked' || err?.message === 'timeout' ? 'blocked' : 'failed', it);
      }
    },
    unload(quiet = false) {
      seq += quiet ? 0 : 1;
      const h = handle;
      handle = null;
      try { h?.unload(); } catch { /* ignore */ }
      if (!quiet) { host.replaceChildren(); item = null; pos = 0; dur = 0; if (state !== -1) { state = -1; onState({ data: -1 }); } }
    },

    playVideo() { if (!handle) return; if (!handle.controllable) { set(1); return; } try { handle.play(); } catch { /* ignore */ } },
    pauseVideo() { if (!handle) return; if (!handle.controllable) { set(2); return; } try { handle.pause(); } catch { /* ignore */ } },
    stopVideo() { api.pauseVideo(); },
    seekTo(sec) {
      const s = Math.max(0, +sec || 0);
      pos = s; stamp = Date.now();
      try { handle?.seek(s); } catch { /* ignore */ }
    },
    getCurrentTime() {
      if (handle?.time && state === 1) { try { return handle.time(); } catch { /* fall through */ } }
      if (state === 1) return Math.min(dur || 1e9, pos + (Date.now() - stamp) / 1000);
      return pos;
    },
    getDuration() { return dur; },
    getPlayerState() { return state; },
    getVideoLoadedFraction() { return 0; },

    getVolume() { return volume ?? S.settings.volume; },
    setVolume(v) { volume = v; try { handle?.setVolume?.(v); } catch { /* ignore */ } },
    isMuted() { return !!S.settings.muted; },
    mute() {}, unMute() {},
    setPlaybackRate(r) { try { handle?.setRate?.(r); } catch { /* ignore */ } },
    getPlaybackRate() { return 1; },
    getAvailablePlaybackRates() { return handle?.setRate ? [0.5, 0.75, 1, 1.25, 1.5, 2] : [1]; },
    getVideoData() { return { video_id: '', title: '', author: '', isLive: !!handle?.live }; },
  };
  return api;
}
