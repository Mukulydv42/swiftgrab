#!/usr/bin/env python3
"""Rename migration tests: Muse DM (<=v1.6.0) -> SwiftGrab v1.7.0.

First run with no SwiftGrab settings imports the old install's
settings.json (token/history/prefs); existing settings are never
overwritten."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
os.environ.pop("LOCALAPPDATA", None)

from app import migrate_legacy_settings  # noqa: E402

passed = failed = 0


def check(name, cond):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}")


with tempfile.TemporaryDirectory() as td:
    old = os.path.join(td, "Programs", "MuseDM")
    new = os.path.join(td, "Programs", "SwiftGrab")
    os.makedirs(old)
    os.makedirs(new)
    legacy = {"api_token": "t" * 40, "download_dir": td,
              "update_url": "https://example.com/manifest.json"}
    with open(os.path.join(old, "settings.json"), "w") as fh:
        json.dump(legacy, fh)
    target = os.path.join(new, "settings.json")

    check("imports legacy settings", migrate_legacy_settings(target))
    got = json.load(open(target))
    check("token preserved", got.get("api_token") == "t" * 40)
    check("prefs preserved",
          got.get("update_url") == legacy["update_url"])

    got["api_token"] = "n" * 40
    with open(target, "w") as fh:
        json.dump(got, fh)
    check("never overwrites own settings",
          not migrate_legacy_settings(target)
          and json.load(open(target))["api_token"] == "n" * 40)

with tempfile.TemporaryDirectory() as td:
    target = os.path.join(td, "SwiftGrab", "settings.json")
    os.makedirs(os.path.dirname(target))
    check("no legacy install -> no import",
          not migrate_legacy_settings(target)
          and not os.path.exists(target))

with tempfile.TemporaryDirectory() as td:
    old = os.path.join(td, "MuseDM")
    new = os.path.join(td, "SwiftGrab")
    os.makedirs(old)
    os.makedirs(new)
    with open(os.path.join(old, "settings.json"), "w") as fh:
        fh.write("{corrupt")
    target = os.path.join(new, "settings.json")
    check("corrupt legacy settings ignored",
          not migrate_legacy_settings(target))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
