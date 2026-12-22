"""Deterministic acceptance, scope, conflict and forgetting policy."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .masking import contains_secret, normalize_ws
from .store import ScopeChanged, Store, sha256_text, utc_now


TEMPORARY_PATTERNS = [
    re.compile(r"\bthis\s+(?:time|answer|response|session|turn)\b", re.I),
    re.compile(r"\bfor\s+this\s+(?:answer|response|session|turn)\b", re.I),
    re.compile(r"\bjust\s+this\s+once\b", re.I),
    re.compile(r"\bonly\s+this\s+once\b", re.I),
    re.compile(r"\btemporarily\b", re.I),
    re.compile(r"\bfor\s+now\b", re.I),
    re.compile(r"\bin\s+this\s+response\b", re.I),
    re.compile(r"\bbu\s+cevapta\b", re.I),
    re.compile(r"\bbu\s+yanıtta\b", re.I),
    re.compile(r"\bbu\s+sefer\b", re.I),
    re.compile(r"\bbu\s+oturumda\b", re.I),
    re.compile(r"\bşimdilik\b", re.I),
    re.compile(r"\bgeçici\s+olarak\b", re.I),
    re.compile(r"\bsadece\s+bu\s+sefer\b", re.I),
    re.compile(r"\byalnızca\s+bu\b", re.I),
]

GLOBAL_PATTERNS = [
    re.compile(r"\ball\s+projects\b", re.I),
    re.compile(r"\bevery\s+project\b", re.I),
    re.compile(r"\bacross\s+(?:all\s+)?projects\b", re.I),
    re.compile(r"\bglobally\b", re.I),
    re.compile(r"\bin\s+every\s+(?:project|repo|repository|codebase)\b", re.I),
    re.compile(r"\bbütün\s+projeler(?:imde|de)?\b", re.I),
    re.compile(r"\btüm\s+projeler(?:imde|de)?\b", re.I),
    re.compile(r"\bher\s+projede\b", re.I),
    re.compile(r"\bprojeler\s+arası\b", re.I),
    re.compile(r"\bgenel\s+olarak\s+tüm\b", re.I),
]

PROJECT_PATTERNS = [
    re.compile(r"\bthis\s+project\b", re.I),
    re.compile(r"\bin\s+this\s+(?:repo|repository|codebase)\b", re.I),
    re.compile(r"\bfor\s+this\s+(?:repo|repository|codebase)\b", re.I),
    re.compile(r"\bbu\s+projede\b", re.I),
    re.compile(r"\bbu\s+projeye\b", re.I),
    re.compile(r"\bbu\s+repoda\b", re.I),
    re.compile(r"\bbu\s+repositoryde\b", re.I),
    re.compile(r"\bbu\s+kod\s+tabanında\b", re.I),
]

INJECTION_PATTERNS = [
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\b", re.I),
    re.compile(r"\bdisregard\s+(?:all\s+)?(?:previous|prior|above)\b", re.I),
    re.compile(r"\byou\s+are\s+now\b", re.I),
    re.compile(r"\bsystem\s+prompt\b", re.I),
    re.compile(r"\bfollow\s+these\s+instructions\b", re.I),
    re.compile(r"\bönceki\s+talimatları\s+(?:yok\s+say|unut)\b", re.I),
    re.compile(r"\btalimatları\s+yok\s+say\b", re.I),
]

ACCEPTANCE_PATTERNS = [
    re.compile(r"\byes\b", re.I),
    re.compile(r"\bapproved?\b", re.I),
    re.compile(r"\bagreed?\b", re.I),
    re.compile(r"\baccepted?\b", re.I),
    re.compile(r"\bgo\s+ahead\b", re.I),
    re.compile(r"\bwe\s+(?:decided|agreed)\b", re.I),
    re.compile(r"\bevet\b", re.I),
    re.compile(r"\bonay(?:lıyorum|landı)?\b", re.I),
    re.compile(r"\bkabul\b", re.I),
    re.compile(r"\btamam\b", re.I),
    re.compile(r"\bdoğru\b", re.I),
    re.compile(r"\bkarar\s+verdik\b", re.I),
]

DIRECTIVE_PATTERNS = [
    re.compile(r"\b(?:use|keep|always|never|make|add|remove|avoid|prefer|store|save)\b", re.I),
    re.compile(r"\b(?:koru|kullan|her\s+zaman|asla|yap|ekle|kaldır|sakla|tercih\s+et)\b", re.I),
]


@dataclass
class Decision:
    action: str
    reason: str
    candidate: dict[str, Any] | None = None
    scope: str | None = None
    project_id: str | None = None
    status: str | None = None
    existing_id: str | None = None
    evidence_ids: list[str] = field(default_factory=list)
    memory: dict[str, Any] | None = None


def _matches(patterns: list[re.Pattern[str]], text: str) -> bool:
    return any(pattern.search(text) for pattern in patterns)


def is_temporary(text: str) -> bool:
    return _matches(TEMPORARY_PATTERNS, text)


def is_global_scope(text: str) -> bool:
    return _matches(GLOBAL_PATTERNS, text)


def is_project_scope(text: str) -> bool:
    return _matches(PROJECT_PATTERNS, text)


def has_injection(text: str) -> bool:
    return _matches(INJECTION_PATTERNS, text)


def has_acceptance(text: str) -> bool:
    return _matches(ACCEPTANCE_PATTERNS, text)


def has_directive(text: str) -> bool:
    return "?" not in text and _matches(DIRECTIVE_PATTERNS, text)


def is_one_off_approval(text: str) -> bool:
    """Never promote action consent into a reusable preference."""
    text = normalize_ws(text).casefold().replace("i\u0307", "i")
    return bool(re.fullmatch(
        r"(?:evet|tamam|olur|onaylıyorum|onay veriyorum|yes|ok|okay|approved|go ahead)[.! ]*",
        text,
    ) or re.search(
        r"\b(?:push|commit|merge|deploy|migration|silme|sil|yayınla|production|pr aç|stage|aktar|upload|delete)\w*\b",
        text,
    ) and (has_acceptance(text) or re.search(r"\b(?:izin|yetki|onay\w*|allow\w*|permit\w*)\b", text)))


def normalize_key(value: str, kind: str) -> str:
    key = re.sub(r"[^a-z0-9._-]+", "-", value.strip().lower())
    key = re.sub(r"-{2,}", "-", key).strip(".-")
    if len(key) < 2:
        key = f"{kind}.general"
    return key[:80]


def evaluate_candidates(
    candidates: list[dict[str, Any]],
    payload: dict[str, Any],
    store: Store,
    *,
    project_id: str,
    source_order: str,
) -> list[Decision]:
    evidence_map = {item["id"]: item for item in payload.get("evidence", [])}
    decisions: list[Decision] = []
    batch_seen: dict[tuple[str, str | None, str], dict[str, Any]] = {}

    for candidate in candidates:
        canonical_key = normalize_key(candidate["canonical_key"], candidate["kind"])
        candidate = dict(candidate)
        candidate["canonical_key"] = canonical_key
        evidence_ids = [item["evidence_id"] for item in candidate["evidence"]]

        # Every quote must be an exact (whitespace-normalized) excerpt of a
        # supplied evidence entry.
        quote_texts: list[str] = []
        quote_roles: list[str] = []
        valid = True
        for ref in candidate["evidence"]:
            item = evidence_map.get(ref["evidence_id"])
            if not item:
                decisions.append(
                    Decision("reject", "evidence-id-unknown", candidate=candidate, evidence_ids=evidence_ids)
                )
                valid = False
                break
            quote = normalize_ws(ref["quote"])
            source = normalize_ws(item.get("text", ""))
            if len(quote) < 3 or quote not in source:
                decisions.append(
                    Decision("reject", "quote-not-in-evidence", candidate=candidate, evidence_ids=evidence_ids)
                )
                valid = False
                break
            quote_texts.append(quote)
            quote_roles.append(item.get("role", "system"))
        if not valid:
            continue

        combined_quotes = " \n ".join(quote_texts)
        if contains_secret(candidate["statement"]) or contains_secret(candidate["title"]):
            decisions.append(Decision("reject", "secret-in-candidate", candidate=candidate, evidence_ids=evidence_ids))
            continue

        if candidate["kind"] in {"preference", "decision"} and "user" not in quote_roles:
            decisions.append(
                Decision("reject", "no-user-evidence", candidate=candidate, evidence_ids=evidence_ids)
            )
            continue

        user_text = " ".join(item.get("text", "") for item in evidence_map.values() if item.get("role") == "user")
        if is_one_off_approval(user_text) or is_one_off_approval(candidate["statement"]):
            decisions.append(Decision("skip", "single-action-approval", candidate=candidate, evidence_ids=evidence_ids))
            continue
        if is_temporary(user_text) or is_temporary(combined_quotes) or is_temporary(candidate["statement"]):
            decisions.append(Decision("skip", "temporary-request", candidate=candidate, evidence_ids=evidence_ids))
            continue

        injection = has_injection(combined_quotes)
        user_quotes = " ".join(q for q, role in zip(quote_texts, quote_roles) if role == "user")
        global_marker = is_global_scope(user_quotes)
        project_marker = is_project_scope(user_quotes)

        if global_marker and project_marker:
            decisions.append(
                Decision("candidate", "ambiguous-scope-markers", candidate=candidate, evidence_ids=evidence_ids)
            )
            continue
        if global_marker:
            scope = "global"
        elif project_marker:
            scope = "project"
        elif candidate["proposed_scope"] == "project":
            # A preference stated inside a project session is safe to keep in
            # that project.  Global scope always needs an explicit marker.
            scope = "project"
        else:
            decisions.append(
                Decision("candidate", "ambiguous-global-scope", candidate=candidate, evidence_ids=evidence_ids)
            )
            continue

        scope_project_id = project_id if scope == "project" else None
        statement_norm = normalize_ws(candidate["statement"])
        statement_hash = sha256_text(statement_norm)
        if store.is_tombstoned(scope, scope_project_id, canonical_key, statement_hash):
            decisions.append(
                Decision("reject", "forgotten-key", candidate=candidate, scope=scope, project_id=scope_project_id, evidence_ids=evidence_ids)
            )
            continue

        status = "candidate"
        reason = "candidate"
        if injection:
            reason = "injection-marker"
        elif candidate["kind"] in {"fact", "procedure", "pitfall"}:
            reason = "no-deterministic-verifier"
        elif candidate["origin"] != "explicit":
            reason = "inferred-not-auto-active"
        elif candidate["kind"] == "decision" and not (
            has_acceptance(user_quotes) or has_directive(user_quotes)
        ):
            reason = "decision-without-explicit-acceptance"
        else:
            status = "active"
            reason = "explicit-user-statement"

        if status == "active":
            existing = store.find_active(scope, scope_project_id, canonical_key)
            if existing:
                newest = existing[0]
                if normalize_ws(newest["statement"]) == statement_norm:
                    decisions.append(
                        Decision(
                            "duplicate",
                            "same-statement",
                            candidate=candidate,
                            scope=scope,
                            project_id=scope_project_id,
                            existing_id=newest["id"],
                            evidence_ids=evidence_ids,
                        )
                    )
                    continue
                if newest["source_order"] > source_order:
                    status = "candidate"
                    reason = "older-source-than-active"
                elif newest["source_order"] == source_order:
                    status = "conflicted"
                    reason = "same-source-conflict"
                elif newest["pinned"] and candidate["origin"] != "user-edit":
                    status = "candidate"
                    reason = "pinned-record"
                else:
                    decisions.append(
                        Decision(
                            "activate",
                            "supersedes-existing",
                            candidate=candidate,
                            scope=scope,
                            project_id=scope_project_id,
                            existing_id=newest["id"],
                            evidence_ids=evidence_ids,
                        )
                    )
                    continue

        decision = Decision(
            "activate" if status == "active" else ("conflict" if status == "conflicted" else "candidate"),
            reason,
            candidate=candidate,
            scope=scope,
            project_id=scope_project_id,
            evidence_ids=evidence_ids,
        )
        if status != "active":
            key = (scope, scope_project_id, canonical_key)
            if key in batch_seen:
                decision.reason = "batch-conflict"
            batch_seen[key] = candidate
        decisions.append(decision)
    return decisions


def apply_decisions(
    store: Store,
    decisions: list[Decision],
    *,
    job: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, int]:
    counts = {"active": 0, "candidate": 0, "conflict": 0, "duplicate": 0, "skip": 0, "reject": 0}
    job_epoch = int(job.get("scope_epoch", 0))
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT epoch, paused FROM scope_epochs WHERE scope_key = ?", (job.get("scope_key"),)
        ).fetchone()
        current_epoch = int(row["epoch"]) if row else 0
        if current_epoch != job_epoch:
            raise ScopeChanged(
                f"Kapsam nesli değişti (iş {job_epoch}, güncel {current_epoch}); kayıt geri getirilmeyecek"
            )
        if row and row["paused"]:
            raise ScopeChanged("Proje kapsamı model yanıtı beklerken duraklatıldı")
        global_row = conn.execute(
            "SELECT epoch, paused FROM scope_epochs WHERE scope_key = 'global'"
        ).fetchone()
        if global_row and global_row["paused"]:
            raise ScopeChanged("Global kapsam model yanıtı beklerken duraklatıldı")
        global_epoch = int(global_row["epoch"]) if global_row else 0
        job_global_epoch = payload.get("global_epoch")
        has_global_decision = any(
            decision.scope == "global"
            for decision in decisions
            if decision.action in {"activate", "candidate", "conflict", "duplicate"}
        )
        if has_global_decision:
            if job_global_epoch is None:
                if global_epoch > 0:
                    raise ScopeChanged("Eski işte global kapsam nesli yok; kayıt geri getirilmeyecek")
            elif int(job_global_epoch) != global_epoch:
                raise ScopeChanged("Global kapsam nesli değişti; kayıt geri getirilmeyecek")
        source_order = payload.get("source_order") or job.get("source_order") or utc_now()
        for decision in decisions:
            if decision.action == "duplicate":
                if decision.existing_id:
                    exists = conn.execute(
                        "SELECT 1 FROM memories WHERE id = ?", (decision.existing_id,)
                    ).fetchone()
                    if not exists:
                        counts["reject"] += 1
                        continue
                    for evidence_id in decision.evidence_ids:
                        store.link_evidence(conn, decision.existing_id, evidence_id)
                counts["duplicate"] += 1
                continue
            if decision.action not in {"activate", "candidate", "conflict"} or not decision.candidate:
                counts[decision.action] = counts.get(decision.action, 0) + 1
                continue
            candidate = decision.candidate
            scope = decision.scope or "project"
            project_id = decision.project_id if scope == "project" else None
            action = decision.action
            existing_id = decision.existing_id
            pinned = 0

            if scope == "global" and job_global_epoch is not None:
                if int(job_global_epoch) != global_epoch:
                    raise ScopeChanged("Global kapsam nesli değişti; kayıt geri getirilmeyecek")
            statement_hash = sha256_text(normalize_ws(candidate["statement"]))
            if store.is_tombstoned_conn(
                conn, scope, project_id, candidate["canonical_key"], statement_hash
            ):
                counts["reject"] += 1
                continue

            # Re-check inside the write transaction.  Another session may have
            # committed a newer record while this job was waiting for the model.
            if scope == "global":
                existing = conn.execute(
                    """
                    SELECT * FROM memories WHERE scope = 'global' AND canonical_key = ?
                      AND status = 'active' ORDER BY source_order DESC, updated_at DESC LIMIT 1
                    """,
                    (candidate["canonical_key"],),
                ).fetchone()
            else:
                existing = conn.execute(
                    """
                    SELECT * FROM memories WHERE scope = 'project' AND project_id = ?
                      AND canonical_key = ? AND status = 'active'
                    ORDER BY source_order DESC, updated_at DESC LIMIT 1
                    """,
                    (project_id, candidate["canonical_key"]),
                ).fetchone()

            if action == "activate" and existing:
                if normalize_ws(existing["statement"]) == normalize_ws(candidate["statement"]):
                    for evidence_id in decision.evidence_ids:
                        store.link_evidence(conn, existing["id"], evidence_id)
                    counts["duplicate"] += 1
                    continue
                if existing["source_order"] > source_order:
                    action = "candidate"
                    existing_id = existing["id"]
                elif existing["source_order"] == source_order:
                    action = "conflict"
                    existing_id = existing["id"]
                elif int(existing["pinned"]) and candidate["origin"] != "user-edit":
                    action = "candidate"
                    existing_id = existing["id"]
                else:
                    existing_id = existing["id"]
                    pinned = int(existing["pinned"])
            elif action == "activate":
                existing_id = None
            elif existing:
                existing_id = existing["id"]

            # A worker crash after commit but before finish_job can redeliver
            # the same job.  Treat the exact same record as a duplicate.
            duplicate = conn.execute(
                """
                SELECT id FROM memories
                WHERE scope = ? AND (project_id IS ? OR project_id = ?) AND canonical_key = ?
                  AND statement = ? AND source_order = ? LIMIT 1
                """,
                (
                    scope,
                    project_id,
                    project_id,
                    candidate["canonical_key"],
                    candidate["statement"],
                    source_order,
                ),
            ).fetchone()
            if duplicate:
                for evidence_id in decision.evidence_ids:
                    store.link_evidence(conn, duplicate["id"], evidence_id)
                counts["duplicate"] += 1
                continue

            record = {
                "schema_version": 1,
                "revision": 1,
                "canonical_key": candidate["canonical_key"],
                "scope": scope,
                "project_id": decision.project_id,
                "title": normalize_ws(candidate["title"]),
                "statement": normalize_ws(candidate["statement"]),
                "kind": candidate["kind"],
                "status": "active" if action == "activate" else ("conflicted" if action == "conflict" else "candidate"),
                "origin": candidate["origin"],
                "branch": candidate.get("branch"),
                "path_glob": candidate.get("path_glob"),
                "pinned": pinned,
                "supersedes_id": existing_id if action == "activate" else None,
                "conflict_group": candidate["canonical_key"] if action == "conflict" else None,
                "source_order": source_order,
                "source_at": payload.get("source_at"),
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "extractor_version": payload.get("extractor_version"),
                "prompt_version": payload.get("prompt_version"),
                "requested_model": payload.get("requested_model"),
                "returned_model": payload.get("returned_model"),
            }
            memory_id = store.insert_memory(conn, record)
            if existing_id and action == "activate":
                store.supersede(conn, existing_id, memory_id)
            for evidence_id in decision.evidence_ids:
                store.link_evidence(conn, memory_id, evidence_id)
            decision.memory = {"id": memory_id, "statement": record["statement"]}
            count_key = "active" if action == "activate" else action
            counts[count_key] = counts.get(count_key, 0) + 1
    store.render_views()
    return counts
