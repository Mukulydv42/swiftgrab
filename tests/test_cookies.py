#!/usr/bin/env python3
"""Unit tests: anti-bot cookie retry, settings persistence, messages.

yt-dlp is mocked — no network, no real browser cookies. Run:
    python3 tests/test_cookies.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import video
from video import (VideoProbeError, antibot_message, cookie_candidates,
                   extract_with_cookie_retry, friendly_error,
                   is_antibot_error, set_cookie_browser)

ANTIBOT = ("ERROR: [youtube] abc: Sign in to confirm you're not a bot. "
           "This helps protect our community.")
FORBIDDEN = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
COOKIE_LOCKED = ("ERROR: Could not copy Chrome cookie database. "
                 "See https://github.com/yt-dlp/yt-dlp/issues/7271")


class FakeYDL:
    """Scripted YoutubeDL: behaviour keyed by cookiesfrombrowser."""

    script = {}   # browser-or-None -> ("ok", info) | ("raise", msg)
    calls = []

    def __init__(self, opts):
        self.opts = opts
        browser = (opts.get("cookiesfrombrowser") or (None,))[0]
        FakeYDL.calls.append(browser)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False):
        browser = (self.opts.get("cookiesfrombrowser") or (None,))[0]
        kind, payload = FakeYDL.script[browser]
        if kind == "raise":
            raise Exception(payload)
        return payload

    def prepare_filename(self, info):
        return "/tmp/fake.mp4"


def run(script, setting="auto"):
    FakeYDL.script, FakeYDL.calls = script, []
    video.clear_cookie_failure_cache()
    set_cookie_browser(setting)
    real = video.yt_dlp.YoutubeDL
    video.yt_dlp.YoutubeDL = FakeYDL
    try:
        return extract_with_cookie_retry({}, "https://youtu.be/x", False)
    finally:
        video.yt_dlp.YoutubeDL = real
        set_cookie_browser("auto")


# Pretend all four browsers are installed (auto = installed only,
# Firefox first since its cookies aren't app-bound encrypted).
import tempfile as _tf
_profile_tmp = _tf.mkdtemp()
for _b in ("edge", "chrome", "brave", "firefox"):
    os.makedirs(os.path.join(_profile_tmp, _b))
video._browser_profile_dirs = lambda: {
    b: [os.path.join(_profile_tmp, b)]
    for b in ("edge", "chrome", "brave", "firefox")}


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(1)


# detection / messages
check("antibot detected", is_antibot_error(ANTIBOT)
      and is_antibot_error(FORBIDDEN)
      and not is_antibot_error("ERROR: Video unavailable"))
msg = friendly_error(ANTIBOT)
check("friendly msg mentions VPN + sign-in",
      "VPN" in msg and "Signing into YouTube" in msg)
msg = antibot_message(["edge", "chrome"], ["Couldn't read Edge cookies…"])
check("antibot msg says what was tried",
      "retried with your Edge, Chrome sign-in cookies" in msg
      and "VPN" in msg)

# candidates
check("off -> no candidates", cookie_candidates("off") == [])
check("pinned browser", cookie_candidates("edge") == ["edge"])
check("auto = installed only, firefox first",
      cookie_candidates("auto") ==
      ["firefox", "edge", "chrome", "brave"])

# happy path: no cookies needed
info, used = run({None: ("ok", {"title": "t"})})
check("no retry when first try works",
      used is None and FakeYDL.calls == [None])

# anti-bot, then Edge cookies succeed
info, used = run({None: ("raise", ANTIBOT),
                  "edge": ("ok", {"title": "t"})}, setting="edge")
check("cookie retry succeeds", used == "edge"
      and FakeYDL.calls == [None, "edge"])

# anti-bot everywhere -> plain-language error naming what was tried
try:
    run({None: ("raise", FORBIDDEN), "edge": ("raise", ANTIBOT),
         "chrome": ("raise", ANTIBOT), "brave": ("raise", ANTIBOT),
         "firefox": ("raise", ANTIBOT)})
    check("all blocked raises", False)
except VideoProbeError as exc:
    check("all blocked raises friendly",
          "anti-bot" in str(exc) and "VPN" in str(exc)
          and "retried with your" in str(exc)
          and len(FakeYDL.calls) == 3)  # first + max 2 browsers

# cookie DB locked on first browser, next browser works
order = cookie_candidates("auto")
script = {None: ("raise", ANTIBOT), order[0]: ("raise", COOKIE_LOCKED),
          order[1]: ("ok", {"title": "t"})}
info, used = run(script)
check("locked cookie DB falls through to next browser",
      used == order[1])

# cookie DB locked everywhere -> note in final message
script = {None: ("raise", ANTIBOT)}
script.update({b: ("raise", COOKIE_LOCKED)
               for b in ("edge", "chrome", "brave", "firefox")})
try:
    run(script)
    check("all cookie-locked raises", False)
except VideoProbeError as exc:
    check("cookie-locked note is plain",
          "Couldn't read" in str(exc) and "losing" in str(exc))

# setting Off: no retry, original error propagates
try:
    run({None: ("raise", ANTIBOT)}, setting="off")
    check("off raises original", False)
except Exception as exc:  # noqa: BLE001
    check("off raises original, no cookie attempts",
          "not a bot" in str(exc) and FakeYDL.calls == [None])

# non-anti-bot errors never retry
try:
    run({None: ("raise", "ERROR: Video unavailable")})
    check("other errors raise", False)
except Exception as exc:  # noqa: BLE001
    check("other errors don't retry", FakeYDL.calls == [None])

# settings persistence (app.py)
from app import SwiftGrab  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "settings.json")
    app = SwiftGrab(settings_file=path)
    check("default cookie setting auto",
          app.settings()["cookie_browser"] == "auto")
    app.update_settings({"cookie_browser": "edge", "segments": 4})
    check("settings file written", os.path.isfile(path))
    app2 = SwiftGrab(settings_file=path)
    check("settings survive restart",
          app2.settings()["cookie_browser"] == "edge"
          and app2.settings()["segments"] == 4)
    check("video module follows setting",
          video.get_cookie_browser() == "edge")
    app2.update_settings({"cookie_browser": "bogus"})
    check("bogus setting rejected",
          app2.settings()["cookie_browser"] == "edge")
    with open(path, encoding="utf-8") as fh:
        check("settings json shape",
              json.load(fh)["cookie_browser"] == "edge")
set_cookie_browser("auto")

print("\nAll cookie-retry tests passed.")
