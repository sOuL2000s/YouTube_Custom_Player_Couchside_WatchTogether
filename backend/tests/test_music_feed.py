"""Music feed: ranking (pure), radio parser, and /api/music/foryou end to end with a fake YouTube Music."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fake_ytdlp  # noqa: E402
fake_ytdlp.install()
import recommend  # noqa: E402
import server  # noqa: E402
import ytmusic  # noqa: E402
import test_ytmusic as T  # noqa: E402

A1, A2, A3 = "UCartist000000000000000A", "UCartist2000000000000000B", "UCartist3000000000000000C"


def vid(n):
    return "mus%08d" % n


def song(n, artist, aid, title=None):
    return {"kind": "video", "id": vid(n), "title": title or f"Song {n}", "channel": artist, "artist_id": aid, "music": True, "duration": 200}


def prof(**kw):
    base = {"artists": [{"id": A1, "name": "Band", "w": 10}, {"id": A2, "name": "Other", "w": 4}], "seeds": [{"id": vid(900), "title": "Seed song", "channel": "Band"}],
            "seen": [], "dismissed": [], "blocked_artists": [], "plays": 20}
    base.update(kw)
    return recommend.clean_music_profile(base)


class RankMusicTests(unittest.TestCase):
    def pools(self):
        return [("artist", "Band", [song(i, "Band", A1) for i in range(1, 9)], 1.0),
                ("artist", "Other", [song(20 + i, "Other", A2) for i in range(1, 5)], 0.4),
                ("related", "Band", [song(40 + i, "Newcomer", A3) for i in range(1, 6)], 1.0),
                ("radio", "Seed song", [song(60 + i, f"Radio {i}", None) for i in range(1, 6)], 0.6)]

    def test_clean_profile(self):
        p = recommend.clean_music_profile({"artists": [{"id": "bad id", "name": "X", "w": 3}, {"name": "Zero", "w": 0}, "junk"],
                                            "seeds": [{"id": "short"}], "seen": ["nope", vid(1)]})
        self.assertEqual(p["artists"], [{"id": None, "name": "X", "w": 3.0}])
        self.assertEqual(p["seeds"], [])
        self.assertEqual(p["seen"], [vid(1)])
        self.assertEqual(recommend.clean_music_profile(None)["artists"], [])

    def test_ranking_rules(self):
        out = recommend.rank_music(prof(), self.pools(), limit=20)
        ids = [s["id"] for s in out]
        self.assertEqual(len(ids), len(set(ids)))
        per = {}
        for s in out:
            per[s["channel"]] = per.get(s["channel"], 0) + 1
        self.assertLessEqual(per["Band"], 5)
        for a, b in zip(out, out[1:]):
            self.assertNotEqual(a["channel"], b["channel"], "never two in a row from one artist")
        self.assertTrue(out[0]["reason"].startswith("Because you listen to Band"))
        self.assertTrue(any(s["reason"].startswith("Fans of Band") for s in out))
        self.assertTrue(any(s["reason"].startswith("More like") for s in out))
        self.assertTrue(all(s["reason"] for s in out))

    def test_exclusions(self):
        p = prof(dismissed=[vid(1)], blocked_artists=["other"], seen=[vid(2)])
        out = recommend.rank_music(p, self.pools(), limit=30)
        ids = {s["id"] for s in out}
        self.assertNotIn(vid(1), ids)
        self.assertFalse(any(s["channel"] == "Other" for s in out))
        self.assertGreater(len(out), 5)
        order = [s["id"] for s in out]
        self.assertTrue(vid(2) not in order or order.index(vid(2)) > 3)        # heard recently: not at the top

    def test_cold_start(self):
        p = recommend.clean_music_profile({})
        self.assertTrue(recommend.music_is_cold(p))
        out = recommend.rank_music(p, [("charts", "Quick picks", [song(i, f"A{i}", None) for i in range(1, 6)], 0.3)])
        self.assertEqual(out[0]["reason"], "Popular right now")

    def test_key_ignores_seen(self):
        self.assertEqual(recommend.music_key(prof(seen=[vid(1)])), recommend.music_key(prof(seen=[vid(2)])))
        self.assertNotEqual(recommend.music_key(prof()), recommend.music_key(prof(blocked_artists=["x"])))


RADIO = {"contents": {"singleColumnMusicWatchNextResultsRenderer": {"tabbedRenderer": {"watchNextTabbedResultsRenderer": {"tabs": [{"tabRenderer": {"content": {
    "musicQueueRenderer": {"content": {"playlistPanelRenderer": {"contents": [
        {"playlistPanelVideoRenderer": {"videoId": vid(900), "title": T.runs("Seed song"), "lengthText": T.runs("3:30"),
                                        "longBylineText": T.runs(("Band", A1, ytmusic.PAGE_ARTIST), " • ", ("The Record", "MPREb_record000001", ytmusic.PAGE_ALBUM), " • ", "2019"),
                                        "thumbnail": {"thumbnails": [{"url": "https://lh3.googleusercontent.com/r=w60-h60", "width": 60, "height": 60}]}}},
        {"playlistPanelVideoWrapperRenderer": {"primaryRenderer": {"playlistPanelVideoRenderer": {"videoId": vid(901), "title": T.runs("Next one"), "lengthText": T.runs("2:59"),
                                        "longBylineText": T.runs(("Someone", A3, ytmusic.PAGE_ARTIST)), "thumbnail": {"thumbnails": []}}}}}]}}}}}}]}}}}}


class RadioTests(unittest.TestCase):
    def tearDown(self):
        ytmusic.set_post(None)

    def test_radio_parser(self):
        seen = {}
        ytmusic.set_post(lambda ep, body, q: seen.update(ep=ep, body=body) or RADIO)
        r = ytmusic.radio(vid(900))
        self.assertEqual(seen["ep"], "next")
        self.assertEqual(seen["body"]["playlistId"], "RDAMVM" + vid(900))
        self.assertEqual([s["id"] for s in r["items"]], [vid(900), vid(901)])
        self.assertEqual((r["items"][0]["channel"], r["items"][0]["album"], r["items"][0]["duration"]), ("Band", "The Record", 210))
        self.assertEqual(r["items"][1]["artist_id"], A3)
        with self.assertRaises(ytmusic.MusicError):
            ytmusic.radio("bad")


class ForYouApiTests(unittest.TestCase):
    def setUp(self):
        server.MUSIC_CACHE.data.clear()
        server.CACHE.data.clear() if hasattr(server.CACHE, "data") else None

    def tearDown(self):
        ytmusic.set_post(None)

    def fake(self, ep, body, q):
        bid = body.get("browseId", "")
        if ep == "next":
            return RADIO
        if bid in (A1, A2, A3):
            name = {A1: "Band", A2: "Other", A3: "Newcomer"}[bid]
            base = {A1: 100, A2: 200, A3: 300}[bid]
            art = {"header": {"musicImmersiveHeaderRenderer": {"title": T.runs(name), "thumbnail": T.thumb()}},
                   "contents": {"x": [
                       {"musicShelfRenderer": {"title": T.runs("Songs"), "contents": [T.song_row(vid(base + i), f"{name} hit {i}", [(name, bid)]) for i in range(5)]}},
                       {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Albums")}},
                                                       "contents": [T.card(f"{name} album", "MPREb_" + name.lower() + "00001", ytmusic.PAGE_ALBUM, ["Album", " • ", "2024"])]}},
                       {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Fans might also like")}},
                                                       "contents": [T.card("Newcomer", A3, ytmusic.PAGE_ARTIST, ["5K subscribers"])] if bid != A3 else []}}]}}
            return art
        raise ytmusic.MusicError("unexpected " + ep)

    def test_feed(self):
        ytmusic.set_post(self.fake)
        body = {"profile": {"artists": [{"id": A1, "name": "Band", "w": 8}, {"id": A2, "name": "Other", "w": 3}], "seeds": [{"id": vid(900), "title": "Seed song", "channel": "Band"}],
                            "seen": [vid(100)], "dismissed": [vid(101)], "blocked_artists": [], "plays": 12}, "limit": 20}
        r = server.api_music_foryou(body)
        ids = [s["id"] for s in r["songs"]]
        self.assertGreater(len(ids), 8)
        self.assertNotIn(vid(101), ids)
        self.assertFalse(r["cold"])
        self.assertIn("Band", {a["title"] for a in r["artists"]})
        self.assertTrue(r["albums"])
        self.assertTrue(any(a["id"] == A3 for a in r["discover"]))
        self.assertTrue(all(s["music"] and s["reason"] for s in r["songs"]))

    def test_cold_uses_home(self):
        home = {"contents": {"x": [{"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Quick picks")}},
                                                                   "contents": [T.song_row(vid(500 + i), f"Pick {i}", [(f"Artist {i}", A3)]) for i in range(8)]}}]}}
        ytmusic.set_post(lambda ep, body, q: home)
        r = server.api_music_foryou({"profile": {}})
        self.assertTrue(r["cold"])
        self.assertTrue(r["songs"])
        self.assertEqual(r["songs"][0]["reason"], "Popular right now")

    def test_falls_back_when_music_is_down(self):
        def down(ep, body, q):
            raise ytmusic.MusicError("down")
        ytmusic.set_post(down)
        r = server.api_music_foryou({"profile": {"artists": [{"name": "Some Band", "w": 5}], "plays": 5}})
        self.assertTrue(r["songs"])


if __name__ == "__main__":
    unittest.main()
