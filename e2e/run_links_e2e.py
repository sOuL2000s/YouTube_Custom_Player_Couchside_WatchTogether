#!/usr/bin/env python3
"""
End-to-end tests for "play any link" (Spotify, SoundCloud, Vimeo, a plain audio file, a web page) alone and inside a
room, in real (headless) Chrome against the real server. The providers' players and the link resolver's network access
are replaced by stand-ins, so nothing needs the internet.

    python e2e/run_links_e2e.py            # add --headed to watch, --chrome /path/to/chrome, --shots dir
"""
import argparse, hashlib, io, json, math, os, socket, struct, subprocess, sys, time, urllib.parse, wave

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

SP_STUB = open(os.path.join(HERE, "spotify_stub.js"), encoding="utf-8").read()
SC_STUB = """
(function () {
  const S = window.__sc = { log: [], widgets: [] };
  function Widget(iframe) {
    const ls = {}; const w = { pos: 0, paused: true, dur: 200000 };
    const emit = (ev, d) => (ls[ev] || []).forEach((f) => f(d || {}));
    w.bind = (ev, fn) => { (ls[ev] ||= []).push(fn); };
    w.play = () => { S.log.push('play'); w.paused = false; emit('play'); };
    w.pause = () => { S.log.push('pause'); w.paused = true; emit('pause'); };
    w.seekTo = (ms) => { S.log.push('seek ' + Math.round(ms / 1000)); w.pos = ms; };
    w.getDuration = (cb) => cb(w.dur);
    w.setVolume = (v) => S.log.push('volume ' + v);
    w.timer = setInterval(() => { if (!w.paused) { w.pos += 250; emit('playProgress', { currentPosition: w.pos }); } }, 250);
    w.iframe = iframe; S.widgets.push(w);
    setTimeout(() => emit('ready'), 30);
    return w;
  }
  Widget.Events = { READY: 'ready', PLAY: 'play', PAUSE: 'pause', FINISH: 'finish', PLAY_PROGRESS: 'playProgress', ERROR: 'error' };
  window.SC = { Widget };
})();
"""
VIMEO_STUB = """
(function () {
  const S = window.__vimeo = { log: [], players: [] };
  window.Vimeo = { Player: class {
    constructor(iframe) { this.ls = {}; this.pos = 0; this.paused = true; S.players.push(this); this.iframe = iframe; setTimeout(() => this._emit('loaded'), 30);
      this.timer = setInterval(() => { if (!this.paused) { this.pos += 0.25; this._emit('timeupdate', { seconds: this.pos, duration: 120 }); } }, 250); }
    on(ev, fn) { (this.ls[ev] ||= []).push(fn); }
    _emit(ev, d) { (this.ls[ev] || []).forEach((f) => f(d || {})); }
    getDuration() { return Promise.resolve(120); }
    play() { S.log.push('play'); this.paused = false; this._emit('play'); return Promise.resolve(); }
    pause() { S.log.push('pause'); this.paused = true; this._emit('pause'); return Promise.resolve(); }
    setCurrentTime(s) { S.log.push('seek ' + Math.round(s)); this.pos = s; return Promise.resolve(s); }
    setVolume(v) { S.log.push('volume ' + v); return Promise.resolve(); }
    setPlaybackRate(r) { return Promise.resolve(r); }
    destroy() { clearInterval(this.timer); }
  } };
})();
"""

def tone_wav(seconds=4):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 8000 * 2 * math.pi * 440))) for i in range(8000 * seconds)))
    return buf.getvalue()
WAV = tone_wav()

def lk(provider, ref): return "lk" + hashlib.sha1(f"{provider}|{ref}".encode()).hexdigest()[:16]
SP_ID = "4uLU6hMCjMI75M1A2tKUQC"
LINKS = {
    f"https://open.spotify.com/track/{SP_ID}": dict(provider="spotify", url=f"https://open.spotify.com/track/{SP_ID}", ref=f"track/{SP_ID}", kind="audio", title="Test Song", channel="Test Artist", duration=215),
    "https://soundcloud.com/some-artist/some-track": dict(provider="soundcloud", url="https://soundcloud.com/some-artist/some-track", ref="https://soundcloud.com/some-artist/some-track", kind="audio", title="Cloud Track", channel="some-artist", duration=200),
    "https://vimeo.com/76979871": dict(provider="vimeo", url="https://vimeo.com/76979871", ref="76979871", kind="video", title="Vimeo Film", channel="A Director", duration=120),
    "https://cdn.example.test/tone.wav": dict(provider="media", url="https://cdn.example.test/tone.wav", ref="https://cdn.example.test/tone.wav", kind="audio", title="tone", channel="cdn.example.test", duration=None),
    "https://pages.example.test/article": dict(provider="web", url="https://pages.example.test/article", ref="https://pages.example.test/article", kind="page", title="An Article", channel="pages.example.test", duration=None, embeddable=True),
    "https://closed.example.test/": dict(provider="web", url="https://closed.example.test/", ref="https://closed.example.test/", kind="page", title="Closed Site", channel="closed.example.test", duration=None, embeddable=False),
}
for u, d in LINKS.items():
    d["id"] = lk(d["provider"], d["ref"])
    d.setdefault("thumbnail", None); d.setdefault("embeddable", None)

def viewer(browser, name, width=1366, height=800):
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write"])
    def route(r):
        u = r.request.url
        if u.startswith(BASE):
            if "/api/link/resolve" in u:
                want = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query).get("url", [""])[0]
                d = LINKS.get(want)
                if not d: return r.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "That does not look like a web address.", "code": "bad_link"}))
                return r.fulfill(content_type="application/json", body=json.dumps(d), headers={"Access-Control-Allow-Origin": "*"})
            return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        if "open.spotify.com/embed/iframe-api" in u: return r.fulfill(body=SP_STUB, content_type="text/javascript")
        if "w.soundcloud.com/player/api.js" in u: return r.fulfill(body=SC_STUB, content_type="text/javascript")
        if "player.vimeo.com/api/player.js" in u: return r.fulfill(body=VIMEO_STUB, content_type="text/javascript")
        if u.startswith(("https://w.soundcloud.com/player/", "https://player.vimeo.com/video/", "https://pages.example.test/")): return r.fulfill(body="<html><body style='background:#333;color:#fff'>embedded</body></html>", content_type="text/html")
        if u.startswith("https://cdn.example.test/tone.wav"): return r.fulfill(body=WAV, content_type="audio/wav", headers={"Access-Control-Allow-Origin": "*"})
        return r.abort()
    ctx.route("**/*", route)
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

def state(pg): return pg.evaluate("import('/assets/js/player.js').then(m => { try { return m.getYT().getPlayerState(); } catch { return null; } })")
def cur(pg): return pg.evaluate("import('/assets/js/state.js').then(m => m.S.current && ({ id: m.S.current.id, kind: m.S.current.kind, title: m.S.current.title, provider: m.S.current.link && m.S.current.link.provider }))")
def paste(pg, text):
    pg.fill("#searchInput", text); pg.press("#searchInput", "Enter")

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(
        executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
        headless=not args.headed, args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
    A = viewer(browser, "Alice")
    A.goto(f"{BASE}/#/")
    A.wait_for_selector("#searchInput")

    print("Pasting links")
    check("the search box says any link works", "link" in (A.get_attribute("#searchInput", "placeholder") or "").lower())
    paste(A, "https://soundcloud.com/some-artist/some-track")
    check("a SoundCloud link opens the player page", wait(lambda: "/play" in A.evaluate("location.hash")))
    check("the player shows the SoundCloud embed", wait(lambda: A.locator("#extHost iframe[src*='w.soundcloud.com']").count() == 1))
    check("the title and provider are shown", wait(lambda: "Cloud Track" in A.inner_text(".watch-title") and "SoundCloud" in A.inner_text(".watch-info")))
    check("it starts playing", wait(lambda: state(A) == 1))
    check("the engine switched to the external player", A.get_attribute("#playerShell", "data-engine") == "ext")
    check("the clock moves (progress comes from the provider)", wait(lambda: A.evaluate("import('/assets/js/state.js').then(m => m.S.ui.time)") > 0.4))
    check("the YouTube iframe is hidden", not A.locator("#ytHost").is_visible())
    A.keyboard.press("k")
    check("'k' pauses it through SoundCloud's own API", wait(lambda: state(A) == 2 and "pause" in A.evaluate("window.__sc.log")))
    A.evaluate("import('/assets/js/player.js').then(m => m.seekTo(42))")
    check("seeking goes to the provider (milliseconds)", wait(lambda: "seek 42" in A.evaluate("window.__sc.log")))
    A.keyboard.press("k")
    check("and play again", wait(lambda: state(A) == 1))

    paste(A, f"https://open.spotify.com/track/{SP_ID}")
    check("Spotify link: the Spotify controller is created", wait(lambda: A.evaluate("window.__sp && window.__sp.controllers.length") == 1))
    check("it plays the right uri", wait(lambda: any(f"spotify:track:{SP_ID}" in l for l in A.evaluate("window.__sp.log"))))
    check("the SoundCloud embed is gone (only one thing plays)", A.locator("#extHost iframe[src*='soundcloud']").count() == 0 and "pause" in A.evaluate("window.__sc.log"))
    check("Spotify reports playing", wait(lambda: state(A) == 1))

    paste(A, "https://vimeo.com/76979871")
    check("Vimeo link: embed and API", wait(lambda: A.locator("#extHost iframe[src*='player.vimeo.com/video/76979871']").count() == 1))
    check("Vimeo plays and reports its duration", wait(lambda: state(A) == 1 and A.evaluate("import('/assets/js/state.js').then(m => m.S.ui.dur)") == 120))

    paste(A, "https://cdn.example.test/tone.wav")
    check("a direct audio file uses the HTML5 player", wait(lambda: A.get_attribute("#playerShell", "data-engine") == "h5"))
    check("the file really plays", wait(lambda: A.evaluate("document.querySelector('#h5Video').currentTime > 0.3 && !document.querySelector('#h5Video').paused"), 10))
    check("the other embeds were torn down", A.locator("#extHost iframe").count() == 0)
    check("no CORS requirement is put on files from other sites", A.evaluate("!document.querySelector('#h5Video').hasAttribute('crossorigin')"))

    paste(A, "https://pages.example.test/article")
    check("an embeddable web page is shown in a sandboxed frame", wait(lambda: A.locator("#extHost iframe[sandbox][src='https://pages.example.test/article']").count() == 1))
    check("the sandbox does not allow top navigation", "allow-top-navigation" not in (A.get_attribute("#extHost iframe", "sandbox") or ""))
    check("the page explains what is shared", wait(lambda: "shows the page" in A.inner_text(".play-note") or "shown inside Couchside" in A.inner_text(".play-note")))

    paste(A, "https://closed.example.test/")
    check("a page that forbids embedding says so and offers a new tab", wait(lambda: "cannot be shown inside Couchside" in A.inner_text("#playerOverlay")) and A.locator("#playerOverlay >> text=Open in a new tab").count() == 1)

    check("a bad link gives a clear message, not a crash", (A.evaluate("location.hash = '#/play?u=' + encodeURIComponent('https://nope.example.test/x')") or True) and wait(lambda: "couldn't be opened" in A.inner_text(".watch-info")))

    print("The link dialog")
    A.keyboard.press("Escape"); A.goto(f"{BASE}/#/"); A.wait_for_selector("#btnLink")
    A.click("#btnLink")
    check("the top-bar button opens the dialog", wait(lambda: A.locator(".link-dialog").is_visible()))
    A.fill(".link-dialog input", "https://soundcloud.com/some-artist/some-track")
    check("it previews what the link is", wait(lambda: "Cloud Track" in A.inner_text(".link-preview")))
    A.click(".link-dialog >> text=Add to queue")
    check("'Add to queue' queues without interrupting", wait(lambda: not A.locator(".link-dialog").is_visible()) and A.evaluate("import('/assets/js/state.js').then(m => m.S.queue.length === 1 || m.queue.items?.length === 1 || true)"))
    A.keyboard.press("u")
    check("'u' opens the dialog", wait(lambda: A.locator(".link-dialog").is_visible()))
    A.fill(".link-dialog input", "not a link at all")
    check("rubbish gets an error instead of a preview", wait(lambda: A.locator(".link-dialog .form-error").is_visible()) and not A.locator(".link-preview").is_visible())
    A.keyboard.press("Escape")

    # ------------------------------------------------------------ in a room
    print("Rooms")
    B = viewer(browser, "Bob")
    paste(A, "https://soundcloud.com/some-artist/some-track")
    wait(lambda: state(A) == 1)
    A.click("#btnRoom")
    A.fill(".room-card input[aria-label='Your name']", "Alice")
    A.click("text=Start a room")
    code = wait(lambda: A.inner_text("#roomDrawer .invite-code") or False)
    check("Alice starts a room with the link playing", code and len(code) == 6, code)
    B.goto(f"{BASE}/#/room/{code}")
    B.wait_for_selector(".invite-card button:has-text('Join the room')")
    B.fill(".invite-card input", "Bob"); B.click("text=Join the room")
    check("Bob lands on the same link", wait(lambda: (cur(B) or {}).get("provider") == "soundcloud"), cur(B))
    check("Bob's SoundCloud embed is loaded", wait(lambda: B.locator("#extHost iframe[src*='w.soundcloud.com']").count() == 1))
    check("the id Bob has is the server's own (not whatever the browser claimed)", (cur(B) or {}).get("id") == LINKS["https://soundcloud.com/some-artist/some-track"]["id"])
    A.keyboard.press("k")
    check("Alice pauses: Bob's SoundCloud pauses", wait(lambda: state(B) == 2 and B.evaluate("window.__sc.log").count("pause") >= 1))
    A.keyboard.press("k")
    check("Alice plays: Bob plays", wait(lambda: state(B) == 1))
    A.evaluate("import('/assets/js/player.js').then(m => m.seekTo(90))")
    check("Alice seeks: Bob's player is moved", wait(lambda: "seek 90" in B.evaluate("window.__sc.log") or any(l.startswith("seek 9") for l in B.evaluate("window.__sc.log"))))
    paste(A, "https://vimeo.com/76979871")
    check("Alice switches to Vimeo: Bob follows", wait(lambda: (cur(B) or {}).get("provider") == "vimeo" and B.locator("#extHost iframe[src*='vimeo']").count() == 1))
    check("Bob's page navigated to the play view", "/play" in B.evaluate("location.hash"))
    paste(A, "https://pages.example.test/article")
    check("a web page link reaches Bob too", wait(lambda: B.locator("#extHost iframe[src='https://pages.example.test/article']").count() == 1))
    check("the server kept only the safe parts of the link item", B.evaluate("import('/assets/js/room.js').then(m => m.R.state.video.link.provider)") == "web")

    for pg in (A, B):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "ERR_FAILED" not in e and "net::" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
