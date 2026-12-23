#!/usr/bin/env python3
"""
SwiftGrab — video extraction via yt-dlp.

Paste a video *page* URL (YouTube, Pinterest, Vimeo, X/Twitter,
Instagram, Facebook, TikTok, Dailymotion, and the ~1,800 other
sites yt-dlp supports) -> probe available qualities -> user picks
one -> download runs in the same queue/UI as file downloads, with
progress / speed / ETA, pause & resume (yt-dlp continues partial
files), and cancel.

Requires:  pip install yt-dlp      (ffmpeg needed to merge separate
video+audio streams into one MP4 and to extract MP3 audio; SETUP.bat
installs it. Without ffmpeg we fall back to combined single-file
formats only, so quality is capped — the UI says so plainly instead
of surfacing yt-dlp's raw merge error.)

DRM-protected content (Netflix, Prime Video, Spotify, ...) cannot
be downloaded — yt-dlp will refuse and we surface a clear error.
Only download content you have the right to download.

Anti-bot blocks (YouTube's "sign in to confirm you're not a bot",
HTTP 403 — common on VPN exit IPs) are retried automatically with
cookies from the user's own browser (Settings → "Use browser
cookies for blocked sites", default Auto), so a signed-in browser
session can vouch for the download. Cookies never leave the machine;
yt-dlp reads them locally, exactly like the browser would send them.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

try:
    # Newest auto-updated yt-dlp (ytdlp_update.py) wins over bundled.
    try:
        from ytdlp_update import activate_latest
        activate_latest()
    except Exception:
        pass
    import yt_dlp
    from yt_dlp.utils import DownloadError
    HAVE_YTDLP = True
except ImportError:  # pragma: no cover
    yt_dlp = None
    HAVE_YTDLP = False

from engine import (BlockedURLError, human_size, safe_filename,
                    safe_join, validate_public_url)

# Hosts that are almost always video pages rather than direct files.
VIDEO_HOSTS = (
    "youtube.com", "youtu.be", "pinterest.", "vimeo.com", "dailymotion.com",
    "twitch.tv", "instagram.com", "facebook.com", "fb.watch", "tiktok.com",
    "twitter.com", "x.com", "reddit.com", "redd.it", "instagr.am",
    "soundcloud.com", "bilibili.com",
)
DIRECT_EXTS = (".zip", ".rar", ".7z", ".tar", ".gz", ".xz", ".iso", ".exe",
               ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".apk", ".pdf",
               ".mp3", ".flac", ".wav", ".ogg", ".mp4", ".mkv", ".webm",
               ".mov", ".avi", ".jpg", ".jpeg", ".png", ".gif", ".webp",
               ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt",
               ".dat", ".bin", ".img", ".epub", ".csv", ".json", ".xml")


def is_video_page(url: str) -> bool:
    """Heuristic: known video host, or a page URL with no file extension."""
    low = url.lower()
    if any(host in low for host in VIDEO_HOSTS):
        return True
    path = low.split("?")[0].split("#")[0]
    return not path.endswith(DIRECT_EXTS)


class VideoProbeError(Exception):
    pass


FFMPEG_NOTICE = ("Installed without ffmpeg — max quality limited; "
                 "re-run SETUP to unlock full quality.")


def ffmpeg_path() -> str | None:
    """Locate ffmpeg: bundled next to the app/exe first, then PATH.

    Checked on every probe/download (not cached) so installing ffmpeg
    or re-running SETUP takes effect without restarting the app.
    """
    override = os.environ.get("SWIFTGRAB_FFMPEG")
    if override:
        return override if os.path.isfile(override) else None
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    here = os.path.dirname(os.path.abspath(__file__))
    for folder in (os.path.dirname(os.path.abspath(sys.executable)),
                   here, os.path.join(here, "assets")):
        candidate = os.path.join(folder, exe_name)
        if os.path.isfile(candidate):
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return found
    if os.name == "nt":
        # SETUP installs ffmpeg via winget; a fresh install updates
        # PATH only for new shells/logins, so an engine started by
        # SETUP (or already running) would miss it. Look where
        # winget actually puts it.
        import glob
        local = os.environ.get("LOCALAPPDATA", "")
        hits = glob.glob(os.path.join(
            local, "Microsoft", "WinGet", "Packages",
            "Gyan.FFmpeg*", "**", "ffmpeg.exe"), recursive=True)
        if hits:
            return sorted(hits)[-1]
    return None


def have_ffmpeg() -> bool:
    return ffmpeg_path() is not None


def ytdlp_stale_notice() -> str | None:
    """yt-dlp versions are dates (YYYY.MM.DD); nudge when >6 months
    old, since stale extractors break and miss security fixes (M4)."""
    if not HAVE_YTDLP:
        return None
    try:
        import datetime
        parts = [int(p) for p in yt_dlp.version.__version__.split(".")[:3]]
        released = datetime.date(parts[0], parts[1], parts[2])
    except Exception:
        return None
    if (datetime.date.today() - released).days > 180:
        return ("yt-dlp is over 6 months old — re-run SETUP (or "
                "rebuild the installer) to update it.")
    return None


# Raw yt-dlp errors are written for CLI users. Map the common ones to
# plain language for the UI; anything unmapped passes through trimmed.
_FRIENDLY_ERRORS = (
    (("merging of multiple formats", "ffmpeg is not installed",
      "ffmpeg not found", "ffprobe"),
     FFMPEG_NOTICE + " This download needs ffmpeg to combine its "
     "video and audio."),
    (("drm",),
     "This content is DRM-protected and cannot be downloaded."),
    (("private video", "this video is private"),
     "This video is private, so it can't be downloaded."),
    (("sign in to confirm your age", "age-restricted",
      "inappropriate for some users"),
     "This video is age-restricted and needs a signed-in account, "
     "which SwiftGrab doesn't use."),
    (("sign in to confirm you're not a bot", "confirm you’re not a bot",
      "http error 403", "403: forbidden"),
     "YouTube blocked this download (anti-bot check). If you're on "
     "a VPN, turn it off for YouTube and retry — VPN IPs get "
     "flagged. Signing into YouTube in your browser also helps."),
    (("video unavailable", "this video is unavailable",
      "has been removed", "no longer available"),
     "This video is unavailable — it may have been removed or made "
     "private."),
    (("not available in your country", "blocked it in your country",
      "geo-restricted", "geo restricted"),
     "This video isn't available in your country."),
    (("requested format is not available", "no video formats found",
      "unable to extract", "unsupported url"),
     "Couldn't find a downloadable video at that link. Check the "
     "link, or try the video's own page URL."),
    (("login required", "please log in", "authentication required",
      "members-only", "join this channel"),
     "This content needs a signed-in account. Sign into the site "
     "in your browser and retry — SwiftGrab will use those "
     "cookies automatically."),
    (("http error 429", "too many requests", "rate-limit",
      "rate limit"),
     "The site is rate-limiting downloads right now. Wait a few "
     "minutes and try again."),
    (("timed out", "timeout", "connection reset",
      "temporary failure in name resolution", "network is unreachable",
      "urlopen error"),
     "Network problem while contacting the site. Check your "
     "connection and try again."),
    (("live event will begin", "premieres in", "is live",
      "live stream"),
     "This is a live/upcoming stream — wait until it finishes, "
     "then download the recording."),
)


def friendly_error(message: str) -> str:
    """Translate a raw yt-dlp error into plain language for the UI."""
    msg = re.sub(r"^ERROR:\s*", "", str(message).split("\n")[0]).strip()
    low = msg.lower()
    for needles, friendly in _FRIENDLY_ERRORS:
        if any(needle in low for needle in needles):
            return friendly
    # Strip yt-dlp's "[youtube] abc123: " style prefixes.
    msg = re.sub(r"^\[[^\]]+\]\s*[^:]{0,40}:\s*", "", msg)
    return msg or "Download failed. Try again, or re-run SETUP."


# ------------------------------------------------------------ cookies
# Setting values: "auto" (default) tries installed browsers in order,
# a browser name pins one, "off" disables the cookie retry entirely.
COOKIE_BROWSERS = ("edge", "chrome", "brave", "firefox")
COOKIE_SETTINGS = ("auto",) + COOKIE_BROWSERS + ("off",)
_cookie_setting = "auto"


def set_cookie_browser(value: str) -> str:
    """Apply the Settings value; unknown values fall back to auto."""
    global _cookie_setting
    value = str(value or "auto").lower()
    _cookie_setting = value if value in COOKIE_SETTINGS else "auto"
    return _cookie_setting


def get_cookie_browser() -> str:
    return _cookie_setting


_ANTIBOT_NEEDLES = ("sign in to confirm you're not a bot",
                    "confirm you’re not a bot", "confirm you're not a bot",
                    "http error 403", "403: forbidden",
                    # Instagram (and friends) gate most reels behind a
                    # login even when public: yt-dlp reports these
                    # instead of a 403. They mean "retry with the
                    # user's signed-in browser cookies", exactly like
                    # the anti-bot case - without this, IG downloads
                    # always failed with "login required".
                    "login required", "please log in",
                    "rate-limit reached", "rate limit reached",
                    "empty media response", "checkpoint required",
                    "requested content is not available",
                    "account authentication is required",
                    "authentication is required", "use --cookies")
# Generic extractor failures. These used to trigger the cookie retry
# on every site, turning a fast "couldn't extract" into a sequential
# 4-browser cookie marathon that blew the whole probe budget and
# looked like an infinite "Getting qualities..." spinner (IG/X,
# v1.8.5). Only Instagram reports its login gate this way, so only
# Instagram gets the generic needles.
_IG_GENERIC_NEEDLES = ("unable to extract",
                       "requested format is not available",
                       "no video formats found", "unsupported url",
                       "no video could be found")


def is_antibot_error(message: str, url: str | None = None) -> bool:
    low = str(message).lower()
    if any(needle in low for needle in _ANTIBOT_NEEDLES):
        return True
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    if host.endswith("instagram.com") or host.endswith("instagr.am"):
        return any(needle in low for needle in _IG_GENERIC_NEEDLES)
    return False


def _browser_profile_dirs() -> dict[str, list[str]]:
    """Where each browser keeps its profile (for Auto detection)."""
    home = os.path.expanduser("~")
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        roaming = os.environ.get("APPDATA", "")
        return {
            "edge": [os.path.join(local, "Microsoft", "Edge",
                                  "User Data")],
            "chrome": [os.path.join(local, "Google", "Chrome",
                                    "User Data")],
            "brave": [os.path.join(local, "BraveSoftware",
                                   "Brave-Browser", "User Data")],
            "firefox": [os.path.join(roaming, "Mozilla", "Firefox",
                                     "Profiles")],
        }
    if sys.platform == "darwin":
        base = os.path.join(home, "Library", "Application Support")
        return {
            "edge": [os.path.join(base, "Microsoft Edge")],
            "chrome": [os.path.join(base, "Google", "Chrome")],
            "brave": [os.path.join(base, "BraveSoftware",
                                   "Brave-Browser")],
            "firefox": [os.path.join(base, "Firefox", "Profiles")],
        }
    return {
        "edge": [os.path.join(home, ".config", "microsoft-edge")],
        "chrome": [os.path.join(home, ".config", "google-chrome")],
        "brave": [os.path.join(home, ".config", "BraveSoftware",
                               "Brave-Browser")],
        "firefox": [os.path.join(home, ".mozilla", "firefox")],
    }


def cookie_candidates(setting: str | None = None) -> list[str]:
    """Browsers to retry with, in order, for the given setting.

    Auto returns only browsers whose profile folder actually exists.
    Trying browsers that are not even installed (the old behaviour)
    burned the probe budget on doomed cookie extractions. Firefox
    goes first when present: Chrome/Edge app-bound encryption can
    make their cookies undecryptable for other apps, Firefox's are
    readable. Then edge → chrome → brave (the user's daily browser
    is usually Edge, so it leads the Chromium group).
    """
    setting = (setting or _cookie_setting).lower()
    if setting == "off":
        return []
    if setting in COOKIE_BROWSERS:
        return [setting]
    dirs = _browser_profile_dirs()
    installed = [b for b in COOKIE_BROWSERS
                 if any(os.path.isdir(d) for d in dirs.get(b, []))]
    order = ("firefox", "edge", "chrome", "brave")
    return [b for b in order if b in installed]


def _is_cookie_error(message: str) -> bool:
    """yt-dlp couldn't read/decrypt the browser's cookie database.
    Covers locked DBs and Chrome/Edge app-bound encryption
    ("Failed to decrypt with DPAPI", v20 cookies)."""
    low = str(message).lower()
    if any(needle in low for needle in
           ("app-bound", "app bound", "dpapi", "could not copy",
            "failed to decrypt", "could not decrypt")):
        return True
    return "cookie" in low and any(
        needle in low for needle in
        ("could not", "failed", "unable", "locked", "permission",
         "decrypt", "no such", "not found", "does not exist"))


# Browsers whose cookies proved unreadable (locked / app-bound
# encrypted) or hung during extraction. Retrying them on every
# probe is what made IG/X spin: extraction copies + decrypts the
# whole cookie DB and can take tens of seconds before failing.
# Remember for 30 min and skip straight past them.
_cookie_failure_cache: dict[str, tuple[float, str]] = {}
COOKIE_FAILURE_TTL = 1800.0
_cookie_cache_lock = threading.Lock()


def _remember_cookie_failure(browser: str, note: str) -> None:
    with _cookie_cache_lock:
        _cookie_failure_cache[browser] = (time.monotonic(), note)


def _cached_cookie_failure(browser: str) -> str | None:
    with _cookie_cache_lock:
        hit = _cookie_failure_cache.get(browser)
        if hit and time.monotonic() - hit[0] < COOKIE_FAILURE_TTL:
            return hit[1]
        _cookie_failure_cache.pop(browser, None)
    return None


def clear_cookie_failure_cache() -> None:
    with _cookie_cache_lock:
        _cookie_failure_cache.clear()


def antibot_message(tried: list[str], cookie_notes: list[str],
                    url: str | None = None) -> str:
    """Plain-language anti-bot error saying what was tried + next step."""
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    if host.endswith("instagram.com") or host.endswith("instagr.am"):
        # Paste-in-app path: the app can't read Edge/Chrome cookies
        # (app-bound encryption), but the extension extracts the
        # reel directly from the signed-in IG page.
        base = ("Instagram blocked the app's probe (login gate). "
                "Open this reel in your browser (signed into "
                "Instagram) and use SwiftGrab's Download button on "
                "the video — that path reads the video directly "
                "from the page and works even when pasting the "
                "link here doesn't.")
    else:
        base = ("The site blocked this download (sign-in / anti-bot "
                "check). Sign into the site in your browser and retry — "
                "SwiftGrab uses those cookies automatically. If you're "
                "on a VPN, turning it off for this site can also help, "
                "as VPN IPs get flagged.")
    if tried:
        names = ", ".join(b.capitalize() for b in tried)
        base += f" (Already retried with your {names} sign-in cookies.)"
    if cookie_notes:
        base += " " + " ".join(cookie_notes)
    return base


# Cookie retry is scoped to known video sites (audit M2): a 403 from
# any other host must not cause the browser's cookies for that domain
# to be sent. Suffix match on the URL host.
COOKIE_RETRY_HOSTS = (
    "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com",
    "twitch.tv", "instagram.com", "facebook.com", "fb.watch",
    "tiktok.com", "twitter.com", "x.com", "reddit.com", "redd.it",
    "instagr.am",
    "soundcloud.com", "bilibili.com", "pinterest.com",
)


def cookie_retry_allowed(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h)
               for h in COOKIE_RETRY_HOSTS)


# Per-attempt hard caps for probes (download=False). A single
# yt-dlp attempt can stall far past socket_timeout: extractors make
# many requests, and cookie extraction copies/decrypts the whole
# browser cookie DB (Edge/Chrome app-bound encryption can hang or
# fail slowly while the browser is running). The old code ran the
# no-cookie attempt plus up to FOUR browser attempts sequentially
# inside one 60s budget, so IG/X probes always blew the budget and
# spun on "Getting qualities..." with no error and no qualities.
# Now: 20s first attempt, max 2 installed browsers at 15s each,
# 45s total deadline, stage text for the UI, and known-broken
# cookie browsers are cached and skipped.
FIRST_ATTEMPT_TIMEOUT = 20.0
COOKIE_ATTEMPT_TIMEOUT = 15.0
MAX_COOKIE_BROWSERS = 2
# Hosts that commonly hang/gate without sign-in: if the first
# attempt times out there, still try cookies before giving up.
_LOGIN_GATED_HOSTS = ("instagram.com", "instagr.am", "x.com",
                      "twitter.com", "reddit.com", "redd.it")


class _AttemptTimeout(Exception):
    pass


def _run_attempt(opts: dict, url: str, download: bool,
                 timeout: float | None):
    """One yt-dlp extraction, hard-capped at `timeout` seconds
    (None = no cap, used for real downloads). The worker is a
    daemon thread; on timeout we abandon it rather than block."""
    if timeout is None:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=download)
    result: dict = {}

    def run() -> None:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                result["value"] = ydl.extract_info(url, download=download)
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            result["error"] = exc

    worker = threading.Thread(target=run, daemon=True,
                              name="swiftgrab-attempt")
    worker.start()
    worker.join(max(0.1, timeout))
    if worker.is_alive():
        raise _AttemptTimeout()
    if "error" in result:
        raise result["error"]
    return result.get("value")


def _timeout_message(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    site = ("Instagram" if "instagram" in host or "instagr" in host
            else "X" if host.endswith(("x.com", "twitter.com"))
            else "The site")
    return (f"{site} took too long to respond, so SwiftGrab stopped "
            f"instead of loading forever. Try again in a minute; "
            f"for Instagram/X, being signed in in your browser "
            f"helps. If it keeps timing out, update SwiftGrab "
            f"(Settings \u2192 Updates).")


def extract_with_cookie_retry(opts: dict, url: str, download: bool,
                              deadline: float | None = None,
                              stage=None):
    """Run yt-dlp; on an anti-bot block retry with browser cookies.

    Returns (info, used_browser) — used_browser is None when the
    first, cookie-free attempt worked. Raises the last exception
    (with a plain-language message for anti-bot/cookie failures).
    Probes (download=False) are hard-capped per attempt and by
    `deadline` (monotonic); real downloads are uncapped.
    `stage(text)` reports progress for the UI spinner.
    """
    def remaining() -> float | None:
        if download:
            return None
        if deadline is None:
            return FIRST_ATTEMPT_TIMEOUT
        return deadline - time.monotonic()

    def cap(limit: float) -> float | None:
        if download:
            return None
        left = remaining()
        return max(0.1, min(limit, left)) if left is not None else limit

    def say(text: str) -> None:
        if stage:
            try:
                stage(text)
            except Exception:
                pass

    say("Contacting the site\u2026")
    try:
        return _run_attempt(opts, url, download,
                            cap(FIRST_ATTEMPT_TIMEOUT)), None
    except _AttemptTimeout:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        gated = any(host == h or host.endswith("." + h)
                    for h in _LOGIN_GATED_HOSTS)
        if not gated or not cookie_retry_allowed(url):
            raise VideoProbeError(_timeout_message(url))
        first_error = VideoProbeError(_timeout_message(url))
        say("Site is slow without a sign-in \u2014 trying your "
            "browser cookies\u2026")
    except Exception as exc:  # noqa: BLE001
        if not is_antibot_error(str(exc), url) \
                or not cookie_retry_allowed(url):
            raise
        first_error = exc

    tried: list[str] = []
    cookie_notes: list[str] = []
    candidates = cookie_candidates()  # cap applies to attempts tried, below
    if not candidates and _cookie_setting != "off":
        cookie_notes.append(
            "No signed-in browser profile was found to borrow "
            "cookies from.")
    for browser in candidates:
        left = remaining()
        if left is not None and left <= 1.0:
            break  # deadline spent; fail with what we know
        cached = _cached_cookie_failure(browser)
        if cached and _cookie_setting == "auto":
            cookie_notes.append(cached)
            continue
        if len(tried) >= MAX_COOKIE_BROWSERS:
            break
        tried.append(browser)
        say(f"Site asked for a sign-in \u2014 trying your "
            f"{browser.capitalize()} cookies\u2026")
        retry_opts = dict(opts, cookiesfrombrowser=(browser,))
        try:
            info = _run_attempt(retry_opts, url, download,
                                cap(COOKIE_ATTEMPT_TIMEOUT))
            return info, browser
        except _AttemptTimeout:
            note = (f"Reading {browser.capitalize()} cookies timed "
                    f"out (the browser may be locking/encrypting "
                    f"them \u2014 closing {browser.capitalize()} "
                    f"and retrying can help).")
            cookie_notes.append(note)
            _remember_cookie_failure(browser, note)
            continue
        except Exception as exc:  # noqa: BLE001
            if _is_cookie_error(str(exc)):
                # Locked DB or app-bound encryption (Chrome/Edge
                # v20 cookies can't be decrypted by other apps).
                note = (f"Couldn't read {browser.capitalize()} "
                        f"cookies \u2014 {browser.capitalize()} "
                        f"locks/encrypts them while it runs. "
                        f"Closing {browser.capitalize()} and "
                        f"retrying, or signing in with Firefox, "
                        f"can help.")
                cookie_notes.append(note)
                _remember_cookie_failure(browser, note)
                continue
            if is_antibot_error(str(exc), url):
                continue  # still blocked; another browser may vouch
            raise
    if tried or cookie_notes:
        raise VideoProbeError(antibot_message(tried, cookie_notes, url)) \
            from first_error
    raise first_error


def _is_h264(vcodec) -> bool:
    """True for H.264 codec strings (avc1..., avc, h264)."""
    v = str(vcodec or "").lower()
    return v.startswith(("avc", "h264"))


def _premiere_selector(height: int) -> str:
    """Merge selector preferring Premiere-compatible H.264 + AAC.

    YouTube serves AV1 (av01) and VP9 inside .mp4/.webm at the same
    heights as H.264, and `bestvideo[ext=mp4]` happily picks AV1 —
    Adobe Premiere Pro then imports the file as audio-only (no video
    layer) because it cannot decode AV1/VP9 in an MP4. So codec, not
    container, decides: H.264 (avc1) video + AAC (mp4a) audio first,
    then any MP4 that is not AV1/VP9, then anything at the height,
    then the best combined file. The fallback keeps sites with no
    H.264 stream downloadable instead of failing.
    """
    h = int(height)
    return (
        f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[acodec^=mp4a]"
        f"/bestvideo[height<={h}][vcodec^=avc]+bestaudio[ext=m4a]"
        f"/bestvideo[height<={h}][vcodec^=h264]+bestaudio[ext=m4a]"
        f"/bestvideo[height<={h}][ext=mp4][vcodec!*=av01][vcodec!*=vp9]"
        f"+bestaudio[ext=m4a]"
        f"/bestvideo[height<={h}]+bestaudio"
        f"/best[height<={h}][vcodec^=avc1]"
        f"/best[height<={h}]")


def _native_selector(height: int) -> str:
    """Merge selector for the stream's native quality/codec.

    Above 1080p YouTube serves AV1/VP9 only, so forcing H.264 there
    silently caps 1440p/2160p downloads at 1080p. User direction
    (v1.9.0): 2K and above download at native quality; converting to
    H.264 for Premiere is the Converter section's job. Exact-height
    first so a 2160p pick never settles for a lower stream when the
    native one exists."""
    h = int(height)
    return (f"bestvideo[height={h}]+bestaudio[acodec^=mp4a]"
            f"/bestvideo[height={h}]+bestaudio"
            f"/bestvideo[height<={h}]+bestaudio[acodec^=mp4a]"
            f"/bestvideo[height<={h}]+bestaudio"
            f"/best[height<={h}]")


def _codec_name(vcodec) -> str:
    """Human codec name for quality labels (AV1, VP9, H.264, ...)."""
    v = str(vcodec or "").lower()
    if v.startswith(("av01", "av1")):
        return "AV1"
    if v.startswith(("vp09", "vp9")):
        return "VP9"
    if v.startswith(("avc", "h264")):
        return "H.264"
    if v.startswith(("hev", "hvc", "h265")):
        return "H.265"
    return ""


# Best single combined file, H.264 first (same Premiere reason).
_BEST_COMBINED = "best[vcodec^=avc1]/best[vcodec^=avc]/best"


def _combined_selector(selector: str) -> str:
    """Rewrite a merge selector (video+audio) as combined-only.

    Used when ffmpeg is missing: `best` in yt-dlp means the best
    single file that already contains both video and audio, so no
    merge step is needed. Keeps the requested height cap and still
    prefers H.264 so the file opens in Premiere.
    """
    match = re.search(r"height<=(\d+)", selector or "")
    if match:
        h = match.group(1)
        return (f"best[height<={h}][vcodec^=avc1]"
                f"/best[height<={h}][vcodec^=avc]"
                f"/best[height<={h}]/best")
    return _BEST_COMBINED


# Hard ceiling for a quality probe. yt-dlp's socket_timeout only
# bounds individual socket reads; a broken extractor (e.g. a stale
# bundled yt-dlp against a changed YouTube) can retry/stall far
# longer, which left the UI spinning forever. The probe runs in a
# daemon thread so we can give up and say so in plain language.
PROBE_TIMEOUT_SECONDS = 45


def _extract_with_timeout(opts: dict, url: str, download: bool,
                          timeout: float = PROBE_TIMEOUT_SECONDS,
                          stage=None):
    """extract_with_cookie_retry under a total probe deadline.
    Per-attempt caps live in extract_with_cookie_retry; this sets
    the overall budget so attempts can never sum past it."""
    deadline = None if download else time.monotonic() + timeout
    return extract_with_cookie_retry(opts, url, download,
                                     deadline=deadline, stage=stage)


def _subtitle_languages(info: dict) -> list[dict]:
    """Available subtitle languages, manual first then auto-captions."""
    seen, out = set(), []
    for kind, key in (("manual", "subtitles"),
                      ("auto", "automatic_captions")):
        for lang, tracks in (info.get(key) or {}).items():
            if lang in seen or not tracks:
                continue
            seen.add(lang)
            name = ""
            for t in tracks:
                if isinstance(t, dict) and t.get("name"):
                    name = str(t["name"]); break
            out.append({"lang": lang, "name": name or lang,
                        "auto": kind == "auto"})
    out.sort(key=lambda x: (x["auto"], x["lang"] not in ("en", "en-orig"),
                            x["lang"]))
    return out[:40]


def playlist_kind(url: str) -> str | None:
    """'playlist' for a real playlist, 'mix' for a YouTube Mix/radio,
    else None. Mixes (list=RD..., RDMM..., RDEM...) are auto-generated
    by YouTube and must never be treated as a downloadable playlist.
    Real playlists start PL/UU/OL/LL/FL etc. — anything not RD."""
    parsed = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(parsed.query)
    list_id = (q.get("list") or [""])[0]
    host = (parsed.hostname or "").lower()
    is_yt = host in ("youtube.com", "www.youtube.com", "m.youtube.com",
                     "music.youtube.com", "youtu.be")
    if list_id:
        if is_yt and list_id.upper().startswith("RD"):
            return "mix"
        return "playlist"
    if "/playlist" in parsed.path.lower():
        return "playlist"
    return None


def _has_video_id(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(parsed.query)
    if q.get("v"):
        return True
    parts = [p for p in parsed.path.split("/") if p]
    if (parsed.hostname or "").lower() == "youtu.be":
        return bool(parts)
    return len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v")


def _is_playlist_url(url: str) -> bool:
    return playlist_kind(url) == "playlist"


def _playlist_options(can_merge: bool) -> list[dict]:
    opts = []
    for height in (1080, 720, 480, 360):
        selector = _premiere_selector(height) if can_merge else \
            _combined_selector(f"bestvideo[height<={height}]")
        opts.append({"label": f"Up to {height}p MP4 (all videos)",
                     "selector": selector, "size": None})
    opts.append({"label": "Audio only (MP3, all videos)" if can_merge
                 else "Audio only (original format, all videos)",
                 "selector": "bestaudio/best", "size": None,
                 "audio_only": True})
    return opts


def normalize_video_url(url: str) -> str:
    """Canonicalise Instagram reel/post links. Share links arrive as
    /<user>/reel/<code>/, /reels/<code>/, with ?igsh= tracking, etc.;
    yt-dlp's extractor only reliably matches /reel/<code>/ and
    /p/<code>/, so rebuild those and drop tracking params."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return url
    host = (parsed.hostname or "").lower()
    if host not in ("instagram.com", "www.instagram.com",
                    "m.instagram.com", "instagr.am"):
        return url
    m = re.search(r"/(reels?|p|tv)/([A-Za-z0-9_-]+)", parsed.path)
    if not m:
        return url
    kind = "reel" if m.group(1).startswith("reel") else m.group(1)
    return f"https://www.instagram.com/{kind}/{m.group(2)}/"


def probe_video(url: str, allow_private: bool = False,
                want_playlist: bool = False, stage=None) -> dict:
    """
    Return {title, uploader, duration, options:[{label, selector, size}]}
    options are quality choices, best first, plus an audio-only option.
    Raises VideoProbeError with a human-readable message.
    """
    try:
        validate_public_url(url, allow_private=allow_private)
    except BlockedURLError as exc:
        raise VideoProbeError(str(exc)) from exc
    if not HAVE_YTDLP:
        raise VideoProbeError(
            "yt-dlp is not installed. Run:  pip install yt-dlp")
    url = normalize_video_url(url)
    kind = playlist_kind(url)
    has_video = _has_video_id(url)
    if want_playlist and kind != "playlist":
        raise VideoProbeError(
            "No proper playlist here — this is a YouTube Mix, "
            "so only the playing video can be downloaded.")
    # Playlist only when explicitly asked via the Playlist button,
    # or when the link is a bare playlist page with no playing video.
    # A watch link with &list= shows the playing video first.
    playlist_url = kind == "playlist" and (want_playlist or not has_video)
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "noplaylist": not playlist_url,
            "extract_flat": "in_playlist" if playlist_url else False,
            "socket_timeout": 8,
            "retries": 0, "extractor_retries": 0,
            # IG often lists only combined/DASH formats yt-dlp's
            # default selector rejects during extraction, surfacing
            # as "Requested format is not available" before we ever
            # see the qualities. Probe must not die on format choice.
            "ignore_no_formats_error": True}
    try:
        info, used_browser = _extract_with_timeout(
            opts, url, download=False, stage=stage)
    except VideoProbeError:
        raise  # already plain language (anti-bot, after cookie retry)
    except Exception as exc:  # noqa: BLE001 - plain language for the UI
        raise VideoProbeError(friendly_error(str(exc))) from exc
    if info is None:
        raise VideoProbeError("No video found at that URL.")
    if info.get("_type") == "playlist" and info.get("entries"):
        entries = []
        for e in info["entries"]:
            if not e:
                continue
            entry_url = e.get("url") or e.get("webpage_url") or ""
            if entry_url and not entry_url.startswith("http"):
                entry_url = "https://www.youtube.com/watch?v=" + entry_url
            title = e.get("title") or "video"
            if title in ("[Deleted video]", "[Private video]"):
                continue
            if entry_url and entry_url not in {x["url"] for x in entries}:
                entries.append({"url": entry_url, "title": title})
            if len(entries) >= 100:
                break
        if len(entries) > 1 or playlist_url:
            notices = []
            stale = ytdlp_stale_notice()
            if stale:
                notices.append(stale)
            if not have_ffmpeg():
                notices.append(FFMPEG_NOTICE)
            return {
                "title": info.get("title") or "Playlist",
                "uploader": info.get("uploader") or info.get("channel") or "",
                "duration": None,
                "options": _playlist_options(have_ffmpeg()),
                "notice": " ".join(notices) or None,
                "is_playlist": True,
                "playlist_available": False,
                "is_mix": False,
                "playlist_count": len(entries),
                "entries": entries,
                "subtitles": [],
            }
        info = next((e for e in info["entries"] if e), info)

    formats = info.get("formats") or []
    can_merge = have_ffmpeg()
    # Collect best size estimate per height. Without ffmpeg only
    # combined formats (video+audio in one file) are usable — offering
    # split streams would just fail at the merge step, which is the
    # bug this guards against.
    by_height: dict[int, dict] = {}
    for f in formats:
        height = f.get("height")
        if not height or f.get("vcodec") in (None, "none"):
            continue
        if not can_merge and f.get("acodec") in (None, "none"):
            continue  # video-only stream: needs ffmpeg to add audio
        size = f.get("filesize") or f.get("filesize_approx")
        item = by_height.setdefault(height, {
            "height": height, "fps": f.get("fps"), "ext": f.get("ext"),
            "h264_size": None, "native_size": None, "native_codec": "",
            "native_key": None})
        if f.get("fps") and (not item["fps"] or f["fps"] > item["fps"]):
            item["fps"] = f["fps"]
        # H.264 estimate: at/below 1080p the selector downloads the
        # H.264 stream (Premiere-safe), so its size is the honest one.
        if _is_h264(f.get("vcodec")) and (
                item["h264_size"] is None
                or (size or 0) > item["h264_size"]):
            item["h264_size"] = size
        # Native estimate: above 1080p the selector takes the native
        # AV1/VP9 stream; remember the biggest one's size + codec so
        # the label can say "2160p AV1" and size it honestly.
        # yt-dlp prefers AV1 over VP9 at the same height/fps, so
        # rank codecs the same way or the label would say VP9 while
        # the download is AV1.
        rank = {"AV1": 3, "VP9": 2, "H.265": 1}.get(
            _codec_name(f.get("vcodec")), 0)
        key = (f.get("fps") or 0, rank, size or 0)
        if item["native_key"] is None or key > item["native_key"]:
            item["native_key"] = key
            item["native_size"] = size
            item["native_codec"] = _codec_name(f.get("vcodec"))
            item["ext"] = f.get("ext")
    # Add best audio size to estimates (merged downloads include audio).
    audio_sizes = [(f.get("filesize") or f.get("filesize_approx") or 0)
                   for f in formats
                   if f.get("acodec") not in (None, "none")
                   and f.get("vcodec") in (None, "none")]
    best_audio = max(audio_sizes) if audio_sizes else 0

    options = []
    for height in sorted(by_height, reverse=True):
        item = by_height[height]
        fps = f"{int(item['fps'])}fps " if item.get("fps") else ""
        if can_merge and height > 1080:
            # 2K and above: native quality/codec, no H.264 cap. The
            # Converter turns it into H.264 for Premiere if needed.
            base = item["native_size"]
            size = (base + best_audio) if base else None
            selector = _native_selector(height)
            codec = item["native_codec"]
            label = (f"{height}p {fps}{codec + ' ' if codec else ''}MP4"
                     + (f"  (~{human_size(size)})" if size else ""))
        elif can_merge:
            # 1080p and below: Premiere-safe H.264 + AAC first.
            base = item["h264_size"] or item["native_size"]
            size = (base + best_audio) if base else None
            selector = _premiere_selector(height)
            codec = "H.264" if item["h264_size"] is not None \
                else item["native_codec"]
            label = (f"{height}p {fps}{codec + ' ' if codec else ''}MP4"
                     + (f"  (~{human_size(size)})" if size else ""))
        else:
            size = item["native_size"]  # combined file includes audio
            selector = _combined_selector(f"bestvideo[height<={height}]")
            ext_label = (item.get("ext") or "mp4").upper()
            label = f"{height}p {fps}{ext_label}" + (
                f"  (~{human_size(size)})" if size else "")
        options.append({"label": label, "selector": selector,
                        "size": size})
    if not options:  # audio-only source or single combined format
        options.append({"label": "Best available",
                        "selector": _BEST_COMBINED,
                        "size": info.get("filesize")})
    options.append({
        # MP3 extraction is an ffmpeg post-process; without it the
        # audio downloads in its original format instead of failing.
        "label": ("Audio only (MP3)" if can_merge
                  else "Audio only (original format)"),
        "selector": "bestaudio/best",
        "size": best_audio or None,
        "audio_only": True,
    })
    notices = []
    stale = ytdlp_stale_notice()
    if stale:
        notices.append(stale)
    if not can_merge:
        notices.append(FFMPEG_NOTICE)
    if used_browser:
        notices.append(
            f"Site asked for a sign-in check — using your "
            f"{used_browser.capitalize()} cookies for this download.")
    return {
        "title": info.get("title") or "video",
        "uploader": info.get("uploader") or info.get("channel") or "",
        "duration": info.get("duration"),
        "options": options,
        "notice": " ".join(notices) or None,
        "is_playlist": False,
        "playlist_available": kind == "playlist" and has_video,
        "is_mix": kind == "mix",
        "playlist_count": 0,
        "entries": [],
        "subtitles": _subtitle_languages(info),
    }


class _StopDownload(Exception):
    """Raised inside the progress hook to pause/cancel yt-dlp."""


class VideoDownload:
    """
    Queue item with the same interface the GUI uses for file downloads
    (filename / total_size / downloaded / progress / speed / eta /
    status / error / start / pause / resume / cancel).
    """

    def __init__(self, url: str, dest_dir: str, title: str,
                 selector: str, audio_only: bool = False,
                 approx_size: int | None = None,
                 allow_private: bool = False,
                 subtitle_lang: str | None = None):
        self.id = "v" + secrets.token_hex(8)  # audit L7
        self.url = normalize_video_url(
            validate_public_url(url, allow_private=allow_private))
        self.dest_dir = dest_dir
        self.selector = selector
        self.audio_only = audio_only
        self.subtitle_lang = subtitle_lang or None
        self.filename = safe_filename(
            str(title or "video") + (".mp3" if audio_only else ".mp4"),
            default="video.mp4")
        self.dest_path = safe_join(dest_dir, self.filename)
        self.status = "queued"
        self.error: str | None = None
        self.notice: str | None = None  # e.g. ffmpeg-missing quality cap
        self.total_size = approx_size
        self.downloaded = 0
        self.segments = []          # GUI shows conn count only if non-empty
        self._speed = 0.0
        self._pause = threading.Event()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def progress(self) -> float | None:
        if not self.total_size:
            return None
        return min(1.0, self.downloaded / self.total_size)

    @property
    def speed(self) -> float:
        return self._speed if self.status == "downloading" else 0.0

    @property
    def eta(self) -> float | None:
        if not self.total_size or self._speed <= 0:
            return None
        return max(0.0, (self.total_size - self.downloaded) / self._speed)

    # -- yt-dlp plumbing ------------------------------------------------
    def _hook(self, d: dict) -> None:
        if self._cancel.is_set() or self._pause.is_set():
            raise _StopDownload()
        if d.get("status") == "downloading":
            self.downloaded = d.get("downloaded_bytes") or self.downloaded
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                # Video+audio merge: totals arrive per stream; keep max.
                self.total_size = max(self.total_size or 0, total)
            self._speed = d.get("speed") or 0.0
        elif d.get("status") == "finished":
            self.downloaded = max(self.downloaded,
                                  d.get("downloaded_bytes") or 0)

    def _run(self) -> None:
        if not HAVE_YTDLP:
            self.status, self.error = "error", "yt-dlp not installed"
            return
        self.status = "downloading"
        os.makedirs(self.dest_dir, exist_ok=True)
        stem = os.path.splitext(self.filename)[0]
        ff = ffmpeg_path()
        selector = self.selector
        if not ff and "+" in selector:
            # Selector was picked when ffmpeg existed (or by an older
            # version): never abort on merge — take the best combined
            # single file at or below the requested height instead.
            selector = _combined_selector(selector)
            self.notice = FFMPEG_NOTICE
        opts = {
            "format": selector,
            # %% escapes a literal % in the title so yt-dlp does not
            # read %(field)s in it as a template field (audit L4).
            "outtmpl": os.path.join(self.dest_dir,
                                    stem.replace("%", "%%") + ".%(ext)s"),
            "noplaylist": True,
            "continuedl": True,        # resume partial files
            "progress_hooks": [self._hook],
            "quiet": True, "no_warnings": True,
            "retries": 5, "fragment_retries": 5,
        }
        if ff:
            opts["merge_output_format"] = "mp4"
            if os.path.dirname(ff):
                # Bundled ffmpeg.exe next to the app: point yt-dlp at
                # it explicitly (it may not be on PATH).
                opts["ffmpeg_location"] = os.path.dirname(ff)
        post = []
        if self.audio_only and ff:
            post.append({"key": "FFmpegExtractAudio",
                         "preferredcodec": "mp3",
                         "preferredquality": "192"})
            # Cover art + title/artist tags inside the MP3.
            opts["writethumbnail"] = True
            post.append({"key": "FFmpegMetadata",
                         "add_metadata": True})
            post.append({"key": "FFmpegThumbnailsConvertor",
                         "format": "jpg"})
            post.append({"key": "EmbedThumbnail",
                         "already_have_thumbnail": False})
        elif self.audio_only:
            self.notice = FFMPEG_NOTICE
        if self.subtitle_lang and not self.audio_only:
            opts.update({
                "writesubtitles": True,
                "writeautomaticsub": True,
                "subtitleslangs": [self.subtitle_lang],
                "subtitlesformat": "srt/best",
            })
            if ff:
                post.append({"key": "FFmpegSubtitlesConvertor",
                             "format": "srt"})
        if post:
            opts["postprocessors"] = post
        try:
            try:
                info, used_browser = extract_with_cookie_retry(
                    opts, self.url, download=True)
            except Exception as exc:
                # Picked selector unavailable on this site (common on
                # IG/X where formats differ from the probe): fall back
                # to best single file instead of failing the download.
                if selector in ("best", _BEST_COMBINED) or \
                        "format" not in str(exc).lower():
                    raise
                # Retry at the requested height natively before
                # giving up to best-combined, so a 2160p pick does
                # not silently collapse to a 720p combined file.
                m = re.search(r"height=(\d+)|height<=(\d+)", selector)
                native = _native_selector(
                    int(m.group(1) or m.group(2))) if m else None
                try:
                    if not native or native == selector:
                        raise exc
                    opts = dict(opts, format=native)
                    info, used_browser = extract_with_cookie_retry(
                        opts, self.url, download=True)
                except Exception:
                    opts = dict(opts, format=_BEST_COMBINED)
                    info, used_browser = extract_with_cookie_retry(
                        opts, self.url, download=True)
            if used_browser and not self.notice:
                self.notice = (
                    f"Site asked for a sign-in check — downloaded "
                    f"using your {used_browser.capitalize()} cookies.")
            with yt_dlp.YoutubeDL(opts) as ydl:
                final = ydl.prepare_filename(info) if info else self.dest_path
            if self.audio_only and ff:
                final = os.path.splitext(final)[0] + ".mp3"
            if not os.path.exists(final):
                # Merged/converted output can land with a different
                # extension than prepare_filename predicted; find the
                # real file by stem rather than reporting a phantom.
                for name in os.listdir(self.dest_dir):
                    if os.path.splitext(name)[0] == stem and \
                            not name.endswith((".part", ".srt", ".vtt",
                                              ".jpg", ".png", ".webp")):
                        final = os.path.join(self.dest_dir, name)
                        break
            self.dest_path = final
            self.filename = os.path.basename(final)
            if os.path.exists(final):
                self.total_size = os.path.getsize(final)
                self.downloaded = self.total_size
            self.status = "complete"
        except _StopDownload:
            self.status = "cancelled" if self._cancel.is_set() else "paused"
        except Exception as exc:  # noqa: BLE001
            if self._cancel.is_set():
                self.status = "cancelled"
            elif self._pause.is_set():
                self.status = "paused"
            else:
                self.status = "error"
                # VideoProbeError here = already plain language
                # (anti-bot after the cookie retry ran out).
                self.error = (str(exc) if isinstance(exc, VideoProbeError)
                              else friendly_error(str(exc)))

    # -- controls --------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._pause.clear()
        self._cancel.clear()
        self.error = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        if self.status == "downloading":
            self._pause.set()   # hook aborts; partial file kept for resume

    def resume(self) -> None:
        if self.status in ("paused", "error", "queued", "cancelled"):
            self.start()        # continuedl picks up the .part file

    def cancel(self, delete_parts: bool = False) -> None:
        self._cancel.set()
        self._pause.clear()
        if self.status in ("queued", "paused"):
            self.status = "cancelled"
        if delete_parts:
            stem = os.path.splitext(self.dest_path)[0]
            for name in os.listdir(self.dest_dir) \
                    if os.path.isdir(self.dest_dir) else []:
                if name.startswith(os.path.basename(stem)) and \
                        (name.endswith(".part") or ".part-" in name):
                    try:
                        os.remove(os.path.join(self.dest_dir, name))
                    except OSError:
                        pass

    def wait(self, timeout: float | None = None) -> str:
        if self._thread:
            self._thread.join(timeout)
        return self.status


# ---------------------------------------------------------------------
# Converter (v1.9.0): re-encode a local video/audio file with ffmpeg.
# 2K+ downloads stay native AV1/VP9; this is how they become
# Premiere-safe H.264 (or H.265 / ProRes / VP9 / MP3 / WAV). Only
# presets whose encoder actually exists in the installed ffmpeg are
# offered — checked against `ffmpeg -encoders`, never assumed.
# ---------------------------------------------------------------------

CONVERT_PRESETS = [
    {"id": "h264", "label": "H.264 MP4 — Premiere-safe",
     "desc": "Best for Premiere Pro / editing: opens everywhere.",
     "encoder": "libx264", "ext": ".mp4", "suffix": " (H.264)",
     "args": ["-c:v", "libx264", "-preset", "medium", "-crf", "18",
              "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
              "-movflags", "+faststart"]},
    {"id": "h265", "label": "H.265 / HEVC MP4 — smaller file",
     "desc": "About half the size of H.264; slower to convert, "
             "not every editor reads it.",
     "encoder": "libx265", "ext": ".mp4", "suffix": " (H.265)",
     "args": ["-c:v", "libx265", "-preset", "medium", "-crf", "20",
              "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
              "-c:a", "aac", "-b:a", "192k",
              "-movflags", "+faststart"]},
    {"id": "prores", "label": "ProRes 422 HQ MOV — editing master",
     "desc": "Huge file, silky timeline scrubbing in Premiere / "
             "DaVinci. For serious edits, not sharing.",
     "encoder": "prores_ks", "ext": ".mov", "suffix": " (ProRes)",
     "args": ["-c:v", "prores_ks", "-profile:v", "3",
              "-pix_fmt", "yuv422p10le", "-c:a", "pcm_s16le"]},
    {"id": "vp9", "label": "VP9 WebM — for the web",
     "desc": "Small web-friendly file for browsers / uploads; "
             "Premiere does not read it.",
     "encoder": "libvpx-vp9", "also": ["libopus"],
     "ext": ".webm", "suffix": " (VP9)",
     "args": ["-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0",
              "-row-mt", "1", "-c:a", "libopus", "-b:a", "128k"]},
    {"id": "mp3", "label": "MP3 audio only",
     "desc": "Extract just the sound as an MP3.",
     "encoder": "libmp3lame", "ext": ".mp3", "suffix": "",
     "args": ["-vn", "-c:a", "libmp3lame", "-b:a", "192k"]},
    {"id": "wav", "label": "WAV audio only",
     "desc": "Extract just the sound, lossless, for editing.",
     "encoder": "pcm_s16le", "ext": ".wav", "suffix": "",
     "args": ["-vn", "-c:a", "pcm_s16le"]},
]

CONVERT_INPUT_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v",
                      ".ts", ".wmv", ".flv", ".mp3", ".m4a", ".wav",
                      ".flac", ".ogg", ".opus"}

_encoder_cache: dict = {}


def _ffmpeg_encoders(ff: str) -> set:
    """Encoder names in this ffmpeg build (cached per binary path)."""
    if ff in _encoder_cache:
        return _encoder_cache[ff]
    names = set()
    try:
        out = subprocess.run([ff, "-hide_banner", "-encoders"],
                             capture_output=True, text=True,
                             timeout=15).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and len(parts[0]) == 6:
                names.add(parts[1])
    except Exception:
        pass
    _encoder_cache[ff] = names
    return names


def convert_presets() -> list[dict]:
    """Presets this machine can actually encode (ffmpeg checked)."""
    ff = ffmpeg_path()
    if not ff:
        return []
    encoders = _ffmpeg_encoders(ff)
    return [{k: p[k] for k in ("id", "label", "desc", "ext")}
            for p in CONVERT_PRESETS
            if p["encoder"] in encoders
            and all(e in encoders for e in p.get("also", []))]


def _probe_duration(path: str, ff: str) -> float | None:
    """Media duration in seconds via ffprobe, else ffmpeg -i."""
    probe = shutil.which("ffprobe")
    if not probe and os.path.dirname(ff):
        cand = os.path.join(os.path.dirname(ff),
                            "ffprobe.exe" if os.name == "nt"
                            else "ffprobe")
        probe = cand if os.path.isfile(cand) else None
    if probe:
        try:
            out = subprocess.run(
                [probe, "-v", "error", "-show_entries",
                 "format=duration", "-of", "csv=p=0", path],
                capture_output=True, text=True, timeout=20).stdout
            return float(out.strip())
        except Exception:
            pass
    try:
        err = subprocess.run([ff, "-hide_banner", "-i", path],
                             capture_output=True, text=True,
                             timeout=20).stderr
        m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", err)
        if m:
            return (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                    + float(m.group(3)))
    except Exception:
        pass
    return None


def convert_output_path(src: str, preset: dict) -> str:
    """<stem><suffix><ext> next to the source, never overwriting."""
    folder = os.path.dirname(os.path.abspath(src))
    stem = os.path.splitext(os.path.basename(src))[0]
    base = stem + preset["suffix"]
    candidate = os.path.join(folder, base + preset["ext"])
    n = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{base} ({n}){preset['ext']}")
        n += 1
    return candidate


class ConvertJob:
    """One ffmpeg conversion with progress + cancel.

    Same status vocabulary as downloads (queued / converting /
    complete / error / cancelled) so the UI renders it the same way.
    The original file is never touched or deleted."""

    _slots = threading.Semaphore(2)  # max 2 encodes at once

    def __init__(self, src: str, preset_id: str):
        preset = next((p for p in CONVERT_PRESETS
                       if p["id"] == preset_id), None)
        if preset is None:
            raise ValueError(f"Unknown convert preset {preset_id!r}")
        if not os.path.isfile(src):
            raise ValueError("That file no longer exists.")
        if os.path.splitext(src)[1].lower() not in CONVERT_INPUT_EXTS:
            raise ValueError("That file type can't be converted.")
        ff = ffmpeg_path()
        if not ff:
            raise ValueError("ffmpeg is not installed — re-run SETUP.")
        encoders = _ffmpeg_encoders(ff)
        if preset["encoder"] not in encoders or not all(
                e in encoders for e in preset.get("also", [])):
            raise ValueError(
                f"This ffmpeg build has no {preset['encoder']} encoder.")
        self.id = "c" + secrets.token_hex(8)
        self.src = os.path.abspath(src)
        self.preset = preset
        self.filename = os.path.basename(src)
        self.output_path = convert_output_path(src, preset)
        self.output_name = os.path.basename(self.output_path)
        self.status = "queued"
        self.error: str | None = None
        self.progress: float | None = None
        self._proc: subprocess.Popen | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        if self.status == "queued":
            self.status = "cancelled"

    def wait(self, timeout: float | None = None) -> str:
        if self._thread:
            self._thread.join(timeout)
        return self.status

    def _run(self) -> None:
        with ConvertJob._slots:
            if self._cancel.is_set():
                self.status = "cancelled"
                return
            ff = ffmpeg_path()
            duration = _probe_duration(self.src, ff)
            self.status = "converting"
            self.progress = 0.0 if duration else None
            cmd = [ff, "-hide_banner", "-nostdin", "-y",
                   "-i", self.src, *self.preset["args"],
                   "-progress", "pipe:1", "-nostats",
                   self.output_path]
            tail: list[str] = []
            try:
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                    **({"creationflags": subprocess.CREATE_NO_WINDOW}
                       if os.name == "nt" else {}))

                def drain_err():
                    for line in self._proc.stderr:
                        tail.append(line.rstrip())
                        del tail[:-12]

                threading.Thread(target=drain_err, daemon=True).start()
                for line in self._proc.stdout:
                    if self._cancel.is_set():
                        self._proc.terminate()
                        break
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_ms" and duration:
                        try:
                            done = int(value) / 1_000_000
                            self.progress = min(
                                0.99, max(0.0, done / duration))
                        except ValueError:
                            pass
                rc = self._proc.wait()
            except Exception as exc:  # noqa: BLE001
                self.status, self.error = "error", str(exc)
                return
            if self._cancel.is_set():
                self.status = "cancelled"
                try:
                    os.remove(self.output_path)  # partial encode
                except OSError:
                    pass
            elif rc == 0 and os.path.isfile(self.output_path):
                self.progress = 1.0
                self.status = "complete"
            else:
                self.status = "error"
                self.error = (tail[-1] if tail
                              else "ffmpeg conversion failed.")
                try:
                    os.remove(self.output_path)
                except OSError:
                    pass

