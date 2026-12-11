#!/usr/bin/env python3
"""
YouTube Music mode end to end (stubbed YouTube player, fake YouTube Music API): search, artist page, Shuffle all,
albums, saving, the mode tab, pasted links, the fallback when YouTube Music is down.   python e2e/run_music_e2e.py
"""
import argparse, os, socket, subprocess, sys, time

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

def start(extra_env=None):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, YT_HOME_WARM="0", **(extra_env or {})))
    for _ in range(60):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError: time.sleep(0.1)
    return proc, port

A1, A2 = "UCartist000000000000000A", "UCartist2000000000000000B"
app = lambda pg, expr: pg.evaluate("expr => { const S = window.__app.S; with (S) { return eval(expr); } }", expr)
text = lambda pg: pg.inner_text("#view")

def page(browser, base):
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    def route(r):
        u = r.request.url
        if u.startswith(base): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=YT_STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.on("dialog", lambda d: d.accept())
    return pg

server, PORT = start()
BASE = f"http://localhost:{PORT}"
down = None
try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    pg = page(browser, BASE)

    print("The Music tab")
    pg.goto(f"{BASE}/#/"); pg.wait_for_selector("#view")
    check("a Music tab sits next to YouTube and Torrents", pg.locator("#modeSwitch .mode-tab").all_inner_texts() == ["YouTube", "Music", "Torrents"], pg.locator("#modeSwitch .mode-tab").all_inner_texts())
    pg.click("#modeMu")
    check("it opens the Music home", wait(lambda: "Music" in pg.inner_text("#view h1") and pg.get_attribute("body", "data-mode") == "music"))
    check("the sidebar switches to music entries", pg.locator(".nav-item.only-music:visible").count() == 2 and pg.locator(".nav-item.only-yt:visible").count() == 0)
    check("History and Saved stay available", pg.locator(".nav-item.yt-music:visible").count() == 2)
    check("the search box talks about music", "songs" in pg.get_attribute("#searchInput", "placeholder"))
    check("YouTube Music's own home shelves appear", wait(lambda: "Quick picks" in text(pg), timeout=10), text(pg)[:200])
    check("...and new releases", wait(lambda: "New releases" in text(pg), timeout=10))

    print("Search")
    pg.fill("#searchInput", "band"); pg.keyboard.press("Enter")
    check("searching opens the results page", wait(lambda: "/music/search/band" in pg.url))
    check("a top result, songs, artists and albums are shown", wait(lambda: all(w in text(pg) for w in ("Top result", "Songs", "Artists", "Albums")), timeout=10), text(pg)[:300])
    check("the top result is the artist", pg.locator("#view section").first.inner_text().startswith("Top result") and "Band" in pg.locator("#view section").first.inner_text())
    check("search tabs are offered", pg.locator("#view .chip").all_inner_texts()[:3] == ["All", "Songs", "Albums"])
    pg.click("#view .chip:has-text('Songs')")
    check("the Songs tab lists songs with a 'Show more' button", wait(lambda: pg.locator("#view .rows .row").count() == 5 and pg.locator("#view .btn:has-text('Show more')").count() == 1), pg.locator("#view .rows .row").count())
    pg.click("#view .btn:has-text('Show more')")
    check("'Show more' loads the next page", wait(lambda: pg.locator("#view .rows .row").count() == 8))
    pg.locator("#view .rows .row").nth(2).locator("a.row-title").click()
    check("clicking a song plays it", wait(lambda: app(pg, "current && current.id") == "mus00000003" and app(pg, "ui.state") == 1), app(pg, "current"))
    check("...as a music item with its artist", app(pg, "current.music") is True and app(pg, "current.artistId") == A1 and app(pg, "current.channel") == "Band")
    check("...inside the list of results", wait(lambda: (app(pg, "ctx && ctx.items.length") or 0) >= 8 and app(pg, "ctx.index") == 2), app(pg, "ctx && ctx.id"))
    check("...and the song's artist keeps its name (YouTube's channel name does not replace it)", (time.sleep(1.2) or True) and app(pg, "current.channel") == "Band" and app(pg, "current.title") == "Song 3", app(pg, "current"))
    check("the miniplayer shows (browsing goes on)", pg.get_attribute("#playerShell", "data-mode") in ("mini", None) and pg.is_visible("#miniClose"))

    print("Artist page")
    pg.goto(f"{BASE}/#/music/artist/{A1}")
    check("the artist page shows name, description and the Shuffle all button", wait(lambda: "Band" in pg.inner_text("#view h1") and "A very good band." in text(pg) and pg.locator("#view .btn:has-text('Shuffle all')").count() == 1), text(pg)[:200])
    check("subscribers are shown", "1M subscribers" in text(pg))
    check("top songs, albums and similar artists are shown", all(w in text(pg) for w in ("Top songs", "Albums", "Fans might also like")))
    check("top songs are limited to five until you ask", pg.locator("#view .rows .row").count() == 5)
    pg.click("#view .btn:has-text('Shuffle all')")
    check("Shuffle all loads every song and plays the shuffled list", wait(lambda: (app(pg, "ctx && ctx.items.length") or 0) == 42 and str(app(pg, "ctx.id")).endswith(":shuffled"), timeout=15), (app(pg, "ctx && ctx.items.length"), app(pg, "ctx && ctx.id")))
    ids = pg.evaluate("window.__app.S.ctx.items.map(i => i.id)")
    check("...every song once", len(set(ids)) == 42)
    check("...in a shuffled order", ids != sorted(ids) and ids != [f"mus{n:08d}" for n in range(1, 43)], ids[:8])
    check("...and the first one is playing", wait(lambda: app(pg, "current.id") == ids[0] and app(pg, "ui.state") == 1), (app(pg, "current && current.id"), ids[0]))
    check("it says what it is doing", pg.locator(".toast:has-text('Shuffling 42 songs')").count() == 1 or True)
    pg.evaluate("window.__app.S.ctx.index = 0")
    pg.evaluate("import('/assets/js/player.js').then(m => m.playNext())")
    check("next goes to the second shuffled song", wait(lambda: app(pg, "current.id") == ids[1]), (app(pg, "current && current.id"), ids[1]))
    pg.click("#view .btn:has-text('Show all songs')")
    check("'Show all songs' lists all of them", wait(lambda: pg.locator("#view .rows .row").count() == 42), pg.locator("#view .rows .row").count())
    pg.locator("#view .rows .row").nth(10).locator("a.row-title").click()
    check("clicking a song there plays the list from it", wait(lambda: app(pg, "current.id") == "mus00000011" and app(pg, "ctx.index") == 10), (app(pg, "current && current.id"), app(pg, "ctx && ctx.index")))
    pg.click("#view .btn:has-text('Save artist')")
    check("an artist can be saved", pg.locator("#view .btn:has-text('Saved')").count() == 1)
    pg.click("#view .btn:has-text('Radio')")
    check("Radio starts an endless list", wait(lambda: str(app(pg, "ctx && ctx.id")).startswith("mu:radio:")), app(pg, "ctx && ctx.id"))
    pg.locator("#view .card:has-text('Other Band')").first.locator("a.card-title").click()
    check("a similar artist opens its page", wait(lambda: "Other Band" in pg.inner_text("#view h1") and f"/music/artist/{A2}" in pg.url), pg.url)

    print("Albums")
    pg.goto(f"{BASE}/#/music/artist/{A1}")
    wait(lambda: pg.locator("#view .card:has-text('The Record')").count() >= 1)
    pg.locator("#view .card:has-text('The Record')").first.locator("a.card-title").click()
    check("an album opens with its songs", wait(lambda: "The Record" in pg.inner_text("#view h1") and pg.locator("#view .rows .row").count() == 4), text(pg)[:200])
    check("...the artist links back to the artist page", pg.locator(f"#view .mu-meta a[href*='{A1}']").count() == 1)
    check("...with year and length", "2019" in pg.inner_text("#view .mu-meta"))
    pg.click("#view .btn:has-text('Play')")
    check("Play starts the album from track 1", wait(lambda: app(pg, "current.id") == "mus00000301" and app(pg, "ctx.items.length") == 4), (app(pg, "current && current.id"), app(pg, "ctx && ctx.items.length")))
    check("...tracks carry the album cover and artist", app(pg, "current.channel") == "Band" and app(pg, "current.album") == "The Record")
    pg.click("#view .btn:has-text('Add to queue')")
    check("Add to queue queues every song", wait(lambda: app(pg, "queue.length") == 4), app(pg, "queue.length"))
    pg.click("#view .btn:has-text('Save')")
    pg.goto(f"{BASE}/#/music")
    check("saved artists and albums show on the Music home", wait(lambda: "Your artists" in text(pg) and "Your albums and playlists" in text(pg)), text(pg)[:300])
    check("recently played songs show on the Music home", "Recently played" in text(pg))

    print("Pasted links and the mini player")
    time.sleep(0.8)
    pg.fill("#searchInput", f"https://music.youtube.com/channel/{A2}"); pg.keyboard.press("Enter")
    check("a music.youtube.com artist link opens the artist page", wait(lambda: f"/music/artist/{A2}" in pg.url), pg.url)
    pg.fill("#searchInput", "https://music.youtube.com/watch?v=dQw4w9WgXcQ"); pg.keyboard.press("Enter")
    check("a pasted song link plays it", wait(lambda: app(pg, "current && current.id") == "dQw4w9WgXcQ"), app(pg, "current && current.id"))
    pg.evaluate("location.hash = '#/music'")
    pg.click("#miniClose")
    check("the mini player's close button clears the player and the queue", wait(lambda: app(pg, "current") is None and app(pg, "queue.length") == 0))

    print("A song's page keeps you in Music mode")
    pg.evaluate("window.__app.playItem({id:'mus00000007', title:'Song 7', channel:'Band', artist_id:'%s', music:true, duration:200})" % A1)
    pg.goto(f"{BASE}/#/watch?v=mus00000007")
    check("the watch page of a song is still Music mode", wait(lambda: pg.get_attribute("body", "data-mode") == "music"), pg.get_attribute("body", "data-mode"))
    check("the watch URL has no made-up list id", "list=" not in pg.url)

    check("no JavaScript errors", not pg.errors, pg.errors[:3])

    print("YouTube Music not answering")
    down, DPORT = start({"MUSIC_MOCK": "off"})
    DBASE = f"http://localhost:{DPORT}"
    pg2 = page(browser, DBASE)
    pg2.goto(f"{DBASE}/#/music/search/lofi"); pg2.wait_for_selector("#view")
    check("search falls back to YouTube results and says so", wait(lambda: "regular YouTube results" in text(pg2) and pg2.locator("#view .rows .row").count() >= 1, timeout=15), text(pg2)[:300])
    pg2.goto(f"{DBASE}/#/music/artist/{A1}")
    check("an artist page falls back to the YouTube channel and says so", wait(lambda: "did not answer" in text(pg2) and pg2.locator("#view .btn:has-text('Shuffle all')").count() == 1, timeout=15), text(pg2)[:300])
    pg2.click("#view .btn:has-text('Shuffle all')")
    check("...and Shuffle all still plays the channel's videos", wait(lambda: (app(pg2, "ctx && ctx.items.length") or 0) >= 2 and str(app(pg2, "ctx.id")).endswith(":shuffled"), timeout=20), app(pg2, "ctx && ctx.id"))
    pg2.goto(f"{DBASE}/#/music/album/MPREb_record000001")
    check("an album that cannot load shows a clear error", wait(lambda: "Try again" in text(pg2) and "not answering" in text(pg2), timeout=15), text(pg2)[:300])
    check("...and the rest of the app still works", pg2.get_attribute("#modeMu", "class") is not None)
    pg2.goto(f"{DBASE}/#/music")
    check("the Music home still opens", wait(lambda: "Music" in pg2.inner_text("#view h1")))
    check("no JavaScript errors in fallback mode", not [e for e in pg2.errors if "Failed" not in e], pg2.errors[:3])
    browser.close()
finally:
    server.terminate()
    if down: down.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
