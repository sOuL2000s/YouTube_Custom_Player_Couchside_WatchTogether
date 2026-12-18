"""Shared test rig for the in-browser torrent e2e scripts: a local WebRTC tracker, the real Couchside server with a fake torrent
index, a generated clip, and a seeder (a browser page running WebTorrent). Needs ffmpeg, node and `cd e2e && npm i bittorrent-tracker`.

    rig = Rig()                 # starts tracker + server; rig.base is the app's address
    ih = rig.seed(browser)      # a page that seeds "Demo Clip 2024" (mp4 + srt); returns the info hash
    ...
    rig.stop()
"""
import base64, os, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = ["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--disable-features=WebRtcHideLocalIpsWithMdns"]
SRT = b"1\n00:00:00,000 --> 00:00:30,000\nHello from the subtitles\n"

SEED_JS = """async ([tracker, clipB64, srtB64]) => {
  const { default: WebTorrent } = await import('/assets/vendor/webtorrent.min.js');
  const bin = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  const client = new WebTorrent({ tracker: { rtcConfig: { iceServers: [] } } });
  window.seedClient = client;
  const files = [new File([bin(clipB64)], 'Demo Clip 2024.mp4', { type: 'video/mp4' }), new File([bin(srtB64)], 'Demo Clip 2024.srt')];
  return await new Promise((res) => client.seed(files, { announce: [tracker], name: 'Demo Clip 2024' }, (t) => {
    let s = ''; const u8 = t.torrentFile; for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]);
    res({ hash: t.infoHash, torrent: btoa(s), total: t.length });
  }));
}"""


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_port(port, tries=150):
    for _ in range(tries):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); return True
        except OSError:
            time.sleep(0.2)
    return False


class Rig:
    def __init__(self):
        self.work = tempfile.mkdtemp()
        self.clip = os.path.join(self.work, "Demo Clip 2024.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=40", "-f", "lavfi", "-i", "sine=frequency=330:duration=40",
                        "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-c:a", "aac", "-movflags", "+faststart", self.clip], check=True)
        tport = free_port()
        self.tracker_url = f"ws://127.0.0.1:{tport}"
        self.tracker = subprocess.Popen(["node", os.path.join(HERE, "tracker.mjs"), str(tport)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        self.port = free_port()
        self.base = f"http://localhost:{self.port}"
        self.hash_file = os.path.join(self.work, "hash")
        self.torrent_file = os.path.join(self.work, "demo.torrent")
        self.server = subprocess.Popen([sys.executable, os.path.join(HERE, "torrent_dev_server.py"), str(self.port), self.hash_file, self.torrent_file, self.tracker_url],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        if not (wait_port(tport) and wait_port(self.port)):
            self.stop()
            raise SystemExit("rig did not start (did you run `npm i bittorrent-tracker` in e2e/ ?)")
        self.seeder_page = None
        self.hash = None

    def seed(self, browser):
        ctx = browser.new_context(viewport={"width": 800, "height": 600})
        pg = ctx.new_page()
        pg.goto(f"{self.base}/#/torrents")
        pg.wait_for_selector(".bt-hero")
        out = pg.evaluate(SEED_JS, [self.tracker_url, base64.b64encode(open(self.clip, "rb").read()).decode(), base64.b64encode(SRT).decode()])
        open(self.torrent_file, "wb").write(base64.b64decode(out["torrent"]))
        open(self.hash_file, "w").write(out["hash"])
        self.seeder_page, self.hash = pg, out["hash"]
        return out["hash"]

    def stop(self):
        for p in (getattr(self, "server", None), getattr(self, "tracker", None)):
            if p:
                p.terminate()
