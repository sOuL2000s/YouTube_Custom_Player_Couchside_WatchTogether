// On-video controls for torrent playback (the HTML5 <video> engine). YouTube's own iframe draws its controls; a plain
// <video> draws none, so this file adds a proper player UI on top of it: tap to play / pause, double-tap to skip,
// a seek bar that shows what is buffered AND what the server has downloaded, volume, speed, subtitles (including
// your own .srt / .vtt file), audio track, playback mode, real picture-in-picture, miniplayer and fullscreen.
// It only calls the same player.js functions the rest of the app uses, so Watch Together stays in sync.
import { $, h, icon, fmtDuration } from './util.js';
import { S, on, saveSettings } from './state.js';
import {
  togglePlay, seekTo, seekBy, setVolume, toggleMute, toggleFullscreen, playNext, playPrev, setRate, availableRates, getYT, isH5,
  setTorrentMode, getTorrentCtl, togglePip, toggleNativePip, nativePipSupported, PLAYING, BUFFERING, PAUSED, ENDED,
} from './player.js';
import { toast } from './toast.js';
import * as T from './tapi.js';

let root, ui = {}, hideTimer = null, menuOpen = false, scrubbing = false, lastTap = { t: 0, x: 0 };
let net = { text: '', sub: '' };
let fileProg = 0;                                            // fraction of the playing file the server has downloaded
const SVG = (d, size = 24) => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('width', size); s.setAttribute('height', size); s.setAttribute('fill', 'none'); s.setAttribute('stroke', 'currentColor'); s.setAttribute('stroke-width', '2'); s.setAttribute('stroke-linecap', 'round'); s.setAttribute('stroke-linejoin', 'round'); s.classList.add('ic'); s.innerHTML = d; return s; };
const ICON_BACK10 = '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><text x="8" y="16" font-size="7.5" fill="currentColor" stroke="none" font-weight="700">10</text>';
const ICON_FWD10 = '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 4v5h-5"/><text x="8" y="16" font-size="7.5" fill="currentColor" stroke="none" font-weight="700">10</text>';
const ICON_PIP = '<rect x="2" y="4" width="20" height="16" rx="2"/><rect x="12" y="11" width="8" height="6" rx="1" fill="currentColor"/>';
const ICON_FS = '<path d="M8 3H5a2 2 0 0 0-2 2v3M16 3h3a2 2 0 0 1 2 2v3M8 21H5a2 2 0 0 1-2-2v-3M16 21h3a2 2 0 0 0 2-2v-3"/>';
const ICON_FS_EXIT = '<path d="M3 8h3a2 2 0 0 0 2-2V3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M21 16h-3a2 2 0 0 0-2 2v3"/>';
const ICON_CC = '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M10 10a2.2 2.2 0 1 0 0 4M17 10a2.2 2.2 0 1 0 0 4"/>';
const ICON_COG = '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>';

const video = () => $('#h5Video');
const active = () => isH5() && !!S.current?.torrent;

export function initH5Controls() {
  const frame = $('.player-frame');
  if (!frame || root) return;
  const btn = (cls, label, child, onClick) => h('button', { class: `h5-btn ${cls}`, type: 'button', 'aria-label': label, title: label, onClick: (e) => { e.stopPropagation(); poke(); onClick(e); } }, child);

  ui.title = h('div', { class: 'h5-title' });
  ui.net = h('div', { class: 'h5-net', hidden: true });
  ui.center = h('button', { class: 'h5-center', type: 'button', 'aria-label': 'Play / pause', onClick: (e) => { e.stopPropagation(); onCenter(); } }, icon('play', 44));
  ui.spin = h('div', { class: 'h5-spin', hidden: true, 'aria-hidden': 'true' });
  ui.seekDown = h('span', { class: 'h5-seek-dl' });
  ui.seekBuf = h('span', { class: 'h5-seek-buf' });
  ui.seekPlay = h('span', { class: 'h5-seek-play' });
  ui.seekThumb = h('span', { class: 'h5-seek-thumb' });
  ui.tip = h('span', { class: 'h5-tip', hidden: true });
  ui.seek = h('div', { class: 'h5-seek', role: 'slider', tabindex: '0', 'aria-label': 'Seek', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': '0' },
    h('div', { class: 'h5-seek-track' }, ui.seekDown, ui.seekBuf, ui.seekPlay), ui.seekThumb, ui.tip);

  ui.play = btn('', 'Play (k)', icon('play', 26), () => togglePlay());
  ui.prev = btn('h5-hide-s', 'Previous (Shift+P)', icon('prev', 22), () => playPrev());
  ui.next = btn('h5-hide-s', 'Next (Shift+N)', icon('next', 22), () => playNext());
  ui.back = btn('', 'Back 10 seconds (j)', SVG(ICON_BACK10, 24), () => seekBy(-10));
  ui.fwd = btn('', 'Forward 10 seconds (l)', SVG(ICON_FWD10, 24), () => seekBy(10));
  ui.mute = btn('', 'Mute (m)', icon('volume', 22), () => toggleMute());
  ui.vol = h('input', { class: 'h5-vol', type: 'range', min: '0', max: '100', value: '100', 'aria-label': 'Volume', onInput: (e) => { e.stopPropagation(); setVolume(+e.target.value); poke(); } });
  ui.time = h('span', { class: 'h5-time' }, '0:00 / 0:00');
  ui.speed = btn('h5-speed h5-hide-s', 'Playback speed', h('span', null, '1×'), () => openMenu('speed'));
  ui.subs = btn('', 'Subtitles', SVG(ICON_CC, 22), () => openMenu('subs'));
  ui.cog = btn('', 'Settings', SVG(ICON_COG, 22), () => openMenu('main'));
  ui.pip = btn('h5-hide-s', 'Picture in picture', SVG(ICON_PIP, 22), async () => { if (!(await toggleNativePip())) toast('Picture-in-picture is not available here. Try the miniplayer.', { timeout: 3000 }); });
  ui.mini = btn('h5-hide-s', 'Miniplayer (i)', icon('mini', 22), () => togglePip());
  ui.full = btn('', 'Fullscreen (f)', SVG(ICON_FS, 22), () => toggleFullscreen());
  ui.menu = h('div', { class: 'h5-menu', hidden: true, role: 'menu' });
  ui.file = h('input', { type: 'file', accept: '.srt,.vtt,text/vtt,application/x-subrip', hidden: true });
  ui.file.addEventListener('change', () => addSubtitleFile(ui.file.files?.[0]));

  ui.bottom = h('div', { class: 'h5-bottom' }, ui.seek,
    h('div', { class: 'h5-row' }, ui.play, ui.prev, ui.next, ui.back, ui.fwd, ui.mute, ui.vol, ui.time, h('span', { class: 'h5-spacer' }),
      ui.speed, ui.subs, ui.cog, ui.pip, ui.mini, ui.full));
  root = h('div', { id: 'h5Ctl', class: 'h5-ctl', hidden: true },
    h('div', { class: 'h5-top' }, ui.title, ui.net), ui.spin, ui.center, ui.bottom, ui.menu, ui.file);
  frame.append(root);

  bindSeek();
  bindSurface(frame);
  document.addEventListener('fullscreenchange', paintFs);
  document.addEventListener('webkitfullscreenchange', paintFs);
  document.addEventListener('pointerdown', (e) => { if (menuOpen && !e.target.closest('.h5-menu, .h5-speed, [aria-label="Subtitles"], [aria-label="Settings"]')) closeMenu(); }, true);
  window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && menuOpen) { e.stopPropagation(); closeMenu(); } }, true);

  on('tick', paint);
  on('current', paintTitle);
  on('settings', paintVolume);
  on('torrent:status', ({ text, sub }) => { net = { text, sub }; paintNet(); });
  on('torrent:info', (inf) => {
    const f = inf.files?.find((x) => x.index === S.current?.torrent?.file);
    if (f) { fileProg = f.progress || 0; ui.seekDown.style.width = `${Math.round(fileProg * 100)}%`; }
    const bits = [];
    if (inf.peers != null) bits.push(`${inf.peers} peer${inf.peers === 1 ? '' : 's'}`);
    if (inf.down) bits.push(`↓ ${T.fmtRate(inf.down)}`);
    net = { text: inf.state === 'finished' || inf.state === 'seeding' || fileProg >= 0.999 ? 'Downloaded' : 'Downloading', sub: bits.join(' · ') };
    paintNet();
  });
  const sync = () => { const on_ = active(); root.hidden = !on_; document.body.classList.toggle('h5-active', on_); if (on_) { paintTitle(); paintVolume(); poke(); } };
  new MutationObserver(sync).observe($('#playerShell'), { attributes: true, attributeFilter: ['data-engine'] });
  on('current', sync);
  sync();
}

// ------------------------------------------------------------------ visibility --
function poke() {
  if (!root) return;
  root.classList.add('show');
  clearTimeout(hideTimer);
  hideTimer = setTimeout(() => {
    const st = S.ui.state;
    if (menuOpen || scrubbing || (st !== PLAYING && st !== BUFFERING)) return;
    root.classList.remove('show');
  }, 3200);
}

function bindSurface(frame) {
  frame.addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse') poke(); });
  frame.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse' && !menuOpen && S.ui.state === PLAYING) { clearTimeout(hideTimer); hideTimer = setTimeout(() => root.classList.remove('show'), 600); } });
  frame.addEventListener('focusin', () => { if (active()) poke(); });
  // the video surface itself: click = play / pause (mouse), tap = show the controls (touch), double-tap = skip 10 s, double-click = fullscreen
  root.addEventListener('pointerup', (e) => {
    if (e.target !== root && !e.target.classList.contains('h5-top') && !e.target.classList.contains('h5-spin')) return;
    if (menuOpen) { closeMenu(); return; }
    const touch = e.pointerType !== 'mouse';
    const now = Date.now();
    const r = root.getBoundingClientRect();
    const third = (e.clientX - r.left) / r.width;
    if (touch && now - lastTap.t < 320 && Math.abs(e.clientX - lastTap.x) < 80) {
      lastTap = { t: 0, x: 0 };
      if (third < 0.35) { seekBy(-10); flash('−10 s', 'left'); }
      else if (third > 0.65) { seekBy(10); flash('+10 s', 'right'); }
      else toggleFullscreen();
      poke();
      return;
    }
    lastTap = { t: now, x: e.clientX };
    if (touch) {
      if (root.classList.contains('show')) { if (S.ui.state === PLAYING || S.ui.state === BUFFERING) { /* a second tap on a visible bar hides it */ root.classList.remove('show'); } else togglePlay(); }
      else poke();
    } else {
      clearTimeout(clickTimer);
      clickTimer = setTimeout(() => { togglePlay(); poke(); }, 220);       // wait to see whether it becomes a double-click
    }
  });
  root.addEventListener('dblclick', (e) => { if (e.target === root) { clearTimeout(clickTimer); toggleFullscreen(); } });
}
let clickTimer = null;

function onCenter() {
  togglePlay();
  poke();
}

function flash(text, side) {
  const n = h('div', { class: `h5-flash ${side}` }, text);
  root.append(n);
  setTimeout(() => n.remove(), 650);
}

// ------------------------------------------------------------------- seek bar --
function bindSeek() {
  const fracAt = (e) => { const r = ui.seek.getBoundingClientRect(); return Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)); };
  const dur = () => S.ui.dur || 0;
  const show = (f) => {
    ui.seekPlay.style.width = `${f * 100}%`;
    ui.seekThumb.style.left = `${f * 100}%`;
    ui.time.textContent = `${fmtDuration(f * dur())} / ${fmtDuration(dur())}`;
  };
  ui.seek.addEventListener('pointerdown', (e) => {
    if (!(dur() > 0)) return;
    e.stopPropagation();
    scrubbing = true;
    ui.seek.setPointerCapture(e.pointerId);
    ui.seek.classList.add('drag');
    show(fracAt(e));
    poke();
  });
  ui.seek.addEventListener('pointermove', (e) => {
    const f = fracAt(e);
    if (dur() > 0) {
      ui.tip.hidden = false;
      ui.tip.textContent = fmtDuration(f * dur());
      ui.tip.style.left = `${Math.min(100, Math.max(0, f * 100))}%`;
    }
    if (scrubbing) show(f);
  });
  ui.seek.addEventListener('pointerleave', () => { if (!scrubbing) ui.tip.hidden = true; });
  const end = (e) => {
    if (!scrubbing) return;
    scrubbing = false;
    ui.seek.classList.remove('drag');
    ui.tip.hidden = true;
    const f = fracAt(e);
    holdUntil = Date.now() + 2500; holdAt = f * dur();
    seekTo(f * dur());
    poke();
  };
  ui.seek.addEventListener('pointerup', end);
  ui.seek.addEventListener('pointercancel', end);
  ui.seek.addEventListener('keydown', (e) => {
    const step = { ArrowLeft: -5, ArrowRight: 5, ArrowDown: -5, ArrowUp: 5, PageDown: -30, PageUp: 30 }[e.key];
    if (step) { e.preventDefault(); e.stopPropagation(); seekBy(step); poke(); }
    else if (e.key === 'Home') { e.preventDefault(); e.stopPropagation(); seekTo(0); }
    else if (e.key === 'End' && dur()) { e.preventDefault(); e.stopPropagation(); seekTo(dur() - 1); }
  });
}
let holdUntil = 0, holdAt = 0;

// ---------------------------------------------------------------------- paint --
function paint({ state, time, dur }) {
  if (!root || root.hidden) return;
  const playing = state === PLAYING || state === BUFFERING;
  ui.play.replaceChildren(icon(playing ? 'pause' : 'play', 26));
  ui.play.title = ui.play.ariaLabel = playing ? 'Pause (k)' : 'Play (k)';
  ui.center.replaceChildren(icon(state === ENDED ? 'refresh' : 'play', 44));
  root.classList.toggle('is-playing', playing);
  root.classList.toggle('is-paused', !playing);
  ui.spin.hidden = state !== BUFFERING;
  if (!playing) root.classList.add('show');                               // paused: the controls stay
  if (scrubbing) return;
  let shown = time;
  if (Date.now() < holdUntil && Math.abs(time - holdAt) > 2) shown = holdAt; else holdUntil = 0;
  const f = dur > 0 ? Math.min(1, shown / dur) : 0;
  ui.seekPlay.style.width = `${f * 100}%`;
  ui.seekThumb.style.left = `${f * 100}%`;
  ui.seek.setAttribute('aria-valuenow', String(Math.round(f * 100)));
  ui.seek.setAttribute('aria-valuetext', `${fmtDuration(shown)} of ${fmtDuration(dur)}`);
  let buf = 0;
  try { buf = getYT().getVideoLoadedFraction?.() || 0; } catch { /* ignore */ }
  ui.seekBuf.style.width = `${Math.min(100, buf * 100)}%`;
  ui.time.textContent = `${fmtDuration(shown)} / ${dur > 0 ? fmtDuration(dur) : '--:--'}`;
  ui.speed.firstChild.textContent = `${S.settings.rate === 1 ? '1' : S.settings.rate}×`;
}

function paintTitle() { if (ui.title) ui.title.textContent = S.current?.title || ''; }
function paintVolume() {
  if (!ui.vol) return;
  const muted = S.settings.muted || S.settings.volume === 0;
  ui.vol.value = muted ? 0 : S.settings.volume;
  ui.vol.style.setProperty('--p', `${ui.vol.value}%`);
  ui.mute.replaceChildren(icon(muted ? 'mute' : S.settings.volume < 50 ? 'volumeLow' : 'volume', 22));
}
function paintNet() {
  if (!ui.net) return;
  const text = net.text && net.text !== 'Downloaded' ? net.text : '';
  ui.net.hidden = !(net.text || net.sub);
  ui.net.textContent = [net.text, net.sub].filter(Boolean).join(' · ');
  ui.net.classList.toggle('busy', !!text);
}
function paintFs() {
  const fs = !!(document.fullscreenElement || document.webkitFullscreenElement);
  ui.full.replaceChildren(SVG(fs ? ICON_FS_EXIT : ICON_FS, 22));
  ui.full.title = ui.full.ariaLabel = fs ? 'Exit fullscreen (f)' : 'Fullscreen (f)';
  root.classList.toggle('fs', fs);
  if (fs) { try { screen.orientation?.lock?.('landscape').catch(() => {}); } catch { /* optional */ } }
  else { try { screen.orientation?.unlock?.(); } catch { /* optional */ } }
}

// ----------------------------------------------------------------------- menus --
function textTracks() { return [...(video()?.textTracks || [])].filter((t) => t.kind === 'subtitles' || t.kind === 'captions'); }
function audioTracks() { return [...(video()?.audioTracks || [])]; }
const row = (label, value, onClick, { checked = false, chevron = false } = {}) =>
  h('button', { class: `h5-row-item${checked ? ' on' : ''}`, type: 'button', role: 'menuitem', onClick: (e) => { e.stopPropagation(); onClick(); } },
    checked ? icon('check', 16) : h('span', { class: 'h5-ico-gap' }), h('span', { class: 'h5-row-label' }, label), value != null && h('span', { class: 'h5-row-val' }, value), chevron && icon('chevronRight', 16));
const head = (title, back) => h('button', { class: 'h5-menu-head', type: 'button', onClick: (e) => { e.stopPropagation(); back(); } }, icon('chevronLeft', 18), title);

function openMenu(page) {
  menuOpen = true;
  ui.menu.hidden = false;
  root.classList.add('show', 'menu-open');
  clearTimeout(hideTimer);
  renderMenu(page);
}
function closeMenu() {
  menuOpen = false;
  if (ui.menu) ui.menu.hidden = true;
  root?.classList.remove('menu-open');
  poke();
}
function renderMenu(page) {
  const ctl = getTorrentCtl();
  const tracks = textTracks();
  const showing = tracks.find((t) => t.mode === 'showing');
  const at = audioTracks();
  const modeName = { native: 'Direct', remux: 'Compatibility', transcode: 'Convert (slow)' };
  let body;
  if (page === 'speed') {
    body = [head('Playback speed', () => renderMenu('main')), ...availableRates().map((r) => row(r === 1 ? 'Normal' : `${r}×`, null, () => { setRate(r); closeMenu(); }, { checked: S.settings.rate === r }))];
  } else if (page === 'subs') {
    body = [head('Subtitles', () => renderMenu('main')),
      row('Off', null, () => { tracks.forEach((t) => { t.mode = 'disabled'; }); saveSettings({ subtitles: false }); closeMenu(); }, { checked: !showing }),
      ...tracks.map((t, i) => row(t.label || `Track ${i + 1}`, t.language && t.language !== 'und' ? t.language : null, () => { tracks.forEach((x) => { x.mode = 'disabled'; }); t.mode = 'showing'; saveSettings({ subtitles: true }); closeMenu(); }, { checked: t === showing })),
      row('Add from a file…', null, () => { ui.file.click(); }, { chevron: false })];
  } else if (page === 'audio') {
    body = [head('Audio track', () => renderMenu('main')), ...at.map((t, i) => row(t.label || t.language || `Track ${i + 1}`, null, () => { at.forEach((x) => { x.enabled = x === t; }); closeMenu(); }, { checked: t.enabled }))];
  } else if (page === 'mode') {
    body = [head('Playback mode', () => renderMenu('main')),
      ...Object.entries(modeName).map(([k, label]) => row(label, null, () => { setTorrentMode(k); closeMenu(); }, { checked: (ctl?.mode || 'native') === k })),
      h('p', { class: 'h5-hint' }, 'Direct plays the file as it is. Compatibility repackages it on the server (fixes most MKV / AVI / HEVC problems). Convert re-encodes it, which is slow but plays anything.')];
  } else if (page === 'fit') {
    const cur = video()?.style.objectFit || 'contain';
    body = [head('Picture', () => renderMenu('main')), ...[['contain', 'Fit'], ['cover', 'Fill (crop)'], ['fill', 'Stretch']].map(([k, l]) => row(l, null, () => { video().style.objectFit = k; closeMenu(); }, { checked: cur === k }))];
  } else {
    body = [
      row('Playback speed', `${S.settings.rate === 1 ? 'Normal' : `${S.settings.rate}×`}`, () => renderMenu('speed'), { chevron: true }),
      row('Subtitles', showing ? (showing.label || 'On') : 'Off', () => renderMenu('subs'), { chevron: true }),
      at.length > 1 && row('Audio track', at.find((t) => t.enabled)?.label || '', () => renderMenu('audio'), { chevron: true }),
      row('Playback mode', modeName[ctl?.mode || 'native'], () => renderMenu('mode'), { chevron: true }),
      row('Picture', { contain: 'Fit', cover: 'Fill', fill: 'Stretch' }[video()?.style.objectFit || 'contain'], () => renderMenu('fit'), { chevron: true }),
    ].filter(Boolean);
  }
  ui.menu.replaceChildren(...body);
  ui.menu.querySelector('button')?.focus({ preventScroll: true });
}

// ------------------------------------------------------- your own subtitle file --
function srtToVtt(text) {
  const t = text.replace(/\r\n?/g, '\n').replace(/^\ufeff/, '');
  if (t.trimStart().startsWith('WEBVTT')) return t;
  return `WEBVTT\n\n${t.replace(/(\d\d:\d\d:\d\d),(\d{3})/g, '$1.$2')}`;
}
async function addSubtitleFile(file) {
  if (!file) return;
  try {
    const vtt = srtToVtt(await file.text());
    const url = URL.createObjectURL(new Blob([vtt], { type: 'text/vtt' }));
    const v = video();
    textTracks().forEach((t) => { t.mode = 'disabled'; });
    const tr = document.createElement('track');
    tr.kind = 'subtitles';
    tr.label = file.name.replace(/\.[^.]+$/, '').slice(-40);
    tr.srclang = 'und';
    tr.src = url;
    tr.default = true;
    v.append(tr);
    tr.addEventListener('load', () => { tr.track.mode = 'showing'; });
    setTimeout(() => { tr.track.mode = 'showing'; }, 100);
    saveSettings({ subtitles: true });
    toast(`Subtitles added: ${tr.label}`, { timeout: 2500 });
  } catch { toast('Could not read that subtitle file.'); }
  ui.file.value = '';
  closeMenu();
}
