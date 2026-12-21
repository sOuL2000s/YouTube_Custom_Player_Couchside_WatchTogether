"""The torrent HTTP endpoints end to end: a real server, a real libtorrent engine and a real seeder on localhost.
Skipped when libtorrent or ffmpeg is missing."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fake_ytdlp  # noqa: E402

fake_ytdlp.install()
import server  # noqa: E402
import torrent_api  # noqa: E402
import torrent_server  # noqa: E402
import torrent_engine  # noqa: E402

SEED_PORT = 46877


@unittest.skipUnless(torrent_engine.AVAILABLE and shutil.which("ffmpeg"), "needs libtorrent and ffmpeg")
class TorrentHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import libtorrent as lt
        cls.lt = lt
        cls.work = tempfile.mkdtemp()
        pack = os.path.join(cls.work, "pack")
        os.makedirs(pack)
        mp4 = os.path.join(pack, "clip.mp4")
        mkv = os.path.join(pack, "clip.mkv")
        base = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=15:duration=3",
                "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest"]
        subprocess.run(base + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", mp4], check=True)
        subprocess.run(base + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", mkv], check=True)
        with open(os.path.join(pack, "clip.srt"), "w") as fh:
            fh.write("1\n00:00:00,500 --> 00:00:01,500\nHello <b>there</b>\n")
        with open(mp4, "rb") as fh:
            cls.mp4_bytes = fh.read()
        fs = lt.file_storage()
        lt.add_files(fs, pack)
        ct = lt.create_torrent(fs, piece_size=16384)
        lt.set_piece_hashes(ct, cls.work)
        cls.blob = lt.bencode(ct.generate())
        ti = lt.torrent_info(lt.bdecode(cls.blob))
        cls.ih = str(ti.info_hashes().v1)
        cls.seeder = lt.session({"listen_interfaces": f"127.0.0.1:{SEED_PORT}", "enable_dht": False, "enable_lsd": False,
                                 "enable_upnp": False, "enable_natpmp": False})
        params = lt.add_torrent_params()
        params.ti = ti
        params.save_path = cls.work
        cls.seeder.add_torrent(params)
        torrent_server.ENGINE = torrent_engine.TorrentEngine(save_dir=os.path.join(cls.work, "dl"))
        torrent_engine.ENGINE = torrent_server.ENGINE
        cls.httpd = server.ThreadedServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(cls.work, ignore_errors=True)

    # helpers
    def call(self, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def wait_ready(self):
        entry = torrent_server.ENGINE.get(self.ih)
        for _ in range(100):
            entry.handle.connect_peer(("127.0.0.1", SEED_PORT))
            st, _h, body = self.call(f"/api/torrent/info?id={self.ih}")
            info = json.loads(body)
            if info.get("has_metadata"):
                return info
            time.sleep(0.25)
        self.fail("no metadata")

    def test_full_flow(self):
        st, _h, body = self.call("/api/torrent/status")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["engine"]["available"])
        st, _h, body = self.call("/api/torrent/add", {"magnet": f"magnet:?xt=urn:btih:{self.ih}"})
        self.assertEqual(st, 200, body)
        self.assertEqual(json.loads(body)["id"], self.ih)
        info = self.wait_ready()
        names = {f["name"]: f for f in info["files"]}
        self.assertEqual(set(names), {"clip.mp4", "clip.mkv", "clip.srt"})
        self.assertTrue(names["clip.mp4"]["native"])
        self.assertTrue(names["clip.srt"]["subtitle"])
        mp4 = names["clip.mp4"]["index"]

        self.assertEqual(self.call("/api/torrent/want", {"id": self.ih, "file": mp4})[0], 200)
        # range request from the middle -> 206 with the exact bytes
        a, b = 1000, 4999
        st, hd, data = self.call(f"/api/torrent/stream?id={self.ih}&file={mp4}", headers={"Range": f"bytes={a}-{b}"})
        self.assertEqual(st, 206)
        self.assertEqual(data, self.mp4_bytes[a:b + 1])
        self.assertEqual(hd["Content-Range"], f"bytes {a}-{b}/{len(self.mp4_bytes)}")
        self.assertIn("video/mp4", hd["Content-Type"])
        # open-ended range (what <video> sends) and the whole file
        st, hd, data = self.call(f"/api/torrent/stream?id={self.ih}&file={mp4}", headers={"Range": "bytes=0-"})
        self.assertEqual(st, 206)
        self.assertEqual(data, self.mp4_bytes)
        st, _h, _b = self.call(f"/api/torrent/stream?id={self.ih}&file={mp4}", headers={"Range": f"bytes={len(self.mp4_bytes) + 10}-"})
        self.assertEqual(st, 416)
        # download = attachment
        st, hd, data = self.call(f"/api/torrent/download?id={self.ih}&file={mp4}")
        self.assertEqual(st, 200)
        self.assertIn("attachment", hd["Content-Disposition"])
        self.assertEqual(data, self.mp4_bytes)
        # subtitles come out as WebVTT
        srt = names["clip.srt"]["index"]
        st, hd, data = self.call(f"/api/torrent/subtitle?id={self.ih}&file={srt}")
        self.assertEqual(st, 200)
        self.assertTrue(data.startswith(b"WEBVTT"))
        self.assertIn(b"00:00:00.500 --> 00:00:01.500", data)
        # compatibility mode repackages the mkv into fragmented MP4 the browser can play
        mkv = names["clip.mkv"]["index"]
        self.call("/api/torrent/want", {"id": self.ih, "file": mkv})
        st, hd, data = self.call(f"/api/torrent/compat?id={self.ih}&file={mkv}&mode=remux&t=0")
        self.assertEqual(st, 200, data[:200])
        self.assertIn("video/mp4", hd["Content-Type"])
        self.assertIn(b"ftyp", data[:64])
        out = os.path.join(self.work, "compat.mp4")
        with open(out, "wb") as fh:
            fh.write(data)
        dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out], capture_output=True, text=True).stdout.strip()
        self.assertGreater(float(dur), 2.0)
        # transcode mode works too, and seeking inside it (t=1)
        st, hd, data = self.call(f"/api/torrent/compat?id={self.ih}&file={mkv}&mode=transcode&t=1")
        self.assertEqual(st, 200)
        self.assertIn(b"ftyp", data[:64])
        # unknown torrent / bad file index are clean errors, not crashes
        self.assertEqual(self.call("/api/torrent/stream?id=" + "0" * 40 + "&file=0")[0], 404)
        self.assertIn(self.call(f"/api/torrent/stream?id={self.ih}&file=99")[0], (400, 404))
        # listing and removal
        st, _h, body = self.call("/api/torrent/list")
        self.assertIn(self.ih, [t["id"] for t in json.loads(body)["items"]])
        st, _h, body = self.call("/api/torrent/remove", {"id": self.ih})
        self.assertEqual(st, 200)

    def test_upload_torrent_file(self):
        import base64
        st, _h, body = self.call("/api/torrent/add", {"data": base64.b64encode(self.blob).decode()})
        self.assertEqual(st, 200, body)
        self.assertEqual(json.loads(body)["id"], self.ih)
        st, _h, body = self.call("/api/torrent/add", {"data": base64.b64encode(b"not a torrent").decode()})
        self.assertEqual(st, 400)
        self.call("/api/torrent/remove", {"id": self.ih})


if __name__ == "__main__":
    unittest.main()
