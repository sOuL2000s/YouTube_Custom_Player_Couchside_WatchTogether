"""Lyrics for Music mode: find the right song's lyrics (time-synced when possible) from a YouTube title / channel / duration.

Pipeline
  1. normalise: a YouTube title is noisy ("Artist - Song (Official Video) [4K] ft. X"), so the title and channel are cleaned
     and several (artist, title) guesses are made (channel is the artist; or "Artist - Title" inside the title);
  2. LRCLIB (https://lrclib.net, free, no key): an exact ``/api/get`` signature lookup per guess (it also matches duration),
     then ``/api/search``; every candidate is SCORED on title similarity, artist similarity and duration closeness, and
     candidates that do not clear a threshold are discarded rather than shown (wrong lyrics are worse than none);
  3. the ``syncedlyrics`` library (Musixmatch, NetEase, ... chain) as the fallback when LRCLIB has nothing good;
  4. LRC text is parsed into ``[{t, text}]`` lines (several stamps per line, ``[offset:]`` tag, word-level ``<mm:ss.xx>`` stripped).

Everything network-related goes through ``Lyrics(fetch=..., library=...)`` so tests run offline.
"""
import difflib
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

try:                                    # fast and accurate fuzzy matching; difflib is the built-in fallback
    from rapidfuzz import fuzz as _fuzz
except Exception:                       # pragma: no cover - exercised when the package is missing
    _fuzz = None

LRCLIB = os.environ.get("LRCLIB_URL", "https://lrclib.net").rstrip("/")
UA = "Couchside/4.0 (https://github.com/couchside)"
MIN_SCORE = 0.62                        # below this a candidate is not trusted
DURATION_SLACK = 12                     # seconds of difference at which the duration score reaches zero


class LyricsError(Exception):
    pass


# ------------------------------------------------------------ normalising --
_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_NOISE_WORDS = re.compile(
    r"\b(official|music|lyric|lyrics|audio|video|visuali[sz]er|hd|hq|4k|8k|remaster(?:ed)?|remix|live|version|"
    r"explicit|clean|full|album|single|mv|m/v|topic|vevo|performance|karaoke|instrumental)\b", re.I)
_FEAT = re.compile(r"\s*[\(\[]?\b(?:feat\.?|ft\.?|featuring|with|prod\.?|x)\b\s+[^\-\(\)\[\]|]+[\)\]]?", re.I)
_DASH = re.compile(r"\s+[-–—]\s+")
_SPACE = re.compile(r"\s+")


def _strip_accents(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def clean_title(title):
    """The song name with the YouTube decoration removed."""
    t = title or ""
    t = _BRACKETS.sub(" ", t)
    t = _FEAT.sub(" ", t)
    t = re.sub(r"\s+[|/]\s+.*$", "", t)               # "Song | Movie name" -> "Song"
    t = _NOISE_WORDS.sub(" ", t)
    t = re.sub(r"[\"“”‘’`]", "", t)
    return _SPACE.sub(" ", t).strip(" -–—|:.,")


def clean_artist(name):
    n = re.sub(r"\s*-\s*Topic$", "", name or "", flags=re.I)
    n = re.sub(r"(?i)vevo$", "", n)
    n = re.sub(r"(?i)\b(official|music|records|channel)\b", " ", n)
    n = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", n) if " " not in n.strip() and not n.isupper() else n   # RickAstley -> Rick Astley
    n = re.split(r"\s*(?:,|&|\bfeat\.?|\bft\.?|\bx\b| and )\s*", n, maxsplit=1, flags=re.I)[0]   # main artist first
    return _SPACE.sub(" ", n).strip(" -–—|")


def norm(s):
    """For comparing: lower case, no accents, no punctuation, single spaces."""
    s = _strip_accents((s or "").lower())
    s = re.sub(r"&", " and ", s)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return _SPACE.sub(" ", s).strip()


def guesses(title, artist="", album=""):
    """Plausible (artist, track) pairs, best first. A YouTube title often reads 'Artist - Track'."""
    a_clean = clean_artist(artist)
    parts = [p for p in _DASH.split(_BRACKETS.sub(" ", title or "")) if p.strip()]
    out = []
    if len(parts) >= 2:
        left, right = clean_title(parts[0]), clean_title(parts[1])
        if left and right:
            if a_clean and similarity(left, a_clean) >= 0.6:
                out += [(a_clean, right), ("", right)]        # the uploader is the artist and repeats it in the title
            elif a_clean and similarity(right, a_clean) >= 0.6:
                out += [(a_clean, left), ("", left)]
            else:
                out += [(clean_artist(left), right), (clean_artist(right), left), ("", left)]
    t_clean = clean_title(title)
    if t_clean and len(parts) < 2:
        out.append((a_clean, t_clean))
        out.append(("", t_clean))
    seen, res = set(), []
    for a, t in out:
        key = (norm(a), norm(t))
        if t and key not in seen:
            seen.add(key)
            res.append((a, t))
    return res[:4]


# ---------------------------------------------------------------- scoring --
def similarity(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if _fuzz is not None:
        return max(_fuzz.ratio(a, b), _fuzz.token_set_ratio(a, b) * 0.95, _fuzz.token_sort_ratio(a, b)) / 100.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    sa, sb = set(a.split()), set(b.split())
    tokens = len(sa & sb) / len(sa | sb) if sa | sb else 0.0
    contains = 0.9 if (a in b or b in a) and min(len(a), len(b)) >= 4 else 0.0
    return max(ratio, tokens, contains)


def duration_score(want, got):
    if not want or not got:
        return None                      # unknown: neither helps nor hurts
    diff = abs(float(want) - float(got))
    if diff <= 2:
        return 1.0
    return max(0.0, 1.0 - (diff - 2) / DURATION_SLACK)


def score_candidate(cand, title, artist, duration, guess_list):
    """0..1. Title and artist are compared against every guess and the best reading wins."""
    best_title = best_artist = 0.0
    cand_title, cand_artist = cand.get("trackName") or cand.get("name") or "", cand.get("artistName") or ""
    # Candidates sometimes carry the artist inside the title or vice versa: compare the cleaned forms too.
    for a, t in guess_list or [(artist, title)]:
        ts = max(similarity(t, cand_title), similarity(t, clean_title(cand_title)))
        as_ = similarity(a, cand_artist) if a else None
        if as_ is None:
            as_ = 0.5 if ts > 0.9 else 0.0
        if ts + as_ * 0.6 > best_title + best_artist * 0.6:
            best_title, best_artist = ts, as_
    dur = duration_score(duration, cand.get("duration"))
    base = best_title * 0.62 + best_artist * 0.28
    score = base + (0.10 * dur if dur is not None else 0.10 * 0.6)
    if best_title < 0.55:
        score *= 0.5                      # a different song by the same artist
    if dur is not None and dur == 0.0:
        score *= 0.8                      # a very different length: probably a live / extended / other version
    if cand.get("syncedLyrics"):
        score += 0.02                     # on a tie prefer the one we can highlight
    return min(1.0, score)


# ------------------------------------------------------------------ LRC ----
_STAMP = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
_WORD_STAMP = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_OFFSET = re.compile(r"^\s*\[offset:\s*(-?\d+)\s*\]\s*$", re.I | re.M)
_META = re.compile(r"^\s*\[[a-z]{2,}:[^\]]*\]\s*$", re.I)


def _seconds(m, s, frac):
    if frac is None:
        f = 0.0
    else:
        f = int(frac) / (10 ** len(frac))
    return int(m) * 60 + int(s) + f


def parse_lrc(text):
    """LRC text -> [{t: seconds, text}] sorted by time. Lines without a stamp are ignored (see plain_lines)."""
    if not text:
        return []
    off = 0.0
    mo = _OFFSET.search(text)
    if mo:
        off = -int(mo.group(1)) / 1000.0        # a positive offset makes the lyrics appear sooner
    lines = []
    for raw in text.replace("\r", "").split("\n"):
        stamps = list(_STAMP.finditer(raw))
        if not stamps or _META.match(raw) and not stamps[0].start() == 0:
            continue
        body = _WORD_STAMP.sub("", raw[stamps[-1].end():]).strip()
        for st in stamps:
            lines.append({"t": round(max(0.0, _seconds(*st.groups()) + off), 2), "text": body})
    lines.sort(key=lambda x: x["t"])
    # trim leading/trailing empty markers but keep inner blank lines (instrumental gaps)
    while lines and not lines[-1]["text"] and len(lines) > 1 and not lines[-2]["text"]:
        lines.pop()
    return lines


def plain_lines(text):
    out = []
    for raw in (text or "").replace("\r", "").split("\n"):
        raw = _WORD_STAMP.sub("", _STAMP.sub("", raw)).rstrip()
        if not _META.match(raw):
            out.append(raw)
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    return out


def looks_synced(text):
    return len(_STAMP.findall(text or "")) >= 4


# --------------------------------------------------------------- network ---
def http_json(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(4 * 1024 * 1024).decode("utf-8", "replace"))


def _library_search(term):
    """The syncedlyrics fallback (imported lazily: it is optional)."""
    import syncedlyrics
    return syncedlyrics.search(term, enhanced=False)


class TTLCache:
    def __init__(self, ttl=6 * 3600, max_items=800):
        self.ttl, self.max, self.items, self.lock = ttl, max_items, OrderedDict(), threading.Lock()

    def get(self, key):
        with self.lock:
            hit = self.items.get(key)
            if not hit:
                return None
            if hit[0] < time.time():
                self.items.pop(key, None)
                return None
            self.items.move_to_end(key)
            return hit[1]

    def put(self, key, value, ttl=None):
        with self.lock:
            self.items[key] = (time.time() + (ttl or self.ttl), value)
            self.items.move_to_end(key)
            while len(self.items) > self.max:
                self.items.popitem(last=False)


class Lyrics:
    def __init__(self, fetch=None, library=None, cache=None, base=None):
        self.fetch = fetch or http_json
        self.library = library if library is not None else _library_search
        self.cache = cache if cache is not None else TTLCache()
        self.base = (base or LRCLIB).rstrip("/")

    # -- providers
    def _q(self, path, **params):
        qs = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        return f"{self.base}{path}?{qs}"

    def _lrclib_candidates(self, guess_list, album, duration):
        found, seen = [], set()

        def add(items):
            for c in items or []:
                if isinstance(c, dict) and c.get("id") not in seen:
                    seen.add(c.get("id"))
                    found.append(c)

        for artist, track in guess_list[:3]:
            if artist and track:                                         # exact signature (also matches duration)
                try:
                    exact = self.fetch(self._q("/api/get", track_name=track, artist_name=artist, album_name=album,
                                               duration=int(duration) if duration else None))
                    if isinstance(exact, dict) and exact.get("id"):
                        add([exact])
                except Exception:
                    pass
        for artist, track in guess_list[:3]:
            try:
                add(self.fetch(self._q("/api/search", track_name=track, artist_name=artist)))
            except Exception:
                pass
            if len(found) >= 12:
                break
        if not found and guess_list:
            a, t = guess_list[0]
            try:
                add(self.fetch(self._q("/api/search", q=f"{a} {t}".strip())))
            except Exception:
                pass
        return found

    def _from_library(self, guess_list):
        for artist, track in guess_list[:2]:
            term = f"{artist} {track}".strip()
            try:
                text = self.library(term)
            except Exception:
                text = None
            if text and len(text.strip()) > 20:
                return text, term
        return None, None

    # -- public
    def find(self, title, artist="", album="", duration=None):
        title, artist, album = (title or "").strip()[:200], (artist or "").strip()[:200], (album or "").strip()[:200]
        try:
            duration = float(duration) if duration not in (None, "") else None
        except (TypeError, ValueError):
            duration = None
        if not title:
            raise LyricsError("A song title is needed.")
        key = (norm(title), norm(artist), int(duration // 5) if duration else 0)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        guess_list = guesses(title, artist, album)
        result = self._search(guess_list, title, artist, album, duration)
        self.cache.put(key, result, ttl=(6 * 3600 if result["found"] else 600))   # misses retry sooner
        return result

    def _search(self, guess_list, title, artist, album, duration):
        best, best_score = None, 0.0
        for cand in self._lrclib_candidates(guess_list, album, duration):
            sc = score_candidate(cand, title, artist, duration, guess_list)
            if sc > best_score:
                best, best_score = cand, sc
        if best is not None and best_score >= MIN_SCORE:
            synced_text = best.get("syncedLyrics") or ""
            plain_text = best.get("plainLyrics") or ""
            lines = parse_lrc(synced_text) if synced_text else []
            if lines or plain_text or best.get("instrumental"):
                return {"found": True, "synced": bool(lines), "lines": lines,
                        "plain": plain_lines(plain_text or "\n".join(l["text"] for l in lines)),
                        "instrumental": bool(best.get("instrumental")), "source": "lrclib", "score": round(best_score, 3),
                        "title": best.get("trackName"), "artist": best.get("artistName"), "duration": best.get("duration")}
        text, term = self._from_library(guess_list)
        if text:
            lines = parse_lrc(text) if looks_synced(text) else []
            return {"found": True, "synced": bool(lines), "lines": lines, "plain": plain_lines(text),
                    "instrumental": False, "source": "syncedlyrics", "score": None, "title": guess_list[0][1] if guess_list else title,
                    "artist": guess_list[0][0] if guess_list else artist, "duration": None}
        return {"found": False, "synced": False, "lines": [], "plain": [], "instrumental": False, "source": None, "score": None,
                "title": title, "artist": artist, "duration": None}


DEFAULT = Lyrics()


def find(title, artist="", album="", duration=None):
    return DEFAULT.find(title, artist, album, duration)
