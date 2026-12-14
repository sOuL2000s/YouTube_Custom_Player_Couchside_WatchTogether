#!/usr/bin/env python3
"""Downloads (progress, errors, zip, formats) and the restart watchdog, against the real server with a fake yt-dlp.
usage: python e2e/run_dl_e2e.py [--shots DIR]"""
import argparse, io, os, socket, subprocess, sys, time, zipfile
from playwright.sync_api import sync_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser(); ap.add_argument("--shots", default=None); args = ap.parse_args()
if args.shots: os.makedirs(args.shots, exist_ok=True)
res = []
def check(n, ok, d=""):
    res.append(bool(ok)); print(("  PASS  " if ok else "  FAIL  ") + n + (f"   [{d}]" if d and not ok else ""))
PG = [None]
def wait(fn, t=10, step=.15):
    end = time.time() + t
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception: pass
        PG[0].wait_for_timeout(int(step * 1000))
    return False
s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
BASE = f"http://localhost:{PORT}"
server = subprocess.Popen([sys.executable, os.path.join(HERE, "dl_dev_server.py"), str(PORT)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, YT_HOME_WARM="0", PYTHONUNBUFFERED="1"))
for _ in range(80):
    try: socket.create_connection(("127.0.0.1", PORT), .2).close(); break
    except OSError: time.sleep(.1)
def newpage(b, w=1366, h=800, touch=False):
    kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2) if touch else {}
    ctx = b.new_context(viewport={"width": w, "height": h}, accept_downloads=True, **kw)
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page(); pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    return pg
shot = lambda pg, n: pg.screenshot(path=os.path.join(args.shots, n + ".png")) if args.shots else None
GOOD = "aaaaaaaaaa1"; GOOD2 = "aaaaaaaaaa2"; GOOD3 = "aaaaaaaaaa3"; BAD = "aaaaaaaaaa7"
try:
  with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    A = newpage(b); PG[0] = A
    A.goto(f"{BASE}/#/results?q=lofi")
    check("result rows have a visible download button", wait(lambda: A.locator(".row .dl-btn, .card .dl-btn").count() >= 3, 20), A.locator(".dl-btn").count())
    shot(A, "dl-results")
    # --- one MP3 from a result row: menu -> progress -> file
    A.locator(".row .dl-btn, .card .dl-btn").first.click()
    check("download menu lists MP3, M4A and MP4 qualities", wait(lambda: all(t in A.inner_text(".menu") for t in ("MP3", "M4A", "1080p", "360p")), 3), A.inner_text(".menu") if A.locator(".menu").count() else "no menu")
    shot(A, "dl-menu")
    with A.expect_download(timeout=30000) as dl:
        A.click(".menu >> text=Audio · MP3")
        check("tray appears with a progress bar while preparing", wait(lambda: A.locator("#dlTray .dl-bar").count() >= 1, 6))
        seen = []
        for _ in range(12):
            w = A.evaluate("(() => { const i = document.querySelector('#dlTray .dl-bar i'); return i ? parseFloat(i.style.width) : null })()")
            if w is not None: seen.append(w)
            A.wait_for_timeout(120)
        shot(A, "dl-progress")
        check("progress moves upward", len(set(seen)) >= 2 and max(seen) > min(seen), seen)
    d = dl.value; path = d.path()
    check("browser received an .mp3 file", d.suggested_filename.endswith(".mp3"), d.suggested_filename)
    check("file has the bytes", os.path.getsize(path) > 1500, os.path.getsize(path))
    check("tray shows Ready for it", wait(lambda: "Ready" in A.inner_text("#dlTray"), 5), A.inner_text("#dlTray"))
    # --- error reporting
    A.evaluate(f"import('/assets/js/dl.js').then(m => m.startDownload({{items:[{{id:'{BAD}', title:'Broken one'}}], fmt:'mp3'}}))")
    check("a failing item shows a readable error", wait(lambda: "unavailable" in A.inner_text("#dlTray").lower(), 12), A.inner_text("#dlTray"))
    check("failed job offers Try again", A.locator("#dlTray >> text=Try again").count() >= 1)
    shot(A, "dl-error")
    A.evaluate("import('/assets/js/dl.js').then(m => m.startDownload({items:[{id:'bad id'}], fmt:'mp3'}))")
    check("non-YouTube id is refused with a message", wait(lambda: "nothing here can be downloaded" in A.inner_text("#toasts").lower(), 4), A.inner_text("#toasts"))
    # --- playlist / queue as zip, one failing track
    A.evaluate(f"import('/assets/js/state.js').then(s => {{ s.queue.add({{id:'{GOOD}', title:'One'}}); s.queue.add({{id:'{BAD}', title:'Two'}}); s.queue.add({{id:'{GOOD3}', title:'Three'}}); }})")
    A.keyboard.press("q")
    check("queue drawer has Download all", wait(lambda: A.locator("#queueDownload").is_visible(), 4))
    check("queue rows have download buttons", wait(lambda: A.locator("#queueBody .dl-btn").count() >= 2, 4), A.locator("#queueBody .dl-btn").count())
    A.click("#queueDownload")
    check("queue menu offers zip formats", wait(lambda: ".zip" in A.inner_text(".menu"), 3))
    with A.expect_download(timeout=40000) as dl2:
        A.click(".menu >> text=All as MP3")
    d2 = dl2.value
    z = zipfile.ZipFile(d2.path())
    names = z.namelist()
    check("queue arrives as one .zip", d2.suggested_filename.endswith(".zip"), d2.suggested_filename)
    check("zip holds the good tracks and a note about the failed one", any(n.startswith("01 - One") for n in names) and any("Three" in n for n in names) and "_not_downloaded.txt" in names, names)
    check("tray says how many were skipped", wait(lambda: "skipped" in A.inner_text("#dlTray"), 4), A.inner_text("#dlTray"))
    # --- watch page + player bar buttons
    A.goto(f"{BASE}/#/watch?v={GOOD2}")
    check("watch page has a Download button", wait(lambda: A.locator(".watch-actions >> text=Download").count() == 1, 10))
    check("player bar download button is enabled", wait(lambda: A.evaluate("!document.querySelector('#btnDownload').disabled"), 6))
    A.click("#btnDownload")
    check("player bar button opens the format menu", wait(lambda: "MP3" in A.inner_text(".menu"), 3))
    with A.expect_download(timeout=30000) as dl3:
        A.click(".menu >> text=720p")
    check("MP4 download delivers an .mp4", dl3.value.suggested_filename.endswith(".mp4"), dl3.value.suggested_filename)
    A.keyboard.press("Escape")
    check("no JS errors", not A.errors, A.errors[:3])

    # --- restart watchdog (the 'goes back to zero' bug)
    W = newpage(b); PG[0] = W
    W.goto(f"{BASE}/#/watch?v={GOOD2}")
    check("video plays", wait(lambda: W.evaluate("window.__yt && window.__yt.state === 1"), 10))
    W.evaluate("import('/assets/js/player.js').then(m => m.seekTo(14))")
    W.wait_for_timeout(6500)
    t0 = W.evaluate("__yt.getCurrentTime()")
    W.evaluate(f"__yt.pos = 0; __yt._go('{GOOD2}', 0, true)")          # YouTube silently restarts the video
    check("a silent restart is undone (back near where it was)", wait(lambda: W.evaluate("__yt.state === 1 && __yt.getCurrentTime() > 15"), 8), (t0, W.evaluate("__yt.getCurrentTime()")))
    # a deliberate seek to the start must NOT be undone
    W.evaluate("import('/assets/js/player.js').then(m => m.seekTo(0))")
    W.wait_for_timeout(3500)
    check("a deliberate seek to 0 stays at the start", W.evaluate("__yt.getCurrentTime()") < 8, W.evaluate("__yt.getCurrentTime()"))
    # reload mid-way remembers
    W.evaluate("import('/assets/js/player.js').then(m => m.seekTo(22))"); W.wait_for_timeout(1500)
    W.reload()
    check("reload resumes near the saved spot", wait(lambda: W.evaluate("window.__yt && __yt.vid && __yt.getCurrentTime() > 18"), 12), W.evaluate("window.__yt ? __yt.getCurrentTime() : -1"))
    # a song remembers too
    S = newpage(b); PG[0] = S
    S.goto(f"{BASE}/#/watch?v=mus00000001")
    wait(lambda: S.evaluate("window.__yt && __yt.state === 1"), 10)
    S.evaluate("import('/assets/js/player.js').then(m => m.seekTo(25))"); S.wait_for_timeout(1200)
    S.evaluate("document.querySelector('#btnPlay').click()"); S.wait_for_timeout(800)
    S.goto(f"{BASE}/#/"); S.wait_for_timeout(400)
    S.goto(f"{BASE}/#/watch?v=mus00000001")
    check("a song continues from where it was paused after navigating away", wait(lambda: S.evaluate("window.__yt && __yt.getCurrentTime() > 20"), 8), S.evaluate("__yt.getCurrentTime()"))

    # --- album page (music)
    A.goto(f"{BASE}/#/music/album/MPREb_record000001")
    check("album page has a Download button", wait(lambda: A.locator("#view .watch-actions >> text=Download").count() == 1, 12))
    A.click("#view .watch-actions >> text=Download")
    check("album download offers zip as MP3", wait(lambda: "All as MP3" in A.inner_text(".menu"), 3))
    A.keyboard.press("Escape")
    # --- phone
    M = newpage(b, 390, 780, touch=True); PG[0] = M
    M.goto(f"{BASE}/#/results?q=lofi")
    wait(lambda: M.locator(".dl-btn").count() >= 2, 20)
    M.locator(".dl-btn").first.tap(); M.wait_for_timeout(300); shot(M, "dl-mobile-menu")
    check("menu fits the phone screen", M.evaluate("(() => { const r = document.querySelector('.menu').getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight })()"))
    M.click(".menu >> text=Audio · MP3")
    M.wait_for_timeout(1500); shot(M, "dl-mobile-tray")
    check("tray visible on phone without sideways scroll", M.locator("#dlTray").is_visible() and M.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
    b.close()
finally:
    server.terminate()
print(f"\n{sum(res)}/{len(res)} checks passed"); sys.exit(0 if all(res) else 1)
