// "Play any link": Spotify, SoundCloud, Vimeo, Twitch, direct audio / video files and ordinary web pages.
//
// The server (backend/links.py) classifies the address, fetches a title and cover where it can and rebuilds the item
// itself, so what travels through a room is always a clean `{ kind:'link', link:{ provider, url, ... } }`.
// Playing is done by player.js (engine "ext", or the HTML5 engine for plain files); this file is the way in:
// the dialog, the paste detection in the search box, and the page that hosts the player.
import { $, h, icon, copyText, clear } from './util.js';
import { S, on, isSaved, toggleSaved, saveSettings } from './state.js';
import { api } from './api.js';
import { navigate, silentReplace } from './router.js';
import { href, routes, parseInput } from './parse.js';
import { toast } from './toast.js';
import { playItem, enqueue, togglePip, startPlaylist, appendCtxItems } from './player.js';
import * as mu from './music.js';
import { openRoomDialog, roomActive } from './roomui.js';
import { paintPipButtons } from './mini.js';
import { openDiscover } from './discover.js';

export const PROVIDERS = {
  spotify: { label: 'Spotify', icon: 'music' },
  soundcloud: { label: 'SoundCloud', icon: 'music' },
  vimeo: { label: 'Vimeo', icon: 'film' },
  twitch: { label: 'Twitch', icon: 'film' },
  media: { label: 'Audio / video file', icon: 'film' },
  web: { label: 'Web page', icon: 'globe' },
};

/** Something pasted that is a link to somewhere other than YouTube (YouTube links keep going to the normal player). */
export function isOtherLink(text) {
  const t = String(text || '').trim();
  if (!t || /\s/.test(t) || t.length > 2000) return false;
  if (/^magnet:/i.test(t) || /\.torrent(\?|#|$)/i.test(t)) return false;
  const isUrl = /^https?:\/\/[^/\s]+\.[^/\s]+/i.test(t) || /^spotify:(track|album|playlist|artist|show|episode):/i.test(t) || /^(?:www\.|open\.)?(?:spotify|soundcloud|vimeo|twitch)\.[a-z]+\//i.test(t);
  if (!isUrl) return false;
  const p = parseInput(t);
  return p.type === 'search';                       // anything YouTube understands (videos, playlists, channels) is not ours
}

// -------------------------------------------------- Spotify -> YouTube Music --
// Spotify only plays 30-second previews without Premium. A pasted Spotify track / album / playlist is therefore turned into the
// same songs on YouTube Music (the server finds them, a few at a time) and played in the normal player, which works for everybody
// in a room. People who prefer Spotify's own player can switch it off (Play a link dialog, or the button on a Spotify page).
const SP_LINK = /^(?:https?:\/\/)?(?:open|play)\.spotify\.com\/(?:intl-[a-z-]+\/)?(?:embed\/)?(?:user\/[^/]+\/)?(track|album|playlist)\/[A-Za-z0-9]{22}|^spotify:(?:user:[^:]+:)?(track|album|playlist):[A-Za-z0-9]{22}/i;
export const spotifyConvertible = (text) => SP_LINK.test(String(text || '').trim());
export const spotifyViaYouTube = () => S.settings.spotifyVia !== 'spotify';
let convertRun = 0;

/** Convert + play (or queue) a Spotify track / album / playlist as YouTube Music songs. Resolves with the first song.
 *  Throws when it cannot (the caller falls back to Spotify's own player). The remaining pages keep arriving in the background. */
export async function playSpotifyAsMusic(url, { queueOnly = false, next = false } = {}) {
  const mine = ++convertRun;
  const page = (offset, limit) => api('/api/link/convert', { u: url, offset, limit }, { timeout: 45000 });
  const first = await page(0, 8);
  const songs = mu.songs(first.items);
  if (!songs.length) {
    const e = new Error(first.total > 1 ? "None of those songs could be found on YouTube Music." : "That song could not be found on YouTube Music.");
    e.code = 'no_match';
    throw e;
  }
  const head = { id: `sp:${first.type}:${(first.head?.title || url).slice(0, 40)}`, title: first.head?.title || 'Spotify', channel: first.head?.channel || '', thumbnail: first.head?.thumbnail || songs[0].thumbnail || '' };
  const listId = `mu:${head.id}`;
  let missing = first.missing?.length || 0;
  let added = songs.length;
  if (first.truncated) toast(`Spotify only shares the first ${first.total} of this playlist's ${first.songs_in_list} songs with apps like this one. Loading those ${first.total}.`, { timeout: 9000 });
  if (queueOnly) enqueue(songs, { next });
  else if (first.total > 1) startPlaylist({ id: listId, title: head.title, channel: head.channel, thumbnail: head.thumbnail, items: songs, count: first.songs_in_list || first.total }, { index: 0 });
  else playItem(songs[0], { force: true, noResume: true });
  if (first.total > 1 && first.next != null) {
    toast(`Finding the other ${Math.max(0, first.total - 8)} songs on YouTube Music…`, { timeout: 2500 });
    (async () => {
      let offset = first.next;
      while (offset != null && mine === convertRun) {
        let r;
        try { r = await page(offset, 12); } catch { break; }
        if (mine !== convertRun) return;
        const more = mu.songs(r.items);
        missing += r.missing?.length || 0;
        if (more.length) { added += queueOnly ? (enqueue(more, { next: false }) || 0) : appendCtxItems(listId, more); }
        offset = r.next;
      }
      if (mine === convertRun) toast(`${added} song${added === 1 ? '' : 's'} ready from Spotify${missing ? ` (${missing} not found on YouTube Music)` : ''}`, { timeout: 4500 });
    })();
  } else if (missing) toast(`${missing} song${missing === 1 ? '' : 's'} not found on YouTube Music`, { timeout: 3500 });
  return songs[0];
}

export const resolveLink = (url) => api('/api/link/resolve', { url }, { timeout: 25000 });

/** A resolved link as a normal player / queue item. */
export function itemFromResolved(r) {
  const web = r.provider === 'web';
  return {
    kind: 'link', id: r.id, title: r.title || (web ? r.channel : PROVIDERS[r.provider]?.label) || 'Link', channel: r.channel || PROVIDERS[r.provider]?.label || '',
    duration: r.duration || null, thumbnail: r.thumbnail || '', live_status: r.provider === 'twitch' && String(r.ref).startsWith('channel:') ? 'is_live' : null,
    link: { provider: r.provider, url: r.url, ref: r.ref, kind: r.kind, ...(web ? { embeddable: !!r.embeddable } : {}) },
  };
}

/** Resolve and play (or queue) a link. Returns the item. */
export async function openLink(text, { play = true, queue: toQueue = false, next = false } = {}) {
  if (spotifyConvertible(text) && spotifyViaYouTube()) {
    try {
      const first = await playSpotifyAsMusic(String(text).trim(), { queueOnly: toQueue, next });
      if (play && !toQueue) navigate(href(routes.watch({ id: first.id })));
      return first;
    } catch (err) {
      toast(`${err?.message || 'Could not convert that link.'} Opening it in Spotify's own player instead (30-second previews unless you are signed in).`, { timeout: 6000 });
    }
  }
  const r = await resolveLink(String(text).trim());
  const item = itemFromResolved(r);
  if (toQueue) enqueue(item, { next });
  if (play) { playItem(item, { force: true, noResume: true }); navigate(href(routes.play(item.link.url, item.id))); }
  return item;
}

// ------------------------------------------------------------------- dialog --
export function openLinkDialog(prefill = '') {
  const m = $('#modal');
  const input = h('input', { class: 'field', type: 'url', inputmode: 'url', placeholder: 'https://open.spotify.com/…  soundcloud.com/…  vimeo.com/…  twitch.tv/…  or any page / file', value: prefill, 'aria-label': 'Link', autocapitalize: 'off', spellcheck: 'false', autocomplete: 'off' });
  const error = h('p', { class: 'form-error', role: 'alert', hidden: true });
  const preview = h('div', { class: 'link-preview', hidden: true });
  const playBtn = h('button', { class: 'btn btn-primary btn-lg', type: 'button' }, icon('play', 18), roomActive() ? 'Play for the room' : 'Play');
  const queueBtn = h('button', { class: 'btn btn-lg', type: 'button' }, icon('queueAdd', 18), 'Add to queue');
  const close = () => { m.hidden = true; m.replaceChildren(); m.onkeydown = null; };
  let timer = null;
  let seq = 0;
  let item = null;

  const paintPreview = (it) => {
    preview.replaceChildren(
      it.thumbnail ? h('img', { src: it.thumbnail, alt: '', referrerpolicy: 'no-referrer' }) : h('div', { class: 'thumb-bt', style: 'width:96px;aspect-ratio:1;border-radius:8px;display:grid;place-items:center;background:#2a2340' }, icon(PROVIDERS[it.link.provider]?.icon || 'globe', 30)),
      h('div', null, h('strong', null, it.title), h('div', { class: 'muted small' }, `${it.channel}${it.link.provider === 'web' && !it.link.embeddable ? ' · opens in its own tab' : ''}`),
        h('span', { class: 'link-chip' }, PROVIDERS[it.link.provider]?.label || 'Link')));
    preview.hidden = false;
  };
  const check = () => {
    clearTimeout(timer);
    item = null; preview.hidden = true; error.hidden = true;
    const v = input.value.trim();
    if (!v) return;
    const mine = ++seq;
    timer = setTimeout(async () => {
      try {
        const r = await resolveLink(v);
        if (mine !== seq) return;
        item = itemFromResolved(r);
        paintPreview(item);
      } catch (err) {
        if (mine !== seq) return;
        error.textContent = err?.message || 'That does not look like a link I can open.';
        error.hidden = false;
      }
    }, 350);
  };
  input.addEventListener('input', check);
  const go = async (toQueue) => {
    error.hidden = true;
    const v = input.value.trim();
    if (!v) { input.focus(); return; }
    [playBtn, queueBtn].forEach((b) => { b.disabled = true; });
    try {
      await openLink(v, { play: !toQueue, queue: toQueue });
      close();
    } catch (err) { error.textContent = err?.message || 'That link could not be opened.'; error.hidden = false; }
    finally { [playBtn, queueBtn].forEach((b) => { b.disabled = false; }); }
  };
  playBtn.addEventListener('click', () => go(false));
  queueBtn.addEventListener('click', () => go(true));
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(false); } });

  m.replaceChildren(h('div', { class: 'modal-card link-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Play a link' },
    h('div', { class: 'page-head' }, h('h2', null, 'Play a link'), h('button', { class: 'icon-btn', 'aria-label': 'Close', onClick: close }, icon('x', 20))),
    h('p', { class: 'muted' }, 'Paste a Spotify, SoundCloud, Vimeo or Twitch link, a direct audio / video file, or any web page. In a room it plays for everybody at the same time.'),
    input, preview, error,
    h('div', { class: 'room-actions' }, playBtn, queueBtn),
    h('label', { class: 'muted small', style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap' }, 'Spotify links:',
      h('select', { 'aria-label': 'How Spotify links are played', onChange: (e) => { saveSettings({ spotifyVia: e.target.value }); toast(e.target.value === 'spotify' ? "Spotify links now use Spotify's own player" : 'Spotify links now play in full via YouTube Music'); } },
        h('option', { value: 'youtube', selected: spotifyViaYouTube() }, 'Play the same songs on YouTube Music (full songs, no account)'),
        h('option', { value: 'spotify', selected: !spotifyViaYouTube() }, "Use Spotify's own player (previews unless Premium)"))),
    h('button', { class: 'btn', type: 'button', onClick: () => { close(); openDiscover('movies'); } }, icon('film', 16), 'Browse free movies, music and games'),
    h('p', { class: 'muted small' }, 'Playlists and albums are converted song by song, so a few songs may not be found. Other sites that do not allow embedding open in a new tab.')));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) close(); };
  m.onkeydown = (e) => { if (e.key === 'Escape') close(); };
  setTimeout(() => { input.focus(); if (prefill) check(); }, 30);
}

// --------------------------------------------------------------------- page --
const sameLink = (cur, url, id) => !!cur && cur.kind === 'link' && ((id && cur.id === id) || cur.link?.url === url || cur.link?.ref === url);

export function renderPlay({ params }) {
  const url = params.u;
  if (!url) { navigate('/', { replace: true }); return null; }
  const view = $('#view');
  const slot = h('div', { id: 'playerSlot', class: 'player-slot' },
    h('div', { class: 'slot-pip' }, icon('mini', 44), h('strong', null, 'Playing in the miniplayer'),
      h('span', { class: 'muted' }, 'Press i, or expand it to bring the player back here.'),
      h('button', { class: 'btn btn-primary', onClick: () => togglePip(false) }, 'Expand player')));
  const info = h('div', { class: 'watch-info' });
  const side = h('aside', { class: 'watch-side', 'aria-label': 'Up next' });
  clear(view);
  view.append(h('div', { class: `watch${S.settings.theater ? ' theater' : ''}` }, h('div', { class: 'watch-main' }, slot, info), side));
  view.scrollTop = 0;
  let dead = false;
  const offs = [];

  const paintInfo = () => {
    const c = sameLink(S.current, url, params.id) ? S.current : null;
    if (!c) { info.replaceChildren(h('h1', { class: 'watch-title' }, 'Loading…'), h('div', { class: 'skeleton-block' }, h('div', { class: 'sk-line' }), h('div', { class: 'sk-line short' }))); return; }
    const l = c.link;
    const note = l.provider === 'web'
      ? (l.embeddable ? 'This page is shown inside Couchside. Scrolling and clicking happen on your own screen: a room shares the page, not what each person does on it.' : 'This site does not allow itself to be shown inside other pages, so everybody opens it in their own tab. The room shares the link.')
      : l.provider === 'twitch' && String(l.ref).startsWith('clip:') ? 'Twitch clips cannot be paused or skipped from here; everybody watches their own copy.'
        : l.provider === 'spotify' ? 'Spotify controls the volume and speed itself. Without being signed in to Spotify in this browser you hear 30-second previews.' : '';
    const actions = h('div', { class: 'watch-actions' },
      l.provider === 'spotify' && spotifyConvertible(l.url) && h('button', { class: 'btn btn-primary', onClick: () => { toast('Finding these songs on YouTube Music…', { timeout: 2500 }); playSpotifyAsMusic(l.url).then((f) => { if (!dead) navigate(href(routes.watch({ id: f.id })), { replace: true }); }).catch((err) => toast(err?.message || 'Could not convert that link.')); } }, icon('music', 18), 'Play full songs via YouTube Music'),
      h('button', { class: 'btn', onClick: () => enqueue(c) }, icon('queueAdd', 18), 'Queue'),
      h('button', { class: 'btn', onClick: () => enqueue(c, { next: true }) }, icon('playNext', 18), 'Play next'),
      h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'),
      h('a', { class: 'btn', href: l.url, target: '_blank', rel: 'noopener noreferrer' }, icon('external', 18), `Open on ${PROVIDERS[l.provider]?.label || 'the site'}`),
      h('button', { class: `btn${isSaved(c.id) ? ' on' : ''}`, onClick: (e) => { const on_ = toggleSaved(c); e.currentTarget.classList.toggle('on', on_); toast(on_ ? 'Saved' : 'Removed from Saved', { timeout: 1800 }); } }, icon('bookmark', 18), isSaved(c.id) ? 'Saved' : 'Save'),
      h('button', { class: 'btn', onClick: () => copyText(l.url).then(() => toast('Link copied')) }, icon('copy', 18), 'Copy link'));
    const pip = h('button', { class: 'btn', 'data-pip-toggle': '', onClick: () => togglePip() }, icon('mini', 18), h('span', { class: 'pip-label' }, 'Miniplayer'));
    info.replaceChildren(h('h1', { class: 'watch-title' }, c.title),
      h('div', { class: 'muted' }, h('span', { class: 'link-chip' }, PROVIDERS[l.provider]?.label || 'Link'), ' ', c.channel),
      note && h('p', { class: 'play-note' }, note), actions, h('div', { class: 'watch-tools' }, pip));
    queueMicrotask(paintPipButtons);
  };

  const viaMusic = () => {
    info.replaceChildren(h('h1', { class: 'watch-title' }, 'Finding these songs on YouTube Music…'), h('p', { class: 'muted' }, 'Spotify only plays previews without Premium, so the same songs are played in full from YouTube Music.'));
    return playSpotifyAsMusic(url).then((first) => { if (!dead) navigate(href(routes.watch({ id: first.id })), { replace: true }); return true; })
      .catch((err) => { toast(`${err?.message || 'Could not convert that link.'} Using Spotify's own player instead.`, { timeout: 6000 }); return false; });
  };
  const start = () => {
  // adopt what is playing, or resolve the address and start it (a shared link, a reload, the search box)
  if (sameLink(S.current, url, params.id)) {
    paintInfo();
  } else {
    paintInfo();
    resolveLink(url).then((r) => {
      if (dead) return;
      const item = itemFromResolved(r);
      playItem(item, { force: true, noResume: true, autoplay: true });
      silentReplace(routes.play(item.link.url, item.id));
      paintInfo();
    }).catch((err) => {
      if (dead) return;
      info.replaceChildren(h('h1', { class: 'watch-title' }, "That link couldn't be opened"), h('p', { class: 'muted' }, err?.message || 'Try again in a moment.'),
        h('div', { class: 'watch-actions' }, h('button', { class: 'btn btn-primary', onClick: () => navigate(href(routes.play(url)), { replace: true }) }, 'Try again'), h('a', { class: 'btn', href: url, target: '_blank', rel: 'noopener noreferrer' }, 'Open in a new tab')));
    });
  }

  };
  if (!sameLink(S.current, url, params.id) && spotifyConvertible(url) && spotifyViaYouTube()) viaMusic().then((ok) => { if (!ok && !dead) start(); });
  else start();

  offs.push(on('current', (cur) => {
    if (dead || !cur?.id) return;
    if (cur.kind === 'link' && cur.link) {
      if (cur.link.url !== url) { silentReplace(routes.play(cur.link.url, cur.id)); params = { u: cur.link.url, id: cur.id }; }
      paintInfo();
    } else if (cur.kind === 'torrent' && cur.torrent) navigate(href(routes.torrents('watch', cur.torrent.hash, cur.torrent.file)), { replace: true });
    else navigate(href(routes.watch({ id: cur.id })), { replace: true });             // the room moved on to a normal video
  }));
  return () => { dead = true; offs.forEach((f) => f()); };
}

/** Everything that wants to open a link item goes through here (cards, queue, history, rooms). */
export const linkHref = (item) => href(routes.play(item.link.url, item.id));
