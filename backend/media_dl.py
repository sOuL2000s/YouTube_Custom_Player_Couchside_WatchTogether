"""Save songs and videos to the person's own device ("Download").

    POST /api/dl/start   {id, kind: audio|video, fmt: mp3|m4a|mp4, quality, title}      one item  -> {job}
    POST /api/dl/start   {items: [{id, title}], kind, fmt, quality, title}              a playlist / the queue -> one .zip
    GET  /api/dl/status?job=         {state: queued|working|processing|done|error, pct, speed, eta, filename, size, done, total, skipped}
    POST /api/dl/cancel  {job}
    GET  /api/dl/file?job=           the finished file as an attachment (Range / resumable)

The server fetches the media with yt-dlp (and converts with ffmpeg when it is available: mp3, m4a, merged mp4 up to
1080p+), keeps it for a short while, and the browser then saves it like any other download. Without ffmpeg the
originals are served as they are (m4a audio, progressive mp4 up to 720p), so it always works.

``DOWNLOAD_KEY`` (optional) protects these endpoints (``?key=`` or ``X-Torrent-Key``); it falls back to ``TORRENT_KEY``.
``DL_MAX_MINUTES`` (default 240) is the longest single item, ``DL_MAX_ITEMS`` (default 0 = unlimited) caps the size of a playlist zip.
"""
import hmac
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import uuid
import zipfile

import ytdl_env

try:
    import yt_dlp
except Exception:  # pragma: no cover
    yt_dlp = None

KEY = (os.environ.get("DOWNLOAD_KEY") or os.environ.get("TORRENT_KEY") or "").strip()
MAX_MIN = int(os.environ.get("DL_MAX_MINUTES", "240") or 240)
MAX_ITEMS = int(os.environ.get("DL_MAX_ITEMS", "0") or 0)           # 0 = no limit
KEEP_SECONDS = 45 * 60
ROOT = os.path.join(tempfile.gettempdir(), "couchside-dl")

ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
FORMATS = {"mp3": "audio", "m4a": "audio", "mp4": "video"}
MIME = {"mp3": "audio/mpeg", "m4a": "audio/mp4", "mp4": "video/mp4", "webm": "video/webm", "opus": "audio/ogg", "zip": "application/zip"}

_cfg = {"Err": RuntimeError, "cookie": None, "proxy": None, "ffmpeg": lambda: None}
_jobs = {}
_cache = {}
_lock = threading.Lock()
_slots = threading.Semaphore(int(os.environ.get("DL_PARALLEL", "3") or 3))


def configure(*, api_error, cookie_file=None, proxy=None, find_ffmpeg=None):
    _cfg.update(Err=api_error, cookie=cookie_file, proxy=proxy, ffmpeg=find_ffmpeg or (lambda: None))
    os.makedirs(ROOT, exist_ok=True)
    for name in os.listdir(ROOT):                                       # leftovers of an earlier run
        shutil.rmtree(os.path.join(ROOT, name), ignore_errors=True)
    threading.Thread(target=_janitor, daemon=True, name="dl-janitor").start()


def available():
    return yt_dlp is not None


def status():
    return {"available": yt_dlp is not None, "ffmpeg": bool(_cfg["ffmpeg"]()), "needs_key": bool(KEY), **ytdl_env.describe(),
            "cookies": bool(_cfg["cookie"]), "proxy": bool(_cfg["proxy"]),
            "max_items": MAX_ITEMS, "max_minutes": MAX_MIN}


def _err(status, code, msg, hint=None):
    return _cfg["Err"](status, code, msg, hint=hint)


def check_key(params, headers=None):
    if not KEY:
        return
    given = (params.get("key") or (headers.get("X-Torrent-Key") if headers else "") or "").strip()
    if not hmac.compare_digest(given.encode(), KEY.encode()):
        raise _err(401, "key_required", "This server needs an access key for downloads.")


# --------------------------------------------------------------- helpers --
def safe_name(text, fallback="download", limit=110):
    t = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip(" .")
    return (t[:limit].strip(" .") or fallback)


def _plan(kind, fmt, quality, ffmpeg):
    """-> (yt-dlp options, final extension)."""
    q = quality if quality in ("360", "480", "720", "1080", "1440", "2160") else None
    if kind == "audio":
        if fmt == "mp3" and ffmpeg:
            return {"format": "bestaudio/best", "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}, {"key": "FFmpegMetadata", "add_metadata": True}]}, "mp3"
        if fmt == "m4a" and ffmpeg:
            return {"format": "bestaudio[ext=m4a]/bestaudio/best", "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}, {"key": "FFmpegMetadata", "add_metadata": True}]}, "m4a"
        return {"format": "bestaudio[ext=m4a]/bestaudio/best"}, None       # no ffmpeg: keep the original container (usually m4a)
    h = f"[height<={q}]" if q else ""
    if ffmpeg:
        return {"format": f"bv*{h}[ext=mp4]+ba[ext=m4a]/bv*{h}+ba/b{h}/b", "merge_output_format": "mp4", "postprocessors": [{"key": "FFmpegMetadata", "add_metadata": True}]}, "mp4"
    return {"format": f"b{h}[ext=mp4]/b{h}/b[ext=mp4]/b"}, None


def _opts(job, extra):
    o = {
        "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
        "socket_timeout": 25, "retries": 5, "fragment_retries": 8, "extractor_retries": 2,
        "concurrent_fragment_downloads": 4, "restrictfilenames": True, "windowsfilenames": True,
        "overwrites": True, "continuedl": True, "paths": {"home": job["dir"]},
        "outtmpl": "%(id)s.%(ext)s", "ignoreerrors": False,
        "match_filter": yt_dlp.utils.match_filter_func(f"!is_live & duration < {MAX_MIN * 60}"),
    }
    ff = _cfg["ffmpeg"]()
    if ff:
        o["ffmpeg_location"] = ff
    if _cfg["cookie"]:
        o["cookiefile"] = _cfg["cookie"]
    if _cfg["proxy"]:
        o["proxy"] = _cfg["proxy"]
    o.update(ytdl_env.base_options())
    o.update(extra)
    return o


class _Cancelled(Exception):
    pass


def _hook(job, base=0.0, span=1.0):
    def hook(d):
        if job["cancel"]:
            raise _Cancelled()
        st = d.get("status")
        if st == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            frac = (d.get("downloaded_bytes") or 0) / tot if tot else 0
            job["pct"] = round(min(0.97, base + span * frac * 0.9), 4)
            job["speed"] = d.get("speed") or 0
            job["eta"] = d.get("eta")
            job["state"] = "working"
        elif st == "finished":
            job["pct"] = round(min(0.97, base + span * 0.92), 4)
            job["state"] = "processing"
    return hook


def _fetch_one(job, vid, title, kind, fmt, quality, base=0.0, span=1.0):
    """Download one item into the job folder; returns (path, extension)."""
    plan, ext = _plan(kind, fmt, quality, _cfg["ffmpeg"]())
    sub = os.path.join(job["dir"], vid)
    os.makedirs(sub, exist_ok=True)
    job["dir_now"] = sub
    last = None
    info = None
    for clients in ytdl_env.client_sets(with_cookies=bool(_cfg["cookie"])):
        if job["cancel"]:
            raise _Cancelled()
        extra = {**plan, "progress_hooks": [_hook(job, base, span)],
                 "postprocessor_hooks": [lambda d: job.update(state="processing") if d.get("status") == "started" else None]}
        if clients:
            extra["extractor_args"] = ytdl_env.base_options(clients).get("extractor_args", {})
        opts = _opts({**job, "dir": sub}, extra)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.youtube.com/watch?v={vid}", download=True)
            if info is not None:
                break
        except _Cancelled:
            raise
        except Exception as exc:
            last = exc
            if not ytdl_env.looks_blocked(exc):
                raise                                   # private / removed / too long: another client will not help
            print(f"[dl] {vid}: client {clients or 'default'} failed: {str(exc).splitlines()[-1][:140]}")
            for f in os.listdir(sub):                   # drop half-written parts before the next attempt
                if f.endswith((".part", ".ytdl", ".temp")):
                    try: os.remove(os.path.join(sub, f))
                    except OSError: pass
    if info is None:
        if last is not None:
            raise last
        raise RuntimeError("This item is not available (live, too long or blocked).")
    name = None
    for f in sorted(os.listdir(sub)):
        if f.startswith(vid + ".") and not f.endswith((".part", ".ytdl", ".temp")):
            name = f
    if not name:
        raise RuntimeError("Nothing was downloaded.")
    return os.path.join(sub, name), name.rsplit(".", 1)[-1].lower(), (info.get("title") or title or vid)


def _human_error(exc):
    t = str(exc)
    t = re.sub(r"\x1b\[[0-9;]*m", "", t)
    low = t.lower()
    if ytdl_env.looks_blocked(exc) and "format is not available" not in low or "sign in to confirm" in low:
        return ("YouTube is blocking this server's address (common on free cloud hosts like Render). "
                "Fix: set YT_COOKIES (a cookies.txt from a throwaway account) or YT_PROXY on the server, "
                "or run Couchside on your own computer. See the README, section \"Downloads on cloud hosts\".")
    if "private" in low or "unavailable" in low or "removed" in low:
        return "This video is unavailable, private or removed."
    if "age" in low and "restrict" in low:
        return "This video is age-restricted and cannot be fetched without cookies."
    if "does not pass filter" in low or "live" in low:
        return f"Live streams and items longer than {MAX_MIN} minutes cannot be downloaded."
    if "ffmpeg" in low:
        return "The conversion needs ffmpeg, which is not available on this server."
    return (t.splitlines()[-1] if t else "The download failed.")[:240].replace("ERROR: ", "")


# ------------------------------------------------------------------ jobs --
def _run(job):
    with _slots:
        if job["cancel"]:
            job.update(state="error", error="Cancelled.")
            return
        job["state"] = "working"
        try:
            items = job["items"]
            if len(items) == 1 and not job["zip"]:
                path, ext, title = _fetch_one(job, items[0]["id"], items[0].get("title"), job["kind"], job["fmt"], job["quality"])
                nm = safe_name(job["title"] or title) + "." + ext
                job.update(path=path, filename=nm, ext=ext)
            else:
                total = len(items)
                zpath = os.path.join(job["dir"], "bundle.zip")
                added = 0
                with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
                    for i, it in enumerate(items):
                        if job["cancel"]:
                            raise _Cancelled()
                        job["done"] = i
                        try:
                            p, ext, title = _fetch_one(job, it["id"], it.get("title"), job["kind"], job["fmt"], job["quality"], base=i / total, span=1 / total)
                            z.write(p, f"{i + 1:02d} - {safe_name(it.get('title') or title)}.{ext}")
                            added += 1
                            shutil.rmtree(os.path.dirname(p), ignore_errors=True)      # one item on disk at a time, however long the list
                        except _Cancelled:
                            raise
                        except Exception as exc:  # one bad track must not sink the whole playlist
                            job["skipped"].append({"id": it["id"], "title": it.get("title") or it["id"], "why": _human_error(exc)})
                            shutil.rmtree(os.path.join(job["dir"], it["id"]), ignore_errors=True)
                    job["done"] = total
                    if not added:
                        raise RuntimeError("None of these items could be downloaded.")
                    job["state"] = "processing"
                    if job["skipped"]:
                        z.writestr("_not_downloaded.txt", "\n".join(f"{s['title']} - {s['why']}" for s in job["skipped"]))
                job.update(path=zpath, filename=safe_name(job["title"] or "Couchside download") + ".zip", ext="zip")
            job["size"] = os.path.getsize(job["path"])
            job.update(state="done", pct=1.0, speed=0, eta=0, finished=time.time())
        except _Cancelled:
            job.update(state="error", error="Cancelled.", finished=time.time())
        except Exception as exc:
            print(f"[dl] {job['id']}: {type(exc).__name__}: {exc}")
            job.update(state="error", error=_human_error(exc), finished=time.time())


def start(body):
    if yt_dlp is None:
        raise _err(503, "ytdlp_missing", "yt-dlp is not installed on the server.", hint="Run: pip install -U yt-dlp")
    check_key(body)
    raw = body.get("items")
    if raw:
        items = [{"id": str(i.get("id") or ""), "title": str(i.get("title") or "")[:200]} for i in raw if isinstance(i, dict)]
    else:
        items = [{"id": str(body.get("id") or ""), "title": str(body.get("title") or "")[:200]}]
    seen, clean = set(), []
    for it in items:
        if ID_RE.match(it["id"]) and it["id"] not in seen:
            seen.add(it["id"]); clean.append(it)
    if not clean:
        raise _err(400, "bad_id", "That item cannot be downloaded (it is not a YouTube video).")
    if MAX_ITEMS and len(clean) > MAX_ITEMS:
        raise _err(400, "too_many", f"A download can hold at most {MAX_ITEMS} items.", hint="Download the playlist in parts.")
    fmt = (body.get("fmt") or "").lower()
    kind = body.get("kind") if body.get("kind") in ("audio", "video") else FORMATS.get(fmt, "audio")
    if fmt not in FORMATS or FORMATS[fmt] != kind:
        fmt = "mp3" if kind == "audio" else "mp4"
    quality = str(body.get("quality") or "")
    as_zip = bool(raw) and len(clean) > 1 or bool(body.get("zip"))
    key = (tuple(i["id"] for i in clean), kind, fmt, quality, as_zip)
    with _lock:
        old = _jobs.get(_cache.get(key))
        if old and old["state"] in ("queued", "working", "processing") or (old and old["state"] == "done" and os.path.exists(old["path"] or "")):
            return {"job": old["id"], "reused": True}
        jid = uuid.uuid4().hex[:16]
        d = os.path.join(ROOT, jid)
        os.makedirs(d, exist_ok=True)
        job = {"id": jid, "dir": d, "items": clean, "kind": kind, "fmt": fmt, "quality": quality, "zip": as_zip,
               "title": safe_name(body.get("title") or "", fallback="") if (as_zip or body.get("title")) else "",
               "state": "queued", "pct": 0.0, "speed": 0, "eta": None, "done": 0, "total": len(clean), "skipped": [],
               "error": None, "path": None, "filename": None, "size": 0, "ext": None, "cancel": False, "created": time.time()}
        _jobs[jid] = job
        _cache[key] = jid
    threading.Thread(target=_run, args=(job,), daemon=True, name=f"dl-{jid}").start()
    return {"job": jid}


def _job(jid):
    j = _jobs.get(jid or "")
    if not j:
        raise _err(404, "no_job", "That download is no longer on the server (it expires after 45 minutes). Start it again.")
    return j


def job_status(params):
    check_key(params)
    j = _job(params.get("job"))
    return {"job": j["id"], "state": j["state"], "pct": j["pct"], "speed": j["speed"], "eta": j["eta"], "done": j["done"], "total": j["total"],
            "skipped": j["skipped"], "error": j["error"], "filename": j["filename"], "size": j["size"], "ext": j["ext"], "zip": j["zip"]}


def cancel(body):
    check_key(body)
    j = _job(body.get("job"))
    j["cancel"] = True
    return {"ok": True}


def serve(h, params):
    """Stream the finished file to the browser (Range supported, so a flaky connection can resume)."""
    check_key(params, h.headers)
    j = _job(params.get("job"))
    if j["state"] != "done" or not j["path"] or not os.path.exists(j["path"]):
        raise _err(409, "not_ready", "That download is not finished yet.")
    size = os.path.getsize(j["path"])
    start_b, end_b, status_code = 0, size - 1, 200
    rng = h.headers.get("Range")
    m = re.match(r"bytes=(\d*)-(\d*)$", rng or "")
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start_b = int(m.group(1))
            end_b = int(m.group(2)) if m.group(2) else size - 1
        else:
            start_b = max(0, size - int(m.group(2)))
        end_b = min(end_b, size - 1)
        if start_b > end_b:
            h.send_response(416); h.send_header("Content-Range", f"bytes */{size}"); h.end_headers(); return
        status_code = 206
    name = j["filename"] or "download"
    ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", name) or "download"
    h.send_response(status_code)
    h.send_header("Content-Type", MIME.get(j["ext"], mimetypes.guess_type(name)[0] or "application/octet-stream"))
    h.send_header("Content-Length", str(end_b - start_b + 1))
    h.send_header("Accept-Ranges", "bytes")
    if status_code == 206:
        h.send_header("Content-Range", f"bytes {start_b}-{end_b}/{size}")
    h.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}")
    h.send_header("Access-Control-Allow-Origin", "*")
    h.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Length, Content-Range")
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    left = end_b - start_b + 1
    with open(j["path"], "rb") as f:
        f.seek(start_b)
        while left > 0:
            chunk = f.read(min(256 * 1024, left))
            if not chunk:
                break
            h.wfile.write(chunk)
            left -= len(chunk)
    j["served"] = time.time()


def _janitor():
    while True:
        time.sleep(60)
        now = time.time()
        with _lock:
            for jid, j in list(_jobs.items()):
                end = j.get("served") or j.get("finished")
                stale = (end and now - end > KEEP_SECONDS) or now - j["created"] > 6 * 3600
                if stale and j["state"] in ("done", "error", "queued"):
                    shutil.rmtree(j["dir"], ignore_errors=True)
                    del _jobs[jid]
            for k, jid in list(_cache.items()):
                if jid not in _jobs:
                    del _cache[k]
