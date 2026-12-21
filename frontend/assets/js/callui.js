// What you see and press during a call: the control dock (mic, camera, screen, reactions, whiteboard, settings),
// the video tiles, the full-size view of a shared screen, flying emoji reactions and the device settings.
// The engines live in rtc.js (calls) and board.js (whiteboard); this file only draws and wires buttons.
import { h, icon } from './util.js';
import { on } from './state.js';
import { R, roomActive, sendReaction, iceHasRelay } from './room.js';
import {
  C, supports, toggleMic, toggleCam, toggleScreen, remoteStreams, localStreams, listDevices,
  chooseMic, chooseCam, chooseSpeaker, setCallVolume, enableSound, initRtc, reconnectAudio, peerInfo, connectionTest,
} from './rtc.js';
import { toggleBoard, openBoard, boardOpen, boardUnseen, initBoard } from './board.js';
import { toggleGames, gamesOpen, gamesUnseen, initGames } from './games.js';
import { toast } from './toast.js';

const EMOJI = ['👍', '❤️', '😂', '😮', '👏', '🔥', '🎉', '😢'];
const tiles = new Map();           // key -> tile
let ui = null;
let focusKey = null;
let prevScreens = new Map();       // mid -> was sharing
let minimized = false;
const dismissed = new Set();       // screens the person closed on purpose: not reopened until that share ends
let zoom = 1;                      // presentation zoom (1 = fit the window)
let focusMini = false;             // the presentation is docked to a corner

const me = () => R.members.find((m) => m.mid === R.mid);
const phone = () => window.matchMedia('(max-width: 700px)').matches;

// ------------------------------------------------------------------ build --
function build() {
  if (ui) return ui;
  const btn = (id, ic, label, onClick) => h('button', { id, class: 'call-btn', type: 'button', 'aria-label': label, title: label, onClick }, icon(ic, 22));
  const mic = btn('btnMic', 'mic', 'Turn microphone on (v)', toggleMic);
  const cam = btn('btnCam', 'video', 'Turn camera on (c)', toggleCam);
  const screen = btn('btnScreen', 'monitor', 'Share your screen', toggleScreen);
  const react = btn('btnReact', 'smile', 'Send a reaction', () => togglePop('react'));
  const board = btn('btnBoard', 'pencil', 'Whiteboard (b)', toggleBoard);
  const games = btn('btnGames', 'gamepad', 'Games (g)', toggleGames);
  const gamesDot = h('span', { class: 'badge-dot', hidden: true }, '•');
  games.append(gamesDot);
  const gear = btn('btnCallSettings', 'settings', 'Audio and video settings', () => togglePop('settings'));
  const unseen = h('span', { class: 'badge-dot', hidden: true }, '•');
  board.append(unseen);
  screen.hidden = !supports.screen();
  [mic, cam, screen, react, board, games, gear].forEach((b) => b.setAttribute('aria-pressed', 'false'));

  const reactPop = h('div', { class: 'call-pop react-pop', id: 'reactPop', hidden: true, role: 'menu', 'aria-label': 'Reactions' },
    ...EMOJI.map((e) => h('button', { class: 'emoji', type: 'button', role: 'menuitem', 'aria-label': `React ${e}`, onClick: () => { sendReaction(e); closePops(); } }, e)));

  const micSel = h('select', { class: 'field slim', 'aria-label': 'Microphone', onChange: (e) => chooseMic(e.target.value) });
  const camSel = h('select', { class: 'field slim', 'aria-label': 'Camera', onChange: (e) => chooseCam(e.target.value) });
  const spkSel = h('select', { class: 'field slim', 'aria-label': 'Speakers', onChange: (e) => chooseSpeaker(e.target.value) });
  const vol = h('input', { type: 'range', min: '0', max: '100', value: String(Math.round(C.volume * 100)), 'aria-label': 'Volume of everybody else', onInput: (e) => setCallVolume(+e.target.value / 100) });
  const meter = h('div', { class: 'meter', 'aria-hidden': 'true' }, h('i'));
  const diag = h('div', { class: 'call-diag', 'aria-live': 'polite' });
  const fixBtn = h('button', { class: 'btn', type: 'button', onClick: () => { reconnectAudio(); closePops(); } }, icon('refresh', 16), 'Reconnect audio');
  const testOut = h('div', { class: 'test-out', 'aria-live': 'polite' });
  const testBtn = h('button', { class: 'btn', type: 'button', onClick: async () => {
    testBtn.disabled = true; testOut.replaceChildren(h('div', { class: 'muted small' }, 'Testing this network…'));
    try {
      const lines = await connectionTest();
      testOut.replaceChildren(...lines.map((l) => h('div', { class: `diag-row${l.ok ? ' good' : ' bad'}` }, `${l.ok ? '✓' : '✗'} ${l.text}`)));
    } catch (err) { testOut.replaceChildren(h('div', { class: 'diag-row bad' }, `The test could not run: ${err?.message || err}`)); }
    testBtn.disabled = false;
  } }, icon('refresh', 16), 'Test my connection');
  const spkRow = h('label', { class: 'field-label' }, 'Speakers', spkSel);
  spkRow.hidden = !supports.sinkId();
  const settingsPop = h('div', { class: 'call-pop settings-pop', id: 'settingsPop', hidden: true, role: 'dialog', 'aria-label': 'Audio and video settings' },
    h('label', { class: 'field-label' }, 'Microphone', micSel),
    h('div', { class: 'meter-row' }, h('span', { class: 'muted small' }, 'Input level'), meter),
    h('label', { class: 'field-label' }, 'Camera', camSel),
    spkRow,
    h('label', { class: 'field-label' }, 'Volume of others', vol),
    h('div', { class: 'diag-box' }, h('strong', { class: 'small' }, 'Trouble hearing someone?'), diag, fixBtn, testBtn, testOut),
    h('p', { class: 'muted small' }, 'Tip: wear headphones to avoid echo, especially when you share your screen with sound.'));

  const sound = h('button', { class: 'sound-banner', type: 'button', hidden: true, onClick: () => enableSound() }, icon('volume', 18), 'Tap to hear everyone');
  const dock = h('div', { id: 'callDock', class: 'call-dock', hidden: true, role: 'toolbar', 'aria-label': 'Call controls' },
    sound, h('div', { class: 'dock-row' }, mic, cam, screen, react, board, games, gear), reactPop, settingsPop);

  const count = h('span', null, 'In call');
  const minBtn = h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Hide video tiles', title: 'Hide / show', onClick: () => setStageMin(!minimized) }, icon('chevronUp', 18));
  const list = h('div', { class: 'tile-list' });
  const stage = h('div', { id: 'callStage', class: 'call-stage', hidden: true, 'aria-label': 'People on the call' },
    h('div', { class: 'stage-head' }, count, minBtn), list);

  const fVideo = h('video', { class: 'focus-video', autoplay: true, playsinline: true });
  fVideo.muted = true; fVideo.playsInline = true;
  const fTitle = h('strong', { class: 'focus-name' }, '');
  const fRes = h('span', { class: 'focus-res muted small' }, '');
  const fTabs = h('div', { class: 'focus-tabs', hidden: true });
  const fb = (cls, label, ic, onClick) => h('button', { class: `icon-btn focus-btn ${cls}`, type: 'button', title: label, 'aria-label': label, onClick }, typeof ic === 'string' ? icon(ic, 20) : ic);
  const zoomOut = fb('', 'Zoom out', h('span', { class: 'zoom-sym' }, '−'), () => setZoom(zoom - 0.5));
  const zoomIn = fb('', 'Zoom in (to read small text)', h('span', { class: 'zoom-sym' }, '+'), () => setZoom(zoom + 0.5));
  const zoomLbl = h('button', { class: 'focus-zoom', type: 'button', title: 'Fit to window', onClick: () => setZoom(1) }, '100%');
  const pipBtn = fb('only-wide', 'Picture in picture', icon('mini', 20), async () => { try { if (document.pictureInPictureElement) await document.exitPictureInPicture(); else await fVideo.requestPictureInPicture(); } catch { toast('Picture-in-picture is not available here.', { timeout: 2500 }); } });
  const fsBtn = fb('', 'Full screen', 'expand', () => { const el = ui.focus; if (document.fullscreenElement) document.exitFullscreen(); else (el.requestFullscreen || el.webkitRequestFullscreen)?.call(el)?.catch?.(() => {}); });
  const dockBtn = fb('', 'Shrink to a corner while you do other things', 'chevronDown', () => setFocusMini(true));
  const closeBtn = fb('', 'Close', icon('x', 22), () => closeFocus(true));
  const focus = h('div', { id: 'callFocus', class: 'call-focus', hidden: true, role: 'dialog', 'aria-label': 'Shared screen' },
    h('div', { class: 'focus-top' }, h('span', { class: 'focus-live' }, icon('monitor', 16)), h('div', { class: 'focus-who' }, fTitle, fRes), fTabs, h('span', { class: 'spacer' }),
      h('div', { class: 'focus-zoombox' }, zoomOut, zoomLbl, zoomIn), pipBtn, fsBtn, dockBtn, closeBtn),
    h('div', { class: 'focus-stage' }, fVideo),
    h('button', { class: 'focus-expand', type: 'button', 'aria-label': 'Expand the shared screen', title: 'Expand', onClick: () => setFocusMini(false) }, icon('expand', 18)),
    h('button', { class: 'focus-x', type: 'button', 'aria-label': 'Close the shared screen', title: 'Close', onClick: () => closeFocus(true) }, icon('x', 16)));
  fVideo.addEventListener('loadedmetadata', () => paintRes());
  fVideo.addEventListener('resize', () => paintRes());
  const banner = h('div', { id: 'shareBanner', class: 'share-banner', hidden: true, role: 'status' }, icon('monitor', 18), h('span', null, 'You are sharing your screen'),
    h('button', { class: 'btn', type: 'button', onClick: () => toggleScreen() }, 'Stop sharing'));

  const layer = h('div', { id: 'reactLayer', class: 'react-layer', 'aria-hidden': 'true' });
  document.body.append(dock, stage, focus, banner, layer);
  ui = { mic, cam, screen, react, board, games, gamesDot, gear, unseen, dock, stage, list, count, focus, fVideo, fTitle, fRes, fTabs, zoomLbl, minBtn, banner, layer, reactPop, settingsPop, micSel, camSel, spkSel, meter, sound, vol, diag };

  document.addEventListener('pointerdown', (e) => { if (!e.target.closest('.call-pop, #btnReact, #btnCallSettings')) closePops(); }, true);
  window.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if (!ui.focus.hidden && !focusMini) { e.stopPropagation(); closeFocus(true); }
    else if (!ui.reactPop.hidden || !ui.settingsPop.hidden) { e.stopPropagation(); closePops(); }
  }, true);
  navigator.mediaDevices?.addEventListener?.('devicechange', () => { if (!ui.settingsPop.hidden) fillDevices(); });
  return ui;
}

// ----------------------------------------------------------------- popups --
function closePops() {
  if (!ui) return;
  ui.reactPop.hidden = ui.settingsPop.hidden = true;
  ui.react.setAttribute('aria-pressed', 'false'); ui.gear.setAttribute('aria-pressed', 'false');
}
function togglePop(which) {
  const pop = which === 'react' ? ui.reactPop : ui.settingsPop;
  const wasOpen = !pop.hidden;
  closePops();
  if (wasOpen) return;
  pop.hidden = false;
  (which === 'react' ? ui.react : ui.gear).setAttribute('aria-pressed', 'true');
  if (which === 'settings') { fillDevices(); paintDiag(); }
  else pop.querySelector('button')?.focus();
}

async function fillDevices() {
  const d = await listDevices();
  const fill = (sel, items, current, noun) => {
    sel.replaceChildren(...(items.length ? items : [{ deviceId: '', label: `No ${noun} found` }]).map((x, i) =>
      h('option', { value: x.deviceId, selected: x.deviceId === current || (!current && i === 0) }, x.label || `${noun[0].toUpperCase()}${noun.slice(1)} ${i + 1}`)));
    sel.disabled = !items.length;
  };
  fill(ui.micSel, d.mics, C.micId, 'microphone');
  fill(ui.camSel, d.cams, C.camId, 'camera');
  fill(ui.spkSel, d.speakers, C.speakerId, 'speaker');
  if (d.mics.length && !d.mics[0].label) ui.micSel.title = 'Turn the microphone on once to see device names.';
}

// -------------------------------------------------------------- the dock ----
function paintDock() {
  if (!ui) return;
  const inRoom = roomActive();
  ui.dock.hidden = !inRoom;
  document.body.classList.toggle('in-call-ui', inRoom);
  if (!inRoom) { ui.stage.hidden = true; closePops(); closeFocus(); return; }
  const set = (btn, onState, onIcon, offIcon, onLabel, offLabel) => {
    btn.classList.toggle('on', onState);
    btn.setAttribute('aria-pressed', String(onState));
    btn.setAttribute('aria-label', onState ? onLabel : offLabel);
    btn.title = onState ? onLabel : offLabel;
    btn.replaceChildren(icon(onState ? onIcon : offIcon, 22), ...(btn === ui.board ? [ui.unseen] : []));
  };
  set(ui.mic, C.mic, 'mic', 'micOff', 'Mute microphone (v)', 'Turn microphone on (v)');
  set(ui.cam, C.cam, 'video', 'videoOff', 'Turn camera off (c)', 'Turn camera on (c)');
  set(ui.screen, C.screen, 'monitor', 'monitor', 'Stop sharing your screen', 'Share your screen');
  ui.mic.classList.toggle('muted', !C.mic);
  ui.board.classList.toggle('on', boardOpen());
  ui.board.setAttribute('aria-pressed', String(boardOpen()));
  ui.unseen.hidden = boardUnseen() === 0 || boardOpen();
  ui.games.classList.toggle('on', gamesOpen());
  ui.games.setAttribute('aria-pressed', String(gamesOpen()));
  ui.gamesDot.hidden = !gamesUnseen();
  ui.sound.hidden = !C.needsGesture;
}

// ------------------------------------------------------------------ tiles ---
function makeTile(key) {
  const video = h('video', { class: 'tile-video', autoplay: true, playsinline: true });
  video.muted = true; video.playsInline = true;
  const avatar = h('span', { class: 'tile-avatar' });
  const name = h('span', { class: 'tile-name' });
  const flags = h('span', { class: 'tile-flags' });
  const node = h('button', { class: 'tile', type: 'button', 'data-key': key }, video, avatar, h('div', { class: 'tile-bar' }, name, flags));
  const t = { key, node, video, avatar, name, flags, hasVideo: false };
  node.addEventListener('click', () => { if (t.hasVideo) openFocus(key); });
  return t;
}

function wanted() {
  const out = [];
  const mine = me();
  const list = R.members.slice().sort((a, b) => (a.mid === R.mid ? -1 : b.mid === R.mid ? 1 : 0));
  for (const m of list) {
    const self = m.mid === R.mid;
    if (!self && !m.online) continue;
    const media = self ? { mic: C.mic, cam: C.cam, screen: C.screen } : (m.media || {});
    if (!media.mic && !media.cam && !media.screen) continue;
    const { camStream, screenStream } = self ? localStreams() : remoteStreams(m.mid);
    const live = (s) => !!s && s.getVideoTracks().some((t) => t.readyState === 'live');
    if (media.screen) out.push({ key: `${m.mid}:s`, m, self, kind: 'screen', stream: screenStream, video: live(screenStream), media });
    if (media.mic || media.cam) out.push({ key: `${m.mid}:c`, m, self, kind: 'cam', stream: camStream, video: !!media.cam && live(camStream), media });
  }
  void mine;
  return out;
}

function reconcile() {
  if (!ui) return;
  if (!roomActive()) return paintDock();
  const want = wanted();
  const keep = new Set(want.map((w) => w.key));
  for (const [key, t] of tiles) if (!keep.has(key)) { t.video.srcObject = null; t.node.remove(); tiles.delete(key); }
  const order = [];
  for (const w of want) {
    let t = tiles.get(w.key);
    if (!t) { t = makeTile(w.key); tiles.set(w.key, t); }
    order.push(t.node);
    const showVideo = w.video && !!w.stream;
    t.hasVideo = showVideo;
    t.node.classList.toggle('mine', w.self);
    t.node.classList.toggle('screen', w.kind === 'screen');
    t.node.classList.toggle('has-video', showVideo);
    t.node.classList.toggle('speaking', w.kind === 'cam' && C.speaking.has(w.m.mid));
    t.node.disabled = !showVideo;
    t.node.title = showVideo ? 'Click to enlarge' : w.m.name;
    t.node.style.setProperty('--hue', w.m.hue);
    t.avatar.textContent = (w.m.name[0] || '?').toUpperCase();
    t.name.textContent = w.kind === 'screen' ? `${w.self ? 'Your' : `${w.m.name}'s`} screen` : (w.self ? `${w.m.name} (you)` : w.m.name);
    const trouble = w.kind === 'cam' && !w.self && w.media.mic ? troubleOf(w.m) : null;
    t.flags.replaceChildren(...[
      w.kind === 'cam' && !w.media.mic && icon('micOff', 14),
      trouble && warnIcon(),
      w.kind === 'cam' && w.m.host && icon('crown', 13)].filter(Boolean));
    t.flags.title = trouble || '';
    if (showVideo) {
      if (t.video.srcObject !== w.stream) { t.video.srcObject = w.stream; t.video.play?.().catch(() => {}); }
      if (focusKey === w.key && ui.fVideo.srcObject !== w.stream) { ui.fVideo.srcObject = w.stream; ui.fVideo.play?.().catch(() => {}); }
    } else if (t.video.srcObject) t.video.srcObject = null;
    if (focusKey === w.key && !showVideo && !want.some((x) => x.key !== w.key && x.kind === 'screen' && x.video)) closeFocus();
  }
  const current = [...ui.list.children];
  if (current.length !== order.length || current.some((n, i) => n !== order[i])) ui.list.append(...order);
  ui.stage.hidden = order.length === 0;
  ui.banner.hidden = !C.screen;
  autoOpenShare();
  ui.count.textContent = `In call · ${new Set(want.map((w) => w.m.mid)).size}`;
  paintDock();
  if (!ui.settingsPop.hidden) paintDiag();
}

const warnIcon = () => { const i = icon('alert', 14); i.classList.add('warn-ic'); return i; };

/** A sentence when something is wrong with the connection to this person (null when all is well). */
function troubleOf(m) {
  const i = peerInfo(m.mid);
  if (!i) return 'Connecting to ' + m.name + '…';
  if (['failed', 'disconnected', 'closed'].includes(i.state)) return `The connection to ${m.name} dropped. Reconnecting…`;
  if (['new', 'connecting'].includes(i.state)) return null;                    // give it a moment
  if (i.hearing === false) return `${m.name}'s microphone is on, but their voice is not arriving. Try “Reconnect audio” in the settings (gear).`;
  return null;
}

function describePeer(m) {
  const i = peerInfo(m.mid);
  if (!i) return `${m.name}: not connected yet`;
  const bits = [{ connected: 'connected', connecting: 'connecting…', new: 'connecting…', checking: 'connecting…', disconnected: 'dropped', failed: 'failed', closed: 'closed' }[i.state] || i.state];
  if (i.state === 'connected') bits.push(i.path === 'relay' ? 'via relay' : i.path === 'direct' ? 'direct' : '');
  if (i.hearing === true) bits.push('their voice is arriving');
  else if (i.hearing === false) bits.push('their voice is NOT arriving');
  return `${m.name}: ${bits.filter(Boolean).join(' · ')}`;
}

function paintDiag() {
  if (!ui) return;
  const others = R.members.filter((m) => m.mid !== R.mid && m.online);
  const rows = others.map((m) => h('div', { class: `diag-row${troubleOf(m) ? ' bad' : ''}` }, describePeer(m)));
  if (!rows.length) rows.push(h('div', { class: 'muted small' }, 'Nobody else is in the room yet.'));
  const stuck = others.some((m) => { const i = peerInfo(m.mid); return i && (i.hearing === false || ['failed', 'disconnected'].includes(i.state)); });
  if (stuck && !iceHasRelay()) rows.push(h('div', { class: 'muted small' }, 'If this keeps happening, a network between you blocks direct calls. The site owner can fix it for good by adding a TURN relay (see the README).'));
  ui.diag.replaceChildren(...rows);
}

function paintSpeaking() {
  for (const t of tiles.values()) {
    const mid = t.key.split(':')[0];
    t.node.classList.toggle('speaking', t.key.endsWith(':c') && C.speaking.has(mid));
  }
}

// ------------------------------------------------------------ enlarged view --
// The presentation view: whenever somebody shares their screen it opens big by itself (like a meeting app), sized to
// fit the window between the top bar and the player bar, with zoom for small text, picture-in-picture, fullscreen,
// a button to shrink it to a corner, and tabs when several people share at once.
function setStageMin(v) {
  minimized = v;
  ui.stage.classList.toggle('min', v);
  ui.minBtn.replaceChildren(icon(v ? 'chevronDown' : 'chevronUp', 18));
}
function setZoom(z) {
  zoom = Math.min(3, Math.max(1, Math.round(z * 2) / 2));
  ui.fVideo.style.width = zoom === 1 ? '' : `${zoom * 100}%`;
  ui.fVideo.style.height = zoom === 1 ? '' : `${zoom * 100}%`;
  ui.focus.classList.toggle('zoomed', zoom > 1);
  ui.zoomLbl.textContent = `${Math.round(zoom * 100)}%`;
}
function paintRes() {
  const v = ui?.fVideo;
  ui.fRes.textContent = v?.videoWidth ? `${v.videoWidth}×${v.videoHeight}` : '';
}
function setFocusMini(v) {
  focusMini = v;
  ui.focus.classList.toggle('mini', v);
  document.body.classList.toggle('presenting', !ui.focus.hidden && !v);
  if (v && document.fullscreenElement) document.exitFullscreen?.();
  if (v) setZoom(1);
}
function renderTabs() {
  const shares = [...tiles.values()].filter((t) => t.key.endsWith(':s') && t.hasVideo);
  ui.fTabs.hidden = shares.length < 2;
  ui.fTabs.replaceChildren(...(shares.length < 2 ? [] : shares.map((t) => h('button', { class: `focus-tab${t.key === focusKey ? ' on' : ''}`, type: 'button', onClick: () => openFocus(t.key) }, t.name.textContent))));
}
function openFocus(key, { auto = false } = {}) {
  const t = tiles.get(key);
  if (!t?.hasVideo) return;
  const wasOpen = !ui.focus.hidden;
  focusKey = key;
  if (ui.fVideo.srcObject !== t.video.srcObject) ui.fVideo.srcObject = t.video.srcObject;
  ui.fVideo.play?.().catch(() => {});
  ui.fTitle.textContent = t.name.textContent;
  ui.focus.hidden = false;
  if (!wasOpen) {
    setZoom(1);
    focusMini = false;
    ui.focus.classList.remove('mini');
    if (phone()) { ui.focus.dataset.prevMin = String(minimized); setStageMin(true); }          // the people strip would cover the screen on a phone
  }
  document.body.classList.toggle('presenting', !focusMini);
  renderTabs();
  paintRes();
  if (!auto && !focusMini) ui.focus.querySelector('.focus-btn')?.focus({ preventScroll: true });
}
function closeFocus(byPerson = false) {
  if (!ui || ui.focus.hidden) { focusKey = null; return; }
  if (byPerson && focusKey && focusKey.endsWith(':s')) dismissed.add(focusKey);
  if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  if (document.pictureInPictureElement === ui.fVideo) document.exitPictureInPicture?.().catch(() => {});
  ui.focus.hidden = true;
  ui.focus.classList.remove('mini');
  focusMini = false;
  ui.fVideo.srcObject = null;
  focusKey = null;
  document.body.classList.remove('presenting');
  if (ui.focus.dataset.prevMin) { setStageMin(ui.focus.dataset.prevMin === 'true'); delete ui.focus.dataset.prevMin; }
}
/** A screen just started (or I joined a room where one is running): show it big, unless the person closed it already. */
function autoOpenShare() {
  if (!ui || !roomActive()) return;
  const open = !ui.focus.hidden;
  const shares = [...tiles.values()].filter((t) => t.key.endsWith(':s') && t.hasVideo && !t.node.classList.contains('mine'));
  for (const k of [...dismissed]) if (!tiles.has(k)) dismissed.delete(k);                  // that share ended: a new one may open again
  if (open) {
    if (focusKey && !tiles.get(focusKey)?.hasVideo) { const nx = shares[0]; if (nx) openFocus(nx.key, { auto: true }); else closeFocus(); }
    else renderTabs();
    return;
  }
  const next = shares.find((t) => !dismissed.has(t.key));
  if (next && !boardOpen()) openFocus(next.key, { auto: true });
}

// ---------------------------------------------------------------- reactions --
function floatReaction({ mid, name, emoji }) {
  if (!ui || !roomActive()) return;
  const mine = mid === R.mid;
  const node = h('div', { class: 'react-float', style: `left:${8 + Math.random() * 70}%` },
    h('span', { class: 'react-emoji' }, emoji), h('span', { class: 'react-name' }, mine ? 'You' : name));
  ui.layer.append(node);
  while (ui.layer.children.length > 24) ui.layer.firstElementChild.remove();
  setTimeout(() => node.remove(), 3400);
}

// ------------------------------------------------------------------ notices --
function watchShares() {
  const now = new Map();
  for (const m of R.members) {
    now.set(m.mid, !!m.media?.screen);
    if (m.mid !== R.mid && m.media?.screen && !prevScreens.get(m.mid)) {
      const key = `${m.mid}:s`;
      dismissed.delete(key);
      toast(`${m.name} is sharing their screen`, { timeout: 5000, action: { label: 'Watch', onClick: () => { reconcile(); openFocus(key); } } });
    }
  }
  prevScreens = now;
}

// ---------------------------------------------------------------- shortcuts --
/** v = microphone, c = camera, b = whiteboard. Only while in a room. Returns true when it handled the key. */
export function callKey(k) {
  if (!roomActive()) return false;
  if (k === 'v') { toggleMic(); return true; }
  if (k === 'c') { toggleCam(); return true; }
  if (k === 'b') { toggleBoard(); return true; }
  if (k === 'g') { toggleGames(); return true; }
  return false;
}
export { openBoard, boardOpen };

export function initCallUI() {
  initRtc();
  initBoard();
  initGames();
  build();
  on('room:joined', () => { prevScreens = new Map(); dismissed.clear(); reconcile(); });
  on('room:left', () => { for (const t of tiles.values()) { t.video.srcObject = null; t.node.remove(); } tiles.clear(); dismissed.clear(); closePops(); closeFocus(); ui.banner.hidden = true; paintDock(); });
  on('room:members', () => { watchShares(); reconcile(); });
  on('room:status', paintDock);
  on('call:update', reconcile);
  on('call:speaking', paintSpeaking);
  on('call:level', () => { if (ui && !ui.settingsPop.hidden) ui.meter.firstElementChild.style.transform = `scaleX(${C.mic ? C.level : 0})`; });
  on('room:react', floatReaction);
  on('board:state', paintDock);
  on('board:unseen', paintDock);
  on('games:state', paintDock);
  paintDock();
}
