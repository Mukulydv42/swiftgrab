#!/usr/bin/env python3
"""Dialog routing (v1.8.7): page button/right-click -> in-page dialog
only (no app window, not in app sheet); paste in app -> app sheet."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["HOME"] = tempfile.mkdtemp()
import app as appmod
from unittest.mock import patch

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

# Avoid real settings/download dirs + real probing.
with patch.object(appmod.SwiftGrab, "_load_settings", lambda s: None):
    sg = appmod.SwiftGrab()
sg.download_dir = tempfile.mkdtemp()
shown = []
sg.show_window = lambda: shown.append(1) or {"ok": True}

fake_info = {"title": "T", "options": [{"label": "720p", "selector": "x"}]}
import time
def add_and_wait(origin):
    with patch.object(appmod, "probe_video", return_value=dict(fake_info)), \
         patch.object(appmod, "validate_public_url", lambda u, allow_private=False: u):
        r = sg.add("https://www.youtube.com/watch?v=abc",
                   force_video=True, origin=origin)
    assert r["ok"], r
    for _ in range(100):
        e = sg.pending.get(r["probe_id"])
        if e and e["status"] == "ready": break
        time.sleep(0.02)
    return r["probe_id"]

# 1. On-video button / right-click: origin=page
pid_page = add_and_wait("page")
check("page probe does NOT pop app window", shown == [])
check("page probe origin tagged", sg.pending[pid_page]["origin"] == "page")
state = sg.state()
item = [p for p in state["pending"] if p["id"] == pid_page][0]
check("state carries origin=page (app UI filters it out)",
      item["origin"] == "page")

# 2. Paste in app: origin=app
pid_app = add_and_wait("app")
check("app paste brings app window forward", shown == [1])
check("app probe origin tagged", sg.pending[pid_app]["origin"] == "app")

# 3. Playlist re-probe keeps the dialog it started in
with patch.object(appmod, "probe_video", return_value=dict(fake_info)):
    r = sg.playlist_probe(pid_page)
check("playlist probe keeps page origin",
      sg.pending[r["probe_id"]]["origin"] == "page")

# 4. Junk origin coerced to app (never an invisible probe)
pid_junk = add_and_wait("whatever")
check("unknown origin -> app", sg.pending[pid_junk]["origin"] == "app")

# 5. Source-level routing contracts
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def read(*p): return open(os.path.join(root, *p)).read()
ui, content, bg = read("ui.html"), read("extension", "content.js"), \
    read("extension", "background.js")
check("app UI sends origin app + filters page probes",
      'origin: "app"' in ui and 'x.origin !== "page"' in ui)
check("in-page sheet sends origin page", 'origin: "page"' in content)
check("right-click opens page sheet via tab message",
      "swiftgrab-open-sheet" in bg and "openPageSheet" in bg)
check("right-click video no longer sendToApp directly",
      'else sendToApp(info.pageUrl, "video", false)' not in bg)
check("content script handles right-click sheet (video optional)",
      "swiftgrab-open-sheet" in content and "if (!sheet.video)" in content)

print("FAILS:", fails)
raise SystemExit(1 if fails else 0)
