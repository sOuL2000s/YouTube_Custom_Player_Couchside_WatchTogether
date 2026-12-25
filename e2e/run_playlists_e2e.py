#!/usr/bin/env python3
"""
Playlists made from the queue, in a real (headless) Chrome against the real server (YouTube is stubbed: no internet needed).

    python e2e/run_playlists_e2e.py             # --headed / --chrome PATH / --shots DIR as in run_e2e.py
"""
import argparse, os, signal, socket, subprocess, sys, time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STUB = open(os.path.join(HERE, "yt_stub.js"), encoding="utf-8").read()
VID1, VID2, VID3 = "dQw4w9WgXcQ", "9bZkp7q19f0", "kJQP7kiw5Fk"

ap = argparse.ArgumentParser()
ap.add_argument("--headed", action="store_true")
ap.add_argument("--chrome", default=None)
ap.add_argument("--shots", default=None, help="directory for screenshots")
args = ap.parse_args()

results = []
def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))

def wait(fn, timeout=8.0, step=0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = fn()
            if last:
                return last
        except Exception as e:  # noqa
            last = e
        time.sleep(step)
    return False

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def start_server(port):
    env = dict(os.environ, PYTHONUNBUFFERED="1", YT_HOME_WARM="0")
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)

PORT = free_port()
BASE = f"http://localhost:{PORT}"
server = start_server(PORT)
for _ in range(50):
    try: socket.create_connection(("127.0.0.1", PORT), 0.2).close(); break
    except OSError: time.sleep(0.1)

CH_A, CH_B = 'UC' + 'a' * 22, 'UC' + 'b' * 22

def viewer(browser, name, width=1366, height=800, touch=False):
    kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2) if touch else {}
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"], **kw)
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

yt = lambda pg, expr: pg.evaluate(f"window.__yt.{expr}")
app = lambda pg, expr: pg.evaluate(f"window.__app.S.{expr}")
stored = lambda pg: pg.evaluate("JSON.parse(localStorage.getItem('ytp.playlists') || '[]').map(p => ({title: p.title, ids: p.items.map(i => i.id)}))")
qids = lambda pg: app(pg, "queue.map(q => q.id)")
shot = lambda pg, n: (pg.wait_for_timeout(400), pg.screenshot(path=os.path.join(args.shots, n))) if args.shots else None
if args.shots: os.makedirs(args.shots, exist_ok=True)
IDS = [VID1, VID2, VID3]

def fill_queue(pg, ids=IDS):
    pg.evaluate("""ids => import('/assets/js/state.js').then(m => { m.queue.clear(); m.queue.add(ids.map((id, i) => ({ id, title: 'Video number ' + (i + 1), channel: 'Chan', duration: 60 * (i + 1) }))); })""", ids)

def open_save(pg):
    if not pg.locator("#queueDrawer").is_visible(): pg.evaluate("import('/assets/js/controls.js').then(m => m.toggleQueue(true))")
    pg.click("#queueSave")
    pg.wait_for_selector("#modal .pls-form")

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
                                headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    print("Save the queue")
    a = viewer(browser, "A")
    a.goto(f"{BASE}/#/playlists"); a.wait_for_selector(".empty-state")
    check("no playlists yet: the page explains how to make one", "Save as playlist" in a.inner_text("#view"))
    a.click("#view .empty-state .btn")
    check("...and opens the queue; an empty queue offers nothing to save", a.locator("#queueDrawer").is_visible() and not a.locator("#queueSave").is_visible())
    fill_queue(a)
    check("a queue with videos offers 'Save as playlist'", wait(lambda: a.locator("#queueSave").is_visible()))
    shot(a, "1-queue.png")
    open_save(a)
    check("a name is suggested", a.input_value("#modal .field").startswith("Queue, "))
    check("nothing played yet: no such choice", a.locator("#modal .toggle").count() == 1)
    a.fill("#modal .field", "  Friday   <b>night</b> ")
    a.keyboard.press("Enter")
    check("Enter saves it with all videos in order", wait(lambda: stored(a) == [{"title": "Friday <b>night</b>", "ids": IDS}]), stored(a))
    check("the queue is left as it was", qids(a) == IDS)
    a.click(".toast .toast-action")
    check("the toast opens it", wait(lambda: a.locator(".pl-meta h1").count() and a.inner_text(".pl-meta h1") == "Friday <b>night</b>"))
    check("it lists every video and the total length", a.locator("#view .row").count() == 3 and "3 videos \u2022 6:00" in a.inner_text(".pl-meta"), a.inner_text(".pl-meta"))
    a.keyboard.press("Escape")
    shot(a, "2-playlist.png")

    print("Played videos, adding to an existing playlist, emptying the queue")
    a.evaluate("import('/assets/js/player.js').then(m => m.playQueueAt(0))")
    wait(lambda: app(a, "queue[0].played"))
    open_save(a)
    check("part of the queue was played: leaving those out is offered", a.locator("#modal .toggle").count() == 2)
    shot(a, "3-dialog.png")
    a.fill("#modal .field", "Rest"); a.locator("#modal .toggle input").nth(0).check(); a.locator("#modal .toggle input").nth(1).check()
    a.click("#modal button[type=submit]")
    check("only the videos up next are saved", wait(lambda: stored(a)[0] == {"title": "Rest", "ids": IDS[1:]}), stored(a))
    check("the queue was emptied on request", qids(a) == [])
    check("the video keeps playing", yt(a, "getPlayerState()") == 1)
    fill_queue(a); open_save(a)
    a.click("#modal .pls-list .menu-item:has-text('Rest')")
    check("adding to a playlist skips videos it already has", wait(lambda: stored(a)[0]["ids"] == [VID2, VID3, VID1]) and len(stored(a)) == 2, stored(a))
    check("...and says so", wait(lambda: "2 already there" in a.inner_text("#toasts")))
    fill_queue(a, [VID1, VID2, VID1]); open_save(a); a.keyboard.press("Escape")
    check("Escape cancels", not a.locator("#modal").is_visible() and len(stored(a)) == 2)

    print("Play")
    fill_queue(a, [])
    a.goto(f"{BASE}/#/playlists"); a.wait_for_selector(".card-playlist")
    check("the Playlists page shows both", a.locator(".card-playlist").count() == 2)
    shot(a, "4-all.png")
    a.click(".card-playlist .card-title:has-text('Friday')")
    a.wait_for_selector("#view .row")
    a.locator("#view .row .row-title").nth(1).click()
    check("clicking a row plays the playlist from there", wait(lambda: app(a, "current.id") == VID2 and app(a, "ctx.index") == 1 and app(a, "ctx.items.length") == 3 and VID2 in a.url), a.url)
    check("the playlist id stays out of the address", "my:" not in a.url and "my%3A" not in a.url and "list=" not in a.url, a.url)
    a.evaluate("import('/assets/js/player.js').then(m => m.playNext())")
    check("next goes to its next video", wait(lambda: app(a, "current.id") == VID3))
    a.wait_for_timeout(500)
    fill_queue(a)
    check("the watch page can save the queue too", wait(lambda: a.locator(".side-panel .link-btn:has-text('Save as playlist')").count() == 1))
    a.click(".side-panel .link-btn:has-text('Save as playlist')")
    check("...with the same dialog", a.locator("#modal .pls-form").is_visible() and a.locator(".side-panel[open]:has-text('Queue (3)')").count() == 1)
    a.keyboard.press("Escape"); fill_queue(a, [])

    print("Edit")
    a.goto(f"{BASE}/#/playlists"); a.click(".card-playlist .card-title:has-text('Friday')"); a.wait_for_selector("#view .row")
    a.locator("#view .row").nth(0).locator("[aria-label='Move down']").click()
    check("reorder", stored(a)[1]["ids"] == [VID2, VID1, VID3], stored(a))
    a.locator("#view .row").nth(0).locator("[aria-label='Remove']").click()
    check("remove a video", stored(a)[1]["ids"] == [VID1, VID3])
    a.locator(".toast:has-text('Removed') .toast-action").last.click()
    check("undo puts it back in place", wait(lambda: stored(a)[1]["ids"] == [VID2, VID1, VID3]))
    a.click(".pl-actions .btn:has-text('Edit')"); a.click(".menu-item:has-text('Rename')"); a.fill("#modal .field", "Weekend"); a.keyboard.press("Enter")
    check("rename", wait(lambda: stored(a)[1]["title"] == "Weekend" and a.inner_text(".pl-meta h1") == "Weekend"))
    a.click(".pl-actions .btn:has-text('Add to queue')")
    check("add the whole playlist to the queue", qids(a) == [VID2, VID1, VID3])
    b = a.context.new_page(); b.goto(f"{BASE}/#/playlists"); b.wait_for_selector(".card-playlist")
    a.click(".pl-actions .btn:has-text('Edit')"); a.click(".menu-item:has-text('Delete')")
    check("delete", wait(lambda: len(stored(a)) == 1 and a.url.endswith("#/playlists")))
    check("another open tab follows", wait(lambda: b.locator(".card-playlist").count() == 1))
    a.locator(".toast:has-text('deleted') .toast-action").click()
    check("undo brings it back", wait(lambda: [x["title"] for x in stored(a)] == ["Rest", "Weekend"]))
    b.close(); a.reload(); a.wait_for_selector(".card-playlist")
    check("playlists survive a reload", a.locator(".card-playlist").count() == 2)
    check("they are part of the backup file", a.evaluate("import('/assets/js/state.js').then(m => m.exportData().data['ytp.playlists'].length)") == 2)
    a.goto(f"{BASE}/#/playlists/nope")
    check("an unknown playlist shows a friendly page", wait(lambda: "does not exist" in a.inner_text("#view")))
    a.evaluate("() => { Storage.prototype.setItem = () => { throw new Error('quota'); }; }")
    open_save(a); a.keyboard.press("Enter")
    check("full storage is reported, not hidden", wait(lambda: "could not store" in a.inner_text("#toasts")))

    print("Shuffle all of an artist, then save it")
    c = viewer(browser, "Artist"); c.goto(f"{BASE}/#/music/artist/UCartist000000000000000A")
    c.click("button:has-text('Shuffle all')")
    check("Shuffle all plays the artist's songs", wait(lambda: c.evaluate("(window.__app.S.ctx || {items: []}).items.length") > 1), c.evaluate("JSON.stringify(window.__app.S.ctx)"))
    names = app(c, "ctx.items.map(i => i.id)")
    c.evaluate("import('/assets/js/controls.js').then(m => m.toggleQueue(true))")
    check("the queue itself is empty, yet the list can be saved", app(c, "queue.length") == 0 and wait(lambda: c.locator("#queueSave").is_visible()))
    open_save(c)
    check("the artist's name is suggested", c.input_value("#modal .field") == "Band", c.input_value("#modal .field"))
    check("only one source: no choice to make", c.locator("#modal input[type=radio]").count() == 0)
    c.keyboard.press("Enter")
    check("every song is saved, in the playing order", wait(lambda: stored(c) and stored(c)[0] == {"title": "Band", "ids": names}))
    c.evaluate("import('/assets/js/state.js').then(m => m.queue.add([{id: 'qqqqqqqqqqq', title: 'Queued one'}]))")
    open_save(c)
    check("with a queue as well there is a choice, starting with everything", c.locator("#modal input[type=radio]").count() == 3 and c.locator("#modal input[value=all]").is_checked())
    shot(c, "8-sources.png")
    c.check("#modal input[value=queue]")
    check("the suggested name follows the choice", c.input_value("#modal .field").startswith("Queue, "))
    c.check("#modal input[value=all]"); c.fill("#modal .field", "Both"); c.click("#modal button[type=submit]")
    check("everything = queue first, then the list", wait(lambda: stored(c)[0] == {"title": "Both", "ids": ["qqqqqqqqqqq"] + names}))
    c.keyboard.press("Escape"); c.click("button:has-text('Add all to playlist')"); c.wait_for_selector("#modal .pls-form"); c.fill("#modal .field", "Direct"); c.keyboard.press("Enter")
    check("the artist page can add all songs directly", wait(lambda: stored(c)[0]["title"] == "Direct" and sorted(stored(c)[0]["ids"]) == sorted(names)))
    c.locator("#view .row .card-more").first.click(); c.click(".menu-item:has-text('Add to playlist')"); c.wait_for_selector("#modal .pls-form")
    check("a single song can be added from its menu", c.locator("#modal .pls-list .menu-item").count() == 3); c.keyboard.press("Escape")
    c.goto(f"{BASE}/#/playlist?list=PLtest0000000000000000000000000001"); c.click(".pl-actions .btn:has-text('Add to playlist')"); c.fill("#modal .field", "From YouTube"); c.keyboard.press("Enter")
    total = c.evaluate("fetch('/api/playlist?list=PLtest0000000000000000000000000001&limit=100').then(r => r.json()).then(d => d.count - d.skipped)")      # private / deleted videos are left out
    check("a long YouTube playlist is saved completely, not just the loaded part", wait(lambda: stored(c)[0]["title"] == "From YouTube") and len(stored(c)[0]["ids"]) == total, (len(stored(c)[0]["ids"]), total))

    c.evaluate("""import('/assets/js/player.js').then(m => m.startPlaylist({ id: 'mu:artist:big', title: 'Big artist', items: Array.from({ length: 1000 }, (_, i) => ({ id: 'big' + String(i).padStart(8, '0'), title: 'Song ' + i, channel: 'Big artist', music: true })) }))""")
    c.wait_for_timeout(600); c.reload(); wait(lambda: app(c, "ctx.items.length") > 0)
    open_save(c); c.keyboard.press("Enter")
    check("1000 songs plus one queued: all saved, even after a reload", wait(lambda: stored(c)[0]["title"] == "Big artist") and len(stored(c)[0]["ids"]) == 1001, len(stored(c)[0]["ids"]))
    c.goto(f"{BASE}/#/playlists"); c.keyboard.press("Escape"); c.click(".card-title:has-text('Big artist')"); c.wait_for_selector("#view .row")
    ms = c.evaluate("import('/assets/js/state.js').then(m => { const t = performance.now(); m.playlists.moveItem(m.S.playlists[0].id, 0, 1); document.body.offsetHeight; return performance.now() - t; })")
    check("...and editing it stays quick", ms < 1500, ms); print(f"        (one move in a list of 1000: {ms:.0f} ms)")

    print("Merge, select, sort")
    d = viewer(browser, "Merger"); d.goto(f"{BASE}/#/playlists"); d.wait_for_selector(".empty-state")
    d.evaluate("""([a, b, c]) => import('/assets/js/state.js').then(m => { const v = (id, title, channel) => ({ id, title, channel });
      m.playlists.create('One', [v(a, 'Banana', 'Zed'), v(b, 'apple', 'Yan')]); m.playlists.create('Two', [v(b, 'apple', 'Yan'), v(c, 'Cherry', 'Abe')]); })""", IDS)
    d.click(".page-head .btn:has-text('Merge')")
    check("merging needs two playlists", d.locator("#modal button[type=submit]").is_disabled())
    d.check("#modal label:has-text('One') input"); d.check("#modal label:has-text('Two') input"); d.fill("#modal .field", "All"); d.check("#modal label:has-text('Delete') input"); shot(d, "9-merge.png"); d.click("#modal button[type=submit]")
    check("merge into a new playlist, duplicates once, originals gone", wait(lambda: [x["title"] for x in stored(d)] == ["All"]) and sorted(stored(d)[0]["ids"]) == sorted(IDS), stored(d))
    d.locator(".toast .toast-action").last.click()
    check("undo restores the originals", wait(lambda: [x["title"] for x in stored(d)] == ["Two", "One"] and d.url.endswith("#/playlists")), stored(d))
    d.click(".card-title:has-text('One')"); d.click(".pl-actions .btn:has-text('Edit')"); shot(d, "10-edit.png"); d.click(".menu-item:has-text('Merge other')"); d.check("#modal label:has-text('Two') input"); d.click("#modal button[type=submit]")
    check("merge into an existing playlist", wait(lambda: stored(d)[1]["ids"] == IDS) and len(stored(d)) == 2, stored(d))
    d.click(".pl-actions .btn:has-text('Edit')"); d.click(".menu-item:has-text('Sort by title')")
    check("sort by title ignores case", stored(d)[1]["ids"] == [VID2, VID1, VID3])
    d.locator(".toast:has-text('Sorted') .toast-action").click()
    check("undo the sort", stored(d)[1]["ids"] == IDS)
    d.locator("#view .row").nth(2).drag_to(d.locator("#view .row").nth(0))
    check("drag to reorder", wait(lambda: stored(d)[1]["ids"] == [VID3, VID1, VID2]), stored(d))
    d.locator("#view .row .row-title").nth(1).click(); wait(lambda: app(d, "current.id") == VID1)
    d.goto(f"{BASE}/#/playlists"); d.click(".card-title:has-text('One')")
    d.locator("#view .row").nth(1).locator("[aria-label='Remove']").click()
    d.evaluate("import('/assets/js/player.js').then(m => m.playNext())")
    check("removing the playing video goes on with the one after it", wait(lambda: app(d, "current.id") == VID2) and app(d, "ctx.items.length") == 2)
    d.locator(".toast:has-text('Removed') .toast-action").last.click()
    d.click(".pl-actions .btn:has-text('Select')"); d.locator("#view .row-title").nth(0).click(); d.locator("#view .pls-check").nth(1).click()
    check("select several (row or checkbox)", d.inner_text(".pls-bar strong") == "2 selected"); shot(d, "11-select.png")
    d.click(".pls-bar .btn:has-text('Add to playlist')"); d.fill("#modal .field", "Moved"); d.check("#modal label:has-text('move instead') input"); d.keyboard.press("Enter")
    check("move them to a new playlist", wait(lambda: stored(d)[0] == {"title": "Moved", "ids": [VID3, VID1]} and stored(d)[2]["ids"] == [VID2]), stored(d))
    d.click(".pls-bar .btn:has-text('Done')"); d.click(".pl-actions .btn:has-text('Edit')"); d.click(".menu-item:has-text('Duplicate')")
    check("duplicate", wait(lambda: stored(d)[0] == {"title": "One (2)", "ids": [VID2]}))
    d.goto(f"{BASE}/#/playlists"); d.click(".page-head .btn:has-text('New playlist')"); d.fill("#modal .field", "Empty one"); d.keyboard.press("Enter")
    check("an empty playlist can be made first and filled later", wait(lambda: stored(d)[0] == {"title": "Empty one", "ids": []}) and wait(lambda: "is empty" in d.inner_text("#view")))

    print("Rooms")
    r1 = viewer(browser, "Host"); r1.goto(f"{BASE}/#/watch?v={VID1}"); wait(lambda: yt(r1, "getPlayerState()") == 1)
    code = r1.evaluate("import('/assets/js/room.js').then(m => m.createRoom('Host')).then(() => import('/assets/js/room.js')).then(m => m.R.code)")
    r2 = viewer(browser, "Guest"); r2.goto(f"{BASE}/#/room/{code}")
    r2.evaluate("c => import('/assets/js/room.js').then(m => m.joinRoom(c, 'Guest'))", code)
    r1.evaluate("ids => import('/assets/js/state.js').then(m => m.queue.add(ids.map(id => ({ id, title: 'Room ' + id }))))", [VID2, VID3])
    check("the room queue reaches the guest", wait(lambda: qids(r2) == [VID2, VID3]))
    open_save(r2)
    check("in a room the dialog never offers to empty the shared queue", r2.locator("#modal .toggle").count() == 0)
    r2.fill("#modal .field", "From the room"); r2.keyboard.press("Enter")
    check("a guest can keep the room's queue as a playlist", wait(lambda: stored(r2) == [{"title": "From the room", "ids": [VID2, VID3]}]))
    check("the shared queue is untouched", qids(r1) == [VID2, VID3])
    r2.evaluate("import('/assets/js/state.js').then(m => { location.hash = '/playlists/' + m.S.playlists[0].id })")
    r2.wait_for_selector(".pl-actions"); r2.keyboard.press("Escape"); r2.click(".pl-actions .btn-primary")
    check("playing a playlist in a room plays it for everybody", wait(lambda: app(r1, "current.id") == VID2 and app(r2, "current.id") == VID2))
    r1.wait_for_timeout(800)
    check("...without an error for the others", "Couldn't load" not in r1.inner_text("#toasts"), r1.inner_text("#toasts"))

    print("Phone")
    m = viewer(browser, "Phone", 360, 740, touch=True); m.goto(f"{BASE}/#/playlists")
    fill_queue(m); m.evaluate("import('/assets/js/controls.js').then(m => m.toggleQueue(true))"); m.wait_for_selector("#queueSave", state="visible"); shot(m, "5-phone-queue.png")
    open_save(m); shot(m, "6-phone-dialog.png"); m.tap("#modal button[type=submit]"); m.wait_for_selector(".toast-action"); m.tap(".toast-action"); m.wait_for_selector(".pl-actions")
    m.evaluate("import('/assets/js/controls.js').then(m => m.toggleQueue(false))"); shot(m, "7-phone-playlist.png")
    check("phone: no sideways scrolling", m.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    for pg in (a, c, d, r1, r2, m): check(f"no JavaScript errors ({pg.vname})", not pg.errors, pg.errors[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
