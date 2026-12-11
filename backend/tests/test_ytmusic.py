"""YouTube Music parsers and flows, against responses shaped like music.youtube.com's real ones (no network)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ytmusic  # noqa: E402


# ---- builders that mimic the structure of the real responses --------------------------------------------------
def runs(*parts):
    out = []
    for p in parts:
        if isinstance(p, tuple):
            text, bid, page = p
            out.append({"text": text, "navigationEndpoint": {"browseEndpoint": {"browseId": bid, "browseEndpointContextSupportedConfigs": {
                "browseEndpointContextMusicConfig": {"pageType": page}}}}})
        else:
            out.append({"text": p})
    return {"runs": out}


def thumb(url="https://lh3.googleusercontent.com/abc=w60-h60-l90-rj", w=60):
    return {"musicThumbnailRenderer": {"thumbnail": {"thumbnails": [{"url": url, "width": w, "height": w},
                                                                    {"url": url.replace("w60-h60", "w226-h226"), "width": 226, "height": 226}]}}}


def song_row(vid, title, artists, album=None, dur="3:45", label=None):
    sub = []
    if label:
        sub += [label, " • "]
    for i, (n, aid) in enumerate(artists):
        sub += ([" & "] if i else []) + [(n, aid, ytmusic.PAGE_ARTIST)]
    if album:
        sub += [" • ", (album[0], album[1], ytmusic.PAGE_ALBUM)]
    sub += [" • ", dur]
    return {"musicResponsiveListItemRenderer": {
        "thumbnail": thumb(), "playlistItemData": {"videoId": vid},
        "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": runs(title)}},
                        {"musicResponsiveListItemFlexColumnRenderer": {"text": runs(*sub)}}]}}


def artist_row(bid, name, sub="12.3M subscribers"):
    return {"musicResponsiveListItemRenderer": {
        "thumbnail": thumb(), "navigationEndpoint": {"browseEndpoint": {"browseId": bid, "browseEndpointContextSupportedConfigs": {
            "browseEndpointContextMusicConfig": {"pageType": ytmusic.PAGE_ARTIST}}}},
        "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": runs(name)}},
                        {"musicResponsiveListItemFlexColumnRenderer": {"text": runs("Artist", " • ", sub)}}]}}


def album_row(bid, title, artist_name, year="2019"):
    return {"musicResponsiveListItemRenderer": {
        "thumbnail": thumb(), "navigationEndpoint": {"browseEndpoint": {"browseId": bid, "browseEndpointContextSupportedConfigs": {
            "browseEndpointContextMusicConfig": {"pageType": ytmusic.PAGE_ALBUM}}}},
        "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": runs(title)}},
                        {"musicResponsiveListItemFlexColumnRenderer": {"text": runs("Album", " • ", (artist_name, "UCartist000000000000000A", ytmusic.PAGE_ARTIST), " • ", year)}}]}}


def card(title, bid, page, sub, thumb_url="https://lh3.googleusercontent.com/card=w226-h226-l90-rj"):
    return {"musicTwoRowItemRenderer": {
        "title": runs((title, bid, page)),
        "subtitle": runs(*sub),
        "thumbnailRenderer": {"musicThumbnailRenderer": {"thumbnail": {"thumbnails": [{"url": thumb_url, "width": 226, "height": 226}]}}},
        "navigationEndpoint": {"browseEndpoint": {"browseId": bid, "browseEndpointContextSupportedConfigs": {
            "browseEndpointContextMusicConfig": {"pageType": page}}}}}}


def vid(n):
    return ("vid%08d" % n)[:11]


ARTIST_ID = "UCartist000000000000000A"
SEARCH = {"contents": {"tabbedSearchResultsRenderer": {"tabs": [{"tabRenderer": {"content": {"sectionListRenderer": {"contents": [
    {"musicCardShelfRenderer": {
        "title": runs(("Coldplay", ARTIST_ID, ytmusic.PAGE_ARTIST)), "subtitle": runs("Artist", " • ", "40M subscribers"),
        "thumbnail": thumb(), "contents": []}},
    {"musicShelfRenderer": {"title": runs("Songs"), "contents": [
        song_row(vid(1), "Yellow", [("Coldplay", ARTIST_ID)], ("Parachutes", "MPREb_parachutes1"), "4:29", "Song"),
        song_row(vid(2), "Fix You", [("Coldplay", ARTIST_ID), ("Someone", "UCother00000000000000000")], ("X&Y", "MPREb_xandy00001"), "4:55", "Song"),
        song_row(vid(3), "Clocks (live video)", [("Coldplay", ARTIST_ID)], None, "5:07", "Video")],
        "continuations": [{"nextContinuationData": {"continuation": "TOKEN1"}}]}},
    {"musicShelfRenderer": {"title": runs("Albums"), "contents": [album_row("MPREb_parachutes1", "Parachutes", "Coldplay", "2000")]}},
    {"musicShelfRenderer": {"title": runs("Artists"), "contents": [artist_row("UCartist2000000000000000B", "Coldplay Tribute", "2K subscribers")]}},
]}}}}]}}}

ARTIST = {
    "header": {"musicImmersiveHeaderRenderer": {
        "title": runs("Coldplay"), "description": runs("British band."),
        "thumbnail": thumb("https://lh3.googleusercontent.com/hdr=w60-h60-l90-rj"),
        "subscriptionButton": {"subscribeButtonRenderer": {"longSubscriberCountText": runs("40M subscribers")}},
        "startRadioButton": {"buttonRenderer": {"navigationEndpoint": {"watchEndpoint": {"videoId": vid(1), "playlistId": "RDEMabcdefghijklmnop"}}}},
        "playButton": {"buttonRenderer": {"navigationEndpoint": {"watchEndpoint": {"videoId": vid(2), "playlistId": "OLAK5uy_x"}}}}}},
    "contents": {"singleColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": {"content": {"sectionListRenderer": {"contents": [
        {"musicShelfRenderer": {"title": runs("Songs"), "bottomEndpoint": {"browseEndpoint": {"browseId": "VLPLsongsPlaylist0001"}},
                                "contents": [song_row(vid(1), "Yellow", [], ("Parachutes", "MPREb_parachutes1"), "4:29"),
                                             song_row(vid(2), "Fix You", [], None, "4:55")]}},
        {"musicCarouselShelfRenderer": {
            "header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Albums"), "moreContentButton": {"buttonRenderer": {
                "navigationEndpoint": {"browseEndpoint": {"browseId": "MPADalbums"}}}}}},
            "contents": [card("Parachutes", "MPREb_parachutes1", ytmusic.PAGE_ALBUM, ["Album", " • ", "2000"]),
                         card("X&Y", "MPREb_xandy00001", ytmusic.PAGE_ALBUM, ["Album", " • ", "2005"])]}},
        {"musicCarouselShelfRenderer": {
            "header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Singles")}},
            "contents": [card("Higher Power", "MPREb_higherpower", ytmusic.PAGE_ALBUM, ["Single", " • ", "2021"])]}},
        {"musicCarouselShelfRenderer": {
            "header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Fans might also like")}},
            "contents": [card("Keane", "UCartist2000000000000000B", ytmusic.PAGE_ARTIST, ["1M subscribers"])]}},
    ]}}}}]}}}

ALBUM = {
    "header": {"musicResponsiveHeaderRenderer": {
        "title": runs("Parachutes"), "subtitle": runs("Album", " • ", "2000"),
        "straplineTextOne": runs(("Coldplay", ARTIST_ID, ytmusic.PAGE_ARTIST)),
        "thumbnail": thumb("https://lh3.googleusercontent.com/alb=w60-h60-l90-rj")}},
    "microformat": {"microformatDataRenderer": {"urlCanonical": "https://music.youtube.com/playlist?list=OLAK5uy_" + "a" * 33}},
    "contents": {"twoColumnBrowseResultsRenderer": {"secondaryContents": {"sectionListRenderer": {"contents": [
        {"musicShelfRenderer": {"contents": [
            {"musicResponsiveListItemRenderer": {"playlistItemData": {"videoId": vid(11)}, "flexColumns": [
                {"musicResponsiveListItemFlexColumnRenderer": {"text": runs("Don't Panic")}}],
                "fixedColumns": [{"musicResponsiveListItemFixedColumnRenderer": {"text": runs("2:17")}}]}},
            {"musicResponsiveListItemRenderer": {"playlistItemData": {"videoId": vid(12)}, "flexColumns": [
                {"musicResponsiveListItemFlexColumnRenderer": {"text": runs("Shiver")}}],
                "fixedColumns": [{"musicResponsiveListItemFixedColumnRenderer": {"text": runs("5:00")}}]}}]}}]}}}}}


class ParseTests(unittest.TestCase):
    def test_song_row(self):
        r = SEARCH["contents"]["tabbedSearchResultsRenderer"]["tabs"][0]["tabRenderer"]["content"]["sectionListRenderer"]["contents"][1]["musicShelfRenderer"]["contents"][1]
        it = ytmusic.parse_row(r["musicResponsiveListItemRenderer"])
        self.assertEqual((it["kind"], it["id"], it["title"]), ("video", vid(2), "Fix You"))
        self.assertEqual(it["channel"], "Coldplay, Someone")
        self.assertEqual(it["artist_id"], ARTIST_ID)
        self.assertEqual(it["album"], "X&Y")
        self.assertEqual(it["duration"], 295)
        self.assertTrue(it["music"])
        self.assertIn("w320-h320", it["thumbnail"])

    def test_search_all(self):
        ytmusic.set_post(lambda ep, body, q: SEARCH)
        res = ytmusic.search("coldplay")
        kinds = [i["kind"] for i in res["items"]]
        self.assertEqual(kinds[0], "artist")                          # top result first
        self.assertTrue(res["items"][0]["top"])
        self.assertEqual(kinds.count("video"), 3)
        self.assertIn("album", kinds)
        self.assertEqual(res["next"], "TOKEN1")
        self.assertEqual(len({(i["kind"], i["id"]) for i in res["items"]}), len(res["items"]))

    def test_search_filter_and_empty(self):
        seen = {}
        def post(ep, body, q):
            seen.update(ep=ep, body=body, q=q)
            return SEARCH
        ytmusic.set_post(post)
        res = ytmusic.search("coldplay", "songs")
        self.assertEqual(seen["body"]["params"], ytmusic.FILTERS["songs"])
        self.assertEqual(seen["body"]["context"]["client"]["clientName"], "WEB_REMIX")
        self.assertTrue(all(i["kind"] == "video" for i in res["items"]))
        self.assertEqual(ytmusic.search("   ")["items"], [])
        res2 = ytmusic.search("coldplay", "songs", token="TOKEN1")
        self.assertIn("ctoken=TOKEN1", seen["q"])
        self.assertIsNone(res2["top"])

    def test_artist_page(self):
        ytmusic.set_post(lambda ep, body, q: ARTIST)
        a = ytmusic.artist(ARTIST_ID)
        self.assertEqual(a["name"], "Coldplay")
        self.assertEqual(a["subscribers"], "40M subscribers")
        self.assertEqual([s["id"] for s in a["songs"]], [vid(1), vid(2)])
        self.assertEqual(a["songs"][0]["channel"], "Coldplay")      # rows on the artist page carry no artist: filled in
        self.assertEqual(a["songs_playlist"], "PLsongsPlaylist0001")
        self.assertEqual([x["title"] for x in a["albums"]], ["Parachutes", "X&Y"])
        self.assertEqual(a["albums"][0]["year"], 2000)
        self.assertEqual(a["albums_more"], "MPADalbums")
        self.assertEqual([x["title"] for x in a["singles"]], ["Higher Power"])
        self.assertEqual([x["title"] for x in a["related"]], ["Keane"])
        self.assertEqual(a["radio"], "RDEMabcdefghijklmnop")
        self.assertTrue(a["thumbnail"].startswith("https://"))

    def test_album(self):
        ytmusic.set_post(lambda ep, body, q: ALBUM)
        al = ytmusic.album("MPREb_parachutes1")
        self.assertEqual((al["title"], al["channel"], al["year"]), ("Parachutes", "Coldplay", 2000))
        self.assertEqual([t["id"] for t in al["items"]], [vid(11), vid(12)])
        self.assertEqual(al["items"][0]["channel"], "Coldplay")
        self.assertEqual(al["items"][0]["album"], "Parachutes")
        self.assertEqual((al["artist_id"], al["items"][0]["artist_id"]), (ARTIST_ID, ARTIST_ID))
        self.assertEqual(al["items"][1]["duration"], 300)
        self.assertEqual(al["playlist"], "OLAK5uy_" + "a" * 33)
        self.assertTrue(al["items"][0]["thumbnail"].startswith("https://lh3"))

    def test_bad_ids_rejected(self):
        for bad in ("", "x", "javascript:alert(1)", "UC", "../etc"):
            with self.assertRaises(ytmusic.MusicError):
                ytmusic.norm_browse_id(bad)
        self.assertEqual(ytmusic.norm_browse_id(ARTIST_ID), ARTIST_ID)

    def test_garbage_is_tolerated(self):
        for junk in ({}, {"contents": None}, {"a": [1, 2, {"musicResponsiveListItemRenderer": 5}]}):
            self.assertEqual(ytmusic.collect_items(junk), [])
        ytmusic.set_post(lambda ep, body, q: {"error": {"message": "nope"}})
        with self.assertRaises(ytmusic.MusicError):
            ytmusic.search("x")


class SongsOfArtistTests(unittest.TestCase):
    def playlist_resp(self, ids, nxt=None):
        resp = {"header": {"musicDetailHeaderRenderer": {"title": runs("Songs")}},
                "contents": {"musicPlaylistShelfRenderer": {"contents": [song_row(i, "T " + i, [("Coldplay", ARTIST_ID)]) for i in ids]}}}
        if nxt:
            resp["contents"]["musicPlaylistShelfRenderer"]["continuations"] = [{"nextContinuationData": {"continuation": nxt}}]
        return resp

    def test_follows_continuations_and_dedupes(self):
        pages = {"first": self.playlist_resp([vid(i) for i in range(1, 11)], "c2"), "c2": self.playlist_resp([vid(i) for i in range(9, 21)])}
        def post(ep, body, q):
            if ep == "browse" and body.get("browseId") == ARTIST_ID:
                return ARTIST
            if "ctoken=c2" in q:
                return pages["c2"]
            if body.get("browseId") == "VLPLsongsPlaylist0001":
                return pages["first"]
            raise AssertionError((ep, body, q))
        ytmusic.set_post(post)
        res = ytmusic.artist_songs(ARTIST_ID)
        ids = [s["id"] for s in res["items"]]
        self.assertEqual(len(ids), 20)
        self.assertEqual(len(set(ids)), 20)
        self.assertEqual(res["artist"]["name"], "Coldplay")

    def test_falls_back_to_albums(self):
        art = dict(ARTIST)
        art["contents"] = {"singleColumnBrowseResultsRenderer": {"tabs": [{"tabRenderer": {"content": {"sectionListRenderer": {"contents": [
            {"musicShelfRenderer": {"title": runs("Songs"), "contents": [song_row(vid(1), "Yellow", [], None, "4:29")]}},
            {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Albums")}},
                                            "contents": [card("Parachutes", "MPREb_parachutes1", ytmusic.PAGE_ALBUM, ["Album", " • ", "2000"])]}}]}}}}]}}
        def post(ep, body, q):
            return art if body.get("browseId") == ARTIST_ID else ALBUM
        ytmusic.set_post(post)
        res = ytmusic.artist_songs(ARTIST_ID)
        self.assertEqual({s["id"] for s in res["items"]}, {vid(1), vid(11), vid(12)})


class SectionsTests(unittest.TestCase):
    def test_home_sections(self):
        resp = {"contents": {"x": [{"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Quick picks")}},
                                    "contents": [song_row(vid(5), "A", [("B", ARTIST_ID)])]}},
                                   {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": runs("Empty")}}, "contents": []}}]}}
        ytmusic.set_post(lambda ep, body, q: resp)
        h = ytmusic.home()
        self.assertEqual([s["title"] for s in h["sections"]], ["Quick picks"])


def tearDownModule():
    ytmusic.set_post(None)


if __name__ == "__main__":
    unittest.main()
