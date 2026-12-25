/* Couchside service worker: makes the app installable and lets it open instantly, even offline.
 *
 * - The app shell (HTML, CSS, JS modules, icons) is cached. Files are fetched from the network first (3.5 s limit) so a
 *   new deploy is picked up at once; when the network is slow or gone, the cached copy is used.
 * - Only same-origin GET requests are handled. The API (search, rooms, torrents, streams), YouTube, thumbnails and
 *   everything else cross-origin go straight to the network: nothing live is ever served from a cache.
 * - Torrents live on the person's device. The page owns the data (WebTorrent + the browser's file storage); this worker
 *   only turns "/__bt/..." URLs into streamed, Range-capable responses by asking the page for the bytes:
 *     /__bt/s/<hash>/<file>/<name>?size=&type=     inline stream for <video> / <audio> (what the player uses)
 *     /__bt/d/<hash>/<file>/<name>?size=&type=     the same as a download (Content-Disposition: attachment)
 *     /__bt/z/<hash>/<name>.zip?files=1,2,3        several files as one streamed .zip (browsers without a save picker)
 *   Nothing is cached and nothing goes through a server.
 * - Bump VERSION to force every device to drop its old cache.
 */
const VERSION = 'v14';
const CACHE = `couchside-${VERSION}`;
const NETWORK_TIMEOUT = 3500;

const SHELL = [
  './', 'index.html', 'manifest.webmanifest', 'favicon.svg',
  'assets/style.css', 'assets/games.css',
  'assets/icons/icon-192.png', 'assets/icons/icon-512.png', 'assets/icons/apple-touch-icon.png',
  'assets/js/main.js', 'assets/js/util.js', 'assets/js/state.js', 'assets/js/router.js', 'assets/js/parse.js', 'assets/js/api.js',
  'assets/js/views.js', 'assets/js/ui.js', 'assets/js/player.js', 'assets/js/h5.js', 'assets/js/h5ctl.js', 'assets/js/controls.js',
  'assets/js/mini.js', 'assets/js/bg.js', 'assets/js/pwa.js', 'assets/js/search.js', 'assets/js/toast.js', 'assets/js/wakeup.js', 'assets/js/backup.js', 'assets/js/playlists.js',
  'assets/js/room.js', 'assets/js/games.js', 'assets/js/gameart.js', 'assets/js/socialgames.js', 'assets/js/drawpad.js', 'assets/js/partygames.js', 'assets/js/botcontrols.js', 'assets/js/discover.js', 'assets/js/tengine.js', 'assets/js/links.js', 'assets/js/extplayers.js', 'assets/js/sfu.js', 'assets/js/roomui.js', 'assets/js/callui.js', 'assets/js/rtc.js', 'assets/js/board.js',
  'assets/js/music.js', 'assets/js/musicui.js', 'assets/js/musicfeed.js', 'assets/js/taste.js', 'assets/js/library.js',
  'assets/js/torrentui.js', 'assets/js/tapi.js', 'assets/js/btclient.js', 'assets/js/devdl.js', 'assets/js/spotify.js', 'assets/js/spotifyui.js',
  'assets/js/lyrics.js', 'assets/js/lyricsui.js',
  'assets/js/auth.js', 'assets/js/accountui.js',
];

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    // one missing file must never break the install
    await Promise.allSettled(SHELL.map((url) => cache.add(new Request(url, { cache: 'reload' }))));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k.startsWith('couchside-') && k !== CACHE).map((k) => caches.delete(k)));
    if (self.registration.navigationPreload) { try { await self.registration.navigationPreload.disable(); } catch { /* ignore */ } }
    await self.clients.claim();
  })());
});

self.addEventListener('message', (event) => {
  if (event.data === 'SKIP_WAITING') self.skipWaiting();
  // {type:'bt-ping'} is only a heartbeat from the page while a torrent streams: receiving it keeps this worker alive
});

// ------------------------------------------------------------------ torrents --
const BT_PREFIX = new URL('__bt/', self.registration.scope).pathname;

/** 'bytes=START-END' -> [start, end] (inclusive), null for no range, 'bad' when it lies outside the file. */
function parseRange(header, size) {
  const m = /^bytes=(\d*)-(\d*)$/.exec((header || '').trim());
  if (!m || (!m[1] && !m[2])) return null;
  if (m[1] === '') { const n = +m[2]; return [Math.max(0, size - n), size - 1]; }
  const start = +m[1];
  const end = m[2] ? +m[2] : size - 1;
  if (start >= size) return 'bad';
  return [start, Math.min(end, size - 1)];
}

/** Ask the page(s) for a byte stream. The page answers {ok:true} on the channel when it has the file, then sends chunks on request. */
async function openBridge(event, request) {
  const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  const first = event.clientId ? all.filter((c) => c.id === event.clientId) : [];
  const order = [...first, ...all.filter((c) => !first.includes(c)).sort((a, b) => (b.focused - a.focused) || ((b.visibilityState === 'visible') - (a.visibilityState === 'visible')))];
  for (const client of order) {
    const ch = new MessageChannel();
    const answer = new Promise((resolve) => { ch.port1.onmessage = (e) => resolve(e.data || {}); setTimeout(() => resolve({ error: 'timeout' }), 5000); });
    try { client.postMessage(request, [ch.port2]); } catch { continue; }
    const reply = await answer;
    if (reply.ok) return { port: ch.port1, reply };
    ch.port1.close();
  }
  return null;
}

/** A ReadableStream fed by the page, one chunk per pull, so a paused <video> never makes the page read the whole file ahead. */
function portStream(port) {
  return new ReadableStream({
    pull(controller) {
      return new Promise((resolve) => {
        port.onmessage = (e) => {
          const m = e.data || {};
          if (m.chunk) controller.enqueue(new Uint8Array(m.chunk));
          else if (m.error) controller.error(new Error(m.error));
          else controller.close();
          resolve();
        };
        port.postMessage('next');
      });
    },
    cancel() { try { port.postMessage('cancel'); port.close(); } catch { /* gone */ } },
  });
}

const plain = (status, text) => new Response(text, { status, headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' } });

async function serveTorrent(event, url) {
  const parts = url.pathname.slice(BT_PREFIX.length).split('/').map((x) => { try { return decodeURIComponent(x); } catch { return x; } });
  const kind = parts[0];
  const req = event.request;
  if (kind === 'z') {
    const found = await openBridge(event, { type: 'bt-zip', hash: parts[1], files: (url.searchParams.get('files') || '').split(',').filter(Boolean).map(Number) });
    if (!found) return plain(404, 'This torrent is not open in any Couchside window. Open it again, then retry.');
    const name = (parts[2] || 'torrent.zip').replace(/["\\\r\n]/g, '_');
    return new Response(req.method === 'HEAD' ? null : portStream(found.port), { status: 200, headers: {
      'Content-Type': 'application/zip', 'Cache-Control': 'no-store',
      'Content-Disposition': `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(parts[2] || 'torrent.zip')}` } });
  }
  if (kind !== 's' && kind !== 'd') return plain(404, 'Not found');
  const size = Math.max(0, parseInt(url.searchParams.get('size'), 10) || 0);
  const type = url.searchParams.get('type') || 'application/octet-stream';
  const name = parts[3] || 'file';
  const range = parseRange(req.headers.get('range'), size);
  if (range === 'bad') return new Response(null, { status: 416, headers: { 'Content-Range': `bytes */${size}` } });
  const [start, end] = range || [0, Math.max(0, size - 1)];
  const headers = { 'Content-Type': type, 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store', 'Content-Length': String(size ? end - start + 1 : 0) };
  if (range) headers['Content-Range'] = `bytes ${start}-${end}/${size}`;
  if (kind === 'd') headers['Content-Disposition'] = `attachment; filename="${name.replace(/["\\\r\n]/g, '_')}"; filename*=UTF-8''${encodeURIComponent(name)}`;
  if (req.method === 'HEAD' || size === 0) return new Response(null, { status: range ? 206 : 200, headers });
  const found = await openBridge(event, { type: 'bt-read', hash: parts[1], file: +parts[2], start, end });
  if (!found) return plain(404, 'This torrent is not open in any Couchside window. Open it again, then retry.');
  return new Response(portStream(found.port), { status: range ? 206 : 200, headers });
}

const fromCache = async (request, { navigation = false } = {}) => {
  const cache = await caches.open(CACHE);
  return (await cache.match(request, { ignoreSearch: true }))
    || (navigation ? (await cache.match('index.html')) || (await cache.match('./')) : undefined);
};

/** Network first, but never wait longer than NETWORK_TIMEOUT when there is a cached copy to show. */
async function networkFirst(request, { navigation = false } = {}) {
  const cached = await fromCache(request, { navigation });
  const live = fetch(request).then((res) => {
    if (res && res.ok && res.type === 'basic') {
      const copy = res.clone();
      caches.open(CACHE).then((c) => c.put(navigation ? 'index.html' : request, copy)).catch(() => {});
    }
    return res;
  });
  if (!cached) return live;
  try {
    return await Promise.race([
      live,
      new Promise((_, reject) => setTimeout(() => reject(new Error('slow')), NETWORK_TIMEOUT)),
    ]);
  } catch {
    live.catch(() => {});                               // let the late response still refresh the cache
    return cached;
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin === self.location.origin && url.pathname.startsWith(BT_PREFIX) && (req.method === 'GET' || req.method === 'HEAD')) {
    event.respondWith(serveTorrent(event, url).catch((err) => plain(502, `Could not read the torrent: ${err && err.message || err}`)));
    return;
  }
  if (req.method !== 'GET') return;
  if (url.origin !== self.location.origin) return;                       // YouTube, thumbnails, the API host ...
  if (url.pathname.startsWith('/api/')) return;                          // the app's own backend, when it also serves the files
  if (req.headers.has('range')) return;                                  // media streaming
  if (url.pathname.endsWith('/sw.js')) return;
  const navigation = req.mode === 'navigate';
  event.respondWith(networkFirst(req, { navigation }).catch(async () => (await fromCache(req, { navigation })) || Response.error()));
});
