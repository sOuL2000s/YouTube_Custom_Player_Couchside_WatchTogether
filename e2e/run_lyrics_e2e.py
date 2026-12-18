#!/usr/bin/env python3
"""
Music-mode lyrics end to end (stubbed YouTube player, stubbed lyrics API): the Song | Lyrics switch, synced highlighting,
click-to-seek, plain / instrumental / missing lyrics, the cache, the taller slot on a phone.   python e2e/run_lyrics_e2e.py
"""
import argparse, json, os, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
YT_STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--chrome", default=None)
ap.add_argument("--headed", action="store_true")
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

def start():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, YT_HOME_WARM="0"))
    for _ in range(60):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError: time.sleep(0.1)
    return proc, port

SYNCED = {"found": True, "synced": True, "instrumental": False, "source": "lrclib", "score": 0.97, "title": "Song 7", "artist": "Band",
          "plain": [], "lines": [{"t": 0, "text": "Line zero"}, {"t": 3, "text": "Line three"}, {"t": 6, "text": ""}, {"t": 9, "text": "Line nine"}, {"t": 15, "text": "Line fifteen"}]
          + [{"t": 16 + i, "text": f"More {i}"} for i in range(20)]}
PLAIN = {"found": True, "synced": False, "instrumental": False, "source": "syncedlyrics", "score": None, "title": "Song 8", "artist": "Band",
         "lines": [], "plain": ["Plain one", "", "Plain two"]}
INSTR = {"found": True, "synced": False, "instrumental": True, "source": "lrclib", "lines": [], "plain": [], "title": "Song 9", "artist": "Band"}
MISS = {"found": False, "synced": False, "instrumental": False, "source": None, "lines": [], "plain": [], "title": "Song 10", "artist": "Band"}
BY_TITLE = {"Song 7": SYNCED, "Song 8": PLAIN, "Song 9": INSTR, "Song 10": MISS}

app = lambda pg, expr: pg.evaluate("expr => { const S = window.__app.S; with (S) { return eval(expr); } }", expr)

server, PORT = start()
BASE = f"http://localhost:{PORT}"
calls = []
try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    def make(width, height):
        ctx = browser.new_context(viewport={"width": width, "height": height})
        def route(r):
            u = r.request.url
            if "/api/music/lyrics" in u:
                from urllib.parse import urlparse, parse_qs
                q = {k: v[0] for k, v in parse_qs(urlparse(u).query).items()}
                calls.append(q)
                return r.fulfill(body=json.dumps(BY_TITLE.get(q.get("title"), MISS)), content_type="application/json", headers={"Access-Control-Allow-Origin": "*"})
            if u.startswith(BASE): return r.continue_()
            if "youtube.com/iframe_api" in u: return r.fulfill(body=YT_STUB, content_type="text/javascript")
            return r.abort()
        ctx.route("**/*", route)
        pg = ctx.new_page()
        pg.errors = []
        pg.on("pageerror", lambda e: pg.errors.append(str(e)))
        pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        return pg

    play = lambda pg, n, title: (pg.evaluate("window.__app.playItem({id:'mus0000000%d', title:'%s', channel:'Band, Other', album:'Album', music:true, duration:200})" % (n, title)),
                                  pg.goto(f"{BASE}/#/watch?v=mus0000000{n}"))

    pg = make(1366, 900)
    print("The switch")
    pg.goto(f"{BASE}/#/"); pg.wait_for_selector("#view")
    pg.evaluate("window.__app.playItem({id:'mus00000007', title:'Song 7', channel:'Band, Other', album:'Album', music:true, duration:200})")
    pg.goto(f"{BASE}/#/watch?v=mus00000007")
    check("a song's page offers Song | Lyrics", wait(lambda: pg.is_visible("#lyTabs")), pg.get_attribute("#playerShell", "data-mode"))
    check("it opens on the normal song screen", pg.get_attribute("#lyTabs [data-v=song]", "aria-selected") == "true" and not pg.is_visible("#lyricsLayer"))
    check("no lookup happened yet", len(calls) == 0, calls)
    check("the bottom bar has a lyrics button", pg.is_visible("#btnLyrics"))
    pg.click("#lyTabs [data-v=lyrics]")
    check("Lyrics shows the lyrics layer", wait(lambda: pg.is_visible("#lyricsLayer .ly-line")))
    check("the lookup carries title, main artist, album and duration", calls and calls[0].get("title") == "Song 7" and calls[0].get("artist") == "Band" and calls[0].get("album") == "Album" and calls[0].get("duration") in ("200", "40"), calls)
    check("synced lines are listed (blank stamp becomes a note)", pg.locator("#lyricsLayer .ly-line").count() == 25 and pg.locator("#lyricsLayer .ly-line.gap").count() == 1)
    check("the credit names the provider", "LRCLIB" in pg.inner_text("#lyricsLayer .ly-credit"))
    check("the layer covers the player", abs(pg.evaluate("document.querySelector('#lyricsLayer').getBoundingClientRect().height") - pg.evaluate("document.querySelector('#playerShell').getBoundingClientRect().height")) < 3)

    print("Synced playback")
    pg.evaluate("window.__yt.pos = 0; window.__yt.since = Date.now(); window.__yt.playVideo()")
    check("the line being sung is highlighted", wait(lambda: pg.locator("#lyricsLayer .ly-line.on").count() == 1 and "Line zero" in pg.inner_text("#lyricsLayer .ly-line.on")), pg.locator("#lyricsLayer .ly-line.on").all_inner_texts())
    check("it moves on with the clock", wait(lambda: "Line three" in (pg.inner_text("#lyricsLayer .ly-line.on") if pg.locator("#lyricsLayer .ly-line.on").count() else ""), timeout=6))
    pg.click("#lyricsLayer .ly-line:has-text('Line fifteen')")
    check("clicking a line seeks the song to it", wait(lambda: 14.5 <= app(pg, "ui.time || 0") <= 18 or abs(pg.evaluate("window.__yt.getCurrentTime()") - 15) < 2), pg.evaluate("window.__yt.getCurrentTime()"))
    check("...and highlights it", wait(lambda: "Line fifteen" in (pg.inner_text("#lyricsLayer .ly-line.on") if pg.locator("#lyricsLayer .ly-line.on").count() else "")))
    pg.evaluate("window.__yt.seekTo(25, true)")
    check("the active line scrolls into the middle of the view", wait(lambda: pg.evaluate("""(() => { const b = document.querySelector('.ly-body'); const e = document.querySelector('.ly-line.on'); if (!e) return false;
        const r = e.getBoundingClientRect(), br = b.getBoundingClientRect(); return r.top > br.top && r.bottom < br.bottom; })()""")))
    pg.click("#lyricsLayer .ly-btn:has-text('+0.5s')")
    check("the timing nudge is acknowledged", wait(lambda: "Timing +0.5s" in pg.inner_text(".ly-status")))
    size0 = pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.ly-line')).fontSize)")
    pg.click("#lyricsLayer .ly-btn:has-text('A+')")
    check("A+ makes the text larger", pg.evaluate("parseFloat(getComputedStyle(document.querySelector('.ly-line')).fontSize)") > size0)

    print("Back to the song")
    pg.click("#lyTabs [data-v=song]")
    check("Song brings back the normal screen", wait(lambda: not pg.is_visible("#lyricsLayer") and pg.is_visible("#fakeYT")))
    n = len(calls)
    pg.click("#btnLyrics")
    check("the bottom-bar button switches to lyrics again", wait(lambda: pg.is_visible("#lyricsLayer .ly-line")))
    check("...from the cache, without asking the server again", len(calls) == n, (n, len(calls)))
    pg.keyboard.press("y")
    check("the y key toggles back", wait(lambda: not pg.is_visible("#lyricsLayer")))
    pg.keyboard.press("y")
    check("...and forth", wait(lambda: pg.is_visible("#lyricsLayer")))

    print("Other songs")
    pg.evaluate("window.__app.playItem({id:'mus00000008', title:'Song 8', channel:'Band', music:true, duration:200})")
    check("the next song's lyrics load in place (view is remembered)", wait(lambda: pg.is_visible("#lyricsLayer") and "Plain one" in pg.inner_text("#lyricsLayer")), pg.inner_text("#lyricsLayer")[:100])
    check("unsynced lyrics say so", "not time-synced" in pg.inner_text("#lyricsLayer"))
    pg.evaluate("window.__app.playItem({id:'mus00000009', title:'Song 9', channel:'Band', music:true, duration:200})")
    check("an instrumental says so", wait(lambda: "instrumental" in pg.inner_text("#lyricsLayer")))
    pg.evaluate("window.__app.playItem({id:'mus00000010', title:'Song 10', channel:'Band', music:true, duration:200})")
    check("missing lyrics say so and offer another try", wait(lambda: "No lyrics found" in pg.inner_text("#lyricsLayer") and pg.is_visible("#lyricsLayer .btn:has-text('Search again')")))
    pg.evaluate("window.__app.playItem({id:'plain000001', title:'A video', channel:'Chan'})")
    check("a non-music video gets no tabs and no lyrics button", wait(lambda: not pg.is_visible("#lyTabs") and not pg.is_visible("#btnLyrics") and not pg.is_visible("#lyricsLayer")))

    print("Mini player")
    pg.evaluate("window.__app.playItem({id:'mus00000007', title:'Song 7', channel:'Band', music:true, duration:200})")
    pg.goto(f"{BASE}/#/"); pg.wait_for_selector("#view")
    check("browsing away hides the lyrics layer and the tabs (mini player)", wait(lambda: not pg.is_visible("#lyricsLayer") and not pg.is_visible("#lyTabs")))
    check("the lyrics button is still in the bar", pg.is_visible("#btnLyrics"))
    pg.click("#btnLyrics")
    check("it opens the song's page on its lyrics", wait(lambda: "/watch" in pg.evaluate("location.href") and pg.is_visible("#lyricsLayer .ly-line")), pg.evaluate("location.href"))
    check("no JavaScript errors", not pg.errors, pg.errors[:3])
    pg.context.close()

    print("Phone")
    ph = make(390, 800)
    ph.goto(f"{BASE}/#/"); ph.wait_for_selector("#view")
    ph.evaluate("window.__app.playItem({id:'mus00000007', title:'Song 7', channel:'Band', music:true, duration:200})")
    ph.goto(f"{BASE}/#/watch?v=mus00000007")
    wait(lambda: ph.is_visible("#lyTabs"))
    h0 = ph.evaluate("document.querySelector('#playerSlot').getBoundingClientRect().height")
    ph.click("#lyTabs [data-v=lyrics]")
    check("the slot grows taller for reading", wait(lambda: ph.evaluate("document.querySelector('#playerSlot').getBoundingClientRect().height") > h0 + 100), h0)
    check("the lyrics layer follows the slot", wait(lambda: abs(ph.evaluate("document.querySelector('#lyricsLayer').getBoundingClientRect().height") - ph.evaluate("document.querySelector('#playerSlot').getBoundingClientRect().height")) < 4))
    check("no horizontal overflow", ph.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
    ph.click("#lyTabs [data-v=song]")
    check("back to the song restores the 16:9 slot", wait(lambda: abs(ph.evaluate("document.querySelector('#playerSlot').getBoundingClientRect().height") - h0) < 4))
    check("no JavaScript errors on the phone", not ph.errors, ph.errors[:3])
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
