"""Personalised "For you" ranking.

Privacy: the taste profile lives in the browser (localStorage). A short *summary* of it (top channels, top words,
a couple of recent videos) is posted to /api/foryou to get candidates and a ranking back; the server keeps nothing
except a short-lived cache of the answer, keyed by a hash of that summary.

This module is pure (no network, no clock unless passed in), so it is fully unit-tested.
Candidates come from three places (gathered in server.py): the newest uploads of channels the person watches,
YouTube's "related" lists for what they watched lately, and searches for the words they keep coming back to.
"""
import hashlib
import json
import math
import re

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
STOP = frozenset("""a an and are as at be but by for from has have how i in is it its me my of on or our so than that the their
them then there these they this to us was we were what when where which who why will with you your official video videos
new full hd 4k live part episode ep vs via feat ft amp lyrics lyric audio trailer""".split())

MAX_CHANNELS, MAX_TERMS, MAX_SEEDS, MAX_SEEN, MAX_BLOCKED = 15, 15, 5, 400, 200


def tokens(text):
    """Lower-case words worth matching on (no stop words, no bare numbers)."""
    return {w for w in re.findall(r"[^\W\d_]{3,}|[A-Za-z]+\d*", (text or "").lower()) if w not in STOP and len(w) > 2}


def _num(v, lo=0.0, hi=1e6):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return lo
    if f != f:
        return lo
    return max(lo, min(hi, f))


def _s(v, n=100):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def clean_profile(raw):
    """Whatever the browser sent -> a small, well-formed profile. Never raises."""
    raw = raw if isinstance(raw, dict) else {}
    channels = []
    for c in (raw.get("channels") or [])[:MAX_CHANNELS * 2]:
        if not isinstance(c, dict):
            continue
        cid = c.get("id") if isinstance(c.get("id"), str) and CHANNEL_ID_RE.match(c["id"]) else None
        name = _s(c.get("name"), 80)
        if cid or name:
            channels.append({"id": cid, "name": name, "w": _num(c.get("w"), 0, 1000)})
    channels = sorted([c for c in channels if c["w"] > 0], key=lambda c: -c["w"])[:MAX_CHANNELS]
    terms = []
    for t in (raw.get("terms") or [])[:MAX_TERMS * 2]:
        if isinstance(t, dict) and _s(t.get("t"), 40):
            terms.append({"t": _s(t.get("t"), 40).lower(), "w": _num(t.get("w"), 0, 1000)})
    terms = sorted([t for t in terms if t["w"] > 0], key=lambda t: -t["w"])[:MAX_TERMS]
    seeds = []
    for s in (raw.get("seeds") or [])[:MAX_SEEDS]:
        if isinstance(s, dict) and isinstance(s.get("id"), str) and VIDEO_ID_RE.match(s["id"]):
            seeds.append({"id": s["id"], "title": _s(s.get("title"), 120), "channel": _s(s.get("channel"), 80)})

    def ids(key, cap):
        return [i for i in (raw.get(key) or [])[:cap] if isinstance(i, str) and VIDEO_ID_RE.match(i)]

    blocked = [_s(x, 80).lower() for x in (raw.get("blocked_channels") or [])[:MAX_BLOCKED] if _s(x, 80)]
    return {"channels": channels, "terms": terms, "seeds": seeds, "seen": ids("seen", MAX_SEEN),
            "dismissed": ids("dismissed", MAX_BLOCKED), "blocked_channels": blocked,
            "plays": int(_num(raw.get("plays"), 0, 1e7))}


def profile_key(profile):
    """Cache key: same taste (and same recent seeds) -> same candidates for a few minutes. Seen ids are left out on purpose."""
    core = {k: profile[k] for k in ("channels", "terms", "seeds", "blocked_channels")}
    for c in core["channels"]:
        c["w"] = round(c["w"], 0)
    for t in core["terms"]:
        t["w"] = round(t["w"], 0)
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()[:20]


def is_cold(profile):
    return not profile["channels"] and not profile["terms"] and not profile["seeds"]


# --------------------------------------------------------------------------- #
#  Scoring
# --------------------------------------------------------------------------- #
SOURCE_BONUS = {"related": 1.0, "search": 0.6, "channel": 0.5, "trending": 0.0}


def _channel_match(profile, cand):
    cid = cand.get("channel_id")
    name = (cand.get("channel") or "").strip().lower()
    for c in profile["channels"]:
        if (cid and c["id"] == cid) or (name and c["name"].lower() == name):
            return c
    return None


def is_blocked(profile, cand):
    if cand.get("id") in profile["dismissed"]:
        return True
    name = (cand.get("channel") or "").strip().lower()
    cid = (cand.get("channel_id") or "").lower()
    return bool(name and name in profile["blocked_channels"]) or bool(cid and cid in profile["blocked_channels"])


def score(profile, cand, source, now, hint=None):
    """(score, reason) for one candidate."""
    top_ch = max((c["w"] for c in profile["channels"]), default=0) or 1
    top_term = max((t["w"] for t in profile["terms"]), default=0) or 1
    s = SOURCE_BONUS.get(source, 0.0)
    reason = None

    ch = _channel_match(profile, cand)
    if ch:
        s += 3.0 * (ch["w"] / top_ch) ** 0.7
    words = tokens(cand.get("title")) | tokens(cand.get("channel"))
    hits = [t for t in profile["terms"] if t["t"] in words]
    if hits:
        s += min(2.5, 2.0 * sum(t["w"] for t in hits) / top_term)

    ts = cand.get("timestamp")
    age_days = None
    if isinstance(ts, (int, float)) and ts > 0:
        age_days = max(0.0, (now - ts) / 86400.0)
        s += 1.2 * math.exp(-age_days / 14.0)
    views = cand.get("view_count")
    if isinstance(views, (int, float)) and views > 0:
        s += min(0.5, math.log10(views + 1) / 16.0)

    if cand.get("id") in profile["seen"]:
        s -= 10.0
    if cand.get("live_status") == "is_upcoming":
        s -= 3.0
    dur = cand.get("duration")
    if isinstance(dur, (int, float)) and 0 < dur < 20:
        s -= 1.0                                            # a few seconds long: rarely what someone wants in a feed

    if ch and age_days is not None and age_days <= 14:
        reason = f"New from {cand.get('channel') or ch['name']}"
    elif ch:
        reason = f"Because you watch {cand.get('channel') or ch['name']}"
    elif source == "related" and hint:
        reason = f"Because you watched “{hint[:48]}”"
    elif hits:
        reason = f"Because you like {max(hits, key=lambda t: t['w'])['t']}"
    elif source == "search" and hint:
        reason = f"Because you like {hint}"
    elif source == "trending":
        reason = "Popular right now"
    else:
        reason = "Suggested for you"
    return s, reason


def rank(profile, pools, now, limit=30, explore_every=7):
    """pools: [(source, hint, [candidate, ...]), ...] -> up to `limit` items, each with "reason".

    * the same video from several sources keeps its best score
    * nothing the person dismissed or from a blocked channel
    * no more than 4 per channel, never 3 in a row from one
    * every `explore_every`-th slot goes to something *outside* their usual channels (so the feed can surprise)
    """
    best = {}
    for source, hint, items in pools:
        for cand in items or []:
            if not isinstance(cand, dict) or cand.get("kind", "video") != "video":
                continue
            vid = cand.get("id")
            if not isinstance(vid, str) or not VIDEO_ID_RE.match(vid) or is_blocked(profile, cand):
                continue
            sc, reason = score(profile, cand, source, now, hint)
            known = _channel_match(profile, cand) is not None
            matched = known or bool(tokens(cand.get("title")) & {t["t"] for t in profile["terms"]})
            if vid not in best or sc > best[vid][0]:
                best[vid] = (sc, reason, cand, known, matched)
    ordered = sorted(best.values(), key=lambda x: -x[0])
    fresh = [x for x in ordered if x[2]["id"] not in profile["seen"]]
    pool = fresh if len(fresh) >= min(limit, 8) else ordered          # (a tiny pool may repeat what was watched rather than show nothing)
    explore = [x for x in pool if not x[4]] or [x for x in pool if not x[3]]     # prefer what matches neither their channels nor their words
    out, per, used = [], {}, set()

    def key(c):
        return (c.get("channel_id") or c.get("channel") or "").lower()

    def take(entry, reason=None):
        sc, why, cand = entry[0], entry[1], entry[2]
        item = dict(cand)
        item["reason"] = reason or why
        item["rscore"] = round(sc, 2)
        out.append(item)
        used.add(cand["id"])
        per[key(cand)] = per.get(key(cand), 0) + 1

    deferred = []
    for entry in pool:
        if len(out) >= limit:
            break
        if entry[2]["id"] in used:
            continue
        pos = len(out)
        if pos % explore_every == explore_every - 1:
            ex = next((e for e in explore if e[2]["id"] not in used and per.get(key(e[2]), 0) < 2), None)
            if ex:
                take(ex, "Something different" if ex[0] < 2.5 else None)
                continue
        k = key(entry[2])
        if per.get(k, 0) >= 4 or (len(out) >= 2 and key(out[-1]) == k and key(out[-2]) == k):
            deferred.append(entry)
            continue
        take(entry)
    for entry in deferred:                                  # too many from one channel earlier: fill the tail with them
        if len(out) >= limit:
            break
        k = key(entry[2])
        if entry[2]["id"] in used or per.get(k, 0) >= 6:
            continue
        if len(out) >= 2 and key(out[-1]) == k and key(out[-2]) == k:
            continue
        take(entry)
    return out
