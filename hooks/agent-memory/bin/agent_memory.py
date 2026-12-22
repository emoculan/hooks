#!/usr/bin/env python3
"""Codex Agent Memory yönetim CLI başlatıcısı."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_memory.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
