import json
import unittest

import spotify as sp
import spotify_convert as sc
import ytmusic

TRACK = "https://open.spotify.com/track/" + "A" * 22
PLAYLIST = "https://open.spotify.com/playlist/" + "B" * 22
SHOW = "https://open.spotify.com/show/" + "C" * 22


def page(entity):
    blob = json.dumps({"props": {"pageProps": {"state": {"data": {"entity": entity}}}}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{blob}</script></html>'.encode()


PL_ENTITY = {"name": "Road trip", "subtitle": "Some User", "coverArt": {"sources": [{"url": "https://i.scdn.co/image/abc", "width": 300}]},
             "trackList": [{"title": f"Song {i}", "subtitle": "Artist One, Artist Two" if i % 2 else "Solo Artist", "duration": 200000 + i * 1000} for i in range(25)]}


def fake_fetch(body, status=200, seen=None):
    def f(url, **kw):
        if seen is not None:
            seen.append(url)
        return status, {}, body
    return f


def fake_search(q, kind, token, region):
    """YouTube Music stand-in: a good 'Topic' hit for every song, plus a cover that must lose."""
    words = q.split()
    n = words[1] if len(words) > 1 else "0"
    title = " ".join(words[:2])
    return {"items": [
        {"kind": "video", "id": "cover" + n, "title": title + " (cover)", "channel": "Random Guy", "duration": 190},
        {"kind": "video", "id": "good" + n, "title": title, "channel": "Artist One", "duration": 200 + int(n or 0) if n.isdigit() else 200},
    ]}


class ParseTests(unittest.TestCase):
    def test_playlist_embed(self):
        r = sc.parse_embed(page(PL_ENTITY).decode(), "playlist")
        self.assertEqual(len(r["tracks"]), 25)
        self.assertEqual(r["tracks"][1]["artists"], ["Artist One", "Artist Two"])
        self.assertEqual(r["tracks"][3]["duration"], 203)
        self.assertEqual(r["head"]["title"], "Road trip")
        self.assertEqual(r["head"]["thumbnail"], "https://i.scdn.co/image/abc")

    def test_track_embed(self):
        r = sc.parse_embed(page({"name": "Hello", "artists": [{"name": "Adele"}], "duration": 295000}).decode(), "track")
        self.assertEqual(r["tracks"], [{"title": "Hello", "artists": ["Adele"], "duration": 295}])

    def test_unreadable(self):
        with self.assertRaises(sc.ConvertError):
            sc.parse_embed("<html>nothing</html>", "track")
        with self.assertRaises(sc.ConvertError):
            sc.parse_embed('<script id="__NEXT_DATA__" type="application/json">{"a":1}</script>', "track")

    def test_foreign_cover_dropped(self):
        r = sc.parse_embed(page({**PL_ENTITY, "coverArt": {"sources": [{"url": "https://evil.example/x.png"}]}}).decode(), "playlist")
        self.assertIsNone(r["head"]["thumbnail"])


class ConvertTests(unittest.TestCase):
    def setUp(self):
        sc._lists.data.clear()
        sc._found.data.clear()

    def test_pages_and_order(self):
        seen = []
        kw = dict(api=None, fetch=fake_fetch(page(PL_ENTITY), seen=seen), search=fake_search)
        a = sc.convert(PLAYLIST, 0, 10, **kw)
        self.assertEqual(a["total"], 25)
        self.assertEqual(a["next"], 10)
        self.assertEqual([i["id"] for i in a["items"]], ["good" + str(i) for i in range(10)][:len(a["items"])])
        self.assertTrue(a["items"], a)
        b = sc.convert(PLAYLIST, 20, 10, **kw)
        self.assertIsNone(b["next"])
        embeds = [u for u in seen if "/embed/" in u]
        self.assertEqual(len(embeds), 1, "the song list is fetched once, not per page")
        self.assertTrue(all("embed/playlist/" in u for u in embeds))

    def test_unmatched_reported(self):
        def nothing(q, kind, token, region):
            return {"items": [{"kind": "video", "id": "zz", "title": "Totally different", "channel": "Other", "duration": 30}]}
        r = sc.convert(TRACK, api=None, fetch=fake_fetch(page({"name": "Hello", "artists": [{"name": "Adele"}], "duration": 295000})), search=nothing)
        self.assertEqual(r["items"], [])
        self.assertEqual(r["missing"][0]["title"], "Hello")

    def test_only_convertible_types(self):
        with self.assertRaises(sc.ConvertError) as c:
            sc.convert(SHOW, api=None, fetch=fake_fetch(b""), search=fake_search)
        self.assertEqual(c.exception.code, "not_convertible")
        with self.assertRaises(sc.ConvertError) as c:
            sc.convert("https://example.com/x", api=None, fetch=fake_fetch(b""), search=fake_search)
        self.assertEqual(c.exception.code, "not_spotify")

    def test_music_down(self):
        def down(*a):
            raise ytmusic.MusicError("boom")
        with self.assertRaises(sc.ConvertError) as c:
            sc.convert(PLAYLIST, api=None, fetch=fake_fetch(page(PL_ENTITY)), search=down)
        self.assertEqual(c.exception.code, "music_unreachable")

    def test_private_or_missing_playlist(self):
        with self.assertRaises(sc.ConvertError) as c:
            sc.convert(PLAYLIST, api=None, fetch=fake_fetch(b"", status=404), search=fake_search)
        self.assertEqual(c.exception.code, "not_found")

    def test_api_used_when_configured_and_embed_when_it_refuses(self):
        calls = []

        class Api:
            market = "US"
            def configured(self): return True
            def call(self, path, **kw):
                calls.append(path)
                if path.startswith("/playlists/") and path.endswith("/items"):
                    return {"items": [{"item": {"name": "Alpha", "type": "track", "duration_ms": 180000, "artists": [{"name": "Band"}]}}], "next": None}
                return {"name": "Mine", "images": [], "owner": {"display_name": "Me"}}
        r = sc.convert(PLAYLIST, api=Api(), fetch=fake_fetch(b"unused"), search=fake_search)
        self.assertEqual(r["head"]["title"], "Mine")
        self.assertTrue(any(c.endswith("/items") for c in calls))

    def test_playlist_has_no_song_limit(self):
        """A long playlist is read page by page to the end (the old cap stopped at 300, and the embed fallback at ~100)."""
        n = 260
        pages = []

        class Api:
            market = "US"
            def configured(self): return True
            def call(self, path, **kw):
                if path.startswith("/playlists/") and path.endswith("/items"):
                    off, lim = kw.get("offset", 0), kw.get("limit", 100)
                    rows = [{"item": {"name": f"Song {i}", "type": "track", "duration_ms": 200000, "artists": [{"name": "Band"}]}}
                            for i in range(off, min(off + lim, n))]
                    pages.append(off)
                    return {"items": rows, "next": "more" if off + len(rows) < n else None}
                return {"name": "Big", "images": [], "owner": {"display_name": "Me"}}
        sc._lists.data.clear()
        r = sc.convert(PLAYLIST, offset=0, limit=15, api=Api(), fetch=fake_fetch(b"unused"), search=fake_search)
        self.assertEqual(r["total"], n)
        self.assertGreater(len(pages), 1)

        class Refuses(Api):
            def call(self, path, **kw):
                raise sp.SpotifyError(403, "forbidden", "no")
        sc._lists.data.clear()
        r = sc.convert(PLAYLIST, api=Refuses(), fetch=fake_fetch(page(PL_ENTITY)), search=fake_search)
        self.assertEqual(r["total"], 25)

    def test_song_count_read_from_playlist_page(self):
        html = '<html><meta property="music:song_count" content="1575"><meta property="og:title" content="x"></html>'
        self.assertEqual(sc.parse_song_count(html), 1575)
        html2 = '<meta property="og:description" content="Playlist · Someone · 142 items · 191K saves">'
        self.assertEqual(sc.parse_song_count(html2), 142)
        self.assertIsNone(sc.parse_song_count("<html>nothing here</html>"))

    def test_truncated_embed_reports_the_real_total(self):
        """The embed page lists only the first songs; the playlist page says how many there really are."""
        class NoApi:
            market = "US"
            def configured(self): return False

        def fetch(url, **kw):
            if "/embed/" in url:
                return 200, {}, page(PL_ENTITY)
            return 200, {}, b'<html><meta property="music:song_count" content="1575"></html>'
        sc._lists.data.clear()
        r = sc.convert(PLAYLIST, offset=0, limit=8, api=NoApi(), fetch=fetch, search=fake_search)
        self.assertEqual(r["via"], "embed")
        self.assertEqual(r["total"], 25)                  # what we could load
        self.assertEqual(r["songs_in_list"], 1575)        # what the playlist really has
        self.assertTrue(r["truncated"])

    def test_api_playlist_is_complete_and_not_truncated(self):
        class Api:
            market = "US"
            def configured(self): return True
            def call(self, path, **kw):
                if path.startswith("/playlists/") and path.endswith("/items"):
                    rows = [{"item": {"name": f"S{i}", "type": "track", "duration_ms": 200000, "artists": [{"name": "B"}]}} for i in range(3)]
                    return {"items": rows, "next": None}
                return {"name": "Small", "images": [], "owner": {"display_name": "Me"}}
        sc._lists.data.clear()
        r = sc.convert(PLAYLIST, api=Api(), fetch=fake_fetch(b"unused"), search=fake_search)
        self.assertEqual(r["via"], "api")
        self.assertEqual(r["songs_in_list"], 3)
        self.assertFalse(r["truncated"])

    def test_bad_page_numbers(self):
        with self.assertRaises(sc.ConvertError):
            sc.convert(PLAYLIST, "x", 10, api=None, fetch=fake_fetch(page(PL_ENTITY)), search=fake_search)


if __name__ == "__main__":
    unittest.main()
