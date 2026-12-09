"""Direct readers for YouTube's own pages: fast fallbacks for when yt-dlp is slow, blocked or rate-limited.

yt-dlp is the primary source for rich metadata, but a single extraction takes seconds and is the first thing
YouTube blocks on data-centre IPs. Two cheaper paths exist and are used alongside / instead of it:

* the **watch page** embeds ``ytInitialPlayerResponse`` (title, description, counts, keywords ...) and
  ``ytInitialData`` (which carries the token to load the comment section);
* the **InnerTube** JSON API (``/youtubei/v1/next``) answers a comment continuation token with the comments.

Everything here is defensive: every lookup tolerates missing keys, and any failure raises ``InnerTubeError``
so the caller can fall back to the next source. Network access goes through ``fetch`` (replaceable in tests).
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
COOKIE = "SOCS=CAI; CONSENT=YES+1"
CLIENT_VERSION = "2.20250101.00.00"
TIMEOUT = 12


class InnerTubeError(Exception):
    pass


def fetch(url, data=None, headers=None, timeout=TIMEOUT):
    """GET (or POST when ``data`` is given) and return the body as text."""
    hdrs = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Cookie": COOKIE}
    hdrs.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(6_000_000).decode("utf-8", errors="ignore")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise InnerTubeError(f"network: {exc}")


_fetch = fetch


def set_fetch(fn):
    global _fetch
    _fetch = fn or fetch


# --------------------------------------------------------------------------- #
#  Embedded JSON blobs
# --------------------------------------------------------------------------- #
def extract_json_blob(html, names):
    """Return the JSON object assigned to one of ``names`` inside an HTML page (or None)."""
    dec = json.JSONDecoder()
    for name in names:
        for m in re.finditer(re.escape(name) + r'"?\]?\s*=\s*', html):
            start = html.find("{", m.end())
            if start < 0 or start - m.end() > 4:
                continue
            try:
                obj, _ = dec.raw_decode(html[start:])
                return obj
            except ValueError:
                continue
    return None


def _text(node):
    """simpleText / runs -> plain string."""
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if "simpleText" in node:
        return str(node["simpleText"])
    if "content" in node and isinstance(node["content"], str):
        return node["content"]
    return "".join(str(r.get("text", "")) for r in node.get("runs", []) if isinstance(r, dict))


def _digits(text):
    d = re.sub(r"[^\d]", "", str(text or ""))
    return int(d) if d else None


def _short_count(text):
    """'1.2K' / '3,4 Mio' / '12M' / '1,234' -> int (best effort)."""
    t = str(text or "").strip().lower().replace(",", "")
    m = re.match(r"^([\d.]+)\s*([kmb]?)", t)
    if not m:
        return None
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    return int(n * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2)])


# --------------------------------------------------------------------------- #
#  Video details
# --------------------------------------------------------------------------- #
def parse_player_response(pr):
    """ytInitialPlayerResponse -> a plain dict of details. Raises InnerTubeError when the video is unplayable/absent."""
    if not isinstance(pr, dict):
        raise InnerTubeError("no player response")
    vd = pr.get("videoDetails") or {}
    status = (pr.get("playabilityStatus") or {}).get("status")
    if not vd.get("videoId"):
        raise InnerTubeError(f"no video details ({status or 'unknown'})")
    micro = (pr.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    return {
        "id": vd.get("videoId"),
        "title": vd.get("title") or _text(micro.get("title")),
        "description": vd.get("shortDescription") or _text(micro.get("description")) or "",
        "channel": vd.get("author") or "",
        "channel_id": vd.get("channelId"),
        "view_count": _digits(vd.get("viewCount")),
        "duration": _digits(vd.get("lengthSeconds")) or None,
        "tags": [t for t in (vd.get("keywords") or []) if isinstance(t, str)][:20],
        "is_live": bool(vd.get("isLive")),
        "live_status": "is_live" if vd.get("isLive") else ("was_live" if vd.get("isLiveContent") else None),
        "category": micro.get("category"),
        "publish_date": micro.get("publishDate") or micro.get("uploadDate"),
        "embeddable": micro.get("isEmbeddable") if "isEmbeddable" in micro else None,
        "playability": status,
    }


def watch_page(video_id):
    """(player_response, initial_data) parsed from the watch page HTML."""
    html = _fetch(f"https://www.youtube.com/watch?v={urllib.parse.quote(video_id)}&hl=en&bpctr=9999999999&has_verified=1")
    pr = extract_json_blob(html, ["ytInitialPlayerResponse"])
    data = extract_json_blob(html, ["ytInitialData"])
    if pr is None and data is None:
        raise InnerTubeError("watch page had no embedded data (consent / bot wall?)")
    return pr, data, html


def player_api(video_id):
    """The /player endpoint, tried as a few different clients (they are blocked independently)."""
    last = None
    for client in ({"clientName": "WEB", "clientVersion": CLIENT_VERSION},
                   {"clientName": "ANDROID", "clientVersion": "19.44.38", "androidSdkVersion": 30},
                   {"clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER", "clientVersion": "2.0"}):
        try:
            body = {"context": {"client": {**client, "hl": "en", "gl": "US"}}, "videoId": video_id,
                    "contentCheckOk": True, "racyCheckOk": True}
            raw = _fetch("https://www.youtube.com/youtubei/v1/player?prettyPrint=false", data=body)
            return json.loads(raw)
        except (InnerTubeError, ValueError) as exc:
            last = exc
    raise InnerTubeError(f"player api failed: {last}")


def video_details(video_id):
    """Title, description, counts ... without yt-dlp. Page scrape first, InnerTube second."""
    errors = []
    try:
        pr, data, _html = watch_page(video_id)
        if pr:
            return parse_player_response(pr)
    except InnerTubeError as exc:
        errors.append(str(exc))
    try:
        return parse_player_response(player_api(video_id))
    except InnerTubeError as exc:
        errors.append(str(exc))
    raise InnerTubeError("; ".join(errors) or "unavailable")


# --------------------------------------------------------------------------- #
#  Comments
# --------------------------------------------------------------------------- #
def _walk(node, key):
    """Yield every value stored under ``key`` anywhere in a nested JSON structure, in document order."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if key in cur:
                yield cur[key]
            stack.extend(reversed([v for v in cur.values() if isinstance(v, (dict, list))]))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))


def comments_token(initial_data):
    """The continuation token that loads the comment section, from ytInitialData."""
    for section in _walk(initial_data, "itemSectionRenderer"):
        if not isinstance(section, dict):
            continue
        if section.get("sectionIdentifier") not in (None, "comment-item-section"):
            continue
        for cont in _walk(section, "continuationItemRenderer"):
            for tok in _walk(cont, "token"):
                if isinstance(tok, str):
                    return tok
    return None


def _api_context():
    return {"client": {"clientName": "WEB", "clientVersion": CLIENT_VERSION, "hl": "en", "gl": "US"}}


def _next(token):
    raw = _fetch("https://www.youtube.com/youtubei/v1/next?prettyPrint=false",
                 data={"context": _api_context(), "continuation": token})
    try:
        return json.loads(raw)
    except ValueError:
        raise InnerTubeError("next: not JSON")


def sort_token(response, want):
    """Continuation token of the 'Top' (0) or 'Newest' (1) sort option from a comments response."""
    for sub in _walk(response, "sortFilterSubMenuRenderer"):
        items = (sub or {}).get("subMenuItems") or []
        if len(items) > want:
            for tok in _walk(items[want], "token"):
                if isinstance(tok, str):
                    return tok
    return None


def parse_comments(response, limit=40):
    """/next response -> (comments, total_count). Supports the 2024+ entity format and the classic renderer."""
    entities = {}
    for mut in _walk(response, "mutations"):
        for item in mut if isinstance(mut, list) else []:
            payload = (item or {}).get("payload") or {}
            ce = payload.get("commentEntityPayload")
            if ce:
                entities[ce.get("key") or (ce.get("properties") or {}).get("commentId")] = ce

    out = []
    for thread in _walk(response, "commentThreadRenderer"):
        if len(out) >= limit:
            break
        c = None
        vm = ((thread or {}).get("commentViewModel") or {})
        vm = vm.get("commentViewModel") or vm
        cid = vm.get("commentId")
        key = vm.get("commentKey")
        ent = entities.get(key) if key else None
        if ent is None and cid:
            ent = next((e for e in entities.values() if (e.get("properties") or {}).get("commentId") == cid), None)
        if ent:
            props, author, tb = ent.get("properties") or {}, ent.get("author") or {}, ent.get("toolbar") or {}
            c = {
                "id": props.get("commentId") or cid,
                "text": _text(props.get("content")),
                "author": author.get("displayName", ""),
                "author_id": author.get("channelId"),
                "author_thumbnail": author.get("avatarThumbnailUrl"),
                "like_count": _short_count(tb.get("likeCountNotliked") or tb.get("likeCountLiked")),
                "published": props.get("publishedTime"),
                "is_pinned": bool(vm.get("pinnedText")),
                "is_hearted": False,
                "by_uploader": bool(author.get("isCreator")),
            }
        else:
            r = ((thread or {}).get("comment") or {}).get("commentRenderer")
            if r:
                thumbs = (r.get("authorThumbnail") or {}).get("thumbnails") or []
                c = {
                    "id": r.get("commentId"),
                    "text": _text(r.get("contentText")),
                    "author": _text(r.get("authorText")),
                    "author_id": ((r.get("authorEndpoint") or {}).get("browseEndpoint") or {}).get("browseId"),
                    "author_thumbnail": thumbs[-1].get("url") if thumbs else None,
                    "like_count": _short_count(_text(r.get("voteCount")) or r.get("likeCount")),
                    "published": _text(r.get("publishedTimeText")),
                    "is_pinned": bool(r.get("pinnedCommentBadge")),
                    "is_hearted": bool(r.get("actionButtons", {}).get("commentActionButtonsRenderer", {}).get("creatorHeart")),
                    "by_uploader": bool(r.get("authorIsChannelOwner")),
                }
        if c and c["text"]:
            if c["author_thumbnail"] and c["author_thumbnail"].startswith("//"):
                c["author_thumbnail"] = "https:" + c["author_thumbnail"]
            out.append(c)

    total = None
    for hdr in _walk(response, "commentsHeaderRenderer"):
        total = _digits(_text((hdr or {}).get("countText"))) or _digits(_text((hdr or {}).get("commentsCount")))
        if total:
            break
    return out, total


def comments(video_id, sort="top", limit=30):
    """Comments without yt-dlp: watch page -> continuation token -> /next. Raises InnerTubeError on any problem."""
    _pr, data, _html = watch_page(video_id)
    token = comments_token(data) if data else None
    if not token:
        raise InnerTubeError("no comment section (disabled, or page layout changed)")
    resp = _next(token)
    if sort == "new":
        alt = sort_token(resp, 1)
        if alt:
            resp = _next(alt)
    items, total = parse_comments(resp, limit)
    if not items:
        raise InnerTubeError("comment response held no comments")
    return items, total
