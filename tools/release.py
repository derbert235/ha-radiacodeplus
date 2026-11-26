#!/usr/bin/env python3
"""Build a clean Home Assistant release package of the integration.

Creates:
    dist/radiacodeplus-<version>/   clean source folder (copy into custom_components)
    dist/radiacodeplus-<version>.zip zip of the same folder

Always excludes __pycache__, .DS_Store and other build cruft, so the folder
can be copied directly into Home Assistant's custom_components directory.

Usage:
    python3 tools/release.py
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
SRC = ROOT / "custom_components" / "radiacodeplus"
DIST = ROOT / "dist"

EXCLUDED_NAMES = {"__pycache__", ".DS_Store", "data_buf.bin"}
ALLOWED_SUFFIXES = {".py", ".json"}


def is_clean_file(path: Path) -> bool:
    if path.name in EXCLUDED_NAMES:
        return False
    return path.suffix in ALLOWED_SUFFIXES


def collect_files(base: Path) -> list[Path]:
    files = []
    for path in sorted(base.rglob("*")):
        if path.is_file() and is_clean_file(path):
            files.append(path)
    return files


def main() -> int:
    manifest = json.loads((SRC / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("version", "0.0.0")
    domain = manifest["domain"]

    target_dir = DIST / f"{domain}-{version}"
    target_zip = DIST / f"{domain}-{version}.zip"

    # Only remove this version's artifacts: other released versions stay in
    # dist/ as deployment snapshots for rollbacks (e.g. 0.4.0 / 0.4.2 / 0.5.0).
    if target_dir.exists():
        shutil.rmtree(target_dir)
    DIST.mkdir(parents=True, exist_ok=True)

    files = collect_files(SRC)
    for path in files:
        rel = path.relative_to(SRC)
        dest = target_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)

    with zipfile.ZipFile(target_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            rel = path.relative_to(SRC)
            zf.write(path, arcname=f"custom_components/{domain}/{rel}")

    print(f"Release {version}:")
    print(f"  folder: {target_dir}")
    print(f"  zip:    {target_zip} ({len(files)} files)")
    print("Copy the contents of custom_components/<domain> into Home Assistant,")
    print("then restart Home Assistant. No __pycache__ is included.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
