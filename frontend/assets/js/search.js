// Top-bar search: suggestions (keyboard navigable), recent searches, URL/ID detection.
import { $, h, icon, debounce } from './util.js';
import { S, on, pushRecent, removeRecent } from './state.js';
import { api, backend, onBackend } from './api.js';
import { navigate } from './router.js';
import { parseInput, routeForParsed, routes, href } from './parse.js';
import { isOtherLink, spotifyConvertible, spotifyViaYouTube, openLink } from './links.js';
import { toast } from './toast.js';
import { submitTorrentQuery } from './torrentui.js';
import { goMusic } from './musicui.js';
import { store } from './util.js';

let input, box, list, items = [], active = -1, ctl = null;

/** On a phone the search bar is an overlay: put it away again so it never covers the page it just found. */
export function closeMobileSearch() { document.body.classList.remove('search-open'); }

export function initSearch() {
  input = $('#searchInput');
  box = $('#suggestBox');
  const form = $('#searchForm');
  form.addEventListener('submit', (e) => { e.preventDefault(); submit(input.value); });
  $('#searchClear').addEventListener('click', () => { input.value = ''; input.focus(); refresh(); updateClear(); });

  $('#searchBack')?.addEventListener('click', () => { close(); input.blur(); closeMobileSearch(); });
  input.addEventListener('blur', () => setTimeout(() => { if (document.activeElement !== input && document.activeElement?.id !== 'searchClear') closeMobileSearch(); }, 180));
  input.addEventListener('input', () => { updateClear(); refresh(); });
  input.addEventListener('focus', refresh);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      if (!items.length) return;
      e.preventDefault();
      active = (active + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      highlight();
      input.value = items[active].text;
    } else if (e.key === 'Escape') { close(); input.blur(); }
  });
  document.addEventListener('pointerdown', (e) => { if (!e.target.closest('#searchForm')) close(); });
  updateClear();
  const paintMode = () => {
    const bt = S.ui.mode === 'torrent', mus = S.ui.mode === 'music';
    input.placeholder = bt ? 'Search torrents, or paste a magnet link / .torrent URL' : mus ? 'Search songs, albums, artists, playlists…' : 'Search, or paste any link: YouTube, Spotify, SoundCloud, a web page…';
    document.querySelectorAll('.mode-tab').forEach((a) => a.classList.toggle('active', a.dataset.mode === (bt ? 'torrent' : mus ? 'music' : 'yt')));
  };
  on('mode', paintMode);
  paintMode();
  onBackend((e) => { if (e.phase === 'live' && document.activeElement === input) refresh(); });
}

const updateClear = () => { $('#searchClear').hidden = !input.value; };

export function focusSearch() { input.focus(); input.select(); }
export function setSearchText(t) { if (input) { input.value = t || ''; updateClear(); } }

/** Decide what a submitted string means: a URL/ID jumps there, anything else is a search. */
export function submit(raw) {
  const text = (raw || '').trim();
  close();
  if (!text) { input.focus(); return; }
  closeMobileSearch();
  if (S.ui.mode === 'torrent') { input.blur(); submitTorrentQuery(text); return; }
  if (S.ui.mode === 'music') { input.blur(); goMusic(text); return; }
  if (isOtherLink(text)) { input.blur(); if (spotifyConvertible(text) && spotifyViaYouTube()) openLink(text).catch((err) => toast(err?.message || 'That link could not be opened.')); else navigate(href(routes.play(text))); return; }            // Spotify, SoundCloud, Vimeo, Twitch, a file or a web page
  const parsed = parseInput(text);
  if (parsed.type === 'video') {                  // a pasted video link is shown as a result: pick what to do (play, queue, ...) without disturbing what is playing
    input.blur();
    navigate(href(routes.results(text)));
    return;
  }
  if (parsed.type !== 'search') {
    const to = routeForParsed(parsed, { autoplay: true });
    if (to) { input.blur(); navigate(href(to)); return; }
    toast("Sorry, that link isn't something I can open.");
    return;
  }
  pushRecent(text);
  input.blur();
  navigate(href(routes.results(text)));
}

const refresh = debounce(async () => {
  const q = input.value.trim();
  const mine = ++seq;
  if (S.ui.mode === 'torrent') {                                // torrent mode: only your own recent torrent searches, nothing is sent anywhere
    items = store.get('ytp.btRecent', []).filter((t) => !q || t.toLowerCase().includes(q.toLowerCase())).slice(0, 6).map((t) => ({ text: t, recent: true, bt: true }));
    return render();
  }
  if (!q) {
    items = S.recent.map((t) => ({ text: t, recent: true }));
    return render();
  }
  const p = parseInput(q);
  if (p.type !== 'search') {
    items = [{ text: q, link: describe(p) }];
    return render();
  }
  items = S.recent.filter((t) => t.toLowerCase().includes(q.toLowerCase())).slice(0, 3).map((t) => ({ text: t, recent: true }));
  render();
  ctl?.abort();
  ctl = new AbortController();
  const signal = ctl.signal;
  const lang = (navigator.language || 'en').split('-')[0];
  let list = sugCache.get(`${lang}|${q.toLowerCase()}`);
  if (!list) {
    // server first (if it is awake), the browser's own JSONP request to YouTube's suggest endpoint otherwise
    try {
      if (backend.live) {
        const r = await api('/api/suggest', { q, hl: lang }, { signal, wait: false, timeout: 5000, retry: false });
        if (Array.isArray(r) && r.length) list = r;
      }
    } catch { /* fall through to JSONP */ }
    if (!list) { try { list = await jsonpSuggest(q, lang); } catch { /* optional */ } }
    if (list?.length) { sugCache.set(`${lang}|${q.toLowerCase()}`, list); if (sugCache.size > 80) sugCache.delete(sugCache.keys().next().value); }
  }
  if (signal.aborted || mine !== seq || input.value.trim() !== q || !list) return;
  const have = new Set(items.map((i) => i.text.toLowerCase()));
  items = [...items, ...list.filter((x) => !have.has(x.toLowerCase())).map((text) => ({ text }))].slice(0, 10);
  render();
}, 140);
let seq = 0;
const sugCache = new Map();

/** YouTube's suggest endpoint answers JSONP, which works straight from the page (no server, no CORS). */
function jsonpSuggest(q, hl) {
  return new Promise((resolve, reject) => {
    const cb = `__ytpSug${Date.now().toString(36)}${Math.floor(Math.random() * 1e4)}`;
    const el = document.createElement('script');
    const done = (fn, v) => { clearTimeout(t); delete window[cb]; el.remove(); fn(v); };
    const t = setTimeout(() => done(reject, new Error('timeout')), 4000);
    window[cb] = (data) => done(resolve, Array.isArray(data?.[1]) ? data[1].map((x) => (Array.isArray(x) ? x[0] : x)).filter(Boolean) : []);
    el.onerror = () => done(reject, new Error('blocked'));
    el.src = `https://suggestqueries.google.com/complete/search?client=youtube&ds=yt&hl=${encodeURIComponent(hl)}&q=${encodeURIComponent(q)}&jsonp=${cb}`;
    document.head.append(el);
  });
}

function describe(p) {
  return ({ video: 'Open video', playlist: 'Open playlist', channel: 'Open channel', clip: 'Open clip', home: 'Open YouTube' })[p.type] || 'Open link';
}

function render() {
  active = -1;
  box.replaceChildren();
  if (!items.length || document.activeElement !== input) { box.hidden = true; input.setAttribute('aria-expanded', 'false'); return; }
  items.forEach((it, i) => {
    box.append(h('div', { class: 'suggest-item', role: 'option', 'data-i': i,
      onMousedown: (e) => { e.preventDefault(); input.value = it.text; submit(it.text); } },
    icon(it.link ? 'link' : it.recent ? 'history' : 'search', 18),
    h('span', { class: 'suggest-text' }, it.text),
    it.link && h('span', { class: 'muted' }, it.link),
    it.recent && h('button', { class: 'icon-btn', 'aria-label': `Remove ${it.text}`, title: 'Remove',
      onMousedown: (e) => { e.preventDefault(); e.stopPropagation(); if (it.bt) store.set('ytp.btRecent', store.get('ytp.btRecent', []).filter((x) => x !== it.text)); else removeRecent(it.text); items.splice(i, 1); render(); } }, icon('x', 16))));
  });
  box.hidden = false;
  input.setAttribute('aria-expanded', 'true');
}

function highlight() {
  [...box.children].forEach((c, i) => c.classList.toggle('active', i === active));
}

function close() { items = []; if (box) { box.hidden = true; box.replaceChildren(); } input?.setAttribute('aria-expanded', 'false'); }
