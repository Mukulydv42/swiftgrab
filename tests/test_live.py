#!/usr/bin/env python3
"""Live tests for SwiftGrab engine + video extraction. Run: python3 tests/test_live.py"""
import hashlib
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from engine import Download  # noqa: E402

WORK = "/tmp/swiftgrab-test"
FILE_URL = "https://proof.ovh.net/files/10Mb.dat"   # 10 MiB, Accept-Ranges: bytes
VIDEO_URL = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"  # Big Buck Bunny, CC-BY Blender Foundation


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_download(name, segments, pause_at=None):
    dest = os.path.join(WORK, name)
    os.makedirs(dest, exist_ok=True)
    dl = Download(FILE_URL, dest, segments=segments)
    t0 = time.time()
    dl.start()
    if pause_at:
        while dl.status == "downloading" and (dl.progress or 0) < pause_at:
            time.sleep(0.05)
        dl.pause()
        dl.wait(timeout=30)
        got = dl.downloaded
        print(f"  paused at {got} bytes, status={dl.status}")
        assert dl.status == "paused" and 0 < got < (dl.total_size or 0), \
            "pause did not stop mid-download"
        dl.resume()
    status = dl.wait(timeout=300)
    dt = time.time() - t0
    print(f"  {name}: status={status} segments={len(dl.segments)} "
          f"ranges={dl.supports_ranges} size={dl.total_size} "
          f"time={dt:.1f}s file={dl.dest_path}")
    assert status == "complete", dl.error
    return dl.dest_path


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK)

    print("[1] Segmented download (8 connections)")
    seg_file = run_download("segmented", segments=8)

    print("[2] Single-connection download (reference)")
    single_file = run_download("single", segments=1)

    print("[3] Pause / resume")
    resumed_file = run_download("resumed", segments=4, pause_at=0.25)

    hashes = {n: sha256(p) for n, p in
              [("segmented", seg_file), ("single", single_file),
               ("resumed", resumed_file)]}
    for n, h in hashes.items():
        print(f"  sha256 {n}: {h}")
    assert len(set(hashes.values())) == 1, "CHECKSUM MISMATCH"
    print("  ✓ all three byte-identical")

    print("[4] Video probe + download (yt-dlp)")
    from video import HAVE_YTDLP, VideoDownload, probe_video
    if not HAVE_YTDLP:
        print("  SKIP: yt-dlp not installed")
        return
    info = probe_video(VIDEO_URL)
    print(f"  title={info['title']!r} uploader={info['uploader']!r}")
    for opt in info["options"]:
        print(f"    option: {opt['label']}")
    # Smallest video option (last before audio-only) to keep the test light.
    choice = info["options"][-2] if len(info["options"]) > 1 \
        else info["options"][0]
    print(f"  downloading: {choice['label']}")
    vdir = os.path.join(WORK, "video")
    os.makedirs(vdir, exist_ok=True)
    vdl = VideoDownload(VIDEO_URL, vdir, info["title"], choice["selector"],
                        audio_only=bool(choice.get("audio_only")),
                        approx_size=choice.get("size"))
    vdl.start()
    status = vdl.wait(timeout=600)
    print(f"  video status={status} file={vdl.dest_path} "
          f"size={os.path.getsize(vdl.dest_path) if os.path.exists(vdl.dest_path) else 0}")
    assert status == "complete", vdl.error
    assert os.path.getsize(vdl.dest_path) > 10_000
    print("  ✓ video downloaded")

    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
