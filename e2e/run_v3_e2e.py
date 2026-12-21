#!/usr/bin/env python3
"""v3 features with in-browser torrents (a seeder page + local WebRTC tracker): resume after reload, torrent controls, library,
save-to-device, zip download, and phone layout. Usage: python e2e/run_v3_e2e.py [--shots DIR]"""
import os as _os; _os.environ.setdefault("TORRENT_ENGINE", "off")   # these suites test the in-browser engine; the server engine has run_discover_e2e.py
import argparse, io, os, socket, subprocess, sys, tempfile, time, zipfile
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser(); ap.add_argument("--shots", default=None); args = ap.parse_args()
if args.shots: os.makedirs(args.shots, exist_ok=True)
results = []
def check(name, ok, detail=""):
    results.append(bool(ok)); print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))
PUMP = [None]
def wait(fn, timeout=10.0, step=0.15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v: return v
        except Exception: pass
        PUMP[0].wait_for_timeout(int(step * 1000))
    return False
from torrent_rig import Rig, FLAGS
rig = Rig()
BASE = rig.base
IH = None

def page(browser, w=1366, h=800, mobile=False):
    ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=mobile, has_touch=mobile, accept_downloads=True)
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
vid = lambda pg, expr: pg.evaluate(f"(() => {{ const v = document.querySelector('#h5Video'); return {expr}; }})()")
shot = lambda pg, n: pg.screenshot(path=os.path.join(args.shots, n + ".png")) if args.shots else None

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=FLAGS)
    IH = rig.seed(browser)
    A = page(browser); PUMP[0] = A
    A.goto(f"{BASE}/#/torrents/watch/{IH}/0")
    check("torrent plays", wait(lambda: vid(A, "v.currentTime") > 1, 60))
    check("on-video controls are present", A.locator("#h5Ctl").count() == 1)
    A.mouse.move(400, 300); A.mouse.move(420, 320)
    check("controls appear on mouse move", wait(lambda: "show" in (A.get_attribute("#h5Ctl", "class") or ""), 3))
    shot(A, "desktop-controls")
    box = A.locator("#h5Ctl .h5-seek").bounding_box()
    A.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] / 2)
    check("clicking the control-bar seek jumps there", wait(lambda: 12 < vid(A, "v.currentTime") < 30, 30), vid(A, "v.currentTime"))
    A.keyboard.press("k")
    check("paused", wait(lambda: vid(A, "v.paused"), 5))
    pos = vid(A, "v.currentTime")
    A.wait_for_timeout(800)
    A.reload()
    check("after reload the torrent comes back at the paused spot (not 0)", wait(lambda: vid(A, "v.currentTime") > max(5, pos - 6), 60), (pos, vid(A, "v.currentTime")))
    prog = A.evaluate("JSON.stringify(JSON.parse(localStorage.getItem('ytp.progress')||'{}'))")
    check("progress store has an entry", len(prog) > 10, prog)
    # seek-then-hard-reload without pause must also persist
    A.evaluate("import('/assets/js/player.js').then(m => m.seekTo(20))")
    A.wait_for_timeout(1500)
    A.evaluate("location.reload()")
    check("seek then reload resumes near the seek point", wait(lambda: 14 < vid(A, "v.currentTime") < 36, 60), vid(A, "v.currentTime"))
    # library
    A.goto(f"{BASE}/#/torrents/library")
    check("library shows Continue entry", wait(lambda: A.locator("#view .bt-hist-row, #view .row, #view .bt-row").count() >= 1 and "Demo Clip" in A.inner_text("#view"), 15), A.inner_text("#view")[:200])
    shot(A, "desktop-library")
    # files page
    A.goto(f"{BASE}/#/torrents/t/{IH}")
    check("files page lists files with checkboxes", wait(lambda: A.locator(".bt-file input[type=checkbox]").count() >= 2, 40))
    shot(A, "desktop-files")
    # zip, built on the device
    A.evaluate("import('/assets/js/tapi.js').then(T => T.wantAll('%s', [], true))" % IH)
    data = A.evaluate("""async (ih) => { const T = await import('/assets/js/tapi.js'); const u = await T.zipUrl(ih, [0, 1], 'demo'); const r = await fetch(u); const b = new Uint8Array(await r.arrayBuffer()); return {s:r.status, n:b.length, arr:Array.from(b)}; }""", IH)
    ok = False
    try:
        z = zipfile.ZipFile(io.BytesIO(bytes(data["arr"]))); ok = z.testzip() is None and len(z.namelist()) == 2
        names = z.namelist()
    except Exception as e: names = str(e)
    check("the device builds a valid zip with 2 files", ok, (data["s"], data["n"], names))
    # save to device (headless Chrome has no picker without a click, so this takes the plain-download route)
    r = A.evaluate("""async (ih) => { const D = await import('/assets/js/devdl.js'); try { const j = await D.saveFile({hash: ih, file: 0, name: 'clip.mp4', size: 592121}); await new Promise(r=>setTimeout(r,300)); return 'ok'; } catch (e) { return 'threw: ' + e; } }""", IH)
    check("devdl.saveFile runs without throwing", r == "ok", r)
    A.wait_for_timeout(500)
    check("no JS errors (desktop)", not A.errors, A.errors[:3])

    # ---- phone
    M = page(browser, 390, 780, mobile=True); PUMP[0] = M
    M.goto(f"{BASE}/#/torrents"); M.wait_for_selector(".bt-hero")
    shot(M, "mobile-start")
    hw = M.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    check("no horizontal overflow on the phone start page", hw, M.evaluate("document.documentElement.scrollWidth"))
    M.click("#btnSearchM")
    check("mobile search opens", wait(lambda: M.evaluate("document.body.classList.contains('search-open')"), 3))
    shot(M, "mobile-search-open")
    M.fill("#searchInput", "demo clip"); M.keyboard.press("Enter")
    check("search bar minimizes after searching", wait(lambda: not M.evaluate("document.body.classList.contains('search-open')"), 5))
    check("header icons are visible after search", M.locator("#btnRoom").is_visible() and M.locator("#btnMenu").is_visible())
    check("results appear", wait(lambda: M.locator(".bt-row").count() == 1, 20))
    shot(M, "mobile-results")
    check("no horizontal overflow on results", M.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
    M.click("#btnSearchM"); M.click("#searchBack")
    check("back button closes search", wait(lambda: not M.evaluate("document.body.classList.contains('search-open')"), 3))
    M.goto(f"{BASE}/#/torrents/watch/{IH}/0")
    check("phone torrent plays", wait(lambda: vid(M, "v.currentTime") > 1, 60))
    M.tap("#h5Video") if False else M.mouse.click(190, 120)
    M.wait_for_timeout(500); shot(M, "mobile-watch")
    check("no horizontal overflow on watch", M.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"))
    M.click("#btnMenu"); M.wait_for_timeout(400); shot(M, "mobile-sidebar")
    check("sidebar has theme/help/backup", M.locator("#navTheme").is_visible() and M.locator("#navBackup").is_visible())
    M.click("#navBackup"); check("backup dialog opens", wait(lambda: M.locator("#modal .data-card").count() == 1, 3)); shot(M, "mobile-backup")
    check("no JS errors (mobile)", not M.errors, M.errors[:3])
    browser.close()
finally:
    rig.stop()
print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
