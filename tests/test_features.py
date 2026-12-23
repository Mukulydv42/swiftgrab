#!/usr/bin/env python3
"""Feature tests: playlist, MP3 tags, subtitles, IG/X/Reddit, yt-dlp update."""
import hashlib, io, os, sys, tempfile, zipfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import video, ytdlp_update
from unittest.mock import patch

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

# 7: hosts recognised as video pages + cookie retry scoped
for url in ("https://www.instagram.com/reel/ABC/",
            "https://instagr.am/p/ABC/",
            "https://x.com/u/status/1", "https://twitter.com/u/status/1",
            "https://www.reddit.com/r/videos/comments/a/b/",
            "https://v.redd.it/abc"):
    check(f"video page {url}", video.is_video_page(url))
    check(f"cookie retry {url}", video.cookie_retry_allowed(url))

# subtitles listing
subs = video._subtitle_languages({
    "subtitles": {"hi": [{"name": "Hindi"}], "en": [{"name": "English"}]},
    "automatic_captions": {"en": [{"name": "English (auto)"}],
                           "fr": [{"name": "French"}]}})
check("subs manual en first", subs[0]["lang"] == "en" and not subs[0]["auto"])
check("subs dedupe + auto", [s["lang"] for s in subs] == ["en", "hi", "fr"])

# playlist probe (mocked yt-dlp)
fake = {"_type": "playlist", "title": "My List", "uploader": "Me",
        "entries": [{"url": "https://www.youtube.com/watch?v=a", "title": "A"},
                    {"url": "b", "title": "B"}, None]}
with patch.object(video, "_extract_with_timeout", return_value=(fake, None)), \
     patch.object(video, "validate_public_url", lambda u, allow_private=False: u):
    info = video.probe_video("https://www.youtube.com/playlist?list=PLx")
check("playlist detected", info["is_playlist"] and info["playlist_count"] == 2)
check("playlist entry url fixed", info["entries"][1]["url"].endswith("watch?v=b"))
check("playlist options incl mp3", any(o.get("audio_only") for o in info["options"]))

# download opts: capture via fake extract
def capture(**kw):
    seen = {}
    def fake_extract(opts, url, download):
        seen.update(opts); return ({"title": "t"}, None)
    with tempfile.TemporaryDirectory() as d, \
         patch.object(video, "extract_with_cookie_retry", fake_extract), \
         patch.object(video, "ffmpeg_path", lambda: "/usr/bin/ffmpeg"), \
         patch.object(video, "validate_public_url", lambda u, allow_private=False: u):
        dl = video.VideoDownload("https://youtu.be/x", d, "Song",
                                 "bestaudio/best", **kw)
        dl._run()
    return seen

opts = capture(audio_only=True)
keys = [p["key"] for p in opts.get("postprocessors", [])]
check("mp3 extract+metadata+thumbnail",
      keys == ["FFmpegExtractAudio", "FFmpegMetadata",
               "FFmpegThumbnailsConvertor", "EmbedThumbnail"]
      and opts.get("writethumbnail"))
opts = capture(subtitle_lang="en")
check("subtitle opts srt", opts.get("writesubtitles")
      and opts.get("subtitleslangs") == ["en"]
      and any(p["key"] == "FFmpegSubtitlesConvertor"
              for p in opts.get("postprocessors", [])))

# yt-dlp auto-update: install wheel, throttle, version compare
with tempfile.TemporaryDirectory() as d:
    wheel = os.path.join(d, "w.whl")
    with zipfile.ZipFile(wheel, "w") as z:
        z.writestr("yt_dlp/__init__.py", "")
        z.writestr("yt_dlp/version.py", "__version__='2099.01.01'")
        z.writestr("../evil.py", "x")
        z.writestr("other/x.py", "x")
    root = os.path.join(d, "root")
    ytdlp_update.install_wheel(wheel, "2099.01.01", root)
    check("wheel extracted yt_dlp only",
          os.path.isfile(os.path.join(root, "2099.01.01", "yt_dlp", "__init__.py"))
          and not os.path.exists(os.path.join(root, "2099.01.01", "other"))
          and not os.path.exists(os.path.join(d, "evil.py")))
    check("activate finds it", ytdlp_update.activate_latest(root).endswith("2099.01.01"))
    sys.path.remove(os.path.join(root, "2099.01.01"))
    r1 = ytdlp_update.maybe_update("2026.12.12", root=root)
    r2 = ytdlp_update.maybe_update("2026.12.12", root=root)
    check("weekly throttle", r1["checked"] in (True, False) and not r2["checked"])
check("version compare", ytdlp_update.version_key("2026.12.12")
      > ytdlp_update.version_key("2026.9.1"))


# --- playlist vs Mix (v1.8.2) ---
check("mix RD", video.playlist_kind("https://www.youtube.com/watch?v=x&list=RDabc") == "mix")
check("mix RDMM", video.playlist_kind("https://www.youtube.com/watch?v=x&list=RDMMx") == "mix")
check("real PL", video.playlist_kind("https://www.youtube.com/watch?v=x&list=PLabc") == "playlist")
check("album OLAK", video.playlist_kind("https://music.youtube.com/watch?v=x&list=OLAK5uy_x") == "playlist")
single = {"title": "Song", "uploader": "A", "duration": 10, "formats": [
    {"height": 720, "vcodec": "avc", "acodec": "mp4a", "filesize": 100}]}
def probe_mock(url, info, **kw):
    with patch.object(video, "_extract_with_timeout", return_value=(info, None)) as ex, \
         patch.object(video, "validate_public_url", lambda u, allow_private=False: u):
        r = video.probe_video(url, **kw)
        return r, ex.call_args[0][0]
r, o = probe_mock("https://www.youtube.com/watch?v=x&list=RDabc", single)
check("mix shows playing video only", not r["is_playlist"] and r["is_mix"] and not r["playlist_available"] and o["noplaylist"])
r, o = probe_mock("https://www.youtube.com/watch?v=x&list=PLabc", single)
check("watch+PL shows video first + playlist button", not r["is_playlist"] and r["playlist_available"] and o["noplaylist"])
r, o = probe_mock("https://www.youtube.com/watch?v=x&list=PLabc", fake, want_playlist=True)
check("playlist button probes playlist", r["is_playlist"] and not o["noplaylist"])
try:
    probe_mock("https://www.youtube.com/watch?v=x&list=RDabc", fake, want_playlist=True)
    check("mix playlist refused", False)
except video.VideoProbeError:
    check("mix playlist refused", True)

# --- v1.8.3: IG login gate retries with cookies; probe never stuck ---
for msg in ("ERROR: [instagram] x: Requested content is not available, "
            "rate-limit reached or login required",
            "ERROR: [instagram] x: login required",
            "ERROR: [instagram] x: Empty media response"):
    check(f"IG login gate is cookie-retry trigger: {msg[20:50]}",
          video.is_antibot_error(msg)
          and video.cookie_retry_allowed("https://www.instagram.com/reel/ABC/"))
check("IG friendly login msg mentions browser sign-in",
      "Sign into the site" in video.friendly_error("login required"))
import app as appmod, tempfile as _tf, time as _time
with _tf.TemporaryDirectory() as _d:
    _sg = appmod.SwiftGrab(settings_file=os.path.join(_d, "settings.json"))
    with patch.object(appmod, "probe_video",
                      side_effect=RuntimeError("boom")):
        _r = _sg._probe("https://www.instagram.com/reel/ABC/")
        for _ in range(50):
            if _sg.pending[_r["probe_id"]]["status"] != "probing":
                break
            _time.sleep(0.05)
    check("probe exception -> error, never stuck probing",
          _sg.pending[_r["probe_id"]]["status"] == "error")
    with patch.object(appmod, "probe_video",
                      return_value={"title": "x", "options": []}):
        _r = _sg._probe("https://www.youtube.com/watch?v=x")
        for _ in range(50):
            if _sg.pending[_r["probe_id"]]["status"] != "probing":
                break
            _time.sleep(0.05)
    check("probe with no options -> error sheet, not blank",
          _sg.pending[_r["probe_id"]]["status"] == "error")


# --- v1.8.4: IG canonicalisation, format-error probe, X timeout ---
for raw, want in (
    ("https://www.instagram.com/reel/ABC123/?igsh=xyz",
     "https://www.instagram.com/reel/ABC123/"),
    ("https://www.instagram.com/some.user/reel/ABC123/",
     "https://www.instagram.com/reel/ABC123/"),
    ("https://www.instagram.com/reels/ABC123/",
     "https://www.instagram.com/reel/ABC123/"),
    ("https://instagr.am/p/XYZ_9-1/?utm_source=share",
     "https://www.instagram.com/p/XYZ_9-1/"),
    ("https://x.com/u/status/123", "https://x.com/u/status/123")):
    check(f"normalize {raw[:45]}", video.normalize_video_url(raw) == want)
r, o = probe_mock("https://www.instagram.com/user/reel/ABC/?igsh=z", single)
check("probe ignores format errors (IG)",
      o.get("ignore_no_formats_error") is True and r["options"])
check("probe timeout capped 45s", video.PROBE_TIMEOUT_SECONDS <= 45)
# v1.8.6: generic extract failures cookie-retry ONLY on Instagram
# (its login gate in disguise); elsewhere they must fail fast
# instead of starting a 4-browser cookie marathon that spins.
for msg in ("ERROR: Unable to extract video",
            "ERROR: Requested format is not available"):
    check(f"IG extract failure cookie-retries: {msg[7:30]}",
          video.is_antibot_error(msg, "https://www.instagram.com/reel/A/"))
    check(f"X extract failure fails fast: {msg[7:30]}",
          not video.is_antibot_error(msg, "https://x.com/u/status/1"))

check("Reddit auth-required cookie-retries",
      video.is_antibot_error("Account authentication is required. Use --cookies-from-browser"))

# --- v1.8.9: Premiere codec fix — H.264 (avc1) + AAC (mp4a) first,
# never AV1/VP9-in-MP4 (Premiere imports those as audio-only) ---
sel = video._premiere_selector(1080)
check("selector prefers avc1+mp4a first",
      sel.startswith("bestvideo[height<=1080][vcodec^=avc1]"
                     "+bestaudio[acodec^=mp4a]"))
check("selector excludes av01/vp9 mp4 fallback",
      "[vcodec!*=av01][vcodec!*=vp9]" in sel)
check("selector keeps any-codec fallback",
      "/bestvideo[height<=1080]+bestaudio" in sel)
check("combined selector prefers avc1",
      video._combined_selector(sel).startswith(
          "best[height<=1080][vcodec^=avc1]"))
check("is_h264", video._is_h264("avc1.640028") and video._is_h264("h264")
      and not video._is_h264("av01.0.08M.08") and not video._is_h264("vp9"))
check("playlist selectors premiere-safe",
      all("vcodec^=avc1" in o["selector"]
          for o in video._playlist_options(True) if not o.get("audio_only")))
# probe: 2160 AV1-only + 1080 avc1 -> label admits H.264 cap
mixed = {"title": "T", "uploader": "U", "duration": 10, "formats": [
    {"height": 2160, "vcodec": "av01.0.12M.08", "acodec": "none",
     "ext": "mp4", "filesize": 900},
    {"height": 1080, "vcodec": "avc1.640028", "acodec": "none",
     "ext": "mp4", "filesize": 500},
    {"height": None, "vcodec": "none", "acodec": "mp4a.40.2",
     "ext": "m4a", "filesize": 50}]}
with patch.object(video, "_extract_with_timeout",
                  return_value=(mixed, None)), \
     patch.object(video, "validate_public_url",
                  lambda u, allow_private=False: u), \
     patch.object(video, "have_ffmpeg", lambda: True):
    r = video.probe_video("https://www.youtube.com/watch?v=x")
top = r["options"][0]
# v1.9.0: 2K+ downloads native (AV1) — no H.264 cap; Converter
# makes the Premiere-safe copy. 1080p stays H.264-first.
check("2160 label shows native AV1, no cap",
      "2160p" in top["label"] and "AV1" in top["label"]
      and "H.264 max" not in top["label"])
check("2160 selector is native exact-height",
      top["selector"].startswith("bestvideo[height=2160]+bestaudio[acodec^=mp4a]"))
check("native selector fallbacks",
      "/bestvideo[height<=2160]+bestaudio" in video._native_selector(2160))
check("codec names", video._codec_name("av01.0.12M.08") == "AV1"
      and video._codec_name("vp09.00.51.08") == "VP9"
      and video._codec_name("avc1.640028") == "H.264")
opt1080 = [o for o in r["options"] if o["label"].startswith("1080p")][0]
check("1080 label H.264 + premiere selector",
      "H.264" in opt1080["label"]
      and "vcodec^=avc1" in opt1080["selector"])

# --- v1.9.0 converter: presets only when encoder exists, output
# naming never overwrites, original kept ---
import os as _os, tempfile as _tf
presets = {p["id"]: p for p in video.CONVERT_PRESETS}
check("converter presets cover h264/h265/prores/vp9/mp3/wav",
      set(presets) == {"h264", "h265", "prores", "vp9", "mp3", "wav"})
check("every preset has one-line desc",
      all(p.get("desc") for p in presets.values()))
with _tf.TemporaryDirectory() as td:
    srcf = _os.path.join(td, "clip.mp4")
    open(srcf, "wb").write(b"x")
    out1 = video.convert_output_path(srcf, presets["h264"])
    check("convert output next to source, new name",
          out1 == _os.path.join(td, "clip (H.264).mp4"))
    open(out1, "wb").write(b"y")
    check("convert output never overwrites",
          video.convert_output_path(srcf, presets["h264"])
          == _os.path.join(td, "clip (H.264) (2).mp4"))
    check("mp3 output ext",
          video.convert_output_path(srcf, presets["mp3"]).endswith(".mp3"))
    try:
        video.ConvertJob(srcf, "nope")
        check("unknown preset rejected", False)
    except ValueError:
        check("unknown preset rejected", True)
    try:
        video.ConvertJob(_os.path.join(td, "gone.mp4"), "h264")
        check("missing file rejected", False)
    except ValueError:
        check("missing file rejected", True)
print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
