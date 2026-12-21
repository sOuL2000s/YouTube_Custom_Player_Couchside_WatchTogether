#!/usr/bin/env python3
"""
YouTube Custom Player - backend
===============================

A small, dependency-light API (only ``yt-dlp``) that powers the frontend:

    GET /api/health | /api/ping      liveness probe (also reports the yt-dlp version)
    GET /api/search                  mixed search: videos, playlists, channels, live
                                     (?q=&page=&size=&type=&date=&duration=&sort=)
    GET /api/suggest?q=              YouTube autocomplete
    GET /api/refine?q=               "related searches" chips
    GET /api/video?id=               rich metadata (description, chapters, counts ...)
    GET /api/playlist?url=|list=     playlist / album / mix, paginated (?start=&limit=)
    GET /api/channel?ref=&tab=       channel header + videos / shorts / live / playlists
    GET /api/related?id=             "up next" recommendations (YouTube mix radio)
    GET /api/comments?id=            top / newest comments
    GET /api/resolve?q=              classify any pasted URL / ID / handle
    GET /api/oembed?id=              tiny metadata fallback that never needs yt-dlp
    GET /api/home?topic=&page=       curated home-page shelves (cached, stale-while-revalidate, RSS fallback)
    GET /api/feed?channels=UC..,UC.. latest uploads of many channels (public RSS)
    GET /api/music/search | home | new | artist | songs | album | playlist   YouTube Music catalogue (see ytmusic.py)
    POST /api/foryou                 personalised feed from a taste summary (see recommend.py)
    GET /api/link/convert?u=&offset=&limit=   a Spotify link as YouTube Music songs, paged (spotify_convert.py)
    GET /api/room/ice                STUN/TURN servers for voice, video and screen sharing (WebRTC)

    Torrent mode (see torrent_api.py / torrent_search.py; the torrents themselves run in the browser, nothing is stored here):
    GET /api/torrent/search | resolve | status | metafile
    GET /api/music/lyrics?title=&artist=&album=&duration=   synced lyrics (backend/lyrics.py)

    Watch Together (see rooms.py - rooms, chat, shared queue and a synced playback clock):
    POST /api/room/create | join | event | leave      JSON bodies
    GET  /api/room/stream?code=&token=                Server-Sent Events (live room updates)
    GET  /api/room/info?code=   /api/room/time        invite preview / clock offset

It also serves the ``frontend/`` folder (with a single-page-app fallback so that
``/watch?v=...`` style links work), so ``python server.py`` is all you need locally.

Environment variables (all optional)
------------------------------------
PORT                 port to listen on (default 8000)
YT_COOKIES           contents of a Netscape cookies.txt  (helps when YouTube shows a
                     "sign in to confirm you're not a bot" wall to data-centre IPs)
YT_COOKIES_FILE      path to a cookies.txt file (alternative to YT_COOKIES)
YT_PROXY             proxy URL passed to yt-dlp, e.g. http://user:pass@host:port
YT_MAX_CONCURRENCY   max simultaneous yt-dlp extractions (default 6)
YT_DEBUG             set to 1 to log every request
MUSIC_REGION         two-letter country for YouTube Music results (default US, e.g. IN)
.env                 optional file with KEY=value lines (see backend/envfile.py); real environment variables win
STUN_URLS, TURN_URLS, TURN_SECRET | TURN_USERNAME + TURN_CREDENTIAL   see backend/ice.py (voice/video relay)
TORRENT_KEY          optional shared key for the torrent search/relay endpoints (torrents themselves run in the browser)
WEBTORRENT_TRACKERS  comma separated wss:// trackers for in-browser torrents (default: a public WebRTC list)
TORRENT_MIRRORS      extra mirror sites, e.g. "1337x=https://my.mirror;tpb=https://apibay.example"
"""

import base64
import http.server
import json
import os
import queue as queue_mod
import re
import socketserver
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import envfile
envfile.load()                         # optional .env next to the project (real environment variables win)

import feed as feed_mod
import ice as ice_mod
import voice as voice_mod
import spotify_convert
import links as links_mod
import lyrics as lyrics_mod
import ytmusic
import recommend as recommend_mod
import innertube
import rooms as rooms_mod
import ytdl_env
import torrent_api
import torrent_server
import archive as archive_mod
import torrent_search
import keepalive
from rooms import RoomError

try:  # the API degrades gracefully (static files + oEmbed) if yt-dlp is missing
    import yt_dlp
except Exception:  # pragma: no cover
    yt_dlp = None

# --------------------------------------------------------------------------- #
#  Configuration
# --------------------------------------------------------------------------- #
PORT = int(os.environ.get("PORT", "8000"))
DEBUG = os.environ.get("YT_DEBUG", "") not in ("", "0", "false")
DIRECTORY = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.abspath(os.path.join(DIRECTORY, "..", "frontend"))
if not os.path.isdir(FRONTEND_DIR):
    FRONTEND_DIR = DIRECTORY

MAX_CONCURRENCY = max(1, int(os.environ.get("YT_MAX_CONCURRENCY", "6")))
_extract_slots = threading.BoundedSemaphore(MAX_CONCURRENCY)
# comment extraction is slow (it can take a minute): it gets its own small pool so it can never starve search / home
_comment_slots = threading.BoundedSemaphore(2)
SLOT_WAIT = 25          # seconds a request waits for a free yt-dlp slot before it answers "busy" (the client retries)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _setup_cookies():
    """Return a private, writable copy of the cookies file (or None)."""
    raw = os.environ.get("YT_COOKIES", "").strip()
    path = os.environ.get("YT_COOKIES_FILE", "").strip()
    try:
        if raw:
            fd, tmp = tempfile.mkstemp(prefix="yt_cookies_", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(raw.replace("\\n", "\n") + "\n")
            return tmp
        if path and os.path.isfile(path):
            fd, tmp = tempfile.mkstemp(prefix="yt_cookies_", suffix=".txt")
            os.close(fd)
            with open(path, "rb") as src, open(tmp, "wb") as dst:
                dst.write(src.read())
            return tmp
    except Exception as exc:  # pragma: no cover
        print(f"[warn] could not set up cookies: {exc}")
    return None


COOKIE_FILE = _setup_cookies()
PROXY = os.environ.get("YT_PROXY", "").strip() or None


# --------------------------------------------------------------------------- #
#  Tiny TTL cache
# --------------------------------------------------------------------------- #
class TTLCache:
    """Entries stay readable for ``stale`` seconds after they expire, so a failing upstream can still be answered."""

    def __init__(self, max_items=800):
        self._data = {}
        self._lock = threading.Lock()
        self._max = max_items

    def get(self, key):
        """Fresh value or None."""
        with self._lock:
            hit = self._data.get(key)
            if not hit or hit[0] < time.time():
                return None
            return hit[2]

    def get_any(self, key):
        """(value, fresh) - the value may be stale; (None, False) when unknown or gone."""
        with self._lock:
            hit = self._data.get(key)
            if not hit:
                return None, False
            fresh_until, stale_until, value = hit
            now = time.time()
            if stale_until < now:
                self._data.pop(key, None)
                return None, False
            return value, fresh_until >= now

    def set(self, key, value, ttl, stale=0):
        with self._lock:
            if len(self._data) >= self._max:
                now = time.time()
                for k in [k for k, (_f, st, _v) in self._data.items() if st < now]:
                    self._data.pop(k, None)
                while len(self._data) >= self._max:  # still full: drop oldest
                    self._data.pop(next(iter(self._data)), None)
            now = time.time()
            self._data[key] = (now + ttl, now + ttl + stale, value)


CACHE = TTLCache()


def cached(key, ttl, producer):
    hit = CACHE.get(key)
    if hit is not None:
        return hit
    value = producer()
    CACHE.set(key, value, ttl)
    return value


_inflight = set()
_inflight_lock = threading.Lock()


def swr(key, ttl, producer, stale=6 * 3600):
    """Stale-while-revalidate: fresh -> return it; stale -> return it now and refresh in the background;
    nothing cached -> produce synchronously. If producing fails and a stale copy exists, that is returned instead."""
    value, fresh = CACHE.get_any(key)
    if value is not None and fresh:
        return value
    if value is not None:
        with _inflight_lock:
            start_refresh = key not in _inflight
            _inflight.add(key)
        if start_refresh:
            def refresh():
                try:
                    CACHE.set(key, producer(), ttl, stale)
                except Exception:
                    pass
                finally:
                    with _inflight_lock:
                        _inflight.discard(key)
            threading.Thread(target=refresh, daemon=True).start()
        return value
    fresh_value = producer()
    CACHE.set(key, fresh_value, ttl, stale)
    return fresh_value


# --------------------------------------------------------------------------- #
#  Errors
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    def __init__(self, status, code, message, hint=None, detail=None):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message
        self.hint, self.detail = hint, detail

    def payload(self):
        out = {"error": self.message, "code": self.code}
        if self.hint:
            out["hint"] = self.hint
        if self.detail:
            out["detail"] = self.detail
        return out


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def translate_error(exc):
    """Map a yt-dlp / network exception to a friendly ApiError."""
    if isinstance(exc, ApiError):
        return exc
    raw = _ANSI.sub("", str(exc)).strip()
    low = raw.lower()
    detail = raw[-300:]
    if "sign in to confirm" in low or "not a bot" in low:
        return ApiError(
            503, "bot_check",
            "YouTube is asking this server to prove it is not a bot.",
            hint="Self-hosting? Provide cookies via the YT_COOKIES env var (see README).",
            detail=detail)
    if "private" in low and ("playlist" in low or "video" in low):
        return ApiError(403, "private", "This item is private.", detail=detail)
    if "members-only" in low or "join this channel" in low:
        return ApiError(403, "members_only", "This is members-only content.", detail=detail)
    if "confirm your age" in low or "age-restricted" in low or "inappropriate for some users" in low:
        return ApiError(403, "age_restricted", "This is age-restricted.", detail=detail)
    if "429" in low or "too many requests" in low:
        return ApiError(429, "rate_limited", "YouTube is rate-limiting the server. Try again shortly.", detail=detail)
    if "timed out" in low or "timeout" in low:
        return ApiError(504, "timeout", "YouTube took too long to respond.", detail=detail)
    if any(s in low for s in ("does not exist", "not found", "unavailable", "removed", "terminated",
                              "no longer available", "is not a valid", "404")):
        return ApiError(404, "not_found", "That item is not available on YouTube.", detail=detail)
    return ApiError(502, "extract_failed", "Could not load this from YouTube.", detail=detail)


# --------------------------------------------------------------------------- #
#  Input classification (mirrors frontend/assets/js/parse.js)
# --------------------------------------------------------------------------- #
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
BARE_PLAYLIST_RE = re.compile(
    r"^(?:PL[\w-]{16,}|UU[\w-]{22}|FL[\w-]{20,}|OLAK5uy_[\w-]{30,}|RD[\w-]{11,}|EC[\w-]{10,}|"
    r"UL[\w-]{10,}|TL[\w-]{10,}|PU[\w-]{10,}|RDMM|LM)$")
HANDLE_RE = re.compile(r"^@[\w.\-·]{3,60}$")
YT_HOST_RE = re.compile(
    r"^(?:(?:www|m|music|gaming|tv|studio)\.)?youtube(?:-nocookie)?\.com$|^youtu\.be$|^youtube\.googleapis\.com$",
    re.I)
RESERVED_PATHS = {
    "channel", "c", "user", "playlist", "watch", "w", "v", "embed", "e", "live", "watch_popup", "clip",
    "shorts", "movies", "results", "search", "shared", "hashtag", "trending", "explore", "feed", "feeds",
    "browse", "oembed", "get_video_info", "iframe_api", "s", "source", "storefront", "oops", "index",
    "account", "t", "about", "upload", "signin", "logout", "premium", "gaming", "music", "kids",
    "podcasts", "playables", "reporthistory", "tv", "yt", "attribution_link", "redirect", "pages",
}
CHANNEL_TABS = {
    "videos": "videos", "featured": "videos", "home": "videos", "about": "videos", "community": "videos",
    "shorts": "shorts", "streams": "streams", "live": "streams",
    "playlists": "playlists", "podcasts": "playlists", "releases": "playlists",
}


def parse_timestamp(value):
    """'90', '90s', '1m30s', '1h2m3s', '1:30', '1:02:03' -> seconds (or None)."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return int(float(s))
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{1,2})", s)
    if m:
        return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", s)
    if m and any(m.groups()):
        h, mi, se = (int(g or 0) for g in m.groups())
        return h * 3600 + mi * 60 + se
    return None


def looks_like_video_id(s):
    """An 11-char token is only treated as a video id when it *looks* random."""
    if not VIDEO_ID_RE.match(s):
        return False
    if re.search(r"[0-9_-]", s):
        return True
    return bool(re.search(r"[a-z]", s) and re.search(r"[A-Z]", s[1:]))


def _first(qs, *names):
    for n in names:
        if qs.get(n):
            return qs[n][0]
    return None


def parse_input(text, _depth=0):
    """Classify whatever the user typed / pasted. Never touches the network."""
    text = (text or "").strip()
    if not text:
        return {"type": "none"}

    # ---- not URL-ish: bare handle / ids / plain search text --------------------
    has_scheme = re.match(r"^[a-z][a-z0-9+.-]*://", text, re.I)
    looks_hostish = re.match(
        r"^(?:(?:www|m|music|gaming)\.)?(?:youtube(?:-nocookie)?\.com|youtu\.be)(?:[/?#]|$)", text, re.I)
    if not has_scheme and not looks_hostish:
        if HANDLE_RE.match(text):
            return {"type": "channel", "ref": text, "tab": "videos"}
        if CHANNEL_ID_RE.match(text):
            return {"type": "channel", "ref": text, "tab": "videos"}
        if BARE_PLAYLIST_RE.match(text):
            return {"type": "playlist", "list": text}
        if looks_like_video_id(text):
            return {"type": "video", "id": text}
        return {"type": "search", "q": text}

    try:
        url = urllib.parse.urlsplit(text if has_scheme else "https://" + text)
    except ValueError:
        return {"type": "search", "q": text}
    host = (url.hostname or "").lower()
    qs = urllib.parse.parse_qs(url.query)
    segs = [urllib.parse.unquote(s) for s in url.path.split("/") if s]

    # wrappers: google.com/url?q=..., youtube.com/redirect?q=..., attribution_link?u=...
    if _depth < 2:
        if host.endswith("google.com") and segs[:1] == ["url"]:
            inner = _first(qs, "q", "url")
            if inner:
                return parse_input(inner, _depth + 1)
        if YT_HOST_RE.match(host) and segs[:1] == ["redirect"]:
            inner = _first(qs, "q")
            if inner:
                return parse_input(inner, _depth + 1)
        if YT_HOST_RE.match(host) and segs[:1] == ["attribution_link"]:
            inner = _first(qs, "u")
            if inner:
                return parse_input("https://www.youtube.com" + inner, _depth + 1)

    if not YT_HOST_RE.match(host):
        return {"type": "search", "q": text, "not_youtube": True}

    start = parse_timestamp(_first(qs, "t", "start", "time_continue"))
    end = parse_timestamp(_first(qs, "end"))
    list_id = _first(qs, "list")
    index = _first(qs, "index")
    index = int(index) if index and index.isdigit() else None

    def video(vid, **extra):
        out = {"type": "video", "id": vid, "start": start, "end": end, "list": list_id, "index": index}
        out.update(extra)
        return out

    if host == "youtu.be":
        if segs and VIDEO_ID_RE.match(segs[0]):
            return video(segs[0])
        return {"type": "home"}

    head = segs[0] if segs else ""
    if not segs:
        return {"type": "home"}

    if head == "watch":
        v = _first(qs, "v")
        if v and VIDEO_ID_RE.match(v):
            return video(v)
        if list_id:
            return {"type": "playlist", "list": list_id, "index": index}
        return {"type": "home"}
    if head in ("embed", "v", "e", "w") and len(segs) > 1:
        if segs[1] == "videoseries" and list_id:
            return {"type": "playlist", "list": list_id, "index": index}
        if VIDEO_ID_RE.match(segs[1]):
            return video(segs[1])
    if head == "shorts" and len(segs) > 1 and VIDEO_ID_RE.match(segs[1]):
        return video(segs[1], short=True)
    if head == "live" and len(segs) > 1 and VIDEO_ID_RE.match(segs[1]):
        return video(segs[1], live=True)
    if head == "clip" and len(segs) > 1:
        return {"type": "clip", "id": segs[1]}
    if head == "playlist" and list_id:
        return {"type": "playlist", "list": list_id, "index": index}
    if head in ("results", "search"):
        q = _first(qs, "search_query", "q")
        return {"type": "search", "q": q} if q else {"type": "home"}
    if head == "hashtag" and len(segs) > 1:
        return {"type": "search", "q": "#" + segs[1]}
    if head == "feed":
        if len(segs) > 1 and segs[1] == "history":
            return {"type": "history"}
        return {"type": "home"}
    if head == "channel" and len(segs) > 1:
        return {"type": "channel", "ref": segs[1], "tab": CHANNEL_TABS.get(segs[2], "videos") if len(segs) > 2 else "videos"}
    if head in ("c", "user") and len(segs) > 1:
        return {"type": "channel", "ref": f"{head}/{segs[1]}", "tab": CHANNEL_TABS.get(segs[2], "videos") if len(segs) > 2 else "videos"}
    if head.startswith("@") and HANDLE_RE.match(head):
        return {"type": "channel", "ref": head, "tab": CHANNEL_TABS.get(segs[1], "videos") if len(segs) > 1 else "videos"}
    if head.lower() not in RESERVED_PATHS and re.match(r"^[\w.\-]+$", head):
        # legacy custom URLs: youtube.com/GoogleDevelopers
        return {"type": "channel", "ref": f"c/{head}", "tab": CHANNEL_TABS.get(segs[1], "videos") if len(segs) > 1 else "videos"}
    if list_id:
        return {"type": "playlist", "list": list_id, "index": index}
    v = _first(qs, "v")
    if v and VIDEO_ID_RE.match(v):
        return video(v)
    return {"type": "home"}


# --------------------------------------------------------------------------- #
#  YouTube search filter ("sp") encoder
# --------------------------------------------------------------------------- #
def _varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _pb_varint_field(field, value):
    return _varint(field << 3) + _varint(value)


SEARCH_SORT = {"relevance": None, "rating": 1, "date": 2, "views": 3}
SEARCH_TYPE = {"all": None, "video": 1, "channel": 2, "playlist": 3, "movie": 4}
SEARCH_DATE = {"any": None, "hour": 1, "today": 2, "week": 3, "month": 4, "year": 5}
SEARCH_DURATION = {"any": None, "short": 1, "long": 2, "medium": 3}  # <4 min, >20 min, 4-20 min
SEARCH_FEATURES = {"hd": 4, "subtitles": 5, "cc": 6, "3d": 7, "live": 8, "4k": 14, "360": 15, "hdr": 25}


def build_search_params(type_=None, sort=None, date=None, duration=None, features=()):
    """Build YouTube's base64 protobuf ``sp`` search filter. Returns None when no filter."""
    flt = b""
    fields = []
    if SEARCH_DATE.get(date):
        fields.append((1, SEARCH_DATE[date]))
    if SEARCH_TYPE.get(type_):
        fields.append((2, SEARCH_TYPE[type_]))
    if SEARCH_DURATION.get(duration):
        fields.append((3, SEARCH_DURATION[duration]))
    for name in features or ():
        if name in SEARCH_FEATURES:
            fields.append((SEARCH_FEATURES[name], 1))
    for field, value in sorted(fields):
        flt += _pb_varint_field(field, value)
    out = b""
    if SEARCH_SORT.get(sort):
        out += _pb_varint_field(1, SEARCH_SORT[sort])
    if flt:
        out += _varint((2 << 3) | 2) + _varint(len(flt)) + flt
    return base64.b64encode(out).decode("ascii") if out else None


# --------------------------------------------------------------------------- #
#  yt-dlp helpers
# --------------------------------------------------------------------------- #
def ytdlp_version():
    try:
        return yt_dlp.version.__version__ if yt_dlp else None
    except Exception:
        return None


def ytdlp_extract(url, *, flat=True, items=None, comments=None, slots=None):
    """Run one yt-dlp extraction (bounded concurrency) and return the info dict."""
    if yt_dlp is None:
        raise ApiError(503, "ytdlp_missing", "yt-dlp is not installed on the server.",
                       hint="Run: pip install -U yt-dlp")
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "skip_download": True,
        "socket_timeout": 20,
        "retries": 2,
        "extractor_retries": 2,
        "ignoreerrors": False,
        "ignore_no_formats_error": True,   # we only need metadata, never the media
        "check_formats": False,
        "extract_flat": "in_playlist" if flat else False,
        "extractor_args": {"youtubetab": {"approximate_date": ["true"]}},
    }
    if items:
        opts["playlist_items"] = items
        opts["lazy_playlist"] = True
    if not flat:
        opts["noplaylist"] = True
    if comments:
        opts["getcomments"] = True
        opts["extractor_args"]["youtube"] = {
            "max_comments": [str(comments["limit"]), str(comments["limit"]), "0", "0"],
            "comment_sort": [comments["sort"]],
        }
    if COOKIE_FILE:
        opts["cookiefile"] = COOKIE_FILE
    if PROXY:
        opts["proxy"] = PROXY
    yt_args = opts["extractor_args"].get("youtube")
    opts.update({k: v for k, v in ytdl_env.base_options().items() if k != "extractor_args"})
    for k, v in ytdl_env.base_options().get("extractor_args", {}).items():
        opts["extractor_args"][k] = {**(yt_args or {}), **v} if k == "youtube" else v
    pool = slots or _extract_slots
    if not pool.acquire(timeout=SLOT_WAIT):
        raise ApiError(503, "busy", "The server is busy right now. Trying again in a moment.", detail="all extraction slots in use")
    try:
        last = None
        for clients in ([None] if flat else ytdl_env.client_sets(with_cookies=bool(COOKIE_FILE))[:3]):
            o = opts
            if clients:                                    # the default clients were blocked: try others, one by one
                o = {**opts, "extractor_args": {**opts["extractor_args"], "youtube": {**opts["extractor_args"].get("youtube", {}), "player_client": clients}}}
            try:
                with yt_dlp.YoutubeDL(o) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info is None:
                        raise ApiError(404, "not_found", "That item is not available on YouTube.")
                    if flat and "entries" in info and info["entries"] is not None:
                        info = dict(info)
                        info["entries"] = list(info["entries"])  # drain lazily-produced entries
                    return info
            except ApiError:
                raise
            except Exception as exc:  # DownloadError, ExtractorError, socket errors ...
                last = exc
                if flat or not ytdl_env.looks_blocked(exc) or "playlist" in str(exc).lower():
                    break
        raise translate_error(last)
    finally:
        pool.release()


def _abs(url):
    if not url:
        return None
    url = str(url)
    return "https:" + url if url.startswith("//") else url


def best_thumb(e, want=320):
    """Pick a sensible thumbnail from a yt-dlp ``thumbnails`` list (or ``thumbnail``)."""
    thumbs = [t for t in (e.get("thumbnails") or []) if isinstance(t, dict) and t.get("url")]
    if thumbs:
        sized = sorted((t for t in thumbs if t.get("width")), key=lambda t: t["width"])
        for t in sized:
            if t["width"] >= want:
                return _abs(t["url"])
        if sized:
            return _abs(sized[-1]["url"])
        return _abs(thumbs[-1]["url"])
    return _abs(e.get("thumbnail"))


def video_thumb(vid):
    return f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg"


def _int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


UNAVAILABLE_TITLES = {"[private video]", "[deleted video]", "private video", "deleted video"}


def is_unavailable(e):
    title = str(e.get("title") or "").strip().lower()
    return title in UNAVAILABLE_TITLES or e.get("availability") == "private"


def classify_entry(e):
    url = str(e.get("url") or e.get("webpage_url") or "")
    eid = str(e.get("id") or "")
    ie = str(e.get("ie_key") or "").lower()
    if "/shorts/" in url:
        return "video"
    if "/hashtag/" in url:
        return None
    if re.search(r"/(?:channel/UC[\w-]{22}|@[^/?#]+)(?:[/?#]|$)", url) or (
            CHANNEL_ID_RE.match(eid) and "list=" not in url):
        return "channel"
    if "list=" in url and ("/playlist" in url or ie.startswith("youtubetab")) and "watch?v=" not in url:
        return "playlist"
    if "watch?v=" in url or ie == "youtube" or VIDEO_ID_RE.match(eid):
        return "video"
    return None


def handle_of(e):
    h = e.get("uploader_id") or e.get("channel_handle")
    if isinstance(h, str) and h.startswith("@"):
        return h
    m = re.search(r"/(@[^/?#]+)", str(e.get("uploader_url") or e.get("channel_url") or ""))
    return urllib.parse.unquote(m.group(1)) if m else None


def norm_video(e, fallback_channel=None):
    url = str(e.get("url") or e.get("webpage_url") or "")
    vid = str(e.get("id") or "")
    if not VIDEO_ID_RE.match(vid):
        m = re.search(r"(?:v=|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11})", url)
        if not m:
            return None
        vid = m.group(1)
    channel = e.get("channel") or e.get("uploader") or fallback_channel or ""
    return {
        "kind": "video",
        "id": vid,
        "title": e.get("title") or "Untitled",
        "channel": channel,
        "uploader": channel,                    # kept for older clients
        "channel_id": e.get("channel_id"),
        "channel_handle": handle_of(e),
        "duration": _int(e.get("duration")),
        "view_count": _int(e.get("view_count")),
        "viewers": _int(e.get("concurrent_view_count")),
        "timestamp": _int(e.get("timestamp") or e.get("release_timestamp")),
        "thumbnail": video_thumb(vid),
        "live_status": e.get("live_status"),
        "is_short": "/shorts/" in url,
        "verified": bool(e.get("channel_is_verified")),
        "description": (e.get("description") or "")[:240] or None,
    }


def norm_playlist(e):
    url = str(e.get("url") or "")
    pid = str(e.get("id") or "")
    m = re.search(r"[?&]list=([\w-]+)", url)
    if m:
        pid = m.group(1)
    if not pid:
        return None
    return {
        "kind": "playlist",
        "id": pid,
        "title": e.get("title") or "Playlist",
        "channel": e.get("channel") or e.get("uploader") or "",
        "channel_id": e.get("channel_id"),
        "channel_handle": handle_of(e),
        "thumbnail": best_thumb(e) or "",
        "video_count": _int(e.get("playlist_count") or e.get("n_entries")),
        "description": (e.get("description") or "")[:240] or None,
    }


def norm_channel(e):
    cid = str(e.get("channel_id") or e.get("id") or "")
    return {
        "kind": "channel",
        "id": cid,
        "handle": handle_of(e),
        "title": e.get("title") or e.get("channel") or "Channel",
        "thumbnail": best_thumb(e, 120) or "",
        "subscribers": _int(e.get("channel_follower_count")),
        "description": (e.get("description") or "")[:240] or None,
        "verified": bool(e.get("channel_is_verified")),
    }


def norm_entry(e, fallback_channel=None):
    if not isinstance(e, dict) or is_unavailable(e):
        return None
    kind = classify_entry(e)
    if kind == "video":
        return norm_video(e, fallback_channel)
    if kind == "playlist":
        return norm_playlist(e)
    if kind == "channel":
        return norm_channel(e)
    return None


def dedupe(items):
    seen, out = set(), []
    for it in items:
        key = (it["kind"], it["id"])
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


def int_param(params, name, default, lo, hi):
    try:
        v = int(params.get(name, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


# --------------------------------------------------------------------------- #
#  Endpoints  (each returns a JSON-serialisable dict / list)
# --------------------------------------------------------------------------- #
def api_ping(_p):
    return {"status": "ok", "message": "server is active", "ytdlp": ytdlp_version(),
            "cookies": bool(COOKIE_FILE), "proxy": bool(PROXY), "watch_together": True,
            "torrents": True, "music": True, **ROOMS.stats()}


def api_search(p):
    q = (p.get("q") or "").strip()
    if not q:
        return {"query": "", "page": 1, "items": [], "has_more": False}

    parsed = parse_input(q)
    if parsed["type"] not in ("search", "none"):
        return {"query": q, "page": 1, "items": [], "has_more": False, "resolved": parsed}

    page = int_param(p, "page", 1, 1, 50)
    size = int_param(p, "size", 24, 1, 50)
    ftype = (p.get("type") or "all").lower()
    date = (p.get("date") or "any").lower()
    duration = (p.get("duration") or "any").lower()
    sort = (p.get("sort") or "relevance").lower()

    features, type_ = [], ftype
    search_q = q
    if ftype == "live":
        features, type_ = ["live"], "all"
    elif ftype == "short":
        type_, duration = "video", "short"
        if "short" not in q.lower():
            search_q = q + " #shorts"
    sp = build_search_params(type_, sort, date, duration, features)

    def produce():
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(search_q)
        if sp:
            url += "&sp=" + urllib.parse.quote(sp, safe="")
        first = (page - 1) * size + 1
        info = ytdlp_extract(url, items=f"{first}-{first + size}")
        entries = info.get("entries") or []
        has_more = len(entries) > size          # we asked for size+1 to detect another page
        items = dedupe([n for n in (norm_entry(e) for e in entries[:size]) if n])
        if ftype == "short":
            items = [i for i in items if i["kind"] == "video"]
        return {"query": q, "page": page, "size": size, "type": ftype, "items": items, "has_more": has_more}

    return swr(("search", q, page, size, ftype, date, duration, sort), 600, produce)


SUGGEST_ENDPOINTS = (
    "https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&hl={hl}&q={q}",
    "https://suggestqueries-clients6.youtube.com/complete/search?client=youtube&ds=yt&hl={hl}&q={q}&xhr=t",
    "https://clients1.google.com/complete/search?client=youtube&ds=yt&hl={hl}&q={q}&gs_ri=youtube",
)


def parse_suggestions(raw):
    """Plain JSON (client=firefox) or the JSONP-ish / nested format of client=youtube -> list of strings."""
    raw = raw.strip()
    m = re.search(r"\[.*\]", raw, re.S)
    if not m:
        return []
    data = json.loads(m.group(0))
    sugg = data[1] if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list) else []
    out = []
    for item in sugg:
        text = item[0] if isinstance(item, list) and item else item
        if isinstance(text, str) and text.strip():
            out.append(re.sub(r"</?b>", "", text).strip())
    return out


def api_suggest(p):
    q = (p.get("q") or "").strip()
    if not q:
        return []
    hl = re.sub(r"[^A-Za-z-]", "", p.get("hl") or "en")[:8] or "en"

    def produce():
        last = None
        for template in SUGGEST_ENDPOINTS:            # each endpoint is blocked / rate limited independently
            url = template.format(hl=hl, q=urllib.parse.quote(q))
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": f"{hl},en;q=0.8"})
                with urllib.request.urlopen(req, timeout=4) as resp:
                    out = parse_suggestions(resp.read().decode("utf-8", errors="ignore"))
                if out:
                    return out[:12]
            except Exception as exc:
                last = exc
        if DEBUG and last:
            print("suggest error:", last)
        raise ApiError(502, "suggest_failed", "No suggestions right now.")

    try:
        return swr(("suggest", q.lower(), hl), 900, produce, stale=86400)
    except Exception:
        return []


def api_refine(p):
    q = (p.get("q") or "").strip()
    if not q:
        return []
    suffixes = [" songs", " live", " playlist", " best", " new"]

    def one(suffix):
        return api_suggest({"q": q + suffix, "hl": p.get("hl")})

    def produce():
        out, seen = [], {q.lower()}
        with ThreadPoolExecutor(max_workers=len(suffixes)) as pool:
            for res in pool.map(one, suffixes):
                for s in res:
                    if s.lower() not in seen and len(s) < 60:
                        seen.add(s.lower())
                        out.append(s)
        return out[:8]

    return cached(("refine", q.lower()), 900, produce)


# ---- oEmbed (works without yt-dlp and is rarely blocked) ------------------- #
def oembed(video_id):
    url = ("https://www.youtube.com/oembed?format=json&url=" +
           urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe=""))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        return {"id": video_id, "title": data.get("title"), "channel": data.get("author_name"),
                "channel_url": data.get("author_url"), "embeddable": True}
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):      # exists, but the owner disabled embedding
            return {"id": video_id, "embeddable": False}
        if exc.code == 404:
            return {"id": video_id, "not_found": True}
        raise


def api_oembed(p):
    vid = (p.get("id") or "").strip()
    if not VIDEO_ID_RE.match(vid):
        raise ApiError(400, "bad_id", "Invalid video id.")
    try:
        data = cached(("oembed", vid), 3600, lambda: oembed(vid))
    except Exception as exc:
        raise ApiError(502, "oembed_failed", "Could not reach YouTube oEmbed.", detail=str(exc)[:200])
    out = dict(data)
    out["kind"] = "video"
    out["thumbnail"] = video_thumb(vid)
    return out


# ---- single video ---------------------------------------------------------- #
def norm_video_info(info, vid):
    live_status = info.get("live_status")
    chapters = []
    for c in info.get("chapters") or []:
        if isinstance(c, dict) and c.get("title") is not None and c.get("start_time") is not None:
            chapters.append({"start": int(c["start_time"]), "end": _int(c.get("end_time")), "title": c["title"]})
    channel = info.get("channel") or info.get("uploader") or ""
    return {
        "kind": "video",
        "id": vid,
        "title": info.get("title") or "YouTube video",
        "description": (info.get("description") or "")[:6000],
        "channel": channel,
        "uploader": channel,
        "channel_id": info.get("channel_id"),
        "channel_handle": handle_of(info),
        "subscribers": _int(info.get("channel_follower_count")),
        "verified": bool(info.get("channel_is_verified")),
        "view_count": _int(info.get("view_count")),
        "like_count": _int(info.get("like_count")),
        "comment_count": _int(info.get("comment_count")),
        "duration": _int(info.get("duration")),
        "timestamp": _int(info.get("timestamp") or info.get("release_timestamp")),
        "upload_date": info.get("upload_date"),
        "live_status": live_status,
        "is_live": bool(info.get("is_live")) or live_status == "is_live",
        "chapters": chapters,
        "tags": (info.get("tags") or [])[:20],
        "categories": info.get("categories") or [],
        "age_limit": info.get("age_limit"),
        "availability": info.get("availability"),
        "embeddable": info.get("playable_in_embed"),
        "is_short": "/shorts/" in str(info.get("webpage_url") or ""),
        "thumbnail": video_thumb(vid),
        "source": "ytdlp",
    }


def _iso_to_epoch(text):
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)", text or "")
    if not m:
        return None
    import calendar
    return calendar.timegm((int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, 0, 0))


def norm_from_page(d, vid):
    """innertube.video_details() -> the same shape as norm_video_info() (a few fields stay empty)."""
    return {
        "kind": "video", "id": vid, "title": d.get("title") or "YouTube video",
        "description": (d.get("description") or "")[:6000],
        "channel": d.get("channel") or "", "uploader": d.get("channel") or "",
        "channel_id": d.get("channel_id"), "channel_handle": None, "subscribers": None, "verified": False,
        "view_count": d.get("view_count"), "like_count": None, "comment_count": None,
        "duration": d.get("duration"), "timestamp": _iso_to_epoch(d.get("publish_date")),
        "upload_date": (d.get("publish_date") or "")[:10].replace("-", "") or None,
        "live_status": d.get("live_status"), "is_live": bool(d.get("is_live")),
        "chapters": [], "tags": d.get("tags") or [], "categories": [d["category"]] if d.get("category") else [],
        "age_limit": None, "availability": None, "embeddable": d.get("embeddable"),
        "is_short": False, "thumbnail": video_thumb(vid), "source": "page", "partial": True,
    }


_prefetching = set()


def prefetch_comments(vid):
    """Warm the comment cache right after a video's details were read, so they are there when the person scrolls."""
    if CACHE.get(("comments", vid, "top", 30)) is not None or vid in _prefetching:
        return
    _prefetching.add(vid)

    def run():
        try:
            api_comments({"id": vid, "limit": "30"})
        except Exception:
            pass
        finally:
            _prefetching.discard(vid)
    threading.Thread(target=run, daemon=True).start()


def api_video(p):
    vid = (p.get("id") or "").strip()
    if not VIDEO_ID_RE.match(vid):
        raise ApiError(400, "bad_id", "Invalid video id.")
    lite = p.get("lite") in ("1", "true")

    def light():
        meta = oembed(vid)
        if meta.get("not_found"):
            raise ApiError(404, "not_found", "That video is not available on YouTube.")
        return {"kind": "video", "id": vid, "title": meta.get("title") or "YouTube video",
                "channel": meta.get("channel") or "", "uploader": meta.get("channel") or "",
                "embeddable": meta.get("embeddable"), "thumbnail": video_thumb(vid), "source": "oembed"}

    if lite:
        try:
            return cached(("video-lite", vid), 3600, light)
        except ApiError:
            raise
        except Exception:
            return {"kind": "video", "id": vid, "title": "YouTube video", "channel": "",
                    "thumbnail": video_thumb(vid), "source": "minimal"}

    key = ("video", vid)
    hit = CACHE.get(key)
    if hit:
        return hit

    # Race the two readers: yt-dlp is richer (likes, subscribers, chapters) but slow and often blocked; the page
    # reader is quick. yt-dlp is given a head start; if it has not answered in time the page data is returned now
    # and yt-dlp keeps going and upgrades the cache when it finishes.
    box = {}
    full_done = threading.Event()
    page_done = threading.Event()

    def run_full():
        try:
            data = norm_video_info(ytdlp_extract(f"https://www.youtube.com/watch?v={vid}", flat=False), vid)
            box["full"] = data
            CACHE.set(key, data, 3600, 86400)
        except Exception as exc:
            box["full_err"] = exc
        finally:
            full_done.set()

    def run_page():
        try:
            box["page"] = norm_from_page(innertube.video_details(vid), vid)
        except Exception as exc:
            box["page_err"] = exc
        finally:
            page_done.set()

    threading.Thread(target=run_full, daemon=True).start()
    threading.Thread(target=run_page, daemon=True).start()
    full_done.wait(timeout=PAGE_HEADSTART)
    if "full" in box:
        prefetch_comments(vid)
        return box["full"]
    page_done.wait(timeout=12)
    if "page" in box:
        data = box.get("full") or box["page"]
        if "full" not in box:
            CACHE.set(key, data, 120, 86400)           # short: the full record replaces it as soon as yt-dlp is done
        prefetch_comments(vid)
        return data
    full_done.wait(timeout=20)
    if "full" in box:
        prefetch_comments(vid)
        return box["full"]
    failure = box.get("full_err")
    stale, _fresh = CACHE.get_any(key)
    if stale:
        return stale
    # both readers failed. oEmbed usually still works, so the page can show a title + channel while the IFrame player does the real work.
    try:
        data = light()
        data["warning"] = getattr(failure, "code", "extract_failed")
        CACHE.set(key, data, 120)
        return data
    except ApiError as gone:
        raise gone                      # oEmbed says 404: the video really is gone
    except Exception:
        return {"kind": "video", "id": vid, "title": "YouTube video", "channel": "",
                "thumbnail": video_thumb(vid), "source": "minimal", "warning": getattr(failure, "code", "extract_failed")}


PAGE_HEADSTART = 5.0                    # seconds yt-dlp gets before the quicker page reader's answer is used


# ---- playlists / mixes / albums ------------------------------------------- #
def playlist_url(list_id, seed=None):
    """Canonical URL yt-dlp understands for a playlist id (incl. auto-generated mixes)."""
    if list_id in ("LL", "WL", "LM") :
        raise ApiError(403, "private", "Liked videos and Watch later are private to a signed-in account.",
                       hint="Make a normal playlist public or unlisted and paste that instead.")
    if re.fullmatch(r"RD[A-Za-z0-9_-]{11}", list_id):          # personal mix of one video
        return f"https://www.youtube.com/watch?v={seed or list_id[2:]}&list={list_id}"
    return f"https://www.youtube.com/playlist?list={list_id}"


def api_playlist(p):
    raw = (p.get("url") or p.get("q") or "").strip()
    list_id = (p.get("list") or "").strip()
    seed = (p.get("v") or "").strip() or None
    if not list_id and raw:
        m = re.search(r"[?&]list=([\w-]+)", raw)
        list_id = m.group(1) if m else (raw if BARE_PLAYLIST_RE.match(raw) else "")
        if not seed:
            parsed = parse_input(raw)
            seed = parsed.get("id") if parsed.get("type") == "video" else None
    if not re.fullmatch(r"[\w-]{2,80}", list_id or ""):
        raise ApiError(400, "bad_list", "That does not look like a YouTube playlist link.")
    if seed and not VIDEO_ID_RE.match(seed):
        seed = None
    start = int_param(p, "start", 1, 1, 100000)
    limit = int_param(p, "limit", 100, 1, 200)
    url = playlist_url(list_id, seed)
    is_mix = list_id.startswith("RD")

    def produce():
        try:
            info = ytdlp_extract(url, items=f"{start}-{start + limit}")
        except ApiError as exc:
            # some mixes / radios only resolve through the playlist page
            if is_mix and "watch?v=" in url:
                info = ytdlp_extract(f"https://www.youtube.com/playlist?list={list_id}", items=f"{start}-{start + limit}")
            else:
                raise exc
        entries = info.get("entries") or []
        owner = info.get("channel") or info.get("uploader") or ""
        has_more = len(entries) > limit         # we asked for limit+1 to detect another page
        page_entries = entries[:limit]
        items = [i for i in (norm_entry(e, owner) for e in page_entries) if i and i["kind"] == "video"]
        skipped = len([e for e in page_entries if isinstance(e, dict) and is_unavailable(e)])
        total = _int(info.get("playlist_count")) or _int(info.get("n_entries"))
        thumb = best_thumb(info, 400) or (items[0]["thumbnail"] if items else "")
        return {
            "kind": "playlist", "id": list_id, "title": info.get("title") or "YouTube playlist",
            "channel": owner, "channel_id": info.get("channel_id"), "channel_handle": handle_of(info),
            "description": (info.get("description") or "")[:1000], "thumbnail": thumb,
            "count": total, "items": dedupe(items), "start": start,
            "next_start": start + limit if has_more else None, "has_more": has_more,
            "skipped": skipped, "is_mix": is_mix,
        }

    return cached(("playlist", list_id, seed if is_mix else None, start, limit), 600, produce)


# ---- channels -------------------------------------------------------------- #
CHANNEL_REF_RE = re.compile(r"^(?:@[\w.\-·%]{2,80}|UC[\w-]{22}|(?:c|user|channel)/[^/?#\s]{1,80})$")


def channel_base(ref):
    ref = urllib.parse.unquote(ref or "").strip()
    if not CHANNEL_REF_RE.match(ref):
        raise ApiError(400, "bad_channel", "That does not look like a YouTube channel.")
    if ref.startswith("@"):
        return "https://www.youtube.com/" + urllib.parse.quote(ref, safe="@")
    if ref.startswith("UC"):
        return "https://www.youtube.com/channel/" + ref
    return "https://www.youtube.com/" + urllib.parse.quote(ref, safe="/")


def channel_art(info):
    """Return (avatar_url, banner_url) from yt-dlp's channel thumbnails list."""
    avatar = banner = None
    best_banner_w = 0
    for t in info.get("thumbnails") or []:
        url, w, h = _abs(t.get("url")), t.get("width") or 0, t.get("height") or 0
        if not url:
            continue
        tid = str(t.get("id") or "")
        if tid == "avatar_uncropped":
            avatar = re.sub(r"=s0$", "=s176-c-k-c0x00ffffff-no-rj", url)
        elif w and h and w / h >= 3 and w > best_banner_w:
            banner, best_banner_w = url, w
        elif w and h and w == h and not avatar:
            avatar = url
    if not avatar:
        for t in info.get("thumbnails") or []:
            u = _abs(t.get("url"))
            if u and "ggpht" in u and (t.get("width") or 0) <= 400 and (t.get("width") == t.get("height")):
                avatar = u
                break
    return avatar, banner


def api_channel(p):
    base = channel_base(p.get("ref") or p.get("url") or "")
    tab = CHANNEL_TABS.get((p.get("tab") or "videos").lower(), "videos")
    start = int_param(p, "start", 1, 1, 100000)
    limit = int_param(p, "limit", 30, 1, 100)

    def produce():
        try:
            info = ytdlp_extract(f"{base}/{tab}", items=f"{start}-{start + limit}")
        except ApiError as exc:
            # a missing tab ("This channel does not have a shorts tab") is not an error
            if exc.detail and "does not have a" in exc.detail.lower():
                return {"kind": "channel", "ref": p.get("ref"), "tab": tab, "items": [], "has_more": False,
                        "empty": True, "title": None}
            raise
        entries = info.get("entries") or []
        owner = info.get("channel") or info.get("uploader") or ""
        has_more = len(entries) > limit
        items = dedupe([n for n in (norm_entry(e, owner) for e in entries[:limit]) if n and n["kind"] in ("video", "playlist")])
        avatar, banner = channel_art(info)
        return {
            "kind": "channel", "tab": tab, "id": info.get("channel_id") or info.get("id"),
            "handle": handle_of(info), "title": info.get("channel") or info.get("uploader") or re.sub(r" - (Videos|Shorts|Live|Playlists)$", "", info.get("title") or ""),
            "description": (info.get("description") or "")[:2000], "avatar": avatar, "banner": banner,
            "subscribers": _int(info.get("channel_follower_count")),
            "verified": bool(info.get("channel_is_verified")),
            "items": items, "start": start, "next_start": start + limit if has_more else None,
            "has_more": has_more,
        }

    return cached(("channel", base, tab, start, limit), 600, produce)


# ---- related / up next ------------------------------------------------------ #
VARIANT_RE = re.compile(
    r"\b(?:remix(?:es)?|cover|karaoke|instrumental|slowed|reverb|8d|nightcore|extended|sped[\s-]?up|"
    r"speed[\s-]?up|reprise|mashup|loop|1\s?hour|10\s?hours?)\b", re.I)


def is_variant(title):
    return bool(title and VARIANT_RE.search(title))


def api_related(p):
    vid = (p.get("id") or "").strip()
    title = p.get("title") or ""
    uploader = p.get("uploader") or ""
    limit = int_param(p, "limit", 15, 1, 30)
    if vid and not VIDEO_ID_RE.match(vid):
        vid = ""
    seed_is_variant = is_variant(title)

    def produce():
        seen = {vid} if vid else set()

        def keep(items):
            out = []
            for it in items:
                if it["kind"] != "video" or it["id"] in seen:
                    continue
                if not seed_is_variant and is_variant(it["title"]):
                    continue
                seen.add(it["id"])
                out.append(it)
            return out

        if vid:
            for url in (f"https://www.youtube.com/watch?v={vid}&list=RD{vid}",
                        f"https://www.youtube.com/playlist?list=RDAMVM{vid}"):
                try:
                    info = ytdlp_extract(url, items=f"1-{limit + 6}")
                    items = keep([n for n in (norm_entry(e) for e in info.get("entries") or []) if n])
                    if len(items) >= 3:
                        return {"items": items[:limit], "source": "mix", "seed": vid}
                except ApiError as exc:
                    if exc.code in ("bot_check", "rate_limited"):
                        break
                except Exception:
                    pass

        # fallback: search by artist + title, scored for relevance
        queries = []
        if title and uploader:
            queries += [f"{title} {uploader}", f"{uploader} songs"]
        elif title:
            queries += [title]
        elif uploader:
            queries += [uploader]
        if not queries:
            queries = ["top hindi songs"]

        title_tokens = set(re.findall(r"\w+", title.lower()))
        scored = []
        for q in queries[:2]:
            try:
                info = ytdlp_extract(
                    "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q) +
                    "&sp=" + urllib.parse.quote(build_search_params("video"), safe=""),
                    items="1-16")
            except ApiError:
                continue
            for rank, e in enumerate(info.get("entries") or []):
                n = norm_entry(e)
                if not n or n["kind"] != "video":
                    continue
                score = max(0.0, 2.0 - rank * 0.1)
                if uploader and uploader.lower() in (n["channel"] or "").lower():
                    score += 5.0
                if title_tokens:
                    et = set(re.findall(r"\w+", n["title"].lower()))
                    score += 3.0 * len(title_tokens & et) / len(title_tokens)
                scored.append((score, n))
        scored.sort(key=lambda x: x[0], reverse=True)
        items = keep([n for _, n in scored])
        return {"items": items[:limit], "source": "search", "seed": vid or None}

    return cached(("related", vid, title, uploader, limit), 1800, produce)


# ---- comments --------------------------------------------------------------- #
def api_comments(p):
    vid = (p.get("id") or "").strip()
    if not VIDEO_ID_RE.match(vid):
        raise ApiError(400, "bad_id", "Invalid video id.")
    sort = "new" if (p.get("sort") or "top") == "new" else "top"
    limit = int_param(p, "limit", 20, 1, 50)

    def produce():
        # 1) the page + InnerTube route: two quick requests, no yt-dlp slot needed
        try:
            items, total = innertube.comments(vid, sort, limit)
            return {"id": vid, "sort": sort, "count": total, "items": items[:limit], "source": "page"}
        except Exception as exc:
            if DEBUG:
                print("comments (page) failed:", exc)
        # 2) yt-dlp, in its own small pool so a slow extraction cannot starve the rest of the app
        info = ytdlp_extract(f"https://www.youtube.com/watch?v={vid}", flat=False,
                             comments={"limit": limit, "sort": sort}, slots=_comment_slots)
        out = []
        for c in info.get("comments") or []:
            if not isinstance(c, dict) or c.get("parent") not in (None, "root") or not c.get("text"):
                continue
            out.append({
                "id": c.get("id"), "text": c.get("text"), "author": c.get("author") or "",
                "author_id": c.get("author_id"), "author_thumbnail": _abs(c.get("author_thumbnail")),
                "like_count": _int(c.get("like_count")), "timestamp": _int(c.get("timestamp")),
                "is_pinned": bool(c.get("is_pinned")), "is_hearted": bool(c.get("is_favorited")),
                "by_uploader": bool(c.get("author_is_uploader")),
            })
        return {"id": vid, "sort": sort, "count": _int(info.get("comment_count")), "items": out[:limit], "source": "ytdlp"}

    return swr(("comments", vid, sort, limit), 1800, produce)


# ---- resolve (clips etc.) --------------------------------------------------- #
def resolve_clip(clip_id):
    url = "https://www.youtube.com/clip/" + urllib.parse.quote(clip_id, safe="")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                                               "Cookie": "SOCS=CAI; CONSENT=YES+1"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read(3_000_000).decode("utf-8", errors="ignore")
    vid = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
    if not vid:
        raise ApiError(404, "clip_unresolved", "Could not work out which video this clip belongs to.")
    s = re.search(r'"startTimeMs":"(\d+)"', html)
    e = re.search(r'"endTimeMs":"(\d+)"', html)
    return {"type": "video", "id": vid.group(1), "start": int(s.group(1)) // 1000 if s else None,
            "end": -(-int(e.group(1)) // 1000) if e else None, "from_clip": True}


def api_resolve(p):
    parsed = parse_input(p.get("q") or p.get("url") or "")
    if parsed["type"] == "clip":
        try:
            return cached(("clip", parsed["id"]), 3600, lambda: resolve_clip(parsed["id"]))
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(502, "clip_unresolved", "Could not open this clip.", detail=str(exc)[:200])
    return parsed


FEEDS = feed_mod.FeedService()


def api_feed(p):
    """Latest uploads for a list of channel ids (public RSS, no API quota): ?channels=UCxxx,UCyyy."""
    ids = [c for c in (p.get("channels") or "").split(",") if c]
    if not ids:
        raise ApiError(400, "no_channels", "Pass ?channels= with comma-separated channel ids.")
    return FEEDS.latest(ids, limit=int_param(p, "limit", 120, 1, 300), per_channel=int_param(p, "per", 6, 1, 15))


# ---- the home page ------------------------------------------------------------ #
# Topic shelves. Each topic is a normal YouTube search (kept warm by a background thread, so the page opens instantly
# and never depends on one slow request) with a public RSS fallback from well-known channels, which YouTube
# does not bot-check. If both fail, the last good copy is served (stale-while-revalidate).
HOME_TOPICS = {
    "trending": {"label": "Trending", "q": "trending today", "channels": [
        "UCq-Fj5jknLsUf-MWSy4_brA", "UCAuUUnT6oDeKwE6v1NGQxug", "UCBJycsmduvYEL83R_U4JriQ", "UCsXVk37bltHxD1rDPwtNM8Q",
        "UC16niRr50-MSBwiO3YDb3RA", "UCHnyfMqiRRG1u-2MsSQLbXA"]},
    "music": {"label": "Music", "q": "new music", "channels": ["UCq-Fj5jknLsUf-MWSy4_brA", "UC2pmfLm7iq6Ov1UwYrWYkZA"]},
    "live": {"label": "Live", "q": "live now", "type": "live", "channels": ["UCSJ4gkVC6NrvII8umztf0Ow", "UCNye-wNBqNL5ZzHSJj3l8Bg"]},
    "gaming": {"label": "Gaming", "q": "gaming", "channels": ["UC-lHJZR3Gqxm24_Vd_AJ5Yw", "UCKy1dAqELo0zrOtPkf0eTMw", "UCbu2SsF-Or3Rsn3NxqODImw"]},
    "news": {"label": "News", "q": "news today", "channels": [
        "UC16niRr50-MSBwiO3YDb3RA", "UCNye-wNBqNL5ZzHSJj3l8Bg", "UCknLrEdhRCp1aegoMqRaCZg", "UCoMdktPbSTixAyNGwb-UYkQ", "UCupvZG-5ko_eiXAupbDfxWw"]},
    "podcasts": {"label": "Podcasts", "q": "podcast full episode", "channels": ["UCzQUP1qoWDoEbmsQxvdjxgQ", "UCAuUUnT6oDeKwE6v1NGQxug"]},
    "programming": {"label": "Programming", "q": "programming tutorial", "channels": [
        "UCsBjURrPoezykLs9EqgamOA", "UC8butISFwT-Wl7EV0hUK0BQ", "UC29ju8bIPH5as8OGnQzwJyA", "UCdngmbVKX1Tgre699-XLlUA", "UCWv7vMbMWH4-V0ZXdmDpPBA"]},
    "science": {"label": "Science", "q": "science explained", "channels": [
        "UCHnyfMqiRRG1u-2MsSQLbXA", "UCsXVk37bltHxD1rDPwtNM8Q", "UC6nSFpj9HTCZ5t-N3Rm3-HA", "UCZYTClx2T1of7BRZ86-8fow", "UCLA_DiR1FfKNvjuUpBHmylQ"]},
    "sports": {"label": "Sports", "q": "sports highlights", "channels": ["UCiWLfSweyRNmLpgEHekhoAg", "UCWJ2lWNubArHWmf3FIHbfcQ"]},
    "movies": {"label": "Movies", "q": "movie trailers", "channels": ["UCi8e0iOVk1fEOogdfu4YgfA", "UCKy1dAqELo0zrOtPkf0eTMw"]},
    "cooking": {"label": "Cooking", "q": "cooking recipes", "channels": [
        "UCbpMy0Fg74eXXkvxJrtEn3w", "UChBEbMKI1eCcejTtmI32UEw", "UCJHA_jMfCvEnv-3kRjTCQXw", "UCJFp8uSYCjXOMnkUyb3CQ3Q"]},
    "lofi": {"label": "Lo-fi", "q": "lofi hip hop radio", "channels": ["UCSJ4gkVC6NrvII8umztf0Ow"]},
}
HOME_FILE = os.path.join(tempfile.gettempdir(), "couchside_home.json")
HOME_TTL = 900


def _good_for_home(items, topic):
    """Drop what makes a shelf look broken: duplicates, Shorts, tiny clips, items without a thumbnail or title."""
    live = topic.get("type") == "live"
    out, seen = [], set()
    for it in items:
        if it.get("kind") != "video" or it["id"] in seen or not it.get("title"):
            continue
        if it.get("is_short"):
            continue
        dur = it.get("duration")
        if not live and dur is not None and dur < 45:
            continue
        seen.add(it["id"])
        out.append(it)
    return out


def _home_rss(topic):
    items = FEEDS.latest(topic["channels"], limit=48, per_channel=8)["items"]
    return _good_for_home(items, topic)


def _home_search(tid, topic, page, size):
    r = api_search({"q": topic["q"], "type": topic.get("type", "video"), "page": str(page), "size": str(size)})
    items = _good_for_home(r.get("items") or [], topic)
    if not items:
        raise ApiError(502, "empty", "No videos came back.")
    return {"topic": tid, "items": items, "page": page, "has_more": bool(r.get("has_more")), "source": "search"}


def _save_home(data):
    try:
        store = {}
        if os.path.isfile(HOME_FILE):
            with open(HOME_FILE, "r", encoding="utf-8") as fh:
                store = json.load(fh)
        store[data["topic"]] = {"at": time.time(), "data": data}
        tmp = HOME_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(store, fh)
        os.replace(tmp, HOME_FILE)
    except Exception:
        pass


def _load_home():
    """Seed the cache from the last run, so even a cold start shows a full home page (marked stale, refreshed at once)."""
    try:
        with open(HOME_FILE, "r", encoding="utf-8") as fh:
            store = json.load(fh)
        for tid, rec in store.items():
            if tid in HOME_TOPICS and time.time() - rec.get("at", 0) < 7 * 86400:
                CACHE.set(("home", tid, 1, 24), rec["data"], 0, 7 * 86400)
    except Exception:
        pass


def home_topic(tid, page=1, size=24):
    topic = HOME_TOPICS[tid]
    key = ("home", tid, page, size)
    value, fresh = CACHE.get_any(key)
    if value is not None and fresh:
        return value

    def produce():
        try:
            data = _home_search(tid, topic, page, size)
        except Exception as exc:
            if page != 1:
                raise
            items = _home_rss(topic)
            if not items:
                raise exc
            data = {"topic": tid, "items": items[:size], "page": 1, "has_more": False, "source": "rss"}
        if page == 1 and size == 24:
            _save_home(data)
        return data

    if value is not None:                         # stale: answer now, refresh behind the scenes
        return swr(key, HOME_TTL, produce, stale=7 * 86400)

    # cold: race the search against the (fast) RSS fallback so the page is never blocked on a slow yt-dlp run
    box, done = {}, threading.Event()

    def run():
        try:
            box["data"] = produce()
            CACHE.set(key, box["data"], HOME_TTL, 7 * 86400)
        except Exception as exc:
            box["err"] = exc
        finally:
            done.set()

    threading.Thread(target=run, daemon=True).start()
    done.wait(timeout=HOME_COLD_WAIT)
    if "data" in box:
        return box["data"]
    if "err" in box and page != 1:
        raise box["err"]
    if page == 1:
        items = _home_rss(topic)
        if items:
            return {"topic": tid, "items": items[:size], "page": 1, "has_more": False, "source": "rss"}
        done.wait(timeout=25)
        if "data" in box:
            return box["data"]
    err = box.get("err")
    raise err if isinstance(err, ApiError) else ApiError(502, "home_failed", "Could not load videos right now.")


HOME_COLD_WAIT = 7.0


def api_home(p):
    tid = (p.get("topic") or "trending").lower()
    if tid not in HOME_TOPICS:
        raise ApiError(400, "bad_topic", "Unknown topic.")
    data = home_topic(tid, int_param(p, "page", 1, 1, 30), int_param(p, "size", 24, 6, 50))
    return {**data, "topics": [{"id": k, "label": v["label"]} for k, v in HOME_TOPICS.items()]}


def warm_home_loop(interval=600):
    """Keep every topic shelf fresh in the background (one at a time, so it never competes with real requests)."""
    time.sleep(1.0)
    while True:
        for tid in list(HOME_TOPICS):
            try:
                value, fresh = CACHE.get_any(("home", tid, 1, 24))
                if not fresh:
                    CACHE.set(("home", tid, 1, 24), _warm_one(tid), HOME_TTL, 7 * 86400)
            except Exception as exc:
                if DEBUG:
                    print("warm", tid, exc)
            time.sleep(2.5)
        time.sleep(interval)


def _warm_one(tid):
    topic = HOME_TOPICS[tid]
    try:
        data = _home_search(tid, topic, 1, 24)
    except Exception:
        items = _home_rss(topic)
        if not items:
            raise
        data = {"topic": tid, "items": items[:24], "page": 1, "has_more": False, "source": "rss"}
    _save_home(data)
    return data


def api_link_resolve(p):
    """What is this link? Title, thumbnail, provider and whether a page may be shown inside the player (see backend/links.py)."""
    if not links_mod.rate_ok(p.get("_ip", "?")):
        raise ApiError(429, "slow_down", "Too many link lookups. Wait a moment.")
    try:
        return links_mod.resolve(p.get("url", ""))
    except links_mod.LinkError as exc:
        raise ApiError(exc.status, exc.code, exc.message)


def api_archive_search(p):
    """Free movies / music / old games from the Internet Archive (see backend/archive.py)."""
    if not links_mod.rate_ok("archive:" + p.get("_ip", "?"), per_minute=60):
        raise ApiError(429, "slow_down", "Too many searches. Wait a moment.")
    try:
        return archive_mod.search(p.get("q", ""), p.get("kind", "movies"), p.get("page", 1))
    except archive_mod.ArchiveError as exc:
        raise ApiError(exc.status, exc.code, exc.message)
    except (TypeError, ValueError):
        raise ApiError(400, "bad_page", "That page number is not valid.")


def api_archive_item(p):
    if not links_mod.rate_ok("archive:" + p.get("_ip", "?"), per_minute=60):
        raise ApiError(429, "slow_down", "Too many requests. Wait a moment.")
    try:
        return archive_mod.resolve(p.get("id", ""))
    except archive_mod.ArchiveError as exc:
        raise ApiError(exc.status, exc.code, exc.message)


def api_link_convert(p):
    """A pasted Spotify track / album / playlist as the same songs on YouTube Music, one page at a time (see backend/spotify_convert.py)."""
    if not links_mod.rate_ok("convert:" + p.get("_ip", "?"), per_minute=40):
        raise ApiError(429, "slow_down", "Too many conversions. Wait a moment.")
    try:
        return spotify_convert.convert(p.get("u", ""), p.get("offset", 0), p.get("limit", 10), MUSIC_REGION)
    except spotify_convert.ConvertError as exc:
        raise ApiError(exc.status, exc.code, exc.message)


def api_game_lichess(b):
    """A fresh open game on lichess.org for two friends (white link, black link). No account or token involved."""
    if not links_mod.rate_ok("lichess:" + b.get("_ip", "?"), per_minute=6):
        raise ApiError(429, "slow_down", "Too many games started. Wait a minute.")
    try:
        return links_mod.lichess_challenge(b.get("minutes", 10), b.get("increment", 0))
    except links_mod.LinkError as exc:
        raise ApiError(exc.status, exc.code, exc.message)
    except (TypeError, ValueError):
        raise ApiError(400, "bad_clock", "That time control is not valid.")


def api_room_ice(_p):
    """STUN/TURN servers for voice, video and screen sharing (see backend/ice.py) and which voice engine is active (voice.py)."""
    out = ice_mod.ice_servers()
    v = voice_mod.config()
    out["voice"] = {"engine": v["engine"], "problem": v["problem"]}
    return out


# --------------------------------------------------------------------------- #
#  YouTube Music  (see backend/ytmusic.py)
#  Songs are ordinary YouTube videos; this is the catalogue (search, artists, albums). When YouTube Music's own API is
#  unreachable or changes shape, search / artist pages / "shuffle all" degrade to plain YouTube data instead of failing.
# --------------------------------------------------------------------------- #
MUSIC_REGION = (os.environ.get("MUSIC_REGION") or "US").strip().upper()[:2] or "US"
MUSIC_CACHE = ytmusic.TTLCache(ttl=600)


def _music(fn):
    def run(p):
        try:
            return fn(p)
        except ytmusic.MusicError as exc:
            raise ApiError(502, "music_unavailable", f"YouTube Music is not answering right now ({exc})") from exc
    return run


def _music_song_from_video(v):
    """A plain YouTube video as a music item (fallback path)."""
    title = v.get("title") or ""
    channel = re.sub(r"\s*-\s*Topic$", "", v.get("channel") or "")
    return {"kind": "video", "id": v["id"], "title": title, "channel": channel, "artist_id": v.get("channel_id"),
            "album": None, "duration": v.get("duration"), "thumbnail": v.get("thumbnail"), "music": True, "label": "song"}


def api_music_status(_p):
    return {"enabled": True, "region": MUSIC_REGION}


def api_music_search(p):
    q = (p.get("q") or "").strip()[:200]
    kind = (p.get("type") or "all").lower()
    if kind not in ("all", "songs", "videos", "albums", "artists", "playlists"):
        kind = "all"
    token = (p.get("token") or "").strip()[:2000] or None
    if not q:
        return {"query": "", "items": [], "next": None, "top": None}
    parsed = parse_input(q)
    if parsed["type"] in ("video", "playlist", "channel"):          # a pasted YouTube / YouTube Music link
        return {"query": q, "items": [], "next": None, "top": None, "resolved": parsed}
    try:
        res = MUSIC_CACHE.get(("search", q.lower(), kind, token), lambda: ytmusic.search(q, kind, token, MUSIC_REGION))
        if not res["items"] and not token:
            raise ytmusic.MusicError("no results")
        return {"query": q, **res}
    except ytmusic.MusicError as exc:
        if token:
            raise ApiError(502, "music_unavailable", "YouTube Music is not answering right now") from exc
    # fallback: ordinary YouTube search, tuned towards songs
    items = []
    if kind in ("all", "songs", "videos"):
        found = api_search({"q": q + (" audio" if kind != "videos" else ""), "size": "20"}).get("items", [])
        items += [_music_song_from_video(v) for v in found if v["kind"] == "video" and not v.get("is_short")]
    if kind in ("all", "artists"):
        chans = api_search({"q": q, "type": "channel", "size": "6"}).get("items", [])
        items = [{"kind": "artist", "id": c["id"], "title": re.sub(r"\s*-\s*Topic$", "", c.get("title") or c.get("channel") or ""),
                  "subtitle": "", "thumbnail": c.get("thumbnail")} for c in chans if c["kind"] == "channel"][:4] + items
    return {"query": q, "items": items, "next": None, "top": None, "degraded": True}


def api_music_lyrics(p):
    """Lyrics (time-synced when available) for a song: ?title=&artist=&album=&duration= (seconds)."""
    title = (p.get("title") or "").strip()
    if not title:
        raise ApiError(400, "bad_request", "A song title is needed.")
    try:
        return lyrics_mod.find(title, p.get("artist") or "", p.get("album") or "", p.get("duration"))
    except lyrics_mod.LyricsError as exc:
        raise ApiError(400, "bad_request", str(exc)) from exc


def api_music_home(_p):
    try:
        return MUSIC_CACHE.get(("home",), lambda: ytmusic.home(MUSIC_REGION))
    except ytmusic.MusicError:
        found = api_search({"q": "top songs this week", "size": "20"}).get("items", [])
        return {"sections": [{"title": "Popular right now", "more": None,
                              "items": [_music_song_from_video(v) for v in found if v["kind"] == "video"]}], "degraded": True}


def api_music_new(_p):
    return MUSIC_CACHE.get(("new",), lambda: ytmusic.new_releases(MUSIC_REGION))


def _artist_fallback(ref):
    """Artist page built from a YouTube channel (the artist's "- Topic" channel works well)."""
    info = api_channel({"ref": ref, "limit": "50"})
    name = re.sub(r"\s*-\s*Topic$", "", info.get("title") or "")
    songs = [_music_song_from_video(v) for v in info.get("items", []) if v["kind"] == "video"]
    return {"id": ref, "name": name, "description": info.get("description") or "", "subscribers": "", "listeners": "",
            "thumbnail": info.get("avatar"), "songs": songs[:20], "songs_playlist": None, "albums": [], "albums_more": None,
            "singles": [], "singles_more": None, "videos": [], "related": [], "playlists": [], "radio": None,
            "play_video": None, "degraded": True}


def api_music_artist(p):
    bid = (p.get("id") or "").strip()
    try:
        return MUSIC_CACHE.get(("artist", bid), lambda: ytmusic.artist(bid, MUSIC_REGION))
    except ytmusic.MusicError as exc:
        if re.match(r"^UC[\w-]{22}$", bid):
            return MUSIC_CACHE.get(("artist-fb", bid), lambda: _artist_fallback(bid))
        raise ApiError(502, "music_unavailable", f"YouTube Music is not answering right now ({exc})") from exc


def api_music_artist_songs(p):
    """Every song of an artist (for "Shuffle all"); the client shuffles."""
    bid = (p.get("id") or "").strip()
    limit = int_param(p, "limit", 400, 20, 1000)
    try:
        return MUSIC_CACHE.get(("songs", bid, limit), lambda: ytmusic.artist_songs(bid, MUSIC_REGION, limit))
    except ytmusic.MusicError as exc:
        if re.match(r"^UC[\w-]{22}$", bid):
            info = api_channel({"ref": bid, "limit": "100"})
            name = re.sub(r"\s*-\s*Topic$", "", info.get("title") or "")
            songs = [_music_song_from_video(v) for v in info.get("items", []) if v["kind"] == "video"]
            return {"artist": {"id": bid, "name": name, "thumbnail": info.get("avatar")}, "items": songs, "degraded": True}
        raise ApiError(502, "music_unavailable", f"YouTube Music is not answering right now ({exc})") from exc


def api_music_album(p):
    return _music(lambda q: MUSIC_CACHE.get(("album", q.get("id")), lambda: ytmusic.album(q.get("id") or "", MUSIC_REGION)))(p)


def api_music_playlist(p):
    lid = (p.get("id") or "").strip()
    try:
        return MUSIC_CACHE.get(("pl", lid), lambda: ytmusic.all_playlist_songs(lid, MUSIC_REGION, int_param(p, "limit", 300, 10, 500)))
    except ytmusic.MusicError:
        data = api_playlist({"list": lid, "limit": "100"})          # yt-dlp can read it too
        return {"id": lid, "title": data.get("title"), "channel": data.get("channel"), "thumbnail": data.get("thumbnail"),
                "items": [_music_song_from_video(v) for v in data.get("items", [])], "next": None, "kind": "mplaylist", "degraded": True}


# --------------------------------------------------------------------------- #
#  Music "Made for you" (see recommend.rank_music): the browser posts a summary of its music taste, we gather songs
#  from the artists it listens to, similar artists and YouTube Music's radio, rank them and hand back songs, new albums
#  and artists to explore. Nothing about the person is stored here beyond a 5-minute cache of the candidates.
# --------------------------------------------------------------------------- #
def _resolve_artist_id(a):
    if a.get("id"):
        return a["id"]
    try:
        res = MUSIC_CACHE.get(("search", a["name"].lower(), "artists", None), lambda: ytmusic.search(a["name"], "artists", None, MUSIC_REGION))
    except ytmusic.MusicError:
        return None
    return next((i["id"] for i in res["items"] if i["kind"] == "artist"), None)


def _music_gather(profile):
    from concurrent.futures import ThreadPoolExecutor, wait as fwait
    top = max((a["w"] for a in profile["artists"]), default=0) or 1
    result = {"pools": [], "albums": [], "artists": [], "discover": []}
    lock = threading.Lock()

    def artist_job(a, with_related):
        weight = a["w"] / top
        aid = _resolve_artist_id(a)
        songs, page = [], None
        if aid:
            try:
                page = MUSIC_CACHE.get(("artist", aid), lambda: ytmusic.artist(aid, MUSIC_REGION))
                songs = page["songs"]
            except ytmusic.MusicError:
                page = None
        if not songs:                                              # YouTube Music not answering: plain YouTube search
            found = api_search({"q": f"{a['name']} songs", "size": "12"}).get("items", [])
            songs = [_music_song_from_video(v) for v in found if v["kind"] == "video" and not v.get("is_short")]
        with lock:
            result["pools"].append(("artist", a["name"], songs, weight))
            if page:
                result["artists"].append({"kind": "artist", "id": aid, "title": page["name"] or a["name"], "subtitle": page.get("subscribers") or "", "thumbnail": page["thumbnail"]})
                result["albums"].extend((page["albums"] + page["singles"])[:2])
        if page and with_related:
            for rel in page["related"][:2]:
                try:
                    rp = MUSIC_CACHE.get(("artist", rel["id"]), lambda rid=rel["id"]: ytmusic.artist(rid, MUSIC_REGION))
                except ytmusic.MusicError:
                    continue
                with lock:
                    result["pools"].append(("related", a["name"], rp["songs"], weight))
                    result["discover"].append(rel)

    def radio_job(seed):
        try:
            r = MUSIC_CACHE.get(("radio", seed["id"]), lambda: ytmusic.radio(seed["id"], MUSIC_REGION))
            items = r["items"][1:]
        except ytmusic.MusicError:
            try:
                rel = api_related({"id": seed["id"], "title": seed["title"], "uploader": seed["channel"], "limit": "12"}).get("items", [])
                items = [_music_song_from_video(v) for v in rel if v["kind"] == "video"]
            except ApiError:
                return
        with lock:
            result["pools"].append(("radio", seed["title"] or seed["channel"], items, 0.6))

    def charts_job():
        try:
            for sec in api_music_home({}).get("sections", [])[:3]:
                with lock:
                    result["pools"].append(("charts", sec["title"], [i for i in sec["items"] if i["kind"] == "video"], 0.3))
        except ApiError:
            pass

    jobs = []
    for i, a in enumerate(profile["artists"][:5]):
        jobs.append(lambda a=a, i=i: artist_job(a, i < 3))
    for seed in profile["seeds"][:2]:
        jobs.append(lambda seed=seed: radio_job(seed))
    if recommend_mod.music_is_cold(profile) or not jobs:
        jobs.append(charts_job)
    ex = ThreadPoolExecutor(max_workers=min(6, len(jobs)))
    futs = [ex.submit(j) for j in jobs]
    done, _pending = fwait(futs, timeout=FORYOU_BUDGET)
    for f in done:
        try:
            f.result()
        except Exception as exc:                                    # one failing source must not sink the feed
            print(f"[music foryou] job failed: {type(exc).__name__}: {exc}")
    ex.shutdown(wait=False)
    with lock:
        return {k: (list(v)) for k, v in result.items()}


def api_music_foryou(body):
    profile = recommend_mod.clean_music_profile((body or {}).get("profile"))
    limit = max(6, min(48, int((body or {}).get("limit") or 30)))
    gathered = swr(("mforyou", recommend_mod.music_key(profile)), 300, lambda: _music_gather(profile))
    pools = gathered["pools"]
    if not any(items for _, _, items, _ in pools):
        raise ApiError(502, "empty", "Could not gather any songs right now")
    songs = recommend_mod.rank_music(profile, pools, limit=limit)
    blocked = set(profile["blocked_artists"])
    own = {a["id"] for a in gathered["artists"]}
    seen_albums, albums = set(), []
    for al in gathered["albums"]:
        if al["id"] not in seen_albums and (al.get("channel") or "").lower() not in blocked:
            seen_albums.add(al["id"])
            albums.append(al)
    discover = []
    for a in gathered["discover"]:
        if a["id"] not in own and a["id"] not in {d["id"] for d in discover} and a["title"].lower() not in blocked:
            discover.append(a)
    return {"songs": songs, "albums": albums[:12], "artists": gathered["artists"][:10], "discover": discover[:10],
            "cold": recommend_mod.music_is_cold(profile)}


def api_music_radio(p):
    vid = (p.get("id") or "").strip()
    try:
        return MUSIC_CACHE.get(("radio", vid), lambda: ytmusic.radio(vid, MUSIC_REGION))
    except ytmusic.MusicError as exc:
        if not VIDEO_ID_RE.match(vid):
            raise ApiError(400, "bad_request", "That is not a song id") from exc
        rel = api_related({"id": vid, "limit": "20"}).get("items", [])
        return {"items": [_music_song_from_video(v) for v in rel if v["kind"] == "video"], "degraded": True}


# --------------------------------------------------------------------------- #
#  "For you": personalised feed (see backend/recommend.py). The taste profile stays in the browser; only a summary is posted.
# --------------------------------------------------------------------------- #
FORYOU_BUDGET = 28            # seconds for gathering candidates; whatever has arrived by then is used


def _gather_foryou(profile):
    from concurrent.futures import ThreadPoolExecutor, wait as fwait
    jobs = []                                                       # (source, hint, callable)
    ch_ids = [c["id"] for c in profile["channels"] if c["id"]][:8]
    if ch_ids:
        jobs.append(("channel", None, lambda: FEEDS.latest(ch_ids, limit=60, per_channel=4).get("items", [])))
    for seed in profile["seeds"][:2]:
        jobs.append(("related", seed["title"] or seed["channel"],
                     lambda s=seed: api_related({"id": s["id"], "title": s["title"], "uploader": s["channel"], "limit": "12"}).get("items", [])))
    for term in [t["t"] for t in profile["terms"][:2]]:
        jobs.append(("search", term, lambda t=term: api_search({"q": t, "size": "12"}).get("items", [])))
    if recommend_mod.is_cold(profile) or not jobs:
        jobs.append(("trending", None, lambda: api_home({"topic": "trending", "page": "1", "size": "24"}).get("items", [])))
    pools = []
    ex = ThreadPoolExecutor(max_workers=min(6, len(jobs)))
    futs = {ex.submit(fn): (src, hint) for src, hint, fn in jobs}
    done, _pending = fwait(list(futs), timeout=FORYOU_BUDGET)
    for f in done:
        try:
            pools.append((*futs[f], f.result() or []))
        except Exception as exc:                                    # one failing source must not sink the feed
            print(f"[foryou] {futs[f][0]} failed: {type(exc).__name__}: {exc}")
    ex.shutdown(wait=False)
    return pools


def api_foryou(body):
    profile = recommend_mod.clean_profile((body or {}).get("profile"))
    limit = max(6, min(48, int((body or {}).get("limit") or 30)))
    key = ("foryou", recommend_mod.profile_key(profile), limit)

    # the cache holds candidates for everybody with the same taste; "seen" differs per person, so re-rank each time
    cached = swr(key + ("pools",), 300, lambda: {"pools": _gather_foryou(profile)})
    pools = cached["pools"]
    if not any(items for _, _, items in pools):
        raise ApiError(502, "empty", "Could not gather any videos right now")
    items = recommend_mod.rank(profile, pools, time.time(), limit=limit)
    return {"items": items, "cold": recommend_mod.is_cold(profile), "sources": sorted({src for src, _, it in pools if it})}


ROUTES = {
    "/api/room/ice": api_room_ice,
    "/api/link/convert": api_link_convert,
    "/api/archive/search": api_archive_search, "/api/archive/item": api_archive_item,
    "/api/link/resolve": api_link_resolve,
    "/api/music/status": api_music_status, "/api/music/lyrics": api_music_lyrics, "/api/music/search": api_music_search, "/api/music/home": api_music_home,
    "/api/music/new": _music(api_music_new), "/api/music/artist": api_music_artist, "/api/music/songs": api_music_artist_songs,
    "/api/music/album": api_music_album, "/api/music/playlist": api_music_playlist, "/api/music/radio": api_music_radio,
    "/api/home": api_home, "/api/feed": api_feed,
    "/api/ping": api_ping, "/api/health": api_ping, "/api/search": api_search,
    "/api/suggest": api_suggest, "/api/refine": api_refine, "/api/video": api_video,
    "/api/playlist": api_playlist, "/api/channel": api_channel, "/api/related": api_related,
    "/api/comments": api_comments, "/api/resolve": api_resolve, "/api/oembed": api_oembed,
    "/api/room/info": lambda p: ROOMS.info(p),
    "/api/room/time": lambda _p: {"now": rooms_mod.now_ms()},
}

# Watch Together: in-memory rooms, shared by every request thread
ROOMS = rooms_mod.RoomManager()

def _torrent_get(fn):
    def run(p):
        torrent_api.check_key(p)
        return fn(p)
    return run


def _torrent_post(fn):
    def run(b):
        torrent_api.check_key(b)
        return fn(b)
    return run


ROUTES.update({path: _torrent_get(fn) for path, fn in torrent_api.JSON_GET.items() if path != "/api/torrent/status"})
ROUTES["/api/torrent/status"] = torrent_api.api_status
ROUTES.update({path: _torrent_get(fn) for path, fn in torrent_server.JSON_GET.items()})

POST_ROUTES = {
    **{path: _torrent_post(fn) for path, fn in torrent_api.JSON_POST.items()},
    **{path: _torrent_post(fn) for path, fn in torrent_server.JSON_POST.items()},
    "/api/room/create": lambda b: ROOMS.create(b),
    "/api/room/join": lambda b: ROOMS.join(b),
    "/api/room/event": lambda b: ROOMS.event(b),
    "/api/room/leave": lambda b: ROOMS.leave(b),
    "/api/room/voice": lambda b: ROOMS.voice(b),
    "/api/game/lichess": api_game_lichess,
    "/api/foryou": api_foryou, "/api/music/foryou": api_music_foryou,
}


# --------------------------------------------------------------------------- #
#  HTTP layer
# --------------------------------------------------------------------------- #
class Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "YTPlayer/2.0"
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
        ".svg": "image/svg+xml", ".json": "application/json", ".html": "text/html",
        ".webmanifest": "application/manifest+json", ".png": "image/png", "": "application/octet-stream",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=FRONTEND_DIR, **kwargs)

    # -- headers shared by every response -------------------------------------
    def end_headers(self):
        # YouTube embeds need to know which page is embedding them (error 153 otherwise)
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        if not getattr(self, "path", "").startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range, X-Torrent-Key")
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def do_HEAD(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            return
        self._static(head=True)

    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path)
        if parts.path.rstrip("/") == "/api/room/stream":
            self._room_stream(parts)
        elif parts.path.rstrip("/") in torrent_server.STREAM_GET:
            params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
            try:
                torrent_server.handle_stream(self, parts.path.rstrip("/"), params)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
        elif parts.path.rstrip("/") in torrent_api.RAW_GET:
            params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
            try:
                torrent_api.handle_raw(self, parts.path.rstrip("/"), params)
            except torrent_api.TorrentApiError as exc:
                self._json(exc.payload(), exc.status)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
        elif parts.path.startswith("/api/"):
            self._api(parts)
        else:
            self._static()

    def do_POST(self):
        parts = urllib.parse.urlsplit(self.path)
        handler = POST_ROUTES.get(parts.path.rstrip("/"))
        if handler is None:
            self._json({"error": "Unknown endpoint", "code": "not_found"}, 404)
            return
        try:
            body = self._read_json()
            body["_ip"] = self._client_ip()
            self._json(handler(body))
        except (ApiError, RoomError, torrent_api.TorrentApiError) as exc:
            self._json(exc.payload(), exc.status)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print(f"[error] POST {parts.path}: {type(exc).__name__}: {exc}")
            self._json({"error": "Internal server error", "code": "internal"}, 500)

    def _client_ip(self):
        """The visitor's address (behind Render's proxy it is the first X-Forwarded-For entry); only used for rate limits."""
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return (fwd or self.client_address[0] or "?")[:64]

    def _read_json(self):
        """JSON body, sent as text/plain by the browser so that no CORS preflight is needed."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > rooms_mod.MAX_BODY:
            raise ApiError(413, "too_large", "Request body is too large.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "bad_json", "Request body is not valid JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "bad_json", "Request body must be a JSON object.")
        return data

    # -- Server-Sent Events: live room updates ---------------------------------------
    def _room_stream(self, parts):
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        try:
            room, member, q, snapshot = ROOMS.open_stream(params)
        except RoomError as exc:
            self._json(exc.payload(), exc.status)
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")          # tell nginx-style proxies not to buffer
            self.send_header("Connection", "close")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b"retry: 2000\n\n" + rooms_mod.sse_frame("snapshot", snapshot))
            self.wfile.flush()
            while True:
                try:
                    item = q.get(timeout=12)
                except queue_mod.Empty:
                    self.wfile.write(b": ping\n\n")                 # keeps proxies from closing an idle stream
                    self.wfile.flush()
                    continue
                if item is None:                                    # kicked / room closed
                    break
                self.wfile.write(rooms_mod.sse_frame(*item))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            room.detach(member.mid, q)
            self.close_connection = True

    # -- static files with SPA fallback ---------------------------------------
    def _static(self, head=False):
        parts = urllib.parse.urlsplit(self.path)
        fs_path = self.translate_path(parts.path)
        if not os.path.exists(fs_path) and not os.path.splitext(parts.path)[1]:
            self.path = "/index.html"       # /watch?v=..., /@handle/videos, /results?... -> app
        try:
            if head:
                super().do_HEAD()
            else:
                super().do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass

    # -- JSON API -----------------------------------------------------------------
    def _api(self, parts):
        handler = ROUTES.get(parts.path.rstrip("/") or "/")
        started = time.time()
        if handler is None:
            self._json({"error": "Unknown endpoint", "code": "not_found"}, 404)
            return
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query, keep_blank_values=True).items()}
        params["_ip"] = self._client_ip()
        try:
            self._json(handler(params))
        except (ApiError, RoomError, torrent_api.TorrentApiError) as exc:
            self._json(exc.payload(), exc.status)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # never leak a traceback to the client, never kill the thread
            print(f"[error] {parts.path}: {type(exc).__name__}: {exc}")
            self._json({"error": "Internal server error", "code": "internal"}, 500)
        finally:
            if DEBUG:
                print(f"[api] {parts.path}?{parts.query[:100]}  {time.time() - started:.2f}s")

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):  # keep the console quiet unless YT_DEBUG=1
        if DEBUG:
            super().log_message(fmt, *args)


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """One thread per request: a slow playlist can no longer freeze /api/ping & friends."""
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


def _configure_torrents():
    """TORRENT_MIRRORS="1337x=https://a.example,https://b.example;tpb=https://c.example" adds mirror sites."""
    extra = {}
    for chunk in os.environ.get("TORRENT_MIRRORS", "").split(";"):
        if "=" in chunk:
            name, urls = chunk.split("=", 1)
            extra[name.strip().lower()] = [u.strip() for u in urls.split(",") if u.strip()]
    torrent_search.set_extra_mirrors(extra)


def main():
    _configure_torrents()
    _load_home()
    if os.environ.get("YT_HOME_WARM", "1") not in ("0", "false", ""):
        threading.Thread(target=warm_home_loop, daemon=True).start()
    server = ThreadedServer(("", PORT), Handler)
    print(f"Couchside running at http://localhost:{PORT}")
    keepalive.start_keep_alive()
    print("  torrents: run in each visitor's browser (nothing is stored on this server); the server only searches and relays .torrent files")
    print(f"  YouTube PO tokens: {ytdl_env.pot_status()}" + ("" if ytdl_env.pot_status() != "off" else " (run build.sh, or set YT_PO_TOKEN)"))
    print(f"  js runtime for YouTube: {ytdl_env.runtime_name() or 'NONE (pip install deno; search details may be limited)'}")
    print(f"  yt-dlp: {ytdlp_version() or 'NOT INSTALLED (pip install -U yt-dlp)'}"
          f"{'  cookies: on' if COOKIE_FILE else ''}{'  proxy: on' if PROXY else ''}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
