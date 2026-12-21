"""ICE servers (STUN / TURN) handed to browsers for voice, video and screen sharing.

Browsers connect to each other directly (WebRTC). A STUN server only helps them discover their public address;
a good share of connections additionally need a TURN *relay*: carrier-grade NAT (most mobile data and many home
ISPs), school / office firewalls, some VPNs. Without TURN, two people on such networks see each other in the room and
even see each other's "talking" indicator on their own screen, but cannot hear each other.

Configure with environment variables (all optional, use ONE of the TURN options):

    Cloudflare Realtime TURN (free tier is generous):
        CLOUDFLARE_TURN_KEY_ID, CLOUDFLARE_TURN_API_TOKEN        credentials are minted per request (cached)
    Metered (free tier available):
        METERED_DOMAIN (e.g. myapp.metered.live), METERED_API_KEY
    Your own coturn / any TURN server:
        TURN_URLS        comma separated turn:/turns: URLs
        TURN_SECRET      coturn "use-auth-secret": short-lived credentials are generated per request (recommended), or
        TURN_USERNAME / TURN_CREDENTIAL      a static login
        TURN_TTL         lifetime of generated credentials in seconds (default 43200)
    STUN_URLS            comma separated, default: public Google / Cloudflare STUN servers
"""
import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

DEFAULT_STUN = ("stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302,stun:stun2.l.google.com:19302,"
                "stun:stun.cloudflare.com:3478,stun:stun.nextcloud.com:443")
_URL = re.compile(r"^(stuns?|turns?):[A-Za-z0-9._\-\[\]:%]+(\?transport=(udp|tcp))?$")
CLOUDFLARE_API = "https://rtc.live.cloudflare.com/v1/turn/keys/{key}/credentials/generate"
METERED_API = "https://{domain}/api/v1/turn/credentials?apiKey={key}"
PROVIDER_TTL = 86400            # how long minted credentials live
PROVIDER_REFRESH_MARGIN = 900   # re-mint this long before they expire


def _urls(raw):
    items = raw if isinstance(raw, (list, tuple)) else (raw or "").split(",")
    return [u for u in (str(x).strip() for x in items) if _URL.match(u)]


def http_json(url, method="GET", headers=None, body=None, timeout=6):
    """Network hop, replaceable in tests."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read(200_000).decode("utf-8"))


def _normalise(entries):
    """Provider answers come as one object or a list of them; keep only valid TURN entries with a login."""
    if isinstance(entries, dict):
        entries = [entries]
    out = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        urls = [u for u in _urls(e.get("urls") or e.get("url") or []) if u.startswith(("turn:", "turns:"))]
        if urls and e.get("username") and e.get("credential"):
            out.append({"urls": urls, "username": str(e["username"]), "credential": str(e["credential"])})
    return out


_cache = {}
_lock = threading.Lock()
_warned = set()


def _from_provider(name, env, fetch, now):
    """Mint (or reuse) credentials from a TURN provider. Returns a list of ICE entries, [] when it is not configured / fails."""
    if name == "cloudflare":
        key, token = env.get("CLOUDFLARE_TURN_KEY_ID", "").strip(), env.get("CLOUDFLARE_TURN_API_TOKEN", "").strip()
        if not (key and token):
            return []
        cache_key = ("cloudflare", key)
    else:
        domain, key = env.get("METERED_DOMAIN", "").strip(), env.get("METERED_API_KEY", "").strip()
        if not (domain and key and re.match(r"^[A-Za-z0-9.\-]+$", domain)):
            return []
        cache_key = ("metered", domain, key)
    with _lock:
        hit = _cache.get(cache_key)
        if hit and hit[0] > now:
            return hit[1]
    try:
        if name == "cloudflare":
            data = fetch(CLOUDFLARE_API.format(key=key), method="POST",
                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, body={"ttl": PROVIDER_TTL})
            servers = _normalise(data.get("iceServers") if isinstance(data, dict) else None)
        else:
            servers = _normalise(fetch(METERED_API.format(domain=domain, key=key)))
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        if name not in _warned:
            _warned.add(name)
            print(f"[ice] could not get TURN credentials from {name}: {type(exc).__name__}: {exc}")
        servers = []
    with _lock:
        # cache failures briefly so a broken provider cannot slow every request down
        _cache[cache_key] = (now + (PROVIDER_TTL - PROVIDER_REFRESH_MARGIN if servers else 60), servers)
    return servers


def ice_servers(env=None, now=None, fetch=None):
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    fetch = fetch or http_json
    servers = []
    stun = _urls(env.get("STUN_URLS", DEFAULT_STUN))
    if stun:
        servers.append({"urls": stun})

    provider = None
    relays = _from_provider("cloudflare", env, fetch, now)
    if relays:
        provider = "cloudflare"
    else:
        relays = _from_provider("metered", env, fetch, now)
        if relays:
            provider = "metered"
    turn = [u for u in _urls(env.get("TURN_URLS", "")) if u.startswith(("turn:", "turns:"))]
    if turn and not relays:
        secret = env.get("TURN_SECRET", "").strip()
        if secret:
            ttl = int(env.get("TURN_TTL", "43200") or 43200)
            username = str(int(now) + ttl)
            credential = base64.b64encode(hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()).decode()
            relays = [{"urls": turn, "username": username, "credential": credential}]
            provider = "coturn"
        elif env.get("TURN_USERNAME") and env.get("TURN_CREDENTIAL"):
            relays = [{"urls": turn, "username": env["TURN_USERNAME"], "credential": env["TURN_CREDENTIAL"]}]
            provider = "static"
    servers.extend(relays)
    out = {"iceServers": servers, "relay": any("username" in s for s in servers), "provider": provider}
    # does the relay also listen on 443 over TLS? Only that survives the strictest school / office firewalls.
    out["relay_tls443"] = any(u.startswith("turns:") and (":443" in u) for s in relays for u in s["urls"])
    return out
