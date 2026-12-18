#!/usr/bin/env python3
"""
SwiftGrab — IDM-style desktop download manager (tkinter GUI).

Run:  python3 app.py

Also listens on http://127.0.0.1:8765 so the companion browser
extension can send URLs here:
    POST /add   {"url": "https://.../file.zip", "filename": "optional"}
    GET  /ping  -> {"app": "SwiftGrab", "ok": true}
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import tkinter as tk
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import filedialog, messagebox, simpledialog, ttk

from engine import (BlockedURLError, Download, DownloadManager,
                    human_size, human_time, validate_public_url)
from video import HAVE_YTDLP, VideoDownload, VideoProbeError, is_video_page, probe_video

PORT = 8765
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "settings.json")


def _api_token() -> str:
    """Same per-install token as app.py (audit H1): read or create it
    in settings.json so the extension/host flow works unchanged."""
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        data = {}
    token = data.get("api_token") if isinstance(data, dict) else None
    if not (isinstance(token, str) and len(token) >= 32):
        token = secrets.token_urlsafe(32)
        data = data if isinstance(data, dict) else {}
        data["api_token"] = token
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        except OSError:
            pass
    return token


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("SwiftGrab — Download Manager")
        self.geometry("920x520")
        self.minsize(760, 420)

        self.manager = DownloadManager(max_concurrent=3)
        self.download_dir = tk.StringVar(value=DEFAULT_DIR)
        self.segments = tk.IntVar(value=8)
        self.max_concurrent = tk.IntVar(value=3)
        self._rows: dict[str, Download] = {}   # tree item id -> Download

        self._build_ui()
        self._start_http_server()
        self.after(400, self._refresh)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self, padding=8)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="➕ Add URL",
                   command=self._add_url_dialog).pack(side="left", padx=2)
        ttk.Button(toolbar, text="🎬 Add Video",
                   command=lambda: self._add_url_dialog(force_video=True)
                   ).pack(side="left", padx=2)
        ttk.Button(toolbar, text="⏸ Pause",
                   command=lambda: self._act("pause")).pack(side="left", padx=2)
        ttk.Button(toolbar, text="▶ Resume",
                   command=lambda: self._act("resume")).pack(side="left", padx=2)
        ttk.Button(toolbar, text="✖ Cancel",
                   command=lambda: self._act("cancel")).pack(side="left", padx=2)
        ttk.Button(toolbar, text="🗑 Remove",
                   command=self._remove_selected).pack(side="left", padx=2)
        ttk.Button(toolbar, text="📂 Open folder",
                   command=self._open_folder).pack(side="right", padx=2)

        columns = ("file", "size", "progress", "speed", "eta", "status")
        self.tree = ttk.Treeview(self, columns=columns, show="headings",
                                 selectmode="browse")
        widths = {"file": 300, "size": 110, "progress": 150,
                  "speed": 110, "eta": 80, "status": 130}
        titles = {"file": "File", "size": "Size", "progress": "Progress",
                  "speed": "Speed", "eta": "ETA", "status": "Status"}
        for col in columns:
            self.tree.heading(col, text=titles[col])
            self.tree.column(col, width=widths[col], anchor="w")
        self.tree.pack(fill="both", expand=True, padx=8)
        self.tree.bind("<Double-1>", lambda _e: self._open_folder())

        # Thin overall progress bar for the selected download.
        self.bar = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.bar.pack(fill="x", padx=8, pady=(6, 0))

        settings = ttk.LabelFrame(self, text="Settings", padding=8)
        settings.pack(fill="x", padx=8, pady=8)
        ttk.Label(settings, text="Download folder:").grid(row=0, column=0,
                                                          sticky="w")
        ttk.Entry(settings, textvariable=self.download_dir,
                  width=46).grid(row=0, column=1, padx=4)
        ttk.Button(settings, text="Browse…",
                   command=self._browse).grid(row=0, column=2)
        ttk.Label(settings, text="Connections per file:").grid(
            row=0, column=3, padx=(16, 2), sticky="w")
        ttk.Spinbox(settings, from_=1, to=32, width=5,
                    textvariable=self.segments).grid(row=0, column=4)
        ttk.Label(settings, text="Max simultaneous:").grid(
            row=0, column=5, padx=(16, 2), sticky="w")
        spin = ttk.Spinbox(settings, from_=1, to=10, width=5,
                           textvariable=self.max_concurrent,
                           command=self._apply_concurrency)
        spin.grid(row=0, column=6)

        self.status_line = ttk.Label(
            self, text=f"Listening for browser extension on "
                       f"127.0.0.1:{PORT}  •  right-click a link → "
                       f"“Download with SwiftGrab”")
        self.status_line.pack(fill="x", padx=8, pady=(0, 6))

    # ------------------------------------------------------------ actions
    def add_download(self, url: str, filename: str | None = None,
                     force_video: bool = False):
        """Route: video page -> quality picker; direct file -> engine."""
        try:
            validate_public_url(url)
        except BlockedURLError as exc:
            messagebox.showerror("SwiftGrab", str(exc))
            return None
        os.makedirs(self.download_dir.get(), exist_ok=True)
        if force_video or is_video_page(url):
            self._probe_and_pick(url)
            return None
        return self.manager.add(url, self.download_dir.get(),
                                segments=int(self.segments.get()),
                                filename=filename)

    def _probe_and_pick(self, url: str) -> None:
        if not HAVE_YTDLP:
            messagebox.showerror(
                "SwiftGrab", "Video support needs yt-dlp:\n\n"
                           "    pip install yt-dlp\n\n"
                           "then restart SwiftGrab.")
            return
        self.status_line.config(text=f"Fetching video info… {url[:70]}")

        def work():
            try:
                info = probe_video(url)
            except VideoProbeError as exc:
                self.after(0, lambda: (
                    self.status_line.config(text="Ready."),
                    messagebox.showerror("SwiftGrab — video", str(exc))))
                return
            self.after(0, lambda: self._quality_picker(url, info))

        threading.Thread(target=work, daemon=True).start()

    def _quality_picker(self, url: str, info: dict) -> None:
        self.status_line.config(text="Ready.")
        win = tk.Toplevel(self)
        win.title("Choose quality")
        win.geometry("460x380")
        win.transient(self)
        ttk.Label(win, text=info["title"], wraplength=430,
                  font=("", 11, "bold")).pack(padx=12, pady=(12, 2),
                                               anchor="w")
        meta = " • ".join(x for x in [info.get("uploader"),
                                      human_time(info.get("duration"))
                                      if info.get("duration") else ""]
                          if x)
        if meta:
            ttk.Label(win, text=meta).pack(padx=12, anchor="w")
        box = tk.Listbox(win, height=10, font=("", 11))
        for opt in info["options"]:
            box.insert("end", "  " + opt["label"])
        box.selection_set(0)
        box.pack(fill="both", expand=True, padx=12, pady=10)

        def confirm():
            sel = box.curselection()
            if not sel:
                return
            opt = info["options"][sel[0]]
            dl = VideoDownload(url, self.download_dir.get(), info["title"],
                               opt["selector"],
                               audio_only=bool(opt.get("audio_only")),
                               approx_size=opt.get("size"))
            with self.manager._lock:
                self.manager.downloads.append(dl)
            win.destroy()

        box.bind("<Double-1>", lambda _e: confirm())
        btns = ttk.Frame(win)
        btns.pack(pady=(0, 12))
        ttk.Button(btns, text="⬇ Download", command=confirm).pack(side="left", padx=4)
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left", padx=4)

    def _add_url_dialog(self, force_video: bool = False) -> None:
        url = simpledialog.askstring(
            "Add video" if force_video else "Add download",
            "Paste a video page URL (YouTube, Pinterest, …):"
            if force_video else
            "Paste a file or video page URL (http/https):", parent=self)
        if not url:
            return
        url = url.strip()
        if not url.lower().startswith(("http://", "https://")):
            messagebox.showerror("SwiftGrab", "Only http:// and https:// "
                                            "URLs are supported.")
            return
        self.add_download(url, force_video=force_video)

    def _selected(self) -> Download | None:
        sel = self.tree.selection()
        return self._rows.get(sel[0]) if sel else None

    def _act(self, action: str) -> None:
        dl = self._selected()
        if dl:
            getattr(dl, action)()

    def _remove_selected(self) -> None:
        dl = self._selected()
        if not dl:
            return
        if dl.status == "complete":
            self.manager.remove(dl, delete_parts=False)
        elif messagebox.askyesno(
                "Remove download",
                "Remove this download and delete its partial files?"):
            self.manager.remove(dl, delete_parts=True)

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.download_dir.get())
        if chosen:
            self.download_dir.set(chosen)

    def _apply_concurrency(self) -> None:
        self.manager.max_concurrent = max(1, int(self.max_concurrent.get()))

    def _open_folder(self) -> None:
        folder = self.download_dir.get()
        os.makedirs(folder, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(folder)  # noqa: S606 - Windows Explorer
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])  # no shell (M3)
            else:
                subprocess.Popen(["xdg-open", folder],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        except Exception:
            pass

    # ------------------------------------------------------------- refresh
    def _refresh(self) -> None:
        seen = set()
        for dl in list(self.manager.downloads):
            values = self._row_values(dl)
            if dl.id in self._rows.values():
                item = next(k for k, v in self._rows.items() if v is dl)
                self.tree.item(item, values=values)
            else:
                item = self.tree.insert("", "end", values=values)
                self._rows[item] = dl
            seen.add(item)
        for item in list(self._rows):
            if item not in seen:
                self.tree.delete(item)
                del self._rows[item]

        dl = self._selected()
        if dl and dl.progress is not None:
            self.bar["value"] = dl.progress * 100
        elif self.manager.downloads:
            last = self.manager.downloads[-1]
            self.bar["value"] = (last.progress or 0) * 100
        self.after(400, self._refresh)

    @staticmethod
    def _row_values(dl: Download) -> tuple:
        pct = dl.progress
        bar_len = 14
        filled = int((pct or 0) * bar_len)
        progress = ("█" * filled + "░" * (bar_len - filled) +
                    (f" {pct * 100:.0f}%" if pct is not None else " …"))
        size = (f"{human_size(dl.downloaded)} / {human_size(dl.total_size)}"
                if dl.total_size else human_size(dl.downloaded))
        status = dl.status.capitalize()
        if dl.status == "error" and dl.error:
            status = f"Error: {dl.error[:40]}"
        if dl.segments and dl.status == "downloading":
            status += f" ({len(dl.segments)} conn)"
        return (dl.filename, size, progress,
                f"{human_size(dl.speed)}/s" if dl.speed else "—",
                human_time(dl.eta), status)

    # ------------------------------------------------- extension endpoint
    def _start_http_server(self) -> None:
        app = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):  # keep console quiet
                pass

            def _json(self, code: int, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):  # no CORS granted to anyone
                self._json(405, {"ok": False})

            def do_GET(self):
                if (self.headers.get("Host") or "").rsplit(":", 1)[0] \
                        .lower() not in ("127.0.0.1", "localhost"):
                    self._json(403, {"ok": False})
                elif self.path == "/ping":
                    self._json(200, {"app": "SwiftGrab", "ok": True})
                else:
                    self._json(404, {"ok": False})

            def do_POST(self):
                if self.path != "/add":
                    self._json(404, {"ok": False})
                    return
                if (self.headers.get("Host") or "").rsplit(":", 1)[0] \
                        .lower() not in ("127.0.0.1", "localhost"):
                    self._json(403, {"ok": False})
                    return
                if not hmac.compare_digest(
                        self.headers.get("X-SwiftGrab-Token") or "",
                        _api_token()):
                    self._json(401, {"ok": False, "error": "unauthorized"})
                    return
                try:
                    ctype = (self.headers.get("Content-Type") or "") \
                        .split(";", 1)[0].strip().lower()
                    if ctype != "application/json":
                        raise ValueError("json only")
                    length = int(self.headers.get("Content-Length", 0))
                    if length < 0 or length > 64 * 1024:
                        raise ValueError("body too large")
                    data = json.loads(self.rfile.read(length) or b"{}")
                    url = str(data["url"]).strip()
                    assert url.lower().startswith(("http://", "https://"))
                except Exception:
                    self._json(400, {"ok": False, "error": "bad request"})
                    return
                # Tkinter is not thread-safe: hop to the UI thread.
                app.after(0, lambda: app.add_download(
                    url, data.get("filename") or None,
                    force_video=data.get("type") == "video"))
                self._json(200, {"ok": True})

        try:
            server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        except OSError as exc:
            self.status_line.config(
                text=f"⚠ Extension endpoint unavailable (port {PORT}): {exc}")

    def _on_close(self) -> None:
        self.manager.shutdown()   # pauses active downloads; state is saved
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
