// A stand-in for Spotify's embedded-player API (open.spotify.com/embed/iframe-api/v1) so the tests run offline.
// It mimics what the real one reports: 'ready', 'playback_update' {isPaused,isBuffering,duration,position} in ms,
// and a song that ends by stopping at the start.
(function () {
  const S = window.__sp = { controllers: [], duration: window.__SP_DURATION || 215000, log: [] };
  function make(el, opts, cb) {
    const ls = {};
    const c = {
      uri: opts.uri, paused: true, pos: 0, dur: S.duration, started: false, destroyed: false, blockAutoplay: false,
      addListener(ev, fn) { (ls[ev] ||= []).push(fn); },
      _emit(ev, data) { (ls[ev] || []).forEach((f) => f({ data })); },
      _update(extra) { c._emit('playback_update', Object.assign({ isPaused: c.paused, isBuffering: false, duration: c.dur, position: c.pos }, extra)); },
      loadUri(u) { S.log.push('loadUri ' + u); c.uri = u; c.pos = 0; c.paused = true; c.started = false; c.dur = S.duration; c.box.textContent = u; },
      play() { S.log.push('play ' + c.uri); if (c.blockAutoplay) { c._emit('autoplay_failed', {}); return; } c.paused = false; c.started = true; c._emit('playback_started', {}); c._update(); },
      resume() { S.log.push('resume'); c.paused = false; c._update(); },
      pause() { S.log.push('pause'); c.paused = true; c._update(); },
      togglePlay() { c.paused ? c.resume() : c.pause(); },
      seek(sec) { S.log.push('seek ' + sec); c.pos = sec * 1000; c._update(); },
      destroy() { S.log.push('destroy'); c.destroyed = true; clearInterval(c.timer); c.box.remove(); },
    };
    c.box = document.createElement('div');
    c.box.className = 'fake-spotify'; c.box.style.cssText = 'width:100%;height:100%;background:#121212;color:#1db954;font:12px monospace';
    c.box.textContent = opts.uri;
    el.append(c.box);
    c.timer = setInterval(() => {
      if (c.destroyed || c.paused) return;
      c.pos += 250;
      if (c.pos >= c.dur) { c.pos = 0; c.paused = true; c.started = false; c._update(); return; }   // ended: stops and rewinds
      c._update();
    }, 250);
    S.controllers.push(c);
    setTimeout(() => { c._emit('ready', {}); }, 30);
    cb(c);
  }
  S.finishSoon = () => { const c = S.controllers.filter((x) => !x.destroyed).pop(); if (c) c.pos = c.dur - 600; };
  setTimeout(() => window.onSpotifyIframeApiReady && window.onSpotifyIframeApiReady({ createController: make }), 10);
})();
