#!/usr/bin/env python3
"""
End-to-end tests for the party games (Draw and Guess, Dumb Charades, Last Card, Word Agents, Sketch Phone, Imposter), in
real (headless) Chrome with four people in one room talking to the real server.

    python e2e/run_social_e2e.py           # add --headed to watch, --chrome /path/to/chrome, --shots dir
"""
import argparse, json, os, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--headed", action="store_true"); ap.add_argument("--chrome", default=None); ap.add_argument("--shots", default=None)
args = ap.parse_args()
if args.shots: os.makedirs(args.shots, exist_ok=True)

results = []
def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

def wait(fn, timeout=10.0, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception:  # noqa
            pass
        time.sleep(step)
    return False

s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
BASE = f"http://localhost:{PORT}"
server = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(PORT)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
for _ in range(80):
    try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
    except OSError: time.sleep(0.1)

def viewer(browser, name, **kw):
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, permissions=["clipboard-read", "clipboard-write", "camera", "microphone"], service_workers="block", **kw)
    def route(r):
        if r.request.url.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in r.request.url: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page(); pg.vname = name; pg.errors = []; pg.frames_seen = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text and "ERR_" not in m.text else None)
    return pg

room = "import('/assets/js/room.js')"
game = lambda pg: pg.evaluate(room + ".then(m => m.R.game && ({...m.R.game, me: m.R.game.seats.indexOf(m.R.mid)}))")
send = lambda pg, op, **kw: pg.evaluate("([o, d]) => " + room + ".then(m => m.sendGame(o, d)).then(r => r && ({ok: r.ok, message: r.message}))", [op, kw])
move = lambda pg, a, **kw: send(pg, "move", move={"a": a, **kw})
pixels = lambda pg: pg.evaluate("(() => { const c = document.querySelector('.sg-canvas'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let h = 0, ink = 0; for (let i = 0; i < d.length; i += 4) { h = (h * 31 + d[i] * 3 + d[i + 1] * 5 + d[i + 2] * 7) | 0; if (d[i] + d[i + 1] + d[i + 2] < 700) ink++; } return [h, ink]; })()")

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None), headless=not args.headed,
                                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
    P = [viewer(browser, n) for n in ("Alice", "Bob", "Cy", "Dee")]
    A = P[0]
    A.goto(f"{BASE}/#/watch?v=dQw4w9WgXcQ"); wait(lambda: A.evaluate("window.__yt && window.__yt.getPlayerState() === 1"))
    A.click("#btnRoom"); A.fill(".room-card input[aria-label='Your name']", "Alice"); A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code"))
    for q in P[1:]:
        q.goto(f"{BASE}/#/room/{code}"); q.wait_for_selector(".invite-card button:has-text('Join the room')"); q.fill(".invite-card input", q.vname); q.click("text=Join the room")
        wait(lambda: q.locator("#roomPeople .person").count() >= 2)
    for q in P: q.keyboard.press("g")
    wait(lambda: A.locator(".gm-lobby").count())
    NAMES = {"draw": "Draw and Guess", "charades": "Dumb Charades", "lastcard": "Last Card", "agents": "Word Agents", "phone": "Sketch Phone", "imposter": "Imposter"}
    check("the lobby lists the party games", all(A.locator(f"#games .gm-card:has-text('{t}')").count() == 1 for t in NAMES.values()))

    SIZES = ((320, 568), (390, 844), (768, 1024), (844, 390), (1366, 768), (1920, 1080))
    def fits(pg, label):
        bad = []
        for w, h in SIZES:
            pg.set_viewport_size({"width": w, "height": h}); time.sleep(0.15)
            r = pg.evaluate("(() => { const b = document.querySelector('.gm-body'), s = document.querySelector('.sg-stage').getBoundingClientRect(); return [b.scrollWidth <= b.clientWidth, s.left >= 0 && s.right <= innerWidth + 1]; })()")
            if not all(r): bad.append((w, h, r))
        if args.shots: pg.set_viewport_size({"width": 390, "height": 844}); time.sleep(0.2); pg.screenshot(path=os.path.join(args.shots, f"{label}.png"))
        pg.set_viewport_size({"width": 1366, "height": 800})
        check(f"{label} fits every screen", not bad, bad)

    def begin(kind, options=None):
        A.click(f"#games .gm-card:has-text('{NAMES[kind]}')")
        for q in P[1:]:
            wait(lambda: q.locator(".sg-join").count() == 1); q.click(".sg-join")
        wait(lambda: sum(1 for m in game(A)["seats"] if m) == 4)
        if options: send(A, "options", options=options)
        A.click("button:has-text('Start the game')")
        wait(lambda: all(game(q)["status"] == "playing" for q in P))
        return {game(q)["me"]: q for q in P}

    def finish():
        for q in P: send(q, "resign")
        wait(lambda: game(A)["status"] == "over")
        A.click("text=Back to games")
        wait(lambda: all(q.locator(".gm-lobby").count() for q in P))

    # ------------------------------------------------------------------------------------------------ Draw and Guess
    print("Draw and Guess")
    seat = begin("draw")
    D = seat[game(A)["state"]["actor"]]; O = [q for q in P if q is not D]
    check("only the artist sees three words to choose from", D.locator(".sg-choice").count() == 3 and all(q.locator(".sg-choice").count() == 0 for q in O))
    D.click(".sg-choice >> nth=0"); wait(lambda: D.locator(".sg-tools").count())
    word = game(D)["state"]["word"]
    check("the word does not reach the other browsers", word and all(json.dumps(word) not in json.dumps(game(q)) for q in O))
    check("the others see how many letters it has", O[0].locator(".sg-mask i").count() == len(word.replace(" ", "")), word)
    box = D.locator(".sg-canvas").bounding_box(); at = lambda x, y: (box["x"] + box["width"] * x, box["y"] + box["height"] * y)
    def line(pts):
        D.mouse.move(*at(*pts[0])); D.mouse.down()
        for q in pts[1:]: D.mouse.move(*at(*q), steps=6)
        D.mouse.up()
    line([(.3, .7), (.3, .4), (.5, .2), (.7, .4), (.7, .7), (.3, .7)])
    D.click("[aria-label='Fill an area']"); D.click("[aria-label='Colour #ff7a1a']"); D.mouse.click(*at(.5, .5))
    O[0].click(".sg-form input"); O[0].keyboard.type("half a gue")
    O[1].fill(".sg-form input", "surely wrong"); O[1].keyboard.press("Enter")
    check("everybody sees exactly the same drawing", wait(lambda: pixels(D)[1] > 50000 and len({pixels(q)[0] for q in P}) == 1))
    wait(lambda: "surely wrong" in O[0].inner_text(".sg-feed"))
    O[0].keyboard.type("ss")
    check("news from others does not disturb somebody who is typing", O[0].input_value(".sg-form input") == "half a guess")
    O[2].reload(); wait(lambda: O[2].evaluate(room + ".then(m => !!m.R.game)"), 15); O[2].evaluate("import('/assets/js/games.js').then(m => m.openGames())")
    check("after reloading the page the drawing is still there", wait(lambda: pixels(O[2])[0] == pixels(D)[0]))
    before = pixels(O[0])[0]; D.keyboard.press("Control+z")
    check("undo reaches everybody", wait(lambda: pixels(O[0])[0] != before and pixels(O[0])[0] == pixels(D)[0]))
    fits(D, "draw-artist"); fits(O[0], "draw-guesser")
    for q in O: q.fill(".sg-form input", word.upper()); q.press(".sg-form input", "Enter"); time.sleep(0.15)
    check("when all have guessed it the word is shown with the points", wait(lambda: word in O[0].inner_text(".sg-answer") and O[0].locator(".sg-over .sg-podium li").count() == 4))
    finish()

    # ------------------------------------------------------------------------------------------------ Dumb Charades
    print("Dumb Charades")
    seat = begin("charades", {"words": "hindi"})
    D = seat[game(A)["state"]["actor"]]; O = [q for q in P if q is not D]
    D.click(".sg-choice >> nth=0"); wait(lambda: D.locator(".sg-emoji").count())
    D.click(".sg-emoji button >> nth=2"); D.click("text=Sounds like")
    check("emoji clues and signs arrive", wait(lambda: O[0].locator(".sg-clues .e").count() == 1 and "Sounds like" in O[0].inner_text(".sg-clues")))
    D.click("text=Turn on camera")
    check("the actor's camera fills the stage for the others", wait(lambda: O[0].evaluate("(() => { const v = document.querySelector('.sg-video'); return !v.hidden && v.videoWidth > 0; })()"), 20))
    fits(D, "charades-actor"); fits(O[0], "charades-guesser")
    D.click(".sg-award button >> nth=0")
    check("an answer said aloud can be awarded", wait(lambda: len(game(A)["state"]["got"]) == 1))
    finish(); D.evaluate("import('/assets/js/rtc.js').then(m => m.stopCam())")

    # ------------------------------------------------------------------------------------------------ Last Card
    print("Last Card")
    seat = begin("lastcard")
    ids = [set(c["id"] for c in game(q)["state"]["hand"]) for q in P]
    check("everybody gets seven cards of their own", all(len(i) == 7 for i in ids) and len(set().union(*ids)) == 28)
    moved = 0
    for _ in range(12):
        q = seat[game(A)["turn"]]; st = game(q)["state"]
        if st["legal"]:
            q.locator(".lc-hand .ok").first.click()
            if wait(lambda: q.locator(".lc-pick").count(), 0.4): q.click(".lc-pick button >> nth=0")
        else: q.click(".lc-back")
        moved += 1; time.sleep(0.25)
    check("cards are played and drawn by tapping", moved == 12 and sum(game(A)["state"]["counts"].values()) != 28)
    fits(seat[game(A)["turn"]], "lastcard")
    finish()
    send(A, "start", kind="lastcard"); wait(lambda: A.locator(".gm-levels").count())
    A.click(".gm-levels button:has-text('Hard')"); A.click(".gm-levels button:has-text('Easy')"); send(A, "options", options={"hand": 5})
    b = A.locator("button:has-text('Start the game')").bounding_box()
    A.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2); A.mouse.down()
    send(P[1], "sit"); time.sleep(0.3); send(P[1], "stand"); send(P[2], "sit"); time.sleep(0.3); A.mouse.up()
    check("a press on Start counts although somebody sits down meanwhile", wait(lambda: game(A)["status"] == "playing"))
    send(P[2], "resign")
    end = time.time() + 400
    while time.time() < end and game(A)["status"] == "playing":
        g = game(A); st = g["state"]
        if g["turn"] == g["me"]:
            if len(st["hand"]) == 2 and st["legal"]: move(A, "call")
            if st["legal"]: move(A, "play", card=st["legal"][0], color="r")
            else: move(A, "draw" if st["drawn"] is None else "pass")
        time.sleep(0.1)
    check("a whole round can be played against the computer", game(A)["status"] == "over" and A.locator(".sg-podium li").count() == 3)
    A.click("text=Back to games"); wait(lambda: A.locator(".gm-lobby").count())

    # ------------------------------------------------------------------------------------------------ Word Agents
    print("Word Agents")
    seat = begin("agents")
    st = game(A)["state"]; lead = st["lead"][st["now"]]; L = seat[lead]
    T = next(seat[int(x)] for x, t in st["team"].items() if t == st["now"] and int(x) != lead)
    check("only the clue givers see whose words are whose", L.locator(".ag.k3").count() == 1 and T.locator(".ag.k0, .ag.k1, .ag.k2, .ag.k3").count() == 0)
    L.fill(".sg-form input", "zzclue"); L.select_option(".ag-n", "2"); L.click("text=Give clue")
    mine = [i for i, c in enumerate(game(L)["state"]["cards"]) if c["k"] == st["now"]]
    wait(lambda: T.locator(".ag:not([disabled])").count() == 25)
    T.click(f".ag >> nth={mine[0]}"); T.click(".sg-act button:has-text('Open')")
    check("opening a word of your own colour shows it to everybody", wait(lambda: all(q.locator(".ag.open").count() == 1 for q in P)))
    fits(L, "agents-clues"); fits(T, "agents-guess")
    finish()

    # ------------------------------------------------------------------------------------------------ Sketch Phone
    print("Sketch Phone")
    begin("phone")
    P[3].fill(".sg-big", "Unfinished thought")
    P[3].evaluate(room + ".then(m => { m.R.offset += 1e6; })")                        # this browser thinks that the time is up
    check("when time is up a page hands itself in", wait(lambda: game(A)["state"]["done"] == [game(P[3])["me"]]))
    P[3].evaluate(room + ".then(m => { m.R.offset -= 1e6; })")
    for q in P[:3]: q.fill(".sg-big", f"Sentence of {q.vname}"); q.click(".sg-act >> text=Done")
    wait(lambda: game(A)["state"]["step"] == 1)
    for q in P:
        wait(lambda: q.locator(".sg-tools").count()); b = q.locator(".sg-canvas").bounding_box()
        q.mouse.move(b["x"] + 60, b["y"] + 60); q.mouse.down(); q.mouse.move(b["x"] + 300, b["y"] + 250, steps=8); q.mouse.up()
    check("the sentence to draw is somebody else's", "Alice" not in A.inner_text(".sg-title"))
    fits(A, "phone-draw")
    for q in P: q.click(".sg-act >> text=Done")
    check("the next player sees the drawing", all(wait(lambda: q.locator(".sg-body canvas[role=img]").count() == 1) and pixels(q)[1] > 1000 for q in P))
    for q in P: q.fill(".sg-form input", f"A line, says {q.vname}"); q.click(".sg-act >> text=Done")
    for q in P: wait(lambda: q.locator(".sg-tools").count()); q.click(".sg-act >> text=Done")
    wait(lambda: A.locator("text=Turn the page").count())
    for _ in range(3): A.click("text=Turn the page"); time.sleep(0.2)
    check("the book is opened for everybody at the same page", wait(lambda: all(q.locator(".sg-book figure").count() == 4 and q.locator(".sg-book canvas").count() == 2 for q in P)))
    fits(P[1], "phone-book")
    while game(A)["status"] == "playing": A.click(".sg-act .gm-go"); time.sleep(0.12)
    P[1].click(".sg-tabs button >> nth=2")
    check("afterwards everybody can leaf through all books", wait(lambda: P[1].locator(".sg-tabs .on").count() == 1 and P[1].locator(".sg-book canvas").count() == 2))
    A.click("text=Back to games"); wait(lambda: A.locator(".gm-lobby").count())

    # ------------------------------------------------------------------------------------------------ Imposter
    print("Imposter")
    seat = begin("imposter", {"laps": 1})
    who = [q for q in P if q.locator(".im-secret.bad").count()]
    check("exactly one player is the imposter and does not get the word", len(who) == 1 and game(who[0])["state"]["word"] is None)
    for i in range(4):
        q = seat[game(A)["state"]["queue"][0]]
        q.fill(".sg-form input", f"hint {i}"); q.click("text=Say it"); time.sleep(0.2)
    fake = game(who[0])["me"]
    fits(A, "imposter-vote")
    for x, q in seat.items(): q.click(f".im-row:has-text('{seat[fake].vname if x != fake else seat[(fake + 1) % 4].vname}')")
    check("the caught imposter gets one guess", wait(lambda: who[0].locator(".sg-form input").count() == 1))
    who[0].fill(".sg-form input", "no idea"); who[0].press(".sg-form input", "Enter")
    check("the answer is shown", wait(lambda: "Well spotted" in A.inner_text(".sg-over")))
    finish()

    for q in P: check(f"no JavaScript errors ({q.vname})", not q.errors, q.errors[:3])
    browser.close()
finally:
    server.terminate()

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
