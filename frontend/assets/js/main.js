// App entry: wires router, views, player shell, sidebar, theme and keyboard shortcuts.
import { $, $$, h, icon, setIcon, clear, debounce, store } from './util.js';
import { S, on, emit, loadPersisted, saveSettings, requestPersistentStorage } from './state.js';
import { onRoute, startRouter, importLocationPath } from './router.js';
import { ensureBackend } from './api.js';
import { VIEWS } from './views.js';
import { initPlayer, syncShell, togglePlay, seekBy, setVolume, toggleMute, toggleFullscreen, playNext, playPrev, getYT, isReady, seekTo, playItem, togglePip, openWatchPage, closePlayer } from './player.js';
import { initControls, toggleQueue } from './controls.js';
import { initH5Controls } from './h5ctl.js';
import { openBackupDialog } from './backup.js';
import { initSearch, focusSearch, setSearchText } from './search.js';
import { initWakeup } from './wakeup.js';
import { initMini } from './mini.js';
import { initPWA } from './pwa.js';
import { initBackground } from './bg.js';
import { initRoomUI, openRoomDialog, closeDrawer as closeRoomDrawer } from './roomui.js';
import { initCallUI, callKey } from './callui.js';
import { closeMenu } from './ui.js';
import { openLinkDialog } from './links.js';
import { initTaste } from './taste.js';
import { initLyricsUI } from './lyricsui.js';

let cleanup = null;
let renderSeq = 0;

// ------------------------------------------------------------------ theme --
function applyTheme() {
  const t = S.settings.theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = t;
  setIcon($('#btnTheme'), t === 'dark' ? 'sun' : 'moon', 20);
  $('#btnTheme').setAttribute('aria-label', t === 'dark' ? 'Switch to light theme' : 'Switch to dark theme');
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', t === 'dark' ? '#0f0f0f' : '#f1ecfa');
}

// Navigation layout: 'full' (wide screens, pushes the page), 'rail' (icons only; opening it overlays the page),
// 'drawer' (phones: hidden until opened). The user's expand/collapse choice only matters on wide screens.
const NAV_WIDE = 1280, NAV_PHONE = 700;
function navMode() {
  const w = window.innerWidth;
  if (w <= NAV_PHONE) return 'drawer';
  if (w < NAV_WIDE) return 'rail';
  return S.settings.sidebar ? 'full' : 'rail';
}
function applySidebar() {
  document.body.classList.toggle('sidebar-collapsed', !S.settings.sidebar);
  const mode = navMode();
  if (document.body.dataset.nav !== mode) document.body.classList.remove('sidebar-open');
  document.body.dataset.nav = mode;
}

// ----------------------------------------------------------------- routes --
function renderRoute(r) {
  closeMenu();
  cleanup?.();
  cleanup = null;
  const watching = r.name === 'watch' || r.name === 'play' || (r.name === 'torrents' && r.segs[1] === 'watch') ; // a torrent player page behaves like a watch page
  S.ui.route = watching ? 'watch' : r.name;
  if (watching) S.ui.pip = false;                    // opening a watch page always shows the full player
  else { S.ui.pip = !!(S.current?.id || S.native); S.ui.lastPage = r.path || '/'; }   // where the miniplayer sends you back to
  const musicWatch = r.name === 'watch' && !!S.current?.music && S.current.id === r.params.v;      // a song's player page keeps you in Music mode
  const mode = r.name === 'torrents' ? 'torrent' : r.name === 'music' || musicWatch ? 'music' : 'yt';
  if (mode !== S.ui.mode) { S.ui.mode = mode; emit('mode', S.ui.mode); }
  if (S.settings.mode !== mode) saveSettings({ mode });
  document.body.dataset.mode = S.ui.mode;
  document.body.dataset.route = S.ui.route;
  emit('pip', S.ui.pip);
  const seq = ++renderSeq;
  const fn = VIEWS[r.name] || VIEWS.home;
  try {
    const out = fn(r);
    if (seq === renderSeq) cleanup = typeof out === 'function' ? out : null;
    else if (typeof out === 'function') out();
  } catch (err) {
    console.error(err);
    clear($('#view'));
    $('#view').append(h('div', { class: 'error-box' }, icon('alert', 40), h('h3', null, 'Something broke on this page'), h('p', null, String(err.message || err)), h('button', { class: 'btn btn-primary', onClick: () => location.reload() }, 'Reload')));
  }
  if (r.name === 'torrents' && r.segs[1] === 'search') setSearchText(r.segs.slice(2).join('/'));
  else if (r.name === 'music') setSearchText(r.segs[1] === 'search' ? r.segs.slice(2).join('/') : '');
  else if (r.name !== 'results') setSearchText('');
  else setSearchText(r.params.q || '');
  if (!watching && r.name !== 'channel') document.title = ({ home: 'Couchside – watch, talk and sketch together', results: `${r.params.q || ''} – Couchside`, history: 'History – Couchside', saved: 'Saved – Couchside', playlists: 'Playlists – Couchside', torrents: 'Torrents – Couchside', music: 'Music – Couchside', playlist: 'Playlist – Couchside', room: 'Join the room – Couchside' })[r.name] || 'Couchside';
  $$('.nav-item').forEach((a) => a.classList.toggle('active', a.dataset.route === r.name));
  window.scrollTo(0, 0);
  document.body.classList.remove('search-open', 'sidebar-open');
  requestAnimationFrame(syncShell);
}

// ------------------------------------------------------------------- init --
function init() {
  loadPersisted();
  store.del('ytp.dlJobs');                            // leftovers of the removed YouTube download tray
  $$('[data-icon]').forEach((el) => el.prepend(icon(el.dataset.icon, +el.dataset.size || 20)));
  applyTheme();
  applySidebar();
  requestPersistentStorage();

  initWakeup();
  initSearch();
  initPlayer();
  initH5Controls();
  initControls();
  initMini();
  initRoomUI();
  initCallUI();
  initTaste();
  initBackground();
  initPWA();
  initLyricsUI();

  // torrents live on this device: pick up unfinished downloads again once the app is idle, and say when one completes
  setTimeout(() => import('./btclient.js').then((m) => m.resumeKept()).catch(() => {}), 2500);
  on('torrent:done', ({ name }) => import('./toast.js').then((m) => m.toast(`Downloaded to this device: ${name || 'torrent'}`, { timeout: 5000 })));

  $('#btnTheme').addEventListener('click', () => { saveSettings({ theme: S.settings.theme === 'dark' ? 'light' : 'dark' }); applyTheme(); });
  $('#btnMenu').addEventListener('click', () => {
    if (window.innerWidth < NAV_WIDE) document.body.classList.toggle('sidebar-open');
    else { saveSettings({ sidebar: !S.settings.sidebar }); applySidebar(); }
  });
  $('#sbClose').addEventListener('click', () => document.body.classList.remove('sidebar-open'));
  window.addEventListener('resize', applySidebar, { passive: true });
  // swipe the open drawer / overlay towards the left edge to close it
  let sx = null, sy = 0;
  $('#sidebar').addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
  $('#sidebar').addEventListener('touchend', (e) => {
    if (sx == null) return;
    const dx = e.changedTouches[0].clientX - sx, dy = Math.abs(e.changedTouches[0].clientY - sy);
    sx = null; if (dx < -60 && dy < 50) document.body.classList.remove('sidebar-open');
  }, { passive: true });
  $('#scrim').addEventListener('click', () => document.body.classList.remove('sidebar-open'));
  $$('.nav-item').forEach((a) => a.addEventListener('click', () => document.body.classList.remove('sidebar-open')));
  $('#navQueue').addEventListener('click', (e) => { e.preventDefault(); toggleQueue(true); });
  $('#btnHelp').addEventListener('click', showHelp);
  $('#btnLink').addEventListener('click', () => openLinkDialog());
  $('#navHelp').addEventListener('click', () => { document.body.classList.remove('sidebar-open'); showHelp(); });
  $('#navTheme').addEventListener('click', () => { saveSettings({ theme: S.settings.theme === 'dark' ? 'light' : 'dark' }); applyTheme(); });
  $('#navBackup').addEventListener('click', () => { document.body.classList.remove('sidebar-open'); openBackupDialog(); });
  $('#btnSearchM').addEventListener('click', () => { document.body.classList.toggle('search-open'); focusSearch(); });

  // mini player controls (dragging / click-to-expand lives in mini.js)
  $('#miniClose').addEventListener('click', () => {
    if (S.ui.route === 'watch') togglePip(false);                         // popped out of the watch page: just put it back
    else closePlayer();                                                   // like YouTube: stop, and clear the player and the queue
  });
  $('#miniOpen').addEventListener('click', openWatchPage);
  $('#miniPlay').addEventListener('click', togglePlay);
  $('#btnRoom').addEventListener('click', () => openRoomDialog());
  on('tick', ({ state }) => setIcon($('#miniPlay'), state === 1 || state === 3 ? 'pause' : 'play', 20));
  on('current', () => { if (S.settings.miniHidden) saveSettings({ miniHidden: false }); syncShell(); });
  on('pip', () => { requestAnimationFrame(syncShell); });

  // keep the persistent player glued to the page
  const resync = debounce(syncShell, 0);
  window.addEventListener('resize', resync);
  window.addEventListener('scroll', () => { if (S.ui.route === 'watch') syncShell(); }, { passive: true });
  document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement) syncShell(); });
  new ResizeObserver(resync).observe(document.body);
  on('route:soft', () => requestAnimationFrame(syncShell));
  setInterval(() => { if (S.ui.route === 'watch') syncShell(); }, 600);          // cheap safety net for late layout shifts

  window.addEventListener('keydown', onKey);
  window.addEventListener('offline', () => import('./toast.js').then((m) => m.toast('You are offline')));

  onRoute((r) => renderRoute(r));
  importLocationPath();
  startRouter();
  ensureBackend();                                   // start waking the server immediately; also hides the lag later
  window.__app = { S, playItem, getYT, isReady, taste: import('./taste.js') };    // handy for debugging / tests
}

// -------------------------------------------------------------- shortcuts --
function typing(e) {
  const t = e.target;
  return t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && t.type !== 'range' && t.type !== 'checkbox');
}

function onKey(e) {
  if (document.body.classList.contains('board-open')) return;     // the whiteboard has its own keys
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === 'Escape') { closeHelp(); toggleQueue(false); closeRoomDrawer(); document.body.classList.remove('sidebar-open', 'search-open'); return; }
  if (typing(e)) return;
  const k = e.key.toLowerCase();                     // 'N' (Shift+N) must find the 'n' binding
  if (e.shiftKey && /^[a-z]$/.test(k) && k !== 'n' && k !== 'p') return;
  const hasVid = !!S.current?.id || !!S.native;
  const acts = {
    '/': () => focusSearch(),
    '?': showHelp,
    k: () => hasVid && togglePlay(),
    ' ': () => hasVid && togglePlay(),
    j: () => seekBy(-10), l: () => seekBy(10),
    arrowleft: () => seekBy(-5), arrowright: () => seekBy(5),
    arrowup: () => setVolume((S.settings.muted ? 0 : S.settings.volume) + 5),
    arrowdown: () => setVolume((S.settings.muted ? 0 : S.settings.volume) - 5),
    m: toggleMute, f: toggleFullscreen,
    i: () => togglePip(),
    n: () => e.shiftKey && playNext(), p: () => e.shiftKey && playPrev(),
    t: () => { saveSettings({ theater: !S.settings.theater }); document.querySelector('.watch')?.classList.toggle('theater', S.settings.theater); emit('route:soft'); },
    q: () => toggleQueue(),
    y: () => emit('lyrics:toggle'),
    s: () => saveSettings({ shuffle: !S.settings.shuffle }),
    r: () => saveSettings({ loop: { off: 'all', all: 'one', one: 'off' }[S.settings.loop] || 'off' }),
    w: () => openRoomDialog(),
    v: () => callKey('v'), c: () => callKey('c'), b: () => callKey('b'), g: () => callKey('g'), u: () => openLinkDialog(),
    '<': () => stepRate(-1), '>': () => stepRate(1),
  };
  const fn = acts[k];
  if (fn) {
    if (k === ' ' && e.target.closest?.('button, a, summary, select')) return;   // let Space press the focused control
    e.preventDefault();
    fn();
  } else if (/^[0-9]$/.test(e.key) && hasVid && isReady()) {
    try { const yt = getYT(); seekTo((yt.getDuration() || 0) * (+e.key / 10)); } catch { /* ignore */ }
  }
}

function stepRate(dir) {
  const rates = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
  const i = rates.findIndex((r) => r >= S.settings.rate - 0.001);
  const next = rates[Math.max(0, Math.min(rates.length - 1, (i < 0 ? 3 : i) + dir))];
  import('./player.js').then((m) => m.setRate(next));
  import('./toast.js').then((m) => m.toast(`Speed ${next}×`, { timeout: 1200 }));
}

// ------------------------------------------------------------------- help --
const KEYS = [
  ['/', 'Focus search'], ['k / Space', 'Play / pause'], ['j / l', 'Back / forward 10 s'], ['← / →', 'Back / forward 5 s'],
  ['↑ / ↓', 'Volume'], ['m', 'Mute'], ['f', 'Fullscreen'], ['i', 'Miniplayer on / off'], ['t', 'Theater mode'], ['0–9', 'Jump to 0–90 %'],
  ['Shift+N / Shift+P', 'Next / previous'], ['q', 'Queue'], ['s', 'Shuffle'], ['r', 'Cycle loop'], ['< / >', 'Playback speed'], ['w', 'Watch together room'], ['v', 'Microphone on / off (in a room)'], ['c', 'Camera on / off (in a room)'], ['b', 'Whiteboard (in a room)'], ['g', 'Games: chess, Connect Four… (in a room)'], ['u', 'Play a link: Spotify, SoundCloud, Vimeo, Twitch, any page'], ['?', 'This help'],
];
function showHelp() {
  const m = $('#modal');
  m.replaceChildren(h('div', { class: 'modal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Keyboard shortcuts' },
    h('div', { class: 'page-head' }, h('h2', null, 'Keyboard shortcuts'), h('button', { class: 'icon-btn', 'aria-label': 'Close', onClick: closeHelp }, icon('x', 20))),
    h('p', { class: 'muted' }, 'Paste any YouTube video, playlist, mix, channel, Shorts, live or youtu.be link — or just a video ID or @handle — into the search box.'),
    h('dl', { class: 'keys' }, KEYS.flatMap(([k, d]) => [h('dt', null, h('kbd', null, k)), h('dd', null, d)]))));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) closeHelp(); };
  m.querySelector('button')?.focus();
}
function closeHelp() { const m = $('#modal'); m.hidden = true; m.replaceChildren(); }

init();
