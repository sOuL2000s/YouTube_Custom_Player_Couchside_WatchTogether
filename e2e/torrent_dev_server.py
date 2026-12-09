"""Test rig for the torrent features: the real Couchside server with a real libtorrent engine, a local seeder holding
a small video, and a fake torrent index (apibay-style JSON) that lists it. No internet needed.

    python e2e/torrent_dev_server.py PORT HASH_FILE
Needs libtorrent and ffmpeg."""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
sys.path.insert(0, os.path.join(ROOT, "backend", "tests"))
import libtorrent as lt  # noqa: E402

PORT = int(sys.argv[1])
HASH_FILE = sys.argv[2]
SEED_PORT = 46555
work = tempfile.mkdtemp()
pack = os.path.join(work, "Demo Clip 2024")
os.makedirs(pack)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=15:duration=40", "-f", "lavfi",
                "-i", "sine=frequency=330:duration=40", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-c:a", "aac",
                "-movflags", "+faststart", os.path.join(pack, "Demo Clip 2024.mp4")], check=True)
with open(os.path.join(pack, "Demo Clip 2024.srt"), "w") as fh:
    fh.write("1\n00:00:00,000 --> 00:00:30,000\nHello from the subtitles\n")
fs = lt.file_storage()
lt.add_files(fs, pack)
ct = lt.create_torrent(fs, piece_size=32768)
lt.set_piece_hashes(ct, work)
ti = lt.torrent_info(lt.bdecode(lt.bencode(ct.generate())))
ih = str(ti.info_hashes().v1)
seeder = lt.session({"listen_interfaces": f"127.0.0.1:{SEED_PORT}", "enable_dht": False, "enable_lsd": False, "enable_upnp": False, "enable_natpmp": False})
params = lt.add_torrent_params()
params.ti = ti
params.save_path = work
seeder.add_torrent(params)
total = sum(os.path.getsize(os.path.join(pack, f)) for f in os.listdir(pack))


class Index(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps([{"id": "1", "name": "Demo Clip 2024 1080p", "info_hash": ih.upper(), "leechers": "3", "seeders": "42",
                            "size": str(total), "added": "1700000000", "category": "207"}]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


idx = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Index)
threading.Thread(target=idx.serve_forever, daemon=True).start()
os.environ["TORRENT_MIRRORS"] = f"tpb=http://127.0.0.1:{idx.server_address[1]}"
os.environ["TORRENT_DIR"] = os.path.join(work, "dl")
os.environ["YT_HOME_WARM"] = "0"
os.environ["PORT"] = str(PORT)
import fake_ytdlp  # noqa: E402
fake_ytdlp.install()
import server  # noqa: E402
import torrent_engine  # noqa: E402


def introduce():
    """No DHT/trackers here: point every torrent the engine holds at the seeder."""
    while True:
        try:
            for e in list(torrent_engine.ENGINE.entries.values()):
                e.handle.connect_peer(("127.0.0.1", SEED_PORT))
        except Exception:
            pass
        time.sleep(0.4)


threading.Thread(target=introduce, daemon=True).start()
with open(HASH_FILE, "w") as fh:
    fh.write(ih)
server.main()
