#!/usr/bin/env python3
"""Security regression tests for v1.5.0 (SECURITY-AUDIT.md fixes).

Run:  python3 tests/test_security.py     (stdlib only, no network
beyond a local test server on 127.0.0.1 with an ephemeral port)

Covers: H2 traversal payloads, H1 token auth / Host / Origin /
Content-Type / CORS, H3 private-URL blocking + download-dir
validation, M2 cookie allowlist, M5 proxy allowlist (source check),
M6 body cap, L3 host message cap, L5 resume-state validation,
L6 symlink merge, and the normal download flow end-to-end against
a local server (allow_private_urls test override).
"""
import http.client
import json
import os
import struct
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod
import engine
import video

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


# --------------------------------------------------------------- H2
print("H2 filename sanitisation")
payloads = [
    ("..%2f..%2f..%2fStartup%2fevil.bat", "evil.bat"),
    ("..\\..\\Startup\\evil.bat", "evil.bat"),
    ("%252e%252e%252fsecret.txt", "secret.txt"),
    ("....//....//x.zip", "x.zip"),
    ("CON.txt", "_CON.txt"),
    ("nul", "_nul"),
    ("...", "download.bin"),
    ("file. ", "file"),
    ("normal file (1).pdf", "normal file (1).pdf"),
]
for raw, want in payloads:
    got = engine.safe_filename(raw)
    check(f"safe_filename({raw!r}) == {want!r}", got == want, f"got {got!r}")
check("long name capped", len(engine.safe_filename("x" * 300 + ".zip")) <= 180)
check("filename_from_url traversal",
      engine.filename_from_url(
          "https://e.com/..%2f..%2fStartup%2fevil.bat") == "evil.bat")
with tempfile.TemporaryDirectory() as td:
    dest = engine.safe_join(td, "../../etc/passwd")
    check("safe_join stays inside", os.path.dirname(dest) == td, dest)
    dl = engine.Download("http://93.184.216.34/..%2f..%2fevil.bat", td)
    check("Download dest inside folder",
          os.path.dirname(dl.dest_path) == td and dl.filename == "evil.bat",
          dl.dest_path)
    dl2 = engine.Download("http://93.184.216.34/x.zip", td,
                          filename="../../../evil.exe")
    check("caller filename sanitised", dl2.filename == "evil.exe"
          and os.path.dirname(dl2.dest_path) == td, dl2.dest_path)
    # Content-Disposition traversal
    dl3 = engine.Download("http://93.184.216.34/x", td)
    dl3._maybe_filename('attachment; filename="..\\..\\Startup\\evil.bat"')
    check("Content-Disposition sanitised",
          dl3.filename == "evil.bat"
          and os.path.dirname(dl3.dest_path) == td, dl3.dest_path)

# --------------------------------------------------------------- H3
print("H3 private URL blocking")
blocked = [
    "http://127.0.0.1:8765/api/state", "http://localhost/x",
    "http://192.168.1.1/admin", "http://10.0.0.5/x",
    "http://172.16.0.1/x", "http://[::1]/x", "http://[fd00::1]/x",
    "http://2130706433/x", "http://0x7f000001/x", "http://0177.0.0.1/x",
    "http://169.254.169.254/latest/meta-data", "http://100.64.1.1/x",
    "https://user:pass@example.com/x", "ftp://example.com/x",
    "http://printer.local/x",
]
for url in blocked:
    try:
        engine.validate_public_url(url)
        check(f"blocked {url}", False, "was allowed")
    except engine.BlockedURLError:
        check(f"blocked {url}", True)
check("public IP allowed",
      engine.validate_public_url("http://93.184.216.34/file.zip"))
check("override allows private",
      engine.validate_public_url("http://127.0.0.1:9/x",
                                 allow_private=True))
try:
    video.probe_video("http://127.0.0.1/admin")
    check("probe blocks private", False)
except video.VideoProbeError:
    check("probe blocks private", True)
for bad_dir in ("/", ""):
    try:
        appmod.validate_download_dir(bad_dir)
        check(f"download_dir {bad_dir!r} rejected", False)
    except ValueError:
        check(f"download_dir {bad_dir!r} rejected", True)
if os.name == "nt":
    try:
        appmod.validate_download_dir(
            r"C:\Users\x\AppData\Roaming\Microsoft\Windows"
            r"\Start Menu\Programs\Startup")
        check("Startup dir rejected", False)
    except ValueError:
        check("Startup dir rejected", True)

# --------------------------------------------------------------- M2
print("M2 cookie-retry allowlist")
check("youtube allowed",
      video.cookie_retry_allowed("https://www.youtube.com/watch?v=1"))
check("lookalike denied",
      not video.cookie_retry_allowed("https://evil-youtube.com/x"))
check("random site denied",
      not video.cookie_retry_allowed("https://example.com/x"))

# --------------------------------------------------------------- L5/L6
print("L5 resume-state validation / L6 symlink")
with tempfile.TemporaryDirectory() as td:
    dl = engine.Download("http://93.184.216.34/f.bin", td)
    with open(dl.state_path, "w") as fh:
        json.dump({"url": dl.url, "segments": [
            {"index": "../../evil", "start": 0, "end": 10}]}, fh)
    check("planted state rejected", dl._load_state() is False)
    with open(dl.state_path, "w") as fh:
        json.dump({"url": dl.url, "total_size": 10, "segments": [
            {"index": 0, "start": 0, "end": 9}]}, fh)
    check("valid state accepted", dl._load_state() is True)
    # symlink at destination must not be written through
    target = os.path.join(td, "target.txt")
    with open(target, "w") as fh:
        fh.write("original")
    link = os.path.join(td, "link.bin")
    os.symlink(target, link)
    check("unique_path skips symlink",
          engine.unique_path(link) != link)

# --------------------------------------------------------------- L3
print("L3 native host message cap")
sys.path.insert(0, os.path.join(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))), "host"))
import io
import swiftgrab_host
old_stdin = sys.stdin
try:
    class FakeStdin:
        buffer = io.BytesIO(struct.pack("<I", 5_000_000) + b"x" * 10)
    sys.stdin = FakeStdin()
    try:
        swiftgrab_host.read_message()
        check("oversize native message rejected", False)
    except ValueError:
        check("oversize native message rejected", True)
finally:
    sys.stdin = old_stdin

# ------------------------------------------------- local file server
PAYLOAD = os.urandom(300_000)


class FileHandler(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def _serve(self, head=False):
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start_s, _, end_s = rng[6:].partition("-")
            start = int(start_s)
            end = int(end_s) if end_s else len(PAYLOAD) - 1
            body = PAYLOAD[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{end}/{len(PAYLOAD)}")
        else:
            body = PAYLOAD
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def do_HEAD(self):
        self._serve(head=True)

    def do_GET(self):
        if self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:9/secret")
            self.end_headers()
            return
        self._serve()


file_server = ThreadingHTTPServer(("127.0.0.1", 0), FileHandler)
threading.Thread(target=file_server.serve_forever, daemon=True).start()
FILE_PORT = file_server.server_address[1]

print("normal download flow (local server, override on)")
with tempfile.TemporaryDirectory() as td:
    dl = engine.Download(
        f"http://127.0.0.1:{FILE_PORT}/payload.bin", td,
        segments=4, allow_private=True)
    dl.start()
    status = dl.wait(timeout=30)
    check("segmented download completes", status == "complete",
          f"{status} {dl.error}")
    with open(dl.dest_path, "rb") as fh:
        check("bytes identical", fh.read() == PAYLOAD)
    # redirect from public-looking start to private must be blocked:
    # (start URL itself needs the override to reach our local server,
    # so test the handler directly instead)
    handler = engine._ValidatingRedirectHandler(allow_private=False)
    try:
        handler.redirect_request(None, None, 302, "Found", {},
                                 "http://127.0.0.1:9/secret")
        check("redirect to private blocked", False)
    except engine.BlockedURLError:
        check("redirect to private blocked", True)

# --------------------------------------------------------------- H1 API
print("H1/M1/M6 local API auth")
with tempfile.TemporaryDirectory() as td:
    settings = os.path.join(td, "settings.json")
    app = appmod.SwiftGrab(settings_file=settings)
    app.download_dir = td
    app.allow_private_urls = True  # local file server in this test
    check("token generated+stored",
          len(app.api_token) >= 32
          and json.load(open(settings))["api_token"] == app.api_token)
    check("token not in settings()",
          "api_token" not in app.settings()
          and app.api_token not in json.dumps(app.state()))
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 appmod.make_handler(app))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def req(method, path, body=None, headers=None, raw_host=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        hdrs = dict(headers or {})
        if raw_host:
            hdrs["Host"] = raw_host
            conn.putrequest(method, path, skip_host=True)
            for k, v in hdrs.items():
                conn.putheader(k, v)
            data = json.dumps(body).encode() if body is not None else None
            if data:
                conn.putheader("Content-Length", str(len(data)))
            conn.endheaders(data)
        else:
            data = None
            if body is not None:
                data = body if isinstance(body, (bytes, str)) \
                    else json.dumps(body)
            conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, dict(resp.getheaders()), payload

    auth = {"X-SwiftGrab-Token": app.api_token,
            "Content-Type": "application/json"}
    # unauthenticated
    st, hd, _ = req("GET", "/api/state")
    check("state without token -> 401", st == 401, str(st))
    check("no CORS header", "Access-Control-Allow-Origin" not in hd)
    st, _, _ = req("POST", "/add",
                   {"url": f"http://127.0.0.1:{FILE_PORT}/payload.bin"},
                   {"Content-Type": "application/json"})
    check("/add without token -> 401", st == 401, str(st))
    st, _, _ = req("POST", "/api/settings", {"download_dir": td},
                   {"Content-Type": "application/json",
                    "X-SwiftGrab-Token": "wrong-token-wrong-token-wrong"})
    check("settings wrong token -> 401", st == 401, str(st))
    # simple-request CSRF shape: text/plain, no token
    st, _, _ = req("POST", "/add", '{"url":"http://x/y"}',
                   {"Content-Type": "text/plain"})
    check("text/plain POST -> 401/400", st in (400, 401), str(st))
    # authed but wrong content type
    st, _, _ = req("POST", "/add", '{"url":"http://x/y"}',
                   {"Content-Type": "text/plain",
                    "X-SwiftGrab-Token": app.api_token})
    check("authed text/plain -> 400", st == 400, str(st))
    # cross-site origin with token (defense in depth)
    st, _, _ = req("POST", "/api/settings", {"segments": 4},
                   {**auth, "Origin": "https://evil.example"})
    check("cross-site Origin -> 403", st == 403, str(st))
    # DNS rebinding Host
    st, _, _ = req("GET", "/api/state", headers=auth,
                   raw_host="evil.example:8765")
    check("rebinding Host -> 403", st == 403, str(st))
    # body cap
    st, _, _ = req("POST", "/api/add", b'{"url":"' + b"x" * 70000 + b'"}',
                   auth)
    check("oversize body -> 413", st == 413, str(st))
    # ping stays public but minimal
    st, _, body = req("GET", "/ping")
    check("ping ok", st == 200 and json.loads(body)["app"] == "SwiftGrab")
    # UI same-origin token injection
    st, _, body = req("GET", "/")
    check("ui served with token injected",
          st == 200 and app.api_token.encode() in body
          and b"__SWIFTGRAB_TOKEN__" not in body)
    # authed flow end-to-end: add direct file, watch it complete
    st, _, body = req("POST", "/add",
                      {"url": f"http://127.0.0.1:{FILE_PORT}/payload.bin",
                       "type": "auto",
                       "filename": "../../evil-payload.bin"}, auth)
    check("authed /add ok", st == 200 and json.loads(body)["ok"], body[:200])
    st, _, body = req("GET", "/api/state", headers=auth)
    state = json.loads(body)
    check("state authed + filename sanitised",
          st == 200 and state["downloads"]
          and state["downloads"][0]["filename"] == "evil-payload.bin",
          body[:200])
    dl = app.manager.downloads[0]
    import time
    deadline = time.time() + 30
    while dl.status in ("queued", "downloading", "merging") \
            and time.time() < deadline:
        time.sleep(0.1)
    status = dl.status
    check("api download completes in folder",
          status == "complete"
          and os.path.dirname(dl.dest_path) == td
          and open(dl.dest_path, "rb").read() == PAYLOAD,
          f"{status} {dl.error} {dl.dest_path}")
    # private URL blocked through API when override off
    app.allow_private_urls = False
    st, _, body = req("POST", "/api/add",
                      {"url": "http://192.168.1.1/admin.zip"}, auth)
    check("private URL via API -> 400", st == 400, f"{st} {body[:120]}")
    # settings: sensitive dir rejected, normal accepted
    st, _, body = req("POST", "/api/settings", {"download_dir": "/"}, auth)
    check("root download_dir -> 400", st == 400, str(st))
    st, _, body = req("POST", "/api/settings", {"segments": 4}, auth)
    check("settings authed ok", st == 200 and app.segments == 4)
    server.shutdown()
    app.manager.shutdown()

# --------------------------------------------------------------- M5
print("M5 extension proxy allowlist (source)")
bg = open(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "extension", "background.js")).read()
check("allowlist present", "API_ALLOWLIST" in bg
      and "/api/settings" not in bg.split("API_ALLOWLIST")[1].split("}")[0])
check("sender check present", "sender.id !== chrome.runtime.id" in bg)
check("token header used", "X-SwiftGrab-Token" in bg)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
