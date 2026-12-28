#!/usr/bin/env python3
"""Prepare or explicitly install the reviewed OpenCode 2 CBM callback repair.

The Codebase Memory package owns and may regenerate the installed plugin. This
local repair accepts only the exact reviewed generator output or its repaired
version. A generator update must be reviewed before reapplying; this utility
never installs at startup, changes the vendor binary, or touches OpenCode 1.x.

Dry run: ``python3 -I -S prepare-opencode-cbm-v2.py``.
Stage: add ``--output <private-path>`` and test the staged plugin with
``node ../tests/cbm-v2-acceptance.mjs <candidate> <original>``.
Apply with ``--apply --expected-sha256 <original> --expected-prepared-sha256
<prepared>`` after review. A private hidden backup of the original is retained
for an explicit rollback, preserving its SHA256. If the generator changed the
original, inspect the new V2 contract; do not bypass the hash guard.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ORIGINAL_SHA256 = "b8fbc35a4eb8df10011a886dbb5618b20b33d0ee21ffa88fdf273ce928924437"
PREPARED_SHA256 = "9683708eb13e473bffcc20eed48bc8bbe69233c6d0668cb99276119b739afea5"
START = b"  // OpenCode 2 runtime: default.server is ignored and setup(ctx) registers"
END = b"\n};\n// codebase-memory-mcp:end"
FRAGMENT = Path(__file__).with_name("cbm-v2-setup.txt")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def prepare(source: bytes, fragment: bytes | None = None, *,
            original_hash: str = ORIGINAL_SHA256, prepared_hash: str = PREPARED_SHA256) -> bytes:
    source_hash = digest(source)
    if source_hash == prepared_hash:
        return source
    if source_hash != original_hash:
        raise ValueError("Generated plugin changed; review the new Codebase Memory V2 source before reapplying.")
    if fragment is None:
        fragment = FRAGMENT.read_bytes()
    if source.count(START) != 1 or source.count(END) != 1:
        raise ValueError("The reviewed V2 setup boundary is missing or ambiguous.")
    start = source.index(START)
    end = source.index(END, start)
    prepared = source[:start] + fragment.rstrip(b"\n") + source[end:]
    if digest(prepared) != prepared_hash:
        raise ValueError("Prepared source does not match the reviewed V2 repair hash.")
    return prepared


def atomic_write(target: Path, payload: bytes, mode: int) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".cbm-v2-repair-", dir=target.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def install(target: Path, original: bytes, prepared: bytes, expected_hash: str) -> Path | None:
    if target.is_symlink() or not target.is_file() or digest(original) != expected_hash:
        raise ValueError("Original plugin must be a regular file matching the reviewed hash.")
    if target.read_bytes() != original:
        raise ValueError("Plugin changed concurrently; no update was made.")
    if prepared == original:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = target.with_name(f".{target.name}.cbm-v2-backup-{stamp}")
    mode = stat.S_IMODE(target.stat().st_mode)
    with backup.open("xb") as output:
        os.fchmod(output.fileno(), 0o600)
        output.write(original)
        output.flush()
        os.fsync(output.fileno())
    if target.is_symlink() or target.read_bytes() != original:
        raise ValueError("Plugin changed concurrently; private backup retained, original was left untouched.")
    atomic_write(target, prepared, mode)
    if target.read_bytes() != prepared:
        raise RuntimeError("Plugin verification failed; inspect its private backup before restoration.")
    return backup


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin", type=Path, default=Path.home() / ".config/opencode/plugins/cbm-augment.ts")
    parser.add_argument("--output", type=Path, help="Write a private staged copy only")
    parser.add_argument("--apply", action="store_true", help="Explicitly install the reviewed repair")
    parser.add_argument("--expected-sha256", help="Original plugin hash from the reviewed dry run")
    parser.add_argument("--expected-prepared-sha256", help="Prepared plugin hash from the reviewed dry run")
    args = parser.parse_args()
    target = args.plugin.expanduser()
    if target.is_symlink() or not target.is_file():
        parser.error("plugin must be an existing regular file")
    if args.output and args.apply:
        parser.error("--output and --apply are mutually exclusive")
    original = target.read_bytes()
    print("Original SHA256:", digest(original))
    try:
        prepared = prepare(original)
    except ValueError as error:
        parser.error(str(error))
    print("Prepared SHA256:", digest(prepared))
    if args.output:
        with args.output.expanduser().open("xb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(prepared)
        print("Staged copy written.")
    elif args.apply:
        if not args.expected_sha256 or args.expected_prepared_sha256 != digest(prepared):
            parser.error("--apply requires the reviewed original and prepared SHA256 values")
        backup = install(target, original, prepared, args.expected_sha256)
        if backup:
            print("Private backup:", backup)
            print("Prepared V2 repair installed.")
        else:
            print("V2 repair already installed.")
    else:
        print("V2 repair already installed." if prepared == original else "Dry run; vendor plugin unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
