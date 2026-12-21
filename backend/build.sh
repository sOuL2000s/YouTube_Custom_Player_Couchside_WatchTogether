#!/usr/bin/env bash
# Render build step: Python packages + the automatic YouTube PO-token generator (bgutil).
# The token generator is optional: if any step of it fails the deploy still succeeds (downloads just use fewer tricks).
set -u
pip install -r requirements.txt || exit 1

# OPTIONAL: the server-side torrent engine (libtorrent reaches the normal BitTorrent swarm) and a bundled ffmpeg (plays .avi/.wmv...).
# If either cannot be installed the deploy still succeeds and torrents simply use the in-browser engine.
pip install -r requirements-optional.txt || echo "[torrent] optional server engine NOT installed; torrents will run in the browser"

POT_TAG="${POT_TAG:-2.0.2}"       # must match the bgutil-ytdlp-pot-provider version in requirements.txt
DIR="$(pwd)/bgutil-pot"
if [ ! -f "$DIR/server/.built" ]; then
  rm -rf "$DIR"
  if git clone -q --depth 1 --branch "$POT_TAG" https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git "$DIR"; then
    cd "$DIR/server" || exit 0
    if command -v node >/dev/null 2>&1 && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 22 ]; then
      echo "[pot] building with Node $(node -v)"
      npm ci --no-audit --no-fund && npx tsc && touch .built && echo "[pot] ready (node)"
    else
      echo "[pot] no Node >= 22, using the Deno that pip installed"
      DENO="$(python -c 'import deno;print(deno.find_deno_bin())' 2>/dev/null || command -v deno)"
      if [ -n "${DENO:-}" ]; then
        "$DENO" install --allow-scripts=npm:canvas --frozen && touch .built && echo "[pot] ready (deno)"
      fi
    fi
  fi
fi
[ -f "$DIR/server/.built" ] || echo "[pot] token generator NOT installed (optional); continuing"
exit 0
