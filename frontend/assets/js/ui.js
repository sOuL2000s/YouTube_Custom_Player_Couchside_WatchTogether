// Reusable UI building blocks: cards, rows, chips, menus, skeletons, error boxes.
import { h, icon, clear, fmtDuration, fmtViews, timeAgo, initialOf, hueOf, thumbFor, copyText, watchUrl } from './util.js';
import { S, emit, toggleSaved, isSaved, removeHistory, watchedFraction, isTorrent } from './state.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';
import { playItem, enqueue, openOnYouTube } from './player.js';
import { toast } from './toast.js';

// ------------------------------------------------------------------ pieces --
export function avatar(name, src, size = 36) {
  const box = h('span', { class: 'avatar', style: `width:${size}px;height:${size}px;font-size:${Math.round(size * 0.45)}px;background:hsl(${hueOf(name || '?')} 45% 40%)` }, initialOf(name));
  if (src) {
    const img = h('img', { src, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' });
    img.addEventListener('error', () => img.remove());
    box.append(img);
  }
  return box;
}

/** A thumbnail, with the red "how much you watched" bar along its bottom edge when the video was started before. */
export function thumb(item, opts = {}) {
  const wrap = thumbBase(item, opts);
  const f = item.music || item.live_status === 'is_live' ? 0 : watchedFraction(item.id);
  if (f > 0.01) wrap.append(h('div', { class: 'resume-bar', title: f >= 1 ? 'Watched' : `${Math.round(f * 100)}% watched` }, h('i', { style: `width:${Math.round(f * 100)}%` })));
  return wrap;
}

function thumbBase(item, { badge = true } = {}) {
  const wrap = h('div', { class: 'thumb' });
  if (item.kind === 'link') {                            // artwork when the provider gave us some, otherwise a tinted tile with the provider's name
    if (item.thumbnail) {
      const art = h('img', { alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer', src: item.thumbnail });
      art.addEventListener('error', () => art.remove());
      wrap.append(art);
    }
    wrap.append(h('div', { class: 'thumb-bt', style: `${item.thumbnail ? 'display:none;' : ''}background:linear-gradient(135deg,hsl(${hueOf(item.link?.url || item.title)} 50% 28%),hsl(${(hueOf(item.title) + 50) % 360} 50% 20%))` }, icon(item.link?.provider === 'web' ? 'globe' : 'film', 30)),
      h('span', { class: 'badge' }, ({ spotify: 'Spotify', soundcloud: 'SoundCloud', vimeo: 'Vimeo', twitch: 'Twitch', media: 'file', web: 'web' })[item.link?.provider] || 'link'));
    return wrap;
  }
  if (item.kind === 'torrent') {                         // no artwork for a torrent: a tinted tile with the file type
    const ext = (item.title.match(/\.(\w{2,4})$/) || [])[1] || 'video';
    wrap.append(h('div', { class: 'thumb-bt', style: `background:linear-gradient(135deg,hsl(${hueOf(item.torrent?.name || item.title)} 50% 28%),hsl(${(hueOf(item.title) + 50) % 360} 50% 20%))` }, icon('film', 30)),
      h('span', { class: 'badge' }, item.torrent?.size ? fmtSize(item.torrent.size) : 'torrent'));
    return wrap;
  }
  if (item.music || item.kind === 'artist' || item.kind === 'album' || item.kind === 'mplaylist') {     // cover art is square: show all of it on a dark tile
    wrap.classList.add('thumb-music');
    if (item.kind === 'artist') wrap.classList.add('thumb-artist');
    if (item.thumbnail) {
      const art = h('img', { alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer', src: item.thumbnail });
      art.addEventListener('error', () => { if (item.music && item.id && art.dataset.fb !== '1') { art.dataset.fb = '1'; art.src = thumbFor(item.id); } else art.remove(); });
      wrap.append(art);
    } else wrap.append(h('div', { class: 'thumb-bt', style: `background:linear-gradient(135deg,hsl(${hueOf(item.title)} 55% 30%),#121212)` }, icon(item.kind === 'artist' ? 'user' : 'music', 30)));
    if (item.kind === 'video' && badge && item.duration) wrap.append(h('span', { class: 'badge' }, fmtDuration(item.duration)));
    else if (item.kind === 'album') wrap.append(h('span', { class: 'badge badge-list' }, item.type || 'Album'));
    else if (item.kind === 'mplaylist') wrap.append(h('span', { class: 'badge badge-list' }, icon('playlist', 14), 'Playlist'));
    return wrap;
  }
  const img = h('img', { alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer', src: item.thumbnail || (item.id ? thumbFor(item.id) : '') });
  let tried = 0;
  img.addEventListener('error', () => {
    tried++;
    if (item.id && tried === 1) img.src = `https://i.ytimg.com/vi/${item.id}/hqdefault.jpg`;
    else if (item.id && tried === 2) img.src = `https://i.ytimg.com/vi/${item.id}/default.jpg`;
    else img.style.visibility = 'hidden';
  });
  wrap.append(img);
  if (badge) {
    if (item.live_status === 'is_live') wrap.append(h('span', { class: 'badge badge-live' }, 'LIVE'));
    else if (item.live_status === 'is_upcoming') wrap.append(h('span', { class: 'badge badge-up' }, 'UPCOMING'));
    else if (item.duration) wrap.append(h('span', { class: 'badge' }, fmtDuration(item.duration)));
    if (item.kind === 'playlist') wrap.append(h('span', { class: 'badge badge-list' }, icon('playlist', 14), item.video_count != null ? `${item.video_count} videos` : 'Playlist'));
  }
  return wrap;
}

export function metaLine(item) {
  const bits = [];
  if (item.kind === 'artist') return item.subtitle || 'Artist';
  if (item.kind === 'album') return [item.year, item.type && item.type !== 'Album' ? item.type : ''].filter(Boolean).join(' • ');
  if (item.kind === 'mplaylist') return item.subtitle || '';
  if (item.music) return item.album || '';
  if (item.live_status === 'is_live' && item.viewers != null) bits.push(`${fmtViews(item.viewers).replace('views', 'watching').replace('view', 'watching')}`);
  else if (item.view_count != null) bits.push(fmtViews(item.view_count));
  const when = item.timestamp ? timeAgo(item.timestamp) : '';
  if (when) bits.push(when);
  return bits.join(' • ');
}

export function chip(label, { active = false, onClick, title } = {}) {
  return h('button', { class: `chip${active ? ' active' : ''}`, title, 'aria-pressed': String(!!active), onClick }, label);
}

export function iconButton(name, label, onClick, cls = '') {
  return h('button', { class: `icon-btn ${cls}`, 'aria-label': label, title: label, onClick }, icon(name, 20));
}

// --------------------------------------------------------------- targets --
const fmtSize = (n) => { const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; n = Number(n) || 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return `${n >= 100 || !i ? n.toFixed(0) : n.toFixed(1)} ${u[i]}`; };

function openItem(item, { ctx = null } = {}) {
  if (item.kind === 'torrent' || item.kind === 'link') { playItem(item); return navigate(itemHref(item)); }
  if (item.kind === 'artist' || item.kind === 'album' || item.kind === 'mplaylist') return navigate(itemHref(item));
  if (item.kind === 'playlist') return navigate(href(routes.playlist(item.id)));
  if (item.kind === 'channel') return navigate(href(routes.channel(item.handle || item.id)));
  playItem(item);
  navigate(href(routes.watch({ id: item.id })));
}

export function itemHref(item) {
  if (item.kind === 'artist') return href(routes.music('artist', item.id));
  if (item.kind === 'album') return href(routes.music('album', item.id));
  if (item.kind === 'mplaylist') return href(routes.music('playlist', item.id));
  if (item.kind === 'torrent' && item.torrent) return href(routes.torrents('watch', item.torrent.hash, item.torrent.file));
  if (item.kind === 'link' && item.link) return href(routes.play(item.link.url, item.id));
  if (item.kind === 'playlist') return href(routes.playlist(item.id));
  if (item.kind === 'channel') return href(routes.channel(item.handle || item.id));
  return href(routes.watch({ id: item.id }));
}

function link(item, cls, ...children) {
  return h('a', {
    class: cls, href: itemHref(item),
    onClick: (e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault();
      openItem(item);
    },
  }, ...children);
}

// -------------------------------------------------------------- context menu --
let openMenu = null;
export function closeMenu() {
  if (openMenu) { openMenu.remove(); openMenu = null; }
}

export function showMenu(anchor, entries) {
  closeMenu();
  const menu = h('div', { class: 'menu', role: 'menu' }, entries.filter(Boolean).map((e) =>
    e === '-' ? h('hr') : e.header ? h('div', { class: 'menu-head' }, e.avatar || '', h('div', null, h('strong', null, e.label), e.sub && h('div', { class: 'muted small' }, e.sub))) : h('button', { class: 'menu-item', role: 'menuitem', onClick: () => { closeMenu(); e.onClick(); } }, icon(e.icon || 'info', 18), e.label)));
  document.body.append(menu);
  const r = anchor.getBoundingClientRect();
  const mw = menu.offsetWidth, mh = menu.offsetHeight;
  const left = Math.min(Math.max(8, r.right - mw), window.innerWidth - mw - 8);
  const top = r.bottom + mh + 8 > window.innerHeight ? Math.max(8, r.top - mh - 4) : r.bottom + 4;
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  openMenu = menu;
  menu.querySelector('button')?.focus();
  setTimeout(() => {
    const off = (e) => { if (!menu.contains(e.target)) { closeMenu(); document.removeEventListener('pointerdown', off, true); } };
    document.addEventListener('pointerdown', off, true);
  });
  menu.addEventListener('keydown', (e) => {
    const items = [...menu.querySelectorAll('button')];
    const i = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    else if (e.key === 'Escape') { closeMenu(); anchor.focus(); }
  });
}

const addToPlaylist = (item) => ({ icon: 'playlist', label: 'Add to playlist…', onClick: () => emit('ui:addToPlaylist', [item]) });      // playlists.js listens

export function itemMenuEntries(item, { inHistory = false, extraEntries = null } = {}) {
  if (item.kind === 'playlist') {
    return [
      { icon: 'play', label: 'Play playlist', onClick: () => navigate(href(routes.playlist(item.id, { autoplay: true }))) },
      { icon: 'external', label: 'Open on YouTube', onClick: () => window.open(`https://www.youtube.com/playlist?list=${item.id}`, '_blank', 'noopener') },
      { icon: 'link', label: 'Copy link', onClick: () => copyText(`https://www.youtube.com/playlist?list=${item.id}`).then(() => toast('Link copied')) },
    ];
  }
  if (item.kind === 'channel') return [];
  if (item.kind === 'artist' || item.kind === 'album' || item.kind === 'mplaylist') {
    return [{ icon: 'playlist', label: 'Open', onClick: () => navigate(itemHref(item)) }];
  }
  if (item.music) {
    return [
      { icon: 'playNext', label: 'Play next', onClick: () => enqueue(item, { next: true }) },
      { icon: 'queueAdd', label: 'Add to queue', onClick: () => enqueue(item) },
      addToPlaylist(item),
      item.artistId && { icon: 'user', label: 'Go to artist', onClick: () => navigate(href(routes.music('artist', item.artistId))) },
      { icon: isSaved(item.id) ? 'bookmarkFill' : 'bookmark', label: isSaved(item.id) ? 'Remove from Saved' : 'Save for later', onClick: () => { const on = toggleSaved(item); toast(on ? 'Saved' : 'Removed from Saved'); } },
      '-',
      { icon: 'link', label: 'Copy link', onClick: () => copyText(`https://music.youtube.com/watch?v=${item.id}`).then(() => toast('Link copied')) },
      { icon: 'external', label: 'Open in YouTube Music', onClick: () => window.open(`https://music.youtube.com/watch?v=${item.id}`, '_blank', 'noopener') },
      inHistory && '-',
      inHistory && { icon: 'trash', label: 'Remove from history', onClick: () => { removeHistory(item.id); emit('history'); } },
      ...(extraEntries || []),
    ];
  }
  if (item.kind === 'torrent') {
    return [
      { icon: 'playNext', label: 'Play next', onClick: () => enqueue(item, { next: true }) },
      { icon: 'queueAdd', label: 'Add to queue', onClick: () => enqueue(item) },
      addToPlaylist(item),
      { icon: 'download', label: 'Save to device…', onClick: () => openTorrentFiles(item) },
      { icon: 'link', label: 'Copy magnet link', onClick: () => copyText(item.torrent.magnet).then(() => toast('Magnet link copied')) },
    ];
  }
  return [
    { icon: 'playNext', label: 'Play next', onClick: () => enqueue(item, { next: true }) },
    { icon: 'queueAdd', label: 'Add to queue', onClick: () => enqueue(item) },
    addToPlaylist(item),
    { icon: isSaved(item.id) ? 'bookmarkFill' : 'bookmark', label: isSaved(item.id) ? 'Remove from Saved' : 'Save for later', onClick: () => { const on = toggleSaved(item); toast(on ? 'Saved' : 'Removed from Saved'); } },
    '-',
    { icon: 'link', label: 'Copy link', onClick: () => copyText(watchUrl(item.id)).then(() => toast('Link copied')) },
    { icon: 'external', label: 'Open on YouTube', onClick: () => openOnYouTube(item) },
    inHistory && '-',
    inHistory && { icon: 'trash', label: 'Remove from history', onClick: () => { removeHistory(item.id); emit('history'); } },
    ...(extraEntries || []),
  ];
}

/** Torrents are the only thing that can be saved to the device: open the torrent's file list, where "Save to device" lives. */
export function openTorrentFiles(item) {
  const hash = item?.torrent?.hash;
  if (hash) navigate(href(routes.torrents('t', hash)));
}

function moreBtn(item, opts) {
  const entries = itemMenuEntries(item, opts);
  if (!entries.length) return null;
  let dl = null;
  if (isTorrent(item) && item.torrent?.hash) {
    dl = h('button', { class: 'icon-btn dl-btn card-more', type: 'button', 'aria-label': 'Save to device', title: 'Save to device' }, icon('download', 20));
    dl.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); openTorrentFiles(item); });
  }
  const b = h('button', { class: 'icon-btn card-more', 'aria-label': 'More actions', title: 'More actions', 'aria-haspopup': 'menu' }, icon('more', 20));
  b.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); showMenu(b, itemMenuEntries(item, opts)); });
  return dl ? h('div', { class: 'item-acts' }, dl, b) : b;
}

// ------------------------------------------------------------------ cards --
/** Grid card (home, channel, playlist grids). */
export function videoCard(item, opts = {}) {
  const channelLink = item.music ? (item.artistId ? href(routes.music('artist', item.artistId)) : null)
    : item.channel_id || item.channel_handle ? href(routes.channel(item.channel_handle || item.channel_id)) : null;
  const plain = item.music || item.kind === 'artist' || item.kind === 'album' || item.kind === 'mplaylist';
  if (plain) opts = { ...opts, showAvatar: false };
  return h('article', { class: `card${item.kind === 'playlist' ? ' card-playlist' : ''}${plain ? ' card-music' : ''}` },
    link(item, 'card-thumb', thumb(item), opts.progress != null && h('div', { class: 'progress-bar' }, h('i', { style: `width:${Math.round(opts.progress * 100)}%` }))),
    h('div', { class: 'card-body' },
      opts.showAvatar !== false && item.kind !== 'playlist' && (channelLink
        ? h('a', { href: channelLink, class: 'card-avatar', tabindex: '-1', 'aria-hidden': 'true' }, avatar(item.channel, item.channel_avatar, 36))
        : h('span', { class: 'card-avatar' }, avatar(item.channel, item.channel_avatar, 36))),
      h('div', { class: 'card-text' },
        link(item, 'card-title', item.title || 'Untitled'),
        item.channel && (channelLink ? h('a', { class: 'card-sub', href: channelLink }, item.channel) : h('div', { class: 'card-sub' }, item.channel)),
        h('div', { class: 'card-sub' }, metaLine(item) || (item.kind === 'playlist' ? 'Playlist' : ''))),
      moreBtn(item, opts)));
}

/** Horizontal row (search results, up-next, history, saved, playlist items). */
export function videoRow(item, opts = {}) {
  const { compact = false, index = null, active = false, actions = null } = opts;
  if (item.kind === 'channel') return channelRow(item);
  const row = h('article', { class: `row${compact ? ' row-compact' : ''}${active ? ' active' : ''}`, 'data-id': item.id },
    index != null && h('span', { class: 'row-index' }, active ? icon('play', 14) : String(index)),
    link(item, 'row-thumb', thumb(item)),
    h('div', { class: 'row-text' },
      link(item, 'row-title', item.title || 'Untitled'),
      item.channel && (item.music && item.artistId
        ? h('div', { class: 'row-sub' }, h('a', { href: href(routes.music('artist', item.artistId)), onClick: (e) => { e.preventDefault(); e.stopPropagation(); navigate(href(routes.music('artist', item.artistId))); } }, item.channel))
        : h('div', { class: 'row-sub' }, item.channel)),
      metaLine(item) && h('div', { class: 'row-sub' }, metaLine(item)),
      !compact && item.description && h('div', { class: 'row-desc' }, item.description)),
    actions || moreBtn(item, opts));
  return row;
}

export function channelRow(ch) {
  const to = href(routes.channel(ch.handle || ch.id));
  return h('article', { class: 'row row-channel' },
    h('a', { class: 'row-avatar', href: to, onClick: (e) => { e.preventDefault(); navigate(to); } }, avatar(ch.title || ch.channel, ch.thumbnail || ch.avatar, 128)),
    h('div', { class: 'row-text' },
      h('a', { class: 'row-title', href: to, onClick: (e) => { e.preventDefault(); navigate(to); } }, ch.title || ch.channel || 'Channel'),
      h('div', { class: 'row-sub' }, [ch.handle, ch.subscribers != null ? `${fmtViews(ch.subscribers).replace(' views', '')} subscribers` : null].filter(Boolean).join(' • ')),
      ch.description && h('div', { class: 'row-desc' }, ch.description)));
}

// --------------------------------------------------------- states / loading --
export function skeletonGrid(n = 12) {
  return h('div', { class: 'grid', 'aria-busy': 'true' }, Array.from({ length: n }, () =>
    h('div', { class: 'card sk' }, h('div', { class: 'thumb sk-box' }), h('div', { class: 'card-body' }, h('span', { class: 'sk-circle' }), h('div', { class: 'card-text' }, h('div', { class: 'sk-line' }), h('div', { class: 'sk-line short' }))))));
}

export function skeletonRows(n = 6, compact = false) {
  return h('div', { class: 'rows', 'aria-busy': 'true' }, Array.from({ length: n }, () =>
    h('div', { class: `row sk${compact ? ' row-compact' : ''}` }, h('div', { class: 'row-thumb sk-box' }), h('div', { class: 'row-text' }, h('div', { class: 'sk-line' }), h('div', { class: 'sk-line short' })))));
}

export function emptyState(ic, title, text, action) {
  return h('div', { class: 'empty-state' }, icon(ic, 56), h('h2', null, title), text && h('p', null, text),
    action && h('button', { class: 'btn btn-primary', onClick: action.onClick }, action.label));
}

/** Friendly error box with the right recovery action for each backend error kind. */
export function errorBox(err, { retry = null, id = null } = {}) {
  const code = err?.code || '';
  const map = {
    bot_check: ['YouTube is asking the server to prove it is not a bot', 'This happens on shared cloud IPs. The embedded player still works; metadata may be limited. The site owner can fix this by setting YT_COOKIES or YT_PROXY on the backend.'],
    private: ['This is private', 'Private content can not be loaded. Sign in on YouTube to view it.'],
    not_found: ['Not found', 'It may have been removed, or the link is wrong.'],
    rate_limited: ['Too many requests', 'YouTube is rate-limiting the server. Wait a minute and retry.'],
    offline: ['Backend not reachable', 'The server could not be contacted. Check your connection or try again shortly.'],
  };
  const [title, text] = map[code] || ['Something went wrong', err?.message || 'Unexpected error.'];
  return h('div', { class: 'error-box', role: 'alert' }, icon('alert', 40), h('h3', null, title), h('p', null, text),
    h('div', { class: 'ov-actions' },
      retry && h('button', { class: 'btn btn-primary', onClick: retry }, 'Try again'),
      id && h('button', { class: 'btn', onClick: () => window.open(watchUrl(id), '_blank', 'noopener') }, 'Open on YouTube')));
}

/** Infinite scroll sentinel: calls load() when it comes into view. */
export function sentinel(load) {
  const el = h('div', { class: 'sentinel' });
  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) load();
  }, { rootMargin: '600px' });
  queueMicrotask(() => io.observe(el));
  el.stop = () => io.disconnect();
  return el;
}

export { clear };
