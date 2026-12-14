"""Dev server for the download tests: the mock server (fake search data) plus a fake yt-dlp for media_dl that reports progress
slowly, writes real files, and fails for ids ending in '7'.  usage: dl_dev_server.py PORT"""
import os, runpy, sys, time, types
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "backend"), os.path.join(ROOT, "backend", "tests")]
import media_dl


class FakeYDL:
    def __init__(self, opts): self.opts = opts
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def extract_info(self, url, download=True):
        vid = url.rsplit("=", 1)[-1]
        if vid.endswith("7"):
            raise RuntimeError("ERROR: [youtube] %s: Video unavailable. This video is private" % vid)
        for i in range(1, 6):
            time.sleep(0.25)
            for hk in self.opts["progress_hooks"]:
                hk({"status": "downloading", "downloaded_bytes": i * 200, "total_bytes": 1000, "speed": 2e6, "eta": 5 - i})
        for hk in self.opts["progress_hooks"]:
            hk({"status": "finished"})
        ext = "mp3" if any(p.get("preferredcodec") == "mp3" for p in self.opts.get("postprocessors", [])) else ("m4a" if "bestaudio" in self.opts["format"] and "bv" not in self.opts["format"] else "mp4")
        with open(os.path.join(self.opts["paths"]["home"], f"{vid}.{ext}"), "wb") as f:
            f.write(b"ID3" + os.urandom(2000))
        return {"id": vid, "title": "Fake title " + vid}


media_dl.yt_dlp = types.SimpleNamespace(YoutubeDL=FakeYDL, utils=types.SimpleNamespace(match_filter_func=lambda s: None))
sys.argv = [sys.argv[0], sys.argv[1]]
runpy.run_path(os.path.join(ROOT, "backend", "tests", "dev_mock_server.py"), run_name="__main__")
