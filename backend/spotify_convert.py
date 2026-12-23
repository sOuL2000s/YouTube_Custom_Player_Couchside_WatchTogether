"""Spotify link -> YouTube Music songs.

Spotify only plays 30-second previews to people without Premium, so a pasted Spotify track / album / playlist is turned
into the same songs on YouTube Music, which play in full in the normal player (and sync in rooms like any other song).

1. Get the song list (title, artists, length) of the link:
   - with SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET on the server: Spotify's Web API (reliable; public playlists, albums, tracks);
   - without them, or when the API refuses (Spotify's own editorial playlists are closed to client-credential apps):
     the public embed page of the link, whose data block lists the songs. Needs no account and no key.
2. Find each song on YouTube Music (search, then spotify.pick_match scores title / artist / length) - a few at a time, so the
   first songs can start playing while the rest are still being found.

Everything network-related is injectable, so the tests run offline.
"""
import json
import logging
import re
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import links as links_mod
import spotify as sp_mod
import ytmusic

CONVERTIBLE = ("track", "album", "playlist")          # no limit on how many songs a list may have
EMBED = "https://open.spotify.com/embed/{typ}/{sid}"
PLAYLIST_PAGE = "https://open.spotify.com/playlist/{sid}"       # the full page prints the song count
log = logging.getLogger(__name__)
_NEXT = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)

_lists = ytmusic.TTLCache(ttl=900, size=200)           # (type, id) -> head + tracks
_found = ytmusic.TTLCache(ttl=6 * 3600, size=6000)     # one track -> its YouTube Music item (or None)


class ConvertError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


# --------------------------------------------------------------------------- #
#  1. The song list
# --------------------------------------------------------------------------- #
def _track(title, artists, duration=None):
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    names = [re.sub(r"\s+", " ", str(a)).strip() for a in artists or [] if a and str(a).strip()]
    if not title:
        return None
    d = None
    try:
        d = float(duration) if duration else None
    except (TypeError, ValueError):
        d = None
    return {"title": title[:200], "artists": names[:4], "duration": int(round(d)) if d else None}


def _split_artists(text):
    parts = re.split(r"\s*(?:,|\u00a0|&|;|\bfeat\.?\b|\bft\.?\b)\s*", str(text or ""), flags=re.I)
    return [p for p in (x.strip() for x in parts) if p]


def _walk(node, key, depth=0):
    """First value stored under `key` anywhere inside parsed JSON."""
    if depth > 12:
        return None
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            r = _walk(v, key, depth + 1)
            if r is not None:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _walk(v, key, depth + 1)
            if r is not None:
                return r
    return None


def _ms(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 1000.0 if v > 1000 else v          # the embed says milliseconds; be forgiving


def _cover(entity):
    for key in ("coverArt", "visualIdentity"):
        box = entity.get(key)
        srcs = (box.get("sources") or box.get("image")) if isinstance(box, dict) else None
        if isinstance(srcs, list):
            urls = [sp_mod.safe_image(s.get("url")) for s in srcs if isinstance(s, dict) and s.get("url")]
            urls = [u for u in urls if u]
            if urls:
                return urls[len(urls) // 2] if len(urls) > 2 else urls[0]
    return None


def parse_embed(html_text, typ):
    """The public embed page of a Spotify link -> {"head": {...}, "tracks": [...]}. Tolerant of layout changes."""
    m = _NEXT.search(html_text or "")
    if not m:
        raise ConvertError(502, "spotify_unreadable", "Spotify's page could not be read.")
    try:
        data = json.loads(m.group(1))
    except ValueError:
        raise ConvertError(502, "spotify_unreadable", "Spotify's page could not be read.")
    entity = _walk(data, "entity")
    if not isinstance(entity, dict):
        raise ConvertError(404, "not_found", "Spotify did not show anything for that link.")
    title = entity.get("name") or entity.get("title") or ""
    rows = entity.get("trackList")
    tracks = []
    if typ == "track" or not isinstance(rows, list):
        arts = [a.get("name") for a in entity.get("artists") or [] if isinstance(a, dict)] or _split_artists(entity.get("subtitle"))
        t = _track(title, arts, _ms(entity.get("duration") or entity.get("durationMs")))
        if t:
            tracks.append(t)
        head = {"title": title, "channel": ", ".join(t["artists"]) if t else "", "thumbnail": _cover(entity)}
        return {"head": head, "tracks": tracks}
    for row in rows:
        if not isinstance(row, dict):
            continue
        t = _track(row.get("title"), _split_artists(row.get("subtitle")), _ms(row.get("duration")))
        if t:
            tracks.append(t)
    head = {"title": title, "channel": entity.get("subtitle") or "", "thumbnail": _cover(entity)}
    return {"head": head, "tracks": tracks}


def parse_song_count(html_text):
    """The number of songs a playlist page announces (meta music:song_count, or the description's 'N items')."""
    tags = re.findall(r"<meta\b[^>]*>", html_text, flags=re.I)
    for tag in tags:
        if "music:song_count" in tag:
            m = re.search(r'content="(\d+)"', tag)
            if m:
                return int(m.group(1))
    for tag in tags:
        if "og:description" in tag or "twitter:description" in tag:
            m = re.search(r"(\d[\d,]*) items", tag)
            if m:
                return int(m.group(1).replace(",", ""))
    return None


def _playlist_total(sid, fetch):
    """Best effort: the song count from the playlist page, or None if it cannot be read."""
    try:
        status, _hdr, body = fetch(PLAYLIST_PAGE.format(sid=sid), max_bytes=2_000_000, timeout=9,
                                   headers={"Accept": "text/html", "Accept-Language": "en"})
    except Exception:
        return None
    if status >= 400:
        return None
    return parse_song_count(body.decode("utf-8", "replace"))


def _from_embed(typ, sid, fetch):
    status, _hdr, body = fetch(EMBED.format(typ=typ, sid=sid), max_bytes=2_000_000, timeout=9,
                               headers={"Accept": "text/html", "Accept-Language": "en"})
    if status == 404:
        raise ConvertError(404, "not_found", "Spotify could not find that. Is the playlist public?")
    if status >= 400:
        raise ConvertError(502, "spotify_unreachable", f"Spotify answered {status}.")
    res = parse_embed(body.decode("utf-8", "replace"), typ)
    res["via"] = "embed"
    res["total_songs"] = _playlist_total(sid, fetch) if typ == "playlist" else len(res["tracks"])
    return res


def _from_api(typ, sid, api):
    """Web API (needs credentials on the server). Playlists are paged."""
    if typ == "track":
        obj = api.call(f"/tracks/{sid}", market=api.market)
        t = _track(obj.get("name"), [a.get("name") for a in obj.get("artists") or []], _ms(obj.get("duration_ms")))
        if not t:
            raise ConvertError(404, "not_found", "Spotify could not find that.")
        return {"head": {"title": t["title"], "channel": ", ".join(t["artists"]), "thumbnail": sp_mod.best_image((obj.get("album") or {}).get("images"))}, "tracks": [t]}
    if typ == "album":
        obj = api.call(f"/albums/{sid}", market=api.market)
        rows = list((obj.get("tracks") or {}).get("items") or [])
        nxt = (obj.get("tracks") or {}).get("next")
        while nxt:
            page = api.call(f"/albums/{sid}/tracks", market=api.market, limit=50, offset=len(rows))
            more = page.get("items") or []
            if not more:
                break
            rows += more
            nxt = page.get("next")
        tracks = [t for t in (_track(r.get("name"), [a.get("name") for a in r.get("artists") or []], _ms(r.get("duration_ms"))) for r in rows if isinstance(r, dict)) if t]
        head = {"title": obj.get("name") or "Album", "channel": ", ".join(a.get("name") for a in obj.get("artists") or [] if a.get("name")), "thumbnail": sp_mod.best_image(obj.get("images"))}
        return {"head": head, "tracks": tracks, "via": "api", "total_songs": len(tracks)}
    # Spotify renamed the playlist endpoints in 2026: /tracks -> /items, and each row's "track" -> "item" (old names
    # now answer 403 for apps in developer mode). Read both key names so either response shape works.
    head_obj = api.call(f"/playlists/{sid}", market=api.market, fields="name,images,owner(display_name)")
    tracks, offset = [], 0
    while True:                                          # every page, however long the list is
        page = api.call(f"/playlists/{sid}/items", market=api.market, limit=50, offset=offset)
        rows = page.get("items") or []
        for row in rows:
            r = (row or {}).get("item") or (row or {}).get("track")
            if isinstance(r, dict) and r.get("type", "track") == "track":
                t = _track(r.get("name"), [a.get("name") for a in r.get("artists") or []], _ms(r.get("duration_ms")))
                if t:
                    tracks.append(t)
        offset += len(rows)
        if not rows or not page.get("next"):
            break
    head = {"title": head_obj.get("name") or "Playlist", "channel": (head_obj.get("owner") or {}).get("display_name") or "", "thumbnail": sp_mod.best_image(head_obj.get("images"))}
    return {"head": head, "tracks": tracks, "via": "api", "total_songs": len(tracks)}


def song_list(url, api=None, fetch=None):
    """-> (type, id, {"head", "tracks"}) for a pasted Spotify address."""
    parsed = sp_mod.parse_spotify(url)
    if not parsed:
        raise ConvertError(400, "not_spotify", "That is not a Spotify link.")
    typ, sid = parsed
    if typ not in CONVERTIBLE:
        raise ConvertError(422, "not_convertible", "Podcasts and artists have no YouTube Music version; they open in Spotify's own player.")
    api = api if api is not None else _default_api()
    fetch = fetch or links_mod.fetch

    def produce():
        err = None
        if api is not None and api.configured():
            try:
                return _from_api(typ, sid, api)
            except sp_mod.SpotifyError as exc:             # 403 / 404 on editorial playlists, rate limits ...
                err = exc
                log.warning("Spotify Web API did not return the songs of %s %s (HTTP %s); using the public page, "
                            "which lists only the first songs of a playlist", typ, sid, exc.status)
            except ConvertError:
                raise
        try:
            return _from_embed(typ, sid, fetch)
        except links_mod.LinkError as exc:
            raise ConvertError(502, "spotify_unreachable", "Spotify could not be reached from the server.") from exc
        except ConvertError:
            if err is not None and err.status == 429:
                raise ConvertError(429, "rate_limited", "Spotify is rate-limiting the server. Try again in a moment.")
            raise

    res = _lists.get(("list", typ, sid), produce)
    if not res["tracks"]:
        raise ConvertError(404, "empty", "That Spotify link has no songs I can read. Is the playlist public?")
    return typ, sid, res


_api_singleton = None


def _default_api():
    global _api_singleton
    if _api_singleton is None:
        _api_singleton = sp_mod.Spotify()
    return _api_singleton


# --------------------------------------------------------------------------- #
#  2. Finding the songs on YouTube Music
# --------------------------------------------------------------------------- #
def _query(track):
    return f"{track['title']} {' '.join(track['artists'][:2])}".strip()[:150]


def find_song(track, search=None, region="US"):
    """The YouTube Music song for a Spotify track, or None. Raises ytmusic.MusicError only when YouTube Music is unreachable."""
    search = search or ytmusic.search
    key = (track["title"].lower(), tuple(a.lower() for a in track["artists"][:2]), track["duration"])

    def produce():
        q = _query(track)
        res = search(q, "songs", None, region)
        hit = sp_mod.pick_match(track, res.get("items") or [])
        if hit is None:                                   # the "songs" filter hides some uploads: look at everything once
            res = search(q, "all", None, region)
            hit = sp_mod.pick_match(track, [i for i in (res.get("items") or []) if i.get("kind") == "video"])
        return hit

    return _found.get(key, produce)


def convert(url, offset=0, limit=10, region="US", api=None, fetch=None, search=None, workers=4):
    """One page of the converted list.

    -> {"head", "total", "offset", "next": int|None, "items": [YouTube Music songs, in order], "missing": [{"title", "artists"}]}
    """
    typ, sid, res = song_list(url, api=api, fetch=fetch)
    tracks = res["tracks"]
    total = len(tracks)
    songs_in_list = max(total, res.get("total_songs") or total)      # the whole list, which may be longer than what we got
    try:
        offset = max(0, int(offset))
        limit = max(1, min(15, int(limit)))
    except (TypeError, ValueError):
        raise ConvertError(400, "bad_request", "Bad page.")
    chunk = tracks[offset: offset + limit]
    out = [None] * len(chunk)
    errors = []
    lock = threading.Lock()

    def one(i):
        try:
            out[i] = find_song(chunk[i], search=search, region=region)
        except ytmusic.MusicError as exc:
            with lock:
                errors.append(exc)

    if chunk:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(chunk)))) as pool:
            list(pool.map(one, range(len(chunk))))
    if chunk and len(errors) == len(chunk):
        raise ConvertError(502, "music_unreachable", "YouTube Music could not be reached from the server.")
    items, missing, seen = [], [], set()
    for t, hit in zip(chunk, out):
        if hit is None:
            missing.append({"title": t["title"], "artists": t["artists"]})
        elif hit["id"] not in seen:
            seen.add(hit["id"])
            items.append(hit)
    nxt = offset + limit if offset + limit < total else None
    return {"type": typ, "head": res["head"], "total": total, "songs_in_list": songs_in_list,
            "truncated": songs_in_list > total, "via": res.get("via", "api"),
            "offset": offset, "next": nxt, "items": items, "missing": missing}
