#!/usr/bin/env python3
"""Safe auto-update for the bundled yt-dlp extractor library.

Weekly (throttled) check of PyPI for a newer yt-dlp. The wheel is
downloaded only from files.pythonhosted.org, verified against the
SHA-256 digest PyPI publishes, and only its yt_dlp/ package is
extracted (zip-slip checked) into a per-user folder. video.py puts
the newest such folder on sys.path at startup, so the update takes
effect on next launch; the bundled copy remains the fallback.
Failures are silent — a broken network must never break downloads.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile

PYPI_JSON = "https://pypi.org/pypi/yt-dlp/json"
ALLOWED_WHEEL_HOST = "files.pythonhosted.org"
CHECK_INTERVAL = 7 * 24 * 3600
MAX_WHEEL_BYTES = 32 * 1024 * 1024
_VERSION_RE = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?$")


def update_root() -> str:
    override = os.environ.get("SWIFTGRAB_YTDLP_DIR")
    if override:
        return override
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "SwiftGrab", "yt-dlp-updates")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library",
                            "Application Support", "SwiftGrab",
                            "yt-dlp-updates")
    return os.path.join(os.path.expanduser("~"), ".local", "share",
                        "SwiftGrab", "yt-dlp-updates")


def version_key(version: str) -> tuple:
    return tuple(int(p) for p in str(version).split(".") if p.isdigit())


def installed_update_dirs(root: str | None = None) -> list[str]:
    root = root or update_root()
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for name in names:
        path = os.path.join(root, name)
        if _VERSION_RE.match(name) and os.path.isfile(
                os.path.join(path, "yt_dlp", "__init__.py")):
            out.append(path)
    return sorted(out, key=lambda p: version_key(os.path.basename(p)))


def activate_latest(root: str | None = None) -> str | None:
    """Put newest downloaded yt-dlp ahead of the bundled copy."""
    dirs = installed_update_dirs(root)
    if not dirs:
        return None
    latest = dirs[-1]
    if latest not in sys.path:
        sys.path.insert(0, latest)
    return latest


def _fetch_json(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(
        url, headers={"User-Agent": "SwiftGrab yt-dlp updater"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))


def latest_release() -> tuple[str, str, str] | None:
    """(version, wheel_url, sha256) for latest yt-dlp on PyPI."""
    data = _fetch_json(PYPI_JSON)
    version = str((data.get("info") or {}).get("version") or "")
    if not _VERSION_RE.match(version):
        return None
    for item in data.get("urls") or []:
        url = str(item.get("url") or "")
        parsed = urllib.parse.urlparse(url)
        digest = str((item.get("digests") or {}).get("sha256") or "")
        if (item.get("packagetype") == "bdist_wheel"
                and parsed.scheme == "https"
                and parsed.hostname == ALLOWED_WHEEL_HOST
                and re.fullmatch(r"[0-9a-f]{64}", digest)):
            return version, url, digest
    return None


def _download_verified(url: str, sha256: str, dest: str) -> None:
    req = urllib.request.Request(
        url, headers={"User-Agent": "SwiftGrab yt-dlp updater"})
    h = hashlib.sha256()
    total = 0
    with urllib.request.urlopen(req, timeout=60) as resp, \
            open(dest, "wb") as fh:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_WHEEL_BYTES:
                raise ValueError("yt-dlp wheel too large")
            h.update(chunk)
            fh.write(chunk)
    if h.hexdigest() != sha256:
        raise ValueError("yt-dlp wheel SHA-256 mismatch")


def install_wheel(wheel_path: str, version: str,
                  root: str | None = None) -> str:
    """Extract only yt_dlp/ from a verified wheel, atomically."""
    if not _VERSION_RE.match(version):
        raise ValueError("bad yt-dlp version")
    root = root or update_root()
    os.makedirs(root, exist_ok=True)
    staging = os.path.join(root, f".staging-{version}-{os.getpid()}")
    target = os.path.join(root, version)
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    try:
        with zipfile.ZipFile(wheel_path) as zf:
            members = [m for m in zf.infolist()
                       if m.filename.startswith("yt_dlp/")
                       and not m.is_dir()]
            if not any(m.filename == "yt_dlp/__init__.py"
                       for m in members):
                raise ValueError("wheel has no yt_dlp package")
            for m in members:
                dest = os.path.abspath(os.path.join(staging, m.filename))
                if not dest.startswith(os.path.abspath(staging) + os.sep):
                    raise ValueError("unsafe path in wheel")
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with zf.open(m) as src, open(dest, "wb") as fh:
                    shutil.copyfileobj(src, fh)
        shutil.rmtree(target, ignore_errors=True)
        os.replace(staging, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    # Keep only the two newest installs.
    for old in installed_update_dirs(root)[:-2]:
        shutil.rmtree(old, ignore_errors=True)
    return target


def maybe_update(current_version: str, root: str | None = None,
                 force: bool = False) -> dict:
    """Check (weekly) and install a newer yt-dlp. Never raises."""
    root = root or update_root()
    result = {"checked": False, "updated": None, "error": None}
    try:
        os.makedirs(root, exist_ok=True)
        marker = os.path.join(root, ".last-check")
        if not force:
            try:
                if time.time() - os.path.getmtime(marker) < CHECK_INTERVAL:
                    return result
            except OSError:
                pass
        # Mark before fetching so failures also throttle to weekly.
        with open(marker, "w", encoding="utf-8") as fh:
            fh.write(str(int(time.time())))
        result["checked"] = True
        release = latest_release()
        if not release:
            return result
        version, url, digest = release
        have = [current_version] + [os.path.basename(p)
                                    for p in installed_update_dirs(root)]
        if version_key(version) <= max(version_key(v) for v in have):
            return result
        wheel = os.path.join(root, f".yt-dlp-{version}.whl")
        try:
            _download_verified(url, digest, wheel)
            install_wheel(wheel, version, root)
        finally:
            try:
                os.remove(wheel)
            except OSError:
                pass
        result["updated"] = version
    except Exception as exc:  # noqa: BLE001 - silent by design
        result["error"] = str(exc)
    return result
