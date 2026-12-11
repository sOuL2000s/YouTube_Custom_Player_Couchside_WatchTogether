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


def _fake_spotify():
    """Offline stand-in for Spotify's Web API + oEmbed (SPOTIFY_MOCK=off leaves the server without credentials)."""
    import spotify
    def sid(n):
        return ("%022d" % n)
    img = [{"url": "https://i.scdn.co/image/fake", "width": 300}]
    def track(n, name="Song", artist="Band"):
        return {"type": "track", "id": sid(n), "name": f"{name} {n}", "duration_ms": 200000 + n * 1000, "artists": [{"name": artist}],
                "album": {"name": "Record", "images": img}, "external_ids": {"isrc": "X"}}
    album_tracks = [track(i, "Album song") for i in (11, 12, 13)]
    album = {"type": "album", "id": sid(100), "name": "The Record", "artists": [{"name": "Band"}], "images": img, "total_tracks": 3,
             "tracks": {"items": album_tracks}}
    artist = {"type": "artist", "id": sid(300), "name": "Band", "images": img, "genres": ["indie"]}
    def fetch(url, method="GET", headers=None, body=None, timeout=8):
        if "top-tracks" in url:
            return {"tracks": [track(21, "Top"), track(22, "Top")]}
        if "/artists/" in url:
            return artist
        if "oembed" in url:
            return {"title": "Pasted thing", "thumbnail_url": "https://i.scdn.co/image/fake"}
        if "/api/token" in url:
            return {"access_token": "T", "expires_in": 3600}
        if "/search" in url:
            return {"tracks": {"items": [track(1), track(2)]}, "albums": {"items": [album]}, "artists": {"items": [artist]},
                    "playlists": {"items": []}, "shows": {"items": []}, "episodes": {"items": []}}
        if "/albums/" in url:
            return album
        if "/tracks/" in url:
            return track(int(url.split("/tracks/")[1].split("?")[0][-6:] or 1))
        if "new-releases" in url:
            return {"albums": {"items": [album]}}
        raise spotify.SpotifyError(404, "spotify_http", "nope")
    env = {} if os.environ.get("SPOTIFY_MOCK") == "off" else {"SPOTIFY_CLIENT_ID": "x", "SPOTIFY_CLIENT_SECRET": "y"}
    server.SPOTIFY = spotify.Spotify(env=env, fetch=fetch)


_fake_spotify()
server.main()
