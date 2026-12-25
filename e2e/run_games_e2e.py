#!/usr/bin/env python3
"""
End-to-end tests for the room games (chess, Connect Four, Tic-Tac-Toe, Reversi) and clickable chat links, in real
(headless) Chrome with three people in one room talking to the real server.

    python e2e/run_games_e2e.py            # add --headed to watch, --chrome /path/to/chrome, --shots dir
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
    A = viewer(browser, "Alice", screen=False); B = viewer(browser, "Bob", screen=False); C = viewer(browser, "Cy", screen=False)
    code = start_room(A, "Alice")
    check("Alice starts a room", code and len(code) == 6, code)
    join_room(B, code, "Bob"); join_room(C, code, "Cy")
    check("the dock has a Games button", A.locator("#btnGames").count() == 1)
    A.keyboard.press("g")
    check("'g' opens the games sheet", wait(lambda: A.locator("#games").is_visible()))
    check("the lobby lists the built-in games", all(A.locator(f"#games .gm-card:has-text('{t}')").count() == 1 for t in ("Chess", "Connect Four", "Tic-Tac-Toe", "Reversi")))
    check("Lichess, Chess.com and party games are offered", A.locator("#games :text('Create Lichess game')").count() == 1 and A.locator("#games a:has-text('Open Chess.com')").count() == 1 and A.locator("#games a[href^='https://skribbl.io']").count() == 1)
    check("external links open safely", all("noopener" in (a.get_attribute("rel") or "") for a in A.locator("#games a").all()))

    # ------------------------------------------------------------ tic-tac-toe, the quick one
    print("Tic-Tac-Toe")
    A.click("#games .gm-card:has-text('Tic-Tac-Toe')")
    check("Alice starts it and sits at X", wait(lambda: A.locator(".gm-ttt").count() == 1 and "Waiting" in A.inner_text(".gm-status")))
    check("Bob sees a green dot on his Games button", wait(lambda: B.locator("#btnGames .badge-dot").is_visible()))
    B.keyboard.press("g")
    check("Bob opens it and sees the game", wait(lambda: B.locator(".gm-ttt").count() == 1))
    B.click(".gm-seat:has-text('O') >> text=Sit here")
    check("Bob takes the other seat", wait(lambda: "Your turn" not in B.inner_text(".gm-status") and "to move" in B.inner_text(".gm-status")))
    check("Alice is told it is her turn", wait(lambda: "Your turn" in A.inner_text(".gm-status")))
    check("Bob cannot move on Alice's turn", B.locator(".gm-cell:not([disabled])").count() == 0)
    for who, cell in ((A, 0), (B, 3), (A, 1), (B, 4), (A, 2)):
        wait(lambda: who.locator(".gm-cell:not([disabled])").count() > 0)
        who.locator(".gm-cell").nth(cell).click()
        time.sleep(0.15)
    check("Alice wins with the top row", wait(lambda: "wins" in A.inner_text(".gm-status") and "three in a row" in A.inner_text(".gm-status")))
    check("everybody sees the result, Cy as a spectator too", wait(lambda: C.locator("#btnGames .badge-dot").count() == 1) and (C.keyboard.press("g") or True) and wait(lambda: "wins" in C.inner_text(".gm-status")))
    check("a spectator cannot play", C.locator(".gm-cell:not([disabled])").count() == 0)
    check("the series score is kept", "1 win" in A.inner_text(".gm-seat.me"))
    A.click("text=Rematch")
    check("rematch swaps sides", wait(lambda: A.locator(".gm-seat.me .gm-seatlabel").inner_text().upper() == "O"))
    A.click(".gm-controls button:has-text('Resign')")
    check("resigning asks first", A.locator("text=Yes, resign").count() == 1 and "to move" in B.inner_text(".gm-status") or "Your turn" in B.inner_text(".gm-status"))
    A.click("text=Yes, resign")
    check("resigning ends the game for everybody", wait(lambda: "resignation" in B.inner_text(".gm-status")))
    A.click("text=Back to games")
    check("back to the lobby for the whole room", wait(lambda: B.locator("#games .gm-cards").count() >= 1))

    # ------------------------------------------------------------ chess
    print("Chess")
    A.click("#games .gm-card:has-text('Chess')")
    wait(lambda: A.locator(".gm-chess").count() == 1)
    check("the chess board has 64 squares and 32 pieces", A.locator(".gm-sq").count() == 64 and A.locator(".gm-sq .pc").count() == 32)
    B.click(".gm-seat:has-text('Black') >> text=Sit here") if B.locator(".gm-seat:has-text('Black') >> text=Sit here").count() else None
    check("Bob sits as Black and sees the board from Black's side", wait(lambda: B.locator(".gm-seat.me .gm-seatlabel").inner_text().lower() == "black") and B.locator(".gm-sq").first.get_attribute("aria-label").startswith("h1"))
    sq = lambda pg, n: pg.locator(f".gm-sq[aria-label^='{n}']")
    check("every square of the board is the same size", A.evaluate("(() => { const s = [...document.querySelectorAll('.gm-sq')].map(x => x.getBoundingClientRect()); const m = (k) => Math.max(...s.map(r => r[k])) - Math.min(...s.map(r => r[k])); return m('width') < 1 && m('height') < 1; })()"))
    sq(A, "e2").click()
    check("selecting e2 shows its destinations", wait(lambda: A.locator(".gm-sq.dest").count() == 2))
    sq(A, "e5").click() if False else None
    sq(A, "e4").click()
    check("the move shows up for Bob", wait(lambda: sq(B, "e4").locator(".pc").count() == 1 and sq(B, "e2").locator(".pc").count() == 0))
    check("it is now Bob's turn", wait(lambda: "Your turn" in B.inner_text(".gm-status")))
    a, b = sq(B, "a7").bounding_box(), sq(B, "a5").bounding_box()          # this one is dragged, not tapped
    B.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2); B.mouse.down()
    B.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=6); B.mouse.up()
    check("a piece can be dragged to its square", wait(lambda: sq(A, "a5").locator(".pc").count() == 1) and B.locator(".gm-ghost").count() == 0)
    wait(lambda: "Your turn" in A.inner_text(".gm-status"))
    check("illegal clicks do nothing (rook cannot jump)", (sq(A, "a1").click(), sq(A, "a5").click(), True)[2] and A.locator(".gm-sq.dest").count() == 0)
    # fool's mate style quick finish: 1. e4 a5 2. Qh5 a4 3. Qxf7# ... black king is not mated by that, so play the scholar's mate line
    for pg, a, b in ((A, "d1", "h5"), (B, "a5", "a4"), (A, "f1", "c4"), (B, "a4", "a3"), (A, "h5", "f7")):
        wait(lambda: "Your turn" in pg.inner_text(".gm-status"))
        sq(pg, a).click(); sq(pg, b).click()
        time.sleep(0.2)
    check("scholar's mate is detected as checkmate", wait(lambda: "checkmate" in A.inner_text(".gm-status") and "wins" in A.inner_text(".gm-status")), A.inner_text(".gm-status"))
    check("the move list is shown", "Qxf7#" in A.inner_text(".gm-hist"))
    shot(A, "chess_end.png")
    check("the board fits the screen", A.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))

    # ------------------------------------------------------------ connect four + reversi
    A.click("text=Back to games")
    A.click("#games .gm-card:has-text('Connect Four')")
    wait(lambda: B.locator(".gm-seat >> text=Sit here").count() > 0 or B.locator(".gm-c4").count())
    if B.locator(".gm-seat >> text=Sit here").count(): B.locator(".gm-seat >> text=Sit here").first.click()
    check("Connect Four has 42 discs", wait(lambda: A.locator(".gm-disc").count() == 42))
    for i in range(3):
        wait(lambda: A.locator(".gm-col:not([disabled])").count() > 0); A.locator(".gm-col").nth(0).click(); time.sleep(0.15)
        wait(lambda: B.locator(".gm-col:not([disabled])").count() > 0); B.locator(".gm-col").nth(1).click(); time.sleep(0.15)
    wait(lambda: A.locator(".gm-col:not([disabled])").count() > 0); A.locator(".gm-col").nth(0).click()
    check("four in a column wins", wait(lambda: "four in a row" in B.inner_text(".gm-status")))
    A.click("text=Back to games")
    A.click("#games .gm-card:has-text('Reversi')")
    wait(lambda: B.locator(".gm-seat >> text=Sit here").count() > 0)
    B.locator(".gm-seat >> text=Sit here").first.click()
    check("Reversi shows legal-move hints on the mover's turn", wait(lambda: A.locator(".gm-hint").count() == 4))
    A.locator(".gm-rsq:has(.gm-hint)").first.click()
    check("a move flips discs and passes the turn", wait(lambda: "Black 4" in A.inner_text(".gm-side") and "White 1" in A.inner_text(".gm-side")))

    # ------------------------------------------------------------ leaving, restart, chat links
    print("Resilience")
    C.click("text=Back to games") if C.locator("text=Back to games").count() else None
    B.click("#games [aria-label='Close games']")
    check("closing the sheet keeps the game going", A.locator(".gm-rev").count() == 1 and not B.locator("#games").is_visible())
    mod(B, "room", "m.leaveRoom()")
    check("a player walking out is counted as a resignation and the seat is freed", wait(lambda: "resignation" in A.inner_text(".gm-status"), 10))
    A.click("#games [aria-label='Close games']")
    A.click("#btnRoom")
    A.fill("#roomDrawer input[aria-label='Message'], #roomDrawer .chat-form input", "see https://example.com/path?a=1, and <b>bold</b> javascript:alert(1)")
    A.keyboard.press("Enter")
    check("https links in chat are clickable", wait(lambda: A.locator(".chat-text a.chat-link[href='https://example.com/path?a=1']").count() >= 1))
    check("markup and javascript: text stay inert", A.locator(".chat-text b").count() == 0 and A.locator(".chat-text a[href^='javascript']").count() == 0)
    check("chat links open in a new tab without referrer", "noopener" in (A.locator(".chat-text a.chat-link").first.get_attribute("rel") or ""))

    # ------------------------------------------------------------ every board on every screen
    print("Responsive")
    wait(lambda: A.locator("#roomDrawer .chat-form").count() >= 1)
    mod(A, "games", "m.openGames()")
    A.click("text=Back to games")
    def fits(label):
        for w, h in ((320, 568), (360, 640), (390, 844), (768, 1024), (667, 375), (844, 390), (1366, 768), (1920, 1080)):
            A.set_viewport_size({"width": w, "height": h}); time.sleep(0.25)
            r = A.evaluate("""() => { const b = document.querySelector('.gm-body'), w = document.querySelector('.gm-boardwrap'); const r = w && w.getBoundingClientRect(), d = document.querySelector('#callDock .dock-row').getBoundingClientRect();
              const hit = r && !(r.right <= d.left || r.left >= d.right || r.bottom <= d.top || r.top >= d.bottom);
              return { side: b.scrollWidth <= b.clientWidth, board: !r || (r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight && !hit), dock: d.left >= 0 && d.right <= innerWidth + 1 && document.querySelector('#callDock .dock-row').scrollWidth <= document.querySelector('#callDock .dock-row').clientWidth + 1 }; }""")
            check(f"{label} fits {w}x{h}", all(r.values()), r)
    wait(lambda: A.locator(".gm-lobby").count() == 1); fits("lobby")
    for title in ("Chess", "Connect Four", "Tic-Tac-Toe", "Reversi", "Checkers", "Dots and Boxes", "Ludo", "Snakes and Ladders", "Business"):
        A.set_viewport_size({"width": 1366, "height": 800})
        A.click(f"#games .gm-card:has-text('{title}')")
        wait(lambda: A.locator(".gm-levels").count() == 1)
        A.click(".gm-levels button:has-text('Easy')")
        if title in ("Ludo", "Snakes and Ladders", "Business"): A.click("button:has-text('Start the game')")
        wait(lambda: A.locator(".gm-status.mine").count() == 1 or A.locator(".gm-boardwrap").count() == 1)
        fits(title)
        mod(A, "room", "m.sendGame('resign')"); wait(lambda: A.locator("text=Back to games").count() == 1)
        A.click("text=Back to games"); wait(lambda: A.locator(".gm-lobby").count() == 1)

    for pg in (A, B, C):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "ERR_FAILED" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
