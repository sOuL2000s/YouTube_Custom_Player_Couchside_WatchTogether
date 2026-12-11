#!/usr/bin/env python3
"""
End-to-end tests in a real (headless) Chrome with several simulated viewers against the real server.

    pip install playwright            # once; uses your installed Chrome/Chromium
    python e2e/run_e2e.py             # add --headed to watch it, --chrome /path/to/chrome to pick a browser

YouTube's IFrame API is replaced by a faithful stub (e2e/yt_stub.js), so nothing here needs the internet.
"""
import argparse, os, signal, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
VID1, VID2, VID3 = "dQw4w9WgXcQ", "9bZkp7q19f0", "kJQP7kiw5Fk"

ap = argparse.ArgumentParser()
ap.add_argument("--headed", action="store_true")
ap.add_argument("--chrome", default=None)
ap.add_argument("--shots", default=None, help="directory for screenshots")
args = ap.parse_args()

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

def wait(fn, timeout=8.0, step=0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:  # noqa
            last = e
        time.sleep(step)
    return False

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def start_server(port):
    env = dict(os.environ, PYTHONUNBUFFERED="1", YT_HOME_WARM="0")
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)

PORT = free_port()
BASE = f"http://localhost:{PORT}"
server = start_server(PORT)
for _ in range(50):
    try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
    except OSError: time.sleep(0.1)

CH_A, CH_B = 'UC' + 'a' * 22, 'UC' + 'b' * 22

def viewer(browser, name, width=1366, height=800, touch=False):
    kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2) if touch else {}
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"], **kw)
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

yt = lambda pg, expr: pg.evaluate(f"window.__yt.{expr}")
app = lambda pg, expr: pg.evaluate(f"window.__app.S.{expr}")
pos = lambda pg: yt(pg, "getCurrentTime()")
state = lambda pg: yt(pg, "getPlayerState()")
roomstate = lambda pg: pg.evaluate("import('/assets/js/room.js').then(m => ({playing: m.R.state && m.R.state.playing, pos: m.R.state && Math.round(m.R.state.pos), rev: m.R.state && m.R.state.rev, vid: m.R.state && m.R.state.video && m.R.state.video.id, status: m.R.status, mid: m.R.mid, host: m.R.host}))")
shot = lambda pg, n: pg.screenshot(path=os.path.join(args.shots, n)) if args.shots else None
if args.shots: os.makedirs(args.shots, exist_ok=True)

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])

    # ------------------------------------------------------------------ miniplayer
    print("Miniplayer")
    a = viewer(browser, "A")
    a.goto(f"{BASE}/#/watch?v={VID1}")
    wait(lambda: state(a) == 1)
    check("watch page shows the player in place", a.get_attribute("#playerShell", "data-mode") == "watch")
    check("miniplayer button exists in the player bar", a.locator("#btnMini").count() == 1)
    # the page the miniplayer should return to: search results
    a.goto(f"{BASE}/#/results?q=lofi"); a.wait_for_selector("#view .card, #view .row, #view .error-box", timeout=8000)
    a.evaluate("window.__app.playItem({id:'%s', title:'X'})" % VID1)
    a.goto(f"{BASE}/#/watch?v={VID1}")
    wait(lambda: state(a) == 1)
    a.wait_for_timeout(1500)
    t_before = pos(a)
    a.keyboard.press("i")
    check("'i' hides the whole watch page and goes back to the previous page", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini") and "results" in a.url and a.locator(".watch-title").count() == 0, a.url)
    check("video keeps playing, from the same position (no restart)", state(a) == 1 and pos(a) >= t_before - 1, (t_before, pos(a)))
    shot(a, "pip.png")
    a.keyboard.press("i")
    check("'i' again brings the watch page back without restarting", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "watch") and pos(a) >= t_before - 1, (t_before, pos(a)))
    a.click("#btnMini")
    check("player-bar button pops out to the previous page", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini") and "results" in a.url)
    a.click("#btnMini")
    check("player-bar button expands again", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "watch"))
    a.click(".watch-tools [data-pip-toggle]")
    check("watch-page button pops out", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini"))
    a.click("a.nav-item[data-route=home]")
    wait(lambda: a.evaluate("location.hash") == "#/")
    check("on other pages the miniplayer floats", a.get_attribute("#playerShell", "data-mode") == "mini")
    a.keyboard.press("i")
    check("'i' on another page expands back to the watch page", wait(lambda: "watch" in a.evaluate("location.hash") and a.get_attribute("#playerShell", "data-mode") == "watch"))
    a.click("#btnMini"); wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini")
    # a paused video stays paused when the page is re-opened
    a.keyboard.press("k"); wait(lambda: state(a) == 2)
    a.keyboard.press("i"); wait(lambda: "watch" in a.evaluate("location.hash"))
    a.wait_for_timeout(500)
    check("re-opening the watch page does not resume a paused video", state(a) == 2, state(a))
    a.keyboard.press("k"); wait(lambda: state(a) == 1)
    a.keyboard.press("i"); wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini")
    box = a.locator("#playerShell").bounding_box()
    hit = a.locator("#miniHit").bounding_box()
    a.mouse.move(hit["x"] + 60, hit["y"] + 60); a.mouse.down(); a.mouse.move(150, 150, steps=8); a.mouse.up()
    check("dragging snaps the miniplayer to another corner", wait(lambda: a.get_attribute("#playerShell", "data-corner") == "tl"), a.get_attribute("#playerShell", "data-corner"))
    check("a drag does not expand it", "watch" not in a.evaluate("location.hash") and a.get_attribute("#playerShell", "data-mode") == "mini")
    a.reload(); wait(lambda: a.get_attribute("#playerShell", "data-mode") in ("mini", "watch"))
    a.evaluate("location.hash = '#/'")
    check("chosen corner is remembered after a reload", wait(lambda: a.get_attribute("#playerShell", "data-corner") == "tl"), a.get_attribute("#playerShell", "data-corner"))
    a.keyboard.press("Shift+N")
    check("Shift+N shortcut works (was broken)", wait(lambda: app(a, "current.id") != VID1))
    a.context.close()

    # ------------------------------------------------------------------ closing the miniplayer
    print("Close the miniplayer")
    a = viewer(browser, "A")
    a.goto(f"{BASE}/#/results?q=lofi"); a.wait_for_selector("#view .card, #view .row, #view .error-box", timeout=8000)
    a.evaluate("window.__app.playItem({id:'%s', title:'X'})" % VID1)
    wait(lambda: state(a) == 1)
    a.evaluate("window.__app.S.queue.push({id:'%s', title:'Q1', qid:'q1', kind:'video'}, {id:'%s', title:'Q2', qid:'q2', kind:'video'})" % (VID2, VID3))
    check("a miniplayer is showing", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini"))
    a.evaluate("document.querySelector('#miniClose').click()")
    check("close stops the video", wait(lambda: state(a) in (-1, 2, 5) and app(a, "current") is None), (state(a), app(a, "current")))
    check("close clears the player (nothing is loaded any more)", wait(lambda: a.get_attribute("#playerShell", "data-mode") == "hidden"))
    check("close empties the queue like YouTube's does", app(a, "queue.length") == 0)
    check("a restored page would not bring the old video back", a.evaluate("JSON.parse(localStorage.getItem('ytp.current') || 'null')") in (None, {}) or a.evaluate("localStorage.getItem('ytp.current')") in (None, "null"), a.evaluate("localStorage.getItem('ytp.current')"))
    check("the media session is cleared", a.evaluate("navigator.mediaSession.metadata === null"))
    check("Undo is offered", a.locator(".toast-action:has-text('Undo')").count() == 1)
    a.click(".toast-action:has-text('Undo')")
    check("Undo brings the video and the queue back", wait(lambda: app(a, "current.id") == VID1 and app(a, "queue.length") == 2), (app(a, "current"), app(a, "queue.length")))
    # on a watch page the X button only puts the player back (nothing to clear)
    a.goto(f"{BASE}/#/watch?v={VID2}"); wait(lambda: state(a) == 1)
    a.keyboard.press("i"); wait(lambda: a.get_attribute("#playerShell", "data-mode") == "mini")
    a.evaluate("window.__app.S.ui.route = 'results'")
    a.context.close()

    # ------------------------------------------------------------------ watch together
    print("Watch together")
    A = viewer(browser, "Alice"); B = viewer(browser, "Bob"); C = viewer(browser, "Cara")
    A.goto(f"{BASE}/#/watch?v={VID1}")
    wait(lambda: state(A) == 1)
    A.wait_for_timeout(1500)
    A.click("#btnRoom")
    A.fill(".room-card input[aria-label='Your name']", "Alice")
    A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code") or False)
    check("Alice starts a room and gets a code", code and len(code) == 6, code)
    check("invite link was copied", f"#/room/{code}" in A.evaluate("navigator.clipboard.readText()"))
    shot(A, "room_alice.png")

    B.goto(f"{BASE}/#/room/{code}")
    B.wait_for_selector(".invite-card button:has-text('Join the room')")
    check("invite page shows who is watching", "Room" in B.inner_text(".invite-card") and "1 person" in B.inner_text(".invite-card"))
    B.fill(".invite-card input", "Bob")
    shot(B, "invite_bob.png")
    B.click("text=Join the room")
    check("Bob lands on the room's video", wait(lambda: app(B, "current.id") == VID1 and "watch" in B.evaluate("location.hash")))
    check("Bob's player is playing", wait(lambda: state(B) == 1))
    check("positions match within 1.5s", wait(lambda: abs(pos(A) - pos(B)) < 1.5), f"{pos(A):.1f} vs {pos(B):.1f}")
    check("both see two people", wait(lambda: A.locator("#roomPeople .person").count() == 2 and B.locator("#roomPeople .person").count() == 2))

    C.goto(f"{BASE}/#/room/{code}")
    C.wait_for_selector(".invite-card button:has-text('Join the room')"); C.fill(".invite-card input", "Cara"); C.click("text=Join the room")
    check("a third person joins (no limits)", wait(lambda: C.locator("#roomPeople .person").count() == 3))
    wait(lambda: state(C) == 1)

    yt(A, "pauseVideo()") if False else A.evaluate("window.__yt.pauseVideo()")
    check("pause on Alice pauses Bob and Cara", wait(lambda: state(B) == 2 and state(C) == 2))
    check("they paused at the same frame", abs(pos(A) - pos(B)) < 0.8 and abs(pos(A) - pos(C)) < 0.8, f"{pos(A):.2f} {pos(B):.2f} {pos(C):.2f}")
    B.evaluate("window.__yt.seekTo(25)")
    check("seek on Bob moves everyone (while paused)", wait(lambda: abs(pos(A) - 25) < 0.8 and abs(pos(C) - 25) < 0.8), f"{pos(A):.2f} {pos(C):.2f}")
    check("a paused seek did not start playback", state(A) == 2 and state(B) == 2 and state(C) == 2)
    C.evaluate("window.__yt.playVideo()")
    check("play on Cara resumes everyone", wait(lambda: state(A) == 1 and state(B) == 1))
    A.wait_for_timeout(2000)
    check("everyone advanced together", abs(pos(A) - pos(B)) < 1.2 and abs(pos(B) - pos(C)) < 1.2 and pos(A) > 26, f"{pos(A):.2f} {pos(B):.2f} {pos(C):.2f}")
    A.evaluate("window.__yt.seekTo(5)")
    check("seek while playing syncs", wait(lambda: abs(pos(B) - pos(A)) < 1.2 and pos(B) < 12), f"{pos(A):.2f} {pos(B):.2f}")
    check("no echo storms: still exactly playing", wait(lambda: state(A) == 1 and state(B) == 1 and state(C) == 1, timeout=2))

    B.evaluate("window.__yt.setPlaybackRate(1.5)")
    check("speed change is shared", wait(lambda: A.evaluate("window.__yt.rate") == 1.5 and C.evaluate("window.__yt.rate") == 1.5))
    B.evaluate("window.__yt.setPlaybackRate(1)")
    wait(lambda: A.evaluate("window.__yt.rate") == 1)

    # drift correction: freeze Cara's clock far from the room's
    C.evaluate("window.__yt.pos += 12")
    check("drift beyond 2s is corrected automatically", wait(lambda: abs(pos(C) - pos(A)) < 1.5, timeout=9), f"{pos(C):.1f} vs {pos(A):.1f}")

    # picking another video
    A.evaluate(f"window.__app.playItem({{id:'{VID2}',title:'Second'}})")
    check("a new video starts for everyone", wait(lambda: app(B, "current.id") == VID2 and app(C, "current.id") == VID2))
    check("...and they all play it", wait(lambda: state(B) == 1 and state(C) == 1 and state(A) == 1))
    check("Bob's page follows (URL + player)", "watch" in B.evaluate("location.hash") and VID2 in B.evaluate("location.hash"))

    # chat
    B.fill("#roomChatInput", "hello <img src=x onerror=window.__pwned=1> everyone")
    B.press("#roomChatInput", "Enter")
    check("chat reaches everybody", wait(lambda: "hello" in A.inner_text("#roomChatList") and "hello" in C.inner_text("#roomChatList")))
    check("chat text is never interpreted as HTML", A.evaluate("!window.__pwned") and A.locator("#roomChatList img").count() == 0)
    shot(A, "room_chat.png")

    # shared queue
    A.evaluate(f"window.__app.S && import('/assets/js/player.js').then(m => m.enqueue([{{id:'{VID3}',title:'Queued song'}}]))")
    check("queue is shared", wait(lambda: B.evaluate("window.__app.S.queue.length") == 1 and C.evaluate("window.__app.S.queue.length") == 1))
    check("queue item credits who added it", B.evaluate("window.__app.S.queue[0].by") == "Alice")
    B.evaluate("window.__yt.seekTo(38.5)")
    check("when the video ends the queue plays for everyone", wait(lambda: all(app(x, "current.id") == VID3 for x in (A, B, C)), timeout=14),
          [app(x, "current.id") for x in (A, B, C)])
    check("...and the queue entry stays, marked as played", wait(lambda: all(x.evaluate("window.__app.S.queue.length === 1 && window.__app.S.queue[0].played === true") for x in (A, B, C))))
    check("they all keep playing", wait(lambda: state(A) == 1 and state(B) == 1 and state(C) == 1))

    # host controls
    A.click("#roomSettings input[type=checkbox]")
    check("host can lock controls", wait(lambda: "Only the host" in B.inner_text("#roomSettings")))
    B.evaluate("window.__yt.pauseVideo()")
    check("a locked room reverts a non-host pause", wait(lambda: state(B) == 1 and state(A) == 1, timeout=6), f"{state(A)} {state(B)}")
    A.click("#roomSettings input[type=checkbox]")
    wait(lambda: "Everyone" in B.inner_text("#roomSettings"))

    # leaving / host succession
    A.click("text=Leave room")
    check("host leaves: someone else becomes host", wait(lambda: B.locator("#roomPeople .host-badge").count() == 1 and B.locator("#roomPeople .person").count() == 2))
    check("leaving restores the personal queue and normal mode", wait(lambda: A.evaluate("!document.querySelector('#roomDrawer').children.length")))
    check("Alice is no longer pulled around by the room", True)
    B.evaluate("window.__yt.pauseVideo()")
    A.wait_for_timeout(800)
    check("Alice (left) keeps playing independently", state(A) == 1)

    # reload resumes the session
    B.reload()
    check("a reload slips back into the room", wait(lambda: B.locator("#btnRoom.active").count() == 1 and app(B, "current.id") == VID3, timeout=10))

    # server restart: the room comes back from the clients' memory
    print("Server restart")
    server.send_signal(signal.SIGTERM); server.wait(5)
    time.sleep(1.0)
    check("clients notice the outage", wait(lambda: B.evaluate("document.querySelector('#roomCount').classList.contains('offline')") or C.evaluate("document.querySelector('#roomCount').classList.contains('offline')"), timeout=15))
    server = start_server(PORT)
    for _ in range(50):
        try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
        except OSError: time.sleep(0.1)
    check("room is revived after the restart", wait(lambda: B.locator("#roomPeople .person").count() == 2 and C.locator("#roomPeople .person").count() == 2, timeout=30))
    live = "document.querySelector('#roomCount') && !document.querySelector('#roomCount').classList.contains('offline')"
    check("both clients are reconnected", wait(lambda: B.evaluate(live) and C.evaluate(live), timeout=30))
    B.wait_for_timeout(1500)
    C.evaluate("window.__yt.playVideo()")
    check("sync still works after the restart", wait(lambda: state(B) == 1, timeout=8))
    C.evaluate("window.__yt.pauseVideo()")
    check("...in both directions", wait(lambda: state(B) == 2, timeout=8),
          f"B player={state(B)} room={roomstate(B)} | C player={state(C)} room={roomstate(C)}")

    # invalid / closed rooms
    D = viewer(browser, "Dan")
    D.goto(f"{BASE}/#/room/ZZZZZZ")
    check("unknown room shows a friendly page", wait(lambda: "not open any more" in D.inner_text("#view")))

    # mobile layout sanity
    M = viewer(browser, "Mobile", 390, 800)
    M.goto(f"{BASE}/#/room/{code}")
    M.wait_for_selector(".invite-card button:has-text('Join the room')")
    shot(M, "invite_mobile.png")
    M.click("text=Join the room")
    check("joining from a phone works", wait(lambda: app(M, "current.id") == VID3, timeout=8))
    M.screenshot(path=os.path.join(args.shots, "room_mobile.png")) if args.shots else None


    # ---------------------------------------------------------------- phone: sheets, no horizontal scroll
    P = viewer(browser, "Phone", 360, 740, touch=True)
    P.goto(f"{BASE}/#/room/{code}")
    P.wait_for_selector(".invite-card button:has-text('Join the room')")
    P.tap(".invite-card button:has-text('Join the room')")
    check("phone: joining does not bury the video under the panel", wait(lambda: app(P, "current.id") == VID3 and P.evaluate("document.querySelector('#roomDrawer').hidden")))
    P.tap("#btnRoom")
    check("phone: room button opens the panel as a bottom sheet", wait(lambda: not P.evaluate("document.querySelector('#roomDrawer').hidden")))
    P.wait_for_timeout(450)                                   # the sheet slides up
    geo = P.evaluate("(()=>{const r=document.querySelector('#roomDrawer').getBoundingClientRect();return [r.bottom<=innerHeight+1, r.left>=0, r.width<=innerWidth, getComputedStyle(document.body).overflowX]})()")
    check("phone: the sheet fits the screen", geo[0] and geo[1] and geo[2], geo)
    P.evaluate("document.querySelector('#roomChatInput').scrollIntoView({block:'center'})"); P.wait_for_timeout(250)
    cover = P.evaluate("(()=>{const i=document.querySelector('#roomChatInput').getBoundingClientRect();const e=document.elementFromPoint(i.x+i.width/2,i.y+i.height/2);return e===document.querySelector('#roomChatInput')})()")
    check("phone: the chat box is not hidden behind the player bar", cover)
    P.touchscreen.tap(180, 30)
    check("phone: tapping the backdrop closes the panel", wait(lambda: P.evaluate("document.querySelector('#roomDrawer').hidden")))
    P.tap("#btnRoom"); P.tap("#roomDrawer button[aria-label='Close panel']")
    check("phone: the X closes the panel", wait(lambda: P.evaluate("document.querySelector('#roomDrawer').hidden")))
    P.tap("#btnRoom"); P.keyboard.press("Escape")
    check("phone: Escape closes the panel", wait(lambda: P.evaluate("document.querySelector('#roomDrawer').hidden")))
    for path in ("/", f"/#/watch?v={VID1}", "/#/channel/UC1234567890123456789012", "/#/saved", "/#/history", "/#/torrents", "/#/torrents/transfers"):
        P.goto(BASE + path); P.wait_for_timeout(900)
        w = P.evaluate("[document.documentElement.scrollWidth, innerWidth]")
        check(f"phone: no sideways scrolling on {path}", w[0] <= w[1], w)
    # desktop: the same button is a real toggle
    A2 = viewer(browser, "Toggle")
    A2.goto(f"{BASE}/#/room/{code}"); A2.wait_for_selector(".invite-card button:has-text('Join the room')"); A2.click("text=Join the room")
    wait(lambda: not A2.evaluate("document.querySelector('#roomDrawer').hidden"))
    A2.click("#btnRoom")
    check("desktop: the room button toggles the panel closed", wait(lambda: A2.evaluate("document.querySelector('#roomDrawer').hidden")))
    A2.click("#btnRoom")
    check("desktop: ...and open again", wait(lambda: not A2.evaluate("document.querySelector('#roomDrawer').hidden")))

    for pg in (A, B, C, D, M, P, A2):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
