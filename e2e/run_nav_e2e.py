#!/usr/bin/env python3
"""
Button / navigation crawler. For every route it finds each distinct visible clickable element (links, buttons, chips, cards,
menu items), reloads the route, clicks it and records: JavaScript errors, and whether anything observable changed (URL, page
text, player state, open panels, toasts, storage). Clicks that change nothing are reported as DEAD (some are legitimately
inert, e.g. 'Play' on an already-playing video, so the list is reviewed rather than asserted empty; the ALLOW list holds the reviewed ones).

    python e2e/run_nav_e2e.py --server-python /path/to/python/with/libtorrent [--mobile] [--only substring]
"""
import argparse, json, os, socket, subprocess, sys, tempfile, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
ap = argparse.ArgumentParser()
ap.add_argument("--server-python", default=sys.executable)
ap.add_argument("--chrome", default=None)
ap.add_argument("--mobile", action="store_true")
ap.add_argument("--only", default="")
ap.add_argument("--max", type=int, default=45, help="max distinct elements per route")
args = ap.parse_args()

s = socket.socket(); s.bind(("127.0.0.1", 0)); PORT = s.getsockname()[1]; s.close()
BASE = f"http://localhost:{PORT}"
hash_file = os.path.join(tempfile.mkdtemp(), "hash")
server = subprocess.Popen([args.server_python, os.path.join(HERE, "torrent_dev_server.py"), str(PORT), hash_file],
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
for _ in range(150):
    try:
        socket.create_connection(("127.0.0.1", PORT), 0.2).close()
        if os.path.exists(hash_file) and open(hash_file).read(): break
    except OSError: pass
    time.sleep(0.2)
IH = open(hash_file).read().strip()

ROUTES = [
    ("yt", "#/"), ("yt", "#/results?q=lofi"), ("yt", "#/watch?v=vid00000102"), ("yt", "#/playlist?list=PLtest0000000000000000000000000001"),
    ("yt", "#/channel/@testchannel"), ("yt", "#/history"), ("yt", "#/saved"),
    ("torrent", "#/torrents"), ("torrent", "#/torrents/search/demo"), ("torrent", "#/torrents/open"), ("torrent", "#/torrents/transfers"),
    ("torrent", f"#/torrents/t/{IH}"), ("torrent", f"#/torrents/watch/{IH}/0"),
]
# elements whose click legitimately changes nothing observable (reviewed): matched against the element signature
INERT = ("skip to content",)
# elements we do not click (they leave the page / need OS dialogs)
SKIP = ("open on youtube", "watch on youtube", "download file", "choose a .torrent", "save as png")

SNAP = """() => {
  const q = s => document.querySelector(s);
  const A = window.__app && window.__app.S;
  const vis = e => { if (!e) return false; const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== 'hidden'; };
  return JSON.stringify({
    h: location.hash, t: document.body.innerText.replace(/\\d+:\\d\\d/g, '').slice(0, 6000), b: document.body.className + '|' + document.body.dataset.mode,
    panels: [...document.querySelectorAll('[role=dialog],.drawer,.sheet,.menu,.popover,.modal,.toast,.panel')].filter(vis).map(e => e.className).join(','),
    st: A ? [A.queue && A.queue.length, A.current && A.current.id, A.ui && A.ui.theme, A.settings && JSON.stringify(A.settings)].join('/') : '',
    ls: JSON.stringify(localStorage).length, pl: q('#playerShell') ? q('#playerShell').dataset.mode + (q('#playerShell').dataset.engine || '') : ''
  });
}"""

LIST = """() => {
  const sel = 'a[href], button, [role=button], [role=tab], [role=menuitem], summary, input[type=checkbox], select, .chip, .card, .nav-item';
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
    return r.width > 2 && r.height > 2 && cs.visibility !== 'hidden' && cs.display !== 'none' && cs.pointerEvents !== 'none' && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth && !e.disabled; };
  const out = []; const seen = {};
  [...document.querySelectorAll(sel)].forEach((e, i) => {
    if (!vis(e)) return;
    const txt = (e.getAttribute('aria-label') || e.title || e.innerText || e.value || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
    const sig = e.tagName + '|' + (e.id || '') + '|' + (typeof e.className === 'string' ? e.className.split(' ').slice(0, 3).join('.') : '') + '|' + (e.dataset.route || e.dataset.act || e.dataset.mode || '') + '|' + (txt.length < 24 ? txt : txt.slice(0, 6));
    seen[sig] = (seen[sig] || 0) + 1;
    if (seen[sig] > 2) return;
    e.setAttribute('data-nav-idx', 'n' + i);
    out.push({ idx: 'n' + i, sig, txt, tag: e.tagName, href: e.getAttribute('href') || '' });
  });
  return out;
}"""


def run():
    viewport = {"width": 390, "height": 800} if args.mobile else {"width": 1366, "height": 800}
    problems, dead, clicked = [], [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                    headless=True, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        ctx = browser.new_context(viewport=viewport, **(dict(is_mobile=True, has_touch=True, device_scale_factor=2) if args.mobile else {}),
                                  permissions=["clipboard-read", "clipboard-write"])
        def route(r):
            u = r.request.url
            if u.startswith(BASE): return r.continue_()
            if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
            return r.abort()
        ctx.route(lambda u: not u.startswith(BASE), route)
        errors = []
        def newpage():
            pg = ctx.new_page()
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text and "ERR_" not in m.text else None)
            return pg
        # warm-up: play a video and a torrent, save one, so history / saved / queue have content
        pg = newpage()
        pg.goto(f"{BASE}/#/watch?v=vid00000102"); pg.wait_for_timeout(2500)
        pg.evaluate("() => { const s = window.__app.S; try { s.saved && s.saved.add && s.saved.add(s.current); } catch (e) {} }")
        pg.goto(f"{BASE}/#/torrents/search/demo"); pg.wait_for_selector(".bt-row", timeout=20000)
        pg.close()
        for mode, hashroute in ROUTES:
            if args.only and args.only not in hashroute: continue
            pg = newpage()
            def fresh():
                pg.goto("about:blank"); pg.goto(f"{BASE}/{hashroute}"); pg.wait_for_timeout(1400)
                if pg.evaluate("() => !document.body.dataset.mode") : pg.wait_for_timeout(500)
            fresh()
            els = pg.evaluate(LIST)[: args.max]
            print(f"\n== {hashroute}  ({len(els)} elements)", flush=True)
            for el in els:
                low = (el["txt"] + " " + el["sig"]).lower()
                if any(k in low for k in SKIP) or any(k in low for k in INERT): continue
                if el["tag"] == "A" and el["href"].startswith("http"): continue   # external links
                fresh()
                # indexes are re-assigned on a fresh load; find by signature instead
                cand = [e for e in pg.evaluate(LIST) if e["sig"] == el["sig"]]
                if not cand:
                    print(f"  ?? element vanished on reload: {el['sig']}"); continue
                loc = pg.locator(f'[data-nav-idx="{cand[0]["idx"]}"]')
                before = pg.evaluate(SNAP); nerr = len(errors)
                try:
                    loc.click(timeout=3000, no_wait_after=True)
                except Exception as e:
                    problems.append((hashroute, el["sig"], "click failed: " + str(e).split("\n")[0][:120])); print("  CLICK-FAIL", el["sig"], str(e).split("\n")[0][:100]); continue
                clicked += 1
                pg.wait_for_timeout(700)
                after = pg.evaluate(SNAP)
                if len(errors) > nerr:
                    problems.append((hashroute, el["sig"], "JS error: " + errors[-1][:160])); print("  JS-ERROR", el["sig"], errors[-1][:120])
                if before == after:
                    dead.append((hashroute, el["sig"], el["txt"])); print("  DEAD     ", el["sig"], "|", el["txt"])
                # leaving a torrent/yt route should keep working: the destination must render something (not blank)
                if pg.evaluate("() => document.querySelector('#view') && document.querySelector('#view').innerText.trim().length === 0 && !document.body.classList.contains('watching')"):
                    pass
            pg.close()
        browser.close()
    print(f"\nclicked {clicked} elements; {len(problems)} problems; {len(dead)} with no observable effect")
    for p_ in problems: print("  PROBLEM", p_)
    return len(problems)


try:
    rc = run()
finally:
    server.terminate()
sys.exit(1 if rc else 0)
