"""Voice / video / screen-share engine selection and LiveKit access tokens.

Couchside has two ways to carry a call:

* ``mesh``    - browsers connect to each other (WebRTC peer to peer). Free, private, no extra service, but two people
                on strict networks need a TURN relay (see ice.py), and every sender uploads one copy per listener.
* ``livekit`` - everybody connects to ONE LiveKit server (an SFU) over a normal ``wss://`` (443) connection and
                uploads a single copy. LiveKit Cloud (free tier) and a self-hosted LiveKit both include their own
                TURN relay (UDP, TCP and TLS on 443), which is what fixes "we can see each other's talking light but
                hear nothing" on mobile data, school / office Wi-Fi and carrier-grade NAT.

Environment variables:

    LIVEKIT_URL          wss://your-project.livekit.cloud      (or wss://livekit.your-domain.com for self-hosting)
    LIVEKIT_API_KEY      API key of that project
    LIVEKIT_API_SECRET   API secret (stays on this server; browsers only ever get short-lived tokens)
    VOICE_ENGINE         auto (default: LiveKit when it is configured, otherwise mesh) | livekit | mesh
    LIVEKIT_TOKEN_TTL    token lifetime in seconds (default 21600 = 6 h; a token is only needed to join)

The token is minted here, with nothing but the standard library: a LiveKit access token is a plain HS256 JWT.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import time

_URL_RE = re.compile(r"^(wss?|https?)://[A-Za-z0-9.\-]+(:\d{2,5})?(/[A-Za-z0-9._~\-/]*)?$")
_ENGINES = ("auto", "livekit", "mesh")


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _clean_url(raw):
    """The browser needs a ws(s):// URL; people often paste the https:// form of the same address."""
    url = (raw or "").strip().rstrip("/")
    if not url or not _URL_RE.match(url):
        return ""
    if url.startswith("https://"):
        url = "wss://" + url[len("https://"):]
    elif url.startswith("http://"):
        url = "ws://" + url[len("http://"):]
    return url


def config(env=None):
    """Public view of the setup (never contains the secret)."""
    env = os.environ if env is None else env
    url = _clean_url(env.get("LIVEKIT_URL", ""))
    key = (env.get("LIVEKIT_API_KEY") or "").strip()
    secret = (env.get("LIVEKIT_API_SECRET") or "").strip()
    wanted = (env.get("VOICE_ENGINE") or "auto").strip().lower()
    wanted = wanted if wanted in _ENGINES else "auto"
    ready = bool(url and key and secret)
    engine = "livekit" if ready and wanted in ("auto", "livekit") else "mesh"
    problem = None
    if wanted == "livekit" and not ready:
        problem = "VOICE_ENGINE=livekit but LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET are not all set; using peer-to-peer."
    elif (url or key or secret) and not ready:
        problem = "LiveKit is only partly configured (all of LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET are needed)."
    elif env.get("LIVEKIT_URL") and not url:
        problem = "LIVEKIT_URL does not look like a wss:// address."
    return {"engine": engine, "livekit": ready, "url": url if ready else "", "problem": problem}


def room_name(code):
    return f"couchside-{code}"


def make_token(code, mid, name, env=None, now=None):
    """A LiveKit access token for one member of one room, or None when LiveKit is not the active engine."""
    env = os.environ if env is None else env
    cfg = config(env)
    if cfg["engine"] != "livekit":
        return None
    now = int(time.time() if now is None else now)
    try:
        ttl = max(300, min(86400, int(env.get("LIVEKIT_TOKEN_TTL", "21600") or 21600)))
    except ValueError:
        ttl = 21600
    key = env["LIVEKIT_API_KEY"].strip()
    secret = env["LIVEKIT_API_SECRET"].strip()
    claims = {
        "iss": key, "sub": mid, "name": (name or "Guest")[:24], "nbf": now - 10, "exp": now + ttl, "jti": mid,
        "video": {"room": room_name(code), "roomJoin": True, "canPublish": True, "canSubscribe": True,
                  "canPublishData": False, "canPublishSources": ["microphone", "camera", "screen_share", "screen_share_audio"]},
    }
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest())
    return {"url": cfg["url"], "token": f"{head}.{body}.{sig}", "room": room_name(code), "identity": mid, "expires": now + ttl}
