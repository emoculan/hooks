#!/usr/bin/env python3
"""Prepare and explicitly deploy CBM context deduplication in the owned model-context reader.

This adapter-reader migration does not edit the Codebase Memory package-generated
plugin, execute hooks, access memory contents or contact an external service.

Run without arguments for a dry run. Check the staged output using
``node tests/model-context-acceptance.mjs <prepared-reader> <vendor-cbm-plugin>``.
Apply with ``--apply --expected-sha256 <original-hash> --expected-prepared-sha256 <prepared-hash>`` after review.
The reader removes an exact old lifecycle appendix only from historical
same-session tool drafts with proven older-directory provenance. Current or
unproven results and nonmatching content stay intact. The migration is
compatible with old records lacking ``graphContexts``. The
reader can be installed before the adapter migration that writes that exact
subset of ``contexts``. To roll back, stop producing the new records first;
restore the private hidden backup to the same reader path, preserving its
original mode and verifying the recorded original hash. Do not regenerate or
replace the vendor's CBM plugin. Its first-after-tool retry, directory cache,
and compaction behavior remain the vendor's responsibility.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# The generic reader alongside this installer is the maintained source. Exact
# reviewed previous versions are accepted; local changes must be merged and
# reviewed explicitly rather than silently overwritten.
TEMPLATE = Path(__file__).with_name("model-context.mjs")
REVIEWED_PRIOR_HASHES = frozenset({
    "1b87233cfe6d62beefde55cf5a314cb45dab0152843a21f3768a789d4f31b467",
    "4a503574a25732cd51bd46a689d62b67d9ea7c55a6423cd1753d3feda54bebd8",
    "3cfbf34d9715a524809b64bd950028b84ded9b807ee9ef1e580984077b851682",
})


def prepare(source: str, template: str | None = None,
            reviewed_prior_hashes: frozenset[str] = REVIEWED_PRIOR_HASHES) -> str:
    if template is None:
        template = TEMPLATE.read_text(encoding="utf-8")
    if source == template or digest(source.encode("utf-8")) in reviewed_prior_hashes:
        return template
    raise ValueError("Reader source differs from the reviewed versions; inspect before updating.")


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def atomic_write(target: Path, payload: bytes, mode: int) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".cbm-context-", dir=target.parent)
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


def deploy(target: Path, original: bytes, updated: bytes, expected_hash: str) -> Path | None:
    if digest(original) != expected_hash or target.is_symlink() or not target.is_file():
        raise ValueError("The original reader hash and regular-file identity must match the dry run.")
    if target.read_bytes() != original:
        raise ValueError("Reader changed concurrently; original was left untouched.")
    if updated == original:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = target.with_name(f".{target.name}.cbm-context-backup-{stamp}")
    mode = stat.S_IMODE(target.stat().st_mode)
    with backup.open("xb") as output:
        os.fchmod(output.fileno(), 0o600)
        output.write(original)
        output.flush()
        os.fsync(output.fileno())
    if target.is_symlink() or target.read_bytes() != original:
        raise ValueError("Reader changed concurrently; private backup retained and original untouched.")
    atomic_write(target, updated, mode)
    if target.read_bytes() != updated:
        raise RuntimeError("Reader verification failed; inspect the private backup before restoration.")
    return backup


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", type=Path, default=Path.home() / ".config/opencode/plugins/model-context.js")
    parser.add_argument("--output", type=Path, help="Create a staged private copy without modifying the reader")
    parser.add_argument("--apply", action="store_true", help="Explicitly install the reviewed source")
    parser.add_argument("--expected-sha256", help="Original reader hash from the dry run")
    parser.add_argument("--expected-prepared-sha256", help="Prepared reader hash from the dry run")
    args = parser.parse_args()
    reader = args.reader.expanduser()
    if reader.is_symlink() or not reader.is_file():
        parser.error("reader must be an existing regular file")
    if args.output and args.apply:
        parser.error("--output and --apply are mutually exclusive")
    original = reader.read_bytes()
    updated = prepare(original.decode("utf-8")).encode("utf-8")
    print("Original SHA256:", digest(original))
    print("Prepared SHA256:", digest(updated))
    if args.output:
        with args.output.expanduser().open("xb") as output:
            os.fchmod(output.fileno(), 0o600)
            output.write(updated)
        print("Staged copy written.")
    elif args.apply:
        if not args.expected_sha256 or args.expected_prepared_sha256 != digest(updated):
            parser.error("--apply requires the reviewed original and prepared SHA256 values")
        backup = deploy(reader, original, updated, args.expected_sha256)
        if backup:
            print("Private backup:", backup)
            print("Prepared reader installed.")
        else:
            print("Reader already prepared.")
    else:
        print("Dry run; reader unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
