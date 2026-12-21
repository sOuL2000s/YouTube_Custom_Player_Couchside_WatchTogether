"""HTTP side of torrent mode. The server stores NOTHING and downloads NOTHING: torrents run in the visitor's browser.

What a browser cannot do on its own is all this file offers:

    GET  /api/torrent/status                     search sources, WebRTC trackers and STUN servers for the in-browser client
    GET  /api/torrent/search?q=&sources=a,b&all=1  scrape the public index sites in parallel
    GET  /api/torrent/resolve?source=&ref=       magnet for results that only reveal it on a detail page
    GET  /api/torrent/metafile?url=              relay ONE small .torrent file (index sites do not allow browsers to read them)

Adding, progress, peers, files, playback and saving all happen on the device (frontend/assets/js/btclient.js).

``TORRENT_KEY`` (optional) protects the endpoints above with a shared key (``?key=`` or ``X-Torrent-Key``).
``WEBTORRENT_TRACKERS`` (optional, comma separated ``wss://`` URLs) replaces the default WebRTC trackers.
"""
import hmac
import ipaddress
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

import ice as ice_mod
import torrent_search as ts

KEY = os.environ.get("TORRENT_KEY", "").strip()
MAX_TORRENT_FILE = 5 * 1024 * 1024
DEFAULT_TRACKERS = (
    "wss://tracker.openwebtorrent.com",
    "wss://tracker.webtorrent.dev",
    "wss://tracker.btorrent.xyz",
    "wss://tracker.files.fm:7073/announce",
)
RAW_GET = {"/api/torrent/metafile"}      # answered with raw bytes instead of JSON


class TorrentApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def payload(self):
        return {"error": self.message, "code": self.code}


def _wrap(fn):
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except ts.SearchError as exc:
            raise TorrentApiError(502 if exc.code not in ("short_query", "bad_ref", "bad_source") else 400, exc.code, exc.message)
    return run


def check_key(params, headers=None):
    if not KEY:
        return
    given = (params.get("key") or (headers.get("X-Torrent-Key") if headers else "") or "").strip()
    if not hmac.compare_digest(given.encode(), KEY.encode()):
        raise TorrentApiError(401, "key_required", "This server needs an access key for torrents.")


def trackers():
    raw = os.environ.get("WEBTORRENT_TRACKERS", "")
    custom = [t.strip() for t in raw.split(",") if t.strip().startswith(("wss://", "ws://"))]
    return custom or list(DEFAULT_TRACKERS)


def stun_urls():
    out = []
    try:
        for s in ice_mod.ice_servers().get("iceServers", []):
            if "username" in s:
                continue                          # relay credentials stay with the room/call code
            urls = s.get("urls")
            out.extend([urls] if isinstance(urls, str) else urls or [])
    except Exception:
        pass
    return [u for u in out if str(u).startswith(("stun:", "stuns:"))]


# ------------------------------------------------------------------ JSON --
def api_status(_p):
    import torrent_server                                    # optional libtorrent engine: lazy, so this module stays import-light
    return {"needs_key": bool(KEY), "sources": ts.source_list(), "trackers": trackers(), "stun": stun_urls(), "server_storage": False,
            "engine": torrent_server.status()}


@_wrap
def api_search(p):
    sources = [s for s in (p.get("sources") or "").split(",") if s]
    return ts.search(p.get("q") or "", sources=sources, video_only=p.get("all") not in ("1", "true"))


@_wrap
def api_resolve(p):
    return ts.resolve(p.get("source") or "", p.get("ref") or "")


JSON_GET = {"/api/torrent/search": api_search, "/api/torrent/resolve": api_resolve, "/api/torrent/status": api_status}
JSON_POST = {}


# ------------------------------------------------------------- metafile --
def safe_public_url(url):
    """Only http(s) URLs that point at the public internet (the server fetches them: no SSRF into private networks)."""
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise TorrentApiError(400, "bad_url", "That is not a web link to a .torrent file.")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        raise TorrentApiError(502, "unreachable", "Could not look that address up.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise TorrentApiError(400, "bad_url", "That address is not allowed.")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def looks_like_torrent(blob):
    """A .torrent is a bencoded dict that carries an ``info`` dict."""
    return bool(blob) and blob[:1] == b"d" and b"4:info" in blob[:MAX_TORRENT_FILE]


def fetch_metafile(url, opener=None, resolver=None):
    """Download one .torrent, following up to 3 redirects and re-checking every hop. Nothing is kept."""
    opener = opener or urllib.request.build_opener(_NoRedirect)
    resolver = resolver or safe_public_url          # looked up at call time, so tests can allow a local server
    for _ in range(4):
        resolver(url)
        req = urllib.request.Request(url, headers={"User-Agent": "Couchside/4.0"})
        try:
            with opener.open(req, timeout=20) as r:
                blob = r.read(MAX_TORRENT_FILE + 1)
        except urllib.error.HTTPError as exc:
            loc = exc.headers.get("Location") if exc.code in (301, 302, 303, 307, 308) else None
            if not loc:
                raise TorrentApiError(502, "fetch_failed", f"The site answered {exc.code} for that .torrent file.")
            url = urllib.parse.urljoin(url, loc)
            continue
        except Exception as exc:
            raise TorrentApiError(502, "fetch_failed", f"Could not download that .torrent file ({exc}).")
        if len(blob) > MAX_TORRENT_FILE:
            raise TorrentApiError(413, "bad_size", "That .torrent file is too large.")
        if not looks_like_torrent(blob):
            raise TorrentApiError(502, "bad_torrent", "That link did not return a .torrent file.")
        return blob
    raise TorrentApiError(502, "fetch_failed", "Too many redirects.")


def handle_raw(h, path, params):
    """Answer a RAW_GET route. ``h`` is the request handler."""
    check_key(params, h.headers)
    blob = fetch_metafile(params.get("url") or "")
    h.send_response(200)
    h.send_header("Content-Type", "application/x-bittorrent")
    h.send_header("Content-Length", str(len(blob)))
    h.send_header("Cache-Control", "no-store")
    h.send_header("Access-Control-Allow-Origin", "*")
    h.end_headers()
    h.wfile.write(blob)
