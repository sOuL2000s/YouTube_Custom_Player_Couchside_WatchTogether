"""Spotify helpers, client (mocked network) and room sanitising."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rooms  # noqa: E402
import spotify as sp  # noqa: E402

TID = "4uLU6hMCjMI75M1A2tKUQC"
AID = "1DFixLWuPkv3KT3TnV35m3"
PID = "37i9dQZF1DXcBWIGoYBM5M"
ENV = {"SPOTIFY_CLIENT_ID": "id", "SPOTIFY_CLIENT_SECRET": "secret"}


class ParseTests(unittest.TestCase):
    def test_links_and_uris(self):
        cases = {
            f"https://open.spotify.com/track/{TID}?si=abc": ("track", TID),
            f"https://open.spotify.com/intl-de/album/{AID}": ("album", AID),
            f"open.spotify.com/playlist/{PID}": ("playlist", PID),
            f"https://open.spotify.com/embed/track/{TID}": ("track", TID),
            f"https://open.spotify.com/user/someone/playlist/{PID}": ("playlist", PID),
            f"spotify:artist:{AID}": ("artist", AID),
            f"spotify:user:x:playlist:{PID}": ("playlist", PID),
            f"  https://open.spotify.com/show/{AID}  ": ("show", AID),
        }
        for text, want in cases.items():
            self.assertEqual(sp.parse_spotify(text), want, text)

    def test_rejects_other_things(self):
        for text in ("", "hello", f"https://evil.example/track/{TID}", "https://open.spotify.com/track/short",
                     f"https://open.spotify.com.evil.example/track/{TID}", "https://open.spotify.com/", f"spotify:track:{TID}x",
                     "https://www.youtube.com/watch?v=dQw4w9WgXcQ"):
            self.assertIsNone(sp.parse_spotify(text), text)

    def test_item_ids(self):
        self.assertEqual(sp.uri_for(f"sp_track_{TID}"), f"spotify:track:{TID}")
        self.assertIsNone(sp.uri_for("sp_track_x"))
        self.assertIsNone(sp.uri_for(None))
        self.assertEqual(sp.split_item_id(f"sp_album_{AID}"), ("album", AID))

    def test_only_spotify_images(self):
        self.assertTrue(sp.safe_image("https://i.scdn.co/image/abc"))
        self.assertIsNone(sp.safe_image("https://evil.example/a.png"))
        self.assertIsNone(sp.safe_image("http://i.scdn.co/image/abc"))
        self.assertIsNone(sp.safe_image("javascript:alert(1)"))


class ClientTests(unittest.TestCase):
    def make(self, routes, env=ENV):
        calls = []

        def fetch(url, method="GET", headers=None, body=None, timeout=8):
            calls.append((url, method, headers or {}, body))
            for needle, answer in routes.items():
                if needle in url:
                    if isinstance(answer, Exception):
                        raise answer
                    return answer
            raise AssertionError("unexpected request " + url)
        clock = [1000.0]
        return sp.Spotify(env=env, fetch=fetch, clock=lambda: clock[0]), calls, clock

    track = {"type": "track", "id": TID, "name": "Song", "duration_ms": 215000, "artists": [{"name": "Band"}, {"name": "Guest"}],
             "album": {"name": "Rec", "images": [{"url": "https://i.scdn.co/big", "width": 640}, {"url": "https://i.scdn.co/mid", "width": 300}]},
             "external_ids": {"isrc": "USX"}}

    def test_unconfigured_still_resolves_through_oembed(self):
        client, calls, _ = self.make({"oembed": {"title": "Song by Band", "thumbnail_url": "https://i.scdn.co/x"}}, env={})
        it = client.resolve("track", TID)
        self.assertEqual((it["kind"], it["id"], it["title"], it["thumbnail"]), ("spotify", f"sp_track_{TID}", "Song by Band", "https://i.scdn.co/x"))
        self.assertTrue(calls[0][0].startswith(sp.OEMBED))
        with self.assertRaises(sp.SpotifyError) as cm:
            client.search("x")
        self.assertEqual(cm.exception.code, "spotify_not_configured")

    def test_oembed_failure_still_gives_a_playable_item(self):
        client, _, _ = self.make({"oembed": sp.SpotifyError(502, "spotify_unreachable", "no")}, env={})
        it = client.resolve("album", AID)
        self.assertEqual(it["id"], f"sp_album_{AID}")

    def test_token_is_fetched_once_and_cached(self):
        client, calls, clock = self.make({"/api/token": {"access_token": "T", "expires_in": 3600},
                                          "/tracks/": self.track})
        a = client.resolve("track", TID)
        self.assertEqual((a["title"], a["channel"], a["duration"], a["thumbnail"]), ("Song", "Band, Guest", 215, "https://i.scdn.co/mid"))
        self.assertEqual(a["spotify"]["isrc"], "USX")
        client._cache.clear()
        client.resolve("track", TID)
        tokens = [c for c in calls if "/api/token" in c[0]]
        self.assertEqual(len(tokens), 1)
        self.assertEqual(tokens[0][1], "POST")
        self.assertTrue(tokens[0][2]["Authorization"].startswith("Basic "))
        clock[0] += 4000
        client._cache.clear()
        client.resolve("track", TID)
        self.assertEqual(len([c for c in calls if "/api/token" in c[0]]), 2)

    def test_search_groups(self):
        data = {"tracks": {"items": [self.track]}, "albums": {"items": [{"type": "album", "id": AID, "name": "Al", "artists": [{"name": "Band"}], "images": []}]},
                "artists": {"items": []}, "playlists": {"items": [None, {"type": "playlist", "id": PID, "name": "PL", "owner": {"display_name": "me"}, "images": []}]},
                "shows": {"items": []}, "episodes": {"items": []}}
        client, calls, _ = self.make({"/api/token": {"access_token": "T"}, "/search": data})
        r = client.search("band", limit=5)
        self.assertEqual(len(r["groups"]["track"]), 1)
        self.assertEqual(r["groups"]["album"][0]["channel"], "Band")
        self.assertEqual(r["groups"]["playlist"][0]["id"], f"sp_playlist_{PID}")
        self.assertIn("limit=5", [c[0] for c in calls if "/search" in c[0]][0])

    def test_album_and_playlist_collections(self):
        album = {"type": "album", "id": AID, "name": "Rec", "artists": [{"name": "Band"}], "images": [{"url": "https://i.scdn.co/a", "width": 300}],
                 "tracks": {"items": [{"id": TID, "name": "One", "duration_ms": 1000, "artists": [{"name": "Band"}], "type": "track"}, {"id": None, "name": "gone"}]}}
        client, _, _ = self.make({"/api/token": {"access_token": "T"}, f"/albums/{AID}": album})
        c = client.collection("album", AID)
        self.assertEqual([i["title"] for i in c["items"]], ["One"])
        self.assertEqual(c["items"][0]["thumbnail"], "https://i.scdn.co/a")            # tracks inherit the album artwork
        self.assertEqual(c["head"]["id"], f"sp_album_{AID}")

        pl_head = {"type": "playlist", "id": PID, "name": "PL", "owner": {"display_name": "me"}, "images": []}
        rows = {"items": [{"track": self.track}, {"track": None}, {"track": {"id": TID, "is_local": True}}, {"track": {**self.track, "type": "episode"}}]}
        client, _, _ = self.make({"/api/token": {"access_token": "T"}, f"/playlists/{PID}/tracks": rows, f"/playlists/{PID}": pl_head})
        c = client.collection("playlist", PID)
        self.assertEqual(len(c["items"]), 1)
        with self.assertRaises(sp.SpotifyError):
            client.collection("track", TID)

    def test_errors_are_translated(self):
        client, _, _ = self.make({"/api/token": {"access_token": "T"}, "/tracks/": sp.SpotifyError(404, "spotify_http", "x")})
        with self.assertRaises(sp.SpotifyError) as cm:
            client.resolve("track", TID)
        self.assertEqual(cm.exception.code, "not_found")
        client, _, _ = self.make({"/api/token": {"x": 1}})
        with self.assertRaises(sp.SpotifyError) as cm:
            client.token()
        self.assertEqual(cm.exception.code, "spotify_auth")

    def test_market_is_validated(self):
        self.assertEqual(sp.Spotify(env={"SPOTIFY_MARKET": "in"}).market, "IN")
        self.assertEqual(sp.Spotify(env={"SPOTIFY_MARKET": "../x"}).market, "US")


class MatchTests(unittest.TestCase):
    track = {"title": "Blinding Lights", "artists": ["The Weeknd"], "duration": 200}

    def test_picks_the_studio_recording(self):
        cands = [
            {"id": "a" * 11, "kind": "video", "title": "Blinding Lights (Cover) by someone", "channel": "Cover Guy", "duration": 190},
            {"id": "b" * 11, "kind": "video", "title": "Blinding Lights (Official Audio)", "channel": "The Weeknd - Topic", "duration": 201},
            {"id": "c" * 11, "kind": "video", "title": "Blinding Lights - Karaoke", "channel": "KaraokeTV", "duration": 200},
            {"id": "d" * 11, "kind": "video", "title": "Blinding Lights 10 hour loop", "channel": "Loops", "duration": 36000},
        ]
        self.assertEqual(sp.pick_match(self.track, cands)["id"], "b" * 11)

    def test_no_decent_match_is_none(self):
        self.assertIsNone(sp.pick_match(self.track, [{"id": "x" * 11, "kind": "video", "title": "Cooking pasta", "channel": "Chef", "duration": 600}]))
        self.assertIsNone(sp.pick_match(self.track, []))
        self.assertIsNone(sp.pick_match(self.track, [{"id": "y" * 11, "kind": "playlist", "title": "Blinding Lights"}]))


class RoomItemTests(unittest.TestCase):
    """Spotify items travel through rooms as generic links (kind "link"), see links.py."""

    def test_spotify_items_are_cleaned(self):
        it = rooms.sanitize_item({"kind": "link", "title": "T" * 500, "thumbnail": "https://evil.example/x.png",
                                  "link": {"provider": "web", "url": f"https://open.spotify.com/track/{TID}?si=zzz"}})
        self.assertEqual(it["kind"], "link")
        self.assertIsNone(it["thumbnail"])
        self.assertLessEqual(len(it["title"]), 200)
        self.assertEqual(it["link"]["provider"], "spotify")                 # derived from the URL, never taken from the client
        self.assertEqual(it["link"]["ref"], f"track/{TID}")

    def test_bad_links_are_refused(self):
        for bad in ("javascript:alert(1)", "../etc", "", 5, None):
            self.assertIsNone(rooms.sanitize_item({"kind": "link", "link": {"url": bad}}))


if __name__ == "__main__":
    unittest.main()
