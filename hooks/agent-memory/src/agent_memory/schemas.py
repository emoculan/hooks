"""Schema loading and local validation for model output."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = PROJECT_ROOT / "schemas" / "learn_candidates.json"


def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def schema_for_request() -> dict[str, Any]:
    value = load_schema()
    return {
        "name": value["name"],
        "strict": value["strict"],
        "schema": value["schema"],
    }


class SchemaError(Exception):
    """Raised when model output does not match the local contract."""


def validate_output(value: Any, max_candidates: int = 12) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SchemaError("Üst düzey JSON bir nesne olmalı")
    if set(value) != {"candidates"}:
        raise SchemaError("Yalnız `candidates` alanı bekleniyor")
    candidates = value["candidates"]
    if not isinstance(candidates, list):
        raise SchemaError("`candidates` bir liste olmalı")
    if len(candidates) > max_candidates:
        raise SchemaError(f"Aday sayısı {max_candidates} sınırını aşıyor")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(candidates):
        result.append(_validate_candidate(item, index))
    return {"candidates": result}


def _validate_candidate(item: Any, index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise SchemaError(f"Aday {index} bir nesne olmalı")
    required = {"canonical_key", "title", "statement", "kind", "proposed_scope", "origin", "evidence"}
    optional = {"branch", "path_glob"}
    if set(item) - required - optional:
        raise SchemaError(f"Aday {index} bilinmeyen alan içeriyor")
    if not required.issubset(item):
        raise SchemaError(f"Aday {index} zorunlu alanları eksik")
    canonical_key = _string(item["canonical_key"], f"Aday {index} canonical_key", 2, 80)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,79}", canonical_key):
        raise SchemaError(f"Aday {index} canonical_key biçimi geçersiz")
    title = _string(item["title"], f"Aday {index} title", 1, 120)
    statement = _string(item["statement"], f"Aday {index} statement", 1, 400)
    kind = item["kind"]
    if kind not in {"preference", "decision", "fact", "procedure", "pitfall"}:
        raise SchemaError(f"Aday {index} kind geçersiz")
    scope = item["proposed_scope"]
    if scope not in {"global", "project"}:
        raise SchemaError(f"Aday {index} proposed_scope geçersiz")
    origin = item["origin"]
    if origin not in {"explicit", "inferred", "verified"}:
        raise SchemaError(f"Aday {index} origin geçersiz")
    evidence = item["evidence"]
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 5:
        raise SchemaError(f"Aday {index} evidence listesi 1-5 öğe olmalı")
    evidence_out = []
    for ev_index, ev in enumerate(evidence):
        if not isinstance(ev, dict) or set(ev) != {"evidence_id", "quote"}:
            raise SchemaError(f"Aday {index} evidence {ev_index} biçimi geçersiz")
        evidence_out.append(
            {
                "evidence_id": _string(ev["evidence_id"], f"Aday {index} evidence_id", 1, 100),
                "quote": _string(ev["quote"], f"Aday {index} quote", 1, 300),
            }
        )
    branch = item.get("branch")
    if branch is not None:
        branch = _string(branch, f"Aday {index} branch", 1, 200)
    path_glob = item.get("path_glob")
    if path_glob is not None:
        path_glob = _string(path_glob, f"Aday {index} path_glob", 1, 200)
    return {
        "canonical_key": canonical_key,
        "title": title,
        "statement": statement,
        "kind": kind,
        "proposed_scope": scope,
        "origin": origin,
        "branch": branch,
        "path_glob": path_glob,
        "evidence": evidence_out,
    }


def _string(value: Any, name: str, minimum: int, maximum: int) -> str:
    if not isinstance(value, str):
        raise SchemaError(f"{name} metin olmalı")
    value = value.strip()
    if not minimum <= len(value) <= maximum:
        raise SchemaError(f"{name} uzunluğu {minimum}-{maximum} olmalı")
    return value

