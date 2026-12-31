"""Torrent search across several public index sites (JSON APIs, RSS feeds and HTML scraping), standard library only.

A *provider* knows one site: how to turn a query into a request and the response into normalised results. Every
provider has one or more *mirrors* (sites go down and change domains all the time); the first mirror that answers
is remembered for a while, and the others are tried when it stops working. All providers are queried in parallel,
a slow or blocked one never holds up the rest, and the answer says which sources worked so the UI can show it.

Normalised result::

    {id, source, name, hash, magnet, torrent_url, detail, size, size_text, seeders, leechers, date, category}

``hash`` is the BitTorrent info-hash (hex) when the site tells us; ``magnet`` is built from it. Sites that only
reveal a magnet on a detail page (1337x) return ``detail`` instead and are resolved on demand with ``resolve()``.

Nothing here downloads content: this module only reads public search pages. What people choose to fetch with the
results is their own responsibility; the README says so, too.
"""
import html as html_mod
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FutureTimeout

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# trackers added to every magnet we build: UDP/HTTP for normal BitTorrent clients, wss:// so that WebRTC clients can find peers
TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://open.stealth.si:80/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://opentracker.i2p.rocks:6969/announce",
    "https://tracker.tamersunion.org:443/announce",
    "wss://tracker.openwebtorrent.com",
    "wss://tracker.webtorrent.dev",
    "wss://tracker.btorrent.xyz",
]

HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
VIDEO_EXT = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".ts", ".wmv", ".flv", ".mpg", ".mpeg", ".ogv")


class SearchError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def http_get(url, timeout=10, headers=None, max_bytes=3_000_000):
    """Fetch a URL as text. Raises SearchError('blocked') on Cloudflare-style walls, SearchError('http_NNN') etc."""
    hdrs = {"User-Agent": UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(max_bytes).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429, 503):
            raise SearchError("blocked", f"{exc.code} (site is blocking automated requests)")
        raise SearchError(f"http_{exc.code}", f"HTTP {exc.code}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise SearchError("unreachable", str(getattr(exc, "reason", exc))[:120])
    low = body[:4000].lower()
    if "just a moment" in low and "cloudflare" in low or "attention required" in low and "cloudflare" in low:
        raise SearchError("blocked", "Cloudflare challenge")
    return body


_get = http_get


def set_http(fn):
    """Tests replace the network hop."""
    global _get
    _get = fn or http_get


# --------------------------------------------------------------------------- #
#  helpers
# --------------------------------------------------------------------------- #
_UNITS = {"b": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": 1024 ** 2, "gb": 1e9, "gib": 1024 ** 3,
          "tb": 1e12, "tib": 1024 ** 4}


def parse_size(text):
    """'1.4 GB' / '700MiB' / '123456' -> bytes (0 when unknown)."""
    t = str(text or "").strip().replace(",", "")
    m = re.match(r"^([\d.]+)\s*([a-zA-Z]*)$", t)
    if not m:
        return 0
    try:
        n = float(m.group(1))
    except ValueError:
        return 0
    unit = m.group(2).lower() or "b"
    return int(n * _UNITS.get(unit, 1))


def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _int(v):
    try:
        return int(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0


def build_magnet(info_hash, name=""):
    q = f"magnet:?xt=urn:btih:{info_hash}"
    if name:
        q += "&dn=" + urllib.parse.quote(name, safe="")
    for tr in TRACKERS:
        q += "&tr=" + urllib.parse.quote(tr, safe="")
    return q


def hash_from_magnet(magnet):
    m = re.search(r"xt=urn:btih:([A-Za-z0-9]{32,40})", magnet or "", re.I)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 40 and HEX40.match(h):
        return h.lower()
    if len(h) == 32:                       # base32 -> hex
        import base64
        try:
            return base64.b32decode(h.upper()).hex()
        except Exception:
            return None
    return None


def result(source, name, info_hash=None, magnet=None, torrent_url=None, detail=None, size=0, seeders=0,
           leechers=0, date=None, category=None, ref=None):
    info_hash = info_hash.lower() if info_hash and HEX40.match(info_hash) else None
    if info_hash and not magnet:
        magnet = build_magnet(info_hash, name)
    if magnet and not info_hash:
        info_hash = hash_from_magnet(magnet)
    uid = info_hash or ref or (detail or torrent_url or name)
    return {
        "id": f"{source}:{uid}", "source": source, "name": name, "hash": info_hash, "magnet": magnet,
        "torrent_url": torrent_url, "detail": detail, "size": int(size or 0), "size_text": fmt_size(size) if size else "",
        "seeders": int(seeders or 0), "leechers": int(leechers or 0), "date": date, "category": category,
        "web_ready": source == "archive",     # archive.org torrents carry HTTP web seeds, the one thing a browser can always reach
    }


# --------------------------------------------------------------------------- #
#  providers
# --------------------------------------------------------------------------- #
class Provider:
    name = "?"
    label = "?"
    mirrors = []
    note = ""

    def request_url(self, base, query, video_only):
        raise NotImplementedError

    def parse(self, body, base):
        raise NotImplementedError

    def fetch(self, base, query, video_only, timeout):
        """-> results from one mirror. Catalogue sources that need several requests override this."""
        return self.parse(_get(self.request_url(base, query, video_only), timeout=timeout), base)

    def resolve(self, ref, base):
        """Detail page -> magnet (only for providers whose results carry ``detail``)."""
        raise SearchError("unsupported", "This source has no detail page to read.")


class PirateBay(Provider):
    """The Pirate Bay's public JSON API (apibay)."""
    name, label = "tpb", "The Pirate Bay"
    mirrors = ["https://apibay.org", "https://tpb.run", "https://pbproxy.pages.dev", "https://piratebay-proxy.pages.dev", "https://tpb.bounc.me", "https://proxy.pastr.link", "https://thepiratebay.gitly.pro", "https://tpbparty.bounc.me", "https://tpb.prxy.click"]

    def request_url(self, base, query, video_only):
        return f"{base}/q.php?q={urllib.parse.quote(query)}&cat={'200' if video_only else '0'}"

    def parse(self, body, base):
        try:
            rows = json.loads(body)
        except ValueError:
            raise SearchError("bad_response", "not JSON")
        out = []
        for r in rows if isinstance(rows, list) else []:
            h = str(r.get("info_hash") or "")
            if not HEX40.match(h) or h.strip("0") == "":      # the "no results" placeholder has an all-zero hash
                continue
            out.append(result(self.name, r.get("name") or "?", info_hash=h, size=_int(r.get("size")),
                              seeders=_int(r.get("seeders")), leechers=_int(r.get("leechers")),
                              date=_int(r.get("added")) or None, category=str(r.get("category") or "")))
        return out


class YTS(Provider):
    """YTS movie torrents (JSON API); each movie has several qualities, each quality is a result."""
    name, label = "yts", "YTS"
    mirrors = ["https://yts.mx", "https://yts.lt", "https://yts.am"]

    def request_url(self, base, query, video_only):
        return f"{base}/api/v2/list_movies.json?query_term={urllib.parse.quote(query)}&sort_by=seeds"

    def parse(self, body, base):
        try:
            data = json.loads(body)
        except ValueError:
            raise SearchError("bad_response", "not JSON")
        out = []
        for m in ((data.get("data") or {}).get("movies") or []):
            for t in m.get("torrents") or []:
                title = f"{m.get('title_long') or m.get('title')} [{t.get('quality')}] [{t.get('type', 'web')}]"
                out.append(result(self.name, title, info_hash=t.get("hash"), size=_int(t.get("size_bytes")),
                                  seeders=_int(t.get("seeds")), leechers=_int(t.get("peers")),
                                  date=_int(t.get("date_uploaded_unix")) or None, category="Movies"))
        return out


class Nyaa(Provider):
    """Nyaa (anime / Asian media) through its RSS feed."""
    name, label = "nyaa", "Nyaa"
    mirrors = ["https://nyaa.si"]

    def request_url(self, base, query, video_only):
        return f"{base}/?page=rss&q={urllib.parse.quote(query)}&c=0_0&f=0&s=seeders&o=desc"

    def parse(self, body, base):
        ns = {"n": "https://nyaa.si/xmlns/nyaa"}
        try:
            root = ET.fromstring(body.encode("utf-8"))
        except ET.ParseError:
            raise SearchError("bad_response", "not RSS")
        out = []
        for it in root.iter("item"):
            def t(tag):
                el = it.find(tag, ns)
                return (el.text or "").strip() if el is not None and el.text else ""
            title = (it.findtext("title") or "").strip()
            if not title:
                continue
            out.append(result(self.name, title, info_hash=t("n:infoHash"), torrent_url=(it.findtext("link") or "").strip() or None,
                              size=parse_size(t("n:size")), seeders=_int(t("n:seeders")), leechers=_int(t("n:leechers")),
                              date=None, category=t("n:category")))
        return out


class Archive(Provider):
    """Internet Archive: public-domain and freely licensed films, music and books, with official torrents."""
    name, label = "archive", "Internet Archive"
    mirrors = ["https://archive.org"]

    def request_url(self, base, query, video_only):
        q = f"({query}) AND mediatype:(movies)" if video_only else f"({query})"
        return (f"{base}/advancedsearch.php?q={urllib.parse.quote(q)}&fl[]=identifier&fl[]=title&fl[]=item_size"
                f"&fl[]=downloads&fl[]=publicdate&rows=20&sort[]=downloads+desc&output=json")

    def parse(self, body, base):
        try:
            docs = (json.loads(body).get("response") or {}).get("docs") or []
        except ValueError:
            raise SearchError("bad_response", "not JSON")
        out = []
        for d in docs:
            ident = d.get("identifier")
            if not ident or not re.match(r"^[\w.\-]+$", ident):
                continue
            title = d.get("title")
            if isinstance(title, list):
                title = title[0] if title else ident
            out.append(result(self.name, title or ident, torrent_url=f"{base}/download/{ident}/{ident}_archive.torrent",
                              size=_int(d.get("item_size")), seeders=0, leechers=0, category="Archive", ref=ident))
        return out


class Leet(Provider):
    """1337x: HTML search page; the magnet link lives on each torrent's own page (resolved on demand)."""
    name, label = "1337x", "1337x"
    mirrors = ["https://1337x.to", "https://1337xx.to", "https://1337x.st", "https://x1337x.ws", "https://x1337x.eu", "https://1337x.tw", "https://1337xxx.to", "https://1337xto.to", "https://1337x.pro"]
    ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
    LINK = re.compile(r'<a href="(/torrent/\d+/[^"/]+/)"[^>]*>(.*?)</a>', re.S | re.I)

    def request_url(self, base, query, video_only):
        return f"{base}/search/{urllib.parse.quote(query)}/1/"

    def parse(self, body, base):
        out = []
        for row in self.ROW.findall(body):
            if "/torrent/" not in row:
                continue
            link = self.LINK.search(row)
            if not link:
                continue
            seeds = re.search(r'class="coll-2 seeds"[^>]*>\s*([\d,]+)', row)
            leech = re.search(r'class="coll-3 leeches"[^>]*>\s*([\d,]+)', row)
            size = re.search(r'class="coll-4 size[^"]*"[^>]*>\s*([^<]+)', row)
            date = re.search(r'class="coll-date"[^>]*>\s*([^<]+)', row)
            name = html_mod.unescape(re.sub(r"<[^>]+>", "", link.group(2))).strip()
            if not name:
                continue
            out.append(result(self.name, name, detail=link.group(1), size=parse_size(size.group(1)) if size else 0,
                              seeders=_int(seeds.group(1)) if seeds else 0, leechers=_int(leech.group(1)) if leech else 0,
                              date=date.group(1).strip() if date else None, ref=link.group(1)))
        return out

    def resolve(self, ref, base):
        if not re.match(r"^/torrent/\d+/[^/\s]+/$", ref or ""):
            raise SearchError("bad_ref", "Not a 1337x torrent page.")
        page = _get(base + ref)
        m = re.search(r'href="(magnet:\?xt=urn:btih:[^"]+)"', page, re.I)
        if not m:
            raise SearchError("no_magnet", "The page had no magnet link.")
        return html_mod.unescape(m.group(1))


# --------------------------------------------------------------------------- #
#  catalogue sources: no search API, so the official list is read, cached and matched here
# --------------------------------------------------------------------------- #
_catalogue = {}                 # url -> (fetched_at, body)
CATALOGUE_TTL = 6 * 3600


def cached_get(url, timeout, **kw):
    """Like the plain fetch, but kept for some hours; a stale copy is served when the site stops answering."""
    hit = _catalogue.get(url)
    if hit and time.time() - hit[0] < CATALOGUE_TTL:
        return hit[1]
    try:
        body = _get(url, timeout=timeout, **kw)
    except SearchError:
        if hit:
            return hit[1]
        raise
    _catalogue[url] = (time.time(), body)
    return body


def matches(query, title):
    low = title.lower()
    return all(word in low for word in query.lower().split())


class ArchLinux(Provider):
    """Official Arch Linux installation images (release list with info-hashes)."""
    name, label = "arch", "Arch Linux"
    mirrors = ["https://archlinux.org"]

    def fetch(self, base, query, video_only, timeout):
        if video_only:
            return []
        try:
            rows = json.loads(cached_get(f"{base}/releng/releases/json/", timeout))["releases"]
        except (ValueError, KeyError, TypeError):
            _catalogue.clear()
            raise SearchError("bad_response", "not the release list")
        out = []
        for r in rows:
            t = r.get("torrent") or {}
            title = f"Arch Linux {r.get('version')} (official ISO)"
            if r.get("available") and t.get("info_hash") and matches(query, title):
                out.append(result(self.name, title, info_hash=t["info_hash"], size=_int(t.get("file_length")),
                                  torrent_url=urllib.parse.urljoin(base, r.get("torrent_url") or "") if r.get("torrent_url") else None,
                                  category="Linux"))
        return out[:5]


class Ubuntu(Provider):
    """Official Ubuntu images: the newest releases' .torrent files."""
    name, label = "ubuntu", "Ubuntu"
    mirrors = ["https://releases.ubuntu.com"]

    def fetch(self, base, query, video_only, timeout):
        if video_only or "ubuntu".find(query.lower().split()[0]) != 0:
            return []
        index = cached_get(f"{base}/", timeout)
        versions = sorted(set(re.findall(r'href="(\d\d\.\d\d(?:\.\d+)*)/"', index)),
                          key=lambda v: [int(x) for x in v.split(".")], reverse=True)
        if not versions:
            raise SearchError("bad_response", "no releases listed")
        out, seen = [], set()
        for v in versions[:3]:
            page = cached_get(f"{base}/{v}/", timeout)
            for name in re.findall(r'href="([\w.\-]+\.iso)\.torrent"', page):
                if name in seen or not matches(query, name):
                    continue
                seen.add(name)
                out.append(result(self.name, name, torrent_url=f"{base}/{v}/{name}.torrent", category="Linux"))
        return out


class AcademicTorrents(Provider):
    """Datasets, papers and course videos shared by researchers (the site's public XML catalogue)."""
    name, label = "academic", "Academic Torrents"
    mirrors = ["https://academictorrents.com"]

    def fetch(self, base, query, video_only, timeout):
        if video_only:
            return []
        url = f"{base}/database.xml"
        body = cached_get(url, timeout, max_bytes=12_000_000)
        try:
            root = ET.fromstring(body.encode("utf-8"))
        except ET.ParseError:
            _catalogue.pop(url, None)
            raise SearchError("bad_response", "not XML")
        out = []
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            h = (it.findtext("infohash") or "").strip()
            if HEX40.match(h) and matches(query, title):
                out.append(result(self.name, title, info_hash=h, size=_int(it.findtext("size")),
                                  torrent_url=f"{base}/download/{h}.torrent", category=it.findtext("category") or ""))
                if len(out) >= 40:
                    break
        return out


class PublicDomain(Provider):
    """publicdomaintorrents: old films presented as public domain."""
    name, label = "pdt", "Public Domain Torrents"
    mirrors = ["https://www.publicdomaintorrents.info", "https://www.publicdomaintorrents.com"]
    MOVIE = re.compile(r"""href=["']?[^"'>\s]*nshowmovie\.html\?movieid=(\d+)["']?[^>]*>(.*?)</a>""", re.S | re.I)
    FILE = re.compile(r"""https?://www\.publicdomaintorrents\.(?:com|info)/bt/btdownload\.php\?type=torrent&(?:amp;)?file=[^"'<>\s]+\.torrent""", re.I)

    def fetch(self, base, query, video_only, timeout):
        listing = cached_get(f"{base}/nshowcat.html?category=ALL", timeout)
        movies = {}
        for mid, text in self.MOVIE.findall(listing):
            title = html_mod.unescape(re.sub(r"<[^>]+>", "", text)).strip()
            if title and matches(query, title):
                movies.setdefault(mid, title)
        if not movies and not self.MOVIE.search(listing):
            raise SearchError("bad_response", "no films listed")

        def files(item):
            mid, title = item
            try:
                page = cached_get(f"{base}/nshowmovie.html?movieid={mid}", timeout)
            except SearchError:
                return []
            found = []
            for url in dict.fromkeys(html_mod.unescape(u) for u in self.FILE.findall(page)):
                name = urllib.parse.unquote(url.split("file=", 1)[1])[:-len(".torrent")]
                found.append(result(self.name, f"{title} ({name})", torrent_url=url, category="Movies"))
            return found

        with ThreadPoolExecutor(max_workers=4) as pool:
            return [r for group in pool.map(files, list(movies.items())[:6]) for r in group]


PROVIDERS = [PirateBay(), YTS(), Nyaa(), Leet(), Archive(), PublicDomain(), ArchLinux(), Ubuntu(), AcademicTorrents()]
BY_NAME = {p.name: p for p in PROVIDERS}


# --------------------------------------------------------------------------- #
#  mirror handling + parallel search
# --------------------------------------------------------------------------- #
_good = {}              # provider name -> (base, expires)
_bad = {}               # (provider name, base) -> retry-after time
_lock = threading.Lock()


def _ordered_mirrors(p, extra=()):
    now = time.time()
    with _lock:
        pref = _good.get(p.name)
        bad = {b for (n, b), until in _bad.items() if n == p.name and until > now}
    bases = list(extra) + list(p.mirrors)
    first = [pref[0]] if pref and pref[1] > now and pref[0] in bases else []
    rest = [b for b in bases if b not in first and b not in bad]
    return first + rest + [b for b in bases if b in bad and b not in first]


def _mark(p, base, ok):
    with _lock:
        if ok:
            _good[p.name] = (base, time.time() + 900)
            _bad.pop((p.name, base), None)
        else:
            _bad[(p.name, base)] = time.time() + 120
            if _good.get(p.name, (None,))[0] == base:
                _good.pop(p.name, None)


def search_one(p, query, video_only=True, timeout=9):
    """-> (results, status). Tries the mirrors in order; never raises."""
    started = time.time()
    last = None
    for base in _ordered_mirrors(p, extra=_extra_mirrors(p)):
        try:
            items = p.fetch(base, query, video_only, timeout)
            _mark(p, base, True)
            for it in items:
                it["mirror"] = base
            return items, {"source": p.name, "label": p.label, "ok": True, "count": len(items), "mirror": base,
                           "ms": int((time.time() - started) * 1000)}
        except SearchError as exc:
            last = exc
        except Exception as exc:                      # a parser bug must not take the whole search down
            last = SearchError("parse_error", f"{type(exc).__name__}: {exc}")
        _mark(p, base, False)
        if time.time() - started > timeout * 1.6:
            break
    return [], {"source": p.name, "label": p.label, "ok": False, "count": 0, "error": getattr(last, "message", "failed"),
                "code": getattr(last, "code", "failed"), "ms": int((time.time() - started) * 1000)}


_EXTRA = {}


def set_extra_mirrors(mapping):
    """{'1337x': ['https://my-mirror.example']} - extra bases tried first (also from the TORRENT_MIRRORS env var)."""
    _EXTRA.clear()
    _EXTRA.update(mapping or {})


def _extra_mirrors(p):
    return [m.rstrip("/") for m in _EXTRA.get(p.name, []) if m.startswith(("http://", "https://"))]


def search(query, sources=None, video_only=True, timeout=9):
    query = re.sub(r"\s+", " ", (query or "").strip())[:120]
    if len(query) < 2:
        raise SearchError("short_query", "Type at least two characters.")
    chosen = [BY_NAME[s] for s in (sources or []) if s in BY_NAME] or PROVIDERS
    merged, status = {}, []
    pool = ThreadPoolExecutor(max_workers=len(chosen))
    futs = {pool.submit(search_one, p, query, video_only, timeout): p for p in chosen}
    try:
        for fut in as_completed(futs, timeout=timeout * 2):
            items, st = fut.result()
            status.append(st)
            for it in items:
                key = it["hash"] or it["id"]
                have = merged.get(key)
                if not have or it["seeders"] > have["seeders"]:
                    merged[key] = it
    except FutureTimeout:
        answered = {s["source"] for s in status}
        status.extend({"source": p.name, "label": p.label, "ok": False, "count": 0, "error": "took too long",
                       "code": "timeout", "ms": int(timeout * 2000)} for p in chosen if p.name not in answered)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    results = sorted(merged.values(), key=lambda r: (r["seeders"], r["size"]), reverse=True)
    order = {p.name: i for i, p in enumerate(PROVIDERS)}
    status.sort(key=lambda s: order.get(s["source"], 99))
    return {"query": query, "results": results, "sources": status}


def resolve(source, ref):
    """Detail page -> {'magnet': ...} for providers that need it."""
    p = BY_NAME.get(source)
    if not p:
        raise SearchError("bad_source", "Unknown source.")
    last = None
    for base in _ordered_mirrors(p, extra=_extra_mirrors(p)):
        try:
            magnet = p.resolve(ref, base)
            _mark(p, base, True)
            return {"magnet": magnet, "hash": hash_from_magnet(magnet)}
        except SearchError as exc:
            last = exc
            if exc.code in ("bad_ref", "unsupported"):
                raise
            _mark(p, base, False)
    raise last or SearchError("failed", "Could not read the torrent page.")


def source_list():
    return [{"source": p.name, "label": p.label, "mirrors": p.mirrors} for p in PROVIDERS]
