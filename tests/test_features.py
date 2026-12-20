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

print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
