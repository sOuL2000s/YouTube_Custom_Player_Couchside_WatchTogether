"""YouTube Music support for Couchside.

YouTube Music's catalogue is YouTube: every song is a YouTube video id, so a song found here plays in the same embedded
player as everything else (queue, miniplayer, Watch Together all work unchanged). What this module adds is the
*catalogue*: song / album / artist / playlist search, artist pages (top songs, albums, singles ...), album track lists,
and "all songs of an artist" for shuffle-play. It talks to YouTube Music's own web API (InnerTube, client WEB_REMIX),
the one music.youtube.com uses. No account, no API key of ours.

That API is undocumented and YouTube changes its JSON now and then, so every parser here is *tolerant*: it looks for
the stable building blocks (``musicResponsiveListItemRenderer`` rows, ``musicTwoRowItemRenderer`` cards, the shelves
that hold them) wherever they sit, skips what it does not understand, and never raises on a missing key. Network
failures raise ``MusicError`` so the server can fall back to plain YouTube search.

Normalised items (all JSON-friendly):

* song / video : ``{"kind": "video", "id": videoId, "title", "channel": "Artist, Artist", "artist_id", "album", "duration", "thumbnail", "music": true}``
* artist       : ``{"kind": "artist", "id": browseId, "title", "subtitle", "thumbnail"}``
* album        : ``{"kind": "album", "id": browseId, "title", "channel": artist, "year", "type", "thumbnail"}``
* playlist     : ``{"kind": "mplaylist", "id": playlistId, "title", "channel": owner, "subtitle", "thumbnail"}``
"""
import json
import re
import threading
import time
import urllib.parse

import innertube

BASE = "https://music.youtube.com/youtubei/v1/"
# the public web key music.youtube.com itself ships; the API also answers without it
API_KEY = "AIzaSyC9XL3ZjWddXya6X74dJoCTL-WEYFDNX30"
CLIENT_VERSION = "1.20241127.01.00"
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
BROWSE_ID_RE = re.compile(r"^(?:UC[\w-]{20,30}|MPLA[\w-]{8,40}|MPREb_[\w-]{6,40}|VL[\w-]{10,60}|FEmusic_[a-z_]{3,40}|MPSP[\w-]{6,40})$")
PLAYLIST_ID_RE = re.compile(r"^[\w-]{10,80}$")

# search filters (the ``params`` YouTube Music sends when you click a chip)
FILTERS = {
    "songs": "EgWKAQIIAWoMEA4QChADEAQQCRAF",
    "videos": "EgWKAQIQAWoMEA4QChADEAQQCRAF",
    "albums": "EgWKAQIYAWoMEA4QChADEAQQCRAF",
    "artists": "EgWKAQIgAWoMEA4QChADEAQQCRAF",
    "playlists": "EgWKAQIoAWoMEA4QChADEAQQCRAF",
}

PAGE_ARTIST, PAGE_ALBUM, PAGE_PLAYLIST = "MUSIC_PAGE_TYPE_ARTIST", "MUSIC_PAGE_TYPE_ALBUM", "MUSIC_PAGE_TYPE_PLAYLIST"
_ARTIST_PAGES = (PAGE_ARTIST, "MUSIC_PAGE_TYPE_USER_CHANNEL", "MUSIC_PAGE_TYPE_LIBRARY_ARTIST")
_ALBUM_PAGES = (PAGE_ALBUM, "MUSIC_PAGE_TYPE_AUDIOBOOK")
_TYPE_WORDS = {"song", "video", "album", "ep", "single", "artist", "playlist", "podcast", "episode", "profile", "station"}


class MusicError(Exception):
    pass


# --------------------------------------------------------------------------- #
#  Network
# --------------------------------------------------------------------------- #
_post = None


def set_post(fn):
    """Tests replace the network: ``fn(endpoint, body, query)`` -> parsed JSON."""
    global _post
    _post = fn


def _real_post(endpoint, body, query=""):
    url = f"{BASE}{endpoint}?prettyPrint=false&key={API_KEY}{query}"
    headers = {"Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/",
               "X-Origin": "https://music.youtube.com", "X-Goog-Visitor-Id": ""}
    try:
        raw = innertube.fetch(url, data=body, headers=headers, timeout=15)
    except innertube.InnerTubeError as exc:
        raise MusicError(str(exc))
    try:
        return json.loads(raw)
    except ValueError:
        raise MusicError("YouTube Music did not answer with JSON")


def _context(region="US"):
    return {"client": {"clientName": "WEB_REMIX", "clientVersion": CLIENT_VERSION, "hl": "en", "gl": region or "US"}}


def call(endpoint, body, region="US", query=""):
    payload = dict(body)
    payload["context"] = _context(region)
    resp = (_post or _real_post)(endpoint, payload, query)
    if not isinstance(resp, dict):
        raise MusicError("unexpected answer")
    if resp.get("error"):
        raise MusicError(str(resp["error"].get("message") if isinstance(resp["error"], dict) else resp["error"])[:200])
    return resp


# --------------------------------------------------------------------------- #
#  Generic JSON helpers
# --------------------------------------------------------------------------- #
def walk(node, key):
    """Every value stored under ``key`` anywhere in the structure, in document order."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if key in cur:
                yield cur[key]
            stack.extend(reversed([v for v in cur.values() if isinstance(v, (dict, list))]))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))


def dig(node, *path, default=None):
    cur = node
    for p in path:
        if isinstance(p, int):
            if isinstance(cur, list) and -len(cur) <= p < len(cur):
                cur = cur[p]
            else:
                return default
        elif isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


def runs_of(text_node):
    runs = dig(text_node, "runs", default=None)
    if isinstance(runs, list):
        return [r for r in runs if isinstance(r, dict)]
    if isinstance(text_node, dict) and "simpleText" in text_node:
        return [{"text": str(text_node["simpleText"])}]
    return []


def text_of(text_node):
    return "".join(str(r.get("text", "")) for r in runs_of(text_node)).strip()


def duration_seconds(s):
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s*", str(s or ""))
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def short_count(text):
    """'12.3M subscribers' / '1.2K monthly audience' -> a readable label, untouched."""
    return str(text or "").strip()[:60]


def best_thumb(node, size=320):
    """Largest thumbnail in a ``thumbnails`` list, resized to about ``size`` px when it is a Google image URL."""
    thumbs = None
    for key in ("thumbnails",):
        for found in walk(node, key):
            if isinstance(found, list) and found:
                thumbs = found
                break
        if thumbs:
            break
    if not thumbs:
        return None
    thumbs = [t for t in thumbs if isinstance(t, dict) and isinstance(t.get("url"), str)]
    if not thumbs:
        return None
    url = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))["url"]
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith("https://"):
        return None
    url = re.sub(r"=w\d+-h\d+[^\s?]*$", f"=w{size}-h{size}-l90-rj", url)
    url = re.sub(r"=s\d+[^\s?]*$", f"=s{size}", url)
    return url[:400]


def _page_type(endpoint):
    return dig(endpoint, "browseEndpoint", "browseEndpointContextSupportedConfigs", "browseEndpointContextMusicConfig", "pageType", default="")


def _browse_of(node):
    """(browseId, pageType) of a navigationEndpoint-bearing node (or run)."""
    ep = dig(node, "navigationEndpoint", default=None) or dig(node, "onTap", default=None) or {}
    bid = dig(ep, "browseEndpoint", "browseId", default=None)
    return (bid, _page_type(ep)) if bid else (None, "")


def _watch_of(node):
    """(videoId, playlistId) of the first watchEndpoint inside ``node``."""
    for ep in walk(node, "watchEndpoint"):
        if isinstance(ep, dict):
            return ep.get("videoId"), ep.get("playlistId")
    return None, None


def join_names(names):
    return ", ".join(n for n in names if n)


def hq(video_id):
    return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"


# --------------------------------------------------------------------------- #
#  Row / card parsers
# --------------------------------------------------------------------------- #
def parse_row(row, fallback_artist=None, fallback_thumb=None, fallback_album=None):
    """A ``musicResponsiveListItemRenderer`` -> normalised item (or None)."""
    if not isinstance(row, dict):
        return None
    cols = []
    for c in row.get("flexColumns") or []:
        t = dig(c, "musicResponsiveListItemFlexColumnRenderer", "text", default={})
        cols.append(runs_of(t))
    title = "".join(str(r.get("text", "")) for r in (cols[0] if cols else [])).strip()
    if not title:
        return None
    vid = dig(row, "playlistItemData", "videoId", default=None)
    if not vid:
        for ep in walk(row.get("overlay", {}), "watchEndpoint"):
            if isinstance(ep, dict) and ep.get("videoId"):
                vid = ep["videoId"]
                break
    if not vid and cols:
        for r in cols[0]:
            v = dig(r, "navigationEndpoint", "watchEndpoint", "videoId", default=None)
            if v:
                vid = v
                break
    thumb = best_thumb(row.get("thumbnail"), 320) or fallback_thumb

    # every run after the title, across the other columns
    sub_runs = [r for col in cols[1:] for r in col]
    artists, artist_ids, album, label, duration, year = [], [], fallback_album, None, None, None
    for r in sub_runs:
        txt = str(r.get("text", "")).strip()
        if not txt or txt in ("•", "·", "&", ","):
            continue
        bid, page = _browse_of(r)
        if bid and page in _ARTIST_PAGES:
            artists.append(txt)
            artist_ids.append(bid)
        elif bid and page in _ALBUM_PAGES:
            album = txt
        elif duration_seconds(txt) is not None:
            duration = duration_seconds(txt)
        elif txt.lower() in _TYPE_WORDS and label is None and not bid:
            label = txt.lower()
        elif re.fullmatch(r"(19|20)\d\d", txt):
            year = int(txt)
        elif not bid and not artists and label is not None and not re.search(r"\b(views?|plays?|subscribers?|songs?|monthly)\b", txt, re.I):
            artists.append(txt)                           # artist name without a link (e.g. "Various Artists")
    fixed = dig(row, "fixedColumns", 0, "musicResponsiveListItemFixedColumnRenderer", "text", default=None)
    if duration is None and fixed:
        duration = duration_seconds(text_of(fixed))
    if not artists and fallback_artist:
        artists = [fallback_artist]

    bid, page = _browse_of(row)
    if not bid:
        bid, page = _browse_of({"navigationEndpoint": dig(row, "navigationEndpoint", default={})})
    if vid and VIDEO_ID_RE.match(vid):
        return {"kind": "video", "id": vid, "title": title, "channel": join_names(artists),
                "artist_id": artist_ids[0] if artist_ids else None, "album": album, "duration": duration,
                "thumbnail": thumb or hq(vid), "music": True, "label": label}
    if bid and page in _ARTIST_PAGES:
        sub = " · ".join(str(r.get("text", "")).strip() for r in sub_runs if str(r.get("text", "")).strip() not in ("•", "·"))
        sub = re.sub(r"^Artist\s*·\s*", "", sub)
        return {"kind": "artist", "id": bid, "title": title, "subtitle": short_count(sub), "thumbnail": thumb}
    if bid and page in _ALBUM_PAGES:
        return {"kind": "album", "id": bid, "title": title, "channel": join_names(artists), "year": year,
                "type": (label or "album").capitalize(), "thumbnail": thumb}
    if bid and (page == PAGE_PLAYLIST or bid.startswith("VL")):
        owner = join_names(artists) or next((str(r.get("text", "")).strip() for r in sub_runs
                                             if str(r.get("text", "")).strip() not in ("•", "·", "Playlist")), "")
        return {"kind": "mplaylist", "id": re.sub(r"^VL", "", bid), "title": title, "channel": owner[:80],
                "subtitle": "", "thumbnail": thumb}
    return None


def parse_card(card, fallback_artist=None):
    """A ``musicTwoRowItemRenderer`` (carousel card) -> normalised item (or None)."""
    if not isinstance(card, dict):
        return None
    title_runs = runs_of(card.get("title"))
    title = "".join(str(r.get("text", "")) for r in title_runs).strip()
    if not title:
        return None
    sub_runs = runs_of(card.get("subtitle"))
    thumb = best_thumb(card.get("thumbnailRenderer"), 320)
    bid, page = _browse_of(card)
    if not bid:
        bid, page = _browse_of(title_runs[0]) if title_runs else (None, "")
    vid, _ = _watch_of(card.get("navigationEndpoint", {}))
    if not vid:
        vid = dig(card, "navigationEndpoint", "watchEndpoint", "videoId", default=None)
    texts = [str(r.get("text", "")).strip() for r in sub_runs if str(r.get("text", "")).strip() not in ("", "•", "·")]
    artists = [str(r.get("text", "")).strip() for r in sub_runs
               if _page_type({"browseEndpoint": dig(r, "navigationEndpoint", "browseEndpoint", default={})}) in _ARTIST_PAGES]
    year = next((int(t) for t in texts if re.fullmatch(r"(19|20)\d\d", t)), None)
    label = texts[0].lower() if texts and texts[0].lower() in _TYPE_WORDS else None
    if vid and VIDEO_ID_RE.match(vid) and not bid:
        return {"kind": "video", "id": vid, "title": title, "channel": join_names(artists) or fallback_artist or (texts[0] if texts else ""),
                "artist_id": None, "album": None, "duration": None, "thumbnail": thumb or hq(vid), "music": True, "label": "video"}
    if bid and page in _ARTIST_PAGES:
        return {"kind": "artist", "id": bid, "title": title, "subtitle": short_count(" · ".join(texts)), "thumbnail": thumb}
    if bid and (page in _ALBUM_PAGES or bid.startswith("MPREb")):
        return {"kind": "album", "id": bid, "title": title,
                "channel": join_names(artists) or fallback_artist or (texts[-1] if texts and texts[-1] != label and not re.fullmatch(r"(19|20)\d\d", texts[-1]) else ""),
                "year": year, "type": (label or "album").capitalize(), "thumbnail": thumb}
    if bid and (page == PAGE_PLAYLIST or bid.startswith("VL")):
        return {"kind": "mplaylist", "id": re.sub(r"^VL", "", bid), "title": title,
                "channel": join_names(artists) or (texts[0] if texts else "")[:80], "subtitle": "", "thumbnail": thumb}
    return None


def collect_items(node, fallback_artist=None, fallback_thumb=None, fallback_album=None):
    """All rows and cards below ``node`` as normalised items, in order, without duplicates."""
    out, seen = [], set()
    stack = [node]
    # an iterative document-order walk that keeps rows and cards interleaved the way the page shows them
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            it = None
            if "musicResponsiveListItemRenderer" in cur:
                it = parse_row(cur["musicResponsiveListItemRenderer"], fallback_artist, fallback_thumb, fallback_album)
            elif "musicTwoRowItemRenderer" in cur:
                it = parse_card(cur["musicTwoRowItemRenderer"], fallback_artist)
            if it:
                key = (it["kind"], it["id"])
                if key not in seen:
                    seen.add(key)
                    out.append(it)
                continue
            if "musicResponsiveListItemRenderer" in cur or "musicTwoRowItemRenderer" in cur:
                continue
            stack.extend(reversed([v for v in cur.values() if isinstance(v, (dict, list))]))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))
    return out


def next_token(resp):
    """Continuation token (next page of a list), old and new response shapes."""
    for nc in walk(resp, "nextContinuationData"):
        if isinstance(nc, dict) and nc.get("continuation"):
            return nc["continuation"]
    for cc in walk(resp, "continuationCommand"):
        if isinstance(cc, dict) and cc.get("token"):
            return cc["token"]
    return None


# --------------------------------------------------------------------------- #
#  Search
# --------------------------------------------------------------------------- #
def top_result(resp):
    """The big 'Top result' card of an unfiltered search (musicCardShelfRenderer) as an item."""
    for card in walk(resp, "musicCardShelfRenderer"):
        title_runs = runs_of(dig(card, "title", default={}))
        title = "".join(str(r.get("text", "")) for r in title_runs).strip()
        if not title:
            continue
        bid, page = _browse_of(title_runs[0]) if title_runs else (None, "")
        if not bid:
            bid, page = _browse_of(card)
        sub = [str(r.get("text", "")).strip() for r in runs_of(dig(card, "subtitle", default={})) if str(r.get("text", "")).strip() not in ("•", "·", "")]
        thumb = best_thumb(card.get("thumbnail"), 320)
        vid, _ = _watch_of(card.get("title", {}))
        if not vid:
            vid, _ = _watch_of(card.get("onTap", {}))
        label = sub[0].lower() if sub else ""
        if bid and page in _ARTIST_PAGES:
            return {"kind": "artist", "id": bid, "title": title, "subtitle": short_count(" · ".join(sub[1:] or sub)), "thumbnail": thumb, "top": True}
        if bid and (page in _ALBUM_PAGES):
            return {"kind": "album", "id": bid, "title": title, "channel": sub[1] if len(sub) > 1 else "", "year": None,
                    "type": label.capitalize() if label in _TYPE_WORDS else "Album", "thumbnail": thumb, "top": True}
        if vid and VIDEO_ID_RE.match(vid):
            artists = [s for s in sub[1:] if duration_seconds(s) is None][:1]
            return {"kind": "video", "id": vid, "title": title, "channel": artists[0] if artists else "", "artist_id": None,
                    "album": None, "duration": next((duration_seconds(s) for s in sub if duration_seconds(s) is not None), None),
                    "thumbnail": thumb or hq(vid), "music": True, "label": label, "top": True}
    return None


def search(q, kind="all", token=None, region="US"):
    """-> {"items": [...], "next": token|None, "top": item|None}.  kind: all | songs | videos | albums | artists | playlists"""
    q = (q or "").strip()
    if not q:
        return {"items": [], "next": None, "top": None}
    if token:
        qs = "&ctoken=" + urllib.parse.quote(token, safe="") + "&continuation=" + urllib.parse.quote(token, safe="") + "&type=next"
        resp = call("search", {}, region, qs)
    else:
        body = {"query": q}
        if kind in FILTERS:
            body["params"] = FILTERS[kind]
        resp = call("search", body, region)
    items = collect_items(resp)
    top = None if token else top_result(resp)
    if top and not any(i["kind"] == top["kind"] and i["id"] == top["id"] for i in items):
        items.insert(0, top)
    elif top:
        for i in items:
            if i["kind"] == top["kind"] and i["id"] == top["id"]:
                i["top"] = True
    want = {"songs": ("video",), "videos": ("video",), "albums": ("album",), "artists": ("artist",), "playlists": ("mplaylist",)}.get(kind)
    if want:
        items = [i for i in items if i["kind"] in want]
        if kind == "songs":
            items = [i for i in items if i.get("label") != "video" or i.get("album")] or items
    return {"items": items, "next": next_token(resp), "top": top}


# --------------------------------------------------------------------------- #
#  Sections (home, new releases, artist shelves)
# --------------------------------------------------------------------------- #
def _shelf_title(shelf):
    return (text_of(dig(shelf, "header", "musicCarouselShelfBasicHeaderRenderer", "title", default={}))
            or text_of(dig(shelf, "header", "musicShelfBasicHeaderRenderer", "title", default={}))
            or text_of(dig(shelf, "title", default={})))


def sections(resp, fallback_artist=None):
    """Shelves of a browse page -> [{"title", "items", "more": browseId|None}] (only non-empty ones)."""
    out = []
    stack = [resp]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            hit = None
            for key in ("musicCarouselShelfRenderer", "musicShelfRenderer", "gridRenderer"):
                if key in cur and isinstance(cur[key], dict):
                    hit = cur[key]
                    break
            if hit is not None:
                items = collect_items(hit.get("contents") or hit.get("items") or [], fallback_artist)
                if items:
                    more = (dig(hit, "header", "musicCarouselShelfBasicHeaderRenderer", "moreContentButton", "buttonRenderer", "navigationEndpoint", "browseEndpoint", "browseId", default=None)
                            or dig(hit, "bottomEndpoint", "browseEndpoint", "browseId", default=None)
                            or dig(hit, "title", "runs", 0, "navigationEndpoint", "browseEndpoint", "browseId", default=None))
                    out.append({"title": _shelf_title(hit), "items": items, "more": more})
                continue
            stack.extend(reversed([v for v in cur.values() if isinstance(v, (dict, list))]))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))
    return out


def home(region="US"):
    resp = call("browse", {"browseId": "FEmusic_home"}, region)
    return {"sections": [s for s in sections(resp) if s["title"]][:12]}


def new_releases(region="US"):
    resp = call("browse", {"browseId": "FEmusic_new_releases_albums"}, region)
    items = [i for i in collect_items(resp) if i["kind"] == "album"]
    return {"items": items[:30]}


# --------------------------------------------------------------------------- #
#  Artist
# --------------------------------------------------------------------------- #
def _artist_header(resp):
    hdr = (dig(resp, "header", "musicImmersiveHeaderRenderer", default=None)
           or dig(resp, "header", "musicVisualHeaderRenderer", default=None)
           or dig(resp, "header", "musicHeaderRenderer", default=None) or {})
    name = text_of(hdr.get("title"))
    desc = text_of(hdr.get("description"))
    subs = (text_of(dig(hdr, "subscriptionButton", "subscribeButtonRenderer", "longSubscriberCountText", default={}))
            or text_of(dig(hdr, "subscriptionButton", "subscribeButtonRenderer", "subscriberCountText", default={})))
    thumb = best_thumb(hdr.get("thumbnail") or hdr.get("foregroundThumbnail"), 512)
    plays = text_of(dig(hdr, "monthlyListenerCount", default={}))
    return {"name": name, "description": desc[:1500], "subscribers": short_count(subs), "listeners": short_count(plays), "thumbnail": thumb}


def parse_artist(resp, browse_id):
    head = _artist_header(resp)
    songs, songs_list = [], None
    shelves = []
    for sec in sections(resp, fallback_artist=None):
        title = sec["title"].lower()
        if title in ("songs", "top songs") and not songs:
            songs = [i for i in sec["items"] if i["kind"] == "video"]
            more = sec.get("more") or ""
            if more:
                songs_list = re.sub(r"^VL", "", more)
        else:
            shelves.append(sec)
    for s in songs:                                           # rows on the artist page do not repeat the artist's name
        if not s.get("channel"):
            s["channel"] = head["name"]
        if not s.get("artist_id"):
            s["artist_id"] = browse_id
    albums = [s for s in shelves if s["title"].lower() in ("albums",)]
    singles = [s for s in shelves if s["title"].lower() in ("singles", "singles & eps", "singles and eps", "eps")]
    videos = [s for s in shelves if s["title"].lower() in ("videos",)]
    others = [s for s in shelves if s not in albums + singles + videos]
    # artist radio / "play" button
    radio, play_vid = None, None
    for key in ("startRadioButton", "playButton", "shuffleButton"):
        vid, pl = _watch_of(dig(resp, "header", "musicImmersiveHeaderRenderer", key, default={}))
        if pl and not radio and pl.startswith("RD"):
            radio = pl
        if vid and not play_vid:
            play_vid = vid
    return {
        "id": browse_id, "name": head["name"], "description": head["description"], "subscribers": head["subscribers"],
        "listeners": head["listeners"], "thumbnail": head["thumbnail"],
        "songs": songs, "songs_playlist": songs_list,
        "albums": [i for s in albums for i in s["items"] if i["kind"] == "album"],
        "albums_more": next((s["more"] for s in albums if s.get("more")), None),
        "singles": [i for s in singles for i in s["items"] if i["kind"] == "album"],
        "singles_more": next((s["more"] for s in singles if s.get("more")), None),
        "videos": [i for s in videos for i in s["items"] if i["kind"] == "video"],
        "related": [i for s in others for i in s["items"] if i["kind"] == "artist"][:20],
        "playlists": [i for s in others for i in s["items"] if i["kind"] == "mplaylist"][:12],
        "radio": radio, "play_video": play_vid,
    }


def norm_browse_id(raw):
    raw = (raw or "").strip()
    if not BROWSE_ID_RE.match(raw):
        raise MusicError("That is not a YouTube Music id")
    return raw


def artist(browse_id, region="US"):
    bid = norm_browse_id(browse_id)
    resp = call("browse", {"browseId": bid}, region)
    out = parse_artist(resp, bid)
    if not out["name"] and not out["songs"] and not out["albums"]:
        raise MusicError("Artist page was empty")
    return out


# --------------------------------------------------------------------------- #
#  Albums and playlists
# --------------------------------------------------------------------------- #
def _collection_header(resp):
    hdr = (dig(resp, "header", "musicResponsiveHeaderRenderer", default=None)
           or dig(resp, "header", "musicDetailHeaderRenderer", default=None)
           or dig(resp, "header", "musicEditablePlaylistDetailHeaderRenderer", "header", "musicResponsiveHeaderRenderer", default=None)
           or dig(resp, "header", "musicEditablePlaylistDetailHeaderRenderer", "header", "musicDetailHeaderRenderer", default=None)
           or next(iter(walk(resp, "musicResponsiveHeaderRenderer")), None)
           or next(iter(walk(resp, "musicDetailHeaderRenderer")), None) or {})
    title = text_of(hdr.get("title"))
    sub = runs_of(hdr.get("subtitle")) or runs_of(hdr.get("straplineTextOne"))
    strap = runs_of(hdr.get("straplineTextOne"))
    artists = [str(r.get("text", "")).strip() for r in (strap + sub) if _page_type({"browseEndpoint": dig(r, "navigationEndpoint", "browseEndpoint", default={})}) in _ARTIST_PAGES]
    owner = text_of(hdr.get("straplineTextOne")) or ""
    year = None
    for r in sub:
        t = str(r.get("text", "")).strip()
        if re.fullmatch(r"(19|20)\d\d", t):
            year = int(t)
    artist_ids = list(dict.fromkeys(dig(r, "navigationEndpoint", "browseEndpoint", "browseId", default=None) for r in (strap + sub)
                                    if _page_type({"browseEndpoint": dig(r, "navigationEndpoint", "browseEndpoint", default={})}) in _ARTIST_PAGES))
    return {"title": title, "artists": list(dict.fromkeys(artists)), "artist_ids": [a for a in artist_ids if a], "owner": owner, "year": year,
            "thumbnail": best_thumb(hdr.get("thumbnail") or hdr.get("foregroundThumbnail"), 512)}


def find_audio_playlist(resp):
    """The OLAK5uy… playlist that plays an album (or any ``list=`` id given by a play button)."""
    raw = json.dumps(resp)
    m = re.search(r"OLAK5uy_[\w-]{33}", raw)
    if m:
        return m.group(0)
    for ep in walk(resp, "watchPlaylistEndpoint"):
        if isinstance(ep, dict) and ep.get("playlistId") and not str(ep["playlistId"]).startswith("RD"):
            return ep["playlistId"]
    return None


def album(browse_id, region="US"):
    bid = norm_browse_id(browse_id)
    resp = call("browse", {"browseId": bid}, region)
    head = _collection_header(resp)
    artist_name = join_names(head["artists"]) or head["owner"]
    tracks = [i for i in collect_items(resp, fallback_artist=artist_name, fallback_thumb=head["thumbnail"], fallback_album=head["title"]) if i["kind"] == "video"]
    artist_id = head["artist_ids"][0] if head["artist_ids"] else None
    for t in tracks:
        if not t.get("album"):
            t["album"] = head["title"]
        if not t.get("artist_id") and artist_id:
            t["artist_id"] = artist_id
        if not t.get("thumbnail") or t["thumbnail"].startswith("https://i.ytimg.com/vi/"):
            t["thumbnail"] = head["thumbnail"] or t["thumbnail"]
    if not tracks:
        raise MusicError("Album has no tracks")
    return {"id": bid, "title": head["title"], "channel": artist_name, "artist_id": artist_id, "year": head["year"], "thumbnail": head["thumbnail"],
            "items": tracks, "playlist": find_audio_playlist(resp), "kind": "album"}


def playlist(list_id, region="US", token=None):
    """Songs of a YouTube Music playlist / album playlist / artist 'songs' list (one page + continuation token)."""
    lid = (list_id or "").strip()
    if not PLAYLIST_ID_RE.match(lid):
        raise MusicError("That is not a playlist id")
    if token:
        qs = "&ctoken=" + urllib.parse.quote(token, safe="") + "&continuation=" + urllib.parse.quote(token, safe="") + "&type=next"
        resp = call("browse", {}, region, qs)
        head = {"title": "", "artists": [], "owner": "", "thumbnail": None}
    else:
        resp = call("browse", {"browseId": lid if lid.startswith("VL") else "VL" + lid}, region)
        head = _collection_header(resp)
    items = [i for i in collect_items(resp, fallback_artist=join_names(head["artists"]) or None) if i["kind"] == "video"]
    return {"id": re.sub(r"^VL", "", lid), "title": head["title"], "channel": head["owner"] or join_names(head["artists"]),
            "thumbnail": head["thumbnail"], "items": items, "next": next_token(resp), "kind": "mplaylist"}


def all_playlist_songs(list_id, region="US", limit=500, max_pages=12):
    first = playlist(list_id, region)
    items, tok, pages = list(first["items"]), first["next"], 1
    while tok and len(items) < limit and pages < max_pages:
        try:
            more = playlist(list_id, region, token=tok)
        except MusicError:
            break
        known = {i["id"] for i in items}
        items.extend(i for i in more["items"] if i["id"] not in known)
        tok = more["next"]
        pages += 1
    first["items"], first["next"] = items[:limit], None
    return first


def artist_songs(browse_id, region="US", limit=500):
    """Every song of an artist, for 'Shuffle all'.

    1. the artist's own "Songs" list (what music.youtube.com shows under *Songs → See all*);
    2. otherwise the tracks of the artist's albums and singles (fetched in parallel), plus the top songs.
    """
    from concurrent.futures import ThreadPoolExecutor
    bid = norm_browse_id(browse_id)
    page = artist(bid, region)
    songs = []
    if page["songs_playlist"]:
        try:
            songs = all_playlist_songs(page["songs_playlist"], region, limit)["items"]
        except MusicError:
            songs = []
    if len(songs) < 8:
        album_ids = [a["id"] for a in (page["albums"] + page["singles"])][:24]

        def one(aid):
            try:
                return album(aid, region)["items"]
            except MusicError:
                return []

        extra = []
        if album_ids:
            with ThreadPoolExecutor(max_workers=6) as ex:
                for chunk in ex.map(one, album_ids):
                    extra.extend(chunk)
        songs = songs + page["songs"] + extra
    seen, out = set(), []
    for s in songs:
        if s["id"] in seen:
            continue
        seen.add(s["id"])
        if not s.get("channel"):
            s["channel"] = page["name"]
        if not s.get("artist_id"):
            s["artist_id"] = bid
        out.append(s)
    return {"artist": {"id": bid, "name": page["name"], "thumbnail": page["thumbnail"]}, "items": out[:limit]}


# --------------------------------------------------------------------------- #
#  Radio ("up next" for a song)
# --------------------------------------------------------------------------- #
def parse_panel_video(r):
    """A ``playlistPanelVideoRenderer`` (queue / radio entry) -> normalised song."""
    vid = r.get("videoId") or dig(r, "navigationEndpoint", "watchEndpoint", "videoId", default=None)
    if not isinstance(vid, str) or not VIDEO_ID_RE.match(vid):
        return None
    title = text_of(r.get("title"))
    if not title:
        return None
    by = runs_of(r.get("longBylineText") or r.get("shortBylineText"))
    artists, ids, album, year = [], [], None, None
    for run in by:
        txt = str(run.get("text", "")).strip()
        if not txt or txt in ("•", "·", "&", ","):
            continue
        bid, page = _browse_of(run)
        if bid and page in _ARTIST_PAGES:
            artists.append(txt)
            ids.append(bid)
        elif bid and page in _ALBUM_PAGES:
            album = txt
        elif re.fullmatch(r"(19|20)\d\d", txt):
            year = int(txt)
        elif not bid and not artists:
            artists.append(txt)
    return {"kind": "video", "id": vid, "title": title, "channel": join_names(artists), "artist_id": ids[0] if ids else None,
            "album": album, "duration": duration_seconds(text_of(r.get("lengthText"))), "thumbnail": best_thumb(r.get("thumbnail"), 320) or hq(vid),
            "music": True, "label": "song"}


def radio(video_id, region="US", limit=40):
    """Songs YouTube Music would play after ``video_id`` (its automatic radio), the seed song first."""
    if not VIDEO_ID_RE.match(video_id or ""):
        raise MusicError("That is not a video id")
    resp = call("next", {"videoId": video_id, "playlistId": "RDAMVM" + video_id, "isAudioOnly": True,
                         "tunerSettingValue": "AUTOMIX_SETTING_NORMAL"}, region)
    out, seen = [], set()
    for r in walk(resp, "playlistPanelVideoRenderer"):
        it = parse_panel_video(r) if isinstance(r, dict) else None
        if it and it["id"] not in seen:
            seen.add(it["id"])
            out.append(it)
    if not out:
        raise MusicError("Radio was empty")
    return {"items": out[:limit]}


# --------------------------------------------------------------------------- #
#  Little cache (YouTube Music is slow-ish and the data changes slowly)
# --------------------------------------------------------------------------- #
class TTLCache:
    def __init__(self, ttl=600, size=300):
        self.ttl, self.size, self.data, self.lock = ttl, size, {}, threading.Lock()

    def get(self, key, produce):
        now = time.time()
        with self.lock:
            hit = self.data.get(key)
            if hit and hit[0] > now:
                return hit[1]
        value = produce()
        with self.lock:
            if len(self.data) >= self.size:
                for k in sorted(self.data, key=lambda k: self.data[k][0])[: self.size // 4]:
                    self.data.pop(k, None)
            self.data[key] = (now + self.ttl, value)
        return value
