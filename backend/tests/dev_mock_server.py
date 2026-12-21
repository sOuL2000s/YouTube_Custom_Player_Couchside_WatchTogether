"""Run the real server with the fake yt-dlp (no network): python backend/tests/dev_mock_server.py [port]"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import fake_ytdlp
fake_ytdlp.install()
if len(sys.argv) > 1:
    os.environ["PORT"] = sys.argv[1]
import server


def _fake_feed(channel_id):
    """Offline stand-in for YouTube's public channel RSS: three videos per channel, deterministic ids."""
    import hashlib
    entries = []
    for i in range(3):
        vid = hashlib.sha1(f"{channel_id}{i}".encode()).hexdigest()[:11]
        entries.append(f'<entry><yt:videoId>{vid}</yt:videoId><title>{channel_id[2:6]} upload {i}</title>'
                       f'<author><name>Chan {channel_id[2:6]}</name></author><published>2025-0{i + 1}-15T10:00:00+00:00</published>'
                       f'<media:group><media:community><media:statistics views="{100 * (i + 1)}"/></media:community></media:group></entry>')
    return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" '
            'xmlns:media="http://search.yahoo.com/mrss/"><title>x</title>' + "".join(entries) + '</feed>').encode()


server.FEEDS.set_fetch(_fake_feed)


def _fake_music():
    """Offline stand-in for YouTube Music's web API (MUSIC_MOCK=off makes it fail, to exercise the fallbacks)."""
    import ytmusic
    import test_ytmusic as T
    A1, A2 = "UCartist000000000000000A", "UCartist2000000000000000B"
    def vid(n):
        return "mus%08d" % n
    def songs(start, count, artist="Band", aid=A1):
        return [T.song_row(vid(start + i), f"Song {start + i}", [(artist, aid)], ("The Record", "MPREb_record000001"), "3:%02d" % (10 + i)) for i in range(count)]
    def post(endpoint, body, query):
        if os.environ.get("MUSIC_MOCK") == "off":
            raise ytmusic.MusicError("mock: YouTube Music is down")
        bid = body.get("browseId", "")
        if endpoint == "search":
            if "ctoken" in query:
                return {"contents": {"x": [{"musicShelfRenderer": {"contents": songs(900, 3)}}]}}
            q = (body.get("query") or "").lower()
            if "nothing" in q:
                return {"contents": {}}
            shelves = [
                {"musicCardShelfRenderer": {"title": T.runs(("Band", A1, ytmusic.PAGE_ARTIST)), "subtitle": T.runs("Artist", " • ", "1M subscribers"), "thumbnail": T.thumb(), "contents": []}},
                {"musicShelfRenderer": {"title": T.runs("Songs"), "contents": songs(1, 5), "continuations": [{"nextContinuationData": {"continuation": "NEXT1"}}]}},
                {"musicShelfRenderer": {"title": T.runs("Albums"), "contents": [T.album_row("MPREb_record000001", "The Record", "Band", "2019")]}},
                {"musicShelfRenderer": {"title": T.runs("Artists"), "contents": [T.artist_row(A1, "Band"), T.artist_row(A2, "Other Band", "10K subscribers")]}},
            ]
            return {"contents": {"tabbedSearchResultsRenderer": {"tabs": [{"tabRenderer": {"content": {"sectionListRenderer": {"contents": shelves}}}}]}}}
        if endpoint == "browse":
            if "ctoken=" in query:
                tok = query.split("ctoken=")[1].split("&")[0]
                if tok == "PLNEXT":
                    return {"contents": {"musicPlaylistShelfRenderer": {"contents": songs(60, 12)}}}
            if bid == "FEmusic_home":
                return {"contents": {"x": [{"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Quick picks")}}, "contents": songs(200, 6, "Mixed")}}]}}
            if bid == "FEmusic_new_releases_albums":
                return {"contents": {"x": [T.album_row("MPREb_record000001", "The Record", "Band", "2019")]}}
            if bid in (A1, A2):
                name = "Band" if bid == A1 else "Other Band"
                art = {"header": {"musicImmersiveHeaderRenderer": {"title": T.runs(name), "description": T.runs("A very good band."), "thumbnail": T.thumb("https://lh3.googleusercontent.com/hdr=w60-h60-l90-rj"),
                                                                    "subscriptionButton": {"subscribeButtonRenderer": {"longSubscriberCountText": T.runs("1M subscribers")}}}},
                       "contents": {"x": [
                           {"musicShelfRenderer": {"title": T.runs("Songs"), "bottomEndpoint": {"browseEndpoint": {"browseId": "VLPLband0000000001"}}, "contents": songs(1, 5, name, bid)[:5]}},
                           {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Albums")}}, "contents": [T.card("The Record", "MPREb_record000001", ytmusic.PAGE_ALBUM, ["Album", " • ", "2019"])]}},
                           {"musicCarouselShelfRenderer": {"header": {"musicCarouselShelfBasicHeaderRenderer": {"title": T.runs("Fans might also like")}}, "contents": [T.card("Other Band", A2, ytmusic.PAGE_ARTIST, ["10K subscribers"])]}}]}}
                return art
            if bid == "VLPLband0000000001":
                return {"header": {"musicDetailHeaderRenderer": {"title": T.runs("Songs")}},
                        "contents": {"musicPlaylistShelfRenderer": {"contents": songs(1, 30), "continuations": [{"nextContinuationData": {"continuation": "PLNEXT"}}]}}}
            if bid.startswith("MPREb_"):
                hdr = {"musicResponsiveHeaderRenderer": {"title": T.runs("The Record"), "subtitle": T.runs("Album", " • ", "2019"), "straplineTextOne": T.runs(("Band", A1, ytmusic.PAGE_ARTIST)), "thumbnail": T.thumb()}}
                return {"header": hdr, "contents": {"musicShelfRenderer": {"contents": [
                    {"musicResponsiveListItemRenderer": {"playlistItemData": {"videoId": vid(300 + i)}, "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": T.runs(f"Track {i}")}}],
                                                         "fixedColumns": [{"musicResponsiveListItemFixedColumnRenderer": {"text": T.runs("3:30")}}]}} for i in range(1, 5)]}}}
            if bid.startswith("VL"):
                return {"header": {"musicDetailHeaderRenderer": {"title": T.runs("Mock playlist")}}, "contents": {"musicPlaylistShelfRenderer": {"contents": songs(400, 6)}}}
        raise ytmusic.MusicError("mock: unknown request")
    ytmusic.set_post(post)


_fake_music()


def _fake_archive():
    """Offline stand-in for archive.org's search + metadata APIs (two films, one album, one emulated game)."""
    import archive
    def getter(url, **_k):
        if "advancedsearch" in url:
            kind = "audio" if "mediatype%3Aaudio" in url else "software" if "mediatype%3Asoftware" in url else "movies"
            docs = {"movies": [{"identifier": "test_film", "title": "Test Film", "creator": ["Filmmaker"], "year": 1931}, {"identifier": "other_film", "title": "Other Film", "year": 1950}],
                    "audio": [{"identifier": "test_album", "title": "Test Album", "creator": "Band", "year": 1999}],
                    "software": [{"identifier": "test_game", "title": "Test Game", "year": 1985}]}[kind]
            return {"response": {"docs": docs}}
        ident = url.rsplit("/", 1)[-1]
        if ident == "test_film":
            return {"metadata": {"title": "Test Film", "creator": "Filmmaker", "mediatype": "movies"}, "files": [{"name": "test_film.mp4", "format": "h.264", "size": "9000", "length": "4"}]}
        if ident == "test_album":
            return {"metadata": {"title": "Test Album", "creator": "Band", "mediatype": "audio"},
                    "files": [{"name": "t2.mp3", "format": "VBR MP3", "track": "2", "title": "Second"}, {"name": "t1.mp3", "format": "VBR MP3", "track": "1", "title": "First"}]}
        if ident == "test_game":
            return {"metadata": {"title": "Test Game", "mediatype": "software"}, "files": [{"name": "game.zip", "format": "ZIP"}]}
        return {"metadata": {"title": ident, "mediatype": "movies"}, "files": []}
    archive._get_json = getter


if os.environ.get("ARCHIVE_MOCK", "1") != "off":
    _fake_archive()

server.main()
