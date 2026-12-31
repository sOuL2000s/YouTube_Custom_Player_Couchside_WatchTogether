// Injected by the app before the website's own scripts. It only fills the gaps between a browser and a WebView.
// __NONCE__ and __ORIGIN__ are replaced by the app. The nonce stops embedded frames from calling the app.
(() => {
  if (window !== window.top || location.origin !== '__ORIGIN__') return;
  const NONCE = '__NONCE__';
  const call = (name, ...args) => window.flutter_inappwebview.callHandler(name, NONCE, ...args);
  const web = (u) => /^https?:$/.test(u.protocol);

  // Behave like the installed web app (no "Add to Home Screen" hints).
  try { Object.defineProperty(navigator, 'standalone', { get: () => true }); } catch {}

  if (!navigator.share) {
    navigator.share = (d = {}) => call('share', [d.text, d.url].filter(Boolean).join('\n'), d.title || '');
  }

  // New tabs open in the phone's browser.
  window.open = (url) => {
    if (url) { const u = new URL(url, location.href); if (web(u)) call('open', u.href); }
    return null;
  };

  // Google refuses sign-in inside WebViews, so the website's token client is answered by native Google Sign-In.
  window.google = window.google || {};
  window.google.accounts = window.google.accounts || {};
  window.google.accounts.oauth2 = {
    initTokenClient: (cfg) => ({
      requestAccessToken: () => {
        call('googleToken', cfg.client_id, cfg.scope, cfg.prompt !== 'none').then((r) => {
          if (r && r.access_token) cfg.callback(r);
          else cfg.error_callback?.({ type: r?.error || 'popup' });
        }, () => cfg.error_callback?.({ type: 'popup' }));
      },
    }),
    revoke: (_t, done) => { call('googleSignOut').then(() => done?.()); },
  };

  // Downloads: blob: and service-worker files exist only inside the page, so the page streams them to the app.
  const toBase64 = (bytes) => new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.slice(r.result.indexOf(',') + 1));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(new Blob([bytes]));
  });
  async function saveFromPage(url, name) {
    let id = null;
    try {
      const res = await fetch(url);
      if (!res.ok || !res.body) throw new Error('HTTP ' + res.status);
      const fromHeader = /filename="([^"]+)"/.exec(res.headers.get('Content-Disposition') || '');
      id = await call('saveStart', name || fromHeader?.[1] || 'download');
      if (id == null) return;
      const reader = res.body.getReader();
      let parts = [], size = 0;
      const flush = async () => {
        if (!size) return true;
        const merged = new Uint8Array(size);
        let at = 0;
        for (const p of parts) { merged.set(p, at); at += p.length; }
        parts = []; size = 0;
        return call('saveChunk', id, await toBase64(merged));
      };
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        parts.push(value); size += value.length;
        if (size >= 512 * 1024 && !(await flush())) { reader.cancel(); return; }
      }
      if (await flush()) await call('saveEnd', id, true);
    } catch (e) {
      console.warn('save failed', e);
      await call('saveEnd', id, false);
    }
  }

  document.addEventListener('click', (e) => {
    const a = e.target.closest?.('a[href]');
    if (!a) return;
    const u = new URL(a.href, location.href);
    const inPage = u.protocol === 'blob:' || (u.origin === location.origin && u.pathname.includes('/__bt/'));
    if (a.hasAttribute('download') && (inPage || web(u))) {
      e.preventDefault();
      if (inPage) saveFromPage(u.href, a.getAttribute('download'));
      else call('download', u.href, a.getAttribute('download'));
    } else if (a.target === '_blank' && web(u)) {
      e.preventDefault();
      call('open', u.href);
    }
  }, true);

  // "Check for updates", next to "Backup & restore" in the website's own menu.
  function addMenu() {
    const style = document.createElement('style');
    style.textContent = '#navInstall{display:none!important}';
    document.head.append(style);
    const like = document.getElementById('navBackup');
    if (!like) return;
    const b = like.cloneNode(true);
    b.id = 'navAppUpdate';
    b.dataset.short = 'Update';
    b.title = 'Check for updates';
    const label = b.querySelector('.nav-label');
    if (label) label.textContent = 'Check for updates';
    b.addEventListener('click', () => call('checkUpdate'));
    like.after(b);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', addMenu);
  else addMenu();
})();
