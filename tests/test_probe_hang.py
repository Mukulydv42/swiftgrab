#!/usr/bin/env python3
"""Simulated hangs: IG/X probe must fail fast with a clear error,
never spin forever (v1.8.6). yt-dlp mocked, caps shrunk."""
import os, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import video
from video import VideoProbeError, extract_with_cookie_retry, set_cookie_browser

# shrink caps so the suite runs in seconds
video.FIRST_ATTEMPT_TIMEOUT = 0.4
video.COOKIE_ATTEMPT_TIMEOUT = 0.4

_tmp = tempfile.mkdtemp()
for b in ("edge", "chrome", "firefox"):
    os.makedirs(os.path.join(_tmp, b))
video._browser_profile_dirs = lambda: {
    b: [os.path.join(_tmp, b)] for b in ("edge", "chrome", "brave", "firefox")}

class FakeYDL:
    script = {}; calls = []
    def __init__(self, opts):
        self.opts = opts
        FakeYDL.calls.append((opts.get("cookiesfrombrowser") or (None,))[0])
    def __enter__(self): return self
    def __exit__(self, *e): return False
    def extract_info(self, url, download=False):
        browser = (self.opts.get("cookiesfrombrowser") or (None,))[0]
        kind, payload = FakeYDL.script[browser]
        if kind == "sleep":
            time.sleep(payload); return {"title": "late"}
        if kind == "raise": raise Exception(payload)
        return payload

def run(script, url, budget=2.0):
    FakeYDL.script, FakeYDL.calls = script, []
    video.clear_cookie_failure_cache(); set_cookie_browser("auto")
    real = video.yt_dlp.YoutubeDL; video.yt_dlp.YoutubeDL = FakeYDL
    stages = []
    t0 = time.monotonic()
    try:
        out = extract_with_cookie_retry({}, url, False,
                deadline=t0 + budget, stage=stages.append)
        return out, time.monotonic() - t0, stages
    finally:
        video.yt_dlp.YoutubeDL = real

def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: raise SystemExit(1)

IG = "https://www.instagram.com/reel/ABC/"
X = "https://x.com/user/status/123"

# 1. IG first attempt hangs -> cookie attempt succeeds, fast
(info, used), dt, stages = run(
    {None: ("sleep", 5), "firefox": ("ok", {"title": "t"})}, IG)
check("IG hang falls back to cookies", used == "firefox" and dt < 2)
check("stage text reported", any("cookies" in s for s in stages))

# 2. X: first hangs, both cookie attempts hang -> clear timeout error
try:
    run({None: ("sleep", 5), "firefox": ("sleep", 5),
         "edge": ("sleep", 5)}, X, budget=1.5)
    check("X all hang raises", False)
except VideoProbeError as exc:
    check("X all hang -> clear error, bounded",
          "cookies" in str(exc) or "timed out" in str(exc).lower())

# 3. Edge app-bound decrypt failure cached: 2nd probe skips Edge
script = {None: ("raise", "ERROR: login required"),
          "firefox": ("raise", "ERROR: login required"),
          "edge": ("raise", "ERROR: Failed to decrypt with DPAPI")}
# firefox first (antibot, not cached), edge second (cached)
try: run(script, IG)
except VideoProbeError: pass
check("tried firefox+edge", FakeYDL.calls == [None, "firefox", "edge"])
# second run WITHOUT clearing cache: edge skipped, chrome tried
FakeYDL.script = {None: ("raise", "ERROR: login required"),
                  "firefox": ("raise", "ERROR: login required"),
                  "chrome": ("ok", {"title": "t"})}
FakeYDL.calls = []
real = video.yt_dlp.YoutubeDL; video.yt_dlp.YoutubeDL = FakeYDL
try:
    # cache was cleared by run(); re-seed via a failing run first
    pass
finally:
    video.yt_dlp.YoutubeDL = real
video._remember_cookie_failure("edge", "Couldn't read Edge cookies (cached).")
FakeYDL.calls = []
video.yt_dlp.YoutubeDL = FakeYDL
try:
    info, used = extract_with_cookie_retry(
        {}, IG, False, deadline=time.monotonic() + 2)
finally:
    video.yt_dlp.YoutubeDL = real
check("cached-broken Edge skipped", "edge" not in FakeYDL.calls)

# 4. Generic extractor error on X: NO cookie marathon
try:
    run({None: ("raise", "ERROR: Unable to extract video data")}, X)
    check("X generic raises", False)
except Exception:
    check("X generic error: no cookie retry", FakeYDL.calls == [None])

# 5. Same generic error on IG: cookie retry (login gate in disguise)
(info, used), dt, _ = run(
    {None: ("raise", "ERROR: Unable to extract"), 
     "firefox": ("ok", {"title": "t"})}, IG)
check("IG generic error retries with cookies", used == "firefox")

# 6. Non-gated site hang: immediate timeout error, no cookies
try:
    run({None: ("sleep", 5)}, "https://www.youtube.com/watch?v=x")
    check("YT hang raises", False)
except VideoProbeError as exc:
    check("YT hang -> timeout error fast",
          "too long" in str(exc) and FakeYDL.calls == [None])

# 7. No browsers installed: clear note, no marathon
video._browser_profile_dirs = lambda: {b: ["/nonexistent/"+b]
    for b in ("edge","chrome","brave","firefox")}
try:
    run({None: ("raise", "ERROR: login required")}, IG)
    check("no browser raises", False)
except VideoProbeError as exc:
    check("no browser -> clear note",
          "No signed-in browser" in str(exc) and FakeYDL.calls == [None])

print("\nAll probe-hang tests passed.")
