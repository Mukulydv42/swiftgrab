#!/usr/bin/env python3
"""Restore binary assets from sibling .b64 text files.

The repo is pushed as text only, so binary assets (logo, extension
icons) are committed as base64 in <name>.b64 files. CI runs this
before building/testing; it recreates each binary only if missing,
so local originals are never overwritten.
"""
import base64
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent
ASSETS = [
    "assets/logo.ico",
    "assets/logo.png",
    "extension/icons/icon16.png",
    "extension/icons/icon32.png",
    "extension/icons/icon48.png",
    "extension/icons/icon128.png",
]


def main() -> int:
    for rel in ASSETS:
        target = ROOT / rel
        encoded = ROOT / (rel + ".b64")
        if target.exists():
            print(f"present, skipped: {rel}")
            continue
        if not encoded.exists():
            print(f"ERROR: missing both {rel} and {rel}.b64", file=sys.stderr)
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(encoded.read_text()))
        print(f"restored: {rel} ({target.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
