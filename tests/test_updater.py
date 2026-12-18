#!/usr/bin/env python3
"""Updater tests for v1.6.0 (updater.py + app integration).

Run:  python3 tests/test_updater.py
Localhost HTTP server only (http allowed for localhost testing);
no external network.
"""
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as appmod
import updater
from updater import UpdateError

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name} {extra}")


def raises(fn):
    try:
        fn()
        return False
    except UpdateError:
        return True


def make_zip(path, files, version="9.9.9", notes="test notes"):
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
        if version is not None:
            zf.writestr(updater.METADATA_NAME, json.dumps(
                {"version": version, "notes": notes}))


# ---------------------------------------------------------- versions
print("version compare")
check("1.6.0 > 1.5.0", updater.compare_versions("1.6.0", "1.5.0") == 1)
check("v1.6.0 == 1.6.0", updater.compare_versions("v1.6.0", "1.6.0") == 0)
check("1.10.0 > 1.9.9", updater.is_newer("1.10.0", "1.9.9"))
check("bad version refused", raises(lambda: updater.parse_version("1.6")))
check("bad version refused 2",
      raises(lambda: updater.parse_version("latest")))

# ---------------------------------------------------------- URL rules
print("update URL rules")
check("https ok", updater.validate_update_url(
    "https://github.com/x/y/manifest.json").startswith("https"))
check("http remote refused", raises(lambda: updater.validate_update_url(
    "http://example.com/manifest.json")))
check("http localhost ok", updater.validate_update_url(
    "http://127.0.0.1:9999/manifest.json").startswith("http"))
check("credentials refused", raises(lambda: updater.validate_update_url(
    "https://user:pass@example.com/m.json")))
check("file:// refused", raises(lambda: updater.validate_update_url(
    "file:///etc/passwd")))

# ---------------------------------------------------------- manifest
print("manifest parse")
good = {"version": "9.9.9", "notes": "hi",
        "package_url": "https://example.com/pkg.zip",
        "sha256": "a" * 64}
m = updater.parse_manifest(json.dumps(good))
check("manifest parses", m["version"] == "9.9.9" and m["notes"] == "hi")
check("missing sha refused", raises(lambda: updater.parse_manifest(
    {**good, "sha256": ""})))
check("short sha refused", raises(lambda: updater.parse_manifest(
    {**good, "sha256": "abc"})))
check("http package refused", raises(lambda: updater.parse_manifest(
    {**good, "package_url": "http://example.com/pkg.zip"})))
check("not json refused",
      raises(lambda: updater.parse_manifest(b"<html>nope")))
res = updater.check_manifest(m, "1.6.0")
check("newer available", res["available"] is True)
res = updater.check_manifest({**m, "version": "1.6.0"}, "1.6.0")
check("same version up to date", res["available"] is False)
res = updater.check_manifest({**m, "min_version": "2.0.0"}, "1.6.0")
check("min_version blocks", res["available"] is False
      and res.get("blocked") is True)

# ------------------------------------------------- local HTTP source
print("fetch + download + hash verification (localhost)")
with tempfile.TemporaryDirectory() as td:
    pkg = os.path.join(td, "pkg.zip")
    make_zip(pkg, {"app.py": "# new app\n",
                   "extension/background.js": "// new ext\n"})
    digest = updater.sha256_file(pkg)
    manifest = {"version": "9.9.9", "notes": "n",
                "sha256": digest}
    served = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/manifest.json":
                body = json.dumps({**manifest, "package_url":
                                   served["pkg_url"]}).encode()
                ctype = "application/json"
            elif self.path == "/pkg.zip":
                body = open(pkg, "rb").read()
                ctype = "application/zip"
            elif self.path == "/redirect-http":
                self.send_response(302)
                self.send_header(
                    "Location", "http://example.com/pkg.zip")
                self.end_headers()
                return
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = server.server_address[1]
    served["pkg_url"] = f"http://127.0.0.1:{port}/pkg.zip"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        fetched = updater.fetch_manifest(
            f"http://127.0.0.1:{port}/manifest.json")
        check("manifest fetched", fetched["version"] == "9.9.9")
        dest = os.path.join(td, "dl.zip")
        got = updater.download_package(fetched, dest)
        check("package hash verified", got == digest
              and os.path.isfile(dest))
        bad = {**fetched, "sha256": "0" * 64}
        dest2 = os.path.join(td, "dl2.zip")
        check("sha mismatch refused",
              raises(lambda: updater.download_package(bad, dest2)))
        check("mismatched file deleted", not os.path.exists(dest2))
        check("https->http redirect refused", raises(
            lambda: updater.fetch_manifest(
                f"http://127.0.0.1:{port}/redirect-http")))
    finally:
        server.shutdown()

# ---------------------------------------------------------- staging
print("staging: zip-slip, allowlist, wrapper folder")
with tempfile.TemporaryDirectory() as td:
    evil = os.path.join(td, "evil.zip")
    make_zip(evil, {"../settings.json": "pwned", "app.py": "# x\n"})
    check("zip-slip .. refused", raises(
        lambda: updater.stage_package(evil, os.path.join(td, "s1"))))
    evil2 = os.path.join(td, "evil2.zip")
    make_zip(evil2, {"extension/../../settings.json": "pwned"})
    check("zip-slip nested refused", raises(
        lambda: updater.stage_package(evil2, os.path.join(td, "s2"))))
    evil3 = os.path.join(td, "evil3.zip")
    make_zip(evil3, {"..\\..\\settings.json": "pwned"})
    check("zip-slip backslash refused", raises(
        lambda: updater.stage_package(evil3, os.path.join(td, "s3"))))

    sneaky = os.path.join(td, "sneaky.zip")
    make_zip(sneaky, {"app.py": "# new\n",
                      "settings.json": '{"api_token":"stolen"}',
                      "update.log": "fake",
                      "downloads/evil.exe": "MZ",
                      "extension/background.js": "// new\n"})
    stage = os.path.join(td, "s4")
    info = updater.stage_package(sneaky, stage)
    check("allowlisted staged",
          info["files"] == ["app.py", "extension/background.js"])
    check("settings.json ignored, not extracted",
          "settings.json" in info["ignored"]
          and not os.path.exists(os.path.join(stage, "settings.json")))
    check("version from metadata", info["version"] == "9.9.9")

    wrapped = os.path.join(td, "wrapped.zip")
    make_zip(wrapped, {"swiftgrab-9.9.9/app.py": "# new\n",
                       "swiftgrab-9.9.9/extension/manifest.json": "{}"})
    # metadata at root + wrapped files: root metadata means the
    # wrapper detection sees a root file, so build a fully wrapped one
    with zipfile.ZipFile(wrapped, "w") as zf:
        zf.writestr("swiftgrab-9.9.9/app.py", "# new\n")
        zf.writestr("swiftgrab-9.9.9/" + updater.METADATA_NAME,
                    json.dumps({"version": "9.9.9", "notes": ""}))
    info = updater.stage_package(wrapped, os.path.join(td, "s5"))
    check("wrapper folder unwrapped", info["files"] == ["app.py"]
          and info["version"] == "9.9.9")

    empty = os.path.join(td, "empty.zip")
    make_zip(empty, {"random.txt": "hi"})
    check("no app files refused", raises(
        lambda: updater.stage_package(empty, os.path.join(td, "s6"))))
    check("not a zip refused", raises(lambda: updater.stage_package(
        __file__, os.path.join(td, "s7"))))

# ---------------------------------------------------------- apply
print("apply: backup, preserve settings/token, rollback")
with tempfile.TemporaryDirectory() as td:
    install = os.path.join(td, "install")
    os.makedirs(os.path.join(install, "extension"))
    with open(os.path.join(install, "app.py"), "w") as fh:
        fh.write("# old app\n")
    with open(os.path.join(install, "extension", "background.js"),
              "w") as fh:
        fh.write("// old ext\n")
    settings = os.path.join(install, "settings.json")
    settings_body = json.dumps({"api_token": "T" * 40,
                                "download_dir": "/keep/me"})
    with open(settings, "w") as fh:
        fh.write(settings_body)

    pkg = os.path.join(td, "pkg.zip")
    make_zip(pkg, {"app.py": "# new app\n",
                   "extension/background.js": "// new ext\n",
                   "settings.json": '{"api_token":"stolen"}'})
    stage = os.path.join(td, "stage")
    updater.stage_package(pkg, stage)
    result = updater.apply_staged(stage, install, "1.6.0", "9.9.9",
                                  settings_file=settings)
    check("app replaced",
          open(os.path.join(install, "app.py")).read() == "# new app\n")
    check("extension replaced", open(os.path.join(
        install, "extension", "background.js")).read() == "// new ext\n")
    check("settings/token preserved byte-for-byte",
          open(settings).read() == settings_body)
    check("backup created with old files",
          open(os.path.join(result["backup_dir"], "app.py")).read()
          == "# old app\n")
    check("audit log written",
          '"event": "applied"' in
          open(os.path.join(install, "update.log")).read())
    check("token not in audit log",
          "T" * 40 not in open(os.path.join(install, "update.log")).read())

    rb = updater.rollback(install, "9.9.9")
    check("rollback restores old app",
          open(os.path.join(install, "app.py")).read() == "# old app\n"
          and rb["version"] == "1.6.0")
    check("settings still preserved after rollback",
          open(settings).read() == settings_body)

# Regression: frozen installs have no assets/ (or extension/icons/,
# host/, installer/) folder, but update zips contain files under
# them. Applying must create the missing parent dirs, not die with
# ENOENT on the staging temp file (1.7.1 -> 1.7.2 bug).
print("apply: install missing optional dirs (assets/ etc.)")
with tempfile.TemporaryDirectory() as td:
    install = os.path.join(td, "install")
    os.makedirs(install)
    with open(os.path.join(install, "app.py"), "w") as fh:
        fh.write("# old app\n")
    # deliberately NO assets/, extension/, host/, installer/
    pkg = os.path.join(td, "pkg.zip")
    make_zip(pkg, {"app.py": "# new app\n",
                   "assets/logo.png": "PNGDATA",
                   "assets/logo.ico": "ICODATA",
                   "extension/icons/icon16.png": "ICON",
                   "host/EXTENSION_ID.txt": "abc\n",
                   "installer/README-BUILD.md": "build\n"})
    stage = os.path.join(td, "stage")
    updater.stage_package(pkg, stage)
    result = updater.apply_staged(stage, install, "1.7.1", "1.7.2")
    check("missing assets/ created and filled",
          open(os.path.join(install, "assets", "logo.png")).read()
          == "PNGDATA"
          and open(os.path.join(install, "assets", "logo.ico")).read()
          == "ICODATA")
    check("missing nested dirs created and filled",
          open(os.path.join(install, "extension", "icons",
                            "icon16.png")).read() == "ICON"
          and open(os.path.join(install, "host",
                                "EXTENSION_ID.txt")).read() == "abc\n"
          and open(os.path.join(install, "installer",
                                "README-BUILD.md")).read() == "build\n")
    check("existing file still replaced",
          open(os.path.join(install, "app.py")).read() == "# new app\n")
    check("backup only holds pre-existing files",
          json.load(open(os.path.join(
              result["backup_dir"], "backup-info.json")))["files"]
          == ["app.py"])
    rb = updater.rollback(install, "1.7.2")
    check("rollback tolerates newly-added files",
          open(os.path.join(install, "app.py")).read() == "# old app\n"
          and rb["version"] == "1.7.1")

# ---------------------------------------------------------- release
print("MAKE-RELEASE core")
with tempfile.TemporaryDirectory() as td:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = os.path.join(td, "swiftgrab-update-1.6.0.zip")
    result = updater.build_release_zip(root, "1.6.0", "notes", out)
    check("release zip hash matches",
          result["sha256"] == hashlib.sha256(
              open(out, "rb").read()).hexdigest())
    check("release has app+extension+updater",
          {"app.py", "updater.py", "extension/background.js",
           "extension/manifest.json"} <= set(result["files"]))
    check("release has no settings",
          "settings.json" not in result["files"])
    info = updater.stage_package(out, os.path.join(td, "stage"))
    check("release zip stages cleanly", info["version"] == "1.6.0"
          and not info["ignored"], str(info["ignored"]))
    check("include-exe without dist refused", raises(
        lambda: updater.build_release_zip(
            td, "1.6.0", "", os.path.join(td, "x.zip"),
            include_exe=True)))

# ------------------------------------------------- app API integration
print("app API: check/download/local/apply gating")
with tempfile.TemporaryDirectory() as td:
    settings_file = os.path.join(td, "settings.json")
    app = appmod.SwiftGrab(settings_file=settings_file)
    check("official source embedded by default",
          app.update_url == updater.DEFAULT_UPDATE_URL
          and app.update_state()["source_set"] is True)
    check("auto-check on by default",
          app.update_auto_check is True
          and app.settings()["update_auto_check"] is True)
    r = app.update_settings({"update_url": ""})
    check("explicit clear makes updater idle", r["ok"] is True
          and app.update_url == ""
          and app.update_state()["source_set"] is False)
    app = appmod.SwiftGrab(settings_file=settings_file)
    check("explicit clear survives restart (not re-forced)",
          app.update_url == "")
    r = app.check_updates()
    check("check with no source explains", r["ok"] is False
          and "No update source" in r["error"])
    # Pre-v1.7.1 settings that merely saved "" (never cleared in
    # the UI) still pick up the embedded default.
    legacy_file = os.path.join(td, "legacy-settings.json")
    with open(legacy_file, "w", encoding="utf-8") as fh:
        json.dump({"update_url": ""}, fh)
    legacy = appmod.SwiftGrab(settings_file=legacy_file)
    check("legacy empty source gets embedded default",
          legacy.update_url == updater.DEFAULT_UPDATE_URL)
    r = app.update_settings({"update_url": "http://example.com/m.json"})
    check("http source rejected in settings", r["ok"] is False)
    r = app.update_settings(
        {"update_url": "https://example.com/manifest.json"})
    check("https source saved", r["ok"] is True
          and app.settings()["update_url"].startswith("https"))
    app = appmod.SwiftGrab(settings_file=settings_file)
    check("user-set source wins over default after restart",
          app.update_url == "https://example.com/manifest.json")
    check("token not in settings payload",
          "api_token" not in app.settings())
    check("update state in /api/state", "update" in app.state()
          and app.state()["update"]["current"] == appmod.VERSION)

    # Local package: older version refused, newer staged.
    old_pkg = os.path.join(td, "old.zip")
    make_zip(old_pkg, {"app.py": "# old\n"}, version="0.0.1")
    r = app.stage_local_update(old_pkg)
    check("older local package refused", r["ok"] is False)
    new_pkg = os.path.join(td, "new.zip")
    make_zip(new_pkg, {"app.py": "# new\n"}, version="9.9.9")
    r = app.stage_local_update(new_pkg)
    check("newer local package staged", r["ok"] is True
          and app.update_state()["staged"]["version"] == "9.9.9")
    # Apply would replace the real install dir + restart: verify the
    # busy gate instead of applying here (apply itself is covered
    # above against a temp install).
    class FakeDL:
        status = "downloading"
    app.manager.downloads.append(FakeDL())
    r = app.apply_update()
    check("apply blocked while downloading", r["ok"] is False
          and "in progress" in r["error"])
    app.manager.downloads.clear()

    # HTTP layer: update endpoints require the token.
    server = ThreadingHTTPServer(("127.0.0.1", 0),
                                 appmod.make_handler(app))
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def call(method, path, body=None, token=None, ctype=None):
            conn = http.client.HTTPConnection("127.0.0.1", port,
                                              timeout=5)
            headers = {}
            if token:
                headers["X-SwiftGrab-Token"] = token
            if ctype:
                headers["Content-Type"] = ctype
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
            return resp.status, json.loads(data or b"{}")

        status, _ = call("POST", "/api/update/check", b"{}",
                         ctype="application/json")
        check("update/check unauthenticated 401", status == 401)
        status, body = call("POST", "/api/update/local",
                            open(new_pkg, "rb").read(),
                            token=app.api_token,
                            ctype="application/zip")
        check("local zip upload stages via HTTP",
              status == 200 and body["ok"] is True)
        status, _ = call("POST", "/api/update/local", b"junk",
                         ctype="application/zip")
        check("local zip unauthenticated 401", status == 401)
        status, body = call("GET", "/ping")
        check("/ping reports version for extension",
              body.get("version") == appmod.VERSION)
    finally:
        server.shutdown()

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
