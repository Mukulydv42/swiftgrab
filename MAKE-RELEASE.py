#!/usr/bin/env python3
"""
Build a SwiftGrab update release: update zip + manifest.json.

Publishing = upload those two files anywhere over HTTPS (GitHub
Releases works well) and point Settings -> Update source at the
manifest URL. See README "Updates" for the full walkthrough.

Examples:
  python3 MAKE-RELEASE.py --notes "Bug fixes"
  python3 MAKE-RELEASE.py --notes "Bug fixes" \\
      --base-url https://github.com/YOU/swiftgrab/releases/download/v1.6.0
  MAKE-RELEASE.bat --include-exe --base-url https://.../v1.6.0

--include-exe adds dist/SwiftGrab.exe + dist/swiftgrab_host.exe (built by
BUILD-INSTALLER.bat) so installed .exe copies update the app itself,
not just the extension files. Without it the package updates
source installs and extension files only.

Options:
  --version X.Y.Z   default: engine.VERSION
  --notes TEXT      release notes shown in Settings (or --notes-file)
  --base-url URL    where the zip will be hosted; manifest
                    package_url becomes <base-url>/<zip name>.
                    Omit to fill in package_url by hand later.
  --min-version X   oldest installed version allowed to apply this
                    update directly (older installs are told to run
                    the full setup first)
  --out DIR         default: release/
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from engine import VERSION
from updater import UpdateError, build_release_zip, validate_update_url


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default=VERSION)
    ap.add_argument("--notes", default="")
    ap.add_argument("--notes-file")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--min-version", default="")
    ap.add_argument("--include-exe", action="store_true")
    ap.add_argument("--out", default="release")
    args = ap.parse_args()

    notes = args.notes
    if args.notes_file:
        with open(args.notes_file, encoding="utf-8") as fh:
            notes = fh.read().strip()
    root = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(root, args.out)
    os.makedirs(out_dir, exist_ok=True)
    zip_name = f"swiftgrab-update-{args.version}.zip"
    zip_path = os.path.join(out_dir, zip_name)
    try:
        result = build_release_zip(root, args.version, notes, zip_path,
                                   include_exe=args.include_exe)
    except UpdateError as exc:
        print(f"ERROR: {exc}")
        return 1

    if args.base_url:
        package_url = args.base_url.rstrip("/") + "/" + zip_name
        try:
            validate_update_url(package_url, "Package URL")
        except UpdateError as exc:
            print(f"ERROR: {exc}")
            return 1
    else:
        package_url = f"https://YOUR-HOST/{zip_name}"
    manifest = {"version": args.version, "notes": notes,
                "package_url": package_url,
                "sha256": result["sha256"]}
    if args.min_version:
        manifest["min_version"] = args.min_version
    manifest_path = os.path.join(out_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    print(f"Built {zip_path} ({len(result['files'])} files)")
    print(f"  sha256: {result['sha256']}")
    print(f"Built {manifest_path}")
    print(f"  package_url: {package_url}")
    if not args.base_url:
        print("  NOTE: edit package_url in manifest.json to the real "
              "HTTPS URL of the zip (or re-run with --base-url).")
    if not args.include_exe:
        print("  NOTE: source/extension package only. For installed "
              "SwiftGrab.exe copies, run BUILD-INSTALLER.bat first, "
              "then re-run with --include-exe.")
    print("\nPublish: upload BOTH files to the same release/host, "
          "then set\nSettings -> Update source to the manifest URL "
          "on each install (once).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
