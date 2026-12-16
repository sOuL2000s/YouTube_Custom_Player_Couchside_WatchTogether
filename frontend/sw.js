/* Couchside service worker: makes the app installable and lets it open instantly, even offline.
 *
 * - The app shell (HTML, CSS, JS modules, icons) is cached. Files are fetched from the network first (3.5 s limit) so a
 *   new deploy is picked up at once; when the network is slow or gone, the cached copy is used.
 * - Only same-origin GET requests are handled. The API (search, rooms, torrents, streams), YouTube, thumbnails and
 *   everything else cross-origin go straight to the network: nothing live is ever served from a cache.
 * - Bump VERSION to force every device to drop its old cache.
 */
const VERSION = 'v1';
const CACHE = `couchside-${VERSION}`;
const NETWORK_TIMEOUT = 3500;

const SHELL = [
  './', 'index.html', 'manifest.webmanifest', 'favicon.svg',
  'assets/style.css',
  'assets/icons/icon-192.png', 'assets/icons/icon-512.png', 'assets/icons/apple-touch-icon.png',
  'assets/js/main.js', 'assets/js/util.js', 'assets/js/state.js', 'assets/js/router.js', 'assets/js/parse.js', 'assets/js/api.js',
  'assets/js/views.js', 'assets/js/ui.js', 'assets/js/player.js', 'assets/js/h5.js', 'assets/js/h5ctl.js', 'assets/js/controls.js',
  'assets/js/mini.js', 'assets/js/bg.js', 'assets/js/pwa.js', 'assets/js/search.js', 'assets/js/toast.js', 'assets/js/wakeup.js', 'assets/js/backup.js',
  'assets/js/room.js', 'assets/js/roomui.js', 'assets/js/callui.js', 'assets/js/rtc.js', 'assets/js/board.js',
  'assets/js/music.js', 'assets/js/musicui.js', 'assets/js/musicfeed.js', 'assets/js/taste.js', 'assets/js/library.js',
  'assets/js/torrentui.js', 'assets/js/tapi.js', 'assets/js/devdl.js', 'assets/js/spotify.js', 'assets/js/spotifyui.js',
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
});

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
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;                       // YouTube, thumbnails, the API host ...
  if (url.pathname.startsWith('/api/')) return;                          // the app's own backend, when it also serves the files
  if (req.headers.has('range')) return;                                  // media streaming
  if (url.pathname.endsWith('/sw.js')) return;
  const navigation = req.mode === 'navigate';
  event.respondWith(networkFirst(req, { navigation }).catch(async () => (await fromCache(req, { navigation })) || Response.error()));
});
