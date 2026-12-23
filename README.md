<p align="center"><img src="assets/logo.png" width="110" alt="SwiftGrab logo"></p>

# SwiftGrab — Download Manager

> Renamed from **Muse DM** in v1.7.0. Upgrading is seamless: the
> installer imports your old settings/token/history and removes
> the old Muse DM install, shortcuts and host registration.

A fast, clean download manager for files **and videos**, built in Python.
Paste a direct file link *or* a video page URL (YouTube, Pinterest,
Vimeo, Instagram, X, TikTok, and ~1,800 other sites via yt-dlp),
pick a quality, and download — no messy third-party downloader sites.

## Download & install (Windows)

👉 **[Download SwiftGrab-Setup.exe](https://github.com/Mukulydv42/swiftgrab/releases/latest/download/SwiftGrab-Setup.exe)**
(always the latest version, ~90 MB)

Install (2 minutes):

1. Run **SwiftGrab-Setup.exe**. If Windows shows a blue SmartScreen
   warning, click **More info → Run anyway** (the installer is
   unsigned — normal for indie apps).
2. After install, a guide page opens. Follow it to add the browser
   extension: turn on **Developer mode → Load unpacked** → select
   the extension folder it shows you. Works on Chrome, Edge and
   Brave. (The extension is inside the installer — no separate
   download.)
3. Restart your browser. Done — hover any video and click the
   **Download** button on it, pick a quality, and it downloads.

Updates are built in: SwiftGrab checks for new versions itself and
updates in one click, so you always have the newest version.

## Quick start from source (Windows — one click)

1. Unzip somewhere permanent (e.g. Documents) — **not** inside the zip.
2. Double-click **`SETUP.bat`**. It does everything: installs Python
   via winget if missing, installs yt-dlp, installs **ffmpeg**
   (needed to merge HD video+audio into one MP4), connects the
   browser extension to the app, makes the app start quietly at
   login, starts it, and verifies it is responding. No admin rights
   needed, safe to re-run.
3. A guide page opens for the one step Chrome reserves for you:
   **Developer mode → Load unpacked → the `extension` folder**
   (path shown with a Copy button). Restart Chrome. Done — hover any
   video and click **Download**.

## Share with friends

Double-click **`BUILD-INSTALLER.bat`** once on a Windows PC. It
installs whatever build tools are missing (Python, PyInstaller,
yt-dlp, pywebview, pystray, ffmpeg, Inno Setup), builds the app,
and produces **one file**:

    installer\Output\SwiftGrab-Setup.exe

Send friends that single file. Running it installs SwiftGrab:
app in the Start Menu + desktop shortcut (native window with
full download history, tray icon, engine auto-starts at login and
whenever the extension needs it), then a guide page walks them
through adding the browser extension (Chrome/Edge/Brave,
~30 seconds — browsers require that click from the user).
No Python needed on their side. Uninstall is clean (registry,
startup entry, shortcuts all removed).

Heads-up: the installer is unsigned, so Windows SmartScreen may
warn on first run — **More info → Run anyway**. Normal for indie
apps without a code-signing certificate.

The `.exe` can only be built on Windows (PyInstaller doesn't
cross-compile from Linux), which is why BUILD-INSTALLER.bat exists.
If a build step fails it says which one and logs everything to
`build-log.txt`; re-running is safe. Manual build details:
`installer/README-BUILD.md`.

Day to day, you never manage downloads in a browser tab: clicking
**Download** on a video opens the quality picker + live progress
as a popup on the video itself, and the SwiftGrab app window holds
the full manager/history.

### Manual / macOS / Linux

```bash
pip install yt-dlp        # needed for video sites; file downloads work without it
python3 app.py            # starts the app and opens its UI in your browser
bash host/install-macos-linux.sh   # one-time: extension auto-launch
```

The interface is a local web UI (Apple-style: frosted sidebar, large
title, segmented control, quality-picker sheet, automatic dark mode)
served at `http://127.0.0.1:8765`. With the extension set up (below)
you never start it by hand — it auto-launches in the background
(`--no-open`, single-instance) when a download needs it. Manual
`python3 app.py` still works and opens the UI.

Requirements: Python 3.10+. `ffmpeg` is required for full quality —
HD sites serve video and audio as separate streams and ffmpeg merges
them into one MP4 (and extracts MP3 audio). SETUP.bat installs it on
Windows; manually: `winget install Gyan.FFmpeg` /
`sudo apt install ffmpeg` / `brew install ffmpeg`. Without ffmpeg,
downloads still work but fall back to combined single-file formats
(quality capped, usually 720p on YouTube) and the UI says so.

## Features

**Files (segmented engine, stdlib only)**
- Multi-connection downloading: file split into up to 32 segments via
  HTTP Range requests, downloaded in parallel — faster on servers
  that throttle single connections.
- Pause / resume, including after closing the app (state + partial
  segments are kept next to the destination file).
- Queue with max simultaneous downloads; per-segment auto-retry.
- Live progress bars, speed, ETA, size.
- Automatic single-connection fallback when a server doesn't
  support ranges.

**Videos (yt-dlp)**
- 🎬 **Add Video**: paste a YouTube / Pinterest / etc. page URL →
  quality picker (2160p … 144p with size estimates, plus
  audio-only MP3) → downloads into the same queue with
  progress/speed/ETA, pause/resume/cancel.
- Add URL auto-detects video pages vs direct files.
- **Playlists**: paste a playlist link, pick one quality, and every
  video queues into a folder named after the playlist (up to 100).
- **MP3 with cover + tags**: audio-only downloads embed the video
  thumbnail and title/artist metadata.
- **Subtitles**: tick "Download subtitles" in the quality picker and
  choose a language; an .srt file is saved next to the video.
- **Instagram, X/Twitter, Reddit** (incl. v.redd.it / instagr.am
  short links) work through the same quality picker, with the
  browser-cookie retry if a site asks for a sign-in check.
- **yt-dlp auto-update**: weekly verified check (Settings → Updates)
  so site changes don't break downloads between SwiftGrab releases.
- Clear errors for unsupported or DRM-protected content.
- **Native 2K/4K + Premiere-safe 1080p**: 1440p/2160p download at
  native quality (AV1/VP9, codec shown in the label); 1080p and
  below prefer H.264 + AAC so Adobe Premiere Pro imports them with
  a video layer.
- **Converter** (v1.9.0): convert a downloaded video — or any file
  you Browse to — to H.264 MP4 (Premiere-safe), H.265 MP4 (smaller),
  ProRes MOV (editing master), VP9 WebM (web), or extract MP3/WAV
  audio. Only formats your ffmpeg can actually encode are shown.
  The converted file lands next to the original; the original is
  kept.

**Browser extension (Chrome / Edge) — extension-first**

Hover any playing video and a floating **Download** pill appears on it
(top-right, fades when you move away). Right-click menus and the
toolbar popup work too. You never open the app first:

- **Direct video/file links** (mp4, webm, zip, …) download right
  inside Chrome — no app involved at all.
- **Video pages** (YouTube, Pinterest, embedded players) are sent to
  the SwiftGrab engine, which **launches itself silently in the
  background**; you only see it when the quality picker needs you.

Why not pure-extension? Chrome's sandbox can't run a multi-connection
engine or yt-dlp, so YouTube-style extraction and segmented speed
need the small local app. The hybrid feels extension-only: one click,
no manual launching. (Quality picking happens in the app window for
now, not the popup.)

### One-time setup

Windows: just `SETUP.bat` (above). It registers the native-messaging
host, adds the Startup entry, and opens `setup-guide.html` with the
exact extension-folder path to load. Updating from an older version?
Remove the old SwiftGrab extension first, then Load unpacked again —
the extension ID is pinned (`fdgdbakgppalnmgbofebojpbbelajbfp`) so
auto-launch can find it.

macOS / Linux: load the `extension/` folder unpacked the same way,
then run `bash host/install-macos-linux.sh` once and restart the
browser.

## Files

| File | What |
|---|---|
| `app.py` | Local server: web UI + API + extension endpoint |
| `updater.py` | Built-in updater: manifest check, SHA-256 verify, staged apply, backup/rollback |
| `MAKE-RELEASE.py` / `.bat` | Build an update zip + manifest.json to publish |
| `ui.html` | Apple-style interface (light/dark, quality sheet) |
| `app_tkinter.py` | Previous tkinter GUI (kept as fallback) |
| `engine.py` | Segmented download engine (queue, pause/resume, retry) |
| `video.py` | yt-dlp integration (probe qualities, download, pause/resume) |
| `extension/` | Chrome/Edge MV3 extension (on-video button, context menus, popup) |
| `SETUP.bat` | One-click Windows setup (Python, yt-dlp, ffmpeg, host, startup, verify) |
| `setup-guide-template.html` | Extension guide page; SETUP fills in the real path |
| `installer/` | PyInstaller spec + Inno Setup script for SwiftGrab-Setup.exe |
| `host/` | Native-messaging host + one-time installers (auto-launch, login start) |
| `tests/test_live.py` | Live test: segmented vs single checksum, pause/resume, video |
| `tests/test_security.py` | Security regression tests (auth, traversal, SSRF, limits) |
| `tests/test_migration.py` | Muse DM -> SwiftGrab settings migration tests |
| `tests/test_updater.py` | Updater tests (manifest, hash, zip-slip, apply/rollback) |
| `tests/test_extension_update.js` | Extension self-reload logic tests (node) |
| `SECURITY-AUDIT.md` | 2026-12-18 audit + v1.5.0 fix status per finding |

## Updates (v1.6.0)

SwiftGrab updates **itself and the browser extension together** —
no more manual extension reloads. Settings → **Updates**:

- **Update source**: embedded official releases
  (`https://github.com/Mukulydv42/swiftgrab/releases/latest/download/manifest.json`),
  so installs update with zero setup. It is not shown in
  Settings and can't be changed or cleared there.
- **Check for updates** → release notes appear → **Download
  update** (SHA-256 verified, refused on mismatch) → **Install &
  restart**. Settings, history, your API token and downloads are
  preserved; the previous version is backed up in the install
  folder (`.backup-<version>-…`) and **Restore previous version**
  rolls back. Every step is logged to `update.log`.
- **Check automatically**: on by default, daily check;
  never installs by itself.
- **Install from file**: pick a `swiftgrab-update-*.zip` from disk
  instead of a URL (same allowlist/zip-slip protections).
- The **extension refreshes itself**: it compares its version
  with the app's (`/ping`) on startup, every 6 hours, and after
  any auth failure, and reloads from the updated folder — once
  per app version, so it can never reload-loop.

Only known app/extension files can be replaced by an update
package — `settings.json`, downloads and backups are never
touched, nothing in the package is executed during update, and
manifest/package URLs must be HTTPS (http only for localhost
testing). Whoever controls the embedded manifest URL controls
updates.

### Publishing a release (for the owner) — complete exe, auto-built

You never build the installer by hand. GitHub Actions
(`.github/workflows/release.yml`) compiles the **complete
`SwiftGrab-Setup.exe`** on a Windows runner and publishes the
release for you.

**One-time setup**

1. Create a GitHub repo (e.g. `swiftgrab`) and push this folder:
   `git init && git add . && git commit -m "SwiftGrab" &&
   git branch -M main && git remote add origin
   https://github.com/YOU/swiftgrab.git && git push -u origin main`
2. Nothing to configure in the app: the update source is embedded
   (`DEFAULT_UPDATE_URL` in `updater.py`, pointing at
   `Mukulydv42/swiftgrab` releases) and always resolves to the
   newest release. Forking? Change that one constant to your repo.

**Every release after that**

1. Bump the version in `engine.py` (`VERSION`),
   `extension/manifest.json` and `installer/swiftgrab.iss`
   (all three must match the tag).
2. Tag and push: `git tag v1.7.0 && git push origin v1.7.0`
   (or run the *Release* workflow manually from the Actions tab).
3. Wait a few minutes, then open the repo's **Releases** page and
   download **`SwiftGrab-Setup.exe`** — the complete installer,
   ready to send to friends. The release also carries
   `SwiftGrab-Setup.exe.sha256`, `swiftgrab-extension.zip`, the
   updater package `swiftgrab-update-<version>.zip` and
   `manifest.json`.
4. Existing installs pick the update up via Settings → Updates →
   Check → Download → Install & restart (extension included, no
   manual reload).

CI (`.github/workflows/ci.yml`) runs the security, updater,
migration, cookie and extension test suites on every push/PR.

Manual fallback: `BUILD-INSTALLER.bat` still builds the setup on
your own Windows PC, and `MAKE-RELEASE.bat --include-exe` builds
the updater package + manifest for upload anywhere over HTTPS.

Friends on v1.5.0 or older install the current setup once (the
updater arrives with it, source already embedded) and never
manually reload the extension again.


## Troubleshooting

- **"Installed without ffmpeg — max quality limited"** in the quality
  picker, or qualities stop at ~720p: ffmpeg is missing, so HD
  video+audio streams can't be merged. Fix: re-run `SETUP.bat`
  (Windows — it installs ffmpeg via winget), or
  `winget install Gyan.FFmpeg` / `brew install ffmpeg` /
  `sudo apt install ffmpeg`, then try the download again. No restart
  needed; the app re-checks for ffmpeg on every video.
- **"ERROR: You have requested merging of multiple formats but ffmpeg
  is not installed"** (older versions): same cause as above — update
  to v1.3.2+ and re-run SETUP.
- **Audio downloads as .m4a/.webm instead of MP3:** MP3 extraction
  needs ffmpeg; same fix as above.
- **"YouTube blocked this download (anti-bot check)" / 403:** YouTube
  is flagging your connection — very common on **VPN exit IPs**
  (turn the VPN off for YouTube and retry). SwiftGrab automatically
  retries with cookies from your browser (Settings → *Use browser
  cookies for blocked sites*, default Auto: Edge → Chrome → Brave →
  Firefox), so being **signed into YouTube in that browser** helps a
  lot. Cookies are read locally and never leave your computer. If it
  says it couldn't read a browser's cookies, close that browser and
  retry (it may be locking its cookie database). Also keep yt-dlp
  current: re-run SETUP, or `pip install -U yt-dlp`.
- **Private / age-restricted / login-walled videos** can't be
  downloaded unless your browser sign-in can see them and the cookie
  retry above kicks in; private videos shared with nobody never can.
- **Extension button says run one-time setup:** run `SETUP.bat` from
  the unzipped folder (not inside the zip), then restart Chrome.

## Limitations

- **No DRM bypass.** Netflix/Prime/Spotify-style protected content
  cannot be downloaded; the app says so plainly.
- Video extraction depends on yt-dlp; sites occasionally break until
  yt-dlp updates (`pip install -U yt-dlp`). Some sites (private/
  age-gated/login-walled videos) need cookies — not wired up here.
- No automatic browser download interception (normal Chrome
  downloads stay in Chrome), no scheduler, no site grabber/crawler,
  no dynamic segment rebalancing mid-download. DRM players
  (Netflix etc.) and some cross-origin iframe players won't show a
  usable button; use the popup/right-click on the page instead.
- Only download content you have the right to download; respect
  each site's terms and copyright.

## Security (v1.5.0, updater v1.6.0)

Full audit and per-finding fix status: `SECURITY-AUDIT.md`. In short:

- **Authenticated local API.** The app generates a per-install token
  (in `settings.json`) and requires it on every POST and on
  `/api/state`. The UI receives it same-origin; the extension gets
  it from the native-messaging host (only the pinned extension ID
  can ask). No CORS is granted, non-loopback `Host` headers are
  rejected (DNS-rebinding), POSTs must be JSON, and cross-site
  `Origin`s are refused — a website you visit cannot trigger
  downloads or read your history.
- **Filenames are sanitised** (percent-decode first, path components
  stripped, Windows reserved names defused) and asserted to stay
  inside the download folder — a crafted link cannot write into
  Startup or anywhere else.
- **Local/private targets blocked.** Downloads/probes to loopback,
  LAN, link-local, or credential-bearing URLs are refused, including
  via redirects. Settings → "Allow local-network downloads" is the
  explicit opt-in if you download from your own local server.
  (Note: if your DNS returns special-range answers for public sites,
  that toggle is also the workaround.)
- **Cookie retry is scoped** to known video sites (YouTube etc.);
  a 403 elsewhere never sends your browser cookies.
- **Supply chain:** pip dependencies are pinned
  (`requirements.txt`, SETUP/BUILD scripts), the ffmpeg download is
  verified against gyan.dev's published SHA-256 before bundling,
  and `BUILD-INSTALLER.bat` writes `SwiftGrab-Setup.exe.sha256` next
  to the installer — share that hash so friends can verify the file.
  The installer is still unsigned (SmartScreen "Run anyway"); a
  code-signing certificate is the only fix for that.
- **Upgrading from v1.4.0:** update the app **and reload the
  extension** (chrome://extensions → reload, or Load unpacked the
  new `extension` folder). The old extension has no token and the
  new app will refuse it (401). Your settings/history folder is
  kept; the token is generated on first run.

## Tests

```bash
python3 tests/test_security.py   # 67 checks, no network needed
python3 tests/test_updater.py    # 58 checks, localhost only
node tests/test_extension_update.js  # 14 checks
python3 tests/test_live.py
```

Verified 2026-12-18: 10 MiB range-capable file — 8-connection
download 3.3s vs 6.0s single; pause-at-25% then resume; all three
files SHA-256 identical. Video: YouTube quality probe OK (2160p→144p
listed); full video download verified end-to-end via Wikimedia
Commons (Big Buck Bunny, CC) — YouTube's CDN returned 403 from the
test server's datacenter IP, which is a known YouTube anti-bot
behaviour on server IPs, not an app bug.

UI redesign verified 2026-12-18: new web UI driven in a real
(Playwright/Chromium) browser — quality sheet opened from an
extension-style POST, Download clicked in-page, file (10 MiB,
8 connections) and video (Wikimedia Big Buck Bunny) both completed;
pause/resume/cancel/remove and settings exercised via the API;
light, dark, settings, and extension-popup screenshots in
`test-proof/ui-*.png`.

On-video button + auto-launch verified 2026-12-18 in headless
Chromium with the real extension loaded (pinned ID) and the native
host registered: two large videos got floating Download pills, a
160px video was ignored; clicking a direct webm downloaded inside
Chrome (complete, 1,192,745 bytes) with the app never running;
clicking a streaming-player page auto-launched the app via native
messaging, showed "Sent ✓", and the quality probe came back ready.
Screenshots: `test-proof/on-video-*.png`. Windows registry installer
is untested (no Windows machine here) — it follows Chrome's
documented HKCU NativeMessagingHosts layout.
