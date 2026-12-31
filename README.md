# Couchside — watch, talk and sketch together

**Couchside** is a YouTube-style player built for watching *with* people. It plays **any** YouTube content through the official embedded player (search, playlists, mixes, channels, queue, autoplay, miniplayer) and adds a room where friends watch in perfect sync and also **talk with their voice, turn on their cameras, share their screens, react with emoji and draw together on a shared whiteboard**. No accounts, no sign-in, no limits, nothing to install. A **Music** mode (YouTube Music) plays songs, albums and artists the same way, with a "Shuffle all" button on every artist page, a **Torrents** mode adds search, streaming and downloading of torrents (see below), and a **For you** feed learns what you like from what you watch and listen to.

A small Python backend (stdlib HTTP server + yt-dlp for metadata) powers it; the frontend is dependency-free ES modules.

> *Why "Couchside"?* It is the feeling of sitting on the same couch: the video in front of you, your friends right beside you. (Renaming is a handful of strings; see "Branding" below.)

**What you can paste into the search box:** video links (watch, youtu.be, shorts, live, embed, music.youtube.com, clips, `&t=` timestamps), playlist and mix links (`PL…`, `RD…`, `OLAK5uy…`), channel links (`/@handle`, `/channel/UC…`, `/c/`, `/user/`), a bare 11-character video ID, a `@handle`, or normal search text.

## Features
- Search with type (videos / playlists / channels / live / Shorts), date, duration and sort filters; infinite scroll; suggestions; recent searches
- Watch page: description with clickable timestamps and chapters, comments, speed control, up-next recommendations, theater mode
- Playlists and mixes with pagination (hundreds of items), shuffle, loop (off / all / one), private/deleted items filtered out
- Channel pages (Videos, Shorts, Live, Playlists) with banner and avatar
- Queue with drag-and-drop, play next, saved videos, watch history
- **Playlists from the queue**: press **Save as playlist** in the queue to keep the queue, or the list that is playing (an artist's **Shuffle all**, an album, a YouTube playlist), as a new playlist or add it to one you have. **Add to playlist** is also in every video's and song's ⋮ menu and on artist, album and playlist pages. Under **Playlists** in the sidebar you can merge playlists, drag to reorder, select many videos to copy, move or remove, sort, duplicate, rename and delete, with Undo
- Persistent player: keeps playing while you browse (floating miniplayer), Media Session / media keys
- **Miniplayer button + `i` shortcut** (like YouTube's): pop the video out into a draggable floating player from the watch page, snap it to any corner, and expand it back with one click or `i` again
- **Music mode (YouTube Music)**: search songs, albums, artists and playlists, open an artist and **shuffle everything they have made**, start a radio, save artists, and get a "Made for you" feed built from what you play. Songs play in the same player, queue, miniplayer and Watch Together rooms as videos. See "Music mode" below
- **For you feed**: a home tab that learns from what you play, save, queue and search, says why each video is there, and lets you say "Not interested" or "Don't recommend this channel". It stays on your device; see "The For you feed" below
- **Close button on the miniplayer** works like YouTube's: it stops the video or song, clears the player and the queue, and offers Undo (inside a room it only stops it for *you*, with a Rejoin button)
- **Torrent mode**: search torrent sites, open magnet links / `.torrent` files, then download, store and play them **on your own device** (the server stores nothing), alone or together
- **Lyrics in Music mode**: a **Song | Lyrics** switch on every song; time-synced lyrics that highlight and scroll with the music, tap a line to jump there
- **Phone friendly**: bottom-sheet panels (tap outside, swipe down, X or Escape to close), no sideways scrolling
- **Watch Together**: create or join a room and watch the same video in sync — play, pause, seek, speed, video changes, a shared queue, chat, host controls (lock/unlock, hand over host); the queue shows who added each video. No accounts, no limits on rooms or people
- **Games in every room** (key `g`): chess, Connect Four, Tic-Tac-Toe, Reversi, Checkers, Dots and Boxes, plus **Ludo, Business and Snakes and Ladders** for up to 6 players, all played on a shared board (server-checked rules, seats, resign / draw / rematch, series score), a one-tap **Lichess** game link for two players, a Chess.com launcher, and party-game links (skribbl.io, Gartic Phone, Codenames, playingcards.io). See "Games"
- **Play almost any link** (key `u`, or paste it in the search box): Spotify tracks / albums / playlists / podcasts, SoundCloud, Vimeo, Twitch, direct audio / video files and HLS streams, and any embeddable web page. They use the same player, queue and room sync as YouTube. See "Other links"
- **Voice, camera and screen sharing** in every room (peer-to-peer WebRTC, or a **LiveKit** relay server for strict networks, see "LiveKit voice"), with speaking indicators, device pickers and a full-size view of anybody's shared screen
- **Shared whiteboard** (pen, highlighter, eraser, line, arrow, rectangle, ellipse, text, colours, sizes, undo / redo, live cursors, save as PNG) and **emoji reactions**
- Friendly handling of unplayable videos (embedding disabled, removed, age-restricted) with auto-skip and "Watch on YouTube"
- Fallbacks: oEmbed metadata when yt-dlp is blocked; YouTube's own playlist player when a playlist can't be read
- Keyboard shortcuts (press `?`), dark/light theme, responsive layout, reduced-motion support
- Free-hosting friendly: wake-up overlay (with a tiny game) while a sleeping backend starts

## Watch Together
Click **Watch together** (top bar, or press `w`), pick a name and **Start a room**. Share the 6-character code or the invite link; anyone who opens it can join in a click — nothing to install, no sign-up.

- Everyone's player follows the room: pausing, seeking, changing speed or picking another video applies for all. Late joiners jump straight to the current moment.
- **Lock** (host only) limits playback control to the host; chat and adding to the shared queue stay open. If the host leaves, someone else is promoted automatically.
- Reloading the page rejoins your room; if the server restarts, the room is rebuilt from the connected clients.
- There are no user-facing limits (rooms, people, duration). Only technical safety nets exist: input sanitising and flood protection per connection; empty rooms are dropped after 6 hours; disconnected people are removed after a 25 s grace period.
- Rooms live in server memory (no database). Transport is Server-Sent Events + plain POSTs, so it works on free hosting such as Render without WebSockets.

### Voice, camera and screen sharing
A control bar appears at the bottom of the screen while you are in a room (same bar on phones):

| Button | What it does | Key |
|---|---|---|
| Microphone | Talk to the room. The mic is **off until you turn it on**, and fully released when you turn it off | `v` |
| Camera | Show your face; tiles appear at the top right, click one to enlarge | `c` |
| Screen | Share a tab, window or your whole screen (with sound where the browser supports it). Others get a "Watch" notice | |
| Reactions | 👍 ❤️ 😂 😮 👏 🔥 🎉 😢 float up on everybody's screen | |
| Whiteboard | Open the shared board | `b` |
| Settings | Pick microphone, camera and speakers, set the volume of others, see your input level | |

- **How it works:** audio and video go **directly between browsers** (WebRTC, a "mesh"); our server only relays tiny connection messages. That makes it free to run and private, but every sender uploads one copy per listener. Bitrate is shared automatically, and voice-only rooms stay light. It is comfortable for roughly **2–6 people with cameras**, and much larger rooms with only a few people on camera or screen (listening costs very little).
- **Echo:** wear headphones, especially when you share your screen with sound. Echo cancellation and noise suppression are on by default.
- **Privacy & permissions:** nothing is requested until you press a button; your browser then asks. If you blocked access earlier, allow it in the address bar's site settings. Voice, camera and screen need a **secure page** (`https://`, or `http://localhost`).
- **Browsers:** voice and camera work in current Chrome, Edge, Firefox and Safari, on phones too. **Screen sharing needs a computer**: phone browsers do not offer it, so the button is hidden there.
- **Strict networks (school, office, some mobile carriers, and a lot of home broadband and mobile data in some countries):** a direct connection is sometimes impossible and needs a relay (TURN) server. Public STUN servers are used by default, which works for many home networks, but **not all**. A symptom of a missing relay: both people see the other's "talking" light on their own screen, yet nobody hears anything. To make calls work everywhere, give the backend a TURN relay (Cloudflare and Metered have free tiers; see "Optional: TURN relay").
- **If someone can't hear you:** open the call settings (gear) and look at "Trouble hearing someone?". It shows, per person, whether the connection is direct or relayed and whether their voice is really arriving, and the **Reconnect audio** button rebuilds every connection. The app also notices a silent connection by itself, restarts it, and (with a relay configured) switches that person to the relay.
- Shortcuts `v`, `c`, `b` only work inside a room and never while typing.

### Whiteboard
Press **b** or the pencil button. Everyone in the room draws on the same 16:9 sheet at once and watches strokes appear live; people who join later (or reconnect) get the whole board.

- Tools (keys while the board is open): pen `p`, highlighter `h`, eraser `e`, line `l`, arrow `a`, rectangle `r`, ellipse `o`, text `t`; `[` and `]` change the brush size. 10 colours plus a colour picker.
- **Undo / redo** (`Ctrl/Cmd+Z`, `Ctrl/Cmd+Shift+Z`) only affect *your own* strokes. **Clear** empties the board for everybody and asks twice. **Save** downloads a PNG.
- You see everyone's pointer with their name. While the board is open the video keeps playing and the call bar stays available, so you can talk and sketch at the same time.
- The board is stored in the room on the server (no stroke limit), is deleted with the room, and survives a server restart as long as somebody stays connected. Works with mouse, touch and pen.

> **About picture-in-picture:** YouTube's embedded player lives in a cross-origin iframe, so browsers do not allow a true OS-level PiP window for it. The miniplayer is an in-page floating player that keeps playing while you browse the app.

## Search on cloud hosts: "Failed to extract any player response", HTTP 403

YouTube blocks most **datacenter IP addresses** (Render, Railway, Fly, AWS ...). On such hosts yt-dlp logs `Failed to extract any player response`, `HTTP Error 403` or "Sign in to confirm you're not a bot", and search details can fail. It is not a bug in the app. What the server now does by itself: it installs a JavaScript runtime (`deno`) plus yt-dlp's solver scripts (`yt-dlp[default]`), and tries several YouTube player clients one after the other before giving up. If YouTube still refuses, use one of these (most reliable first):

1. **Run Couchside on your own computer** (`python backend/server.py`) - a home connection is almost never blocked, and everything works therehine.
2. **Cookies** - on the host set `YT_COOKIES` to the contents of a Netscape `cookies.txt` exported from a *throwaway* Google account that is signed in to YouTube (use a browser extension such as "Get cookies.txt LOCALLY", export while on youtube.com, then paste the whole file as the value). Do not use your main account: automated use can get an account flagged.
3. **Residential proxy** - `YT_PROXY=http://user:pass@host:port`.
4. **PO token** (advanced) - `YT_PO_TOKEN` (e.g. `web.gvs+XXXX`) and `YT_VISITOR_DATA`, see the yt-dlp wiki "PO Token Guide".

After changing environment variables redeploy; the start-up log shows `js runtime for YouTube: deno` and `cookies: on` when they are active. Playback itself (the embedded player) keeps working either way; only search details, playlists and downloads depend on the server being allowed in.

### Automatic PO tokens (no environment variables needed)

`backend/build.sh` (used by `render.yaml` as the build command) installs the open-source **bgutil** token generator next to the server (`backend/bgutil-pot/`, built with Node 22+ if the host has it, otherwise with the Deno that pip installs). The `bgutil-ytdlp-pot-provider` yt-dlp plugin then asks it for a fresh YouTube "PO token" whenever yt-dlp needs one, so you do **not** have to copy tokens by hand. Check it in the start-up log (`YouTube PO tokens: auto`) or at `/api/dl/info` (`"po_token": "auto"`). Locally: `bash backend/build.sh` once (needs `git` and Node 22+ or Deno). If the build step cannot install it, the deploy still succeeds and the line reads `off`.

Be realistic: a PO token makes requests look more like a real browser, but it does **not** guarantee that YouTube accepts a datacenter IP. If searches still fail on Render, add `YT_COOKIES` or use your own computer.

## Install as an app (PWA) and background play

Couchside is an installable web app: on Android / desktop Chrome and Edge use **Install app** in the side menu (or the browser's install icon); on iPhone / iPad use Safari **Share -> Add to Home Screen**. It then opens full screen with its own icon, and the app shell loads even when offline (videos and search still need a connection).

**Background playback is best effort** - what the browser lets a web page do:
- **Android (Chrome / Edge / Samsung Internet) and desktop:** audio keeps going when you switch apps or lock the screen, with lock-screen / notification controls (play, pause, next, previous, seek). If the system pauses the page when it is hidden, Couchside resumes it. Your own pause is respected, and a pause never leaks into a Watch Together room.
- **Torrent video** (plain HTML5 video) switches to a real system picture-in-picture window when you leave the app, where the browser supports it.
- **YouTube video** is YouTube's embedded player in a cross-origin iframe; no browser lets a web page turn that into a system PiP window, and YouTube may stop it in the background on some devices. The in-app miniplayer works inside the app only.
- **iPhone / iPad:** iOS suspends the embedded YouTube player when the app is not on screen. Torrent video and audio can use native PiP; YouTube cannot.

Updates: the service worker (`frontend/sw.js`) uses network-first caching, so a redeploy shows up on the next open. Bump `VERSION` in `sw.js` if you ever need to force-clear caches.

## No YouTube downloads (torrents only)

Saving YouTube videos / songs to your device was removed: YouTube blocks datacenter IPs (cookies and proxies did not hold up), and its developer policies do not allow downloading through the embedded player. **Torrent** items still have **Save to device** (see below).

## Remembering where you were (persistence)

- **Songs and videos never silently restart.** A watchdog notices when YouTube's player starts over by itself (after minimising, restoring, switching tabs or apps) and puts it back where it was; deliberate seeks are never undone. Songs are remembered too.
- **Resume everywhere.** Every video and torrent has its own saved position, kept in the browser. It is written every few seconds while playing, on pause, after a seek, and when the tab is hidden or closed, so a reload, a crash or a phone killing the tab no longer restarts a video. Opening something again continues from where you stopped (a toast offers "Start over"); finished videos start from the beginning.
- **Progress bars** on thumbnails show how much you have watched. The torrent **Library** (sidebar) has *Continue*, *History*, *Saved* and *Saved to device* tabs.
- **Torrents survive reloads and restarts.** Each torrent's list, progress and files are kept by your browser (or in the folder you chose), so a reload, a closed tab or a server restart changes nothing: the torrent is still there, complete, and plays offline.
- **Backup & restore** (sidebar footer) saves history, saved items, playlists, queue, positions and settings to one JSON file and loads it back on any device. The browser is also asked to keep this data (persistent storage).

### Extra legal torrent sources
Search also covers **Public Domain Torrents** (films; .info with .com as fallback), **Arch Linux** and **Ubuntu** official images and **Academic Torrents** (datasets, course videos). Linux images and academic items appear only when non-video results are included. Their lists are cached for six hours and an older copy is used if the site stops answering. A source that takes too long is marked and left behind instead of delaying the results.

## Torrents: two engines with automatic fallback
Every torrent is tried on the engines in this order, and the next one takes over when the first cannot open it or finds no peers in time:
1. **The server engine** (`backend/torrent_server.py`, libtorrent). It joins the normal BitTorrent swarm (a browser cannot), downloads in playback order and streams over HTTP with seeking; formats a browser cannot play go through ffmpeg. It is on whenever `libtorrent` is installed (the Render build installs it from `requirements-optional.txt`) and `TORRENT_ENGINE` is not `off`. Limits: `TORRENT_MAX_GB`, `TORRENT_MAX_ACTIVE`, `TORRENT_IDLE_HOURS`; protect it with `TORRENT_KEY`. Render's free disk is small and temporary, so keep the limits low there.
2. **This browser** (WebTorrent, below): WebRTC peers and web seeds only.
Under **Transfers -> Engine** the person can choose *Automatic* (server first), *Server only*, or *This browser first* (server as the last resort). Magnet links may carry `x.pe=ip:port` peer hints; the server uses public addresses only (`TORRENT_ALLOW_LOCAL_PEERS=1` for a seedbox on your own network). Known limit: a `.zip` of several files is only offered for torrents held by the browser engine; for server torrents save files one by one.

## Torrents on your own device

Torrents run **inside your browser** (WebTorrent). The server never downloads, stores or streams a torrent: it only searches the index sites and, for a `.torrent` link, relays that one small file (a few KB, forgotten at once). Everything else - fetching pieces from other people, progress, speed, peers, the file list, storage, playback - is read from the client on your device.

- **Where it is stored.** By default in your browser's private storage (OPFS). On Chrome / Edge / Android Chrome you can instead **choose a folder** (*Transfers → Storage*): the files are then written there as they arrive, with the torrent's own folder structure, so any app can open them. *Protect from clean-up* asks the browser not to evict them.
- **Play** streams from the device: a service worker (`frontend/sw.js`, `/__bt/…` URLs) asks the page for exactly the bytes the `<video>` requests, so seeking works while it downloads and a finished torrent plays offline, with the original seeder long gone.
- **Download & keep** fetches everything and keeps it until you remove it. Torrents you only *watched* are cleaned up after a few days, or sooner when storage gets tight. **Save to device…** copies files to a place you pick (streamed with pause/resume and retry); **As .zip** builds one archive on the device.
- **Transfers** shows each torrent's state, percentage, speed, peers and size, with *Pause / Resume / Remove*, plus the storage panel.
- **Watch together** needs nothing special: everybody opens the same magnet and the members trade pieces with each other over WebRTC.
- Subtitles (`.srt`/`.vtt` in the torrent, or your own file). Formats the browser cannot decode (some HEVC/AC3 files) offer **Save to device** instead; there is no server-side converting any more, because the server has no copy of the file.

**What a browser can and cannot reach.** A web page can only talk to peers that speak **WebRTC** and to HTTP *web seeds*. It cannot open TCP/UDP connections or use the DHT, so it will not meet the ordinary desktop-client swarm of a typical torrent. Torrents that have WebRTC peers (anything seeded from a browser, WebTorrent Desktop, or a client with WebRTC trackers) and ones that carry web seeds (Internet Archive's do: they show a *Browser-friendly* badge) work well; many classic torrents show *No peers yet*. That is a browser rule, not something this app can change. Default WebRTC trackers are public ones; set `WEBTORRENT_TRACKERS` to use your own.

You are responsible for what you download; only open content you have the right to use.

| Variable (server) | Purpose |
|---|---|
| `TORRENT_KEY` | If set, the torrent search / relay API needs this key (use on public hosts) |
| `TORRENT_MIRRORS` | Override site mirrors, e.g. `1337x=https://a.example,https://b.example;tpb=https://apibay.org` |
| `WEBTORRENT_TRACKERS` | Comma separated `wss://` trackers handed to every browser (default: a public WebRTC list) |
| `STUN_URLS` | STUN servers the browser uses to find WebRTC routes (shared with calls, see "TURN relay") |

The old server-side engine settings (`TORRENT_DIR`, `TORRENT_MAX_GB`, `TORRENT_ENGINE`, ...) and `libtorrent` / ffmpeg are gone.

## Lyrics (Music mode)

Every song's page has a **Song | Lyrics** switch (also the lyrics button in the bar, or `y`). Lyrics replace the video area; the song keeps playing.

- **Finding the right song.** `backend/lyrics.py` cleans the YouTube title (drops "(Official Video)", "[4K]", "feat. ...", "| Movie"), reads "Artist - Title" titles, and makes up to four (artist, title) guesses. It asks **LRCLIB** (free, no key) with an exact signature that includes the duration, then a search, and **scores every candidate** on title similarity, artist similarity and length (rapidfuzz, with a built-in fallback). Anything below the threshold is rejected - wrong lyrics are worse than none. If LRCLIB has nothing good, the **`syncedlyrics`** library's provider chain is tried.
- **Synced display.** Timestamped (LRC) lyrics highlight the current line, scroll with it, and a tap on a line seeks the song there. A *-0.5s / +0.5s* nudge fixes lyrics that are slightly off, *A- / A+* changes the text size. Unsynced lyrics are shown as text; instrumentals and misses say so.
- Results are cached on the server (memory) and in your browser (so a song you opened once shows its lyrics instantly). On phones the player area grows taller while lyrics are open.
- `GET /api/music/lyrics?title=&artist=&album=&duration=` returns `{found, synced, lines:[{t,text}], plain:[…], instrumental, source, score}`. `LRCLIB_URL` points it at another LRCLIB instance.

## Run locally
```bash
pip install -r backend/requirements.txt
python backend/server.py          # http://localhost:8000 (serves the frontend too)
```
Open http://localhost:8000. Set `PORT` to change the port.

## Backend options (environment variables)
| Variable | Purpose |
|---|---|
| `PORT` | Listen port (default 8000) |
| `YT_COOKIES` / `YT_COOKIES_FILE` | Netscape `cookies.txt` content / path. Fixes "Sign in to confirm you're not a bot" on cloud IPs |
| `YT_PROXY` | Proxy URL for yt-dlp requests |
| `YT_MAX_CONCURRENCY` | Parallel yt-dlp jobs (default 3) |
| `YT_DEBUG` | Verbose server logging |
| `YT_HOME_WARM` | Set to `0` to skip pre-warming the home-page shelves at startup |
| `STUN_URLS` | Comma-separated STUN servers for calls (default: two public Google STUN servers) |
| `TURN_URLS` | Comma-separated TURN relay URLs, e.g. `turn:turn.example.com:3478,turns:turn.example.com:5349` (optional, see below) |
| `TURN_SECRET` | Shared secret of a coturn server using `use-auth-secret`; the backend hands out short-lived credentials (recommended) |
| `TURN_TTL` | Lifetime of those credentials in seconds (default 43200) |
| `TURN_USERNAME` + `TURN_CREDENTIAL` | Static TURN credentials, if you do not use `TURN_SECRET` |
| `CLOUDFLARE_TURN_KEY_ID` + `CLOUDFLARE_TURN_API_TOKEN` | Cloudflare Realtime TURN (free tier): the backend mints short-lived credentials for you |
| `METERED_DOMAIN` + `METERED_API_KEY` | Metered TURN (free tier): `METERED_DOMAIN` is like `yourapp.metered.live` |
| `LIVEKIT_URL` + `LIVEKIT_API_KEY` + `LIVEKIT_API_SECRET` | Switch room calls to a LiveKit server (LiveKit Cloud free tier, or your own). Set all three; the secret stays on the backend and only short-lived join tokens reach browsers. See "LiveKit voice" |
| `VOICE_ENGINE` | `auto` (default: LiveKit when configured, else peer-to-peer), `mesh` (force peer-to-peer) or `livekit` |
| `LIVEKIT_TOKEN_TTL` | Lifetime of a join token in seconds (default 21600) |
| `MUSIC_REGION` | Two-letter country for YouTube Music results and charts (default `US`; e.g. `IN`) |

> Playback itself goes through YouTube's embedded player and does not depend on the backend. If YouTube blocks your server's IP, search/metadata may degrade (the app falls back to oEmbed and YouTube's native playlist player) — set `YT_COOKIES` or `YT_PROXY` to restore full data.

## Music mode
Click the **Music** tab (top bar). No account or API key is needed: songs come from YouTube Music's public catalogue and play as ordinary YouTube videos in the same embedded player, so the queue, miniplayer, keyboard shortcuts, volume, speed and **Watch Together** rooms all work exactly as for videos.

- **Search** songs, albums, artists, playlists and videos, or paste a `music.youtube.com` / `youtube.com` link into the search box.
- **Artist pages:** top songs, albums, singles and EPs, videos, similar artists. **Shuffle all** fetches the artist's complete song list, shuffles it and plays it in the miniplayer, so you can keep browsing. **Play**, **Radio**, **Add to queue**, **Save artist** and **Watch together** sit next to it.
- **Albums and playlists** play as a whole and can be shuffled or queued.
- **Made for you:** the music feed uses the artists you actually listen to (30+ seconds counts, finishing a song counts more, skipping within seconds counts against). It mixes top songs of your artists, songs by similar artists, radios of what you played lately, and a few exploration picks, at most three songs per artist and never two in a row, and every card says why ("Because you listen to X", "Fans of X also like this", "More like...", "Popular right now"). **Not interested** and **Don't recommend this artist** are permanent (with Undo). With no history yet it shows what is popular. The taste profile lives only in this browser (`ytp.taste`); the server gets a short summary, answers and keeps only a short cache.
- **If YouTube Music is unreachable** the app degrades to plain YouTube search and the artist's YouTube channel, and says so on the page.
- Set `MUSIC_REGION` for your country's charts.

**Limits:** YouTube Music has no official public API. The server talks to the same web endpoints the YouTube Music site uses, so Google can change them; the parsers are tolerant and fall back to YouTube, but were tested against recorded-structure stand-ins, not the live service. Songs that YouTube blocks from embedding cannot play in the miniplayer.

## `.env` file
`.env.example` lists EVERY setting with what it fixes and the order the app tries things in. Copy it to `.env` locally; on Render use *Environment -> Add from .env*.
For local runs the server also reads a `.env` file (`<project>/.env` or `backend/.env`, `KEY=value` lines). Real environment variables win over it. Do not commit it.

## The For you feed
The **For you** tab on the home page is a feed picked from your own habits:

- **What it learns from:** videos you watch for 15+ seconds (more if you finish them), things you save or queue, your searches, and, in Music mode, the artists you listen to (see "Music mode"). Watching for only a few seconds counts as a small "no". **Not interested** and **Don't recommend this channel** are strong and permanent. Everything fades with a 30-day half-life, so it follows what you like *now*.
- **Where the candidates come from:** the newest uploads of channels you watch (public RSS), YouTube's related videos for what you watched lately, and searches for the words you keep coming back to. Every card says why it is there ("New from…", "Because you watched…", "Because you like…"), and about every seventh card is deliberately something different.
- **Privacy:** your taste profile is stored only in this browser (`ytp.taste`). The server receives a short summary (top channels and words, a few recent videos) to find and rank candidates, answers, and keeps nothing except a five-minute cache. **Personalise** switches learning and the feed off, **Reset taste** forgets everything.
- New visitors with nothing watched yet pick a few interests; people who already have a watch history start with a feed built from it.

## Optional: TURN relay (for calls on strict networks)
Voice/video normally flows directly between browsers. On some networks (corporate firewalls, symmetric NAT, a few mobile carriers) that is impossible, and a **TURN** server relays the media instead. You only need this if some friends can see the call controls but cannot hear or see each other.

1. Run a TURN server, for example [coturn](https://github.com/coturn/coturn) on a small VPS, or use a TURN provider (many have a free tier).
2. With coturn, set `use-auth-secret` and `static-auth-secret=<long random string>` in `turnserver.conf`, then give the backend `TURN_URLS=turn:your.host:3478?transport=udp,turns:your.host:5349?transport=tcp` and `TURN_SECRET=<the same string>`. With a provider, use `TURN_URLS`, `TURN_USERNAME` and `TURN_CREDENTIAL` instead.
3. Done: `GET /api/room/ice` now includes the relay and clients use it only when a direct path fails. Relayed media uses the TURN server's bandwidth.

**The easiest way (no server to run):** use a hosted TURN with a free tier and give the backend its keys. They are exchanged for short-lived credentials on every request, so nothing secret reaches the browser.
- **Cloudflare Realtime TURN:** in the Cloudflare dashboard open *Realtime → TURN*, create a TURN key, then set `CLOUDFLARE_TURN_KEY_ID` and `CLOUDFLARE_TURN_API_TOKEN` on the backend (on Render: the backend service's *Environment* tab).
- **Metered:** create an app at metered.ca and set `METERED_DOMAIN` (e.g. `yourapp.metered.live`) and `METERED_API_KEY`.

After a redeploy, open `/api/room/ice` on your backend: it should list a `turn:`/`turns:` server and `"relay": true`. With a relay available, the app switches a person to it automatically when a direct connection will not carry audio.

## LiveKit voice (the reliable fix for "I can't hear you")
By default calls go straight between browsers (mesh WebRTC) and use TURN as a fallback. A TURN relay that is shared, static or flaky is the usual reason friends see each other's "talking" light but hear nothing. **LiveKit** replaces the mesh with a server (an SFU): everybody connects once, outwards, over TLS / TCP 443 if they must, which works from almost every network, and it also uses far less upload with more than three people.

1. Create a free project at [livekit.io](https://livekit.io) (LiveKit Cloud) or run your own LiveKit server. Copy its WebSocket URL (`wss://<project>.livekit.cloud`), an API key and its secret.
2. On the backend (Render: the API service's *Environment* tab) set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`. Redeploy.
3. Check `GET /api/room/ice` on your backend: the response contains a `voice` object with `"engine": "livekit"` (no key or secret is shown). Everyone in a room then uses LiveKit automatically; no frontend setting is needed. Remove the variables, or set `VOICE_ENGINE=mesh`, to go back.
4. In a room open the call settings and press **Test my connection**: it reports whether your network can reach the call server and which path it took.

The browser library is vendored in `frontend/assets/vendor/livekit-client.umd.js` (Apache-2.0), so no CDN is involved. **Cloudflare** also works, as TURN for the peer-to-peer mode (`CLOUDFLARE_TURN_KEY_ID` + `CLOUDFLARE_TURN_API_TOKEN`, see above); Cloudflare's SFU is not used. Camera and screen sharing travel through LiveKit as well.

## Games
Press `g` in a room (or the gamepad button in the call dock). **Bots:** while nobody is playing, anyone at the table can fill an empty seat with an easy, medium or hard computer player, or remove one. Easy plays randomly (Business: cautious); medium looks one move ahead; hard searches several moves within about a second per turn. Bots play every game, take their turns on their own, and a game with only bots left closes. Bots accept trades in Business and never propose them. Snakes and Ladders is pure dice, so its bots only roll. Chess, Connect Four, Tic-Tac-Toe and Reversi run on the server, which checks every move; the lobby shows the open seats and anyone can spectate. The first two to sit play; leaving a running game resigns it; a rematch swaps colours and keeps the series score. A game survives a backend restart while someone stays connected.
- **Party games for the whole room** (`backend/social.py`, `backend/words.py`; `frontend/assets/js/socialgames.js`, `drawpad.js`):
  - *Draw and Guess* (like skribbl.io): 2-12 players, 40-180 s a turn, live drawing with fill and undo, letter hints, points for speed. People can join a running game.
  - *Dumb Charades*: the actor's call camera fills the stage; without a camera, emoji clues and signs. Hindi, Bengali and English films, actions, or your own words. Answers said aloud can be awarded.
  - *Last Card* (UNO-style rules, own design): 2-8 players or bots, optional piling up of +2 / +4, "Last card!" and catching.
  - *Word Agents* (Codenames-style): 4-12 players in two teams.
  - *Sketch Phone* (Gartic Phone-style): 3-12 players write, draw and describe in turn, then open the books together.
  - *Imposter*: 3-12 players; one does not know the word.
  - **Words:** about 700 hand-picked words plus generators for some 20,000 word mixes and 57,000 sentences, without any download; the host can add up to 300 own words. A room does not get a word twice until its list is used up.
  - **Secrets:** hidden words and hands are never sent to other browsers. For the same reason a party game cannot be brought back when the server restarts in the middle of it (board games can).
- **Screens:** the board takes the room that is left on any screen, from a 320 px phone to a desktop. On tall screens the players sit above and below it, on wide ones beside it; on a phone held sideways the call dock moves under the side panel. Pieces can be tapped or dragged, moves are animated (not when the device asks for reduced motion), *Rules* explains each game, and giving up a game asks first.
- **Keys:** arrow keys move over the squares, space rolls the dice or ends the turn, Esc puts away what is on top and then closes the games.
- **Files:** `games.js` (sheet, lobby, two-player boards), `partygames.js` (Ludo, Snakes and Ladders, Business), `gameart.js` (pieces, dice, pictures, motion), `games.css`.
- **Lichess:** *Create a Lichess game* calls Lichess's open-challenge API (no account needed) and gives a white link and a black link; send them to the room with one tap. Both players open their own link.
- **Chess.com** has no public API for creating games, so the app only opens its play page; share the game link in chat (links in chat are clickable).
- Party games (skribbl.io, Gartic Phone, Codenames, playingcards.io) open in a new tab; paste the room link they give you into the chat.
- **Checkers and Dots and Boxes** are two-player games like the others (forced captures, multi-jumps and kings; 5x5 boxes, closing a box gives another turn).
- **Table games for 2 to 6 people: Ludo, Business and Snakes and Ladders.** Everyone picks a colour, the first person at the table starts, the server rolls the dice and referees (it sends the legal moves, so a client cannot cheat). Leaving a running game drops you out of it; the rest carry on.
  - *Ludo*: 2-4 players, 6 to leave home, capture, safe stars, extra turn on 6/capture/home, three sixes lose the turn, exact roll to finish.
  - *Business* (a Monopoly-style game with original Indian city names, no Hasbro branding): 40 squares, rents, full-set double rent, houses and hotels with even building, mortgages, jail, luck cards, debts and bankruptcy, **trading by offer** (cash and properties). **No auctions**, and the rules are simplified. Because a long game can go on forever, everybody can vote to end it and the richest player wins.
  - *Snakes and Ladders*: 2-4 players, exact roll to reach 100, a 6 rolls again.
- **Other websites with multiplayer games** (Gamezop Ludo, Foony, CrazyGames "with friends") are linked from the lobby. They open in their own tab: they cannot be embedded in a room and kept in sync, and most need a partner sign-up. Playing there means sharing their invite link in the chat.

## Free movies, music and old games (Internet Archive), and browser games
In the *Play a link* dialog (key `u`) press **Browse free movies, music and games**. It searches the Internet Archive's own public-domain and openly shared collections (no key, no account), plays the best browser-playable file in the shared player (an album becomes a playlist) and keeps it in sync for the whole room. Items that are only for borrowing are refused; emulated old games open in the Archive's embed page (use screen share in a call to play them together). Pasting any `archive.org/details/...` link does the same. The **Browser games** tab links itch.io (free, multiplayer, local multiplayer, .io), Gamezop, Foony and CrazyGames, and can open a pasted game link for the whole room (pages that allow framing open inside the player; others get an "open together" card). Server side: `backend/archive.py`, `/api/archive/search`, `/api/archive/item`.
Not included on purpose: link directories that index pirated downloads (such as modlist.in). Couchside will not search or download from them.

## Other links
Paste any link in the search box, or press `u`. Spotify, SoundCloud, Vimeo, Twitch, direct audio / video files, HLS (`.m3u8`) streams and embeddable web pages open in the same player; queue them, share them in a room and everybody plays them in sync (the host's play, pause and seeking are mirrored).
- **Spotify (no Premium needed):** a pasted Spotify track, album or playlist is converted into the same songs on YouTube Music and played in full in the normal player, so it works for everybody in a room. The first songs start within seconds, the rest of a playlist (however long it is) is found in the background; songs YouTube Music does not have are skipped and counted. The server reads the song list through Spotify's Web API when `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` are set, and otherwise from the link's public embed page (no key needed). Spotify's Web API only returns the songs of playlists the account owns or collaborates on, so for other people's playlists the server gets the embed page, which lists only the first songs (about 100). The app then says how many songs the playlist really has and that only those were loaded. Server logs show when the Web API refused a playlist. Podcasts and artist pages have no YouTube Music version and open in Spotify's own player (30-second previews unless Premium). A selector in the *Play a link* dialog switches back to Spotify's player. Matching is by title, artist and length, so now and then it picks a different recording.
- **Web pages** can only be shown (many sites forbid embedding) and cannot be time-synced; they are opened for everyone, with an "open in a new tab" fallback.
- Links are fetched by the server with SSRF protection (no private addresses). New keys: `g` games, `u` open link.

## Deploy (Render)
`render.yaml` defines a Python web service named `couchside-watch-party-api` (`backend/`) and a static site named `couchside-watch-party` (`frontend/`), so the site lives at `https://couchside-watch-party.onrender.com` with an SPA rewrite so deep links like `/watch?v=…` work. The frontend finds the backend automatically (override: `?api=https://your-backend` in the URL, or `localStorage["ytp.api"]``).

## API
`/api/ping` `/api/health` `/api/search` `/api/suggest` `/api/video` `/api/playlist` `/api/channel` `/api/related` `/api/comments` `/api/resolve` `/api/oembed`

Music: `GET /api/music/status` `search` `home` `new` `artist` `songs` `album` `playlist` `radio` `lyrics`; `POST /api/music/foryou` (music taste summary). For you: `POST /api/foryou` with `{profile, limit}` (the taste summary; returns ranked videos with a `reason` each).

Home: `GET /api/home?topic=…` (warm shelves). `GET /api/feed?channels=UC…` (public channel RSS, merged newest first).

Torrents (search and relay only; the torrents themselves run in the browser): `GET /api/torrent/status` `search` `resolve` `metafile?url=`.

Watch Together: `GET /api/room/info` `GET /api/room/time` `GET /api/room/ice` `GET /api/room/stream` (SSE) and `POST /api/room/create` `/join` `/event` `/leave`.
Room events (`POST /api/room/event`): `play` `pause` `seek` `rate` `load` `ended`, queue operations, `chat` `rename` `host` `lock` and, for calls and the board, `media` (who has mic / camera / screen on), `rtc` (offer / answer / ICE relayed to one member), `react` and `draw` (`begin` `pts` `end` `add` `remove` `clear` `cursor`).

## Tests
```bash
python -I -m unittest discover -s backend/tests      # backend (uses a fake yt-dlp, no network)
python backend/tests/dev_mock_server.py 8765          # run the real server against fake data
python e2e/run_e2e.py                                 # browser end-to-end suite (Playwright + Chrome, stubbed YouTube API)
python e2e/run_torrent_e2e.py                         # in-browser torrents (needs ffmpeg, node and `cd e2e && npm i bittorrent-tracker`; a browser page seeds, a local WebRTC tracker connects)
python e2e/run_lyrics_e2e.py                          # lyrics: Song | Lyrics switch, synced highlight, click-to-seek, phone layout (stubbed lyrics API)
python e2e/run_music_e2e.py                           # Music mode (mocked YouTube Music): search, artist Shuffle all, albums, rooms, fallbacks
python e2e/run_feed_e2e.py                            # the For you feed: learning, reasons, not interested, reset, the music "Made for you" feed
python e2e/run_discover_e2e.py                        # Internet Archive, browser-game links, torrent engine order + fallback + a real swarm through the server engine
python e2e/run_party_e2e.py                           # table games: Ludo (3 people), Snakes and Ladders, Business, Checkers, Dots and Boxes
python e2e/run_call_e2e.py                            # calls + whiteboard suite (Chrome's fake camera/microphone, a generated screen share)
python e2e/run_playlists_e2e.py                       # playlists made from the queue: save, add, play, edit, undo, reload, two tabs, rooms, phone layout
python e2e/run_v3_e2e.py                              # resume after reload, torrent controls, library, zip / save-to-device, phone layout
```
The first e2e suite drives several browsers through a miniplayer and a multi-person room (sync, queue, lock, host handover, reload, server restart, mobile). The second one runs real WebRTC calls between browsers: two-way voice, camera on/off and renegotiation, screen share, reactions, settings, a reload mid-call, late joiners, every whiteboard tool, undo/redo, clear, PNG export, and a phone layout.
`backend/tests/parse_cases.json` is shared by the Python and JavaScript URL parsers to keep them in sync.

## Branding
The name appears in `frontend/index.html` (title, meta tags, header logo), `frontend/favicon.svg`, and the page titles set in `main.js`, `views.js`, and `controls.js`. The accent colour is `--accent` in `frontend/assets/style.css`. Storage keys keep their old `ytp.*` prefix on purpose, so people's saved videos, history and settings survive the rename.

## Known limits
- YouTube Music's web endpoints are unofficial and were reachable only through stand-ins during development; if search or artist pages ever stop working the app falls back to plain YouTube.
- Calls need a TURN relay (or LiveKit, see above) to be reliable on strict NATs / corporate firewalls (see above); the app retries, restarts ICE and adapts bitrate on bad links, but no software can relay media without one.
- Torrent-site scraping depends on those sites being reachable from your server and on their markup; use `TORRENT_MIRRORS` when one is blocked.
- In-browser torrents only reach WebRTC peers and web seeds (see "Torrents on your own device"); many torrents listed by the index sites have none.
- Lyrics come from LRCLIB and the `syncedlyrics` providers; coverage varies by language and song, and a few tracks will have none. The server needs outbound access to lrclib.net.
- Calls are a peer-to-peer mesh (see above): great for friends, not for webinars. For a very large audience, only a few people should turn on cameras or share a screen.
- Rooms, chat and the whiteboard live in server memory: a restart is survived while someone stays connected, but a room with nobody in it is gone.
- The embedded YouTube player cannot be captured or shared as a stream (YouTube forbids it); everybody plays the video themselves, in sync, which is also what keeps quality high.
