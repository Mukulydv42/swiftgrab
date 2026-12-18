#!/usr/bin/env python3
"""
SwiftGrab — core download engine (stdlib only).

Features
--------
- Multi-connection segmented downloading via HTTP Range requests
  (file is split into N segments, each downloaded in its own thread
  into its own .part file, merged on completion).
- Pause / resume: progress is the size of each .part file plus a
  small JSON state file next to the destination, so an interrupted
  download (even after quitting the app) can resume where it left off.
- Speed + ETA from a rolling byte counter.
- Queue with a maximum number of concurrent downloads.
- Per-segment retry with backoff.
- Automatic fallback to a single connection when the server does
  not advertise/allow Range requests or does not report a size.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

VERSION = "1.7.4"
USER_AGENT = f"SwiftGrab/{VERSION} (+https://example.invalid/swiftgrab)"
CHUNK = 256 * 1024          # read/write chunk size
MAX_RETRIES = 4             # per segment
STATE_SUFFIX = ".mdm.json"  # resume-state file suffix
MAX_SEGMENTS = 32
MAX_FILENAME = 180


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def human_size(n: float | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def human_time(seconds: float | None) -> str:
    if seconds is None or seconds == float("inf"):
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


_RESERVED_NAMES = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)})


def safe_filename(name: str | None, default: str = "download.bin") -> str:
    """Reduce any caller/server-supplied name to a plain file name.

    Security (audit H2): percent-decode FIRST (repeatedly, so
    double-encoded payloads can't hide separators), then strip every
    path component on both / and \\, control/illegal characters,
    leading/trailing dots and spaces, and Windows reserved device
    names. The result can never escape the destination folder.
    """
    text = str(name or "")
    for _ in range(3):  # decode until stable: %252f -> %2f -> /
        decoded = urllib.parse.unquote(text)
        if decoded == text:
            break
        text = decoded
    text = text.replace("\\", "/").rstrip("/")
    text = text.rsplit("/", 1)[-1]           # last component only
    text = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", text)
    text = text.strip().strip(".").strip()
    text = text.rstrip(". ")                  # Windows strips these
    if not text or text in (".", ".."):
        return default
    stem, ext = os.path.splitext(text)
    if stem.upper() in _RESERVED_NAMES or text.upper() in _RESERVED_NAMES:
        text = "_" + text
        stem, ext = os.path.splitext(text)
    if len(text) > MAX_FILENAME:
        keep = max(1, MAX_FILENAME - len(ext))
        text = stem[:keep].rstrip(". ") + ext
    return text or default


def safe_join(dest_dir: str, filename: str) -> str:
    """Join filename onto dest_dir, asserting it stays inside (H2)."""
    base = os.path.abspath(dest_dir)
    dest = os.path.abspath(os.path.join(base, safe_filename(filename)))
    if os.path.commonpath([base, dest]) != base:
        raise ValueError("filename escapes the download folder")
    return dest


def filename_from_url(url: str) -> str:
    # Decode the whole path first, then sanitise: taking basename
    # before unquoting let ..%2f..%2fStartup%2fevil.bat through.
    path = urllib.parse.urlparse(url).path
    return safe_filename(path)


def unique_path(path: str) -> str:
    """Return path, or path with ' (1)', ' (2)', ... if it already exists.

    Uses lexists so a (possibly broken) symlink at the destination is
    never written through (audit L6).
    """
    if not os.path.lexists(path):
        return path
    root, ext = os.path.splitext(path)
    i = 1
    while os.path.lexists(f"{root} ({i}){ext}"):
        i += 1
    return f"{root} ({i}){ext}"


# --------------------------------------------------------------------------
# URL safety (audit H3: no loopback / private / LAN targets)
# --------------------------------------------------------------------------

class BlockedURLError(ValueError):
    """URL points at a non-public address or is otherwise unsafe."""


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # is_global is False for private/loopback/link-local/reserved/
    # multicast/shared-address (100.64/10) space alike.
    return bool(ip.is_global)


def _literal_ip(host: str):
    """Parse IP literals incl. inet_aton forms (2130706433, 0x7f000001,
    0177.0.0.1) that browsers/urllib may interpret as addresses."""
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fA-Fx.]+", host) and any(c.isdigit() for c in host):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(host))
        except OSError:
            return None
    return None


def validate_public_url(url: str, allow_private: bool = False) -> str:
    """Return url if it is a public http(s) URL, else raise.

    Blocks credentials-in-URL, localhost/.local/.internal names, and
    hosts that are — or resolve to — loopback/private/link-local/
    reserved addresses (SSRF into the LAN, router admin pages, the
    app's own API). allow_private is an explicit user/test override.
    DNS is checked at add/probe time and again on every redirect
    (engine); a name that fails to resolve is left to fail naturally
    at connect time. Residual TOCTOU between check and connect is
    accepted for a local app (documented in SECURITY-AUDIT.md).
    """
    parts = urllib.parse.urlparse(str(url or "").strip())
    if parts.scheme not in ("http", "https"):
        raise BlockedURLError("Only http:// and https:// URLs are supported.")
    if parts.username or parts.password:
        raise BlockedURLError("URLs with embedded credentials are not supported.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedURLError("That URL has no host.")
    if allow_private:
        return url
    if host in ("localhost",) or host.endswith(
            (".localhost", ".local", ".internal", ".home.arpa")):
        raise BlockedURLError(
            "Downloads from local/private network addresses are blocked.")
    literal = _literal_ip(host)
    if literal is not None:
        if not _ip_is_public(literal):
            raise BlockedURLError(
                "Downloads from local/private network addresses are blocked.")
        return url
    try:
        infos = socket.getaddrinfo(host, parts.port or
                                   (443 if parts.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError:
        return url  # unresolvable now; the connection will fail plainly
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if not _ip_is_public(ip):
            raise BlockedURLError(
                "That host resolves to a local/private address; blocked.")
    return url


class _ValidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect target (public URL -> LAN bounce)."""

    def __init__(self, allow_private: bool = False):
        self._allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_public_url(newurl, allow_private=self._allow_private)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(req, timeout: float, allow_private: bool = False):
    opener = urllib.request.build_opener(
        _ValidatingRedirectHandler(allow_private))
    return opener.open(req, timeout=timeout)


# --------------------------------------------------------------------------
# One download
# --------------------------------------------------------------------------

@dataclass
class Segment:
    index: int
    start: int          # first byte (inclusive)
    end: int            # last byte (inclusive); -1 = to EOF (single-conn)
    part_path: str
    done: int = 0       # bytes already on disk for this segment

    @property
    def length(self) -> int | None:
        return None if self.end < 0 else self.end - self.start + 1

    @property
    def complete(self) -> bool:
        length = self.length
        return length is not None and self.done >= length


class Download:
    """A single download job. Thread-safe status fields for the GUI."""

    STATUSES = ("queued", "downloading", "paused", "merging",
                "complete", "error", "cancelled")

    def __init__(self, url: str, dest_dir: str, segments: int = 8,
                 filename: str | None = None,
                 allow_private: bool = False):
        self.id = secrets.token_hex(8)  # 16 hex chars (audit L7)
        self.url = validate_public_url(url, allow_private=allow_private)
        self.allow_private = allow_private
        self.dest_dir = dest_dir
        self.requested_segments = max(1, min(MAX_SEGMENTS, segments))
        self.filename = safe_filename(filename) if filename \
            else filename_from_url(url)
        self.dest_path = safe_join(dest_dir, self.filename)
        self.state_path = self.dest_path + STATE_SUFFIX

        self.status = "queued"
        self.error: str | None = None
        self.total_size: int | None = None
        self.supports_ranges = False
        self.segments: list[Segment] = []

        self._pause = threading.Event()    # set => paused
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._bytes_at_start = 0
        self._started_at: float | None = None
        self._speed = 0.0                 # bytes/sec, smoothed
        self._last_sample_t = 0.0
        self._last_sample_bytes = 0
        self._thread: threading.Thread | None = None

    # -- progress ------------------------------------------------------
    @property
    def downloaded(self) -> int:
        return sum(s.done for s in self.segments)

    @property
    def progress(self) -> float | None:
        if not self.total_size:
            return None
        return min(1.0, self.downloaded / self.total_size)

    @property
    def speed(self) -> float:
        return self._speed if self.status == "downloading" else 0.0

    @property
    def eta(self) -> float | None:
        if not self.total_size or self._speed <= 0:
            return None
        return max(0.0, (self.total_size - self.downloaded) / self._speed)

    def _sample_speed(self) -> None:
        now = time.monotonic()
        if now - self._last_sample_t < 0.5:
            return
        got = self.downloaded
        dt = now - self._last_sample_t
        instant = (got - self._last_sample_bytes) / dt if dt > 0 else 0
        # Exponential smoothing keeps the readout steady.
        self._speed = instant if self._speed == 0 else \
            0.6 * self._speed + 0.4 * instant
        self._last_sample_t = now
        self._last_sample_bytes = got

    # -- probing -------------------------------------------------------
    def _probe(self) -> None:
        """Learn file size + range support. Tries HEAD, then a 1-byte GET."""
        headers = {"User-Agent": USER_AGENT}
        # 1) HEAD
        try:
            req = urllib.request.Request(self.url, method="HEAD",
                                         headers=headers)
            with _open(req, timeout=30, allow_private=self.allow_private) as resp:
                length = resp.headers.get("Content-Length")
                self.total_size = int(length) if length else None
                self.supports_ranges = \
                    "bytes" in (resp.headers.get("Accept-Ranges") or "")
                self._maybe_filename(resp.headers.get("Content-Disposition"))
                if self.total_size:
                    return
        except Exception:
            pass
        # 2) Ranged GET of a single byte — reveals size via Content-Range
        #    and proves range support if the server answers 206.
        req = urllib.request.Request(
            self.url, headers={**headers, "Range": "bytes=0-0"})
        with _open(req, timeout=30, allow_private=self.allow_private) as resp:
            self._maybe_filename(resp.headers.get("Content-Disposition"))
            if resp.status == 206:
                self.supports_ranges = True
                crange = resp.headers.get("Content-Range", "")
                # e.g. "bytes 0-0/1048576"
                if "/" in crange and crange.rsplit("/", 1)[1].isdigit():
                    self.total_size = int(crange.rsplit("/", 1)[1])
            else:
                length = resp.headers.get("Content-Length")
                self.total_size = int(length) if length else None
                self.supports_ranges = False
            resp.read(1)
        if self.total_size:
            try:
                free = shutil.disk_usage(self.dest_dir).free
            except OSError:
                free = None
            if free is not None and self.total_size > free:
                raise IOError(
                    f"Not enough free disk space: file is "
                    f"{human_size(self.total_size)}, only "
                    f"{human_size(free)} free.")

    def _maybe_filename(self, disposition: str | None) -> None:
        if not disposition or "filename" not in disposition:
            return
        # RFC 5987 filename*=UTF-8''... wins over plain filename=.
        match = re.search(r"filename\*\s*=\s*(?:UTF-8'')?\"?([^\";]+)",
                          disposition, re.IGNORECASE)
        if not match:
            match = re.search(r'filename\s*=\s*"?([^";]+)',
                              disposition, re.IGNORECASE)
        if not match:
            return
        name = safe_filename(match.group(1).strip(' "'))
        if name and name != self.filename and not self.segments:
            self.filename = name
            self.dest_path = safe_join(self.dest_dir, name)
            self.state_path = self.dest_path + STATE_SUFFIX

    # -- segment planning / resume state -------------------------------
    def _plan_segments(self) -> None:
        os.makedirs(self.dest_dir, exist_ok=True)
        if self.total_size:  # disk-fill guard (audit M6)
            try:
                free = shutil.disk_usage(self.dest_dir).free
            except OSError:
                free = None
            if free is not None and self.total_size > free:
                raise IOError(
                    f"Not enough free disk space: file is "
                    f"{human_size(self.total_size)}, only "
                    f"{human_size(free)} free.")
        if self._load_state():
            return  # resumed plan from a previous session
        if self.supports_ranges and self.total_size:
            n = min(self.requested_segments, max(1, self.total_size // (512 * 1024)))
            base, extra = divmod(self.total_size, n)
            pos = 0
            for i in range(n):
                size = base + (1 if i < extra else 0)
                self.segments.append(Segment(
                    i, pos, pos + size - 1,
                    f"{self.dest_path}.part{i}"))
                pos += size
        else:
            # Single connection, unknown end.
            self.segments = [Segment(0, 0, -1, f"{self.dest_path}.part0")]
        self._save_state()

    def _save_state(self) -> None:
        state = {
            "url": self.url,
            "filename": self.filename,
            "total_size": self.total_size,
            "supports_ranges": self.supports_ranges,
            "segments": [{"index": s.index, "start": s.start, "end": s.end}
                         for s in self.segments],
        }
        try:
            with open(self.state_path, "w", encoding="utf-8") as fh:
                json.dump(state, fh)
        except OSError:
            pass

    def _load_state(self) -> bool:
        """Restore a previous plan; progress = current .part file sizes."""
        if not os.path.exists(self.state_path):
            return False
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        except (OSError, ValueError):
            return False
        if not isinstance(state, dict) or state.get("url") != self.url:
            return False
        # Validate the on-disk plan before trusting it (audit L5):
        # a planted .mdm.json must not steer part-file paths/writes.
        items = state.get("segments")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_SEGMENTS:
            return False
        total = state.get("total_size")
        if total is not None and not (isinstance(total, int)
                                      and 0 < total < 2 ** 63):
            return False
        segments, seen = [], set()
        for item in items:
            if not isinstance(item, dict):
                return False
            index, start, end = (item.get("index"), item.get("start"),
                                 item.get("end"))
            if not all(isinstance(v, int) and not isinstance(v, bool)
                       for v in (index, start, end)):
                return False
            if not (0 <= index < MAX_SEGMENTS and index not in seen
                    and start >= 0 and end >= -1
                    and (end == -1 or end >= start)):
                return False
            seen.add(index)
            part = f"{self.dest_path}.part{index}"
            done = os.path.getsize(part) if os.path.exists(part) \
                and not os.path.islink(part) else 0
            seg = Segment(index, start, end, part, done=done)
            if seg.length is not None:
                seg.done = min(seg.done, seg.length)
            segments.append(seg)
        self.total_size = total or self.total_size
        self.supports_ranges = bool(state.get("supports_ranges"))
        self.segments = segments
        return bool(self.segments)

    # -- transfer ------------------------------------------------------
    def _download_segment(self, seg: Segment) -> None:
        attempt = 0
        while not seg.complete and not self._cancel.is_set():
            if self._pause.is_set():
                return
            attempt += 1
            try:
                headers = {"User-Agent": USER_AGENT}
                if seg.end >= 0:
                    headers["Range"] = f"bytes={seg.start + seg.done}-{seg.end}"
                elif seg.done:
                    headers["Range"] = f"bytes={seg.done}-"
                req = urllib.request.Request(self.url, headers=headers)
                with _open(req, timeout=60, allow_private=self.allow_private) as resp:
                    if seg.done and resp.status != 206:
                        # Server ignored our resume offset: restart segment.
                        seg.done = 0
                    mode = "ab" if seg.done else "wb"
                    if os.path.islink(seg.part_path):
                        os.remove(seg.part_path)  # never write through
                        seg.done, mode = 0, "wb"
                    with open(seg.part_path, mode) as fh:
                        while not self._cancel.is_set():
                            if self._pause.is_set():
                                return
                            chunk = resp.read(CHUNK)
                            if not chunk:
                                break
                            if seg.length is not None:
                                chunk = chunk[: seg.length - seg.done]
                            fh.write(chunk)
                            seg.done += len(chunk)
                            self._sample_speed()
                            if seg.complete:
                                break
                if seg.complete or seg.end < 0:
                    return
                raise IOError("connection closed early")
            except Exception as exc:  # noqa: BLE001 - retry any transfer error
                if self._cancel.is_set() or self._pause.is_set():
                    return
                if attempt >= MAX_RETRIES:
                    raise
                time.sleep(min(2 ** attempt, 10))
                # Re-sync done with what's actually on disk.
                if os.path.exists(seg.part_path):
                    seg.done = os.path.getsize(seg.part_path)
                    if seg.length is not None:
                        seg.done = min(seg.done, seg.length)

    def _merge(self) -> None:
        self.status = "merging"
        final = unique_path(self.dest_path)  # lexists: skips symlinks too
        with open(final, "wb") as out:
            for seg in sorted(self.segments, key=lambda s: s.index):
                with open(seg.part_path, "rb") as fh:
                    while True:
                        chunk = fh.read(CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
        self.dest_path = final
        for seg in self.segments:
            _silent_remove(seg.part_path)
        _silent_remove(self.state_path)

    def _run(self) -> None:
        try:
            self.status = "downloading"
            self._started_at = time.monotonic()
            self._last_sample_t = self._started_at
            if not self.segments:
                self._probe()
                self._plan_segments()
            self._last_sample_bytes = self.downloaded

            errors: list[BaseException] = []

            def worker(seg: Segment) -> None:
                try:
                    self._download_segment(seg)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(s,),
                                         daemon=True)
                       for s in self.segments if not s.complete]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            if self._cancel.is_set():
                self.status = "cancelled"
                return
            if self._pause.is_set():
                self.status = "paused"
                self._save_state()
                return
            if errors:
                raise errors[0]
            if self.total_size and self.downloaded < self.total_size:
                raise IOError(
                    f"incomplete: {self.downloaded}/{self.total_size} bytes")
            self._merge()
            self.status = "complete"
        except Exception as exc:  # noqa: BLE001
            self.status = "error"
            self.error = str(exc)

    # -- controls ------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._pause.clear()
        self._cancel.clear()
        self.error = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def pause(self) -> None:
        if self.status == "downloading":
            self._pause.set()

    def resume(self) -> None:
        if self.status in ("paused", "error", "queued", "cancelled"):
            self.start()

    def cancel(self, delete_parts: bool = False) -> None:
        self._cancel.set()
        self._pause.clear()
        if self.status in ("queued", "paused"):
            self.status = "cancelled"
        if delete_parts:
            for seg in self.segments:
                _silent_remove(seg.part_path)
            _silent_remove(self.state_path)

    def wait(self, timeout: float | None = None) -> str:
        if self._thread:
            self._thread.join(timeout)
        return self.status


def _silent_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Queue manager
# --------------------------------------------------------------------------

class DownloadManager:
    """Runs at most `max_concurrent` downloads at once; rest stay queued."""

    def __init__(self, max_concurrent: int = 3):
        self.max_concurrent = max(1, max_concurrent)
        self.downloads: list[Download] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._scheduler = threading.Thread(target=self._schedule,
                                           daemon=True)
        self._scheduler.start()

    def add(self, url: str, dest_dir: str, segments: int = 8,
            filename: str | None = None,
            allow_private: bool = False) -> Download:
        dl = Download(url, dest_dir, segments, filename,
                      allow_private=allow_private)
        with self._lock:
            self.downloads.append(dl)
        return dl

    def remove(self, dl: Download, delete_parts: bool = True) -> None:
        dl.cancel(delete_parts=delete_parts)
        with self._lock:
            if dl in self.downloads:
                self.downloads.remove(dl)

    def _schedule(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                active = sum(1 for d in self.downloads
                             if d.status == "downloading")
                for dl in self.downloads:
                    if active >= self.max_concurrent:
                        break
                    if dl.status == "queued":
                        dl.start()
                        active += 1
            time.sleep(0.3)

    def shutdown(self) -> None:
        self._stop.set()
        for dl in self.downloads:
            if dl.status == "downloading":
                dl.pause()
