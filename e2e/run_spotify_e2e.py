#!/usr/bin/env python3
"""
Spotify mode end to end, in a real headless Chrome against the real server.
Spotify's embedded player and Web API are replaced by stand-ins (e2e/spotify_stub.js, backend/tests/dev_mock_server.py).

    python e2e/run_spotify_e2e.py [--chrome /path/to/chrome] [--headed]
"""
import argparse, os, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
YT_STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
SP_STUB = open(os.path.join(HERE, "spotify_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--headed", action="store_true")
ap.add_argument("--chrome", default=None)
ap.add_argument("--shots", default=None)
args = ap.parse_args()

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

def wait(fn, timeout=8.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception:
            pass
        time.sleep(step)
    return False

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def start_server(port, **extra):
    env = dict(os.environ, PYTHONUNBUFFERED="1", YT_HOME_WARM="0", **extra)
    pr = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(port)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)
    for _ in range(80):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError: time.sleep(0.1)
    return pr

T = lambda n: "%022d" % n                                  # a valid 22-character Spotify id
TRACK = lambda n: f"sp_track_{T(n)}"

def viewer(browser, base, name, duration=None):
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, permissions=["clipboard-read", "clipboard-write"])
    pre = f"window.__SP_DURATION={duration};" if duration else ""
    def route(r):
        u = r.request.url
        if u.startswith(base): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=YT_STUB, content_type="text/javascript")
        if "open.spotify.com/embed/iframe-api" in u: return r.fulfill(body=pre + SP_STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

app = lambda pg, expr: pg.evaluate(f"window.__app.S.{expr}")
sp = lambda pg, expr: pg.evaluate(f"window.__sp.{expr}")
state = lambda pg: app(pg, "ui.state")
shot = lambda pg, n: pg.screenshot(path=os.path.join(args.shots, n)) if args.shots else None
if args.shots: os.makedirs(args.shots, exist_ok=True)
live = lambda pg: pg.evaluate("window.__sp.controllers.filter(c => !c.destroyed).length")
last = lambda pg, prop: pg.evaluate(f"(() => {{ const l = window.__sp.controllers.filter(c => !c.destroyed); return l.length ? l[l.length-1].{prop} : null; }})()")

PORT, PORT2 = free_port(), free_port()
BASE, BASE2 = f"http://localhost:{PORT}", f"http://localhost:{PORT2}"
server = start_server(PORT)
server2 = start_server(PORT2, SPOTIFY_MOCK="off")
try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])

    # ------------------------------------------------------------------ home + navigation
    print("Spotify home")
    a = viewer(browser, BASE, "A")
    a.goto(f"{BASE}/#/spotify")
    a.wait_for_selector("#view .sp-hero")
    check("the Spotify tab is active", a.evaluate("document.body.dataset.mode") == "spotify" and "active" in a.get_attribute("#modeSp", "class"))
    check("the sidebar shows Spotify entries only", a.locator(".nav-item.only-spotify:visible").count() == 3 and a.locator(".nav-item.only-yt:visible").count() == 0)
    check("search placeholder is Spotify specific", "Spotify" in a.get_attribute("#searchInput", "placeholder"))
    check("new releases appear (server has credentials)", wait(lambda: "New releases" in a.inner_text("#view") and a.locator("#view .card").count() >= 1))
    check("no setup notice when credentials exist", a.locator(".sp-notice:visible").count() == 0)
    shot(a, "sp_home.png")

    # ------------------------------------------------------------------ playing a pasted link
    print("Playing")
    a.goto(f"{BASE}/#/")
    a.wait_for_selector("#view")
    a.fill("#searchInput", f"https://open.spotify.com/intl-de/track/{T(1)}?si=abc")
    a.press("#searchInput", "Enter")
    check("pasting a Spotify link opens the player page", wait(lambda: f"/spotify/play/{TRACK(1)}" in a.evaluate("location.hash")), a.evaluate("location.hash"))
    check("a Spotify player is created for the right uri", wait(lambda: last(a, "uri") == f"spotify:track:{T(1)}"), last(a, "uri"))
    check("the Spotify engine is the active one", a.get_attribute("#playerShell", "data-engine") == "spotify")
    check("the app sees it playing", wait(lambda: state(a) == 1), state(a))
    check("title + artist are filled in from Spotify", wait(lambda: app(a, "current.title") == "Song 1" and app(a, "current.channel") == "Band"), app(a, "current.title"))
    check("player page shows the title", "Song 1" in a.inner_text(".watch-title"))
    check("the clock moves", wait(lambda: app(a, "ui.time") > 0.4))
    a.keyboard.press("k")
    check("k pauses it", wait(lambda: state(a) == 2 and last(a, "paused") is True), state(a))
    a.keyboard.press("k")
    check("k resumes it", wait(lambda: state(a) == 1 and last(a, "paused") is False))
    a.keyboard.press("l")
    check("l seeks forward", wait(lambda: any(x.startswith("seek") for x in sp(a, "log"))), sp(a, "log"))
    check("history remembers the song", a.evaluate("window.__app.S.history.some(h => h.id === '%s' && h.kind === 'spotify')" % TRACK(1)))
    a.reload()
    a.wait_for_selector("#view")
    check("after a reload the page starts it again", wait(lambda: state(a) == 1 and app(a, "current.id") == TRACK(1)), state(a))

    # ------------------------------------------------------------------ closing the mini player
    print("Close player")
    a.evaluate("location.hash = '#/spotify'")
    check("the miniplayer shows while browsing", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini"))
    a.evaluate("window.__app.S.queue.push({id:'%s', kind:'spotify', title:'Q', spotify:{type:'track',id:'%s'}})" % (TRACK(2), T(2)))
    a.evaluate("document.querySelector('#miniClose').click()")
    check("close stops and clears the Spotify player", wait(lambda: app(a, "current") is None and live(a) == 0 and a.get_attribute("#playerShell", "data-mode") == "hidden"), (app(a, "current"), live(a)))
    check("close clears the queue as well", app(a, "queue.length") == 0)
    check("the Undo toast is offered", a.locator(".toast-action:has-text('Undo')").count() == 1)
    a.click(".toast-action:has-text('Undo')")
    check("Undo brings the song back", wait(lambda: app(a, "current.id") == TRACK(1)), app(a, "current"))

    # ------------------------------------------------------------------ search
    print("Search")
    a.evaluate("location.hash = '#/spotify/search/band'")
    check("search shows songs and albums", wait(lambda: a.locator("#view .row").count() >= 2 and "Albums" in a.inner_text("#view")), a.inner_text("#view")[:200])
    a.locator("#view .row .row-title").first.click()
    check("clicking a song plays it", wait(lambda: app(a, "current.id") == TRACK(1) or app(a, "current.id") == TRACK(2)) and wait(lambda: state(a) == 1))
    shot(a, "sp_search.png")

    # ------------------------------------------------------------------ album: list, click, auto advance
    print("Album")
    a.evaluate("window.__app.S.queue.splice(0)")            # (Undo above restored a queued song, and the queue goes first)
    a.evaluate("location.hash = '#/spotify/c/album/%s'" % T(100))
    check("an album lists its songs", wait(lambda: a.locator("#view .row").count() == 3), a.locator("#view .row").count())
    check("the header names the album", "The Record" in a.inner_text(".sp-head h1"))
    a.locator("#view .row").nth(1).click()
    check("clicking the 2nd song starts it inside the album", wait(lambda: app(a, "current.id") == TRACK(12)) and app(a, "ctx.items.length") == 3, app(a, "current.id"))
    check("...and plays", wait(lambda: state(a) == 1 and last(a, "uri") == f"spotify:track:{T(12)}"), last(a, "uri"))
    a.evaluate("window.__sp.finishSoon()")
    check("when it ends the next song of the album starts", wait(lambda: app(a, "current.id") == TRACK(13), timeout=10), app(a, "current.id"))
    check("...and plays", wait(lambda: state(a) == 1), state(a))
    check("the side list highlights the current song", wait(lambda: a.locator(".watch-side .row.active").count() == 1))
    shot(a, "sp_album.png")
    a.keyboard.press("Shift+P")
    check("previous goes back", wait(lambda: app(a, "current.id") == TRACK(12)), app(a, "current.id"))

    # ------------------------------------------------------------------ preview hint + YouTube twin
    print("Preview")
    pv = viewer(browser, BASE, "P", duration=30000)
    pv.goto(f"{BASE}/#/spotify/play/{TRACK(3)}")
    check("a 30 second clip triggers the hint", wait(lambda: pv.locator(".toast:has-text('30-second preview')").count() == 1, timeout=10))
    pv.click(".toast-action:has-text('Play full song')")
    check("'Play full song' finds the YouTube twin or says it could not", wait(lambda: (app(pv, "current.kind") == "video") or pv.locator(".toast:has-text('Couldn')").count() == 1, timeout=20), app(pv, "current.kind"))
    check("it keeps playing something", wait(lambda: app(pv, "ui.state") == 1, timeout=10))
    pv.context.close()

    # ------------------------------------------------------------------ autoplay blocked
    print("Autoplay blocked")
    bl = viewer(browser, BASE, "B")
    bl.add_init_script("window.__SP_BLOCK = true;")
    bl.goto(f"{BASE}/#/spotify")
    bl.wait_for_selector("#view")
    bl.evaluate("window.__app.playItem({kind:'spotify', id:'%s', title:'T', spotify:{type:'track', id:'%s'}})" % (TRACK(4), T(4)))
    wait(lambda: live(bl) == 1)
    bl.evaluate("window.__sp.controllers[0].blockAutoplay = true; window.__sp.controllers[0].play()")
    check("a blocked autoplay shows a Play button", wait(lambda: bl.locator("#playerOverlay:visible button:has-text('Play')").count() == 1), bl.inner_text("#playerOverlay"))
    bl.context.close()

    # ------------------------------------------------------------------ Watch together
    print("Watch together")
    A = viewer(browser, BASE, "Alice"); B = viewer(browser, BASE, "Bob")
    A.goto(f"{BASE}/#/spotify/play/{TRACK(5)}")
    wait(lambda: state(A) == 1)
    A.click("#btnRoom")
    A.fill(".room-card input[aria-label='Your name']", "Alice")
    A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code") or False)
    check("a room starts while a Spotify song plays", code and len(code) == 6, code)
    B.goto(f"{BASE}/#/room/{code}")
    B.wait_for_selector(".invite-card button:has-text('Join the room')")
    check("the invitation shows the song", B.locator(".invite-card").count() == 1)
    B.fill(".invite-card input", "Bob"); B.click("text=Join the room")
    check("Bob lands on the Spotify song", wait(lambda: app(B, "current.id") == TRACK(5) and "/spotify/play/" in B.evaluate("location.hash")), B.evaluate("location.hash"))
    check("Bob's Spotify player plays it", wait(lambda: state(B) == 1 and last(B, "uri") == f"spotify:track:{T(5)}"), last(B, "uri"))
    A.keyboard.press("k")
    check("pausing on Alice pauses Bob", wait(lambda: state(B) == 2 and last(B, "paused") is True), state(B))
    A.keyboard.press("k")
    check("resuming on Alice resumes Bob", wait(lambda: state(B) == 1))
    A.evaluate("window.__app.playItem({kind:'spotify', id:'%s', title:'Next', spotify:{type:'track', id:'%s'}})" % (TRACK(6), T(6)))
    check("a new song starts for both", wait(lambda: app(B, "current.id") == TRACK(6) and last(B, "uri") == f"spotify:track:{T(6)}"), app(B, "current.id"))
    # the other viewer closes the player: only for them
    B.evaluate("location.hash = '#/spotify'")
    B.evaluate("document.querySelector('#miniClose').click()")
    check("closing in a room stops it for that person only", wait(lambda: live(B) == 0) and wait(lambda: state(A) == 1 and app(A, "current.id") == TRACK(6)))
    check("...and offers to rejoin", B.locator(".toast-action:has-text('Rejoin')").count() == 1)
    B.click(".toast-action:has-text('Rejoin')")
    check("Rejoin plays it again, in sync", wait(lambda: app(B, "current.id") == TRACK(6) and live(B) == 1 and state(B) == 1), app(B, "current.id"))
    A.context.close(); B.context.close()

    # ------------------------------------------------------------------ no credentials on the server
    print("Without Spotify credentials")
    u = viewer(browser, BASE2, "U")
    u.goto(f"{BASE2}/#/spotify")
    check("home explains how to switch search on", wait(lambda: u.locator(".sp-notice:visible").count() == 1 and "SPOTIFY_CLIENT_ID" in u.inner_text("#view")))
    u.evaluate("location.hash = '#/spotify/search/band'")
    check("search says it is not set up (no crash)", wait(lambda: "not set up" in u.inner_text("#view")), u.inner_text("#view")[:200])
    u.evaluate("location.hash = '#/spotify/c/album/%s'" % T(100))
    check("an album link still opens (via oEmbed)", wait(lambda: "Pasted thing" in u.inner_text(".sp-head")), u.inner_text("#view")[:200])
    u.click(".sp-head .btn-primary")
    check("...and Play hands the whole album to Spotify's player", wait(lambda: last(u, "uri") == f"spotify:album:{T(100)}" and state(u) == 1), last(u, "uri"))
    u.evaluate("location.hash = '#/spotify/play/%s'" % TRACK(7))
    check("a pasted song plays without credentials", wait(lambda: last(u, "uri") == f"spotify:track:{T(7)}"))
    u.context.close()

    for pg in (a,):
        check(f"no JavaScript errors ({pg.vname})", not pg.errors, pg.errors[:3])
    browser.close()
finally:
    for s in (server, server2):
        s.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
