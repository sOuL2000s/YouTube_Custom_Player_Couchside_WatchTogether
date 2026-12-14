"""HTTP side of torrent mode: search, open, stream and download.

    GET  /api/torrent/status                         engine available? ffmpeg? search sources
    GET  /api/torrent/search?q=&sources=a,b&all=1    scrape the public index sites in parallel
    GET  /api/torrent/resolve?source=&ref=           magnet for results that only reveal it on a detail page
    POST /api/torrent/add     {magnet | url, keep}   open a torrent (starts fetching its file list only)
    POST /api/torrent/upload  (raw .torrent bytes)   same, from a file picked by the user
    GET  /api/torrent/info?id=                       progress, peers, files
    GET  /api/torrent/list                           everything open on this server
    POST /api/torrent/want    {id, file, keep}       start downloading one file
    POST /api/torrent/wantall {id, files[], keep}    start downloading several files (all of them when ``files`` is empty)
    POST /api/torrent/pause   {id, paused}           pause / resume the transfer on the server
    POST /api/torrent/remove  {id}                   forget it and delete its data
    GET  /api/torrent/stream?id=&file=               the file with Range support (what <video> plays)
    GET  /api/torrent/download?id=&file=             the same as an attachment ("save to my device"); resumable (Range)
    GET  /api/torrent/zip?id=&files=1,2,3            several files (or all) as ONE streamed .zip download
    GET  /api/torrent/subtitle?id=&file=             a subtitle file converted to WebVTT
    GET  /api/torrent/compat?id=&file=&t=            remuxed/transcoded fragmented MP4 for formats browsers cannot play

``TORRENT_KEY`` (optional) protects every endpoint above with a shared key (``?key=`` or ``X-Torrent-Key``): handy
when the site is public and the server's bandwidth should not be free for everybody.
"""
import hmac
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import zipfile

import torrent_engine as te
import torrent_search as ts

KEY = os.environ.get("TORRENT_KEY", "").strip()
ENGINE = te.ENGINE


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
        except te.EngineError as exc:
            raise TorrentApiError(exc.status, exc.code, exc.message)
        except ts.SearchError as exc:
            raise TorrentApiError(502 if exc.code not in ("short_query", "bad_ref", "bad_source") else 400, exc.code, exc.message)
    return run


def check_key(params, headers=None):
    if not KEY:
        return
    given = (params.get("key") or (headers.get("X-Torrent-Key") if headers else "") or "").strip()
    if not hmac.compare_digest(given.encode(), KEY.encode()):
        raise TorrentApiError(401, "key_required", "This server needs an access key for torrents.")


# ------------------------------------------------------------------ JSON --
def api_status(_p):
    st = te.status()
    return {**st, "needs_key": bool(KEY), "sources": ts.source_list(), "max_active": ENGINE.max_active}


@_wrap
def api_search(p):
    sources = [s for s in (p.get("sources") or "").split(",") if s]
    return ts.search(p.get("q") or "", sources=sources, video_only=p.get("all") not in ("1", "true"))


@_wrap
def api_resolve(p):
    return ts.resolve(p.get("source") or "", p.get("ref") or "")


@_wrap
def api_add(body):
    keep = bool(body.get("keep"))
    ih = ENGINE.add(magnet=body.get("magnet") or None, url=body.get("url") or None, keep=keep)
    return {"id": ih, **_brief(ih)}


@_wrap
def add_uploaded(blob, keep=False):
    ih = ENGINE.add(data=blob, keep=keep)
    return {"id": ih, **_brief(ih)}


def _brief(ih):
    info = ENGINE.info(ih)
    return {"name": info["name"], "state": info["state"], "has_metadata": info["has_metadata"]}


@_wrap
def api_info(p):
    return ENGINE.info(p.get("id") or "")


@_wrap
def api_list(_p):
    return {"items": ENGINE.list()}


@_wrap
def api_want(body):
    ENGINE.want_file(body.get("id") or "", int(body.get("file") or 0), keep=bool(body.get("keep")))
    return {"ok": True}


@_wrap
def api_wantall(body):
    ih = body.get("id") or ""
    e = ENGINE.get(ih)
    ti = e.handle.torrent_file()
    if ti is None:
        raise te.EngineError(409, "no_metadata", "The torrent's file list is still being fetched.")
    files = body.get("files")
    if not files:
        infos = ENGINE.info(ih)["files"]
        files = [f["index"] for f in infos if not f["subtitle"] or len(infos) < 50]
    ENGINE.want_files(ih, [int(i) for i in files], keep=bool(body.get("keep")))
    return {"ok": True, "count": len(files)}


@_wrap
def api_pause(body):
    ENGINE.pause(body.get("id") or "", paused=body.get("paused", True) not in (False, 0, "0", "false"))
    return {"ok": True}


@_wrap
def api_remove(body):
    return {"ok": ENGINE.remove(body.get("id") or "")}


JSON_GET = {
    "/api/torrent/status": api_status, "/api/torrent/search": api_search, "/api/torrent/resolve": api_resolve,
    "/api/torrent/info": api_info, "/api/torrent/list": api_list,
}
JSON_POST = {"/api/torrent/add": api_add, "/api/torrent/want": api_want, "/api/torrent/wantall": api_wantall,
             "/api/torrent/pause": api_pause, "/api/torrent/remove": api_remove}
STREAM_GET = ("/api/torrent/stream", "/api/torrent/download", "/api/torrent/subtitle", "/api/torrent/compat", "/api/torrent/zip")
EXPOSE = "Content-Range, Content-Length, Content-Disposition, Accept-Ranges"
DOWNLOAD_STALL = 900          # a download may wait for peers much longer than a video that is being watched


# ------------------------------------------------------------- streaming --
def parse_range(header, size):
    """'bytes=START-END' -> (start, end) inclusive, or None for no/invalid header (serve everything)."""
    m = re.match(r"^bytes=(\d*)-(\d*)$", (header or "").strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1) == "":                              # suffix: the last N bytes
        n = int(m.group(2))
        return max(0, size - n), size - 1
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else size - 1
    if start >= size:
        return "bad"
    return start, min(end, size - 1)


def srt_to_vtt(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    text = re.sub(r"(\d\d:\d\d:\d\d),(\d{3})", r"\1.\2", text)
    return "WEBVTT\n\n" + text


def _disposition(name):
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", name) or "file"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}"


def handle_stream(h, path, params):
    """Serve one of the STREAM_GET endpoints on handler ``h`` (a BaseHTTPRequestHandler)."""
    try:
        check_key(params, h.headers)
        if path.endswith("/zip"):
            return _serve_zip(h, params.get("id") or "", params.get("files") or "")
        ih, index = params.get("id") or "", int(params.get("file") or 0)
        fi = ENGINE.file_info(ih, index)
    except TorrentApiError as exc:
        return h._json(exc.payload(), exc.status)
    except te.EngineError as exc:
        return h._json(exc.payload(), exc.status)
    except ValueError:
        return h._json({"error": "Bad file number.", "code": "bad_file"}, 400)

    name = os.path.basename(fi["rel"])
    size = fi["size"]

    if path.endswith("/subtitle"):
        return _serve_subtitle(h, ih, index, size)
    if path.endswith("/compat"):
        return _serve_compat(h, ih, index, fi, params)

    rng = parse_range(h.headers.get("Range"), size)
    if rng == "bad":
        h.send_response(416)
        h.send_header("Content-Range", f"bytes */{size}")
        h.send_header("Content-Length", "0")
        h.end_headers()
        return
    start, end = rng if rng else (0, size - 1)
    if size == 0:
        h.send_response(200)
        h.send_header("Content-Length", "0")
        h.end_headers()
        return
    h.send_response(206 if rng else 200)
    h.send_header("Content-Type", te.mime_for(name))
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Length", str(end - start + 1))
    if rng:
        h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    if path.endswith("/download"):
        h.send_header("Content-Disposition", _disposition(name))
        ENGINE.get(ih).keep = True
    h.send_header("Access-Control-Allow-Origin", "*")
    h.send_header("Access-Control-Expose-Headers", EXPOSE)
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    if h.command == "HEAD":
        return

    dead = threading.Event()

    def write(b):
        try:
            h.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            dead.set()
            raise

    stall = DOWNLOAD_STALL if path.endswith("/download") else 90
    try:
        ENGINE.serve(ih, index, start, end, write, alive=lambda: not dead.is_set(), stall_seconds=stall)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass                                           # the player moved on (seek / closed): normal
    except te.EngineError:
        h.close_connection = True                      # stalled: headers are out already, just end the stream
    h.close_connection = True


def _serve_subtitle(h, ih, index, size):
    if size > 3_000_000:
        return h._json({"error": "That subtitle file is too large.", "code": "too_large"}, 413)
    buf = bytearray()
    try:
        ENGINE.serve(ih, index, 0, size - 1, buf.extend, stall_seconds=30)
    except te.EngineError as exc:
        return h._json(exc.payload(), exc.status)
    raw = bytes(buf)
    for enc in ("utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    body = (text if text.lstrip("\ufeff").startswith("WEBVTT") else srt_to_vtt(text)).encode("utf-8")
    h.send_response(200)
    h.send_header("Content-Type", "text/vtt; charset=utf-8")
    h.send_header("Content-Length", str(len(body)))
    h.send_header("Access-Control-Allow-Origin", "*")
    h.end_headers()
    h.wfile.write(body)


def _serve_compat(h, ih, index, fi, params):
    """ffmpeg reads the file as it downloads and emits fragmented MP4: plays almost anything in any browser."""
    ff = te.find_ffmpeg()
    if not ff:
        return h._json({"error": "Compatibility mode needs ffmpeg on the server.", "code": "no_ffmpeg"}, 501)
    try:
        t = max(0.0, float(params.get("t") or 0))
    except ValueError:
        t = 0.0
    mode = params.get("mode") or "remux"
    vcodec = ["-c:v", "copy"] if mode == "remux" else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]
    cmd = [ff, "-hide_banner", "-loglevel", "error"] + (["-ss", f"{t:.2f}"] if t else []) + [
        "-i", "pipe:0", "-map", "0:v:0?", "-map", "0:a:0?", *vcodec, "-c:a", "aac", "-b:a", "160k", "-ac", "2",
        "-sn", "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
    h.send_response(200)
    h.send_header("Content-Type", "video/mp4")
    h.send_header("Cache-Control", "no-store")
    h.send_header("Access-Control-Allow-Origin", "*")
    h.end_headers()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    dead = threading.Event()

    def feed():
        def w(b):
            try:
                proc.stdin.write(b)
            except (BrokenPipeError, OSError):
                dead.set()
                raise
        try:
            ENGINE.serve(ih, index, 0, fi["size"] - 1, w, alive=lambda: not dead.is_set())
        except Exception:
            pass
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

    threading.Thread(target=feed, daemon=True).start()
    try:
        while True:
            chunk = proc.stdout.read(64 * 1024)
            if not chunk:
                break
            h.wfile.write(chunk)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        dead.set()
        try:
            proc.kill()
        except Exception:
            pass
        h.close_connection = True


class _Sink:
    """A write-only, unseekable file for zipfile: the archive is produced while it is being sent."""
    def __init__(self, write):
        self._write = write
        self.n = 0

    def write(self, b):
        self._write(bytes(b))
        self.n += len(b)
        return len(b)

    def flush(self):
        pass


def _zip_name(path):
    parts = [p for p in re.split(r"[\\/]+", path) if p and p not in (".", "..")]
    return "/".join(parts) or "file"


def _serve_zip(h, ih, files_param):
    """Several files of a torrent as ONE .zip (stored, not compressed: video does not shrink). It starts at once and
    follows the download, so one tap on a phone saves a whole folder with the browser's own download manager."""
    e = ENGINE.get(ih)
    ti = e.handle.torrent_file()
    if ti is None:
        return h._json({"error": "The torrent's file list is still being fetched.", "code": "no_metadata"}, 409)
    infos = ENGINE.info(ih)
    media = {f["index"]: f for f in infos["files"]}
    try:
        wanted = [int(x) for x in files_param.split(",") if x.strip() != ""] if files_param else []
    except ValueError:
        return h._json({"error": "Bad file list.", "code": "bad_file"}, 400)
    if not wanted:
        wanted = [i for i, f in media.items() if not f["subtitle"] or len(media) < 50]
    wanted = [i for i in wanted if i in media]
    if not wanted:
        return h._json({"error": "No such files in this torrent.", "code": "no_file"}, 404)
    ENGINE.want_files(ih, wanted, keep=True)
    base = re.sub(r"[\\/:*?\"<>|]+", "_", infos["name"] or ih)[:80] or "torrent"
    h.send_response(200)
    h.send_header("Content-Type", "application/zip")
    h.send_header("Content-Disposition", _disposition(base + ".zip"))
    h.send_header("Access-Control-Allow-Origin", "*")
    h.send_header("Access-Control-Expose-Headers", EXPOSE)
    h.send_header("Cache-Control", "no-store")
    h.end_headers()
    if h.command == "HEAD":
        return
    dead = threading.Event()

    def write(b):
        try:
            h.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            dead.set()
            raise

    try:
        with zipfile.ZipFile(_Sink(write), "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for i in wanted:
                f = media[i]
                zi = zipfile.ZipInfo(_zip_name(f["path"]), time.localtime(time.time())[:6])
                zi.compress_type = zipfile.ZIP_STORED
                with zf.open(zi, "w", force_zip64=True) as w:
                    ENGINE.serve(ih, i, 0, max(0, f["size"] - 1), w.write, alive=lambda: not dead.is_set(), stall_seconds=DOWNLOAD_STALL) if f["size"] else None
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    except te.EngineError:
        pass                                              # stalled: the archive ends here and the browser reports it incomplete
    h.close_connection = True
