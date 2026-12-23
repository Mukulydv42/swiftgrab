#!/usr/bin/env python3
"""
SwiftGrab — IDM-style download manager with an Apple-style web UI.

Run:  SwiftGrab.exe / python3 app.py
        Opens the native app window (pywebview/WebView2 on Windows)
        with the full download manager + history. Engine runs
        in-process; closing the window minimises to the tray (or
        hides it) and downloads keep going. Reopening the app, or
        "Open SwiftGrab app" in the extension popup, brings it back.
      python3 app.py --no-open
        Engine only, no window (extension auto-launch, autostart).
      python3 app.py --browser
        Force the old behaviour: UI in a browser tab. Also the
        automatic fallback if pywebview/WebView2 is unavailable.

The app serves its interface at http://127.0.0.1:8765 and listens on the
same port for the companion browser extension:
    POST /add   {"url": "https://.../file.zip", "type": "auto"|"video",
                 "filename": "optional"}
    GET  /ping  -> {"app": "SwiftGrab", "ok": true}

UI API (used by ui.html):
    GET  /api/state                     downloads + pending probes + settings
    POST /api/add      {url, force_video}
    POST /api/pick     {probe_id, option}   start video at chosen quality
    POST /api/dismiss  {probe_id}
    POST /api/action   {id, action}     pause|resume|cancel|remove
    POST /api/settings {download_dir?, segments?, max_concurrent?,
                        update_auto_check?}
    POST /api/open-folder
    POST /api/convert          {path, preset}  start ffmpeg convert
    POST /api/convert/browse   native file picker for converter
    POST /api/convert/action   {id, action}    cancel|remove
    POST /api/show                      reveal the app window
    POST /api/update/check              fetch manifest, compare
    POST /api/update/download           download+verify+stage package
    POST /api/update/local              raw update .zip body -> stage
    POST /api/update/apply              backup, replace, restart
    POST /api/update/rollback           restore last backup, restart

Security (v1.5.0, audit H1/M1): every POST and /api/state require the
per-install token (settings.json "api_token", header X-SwiftGrab-Token).
The UI gets it same-origin (injected into ui.html); the extension
gets it from the native-messaging host, which reads settings.json.
No CORS headers are sent, Host must be loopback (anti DNS-rebinding),
POSTs must be application/json, and cross-site Origins are rejected —
a visited website cannot drive the local API.

Updater (v1.6.0, updater.py): manifest URL defaults to the
official GitHub Releases source (Settings can override, or clear
it to go idle), SHA-256-verified package, allowlisted replacement,
settings/token preserved, backup + rollback, extension reloads
itself when /ping reports a newer app. See README "Updates".
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import tempfile
import time
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from engine import (VERSION, BlockedURLError, DownloadManager, human_size,
                    human_time, validate_public_url)
from updater import (DEFAULT_UPDATE_URL, MAX_PACKAGE_BYTES, UpdateError,
                     apply_staged,
                     audit_log, check_manifest, download_package,
                     fetch_manifest, is_newer, latest_backup, rollback,
                     sha256_file, stage_package)
from video import (CONVERT_INPUT_EXTS, COOKIE_SETTINGS, HAVE_YTDLP,
                   ConvertJob, VideoDownload, VideoProbeError,
                   convert_presets, ffmpeg_path, is_video_page,
                   probe_video, set_cookie_browser)

PORT = 8765
MAX_BODY = 64 * 1024        # request-body cap (audit M6)
MAX_QUEUE = 100             # queued+active downloads cap
MAX_PROBES = 10             # pending video probes cap
EXTENSION_ID = "fdgdbakgppalnmgbofebojpbbelajbfp"
# Host header hostname must be loopback (any port): a rebinding
# site arrives with its own domain in Host and is rejected.
ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "[::1]"}
ALLOWED_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}",
                   f"chrome-extension://{EXTENSION_ID}"}
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
# Bundled data (ui.html, assets/) lives in PyInstaller's one-file
# extraction dir (sys._MEIPASS) in frozen builds - NOT reliably next
# to __file__, which broke the UI after the v1.8.0 update
# ("ui.html missing"). The installer/updater also place ui.html next
# to SwiftGrab.exe, so that is the fallback. Settings must NOT go in
# the extraction dir (temp, wiped on exit) - frozen builds keep them
# next to SwiftGrab.exe in the per-user install folder.
HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    INSTALL_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    INSTALL_DIR = HERE
SETTINGS_FILE = os.path.join(INSTALL_DIR, "settings.json")


def resource_path(*parts: str) -> str | None:
    """First existing path for a bundled file, or None.

    Order: PyInstaller extraction dir, install folder (installer /
    updater copies), source folder. Never raises."""
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(meipass)
    roots += [INSTALL_DIR, HERE]
    seen = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        cand = os.path.join(root, *parts)
        if os.path.isfile(cand):
            return cand
    return None


_RESOURCE_CACHE: dict[str, bytes] = {}


def resource_bytes(*parts: str) -> bytes:
    """Bundled file bytes, cached after first read so a cleaned-up
    PyInstaller temp dir can never break a running engine."""
    key = "/".join(parts)
    if key not in _RESOURCE_CACHE:
        path = resource_path(*parts)
        if path is None:
            raise OSError(f"{key} not found")
        with open(path, "rb") as fh:
            _RESOURCE_CACHE[key] = fh.read()
    return _RESOURCE_CACHE[key]

# ---------------------------------------------------------------- migration
# SwiftGrab was "Muse DM" up to v1.6.0. On first run with no settings
# of our own, import the old install's settings.json (token, history,
# preferences, update source) so the rename is a seamless upgrade.
LEGACY_APP_NAMES = ("MuseDM", "Muse DM")


def legacy_settings_candidates(settings_file: str) -> list[str]:
    """Where a pre-rename install may have left settings.json."""
    here = os.path.dirname(os.path.abspath(settings_file))
    parent = os.path.dirname(here)
    cands = [os.path.join(parent, name, "settings.json")
             for name in LEGACY_APP_NAMES]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands += [os.path.join(local, "Programs", name, "settings.json")
                  for name in LEGACY_APP_NAMES]
    home = os.path.expanduser("~")
    cands += [os.path.join(home, ".local", "share", name, "settings.json")
              for name in LEGACY_APP_NAMES]
    seen, out = set(), []
    for c in cands:
        c = os.path.abspath(c)
        if c != os.path.abspath(settings_file) and c not in seen:
            seen.add(c); out.append(c)
    return out


def migrate_legacy_settings(settings_file: str) -> bool:
    """Copy legacy settings.json into place if we have none yet.
    Never overwrites existing SwiftGrab settings. Returns True if
    an import happened."""
    try:
        if os.path.getsize(settings_file) > 2:
            return False  # already have settings of our own
    except OSError:
        pass
    for cand in legacy_settings_candidates(settings_file):
        try:
            with open(cand, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict) or not data:
                continue
            os.makedirs(os.path.dirname(
                os.path.abspath(settings_file)), exist_ok=True)
            tmp = settings_file + ".migrating"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, settings_file)
            return True
        except (OSError, ValueError):
            continue
    return False



def validate_download_dir(path: str) -> str:
    """Normalise a user-chosen download folder, rejecting sensitive
    locations (audit H3): filesystem roots, Windows/system folders,
    and the Startup folder (persistence). Raises ValueError."""
    expanded = os.path.expanduser(str(path or "").strip())
    if not expanded:
        raise ValueError("Download folder is empty.")
    full = os.path.abspath(expanded)
    root = os.path.abspath(os.sep)
    if full == root or os.path.dirname(full) == full:
        raise ValueError("Choose a folder, not a drive root.")
    low = full.replace("/", "\\").lower()
    blocked_bits = ("\\windows", "\\program files", "\\programdata",
                    "\\system volume information", "\\$recycle.bin",
                    "\\start menu\\programs\\startup")
    if os.name == "nt" and any(bit in low for bit in blocked_bits):
        raise ValueError("That folder is a system location; "
                         "choose a normal folder instead.")
    if os.name != "nt" and full.split(os.sep)[1:2] and \
            full.split(os.sep)[1] in ("etc", "usr", "bin", "sbin",
                                      "boot", "proc", "sys", "dev"):
        raise ValueError("That folder is a system location; "
                         "choose a normal folder instead.")
    return full


class SwiftGrab:
    """Owns the download queue, settings, and pending video probes."""

    def __init__(self, settings_file: str = SETTINGS_FILE) -> None:
        self.manager = DownloadManager(max_concurrent=3)
        self.download_dir = DEFAULT_DIR
        self.segments = 8
        # auto|edge|chrome|brave|firefox|off — cookie retry for
        # anti-bot-blocked video sites (see video.py).
        self.cookie_browser = "auto"
        # Explicit opt-in only: allow loopback/LAN download targets
        # (audit H3 override; also used by the test suite).
        self.allow_private_urls = False
        # Updater (v1.6.0): always the embedded official release
        # source. Not user-configurable (v1.7.4) so the update
        # link can't be accidentally cleared or changed.
        self.update_url = DEFAULT_UPDATE_URL
        self.update_auto_check = True
        self.ytdlp_auto_update = True
        self._update = {"status": "idle", "message": "",
                        "available": None, "staged": None,
                        "last_checked": None, "error": None}
        self._staged_dir = None
        self._manifest = None
        self.restart_args: list[str] = []   # set by main()
        self.api_token = ""
        self._settings_file = settings_file
        migrate_legacy_settings(settings_file)
        self._raw_settings: dict = {}
        self.window = None          # pywebview window, when shown
        self._load_settings()
        self._ensure_token()
        # probe_id -> {id, url, status: probing|ready|error, info, error}
        self.pending: dict[str, dict] = {}
        self.convert_jobs: list[ConvertJob] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------ settings
    def _load_settings(self) -> None:
        try:
            with open(self._settings_file, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        self._raw_settings = data if isinstance(data, dict) else {}
        data = self._raw_settings
        if data.get("download_dir"):
            try:
                self.download_dir = validate_download_dir(
                    str(data["download_dir"]))
            except ValueError:
                self.download_dir = DEFAULT_DIR
        if data.get("segments"):
            self.segments = max(1, min(32, int(data["segments"])))
        if data.get("max_concurrent"):
            self.manager.max_concurrent = max(
                1, min(10, int(data["max_concurrent"])))
        self.cookie_browser = set_cookie_browser(
            data.get("cookie_browser", "auto"))
        self.allow_private_urls = bool(data.get("allow_private_urls"))
        # Stored update_url/update_url_cleared from older versions
        # are ignored (and dropped on next save): the embedded
        # official source always wins.
        self.update_url = DEFAULT_UPDATE_URL
        data.pop("update_url", None)
        data.pop("update_url_cleared", None)
        self.update_auto_check = data.get("update_auto_check", True) \
            is not False
        self.ytdlp_auto_update = data.get("ytdlp_auto_update", True) \
            is not False
        self._update["last_checked"] = data.get("update_last_checked")
        avail = data.get("update_available")
        if isinstance(avail, dict) and avail.get("version") and \
                is_newer(str(avail["version"]), VERSION):
            self._update["available"] = {
                "version": str(avail["version"]),
                "notes": str(avail.get("notes", ""))[:8000]}
            self._update["status"] = "available"
            self._update["message"] = \
                f"Version {avail['version']} is available."
        token = data.get("api_token")
        self.api_token = token if isinstance(token, str) \
            and len(token) >= 32 else ""

    def _ensure_token(self) -> None:
        """Per-install API token (audit H1), generated once and kept
        in settings.json. The native host reads it from there to hand
        to the extension; it is never exposed via /api/state."""
        if not self.api_token:
            self.api_token = secrets.token_urlsafe(32)
            self._raw_settings["api_token"] = self.api_token
            self._save_settings()

    def _save_settings(self) -> None:
        merged = {**self._raw_settings, **self.settings()}
        self._raw_settings = merged
        try:
            with open(self._settings_file, "w", encoding="utf-8") as fh:
                json.dump(merged, fh, indent=2)
        except OSError:
            pass  # read-only folder: settings just won't persist

    # ------------------------------------------------------------ window
    def window_geometry(self) -> dict:
        geo = self._raw_settings.get("window") or {}
        return {"width": max(720, int(geo.get("width", 1080))),
                "height": max(520, int(geo.get("height", 760))),
                "x": geo.get("x"), "y": geo.get("y")}

    def save_window_geometry(self, width, height, x, y) -> None:
        self._raw_settings["window"] = {
            "width": int(width), "height": int(height),
            "x": int(x) if x is not None else None,
            "y": int(y) if y is not None else None}
        self._save_settings()

    def show_window(self) -> dict:
        if self.window is None:
            return {"ok": True, "window": False}
        try:
            self.window.show()
            self.window.restore()
        except Exception:
            return {"ok": True, "window": False}
        return {"ok": True, "window": True}

    # ------------------------------------------------------------ adding
    def add(self, url: str, filename: str | None = None,
            force_video: bool = False, origin: str = "app") -> dict:
        # Dialog routing (v1.8.7): origin="page" (on-video button /
        # right-click) shows qualities ONLY in the in-page dialog;
        # origin="app" (link pasted in the app) shows them in the app.
        origin = "page" if origin == "page" else "app"
        try:
            validate_public_url(url,
                                allow_private=self.allow_private_urls)
        except BlockedURLError as exc:
            return {"ok": False, "error": str(exc)}
        active = sum(1 for d in self.manager.downloads
                     if d.status in ("queued", "downloading", "paused",
                                     "merging"))
        if active >= MAX_QUEUE:
            return {"ok": False,
                    "error": "Download queue is full (100). "
                             "Finish or remove some first."}
        os.makedirs(self.download_dir, exist_ok=True)
        if force_video or is_video_page(url):
            result = self._probe(url, origin=origin)
            if result.get("ok") and origin == "app":
                # Pasted in the app: quality sheet lives in the app,
                # so make sure its window is forward. Page-origin
                # probes must NOT pop the app window open.
                self.show_window()
            return result
        self.manager.add(url, self.download_dir,
                         segments=self.segments, filename=filename,
                         allow_private=self.allow_private_urls)
        return {"ok": True}

    def _probe(self, url: str, want_playlist: bool = False,
               origin: str = "app") -> dict:
        if not HAVE_YTDLP:
            return {"ok": False,
                    "error": "Video support needs yt-dlp:  pip install yt-dlp"}
        with self._lock:
            probing = sum(1 for e in self.pending.values()
                          if e["status"] == "probing")
        if probing >= MAX_PROBES:
            return {"ok": False,
                    "error": "Too many videos being fetched at once; "
                             "wait a moment."}
        probe_id = secrets.token_hex(8)  # audit L7
        entry = {"id": probe_id, "url": url, "status": "probing",
                 "origin": "page" if origin == "page" else "app",
                 "info": None, "error": None,
                 "stage": "Contacting the site\u2026",
                 "started_at": time.monotonic()}
        with self._lock:
            self.pending[probe_id] = entry

        def work():
            try:
                def stage(text):
                    if entry["status"] == "probing":
                        entry["stage"] = text
                info = probe_video(url,
                                   allow_private=self.allow_private_urls,
                                   want_playlist=want_playlist,
                                   stage=stage)
                if not info or not info.get("options"):
                    raise VideoProbeError(
                        "No downloadable qualities found at that link.")
                entry["info"] = info
                entry["status"] = "ready"
            except VideoProbeError as exc:
                entry["error"] = str(exc)
                entry["status"] = "error"
            except Exception as exc:  # noqa: BLE001
                # Never leave an entry stuck in "probing": the quality
                # sheet would spin forever with no qualities/buttons
                # (and block every later probe behind pending[0]).
                entry["error"] = f"Couldn't read that video: {exc}"
                entry["status"] = "error"

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "probing": True, "probe_id": probe_id}

    def direct_probe(self, data: dict) -> dict:
        """Ready-made probe from the extension's page-context
        extraction (Instagram). IG gates yt-dlp behind a login and
        Edge/Chrome app-bound encryption makes its cookies
        unreadable to the app, so qualities never loaded; but the
        content script runs signed-in on instagram.com and can read
        the reel's direct CDN URLs itself. Only Meta CDN hosts are
        accepted, each URL public-validated, so this endpoint can't
        be turned into an arbitrary-download oracle."""
        import urllib.parse
        page_url = str(data.get("page_url") or "")
        raw_options = data.get("options") or []
        options = []
        for o in raw_options[:8]:
            if not isinstance(o, dict):
                continue
            url = str(o.get("url") or "")
            host = (urllib.parse.urlparse(url).hostname or "").lower()
            if not url.startswith("https://") or not (
                    host.endswith(".cdninstagram.com")
                    or host.endswith(".fbcdn.net")):
                continue
            try:
                validate_public_url(
                    url, allow_private=self.allow_private_urls)
            except BlockedURLError:
                continue
            height = o.get("height")
            label = str(o.get("label") or
                        (f"{int(height)}p MP4" if height else "Best MP4"))
            options.append({"label": label[:60], "selector": "direct",
                            "size": None, "direct_url": url})
        if not options:
            return {"ok": False,
                    "error": "No direct Instagram video found."}
        probe_id = secrets.token_hex(8)
        entry = {"id": probe_id, "url": page_url, "status": "ready",
                 "origin": "page", "error": None, "stage": None,
                 "started_at": time.monotonic(),
                 "info": {
                     "title": str(data.get("title") or "Instagram video")[:200],
                     "uploader": str(data.get("uploader") or "")[:100],
                     "duration": data.get("duration"),
                     "options": options, "notice": None,
                     "is_playlist": False, "playlist_available": False,
                     "is_mix": False, "playlist_count": 0,
                     "entries": [], "subtitles": []}}
        with self._lock:
            self.pending[probe_id] = entry
        return {"ok": True, "probing": False, "probe_id": probe_id}

    def playlist_probe(self, probe_id: str) -> dict:
        """Playlist button: re-probe the same link as a playlist."""
        with self._lock:
            entry = self.pending.pop(probe_id, None)
        if not entry:
            return {"ok": False, "error": "That video is no longer pending."}
        return self._probe(entry["url"], want_playlist=True,
                           origin=entry.get("origin", "app"))

    def pick(self, probe_id: str, option_index: int,
             subtitle_lang: str | None = None) -> dict:
        with self._lock:
            entry = self.pending.pop(probe_id, None)
        if not entry or entry["status"] != "ready":
            return {"ok": False, "error": "That video is no longer pending."}
        info = entry["info"]
        opt = info["options"][max(0, min(option_index, len(info["options"]) - 1))]
        # Only allow a subtitle language the probe actually offered
        # (playlists: common codes, each video uses it if available).
        allowed = {x["lang"] for x in info.get("subtitles") or []}
        if info.get("is_playlist"):
            allowed |= {"en", "hi", "en-orig"}
        sub = subtitle_lang if subtitle_lang in allowed else None
        if info.get("is_playlist") and info.get("entries"):
            from engine import safe_filename, safe_join
            folder = safe_join(self.download_dir, safe_filename(
                info["title"], default="Playlist"))
            os.makedirs(folder, exist_ok=True)
            ids = []
            for item in info["entries"][:100]:
                try:
                    dl = VideoDownload(
                        item["url"], folder, item["title"],
                        opt["selector"],
                        audio_only=bool(opt.get("audio_only")),
                        allow_private=self.allow_private_urls,
                        subtitle_lang=sub)
                except Exception:
                    continue
                with self.manager._lock:
                    self.manager.downloads.append(dl)
                ids.append(dl.id)
            if not ids:
                return {"ok": False,
                        "error": "No downloadable videos in that playlist."}
            return {"ok": True, "id": ids[0], "ids": ids,
                    "count": len(ids)}
        if opt.get("direct_url"):
            # Extension-extracted direct CDN file (Instagram): plain
            # segmented download, no yt-dlp/cookies involved.
            from engine import safe_filename
            dl = self.manager.add(
                opt["direct_url"], self.download_dir,
                segments=self.segments,
                filename=safe_filename(info["title"] + ".mp4",
                                       default="instagram.mp4"),
                allow_private=self.allow_private_urls)
            return {"ok": True, "id": dl.id}
        dl = VideoDownload(entry["url"], self.download_dir, info["title"],
                           opt["selector"],
                           audio_only=bool(opt.get("audio_only")),
                           approx_size=opt.get("size"),
                           allow_private=self.allow_private_urls,
                           subtitle_lang=sub)
        with self.manager._lock:
            self.manager.downloads.append(dl)
        return {"ok": True, "id": dl.id}

    def dismiss(self, probe_id: str) -> dict:
        with self._lock:
            self.pending.pop(probe_id, None)
        return {"ok": True}

    # ------------------------------------------------------------ actions
    def action(self, dl_id: str, action: str) -> dict:
        dl = next((d for d in list(self.manager.downloads) if d.id == dl_id),
                  None)
        if dl is None:
            return {"ok": False, "error": "Download not found."}
        if action == "remove":
            self.manager.remove(dl, delete_parts=dl.status != "complete")
        elif action in ("pause", "resume", "cancel"):
            getattr(dl, action)()
        else:
            return {"ok": False, "error": f"Unknown action {action!r}."}
        return {"ok": True}

    def update_settings(self, data: dict) -> dict:
        if data.get("download_dir"):
            try:
                folder = validate_download_dir(str(data["download_dir"]))
                os.makedirs(folder, exist_ok=True)
            except (ValueError, OSError) as exc:
                return {"ok": False, "error": str(exc),
                        "settings": self.settings()}
            self.download_dir = folder
        if data.get("segments"):
            self.segments = max(1, min(32, int(data["segments"])))
        if data.get("max_concurrent"):
            self.manager.max_concurrent = max(
                1, min(10, int(data["max_concurrent"])))
        if data.get("cookie_browser") in COOKIE_SETTINGS:
            self.cookie_browser = set_cookie_browser(
                data["cookie_browser"])
        if isinstance(data.get("allow_private_urls"), bool):
            self.allow_private_urls = data["allow_private_urls"]
        if isinstance(data.get("update_auto_check"), bool):
            self.update_auto_check = data["update_auto_check"]
        if isinstance(data.get("ytdlp_auto_update"), bool):
            self.ytdlp_auto_update = data["ytdlp_auto_update"]
        self._save_settings()
        return {"ok": True, "settings": self.settings()}

    def settings(self) -> dict:
        # NOTE: api_token deliberately absent — never sent to clients
        # via the API (UI gets it injected same-origin; extension via
        # the native host reading settings.json).
        return {"download_dir": self.download_dir,
                "segments": self.segments,
                "max_concurrent": self.manager.max_concurrent,
                "cookie_browser": self.cookie_browser,
                "allow_private_urls": self.allow_private_urls,
                "update_auto_check": self.update_auto_check,
                "ytdlp_auto_update": self.ytdlp_auto_update,
                "version": VERSION}

    def open_folder(self) -> dict:
        folder = self.download_dir
        os.makedirs(folder, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(folder)  # noqa: S606 - Windows Explorer
            elif sys.platform == "darwin":
                # List form, no shell (audit M3).
                subprocess.Popen(["open", folder])
            else:
                subprocess.Popen(["xdg-open", folder],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception:
            pass
        return {"ok": True}

    # ------------------------------------------------------------ updater
    # ------------------------------------------------------------ converter
    def convert_sources(self) -> list[dict]:
        """Downloaded videos ready to convert: completed downloads
        first, then other media files sitting in the download folder."""
        seen, out = set(), []
        for dl in list(self.manager.downloads):
            path = getattr(dl, "dest_path", None)
            if dl.status != "complete" or not path:
                continue
            if os.path.splitext(path)[1].lower() not in CONVERT_INPUT_EXTS:
                continue
            if os.path.isfile(path) and path not in seen:
                seen.add(path)
                out.append({"path": path, "filename": dl.filename,
                            "size_h": human_size(os.path.getsize(path))})
        try:
            names = sorted(
                os.listdir(self.download_dir),
                key=lambda n: os.path.getmtime(
                    os.path.join(self.download_dir, n))
                if os.path.isfile(os.path.join(self.download_dir, n))
                else 0, reverse=True)
        except OSError:
            names = []
        for name in names:
            path = os.path.join(self.download_dir, name)
            if path in seen or not os.path.isfile(path):
                continue
            if os.path.splitext(name)[1].lower() not in CONVERT_INPUT_EXTS:
                continue
            seen.add(path)
            out.append({"path": path, "filename": name,
                        "size_h": human_size(os.path.getsize(path))})
            if len(out) >= 50:
                break
        return out[:50]

    def start_convert(self, data: dict) -> dict:
        path = str(data.get("path") or "").strip().strip('"')
        preset = str(data.get("preset") or "h264")
        if not path:
            return {"ok": False, "error": "Pick a video first."}
        try:
            job = ConvertJob(path, preset)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        with self._lock:
            self.convert_jobs.append(job)
            del self.convert_jobs[:-20]  # keep the last 20 jobs
        job.start()
        return {"ok": True, "id": job.id,
                "output_name": job.output_name}

    def browse_convert(self) -> dict:
        """Native file picker (app window); browser-tab fallback
        asks the UI for a typed path instead."""
        if self.window is None:
            return {"ok": False, "need_path": True,
                    "error": "Paste the file's full path instead."}
        try:
            import webview
            picked = self.window.create_file_dialog(
                webview.OPEN_DIALOG,
                file_types=("Video files (*.mp4;*.mkv;*.webm;*.mov;"
                            "*.avi;*.m4v;*.ts;*.wmv;*.flv)",
                            "All files (*.*)"))
        except Exception:
            return {"ok": False, "need_path": True,
                    "error": "Paste the file's full path instead."}
        if not picked:
            return {"ok": False, "cancelled": True}
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        return {"ok": True, "path": str(path),
                "filename": os.path.basename(str(path))}

    def convert_action(self, job_id: str, action: str) -> dict:
        job = next((j for j in list(self.convert_jobs)
                    if j.id == job_id), None)
        if job is None:
            return {"ok": False, "error": "Convert job not found."}
        if action == "cancel":
            job.cancel()
        elif action == "remove":
            with self._lock:
                self.convert_jobs = [j for j in self.convert_jobs
                                     if j.id != job_id]
        else:
            return {"ok": False, "error": f"Unknown action {action!r}."}
        return {"ok": True}

    def update_state(self) -> dict:
        backup = latest_backup(INSTALL_DIR)
        return {"current": VERSION,
                "status": self._update["status"],
                "message": self._update["message"],
                "error": self._update["error"],
                "available": self._update["available"],
                "staged": self._update["staged"],
                "last_checked": self._update["last_checked"],
                "source_set": bool(self.update_url),
                "backup": ({"version": backup.get("from_version")}
                           if backup else None)}

    def _update_fail(self, exc: Exception) -> dict:
        self._update.update(status="error", error=str(exc),
                            message=str(exc))
        audit_log(INSTALL_DIR, "error", error=str(exc))
        return {"ok": False, "error": str(exc),
                "update": self.update_state()}

    def check_updates(self) -> dict:
        self._update.update(status="checking", error=None,
                            message="Checking for updates…")
        try:
            manifest = fetch_manifest(self.update_url)
            result = check_manifest(manifest, VERSION)
        except UpdateError as exc:
            return self._update_fail(exc)
        self._manifest = manifest
        self._update["last_checked"] = time.strftime(
            "%Y-%m-%d %H:%M:%S")
        self._raw_settings["update_last_checked"] = \
            self._update["last_checked"]
        if result["available"]:
            self._update.update(
                status="available", message=result["message"],
                available={"version": result["version"],
                           "notes": result["notes"]})
            self._raw_settings["update_available"] = \
                self._update["available"]
        else:
            self._update.update(status="idle",
                                message=result["message"],
                                available=None)
            self._raw_settings.pop("update_available", None)
        self._save_settings()
        audit_log(INSTALL_DIR, "checked",
                  available=result["available"],
                  version=result["version"])
        return {"ok": True, "update": self.update_state()}

    def _stage_zip(self, zip_path: str, source: str,
                   expected_version: str | None = None) -> dict:
        stage_dir = tempfile.mkdtemp(prefix="swiftgrab-update-")
        info = stage_package(zip_path, stage_dir)
        version = info["version"] or expected_version
        if expected_version and info["version"] and \
                info["version"] != expected_version:
            raise UpdateError(
                f"Package is v{info['version']} but the manifest "
                f"says v{expected_version}; refused.")
        if version and not is_newer(version, VERSION):
            raise UpdateError(
                f"That package is v{version}, not newer than the "
                f"installed v{VERSION}; nothing to install.")
        if getattr(sys, "frozen", False) and not info["has_exe"]:
            info["warning"] = (
                "This package has no SwiftGrab.exe, so it updates the "
                "extension files only; the app itself stays "
                f"v{VERSION}. Publish with MAKE-RELEASE "
                "--include-exe for a full update.")
        self._staged_dir = stage_dir
        self._update.update(
            status="staged", error=None,
            message=f"Version {version or '?'} downloaded and "
                    "verified — ready to install.",
            staged={"version": version, "notes": info["notes"],
                    "files": len(info["files"]),
                    "warning": info.get("warning"),
                    "source": source})
        audit_log(INSTALL_DIR, "staged", version=version,
                  source=source, files=len(info["files"]))
        return {"ok": True, "update": self.update_state()}

    def download_update(self) -> dict:
        if not self._manifest:
            checked = self.check_updates()
            if not checked["ok"]:
                return checked
        if not self._update["available"]:
            return {"ok": False, "error": "No update available.",
                    "update": self.update_state()}
        manifest = self._manifest
        self._update.update(status="downloading", error=None,
                            message="Downloading update…")
        fd, tmp = tempfile.mkstemp(prefix="swiftgrab-pkg-",
                                   suffix=".zip")
        os.close(fd)
        try:
            digest = download_package(manifest, tmp)  # hash-verified
            audit_log(INSTALL_DIR, "downloaded",
                      version=manifest["version"], sha256=digest)
            return self._stage_zip(tmp, "manifest",
                                   manifest["version"])
        except UpdateError as exc:
            return self._update_fail(exc)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def stage_local_update(self, zip_path: str) -> dict:
        """Local update zip picked in Settings. No manifest hash
        exists, so the hash is recorded in the audit log and the
        version must be newer; allowlist/zip-slip still apply."""
        try:
            digest = sha256_file(zip_path)
            audit_log(INSTALL_DIR, "local_package",
                      sha256=digest)
            return self._stage_zip(zip_path, "local")
        except UpdateError as exc:
            return self._update_fail(exc)

    def _busy(self) -> bool:
        return any(d.status in ("downloading", "merging")
                   for d in list(self.manager.downloads))

    def apply_update(self) -> dict:
        if not self._staged_dir or not self._update["staged"]:
            return {"ok": False, "error": "No update staged. "
                    "Check for updates and download first.",
                    "update": self.update_state()}
        if self._busy():
            return {"ok": False,
                    "error": "Downloads are in progress — pause or "
                             "finish them, then install the update.",
                    "update": self.update_state()}
        version = self._update["staged"]["version"]
        self._update.update(status="installing", error=None,
                            message="Installing update…")
        try:
            result = apply_staged(
                self._staged_dir, INSTALL_DIR, VERSION, version,
                settings_file=self._settings_file)
        except UpdateError as exc:
            return self._update_fail(exc)
        self._raw_settings.pop("update_available", None)
        self._save_settings()
        self._update.update(
            status="restarting",
            message=f"Updated to v{version or '?'} — restarting…",
            available=None, staged=None)
        self._staged_dir = None
        threading.Thread(target=self._restart_soon,
                         daemon=True).start()
        return {"ok": True, "files": result["files"],
                "update": self.update_state()}

    def rollback_update(self) -> dict:
        if self._busy():
            return {"ok": False,
                    "error": "Downloads are in progress — pause or "
                             "finish them first.",
                    "update": self.update_state()}
        try:
            result = rollback(INSTALL_DIR, VERSION)
        except UpdateError as exc:
            return self._update_fail(exc)
        self._update.update(
            status="restarting",
            message=f"Rolled back to v{result['version']} — "
                    "restarting…")
        threading.Thread(target=self._restart_soon,
                         daemon=True).start()
        return {"ok": True, "update": self.update_state()}

    def _restart_soon(self) -> None:
        """Spawn the (new) app with --restart-after-pid, then exit.
        The new copy waits for this process/port to free up, so
        single-instance logic never fights the old engine."""
        time.sleep(0.6)  # let the HTTP response flush
        try:
            if self.window is not None:
                self.save_window_geometry(
                    self.window.width, self.window.height,
                    self.window.x, self.window.y)
        except Exception:
            pass
        try:
            if getattr(sys, "frozen", False):
                cmd = [sys.executable, *self.restart_args,
                       "--restart-after-pid", str(os.getpid())]
            else:
                cmd = [sys.executable,
                       os.path.join(INSTALL_DIR, "app.py"),
                       *self.restart_args,
                       "--restart-after-pid", str(os.getpid())]
            kwargs = {"cwd": INSTALL_DIR, "close_fds": True}
            if os.name == "nt":
                kwargs["creationflags"] = \
                    subprocess.DETACHED_PROCESS | \
                    subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen(cmd, **kwargs)
        except Exception:
            pass
        self.manager.shutdown()
        os._exit(0)

    def start_auto_check(self) -> None:
        """Daily check when the toggle is on. Never
        auto-installs."""
        def loop():
            time.sleep(60)
            while True:
                if self.ytdlp_auto_update:
                    try:
                        from ytdlp_update import maybe_update
                        import yt_dlp as _yd
                        maybe_update(_yd.version.__version__)
                    except Exception:
                        pass
                if self.update_auto_check:
                    try:
                        self.check_updates()
                    except Exception:
                        pass
                time.sleep(24 * 3600)
        threading.Thread(target=loop, daemon=True).start()

    # ------------------------------------------------------------ state
    def state(self) -> dict:
        downloads = []
        for dl in list(self.manager.downloads):
            downloads.append({
                "id": dl.id,
                "filename": dl.filename,
                "url": dl.url,
                "status": dl.status,
                "error": dl.error,
                "notice": getattr(dl, "notice", None),
                "is_video": isinstance(dl, VideoDownload),
                "progress": dl.progress,
                "downloaded_h": human_size(dl.downloaded),
                "total_h": human_size(dl.total_size) if dl.total_size else None,
                "total": dl.total_size,
                "speed_h": human_size(dl.speed),
                "eta_h": human_time(dl.eta) if dl.eta else None,
                "connections": len(dl.segments) if dl.segments else 0,
            })
        pending = []
        with self._lock:
            entries = list(self.pending.values())
        for e in entries:
            # Belt-and-braces watchdog: a probe must never report
            # "probing" forever, whatever hung underneath.
            if e["status"] == "probing" and e.get("started_at") and \
                    time.monotonic() - e["started_at"] > 55:
                e["status"] = "error"
                e["error"] = ("Timed out getting the qualities \u2014 "
                              "the site took too long. Try again; "
                              "for Instagram/X, being signed in in "
                              "your browser helps.")
            item = {"id": e["id"], "url": e["url"], "status": e["status"],
                    "origin": e.get("origin", "app"),
                    "error": e["error"], "info": None,
                    "stage": e.get("stage")}
            if e["info"]:
                info = e["info"]
                item["info"] = {
                    "title": info["title"],
                    "uploader": info.get("uploader") or "",
                    "duration_h": human_time(info["duration"])
                                  if info.get("duration") else "",
                    "notice": info.get("notice"),
                    "is_playlist": bool(info.get("is_playlist")),
                    "playlist_available": bool(info.get("playlist_available")),
                    "is_mix": bool(info.get("is_mix")),
                    "playlist_count": info.get("playlist_count") or 0,
                    "subtitles": info.get("subtitles") or [],
                    "options": [{
                        "label": o["label"],
                        "size_h": human_size(o["size"]) if o.get("size") else None,
                        "audio_only": bool(o.get("audio_only")),
                    } for o in info["options"]],
                }
            pending.append(item)
        return {"downloads": downloads, "pending": pending,
                "settings": self.settings(),
                "converter": {
                    "ffmpeg": ffmpeg_path() is not None,
                    "presets": convert_presets(),
                    "sources": self.convert_sources(),
                    "jobs": [{
                        "id": j.id, "filename": j.filename,
                        "preset_label": j.preset["label"],
                        "output_name": j.output_name,
                        "status": j.status, "error": j.error,
                        "progress": j.progress,
                    } for j in list(self.convert_jobs)],
                },
                "update": self.update_state()}


def make_handler(app: SwiftGrab):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):  # keep console quiet
            pass

        # -- security gate (audit H1/M1/M6) -------------------------
        def _host_ok(self) -> bool:
            # Anti DNS-rebinding: only loopback Host headers.
            host = (self.headers.get("Host") or "").strip().lower()
            hostname = host.rsplit(":", 1)[0] if ":" in host \
                and not host.endswith("]") else host
            return hostname in ALLOWED_HOSTNAMES

        def _origin_ok(self) -> bool:
            origin = self.headers.get("Origin")
            return origin is None or origin in ALLOWED_ORIGINS

        def _authed(self) -> bool:
            given = self.headers.get("X-SwiftGrab-Token") or ""
            return bool(app.api_token) and hmac.compare_digest(
                given, app.api_token)

        def _gate(self, need_token: bool) -> bool:
            """True if the request may proceed; else error already sent."""
            if not self._host_ok():
                self._json(403, {"ok": False, "error": "bad host"})
                return False
            if not self._origin_ok():
                self._json(403, {"ok": False, "error": "bad origin"})
                return False
            if need_token and not self._authed():
                self._json(401, {"ok": False,
                                 "error": "unauthorized: missing or "
                                          "wrong API token"})
                return False
            return True

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            # No Access-Control-Allow-Origin: cross-origin pages get
            # nothing readable; extension (host permission) and the
            # same-origin UI do not need CORS.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, payload: dict) -> None:
            self._send(code, json.dumps(payload).encode(), "application/json")

        def _body(self) -> dict:
            ctype = (self.headers.get("Content-Type") or "") \
                .split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                raise ValueError("Content-Type must be application/json")
            length = int(self.headers.get("Content-Length", 0))
            if length < 0 or length > MAX_BODY:
                raise OverflowError("request body too large")
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("JSON object expected")
            return data

        def _local_update(self):
            """Raw update-zip upload from the Settings file picker.
            Token/Host/Origin already gated; body is streamed to a
            temp file with a hard size cap, never parsed as JSON."""
            ctype = (self.headers.get("Content-Type") or "") \
                .split(";", 1)[0].strip().lower()
            if ctype not in ("application/zip",
                             "application/octet-stream"):
                self._json(400, {"ok": False,
                                 "error": "Pick a .zip update file."})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                length = 0
            if length <= 0 or length > MAX_PACKAGE_BYTES:
                self._json(413, {"ok": False,
                                 "error": "Update file missing or "
                                          "too large."})
                return
            fd, tmp = tempfile.mkstemp(prefix="swiftgrab-local-",
                                       suffix=".zip")
            try:
                remaining = length
                with os.fdopen(fd, "wb") as fh:
                    while remaining > 0:
                        chunk = self.rfile.read(
                            min(256 * 1024, remaining))
                        if not chunk:
                            break
                        fh.write(chunk)
                        remaining -= len(chunk)
                result = app.stage_local_update(tmp)
                self._json(200 if result["ok"] else 400, result)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass

        def do_OPTIONS(self):
            # No CORS preflight is granted to anyone.
            if not self._gate(need_token=False):
                return
            self._json(405, {"ok": False, "error": "method not allowed"})

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                if not self._gate(need_token=False):
                    return
                try:
                    page = resource_bytes("ui.html").decode("utf-8")
                except OSError:
                    self._json(500, {"ok": False, "error": "ui.html missing"})
                    return
                # Same-origin token delivery for the UI. Cross-origin
                # pages cannot read this response (no CORS), and DNS
                # rebinding is stopped by the Host check above.
                page = page.replace("__SWIFTGRAB_TOKEN__", app.api_token)
                self._send(200, page.encode(),
                           "text/html; charset=utf-8")
            elif path in ("/logo.png", "/favicon.ico"):
                if not self._gate(need_token=False):
                    return
                try:
                    self._send(200, resource_bytes("assets", "logo.png"),
                               "image/png")
                except OSError:
                    self._json(404, {"ok": False})
            elif path == "/ping":
                if not self._gate(need_token=False):
                    return
                self._json(200, {"app": "SwiftGrab", "ok": True,
                                 "version": VERSION})
            elif path == "/api/state":
                if not self._gate(need_token=True):
                    return
                self._json(200, app.state())
            else:
                self._json(404, {"ok": False})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not self._gate(need_token=True):
                return
            if path == "/api/update/local":
                self._local_update()
                return
            try:
                data = self._body()
            except OverflowError:
                self._json(413, {"ok": False, "error": "body too large"})
                return
            except Exception:
                self._json(400, {"ok": False, "error": "bad request"})
                return
            try:
                if path == "/add":  # browser extension (unchanged contract)
                    url = str(data["url"]).strip()
                    if not url.lower().startswith(("http://", "https://")):
                        raise ValueError("bad url")
                    result = app.add(url, data.get("filename") or None,
                                     force_video=data.get("type") == "video",
                                     origin=str(data.get("origin")
                                                or "page"))
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/add":
                    url = str(data.get("url", "")).strip()
                    if not url.lower().startswith(("http://", "https://")):
                        self._json(400, {"ok": False,
                                         "error": "Only http:// and https:// "
                                                  "URLs are supported."})
                        return
                    result = app.add(
                        url, force_video=bool(data.get("force_video")),
                        origin=str(data.get("origin") or "app"))
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/pick":
                    self._json(200, app.pick(
                        str(data["probe_id"]),
                        int(data.get("option", 0)),
                        subtitle_lang=(str(data["subtitle_lang"])
                                       if data.get("subtitle_lang")
                                       else None)))
                elif path == "/api/direct-probe":
                    result = app.direct_probe(data)
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/playlist":
                    self._json(200, app.playlist_probe(str(data["probe_id"])))
                elif path == "/api/dismiss":
                    self._json(200, app.dismiss(str(data["probe_id"])))
                elif path == "/api/action":
                    self._json(200, app.action(str(data["id"]),
                                               str(data["action"])))
                elif path == "/api/settings":
                    result = app.update_settings(data)
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/convert":
                    result = app.start_convert(data)
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/convert/browse":
                    self._json(200, app.browse_convert())
                elif path == "/api/convert/action":
                    self._json(200, app.convert_action(
                        str(data["id"]), str(data["action"])))
                elif path == "/api/open-folder":
                    self._json(200, app.open_folder())
                elif path == "/api/show":
                    self._json(200, app.show_window())
                elif path == "/api/update/check":
                    result = app.check_updates()
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/update/download":
                    result = app.download_update()
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/update/apply":
                    result = app.apply_update()
                    self._json(200 if result["ok"] else 400, result)
                elif path == "/api/update/rollback":
                    result = app.rollback_update()
                    self._json(200 if result["ok"] else 400, result)
                else:
                    self._json(404, {"ok": False})
            except Exception as exc:  # noqa: BLE001 - report, don't crash
                self._json(500, {"ok": False, "error": str(exc)})

    return Handler


def _engine_running() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{PORT}/ping", timeout=1) as r:
            return json.load(r).get("app") == "SwiftGrab"
    except Exception:
        return False


def _ask_existing_to_show() -> bool:
    """Single-instance: another copy owns the engine. Ask it to
    reveal its window; True if it had one."""
    import urllib.request
    try:
        token = ""
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as fh:
                token = json.load(fh).get("api_token", "")
        except Exception:
            pass
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}/api/show", data=b"{}",
            headers={"Content-Type": "application/json",
                     "X-SwiftGrab-Token": token})
        with urllib.request.urlopen(req, timeout=2) as r:
            return bool(json.load(r).get("window"))
    except Exception:
        return False


def _start_tray(app: SwiftGrab):
    """System tray (pystray, optional): Open / Quit. Returns the
    icon or None. Closing the window hides to tray when present;
    without it the window still hides and reopening the app (or the
    extension popup) reveals it via /api/show."""
    try:
        import pystray
        from PIL import Image
    except Exception:
        return None
    try:
        import io
        image = Image.open(io.BytesIO(
            resource_bytes("assets", "logo.png")))
    except Exception:
        return None

    def on_open(icon, item):
        app.show_window()

    def on_quit(icon, item):
        icon.stop()
        app.manager.shutdown()
        os._exit(0)

    icon = pystray.Icon(
        "SwiftGrab", image, "SwiftGrab",
        menu=pystray.Menu(
            pystray.MenuItem("Open SwiftGrab", on_open, default=True),
            pystray.MenuItem("Quit", on_quit)))
    threading.Thread(target=icon.run, daemon=True).start()
    return icon


def _run_window(app: SwiftGrab, url: str) -> bool:
    """Native app window via pywebview (WebView2 on Windows).
    Returns False if unavailable so the caller can fall back to a
    browser tab. Blocks until the window is destroyed (Quit)."""
    try:
        import webview
    except Exception:
        return False
    geo = app.window_geometry()
    try:
        window = webview.create_window(
            "SwiftGrab", url,
            width=geo["width"], height=geo["height"],
            x=geo["x"], y=geo["y"],
            min_size=(720, 520))
    except Exception:
        return False
    app.window = window
    tray = _start_tray(app)

    def on_closing():
        try:
            app.save_window_geometry(window.width, window.height,
                                     window.x, window.y)
        except Exception:
            pass
        # Engine keeps running: hide instead of quitting. Quit is
        # in the tray menu; without a tray, reopening SwiftGrab.exe
        # or the extension popup brings the window back.
        window.hide()
        return False  # cancel the close

    window.events.closing += on_closing
    icon = resource_path("assets", "logo.ico")
    try:
        webview.start(icon=icon)
    except TypeError:
        webview.start()
    except Exception:
        app.window = None
        return False
    return True


def main() -> None:
    no_open = "--no-open" in sys.argv
    force_browser = "--browser" in sys.argv
    url = f"http://127.0.0.1:{PORT}/"
    restart_args = (["--no-open"] if no_open else []) + \
        (["--browser"] if force_browser else [])

    # Restart handoff from the updater: wait for the old process
    # (and its engine port) to go away before single-instance logic.
    if "--restart-after-pid" in sys.argv:
        for _ in range(150):            # up to ~30s
            if not _engine_running():
                break
            time.sleep(0.2)

    # Single-instance: engine already running?
    if _engine_running():
        if no_open:
            return  # auto-launch race: engine is up, nothing to do
        if _ask_existing_to_show():
            return  # existing window revealed
        # Engine up but windowless (autostart): show our own window
        # onto the same engine/history.
        app = SwiftGrab()
        app.restart_args = restart_args
        if force_browser or not _run_window(app, url):
            webbrowser.open(url)
        return

    app = SwiftGrab()
    app.restart_args = restart_args
    # Cache bundled UI now, while the extraction dir definitely
    # exists; a later temp cleanup must not break the running app.
    for _parts in (("ui.html",), ("assets", "logo.png")):
        try:
            resource_bytes(*_parts)
        except OSError:
            pass
    app.start_auto_check()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(app))
    except OSError as exc:
        if not no_open:
            print(f"SwiftGrab could not start on port {PORT}: {exc}")
        return
    print(f"SwiftGrab is running at {url}")
    if no_open:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            app.manager.shutdown()
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if force_browser or not _run_window(app, url):
        # No pywebview/WebView2: browser-tab fallback, engine stays.
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            app.manager.shutdown()


if __name__ == "__main__":
    main()
