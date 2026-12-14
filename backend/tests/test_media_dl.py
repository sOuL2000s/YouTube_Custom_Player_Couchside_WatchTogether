"""Download service (media_dl) with a fake yt-dlp: single file, playlist zip, failures, range, cancel."""
import io, os, sys, time, types, unittest, zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import media_dl


class Err(Exception):
    def __init__(self, status, code, message, hint=None, detail=None):
        super().__init__(message); self.status, self.code, self.message = status, code, message


class FakeYDL:
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def extract_info(self, url, download=True):
        vid = url.rsplit("=", 1)[-1]
        if vid.startswith("BAD"):
            raise RuntimeError("ERROR: Video unavailable")
        ext = "mp3" if "postprocessors" in self.opts else "m4a"
        home = self.opts["paths"]["home"]
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 10, "eta": 1})
        with open(os.path.join(home, f"{vid}.{ext}"), "wb") as f:
            f.write(b"x" * 1000)
        return {"id": vid, "title": f"Title {vid}"}


class ClientFussyYDL(FakeYDL):
    """Blocked on yt-dlp's default clients, fine on the 'tv' ones: the fallback must find its way."""
    tried = []
    def extract_info(self, url, download=True):
        clients = self.opts.get("extractor_args", {}).get("youtube", {}).get("player_client")
        ClientFussyYDL.tried.append(clients)
        if not clients:
            raise RuntimeError("ERROR: [youtube] abc: Failed to extract any player response; please report this issue")
        return super().extract_info(url, download)


class Handler:
    def __init__(self, headers=None):
        self.headers, self.sent, self.wfile, self.code = headers or {}, [], io.BytesIO(), None
    def send_response(self, c): self.code = c
    def send_header(self, k, v): self.sent.append((k, v))
    def end_headers(self): pass


def wait(jid, want=("done", "error")):
    for _ in range(100):
        s = media_dl.job_status({"job": jid})
        if s["state"] in want: return s
        time.sleep(0.05)
    raise AssertionError("timeout")


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        media_dl.yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL, utils=types.SimpleNamespace(match_filter_func=lambda s: None))
        media_dl._cfg.update(Err=Err, ffmpeg=lambda: "/usr/bin/ffmpeg")
        os.makedirs(media_dl.ROOT, exist_ok=True)

    def test_single_mp3(self):
        r = media_dl.start({"id": "dQw4w9WgXcQ", "kind": "audio", "fmt": "mp3", "title": "Never: Gonna/Give?"})
        s = wait(r["job"])
        self.assertEqual(s["state"], "done", s)
        self.assertEqual(s["filename"], "Never Gonna Give.mp3")
        h = Handler(); media_dl.serve(h, {"job": r["job"]})
        self.assertEqual(h.code, 200); self.assertEqual(len(h.wfile.getvalue()), 1000)
        self.assertIn(("Content-Type", "audio/mpeg"), h.sent)
        h2 = Handler({"Range": "bytes=100-199"}); media_dl.serve(h2, {"job": r["job"]})
        self.assertEqual(h2.code, 206); self.assertEqual(len(h2.wfile.getvalue()), 100)
        self.assertEqual(media_dl.start({"id": "dQw4w9WgXcQ", "kind": "audio", "fmt": "mp3", "title": "x"}).get("reused"), True)

    def test_playlist_zip_skips_failures(self):
        items = [{"id": "aaaaaaaaaaa", "title": "One"}, {"id": "BADbbbbbbbb", "title": "Two"}, {"id": "ccccccccccc", "title": "Three"}]
        r = media_dl.start({"items": items, "fmt": "mp3", "title": "My list"})
        s = wait(r["job"])
        self.assertEqual(s["state"], "done", s)
        self.assertEqual(s["filename"], "My list.zip"); self.assertEqual(len(s["skipped"]), 1)
        h = Handler(); media_dl.serve(h, {"job": r["job"]})
        z = zipfile.ZipFile(io.BytesIO(h.wfile.getvalue()))
        self.assertEqual(sorted(z.namelist()), ["01 - One.mp3", "03 - Three.mp3", "_not_downloaded.txt"])

    def test_validation_and_unknown_job(self):
        with self.assertRaises(Err): media_dl.start({"id": "not an id"})
        with self.assertRaises(Err): media_dl.job_status({"job": "nope"})
        old = media_dl.MAX_ITEMS
        media_dl.MAX_ITEMS = 5
        try:
            with self.assertRaises(Err): media_dl.start({"items": [{"id": f"{i:011d}"} for i in range(6)]})
        finally:
            media_dl.MAX_ITEMS = old

    def test_no_limit_by_default_and_one_item_on_disk_at_a_time(self):
        self.assertEqual(media_dl.MAX_ITEMS, 0)
        r = media_dl.start({"items": [{"id": f"L{i:010d}", "title": f"T{i}"} for i in range(250)], "fmt": "mp3", "title": "Big list"})
        s = wait(r["job"])
        self.assertEqual((s["state"], s["total"]), ("done", 250), s)
        h = Handler(); media_dl.serve(h, {"job": r["job"]})
        self.assertEqual(len(zipfile.ZipFile(io.BytesIO(h.wfile.getvalue())).namelist()), 250)
        left = [d for d in os.listdir(media_dl._jobs[r["job"]]["dir"])]
        self.assertEqual(left, ["bundle.zip"])

    def test_blocked_default_client_falls_back_to_others(self):
        saved = media_dl.yt_dlp
        media_dl.yt_dlp = types.SimpleNamespace(YoutubeDL=ClientFussyYDL, utils=saved.utils)
        ClientFussyYDL.tried = []
        try:
            s = wait(media_dl.start({"id": "fffffffffff", "kind": "audio", "fmt": "mp3", "title": "t"})["job"])
        finally:
            media_dl.yt_dlp = saved
        self.assertEqual(s["state"], "done", s)
        self.assertEqual(ClientFussyYDL.tried[0], None)
        self.assertTrue(ClientFussyYDL.tried[1])

    def test_everything_blocked_gives_an_actionable_message(self):
        class Dead(FakeYDL):
            def extract_info(self, url, download=True):
                raise RuntimeError("ERROR: [youtube] x: Failed to extract any player response")
        saved = media_dl.yt_dlp
        media_dl.yt_dlp = types.SimpleNamespace(YoutubeDL=Dead, utils=saved.utils)
        try:
            s = wait(media_dl.start({"id": "ggggggggggg", "kind": "audio", "fmt": "mp3", "title": "t"})["job"])
        finally:
            media_dl.yt_dlp = saved
        self.assertEqual(s["state"], "error")
        self.assertIn("YT_COOKIES", s["error"])

    def test_no_ffmpeg_keeps_original(self):
        media_dl._cfg["ffmpeg"] = lambda: None
        try:
            s = wait(media_dl.start({"id": "zzzzzzzzzzz", "kind": "audio", "fmt": "mp3", "title": "t"})["job"])
        finally:
            media_dl._cfg["ffmpeg"] = lambda: "/usr/bin/ffmpeg"
        self.assertEqual((s["state"], s["ext"]), ("done", "m4a"))


if __name__ == "__main__":
    unittest.main()
