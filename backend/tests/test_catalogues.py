import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import torrent_search as ts

H = "a" * 40
PAGES = {
    "https://archlinux.org/releng/releases/json/": json.dumps({"releases": [
        {"version": "2026.12.01", "available": True, "torrent_url": "/releng/releases/2026.12.01/torrent/",
         "torrent": {"info_hash": H, "file_length": 1000}}]}),
    "https://releases.ubuntu.com/": '<a href="26.04/">26.04/</a>',
    "https://releases.ubuntu.com/26.04/": '<a href="ubuntu-26.04-desktop-amd64.iso.torrent">x</a>',
    "https://academictorrents.com/database.xml":
        f"<rss><channel><item><title>Probability Course</title><infohash>{H}</infohash><size>5</size></item></channel></rss>",
    "https://www.publicdomaintorrents.info/nshowcat.html?category=ALL": '<a href="nshowmovie.html?movieid=939">Abe Lincoln</a>',
    "https://www.publicdomaintorrents.info/nshowmovie.html?movieid=939":
        '<a href="http://www.publicdomaintorrents.com/bt/btdownload.php?type=torrent&file=Abe.avi.torrent">AVI</a>',
}


def fake(url, timeout=10, **_):
    if url not in PAGES:
        raise ts.SearchError("unreachable", "down")
    return PAGES[url]


class Catalogues(unittest.TestCase):
    def setUp(self):
        ts._catalogue.clear(); ts._good.clear(); ts._bad.clear()
        ts.set_http(fake)

    def tearDown(self):
        ts.set_http(None)
        ts._catalogue.clear(); ts._good.clear(); ts._bad.clear()

    def run_one(self, name, query, video_only=False):
        return ts.search_one(ts.BY_NAME[name], query, video_only=video_only)

    def test_each_source(self):
        for name, query in (("arch", "arch"), ("ubuntu", "ubuntu desktop"), ("academic", "probability"), ("pdt", "lincoln")):
            items, st = self.run_one(name, query)
            self.assertTrue(st["ok"], st)
            self.assertEqual(len(items), 1, name)

    def test_video_search_skips_disc_images(self):
        self.assertEqual(self.run_one("arch", "arch", video_only=True)[0], [])

    def test_second_mirror_and_stale_copy(self):
        PAGES_COPY = dict(PAGES)
        moved = {k.replace("publicdomaintorrents.info", "publicdomaintorrents.com"): v for k, v in PAGES_COPY.items()}
        ts.set_http(lambda url, timeout=10, **_: moved[url] if url in moved and ".info" not in url else fake("down:"))
        items, st = self.run_one("pdt", "lincoln")
        self.assertEqual(st["mirror"], "https://www.publicdomaintorrents.com")
        ts._catalogue = {k: (0, v[1]) for k, v in ts._catalogue.items()}      # expired
        ts.set_http(lambda *a, **k: fake("down:"))
        self.assertEqual(len(self.run_one("pdt", "lincoln")[0]), 1)

    def test_slow_source_does_not_hold_up_the_rest(self):
        def slow(url, timeout=10, **_):
            if "academictorrents" in url:
                time.sleep(2)
            return fake(url)
        ts.set_http(slow)
        started = time.time()
        r = ts.search("arch", sources=["arch", "academic"], video_only=False, timeout=0.3)
        self.assertLess(time.time() - started, 1.5)
        self.assertEqual({s["source"]: s["ok"] for s in r["sources"]}, {"arch": True, "academic": False})


if __name__ == "__main__":
    unittest.main()
