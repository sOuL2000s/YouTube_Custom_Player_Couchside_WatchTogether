"""Spotify support for Couchside.

Two layers, so the Spotify mode is useful with or without credentials:

* Keyless (always on): paste any open.spotify.com link or spotify: URI. Metadata comes from Spotify's public oEmbed
  endpoint, and playback happens in Spotify's official embedded player in the browser (which plays whole songs for
  people who are logged in to Spotify in that browser, and 30-second previews for everyone else).
* With a free Spotify developer app (env SPOTIFY_CLIENT_ID + SPOTIFY_CLIENT_SECRET): search for songs, albums, artists,
  playlists and podcasts, open an album / playlist / artist / show as a list of tracks, and "new releases".
  Only the public catalogue is used (client-credentials flow): the server never sees anybody's Spotify account.

"Full songs via YouTube": match_youtube() picks the YouTube video that is most likely the same recording, so a track
can be played in full by everybody in a Watch Together room, no Spotify account needed.

Item ids look like ``sp_<type>_<22 chars>``, e.g. ``sp_track_4uLU6hMCjMI75M1A2tKUQC``.
"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

TYPES = ("track", "album", "playlist", "artist", "show", "episode")
SPOTIFY_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")
ITEM_ID_RE = re.compile(r"^sp_(track|album|playlist|artist|show|episode)_([A-Za-z0-9]{22})$")
_URI_RE = re.compile(r"^spotify:(?:user:[^:]+:)?(track|album|playlist|artist|show|episode):([A-Za-z0-9]{22})$", re.I)
_HOSTS = ("open.spotify.com", "play.spotify.com", "spotify.link")
API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
OEMBED = "https://open.spotify.com/oembed?url="
# artwork only ever comes from Spotify's own image hosts
IMG_HOSTS = ("i.scdn.co", "mosaic.scdn.co", "image-cdn-ak.spotifycdn.com", "image-cdn-fa.spotifycdn.com",
             "thumbnail-cdn.spotifycdn.com", "t.scdn.co", "seed-mix-image.spotifycdn.com", "lineup-images.scdn.co",
             "wrapped-images.spotifycdn.com", "mosaic.spotifycdn.com")


class SpotifyError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def payload(self):
        return {"error": self.message, "code": self.code}


# --------------------------------------------------------------------------- #
#  Pure helpers
# --------------------------------------------------------------------------- #
def parse_spotify(text):
    """'https://open.spotify.com/intl-de/track/ID?si=x', 'spotify:album:ID' -> ('album', 'ID'); anything else -> None."""
    s = str(text or "").strip()
    if not s:
        return None
    m = _URI_RE.match(s)
    if m:
        return m.group(1).lower(), m.group(2)
    if not re.match(r"^[a-z][a-z0-9+.-]*://", s, re.I):
        if not re.match(r"^(?:www\.)?(?:open|play)\.spotify\.com/", s, re.I):
            return None
        s = "https://" + s
    try:
        url = urllib.parse.urlsplit(s)
    except ValueError:
        return None
    host = (url.hostname or "").lower()
    if host not in _HOSTS and host != "www.open.spotify.com":
        return None
    segs = [urllib.parse.unquote(x) for x in url.path.split("/") if x]
    # /intl-xx/track/ID, /embed/track/ID, /user/NAME/playlist/ID
    while segs and (re.match(r"^intl-[a-z]{2}(?:-[a-z]{2})?$", segs[0], re.I) or segs[0] in ("embed", "embed-podcast")):
        segs.pop(0)
    if len(segs) >= 3 and segs[0] == "user" and segs[2] == "playlist":
        segs = segs[2:]
    if len(segs) >= 2 and segs[0].lower() in TYPES and SPOTIFY_ID_RE.match(segs[1]):
        return segs[0].lower(), segs[1]
    return None


def item_id(typ, sid):
    return f"sp_{typ}_{sid}"


def split_item_id(value):
    m = ITEM_ID_RE.match(value or "") if isinstance(value, str) else None
    return (m.group(1), m.group(2)) if m else None


def uri_for(value):
    parts = split_item_id(value)
    return f"spotify:{parts[0]}:{parts[1]}" if parts else None


def safe_image(url):
    if not isinstance(url, str) or len(url) > 300:
        return None
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    return url if p.scheme == "https" and (p.hostname or "") in IMG_HOSTS else None


def best_image(images, want=300):
    """Smallest image that is at least `want` wide (or the biggest there is)."""
    good = [i for i in (images or []) if isinstance(i, dict) and safe_image(i.get("url"))]
    if not good:
        return None
    sized = sorted(good, key=lambda i: i.get("width") or 0)
    for i in sized:
        if (i.get("width") or 0) >= want:
            return i["url"]
    return sized[-1]["url"]


def _artists(obj):
    return ", ".join(a.get("name", "") for a in (obj.get("artists") or []) if isinstance(a, dict) and a.get("name"))


def make_item(typ, sid, title, subtitle="", thumb=None, duration=None, **extra):
    return {"kind": "spotify", "id": item_id(typ, sid), "title": (title or "Spotify")[:200], "channel": (subtitle or "")[:120],
            "channel_id": None, "channel_handle": None, "duration": duration, "thumbnail": safe_image(thumb),
            "live_status": None, "is_short": False, "view_count": None, "timestamp": None,
            "spotify": {"type": typ, "id": sid, **extra}}


def item_from_api(obj, typ=None, fallback_thumb=None):
    """Spotify Web API object (track / album / playlist / artist / show / episode) -> our item shape (or None)."""
    if not isinstance(obj, dict):
        return None
    typ = typ or obj.get("type")
    sid = obj.get("id")
    if typ not in TYPES or not isinstance(sid, str) or not SPOTIFY_ID_RE.match(sid):
        return None
    ms = obj.get("duration_ms")
    dur = int(round(ms / 1000)) if isinstance(ms, (int, float)) and ms > 0 else None
    album = obj.get("album") if isinstance(obj.get("album"), dict) else {}
    thumb = best_image(obj.get("images") or album.get("images")) or fallback_thumb
    if typ == "track":
        sub = _artists(obj)
        extra = {"album": album.get("name") or "", "artists": [a.get("name") for a in obj.get("artists") or [] if isinstance(a, dict) and a.get("name")][:6],
                 "isrc": ((obj.get("external_ids") or {}).get("isrc") or "")[:16]}
    elif typ == "album":
        sub = _artists(obj) or "Album"
        extra = {"tracks": obj.get("total_tracks")}
    elif typ == "playlist":
        sub = (obj.get("owner") or {}).get("display_name") or "Playlist"
        extra = {"tracks": (obj.get("tracks") or {}).get("total")}
    elif typ == "artist":
        sub = "Artist"
        extra = {"genres": [g for g in (obj.get("genres") or []) if isinstance(g, str)][:5]}
    elif typ == "show":
        sub = obj.get("publisher") or "Podcast"
        extra = {}
    else:  # episode
        sub = (obj.get("show") or {}).get("name") or "Episode"
        extra = {}
        thumb = thumb or best_image((obj.get("show") or {}).get("images"))
    extra = {k: v for k, v in extra.items() if v not in (None, "", [])}
    return make_item(typ, sid, obj.get("name"), sub, thumb, dur, **extra)


def item_from_oembed(typ, sid, data):
    if not isinstance(data, dict):
        return make_item(typ, sid, "Spotify", typ.capitalize())
    title = str(data.get("title") or "Spotify")
    return make_item(typ, sid, title, {"track": "Song", "album": "Album", "playlist": "Playlist", "artist": "Artist",
                                       "show": "Podcast", "episode": "Episode"}[typ], data.get("thumbnail_url"))


# --- choosing the YouTube video for a Spotify track ------------------------- #
_NOISE = re.compile(r"\b(official|video|audio|lyrics?|lyric video|hd|hq|4k|remaster(?:ed)?|visuali[sz]er|music video|mv)\b|[\(\)\[\]\-–—|·:,!?\"']", re.I)


def _words(text):
    return {w for w in _NOISE.sub(" ", (text or "").lower()).split() if len(w) > 1}


def score_match(track, cand):
    """Higher is better. `track`: {title, artists[], duration}, `cand`: a YouTube item {title, channel, duration}."""
    want = _words(track.get("title"))
    have = _words(cand.get("title")) | _words(cand.get("channel"))
    if not want:
        return 0.0
    score = 3.0 * len(want & have) / len(want)
    artists = [_words(a) for a in track.get("artists") or [] if a]
    if artists:
        hit = sum(1 for a in artists if a and a <= have)
        score += 1.5 * hit / len(artists)
    td, cd = track.get("duration"), cand.get("duration")
    if td and cd:
        diff = abs(td - cd)
        score += 2.0 if diff <= 3 else 1.5 if diff <= 8 else 0.5 if diff <= 20 else -2.0 if diff > 60 else -0.5
    low = (cand.get("title") or "").lower()
    ch = (cand.get("channel") or "").lower()
    if "topic" in ch and "- topic" in ch:
        score += 1.2                              # YouTube's auto-generated "Artist - Topic" channels carry the album audio
    if any(a and a.lower() in ch for a in track.get("artists") or []):
        score += 0.6
    for bad in ("cover", "karaoke", "instrumental", "reaction", "slowed", "sped up", "8d", "nightcore", "live at", "tutorial", "remix"):
        if bad in low and bad not in (track.get("title") or "").lower():
            score -= 1.5
    if cand.get("live_status") in ("is_live", "is_upcoming"):
        score -= 5
    return score


def pick_match(track, candidates, minimum=2.2):
    best, best_s = None, minimum
    for c in candidates or []:
        if not isinstance(c, dict) or c.get("kind", "video") != "video" or not c.get("id"):
            continue
        s = score_match(track, c)
        if s > best_s:
            best, best_s = c, s
    return best


# --------------------------------------------------------------------------- #
#  Client
# --------------------------------------------------------------------------- #
def http_json(url, method="GET", headers=None, body=None, timeout=8):
    """Network hop, replaceable in tests. `body` may be bytes (form post)."""
    req = urllib.request.Request(url, data=body, method=method, headers={"Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.loads(res.read(2_000_000).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise SpotifyError(exc.code, "spotify_http", f"Spotify answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise SpotifyError(502, "spotify_unreachable", "Spotify could not be reached from the server") from exc


class Spotify:
    def __init__(self, env=None, fetch=None, clock=time.time):
        self.env = os.environ if env is None else env
        self.fetch = fetch or http_json
        self.clock = clock
        self._token = None
        self._expires = 0.0
        self._lock = threading.Lock()
        self._cache = {}

    # -- configuration ------------------------------------------------------
    @property
    def client_id(self):
        return (self.env.get("SPOTIFY_CLIENT_ID") or "").strip()

    @property
    def market(self):
        m = (self.env.get("SPOTIFY_MARKET") or "US").strip().upper()
        return m if re.match(r"^[A-Z]{2}$", m) else "US"

    def configured(self):
        return bool(self.client_id and (self.env.get("SPOTIFY_CLIENT_SECRET") or "").strip())

    def status(self):
        return {"configured": self.configured(), "market": self.market}

    # -- auth + calls -------------------------------------------------------
    def token(self):
        if not self.configured():
            raise SpotifyError(501, "spotify_not_configured",
                               "Search needs a free Spotify developer app (SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET on the server). You can still paste any Spotify link.")
        with self._lock:
            if self._token and self.clock() < self._expires - 30:
                return self._token
            raw = f"{self.client_id}:{self.env.get('SPOTIFY_CLIENT_SECRET', '').strip()}".encode()
            data = self.fetch(TOKEN_URL, method="POST", body=b"grant_type=client_credentials",
                              headers={"Authorization": "Basic " + base64.b64encode(raw).decode(),
                                       "Content-Type": "application/x-www-form-urlencoded"})
            tok = data.get("access_token") if isinstance(data, dict) else None
            if not tok:
                raise SpotifyError(502, "spotify_auth", "Spotify did not accept the server's credentials")
            self._token = tok
            self._expires = self.clock() + float(data.get("expires_in") or 3600)
            return tok

    def call(self, path, **params):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        key = url
        hit = self._cache.get(key)
        if hit and self.clock() - hit[0] < 300:
            return hit[1]
        try:
            data = self.fetch(url, headers={"Authorization": "Bearer " + self.token()})
        except SpotifyError as exc:
            if exc.status == 401:                       # token revoked early: get a new one once
                self._token = None
                data = self.fetch(url, headers={"Authorization": "Bearer " + self.token()})
            elif exc.status == 404:
                raise SpotifyError(404, "not_found", "Spotify could not find that") from exc
            elif exc.status == 429:
                raise SpotifyError(429, "rate_limited", "Spotify is rate-limiting the server. Try again in a moment.") from exc
            else:
                raise
        if len(self._cache) > 300:
            self._cache.clear()
        self._cache[key] = (self.clock(), data)
        return data

    # -- features -----------------------------------------------------------
    def oembed(self, typ, sid):
        url = f"https://open.spotify.com/{typ}/{sid}"
        try:
            data = self.fetch(OEMBED + urllib.parse.quote(url, safe=""))
        except SpotifyError:
            data = None
        return item_from_oembed(typ, sid, data)

    def resolve(self, typ, sid):
        """One item for a pasted link. Rich with credentials, oEmbed otherwise."""
        if typ not in TYPES or not SPOTIFY_ID_RE.match(sid or ""):
            raise SpotifyError(400, "bad_request", "That is not a Spotify link")
        if self.configured():
            try:
                obj = self.call(f"/{typ}s/{sid}", market=self.market)
                it = item_from_api(obj, typ)
                if it:
                    return it
            except SpotifyError as exc:
                if exc.code in ("not_found", "rate_limited"):
                    raise
        return self.oembed(typ, sid)

    def search(self, q, types=("track", "album", "artist", "playlist", "show"), limit=12):
        q = (q or "").strip()[:200]
        types = [t for t in types if t in TYPES and t != "episode"] or ["track"]
        if not q:
            return {"query": q, "groups": {}}
        data = self.call("/search", q=q, type=",".join(types + (["episode"] if "show" in types else [])), limit=max(1, min(limit, 30)), market=self.market)
        groups = {}
        for t in types + (["episode"] if "show" in types else []):
            box = data.get(t + "s") if isinstance(data, dict) else None
            items = [item_from_api(o, t) for o in (box or {}).get("items", []) if o]
            groups[t] = [i for i in items if i]
        return {"query": q, "groups": groups}

    def collection(self, typ, sid, limit=100):
        """The playable list of an album / playlist / artist (top tracks) / show (episodes)."""
        if typ not in ("album", "playlist", "artist", "show"):
            raise SpotifyError(400, "bad_request", "That kind of item has no track list")
        head_obj = self.call(f"/{typ}s/{sid}", market=self.market) if typ != "playlist" else self.call(f"/playlists/{sid}", market=self.market, fields="id,name,images,owner(display_name),tracks(total)")
        head = item_from_api(head_obj, typ)
        if not head:
            raise SpotifyError(404, "not_found", "Spotify could not find that")
        items = []
        if typ == "album":
            thumb = best_image(head_obj.get("images"))
            for t in (head_obj.get("tracks") or {}).get("items", [])[:limit]:
                if isinstance(t, dict) and t.get("id") and not t.get("is_local"):
                    it = item_from_api({**t, "album": {"name": head_obj.get("name"), "images": head_obj.get("images")}}, "track", fallback_thumb=thumb)
                    if it:
                        items.append(it)
        elif typ == "playlist":
            data = self.call(f"/playlists/{sid}/tracks", market=self.market, limit=min(limit, 100),
                             fields="items(track(id,name,type,duration_ms,artists(name),album(name,images),external_ids(isrc),is_local))")
            for row in data.get("items", []):
                t = (row or {}).get("track")
                if isinstance(t, dict) and t.get("id") and not t.get("is_local") and t.get("type", "track") == "track":
                    it = item_from_api(t, "track")
                    if it:
                        items.append(it)
        elif typ == "artist":
            data = self.call(f"/artists/{sid}/top-tracks", market=self.market)
            items = [i for i in (item_from_api(t, "track") for t in data.get("tracks", [])) if i]
        else:
            data = self.call(f"/shows/{sid}/episodes", market=self.market, limit=min(limit, 50))
            thumb = best_image(head_obj.get("images"))
            items = [i for i in (item_from_api({**e, "show": {"name": head_obj.get("name"), "images": head_obj.get("images")}}, "episode", fallback_thumb=thumb)
                                 for e in data.get("items", []) if e) if i]
        return {"head": head, "items": items}

    def new_releases(self, limit=20):
        data = self.call("/browse/new-releases", country=self.market, limit=max(1, min(limit, 30)))
        return {"items": [i for i in (item_from_api(a, "album") for a in (data.get("albums") or {}).get("items", [])) if i]}

    def artist_search(self, name):
        """The id of the best artist hit for a name (used by the taste profile to build 'made for you' shelves)."""
        data = self.call("/search", q=name[:100], type="artist", limit=1, market=self.market)
        items = ((data.get("artists") or {}).get("items")) or []
        return item_from_api(items[0], "artist") if items else None
