"""Test rig for the in-browser torrent features: the real Couchside server (which now only searches and relays .torrent
files), a fake torrent index (apibay-style JSON) that lists whatever hash the test writes into HASH_FILE, and a place
to fetch that torrent's .torrent file from. The swarm itself (a seeder) lives in the browser, see run_torrent_e2e.py.

    python e2e/torrent_dev_server.py PORT HASH_FILE TORRENT_FILE TRACKER_URL
"""
import http.server
import json
import os
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
sys.path.insert(0, os.path.join(ROOT, "backend", "tests"))

PORT = int(sys.argv[1])
HASH_FILE, TORRENT_FILE, TRACKER = sys.argv[2], sys.argv[3], sys.argv[4]


def read(path, mode="r"):
    try:
        with open(path, mode) as fh:
            return fh.read()
    except OSError:
        return None


class Index(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/file.torrent"):
            body, ctype = read(TORRENT_FILE, "rb") or b"", "application/x-bittorrent"
        else:
            ih = (read(HASH_FILE) or "").strip()
            body = json.dumps([{"id": "1", "name": "Demo Clip 2024 1080p", "info_hash": ih.upper(), "leechers": "3", "seeders": "42",
                                "size": "1000000", "added": "1700000000", "category": "207"}] if ih else []).encode()
            ctype = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


idx = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Index)
threading.Thread(target=idx.serve_forever, daemon=True).start()
open(HASH_FILE + ".port", "w").write(str(idx.server_address[1]))
os.environ["TORRENT_MIRRORS"] = f"tpb=http://127.0.0.1:{idx.server_address[1]}"
os.environ["WEBTORRENT_TRACKERS"] = TRACKER
os.environ["STUN_URLS"] = ""                       # a closed test network: host candidates are enough
os.environ["YT_HOME_WARM"] = "0"
os.environ["PORT"] = str(PORT)
os.environ["E2E_INDEX_PORT"] = str(idx.server_address[1])
import fake_ytdlp  # noqa: E402
fake_ytdlp.install()
import server  # noqa: E402
import torrent_api  # noqa: E402

torrent_api.safe_public_url = lambda u: u          # the relay normally refuses local addresses; the rig's index is local

server.main()
