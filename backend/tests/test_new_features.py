"""Tests for the 3.0 additions: stale-while-revalidate cache, home shelves, suggestions, page/InnerTube readers,
torrent search parsers and the persistent queue."""
import json
import os
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import fake_ytdlp  # noqa: E402

fake_ytdlp.install()
import innertube  # noqa: E402
import server  # noqa: E402
import torrent_api  # noqa: E402
import torrent_search as ts  # noqa: E402


def no_network(*_a, **_k):
    raise innertube.InnerTubeError("offline in tests")


innertube.set_fetch(no_network)


class SwrCacheTests(unittest.TestCase):
    def test_fresh_stale_and_failure(self):
        calls = []
        key = ("t", time.time())

        def produce():
            calls.append(1)
            return {"n": len(calls)}

        self.assertEqual(server.swr(key, 0.05, produce, stale=5), {"n": 1})
        self.assertEqual(server.swr(key, 0.05, produce, stale=5), {"n": 1})      # fresh: no second call
        self.assertEqual(len(calls), 1)
        time.sleep(0.08)
        self.assertEqual(server.swr(key, 0.05, produce, stale=5), {"n": 1})      # stale is returned instantly ...
        for _ in range(50):
            if len(calls) == 2:
                break
            time.sleep(0.02)
        self.assertEqual(len(calls), 2)                                          # ... and refreshed in the background
        self.assertEqual(server.CACHE.get(key), {"n": 2})

    def test_stale_copy_survives_a_failing_refresh(self):
        key = ("t2", time.time())
        server.CACHE.set(key, {"ok": True}, 0, 30)
        def boom():
            raise RuntimeError("upstream down")
        self.assertEqual(server.swr(key, 10, boom), {"ok": True})

    def test_unknown_key_propagates_errors(self):
        with self.assertRaises(RuntimeError):
            server.swr(("never", time.time()), 10, lambda: (_ for _ in ()).throw(RuntimeError("x")))


class SuggestTests(unittest.TestCase):
    def test_parses_every_format(self):
        self.assertEqual(server.parse_suggestions('["lo",["lofi","lo fi music"]]'), ["lofi", "lo fi music"])
        self.assertEqual(server.parse_suggestions('window.google.ac.h(["lo",[["lofi",0],["lo-fi <b>beats</b>",0]],{"k":1}])'),
                         ["lofi", "lo-fi beats"])
        self.assertEqual(server.parse_suggestions("garbage"), [])


class HomeTests(unittest.TestCase):
    def setUp(self):
        server.CACHE._data.clear()

    def test_topics_have_unique_ids_and_queries(self):
        self.assertIn("trending", server.HOME_TOPICS)
        for tid, t in server.HOME_TOPICS.items():
            self.assertTrue(t["q"] and t["label"] and t["channels"], tid)

    def test_filters_shorts_duplicates_and_tiny_clips(self):
        items = [
            {"kind": "video", "id": "aaaaaaaaaaa", "title": "ok", "duration": 300},
            {"kind": "video", "id": "aaaaaaaaaaa", "title": "dup", "duration": 300},
            {"kind": "video", "id": "bbbbbbbbbbb", "title": "short", "duration": 30},
            {"kind": "video", "id": "ccccccccccc", "title": "a short", "duration": 50, "is_short": True},
            {"kind": "channel", "id": "ddd", "title": "chan"},
            {"kind": "video", "id": "eeeeeeeeeee", "title": "", "duration": 300},
        ]
        out = server._good_for_home(items, server.HOME_TOPICS["trending"])
        self.assertEqual([i["id"] for i in out], ["aaaaaaaaaaa"])
        live = server._good_for_home([{"kind": "video", "id": "fffffffffff", "title": "live", "duration": None}], server.HOME_TOPICS["live"])
        self.assertEqual(len(live), 1)

    def test_home_serves_search_results(self):
        r = server.api_home({"topic": "music"})
        self.assertEqual(r["source"], "search")
        self.assertTrue(r["items"])
        self.assertTrue(r["topics"])

    def test_home_falls_back_to_rss_when_search_fails(self):
        def feed(cid):
            return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
                    'xmlns:media="http://search.yahoo.com/mrss/"><title>x</title><entry><yt:videoId>ggggggggggg</yt:videoId>'
                    '<title>From RSS</title><author><name>N</name></author><published>2025-01-01T00:00:00+00:00</published></entry></feed>').encode()
        server.FEEDS.set_fetch(feed)
        original = server._home_search
        server._home_search = lambda *a, **k: (_ for _ in ()).throw(server.ApiError(503, "bot_check", "blocked"))
        try:
            r = server.api_home({"topic": "science"})
        finally:
            server._home_search = original
        self.assertEqual(r["source"], "rss")
        self.assertEqual(r["items"][0]["title"], "From RSS")

    def test_stale_home_is_served_when_everything_fails(self):
        server.CACHE.set(("home", "news", 1, 24), {"topic": "news", "items": [{"id": "x"}], "source": "search"}, 0, 60)
        original = server._home_search
        server._home_search = lambda *a, **k: (_ for _ in ()).throw(server.ApiError(503, "bot_check", "blocked"))
        try:
            r = server.api_home({"topic": "news"})
        finally:
            server._home_search = original
        self.assertEqual(r["items"][0]["id"], "x")

    def test_bad_topic(self):
        with self.assertRaises(server.ApiError):
            server.api_home({"topic": "nope"})


PLAYER_RESPONSE = {
    "videoDetails": {"videoId": "dQw4w9WgXcQ", "title": "A title", "shortDescription": "Line 1\n0:00 Intro\n1:30 Main",
                     "author": "Chan", "channelId": "UC" + "a" * 22, "viewCount": "12345", "lengthSeconds": "212",
                     "keywords": ["x", "y"], "isLive": False},
    "playabilityStatus": {"status": "OK"},
    "microformat": {"playerMicroformatRenderer": {"publishDate": "2024-05-06", "category": "Music"}},
}
WATCH_HTML = ('<html><script>var ytInitialPlayerResponse = ' + json.dumps(PLAYER_RESPONSE) + ';</script>'
              '<script>var ytInitialData = ' + json.dumps({"contents": {"twoColumnWatchNextResults": {"results": {"results": {"contents": [
                  {"itemSectionRenderer": {"sectionIdentifier": "comment-item-section", "contents": [
                      {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": "TOKEN123"}}}}]}}]}}}}}) + ';</script></html>')

NEW_COMMENTS = {
    "onResponseReceivedEndpoints": [{"reloadContinuationItemsCommand": {"continuationItems": [
        {"commentsHeaderRenderer": {"countText": {"runs": [{"text": "1,234"}, {"text": " Comments"}]},
                                    "sortMenu": {"sortFilterSubMenuRenderer": {"subMenuItems": [
                                        {"serviceEndpoint": {"continuationCommand": {"token": "TOP"}}},
                                        {"serviceEndpoint": {"continuationCommand": {"token": "NEWEST"}}}]}}}},
        {"commentThreadRenderer": {"commentViewModel": {"commentViewModel": {"commentId": "c1", "commentKey": "k1"}}}},
        {"commentThreadRenderer": {"comment": {"commentRenderer": {
            "commentId": "c2", "contentText": {"runs": [{"text": "Old "}, {"text": "style"}]},
            "authorText": {"simpleText": "Bob"}, "voteCount": {"simpleText": "1.2K"},
            "publishedTimeText": {"runs": [{"text": "2 weeks ago"}]},
            "authorThumbnail": {"thumbnails": [{"url": "//x/y.jpg"}]}}}}}]}}],
    "frameworkUpdates": {"entityBatchUpdate": {"mutations": [{"payload": {"commentEntityPayload": {
        "key": "k1", "properties": {"commentId": "c1", "content": {"content": "First!"}, "publishedTime": "3 days ago"},
        "author": {"displayName": "@ann", "avatarThumbnailUrl": "https://a/b.jpg"},
        "toolbar": {"likeCountNotliked": "42"}}}}]}},
}


class InnerTubeTests(unittest.TestCase):
    def test_extract_blob_and_player_details(self):
        pr = innertube.extract_json_blob(WATCH_HTML, ["ytInitialPlayerResponse"])
        d = innertube.parse_player_response(pr)
        self.assertEqual(d["title"], "A title")
        self.assertIn("1:30 Main", d["description"])
        self.assertEqual((d["view_count"], d["duration"]), (12345, 212))
        self.assertEqual(d["publish_date"], "2024-05-06")

    def test_unplayable_raises(self):
        with self.assertRaises(innertube.InnerTubeError):
            innertube.parse_player_response({"playabilityStatus": {"status": "ERROR"}})

    def test_video_details_via_watch_page(self):
        innertube.set_fetch(lambda url, **k: WATCH_HTML)
        try:
            self.assertEqual(innertube.video_details("dQw4w9WgXcQ")["channel"], "Chan")
        finally:
            innertube.set_fetch(no_network)

    def test_comments_both_formats(self):
        calls = []

        def fake(url, data=None, **k):
            calls.append((url, data))
            if "watch" in url:
                return WATCH_HTML
            return json.dumps(NEW_COMMENTS)

        innertube.set_fetch(fake)
        try:
            items, total = innertube.comments("dQw4w9WgXcQ", "top", 10)
            self.assertEqual(total, 1234)
            self.assertEqual([c["text"] for c in items], ["First!", "Old style"])
            self.assertEqual(items[0]["like_count"], 42)
            self.assertEqual(items[1]["like_count"], 1200)
            self.assertEqual(items[1]["author_thumbnail"], "https://x/y.jpg")
            self.assertEqual(calls[1][1]["continuation"], "TOKEN123")
            innertube.comments("dQw4w9WgXcQ", "new", 10)               # newest: a second request with the sort token
            self.assertEqual(calls[-1][1]["continuation"], "NEWEST")
        finally:
            innertube.set_fetch(no_network)

    def test_no_comment_section(self):
        innertube.set_fetch(lambda url, **k: '<script>var ytInitialPlayerResponse = {"x":1};</script><script>var ytInitialData = {};</script>')
        try:
            with self.assertRaises(innertube.InnerTubeError):
                innertube.comments("dQw4w9WgXcQ")
        finally:
            innertube.set_fetch(no_network)


class VideoAndCommentsFallbackTests(unittest.TestCase):
    def setUp(self):
        server.CACHE._data.clear()

    def test_comments_prefer_the_page_route(self):
        def fake(url, data=None, **k):
            return WATCH_HTML if "watch" in url else json.dumps(NEW_COMMENTS)
        innertube.set_fetch(fake)
        try:
            r = server.api_comments({"id": "dQw4w9WgXcQ"})
        finally:
            innertube.set_fetch(no_network)
        self.assertEqual(r["source"], "page")
        self.assertEqual(len(r["items"]), 2)

    def test_comments_fall_back_to_ytdlp(self):
        r = server.api_comments({"id": "dQw4w9WgXcQ"})
        self.assertIn(r["source"], ("ytdlp",))
        self.assertTrue(r["items"])

    def test_video_returns_page_data_when_ytdlp_is_slow(self):
        innertube.set_fetch(lambda url, **k: WATCH_HTML)
        gate = threading.Event()
        original = server.ytdlp_extract
        def slow(*a, **k):
            gate.wait(5)
            raise server.ApiError(503, "bot_check", "blocked")
        server.ytdlp_extract = slow
        old_wait = server.PAGE_HEADSTART
        server.PAGE_HEADSTART = 0.2
        try:
            r = server.api_video({"id": "dQw4w9WgXcQ"})
        finally:
            gate.set()
            server.ytdlp_extract = original
            server.PAGE_HEADSTART = old_wait
            innertube.set_fetch(no_network)
        self.assertEqual(r["source"], "page")
        self.assertIn("1:30 Main", r["description"])


# ----------------------------------------------------------------------------------------------- torrents
TPB = json.dumps([{"id": "1", "name": "Big Buck Bunny 1080p", "info_hash": "A" * 40, "leechers": "3", "seeders": "50",
                   "num_files": "2", "size": "734003200", "added": "1700000000", "category": "207"},
                  {"id": "0", "name": "No results returned", "info_hash": "0" * 40, "seeders": "0", "leechers": "0", "size": "0"}])
YTS_JSON = json.dumps({"data": {"movies": [{"title": "Sintel", "title_long": "Sintel (2010)", "torrents": [
    {"hash": "B" * 40, "quality": "1080p", "type": "bluray", "seeds": 120, "peers": 9, "size_bytes": 1500000000},
    {"hash": "C" * 40, "quality": "720p", "type": "web", "seeds": 80, "peers": 4, "size_bytes": 800000000}]}]}})
NYAA = ('<?xml version="1.0"?><rss xmlns:nyaa="https://nyaa.si/xmlns/nyaa" version="2.0"><channel>'
        '<item><title>[Sub] Show - 01</title><link>https://nyaa.si/download/1.torrent</link>'
        f'<nyaa:seeders>7</nyaa:seeders><nyaa:leechers>1</nyaa:leechers><nyaa:infoHash>{"d" * 40}</nyaa:infoHash>'
        '<nyaa:size>1.4 GiB</nyaa:size><nyaa:category>Anime</nyaa:category></item></channel></rss>')
LEET = ('<table><tbody><tr><td class="coll-1 name"><a href="/sub/4/0/" class="icon"><i></i></a>'
        '<a href="/torrent/555/Some-Movie-2020/">Some Movie 2020 <b>1080p</b></a></td>'
        '<td class="coll-2 seeds">1,234</td><td class="coll-3 leeches">56</td><td class="coll-date">Jan. 5th \'20</td>'
        '<td class="coll-4 size mob-uploader">2.3 GB<span class="seeds">1234</span></td><td class="coll-5 uploader">x</td></tr></tbody></table>')
LEET_DETAIL = '<html><a href="magnet:?xt=urn:btih:' + 'E' * 40 + '&amp;dn=Some+Movie&amp;tr=udp%3A%2F%2Ft">Magnet Download</a></html>'
ARCHIVE = json.dumps({"response": {"docs": [{"identifier": "night_of_the_living_dead", "title": "Night of the Living Dead",
                                              "item_size": 123456789, "downloads": 9}]}})


def fake_http(url, timeout=10, **k):
    if "apibay.org" in url:
        return TPB
    if "yts." in url:
        return YTS_JSON
    if "nyaa.si" in url:
        return NYAA
    if "archive.org" in url:
        return ARCHIVE
    if "/search/" in url and "1337x" in url:
        return LEET
    if "/torrent/555/" in url:
        return LEET_DETAIL
    raise ts.SearchError("unreachable", "no such host in tests")


class TorrentSearchTests(unittest.TestCase):
    def setUp(self):
        ts.set_http(fake_http)
        ts._good.clear()
        ts._bad.clear()

    def tearDown(self):
        ts.set_http(None)

    def test_sizes_and_magnets(self):
        self.assertEqual(ts.parse_size("1.4 GiB"), int(1.4 * 1024 ** 3))
        self.assertEqual(ts.parse_size("700 MB"), 700_000_000)
        self.assertEqual(ts.hash_from_magnet("magnet:?xt=urn:btih:" + "AB" * 20 + "&dn=x"), "ab" * 20)
        self.assertTrue(ts.build_magnet("a" * 40, "My Movie").startswith("magnet:?xt=urn:btih:" + "a" * 40 + "&dn=My%20Movie&tr="))
        self.assertIn("wss%3A%2F%2Ftracker.openwebtorrent.com", ts.build_magnet("a" * 40))

    def test_each_provider_parses(self):
        r = ts.PROVIDERS[0].parse(TPB, "x")
        self.assertEqual([(i["name"], i["seeders"], i["size"]) for i in r], [("Big Buck Bunny 1080p", 50, 734003200)])   # placeholder row dropped
        self.assertEqual(len(ts.BY_NAME["yts"].parse(YTS_JSON, "x")), 2)
        n = ts.BY_NAME["nyaa"].parse(NYAA, "x")[0]
        self.assertEqual((n["seeders"], n["hash"], n["size"]), (7, "d" * 40, int(1.4 * 1024 ** 3)))
        l = ts.BY_NAME["1337x"].parse(LEET, "https://1337x.to")[0]
        self.assertEqual((l["name"], l["seeders"], l["leechers"], l["detail"]), ("Some Movie 2020 1080p", 1234, 56, "/torrent/555/Some-Movie-2020/"))
        a = ts.BY_NAME["archive"].parse(ARCHIVE, "https://archive.org")[0]
        self.assertTrue(a["torrent_url"].endswith("night_of_the_living_dead_archive.torrent"))

    def test_search_merges_sorts_and_reports_sources(self):
        r = ts.search("movie")
        seeds = [x["seeders"] for x in r["results"]]
        self.assertEqual(seeds, sorted(seeds, reverse=True))
        self.assertEqual({s["source"] for s in r["sources"] if s["ok"]}, {"tpb", "yts", "nyaa", "1337x", "archive", "arch", "ubuntu", "academic"})
        self.assertTrue(all(x["magnet"] or x["detail"] or x["torrent_url"] for x in r["results"]))

    def test_one_broken_source_does_not_break_the_search(self):
        def partly(url, timeout=10, **k):
            if "apibay" in url:
                raise ts.SearchError("blocked", "Cloudflare challenge")
            if "yts." in url:
                return "<html>not json</html>"
            return fake_http(url, timeout)
        ts.set_http(partly)
        r = ts.search("movie")
        bad = {s["source"]: s["code"] for s in r["sources"] if not s["ok"]}
        self.assertEqual(bad["tpb"], "blocked")
        self.assertEqual(bad["yts"], "bad_response")
        self.assertTrue(r["results"])

    def test_mirror_fallback_and_memory(self):
        seen = []
        def mirrors(url, timeout=10, **k):
            seen.append(url)
            if url.startswith("https://1337x.to"):
                raise ts.SearchError("unreachable", "down")
            return fake_http(url, timeout)
        ts.set_http(mirrors)
        items, st = ts.search_one(ts.BY_NAME["1337x"], "movie")
        self.assertTrue(st["ok"])
        self.assertEqual(st["mirror"], "https://1337xx.to")
        seen.clear()
        ts.search_one(ts.BY_NAME["1337x"], "movie")
        self.assertTrue(seen[0].startswith("https://1337xx.to"))     # the working mirror is tried first next time

    def test_resolve_detail_page(self):
        r = ts.resolve("1337x", "/torrent/555/Some-Movie-2020/")
        self.assertEqual(r["hash"], "e" * 40)
        with self.assertRaises(ts.SearchError):
            ts.resolve("1337x", "/etc/passwd")

    def test_short_query_rejected(self):
        with self.assertRaises(ts.SearchError):
            ts.search("a")


class TorrentApiTests(unittest.TestCase):
    """Torrents run in the browser: the server only searches, hands out trackers and relays small .torrent files."""

    TORRENT = b"d8:announce3:x:y4:infod6:lengthi3e4:name1:a12:piece lengthi16384e6:pieces20:" + b"0" * 20 + b"ee"

    def test_status_route(self):
        r = server.ROUTES["/api/torrent/status"]({})
        self.assertEqual({s["source"] for s in r["sources"]}, {"tpb", "yts", "nyaa", "1337x", "archive", "pdt", "arch", "ubuntu", "academic"})
        self.assertTrue(r["trackers"] and all(t.startswith("wss://") for t in r["trackers"]))
        self.assertIs(r["server_storage"], False)
        self.assertTrue(all(u.startswith("stun") for u in r["stun"]))

    def test_server_engine_is_optional_and_separate(self):
        import torrent_engine, torrent_server
        self.assertFalse(hasattr(torrent_api, "ENGINE"))                 # the search/relay module stays engine-free
        for path in ("/api/torrent/add", "/api/torrent/want", "/api/torrent/remove"):
            self.assertIn(path, server.POST_ROUTES)
        for path in ("/api/torrent/info", "/api/torrent/list"):
            self.assertIn(path, server.ROUTES)
        was = torrent_engine.AVAILABLE
        torrent_engine.AVAILABLE = False
        try:
            with self.assertRaises(torrent_api.TorrentApiError) as c:
                torrent_server.api_add({"magnet": "magnet:?xt=urn:btih:" + "a" * 40})
            self.assertEqual((c.exception.status, c.exception.code), (501, "engine_off"))
            self.assertFalse(torrent_server.status()["available"])
            self.assertIn("engine", torrent_api.api_status({}))
        finally:
            torrent_engine.AVAILABLE = was

    def test_custom_trackers(self):
        os.environ["WEBTORRENT_TRACKERS"] = "wss://a.example, https://nope.example ,wss://b.example"
        try:
            self.assertEqual(torrent_api.trackers(), ["wss://a.example", "wss://b.example"])
        finally:
            del os.environ["WEBTORRENT_TRACKERS"]

    def test_ssrf_guard(self):
        for bad in ("http://127.0.0.1/a.torrent", "http://localhost/x", "file:///etc/passwd", "ftp://x/y", "http://169.254.169.254/"):
            with self.assertRaises(torrent_api.TorrentApiError):
                torrent_api.safe_public_url(bad)

    def test_torrent_sniffing(self):
        self.assertTrue(torrent_api.looks_like_torrent(self.TORRENT))
        self.assertFalse(torrent_api.looks_like_torrent(b"<html>nope</html>"))
        self.assertFalse(torrent_api.looks_like_torrent(b""))

    def test_metafile_follows_redirects_and_rechecks_every_hop(self):
        import urllib.error
        seen = []

        class Opener:
            def __init__(self):
                self.n = 0

            def open(self, req, timeout=0):
                self.n += 1
                seen.append(req.full_url)
                if self.n == 1:
                    raise urllib.error.HTTPError(req.full_url, 302, "Found", {"Location": "/real.torrent"}, None)
                import io
                return io.BytesIO(TorrentApiTests.TORRENT)

        blob = torrent_api.fetch_metafile("http://site.example/a", opener=Opener(), resolver=lambda u: u)
        self.assertEqual(blob, self.TORRENT)
        self.assertEqual(seen, ["http://site.example/a", "http://site.example/real.torrent"])
        hops = []
        class Hop(Opener):
            pass
        torrent_api.fetch_metafile("http://site.example/a", opener=Hop(), resolver=lambda u: hops.append(u) or u)
        self.assertEqual(len(hops), 2)                           # the guard ran on the redirect target as well

    def test_metafile_rejects_non_torrents(self):
        import io

        class Html:
            def open(self, req, timeout=0):
                return io.BytesIO(b"<html>captcha</html>")

        with self.assertRaises(torrent_api.TorrentApiError) as cm:
            torrent_api.fetch_metafile("http://site.example/a", opener=Html(), resolver=lambda u: u)
        self.assertEqual(cm.exception.code, "bad_torrent")

    def test_archive_results_flagged_web_ready(self):
        r = ts.result("archive", "x", torrent_url="https://archive.org/download/x/x_archive.torrent", ref="x")
        self.assertTrue(r["web_ready"])
        self.assertFalse(ts.result("tpb", "x", info_hash="a" * 40)["web_ready"])


if __name__ == "__main__":
    unittest.main()
