"""/api/music/* through the real server functions, with a fake YouTube Music and the fake yt-dlp (no network)."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fake_ytdlp  # noqa: E402
fake_ytdlp.install()
import server  # noqa: E402
import ytmusic  # noqa: E402
import test_ytmusic as T  # noqa: E402

A = "UCartist000000000000000A"


def ok_post(endpoint, body, query):
    if endpoint == "search":
        return T.SEARCH
    if body.get("browseId") == A:
        return T.ARTIST
    if body.get("browseId") == "MPREb_parachutes1":
        return T.ALBUM
    raise ytmusic.MusicError("unknown")


def down_post(endpoint, body, query):
    raise ytmusic.MusicError("down")


class MusicApiTests(unittest.TestCase):
    def setUp(self):
        server.MUSIC_CACHE.data.clear()

    def tearDown(self):
        ytmusic.set_post(None)

    def test_search_ok(self):
        ytmusic.set_post(ok_post)
        r = server.api_music_search({"q": "coldplay"})
        self.assertFalse(r.get("degraded"))
        self.assertEqual(r["items"][0]["kind"], "artist")
        self.assertEqual(r["next"], "TOKEN1")

    def test_search_falls_back_to_plain_youtube(self):
        ytmusic.set_post(down_post)
        r = server.api_music_search({"q": "lofi beats"})
        self.assertTrue(r["degraded"])
        vids = [i for i in r["items"] if i["kind"] == "video"]
        self.assertTrue(vids)
        self.assertTrue(all(v["music"] and len(v["id"]) == 11 for v in vids))

    def test_search_paste_link_and_empty(self):
        ytmusic.set_post(down_post)
        self.assertEqual(server.api_music_search({"q": ""})["items"], [])
        r = server.api_music_search({"q": "https://music.youtube.com/watch?v=dQw4w9WgXcQ"})
        self.assertEqual(r["resolved"]["type"], "video")

    def test_artist_and_songs(self):
        ytmusic.set_post(ok_post)
        a = server.api_music_artist({"id": A})
        self.assertEqual(a["name"], "Coldplay")
        s = server.api_music_artist_songs({"id": A})
        self.assertGreaterEqual(len(s["items"]), 2)

    def test_artist_bad_id_and_down(self):
        ytmusic.set_post(ok_post)
        with self.assertRaises(server.ApiError):
            server.api_music_artist({"id": "not an id"})
        ytmusic.set_post(down_post)
        with self.assertRaises(server.ApiError):
            server.api_music_album({"id": "MPREb_parachutes1"})

    def test_album(self):
        ytmusic.set_post(ok_post)
        al = server.api_music_album({"id": "MPREb_parachutes1"})
        self.assertEqual(len(al["items"]), 2)

    def test_music_thumbnails_allowed_in_rooms(self):
        import rooms
        self.assertEqual(rooms.safe_thumb("https://lh3.googleusercontent.com/x=w320", "abcdefghijk"), "https://lh3.googleusercontent.com/x=w320")
        self.assertTrue(rooms.safe_thumb("https://evil.example/x.jpg", "abcdefghijk").startswith("https://i.ytimg.com/"))


class EnvFileTests(unittest.TestCase):
    def test_parse_and_precedence(self):
        import envfile, tempfile
        text = "# comment\nA=1\nexport B = 'two words'\nC=\"q\"\nD=x # trailing\nbad line\n"
        self.assertEqual(envfile.parse(text), {"A": "1", "B": "two words", "C": "q", "D": "x"})
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, ".env")
            open(path, "w").write("A=file\nNEW=file\n")
            env = {"A": "real"}
            names = envfile.load([path, os.path.join(d, "missing")], env)
            self.assertEqual(env, {"A": "real", "NEW": "file"})
            self.assertEqual(names, ["NEW"])


if __name__ == "__main__":
    unittest.main()
