#!/usr/bin/env python3
"""Instagram direct extraction (v1.8.8): extension page-context
probe accepts only Meta CDN URLs; pick downloads direct file."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["HOME"] = tempfile.mkdtemp()
import app as appmod
from unittest.mock import patch

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

with patch.object(appmod.SwiftGrab, "_load_settings", lambda s: None):
    sg = appmod.SwiftGrab()
sg.download_dir = tempfile.mkdtemp()

CDN = "https://scontent.cdninstagram.com/v/t50.2886-16/reel.mp4?oh=x"
with patch.object(appmod, "validate_public_url",
                  lambda u, allow_private=False: u):
    r = sg.direct_probe({
        "page_url": "https://www.instagram.com/reel/DgpGhGLRTBc/",
        "title": "Reel title", "uploader": "riyanunfiltered",
        "duration": 30,
        "options": [{"url": CDN, "height": 1920, "label": "1920p MP4"},
                    {"url": "https://evil.example.com/x.mp4",
                     "height": 720, "label": "720p MP4"},
                    {"url": "http://scontent.cdninstagram.com/x.mp4",
                     "height": 360, "label": "360p MP4"}]})
check("direct probe ok", r.get("ok") and r.get("probe_id"))
entry = sg.pending[r["probe_id"]]
check("ready immediately", entry["status"] == "ready")
check("only https Meta CDN option kept",
      len(entry["info"]["options"]) == 1
      and entry["info"]["options"][0]["direct_url"] == CDN)
state = sg.state()
item = [p for p in state["pending"] if p["id"] == r["probe_id"]][0]
check("direct_url not exposed in state",
      "direct_url" not in str(item["info"]["options"]))

# pick -> direct segmented download queued with title filename
import engine as enginemod
with patch.object(enginemod, "validate_public_url",
                  lambda u, allow_private=False: u):
    r2 = sg.pick(r["probe_id"], 0)
check("pick ok", r2.get("ok") and r2.get("id"))
dl = [d for d in sg.manager.downloads if d.id == r2["id"]][0]
check("download is CDN url", dl.url == CDN)
check("filename from title", dl.filename == "Reel title.mp4")
dl.cancel()

# All-bad options rejected
with patch.object(appmod, "validate_public_url",
                  lambda u, allow_private=False: u):
    r3 = sg.direct_probe({"page_url": "x", "options": [
        {"url": "https://example.com/x.mp4", "label": "x"}]})
check("non-CDN rejected", not r3.get("ok"))

# Extension source contracts
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
content = open(os.path.join(root, "extension", "content.js")).read()
bg = open(os.path.join(root, "extension", "background.js")).read()
check("content extracts via IG API signed-in",
      "api/v1/media/" in content and "credentials" in content
      and "X-IG-App-ID" in content)
check("content posts direct-probe with fallback",
      "/api/direct-probe" in content and "/api/add" in content)
check("background allowlists direct-probe",
      "POST /api/direct-probe" in bg)

# Shortcode -> media id parity with JS BigInt decode
alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
mid = 0
for c in "DgpGhGLRTBc":
    mid = mid * 64 + alpha.index(c)
check("media id decode", mid == 4046794402822434908)

print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
