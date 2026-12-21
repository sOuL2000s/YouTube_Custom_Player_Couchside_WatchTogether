#!/usr/bin/env python3
"""
End-to-end tests for "Spotify link -> the same songs on YouTube Music" (single songs, albums, playlists, the fallback to
Spotify's own player, the setting, and rooms), in real (headless) Chrome against the real server. The song-finding endpoint
(/api/link/convert) and the players are replaced by stand-ins, so nothing needs the internet.

    python e2e/run_spotify_convert_e2e.py            # add --headed to watch, --chrome /path/to/chrome, --shots dir
"""
import argparse, json, os, re, socket, subprocess, sys, time, urllib.parse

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

SP_STUB = open(os.path.join(HERE, "spotify_stub.js"), encoding="utf-8").read()

SP_ID = "4uLU6hMCjMI75M1A2tKUQC"
PL_ID = "37i9dQZF1DXcBWIGoYBM5M"
TRACK_URL = f"https://open.spotify.com/track/{SP_ID}"
PL_URL = f"https://open.spotify.com/playlist/{PL_ID}"
SHOW_URL = "https://open.spotify.com/show/" + "S" * 22
PL_TOTAL, PL_MISSING = 25, {3, 17}          # songs 3 and 17 "cannot be found on YouTube Music"

def yid(i): return f"sPoTiFy{i:04d}"[:11]
def song(i): return dict(kind="video", id=yid(i), title=f"Song {i}", channel=f"Artist {i}", duration=200 + i, music=True, thumbnail=None)

calls = []
mode = {"fail": None, "slow": 0}

def convert_response(url):
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    u, off, lim = q["u"][0], int(q.get("offset", ["0"])[0]), int(q.get("limit", ["10"])[0])
    calls.append((u, off, lim))
    if mode["fail"]:
        return mode["fail"]
    if "/show/" in u:
        return 422, {"error": "Podcasts and artists have no YouTube Music version.", "code": "not_convertible"}
    if "/track/" in u:
        return 200, dict(type="track", head=dict(title="Test Song", channel="Test Artist", thumbnail=None), total=1, offset=0, next=None, items=[song(900)], missing=[])
    idx = list(range(off, min(off + lim, PL_TOTAL)))
    items = [song(i) for i in idx if i not in PL_MISSING]
    miss = [dict(title=f"Song {i}", artists=["x"]) for i in idx if i in PL_MISSING]
    nxt = off + lim if off + lim < PL_TOTAL else None
    return 200, dict(type="playlist", head=dict(title="Road trip", channel="Some User", thumbnail=None), total=PL_TOTAL, offset=off, next=nxt, items=items, missing=miss)

LINKS = {
    TRACK_URL: dict(provider="spotify", url=TRACK_URL, ref=f"track/{SP_ID}", kind="audio", title="Test Song", channel="Test Artist", duration=215),
    PL_URL: dict(provider="spotify", url=PL_URL, ref=f"playlist/{PL_ID}", kind="audio", title="Road trip", channel="Spotify", duration=None),
    SHOW_URL: dict(provider="spotify", url=SHOW_URL, ref="show/" + "S" * 22, kind="audio", title="A Podcast", channel="Spotify", duration=None),
}
import hashlib
for u, d in LINKS.items():
    d["id"] = "lk" + hashlib.sha1(f"{d['provider']}|{d['ref']}".encode()).hexdigest()[:16]
    d.setdefault("thumbnail", None); d.setdefault("embeddable", None)

def viewer(browser, name, width=1366, height=800):
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"])
    def route(r):
        u = r.request.url
        if u.startswith(BASE):
            if "/api/link/convert" in u:
                st, data = convert_response(u)
                return r.fulfill(status=st, content_type="application/json", body=json.dumps(data), headers={"Access-Control-Allow-Origin": "*"})
            if "/api/link/resolve" in u:
                want = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query).get("url", [""])[0]
                d = LINKS.get(want)
                if not d: return r.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "bad", "code": "bad_link"}))
                return r.fulfill(content_type="application/json", body=json.dumps(d), headers={"Access-Control-Allow-Origin": "*"})
            return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        if "open.spotify.com/embed/iframe-api" in u: return r.fulfill(body=SP_STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

js = lambda pg, expr: pg.evaluate(expr)
mod = lambda pg, m, expr: pg.evaluate(f"import('/assets/js/{m}.js').then(m => {expr})")
cur = lambda pg: mod(pg, "state", "m.S.current && m.S.current.id")
curkind = lambda pg: mod(pg, "state", "m.S.current && m.S.current.kind")
ctxn = lambda pg: mod(pg, "state", "m.S.ctx ? m.S.ctx.items.length : 0")
mem = lambda pg: pg.evaluate("import('/assets/js/room.js').then(m => m.R.mid)")

def paste(pg, text):
    pg.click("#searchInput"); pg.fill("#searchInput", text); pg.keyboard.press("Enter")

def fresh(browser, name):
    pg = viewer(browser, name)
    pg.goto(f"{BASE}/#/")
    pg.wait_for_selector("#searchInput")
    return pg

def start_room(pg, name):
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

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])

    print("A pasted Spotify playlist")
    A = fresh(browser, "A")
    paste(A, PL_URL)
    check("the first songs start playing from YouTube Music", wait(lambda: cur(A) == yid(0)), cur(A))
    check("it plays as a normal YouTube-kind song, not Spotify's player", curkind(A) == "video")
    check("the other pages are fetched in the background", wait(lambda: [c[1] for c in calls] == [0, 8, 20]), calls)
    check("the whole list arrives, minus songs that could not be found", wait(lambda: ctxn(A) == PL_TOTAL - len(PL_MISSING)), ctxn(A))
    check("the list is named after the Spotify playlist", mod(A, "state", "m.S.ctx.title") == "Road trip")
    check("a summary says how many were not found", wait(lambda: "not found on YouTube Music" in A.inner_text("body")))
    check("the song order is the playlist order", mod(A, "state", "m.S.ctx.items.map(i => i.title).filter(t => /Song (0|1|2|4)$/.test(t)).join()") == "Song 0,Song 1,Song 2,Song 4")
    mod(A, "player", "m.playNext()")
    check("next plays the next song", wait(lambda: cur(A) == yid(1)), cur(A))

    print("A single Spotify track")
    calls.clear()
    B = fresh(browser, "B")
    paste(B, TRACK_URL)
    check("a track plays as its YouTube Music version", wait(lambda: cur(B) == yid(900)), cur(B))
    check("a single track makes no list", wait(lambda: ctxn(B) == 0))
    check("one request only", len(calls) == 1, calls)

    print("Other forms of the link")
    calls.clear()
    C = fresh(browser, "C")
    paste(C, f"https://open.spotify.com/intl-de/track/{SP_ID}?si=abc123")
    check("a link with a region and tracking tail is understood", wait(lambda: cur(C) == yid(900)), cur(C))
    C.goto(f"{BASE}/#/play?u={urllib.parse.quote(PL_URL, safe='')}")
    check("a shared #/play address of a playlist converts too", wait(lambda: cur(C) == yid(0)), cur(C))
    check("and lands on the normal watch page", wait(lambda: "/watch" in C.evaluate("location.hash")), C.evaluate("location.hash"))

    print("Fallback to Spotify's own player")
    calls.clear()
    D = fresh(browser, "D")
    paste(D, SHOW_URL)
    check("a podcast has no YouTube Music version: Spotify's own player is used", wait(lambda: curkind(D) == "link"), curkind(D))
    check("the server is not even asked about a podcast", not calls, calls)
    calls.clear()
    mode["fail"] = (502, {"error": "YouTube Music could not be reached from the server.", "code": "music_unreachable"})
    E = fresh(browser, "E")
    paste(E, PL_URL)
    check("when conversion fails the link still plays in Spotify's player", wait(lambda: curkind(E) == "link"), curkind(E))
    check("the person is told why", wait(lambda: "own player" in E.inner_text("body").lower()))
    mode["fail"] = None

    print("The setting")
    calls.clear()
    F = fresh(browser, "F")
    mod(F, "state", "m.saveSettings({ spotifyVia: 'spotify' })")
    paste(F, TRACK_URL)
    check("with 'Spotify's own player' chosen nothing is converted", wait(lambda: curkind(F) == "link") and not calls, calls)
    F.click("#btnLink")
    F.wait_for_selector(".link-dialog select")
    F.select_option(".link-dialog select", "youtube")
    check("the dialog's selector switches it back", mod(F, "state", "m.S.settings.spotifyVia") == "youtube")
    F.fill(".link-dialog input.field", PL_URL)
    F.click(".link-dialog button:has-text('Add to queue')")
    check("'Add to queue' converts the playlist into the queue", wait(lambda: mod(F, "state", "m.S.queue.length") == PL_TOTAL - len(PL_MISSING)) or mod(F, "state", "m.S.queue.length"), mod(F, "state", "m.S.queue.length"))

    print("In a room")
    calls.clear()
    G = fresh(browser, "G")
    code = start_room(G, "Alice")
    check("Alice starts a room", code and len(code) == 6, code)
    H = viewer(browser, "H")
    join_room(H, code, "Bob")
    paste(G, PL_URL)
    check("Alice plays the converted playlist", wait(lambda: cur(G) == yid(0)), cur(G))
    check("Bob hears the same first song", wait(lambda: cur(H) == yid(0)), cur(H))
    mod(G, "player", "m.playNext()")
    check("and follows when Alice moves on", wait(lambda: cur(H) == yid(1)), cur(H))

    for pg in (A, B, C, D, E, F, G, H):
        errs = [e for e in pg.errors if "ERR_" not in e and "EventSource" not in e and "net::" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
