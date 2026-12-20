"""Keeps the Render free instance awake while it is running.

Render's free plan sleeps a web service after about 15 minutes without incoming
requests. A running instance can keep itself awake by pinging its own public URL
every 10 minutes (Render sets RENDER_EXTERNAL_URL automatically). A sleeping
instance cannot ping itself, so the GitHub Actions workflow in
.github/workflows/keep-alive.yml covers that case.

Environment variables:
    KEEP_ALIVE=0          turn the self-ping off
    KEEP_ALIVE_URL=...    ping this base URL instead of RENDER_EXTERNAL_URL
"""
import os
import threading
import time
import urllib.error
import urllib.request

INTERVAL_S = 10 * 60   # every 10 minutes
TIMEOUT_S = 30         # a waking instance can take a while to answer


def keep_alive_url():
    """The health URL to ping, or None when keep-alive is off or has no base URL."""
    if os.environ.get("KEEP_ALIVE", "1").strip().lower() in ("0", "false", "off", "no"):
        return None
    base = (os.environ.get("KEEP_ALIVE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").strip()
    if not base:
        return None
    return base.rstrip("/") + "/api/health"


def ping_once(url, timeout=TIMEOUT_S):
    """Returns the HTTP status code, or a short error string if the request failed."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:  # network errors and timeouts are expected while waking
        return f"error: {e}"


def start_keep_alive(interval=INTERVAL_S):
    """Starts the background pinger. Returns the thread, or None when it is off."""
    url = keep_alive_url()
    if url is None:
        print("keep-alive: off (set RENDER_EXTERNAL_URL or KEEP_ALIVE_URL to enable)")
        return None

    def loop():
        while True:
            time.sleep(interval)
            print(f"keep-alive: {url} -> {ping_once(url)}", flush=True)

    thread = threading.Thread(target=loop, name="keep-alive", daemon=True)
    thread.start()
    print(f"keep-alive: pinging {url} every {interval // 60} min", flush=True)
    return thread
