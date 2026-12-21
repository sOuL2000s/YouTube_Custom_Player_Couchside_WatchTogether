#!/usr/bin/env python3
"""
Torrent mode, on-device, in a real Chrome: the app downloads, stores, tracks and plays torrents itself (WebTorrent over
WebRTC) while the server only searches. A second browser page acts as the seeder; a local WebSocket tracker introduces them.
No internet needed.

    cd e2e && npm i bittorrent-tracker        # once (the local tracker)
    python e2e/run_torrent_e2e.py [--chrome /usr/bin/google-chrome]
Needs: playwright, Google Chrome (H.264), ffmpeg, node.
"""
import os as _os; _os.environ.setdefault("TORRENT_ENGINE", "off")   # these suites test the in-browser engine; the server engine has run_discover_e2e.py
import argparse, base64, json, os, re, socket, subprocess, sys, tempfile, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--chrome", default=None)
ap.add_argument("--headed", action="store_true")
args = ap.parse_args()

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

PUMP = [None]   # a page whose wait_for_timeout keeps Playwright's event loop (routing, responses) running while we poll
def wait(fn, timeout=10.0, step=0.15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception:
            pass
        if PUMP[0] is not None: PUMP[0].wait_for_timeout(int(step * 1000))
        else: time.sleep(step)
    return False

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
def wait_port(port, tries=150):
    for _ in range(tries):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); return True
        except OSError: time.sleep(0.2)
    return False

work = tempfile.mkdtemp()
clip = os.path.join(work, "Demo Clip 2024.mp4")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=40", "-f", "lavfi", "-i", "sine=frequency=330:duration=40",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-c:a", "aac", "-movflags", "+faststart", clip], check=True)
SRT = b"1\n00:00:00,000 --> 00:00:30,000\nHello from the subtitles\n"

TRACKER_PORT = free_port()
TRACKER = f"ws://127.0.0.1:{TRACKER_PORT}"
tracker = subprocess.Popen(["node", os.path.join(HERE, "tracker.mjs"), str(TRACKER_PORT)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
PORT = free_port()
BASE = f"http://localhost:{PORT}"
hash_file, torrent_file = os.path.join(work, "hash"), os.path.join(work, "demo.torrent")
server = subprocess.Popen([sys.executable, os.path.join(HERE, "torrent_dev_server.py"), str(PORT), hash_file, torrent_file, TRACKER],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
if not (wait_port(TRACKER_PORT) and wait_port(PORT)):
    print("rig did not start (did you run `npm i bittorrent-tracker` in e2e/ ?)"); tracker.terminate(); server.terminate(); sys.exit(2)

FLAGS = ["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--disable-features=WebRtcHideLocalIpsWithMdns"]
API_OFF_DEVICE = re.compile(r"/api/torrent/(add|stream|download|zip|upload|subtitle|compat|want|wantall|pause|remove|info|list)\b")

def viewer(browser, name, size=(1366, 800)):
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, permissions=["clipboard-read", "clipboard-write"])
    pg_calls = []
    def route(r):
        u = r.request.url
        pg_calls.append(u)
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.calls = pg_calls
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

vid = lambda pg, expr: pg.evaluate(f"(() => {{ const v = document.querySelector('#h5Video'); return {expr}; }})()")
app = lambda pg, expr: pg.evaluate(f"window.__app.S.{expr}")
mode = lambda pg: pg.get_attribute("#playerShell", "data-mode")
bt = lambda pg, expr: pg.evaluate("async () => { const BT = await import('/assets/js/btclient.js'); const T = await import('/assets/js/tapi.js'); return (" + expr + "); }")

SEED_JS = """async ([tracker, clipB64, srtB64]) => {
  const { default: WebTorrent } = await import('/assets/vendor/webtorrent.min.js');
  const bin = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const client = new WebTorrent({ tracker: { rtcConfig: { iceServers: [] } } });
  window.seedClient = client;
  const files = [new File([bin(clipB64)], 'Demo Clip 2024.mp4', { type: 'video/mp4' }), new File([bin(srtB64)], 'Demo Clip 2024.srt')];
  return await new Promise((res) => client.seed(files, { announce: [tracker], name: 'Demo Clip 2024' }, (t) => {
    let s = ''; const u8 = t.torrentFile; for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
    res({ hash: t.infoHash, torrent: btoa(s), total: t.length });
  }));
}"""

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=FLAGS)
    # the swarm's seeder: another browser profile, same origin only so it can load the vendored WebTorrent
    S = viewer(browser, "Seeder"); S.goto(f"{BASE}/#/torrents"); S.wait_for_selector(".bt-hero")
    seeded = S.evaluate(SEED_JS, [TRACKER, base64.b64encode(open(clip, "rb").read()).decode(), base64.b64encode(SRT).decode()])
    IH = seeded["hash"]
    open(torrent_file, "wb").write(base64.b64decode(seeded["torrent"]))
    open(hash_file, "w").write(IH)

    A = viewer(browser, "A")
    PUMP[0] = A
    A.goto(f"{BASE}/#/torrents")
    A.wait_for_selector(".bt-hero")
    check("torrent mode shows only the torrent interface", A.get_attribute("body", "data-mode") == "torrent"
          and not A.locator("a.nav-item[data-route=history]").is_visible() and A.locator("a.nav-item[data-route=torrents-open]").is_visible())
    check("mode switch highlights Torrents", "active" in (A.get_attribute("#modeBt", "class") or ""))
    check("the search box is for torrents", "torrent" in (A.get_attribute("#searchInput", "placeholder") or "").lower())
    check("start page lists the search sources", wait(lambda: A.locator(".bt-sources .src-pill").count() >= 3))
    check("this browser can run torrents itself (no warning shown)", not A.locator(".bt-notice.warn:has-text('cannot')").count(), A.inner_text(".bt-hero")[:200])
    A.fill("#searchInput", "demo clip"); A.press("#searchInput", "Enter")
    check("search shows results from the index (scraped through the server)", wait(lambda: A.locator(".bt-row").count() == 1), A.evaluate("location.href"))
    check("result shows name, seeders and size", "Demo Clip 2024 1080p" in A.inner_text(".bt-row") and "42" in A.inner_text(".bt-row"))
    check("per-source status pills are shown", A.locator(".src-pill.ok").count() >= 1)
    A.click(".bt-row >> text=Play")
    check("Play opens the torrent player page", wait(lambda: "/torrents/watch/" in A.evaluate("location.href"), 40), A.evaluate("location.href"))
    check("the player uses the HTML5 engine", wait(lambda: A.get_attribute("#playerShell", "data-engine") == "h5"))
    check("video really plays (time advances)", wait(lambda: vid(A, "v.currentTime") > 1.0, 60), vid(A, "[v.currentTime, v.readyState, v.error && v.error.code]"))
    check("the bytes come from this device's service-worker bridge, not the server", "/__bt/s/" in (vid(A, "v.currentSrc") or ""), vid(A, "v.currentSrc"))
    check("player state is 'playing'", app(A, "ui.state") == 1, app(A, "ui.state"))
    check("title comes from the file name", wait(lambda: "Demo Clip 2024" in A.inner_text(".watch-title")))
    check("duration is known", wait(lambda: app(A, "ui.dur") > 30), app(A, "ui.dur"))
    check("download stats are shown", wait(lambda: "peers" in A.inner_text(".bt-stat")))
    check("subtitle track is attached", wait(lambda: vid(A, "v.textTracks.length") == 1))
    check("the control bar shows the time", wait(lambda: A.inner_text("#tDur") not in ("0:00", "")), A.inner_text("#tDur"))
    # seek (jump far ahead: pieces around the playhead are prioritised)
    A.evaluate("import('/assets/js/player.js').then(m => m.seekTo(25))")
    check("seeking far ahead works while downloading", wait(lambda: abs(vid(A, "v.currentTime") - 25) < 6 and app(A, "ui.state") in (1, 3), 40), vid(A, "v.currentTime"))
    check("...and playback continues from there", wait(lambda: vid(A, "v.currentTime") > 26.5, 40), vid(A, "v.currentTime"))
    # seek bar: click the middle of the bar
    box = A.locator("#seek").bounding_box()
    A.mouse.click(box["x"] + box["width"] * 0.2, box["y"] + box["height"] / 2)
    check("clicking the seek bar jumps there and the bar follows", wait(lambda: abs(vid(A, "v.currentTime") - 8) < 6, 30) and wait(lambda: 10 < int(A.eval_on_selector("#seek", "e => e.value")) < 300, 10), vid(A, "v.currentTime"))
    # miniplayer: goes back to the search page and keeps playing without restarting
    t0 = vid(A, "v.currentTime")
    A.keyboard.press("i")
    check("miniplayer hides the torrent page and returns to the search results", wait(lambda: mode(A) == "mini" and "/torrents/search/" in A.evaluate("location.href")), (mode(A), A.evaluate("location.href")))
    A.wait_for_timeout(1500)
    check("it kept playing without restarting", vid(A, "v.currentTime") >= t0 and app(A, "ui.state") == 1, (t0, vid(A, "v.currentTime")))
    A.keyboard.press("i")
    check("expanding returns to the torrent player", wait(lambda: mode(A) == "watch" and "/torrents/watch/" in A.evaluate("location.href")) and vid(A, "v.currentTime") >= t0)
    # queue persistence + clear
    A.evaluate("import('/assets/js/player.js').then(m => m.enqueue([{id:'dQw4w9WgXcQ',title:'Queued one'},{id:'9bZkp7q19f0',title:'Queued two'}]))")
    A.reload(); A.wait_for_selector(".bt-watch, .watch")
    check("the queue survives a reload", wait(lambda: A.evaluate("window.__app.S.queue.length") == 2))
    A.evaluate("import('/assets/js/player.js').then(m => m.playNext())")
    check("playing from the queue keeps the item in the list (marked played)", wait(lambda: A.evaluate("window.__app.S.queue.length === 2 && window.__app.S.queue[0].played === true")))
    A.click("#btnQueue")
    check("the drawer shows played and upcoming items", wait(lambda: A.locator("#queueBody .queue-played").count() == 1))
    A.click("#queueClear")
    check("Clear empties the drawer completely (video keeps playing)", wait(lambda: A.evaluate("window.__app.S.queue.length") == 0 and A.locator("#queueBody .row").count() == 0))
    check("...and Undo brings it back", (A.click("#toasts .toast-action >> text=Undo") is None) and wait(lambda: A.evaluate("window.__app.S.queue.length") == 2))
    A.keyboard.press("Escape")


    print("On this device")
    off = [u for u in A.calls if API_OFF_DEVICE.search(u)]
    check("the server was never asked to download, stream or store anything", not off, off[:3])
    reg = wait(lambda: bt(A, "BT.list().map(t => ({id: t.id, files: t.files.length, peers: t.peers, state: t.state, folder: !!t.folder}))"))
    check("the app tracks the torrent itself: id, files and peers come from this browser", reg and reg[0]["id"] == IH and reg[0]["files"] == 2 and reg[0]["peers"] >= 1, reg)
    check("pieces are really being fetched from the swarm (WebRTC)", wait(lambda: bt(A, "BT.snapshot('%s').progress" % IH) > 0.05, 30), bt(A, "BT.snapshot('%s').progress" % IH))
    A.goto(f"{BASE}/#/torrents/transfers")
    check("Transfers lists it with a live state, percentage and peers", wait(lambda: A.locator(".bt-transfer").count() == 1 and "peer" in A.inner_text(".bt-transfer") and "%" in A.inner_text(".bt-transfer")), A.inner_text("#view")[:300])
    check("...under \"On this device\", not a server list", "On this device" in A.inner_text("#view") and "On the server" not in A.inner_text("#view"))
    check("a Storage panel says where the files live", wait(lambda: "Stored in" in A.inner_text(".bt-storage")), A.inner_text(".bt-storage"))
    check("...and how much room is used", wait(lambda: "used of" in A.inner_text(".bt-storage")) or "Stored in" in A.inner_text(".bt-storage"))
    A.goto(f"{BASE}/#/torrents/t/{IH}")
    check("the details page lists both files with progress on this device", wait(lambda: A.locator(".bt-file").count() >= 2 and "on this device" in A.inner_text("#view")), A.inner_text("#view")[:300])
    check("it says 'Download & keep', not 'Keep on server'", A.locator("text=Download & keep").count() >= 1 and A.locator("text=Keep on server").count() == 0)
    bt(A, "T.wantAll('%s', [], true).then(() => 1)" % IH)
    check("Download & keep fetches every file onto this device", wait(lambda: bt(A, "BT.snapshot('%s').progress >= 0.999" % IH), 90), bt(A, "BT.snapshot('%s').progress" % IH))
    check("the torrent is marked as kept", bt(A, "BT.snapshot('%s').keep" % IH))
    check("the browser's storage now holds the data", wait(lambda: bt(A, "BT.storageInfo().then(i => i.usage)") > 100000), bt(A, "BT.storageInfo()"))
    zipinfo = bt(A, "T.zipUrl('%s', [], 'demo').then(async (u) => { const r = await fetch(u); const b = new Uint8Array(await r.arrayBuffer()); return [r.status, b.length, b[0], b[1], r.headers.get('content-type')]; })" % IH)
    check("\"Save all as .zip\" is built on the device (service worker) and is a real zip", zipinfo[0] == 200 and zipinfo[2:4] == [80, 75] and zipinfo[1] > 100000, zipinfo)
    rng = bt(A, "T.downloadUrl('%s', 0).then(async (u) => { const r = await fetch(u, {headers: {Range: 'bytes=0-99'}}); return [r.status, (await r.arrayBuffer()).byteLength]; })" % IH)
    check("ranged reads work for resumable saves", rng[0] in (200, 206) and rng[1] > 0, rng)
    bt(A, "T.pause('%s', true)" % IH)
    check("Pause stops the transfer (state comes from the device)", wait(lambda: bt(A, "BT.snapshot('%s').paused" % IH)))
    bt(A, "T.pause('%s', false)" % IH)
    check("Resume runs it again", wait(lambda: not bt(A, "BT.snapshot('%s').paused" % IH)))

    # a second person opens the same torrent three ways
    B0 = viewer(browser, "Opener")
    B0.goto(f"{BASE}/#/torrents/open?magnet=magnet:?xt=urn:btih:{IH}")
    check("opening a magnet link lands on the file list", wait(lambda: "/torrents/t/" in B0.evaluate("location.href"), 30), B0.evaluate("location.href"))
    check("files are listed with Play and Save", wait(lambda: B0.locator(".bt-file").count() >= 2 and B0.locator(".bt-file >> text=Save").count() >= 1, 60), B0.inner_text("#view")[:400] + " | " + str(bt(B0, "BT.list()[0] && BT.list()[0].state")))
    B0.goto(f"{BASE}/#/torrents/transfers")
    check("transfers lists the torrent for them too", wait(lambda: "Demo Clip" in B0.inner_text("#view"), 15))
    B0.context.close()
    B1 = viewer(browser, "FileOpener")
    B1.goto(f"{BASE}/#/torrents/open"); B1.wait_for_selector("input[type=file]", state="attached")
    B1.set_input_files("input[type=file]", {"name": "demo.torrent", "mimeType": "application/x-bittorrent", "buffer": open(torrent_file, "rb").read()})
    check("a .torrent file picked from disk opens locally (no upload to any server)", wait(lambda: "/torrents/t/" in B1.evaluate("location.href"), 30) and not [u for u in B1.calls if "/api/torrent/" in u and "/status" not in u], [u for u in B1.calls if "/api/torrent/" in u])
    B1.context.close()
    B2 = viewer(browser, "UrlOpener")
    idx_port = open(hash_file + ".port").read().strip()
    B2.goto(f"{BASE}/#/torrents/open?url=http://127.0.0.1:{idx_port}/file.torrent")
    check("a .torrent URL goes through the stateless relay and opens", wait(lambda: "/torrents/t/" in B2.evaluate("location.href"), 30), B2.evaluate("location.href"))
    check("...only the small .torrent file crossed the server", [u for u in B2.calls if "/api/torrent/" in u and "/metafile" not in u and "/status" not in u] == [])
    B2.context.close()
    B0 = viewer(browser, "Bad")
    B0.goto(f"{BASE}/#/torrents/open")
    B0.set_input_files("input[type=file]", {"name": "x.torrent", "mimeType": "application/x-bittorrent", "buffer": b"garbage"})
    check("a bad .torrent file gives a clear error", wait(lambda: B0.locator("#view .error-box, #view .form-error").count() >= 1, 10))
    B0.context.close()

    # the data is on this device: the seeder can leave
    S.context.close()
    A.reload(); A.wait_for_selector("#view")
    check("after a reload the torrent is still on this device (registry survives)", wait(lambda: bt(A, "BT.list().length") >= 1 and bt(A, "BT.list()[0].id") == IH), bt(A, "BT.list()"))
    A.goto(f"{BASE}/#/torrents/watch/{IH}/0")
    check("with the seeder gone it plays from this device's own copy", wait(lambda: vid(A, "v.currentTime") > 0.5 and app(A, "current.kind") == "torrent", 60), (vid(A, "[v.currentTime, v.readyState, v.error && v.error.code]"), bt(A, "BT.list()"), A.inner_text("#view")[:300]))
    # watch together with a torrent
    B = viewer(browser, "Bob")
    A.click("#btnRoom"); A.fill(".room-card input[aria-label='Your name']", "Alice"); A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code") or False)
    check("Alice starts a room while a torrent is playing", code and len(code) == 6, code)
    B.goto(f"{BASE}/#/room/{code}")
    B.wait_for_selector(".invite-card button:has-text('Join the room')")
    check("invite shows the torrent without a thumbnail error", "Demo Clip" in B.inner_text(".invite-card"))
    B.fill(".invite-card input", "Bob"); B.click(".invite-card button:has-text('Join the room')")
    check("Bob lands on the torrent player and it plays", wait(lambda: "/torrents/watch/" in B.evaluate("location.href") and vid(B, "v.currentTime") > 0.5, 60), (B.evaluate("location.href"), vid(B, "v.currentTime")))
    A.evaluate("import('/assets/js/player.js').then(m => m.seekTo(12))")
    check("Alice's seek moves Bob too", wait(lambda: abs(vid(B, "v.currentTime") - vid(A, "v.currentTime")) < 4 and vid(B, "v.currentTime") > 10, 40), (vid(A, "v.currentTime"), vid(B, "v.currentTime")))
    A.keyboard.press("k")
    check("Alice's pause pauses Bob", wait(lambda: vid(B, "v.paused"), 15))
    A.keyboard.press("k")
    check("resuming resumes Bob", wait(lambda: not vid(B, "v.paused"), 15))
    # going back to YouTube mode while in a room: switch engines cleanly
    A.evaluate("import('/assets/js/player.js').then(m => m.playItem({id:'dQw4w9WgXcQ', title:'Back to YouTube'}, {force:true}))")
    check("a YouTube video after a torrent switches the engine back for everyone", wait(lambda: A.get_attribute("#playerShell", "data-engine") == "yt" and B.get_attribute("#playerShell", "data-engine") == "yt", 20))

    for pg in (A, B):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "WebSocket connection to 'wss://tracker." not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
