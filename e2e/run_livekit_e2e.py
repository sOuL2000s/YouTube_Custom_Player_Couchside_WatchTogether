#!/usr/bin/env python3
"""
End-to-end test of the LiveKit voice path (the fix for calls that fail behind NATs / firewalls), in real headless Chrome
against the real server configured with LIVEKIT_* variables.

There is no LiveKit server in the test environment, so the browser library is replaced by a stand-in that records what
the app asks of it and can "receive" a participant's audio. What this proves: the server hands out a correct signed
join token, the app connects to the configured wss:// address with it, publishes / unpublishes the microphone when you
mute / unmute, plays a remote participant's audio, shows the connection test, and disconnects when you leave.
What it cannot prove: that a real LiveKit server accepts the token and relays the media (see the README checklist).

    python e2e/run_livekit_e2e.py            # add --headed to watch, --chrome /path/to/chrome
"""
import argparse, base64, hashlib, hmac, json, os, socket, subprocess, sys, time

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
                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=dict(os.environ, PYTHONUNBUFFERED="1", LIVEKIT_URL="https://lk.example.test", LIVEKIT_API_KEY="APItestkey", LIVEKIT_API_SECRET="s3cret-for-tests-only-0123456789abcdef"))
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

def viewer(browser, name, width=1366, height=800, touch=False, screen=True):
    kw = dict(is_mobile=True, has_touch=True, device_scale_factor=2) if touch else {}
    ctx = browser.new_context(viewport={"width": width, "height": height}, permissions=["clipboard-read", "clipboard-write", "camera", "microphone"], **kw)
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    if screen: ctx.add_init_script(DISPLAY_STUB)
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

STUB_LK = """
(function () {
  const S = window.__lk = { connects: [], published: [], unpublished: [], disconnects: 0, rooms: [] };
  class Room {
    constructor(opts) { this.opts = opts; this.ls = {}; this.remoteParticipants = new Map(); S.rooms.push(this);
      this.localParticipant = {
        publishTrack: async (t, o) => { S.published.push({ kind: t.kind, name: o && o.name, source: o && o.source }); },
        unpublishTrack: async (t) => { S.unpublished.push(t.kind); },
      }; }
    on(ev, fn) { (this.ls[ev] ||= []).push(fn); return this; }
    emit(ev, ...a) { (this.ls[ev] || []).forEach((f) => f(...a)); }
    async connect(url, token, opts) { S.connects.push({ url, token, opts }); await new Promise((r) => setTimeout(r, 30)); }
    disconnect() { S.disconnects++; }
    // test helper: a remote person starts talking
    _talk(identity) {
      const ac = new AudioContext(); const o = ac.createOscillator(); const d = ac.createMediaStreamDestination(); o.connect(d); o.start();
      const mst = d.stream.getAudioTracks()[0];
      const p = { identity, trackPublications: new Map() };
      this.remoteParticipants.set(identity, p);
      const pub = { trackSid: 'TR_' + identity, source: 'microphone' };
      this.emit('participantConnected', p);
      this.emit('trackSubscribed', { kind: 'audio', mediaStreamTrack: mst }, pub, p);
    }
  }
  window.LivekitClient = {
    Room,
    Track: { Source: { Microphone: 'microphone', Camera: 'camera', ScreenShare: 'screen_share', ScreenShareAudio: 'screen_share_audio' } },
    RoomEvent: { TrackSubscribed: 'trackSubscribed', TrackUnsubscribed: 'trackUnsubscribed', ParticipantDisconnected: 'participantDisconnected', ParticipantConnected: 'participantConnected',
      Reconnecting: 'reconnecting', Reconnected: 'reconnected', Disconnected: 'disconnected', MediaDevicesError: 'mediaDevicesError' },
  };
})();
"""

def b64d(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def viewer(browser, name):
    ctx = browser.new_context(viewport={"width": 1366, "height": 800}, permissions=["camera", "microphone"])
    def route(r):
        u = r.request.url
        if u.startswith(BASE): return r.continue_()
        if "youtube.com/iframe_api" in u: return r.fulfill(body=STUB, content_type="text/javascript")
        return r.abort()
    ctx.route("**/*", route)
    ctx.add_init_script(STUB_LK)
    pg = ctx.new_page()
    pg.errors = []
    pg.on("pageerror", lambda e: pg.errors.append(str(e)))
    pg.on("console", lambda m: pg.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.vname = name
    return pg

try:
  with sync_playwright() as p:
    browser = p.chromium.launch(
        executable_path=args.chrome or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None),
        headless=not args.headed,
        args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
    A = viewer(browser, "Alice")
    code = start_room(A, "Alice")
    check("Alice starts a room", code and len(code) == 6, code)
    ice = A.evaluate("fetch('/api/room/ice').then(r => r.json())") if False else None
    check("the server announces the LiveKit engine", A.evaluate("import('/assets/js/room.js').then(m => m.iceServers().then(() => m.voiceEngine()))") == "livekit")
    check("nothing connects to the call server while nobody talks", A.evaluate("window.__lk.connects.length") == 0)

    A.click("#btnMic")
    check("turning the microphone on connects to LiveKit", wait(lambda: A.evaluate("window.__lk.connects.length") == 1))
    c = A.evaluate("window.__lk.connects[0]")
    check("it connects to the configured server, upgraded to wss", c["url"] == "wss://lk.example.test", c["url"])
    h_, pl, sig = c["token"].split(".")
    mid = mem(A)
    claims = json.loads(b64d(pl))
    check("the join token is a correctly signed HS256 JWT", hmac.compare_digest(base64.urlsafe_b64encode(hmac.new(b"s3cret-for-tests-only-0123456789abcdef", f"{h_}.{pl}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode(), sig))
    check("its identity is the member id and issuer is the API key", claims.get("sub") == mid and claims.get("iss") == "APItestkey", str(claims))
    vg = claims.get("video", {})
    check("it can join only this room, and only publish / subscribe", vg.get("room") == f"couchside-{code}" and vg.get("roomJoin") and vg.get("canPublish") and vg.get("canSubscribe") and not vg.get("roomAdmin") and not vg.get("canPublishData"), str(vg))
    check("it expires within hours, not never", 300 <= claims["exp"] - claims["nbf"] <= 86400)
    check("the microphone is published once", wait(lambda: [x["name"] for x in A.evaluate("window.__lk.published")] == ["mic"]))
    A.click("#btnMic")
    check("muting unpublishes the track", wait(lambda: A.evaluate("window.__lk.unpublished") == ["audio"]))
    A.click("#btnMic")
    check("unmuting publishes again over the same connection", wait(lambda: len(A.evaluate("window.__lk.published")) == 2) and A.evaluate("window.__lk.connects.length") == 1)

    A.evaluate("window.__lk.rooms[0]._talk(%s)" % json.dumps("abcdef0123"))
    check("a remote participant's audio is played", wait(lambda: A.evaluate("[...document.querySelectorAll('#callAudio audio')].some(a => a.srcObject && a.srcObject.getAudioTracks().some(t => t.readyState === 'live'))")))

    A.click("#btnCallSettings")
    check("the settings panel has a connection test", wait(lambda: A.locator("button:has-text('Test my connection')").is_visible()))
    A.click("button:has-text('Test my connection')")
    check("the test reports without opening a second connection", wait(lambda: A.locator(".test-out .diag-row").count() >= 1) and A.evaluate("window.__lk.connects.length") == 1, A.inner_text(".test-out"))

    A.click("#btnRoom")
    A.evaluate("import('/assets/js/room.js').then(m => m.leaveRoom())")
    check("leaving the room disconnects from LiveKit", wait(lambda: A.evaluate("window.__lk.disconnects") >= 1))

    for pg in (A,):
        errs = [e for e in pg.errors if "ERR_CONNECTION" not in e and "EventSource" not in e and "ERR_FAILED" not in e and "net::" not in e]
        check(f"no JavaScript errors ({pg.vname})", not errs, errs[:3])
    browser.close()
finally:
    server.terminate()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
sys.exit(1 if bad else 0)
