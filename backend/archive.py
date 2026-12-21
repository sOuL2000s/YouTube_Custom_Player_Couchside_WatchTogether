"""Free movies, music and old games from the Internet Archive (archive.org), played inside a room.

The Archive's own collections of public-domain and openly shared material are searched through its public JSON API (no account,
no key), and the best browser-playable file of an item becomes a normal "direct file" link, so it plays in the shared player and
stays in sync for the whole room. Items with no playable file (emulated old games, for example) fall back to the Archive's embed
page, which is shown in the player when archive.org allows it.

    search(q, kind)   kind: movies | audio | games   -> {"items": [{id, title, creator, year, thumbnail, ...}]}
    resolve(id)       -> {id, title, creator, kind, media: [{name, title, url, length}], embed, page, thumbnail}
    parse_url(text)   -> identifier of an archive.org/details/<id> (or /embed/<id>, /download/<id>) link, else None

Only archive.org is ever contacted (fixed host, identifiers validated), so no visitor-chosen address is fetched here.
"""
import re
import threading
import time
import urllib.parse
import urllib.request
import json

API = "https://archive.org/advancedsearch.php"
META = "https://archive.org/metadata/"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,100}$")
COLLECTIONS = {
    "movies": ("movies", "(feature_films OR classic_tv OR prelinger OR silent_films OR opensource_movies OR animationandcartoons OR classic_cartoons)"),
    "audio": ("audio", "(opensource_audio OR audio_music OR librivoxaudio OR podcasts OR etree)"),
    "games": ("software", "(internetarcade OR softwarelibrary_msdos_games OR softwarelibrary_win3_games OR classicpcgames)"),
}
VIDEO_FMT = ("h.264", "h.264 hd", "mpeg4", "512kb mpeg4", "ogg video", "webm")
AUDIO_FMT = ("vbr mp3", "mp3", "64kbps mp3", "128kbps mp3", "ogg vorbis")
VIDEO_EXT = (".mp4", ".m4v", ".webm", ".ogv")
AUDIO_EXT = (".mp3", ".ogg", ".m4a")
MAX_TRACKS = 80
TTL = 600
_cache = {}
_lock = threading.Lock()


class ArchiveError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def payload(self):
        return {"error": self.message, "code": self.code}


def parse_url(text):
    """The item identifier of an archive.org link, or None."""
    try:
        p = urllib.parse.urlsplit(str(text or "").strip())
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or host not in ("archive.org", "www.archive.org"):
        return None
    segs = [urllib.parse.unquote(s) for s in p.path.split("/") if s]
    if len(segs) >= 2 and segs[0] in ("details", "embed", "download") and ID_RE.match(segs[1]):
        return segs[1]
    return None


def _get_json(url, timeout=10, limit=3_000_000):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 (compatible; Couchside/1.0)"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read(limit).decode("utf-8", "replace"))


def _cached(key, make):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    value = make()
    with _lock:
        _cache[key] = (now + TTL, value)
        if len(_cache) > 400:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(k, None)
    return value


def _text(v, limit=160):
    if isinstance(v, list):
        v = v[0] if v else ""
    v = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(v or ""))).strip()
    return v[:limit]


def thumb(ident):
    return f"https://archive.org/services/img/{urllib.parse.quote(ident)}"


def search(q, kind="movies", page=1, getter=None):
    if kind not in COLLECTIONS:
        raise ArchiveError(400, "bad_kind", "Choose movies, audio or games.")
    q = re.sub(r"[^\w\s'\-]", " ", str(q or ""), flags=re.U)
    q = re.sub(r"\s+", " ", q).strip()[:80]
    page = max(1, min(int(page or 1), 20))
    mtype, colls = COLLECTIONS[kind]
    text = f"({q}) AND " if q else ""
    query = f"{text}mediatype:{mtype} AND collection:{colls}"
    params = [("q", query), ("rows", "24"), ("page", str(page)), ("output", "json"), ("sort[]", "downloads desc")] + \
             [("fl[]", f) for f in ("identifier", "title", "creator", "year", "downloads", "runtime")]
    url = API + "?" + urllib.parse.urlencode(params)
    getter = getter or _get_json
    try:
        data = _cached(("s", url), lambda: getter(url))
    except (OSError, ValueError) as exc:
        raise ArchiveError(502, "archive_unreachable", "The Internet Archive did not answer. Try again in a moment.") from exc
    docs = (data.get("response") or {}).get("docs") or []
    items = []
    for d in docs:
        ident = d.get("identifier")
        if not isinstance(ident, str) or not ID_RE.match(ident):
            continue
        items.append({"id": ident, "title": _text(d.get("title")) or ident, "creator": _text(d.get("creator"), 80), "year": _text(d.get("year"), 8),
                      "runtime": _text(d.get("runtime"), 20), "thumbnail": thumb(ident), "kind": kind})
    return {"items": items, "page": page, "kind": kind, "next": page + 1 if len(docs) >= 24 else None}


def _length_seconds(v):
    try:
        if ":" in str(v):
            secs = 0
            for part in str(v).split(":"):
                secs = secs * 60 + float(part)
            return int(secs)
        return int(float(v))
    except (TypeError, ValueError):
        return None


def pick_media(files, mediatype):
    """The playable files of an item, best first: movies -> ONE file (the standard H.264 derivative), audio -> every track in order."""
    fmts, exts = (VIDEO_FMT, VIDEO_EXT) if mediatype == "movies" else (AUDIO_FMT, AUDIO_EXT) if mediatype == "audio" else (VIDEO_FMT + AUDIO_FMT, VIDEO_EXT + AUDIO_EXT)
    good = []
    for f in files or []:
        name = str(f.get("name") or "")
        low = name.lower()
        if not name or "/" in name or "_thumb" in low or low.endswith("_sample.mp4") or not low.endswith(exts):
            continue
        fmt = str(f.get("format") or "").lower()
        if fmt and fmt not in fmts:
            continue
        try:
            size = int(f.get("size") or 0)
        except ValueError:
            size = 0
        good.append({"name": name, "fmt": fmt, "size": size, "length": _length_seconds(f.get("length")), "title": _text(f.get("title") or "", 120), "track": f.get("track")})
    if not good:
        return []
    if mediatype == "movies":
        rank = {f: i for i, f in enumerate(VIDEO_FMT)}
        good.sort(key=lambda f: (rank.get(f["fmt"], 9), f["size"] if f["size"] else 10 ** 12))
        return good[:1]
    # audio: one format only (derivatives repeat the same song), in track order
    first = min(good, key=lambda f: AUDIO_FMT.index(f["fmt"]) if f["fmt"] in AUDIO_FMT else 9)["fmt"]
    tracks = [f for f in good if f["fmt"] == first]
    tracks.sort(key=lambda f: (str(f["track"] or "").zfill(4), f["name"]))
    return tracks[:MAX_TRACKS]


def resolve(ident, getter=None):
    if not isinstance(ident, str) or not ID_RE.match(ident):
        raise ArchiveError(400, "bad_id", "That is not an Internet Archive item.")
    getter = getter or _get_json
    try:
        data = _cached(("m", ident), lambda: getter(META + urllib.parse.quote(ident)))
    except (OSError, ValueError) as exc:
        raise ArchiveError(502, "archive_unreachable", "The Internet Archive did not answer. Try again in a moment.") from exc
    meta = data.get("metadata") or {}
    if not meta:
        raise ArchiveError(404, "not_found", "The Internet Archive has no such item.")
    if meta.get("access-restricted-item") in ("true", True):
        raise ArchiveError(403, "restricted", "This item is only for borrowing on archive.org, so it cannot be played here.")
    mediatype = _text(meta.get("mediatype"), 20)
    base = f"https://archive.org/download/{urllib.parse.quote(ident)}/"
    media = [{"name": m["name"], "title": m["title"] or re.sub(r"\.[A-Za-z0-9]{2,4}$", "", m["name"]).replace("_", " "), "length": m["length"],
              "url": base + urllib.parse.quote(m["name"])} for m in pick_media(data.get("files"), mediatype)]
    return {"id": ident, "title": _text(meta.get("title")) or ident, "creator": _text(meta.get("creator"), 80), "kind": mediatype,
            "media": media, "embed": f"https://archive.org/embed/{urllib.parse.quote(ident)}", "page": f"https://archive.org/details/{urllib.parse.quote(ident)}",
            "thumbnail": thumb(ident), "license": _text(meta.get("licenseurl"), 200) or None}
