#!/usr/bin/env python3
"""
End-to-end tests for free movies, music and games (Internet Archive, itch.io launcher) and the torrent engine fallback, in real
(headless) Chrome with three people in one room talking to the real server.

    python e2e/run_discover_e2e.py            # add --headed to watch, --chrome /path/to/chrome, --shots dir
"""
import argparse, os, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
VID1 = "dQw4w9WgXcQ"

ap = argparse.ArgumentParser()
ap.add_argument("--headed", action="store_true")
ap.add_argument("--chrome", default=None)
ap.add_argument("--shots", default=None)
args = ap.parse_args()
if args.shots: os.makedirs(args.shots, exist_ok=True)

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

def wait(fn, timeout=10.0, step=0.15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception:  # noqa
            pass
        time.sleep(step)
    return False

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

PORT = free_port()
BASE = f"http://localhost:{PORT}"
server = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(PORT)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUNBUFFERED="1"))
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
    except OSError: time.sleep(0.1)

# A "screen" for getDisplayMedia: an animated canvas plus a quiet tone. Calling stop() on the video track ends it like the browser's "Stop sharing".
DISPLAY_STUB = """
navigator.mediaDevices.getDisplayMedia = async function () {
  const c = document.createElement('canvas'); c.width = 640; c.height = 360;
  const g = c.getContext('2d'); let n = 0;
  setInterval(() => { g.fillStyle = '#123'; g.fillRect(0, 0, 640, 360); g.fillStyle = '#fc0'; g.fillRect((n++ * 7) % 600, 120, 40, 40); }, 60);
  const s = c.captureStream(15);
  const ac = new AudioContext(); const o = ac.createOscillator(); const d = ac.createMediaStreamDestination(); o.connect(d); o.start();
  d.stream.getAudioTracks().forEach((t) => s.addTrack(t));
  window.__displayCalls = (window.__displayCalls || 0) + 1;
  return s;
};
"""

def viewer(browser, name, width=1366, height=800, touch=False, screen=True):
    kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2) if touch else {}
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write", "camera", "microphone"], **kw)
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        if "archive.org/download/" in u:
            if u.endswith(".mp3"): return r.fulfill(body=open("/tmp/arch_track.mp3", "rb").read(), content_type="audio/mpeg")
            return r.fulfill(body=open("/tmp/arch_film.mp4", "rb").read(), content_type="video/mp4")
        if "archive.org/services/img" in u:
            return r.fulfill(body=bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63f8ffff3f0005fe02fea7d6050f0000000049454e44ae426082"), content_type="image/png")
        if "archive.org/embed/" in u: return r.fulfill(body="<html><body>embedded game</body></html>", content_type="text/html")
        return r.abort()
    ctx.route("**/*", route)
    if screen: ctx.add_init_script(DISPLAY_STUB)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

shot = lambda pg, n: pg.screenshot(path=os.path.join(args.shots, n)) if args.shots else None
js = lambda pg, expr: pg.evaluate(expr)
mod = lambda pg, m, expr: pg.evaluate(f"import('/assets/js/{m}.js').then(m => {expr})")
mem = lambda pg: pg.evaluate("import('/assets/js/room.js').then(m => m.R.mid)")

def start_room(pg, name):
    pg.goto(f"{BASE}/#/watch?v={VID1}")
    wait(lambda: pg.evaluate("window.__yt && window.__yt.getPlayerState() === 1"))
    pg.click("#btnRoom")
    pg.fill(".room-card input[aria-label='Your name']", name)
    pg.click("text=Start a room")
    return wait(lambda: pg.inner_text("#roomDrawer .invite-code") or False)

def join_room(pg, code, name):
    pg.goto(f"{BASE}/#/room/{code}")
    pg.wait_for_selector(".invite-card button:has-text('Join the room')")
    pg.fill(".invite-card input", name)
    pg.click("text=Join the room")
    wait(lambda: pg.locator("#roomPeople .person").count() >= 2)

def has_remote_audio(pg):
    """true when an <audio> element in the page is playing a live remote stream"""
    return pg.evaluate("""() => [...document.querySelectorAll('#callAudio audio')].some(a => a.srcObject && a.srcObject.getAudioTracks().some(t => t.readyState === 'live'))""")

def remote_video_ok(pg, key_suffix):
    """a tile whose <video> is actually decoding frames"""
    return pg.evaluate("""(suffix) => [...document.querySelectorAll('.tile')].some(t => t.dataset.key.endsWith(suffix) && t.classList.contains('has-video') && !t.classList.contains('mine') && t.querySelector('video').videoWidth > 0)""", key_suffix)
try:
  with sync_playwright() as p:
    browser = p.chromium.launch(
        executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
        headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    A = viewer(browser, "Alice", screen=False); B = viewer(browser, "Bob", screen=False)
    code = start_room(A, "Alice")
    check("Alice starts a room", code and len(code) == 6, code)
    join_room(B, code, "Bob")

    print("Server API")
    api = lambda pg, path: pg.evaluate("(p) => fetch(p).then(r => r.json().then(j => [r.status, j]))", path)
    st, j = api(A, "/api/archive/search?q=film&kind=movies")
    check("archive search returns items with Archive thumbnails", st == 200 and len(j["items"]) == 2 and j["items"][0]["thumbnail"].startswith("https://archive.org/services/img/"), j)
    st, j = api(A, "/api/archive/search?q=x&kind=pirate")
    check("an unknown kind is refused", st == 400)
    st, j = api(A, "/api/archive/item?id=test_film")
    check("a movie resolves to one playable file", st == 200 and len(j["media"]) == 1 and j["media"][0]["url"].endswith("/test_film.mp4"), j)
    st, j = api(A, "/api/archive/item?id=..%2Fetc")
    check("a bad identifier is refused", st == 400)
    st, j = api(A, "/api/torrent/status")
    check("torrent status reports the server engine", st == 200 and "engine" in j and "available" in j["engine"], j)

    print("Free to watch, hear and play")
    A.click("#btnLink")
    wait(lambda: A.locator(".link-dialog").is_visible())
    check("the link dialog offers the free-content browser", A.locator("button:has-text('Browse free movies, music and games')").count() == 1)
    A.click("button:has-text('Browse free movies, music and games')")
    check("movies are listed", wait(lambda: A.locator(".dc-card").count() == 2))
    shot(A, "discover.png")
    A.locator(".dc-card:has-text('Test Film') button:has-text('Play')").click()
    check("playing a film starts it for the room", wait(lambda: A.evaluate("import('/assets/js/state.js').then(m => m.S.current && m.S.current.kind === 'link' && m.S.current.link.provider === 'media' && m.S.current.title === 'Test Film')")))
    check("Bob gets the same film", wait(lambda: B.evaluate("import('/assets/js/state.js').then(m => !!(m.S.current && m.S.current.title === 'Test Film'))"), 12))
    check("the video element really loads the file", wait(lambda: A.evaluate("(() => { const v = document.querySelector('video'); return !!v && v.readyState >= 2 && v.duration > 1; })()"), 12))

    A.click("#btnLink"); A.click("button:has-text('Browse free movies, music and games')")
    A.click("button[role=tab]:has-text('Music and audio')")
    wait(lambda: A.locator(".dc-card:has-text('Test Album')").count() == 1)
    A.locator(".dc-card:has-text('Test Album') button:has-text('Play')").click()
    check("an album plays as a playlist in track order", wait(lambda: A.evaluate("import('/assets/js/state.js').then(m => m.S.current && m.S.current.title === 'First')")))
    A.click("#btnLink"); A.click("button:has-text('Browse free movies, music and games')")
    A.click("button[role=tab]:has-text('Browser games')")
    check("itch.io and other game sites are linked safely", A.locator(".dc-link[href*='itch.io']").count() >= 3 and all("noopener" in (a.get_attribute("rel") or "") for a in A.locator(".dc-link").all()))
    A.click("button[role=tab]:has-text('Old games')")
    check("old games are searchable too", wait(lambda: A.locator(".dc-card:has-text('Test Game')").count() == 1))
    A.keyboard.press("Escape")
    check("Escape closes the dialog", wait(lambda: not A.locator("#modal .dc-dialog").count()))

    print("Games lobby")
    A.keyboard.press("g")
    wait(lambda: A.locator("#games").is_visible())
    check("the games lobby links to browser games", A.locator("#games button:has-text('Browse free browser games')").count() == 1)
    A.click("#games button:has-text('Browse free browser games')")
    check("it opens the browser-games tab", wait(lambda: A.locator(".dc-link[href*='itch.io']").count() >= 3))
    A.keyboard.press("Escape")

    print("Torrent engines and the fallback between them")
    A.goto(f"{BASE}/#/watch?v={VID1}")
    eng = A.evaluate("import('/assets/js/tapi.js').then(async T => { const s = await T.status(true); return s.engine; })")
    check("the page learns the server's engine", isinstance(eng, dict) and "available" in eng, eng)
    if eng.get("available"):
        res = A.evaluate("""import('/assets/js/tapi.js').then(async T => {
            T.setVia('auto');
            const hash = 'ab'.repeat(20);
            const b = await T.add({ magnet: 'magnet:?xt=urn:btih:' + hash });
            const first = b.where;
            let err = null;
            try { await T.whenReady(b.id, { timeout: 9000 }); } catch (e) { err = e.code || String(e); }
            const inf = await T.info(b.id);
            await T.remove(b.id);
            return { first, after: inf.where, err };
        })""")
        check("auto mode asks the server first", res["first"] == "server", res)
        check("with no peers anywhere it falls back to this browser and then reports no peers", res["after"] == "browser" and res["err"] in ("no_peers",), res)
        res = A.evaluate("""import('/assets/js/tapi.js').then(async T => {
            T.setVia('browser');
            const b = await T.add({ magnet: 'magnet:?xt=urn:btih:' + 'cd'.repeat(20) });
            await T.remove(b.id); T.setVia('auto');
            return b.where;
        })""")
        check("'this browser first' really starts in the browser", res == "browser", res)
        # a REAL swarm: a local libtorrent seeder; the server engine finds it through the magnet's peer hint and streams it over HTTP
        import libtorrent as lt, tempfile
        work = tempfile.mkdtemp(); pack = os.path.join(work, "pack"); os.makedirs(pack)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=15:duration=3", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", os.path.join(pack, "clip.mp4")], check=True)
        fs = lt.file_storage(); lt.add_files(fs, pack)
        ct = lt.create_torrent(fs, piece_size=16384); lt.set_piece_hashes(ct, work)
        ti = lt.torrent_info(lt.bdecode(lt.bencode(ct.generate())))
        sport = free_port()
        seeder = lt.session({"listen_interfaces": f"127.0.0.1:{sport}", "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False})
        prm = lt.add_torrent_params(); prm.ti = ti; prm.save_path = work; seeder.add_torrent(prm)
        magnet = f"magnet:?xt=urn:btih:{ti.info_hashes().v1}&x.pe=127.0.0.1:{sport}"
        res = A.evaluate("""(magnet) => import('/assets/js/tapi.js').then(async T => {
            T.setVia('server');
            const b = await T.add({ magnet });
            const inf = await T.whenReady(b.id, { timeout: 30000 });
            const f = inf.files.find((x) => x.kind === 'video');
            await T.want(b.id, f.index, false);
            const url = await T.streamUrl(b.id, f.index);
            const v = document.createElement('video'); v.muted = true; v.src = url; document.body.append(v);
            await new Promise((ok, no) => { v.onloadeddata = ok; v.onerror = () => no(new Error('video error')); setTimeout(() => no(new Error('timeout')), 25000); });
            const out = { where: b.where, duration: v.duration, name: f.name, url };
            v.remove(); await T.remove(b.id); T.setVia('auto');
            return out;
        })""", magnet) if True else None
        check("a real torrent is fetched by the server engine and plays in a <video> over HTTP", isinstance(res, dict) and res["where"] == "server" and res["duration"] > 1, res)
        seeder.abort() if hasattr(seeder, "abort") else None
    else:
        print("  (server engine not installed here: fallback test skipped)")

    for pg in (A, B):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "ERR_FAILED" not in e and "ERR_ABORTED" not in e and "WebSocket connection to 'wss://tracker" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
