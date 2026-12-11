// Spotify mode pages:  #/spotify  #/spotify/search/<q>  #/spotify/open  #/spotify/c/<type>/<id>  #/spotify/play/<sp_type_id>
//
// Playback itself lives in player.js (the Spotify engine is just another engine there); this file is the browsing UI.
import { $, h, icon, store, copyText, fmtDuration } from './util.js';
import { S, on, emit, saveSettings, updateHistoryMeta, persistCurrent } from './state.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';
import { toast } from './toast.js';
import { playItem, enqueue, startPlaylist, togglePip, currentWatchHref } from './player.js';
import { openRoomDialog, roomActive } from './roomui.js';
import { chip, emptyState, skeletonGrid, skeletonRows, errorBox, videoCard, videoRow } from './ui.js';
import { paintPipButtons } from './mini.js';
import * as sp from './spotify.js';
import { renderForYouShelf } from './taste.js';

const view = () => $('#view');
const mount = (...nodes) => { const v = view(); v.replaceChildren(...nodes); v.scrollTop = 0; return v; };
const spDebounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

export function renderSpotify({ segs }) {
  switch (segs[1] || '') {
    case 'search': return renderSearch(segs.slice(2).join('/'));
    case 'open': return renderOpen();
    case 'c': return renderCollection(segs[2], segs[3]);
    case 'play': return renderPlay(segs[2]);
    default: return renderHome();
  }
}

// ------------------------------------------------------------------- shared --
const LIB = 'ytp.spLib';
const library = () => store.get(LIB, []) || [];
function remember(item) {
  if (!item || sp.splitId(item.id)?.type === 'track' || sp.splitId(item.id)?.type === 'episode') return;
  const keep = { kind: 'spotify', id: item.id, title: item.title, channel: item.channel, thumbnail: item.thumbnail, spotify: item.spotify || sp.splitId(item.id) };
  store.set(LIB, [keep, ...library().filter((x) => x.id !== item.id)].slice(0, 30));
}

/** A pasted link goes to the right page, anything else is a search. */
export function goSpotify(text) {
  const t = String(text || '').trim();
  if (!t) return;
  const p = sp.parseSpotify(t);
  if (!p) return navigate(href(routes.spotify('search', t)));
  if (p.type === 'track' || p.type === 'episode') navigate(href(routes.spotify('play', sp.itemIdFor(p.type, p.id))));
  else navigate(href(routes.spotify('c', p.type, p.id)));
}

function findForm(initial = '', { autofocus = false } = {}) {
  const input = h('input', { type: 'text', value: initial, placeholder: 'Search songs, albums, artists, playlists… or paste a Spotify link', 'aria-label': 'Search Spotify', autocapitalize: 'off', spellcheck: 'false' });
  const form = h('form', { class: 'bt-search', onSubmit: (e) => { e.preventDefault(); goSpotify(input.value); } }, input, h('button', { class: 'btn btn-primary', type: 'submit' }, icon('search', 18), 'Go'));
  if (autofocus) queueMicrotask(() => input.focus());
  return form;
}

function setupNotice() {
  const box = h('div', { class: 'bt-notice sp-notice', hidden: true });
  sp.spotifyStatus().then((st) => {
    if (st.configured || st.unknown) return;
    box.hidden = false;
    box.replaceChildren(
      h('strong', null, 'Search is switched off on this server. '),
      'You can still paste any Spotify song, album, playlist, artist or podcast link and play it. ',
      'To turn on search, browsing and track lists, the site owner adds a free Spotify developer app: set ',
      h('code', null, 'SPOTIFY_CLIENT_ID'), ' and ', h('code', null, 'SPOTIFY_CLIENT_SECRET'), ' on the server (see the README).');
  });
  return box;
}

const grid = (items) => h('div', { class: 'grid' }, items.map((i) => videoCard(i, { showAvatar: false })));
const shelf = (title, node, extra) => h('section', { class: 'bt-section' }, h('div', { class: 'comments-head' }, h('h2', null, title), extra || ''), node);

// --------------------------------------------------------------------- home --
function renderHome() {
  let dead = false;
  const recent = S.history.filter((i) => i.kind === 'spotify').slice(0, 12);
  const lib = library();
  const news = h('div');
  const forYou = h('div');
  mount(h('div', { class: 'bt sp' },
    h('div', { class: 'bt-hero sp-hero' },
      h('h1', null, 'Spotify'),
      h('p', { class: 'muted' }, 'Play songs, albums, playlists and podcasts from Spotify, together with friends: just like YouTube and torrents. Paste a link or search.'),
      findForm('', { autofocus: false }),
      h('div', { class: 'muted small' }, 'Songs play in Spotify\'s own player. Log in to Spotify in this browser for full songs; or choose “YouTube” below to play every song in full without an account.'),
      viaPicker()),
    setupNotice(),
    forYou,
    recent.length ? shelf('Recently played', h('div', { class: 'rows' }, recent.map((i) => videoRow(i, { compact: true })))) : '',
    lib.length ? shelf('Your albums and playlists', grid(lib)) : '',
    news));

  renderForYouShelf(forYou, { alive: () => !dead });
  sp.spotifyStatus().then(async (st) => {
    if (!st.configured || dead) return;
    news.replaceChildren(shelf('New releases', skeletonGrid(6)));
    try {
      const r = await sp.spNew();
      if (!dead) news.replaceChildren(r.items?.length ? shelf('New releases', grid(r.items)) : '');
    } catch { if (!dead) news.replaceChildren(); }
  });
  return () => { dead = true; };
}

function viaPicker() {
  const sel = h('select', { 'aria-label': 'How songs are played', onChange: (e) => { saveSettings({ spotifyVia: e.target.value }); toast(e.target.value === 'youtube' ? 'Songs now play in full via YouTube' : 'Songs now play in the Spotify player'); } },
    h('option', { value: 'spotify', selected: S.settings.spotifyVia !== 'youtube' }, 'Spotify player'),
    h('option', { value: 'youtube', selected: S.settings.spotifyVia === 'youtube' }, 'YouTube (full songs, no account needed)'));
  return h('label', { class: 'select inline' }, 'Play songs with ', sel);
}

// ------------------------------------------------------------------- search --
const GROUPS = [['track', 'Songs'], ['album', 'Albums'], ['artist', 'Artists'], ['playlist', 'Playlists'], ['show', 'Podcasts'], ['episode', 'Episodes']];

function renderSearch(q) {
  let dead = false;
  const out = h('div');
  mount(h('div', { class: 'bt sp' }, findForm(q, { autofocus: !q }), setupNotice(), out));
  if (!q) { out.replaceChildren(emptyState('search', 'Search Spotify', 'Songs, albums, artists, playlists and podcasts.')); return null; }
  const p = sp.parseSpotify(q);
  if (p) { goSpotify(q); return null; }
  out.replaceChildren(skeletonRows(6));
  sp.spSearch(q).then((r) => {
    if (dead) return;
    const groups = GROUPS.map(([k, label]) => [k, label, r.groups?.[k] || []]).filter(([, , items]) => items.length);
    if (!groups.length) { out.replaceChildren(emptyState('search', `Nothing found for “${q}”`, 'Try different words, or paste a Spotify link.')); return; }
    let active = 'all';
    const body = h('div');
    const chips = h('div', { class: 'chips' });
    const paint = () => {
      chips.replaceChildren(chip('All', { active: active === 'all', onClick: () => { active = 'all'; paint(); } }),
        ...groups.map(([k, label]) => chip(label, { active: active === k, onClick: () => { active = k; paint(); } })));
      body.replaceChildren(...groups.filter(([k]) => active === 'all' || active === k).map(([k, label, items]) =>
        shelf(label, k === 'track' || k === 'episode' ? h('div', { class: 'rows' }, items.slice(0, active === 'all' ? 6 : 30).map((i) => videoRow(i, { compact: true }))) : grid(items.slice(0, active === 'all' ? 6 : 30)))));
    };
    paint();
    out.replaceChildren(chips, body);
  }).catch((err) => {
    if (dead) return;
    out.replaceChildren(err?.code === 'spotify_not_configured'
      ? emptyState('link', 'Search is not set up on this server', 'Paste a Spotify link instead, or ask the site owner to add Spotify credentials (see the README).')
      : errorBox(err, { retry: () => renderSearch(q) }));
  });
  return () => { dead = true; };
}

// --------------------------------------------------------------- open a link --
function renderOpen() {
  const input = h('input', { type: 'text', placeholder: 'https://open.spotify.com/track/…   or   spotify:album:…', 'aria-label': 'Spotify link' });
  const msg = h('div', { class: 'muted small' });
  const go = () => {
    const p = sp.parseSpotify(input.value);
    if (!p) { msg.textContent = 'That doesn\'t look like a Spotify link. In Spotify choose Share → Copy link.'; return; }
    goSpotify(input.value);
  };
  mount(h('div', { class: 'bt sp' }, h('div', { class: 'bt-hero sp-hero' }, h('h1', null, 'Open a Spotify link'),
    h('p', { class: 'muted' }, 'Paste a song, album, playlist, artist or podcast link.'),
    h('form', { class: 'bt-search', onSubmit: (e) => { e.preventDefault(); go(); } }, input, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Open')), msg)));
  queueMicrotask(() => input.focus());
  return null;
}

// --------------------------------------------------------------- collections --
function renderCollection(type, sid) {
  const id = sp.itemIdFor(type, sid);
  if (!sp.splitId(id) || !['album', 'playlist', 'artist', 'show'].includes(type)) { navigate(href(routes.spotify()), { replace: true }); return null; }
  let dead = false;
  const headBox = h('div', { class: 'sp-head' });
  const listBox = h('div');
  mount(h('div', { class: 'bt sp' }, headBox, listBox));
  listBox.replaceChildren(skeletonRows(8));

  const paintHead = (head, items, listed) => {
    const playAll = (shuffle) => {
      if (listed && items.length) {
        startPlaylist({ id: `sp:${head.id}`, title: head.title, channel: head.channel, thumbnail: head.thumbnail, items, count: items.length }, { shuffle });
        navigate(href(routes.spotify('play', S.current?.id || items[0].id)));
      } else { playItem(head, { force: true }); navigate(href(routes.spotify('play', head.id))); }   // no track list: Spotify's own player plays the whole thing
    };
    headBox.replaceChildren(
      h('div', { class: 'sp-art' }, head.thumbnail ? h('img', { src: head.thumbnail, alt: '', referrerpolicy: 'no-referrer' }) : icon('music', 56)),
      h('div', { class: 'sp-meta' },
        h('div', { class: 'muted small' }, type === 'show' ? 'Podcast' : type[0].toUpperCase() + type.slice(1)),
        h('h1', null, head.title),
        h('div', { class: 'muted' }, [head.channel, listed ? `${items.length} ${type === 'show' ? 'episodes' : 'songs'}` : ''].filter(Boolean).join(' • ')),
        h('div', { class: 'watch-actions' },
          h('button', { class: 'btn btn-primary', onClick: () => playAll(false) }, icon('play', 18), 'Play'),
          listed && items.length > 1 && h('button', { class: 'btn', onClick: () => playAll(true) }, icon('shuffle', 18), 'Shuffle'),
          listed && items.length > 0 && h('button', { class: 'btn', onClick: () => { enqueue(items); toast(`Added ${items.length} to the queue`); } }, icon('queueAdd', 18), 'Add all to queue'),
          h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'),
          h('a', { class: 'btn', href: sp.openUrl(head.id), target: '_blank', rel: 'noopener' }, icon('external', 18), 'Open in Spotify'))));
  };

  const start = (head, items, i) => {
    startPlaylist({ id: `sp:${head.id}`, title: head.title, channel: head.channel, thumbnail: head.thumbnail, items, count: items.length }, { index: i });
    navigate(href(routes.spotify('play', S.current?.id || items[i].id)));
  };

  sp.spCollection(id).then(({ head, items }) => {
    if (dead) return;
    remember(head);
    paintHead(head, items, true);
    if (!items.length) { listBox.replaceChildren(emptyState('music', 'No playable songs here', 'This one is empty or not available in the server\'s Spotify market.')); return; }
    const list = h('div', { class: 'rows' }, items.map((it, i) => {
      const row = videoRow(it, { compact: true, index: i + 1 });
      row.addEventListener('click', (e) => {                       // inside a list a click starts the list at that song
        if (e.target.closest('.card-more, button') || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
        e.preventDefault(); e.stopPropagation(); start(head, items, i);
      }, true);
      return row;
    }));
    listBox.replaceChildren(list);
  }).catch(async (err) => {
    if (dead) return;
    if (err?.code === 'spotify_not_configured') {                  // no track list without credentials: the embed shows (and plays) the whole thing
      try {
        const { item } = await sp.spResolve(id);
        if (dead) return;
        remember(item);
        paintHead(item, [], false);
        listBox.replaceChildren(h('div', { class: 'bt-notice sp-notice' }, 'The track list needs Spotify credentials on the server. Play opens it in Spotify\'s own player, which shows the list and plays it.'));
        return;
      } catch { /* fall through to the error box */ }
    }
    listBox.replaceChildren(errorBox(err, { retry: () => renderCollection(type, sid) }));
  });
  return () => { dead = true; };
}

// ---------------------------------------------------------------- play page --
function renderPlay(id) {
  const parts = sp.splitId(id);
  if (!parts) { navigate(href(routes.spotify()), { replace: true }); return null; }
  let dead = false;
  const offs = [];
  const slot = h('div', { id: 'playerSlot', class: 'player-slot sp-slot' },
    h('div', { class: 'slot-pip' }, icon('mini', 44), h('strong', null, 'Playing in the miniplayer'),
      h('span', { class: 'muted' }, 'Press i, or expand it to bring the player back here.'),
      h('button', { class: 'btn btn-primary', onClick: () => togglePip(false) }, 'Expand player')));
  const info = h('div', { class: 'watch-info' });
  const side = h('aside', { class: 'watch-side', 'aria-label': 'Up next' });
  mount(h('div', { class: `watch bt-watch sp-watch${S.settings.theater ? ' theater' : ''}` }, h('div', { class: 'watch-main' }, slot, info), side));

  // adopt what is playing, or start it from the link alone (a shared link / page reload)
  if (S.current?.id !== id || S.current.restored) {
    const known = S.current?.id === id ? S.current : null;
    playItem(known ? { ...known, restored: undefined } : { kind: 'spotify', id, title: parts.type === 'episode' ? 'Podcast episode' : 'Spotify', channel: '', spotify: { type: parts.type, id: parts.id } }, { autoplay: true, force: true, start: known?.start || null });
  }
  // fill in title / artwork (the embed does not tell us)
  sp.spResolve(id).then(({ item }) => {
    if (dead || !item) return;
    remember(item);
    if (S.current?.id === id && (!S.current.title || S.current.title === 'Spotify' || S.current.title === 'Podcast episode' || !S.current.thumbnail)) {
      const patch = { title: item.title, channel: item.channel, thumbnail: item.thumbnail, duration: S.current.duration || item.duration, spotify: item.spotify || S.current.spotify };
      Object.assign(S.current, patch);
      updateHistoryMeta(id, { title: patch.title, channel: patch.channel, thumbnail: patch.thumbnail, duration: patch.duration });
      persistCurrent();
      emit('current', S.current);
    }
  }).catch(() => {});

  const paintInfo = () => {
    const c = S.current?.id === id ? S.current : null;
    const pip = h('button', { class: 'btn', 'data-pip-toggle': '', onClick: () => togglePip() }, icon('mini', 18), h('span', { class: 'pip-label' }, 'Miniplayer'));
    info.replaceChildren(
      h('h1', { class: 'watch-title' }, c?.title || 'Spotify'),
      h('div', { class: 'muted' }, c?.channel || ''),
      h('div', { class: 'watch-actions' },
        c && h('button', { class: 'btn', onClick: () => enqueue(c) }, icon('queueAdd', 18), 'Queue'),
        c && h('button', { class: 'btn', onClick: () => enqueue(c, { next: true }) }, icon('playNext', 18), 'Play next'),
        h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'),
        parts.type === 'track' && h('button', { class: 'btn', title: 'Find this song on YouTube and play it in full', onClick: () => playItem(c || S.current, { via: 'youtube', force: true }) }, icon('film', 18), 'Play full song via YouTube'),
        h('button', { class: 'btn', onClick: () => copyText(sp.openUrl(id)).then(() => toast('Link copied')) }, icon('copy', 18), 'Copy link'),
        h('a', { class: 'btn', href: sp.openUrl(id), target: '_blank', rel: 'noopener' }, icon('external', 18), 'Open in Spotify')),
      h('div', { class: 'watch-tools' }, viaPicker(), pip),
      h('p', { class: 'muted small' }, 'Spotify plays full songs only when you are logged in to Spotify in this browser. Otherwise it plays 30-second previews. In a Watch Together room each person hears it through their own Spotify; “YouTube” plays the same full song for everyone, in sync.'));
    queueMicrotask(paintPipButtons);
  };

  const paintSide = () => {
    const ctx = S.ctx && !S.ctx.native && String(S.ctx.id || '').startsWith('sp:') ? S.ctx : null;
    const list = ctx ? ctx.items : S.queue;
    side.replaceChildren(h('h3', { class: 'drawer-sub' }, ctx ? ctx.title : 'Up next'));
    if (!list.length) { side.append(h('div', { class: 'muted pad' }, ctx ? '' : 'Your queue is empty. Add songs with the ⋮ menu.')); return; }
    side.append(h('div', { class: 'rows' }, list.slice(0, 200).map((it, i) => videoRow(it, { compact: true, index: i + 1, active: it.id === S.current?.id }))));
  };

  paintInfo(); paintSide();
  const repaintSide = spDebounce(paintSide, 80);
  offs.push(on('ctx', repaintSide), on('queue', repaintSide), on('pip', paintPipButtons), on('settings', () => paintInfo()));
  offs.push(on('current', (c) => {
    if (dead || !c?.id) return;
    if (c.kind !== 'spotify') { const to = currentWatchHref(); if (to) navigate(to, { replace: true }); return; }     // the room (or the queue) moved on to something else
    if (c.id !== id) { navigate(href(routes.spotify('play', c.id)), { replace: true }); return; }
    paintInfo(); repaintSide();
  }));
  return () => { dead = true; offs.forEach((o) => o && o()); };
}
