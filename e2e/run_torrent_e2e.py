#!/usr/bin/env python3
"""
Torrent mode in a real Chrome against the real server, a real libtorrent engine and a local seeder (no internet):
search, play, seek, subtitles, miniplayer, queue, open-a-magnet, transfers and watching together.

    python e2e/run_torrent_e2e.py --server-python /path/to/python/with/libtorrent
Needs: playwright, Google Chrome (H.264), ffmpeg, and libtorrent for the server process.
"""
import argparse, os, socket, subprocess, sys, tempfile, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--server-python", default=sys.executable)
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

s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
BASE = f"http://localhost:{PORT}"
hash_file = os.path.join(tempfile.mkdtemp(), "hash")
server = subprocess.Popen([args.server_python, os.path.join(HERE, "torrent_dev_server.py"), str(PORT), hash_file],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
for _ in range(150):
    try:
        socket.create_connection(("127.0.0.1", PORT), 0.2).close()
        if os.path.exists(hash_file) and open(hash_file).read(): break
    except OSError: pass
    time.sleep(0.2)
IH = open(hash_file).read().strip()

def viewer(browser, name):
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, permissions=["clipboard-read", "clipboard-write"])
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

vid = lambda pg, expr: pg.evaluate(f"(() => {{ const v = document.querySelector('#h5Video'); return {expr}; }})()")
app = lambda pg, expr: pg.evaluate(f"window.__app.S.{expr}")
mode = lambda pg: pg.get_attribute("#playerShell", "data-mode")

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    A = viewer(browser, "A")
    PUMP[0] = A
    A.goto(f"{BASE}/#/torrents")
    A.wait_for_selector(".bt-hero")
    check("torrent mode shows only the torrent interface", A.get_attribute("body", "data-mode") == "torrent"
          and not A.locator("a.nav-item[data-route=history]").is_visible() and A.locator("a.nav-item[data-route=torrents-open]").is_visible())
    check("mode switch highlights Torrents", "active" in (A.get_attribute("#modeBt", "class") or ""))
    check("the search box is for torrents", "torrent" in (A.get_attribute("#searchInput", "placeholder") or "").lower())
    check("start page lists the search sources", wait(lambda: A.locator(".bt-sources .src-pill").count() >= 3))
    A.fill("#searchInput", "demo clip"); A.press("#searchInput", "Enter")
    check("search shows results from the index (scraped through the server)", wait(lambda: A.locator(".bt-row").count() == 1), A.url)
    check("result shows name, seeders and size", "Demo Clip 2024 1080p" in A.inner_text(".bt-row") and "42" in A.inner_text(".bt-row"))
    check("per-source status pills are shown", A.locator(".src-pill.ok").count() >= 1)
    A.click(".bt-row >> text=Play")
    check("Play opens the torrent player page", wait(lambda: "/torrents/watch/" in A.url, 40), A.url)
    check("the player uses the HTML5 engine", wait(lambda: A.get_attribute("#playerShell", "data-engine") == "h5"))
    check("video really plays (time advances)", wait(lambda: vid(A, "v.currentTime") > 1.0, 60), vid(A, "[v.currentTime, v.readyState, v.error && v.error.code]"))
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
    check("miniplayer hides the torrent page and returns to the search results", wait(lambda: mode(A) == "mini" and "/torrents/search/" in A.url), (mode(A), A.url))
    A.wait_for_timeout(1500)
    check("it kept playing without restarting", vid(A, "v.currentTime") >= t0 and app(A, "ui.state") == 1, (t0, vid(A, "v.currentTime")))
    A.keyboard.press("i")
    check("expanding returns to the torrent player", wait(lambda: mode(A) == "watch" and "/torrents/watch/" in A.url) and vid(A, "v.currentTime") >= t0)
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

    # open a magnet link + transfers
    B0 = viewer(browser, "Opener")
    B0.goto(f"{BASE}/#/torrents/open?magnet=magnet:?xt=urn:btih:{IH}")
    check("opening a magnet link lands on the file list", wait(lambda: "/torrents/t/" in B0.url, 30), B0.url)
    check("files are listed with Play and Save", wait(lambda: B0.locator(".bt-file").count() >= 2 and B0.locator(".bt-file >> text=Save").count() >= 1, 40))
    B0.goto(f"{BASE}/#/torrents/transfers")
    check("transfers lists the torrent", wait(lambda: "Demo Clip" in B0.inner_text("#view"), 15))
    B0.goto(f"{BASE}/#/torrents/open")
    B0.set_input_files("input[type=file]", {"name": "x.torrent", "mimeType": "application/x-bittorrent", "buffer": b"garbage"})
    check("a bad .torrent file gives a clear error", wait(lambda: B0.locator("#view .error-box, #view .form-error").count() >= 1, 10))
    B0.context.close()

    # back to the torrent (by its link alone: nothing but the hash is needed to resume)
    A.goto(f"{BASE}/#/torrents/watch/{IH}/0")
    check("opening the torrent link directly plays it", wait(lambda: vid(A, "v.currentTime") > 0.5 and app(A, "current.kind") == "torrent", 60), vid(A, "v.currentTime"))
    # watch together with a torrent
    B = viewer(browser, "Bob")
    A.click("#btnRoom"); A.fill(".room-card input[aria-label='Your name']", "Alice"); A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code") or False)
    check("Alice starts a room while a torrent is playing", code and len(code) == 6, code)
    B.goto(f"{BASE}/#/room/{code}")
    B.wait_for_selector(".invite-card button:has-text('Join the room')")
    check("invite shows the torrent without a thumbnail error", "Demo Clip" in B.inner_text(".invite-card"))
    B.fill(".invite-card input", "Bob"); B.click(".invite-card button:has-text('Join the room')")
    check("Bob lands on the torrent player and it plays", wait(lambda: "/torrents/watch/" in B.url and vid(B, "v.currentTime") > 0.5, 60), (B.url, vid(B, "v.currentTime")))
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
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
