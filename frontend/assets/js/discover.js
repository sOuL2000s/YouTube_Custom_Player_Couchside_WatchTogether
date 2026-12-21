// "Free to watch, hear and play": the Internet Archive's movies, music and old games (searched through the server, played in the
// shared player like any link) plus a launcher for free browser-game sites such as itch.io. Nothing here is copied or stored:
// an item is just a link to the Archive's own file, so in a room it plays in sync for everybody.
import { $, h, icon } from './util.js';
import { api } from './api.js';
import { toast } from './toast.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';
import { playItem, enqueue, startPlaylist } from './player.js';
import { roomActive } from './roomui.js';
import { itemFromResolved, openLink } from './links.js';

const TABS = [['movies', 'Movies and shows'], ['audio', 'Music and audio'], ['games', 'Old games'], ['web', 'Browser games']];
const WEB_GAMES = [
  ['itch.io: free browser games', 'https://itch.io/games/free/platform-web', 'Thousands of free games that run right in the browser.'],
  ['itch.io: multiplayer', 'https://itch.io/games/free/platform-web/tag-multiplayer', 'Free browser games with online multiplayer.'],
  ['itch.io: local multiplayer', 'https://itch.io/games/free/platform-web/tag-local-multiplayer', 'Two people on one screen: share your screen in the call and play together.'],
  ['itch.io: .io games', 'https://itch.io/games/free/platform-web/tag-io', 'Quick arena games you can join in seconds.'],
  ['Gamezop', 'https://www.gamezop.com', 'Free games including Ludo with a private room code.'],
  ['Foony', 'https://foony.com', 'Many multiplayer games with invite links.'],
  ['CrazyGames with friends', 'https://www.crazygames.com/t/with-friends', 'Games you can play together by sharing a link.'],
];

async function sha1hex(text) {
  const buf = await crypto.subtle.digest('SHA-1', new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
}
/** The id the server computes for a direct-file link (backend/links.py item_id), so queue items match what rooms rebuild. */
const lkId = async (url) => `lk${(await sha1hex(`media|${url}`)).slice(0, 16)}`;

async function itemsOf(got) {
  const out = [];
  for (const m of got.media) {
    out.push(itemFromResolved({
      provider: 'media', url: m.url, ref: m.url, kind: got.kind === 'audio' ? 'audio' : 'video', id: await lkId(m.url),
      title: got.media.length > 1 ? m.title : got.title, channel: got.creator || 'Internet Archive', thumbnail: got.thumbnail, duration: m.length || null,
    }));
  }
  return out;
}

/** Play (or queue) one Archive item. Returns false when it had to be opened some other way. */
export async function playArchiveItem(id, { queue = false } = {}) {
  const got = await api('/api/archive/item', { id }, { timeout: 25000 });
  if (got.media?.length) {
    const items = await itemsOf(got);
    if (queue) { items.forEach((it) => enqueue(it)); toast(`Added ${items.length > 1 ? `${items.length} tracks` : 'it'} to the queue`); return true; }
    if (items.length > 1) { startPlaylist({ id: `ia_${got.id}`, title: got.title, channel: got.creator || 'Internet Archive', thumbnail: got.thumbnail, items, count: items.length }, { index: 0 }); navigate(href(routes.play(items[0].link.url, items[0].id))); return true; }
    playItem(items[0], { force: true, noResume: true });
    navigate(href(routes.play(items[0].link.url, items[0].id)));
    return true;
  }
  await openLink(got.embed, { play: !queue, queue });        // emulated games and the like: the Archive's own embed page
  return true;
}

export function openDiscover(tab = 'movies') {
  const m = $('#modal');
  const close = () => { m.hidden = true; m.replaceChildren(); m.onkeydown = null; };
  const body = h('div', { class: 'dc-body' });
  const tabs = h('div', { class: 'dc-tabs', role: 'tablist' });
  let cur = tab;
  let seq = 0;

  const card = (it) => h('div', { class: 'dc-card' },
    h('img', { src: it.thumbnail, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }),
    h('div', { class: 'dc-meta' }, h('strong', null, it.title), h('span', { class: 'muted small' }, [it.creator, it.year].filter(Boolean).join(' · '))),
    h('div', { class: 'dc-actions' },
      h('button', { type: 'button', class: 'btn btn-primary', onClick: async (e) => { e.target.disabled = true; try { await playArchiveItem(it.id); close(); } catch (err) { toast(err.message || 'Could not open that.'); } finally { e.target.disabled = false; } } }, icon('play', 16), roomActive() ? 'Play for the room' : 'Play'),
      h('button', { type: 'button', class: 'btn', title: 'Add to the queue', 'aria-label': `Add ${it.title} to the queue`, onClick: async () => { try { await playArchiveItem(it.id, { queue: true }); } catch (err) { toast(err.message || 'Could not add that.'); } } }, icon('queueAdd', 16))));

  const archive = (kind) => {
    const input = h('input', { class: 'field', type: 'search', placeholder: kind === 'movies' ? 'Search free films and shows (try: Nosferatu, Charlie Chaplin)' : kind === 'audio' ? 'Search free music and audiobooks' : 'Search old games (try: Pac-Man, Doom)', 'aria-label': 'Search the Internet Archive' });
    const grid = h('div', { class: 'dc-grid', 'aria-live': 'polite' });
    const more = h('button', { type: 'button', class: 'btn', hidden: true }, 'Show more');
    let page = 1;
    const run = async (append = false) => {
      const mine = ++seq;
      if (!append) { page = 1; grid.replaceChildren(h('p', { class: 'muted' }, 'Searching…')); }
      try {
        const res = await api('/api/archive/search', { q: input.value.trim(), kind, page }, { timeout: 30000 });
        if (mine !== seq) return;
        if (!append) grid.replaceChildren();
        if (!res.items.length && !append) grid.replaceChildren(h('p', { class: 'muted' }, 'Nothing found. Try a different word.'));
        res.items.forEach((it) => grid.append(card(it)));
        more.hidden = !res.next; page = res.next || page;
      } catch (err) {
        if (mine === seq) grid.replaceChildren(h('p', { class: 'form-error', role: 'alert' }, err.message || 'The Internet Archive could not be reached.'), h('button', { type: 'button', class: 'btn', onClick: () => run() }, 'Try again'));
      }
    };
    let timer = null;
    input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => run(), 400); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); run(); } });
    more.addEventListener('click', () => run(true));
    setTimeout(() => { run(); }, 0);
    return [input, h('p', { class: 'muted small' }, kind === 'games' ? 'Emulated classics from the Internet Archive. They open in the Archive’s own player; use screen share in a call to play together.' : 'Public-domain and openly shared works from the Internet Archive. Items that are only for borrowing cannot be played here.'), grid, more];
  };

  const web = () => {
    const input = h('input', { class: 'field', type: 'url', placeholder: 'Paste an itch.io (or any) game link to open it together', 'aria-label': 'Game link', autocapitalize: 'off', spellcheck: 'false' });
    const err = h('p', { class: 'form-error', role: 'alert', hidden: true });
    const go = async () => {
      err.hidden = true;
      if (!input.value.trim()) return;
      try { await openLink(input.value.trim()); close(); } catch (e) { err.textContent = e.message || 'That link could not be opened.'; err.hidden = false; }
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
    return [h('p', { class: 'muted small' }, 'These sites run their own games, so they open in their own tab (a page that allows it opens inside the player). Pages cannot be kept in sync: in a room, everybody gets the same address. Paste a game link below to share it.'),
      h('div', { class: 'dc-row' }, input, h('button', { type: 'button', class: 'btn btn-primary', onClick: go }, 'Open together')), err,
      h('div', { class: 'dc-list' }, ...WEB_GAMES.map(([t, url, text]) => h('a', { class: 'dc-link', href: url, target: '_blank', rel: 'noopener noreferrer' }, h('strong', null, t), h('span', { class: 'muted small' }, text))))];
  };

  const paint = () => {
    tabs.replaceChildren(...TABS.map(([k, label]) => h('button', { type: 'button', role: 'tab', class: `dc-tab${k === cur ? ' on' : ''}`, 'aria-selected': k === cur ? 'true' : 'false', onClick: () => { cur = k; paint(); } }, label)));
    body.replaceChildren(...(cur === 'web' ? web() : archive(cur)));
  };
  m.replaceChildren(h('div', { class: 'modal-card link-dialog dc-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Free movies, music and games' },
    h('div', { class: 'page-head' }, h('h2', null, 'Free to watch, hear and play'), h('button', { class: 'icon-btn', 'aria-label': 'Close', onClick: close }, icon('x', 20))),
    tabs, body));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) close(); };
  m.onkeydown = (e) => { if (e.key === 'Escape') close(); };
  paint();
}
