"""Play (almost) any link together: Spotify, SoundCloud, Vimeo, Twitch, plain audio / video files, and ordinary web pages.

YouTube, YouTube Music and torrents have their own, older paths. This module is the "everything else" path:

    classify(url)            -> {"provider", "ref", "url", "kind"}  (no network)         what is this link?
    sanitize_link_item(raw)  -> a room-safe queue item, or None                          used by rooms.py
    resolve(url)             -> the link plus title / thumbnail / duration / embeddable   (small network hops, cached)

Providers
    spotify     songs, albums, playlists, artists, podcasts - Spotify's own embedded player (full songs for people who are
                logged in to Spotify in that browser, 30 s previews otherwise)
    soundcloud  tracks and sets - SoundCloud's widget player
    vimeo       videos - Vimeo's player
    twitch      live channels, past broadcasts, clips - Twitch's embed
    media       a direct link to an audio / video file (mp4, webm, mp3, m4a, ogg, flac, wav, m3u8 ...) - plain HTML5 player
    web         any other page. If the page allows being framed it opens inside the player, otherwise people get an
                "Open together" card. Pages cannot be kept in sync, so for these only the *address* is shared.

Network safety: whenever this server fetches something on a visitor's behalf it refuses private / loopback / link-local /
reserved addresses (checked on every redirect, and the connection is pinned to the address that was checked), reads at most
a few hundred KB, and never forwards cookies.
"""
import hashlib
import html
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import spotify as spotify_mod

PROVIDERS = ("spotify", "soundcloud", "vimeo", "twitch", "media", "web")
LABELS = {"spotify": "Spotify", "soundcloud": "SoundCloud", "vimeo": "Vimeo", "twitch": "Twitch", "media": "Direct file", "web": "Web page"}
MAX_URL = 600
ITEM_ID_RE = re.compile(r"^lk[0-9a-f]{16}$")
AUDIO_EXT = ("mp3", "m4a", "aac", "ogg", "oga", "opus", "wav", "flac", "weba")
VIDEO_EXT = ("mp4", "m4v", "webm", "ogv", "mov", "m3u8")
MEDIA_EXT = AUDIO_EXT + VIDEO_EXT
_TRACKING = re.compile(r"^(utm_.*|si|fbclid|gclid|igshid|feature|ref|ref_src|ref_url|context|nd|dl|app)$", re.I)
_HOST_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
THUMB_HOSTS = ("i.scdn.co", "mosaic.scdn.co", "image-cdn-ak.spotifycdn.com", "image-cdn-fa.spotifycdn.com", "thumbnail-cdn.spotifycdn.com",
               "seed-mix-image.spotifycdn.com", "t.scdn.co", "i1.sndcdn.com", "a1.sndcdn.com", "i.vimeocdn.com", "static-cdn.jtvnw.net",
               "clips-media-assets2.twitch.tv", "vod-secure.twitch.tv", "archive.org")


class LinkError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def payload(self):
        return {"error": self.message, "code": self.code}


# --------------------------------------------------------------------------- #
#  Classification (pure)
# --------------------------------------------------------------------------- #
def _clean_query(query):
    pairs = [(k, v) for k, v in urllib.parse.parse_qsl(query, keep_blank_values=False) if not _TRACKING.match(k)]
    return urllib.parse.urlencode(pairs)


def normalize_url(text):
    """A clean absolute http(s) URL, or None. Adds https:// to bare hosts, drops credentials, fragments and tracking junk."""
    s = str(text or "").strip()
    if not s or len(s) > MAX_URL or re.search(r"[\s\x00-\x1f]", s):
        return None
    if not re.match(r"^[a-z][a-z0-9+.\-]*://", s, re.I):
        if re.match(r"^[A-Za-z0-9][A-Za-z0-9\-.]*\.[A-Za-z]{2,}(?:[:/?#]|$)", s):
            s = "https://" + s
        else:
            return None
    try:
        p = urllib.parse.urlsplit(s)
        host = (p.hostname or "").lower().rstrip(".")
        port = p.port
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or p.username or p.password:
        return None
    if not (_HOST_RE.match(host) or _is_ip_literal(host)):
        return None
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    return urllib.parse.urlunsplit((p.scheme, netloc, p.path or "/", _clean_query(p.query), ""))


def _is_ip_literal(host):
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _host_is(host, *names):
    return any(host == n or host.endswith("." + n) for n in names)


def classify(text):
    """-> {"provider", "url", "ref", "kind"} or None.  kind: 'audio' | 'video' | 'page' | 'unknown'."""
    sp = spotify_mod.parse_spotify(text)
    if sp:
        typ, sid = sp
        return {"provider": "spotify", "url": f"https://open.spotify.com/{typ}/{sid}", "ref": f"{typ}/{sid}",
                "kind": "audio"}
    url = normalize_url(text)
    if not url:
        return None
    p = urllib.parse.urlsplit(url)
    host = p.hostname
    segs = [urllib.parse.unquote(x) for x in p.path.split("/") if x]

    if _host_is(host, "soundcloud.com") and host != "api.soundcloud.com":
        if host.startswith("on.") and segs:
            return {"provider": "soundcloud", "url": url, "ref": url, "kind": "audio"}
        if len(segs) >= 2 and segs[0] not in ("pages", "stream", "you", "discover", "upload", "settings", "search", "charts", "feed", "messages", "notifications", "people", "popular", "tags", "mobile", "jobs", "terms-of-use", "creators"):
            return {"provider": "soundcloud", "url": f"https://soundcloud.com/{'/'.join(urllib.parse.quote(x) for x in segs[:3])}", "ref": url, "kind": "audio"}
    if _host_is(host, "vimeo.com"):
        vid = None
        if host == "player.vimeo.com" and len(segs) >= 2 and segs[0] == "video" and segs[1].isdigit():
            vid = segs[1]
            hash_ = dict(urllib.parse.parse_qsl(p.query)).get("h")
        else:
            nums = [i for i, x in enumerate(segs) if x.isdigit()]
            if nums and host in ("vimeo.com", "www.vimeo.com") and len(segs) <= 4 and nums[-1] >= len(segs) - 2:
                vid = segs[nums[-1]]
                hash_ = segs[nums[-1] + 1] if len(segs) > nums[-1] + 1 and re.match(r"^[0-9a-f]{8,12}$", segs[nums[-1] + 1]) else dict(urllib.parse.parse_qsl(p.query)).get("h")
        if vid:
            ref = vid + (f"/{hash_}" if hash_ and re.match(r"^[0-9a-f]{6,16}$", hash_) else "")
            return {"provider": "vimeo", "url": f"https://vimeo.com/{ref}", "ref": ref, "kind": "video"}
    if _host_is(host, "twitch.tv"):
        if host == "clips.twitch.tv" and segs:
            return {"provider": "twitch", "url": f"https://clips.twitch.tv/{segs[0]}", "ref": f"clip:{segs[0]}", "kind": "video"}
        if len(segs) >= 3 and segs[1] == "clip":
            return {"provider": "twitch", "url": f"https://clips.twitch.tv/{segs[2]}", "ref": f"clip:{segs[2]}", "kind": "video"}
        if len(segs) >= 2 and segs[0] == "videos" and segs[1].isdigit():
            return {"provider": "twitch", "url": f"https://www.twitch.tv/videos/{segs[1]}", "ref": f"video:{segs[1]}", "kind": "video"}
        if host in ("www.twitch.tv", "twitch.tv", "m.twitch.tv") and len(segs) == 1 and re.match(r"^[A-Za-z0-9_]{3,25}$", segs[0]) \
                and segs[0].lower() not in ("directory", "downloads", "jobs", "turbo", "settings", "friends", "subscriptions", "wallet", "p", "store", "videos", "popout", "embed"):
            return {"provider": "twitch", "url": f"https://www.twitch.tv/{segs[0].lower()}", "ref": f"channel:{segs[0].lower()}", "kind": "video"}
    ext = (p.path.rsplit(".", 1)[-1].lower() if "." in p.path.rsplit("/", 1)[-1] else "")
    if ext in MEDIA_EXT:
        return {"provider": "media", "url": url, "ref": url, "kind": "audio" if ext in AUDIO_EXT else "video"}
    return {"provider": "web", "url": url, "ref": url, "kind": "page"}


def item_id(info):
    key = f"{info['provider']}|{info['ref']}"
    return "lk" + hashlib.sha1(key.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- #
#  Room items
# --------------------------------------------------------------------------- #
def _clean_text(value, limit, default=""):
    if not isinstance(value, str):
        return default
    value = re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit] or default


def safe_thumb(url):
    if not isinstance(url, str) or len(url) > 400:
        return None
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    return url if p.scheme == "https" and any(host == h or host.endswith("." + h) for h in THUMB_HOSTS) else None


def _num(value, lo, hi):
    try:
        v = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return max(lo, min(hi, v))


def sanitize_link_item(raw):
    """What a room accepts as a link: the provider, id and canonical URL are always recomputed here from the URL itself."""
    if not isinstance(raw, dict):
        return None
    link = raw.get("link") if isinstance(raw.get("link"), dict) else {}
    info = classify(link.get("url") or raw.get("url") or "")
    if not info:
        return None
    provider = info["provider"]
    title = _clean_text(raw.get("title"), 200) or (LABELS[provider] if provider != "web" else (urllib.parse.urlsplit(info["url"]).hostname or "Web page"))
    out = {
        "kind": "link", "id": item_id(info), "title": title,
        "channel": _clean_text(raw.get("channel"), 120) or LABELS[provider],
        "channel_id": None, "channel_handle": None,
        "duration": _num(raw.get("duration"), 0, 10 ** 7), "thumbnail": safe_thumb(raw.get("thumbnail")),
        "live_status": "is_live" if raw.get("live_status") == "is_live" or (provider == "twitch" and str(info["ref"]).startswith("channel:")) else None,
        "is_short": False, "view_count": None, "timestamp": None,
        "link": {"provider": provider, "url": info["url"], "ref": info["ref"], "kind": info["kind"],
                 **({"embeddable": bool(link.get("embeddable"))} if provider == "web" else {})},
    }
    return out


# --------------------------------------------------------------------------- #
#  Careful fetching
# --------------------------------------------------------------------------- #
def _public_ip(host, port):
    """Resolve and refuse anything that is not a public address. Returns the address to connect to."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise LinkError(502, "unreachable", "That address could not be found.")
    pick = None
    for fam, _t, _p, _c, sa in infos:
        ip = ipaddress.ip_address(sa[0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified or getattr(ip, "is_site_local", False):
            raise LinkError(400, "private_address", "That address is not allowed.")
        if ip.version == 6 and ip.ipv4_mapped:
            raise LinkError(400, "private_address", "That address is not allowed.")
        pick = pick or sa[0]
    if not pick:
        raise LinkError(502, "unreachable", "That address could not be reached.")
    return pick


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to an address that was already checked, with the real host name for SNI and certificate checks."""
    def __init__(self, host, ip, port, timeout):
        super().__init__(ip, port, timeout=timeout, context=ssl.create_default_context())
        self._real_host = host

    def connect(self):
        sock = socket.create_connection((self.host, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self._real_host)


def fetch(url, method="GET", max_bytes=300_000, timeout=7, hops=4, headers=None):
    """-> (status, headers(dict, lower-case), body bytes). Follows a few redirects; every hop is checked."""
    for _ in range(hops + 1):
        p = urllib.parse.urlsplit(url)
        host, port = p.hostname, p.port or (443 if p.scheme == "https" else 80)
        if p.scheme not in ("http", "https") or not host:
            raise LinkError(400, "bad_url", "That is not a web address.")
        ip = _public_ip(host, port)
        conn = _Pinned(host, ip, port, timeout) if p.scheme == "https" else http.client.HTTPConnection(ip, port, timeout=timeout)
        path = (p.path or "/") + (f"?{p.query}" if p.query else "")
        try:
            conn.request(method, path, headers={"Host": host if not p.port else f"{host}:{p.port}", "User-Agent": "Mozilla/5.0 (compatible; CouchsideLinkPreview/1.0)",
                                                "Accept": "text/html,application/xhtml+xml,*/*;q=0.5", "Accept-Language": "en", "Accept-Encoding": "identity", **(headers or {})})
            res = conn.getresponse()
            hdrs = {k.lower(): v for k, v in res.getheaders()}
            if res.status in (301, 302, 303, 307, 308) and hdrs.get("location"):
                url = urllib.parse.urljoin(url, hdrs["location"])
                continue
            body = res.read(max_bytes) if method != "HEAD" else b""
            return res.status, hdrs, body
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise LinkError(502, "unreachable", f"Could not reach that address ({type(exc).__name__}).")
        finally:
            conn.close()
    raise LinkError(502, "too_many_redirects", "That address redirects too many times.")


def http_json(url, timeout=6):
    """Fixed, trusted API endpoints only (oEmbed of the providers); never called with a visitor-chosen host."""
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 (compatible; CouchsideLinkPreview/1.0)"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read(200_000).decode("utf-8", "replace"))


# --------------------------------------------------------------------------- #
#  Metadata
# --------------------------------------------------------------------------- #
_META_RE = re.compile(r"<meta\s+[^>]*?>", re.I | re.S)
_ATTR_RE = re.compile(r"([a-zA-Z_:\-]+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def parse_html_meta(body, base_url=""):
    text = body.decode("utf-8", "replace")
    meta = {}
    for tag in _META_RE.findall(text[:200_000]):
        attrs = {k.lower(): v.strip("\"'") for k, v in _ATTR_RE.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key and "content" in attrs and key not in meta:
            meta[key] = html.unescape(attrs["content"])
    m = _TITLE_RE.search(text[:200_000])
    title = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    image = meta.get("og:image") or meta.get("twitter:image") or ""
    return {"title": meta.get("og:title") or meta.get("twitter:title") or title, "site": meta.get("og:site_name") or "",
            "description": meta.get("og:description") or meta.get("description") or "", "image": image}


def frame_policy(headers):
    """True when the page's headers allow it to be shown inside another site's iframe."""
    xfo = (headers.get("x-frame-options") or "").lower()
    if xfo and ("deny" in xfo or "sameorigin" in xfo or "allow-from" in xfo):
        return False
    csp = headers.get("content-security-policy") or ""
    m = re.search(r"frame-ancestors\s+([^;]*)", csp, re.I)
    if m:
        v = m.group(1).strip().lower()
        if v in ("*", "https:", "http: https:", "https: http:"):
            return True
        return False                       # 'none', 'self', or an allow-list that will not contain this site
    return True


_cache = {}
_cache_lock = threading.Lock()
CACHE_TTL = 600
_hits = {}


def rate_ok(ip, per_minute=40):
    now = time.time()
    with _cache_lock:
        hits = [t for t in _hits.get(ip, ()) if now - t < 60]
        if len(hits) >= per_minute:
            _hits[ip] = hits
            return False
        hits.append(now)
        _hits[ip] = hits
        if len(_hits) > 5000:
            for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
                _hits.pop(k, None)
    return True


def _oembed(info, getter):
    p = info["provider"]
    url = info["url"]
    q = urllib.parse.quote(url, safe="")
    if p == "spotify":
        return getter(f"https://open.spotify.com/oembed?url={q}")
    if p == "soundcloud":
        return getter(f"https://soundcloud.com/oembed?format=json&url={q}")
    if p == "vimeo":
        return getter(f"https://vimeo.com/api/oembed.json?url={q}")
    return None


def resolve(text, fetcher=None, getter=None):
    """Everything the UI needs to show a link before and while it plays. Never raises for a link that merely has no metadata."""
    info = classify(text)
    if not info:
        raise LinkError(400, "bad_link", "That does not look like a web address.")
    key = f"{info['provider']}|{info['ref']}"
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    fetcher = fetcher or fetch
    getter = getter or http_json
    pre = None
    if info["provider"] == "web":
        import archive as archive_mod                         # an archive.org page: use the item's best playable file instead of the page
        ident = archive_mod.parse_url(info["url"])
        if ident:
            try:
                got = archive_mod.resolve(ident)
                if got["media"]:
                    media_url = got["media"][0]["url"]
                    pre = {"provider": "media", "url": media_url, "ref": media_url, "kind": "audio" if got["kind"] == "audio" else "video", "id": item_id({"provider": "media", "ref": media_url}),
                           "title": _clean_text(got["title"], 200), "channel": _clean_text(got["creator"], 120) or "Internet Archive", "thumbnail": got["thumbnail"],
                           "duration": got["media"][0]["length"], "embeddable": None}
            except archive_mod.ArchiveError:
                pre = None
    if pre:
        with _cache_lock:
            _cache[key] = (time.time() + CACHE_TTL, pre)
        return pre
    out = {"provider": info["provider"], "url": info["url"], "ref": info["ref"], "kind": info["kind"], "id": item_id(info),
           "title": "", "channel": LABELS[info["provider"]], "thumbnail": None, "duration": None, "embeddable": None}
    try:
        if info["provider"] in ("spotify", "soundcloud", "vimeo"):
            data = _oembed(info, getter) or {}
            out["title"] = _clean_text(data.get("title"), 200)
            out["channel"] = _clean_text(data.get("author_name") or data.get("provider_name"), 120) or out["channel"]
            out["thumbnail"] = safe_thumb(data.get("thumbnail_url"))
            out["duration"] = _num(data.get("duration"), 0, 10 ** 7)
        elif info["provider"] == "twitch":
            ref = info["ref"]
            out["title"] = ref.split(":", 1)[1] if ref.startswith("channel:") else {"video": "Twitch broadcast", "clip": "Twitch clip"}[ref.split(":", 1)[0]]
            out["channel"] = "Twitch" + (" · live" if ref.startswith("channel:") else "")
        elif info["provider"] == "media":
            status, hdrs, _ = fetcher(info["url"], method="HEAD", timeout=6)
            ctype = (hdrs.get("content-type") or "").lower()
            if status >= 400:
                raise LinkError(502, "unreachable", f"The file answered with an error ({status}).")
            name = urllib.parse.unquote(info["url"].split("?")[0].rsplit("/", 1)[-1])
            out["title"] = _clean_text(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", name).replace("_", " ").replace("-", " "), 200) or "Audio / video file"
            out["channel"] = urllib.parse.urlsplit(info["url"]).hostname or "Direct file"
            if ctype.startswith("audio/"):
                out["kind"] = "audio"
            elif ctype.startswith("video/"):
                out["kind"] = "video"
        else:
            status, hdrs, body = fetcher(info["url"], method="GET", max_bytes=250_000, timeout=7)
            ctype = (hdrs.get("content-type") or "").lower()
            if ctype.startswith(("audio/", "video/")) or "mpegurl" in ctype:          # a media file without a telling extension
                out.update(provider="media", kind="audio" if ctype.startswith("audio/") else "video")
                out["title"] = _clean_text(urllib.parse.unquote(info["url"].split("?")[0].rsplit("/", 1)[-1]), 200) or "Audio / video file"
                out["channel"] = urllib.parse.urlsplit(info["url"]).hostname or "Direct file"
                out["id"] = item_id({"provider": "media", "ref": info["url"]})
                out["ref"] = info["url"]
            else:
                meta = parse_html_meta(body, info["url"])
                host = urllib.parse.urlsplit(info["url"]).hostname or ""
                out["title"] = _clean_text(meta["title"], 200) or host
                out["channel"] = _clean_text(meta["site"], 120) or host
                out["embeddable"] = bool(status < 400 and frame_policy(hdrs))
                image = urllib.parse.urljoin(info["url"], meta["image"]) if meta["image"] else ""
                out["preview_image"] = image if image.startswith("https://") else None      # shown by the browser only; never stored in rooms
    except LinkError:
        raise
    except (urllib.error.URLError, OSError, ValueError, KeyError):
        pass                                                                                   # no metadata is fine: the link still plays
    with _cache_lock:
        _cache[key] = (time.time() + CACHE_TTL, out)
        if len(_cache) > 800:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:200]:
                _cache.pop(k, None)
    return out


# --------------------------------------------------------------------------- #
#  Lichess: a ready-to-play game link for two friends (no account, no token)
# --------------------------------------------------------------------------- #
LICHESS_OPEN = "https://lichess.org/api/challenge/open"
# Lichess game ids are 8 letters / digits. The API has returned them as a bare id, as a full link, and as a link with a
# colour suffix, so we accept any of those and always build the canonical links ourselves from the id.
_LICHESS_BARE_ID = re.compile(r"^[A-Za-z0-9]{8}$")
_LICHESS_LINK_ID = re.compile(r"^(?:https?://)?(?:www\.)?lichess\.org/([A-Za-z0-9]{8})(?=[/?#]|$)")


def _lichess_game_id(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if _LICHESS_BARE_ID.match(value):
        return value
    m = _LICHESS_LINK_ID.match(value)
    return m.group(1) if m else None


def _lichess_answer_id(data):
    """Find the game id in whatever shape Lichess answered with."""
    if not isinstance(data, dict):
        return None
    ch = data.get("challenge") if isinstance(data.get("challenge"), dict) else {}
    for candidate in (ch.get("id"), ch.get("url"), data.get("id"), data.get("url"), data.get("urlWhite"), data.get("urlBlack")):
        gid = _lichess_game_id(candidate)
        if gid:
            return gid
    return None


def lichess_challenge(minutes=10, increment=0, post=None):
    """An open challenge on lichess.org: anybody who opens the link can take a seat. White / black links are handed out
    separately so the two friends do not fight over colours. `post` is replaceable in tests."""
    minutes = max(0, min(180, int(minutes)))
    increment = max(0, min(180, int(increment)))
    if minutes == 0 and increment == 0:
        minutes = 10
    form = {"rated": "false", "variant": "standard", "name": "Couchside game"}
    form.update({"clock.limit": str(minutes * 60), "clock.increment": str(increment)})
    post = post or _post_form
    try:
        data = post(LICHESS_OPEN, form)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise LinkError(502, "lichess_unreachable", f"Lichess did not answer ({type(exc).__name__}).")
    gid = _lichess_answer_id(data)
    if not gid:
        raise LinkError(502, "lichess_bad_answer", "Lichess gave an answer that could not be used.")
    url = f"https://lichess.org/{gid}"
    return {"id": gid, "url": url, "white": f"{url}?color=white", "black": f"{url}?color=black",
            "clock": f"{minutes}+{increment}"}


def _post_form(url, form):
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, method="POST", headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded",
                                                                         "User-Agent": "Couchside (watch-together app)"})
    with urllib.request.urlopen(req, timeout=8) as res:
        return json.loads(res.read(100_000).decode("utf-8"))
