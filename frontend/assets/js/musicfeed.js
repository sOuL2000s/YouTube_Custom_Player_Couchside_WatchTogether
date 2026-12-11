// "Made for you" on the Music home: songs picked from the artists you listen to, similar artists and YouTube Music's radio.
// The taste profile lives in this browser (see taste.js); only a short summary is posted to /api/music/foryou.
import { h, icon } from './util.js';
import { on } from './state.js';
import { apiPost } from './api.js';
import { toast } from './toast.js';
import { videoRow, videoCard, skeletonRows, emptyState } from './ui.js';
import * as taste from './taste.js';
import { songs, shuffled } from './music.js';
import { startPlaylist } from './player.js';

const CACHE = 'ytp.musicforyou';
let memo = null;                                               // { at, data } for this visit

const cached = () => { try { const c = JSON.parse(localStorage.getItem(CACHE) || 'null'); return c && c.data ? c : null; } catch { return null; } };

export async function loadMusicForYou({ force = false } = {}) {
  if (!force && memo && Date.now() - memo.at < 5 * 60000) return memo;
  const data = await apiPost('/api/music/foryou', { profile: taste.musicSummary(), limit: 30 }, { timeout: 70000 });
  memo = { at: Date.now(), data };
  try { localStorage.setItem(CACHE, JSON.stringify({ at: memo.at, data: { ...data, songs: (data.songs || []).slice(0, 30) } })); } catch { /* storage full */ }
  return memo;
}

/** Fills `container`; returns a cleanup function. */
export function renderMusicFeed(container, { alive = () => true } = {}) {
  let dead = false, run = 0;
  const body = h('div');
  container.replaceChildren(body);

  const ok = () => !dead && alive();
  const section = (title, node, extra) => h('section', { class: 'bt-section' }, h('div', { class: 'comments-head' }, h('h2', null, title), extra || ''), node);

  const dismiss = (item, row, block) => {
    if (block) taste.blockArtist(item); else taste.dismissSong(item);
    row.classList.add('fy-gone');
    setTimeout(() => row.remove(), 250);
    if (memo) memo.data.songs = memo.data.songs.filter((s) => s.id !== item.id && !(block && (s.artist_id || s.channel) === (item.artistId || item.channel)));
    toast(block ? `You won't see ${String(item.channel || 'that artist').split(',')[0]} here` : "Got it. We'll play less like this", {
      timeout: 5000, action: { label: 'Undo', onClick: () => { if (block) taste.unblockArtist(item); else taste.undismissSong(item.id); paint(true); } },
    });
  };

  const songRow = (item, i, all) => {
    const entries = ['-', { icon: 'x', label: 'Not interested', onClick: () => dismiss(item, row, false) },
      item.channel && { icon: 'trash', label: `Don't recommend ${String(item.channel).split(',')[0].slice(0, 28)}`, onClick: () => dismiss(item, row, true) }];
    const row = videoRow(item, { compact: true, index: i + 1, extraEntries: entries });
    if (item.reason) row.querySelector('.row-text')?.append(h('div', { class: 'fy-reason', title: 'Why you are seeing this' }, icon('info', 12), item.reason));
    row.addEventListener('click', (e) => {                       // a click starts the whole mix at that song
      if (e.target.closest('.card-more, button, a[href*="/music/"]') || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
      e.preventDefault(); e.stopPropagation();
      startPlaylist({ id: 'mu:foryou', title: 'Made for you', items: all, count: all.length }, { index: i });
    }, true);
    return row;
  };

  const draw = (data, stale = false) => {
    const list = songs(data.songs).map((s, i) => ({ ...s, reason: data.songs[i]?.reason }));
    const kids = [];
    const n = taste.musicPlays();
    kids.push(h('div', { class: 'fy-note muted small' },
      !taste.tasteOn() ? 'The personalised feed is off. Nothing is being learned.'
        : data.cold ? 'Listen to a few songs and this learns your taste. Until then: what is popular right now. It stays on this device.'
          : `Picked from the artists you listen to (${n} so far), similar artists and radio. This stays on this device; the server only sees a short summary to find songs.`));
    if (list.length) {
      const play = (shuffle) => startPlaylist({ id: 'mu:foryou', title: 'Made for you', items: shuffle ? shuffled(list) : list, count: list.length }, { index: 0 });
      kids.push(section('Made for you', h('div', { class: 'rows' }, list.map((s, i) => songRow(s, i, list))),
        h('div', { class: 'fy-actions' },
          h('button', { class: 'btn btn-primary', onClick: () => play(false) }, icon('play', 16), 'Play'),
          h('button', { class: 'btn', onClick: () => play(true) }, icon('shuffle', 16), 'Shuffle'),
          h('button', { class: 'btn', onClick: () => paint(true) }, icon('refresh', 16), 'Refresh'),
          h('label', { class: 'fy-switch' }, h('input', { type: 'checkbox', checked: taste.tasteOn(), onChange: (e) => { taste.setTasteOn(e.target.checked); paint(true); } }), 'Personalise'),
          h('button', { class: 'btn', onClick: () => { if (confirm('Forget everything the feed has learned about you?')) { taste.resetTaste(); toast('Taste reset'); paint(true); } } }, icon('trash', 16), 'Reset'))));
    }
    if (data.artists?.length) kids.push(section('Your artists', h('div', { class: 'grid grid-tight' }, data.artists.map((a) => videoCard(a)))));
    if (data.albums?.length) kids.push(section('New from your artists', h('div', { class: 'grid grid-tight' }, data.albums.map((a) => videoCard(a)))));
    if (data.discover?.length) kids.push(section('Discover similar artists', h('div', { class: 'grid grid-tight' }, data.discover.map((a) => videoCard(a)))));
    body.replaceChildren(...kids);
    if (stale) body.classList.add('stale'); else body.classList.remove('stale');
  };

  async function paint(force = false) {
    const my = ++run;
    if (!taste.tasteOn()) {
      body.replaceChildren(emptyState('info', 'Personalised feed is off', 'Turn on “Personalise” to get songs picked for you.', { label: 'Turn on', onClick: () => { taste.setTasteOn(true); paint(true); } }));
      return;
    }
    if (!force && !body.children.length) {
      const c = cached();
      if (c) draw(c.data, true);                                 // show the last feed at once, refresh in the background
    }
    if (!body.children.length) body.replaceChildren(skeletonRows(6, true));
    try {
      const r = await loadMusicForYou({ force });
      if (!ok() || my !== run) return;
      draw(r.data);
    } catch {
      if (!ok() || my !== run) return;
      if (!body.querySelector('.rows')) body.replaceChildren();   // nothing to show and nothing to say: the rest of the page still works
    }
  }
  paint();
  const off = on('taste', () => {});
  return () => { dead = true; off && off(); };
}
