// YouTube Music mode:  #/music  #/music/search/<q>  #/music/artist/<id>  #/music/album/<id>  #/music/playlist/<id>
//
// Songs are ordinary YouTube videos, so they play in the normal player (queue, miniplayer, Watch Together all just work).
// This file is the browsing UI: search, artist pages with "Shuffle all", albums, playlists and the personalised home.
import { $, h, icon, store, copyText } from './util.js';
import { S, pushRecent } from './state.js';
import { navigate } from './router.js';
import { href, routes, parseInput, routeForParsed } from './parse.js';
import { toast } from './toast.js';
import { playItem, enqueue, startPlaylist } from './player.js';
import { openAddDialog } from './playlists.js';
import { openRoomDialog, roomActive } from './roomui.js';
import { chip, emptyState, skeletonGrid, skeletonRows, errorBox, videoCard, videoRow } from './ui.js';
import * as mu from './music.js';
import { renderMusicFeed } from './musicfeed.js';

const view = () => $('#view');
const mount = (...nodes) => { const v = view(); v.replaceChildren(...nodes); v.scrollTop = 0; return v; };

export function renderMusic({ segs }) {
  switch (segs[1] || '') {
    case 'search': return renderSearch(segs.slice(2).join('/'));
    case 'artist': return renderArtist(segs[2]);
    case 'album': return renderCollection('album', segs[2]);
    case 'playlist': return renderCollection('playlist', segs[2]);
    default: return renderHome();
  }
}

// ------------------------------------------------------------------- shared --
const LIB = 'ytp.musicLib';
const library = () => store.get(LIB, []) || [];
const inLibrary = (id) => library().some((x) => x.id === id);
function toggleLibrary(item) {
  const have = inLibrary(item.id);
  const keep = { kind: item.kind, id: item.id, title: item.title, channel: item.channel, thumbnail: item.thumbnail, subtitle: item.subtitle, year: item.year, type: item.type };
  store.set(LIB, have ? library().filter((x) => x.id !== item.id) : [keep, ...library()].slice(0, 60));
  return !have;
}

/** What was typed or pasted in Music mode: a music link goes to its page, a YouTube link plays, anything else is a search. */
export function goMusic(text) {
  const t = String(text || '').trim();
  if (!t) return;
  const link = mu.parseMusicLink(t);
  if (link) return navigate(href(routes.music(link.type, link.id)));
  const parsed = parseInput(t);
  if (parsed.type !== 'search' && parsed.type !== 'none') {
    const to = routeForParsed(parsed, { autoplay: true });
    if (to) return navigate(href(to));
  }
  pushRecent(t);
  navigate(href(routes.music('search', t)));
}

function findForm(initial = '', { autofocus = false } = {}) {
  const input = h('input', { type: 'text', value: initial, placeholder: 'Search songs, albums, artists, playlists…', 'aria-label': 'Search YouTube Music', autocapitalize: 'off', spellcheck: 'false' });
  const form = h('form', { class: 'bt-search', onSubmit: (e) => { e.preventDefault(); goMusic(input.value); } }, input, h('button', { class: 'btn btn-primary', type: 'submit' }, icon('search', 18), 'Go'));
  if (autofocus) queueMicrotask(() => input.focus());
  return form;
}

const shelf = (title, node, extra) => h('section', { class: 'bt-section' }, h('div', { class: 'comments-head' }, h('h2', null, title), extra || ''), node);
const grid = (items) => h('div', { class: 'grid grid-tight' }, items.map((i) => videoCard(i)));
const songItems = (list) => mu.songs(list);

/** Rows whose click plays the *list* from that song (inside an album, an artist's songs ...) instead of one song. */
function songRows(items, head, { numbered = true, limit = 0 } = {}) {
  const shown = limit ? items.slice(0, limit) : items;
  return h('div', { class: 'rows' }, shown.map((it, i) => {
    const row = videoRow(it, { compact: true, index: numbered ? i + 1 : null });
    row.addEventListener('click', (e) => {
      if (e.target.closest('.card-more, button, a[href*="/music/"]') || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault(); e.stopPropagation();
      playList(head, items, i);
    }, true);
    return row;
  }));
}

/** Start a list (album, an artist's songs, search results ...). It plays in the miniplayer, so browsing can go on. */
export function playList(head, items, index = 0, { shuffle = false, say = true } = {}) {
  const list = shuffle ? mu.shuffled(items) : items;
  if (!list.length) { toast('Nothing playable here.'); return false; }
  startPlaylist({ id: `mu:${head.id}${shuffle ? ':shuffled' : ''}`, title: head.title, channel: head.channel || '', thumbnail: head.thumbnail || '', items: list, count: list.length }, { index: shuffle ? 0 : index });
  if (say && shuffle) toast(`Shuffling ${list.length} songs${head.channel ? ` by ${head.channel}` : ''}`, { timeout: 4000 });
  return true;
}

const placeholderArt = (item, size = 56) => h('div', { class: 'mu-art-ph' }, icon(item.kind === 'artist' ? 'user' : 'music', size));

// --------------------------------------------------------------------- home --
function renderHome() {
  let dead = false;
  const recent = S.history.filter((i) => i.music).slice(0, 10);
  const lib = library();
  const forYou = h('div');
  const charts = h('div');
  const news = h('div');
  mount(h('div', { class: 'bt mu' },
    h('div', { class: 'bt-hero mu-hero' },
      h('h1', null, 'Music'),
      h('p', { class: 'muted' }, 'Songs, albums and artists from YouTube Music, in the same player. Listen together in a room, shuffle everything an artist has made, and get a feed built from what you play.'),
      findForm('', { autofocus: false })),
    forYou,
    recent.length ? shelf('Recently played', h('div', { class: 'rows' }, recent.map((i) => videoRow(i, { compact: true })))) : '',
    lib.filter((x) => x.kind === 'artist').length ? shelf('Your artists', grid(lib.filter((x) => x.kind === 'artist'))) : '',
    lib.filter((x) => x.kind !== 'artist').length ? shelf('Your albums and playlists', grid(lib.filter((x) => x.kind !== 'artist'))) : '',
    charts, news));

  const stopFeed = renderMusicFeed(forYou, { alive: () => !dead });
  (async () => {                                                  // what YouTube Music itself shows on its home page
    try {
      const home = await mu.mHome();
      if (dead) return;
      const sections = (home.sections || []).slice(0, 6);
      charts.replaceChildren(...sections.map((sec) => {
        const songsOnly = sec.items.every((i) => i.kind === 'video');
        return shelf(sec.title, songsOnly
          ? songRows(songItems(sec.items).slice(0, 8), { id: `home:${sec.title}`, title: sec.title }, { numbered: false })
          : grid(sec.items.slice(0, 10).map((i) => (i.kind === 'video' ? mu.songs([i])[0] : i))));
      }));
    } catch { /* optional */ }
    try {
      const r = await mu.mNew();
      if (!dead && r.items?.length) news.replaceChildren(shelf('New releases', grid(r.items.slice(0, 12))));
    } catch { /* optional */ }
  })();
  return () => { dead = true; stopFeed && stopFeed(); };
}

// ------------------------------------------------------------------- search --
const TABS = [['all', 'All'], ['songs', 'Songs'], ['albums', 'Albums'], ['artists', 'Artists'], ['playlists', 'Playlists'], ['videos', 'Videos']];

function renderSearch(q) {
  let dead = false;
  const out = h('div');
  mount(h('div', { class: 'bt mu' }, findForm(q, { autofocus: !q }), out));
  if (!q) { out.replaceChildren(emptyState('search', 'Search YouTube Music', 'Songs, albums, artists and playlists.')); return null; }
  let tab = 'all';
  const state = {};                                               // tab -> { items, next }
  const chips = h('div', { class: 'chips' });
  const body = h('div');
  out.replaceChildren(chips, body);

  const paintChips = () => chips.replaceChildren(...TABS.map(([k, label]) => chip(label, { active: tab === k, onClick: () => { tab = k; paintChips(); load(); } })));

  async function load(more = false) {
    const key = tab;
    const have = state[key];
    if (have && !more) { draw(); return; }
    if (!have) body.replaceChildren(skeletonRows(7));
    try {
      const r = await mu.mSearch(q, key, more ? have?.next : null);
      if (dead || key !== tab) return;
      const cur = state[key] || { items: [], next: null, degraded: false };
      const known = new Set(cur.items.map((i) => `${i.kind}:${i.id}`));
      cur.items.push(...(r.items || []).filter((i) => !known.has(`${i.kind}:${i.id}`)));
      cur.next = r.next || null;
      cur.degraded = !!r.degraded;
      state[key] = cur;
      draw();
    } catch (err) {
      if (dead) return;
      body.replaceChildren(errorBox(err, { retry: () => load() }));
    }
  }

  function draw() {
    const cur = state[tab];
    if (!cur || !cur.items.length) { body.replaceChildren(emptyState('search', `Nothing found for “${q}”`, 'Try different words.')); return; }
    const by = (k) => cur.items.filter((i) => i.kind === k);
    const head = { id: `search:${q}`, title: `Results for “${q}”`, channel: '' };
    const kids = [];
    if (cur.degraded) kids.push(h('div', { class: 'bt-notice' }, 'YouTube Music is not answering right now, so these are regular YouTube results.'));
    const more = cur.next ? h('div', { class: 'list-status' }, h('button', { class: 'btn', onClick: () => load(true) }, 'Show more')) : '';
    if (tab === 'all') {
      const top = cur.items.find((i) => i.top);
      const sg = songItems(by('video').filter((i) => i.label !== 'video')).slice(0, 6);
      const vids = by('video').filter((i) => i.label === 'video');
      if (top) kids.push(shelf('Top result', top.kind === 'video' ? songRows(songItems([top]), head, { numbered: false }) : h('div', { class: 'grid grid-tight' }, videoCard(top))));
      if (sg.length) kids.push(shelf('Songs', songRows(sg, head, { numbered: false }), h('button', { class: 'btn', onClick: () => { tab = 'songs'; paintChips(); load(); } }, 'All songs')));
      if (by('artist').length) kids.push(shelf('Artists', grid(by('artist').slice(0, 6))));
      if (by('album').length) kids.push(shelf('Albums', grid(by('album').slice(0, 6))));
      if (by('mplaylist').length) kids.push(shelf('Playlists', grid(by('mplaylist').slice(0, 6))));
      if (vids.length) kids.push(shelf('Videos', grid(mu.songs(vids).slice(0, 6))));
    } else if (tab === 'songs' || tab === 'videos') {
      const list = songItems(by('video'));
      kids.push(songRows(list, head, { numbered: false }), more);
    } else {
      kids.push(grid(by(tab === 'albums' ? 'album' : tab === 'artists' ? 'artist' : 'mplaylist')), more);
    }
    body.replaceChildren(...kids);
  }

  paintChips();
  load();
  return () => { dead = true; };
}

// ------------------------------------------------------------------- artist --
function renderArtist(id) {
  if (!id) { navigate(href(routes.music()), { replace: true }); return null; }
  let dead = false;
  const headBox = h('div', { class: 'mu-head mu-head-artist' });
  const bodyBox = h('div');
  mount(h('div', { class: 'bt mu' }, headBox, bodyBox));
  headBox.replaceChildren(h('div', { class: 'mu-art mu-art-round' }, placeholderArt({ kind: 'artist' }, 56)), h('div', { class: 'mu-meta' }, h('div', { class: 'sk-line' }), h('div', { class: 'sk-line short' })));
  bodyBox.replaceChildren(skeletonRows(6));

  let page = null, allSongs = null, loadingAll = null;
  const asItem = () => ({ kind: 'artist', id, title: page.name, thumbnail: page.thumbnail, subtitle: page.subscribers });

  /** Everything this artist has (the "Songs" list on YouTube Music, or their albums when there is none). Cached per page. */
  const getAll = () => {
    if (allSongs) return Promise.resolve(allSongs);
    if (!loadingAll) {
      loadingAll = mu.mArtistSongs(id).then((r) => { allSongs = songItems(r.items); return allSongs; }).finally(() => { loadingAll = null; });
    }
    return loadingAll;
  };
  const artistHead = () => ({ id: `artist:${id}`, title: `${page.name}`, channel: page.name, thumbnail: page.thumbnail });

  async function shuffleAll(btn) {
    const label = btn.querySelector('.lbl');
    const prev = label.textContent;
    btn.disabled = true; label.textContent = 'Loading songs…';
    try {
      const list = await getAll();
      if (dead) return;
      if (!list.length) { toast("Couldn't find this artist's songs right now."); return; }
      playList(artistHead(), list, 0, { shuffle: true });
    } catch (err) {
      toast(err?.message ? `Couldn't load songs: ${err.message}` : "Couldn't load this artist's songs.", { timeout: 6000, action: { label: 'Try again', onClick: () => shuffleAll(btn) } });
    } finally {
      if (!dead) { btn.disabled = false; label.textContent = prev; }
    }
  }

  async function addAllToPlaylist(btn) {
    btn.disabled = true;
    try {
      const list = await getAll();
      if (!dead && list.length) openAddDialog(list, { name: page.name, word: 'song' });
      else if (!dead) toast("Couldn't find this artist's songs right now.");
    } catch { toast("Couldn't load this artist's songs.", { timeout: 5000 }); } finally { if (!dead) btn.disabled = false; }
  }

  async function startRadio(btn) {
    const seed = page.songs[0];
    if (!seed) { toast('No songs to start a radio from.'); return; }
    btn.disabled = true;
    try {
      const r = await mu.mRadio(seed.id);
      if (dead) return;
      const list = songItems(r.items);
      if (!list.length) { playList(artistHead(), songItems(page.songs), 0); return; }
      playList({ id: `radio:${id}`, title: `${page.name} radio`, channel: page.name, thumbnail: page.thumbnail }, list, 0, { say: false });
      toast(`${page.name} radio`);
    } catch { toast("Couldn't start the radio right now."); } finally { if (!dead) btn.disabled = false; }
  }

  function paint() {
    const top = songItems(page.songs);
    const saved = inLibrary(id);
    const desc = page.description || '';
    const shuffleBtn = h('button', { class: 'btn btn-primary btn-lg', onClick: (e) => shuffleAll(e.currentTarget) }, icon('shuffle', 18), h('span', { class: 'lbl' }, 'Shuffle all'));
    const radioBtn = h('button', { class: 'btn', onClick: (e) => startRadio(e.currentTarget), title: 'Endless mix of songs like theirs' }, icon('refresh', 18), 'Radio');
    const saveBtn = h('button', { class: 'btn', onClick: () => { const on = toggleLibrary(asItem()); saveBtn.replaceChildren(icon(on ? 'bookmarkFill' : 'bookmark', 18), on ? 'Saved' : 'Save artist'); toast(on ? 'Added to your artists' : 'Removed from your artists'); } },
      icon(saved ? 'bookmarkFill' : 'bookmark', 18), saved ? 'Saved' : 'Save artist');
    headBox.replaceChildren(
      h('div', { class: 'mu-art mu-art-round' }, page.thumbnail ? h('img', { src: page.thumbnail, alt: '', referrerpolicy: 'no-referrer' }) : placeholderArt({ kind: 'artist' }, 56)),
      h('div', { class: 'mu-meta' },
        h('div', { class: 'muted small' }, 'Artist'),
        h('h1', null, page.name || 'Artist'),
        h('div', { class: 'muted' }, [page.subscribers, page.listeners].filter(Boolean).join(' • ')),
        desc && h('p', { class: 'mu-desc muted' }, desc.length > 260 ? `${desc.slice(0, 260).replace(/\s+\S*$/, '')}… ` : desc,
          desc.length > 260 && h('a', { href: '#', onClick: (e) => { e.preventDefault(); e.currentTarget.parentElement.textContent = desc; } }, 'More')),
        h('div', { class: 'watch-actions' },
          shuffleBtn,
          top.length > 0 && h('button', { class: 'btn', onClick: () => playList(artistHead(), top, 0) }, icon('play', 18), 'Play'),
          radioBtn,
          top.length > 0 && h('button', { class: 'btn', onClick: () => { enqueue(top); toast(`Added ${top.length} songs to the queue`); } }, icon('queueAdd', 18), 'Add to queue'),
          h('button', { class: 'btn', title: 'Put all their songs in one of your playlists', onClick: (e) => addAllToPlaylist(e.currentTarget) }, icon('playlist', 18), 'Add all to playlist'),
          saveBtn,
          h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'))));

    const kids = [];
    if (page.degraded) kids.push(h('div', { class: 'bt-notice' }, 'YouTube Music did not answer, so this page shows the artist’s YouTube channel instead. Shuffle all still works.'));
    if (top.length) {
      const list = h('div');
      const draw = (items, showAll) => list.replaceChildren(songRows(items, artistHead(), { limit: showAll ? 0 : 5 }));
      draw(top, false);
      const moreBtn = h('button', { class: 'btn', onClick: async (e) => {
        const b = e.currentTarget;
        b.disabled = true; b.textContent = 'Loading…';
        try {
          const all = await getAll();
          if (dead) return;
          draw(all.length ? all : top, true);
          b.replaceWith(h('span', { class: 'muted small' }, `${all.length} songs`));
        } catch { b.disabled = false; b.textContent = 'Show all songs'; toast("Couldn't load every song right now."); }
      } }, 'Show all songs');
      kids.push(shelf('Top songs', list, top.length >= 1 ? moreBtn : ''));
    }
    if (page.albums.length) kids.push(shelf('Albums', grid(page.albums)));
    if (page.singles.length) kids.push(shelf('Singles & EPs', grid(page.singles)));
    if (page.videos.length) kids.push(shelf('Videos', grid(mu.songs(page.videos))));
    if (page.playlists.length) kids.push(shelf('Playlists', grid(page.playlists)));
    if (page.related.length) kids.push(shelf('Fans might also like', grid(page.related)));
    if (!kids.length) kids.push(emptyState('music', 'Nothing here yet', 'YouTube Music has no songs for this artist.'));
    bodyBox.replaceChildren(...kids);
    document.title = `${page.name || 'Artist'} – Couchside`;
  }

  mu.mArtist(id).then((p) => {
    if (dead) return;
    page = { songs: [], albums: [], singles: [], videos: [], related: [], playlists: [], ...p };
    paint();
  }).catch((err) => {
    if (dead) return;
    headBox.replaceChildren();
    bodyBox.replaceChildren(errorBox(err, { retry: () => renderArtist(id) }));
  });
  return () => { dead = true; };
}

// ----------------------------------------------------- album / playlist page --
function renderCollection(type, id) {
  if (!id) { navigate(href(routes.music()), { replace: true }); return null; }
  let dead = false;
  const headBox = h('div', { class: 'mu-head' });
  const listBox = h('div');
  mount(h('div', { class: 'bt mu' }, headBox, listBox));
  listBox.replaceChildren(skeletonRows(8));

  (type === 'album' ? mu.mAlbum(id) : mu.mPlaylist(id)).then((data) => {
    if (dead) return;
    const items = songItems(data.items);
    const kind = type === 'album' ? 'album' : 'mplaylist';
    const head = { id: `${type}:${data.id || id}`, title: data.title || (type === 'album' ? 'Album' : 'Playlist'), channel: data.channel || '', thumbnail: data.thumbnail || items[0]?.thumbnail || '' };
    const saved = inLibrary(data.id || id);
    const saveBtn = h('button', { class: 'btn', onClick: () => { const on = toggleLibrary({ kind, id: data.id || id, title: head.title, channel: head.channel, thumbnail: head.thumbnail, year: data.year }); saveBtn.replaceChildren(icon(on ? 'bookmarkFill' : 'bookmark', 18), on ? 'Saved' : 'Save'); toast(on ? 'Saved to your library' : 'Removed from your library'); } },
      icon(saved ? 'bookmarkFill' : 'bookmark', 18), saved ? 'Saved' : 'Save');
    const artistId = data.artist_id || items.find((i) => i.artistId)?.artistId;
    headBox.replaceChildren(
      h('div', { class: 'mu-art' }, head.thumbnail ? h('img', { src: head.thumbnail, alt: '', referrerpolicy: 'no-referrer' }) : placeholderArt({ kind: 'album' }, 56)),
      h('div', { class: 'mu-meta' },
        h('div', { class: 'muted small' }, type === 'album' ? 'Album' : 'Playlist'),
        h('h1', null, head.title),
        h('div', { class: 'muted' },
          head.channel && (artistId && type === 'album' ? h('a', { href: href(routes.music('artist', artistId)), onClick: (e) => { e.preventDefault(); navigate(href(routes.music('artist', artistId))); } }, head.channel) : head.channel),
          [data.year, items.length ? `${items.length} songs` : '', mu.total(items)].filter(Boolean).map((t) => ` • ${t}`).join('')),
        h('div', { class: 'watch-actions' },
          h('button', { class: 'btn btn-primary btn-lg', onClick: () => playList(head, items, 0) }, icon('play', 18), 'Play'),
          items.length > 1 && h('button', { class: 'btn', onClick: () => playList(head, items, 0, { shuffle: true, say: false }) }, icon('shuffle', 18), 'Shuffle'),
          items.length > 0 && h('button', { class: 'btn', onClick: () => { enqueue(items); toast(`Added ${items.length} songs to the queue`); } }, icon('queueAdd', 18), 'Add to queue'),
          items.length > 0 && h('button', { class: 'btn', onClick: () => openAddDialog(items, { name: head.title, word: 'song' }) }, icon('playlist', 18), 'Add to playlist'),
          saveBtn,
          h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'),
          h('button', { class: 'btn', onClick: () => copyText(type === 'album' && data.playlist ? `https://music.youtube.com/playlist?list=${data.playlist}` : `https://music.youtube.com/playlist?list=${data.id || id}`).then(() => toast('Link copied')) }, icon('copy', 18), 'Copy link'))));
    listBox.replaceChildren(items.length ? songRows(items, head) : emptyState('music', 'No playable songs here', 'This one is empty or not available in your region.'));
    document.title = `${head.title} – Couchside`;
  }).catch((err) => {
    if (dead) return;
    headBox.replaceChildren();
    listBox.replaceChildren(errorBox(err, { retry: () => renderCollection(type, id) }));
  });
  return () => { dead = true; };
}
