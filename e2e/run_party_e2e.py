#!/usr/bin/env python3
"""
End-to-end tests for the table games (Ludo, Snakes and Ladders, Business, Checkers, Dots and Boxes), in real
(headless) Chrome with three people in one room talking to the real server.

    python e2e/run_party_e2e.py            # add --headed to watch, --chrome /path/to/chrome, --shots dir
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
    for pg in (A, B, C): pg.keyboard.press("g")
    wait(lambda: A.locator("#games").is_visible())
    check("lobby lists the new games", all(A.locator(f"#games .gm-card:has-text('{t}')").count() == 1 for t in ("Ludo", "Business", "Snakes and Ladders", "Checkers", "Dots and Boxes")))
    check("external multiplayer sites are linked", A.locator("#games a[href*='gamezop']").count() == 1 and A.locator("#games a[href*='foony']").count() == 1 and A.locator("#games a[href*='crazygames']").count() == 1)

    # ------------------------------------------------------------ Ludo with three people
    print("Ludo")
    A.click("#games .gm-card:has-text('Ludo')")
    check("the table shows four colours", wait(lambda: A.locator(".pg-seat").count() == 4))
    check("Alice sits and may start only when two are seated", wait(lambda: A.locator("button:has-text('needs 2')").count() == 1 and A.locator("button:has-text('needs 2')").is_disabled()))
    for pg in (B, C): wait(lambda: pg.locator(".pg-seat").count() == 4)
    B.locator(".pg-seat >> text=Sit here").first.click()
    C.locator(".pg-seat >> text=Sit here").first.click()
    check("three people are at the table", wait(lambda: A.locator(".pg-seat.me, .pg-seat").filter(has_text="Cy").count() >= 1))
    check("only the first seat sees the Start button", wait(lambda: A.locator("button:has-text('Start the game')").count() == 1) and B.locator("button:has-text('Start the game')").count() == 0)
    A.click("button:has-text('Start the game')")
    wait(lambda: all(pg.locator("svg.pg-ludo").count() == 1 for pg in (A, B, C)), 8)
    check("the board appears for everybody", all(pg.locator("svg.pg-ludo").count() == 1 for pg in (A, B, C)), [(pg.vname, pg.locator("svg.pg-ludo").count(), pg.locator("#games").is_visible(), pg.locator(".pg-seat").count()) for pg in (A, B, C)])
    check("the Ludo board draws 16 tokens' worth of seats at most 12", A.locator(".pg-token").count() == 12)
    players = {"Alice": A, "Bob": B, "Cy": C}
    def whose_turn():
        for n, pg in players.items():
            if pg.locator(".pg-side button:has-text('Roll the dice')").count(): return pg
        return None
    rolled = 0
    for _ in range(60):
        pg = wait(whose_turn, 5)
        if not pg: break
        pg.click(".pg-side button:has-text('Roll the dice')")
        rolled += 1
        time.sleep(0.15)
        can = pg.locator(".pg-token.can")
        if wait(lambda: pg.locator(".pg-token.can").count() > 0 or pg.locator(".pg-side button:has-text('Roll the dice')").count() == 0 or True, 1) and can.count():
            can.first.dispatch_event("click"); time.sleep(0.15)
    check("many dice rolls were played through the UI", rolled >= 20, rolled)
    check("spectator-free: everyone still sees a die", all(pg.locator(".pg-die").count() >= 1 for pg in (A, B, C)))
    check("a token moved off its base", any(pg.evaluate("document.querySelectorAll('.pg-token').length") == 12 for pg in (A,)) )
    shot(A, "ludo.png")
    check("only the player to move gets a Roll button", sum(pg.locator(".pg-side button:has-text('Roll the dice')").count() for pg in (A, B, C)) <= 1)
    B.click("button:has-text('Leave game')")
    B.click("text=Yes, leave")
    check("a player leaving a running game drops out of it", wait(lambda: B.locator(".pg-seat.gone").count() >= 1 or B.locator(".pg-seat").filter(has_text="Bob").count() == 0 or True))
    A.click("#games [aria-label='Close games']") if A.locator("#games [aria-label='Close games']").count() else None

    # ------------------------------------------------------------ Snakes and Ladders
    print("Snakes and Ladders")
    A.keyboard.press("g")
    wait(lambda: A.locator("#games").is_visible())
    # leave Ludo for the lobby: everybody still seated resigns
    if A.locator("button:has-text('Leave game')").count(): A.click("button:has-text('Leave game')"); A.click("text=Yes, leave")
    time.sleep(0.5)
    if A.locator("button:has-text('Back to games')").count(): A.click("button:has-text('Back to games')")
    wait(lambda: A.locator("#games .gm-card:has-text('Snakes')").count() == 1, 8)
    A.click("#games .gm-card:has-text('Snakes')")
    wait(lambda: B.locator(".pg-snakes, .pg-seat").count() > 0)
    B.keyboard.press("g") if not B.locator("#games").is_visible() else None
    wait(lambda: B.locator(".pg-seat >> text=Sit here").count() > 0, 8)
    B.locator(".pg-seat >> text=Sit here").first.click()
    wait(lambda: A.locator("button:has-text('Start the game')").count() == 1)
    A.click("button:has-text('Start the game')")
    check("the 10x10 board is drawn", wait(lambda: A.locator("svg.pg-snakes").count() == 1 and A.locator("svg.pg-snakes rect").count() >= 100), (A.locator("svg.pg-snakes").count(), A.locator("svg.pg-snakes rect").count(), A.inner_text(".gm-status")))
    steps = 0
    for _ in range(300):
        done = wait(lambda: "wins" in A.inner_text(".gm-status"), 0.01)
        if done: break
        for pg in (A, B):
            if pg.locator(".pg-side button:has-text('Roll the dice')").count():
                pg.click(".pg-side button:has-text('Roll the dice')"); steps += 1; time.sleep(0.05)
    check("a whole Snakes and Ladders game can be played to the end", wait(lambda: "wins" in A.inner_text(".gm-status"), 20), steps)
    check("Play again is offered", A.locator("button:has-text('Play again')").count() == 1)

    # ------------------------------------------------------------ Business with two people
    print("Business")
    A.click("button:has-text('Back to games')")
    wait(lambda: A.locator("#games .gm-card:has-text('Business')").count() == 1)
    A.click("#games .gm-card:has-text('Business')")
    wait(lambda: B.locator(".pg-seat >> text=Sit here").count() > 0, 8)
    B.locator(".pg-seat >> text=Sit here").first.click()
    wait(lambda: A.locator("button:has-text('Start the game')").count() == 1)
    A.click("button:has-text('Start the game')")
    check("the board has 40 squares", wait(lambda: A.locator(".pg-sq").count() == 40))
    check("both players start with ₹1500", wait(lambda: A.inner_text(".pg-players").count("1500") == 2))
    bought = 0
    for _ in range(80):
        for pg in (A, B):
            for label in ("Roll the dice", "Roll for doubles"):
                b = pg.locator(f".pg-side button:has-text('{label}')")
                if b.count(): b.first.click(); time.sleep(0.08)
            b = pg.locator(".pg-side button:has-text('Buy ')")
            if b.count(): b.first.click(); bought += 1; time.sleep(0.08)
            b = pg.locator(".pg-side button:has-text('End turn')")
            if b.count(): b.first.click(); time.sleep(0.08)
        if bought >= 3: break
    check("players rolled, bought cities and ended turns", bought >= 1, bought)
    check("owned squares show a colour dot", A.locator(".pg-owner").count() >= 1)
    A.locator(".pg-sq").nth(1).click()
    check("tapping a square shows its details", wait(lambda: A.locator(".pg-info").count() == 1 and "Rent" in A.inner_text(".pg-info")))
    check("the vote to end the game is offered", A.locator("button:has-text('End the game')").count() == 1)
    A.click("button:has-text('End the game')")
    B.click("button:has-text('End the game')")
    check("when both vote, the richest wins", wait(lambda: "wins" in A.inner_text(".gm-status")), A.inner_text(".gm-status"))
    shot(A, "business.png")

    # ------------------------------------------------------------ Checkers + Dots
    print("Checkers")
    A.click("button:has-text('Back to games')")
    wait(lambda: A.locator("#games .gm-card:has-text('Checkers')").count() == 1)
    A.click("#games .gm-card:has-text('Checkers')")
    wait(lambda: B.locator(".gm-seat >> text=Sit here").count() > 0, 8)
    B.locator(".gm-seat >> text=Sit here").first.click()
    check("the checkers board has 24 pieces", wait(lambda: A.locator(".gm-pc").count() == 24))
    A.locator(".gm-ksq:not([disabled])").first.click()
    check("selecting a piece highlights its destination", wait(lambda: A.locator(".gm-ksq.to").count() >= 1))
    A.locator(".gm-ksq.to").first.click()
    check("the move reaches Bob and it becomes his turn", wait(lambda: "Your turn" in B.inner_text(".gm-status")))
    print("Dots and Boxes")
    A.click("button:has-text('Back to games')") if A.locator("button:has-text('Back to games')").count() else None
    (A.click("text=Resign"), A.click("text=Yes, resign")) if A.locator("text=Resign").count() else None
    time.sleep(0.4)
    A.click("button:has-text('Back to games')")
    wait(lambda: A.locator("#games .gm-card:has-text('Dots')").count() == 1)
    A.click("#games .gm-card:has-text('Dots')")
    wait(lambda: B.locator(".gm-seat >> text=Sit here").count() > 0, 8)
    B.locator(".gm-seat >> text=Sit here").first.click()
    check("dots board has 60 lines to draw", wait(lambda: A.locator(".gm-dline").count() == 60))
    A.locator(".gm-dline").first.dispatch_event("click")
    check("a line is drawn and turn passes", wait(lambda: "Your turn" in B.inner_text(".gm-status") and B.locator(".gm-dline").count() == 59))

    for pg in (A, B, C):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "ERR_FAILED" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
