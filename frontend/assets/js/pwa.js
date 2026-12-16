// Progressive Web App glue: registers the service worker and offers "Install app" on every platform.
//  - Chrome / Edge / Samsung Internet / Android: the browser's own install prompt (captured, shown from our menu and a one-time hint)
//  - iPhone / iPad Safari: no prompt exists, so we explain "Share -> Add to Home Screen"
//  - already installed (standalone window): the install entries disappear and the page gets class "standalone"
import { $, h, icon, store } from './util.js';
import { toast } from './toast.js';

const KEY = 'ytp.pwa';
const HINT_EVERY = 7 * 24 * 3600e3;          // the install hint is shown at most once a week
let deferred = null;                          // the browser's beforeinstallprompt event
let registration = null;

export const isStandalone = () => window.matchMedia('(display-mode: standalone)').matches
  || window.matchMedia('(display-mode: window-controls-overlay)').matches
  || window.matchMedia('(display-mode: minimal-ui)').matches
  || window.navigator.standalone === true;
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const state = () => store.get(KEY, {}) || {};
const remember = (patch) => store.set(KEY, { ...state(), ...patch });

function paintStandalone() {
  const on = isStandalone();
  document.documentElement.classList.toggle('standalone', on);
  document.body?.classList.toggle('standalone', on);
  const nav = $('#navInstall');
  if (nav) nav.hidden = on;
}

function closeModal() { const m = $('#modal'); m.hidden = true; m.replaceChildren(); }
function showHelp() {
  const ios = isIOS();
  const steps = ios
    ? ['Open Couchside in Safari (not inside another app).', 'Tap the Share button (the square with an arrow).', 'Scroll down and choose “Add to Home Screen”, then tap Add.']
    : ['Open your browser’s menu (⋮ or ⋯).', 'Choose “Install app”, “Install Couchside” or “Add to Home screen”.', 'Confirm. Couchside then opens in its own window, like any other app.'];
  const m = $('#modal');
  m.replaceChildren(h('div', { class: 'modal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Install Couchside' },
    h('div', { class: 'page-head' }, h('h2', null, 'Install Couchside'), h('button', { class: 'icon-btn', 'aria-label': 'Close', onClick: closeModal }, icon('x', 20))),
    h('p', { class: 'muted' }, 'Add Couchside to your home screen or desktop to open it in one tap, full screen, with media controls on your lock screen.'),
    h('ol', { class: 'steps' }, steps.map((s) => h('li', null, s))),
    h('p', { class: 'data-note' }, ios ? 'On iPhone and iPad this only works from Safari.' : 'If you do not see “Install”, your browser may not support installing web apps. Chrome, Edge and Samsung Internet do.')));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) closeModal(); };
  m.querySelector('button')?.focus();
}

/** The "Install app" menu entry and hint end up here. */
export async function promptInstall() {
  if (isStandalone()) return;
  if (deferred) {
    const ev = deferred;
    deferred = null;
    try {
      ev.prompt();
      const { outcome } = await ev.userChoice;
      remember({ choice: outcome, at: Date.now() });
    } catch { /* the prompt can only be used once */ }
    return;
  }
  showHelp();
}

function suggestLater() {
  const st = state();
  if (isStandalone() || st.installed || (st.hintAt && Date.now() - st.hintAt < HINT_EVERY)) return;
  setTimeout(() => {
    if (!deferred && !isIOS()) return;
    if (isStandalone() || document.visibilityState !== 'visible') return;
    remember({ hintAt: Date.now() });
    toast('Install Couchside for one-tap access and lock-screen controls.', { timeout: 12000, action: { label: 'Install', onClick: promptInstall } });
  }, 45000);
}

function registerWorker() {
  if (!('serviceWorker' in navigator)) return;
  const secure = location.protocol === 'https:' || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
  if (!secure) return;
  const url = new URL('../../sw.js', import.meta.url);                      // always the one at the site root, whatever page we are on
  const scope = new URL('../../', import.meta.url).pathname;
  navigator.serviceWorker.register(url.href, { scope }).then((reg) => {
    registration = reg;
    let last = Date.now();
    document.addEventListener('visibilitychange', () => {                    // pick up a new deploy soon after the app comes back
      if (document.visibilityState === 'visible' && Date.now() - last > 30 * 60e3) { last = Date.now(); reg.update().catch(() => {}); }
    });
  }).catch((err) => console.warn('service worker not registered', err));
}

export function initPWA() {
  paintStandalone();
  window.matchMedia('(display-mode: standalone)').addEventListener?.('change', paintStandalone);
  $('#navInstall')?.addEventListener('click', () => { document.body.classList.remove('sidebar-open'); promptInstall(); });

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();                                                      // we show our own entry instead of the mini-infobar
    deferred = e;
    suggestLater();
  });
  window.addEventListener('appinstalled', () => {
    deferred = null;
    remember({ installed: true });
    toast('Couchside is installed. Open it from your home screen or app list.', { timeout: 6000 });
    paintStandalone();
  });
  if (isIOS()) suggestLater();
  registerWorker();
}

export const swRegistration = () => registration;
