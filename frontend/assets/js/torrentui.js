// Torrent mode: find a torrent on public indexes, open a magnet link or .torrent file, then play it right away
// (streamed while it downloads), save it, or watch it together with friends.
//
// Routes (all under #/torrents):
//   /                      search start page
//   /search/<query>        results from every index at once
//   /open[?magnet=...]     open a magnet link, a .torrent URL or a .torrent file
//   /transfers             everything this server is handling, and what is being saved to this device
//   /library               continue watching, history, saved and downloaded torrents
//   /t/<hash>              the files of one torrent: play / save each
//   /watch/<hash>/<file>   the player page
import { $, h, icon, store, copyText } from './util.js';
import { S, on, emit, isTorrent, getProgress, resumePoint, watchedFraction, clearProgress, removeHistory, toggleSaved, isSaved, saveProgress } from './state.js';
import { navigate } from './router.js';
import { href, routes } from './parse.js';
import { toast } from './toast.js';
import { playItem, enqueue, togglePip, setRate, availableRates, setTorrentMode, getTorrentCtl } from './player.js';
import { openRoomDialog, roomActive } from './roomui.js';
import { chip, emptyState, skeletonRows, errorBox, videoRow } from './ui.js';
import { paintPipButtons } from './mini.js';
import * as T from './tapi.js';
import * as D from './devdl.js';
import { fmtDuration } from './util.js';

const view = () => $('#view');
const mount = (...nodes) => { const v = view(); v.replaceChildren(...nodes); v.scrollTop = 0; return v; };
const go = (...parts) => navigate(href(routes.torrents(...parts)));

const recent = () => store.get('ytp.btRecent', []);
const pushRecent = (q) => store.set('ytp.btRecent', [q, ...recent().filter((x) => x !== q)].slice(0, 8));

export function renderTorrents({ segs, params }) {
  const sub = segs[1] || '';
  switch (sub) {
    case 'search': return renderSearch(segs.slice(2).join('/'), params);
    case 'open': return renderOpen(params);
    case 'transfers': return renderTransfers();
    case 'library': return renderLibrary(params);
    case 't': return renderDetails(segs[2], params);
    case 'watch': return renderWatch(segs[2], parseInt(segs[3], 10) || 0);
    default: return renderStart();
  }
}

// --------------------------------------------------------------- shared bits --
/** Say plainly what this server can do (the engine needs libtorrent; transcoding needs ffmpeg). */
function engineNotice() {
  const box = h('div');
  T.status().then((st) => {
    if (!st.available) {
      box.append(h('div', { class: 'bt-notice warn' }, icon('alert', 16), ' This server has no torrent engine installed (python package ',
        h('code', null, 'libtorrent'), '). Search and magnet links work, but playing and downloading need it. See the README.'));
    } else if (!st.ffmpeg) {
      box.append(h('div', { class: 'bt-notice' }, 'ffmpeg is not installed on this server: MP4/WebM files play directly, MKV/AVI and similar formats may not.'));
    }
    if (st.needs_key && !T.hasKey()) box.prepend(keyBox());
  }).catch(() => { /* the status is a nicety */ });
  return box;
}

function keyBox() {
  const input = h('input', { type: 'password', class: 'field', placeholder: 'Access key', 'aria-label': 'Torrent access key' });
  return h('div', { class: 'bt-notice warn' }, 'This server asks for an access key before it will fetch torrents. ', input,
    h('button', { class: 'btn', onClick: () => { T.setKey(input.value); toast('Key saved'); location.reload(); } }, 'Save'));
}

const legal = () => h('p', { class: 'bt-legal' },
  'Torrents are fetched by the server this site runs on and streamed to you. Only open content you have the right to use; you are responsible for what you download.');

function searchForm(q = '', all = false) {
  const input = h('input', { type: 'text', value: q, placeholder: 'Search torrents, or paste a magnet link / .torrent URL', 'aria-label': 'Search torrents', autocomplete: 'off', spellcheck: 'false' });
  const allBox = h('input', { type: 'checkbox', checked: all });
  const form = h('form', { class: 'bt-search', onSubmit: (e) => { e.preventDefault(); if (!input.value.trim()) { input.focus(); return; } submitTorrentQuery(input.value, allBox.checked); } },
    input, h('button', { class: 'btn btn-primary', type: 'submit' }, icon('search', 18), 'Search'));
  return { form, input, allBox, allLabel: h('label', { class: 'muted small' }, allBox, ' include non-video results') };
}

/** Used by the top search box too (search.js) when the Torrents mode is on. */
export function submitTorrentQuery(raw, all = false) {
  const text = String(raw || '').trim();
  if (!text) return;
  if (/^magnet:\?/i.test(text) || /^https?:\/\/\S+\.torrent(\?|$)/i.test(text) || /^[0-9a-f]{40}$/i.test(text)) {
    const magnet = /^[0-9a-f]{40}$/i.test(text) ? `magnet:?xt=urn:btih:${text.toLowerCase()}` : text;
    navigate(`${routes.torrents('open')}?${new URLSearchParams({ [magnet.startsWith('magnet:') ? 'magnet' : 'url']: magnet })}`);
    return;
  }
  pushRecent(text);
  navigate(`${routes.torrents('search', text)}${all ? '?all=1' : ''}`);
}

const dateText = (d) => { if (!d) return ''; const t = typeof d === 'number' ? d * 1000 : Date.parse(d); return Number.isFinite(t) ? new Date(t).toLocaleDateString() : String(d).slice(0, 10); };

// --------------------------------------------------------------- start page --
/** "Continue watching": torrents stopped part-way, newest first, one tap to carry on from the same second. */
function continueRow() {
  const items = S.history.filter((i) => isTorrent(i) && resumePoint(i.id) > 0).slice(0, 6);
  if (!items.length) return null;
  return h('div', null, h('h2', { class: 'section-title' }, 'Continue watching',
    h('a', { class: 'link-btn', style: 'margin-left:12px;font-size:13px', href: href(routes.torrents('library')) }, 'See all')),
    h('div', { class: 'rows' }, items.map((i) => histRow(i, () => navigate(href(routes.torrents()))))));
}

function renderStart() {
  const sf = searchForm();
  const recents = recent();
  const sources = h('div', { class: 'bt-sources' });
  const mine = h('div');
  let dead = false;
  T.status().then((st) => {
    if (dead) return;
    sources.replaceChildren(h('span', { class: 'muted' }, 'Searching: '), ...(st.sources || []).map((s) => h('span', { class: 'src-pill' }, s.label)));
  }).catch(() => {});
  T.list().then((r) => {
    if (dead || !r.items?.length) return;
    mine.replaceChildren(h('h2', { class: 'section-title' }, 'On this server'), ...r.items.slice(0, 4).map(transferRow));
  }).catch(() => {});
  mount(h('div', { class: 'bt' },
    h('div', { class: 'bt-hero' }, h('h1', null, 'Torrents'),
      h('p', { class: 'muted' }, 'Search public torrent sites, then play while it downloads, save it, or watch it together with friends.'),
      sf.form, sf.allLabel, sources,
      h('div', { class: 'bt-actions', style: 'justify-content:flex-start' },
        h('a', { class: 'btn', href: href(routes.torrents('open')) }, icon('link', 18), 'Open magnet link or .torrent file'),
        h('a', { class: 'btn', href: href(routes.torrents('library')) }, icon('history', 18), 'Library'),
        h('a', { class: 'btn', href: href(routes.torrents('transfers')) }, icon('download', 18), 'Transfers'))),
    engineNotice(),
    continueRow(),
    recents.length > 0 && h('div', null, h('h2', { class: 'section-title' }, 'Recent searches'),
      h('div', { class: 'chips' }, recents.map((q) => chip(q, { onClick: () => submitTorrentQuery(q) })))),
    mine, legal()));
  sf.input.focus();
  return () => { dead = true; };
}

// -------------------------------------------------------------------- search --
function renderSearch(q, params) {
  const all = params.all === '1';
  let sort = store.get('ytp.btSort', 'seeders');
  const sf = searchForm(q, all);
  const pills = h('div', { class: 'bt-sources' });
  const list = h('div', { class: 'bt-table' });
  const head = h('div', { class: 'bt-hero' }, sf.form, sf.allLabel, pills);
  let results = [], dead = false;
  const ctl = new AbortController();

  const sorters = {
    seeders: (a, b) => b.seeders - a.seeders || b.size - a.size,
    size: (a, b) => b.size - a.size,
    name: (a, b) => a.name.localeCompare(b.name),
  };
  const sortChips = h('div', { class: 'chips' });
  const paintSort = () => sortChips.replaceChildren(h('span', { class: 'muted', style: 'align-self:center' }, 'Sort by'),
    ...[['seeders', 'Seeders'], ['size', 'Size'], ['name', 'Name']].map(([k, label]) => chip(label, { active: sort === k, onClick: () => { sort = k; store.set('ytp.btSort', k); paintSort(); paintList(); } })));
  const paintList = () => {
    if (!results.length) return;
    list.replaceChildren(...[...results].sort(sorters[sort]).slice(0, 120).map(resultRow));
  };
  mount(h('div', { class: 'bt' }, head, engineNotice(), sortChips, list, legal()));
  paintSort();
  list.replaceChildren(skeletonRows(6));

  (async () => {
    try {
      const r = await T.search(q, { all, signal: ctl.signal });
      if (dead) return;
      results = r.results || [];
      pills.replaceChildren(...(r.sources || []).map((s) =>
        h('span', { class: `src-pill ${s.ok ? 'ok' : 'bad'}`, title: s.ok ? `${s.count} results · ${s.ms} ms${s.mirror ? ` · ${s.mirror}` : ''}` : (s.error || 'failed') }, h('i'), `${s.label}${s.ok ? ` (${s.count})` : ''}`)));
      if (!results.length) {
        const failed = (r.sources || []).length && (r.sources || []).every((s) => !s.ok);
        list.replaceChildren(failed
          ? h('div', { class: 'bt-notice warn' }, "None of the torrent sites answered. They are often blocked or down; the server tries mirrors automatically. You can retry in a moment, or paste a magnet link into the search box.",
            h('div', { class: 'bt-actions', style: 'justify-content:flex-start;margin-top:8px' }, h('button', { class: 'btn', onClick: () => navigate(`${routes.torrents('search', q)}${all ? '?all=1' : ''}`) }, 'Retry')))
          : emptyState('search', 'No results', all ? 'Try different words.' : 'Try different words, or include non-video results.'));
        return;
      }
      paintList();
    } catch (err) {
      if (dead || err?.name === 'AbortError') return;
      list.replaceChildren(errorBox(err, { retry: () => navigate(`${routes.torrents('search', q)}${all ? '?all=1' : ''}`) }));
    }
  })();
  return () => { dead = true; ctl.abort(); };
}

/** Turn a search result into a torrent on the server (resolving detail pages and .torrent URLs as needed). */
async function addResult(r, { keep = false } = {}) {
  let magnet = r.magnet;
  if (!magnet && r.detail && !r.torrent_url) {
    const res = await T.resolve(r.source, r.detail);
    magnet = res.magnet;
  }
  const out = await T.add(magnet ? { magnet, keep } : { url: r.torrent_url, keep });
  return { id: out.id, magnet };
}

function bestFile(inf) {
  const videos = inf.files.filter((f) => f.kind === 'video');
  const pool = videos.length ? videos : inf.files.filter((f) => f.kind === 'audio').concat(inf.files.filter((f) => !f.subtitle));
  return [...pool].sort((a, b) => b.size - a.size)[0] || inf.files[0];
}

/** One tap: add, wait for the file list, start playing the main video. */
async function playNow(id, magnet, { together = false } = {}) {
  const inf = await T.whenReady(id, { timeout: 120000 });
  const f = bestFile(inf);
  if (!f) throw new Error('This torrent has no playable file.');
  const item = T.itemFor(inf, f.index, { magnet });
  playItem(item, { force: true });
  navigate(href(routes.torrents('watch', id, f.index)));
  if (together) openRoomDialog();
}

function resultRow(r) {
  const busy = { v: false };
  const mk = (label, ic, fn, cls = 'btn') => {
    const b = h('button', { class: cls, onClick: async () => {
      if (busy.v) return;
      busy.v = true;
      const old = b.replaceChildren.bind(b);
      b.disabled = true;
      b.replaceChildren(icon('refresh', 16), 'Working…');
      try { await fn(); } catch (err) { toast(err.message || 'That did not work.', { timeout: 6000 }); }
      busy.v = false; b.disabled = false; b.replaceChildren(icon(ic, 16), label);
      void old;
    } }, icon(ic, 16), label);
    return b;
  };
  return h('div', { class: 'bt-row' },
    h('div', null,
      h('div', { class: 'bt-name' }, r.name),
      h('div', { class: 'bt-meta' },
        h('span', { class: 'bt-seed', title: 'Seeders' }, `▲ ${r.seeders}`), h('span', { class: 'bt-leech', title: 'Leechers' }, `▼ ${r.leechers}`),
        r.size_text && h('span', null, r.size_text), r.date && h('span', null, dateText(r.date)),
        h('span', null, r.source), r.category && h('span', null, r.category))),
    h('div', { class: 'bt-actions' },
      mk('Play', 'play', async () => { const a = await addResult(r); await playNow(a.id, a.magnet); }, 'btn btn-primary'),
      mk('Files', 'film', async () => { const a = await addResult(r); go('t', a.id); }),
      mk('Download', 'download', async () => { const a = await addResult(r, { keep: true }); toast('Pick what to save to your device.', { timeout: 3500 }); go('t', a.id); }),
      mk('Together', 'users', async () => { const a = await addResult(r); await playNow(a.id, a.magnet, { together: true }); }),
      r.magnet && h('button', { class: 'btn', title: 'Copy magnet link', 'aria-label': 'Copy magnet link', onClick: () => copyText(r.magnet).then(() => toast('Magnet link copied')) }, icon('copy', 16))));
}

// ---------------------------------------------------------------------- open --
function renderOpen(params) {
  const input = h('input', { type: 'text', placeholder: 'magnet:?xt=urn:btih:…  or  https://…/file.torrent', 'aria-label': 'Magnet link or .torrent URL', value: params.magnet || params.url || '', spellcheck: 'false', autocomplete: 'off' });
  const status = h('div', { class: 'list-status' });
  const fileInput = h('input', { type: 'file', accept: '.torrent,application/x-bittorrent', hidden: true });
  const drop = h('div', { class: 'bt-drop', tabindex: '0', role: 'button', 'aria-label': 'Choose a .torrent file' }, icon('download', 36), h('p', null, 'Drop a .torrent file here, or click to choose one'));
  let dead = false;

  const run = async (fn) => {
    status.replaceChildren(h('span', { class: 'muted' }, 'Adding…'));
    try {
      const out = await fn();
      if (dead) return;
      go('t', out.id);
    } catch (err) {
      if (dead) return;
      status.replaceChildren(errorBox(err));
    }
  };
  const openText = (text) => {
    text = String(text || '').trim();
    if (/^magnet:\?/i.test(text)) return run(() => T.add({ magnet: text }));
    if (/^[0-9a-f]{40}$/i.test(text)) return run(() => T.add({ magnet: `magnet:?xt=urn:btih:${text.toLowerCase()}` }));
    if (/^https?:\/\//i.test(text)) return run(() => T.add({ url: text }));
    status.replaceChildren(h('p', { class: 'form-error' }, 'That is not a magnet link, a 40-character info hash or a .torrent URL.'));
  };
  const openFile = (file) => {
    if (!file) return;
    if (!/\.torrent$/i.test(file.name) && file.type !== 'application/x-bittorrent') { status.replaceChildren(h('p', { class: 'form-error' }, 'Please choose a .torrent file.')); return; }
    run(() => T.addFile(file));
  };
  drop.addEventListener('click', () => fileInput.click());
  drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } });
  fileInput.addEventListener('change', () => openFile(fileInput.files[0]));
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => openFile(e.dataTransfer?.files?.[0]));
  // a .torrent dropped anywhere on the page
  const pageDrop = (e) => { if (e.dataTransfer?.files?.length) { e.preventDefault(); openFile(e.dataTransfer.files[0]); } };
  window.addEventListener('drop', pageDrop);
  window.addEventListener('dragover', (e) => e.preventDefault());

  mount(h('div', { class: 'bt' },
    h('div', { class: 'bt-hero' }, h('h1', null, 'Open a torrent'),
      h('p', { class: 'muted' }, 'Paste a magnet link or a link to a .torrent file, or choose the file itself. Then pick what to play or save.'),
      h('form', { class: 'bt-open bt-search', onSubmit: (e) => { e.preventDefault(); openText(input.value); } }, input, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Open')),
      drop, fileInput, status),
    engineNotice(), legal()));
  if (params.magnet || params.url) openText(params.magnet || params.url);
  return () => { dead = true; window.removeEventListener('drop', pageDrop); };
}

// ---------------------------------------------------------------- transfers --
const STATE_LABEL = { metadata: 'Finding peers', ready: 'Ready', queued: 'Queued', checking: 'Checking', downloading: 'Downloading', finished: 'Finished', seeding: 'Complete', paused: 'Paused', error: 'Error', too_big: 'Too big', allocating: 'Preparing' };
const JOB_LABEL = { queued: 'Waiting', starting: 'Starting…', downloading: 'Saving', retrying: 'Reconnecting…', paused: 'Paused', done: 'Saved', error: 'Failed', canceled: 'Canceled', browser: 'Sent to your browser' };

function transferRow(t) {
  const pct = Math.round((t.progress || 0) * 100);
  const live = ['downloading', 'metadata', 'checking', 'queued'].includes(t.state);
  return h('div', { class: 'bt-transfer' },
    h('div', { class: 'bt-transfer-head' },
      h('div', { class: 'bt-name' }, t.name || t.id),
      h('div', { class: 'bt-actions' },
        h('a', { class: 'btn', href: href(routes.torrents('t', t.id)) }, icon('film', 16), 'Files / save'),
        (live || t.paused) && h('button', { class: 'btn', onClick: async () => { try { await T.pause(t.id, !t.paused); emit('torrent:changed'); } catch (err) { toast(err.message); } } }, t.paused ? 'Resume' : 'Pause'),
        h('button', { class: 'btn', onClick: async () => { if (!confirm('Stop this torrent and delete its files from the server?\n\nCopies you already saved to your device are not affected.')) return; try { await T.remove(t.id); toast('Removed'); emit('torrent:changed'); } catch (err) { toast(err.message); } } }, icon('trash', 16), 'Remove'))),
    h('div', { class: 'bt-bar' }, h('i', { style: `width:${pct}%` })),
    h('div', { class: 'bt-stat' },
      h('span', null, h('b', null, t.paused ? 'Paused' : STATE_LABEL[t.state] || t.state), t.error ? ` · ${t.error}` : ''), h('span', null, `${pct}%`),
      t.total_size ? h('span', null, `${T.fmtBytes(t.done)} of ${T.fmtBytes(t.total_size)}`) : null,
      h('span', null, `↓ ${T.fmtRate(t.down)}`), h('span', null, `↑ ${T.fmtRate(t.up)}`), h('span', null, `${t.peers} peers`), t.keep ? h('span', null, 'kept on server') : null));
}

/** A download that is being saved to THIS device (File System Access path): live progress with pause / resume / cancel. */
function jobRow(j) {
  const pct = j.size ? Math.min(100, Math.round((j.done / j.size) * 100)) : 0;
  const left = j.speed > 0 && j.size ? T.fmtEta((j.size - j.done) / j.speed) : '';
  const act = (label, fn, cls = 'btn') => h('button', { class: cls, onClick: fn }, label);
  return h('div', { class: `bt-transfer job ${j.state}` },
    h('div', { class: 'bt-transfer-head' },
      h('div', { class: 'bt-name' }, icon('download', 16), ' ', j.name),
      h('div', { class: 'bt-actions' },
        ['downloading', 'starting', 'retrying'].includes(j.state) && act('Pause', () => D.pauseJob(j)),
        j.state === 'paused' && act('Resume', () => D.resumeJob(j), 'btn btn-primary'),
        ['error', 'canceled'].includes(j.state) && act('Retry', () => D.retryJob(j), 'btn btn-primary'),
        ['queued', 'starting', 'downloading', 'retrying', 'paused'].includes(j.state) && act('Cancel', () => D.cancelJob(j)),
        ['done', 'error', 'canceled'].includes(j.state) && act('Dismiss', () => D.dismissJob(j)))),
    h('div', { class: 'bt-bar' }, h('i', { style: `width:${pct}%` })),
    h('div', { class: 'bt-stat' },
      h('span', null, h('b', null, JOB_LABEL[j.state] || j.state), j.error && j.state !== 'done' ? ` · ${j.error}` : ''), h('span', null, `${pct}%`),
      j.size ? h('span', null, `${T.fmtBytes(j.done)} of ${T.fmtBytes(j.size)}`) : null,
      j.speed > 0 ? h('span', null, `↓ ${T.fmtRate(j.speed)}`) : null, left ? h('span', null, `${left} left`) : null));
}

function deviceHistoryRow(r) {
  return h('div', { class: 'bt-hist-row' }, icon(r.state === 'done' ? 'check' : r.state === 'error' ? 'alert' : 'download', 16),
    h('div', { class: 'grow' }, h('div', { class: 'bt-name' }, r.name), h('div', { class: 'muted small' }, `${r.state === 'done' ? 'Saved' : r.state === 'browser' ? 'Sent to the browser download manager' : r.state === 'canceled' ? 'Canceled' : 'Failed'} · ${new Date(r.at).toLocaleString()}${r.size ? ` · ${T.fmtBytes(r.size)}` : ''}`)),
    r.hash && r.file >= 0 && h('a', { class: 'btn', href: href(routes.torrents('t', r.hash)) }, 'Open'));
}

function renderTransfers() {
  const box = h('div', { class: 'bt-table' });
  const devBox = h('div', { class: 'bt-table' });
  const histBox = h('div', { class: 'bt-table' });
  let dead = false, timer = null;
  const paintDev = () => {
    const jobs = D.listJobs();
    devBox.replaceChildren(...(jobs.length ? jobs.map(jobRow) : [h('p', { class: 'muted small' }, 'Nothing is being saved to this device right now. Open a torrent\'s files and choose "Save to device".')]));
    const hist = D.deviceHistory();
    histBox.replaceChildren(...(hist.length ? hist.slice(0, 30).map(deviceHistoryRow) : [h('p', { class: 'muted small' }, 'Finished downloads show up here.')]));
  };
  const load = async () => {
    try {
      const r = await T.list();
      if (dead) return;
      box.replaceChildren(...(r.items.length ? r.items.map(transferRow) : [emptyState('download', 'Nothing on the server', 'Torrents you play or download show up here while the server has them.')]));
    } catch (err) { if (!dead && !box.children.length) box.replaceChildren(errorBox(err, { retry: load })); }
    if (!dead) timer = setTimeout(load, 2500);
  };
  mount(h('div', { class: 'bt' }, h('div', { class: 'page-head' }, h('h1', null, 'Transfers'),
      h('a', { class: 'btn', href: href(routes.torrents('library')) }, icon('history', 16), 'Library')), engineNotice(),
    h('h2', { class: 'section-title' }, 'Saving to this device'), devBox,
    h('h2', { class: 'section-title' }, 'On the server (downloading from peers)'), box,
    h('p', { class: 'bt-legal' }, 'The server downloads torrents from other people; "Save to device" then copies the finished file to you. Torrents you only watched are cleaned up automatically after a while; ones you chose to download are kept.'),
    h('h2', { class: 'section-title' }, 'Downloaded to this device'),
    h('div', { class: 'row-actions' }, h('button', { class: 'link-btn', onClick: () => { D.clearDeviceHistory(); paintDev(); } }, 'Clear list')), histBox));
  paintDev();
  load();
  const off = on('torrent:changed', () => { clearTimeout(timer); load(); });
  const off2 = on('devdl', paintDev);
  return () => { dead = true; clearTimeout(timer); off && off(); off2 && off2(); };
}

// ------------------------------------------------------------------- library --
function renderLibrary(params) {
  let tab = ['continue', 'history', 'saved', 'downloads'].includes(params.tab) ? params.tab : 'continue';
  const body = h('div', { class: 'rows' });
  const tabs = h('div', { class: 'chips' });
  const torrents = (list) => list.filter((i) => isTorrent(i));
  const paint = () => {
    tabs.replaceChildren(...[['continue', 'Continue watching'], ['history', 'History'], ['saved', 'Saved'], ['downloads', 'Saved to device']].map(([k, l]) =>
      chip(l, { active: tab === k, onClick: () => { tab = k; paint(); } })));
    let rows;
    if (tab === 'downloads') {
      const hist = D.deviceHistory();
      rows = hist.length ? hist.map(deviceHistoryRow) : [emptyState('download', 'Nothing saved yet', 'Files you save to your device are listed here.')];
    } else if (tab === 'saved') {
      const list = torrents(S.saved);
      rows = list.length ? list.map((i) => videoRow(i, { actions: h('button', { class: 'icon-btn', 'aria-label': 'Remove from Saved', title: 'Remove', onClick: () => { toggleSaved(i); paint(); } }, icon('x', 18)) }))
        : [emptyState('bookmark', 'Nothing saved', 'Use "Save" on a torrent\'s player page to keep it here.')];
    } else {
      let list = torrents(S.history);
      if (tab === 'continue') list = list.filter((i) => resumePoint(i.id) > 0);
      rows = list.length ? list.map((i) => histRow(i, paint))
        : [emptyState('history', tab === 'continue' ? 'Nothing to continue' : 'No torrents watched yet', tab === 'continue' ? 'Torrents you stop part-way show up here, ready to continue from the same second.' : 'Torrents you play will show up here.')];
    }
    body.replaceChildren(...rows);
  };
  mount(h('div', { class: 'bt' }, h('div', { class: 'page-head' }, h('h1', null, 'Library'),
    h('div', { class: 'bt-actions' }, h('button', { class: 'btn', onClick: () => { if (confirm('Clear your torrent watch history and positions?')) { torrents(S.history).forEach((i) => { removeHistory(i.id); clearProgress(i.id); }); paint(); } } }, icon('trash', 16), 'Clear history'),
      h('a', { class: 'btn', href: href(routes.torrents('transfers')) }, icon('download', 16), 'Transfers'))),
    h('p', { class: 'muted' }, 'Where you stopped is remembered for every torrent, even after the server has cleaned its copy up: playing it again re-fetches it and carries on from the same second.'),
    tabs, body));
  paint();
  const offs = [on('history', paint), on('progress', paint), on('saved', paint), on('devdl', () => { if (tab === 'downloads') paint(); })];
  return () => offs.forEach((o) => o && o());
}

/** A history row with Continue / Start over (the thumbnail carries the red progress bar). */
function histRow(item, repaint) {
  const at = resumePoint(item.id);
  const fr = watchedFraction(item.id);
  const actions = h('div', { class: 'row-btns' },
    h('button', { class: 'btn btn-primary', onClick: () => { playItem(item, { force: true }); navigate(href(routes.torrents('watch', item.torrent.hash, item.torrent.file))); } }, icon('play', 16), at > 0 ? `Continue ${fmtDuration(at)}` : fr >= 1 ? 'Watch again' : 'Play'),
    at > 0 && h('button', { class: 'btn', onClick: () => { saveProgress(item.id, 0, 0); clearProgress(item.id); playItem(item, { force: true, noResume: true }); navigate(href(routes.torrents('watch', item.torrent.hash, item.torrent.file))); } }, 'Start over'),
    h('button', { class: 'icon-btn', 'aria-label': 'Remove from history', title: 'Remove', onClick: () => { removeHistory(item.id); clearProgress(item.id); repaint(); } }, icon('x', 18)));
  return videoRow(item, { actions });
}

// ------------------------------------------------------------------- details --
function fileKindIcon(f) { return f.kind === 'video' ? 'film' : f.kind === 'audio' ? 'music' : f.subtitle ? 'comment' : 'info'; }

function renderDetails(hash, params = {}) {
  if (!hash) { go(); return null; }
  const head = h('div', { class: 'bt-hero' }, h('h1', null, 'Opening torrent…'), h('p', { class: 'muted' }, 'Looking for peers. Magnet links can take a little while.'));
  const body = h('div', { class: 'bt-files' });
  const toolbar = h('div', { class: 'bt-selbar', hidden: true });
  mount(h('div', { class: 'bt' }, head, engineNotice(), toolbar, body, legal()));
  let dead = false, timer = null, built = false, last = null;
  const picked = new Set();                                                       // file indexes ticked for saving
  let pickedInit = false;
  const magnetOf = (inf) => inf.magnet || `magnet:?xt=urn:btih:${hash}`;
  const content = (inf) => inf.files.filter((f) => !f.subtitle || inf.files.length < 12);

  const saveSelected = async () => {
    if (!last) return;
    const files = last.files.filter((f) => picked.has(f.index));
    if (!files.length) { toast('Tick the files you want first.'); return; }
    try {
      if (files.length === 1) await D.saveFile({ hash, file: files[0].index, name: files[0].name, size: files[0].size, magnet: magnetOf(last) });
      else await D.saveMany({ hash, files, name: last.name, magnet: magnetOf(last) });
      toast(D.supportsPicker() ? 'Saving to your device. Progress is on the Transfers page.' : 'Your browser is downloading it. Check its downloads list.', { action: { label: 'Transfers', onClick: () => go('transfers') } });
    } catch (err) { toast(err.message || 'Could not start the download.'); }
  };
  const saveZip = () => {
    if (!last) return;
    const idx = [...picked];
    T.wantAll(hash, idx, true).catch(() => {});
    const a = h('a', { href: T.zipUrl(hash, idx.length === last.files.length ? [] : idx), download: `${last.name || 'torrent'}.zip` });
    document.body.append(a); a.click(); setTimeout(() => a.remove(), 1500);
    toast('Your browser is downloading the .zip. It follows the server\'s download, so it can start before the torrent is finished.', { timeout: 6000 });
  };

  const paintBar = (inf) => {
    const sel = inf.files.filter((f) => picked.has(f.index));
    const size = sel.reduce((a, f) => a + f.size, 0);
    toolbar.hidden = !inf.has_metadata;
    toolbar.replaceChildren(
      h('label', { class: 'bt-all' }, h('input', { type: 'checkbox', checked: sel.length === content(inf).length && sel.length > 0, onChange: (e) => { if (e.target.checked) content(inf).forEach((f) => picked.add(f.index)); else picked.clear(); built = false; paint(last); } }), ' All'),
      h('span', { class: 'muted' }, `${sel.length} selected · ${T.fmtBytes(size)}`),
      h('span', { class: 'h5-spacer' }),
      h('button', { class: 'btn btn-primary', disabled: !sel.length, onClick: saveSelected }, icon('download', 16), D.supportsPicker() ? `Save ${sel.length > 1 ? 'selected' : 'file'} to device…` : `Download ${sel.length > 1 ? 'selected' : 'file'}`),
      sel.length > 1 && h('button', { class: 'btn', onClick: saveZip, title: 'One .zip file with everything ticked' }, 'As .zip'),
      h('button', { class: 'btn', disabled: !sel.length, title: 'Download on the server only (keeps it there), save to your device later', onClick: async () => { try { await T.wantAll(hash, [...picked], true); toast('Downloading on the server. You can save it to your device any time.'); } catch (err) { toast(err.message); } } }, 'Keep on server'));
  };

  const paint = (inf) => {
    last = inf;
    const pct = Math.round((inf.progress || 0) * 100);
    head.replaceChildren(
      h('h1', null, inf.name || 'Torrent'),
      h('div', { class: 'bt-bar' }, h('i', { style: `width:${pct}%` })),
      h('div', { class: 'bt-stat' }, h('span', null, h('b', null, inf.paused ? 'Paused' : STATE_LABEL[inf.state] || inf.state)), h('span', null, `${pct}%`),
        h('span', null, `↓ ${T.fmtRate(inf.down)}`), h('span', null, `${inf.peers} peers`), inf.total_size ? h('span', null, T.fmtBytes(inf.total_size)) : null),
      h('div', { class: 'bt-actions', style: 'justify-content:flex-start' },
        h('button', { class: 'btn btn-primary', disabled: !inf.has_metadata, onClick: () => { const f = bestFile(inf); if (f) { playItem(T.itemFor(inf, f.index, { magnet: magnetOf(inf) }), { force: true }); go('watch', hash, f.index); } } }, icon('play', 16), 'Play'),
        h('button', { class: 'btn', onClick: async () => { try { await T.pause(hash, !inf.paused); } catch (err) { toast(err.message); } } }, inf.paused ? 'Resume transfer' : 'Pause transfer'),
        h('button', { class: 'btn', onClick: () => copyText(magnetOf(inf)).then(() => toast('Magnet link copied')) }, icon('copy', 16), 'Copy magnet')));
    if (!inf.has_metadata) return;
    if (!pickedInit) { pickedInit = true; content(inf).forEach((f) => picked.add(f.index)); }
    if (built && body.dataset.n === String(inf.files.length)) {                       // update progress in place
      inf.files.forEach((f) => { const bar = body.querySelector(`[data-f="${f.index}"] .bt-bar i`); if (bar) bar.style.width = `${Math.round(f.progress * 100)}%`; const t = body.querySelector(`[data-f="${f.index}"] .pct`); if (t) t.textContent = `${Math.round(f.progress * 100)}%`; });
      paintBar(inf);
      return;
    }
    built = true;
    body.dataset.n = String(inf.files.length);
    body.replaceChildren(...inf.files.map((f) => {
      const itm = (f.kind === 'video' || f.kind === 'audio') ? T.itemFor(inf, f.index, { magnet: magnetOf(inf) }) : null;
      const at = itm ? resumePoint(itm.id) : 0;
      return h('div', { class: 'bt-file', 'data-f': f.index },
        h('input', { type: 'checkbox', class: 'bt-tick', 'aria-label': `Select ${f.name}`, checked: picked.has(f.index), onChange: (e) => { if (e.target.checked) picked.add(f.index); else picked.delete(f.index); paintBar(last); } }),
        h('div', { class: 'bt-file-main' },
          h('div', { class: 'fname', title: f.path }, icon(fileKindIcon(f), 16), ' ', f.path),
          h('div', { class: 'bt-bar' }, h('i', { style: `width:${Math.round(f.progress * 100)}%` })),
          h('div', { class: 'muted small' }, `${T.fmtBytes(f.size)} · `, h('span', { class: 'pct' }, `${Math.round(f.progress * 100)}%`), ' on the server', at > 0 ? ` · you stopped at ${fmtDuration(at)}` : '')),
        h('div', { class: 'bt-actions' },
          itm && h('button', { class: 'btn btn-primary', onClick: () => { playItem(itm, { force: true }); go('watch', hash, f.index); } }, icon('play', 16), at > 0 ? 'Continue' : 'Play'),
          itm && h('button', { class: 'btn', title: 'Add to queue', 'aria-label': 'Add to queue', onClick: () => enqueue(itm) }, icon('queueAdd', 16)),
          h('button', { class: 'btn', title: 'Save this file to your device', onClick: async () => { try { await D.saveFile({ hash, file: f.index, name: f.name, size: f.size, magnet: magnetOf(inf) }); } catch (err) { toast(err.message); } } }, icon('download', 16), 'Save')));
    }));
    paintBar(inf);
  };
  const poll = async () => {
    try {
      const inf = await T.info(hash);
      if (dead) return;
      paint(inf);
    } catch (err) {
      if (dead) return;
      if (err.code === 'no_torrent' || err.status === 404) {                        // the server forgot it (restart / cleanup): add it again from its hash
        try { await T.add({ magnet: `magnet:?xt=urn:btih:${hash}` }); } catch (e2) { head.replaceChildren(errorBox(e2)); return; }
      }
    }
    if (!dead) timer = setTimeout(poll, 1500);
  };
  poll();
  return () => { dead = true; clearTimeout(timer); };
}

// --------------------------------------------------------------------- watch --
function renderWatch(hash, file) {
  if (!hash) { go(); return null; }
  const id = `bt${hash}_${file}`;
  const slot = h('div', { id: 'playerSlot', class: 'player-slot' });
  const info = h('div', { class: 'watch-info' });
  const side = h('aside', { class: 'watch-side', 'aria-label': 'Files' });
  mount(h('div', { class: `watch bt-watch${S.settings.theater ? ' theater' : ''}` }, h('div', { class: 'watch-main' }, slot, info), side));
  let dead = false;
  const offs = [];

  // adopt what is playing, or start it from the hash alone (a shared link / page reload)
  const cur = S.current;
  const same = isTorrent(cur) && cur.torrent.hash === hash && cur.torrent.file === file;
  if (same && cur.restored && !getTorrentCtl()) playItem(cur, { autoplay: true });          // the page was reloaded: load it again and continue from where it stopped
  else if (!same) {
    const known = S.history.find((x) => x.id === id) || S.saved.find((x) => x.id === id);          // seen before: keep its title, size and magnet
    playItem(known && known.torrent ? { ...known } : { kind: 'torrent', id, title: 'Torrent', channel: '', torrent: { hash, file, magnet: `magnet:?xt=urn:btih:${hash}`, name: '', size: 0 } }, { autoplay: true, force: true });
  }

  const stats = h('div', { class: 'bt-stat' });
  const status = h('div', { class: 'bt-notice', hidden: true });
  const title = h('h1', { class: 'watch-title' });
  const fileList = h('div', { class: 'bt-files' });
  let inf = getTorrentCtl()?.info || null;

  const subsBtn = h('button', { class: 'btn', hidden: true, onClick: cycleSubs }, icon('comment', 18), 'Subtitles');
  function cycleSubs() {
    const tracks = [...($('#h5Video')?.textTracks || [])];
    if (!tracks.length) return;
    const showing = tracks.findIndex((t) => t.mode === 'showing');
    tracks.forEach((t) => { t.mode = 'disabled'; });
    const next = showing + 1;                                    // off after the last one
    if (next < tracks.length) { tracks[next].mode = 'showing'; subsBtn.lastChild.textContent = tracks[next].label || `Track ${next + 1}`; }
    else subsBtn.lastChild.textContent = 'Subtitles off';
  }
  const modeSel = h('select', { 'aria-label': 'Playback mode', onChange: (e) => setTorrentMode(e.target.value) },
    h('option', { value: 'native' }, 'Direct'), h('option', { value: 'remux' }, 'Compatibility'), h('option', { value: 'transcode' }, 'Convert (slow)'));
  const speed = h('label', { class: 'select inline' }, 'Speed ', h('select', { onChange: (e) => setRate(+e.target.value) },
    availableRates().map((r) => h('option', { value: r, selected: r === S.settings.rate }, r === 1 ? 'Normal' : `${r}×`))));

  const fileName = () => (inf?.files || getTorrentCtl()?.info?.files || []).find((f) => f.index === file)?.name || '';
  const paintInfo = () => {
    const c = S.current;
    const t = isTorrent(c) ? c.torrent : { hash, file, magnet: `magnet:?xt=urn:btih:${hash}` };
    title.textContent = c?.title || 'Torrent';
    const actions = h('div', { class: 'watch-actions' },
      h('button', { class: 'btn', onClick: () => enqueue(c) }, icon('queueAdd', 18), 'Queue'),
      h('button', { class: 'btn', onClick: () => enqueue(c, { next: true }) }, icon('playNext', 18), 'Play next'),
      h('button', { class: 'btn', onClick: () => openRoomDialog() }, icon('users', 18), roomActive() ? 'Invite' : 'Watch together'),
      h('button', { class: 'btn', title: 'Save this file to your device', onClick: async () => { try { await D.saveFile({ hash, file, name: fileName() || `${hash}-${file}`, size: t.size, magnet: t.magnet }); } catch (err) { toast(err.message); } } }, icon('download', 18), 'Save to device'),
      h('button', { class: `btn${isSaved(id) ? ' on' : ''}`, onClick: (e) => { const on_ = toggleSaved(c); e.currentTarget.classList.toggle('on', on_); toast(on_ ? 'Saved to your torrent library' : 'Removed from Saved', { timeout: 1800 }); } }, icon('bookmark', 18), isSaved(id) ? 'Saved' : 'Save'),
      h('button', { class: 'btn', onClick: () => copyText(t.magnet).then(() => toast('Magnet link copied')) }, icon('copy', 18), 'Magnet'),
      h('a', { class: 'btn', href: href(routes.torrents('t', hash)) }, icon('film', 18), 'All files'));
    const pip = h('button', { class: 'btn', 'data-pip-toggle': '', onClick: () => togglePip() }, icon('mini', 18), h('span', { class: 'pip-label' }, 'Miniplayer'));
    info.replaceChildren(title, h('div', { class: 'muted' }, c?.channel || ''), stats, status, actions,
      h('div', { class: 'watch-tools' }, speed, h('label', { class: 'select inline' }, 'Mode ', modeSel), subsBtn, pip));
    queueMicrotask(paintPipButtons);
  };
  const paintStats = (i) => {
    if (!i) return;
    inf = i;
    const pct = Math.round((i.progress || 0) * 100);
    stats.replaceChildren(h('span', null, h('b', null, STATE_LABEL[i.state] || i.state)), h('span', null, `${pct}% downloaded`),
      h('span', null, `↓ ${T.fmtRate(i.down)}`), h('span', null, `↑ ${T.fmtRate(i.up)}`), h('span', null, `${i.peers} peers · ${i.seeds} seeds`));
    if (i.files?.length) paintFiles(i);
  };
  const paintFiles = (i) => {
    const media = i.files.filter((f) => f.kind === 'video' || f.kind === 'audio');
    side.replaceChildren(h('h3', { class: 'drawer-sub' }, i.name || 'Files'));
    fileList.replaceChildren(...media.map((f) => h('button', { class: `bt-file${f.index === file ? ' playing' : ''}`, onClick: () => {
      if (f.index === file) return;
      playItem(T.itemFor(i, f.index, { magnet: i.magnet || `magnet:?xt=urn:btih:${hash}` }), { force: true });
    } }, icon(fileKindIcon(f), 18), h('span', { class: 'fname' }, f.name), h('span', { class: 'muted' }, T.fmtBytes(f.size)), h('span', null, `${Math.round(f.progress * 100)}%`))));
    side.append(fileList);
  };

  paintInfo();
  if (inf) paintStats(inf);
  offs.push(on('torrent:info', paintStats));
  offs.push(on('torrent:status', ({ text, sub }) => { status.hidden = !text || text === 'Buffering' && !sub; status.textContent = sub ? `${text} · ${sub}` : text; }));
  offs.push(on('torrent:subs', (subs) => { subsBtn.hidden = !subs.length; }));
  offs.push(on('current', (c) => {
    if (dead || !c?.id) return;
    if (!isTorrent(c)) { navigate(href(routes.watch({ id: c.id })), { replace: true }); return; }          // the room switched to a YouTube video
    if (c.torrent.hash !== hash || c.torrent.file !== file) { navigate(href(routes.torrents('watch', c.torrent.hash, c.torrent.file)), { replace: true }); return; }
    title.textContent = c.title || 'Torrent';
  }));
  offs.push(on('pip', paintPipButtons));
  const mode = getTorrentCtl()?.mode;
  if (mode) modeSel.value = mode;
  return () => { dead = true; offs.forEach((o) => o && o()); };
}

