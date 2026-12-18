#!/usr/bin/env python3
"""
SwiftGrab — built-in updater (v1.6.0).

Secure-by-default design:
- The update source defaults to the official GitHub Releases
  manifest (DEFAULT_UPDATE_URL below), so fresh installs update
  out of the box. The user can override it in Settings, or clear
  it to make the updater idle (nothing fetched). A local update
  .zip can also be picked in Settings.
- Manifest JSON: {version, notes, package_url, sha256, min_version?}
- HTTPS only for manifest and package (plain http allowed only for
  localhost, for testing). Redirects are re-validated, so an https
  URL cannot downgrade to http. Size caps on manifest and package.
- The package SHA-256 must match the manifest or it is refused.
- Extraction is zip-slip protected and restricted to an allowlist
  of known app/extension paths. settings.json (token, history,
  preferences) and the downloads folder are never in the allowlist,
  so an update package cannot touch them. Nothing from the package
  is executed during update; files are only replaced, then the app
  restarts itself.
- Before applying, the current files are backed up to
  .backup-<version>-<timestamp>/ inside the install folder for
  rollback. Every update event is appended to update.log.

Trust model: whoever controls the manifest URL controls updates
(the hash only proves the package matches the manifest). Point it
only at a source you trust, e.g. your own GitHub Releases. See
SECURITY-AUDIT.md "Updater threat model (v1.6.0)".
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

MAX_MANIFEST_BYTES = 256 * 1024
MAX_PACKAGE_BYTES = 500 * 1024 * 1024   # exe update packages are big
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024
MAX_PACKAGE_FILES = 2000
METADATA_NAME = "swiftgrab-update.json"   # inside the update zip

# Official update source, embedded so fresh installs update with
# zero setup. A user-set Settings URL wins over this; explicitly
# clearing the field in Settings disables it (app.py tracks that
# with the "update_url_cleared" settings flag).
DEFAULT_UPDATE_URL = (
    "https://github.com/Mukulydv42/swiftgrab"
    "/releases/latest/download/manifest.json")

# The only paths an update package may replace (posix-style,
# relative to the install folder). Anything else in the zip is
# ignored — in particular settings.json, update.log, backups and
# downloaded files can never be overwritten by a package.
ALLOWED_FILES = {
    "app.py", "engine.py", "video.py", "updater.py", "app_tkinter.py",
    "ui.html", "README.md", "SECURITY-AUDIT.md", "requirements.txt",
    "SETUP.bat", "BUILD-INSTALLER.bat", "MAKE-RELEASE.py",
    "MAKE-RELEASE.bat", "setup-guide-template.html",
    "assets/logo.png", "assets/logo.ico",
    "extension/background.js", "extension/content.js",
    "extension/popup.html", "extension/popup.js",
    "extension/manifest.json",
    "extension/icons/icon16.png", "extension/icons/icon32.png",
    "extension/icons/icon48.png", "extension/icons/icon128.png",
    "host/swiftgrab_host.py", "host/swiftgrab_host.bat",
    "host/install-windows.bat", "host/install-macos-linux.sh",
    "host/EXTENSION_ID.txt",
    "installer/swiftgrab.iss", "installer/swiftgrab.spec",
    "installer/README-BUILD.md",
    # Frozen (PyInstaller) installs update via the exe itself.
    "SwiftGrab.exe", "host/swiftgrab_host.exe",
    "ffmpeg.exe", "ffprobe.exe",
}
# Files MAKE-RELEASE puts in a source update package (the exes are
# added separately with --include-exe).
# assets/ and installer/ are build-time only and absent from frozen
# installs; shipping them broke pre-1.7.3 updaters (ENOENT), so
# update packages never contain them.
RELEASE_FILES = sorted(f for f in ALLOWED_FILES
                       if not f.endswith(".exe")
                       and not f.startswith(("assets/", "installer/")))

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


class UpdateError(Exception):
    """User-facing update failure (message is safe to show)."""


# --------------------------------------------------------------- versions
def parse_version(text) -> tuple[int, int, int]:
    m = _VERSION_RE.match(str(text or "").strip())
    if not m:
        raise UpdateError(f"Bad version number: {text!r}")
    return tuple(int(g) for g in m.groups())


def compare_versions(a, b) -> int:
    """-1 if a<b, 0 if equal, 1 if a>b. Accepts str or tuple."""
    ta = parse_version(a) if isinstance(a, str) else tuple(a)
    tb = parse_version(b) if isinstance(b, str) else tuple(b)
    return (ta > tb) - (ta < tb)


def is_newer(candidate, current) -> bool:
    return compare_versions(candidate, current) > 0


# --------------------------------------------------------------- URLs
def validate_update_url(url: str, what: str = "Update URL") -> str:
    """HTTPS only; plain http only for localhost (testing)."""
    url = str(url or "").strip()
    if not url:
        raise UpdateError(f"{what} is empty.")
    parts = urllib.parse.urlsplit(url)
    if parts.username or parts.password:
        raise UpdateError(f"{what} must not contain credentials.")
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return url
    if parts.scheme == "http" and host in _LOCAL_HOSTS:
        return url
    raise UpdateError(
        f"{what} must be https:// (http:// is allowed only for "
        "localhost testing).")


class _RedirectGuard(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect hop: no https->http downgrade,
    no redirect to a non-https host (GitHub Releases redirects to
    https S3 URLs, which pass)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_update_url(newurl, "Update redirect")
        return super().redirect_request(req, fp, code, msg, headers,
                                        newurl)


def _open(url: str, timeout: int = 30):
    validate_update_url(url)
    opener = urllib.request.build_opener(_RedirectGuard())
    req = urllib.request.Request(
        url, headers={"User-Agent": "SwiftGrab-Updater",
                      "Accept": "application/json, */*"})
    return opener.open(req, timeout=timeout)


def _read_capped(resp, cap: int, what: str) -> bytes:
    declared = resp.headers.get("Content-Length")
    if declared and int(declared) > cap:
        raise UpdateError(f"{what} is too large "
                          f"({int(declared)} bytes, cap {cap}).")
    chunks, total = [], 0
    while True:
        chunk = resp.read(256 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise UpdateError(f"{what} is too large (cap {cap} bytes).")
        chunks.append(chunk)
    return b"".join(chunks)


# --------------------------------------------------------------- manifest
def parse_manifest(data) -> dict:
    """Validate a manifest dict (or JSON bytes/str). Returns a
    normalised dict; raises UpdateError on anything malformed."""
    if isinstance(data, (bytes, str)):
        try:
            data = json.loads(data)
        except ValueError:
            raise UpdateError("Update manifest is not valid JSON.")
    if not isinstance(data, dict):
        raise UpdateError("Update manifest must be a JSON object.")
    version = str(data.get("version", "")).strip()
    parse_version(version)  # raises on bad format
    package_url = validate_update_url(
        str(data.get("package_url", "")), "Package URL")
    sha256 = str(data.get("sha256", "")).strip().lower()
    if not _SHA256_RE.match(sha256):
        raise UpdateError("Update manifest has no valid sha256.")
    notes = str(data.get("notes", ""))[:8000]
    manifest = {"version": version.lstrip("v"), "notes": notes,
                "package_url": package_url, "sha256": sha256}
    if data.get("min_version"):
        min_version = str(data["min_version"]).strip()
        parse_version(min_version)
        manifest["min_version"] = min_version.lstrip("v")
    return manifest


def fetch_manifest(url: str) -> dict:
    try:
        with _open(url) as resp:
            raw = _read_capped(resp, MAX_MANIFEST_BYTES, "Manifest")
    except UpdateError:
        raise
    except Exception as exc:
        raise UpdateError(f"Could not fetch update manifest: {exc}")
    return parse_manifest(raw)


def check_manifest(manifest: dict, current_version: str) -> dict:
    """Decide what a fetched manifest means for this install."""
    if manifest.get("min_version") and compare_versions(
            current_version, manifest["min_version"]) < 0:
        return {"available": False, "blocked": True,
                "version": manifest["version"],
                "notes": manifest["notes"],
                "message": f"Update {manifest['version']} needs at "
                           f"least v{manifest['min_version']} installed "
                           "first — install the full setup, then "
                           "updates will work."}
    if is_newer(manifest["version"], current_version):
        return {"available": True, "version": manifest["version"],
                "notes": manifest["notes"],
                "message": f"Version {manifest['version']} is available."}
    return {"available": False, "version": manifest["version"],
            "notes": manifest["notes"],
            "message": f"You're up to date (v{current_version})."}


def download_package(manifest: dict, dest_path: str) -> str:
    """Download the package, verifying SHA-256 while streaming.
    Returns the verified hash. Refuses (and deletes) on mismatch."""
    want = manifest["sha256"].lower()
    hasher = hashlib.sha256()
    total = 0
    try:
        with _open(manifest["package_url"], timeout=120) as resp:
            declared = resp.headers.get("Content-Length")
            if declared and int(declared) > MAX_PACKAGE_BYTES:
                raise UpdateError("Update package is too large.")
            with open(dest_path, "wb") as fh:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_PACKAGE_BYTES:
                        raise UpdateError("Update package is too large.")
                    hasher.update(chunk)
                    fh.write(chunk)
    except UpdateError:
        _remove_quietly(dest_path)
        raise
    except Exception as exc:
        _remove_quietly(dest_path)
        raise UpdateError(f"Could not download update package: {exc}")
    got = hasher.hexdigest()
    if got != want:
        _remove_quietly(dest_path)
        raise UpdateError(
            "Update package failed its SHA-256 check and was "
            f"refused (expected {want[:12]}…, got {got[:12]}…).")
    return got


def sha256_file(path: str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(256 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# --------------------------------------------------------------- staging
def _normalise_entry(name: str) -> str | None:
    """Zip entry -> safe posix relative path, or None to skip.
    Blocks absolute paths, drive letters, .. and backslash tricks
    (zip-slip)."""
    name = name.replace("\\", "/")
    if name.endswith("/") or not name.strip():
        return None  # directory entry
    if name.startswith("/") or re.match(r"^[a-zA-Z]:", name):
        raise UpdateError(f"Unsafe path in update package: {name!r}")
    parts = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise UpdateError(
                f"Unsafe path in update package: {name!r}")
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def stage_package(zip_path: str, stage_dir: str) -> dict:
    """Extract an update zip into stage_dir, allowlisted paths
    only, zip-slip protected. Returns package info:
    {version, notes, files, has_exe, ignored}."""
    try:
        archive = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile):
        raise UpdateError("That file is not a valid update .zip.")
    entries = []
    for info in archive.infolist():
        rel = _normalise_entry(info.filename)
        if rel is not None:
            entries.append((info, rel))
    if len(entries) > MAX_PACKAGE_FILES:
        raise UpdateError("Update package has too many files.")
    # Tolerate a single wrapping folder (e.g. swiftgrab-1.6.0/app.py).
    rels = [rel for _i, rel in entries]
    if rels and all("/" in r for r in rels):
        roots = {r.split("/", 1)[0] for r in rels}
        if len(roots) == 1 and not any(
                r in ALLOWED_FILES or r == METADATA_NAME for r in rels):
            entries = [(info, rel.split("/", 1)[1])
                       for info, rel in entries]

    metadata, files, ignored = {}, [], []
    total = 0
    os.makedirs(stage_dir, exist_ok=True)
    for info, rel in entries:
        if rel == METADATA_NAME:
            if info.file_size > MAX_MANIFEST_BYTES:
                raise UpdateError("Update metadata is too large.")
            try:
                metadata = json.loads(archive.read(info))
            except ValueError:
                raise UpdateError("Update metadata is not valid JSON.")
            continue
        if rel not in ALLOWED_FILES:
            ignored.append(rel)   # never extracted, never applied
            continue
        total += info.file_size
        if total > MAX_EXTRACTED_BYTES:
            raise UpdateError("Update package extracts too large.")
        dest = os.path.join(stage_dir, *rel.split("/"))
        # Belt and braces: dest must stay inside stage_dir.
        if os.path.commonpath([os.path.abspath(stage_dir),
                               os.path.abspath(dest)]) != \
                os.path.abspath(stage_dir):
            raise UpdateError(f"Unsafe path in update package: {rel!r}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with archive.open(info) as src, open(dest, "wb") as fh:
            shutil.copyfileobj(src, fh, 256 * 1024)
        files.append(rel)
    if not files:
        raise UpdateError(
            "No SwiftGrab files found in that package — is it a "
            "swiftgrab update zip (see MAKE-RELEASE)?")
    version = str(metadata.get("version", "")).strip().lstrip("v")
    if version:
        parse_version(version)
    return {"version": version or None,
            "notes": str(metadata.get("notes", ""))[:8000],
            "files": sorted(files), "ignored": sorted(ignored),
            "has_exe": "SwiftGrab.exe" in files}


# --------------------------------------------------------------- apply
def audit_log(install_dir: str, event: str, **details) -> None:
    """Append one JSON line to update.log (never the API token)."""
    record = {"time": datetime.now(timezone.utc).isoformat(),
              "event": event, **details}
    try:
        with open(os.path.join(install_dir, "update.log"), "a",
                  encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass


def _replace_file(src: str, dest: str) -> None:
    """Replace dest with src. A running Windows exe cannot be
    overwritten but can be renamed, so move it aside first."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    try:
        os.replace(src, dest)
        return
    except OSError:
        pass
    if not os.path.exists(dest):
        # Nothing to move aside (e.g. a file the install never had,
        # like assets/logo.png in a frozen install) — just place it.
        os.replace(src, dest)
        return
    aside = f"{dest}.old-{int(time.time())}"
    os.rename(dest, aside)          # running exe: rename works
    try:
        os.replace(src, dest)
    except OSError:
        os.rename(aside, dest)      # put it back
        raise


def apply_staged(stage_dir: str, install_dir: str,
                 current_version: str, new_version: str | None,
                 settings_file: str | None = None) -> dict:
    """Back up current files, then replace allowlisted files from
    the staged package. settings.json is snapshotted and restored
    if anything touches it (it is not allowlisted, so nothing
    should). Rolls back on failure. Returns {backup_dir, files}."""
    staged = []
    for root, _dirs, names in os.walk(stage_dir):
        for name in names:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, stage_dir).replace(os.sep, "/")
            if rel in ALLOWED_FILES:
                staged.append(rel)
    if not staged:
        raise UpdateError("Nothing staged to install.")

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = os.path.join(
        install_dir, f".backup-{current_version}-{stamp}")
    settings_snapshot = None
    if settings_file and os.path.isfile(settings_file):
        with open(settings_file, "rb") as fh:
            settings_snapshot = fh.read()

    # Backup every file we are about to replace.
    os.makedirs(backup_dir, exist_ok=True)
    backed_up = []
    for rel in staged:
        dest = os.path.join(install_dir, *rel.split("/"))
        if os.path.isfile(dest):
            target = os.path.join(backup_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(dest, target)
            backed_up.append(rel)
    with open(os.path.join(backup_dir, "backup-info.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"from_version": current_version,
                   "to_version": new_version, "files": backed_up,
                   "time": datetime.now(timezone.utc).isoformat()},
                  fh, indent=2)

    applied = []
    try:
        for rel in staged:
            src = os.path.join(stage_dir, *rel.split("/"))
            dest = os.path.join(install_dir, *rel.split("/"))
            # Copy (not move) so staging survives for inspection;
            # via a temp file in the dest folder for atomicity.
            # The dest folder may not exist yet (frozen installs have
            # no assets/, extension/icons/, host/ …) — create it
            # before mkstemp, which needs an existing directory.
            dest_dir = os.path.dirname(dest) or install_dir
            os.makedirs(dest_dir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=dest_dir,
                prefix=".swiftgrab-update-")
            try:
                with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                    shutil.copyfileobj(inp, out, 256 * 1024)
                _replace_file(tmp, dest)
            finally:
                _remove_quietly(tmp)
            applied.append(rel)
    except Exception as exc:
        _restore(backup_dir, install_dir, backed_up)
        # Remove files this update newly added (not in the backup),
        # so a failed apply leaves the install as it was.
        for rel in applied:
            if rel not in backed_up:
                _remove_quietly(
                    os.path.join(install_dir, *rel.split("/")))
        audit_log(install_dir, "apply_failed_rolled_back",
                  from_version=current_version,
                  to_version=new_version, error=str(exc))
        raise UpdateError(
            f"Update failed and was rolled back: {exc}")

    if settings_snapshot is not None:
        try:
            with open(settings_file, "rb") as fh:
                current = fh.read()
        except OSError:
            current = None
        if current != settings_snapshot:
            with open(settings_file, "wb") as fh:
                fh.write(settings_snapshot)
    audit_log(install_dir, "applied", from_version=current_version,
              to_version=new_version, files=len(applied),
              backup=os.path.basename(backup_dir))
    return {"backup_dir": backup_dir, "files": sorted(applied)}


def _restore(backup_dir: str, install_dir: str, files) -> None:
    """Copy backup files back (backup itself is kept intact)."""
    for rel in files:
        src = os.path.join(backup_dir, *rel.split("/"))
        dest = os.path.join(install_dir, *rel.split("/"))
        if not os.path.isfile(src):
            continue
        try:
            os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=os.path.dirname(dest) or install_dir,
                prefix=".swiftgrab-restore-")
            try:
                with os.fdopen(fd, "wb") as out, open(src, "rb") as inp:
                    shutil.copyfileobj(inp, out, 256 * 1024)
                _replace_file(tmp, dest)
            finally:
                _remove_quietly(tmp)
        except OSError:
            pass


def latest_backup(install_dir: str) -> dict | None:
    try:
        names = [n for n in os.listdir(install_dir)
                 if n.startswith(".backup-")]
    except OSError:
        return None
    for name in sorted(names, reverse=True):
        info_path = os.path.join(install_dir, name, "backup-info.json")
        try:
            with open(info_path, encoding="utf-8") as fh:
                info = json.load(fh)
            info["dir"] = os.path.join(install_dir, name)
            info["name"] = name
            return info
        except (OSError, ValueError):
            continue
    return None


def rollback(install_dir: str, current_version: str) -> dict:
    """Restore the most recent backup (files it replaced)."""
    backup = latest_backup(install_dir)
    if not backup:
        raise UpdateError("No update backup found to roll back to.")
    files = [f for f in backup.get("files", []) if f in ALLOWED_FILES]
    if not files:
        raise UpdateError("That backup contains no app files.")
    _restore(backup["dir"], install_dir, files)
    audit_log(install_dir, "rolled_back",
              from_version=current_version,
              to_version=backup.get("from_version"),
              backup=backup["name"])
    return {"version": backup.get("from_version"), "files": files}


def build_release_zip(root: str, version: str, notes: str,
                      out_path: str, include_exe: bool = False) -> dict:
    """MAKE-RELEASE core: zip the allowlisted release files from
    the source tree (+ dist exes when include_exe) with metadata.
    Returns {path, sha256, files}."""
    parse_version(version)
    files = []
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in RELEASE_FILES:
            full = os.path.join(root, *rel.split("/"))
            if os.path.isfile(full):
                zf.write(full, rel)
                files.append(rel)
        if include_exe:
            for src_rel, arc in (("dist/SwiftGrab.exe", "SwiftGrab.exe"),
                                 ("dist/swiftgrab_host.exe",
                                  "host/swiftgrab_host.exe")):
                full = os.path.join(root, *src_rel.split("/"))
                if not os.path.isfile(full):
                    raise UpdateError(
                        f"--include-exe needs {src_rel} — run "
                        "BUILD-INSTALLER.bat first (it builds dist/).")
                zf.write(full, arc)
                files.append(arc)
        zf.writestr(METADATA_NAME, json.dumps(
            {"version": version, "notes": notes,
             "created": datetime.now(timezone.utc).isoformat()},
            indent=2))
    return {"path": out_path, "sha256": sha256_file(out_path),
            "files": files}
