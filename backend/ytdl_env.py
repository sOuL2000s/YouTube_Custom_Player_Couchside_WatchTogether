"""Shared yt-dlp environment: the JavaScript runtime YouTube now needs, player-client fallbacks, optional PO token.

Datacenter IPs (Render, Railway, ...) are the usual reason for "Failed to extract any player response", "HTTP Error 403"
or "Sign in to confirm you're not a bot". This module gives yt-dlp every legitimate chance to succeed before giving up:

  * a JS runtime (``deno`` from ``pip install deno``, or node / bun / quickjs if installed) plus the ``yt-dlp-ejs`` solver
    scripts, which current YouTube players require to unlock stream URLs;
  * several player clients tried in turn (some are not blocked when others are);
  * optional ``YT_PO_TOKEN`` / ``YT_VISITOR_DATA`` environment variables.

Cookies (``YT_COOKIES``) and a residential proxy (``YT_PROXY``) are still the most reliable fixes; see the README.
"""
import os
import shutil

try:
    import yt_dlp
except Exception:  # pragma: no cover
    yt_dlp = None

_runtimes = None


def js_runtimes():
    """{'deno': {'path': ...}} for the first runtime found (cached); {} when there is none."""
    global _runtimes
    if _runtimes is not None:
        return _runtimes
    found = {}
    try:
        import deno
        p = deno.find_deno_bin()
        if p and os.path.exists(p):
            found = {"deno": {"path": str(p)}}
    except Exception:
        pass
    if not found:
        for name in ("deno", "node", "bun", "qjs"):
            p = shutil.which(name)
            if p:
                found = {("quickjs" if name == "qjs" else name): {"path": p}}
                break
    _runtimes = found
    return found


def runtime_name():
    r = js_runtimes()
    return next(iter(r), None)


def _known_clients():
    try:
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS
        return set(INNERTUBE_CLIENTS)
    except Exception:
        return set()


# Tried in this order after yt-dlp's own default. Names that this yt-dlp version does not know are skipped.
_WANTED = [["tv", "web_safari"], ["android_vr"], ["mweb"], ["tv_simply"], ["web_embedded"], ["ios"]]


def client_sets(with_cookies=False):
    """[None, ['tv', 'web_safari'], ['android_vr'], ...]  (None = yt-dlp's default selection)."""
    known = _known_clients()
    out = [None]
    for group in _WANTED:
        g = [c for c in group if not known or c in known]
        if with_cookies:
            g = [c for c in g if c not in ("android_vr", "ios")]      # these clients do not accept cookies
        if g:
            out.append(g)
    return out


def pot_home():
    """Folder of the bgutil token generator (built by build.sh), or "" when it is not installed."""
    for p in (os.environ.get("POT_SERVER_HOME", ""), os.path.join(os.path.dirname(os.path.abspath(__file__)), "bgutil-pot", "server")):
        if p and os.path.isfile(os.path.join(p, ".built")):
            return p
    return ""


def pot_status():
    """'auto' when tokens are generated automatically, 'manual' for YT_PO_TOKEN, else 'off'."""
    try:                                       # find, do not import: yt-dlp itself loads the plugin
        import importlib.util
        plugin = importlib.util.find_spec("yt_dlp_plugins") is not None
    except Exception:
        plugin = False
    if plugin and pot_home():
        return "auto"
    return "manual" if os.environ.get("YT_PO_TOKEN") else "off"


def base_options(clients=None):
    """Options every yt-dlp call should carry."""
    o = {}
    rt = js_runtimes()
    if rt:
        o["js_runtimes"] = rt
    yt = {}
    if clients:
        yt["player_client"] = list(clients)
    po = os.environ.get("YT_PO_TOKEN", "").strip()
    if po:
        yt["po_token"] = [t.strip() for t in po.split(",") if t.strip()]
    vd = os.environ.get("YT_VISITOR_DATA", "").strip()
    if vd:
        yt["visitor_data"] = [vd]
    ea = {}
    if yt:
        ea["youtube"] = yt
    home = pot_home()
    if home:                                   # automatic PO tokens (bgutil plugin, script mode)
        ea["youtubepot-bgutilscript"] = {"server_home": [home]}
    if ea:
        o["extractor_args"] = ea
    return o


BLOCKED_MARKERS = ("player response", "sign in to confirm", "not a bot", "http error 403", "403: forbidden",
                   "po token", "requested format is not available", "no video formats", "unable to extract", "http error 429")


def looks_blocked(exc):
    t = str(exc).lower()
    return any(m in t for m in BLOCKED_MARKERS)


def describe():
    return {"js_runtime": runtime_name(), "clients": len(client_sets()) - 1, "po_token": pot_status()}
