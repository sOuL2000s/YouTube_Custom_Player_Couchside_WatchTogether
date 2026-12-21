// An HTML5 <video> element wearing the same API as the YouTube IFrame player.
//
// The rest of the app (player.js, the control bar, Watch Together's sync engine) only ever calls
// getPlayerState / getCurrentTime / seekTo / playVideo ... on "the player". Giving a <video> that exact
// surface means torrent playback gets the control bar, the miniplayer, the queue and synchronised
// watching with friends without any of that code knowing about torrents.
//
// States follow YouTube's numbering: -1 unstarted, 0 ended, 1 playing, 2 paused, 3 buffering, 5 cued.

export function createH5(video, { onState = () => {}, onRate = () => {}, onError = () => {} } = {}) {
  let src = null;             // current media URL
  let knownDuration = 0;
  let state = -1;
  let wantPlay = false;
  let stallTimer = null;
  let retries = 0;
  let cleanup = null;         // set while hls.js drives the element

  const set = (st) => { if (st !== state) { state = st; onState({ data: st }); } };

  video.playsInline = true;
  video.preload = 'auto';
  video.addEventListener('playing', () => { retries = 0; set(1); });
  video.addEventListener('pause', () => { if (!video.ended) set(wantPlay && !userPaused ? 3 : 2); });
  video.addEventListener('waiting', () => { if (!video.paused) set(3); });
  video.addEventListener('seeking', () => { if (!video.paused) set(3); });
  video.addEventListener('canplay', () => { if (video.paused && state === 3) set(2); });
  video.addEventListener('ended', () => set(0));
  video.addEventListener('loadedmetadata', () => { if (state === -1) set(5); });
  video.addEventListener('ratechange', () => onRate({ data: video.playbackRate }));
  video.addEventListener('error', () => {
    const code = video.error?.code || 0;
    // MEDIA_ERR_SRC_NOT_SUPPORTED / DECODE: the container or codec is not playable here -> the UI offers to save the file for a desktop player
    onError({ data: code === 4 || code === 3 ? 'unsupported' : 'network', code });
  });
  // a stalled download (no seeders yet) must look like buffering, never like a dead player
  video.addEventListener('stalled', () => { if (!video.paused) set(3); });

  let userPaused = false;
  const api = {
    isH5: true,
    video,

    /** url: the media URL; opts: { start, autoplay, duration } */
    load(url, { start = 0, autoplay = true, duration = 0, attach = null } = {}) {
      if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
      src = url;
      knownDuration = duration || 0;
      userPaused = false;
      wantPlay = !!autoplay;
      retries = 0;
      set(-1);
      if (attach) cleanup = attach(video) || null;          // e.g. hls.js for .m3u8 streams in browsers that cannot play them natively
      else { video.src = url; video.load(); }
      if (start > 0) {
        const jump = () => { try { video.currentTime = start; } catch { /* not seekable yet */ } };
        if (video.readyState >= 1) jump(); else video.addEventListener('loadedmetadata', jump, { once: true });
      }
      if (autoplay) api.playVideo();
    },
    unload() {
      if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
      try { video.pause(); } catch { /* ignore */ }
      video.removeAttribute('src');
      video.load();
      src = null; wantPlay = false;
      set(-1);
    },

    playVideo() {
      wantPlay = true; userPaused = false;
      const p = video.play();
      if (p && p.catch) p.catch(() => { /* autoplay blocked: player.js shows its "press play" card */ });
    },
    pauseVideo() { wantPlay = false; userPaused = true; video.pause(); set(2); },
    stopVideo() { api.pauseVideo(); },

    seekTo(sec) {
      try { video.currentTime = Math.max(0, +sec || 0); } catch { /* not seekable yet */ }
    },
    getCurrentTime() { return video.currentTime || 0; },
    getDuration() {
      const d = video.duration;
      if (isFinite(d) && d > 0) return d;
      return knownDuration || 0;
    },
    getPlayerState() { return state; },
    getVideoLoadedFraction() {
      const dur = api.getDuration();
      if (!dur || !video.buffered.length) return 0;
      return Math.min(1, video.buffered.end(video.buffered.length - 1) / dur);
    },

    getVolume() { return Math.round(video.volume * 100); },
    setVolume(v) { video.volume = Math.max(0, Math.min(1, v / 100)); },
    isMuted() { return video.muted; },
    mute() { video.muted = true; },
    unMute() { video.muted = false; },

    setPlaybackRate(r) { video.playbackRate = r; },
    getPlaybackRate() { return video.playbackRate; },
    getAvailablePlaybackRates() { return [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2]; },
    getVideoData() { return { video_id: '', title: '', author: '', isLive: false }; },
    getCurrentSrc() { return src; },
    setDuration(d) { if (d > 0) knownDuration = d; },
  };

  // network hiccup while streaming: nudge the element instead of leaving it frozen
  clearInterval(stallTimer);
  let lastT = -1, stuck = 0;
  stallTimer = setInterval(() => {
    if (!src || video.paused || video.ended) { stuck = 0; return; }
    if (Math.abs(video.currentTime - lastT) < 0.01) {
      stuck++;
      if (stuck === 12 && retries < 3 && !cleanup) {                // ~6 s without progress while "playing": reload at the same spot
        retries++;
        const at = api.getCurrentTime();
        const wp = wantPlay;
        video.src = src;
        video.load();
        video.addEventListener('loadedmetadata', () => { try { video.currentTime = at; } catch { /* ignore */ } }, { once: true });
        if (wp) api.playVideo();
        stuck = 0;
      }
    } else stuck = 0;
    lastT = video.currentTime;
  }, 500);

  return api;
}
