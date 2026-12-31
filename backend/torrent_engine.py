"""A small BitTorrent engine (libtorrent) that lets the browser *stream* or *download* any file of a torrent.

Why a server-side engine? A browser can only talk to other browsers (WebRTC), not to the normal BitTorrent swarm
that sites like 1337x or The Pirate Bay link to. So this process joins the swarm, downloads pieces in playback order
and serves the file to the browser over plain HTTP with Range support, which is exactly what a <video> element needs
(seeking works: the pieces around the new position are fetched first).

    engine = TorrentEngine(save_dir)
    ih = engine.add(magnet="magnet:?xt=urn:btih:...")        # or url=<.torrent link> / data=<.torrent bytes>
    engine.info(ih)                                             # state, progress, peers, files ...
    engine.serve(ih, file_index, start, end, write, alive)      # blocks until the bytes are written

The engine is optional: without the ``libtorrent`` package ``AVAILABLE`` is False and the API says so.
Environment (all optional): TORRENT_DIR, TORRENT_MAX_ACTIVE (6), TORRENT_MAX_GB (40), TORRENT_IDLE_HOURS (6),
TORRENT_DOWN_KBPS / TORRENT_UP_KBPS (0 = unlimited), TORRENT_ENGINE=off.
"""
import base64
import ipaddress
import json
import mimetypes
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from torrent_search import TRACKERS

try:
    import libtorrent as lt
except Exception:  # pragma: no cover - depends on the host
    lt = None

AVAILABLE = lt is not None and os.environ.get("TORRENT_ENGINE", "").lower() not in ("off", "0", "false", "no")

MAX_TORRENT_FILE = 8 * 1024 * 1024
HEX40 = re.compile(r"^[0-9a-f]{40}$")
PLAYABLE = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/mp4", ".ogv": "video/ogg",
            ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".ts": "video/mp2t", ".wmv": "video/x-ms-wmv",
            ".flv": "video/x-flv", ".mpg": "video/mpeg", ".mpeg": "video/mpeg", ".m2ts": "video/mp2t"}
AUDIO = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg",
         ".wav": "audio/wav", ".aac": "audio/aac"}
SUBS = (".srt", ".vtt", ".ass", ".ssa")
# containers every browser plays natively (given H.264/AAC or VP9/Opus inside)
NATIVE = {".mp4", ".m4v", ".webm", ".mov", ".ogv", ".mkv"}


class EngineError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def payload(self):
        return {"error": self.message, "code": self.code}


def file_kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in PLAYABLE:
        return "video"
    if ext in AUDIO:
        return "audio"
    if ext in SUBS:
        return "subtitle"
    return "other"


def mime_for(path):
    ext = os.path.splitext(path)[1].lower()
    return PLAYABLE.get(ext) or AUDIO.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def hash_from_magnet(magnet):
    m = re.search(r"xt=urn:btih:([A-Za-z0-9]{32,40})", magnet or "", re.I)
    if not m:
        return None
    h = m.group(1)
    if len(h) == 40 and re.fullmatch(r"[0-9a-fA-F]{40}", h):
        return h.lower()
    if len(h) == 32:
        try:
            return base64.b32decode(h.upper()).hex()
        except Exception:
            return None
    return None


def peer_hints(magnet):
    """``x.pe=ip:port`` peers in a magnet link (a standard hint: "start by asking this peer"). Public addresses only, unless
    TORRENT_ALLOW_LOCAL_PEERS=1 (tests, or a seedbox on your own network)."""
    out = []
    allow_local = os.environ.get("TORRENT_ALLOW_LOCAL_PEERS", "").lower() in ("1", "true", "yes", "on")
    try:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(magnet or "").query)
    except ValueError:
        return out
    for value in query.get("x.pe", [])[:8]:
        host, _, port = value.rpartition(":")
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
            port = int(port)
        except ValueError:
            continue
        if not 0 < port < 65536:
            continue
        if not allow_local and (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            continue
        out.append((str(ip), port))
    return out


def safe_public_url(url):
    """Only http(s) URLs that point at the public internet (the server fetches them: no SSRF into private networks)."""
    u = urllib.parse.urlsplit(url or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise EngineError(400, "bad_url", "That is not a web link to a .torrent file.")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        raise EngineError(502, "unreachable", "Could not look that address up.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise EngineError(400, "bad_url", "That address is not allowed.")
    return url


def add_public_trackers(handle):
    """More places to ask for peers. Private torrents are left alone: their trackers must be the only ones."""
    try:
        info = handle.torrent_file()
        if info is not None and info.priv():
            return
        have = {t["url"] for t in handle.trackers()}
        for url in TRACKERS:
            if url.startswith(("udp://", "https://")) and url not in have:
                handle.add_tracker({"url": url})
    except Exception:  # a tracker is only a bonus
        pass


class Entry:
    def __init__(self, ih, handle, magnet=None):
        self.ih = ih
        self.handle = handle
        self.magnet = magnet
        self.added = time.time()
        self.touched = time.time()
        self.keep = False                 # explicit "download": never auto-removed
        self.wanted = set()               # file indexes the user asked for
        self.configured = False           # file priorities set once metadata is there
        self.streaming = 0                # open HTTP streams
        self.too_big = False
        self.meta_saved = False           # the .torrent (file list) has been stored for restarts


class TorrentEngine:
    def __init__(self, save_dir=None, max_active=None):
        self.save_dir = save_dir or os.environ.get("TORRENT_DIR") or os.path.join(tempfile.gettempdir(), "couchside-torrents")
        self.max_active = max_active or int(os.environ.get("TORRENT_MAX_ACTIVE", "6"))
        self.max_bytes = int(float(os.environ.get("TORRENT_MAX_GB", "40")) * 1024 ** 3)
        self.idle_seconds = float(os.environ.get("TORRENT_IDLE_HOURS", "6")) * 3600
        self.ses = None
        self.entries = {}
        self.lock = threading.RLock()
        self._janitor = None
        self._restoring = False

    # ------------------------------------------------------------ session --
    def _session(self):
        if not AVAILABLE:
            raise EngineError(501, "engine_missing", "The torrent engine is not installed on this server.")
        with self.lock:
            if self.ses is None:
                os.makedirs(self.save_dir, exist_ok=True)
                settings = {
                    "listen_interfaces": "0.0.0.0:6881,[::]:6881",
                    "enable_dht": True, "enable_lsd": True, "enable_upnp": True, "enable_natpmp": True,
                    "dht_bootstrap_nodes": "router.bittorrent.com:6881,router.utorrent.com:6881,dht.transmissionbt.com:6881,dht.libtorrent.org:25401",
                    "user_agent": "Couchside/3.0", "announce_to_all_trackers": True, "announce_to_all_tiers": True,
                    "min_reconnect_time": 2, "max_failcount": 30,
                    # find and use peers sooner (libtorrent's defaults are 30 / 30 / 15 s / 500)
                    "connection_speed": 100, "torrent_connect_boost": 80, "peer_connect_timeout": 7,
                    "max_out_request_queue": 1500, "connections_limit": 400, "active_downloads": self.max_active, "active_seeds": self.max_active,
                    "active_limit": self.max_active * 2,
                    "download_rate_limit": int(os.environ.get("TORRENT_DOWN_KBPS", "0")) * 1000,
                    "upload_rate_limit": int(os.environ.get("TORRENT_UP_KBPS", "0")) * 1000,
                }
                try:
                    self.ses = lt.session(settings)
                except Exception:                      # e.g. port 6881 busy: let the OS pick one
                    settings["listen_interfaces"] = "0.0.0.0:0,[::]:0"
                    self.ses = lt.session(settings)
                self._janitor = threading.Thread(target=self._janitor_loop, daemon=True)
                self._janitor.start()
                self._restore()
            return self.ses

    def shutdown(self):
        with self.lock:
            self.entries.clear()
            self.ses = None

    # ------------------------------------------------------- persistence --
    # Torrents survive a server restart (like a desktop client): what was asked for is kept in a small JSON file and
    # the .torrent (file list) of every opened torrent in .meta/, so a restarted server picks the downloads up again
    # from the partial files already on disk.
    @property
    def _state_path(self):
        return os.path.join(self.save_dir, ".couchside-state.json")

    @property
    def _meta_dir(self):
        return os.path.join(self.save_dir, ".meta")

    def _save_state(self):
        if self._restoring:
            return
        try:
            with self.lock:
                data = {ih: {"magnet": e.magnet, "keep": e.keep, "wanted": sorted(e.wanted), "added": e.added, "touched": e.touched}
                        for ih, e in self.entries.items()}
            os.makedirs(self.save_dir, exist_ok=True)
            tmp = self._state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.replace(tmp, self._state_path)
        except Exception:
            pass

    def _store_meta(self, e):
        """Remember the file list so a restart does not have to look for peers again."""
        if e.meta_saved:
            return
        try:
            ti = e.handle.torrent_file()
            if ti is None:
                return
            os.makedirs(self._meta_dir, exist_ok=True)
            blob = lt.bencode(lt.create_torrent(ti).generate())
            with open(os.path.join(self._meta_dir, f"{e.ih}.torrent"), "wb") as fh:
                fh.write(blob)
            e.meta_saved = True
        except Exception:
            e.meta_saved = True                      # not worth retrying every few seconds

    def _restore(self):
        try:
            with open(self._state_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return
        now = time.time()
        self._restoring = True
        try:
            for ih, st in (data or {}).items():
                try:
                    if not HEX40.match(str(ih)):
                        continue
                    if not st.get("keep") and now - float(st.get("touched") or 0) > self.idle_seconds:
                        continue                     # an old "just watching" torrent: let it go
                    meta = os.path.join(self._meta_dir, f"{ih}.torrent")
                    if os.path.exists(meta):
                        with open(meta, "rb") as fh:
                            self.add(data=fh.read(), keep=bool(st.get("keep")))
                    elif st.get("magnet"):
                        self.add(magnet=st["magnet"], keep=bool(st.get("keep")))
                    else:
                        continue
                    e = self.entries.get(ih)
                    if e:
                        e.wanted = set(int(i) for i in st.get("wanted") or [])
                        e.added = float(st.get("added") or e.added)
                        e.touched = float(st.get("touched") or e.touched)
                        e.magnet = e.magnet or st.get("magnet")
                except Exception:
                    continue
        finally:
            self._restoring = False
        self._save_state()

    # --------------------------------------------------------------- adding --
    def add(self, magnet=None, url=None, data=None, keep=False):
        ses = self._session()
        params, ih = None, None
        if data is not None:
            params, ih = self._params_from_bytes(data)
        elif url:
            safe_public_url(url)
            req = urllib.request.Request(url, headers={"User-Agent": "Couchside/3.0"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    blob = r.read(MAX_TORRENT_FILE + 1)
            except Exception as exc:
                raise EngineError(502, "fetch_failed", f"Could not download that .torrent file ({exc}).")
            params, ih = self._params_from_bytes(blob)
        elif magnet:
            ih = hash_from_magnet(magnet)
            if not ih:
                raise EngineError(400, "bad_magnet", "That does not look like a magnet link.")
            try:
                params = lt.parse_magnet_uri(magnet)
            except Exception:
                raise EngineError(400, "bad_magnet", "That does not look like a magnet link.")
        else:
            raise EngineError(400, "nothing", "Give a magnet link, a .torrent link or a .torrent file.")
        with self.lock:
            hit = self.entries.get(ih)
            if hit:
                hit.touched = time.time()
                for host, port in peer_hints(magnet):
                    try:
                        hit.handle.connect_peer((host, port))
                    except Exception:
                        pass
                if keep and not hit.keep:
                    hit.keep = True
                    self._save_state()
                return ih
            if len([e for e in self.entries.values()]) >= self.max_active:
                self._evict_one()
            if len(self.entries) >= self.max_active:
                raise EngineError(429, "too_many", "Too many torrents are open on this server. Remove one first.")
            params.save_path = self.save_dir
            params.storage_mode = lt.storage_mode_t.storage_mode_sparse
            params.flags |= lt.torrent_flags.sequential_download | lt.torrent_flags.default_dont_download   # nothing downloads until a file is wanted
            handle = ses.add_torrent(params)
            add_public_trackers(handle)
            for host, port in peer_hints(magnet):
                try:
                    handle.connect_peer((host, port))
                except Exception:
                    pass
            entry = Entry(ih, handle, magnet)
            entry.hints = peer_hints(magnet)
            entry.keep = keep
            self.entries[ih] = entry
        self._save_state()
        return ih

    def _params_from_bytes(self, blob):
        if not blob or len(blob) > MAX_TORRENT_FILE:
            raise EngineError(400, "bad_torrent", "That .torrent file is empty or too large.")
        try:
            ti = lt.torrent_info(lt.bdecode(blob))
        except Exception:
            raise EngineError(400, "bad_torrent", "That is not a valid .torrent file.")
        params = lt.add_torrent_params()
        params.ti = ti
        return params, str(ti.info_hashes().v1).lower()

    def _evict_one(self):
        """Make room: drop the least recently used torrent nobody is streaming and nobody asked to keep."""
        cands = [e for e in self.entries.values() if not e.keep and not e.streaming]
        if cands:
            self.remove(min(cands, key=lambda e: e.touched).ih)

    def get(self, ih):
        ih = (ih or "").lower()
        with self.lock:
            e = self.entries.get(ih)
        if not e:
            raise EngineError(404, "no_torrent", "That torrent is not open on this server (any more).")
        e.touched = time.time()
        return e

    def remove(self, ih, delete=True):
        with self.lock:
            e = self.entries.pop((ih or "").lower(), None)
        if not e or self.ses is None:
            return False
        try:
            self.ses.remove_torrent(e.handle, lt.options_t.delete_files if delete else 0)
        except Exception:
            pass
        try:
            os.remove(os.path.join(self._meta_dir, f"{e.ih}.torrent"))
        except OSError:
            pass
        self._save_state()
        return True

    # ------------------------------------------------------------ inspecting --
    def _setup(self, e):
        """Once the metadata is known: download nothing until a file is wanted (a 30 GB pack must not start on its own)."""
        if e.configured:
            return
        h = e.handle
        ti = h.torrent_file()
        if ti is None:
            return
        n = ti.files().num_files()
        total = ti.total_size()
        if total > self.max_bytes:
            h.pause()
            e.too_big = True
        h.prioritize_files([4 if i in e.wanted else 0 for i in range(n)])
        if e.wanted and not e.too_big:
            h.resume()
        e.configured = True
        self._store_meta(e)

    def info(self, ih):
        e = self.get(ih)
        h = e.handle
        st = h.status()
        self._setup(e)
        out = {
            "id": e.ih, "name": st.name or (e.magnet and re.search(r"dn=([^&]+)", e.magnet) and urllib.parse.unquote_plus(re.search(r"dn=([^&]+)", e.magnet).group(1))) or e.ih,
            "state": self._state(st, e), "progress": round(st.progress, 4), "down": st.download_rate, "up": st.upload_rate,
            "peers": st.num_peers, "seeds": st.num_seeds, "total_size": 0, "done": st.total_done,
            "has_metadata": st.has_metadata, "keep": e.keep, "files": [], "error": st.errc.message() if st.errc and st.errc.value() else None,
            "magnet": e.magnet, "paused": bool(st.paused), "added": int(e.added), "wanted": sorted(e.wanted),
        }
        ti = h.torrent_file() if st.has_metadata else None
        if ti is not None:
            fs = ti.files()
            prog = h.file_progress()
            prios = h.get_file_priorities()
            out["total_size"] = ti.total_size()
            out["piece_length"] = ti.piece_length()
            for i in range(fs.num_files()):
                path = fs.file_path(i)
                size = fs.file_size(i)
                if "/.pad/" in path.replace("\\", "/") or os.path.basename(path).startswith(".____padding"):
                    continue                                    # BEP 47 padding files are not real content
                kind = file_kind(path)
                ext = os.path.splitext(path)[1].lower()
                out["files"].append({
                    "index": i, "path": path, "name": os.path.basename(path), "size": size, "kind": kind,
                    "progress": round(prog[i] / size, 4) if size else 1.0, "wanted": prios[i] > 0 if i < len(prios) else False,
                    "mime": mime_for(path), "native": ext in NATIVE, "subtitle": kind == "subtitle",
                })
        return out

    @staticmethod
    def _state(st, e):
        if getattr(e, "too_big", False):
            return "too_big"
        if st.errc and st.errc.value():
            return "error"
        if not st.has_metadata:
            return "metadata"
        if not e.wanted:
            return "ready"                       # file list known; nothing is downloading until a file is chosen
        s = int(st.state)
        names = {0: "queued", 1: "checking", 2: "metadata", 3: "downloading", 4: "finished", 5: "seeding", 6: "allocating", 7: "checking"}
        if st.is_finished or st.is_seeding or (st.has_metadata and st.progress >= 0.9999):
            return "seeding" if st.is_seeding else "finished"
        return names.get(s, "downloading") if not st.paused else "paused"

    def list(self):
        with self.lock:
            ids = list(self.entries)
        out = []
        for ih in ids:
            try:
                info = self.info(ih)
                info.pop("files", None)
                out.append(info)
            except EngineError:
                pass
        return out

    def want_file(self, ih, index, keep=None):
        """The user chose this file: download it (and only it, plus subtitles that belong to it)."""
        e = self.get(ih)
        if keep is not None:
            e.keep = e.keep or keep
        ti = e.handle.torrent_file()
        if ti is None:
            raise EngineError(409, "no_metadata", "The torrent's file list is still being fetched.")
        n = ti.files().num_files()
        if not (0 <= index < n):
            raise EngineError(404, "no_file", "No such file in this torrent.")
        if index not in e.wanted:
            e.wanted.add(index)
            self._save_state()
        self._prioritize(e, ti)
        return e

    def want_files(self, ih, indexes, keep=None):
        """Download several files at once (all priorities are set in one go, so they proceed in parallel)."""
        e = self.get(ih)
        if keep is not None and keep and not e.keep:
            e.keep = True
        ti = e.handle.torrent_file()
        if ti is None:
            raise EngineError(409, "no_metadata", "The torrent's file list is still being fetched.")
        n = ti.files().num_files()
        e.wanted.update(i for i in indexes if 0 <= i < n)
        self._save_state()
        self._prioritize(e, ti)
        return e

    def _prioritize(self, e, ti):
        for host, port in getattr(e, "hints", []):          # an idle hinted peer hangs up while only the file list is wanted (two "seeds"): ask again
            try:
                e.handle.clear_peers()
                e.handle.connect_peer((host, port))
            except Exception:
                pass
        n = ti.files().num_files()
        e.handle.prioritize_files([4 if i in e.wanted else 0 for i in range(n)])
        e.handle.resume()

    def pause(self, ih, paused=True):
        e = self.get(ih)
        (e.handle.pause if paused else e.handle.resume)()
        return e

    # -------------------------------------------------------------- reading --
    def file_info(self, ih, index):
        e = self.want_file(ih, index)
        ti = e.handle.torrent_file()
        fs = ti.files()
        return {
            "entry": e, "ti": ti, "path": os.path.join(self.save_dir, fs.file_path(index)), "rel": fs.file_path(index),
            "size": fs.file_size(index), "offset": fs.file_offset(index), "piece_length": ti.piece_length(),
        }

    def _have_range(self, handle, ti, info, start, end):
        """Is every piece covering file bytes [start, end] complete?"""
        pl = info["piece_length"]
        first = (info["offset"] + start) // pl
        last = (info["offset"] + end) // pl
        return all(handle.have_piece(p) for p in range(first, last + 1))

    def serve(self, ih, index, start, end, write, alive=lambda: True, chunk=256 * 1024, stall_seconds=90):
        """Write bytes [start, end] of a file to ``write`` as the pieces arrive. Returns bytes written.

        The pieces just ahead of the read position get the most urgent deadlines, so the download follows the
        player (including after a seek). Raises EngineError(504) if nothing arrives for ``stall_seconds``.
        """
        fi = self.file_info(ih, index)
        e, ti, h = fi["entry"], fi["ti"], fi["entry"].handle
        pl, off, size = fi["piece_length"], fi["offset"], fi["size"]
        end = min(end, size - 1)
        pos, written = start, 0
        last_progress = time.time()
        zero_waits = 0
        e.streaming += 1
        try:
            fh = None
            while pos <= end and alive():
                piece = (off + pos) // pl
                self._deadlines(h, ti, piece)
                if not h.have_piece(piece):
                    self._nudge(e)
                    if time.time() - last_progress > stall_seconds:
                        raise EngineError(504, "stalled", "No data is arriving for this file (no seeders?).")
                    time.sleep(0.15)
                    continue
                piece_end_abs = (piece + 1) * pl - 1
                n = min(chunk, end - pos + 1, piece_end_abs - (off + pos) + 1)
                if fh is None:
                    if not os.path.exists(fi["path"]):
                        time.sleep(0.15)
                        continue
                    fh = open(fi["path"], "rb")
                fh.seek(pos)
                data = fh.read(n)
                if len(data) != n:                       # not flushed yet
                    time.sleep(0.1)
                    continue
                if zero_waits < 8 and not any(data):     # a sparse file reads as zeros until libtorrent has written the piece to disk
                    zero_waits += 1
                    try:
                        h.flush_cache()
                    except Exception:
                        pass
                    time.sleep(0.15)
                    continue
                zero_waits = 0
                write(data)
                written += n
                pos += n
                last_progress = time.time()
                e.touched = last_progress
            if fh:
                fh.close()
        finally:
            e.streaming -= 1
        return written

    @staticmethod
    def _nudge(e):
        """While a reader waits and nobody is connected, ask the magnet's hinted peers again (at most every 2 s)."""
        hints = getattr(e, "hints", None)
        now = time.time()
        if not hints or now - getattr(e, "nudged", 0) < 2:
            return
        e.nudged = now
        try:
            if e.handle.status().num_peers:
                return
            e.handle.clear_peers()
            for host, port in hints:
                e.handle.connect_peer((host, port))
        except Exception:
            pass

    @staticmethod
    def _deadlines(handle, ti, piece, ahead=24):
        """Urgent, increasing deadlines for the next pieces so they download in order."""
        total = ti.num_pieces()
        try:
            for i in range(ahead):
                p = piece + i
                if p >= total:
                    break
                if not handle.have_piece(p):
                    handle.set_piece_deadline(p, 200 + i * 400)
        except Exception:
            pass

    # ----------------------------------------------------------------- upkeep --
    def disk_usage(self):
        total = 0
        for root, _d, files in os.walk(self.save_dir):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total

    def _janitor_loop(self):
        tick = 0
        while True:
            time.sleep(5)
            tick += 1
            try:
                with self.lock:
                    entries = list(self.entries.values())
                for e in entries:                       # restored torrents have no browser polling them: finish their set-up here
                    if not e.configured or not e.meta_saved:
                        try:
                            self._setup(e)
                        except Exception:
                            pass
                if tick % 12:
                    continue
                now = time.time()
                with self.lock:
                    stale = [e.ih for e in self.entries.values() if not e.keep and not e.streaming and now - e.touched > self.idle_seconds]
                for ih in stale:
                    self.remove(ih)
                self._save_state()
            except Exception:
                pass


ENGINE = TorrentEngine()


_FF = []


def find_ffmpeg():
    """System ffmpeg if present, else the static binary shipped by the `imageio-ffmpeg` package (so no install step is needed)."""
    if _FF:
        return _FF[0]
    path = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
    if not path:
        try:
            import imageio_ffmpeg
            path = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            path = None
    if path and not os.path.exists(path):
        path = None
    _FF.append(path)
    return path


def status():
    return {"available": AVAILABLE, "ffmpeg": bool(find_ffmpeg()), "dir": ENGINE.save_dir if AVAILABLE else None}
