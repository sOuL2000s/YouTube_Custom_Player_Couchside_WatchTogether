#!/usr/bin/env python3
"""
The personalised "For you" feed end to end: it learns from what is played, shows why, obeys "Not interested",
can be switched off and reset, and the Music home gets a "Made for you" feed of songs built from the artists you play.   python e2e/run_feed_e2e.py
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

s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
BASE = f"http://localhost:{PORT}"
server = subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(PORT)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, YT_HOME_WARM="0"))
for _ in range(60):
    try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
    except OSError: time.sleep(0.1)

CH = "UC" + "a" * 22
try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    ctx = browser.new_context(viewport={"width": 1366, "height": 900})
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=YT_STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    errors, foryou_calls = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.on("request", lambda r: foryou_calls.append(r.post_data) if r.url.endswith("/api/foryou") else None)
    pg.on("dialog", lambda d: d.accept())
    summary = lambda: pg.evaluate("window.__app.taste.then(t => t.summary())")

    print("First visit")
    pg.goto(f"{BASE}/#/")
    pg.wait_for_selector("#view .chips")
    check("a 'For you' tab exists", pg.locator("#view .chip:has-text('For you')").count() == 1)
    check("a brand-new visitor starts on Trending", "active" in pg.get_attribute("#view .chip:has-text('Trending')", "class"))
    pg.click("#view .chip:has-text('For you')")
    check("For you explains itself and offers interests", wait(lambda: pg.locator(".fy-controls .chip").count() >= 8 and "stays on this device" in pg.inner_text(".fy-controls")))
    pg.click(".fy-controls .chip:has-text('Music')")
    check("choosing an interest fills the feed", wait(lambda: pg.locator("#view .card").count() >= 1, timeout=15), pg.inner_text("#view")[:200])
    check("every card says why it is there", pg.locator("#view .card .fy-reason").count() == pg.locator("#view .card").count() and pg.locator("#view .card").count() > 0)
    check("the reason mentions the interest (once the feed re-ranks)", wait(lambda: "music" in pg.inner_text("#view .fy-reason").lower(), timeout=15), pg.inner_text("#view .fy-reason"))
    sent = json.loads(foryou_calls[-1])["profile"]
    check("only a summary is sent (no history dump)", set(sent) == {"channels", "terms", "seeds", "seen", "dismissed", "blocked_channels", "plays"} and any(t["t"] == "music" for t in sent["terms"]), list(sent))

    print("Learning")
    pg.evaluate("window.__app.playItem({id:'vid00000102', title:'Lofi beats to study', channel:'Test Channel', channel_id:'%s', duration: 600})" % CH)
    wait(lambda: pg.evaluate("window.__app.S.ui.state") == 1)
    time.sleep(16.5)
    sm = summary()
    check("watching 15+ seconds teaches the channel", any(c["id"] == CH for c in sm["channels"]), sm["channels"])
    # (the stand-in YouTube player renames every video "Fake <id>", as the app adopts the player's own title)
    check("...and the words of the title", any(t["t"] in ("fake", "lofi", "beats") for t in sm["terms"]) and len(sm["terms"]) >= 2, sm["terms"])
    check("...and counts as a play", sm["plays"] == 1, sm["plays"])
    check("the video is remembered as seen", "vid00000102" in sm["seen"])
    pg.evaluate("window.__app.playItem({id:'vid00000103', title:'Quick skip', channel:'Skipper', channel_id:'UC%s', duration: 600})" % ("s" * 22))
    time.sleep(1.5)
    pg.evaluate("window.__app.playItem({id:'vid00000104', title:'Other', channel:'Other', duration: 600})")
    time.sleep(0.5)
    sm = summary()
    check("a video dropped within seconds teaches nothing positive", not any(c["id"] == "UC" + "s" * 22 and c["w"] > 0.3 for c in sm["channels"]), sm["channels"])
    pg.evaluate("window.__app.S.queue.splice(0)")
    time.sleep(0.8)
    pg.reload(); pg.wait_for_selector("#view .chips")
    sm = summary()
    check("what was learned survives a reload", any(c["id"] == CH for c in sm["channels"]), sm["channels"])

    print("Feed + controls")
    pg.evaluate("location.hash = '#/'")
    pg.click("#view .chip:has-text('For you')")
    wait(lambda: pg.locator("#view .card").count() >= 1, timeout=15)
    check("the learned channel is credited in the reasons", wait(lambda: "Test Channel" in pg.inner_text("#view") or "lofi" in pg.inner_text("#view").lower()), pg.inner_text("#view")[:300])
    check("what was watched is not served back", "vid00000102" not in [pg.evaluate("el => el.href", e) for e in []] and pg.locator("#view a[href*='vid00000102']").count() == 0)
    n = pg.locator("#view .card").count()
    first = pg.locator("#view .card").first
    first_id = first.locator("a.card-title").get_attribute("href").split("v=")[1].split("&")[0]
    first.hover(); first.locator(".card-more").click()
    pg.click(".menu-item:has-text('Not interested')")
    check("'Not interested' removes the card", wait(lambda: pg.locator("#view .card").count() == n - 1), (n, pg.locator("#view .card").count()))
    check("...remembers the video as dismissed", first_id in summary()["dismissed"], summary()["dismissed"])
    check("...and offers Undo", pg.locator(".toast-action:has-text('Undo')").count() == 1)
    pg.click(".toast-action:has-text('Undo')")
    check("Undo takes it back", wait(lambda: first_id not in summary()["dismissed"]))

    pg.locator("#view .card").first.hover(); pg.locator("#view .card").first.locator(".card-more").click()
    pg.click(".menu-item:has-text(\"Don't recommend\")")
    sm = summary()
    check("'Don't recommend this channel' blocks it", any("Test Channel" == b for b in sm["blocked_channels"]), sm["blocked_channels"])
    pg.click(".fy-actions .btn:has-text('Refresh')")
    check("a blocked channel never comes back", wait(lambda: pg.locator("#view .card").count() == 0 and "Nothing yet" in pg.inner_text("#view"), timeout=15), pg.inner_text("#view")[:200])

    calls_before = len(foryou_calls)
    pg.uncheck(".fy-switch input")
    check("switching Personalise off says so", wait(lambda: "feed is off" in pg.inner_text("#view")))
    check("...and stops asking the server", len(foryou_calls) == calls_before)
    pg.check(".fy-switch input")
    pg.click(".fy-actions .btn:has-text('Reset taste')")
    sm = summary()
    check("Reset taste forgets everything", sm["channels"] == [] and sm["terms"] == [] and sm["dismissed"] == [] and sm["blocked_channels"] == [] and sm["plays"] == 0, sm)
    check("...and the feed works again", wait(lambda: pg.locator("#view .card").count() >= 1, timeout=15))

    print("Music 'Made for you'")
    A1 = "UCartist000000000000000A"
    mcalls = []
    pg.on("request", lambda r: mcalls.append(r.post_data) if r.url.endswith("/api/music/foryou") else None)
    pg.evaluate("window.__app.playItem({id:'mus00000001', title:'Song 1', channel:'Band', artist_id:'%s', music:true, duration: 300})" % A1)
    wait(lambda: pg.evaluate("window.__app.S.ui.state") == 1)
    time.sleep(16.5)
    tops = pg.evaluate("window.__app.taste.then(t => t.topArtists(3).map(a => a.name))")
    check("listening to a song teaches the artist", tops[:1] == ["Band"], tops)
    check("...and not the video feed's channels", not any(c["name"] == "Band" for c in summary()["channels"]), summary()["channels"])
    pg.evaluate("window.__app.S.queue.splice(0)")
    pg.evaluate("location.hash = '#/music'")
    check("the Music home gets a Made for you feed", wait(lambda: "Made for you" in pg.inner_text("#view") and "Because you listen to Band" in pg.inner_text("#view"), timeout=15), pg.inner_text("#view")[:300])
    sent = json.loads(mcalls[-1])["profile"]
    check("only a summary is sent", set(sent) == {"artists", "seeds", "seen", "dismissed", "blocked_artists", "plays"} and sent["artists"][0]["id"] == A1, list(sent))
    check("the song that was just played is not served back first", "mus00000001" in sent["seen"] and not pg.inner_text("#view .rows .row").startswith("1\nSong 1"))
    check("every song says why it is there", pg.locator("#view .rows .row .fy-reason").count() >= 5)
    check("new albums and similar artists are offered", wait(lambda: "New from your artists" in pg.inner_text("#view") and "Discover similar artists" in pg.inner_text("#view")), pg.inner_text("#view")[:400])
    first = pg.locator("#view .rows .row").nth(1)
    fid = first.get_attribute("data-id")
    first.hover(); first.locator(".card-more").click()
    pg.click(".menu-item:has-text('Not interested')")
    sm = pg.evaluate("window.__app.taste.then(t => t.musicSummary())")
    check("'Not interested' on a song is remembered", fid in sm["dismissed"], sm["dismissed"])
    pg.click(".toast-action:has-text('Undo')")
    check("Undo takes it back", wait(lambda: fid not in pg.evaluate("window.__app.taste.then(t => t.musicSummary().dismissed)")))
    row = pg.locator("#view .rows .row").nth(2)
    row.hover(); row.locator(".card-more").click()
    pg.click(".menu-item:has-text(\"Don't recommend\")")
    sm = pg.evaluate("window.__app.taste.then(t => t.musicSummary())")
    check("'Don't recommend this artist' blocks the artist", len(sm["blocked_artists"]) >= 1, sm["blocked_artists"])
    pg.click(".fy-actions .btn:has-text('Refresh')")
    blocked = [b.lower() for b in sm["blocked_artists"]]
    check("a blocked artist never comes back", wait(lambda: all(not any(b in [x.strip().lower() for x in t.split(",")] for b in blocked if not b.startswith("uc")) for t in pg.locator("#view section:has(h2:has-text('Made for you')) .rows .row .row-sub").all_inner_texts()), timeout=15), (blocked, pg.locator("#view section:has(h2:has-text('Made for you')) .rows .row .row-sub").all_inner_texts()[:12]))
    pg.click(".fy-actions .btn:has-text('Reset')")
    check("Reset forgets the artists", wait(lambda: pg.evaluate("window.__app.taste.then(t => t.musicSummary().artists.length)") == 0))

    check("no JavaScript errors", not errors, errors[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
