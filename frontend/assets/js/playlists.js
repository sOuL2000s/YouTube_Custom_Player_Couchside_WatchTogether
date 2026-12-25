// Your own playlists: made from the queue, the playing list or any video, kept in this browser (state.js: S.playlists, localStorage 'ytp.playlists').
//   #/playlists           all of them
//   #/playlists/<id>      one playlist: play, shuffle, queue, merge, select, reorder, sort, rename, delete
// They play through the ordinary playlist context (startPlaylist), so shuffle, loop, the up-next panel, the miniplayer
// and Watch Together need no special cases. Their context id is "my:<id>", which never ends up in a YouTube URL.
import { $, h, icon, clear, append, fmtDuration } from './util.js';
import { S, on, emit, queue, playlists, MAX_PLAYLIST_NAME } from './state.js';
import { api } from './api.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';
import { startPlaylist, enqueue, currentWatchHref, setCtx } from './player.js';
import { roomActive } from './room.js';
import { videoRow, emptyState, showMenu, itemMenuEntries } from './ui.js';
import { toast } from './toast.js';

const count = (n, word = 'video') => `${n} ${word}${n === 1 ? '' : 's'}`;
const coverOf = (p) => p.items.find((i) => i.thumbnail)?.thumbnail || '';
const linkTo = (id) => href(routes.playlists(id));
const mount = (...nodes) => { const v = $('#view'); clear(v); v.append(...nodes); };

/** Say so when the browser refused to store the change (storage full or blocked): it would be gone after a reload. */
function report(ok, message, action = null) {
  if (ok) toast(message, { timeout: 5000, action });
  else toast('This browser could not store the playlist (storage is full or blocked). It will be lost when you close the tab.', { timeout: 9000 });
}

// ---------------------------------------------------------------- dialogs --
function closeModal() { const m = $('#modal'); m.hidden = true; m.replaceChildren(); }

function openModal(title, ...body) {
  const m = $('#modal');
  m.replaceChildren(h('div', { class: 'modal-card', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
    h('div', { class: 'page-head' }, h('h2', null, title), h('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close', onClick: closeModal }, icon('x', 20))),
    ...body));
  m.hidden = false;
  m.onclick = (e) => { if (e.target === m) closeModal(); };
}

const nameField = (value) => h('input', { class: 'field', type: 'text', maxlength: String(MAX_PLAYLIST_NAME), value, 'aria-label': 'Playlist name', autocomplete: 'off' });

const queueName = () => `Queue, ${new Date().toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}`;
/** `base`, or "base (2)" when that name is taken. */
function freeName(base) {
  let name = base;
  for (let n = 2; S.playlists.some((p) => p.title === name); n++) name = `${base} (${n})`;
  return name;
}

/** The list being played through ("Shuffle all" of an artist, an album, a playlist ...), when its videos are known. */
const playingList = () => (S.ctx && !S.ctx.native && S.ctx.items.length ? S.ctx : null);
/** Is there anything "Save as playlist" could save? */
export const canSave = () => S.queue.length > 0 || !!playingList();

/** The videos of a long YouTube playlist that are not loaded yet. Mixes never end, so those stay as they are. */
async function fetchRest({ id, hasMore, nextStart, isMix }, items) {
  const all = items.slice();
  const known = new Set(all.map((i) => i.id));
  let more = hasMore && !isMix, start = nextStart, complete = true;
  while (more && start) {
    try {
      const r = await api('/api/playlist', { list: id, start, limit: 100 }, { timeout: 60000 });
      const fresh = (r.items || []).filter((i) => i?.id && !known.has(i.id) && known.add(i.id));
      all.push(...fresh);
      more = !!r.has_more && r.next_start !== start && (r.items || []).length > 0;
      start = r.next_start;
    } catch { complete = false; more = false; }
  }
  return { all, complete };
}

/**
 * The dialog behind every "save / add to playlist".
 * sources: [{ key, label, name, items, unplayed?, rest?, queue? }]   what can be saved; more than one shows a choice
 */
function openSaver({ heading, sources, start = null, word = 'video', without = null, moveFrom = null }) {
  let src = sources.find((s) => s.key === start) || sources[0];
  const inRoom = roomActive();                                   // the shared queue is everybody's: never offer to empty it from here
  const name = nameField(freeName(src.name));
  let typed = false;
  name.addEventListener('input', () => { typed = true; });
  const onlyNext = h('input', { type: 'checkbox' });
  const empty = h('input', { type: 'checkbox' });
  const move = h('input', { type: 'checkbox' });
  const options = h('div', { class: 'pls-opts' });
  const paintOptions = () => {
    const left = src.unplayed ? src.items.length - src.unplayed.length : 0;
    if (!left) onlyNext.checked = false;
    if (!src.queue) empty.checked = false;
    clear(options);
    append(options, [
      left > 0 && src.unplayed.length > 0 && h('label', { class: 'toggle' }, onlyNext, `Leave out the ${left} queued already played`),
      src.queue && !inRoom && h('label', { class: 'toggle' }, empty, 'Empty the queue afterwards'),
      moveFrom && h('label', { class: 'toggle' }, move, `Remove from "${moveFrom.title}" (move instead of copy)`),
    ]);
  };
  const choice = sources.length > 1 && h('fieldset', { class: 'pls-src' }, h('legend', null, 'What to save'), sources.map((s) => {
    const r = h('input', { type: 'radio', name: 'plsSrc', value: s.key, checked: s === src });
    r.addEventListener('change', () => { src = s; if (!typed) name.value = freeName(s.name); paintOptions(); });
    return h('label', { class: 'toggle' }, r, s.label);
  }));

  let busy = false;
  const save = async (put) => {
    if (busy) return;
    busy = true;
    let items = onlyNext.checked ? src.unplayed : src.items;
    let complete = true;
    if (src.rest?.hasMore && !src.rest.isMix) {
      form.querySelector('button[type=submit]').replaceChildren('Loading the whole list…');
      ({ all: items, complete } = await fetchRest(src.rest, items));
      if (!form.isConnected) return;                             // closed while loading: they changed their mind
    }
    closeModal();
    const r = put(items);
    if (empty.checked && src.queue && !roomActive()) queue.clear();
    if (move.checked && moveFrom) playlists.removeItems(moveFrom.id, items.map((i) => i.id));
    const partly = complete ? '' : '. The rest of the list could not be loaded';
    const open = { label: 'Open', onClick: () => navigate(linkTo(r.playlist.id)) };
    report(r.ok, (r.added ? `${move.checked ? 'Moved' : 'Added'} ${count(r.added, word)} to "${r.playlist.title}"${r.skipped ? ` (${r.skipped} already there)` : ''}`
      : `Already in "${r.playlist.title}"`) + partly, open);
  };
  const others = S.playlists.filter((p) => p.id !== without);
  const form = h('form', { class: 'pls-form', onSubmit: (e) => { e.preventDefault(); save((items) => playlists.create(name.value, items)); } },
    choice, options,
    h('label', { class: 'field-label' }, others.length ? 'New playlist' : 'Name', name),
    h('button', { class: 'btn btn-primary full', type: 'submit' }, icon('plus', 18), 'Create playlist'));
  paintOptions();
  openModal(heading, form,
    others.length > 0 && h('div', { class: 'pls-existing' },
      h('h3', { class: 'drawer-sub' }, 'Or add to a playlist you have'),
      h('div', { class: 'pls-list' }, others.map((p) => h('button', { class: 'menu-item', type: 'button', onClick: () => save((items) => ({ playlist: p, ...playlists.addItems(p.id, items) })) },
        icon('playlist', 18), h('span', { class: 'pls-name' }, p.title), h('span', { class: 'muted small' }, String(p.items.length)))))));
  name.focus();
  name.select();
}

/**
 * "Save as playlist" in the queue panel. What plays next can come from two places: the queue, and the list being played
 * through ("Shuffle all" of an artist fills that one). Either or both can be saved. `start`: 'queue' | 'ctx' | 'all'.
 */
export function openSaveQueueDialog(start = 'all') {
  const c = playingList();
  const q = S.queue.slice();
  if (!q.length && !c) { toast('The queue is empty. Add some videos first.', { timeout: 2500 }); return; }
  const next = q.filter((x) => !x.played);
  const list = c ? c.items.slice() : [];
  const rest = c && { id: c.id, hasMore: c.hasMore, nextStart: c.nextStart, isMix: c.isMix };
  const size = (n) => `${n}${rest?.hasMore ? '+' : ''}`;
  const sources = [];
  if (q.length && c) sources.push({ key: 'all', label: `Everything: the queue and "${c.title}" (${size(q.length + list.length)})`, name: c.title, items: [...q, ...list], unplayed: [...next, ...list], rest, queue: true });
  if (c) sources.push({ key: 'ctx', label: `Only "${c.title}" (${size(list.length)})`, name: c.title, items: list, rest });
  if (q.length) sources.push({ key: 'queue', label: `Only the queue (${q.length})`, name: queueName(), items: q, unplayed: next, queue: true });
  openSaver({ heading: 'Save as playlist', sources, start });
}

/** Put these videos in a playlist. rest: how to load what is not loaded yet; moveFrom: offer to take them out of this playlist. */
export function openAddDialog(items, { name = '', word = 'video', rest = null, moveFrom = null } = {}) {
  if (!items.length) return;
  openSaver({ heading: items.length === 1 && !rest?.hasMore ? 'Add to playlist' : `Add ${count(items.length, word)}${rest?.hasMore && !rest.isMix ? ' and the rest' : ''} to a playlist`,
    word, moveFrom, without: moveFrom?.id, sources: [{ key: 'items', name: name || 'My playlist', items: items.slice(), rest }] });
}
on('ui:addToPlaylist', (items) => openAddDialog(items));

function openNameDialog(title, value, label, done) {
  const name = nameField(value);
  openModal(title, h('form', { class: 'pls-form', onSubmit: (e) => {
    e.preventDefault();
    if (!name.value.trim()) return;
    closeModal();
    done(name.value);
  } }, h('label', { class: 'field-label' }, 'Name', name), h('button', { class: 'btn btn-primary full', type: 'submit' }, label)));
  name.focus();
  name.select();
}
const openRenameDialog = (p) => openNameDialog('Rename playlist', p.title, 'Save', (n) => report(playlists.rename(p.id, n), 'Playlist renamed'));

/** Merge playlists into a new one, or (with `target`) add others to the end of that one. */
function openMergeDialog(target = null) {
  const list = S.playlists.filter((p) => p !== target);
  const boxes = list.map((p) => h('input', { type: 'checkbox', value: p.id }));
  const drop = h('input', { type: 'checkbox' });
  const name = nameField(freeName('Merged playlist'));
  const go = h('button', { class: 'btn btn-primary full', type: 'submit', disabled: true }, 'Merge');
  const picked = () => boxes.filter((b) => b.checked).map((b) => b.value);
  boxes.forEach((b) => b.addEventListener('change', () => { go.disabled = picked().length < (target ? 1 : 2); }));
  openModal(target ? `Merge into "${target.title}"` : 'Merge playlists', h('form', { class: 'pls-form', onSubmit: (e) => {
    e.preventDefault();
    const ids = picked();
    if (go.disabled) return;
    closeModal();
    const r = playlists.merge(ids, { into: target?.id, title: name.value, removeSources: drop.checked });
    report(r.ok, `Merged into "${r.playlist?.title}": ${count(r.playlist?.items.length || 0)}${r.skipped ? ` (${r.skipped} duplicate${r.skipped === 1 ? '' : 's'} left out)` : ''}`, { label: 'Undo', onClick: () => {
      r.undo();
      if (!target && location.hash === linkTo(r.playlist.id)) navigate(routes.playlists());
    } });
    if (r.playlist && !target) navigate(linkTo(r.playlist.id));
  } },
  h('div', { class: 'pls-pick' }, list.map((p, i) => h('label', { class: 'toggle' }, boxes[i], h('span', { class: 'pls-name' }, p.title), h('span', { class: 'muted small' }, count(p.items.length))))),
  !target && h('label', { class: 'field-label' }, 'Name of the merged playlist', name),
  h('label', { class: 'toggle' }, drop, 'Delete the playlists I ticked afterwards'), go));
}

// ---------------------------------------------- editing what is playing --
// A playlist that is playing follows its edits: added videos will play, removed ones will not, the order is the new one.
on('playlists', () => {
  const c = S.ctx;
  if (!c || !String(c.id).startsWith('my:')) return;
  const p = S.playlists.find((x) => `my:${x.id}` === c.id);
  if (!p || (p.title === c.title && p.items.length === c.items.length && p.items.every((it, i) => it.id === c.items[i].id))) return;
  const at = new Map(p.items.map((it, i) => [it.id, i]));
  const here = at.get(c.items[c.index]?.id);
  const kept = c.items.slice(0, Math.max(0, c.index)).filter((it) => at.has(it.id)).length;      // the playing one was removed: go on with what followed it
  setCtx({ ...c, title: p.title, items: p.items.slice(), total: p.items.length, index: here ?? kept - 1,
    played: (c.played || []).map((i) => at.get(c.items[i]?.id)).filter((i) => i != null) });
});

// ------------------------------------------------------------------ pages --
function play(p, index = 0, shuffle = false) {
  startPlaylist({ id: `my:${p.id}`, title: p.title, thumbnail: coverOf(p), items: p.items, count: p.items.length }, { index, shuffle });
  const to = currentWatchHref();
  if (to) navigate(to);
}

export function renderPlaylists({ segs }) {
  return segs[1] ? renderOne(segs[1]) : renderAll();
}

function card(p) {
  const to = linkTo(p.id);
  const cover = coverOf(p);
  return h('article', { class: 'card card-playlist' },
    h('a', { class: 'card-thumb', href: to }, h('div', { class: 'thumb' },
      cover ? h('img', { src: cover, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }) : h('div', { class: 'pls-blank' }, icon('playlist', 48)),
      h('span', { class: 'badge' }, icon('playlist', 14), String(p.items.length)))),
    h('div', { class: 'card-body' }, h('div', { class: 'card-text' },
      h('a', { class: 'card-title', href: to }, p.title),
      h('div', { class: 'card-sub' }, count(p.items.length)))));
}

function renderAll() {
  const body = h('div');
  const newOne = h('button', { class: 'btn', onClick: () => openNameDialog('New playlist', freeName('My playlist'), 'Create playlist', (n) => {
    const { playlist, ok } = playlists.create(n, []);
    report(ok, `Created "${playlist.title}"`);
    navigate(linkTo(playlist.id));
  }) }, icon('plus', 18), 'New playlist');
  const fromQueue = h('button', { class: 'btn', onClick: () => openSaveQueueDialog() }, icon('queue', 18), 'New from queue');
  const merge = h('button', { class: 'btn', onClick: () => openMergeDialog() }, icon('copy', 18), 'Merge');
  const paintQueueBtn = () => { fromQueue.hidden = !canSave(); };
  const paint = () => {
    paintQueueBtn();
    merge.hidden = S.playlists.length < 2;
    body.replaceChildren(S.playlists.length
      ? h('div', { class: 'grid' }, S.playlists.map(card))
      : emptyState('playlist', 'No playlists yet', 'Shuffle an artist or add videos to the queue, then press "Save as playlist" in the queue. Every video also has "Add to playlist" in its menu.', { label: 'Open queue', onClick: () => emit('ui:openQueue') }));
  };
  mount(h('div', { class: 'page-head' }, h('h1', null, 'Playlists'), h('div', { class: 'pls-head-btns' }, newOne, fromQueue, merge)), body);
  paint();
  const offs = [on('playlists', paint), on('queue', paintQueueBtn), on('ctx', paintQueueBtn)];
  return () => offs.forEach((off) => off());
}

const byText = (key) => (a, b) => String(a[key] || '').localeCompare(String(b[key] || ''), undefined, { sensitivity: 'base', numeric: true });

function renderOne(id) {
  const head = h('div', { class: 'pl-head' });
  const bar = h('div', { class: 'pls-bar', hidden: true });
  const listEl = h('div', { class: 'rows' });
  const get = () => S.playlists.find((p) => p.id === id);
  let selecting = false;
  let selected = new Set();
  let dragFrom = null;

  const undoToast = (text, undo) => { if (undo) toast(text, { timeout: 7000, action: { label: 'Undo', onClick: undo } }); };
  const remove = () => { const undo = playlists.remove(id); navigate(routes.playlists()); undoToast('Playlist deleted', undo); };
  const removeItems = (ids) => undoToast(`Removed ${count(ids.length)}`, playlists.removeItems(id, ids));
  const select = (on2) => { selecting = on2; selected = new Set(); paint(); };
  const chosen = () => get().items.filter((i) => selected.has(i.id));

  const moreMenu = (e) => {
    const p = get();
    showMenu(e.currentTarget, [
      { icon: 'comment', label: 'Rename', onClick: () => openRenameDialog(p) },
      S.playlists.length > 1 && { icon: 'copy', label: 'Merge other playlists into this…', onClick: () => openMergeDialog(p) },
      { icon: 'plus', label: 'Duplicate', onClick: () => { const r = playlists.create(freeName(p.title), p.items); report(r.ok, `Created "${r.playlist.title}"`, { label: 'Open', onClick: () => navigate(linkTo(r.playlist.id)) }); } },
      p.items.length > 1 && '-',
      p.items.length > 1 && { icon: 'sort', label: 'Sort by title', onClick: () => undoToast('Sorted by title', playlists.sort(id, byText('title'))) },
      p.items.length > 1 && { icon: 'sort', label: 'Sort by artist / channel', onClick: () => undoToast('Sorted by artist / channel', playlists.sort(id, byText('channel'))) },
      '-',
      { icon: 'trash', label: 'Delete playlist', onClick: remove },
    ]);
  };

  const paintBar = () => {
    bar.hidden = !selecting;
    if (!selecting) return;
    const n = selected.size;
    const all = get().items.map((i) => i.id);
    bar.replaceChildren(
      h('strong', null, `${n} selected`),
      h('button', { class: 'btn', onClick: () => { selected = new Set(n === all.length ? [] : all); paint(); } }, n === all.length && n ? 'Select none' : 'Select all'),
      h('button', { class: 'btn', disabled: !n, onClick: () => openAddDialog(chosen(), { moveFrom: get() }) }, icon('playlist', 18), 'Add to playlist'),
      h('button', { class: 'btn', disabled: !n, onClick: () => enqueue(chosen()) }, icon('queueAdd', 18), 'Queue'),
      h('button', { class: 'btn', disabled: !n, onClick: () => removeItems([...selected]) }, icon('trash', 18), 'Remove'),
      h('button', { class: 'btn', onClick: () => select(false) }, 'Done'));
  };

  const rowFor = (it, i, n) => {
    const row = videoRow(it, {
      compact: true, index: i + 1,
      actions: selecting
        ? h('input', { type: 'checkbox', class: 'pls-check', checked: selected.has(it.id), 'aria-label': `Select ${it.title || 'video'}` })
        : h('div', { class: 'row-btns' },
          h('button', { class: 'icon-btn', 'aria-label': 'Move up', title: 'Move up', disabled: i === 0, onClick: () => playlists.moveItem(id, i, i - 1) }, icon('arrowUp', 18)),
          h('button', { class: 'icon-btn', 'aria-label': 'Move down', title: 'Move down', disabled: i === n - 1, onClick: () => playlists.moveItem(id, i, i + 1) }, icon('arrowDown', 18)),
          h('button', { class: 'icon-btn', 'aria-label': 'Remove', title: 'Remove from playlist', onClick: () => removeItems([it.id]) }, icon('x', 18)),
          h('button', { class: 'icon-btn', 'aria-label': 'More actions', title: 'More actions', 'aria-haspopup': 'menu', onClick: (e) => showMenu(e.currentTarget, [
            i > 0 && { icon: 'arrowUp', label: 'Move to top', onClick: () => playlists.moveItem(id, i, 0) },
            i < n - 1 && { icon: 'arrowDown', label: 'Move to bottom', onClick: () => playlists.moveItem(id, i, n - 1) },
            '-', ...itemMenuEntries(it)]) }, icon('more', 18))),
    });
    if (selecting) return row;
    row.draggable = true;
    row.addEventListener('dragstart', (e) => { dragFrom = i; e.dataTransfer.effectAllowed = 'move'; row.classList.add('dragging'); });
    row.addEventListener('dragend', () => { dragFrom = null; row.classList.remove('dragging'); });
    row.addEventListener('dragover', (e) => { if (dragFrom == null) return; e.preventDefault(); row.classList.add('drag-over'); });
    row.addEventListener('dragleave', () => row.classList.remove('drag-over'));
    row.addEventListener('drop', (e) => { e.preventDefault(); row.classList.remove('drag-over'); const from = dragFrom; dragFrom = null; if (from != null && from !== i) playlists.moveItem(id, from, i); });
    return row;
  };

  const paint = () => {
    const p = get();
    const y = window.scrollY;                                    // editing a long list must not jump back to its top
    if (!p) {
      head.replaceChildren();
      bar.hidden = true;
      listEl.replaceChildren(emptyState('playlist', 'This playlist does not exist', 'Playlists live in the browser they were made in. It may have been deleted, or made on another device.',
        { label: 'All playlists', onClick: () => navigate(routes.playlists()) }));
      return;
    }
    const n = p.items.length;
    const total = p.items.reduce((s, i) => s + (Number(i.duration) || 0), 0);
    const cover = coverOf(p);
    if (!n) selecting = false;
    selected = new Set(p.items.map((i) => i.id).filter((x) => selected.has(x)));
    head.replaceChildren(
      h('div', { class: 'pl-cover' }, cover ? h('img', { src: cover, alt: '', referrerpolicy: 'no-referrer' }) : h('div', { class: 'pls-blank' }, icon('playlist', 56))),
      h('div', { class: 'pl-meta' },
        h('h1', null, p.title),
        h('div', { class: 'muted' }, [count(n), total > 0 && fmtDuration(total)].filter(Boolean).join(' • ')),
        h('div', { class: 'pl-actions' },
          h('button', { class: 'btn btn-primary', disabled: !n, onClick: () => play(get()) }, icon('play', 18), 'Play all'),
          h('button', { class: 'btn', disabled: !n, onClick: () => play(get(), 0, true) }, icon('shuffle', 18), 'Shuffle'),
          h('button', { class: 'btn', disabled: !n, onClick: () => enqueue(get().items) }, icon('queueAdd', 18), 'Add to queue'),
          h('button', { class: 'btn', disabled: !n, onClick: () => select(!selecting) }, icon('check', 18), 'Select'),
          h('button', { class: 'btn', 'aria-haspopup': 'menu', onClick: moreMenu }, icon('more', 18), 'Edit'))));
    paintBar();
    listEl.replaceChildren(...p.items.map((it, i) => rowFor(it, i, n)));
    if (!n) listEl.append(emptyState('playlist', 'This playlist is empty', 'Use "Add to playlist" in the menu of any video or song, or "Save as playlist" in the queue.'));
    if (window.scrollY !== y) window.scrollTo(0, y);
  };
  // a click on a row plays the playlist from there (not just that one video); while selecting it ticks the row
  listEl.addEventListener('click', (e) => {
    const row = e.target.closest('.row');
    if (!row) return;
    const i = [...listEl.children].indexOf(row);
    if (selecting) {
      const it = get().items[i];
      const box = row.querySelector('.pls-check');
      if (e.target !== box) { e.preventDefault(); e.stopPropagation(); box.checked = !box.checked; }
      if (box.checked) selected.add(it.id); else selected.delete(it.id);
      paintBar();
      return;
    }
    const a = e.target.closest('a');
    if (!a || a.closest('.row-sub') || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault(); e.stopPropagation();
    play(get(), i);
  }, true);

  mount(h('div', { class: 'playlist-page' }, head, bar, listEl));
  paint();
  return on('playlists', paint);
}
