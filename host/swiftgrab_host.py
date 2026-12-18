#!/usr/bin/env python3
"""SwiftGrab native-messaging host.

Chrome starts this when the extension asks. It launches the SwiftGrab app
(app.py --no-open) in the background if it isn't already running, then
replies. Protocol: 4-byte little-endian length + JSON, per Chrome docs.
Messages: {"action": "launch"} -> {"ok": true, "launched": bool}
          {"action": "open"}   -> launch/show the app WINDOW
          {"action": "ping"}   -> {"ok": true, "app_running": bool}
          {"action": "token"}  -> {"ok": true, "token": str}
              Per-install API token read from settings.json, handed
              only to the pinned extension (allowed_origins) so it
              can authenticate to the local API (audit H1).
"""
import json
import struct
import subprocess
import sys
import urllib.request
from pathlib import Path

# Frozen (.exe) install: __file__ is inside PyInstaller's temp
# extraction dir, so anchor on the exe location instead. Installed
# layout: {app}\host\swiftgrab_host.exe, {app}\SwiftGrab.exe.
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent.parent
else:
    ROOT = Path(__file__).resolve().parent.parent  # download-manager/
PING = "http://127.0.0.1:8765/ping"
MAX_MESSAGE = 1024 * 1024  # 1 MB native-message cap (audit L3)


def app_running():
    try:
        with urllib.request.urlopen(PING, timeout=1) as r:
            return json.load(r).get("app") == "SwiftGrab"
    except Exception:
        return False


def _spawn(args):
    kwargs = dict(cwd=str(ROOT), stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP |
                                   subprocess.CREATE_NO_WINDOW)
    # Frozen (.exe) install: SwiftGrab.exe sits next to the host or one
    # level up. Prefer it so no Python install is needed at all.
    for exe in (ROOT / "SwiftGrab.exe", ROOT.parent / "SwiftGrab.exe",
                Path(__file__).resolve().parent / "SwiftGrab.exe"):
        if exe.exists():
            subprocess.Popen([str(exe)] + args, **kwargs)
            return True
    if sys.platform.startswith("win"):
        python = "pyw"  # py launcher, windowless; avoids Store stub
    else:
        kwargs["start_new_session"] = True
        python = sys.executable or "python3"
    try:
        subprocess.Popen([python, str(ROOT / "app.py")] + args, **kwargs)
    except OSError:
        if not sys.platform.startswith("win"):
            raise
        subprocess.Popen(["pythonw", str(ROOT / "app.py")] + args, **kwargs)
    return True


def read_token():
    """API token from settings.json (next to SwiftGrab.exe when frozen,
    in the app folder otherwise). Empty string if not created yet."""
    for candidate in (ROOT / "settings.json",
                      ROOT.parent / "settings.json"):
        try:
            token = json.loads(candidate.read_text(encoding="utf-8")) \
                .get("api_token", "")
            if isinstance(token, str) and len(token) >= 32:
                return token
        except Exception:
            continue
    return ""


def launch_app():
    if app_running():
        return False
    return _spawn(["--no-open"])


def open_app():
    """Show the app window. If the engine is already running, ask it
    to reveal its window (/api/show); the spawned copy also does
    this itself and exits, so either path works."""
    if app_running():
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:8765/api/show", data=b"{}",
                headers={"Content-Type": "application/json",
                         "X-SwiftGrab-Token": read_token()})
            with urllib.request.urlopen(req, timeout=2) as r:
                if json.load(r).get("window"):
                    return True
        except Exception:
            pass
    return _spawn([])  # no --no-open: native window mode


def read_message():
    raw = sys.stdin.buffer.read(4)
    if len(raw) < 4:
        return None
    (length,) = struct.unpack("<I", raw)
    if length > MAX_MESSAGE:
        raise ValueError("native message too large")
    return json.loads(sys.stdin.buffer.read(length).decode("utf-8"))


def send_message(obj):
    data = json.dumps(obj).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
    sys.stdout.buffer.flush()


def main():
    while True:
        try:
            msg = read_message()
        except Exception:
            return
        if msg is None:
            return
        action = (msg or {}).get("action")
        try:
            if action == "launch":
                send_message({"ok": True, "launched": launch_app()})
            elif action == "open":
                send_message({"ok": True, "launched": open_app()})
            elif action == "ping":
                send_message({"ok": True, "app_running": app_running()})
            elif action == "token":
                # Launch first so a fresh install creates settings.json
                # (and its token) before we try to read it.
                if not read_token():
                    launch_app()
                    import time
                    for _ in range(25):
                        if read_token():
                            break
                        time.sleep(0.2)
                token = read_token()
                send_message({"ok": bool(token), "token": token})
            else:
                send_message({"ok": False, "error": "unknown action"})
        except Exception as e:  # never crash without replying
            send_message({"ok": False, "error": str(e)})


if __name__ == "__main__":
    main()
