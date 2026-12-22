"""Codex Agent Memory yönetim CLI arayüzü."""

from __future__ import annotations

import argparse
import dataclasses
import difflib
import json
import os
import platform
import sys
import tomllib
from pathlib import Path
from typing import Any

from .config import (
    MODES,
    Config,
    ConfigError,
    TOOL_VERSION,
    codex_home,
    load_config,
    mask_key_for_display,
    write_config,
)
from .identity import IdentityError, resolve_project
from .install import (
    hooks_installed,
    install as install_tool,
    service_status,
    uninstall as uninstall_tool,
)
from .masking import contains_secret, mask_text
from .provider import Provider, ProviderError
from .retrieval import build_context
from .store import Store, StoreError, new_id, sha256_text, utc_now
from .vault import vault_status, vault_target
from .worker import Worker, WorkerError, worker_status


def _out(value: Any, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    else:
        print(value)


def _config(path: str | None = None) -> Config:
    config = load_config(path)
    if not config.exists:
        raise ConfigError(
            f"Ayar dosyası bulunamadı: {config.path}. Önce `agent-memory install --mode observe` çalıştırın."
        )
    return config


def _store(config: Config) -> Store:
    store = Store(config.db_path, vault=vault_target(config))
    store.init()
    return store


def _current_project(config: Config, path: str | None = None) -> dict[str, Any] | None:
    try:
        identity = resolve_project(path or os.getcwd())
    except (IdentityError, OSError):
        return None
    store = Store(config.db_path)
    project = store.find_project_by_key(identity.canonical_key)
    if project:
        return project
    return store.project_for_path_alias(identity.canonical_key)


def _require_project(config: Config, path: str | None = None) -> dict[str, Any]:
    project = _current_project(config, path)
    if not project:
        identity = resolve_project(path or os.getcwd())
        raise ConfigError(
            f"Proje kayıtlı değil: {identity.root}. `agent-memory projects add <path>` ile ekleyin."
        )
    return project


def _replace_config(config: Config, **changes: Any) -> Config:
    return dataclasses.replace(config, **changes)


def _add_allow(config: Config, project_id: str) -> Config:
    allow = list(config.allow_projects)
    if project_id.lower() not in {item.lower() for item in allow}:
        allow.append(project_id.lower())
    return _replace_config(config, allow_projects=tuple(allow))


def _remove_allow(config: Config, project_id: str) -> Config:
    allow = [item for item in config.allow_projects if item.lower() != project_id.lower()]
    return _replace_config(config, allow_projects=tuple(allow))


def _short(memory_id: str) -> str:
    return memory_id.split("-")[0]


def _memory_line(row: dict[str, Any]) -> str:
    pin = "📌" if row.get("pinned") else " "
    scope = "global" if row["scope"] == "global" else "project"
    return f"{pin} {_short(row['id']):8}  {scope:7}  {row['kind']:10}  {row['status']:10}  {row['title']}"


def _print_memories(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("Kayıt yok.")
        return
    print(f"{'':1} {'ID':8}  {'Kapsam':7}  {'Tür':10}  {'Durum':10}  Başlık")
    for row in rows:
        print(_memory_line(row))


def _codex_config() -> dict[str, Any]:
    path = codex_home() / "config.toml"
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _builtin_memories_state() -> dict[str, Any]:
    data = _codex_config()
    features = data.get("features", {}) if isinstance(data.get("features"), dict) else {}
    memories = data.get("memories", {}) if isinstance(data.get("memories"), dict) else {}
    return {
        "feature_memories": features.get("memories"),
        "generate_memories": memories.get("generate_memories"),
        "use_memories": memories.get("use_memories"),
    }


def _hook_trust_state() -> dict[str, Any]:
    data = _codex_config()
    hooks = data.get("hooks", {}) if isinstance(data.get("hooks"), dict) else {}
    state = hooks.get("state", {}) if isinstance(hooks.get("state"), dict) else {}
    keys = list(state)
    events = {
        "session_start": any("session_start" in key.lower() for key in keys),
        "user_prompt_submit": any("user_prompt_submit" in key.lower() for key in keys),
        "stop": any("stop" in key.lower() for key in keys),
        "session_end": any("session_end" in key.lower() for key in keys),
        "pre_compact": any("pre_compact" in key.lower() for key in keys),
        "interrupt": any("interrupt" in key.lower() for key in keys),
    }
    return {"events": events, "state_key_count": len(keys), "likely_trusted": bool(events["user_prompt_submit"])}


def _build_provider(config: Config, key: str | None) -> Provider:
    return Provider(
        key,
        base_url=config.model_base_url,
        model=config.model_name,
        api_key_env=config.api_key_env,
        timeout=config.limits.request_timeout_seconds,
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    warnings: list[str] = []
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"HATA: {exc}")
        return 2
    info: dict[str, Any] = {
        "tool": "codex-agent-memory",
        "version": TOOL_VERSION,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "codex_home": str(codex_home()),
        "model": config.model_name,
        "fallback_models": list(config.fallback_models),
        "base_url": config.model_base_url,
        "api_key_env": config.api_key_env,
    }
    info["config_path"] = str(config.path)
    info["config_exists"] = config.exists
    info["data_dir"] = str(config.data_dir)
    info["mode"] = config.mode
    info["learn"] = config.learn
    info["use"] = config.use
    info["allow_projects"] = len(config.allow_projects)
    info["vault"] = vault_status(config)
    info["hooks_installed"] = hooks_installed(codex_home() / "config.toml")
    info["hook_trust"] = _hook_trust_state()
    info["builtin_memories"] = _builtin_memories_state()
    if not config.exists:
        warnings.append("Ayar dosyası yok; araç etkin değil.")
    else:
        try:
            store = _store(config)
            info["database"] = str(config.db_path)
            info["database_exists"] = config.db_path.exists()
            info["integrity"] = store.integrity()
            info["stats"] = store.stats()
            info["worker"] = worker_status(config)
            info["service"] = service_status()
            info["last_audit"] = store.last_audit(5)
        except Exception as exc:
            warnings.append(f"Depo kontrolü başarısız: {type(exc).__name__}: {exc}")
    key = config.api_key() if config.exists else None
    info["api_key"] = {
        "present": bool(key),
        "masked": mask_key_for_display(key),
        "source": config.api_key_source(),
    }
    if not key:
        warnings.append(f"{config.api_key_env} yok; worker canlı model çağrısı yapamaz.")
    if not info["hooks_installed"]:
        warnings.append("Yönetilen hook bloğu yok; `agent-memory install` çalıştırın.")
    elif not info["hook_trust"].get("likely_trusted"):
        warnings.append("Hook bloğu kurulu fakat güven incelemesi görünmüyor; Settings > Hooks veya /hooks ile onaylayın.")
    if info["builtin_memories"].get("use_memories") or info["builtin_memories"].get("generate_memories"):
        warnings.append("Yerleşik Codex Memories açık; bu araç ona yazmaz, çift bağlam görebilirsiniz.")
    if args.online:
        try:
            provider = _build_provider(config, key)
            info["model_check"] = provider.check_model()
        except ProviderError as exc:
            info["model_check"] = {"ok": False, "kind": exc.kind, "status": exc.status, "message": exc.message}
            warnings.append(f"Model erişim kontrolü başarısız: {exc.kind} ({exc.status})")
        except Exception as exc:
            info["model_check"] = {"ok": False, "message": str(exc)}
            warnings.append(f"Model erişim kontrolü başarısız: {type(exc).__name__}")
    if args.probe and key:
        try:
            info["probe"] = _run_probe(config, key)
        except ProviderError as exc:
            info["probe"] = {"ok": False, "kind": exc.kind, "status": exc.status, "message": exc.message}
            warnings.append(f"Canlı probe başarısız: {exc.kind}")
    if args.json:
        _out({"info": info, "warnings": warnings}, True)
    else:
        print(f"Codex Agent Memory {TOOL_VERSION}")
        print(f"Python {info['python']} | {info['platform']}")
        print(f"CODEX_HOME: {info['codex_home']}")
        print(f"Ayar: {info['config_path']} ({'var' if config.exists else 'yok'})")
        print(f"Veri: {info['data_dir']}")
        print(f"Kip: {config.mode} | öğrenme: {str(config.learn).lower()} | kullanım: {str(config.use).lower()}")
        print(f"İzinli proje: {len(config.allow_projects)}")
        print(f"Vault: {info['vault']}")
        print("Öğrenme sırası: " + " → ".join([config.model_name, *config.fallback_models]))
        print(f"Base URL: {config.model_base_url}")
        print(f"API anahtarı ({config.api_key_env}): {'var' if key else 'yok'} {info['api_key']['masked']}")
        print(f"Hook bloğu: {'kurulu' if info['hooks_installed'] else 'yok'}")
        print(f"Hook güveni: {info['hook_trust']}")
        if "stats" in info:
            stats = info["stats"]
            print(f"Bellek: {json.dumps(stats['memories'], ensure_ascii=False)}")
            print(f"Kuyruk: {json.dumps(stats['queue'], ensure_ascii=False)}")
            print(f"Bugünkü çağrı: {stats['usage']['calls']} | bütçe: {config.limits.daily_calls}")
        worker = info.get("worker", {})
        print(f"Worker: {'çalışıyor' if worker.get('alive') else 'kapalı'} | servis: {info.get('service', {}).get('status')}")
        builtin = info["builtin_memories"]
        print(
            "Yerleşik Memories: "
            f"feature={builtin.get('feature_memories')} generate={builtin.get('generate_memories')} use={builtin.get('use_memories')}"
        )
        if info.get("model_check"):
            print(f"Model kontrolü: {json.dumps(info['model_check'], ensure_ascii=False)[:300]}")
        if info.get("probe"):
            print(f"Canlı probe: {json.dumps(info['probe'], ensure_ascii=False)[:500]}")
        for warning in warnings:
            print(f"UYARI: {warning}")
    if args.strict and warnings:
        return 1
    return 0


def _run_probe(config: Config, key: str) -> dict[str, Any]:
    provider = _build_provider(config, key)
    schema = {
        "name": "agent_memory_probe",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["ok", "echo"],
            "properties": {
                "ok": {"type": "boolean"},
                "echo": {"type": "string", "maxLength": 40},
            },
        },
    }
    completion = provider.complete(
        [
            {
                "role": "system",
                "content": "Return only a JSON object with ok=true and echo equal to the word probe.",
            },
            {"role": "user", "content": "probe"},
        ],
        schema,
        idempotency_key=f"probe:{new_id()}",
        max_tokens=128,
    )
    store = _store(config)
    store.record_call(
        completion.usage.get("prompt_tokens") if isinstance(completion.usage.get("prompt_tokens"), int) else 0,
        completion.usage.get("completion_tokens") if isinstance(completion.usage.get("completion_tokens"), int) else 0,
    )
    return {
        "ok": True,
        "model": completion.model,
        "request_id": completion.request_id,
        "finish_reason": completion.finish_reason,
        "usage": completion.usage,
    }


def cmd_status(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    data = {
        "mode": config.mode,
        "learn": config.learn,
        "use": config.use,
        "data_dir": str(config.data_dir),
        "project": project,
        "stats": store.stats(),
        "worker": worker_status(config),
        "service": service_status(),
        "vault": vault_status(config),
        "last_audit": store.last_audit(5),
    }
    if args.json:
        _out(data, True)
        return 0
    print(f"Kip: {config.mode} | öğrenme: {str(config.learn).lower()} | kullanım: {str(config.use).lower()}")
    if project:
        allowed = "izinli" if config.project_allowed(project["id"]) else "izinli değil"
        print(f"Proje: {_short(project['id'])} {project['display_name']} ({allowed})")
    else:
        print("Proje: kayıtlı değil")
    stats = data["stats"]
    print(f"Bellek: {json.dumps(stats['memories'], ensure_ascii=False)}")
    print(f"Kuyruk: {json.dumps(stats['queue'], ensure_ascii=False)}")
    print(f"Bugünkü çağrı: {stats['usage']['calls']} / {config.limits.daily_calls}")
    print(f"Worker: {'çalışıyor' if data['worker']['alive'] else 'kapalı'} | servis: {data['service'].get('status')}")
    print(f"Vault: {data['vault']}")
    return 0


def cmd_vault(args: argparse.Namespace) -> int:
    config = _config()
    if args.action == "status":
        value = vault_status(config)
    else:
        store = _store(config)
        rendered = store.render_views()
        value = {**vault_status(config), "render": rendered}
    if args.json:
        _out(value, True)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


def cmd_projects(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    if args.action == "list":
        rows = store.list_projects()
        for row in rows:
            row["allowed"] = config.project_allowed(row["id"])
        if args.json:
            _out(rows, True)
        else:
            if not rows:
                print("Kayıtlı proje yok.")
            for row in rows:
                mark = "✓" if row["allowed"] else "\u00a0"
                print(f"{mark} {_short(row['id'])}  {row['display_name']:30}  {row['memory_count']:4} kayıt  {row['root_hint']}")
        return 0
    if args.action == "add":
        if not args.target:
            raise ConfigError("`projects add <path>` için yol gerekli")
        identity = resolve_project(args.target)
        project_id = store.get_or_create_project(identity.canonical_key, identity.display_name, identity.root)
        config = _add_allow(config, project_id)
        write_config(config)
        store.set_vault_target(vault_target(config))
        store.render_views()
        _out({"id": project_id, "display_name": identity.display_name, "root": identity.root, "allowed": True}, args.json)
        if not args.json:
            print(f"Proje eklendi ve izin verildi: {project_id} {identity.display_name}")
        return 0
    if args.action in {"remove", "disable"}:
        if not args.target:
            raise ConfigError("`projects remove <id>` için proje kimliği gerekli")
        project = store.find_project_by_id(args.target)
        if not project:
            raise ConfigError(f"Proje bulunamadı: {args.target}")
        config = _remove_allow(config, project["id"])
        write_config(config)
        store.set_vault_target(vault_target(config))
        store.render_views()
        _out({"id": project["id"], "allowed": False, "data_kept": True}, args.json)
        if not args.json:
            print(f"Proje izni kaldırıldı; bellek verisi korunuyor: {project['id']}")
        return 0
    if args.action == "enable":
        if not args.target:
            raise ConfigError("`projects enable <id>` için proje kimliği gerekli")
        project = store.find_project_by_id(args.target)
        if not project:
            raise ConfigError(f"Proje bulunamadı: {args.target}")
        config = _add_allow(config, project["id"])
        write_config(config)
        store.set_vault_target(vault_target(config))
        store.render_views()
        _out({"id": project["id"], "allowed": True}, args.json)
        return 0
    raise ConfigError("Bilinmeyen projects işlemi")


def cmd_list(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    if args.scope == "global":
        rows = store.list_memories(scope="global", status=args.status, kind=args.kind, limit=args.limit)
    elif args.scope == "project":
        if not project:
            raise ConfigError("Kayıtlı proje yok.")
        rows = store.list_memories(scope="project", project_id=project["id"], status=args.status, kind=args.kind, limit=args.limit)
    else:
        rows = store.list_memories(scope="global", status=args.status, kind=args.kind, limit=args.limit)
        if project:
            rows += store.list_memories(scope="project", project_id=project["id"], status=args.status, kind=args.kind, limit=args.limit)
        rows.sort(key=lambda row: (row.get("updated_at") or ""), reverse=True)
    if args.json:
        _out(rows, True)
    else:
        _print_memories(rows)
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    memory = store.get_memory(args.id)
    if not memory:
        raise StoreError(f"Kayıt bulunamadı: {args.id}")
    evidence = store.evidence_for_memory(memory["id"])
    value = {"memory": memory, "evidence": evidence}
    if args.json:
        _out(value, True)
        return 0
    print(f"{memory['title']}  ({memory['id']})")
    print(f"Kapsam: {memory['scope']} | tür: {memory['kind']} | durum: {memory['status']} | rev: {memory['revision']}")
    print(f"Anahtar: {memory['canonical_key']}")
    print(f"İfade: {memory['statement']}")
    print(f"Kaynak sırası: {memory['source_order']}")
    print("Kanıt:")
    for item in evidence:
        print(f"- [{item['source_role']}/{item['source_event']}] {item['quote'][:300]}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    if args.scope == "project" and not project:
        raise ConfigError("Kayıtlı proje yok.")
    rows = store.search_memories(
        args.query,
        scope=args.scope,
        project_id=project["id"] if project else None,
        status=args.status,
        limit=args.limit,
    )
    if args.json:
        _out(rows, True)
    else:
        _print_memories(rows)
    return 0


def _status_list(config: Config, status: str, args: argparse.Namespace) -> int:
    store = _store(config)
    project = _current_project(config)
    rows = store.list_memories(scope="global", status=status, limit=args.limit)
    if project:
        rows += store.list_memories(scope="project", project_id=project["id"], status=status, limit=args.limit)
    if args.json:
        _out(rows, True)
    else:
        _print_memories(rows)
    return 0


def cmd_candidates(args: argparse.Namespace) -> int:
    return _status_list(_config(), "candidate", args)


def cmd_conflicts(args: argparse.Namespace) -> int:
    return _status_list(_config(), "conflicted", args)


def cmd_edit(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    old = store.get_memory(args.id)
    if not old:
        raise StoreError(f"Kayıt bulunamadı: {args.id}")
    title = args.title if args.title is not None else old["title"]
    statement = args.statement if args.statement is not None else old["statement"]
    kind = args.kind if args.kind is not None else old["kind"]
    pinned = old["pinned"]
    if args.pin:
        pinned = 1
    if args.unpin:
        pinned = 0
    if kind not in {"preference", "decision", "fact", "procedure", "pitfall"}:
        raise ConfigError("kind geçersiz")
    if contains_secret(statement) or contains_secret(title):
        raise ConfigError("Düzenleme metni gizli veri içeriyor; kaydedilmedi.")
    statement = mask_text(statement, max_chars=4000).text
    title = mask_text(title, max_chars=200).text
    evidence_id = store.insert_evidence(
        project_id=old.get("project_id"),
        session_id="cli",
        turn_id=None,
        source_role="cli",
        source_event="edit",
        source_hash=sha256_text(f"cli|edit|{old['id']}|{statement}"),
        quote=statement,
        captured_at=utc_now(),
    )
    with store.transaction() as conn:
        new_memory_id = new_id()
        record = {
            "id": new_memory_id,
            "revision": int(old["revision"]) + 1,
            "canonical_key": old["canonical_key"],
            "scope": old["scope"],
            "project_id": old["project_id"],
            "title": title,
            "statement": statement,
            "kind": kind,
            "status": "active",
            "origin": "user-edit",
            "branch": old.get("branch"),
            "path_glob": old.get("path_glob"),
            "pinned": pinned,
            "supersedes_id": old["id"],
            "source_order": utc_now(),
            "source_at": utc_now(),
            "created_at": utc_now(),
            "updated_at": utc_now(),
            "extractor_version": old.get("extractor_version"),
            "prompt_version": old.get("prompt_version"),
            "requested_model": old.get("requested_model"),
            "returned_model": old.get("returned_model"),
        }
        store.insert_memory(conn, record)
        store.supersede(conn, old["id"], new_memory_id)
        store.link_evidence(conn, new_memory_id, evidence_id)
    store.render_views()
    value = {"id": new_memory_id, "supersedes": old["id"], "status": "active"}
    if args.json:
        _out(value, True)
    else:
        print(f"Yeni sürüm etkin: {new_memory_id} (önceki {old['id']} superseded)")
    return 0


def cmd_confirm(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    memory = store.get_memory(args.id)
    if not memory:
        raise StoreError(f"Kayıt bulunamadı: {args.id}")
    if memory["status"] == "active":
        if args.json:
            _out({"id": memory["id"], "status": "active", "changed": False}, True)
        else:
            print("Kayıt zaten etkin.")
        return 0
    if store.is_tombstoned(
        memory["scope"], memory.get("project_id"), memory["canonical_key"], sha256_text(memory["statement"])
    ):
        raise StoreError("Bu konu unutulmuş. Yeniden öğrenmek için önce `agent-memory relearn <key>` kullanın.")
    if contains_secret(memory["statement"]) or contains_secret(memory["title"]):
        raise StoreError("Kayıt gizli veri içeriyor; onaylanmadı.")
    evidence_id = store.insert_evidence(
        project_id=memory.get("project_id"),
        session_id="cli",
        turn_id=None,
        source_role="cli",
        source_event="confirm",
        source_hash=sha256_text(f"cli|confirm|{memory['id']}"),
        quote=f"User confirmed memory {memory['id']}",
        captured_at=utc_now(),
    )
    with store.transaction() as conn:
        conn.execute(
            "UPDATE memories SET status = 'active', revision = revision + 1, origin = 'user-edit', updated_at = ?, last_verified_at = ? WHERE id = ?",
            (utc_now(), utc_now(), memory["id"]),
        )
        row = dict(conn.execute("SELECT * FROM memories WHERE id = ?", (memory["id"],)).fetchone())
        store._add_revision(conn, memory["id"], int(row["revision"]), row, "user-confirm")
        store.link_evidence(conn, memory["id"], evidence_id)
    store.render_views()
    if args.json:
        _out({"id": memory["id"], "status": "active", "changed": True}, True)
    else:
        print(f"Kayıt etkinleştirildi: {memory['id']}")
    return 0


def _confirm_or_fail(args: argparse.Namespace, prompt: str) -> bool:
    if getattr(args, "yes", False):
        return True
    if not sys.stdin.isatty():
        raise ConfigError(f"Onay gerekli: {prompt}. `--yes` ekleyin.")
    answer = input(f"{prompt} [y/N] ").strip().lower()
    return answer in {"y", "yes", "e", "evet"}


def cmd_forget(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    memory = store.get_memory(args.id)
    if not memory:
        raise StoreError(f"Kayıt bulunamadı: {args.id}")
    if not _confirm_or_fail(args, f"'{memory['title']}' kaydı kalıcı olarak unutulsun mu?"):
        print("İptal edildi.")
        return 1
    result = store.forget(memory["id"])
    if args.json:
        _out(result, True)
    else:
        print(f"Unutuldu: {memory['id']} ({memory['canonical_key']})")
    return 0


def cmd_forget_topic(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    scope = args.scope or ("project" if project else "global")
    project_id = None
    if scope == "project":
        if not project:
            raise ConfigError("Proje kapsamı için kayıtlı proje yok.")
        project_id = project["id"]
    if not _confirm_or_fail(args, f"'{args.key}' konusundaki kayıtlar unutulsun mu?"):
        print("İptal edildi.")
        return 1
    result = store.forget_topic(args.key, scope=scope, project_id=project_id)
    if args.json:
        _out(result, True)
    else:
        print(f"Unutulan kayıt: {result['forgotten']} ({result['canonical_key']})")
    return 0


def cmd_relearn(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    scope = args.scope or ("project" if project else "global")
    with store.transaction() as conn:
        if scope == "global":
            count = conn.execute("DELETE FROM tombstones WHERE scope = 'global' AND canonical_key = ?", (args.key,)).rowcount
        else:
            if not project:
                raise ConfigError("Proje kapsamı için kayıtlı proje yok.")
            count = conn.execute(
                "DELETE FROM tombstones WHERE scope = 'project' AND project_id = ? AND canonical_key = ?",
                (project["id"], args.key),
            ).rowcount
    if args.json:
        _out({"key": args.key, "removed_tombstones": count}, True)
    else:
        print(f"Yeniden öğrenme açıldı: {args.key} ({count} tombstone kaldırıldı)")
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    scope = args.scope or ("project" if project else "global")
    project_id = project["id"] if scope == "project" and project else None
    if scope == "project" and not project_id:
        raise ConfigError("Proje kapsamı için kayıtlı proje yok.")
    store.set_paused(scope, project_id, args.action == "pause")
    state = "duraklatıldı" if args.action == "pause" else "sürdürüldü"
    if args.json:
        _out({"scope": scope, "project_id": project_id, "paused": args.action == "pause"}, True)
    else:
        print(f"{scope} kapsamı {state}.")
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _require_project(config)
    context = build_context(
        store,
        config,
        project_id=project["id"],
        cwd=os.getcwd(),
        session_id=f"cli-preview-{new_id()}",
        event="Preview",
        prompt=args.prompt,
        dry_run=True,
    )
    if args.json:
        _out({"context": context, "chars": len(context), "inject_enabled": config.inject_enabled}, True)
    else:
        if not config.inject_enabled:
            print("Bağlam ekleme kapalı (mode active ve use true olmalı).")
        print(context or "(Eklenecek bağlam yok.)")
    return 0


def cmd_dry_run(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    job = store.get_job(args.job) if args.job else None
    if job is None:
        jobs = store.list_jobs(status="queued", limit=1) or store.list_jobs(status="retry", limit=1)
        job = jobs[0] if jobs else None
    if not job:
        print("Kuyrukta iş yok.")
        return 0
    payload = json.loads(job["payload_json"])
    try:
        messages = Worker(store, config)._build_messages(payload)
    except Exception:
        messages = None
    value = {
        "job_id": job["id"],
        "status": job["status"],
        "idempotency_key": job["idempotency_key"],
        "requested_model": config.model_name,
        "fallback_models": list(config.fallback_models),
        "base_url": config.model_base_url,
        "payload": payload,
        "messages": messages,
    }
    if args.json:
        _out(value, True)
    else:
        print(f"Job: {job['id']} ({job['status']})")
        print("Öğrenme sırası: " + " → ".join([config.model_name, *config.fallback_models]))
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if messages:
            print("\nGönderilecek mesajlar:")
            print(json.dumps(messages, ensure_ascii=False, indent=2))
    return 0


def cmd_tidy(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    result = store.tidy(
        apply=args.apply,
        candidate_retention_days=config.limits.candidate_retention_days,
        job_retention_days=config.limits.job_retention_days,
        failed_job_retention_days=config.limits.failed_job_retention_days,
        turn_retention_days=config.limits.job_retention_days,
    )
    if args.json:
        _out(result, True)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not args.apply:
            print("Kuru çalışma; uygulamak için `--apply` ekleyin.")
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    memory = store.get_memory(args.id)
    if not memory:
        raise StoreError(f"Kayıt bulunamadı: {args.id}")
    target = Path(args.target or "AGENTS.md")
    if not target.exists():
        raise ConfigError(f"Hedef dosya yok: {target}")
    original = target.read_text(encoding="utf-8")
    section = "## Agent Memory"
    line = f"- **{memory['title']}** — {memory['statement']} (`{memory['id']}`)"
    if section in original:
        proposed = original.replace(section, section + "\n\n" + line, 1)
    else:
        proposed = original.rstrip() + "\n\n" + section + "\n\n" + line + "\n"
    diff = "\n".join(
        difflib.unified_diff(
            original.splitlines(),
            proposed.splitlines(),
            fromfile=str(target),
            tofile=str(target) + ".proposed",
            lineterm="",
        )
    ) + "\n"
    out = Path(args.out) if args.out else config.data_dir / "drafts" / f"{memory['id']}-{target.name}.diff"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(diff, encoding="utf-8")
    if args.json:
        _out({"memory_id": memory["id"], "target": str(target), "draft": str(out), "diff": diff}, True)
    else:
        print(diff)
        print(f"Taslak yazıldı: {out}")
        print("Hedef dosya değiştirilmedi; diff'i inceleyip uygulayın.")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    project = _current_project(config)
    project_id = project["id"] if project else None
    data = store.export_data(
        scope=args.scope,
        project_id=project_id,
        include_candidates=args.include_candidates,
    )
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Yazıldı: {args.out} ({len(data['memories'])} kayıt)")
    else:
        print(text)
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    try:
        payload = json.loads(Path(args.file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"İçe aktarma dosyası okunamadı: {exc}") from exc
    project_map: dict[str, str] = {}
    for value in args.project_map or []:
        if "=" not in value:
            raise ConfigError("--project-map KEY=PATH biçiminde olmalı")
        key, path = value.split("=", 1)
        identity = resolve_project(path)
        project_id = store.get_or_create_project(identity.canonical_key, identity.display_name, identity.root)
        project_map[key] = project_id
    result = store.import_data(
        payload, dry_run=not args.apply, project_map=project_map, activate=args.activate
    )
    if args.json:
        _out(result, True)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not args.apply:
            print("Kuru çalışma; uygulamak için `--apply` ekleyin.")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    if args.mode is not None and args.mode not in MODES:
        raise ConfigError(f"mode şunlardan biri olmalı: {', '.join(MODES)}")
    project_paths = list(args.project or [])
    result = install_tool(
        config_path=Path(args.config) if args.config else None,
        mode=args.mode,
        project_paths=project_paths,
        existing_root=args.existing_root,
        demo=args.demo,
        install_hook_files=not args.no_hooks,
        service=args.service,
        dry_run=args.dry_run,
    )
    if args.json:
        _out(result, True)
        return 0
    print(f"Ayar: {result['config_path']}")
    print(f"Veri: {result['data_dir']}")
    print(f"Kip: {result['mode']} | izinli proje: {result['allow_count']}")
    if result.get("projects"):
        print("Projeler:")
        for project in result["projects"]:
            print(f"  - {project['id']}  {project['display_name']}  {project['root']}")
    if args.dry_run:
        print("\nKuru çalışma. Eklenecek yönetilen hook bloğu:\n")
        print(result.get("block", ""))
        print("Wrapper'lar:")
        for key, value in result.get("wrappers", {}).items():
            print(f"  - {key}: {value}")
        print("\nGerçek kurulum için `--dry-run` kaldırın.")
        return 0
    print("Wrapper'lar:")
    for key, value in result.get("wrappers", {}).items():
        print(f"  - {key}: {value}")
    hook_result = result.get("hook_install", {})
    if hook_result:
        print(f"Hook bloğu: {'güncellendi' if hook_result.get('changed') else 'değişmedi'} {hook_result.get('path')}")
        if hook_result.get("backup"):
            print(f"Yedek: {hook_result['backup']}")
    service = result.get("service_install")
    if service:
        print(f"Servis: {json.dumps(service, ensure_ascii=False)[:500]}")
    print("")
    print("ÖNEMLİ: Codex yeni hook tanımını güven incelemesine tabi tutar. Masaüstünde Settings > Hooks,")
    print("CLI'de /hooks ile inceleyip güven verin. Güven verilmeden hook çalışmaz.")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    if args.purge_data and not args.yes:
        raise ConfigError("Veriyi silmek için `--yes` gerekli.")
    result = uninstall_tool(
        config_path=Path(args.config) if args.config else None,
        remove_service=args.service,
        purge_data=args.purge_data,
    )
    if args.json:
        _out(result, True)
        return 0
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("Bellek verisi korunuyor." if not args.purge_data else "Bellek verisi silindi.")
    return 0


def cmd_worker(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    if args.action == "stop":
        flag = config.data_dir / "worker.stop"
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(utc_now(), encoding="utf-8")
        print(f"Durdurma işareti yazıldı: {flag}")
        return 0
    if args.action == "status":
        value = {
            "worker": worker_status(config),
            "queue": store.queue_counts(),
            "usage": store.usage_summary(),
            "last_audit": store.last_audit(10),
        }
        if args.json:
            _out(value, True)
        else:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    if args.action == "run":
        worker = Worker(store, config, log=lambda message: print(f"[{utc_now()}] {message}", flush=True))
        if args.once:
            did = worker.run_once()
            print("Bir iş işlendi." if did else "Kuyruk boş.")
            return 0
        if args.drain:
            count = 0
            while worker.run_once():
                count += 1
                if count >= 1000:
                    break
            print(f"İşlenen iş: {count}")
            return 0
        try:
            return worker.run_forever(poll_seconds=args.poll)
        except WorkerError as exc:
            print(f"HATA: {exc}")
            return 2
    raise ConfigError("Bilinmeyen worker işlemi")


def cmd_service(args: argparse.Namespace) -> int:
    if args.action == "status":
        value = service_status()
    elif args.action == "install":
        config = _config()
        from .install import install_service

        value = install_service(config)
    elif args.action == "remove":
        from .install import uninstall_service

        value = uninstall_service()
    else:
        raise ConfigError("Bilinmeyen service işlemi")
    if args.json:
        _out(value, True)
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


def cmd_alias(args: argparse.Namespace) -> int:
    config = _config()
    store = _store(config)
    if args.action == "list":
        with store.connect() as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM project_aliases ORDER BY alias_key").fetchall()]
        _out(rows, args.json)
        return 0
    if args.action == "add":
        project = store.find_project_by_id(args.project)
        if not project:
            raise ConfigError(f"Proje bulunamadı: {args.project}")
        identity = resolve_project(args.path)
        store.add_alias(identity.canonical_key, project["id"])
        value = {"alias": identity.canonical_key, "project_id": project["id"], "display_name": identity.display_name}
        if args.json:
            _out(value, True)
        else:
            print(f"Alias eklendi: {identity.canonical_key} -> {project['id']}")
        return 0
    raise ConfigError("Bilinmeyen alias işlemi")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-memory", description="Codex Agent Memory yönetim aracı")
    parser.add_argument("--version", action="version", version=f"%(prog)s {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="Kurulum, depo, hook, worker ve model durumunu göster")
    doctor.add_argument("--online", action="store_true", help="Model erişimini ağ üzerinden kontrol et")
    doctor.add_argument("--probe", action="store_true", help="Küçük sentetik canlı model çağrısı yap")
    doctor.add_argument("--strict", action="store_true", help="Uyarı varsa 1 döndür")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    status = sub.add_parser("status", help="Kısa durum")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    vault = sub.add_parser("vault", help="Markdown kasa yansımasını denetle veya yenile")
    vault.add_argument("action", choices=["status", "sync"])
    vault.add_argument("--json", action="store_true")
    vault.set_defaults(func=cmd_vault)

    projects = sub.add_parser("projects", help="Proje kayıtları ve allowlist")
    projects.add_argument("action", choices=["list", "add", "remove", "disable", "enable"])
    projects.add_argument("target", nargs="?")
    projects.add_argument("--json", action="store_true")
    projects.set_defaults(func=cmd_projects)

    list_cmd = sub.add_parser("list", help="Bellek kayıtlarını listele")
    list_cmd.add_argument("--scope", choices=["global", "project", "all"], default="all")
    list_cmd.add_argument("--status", choices=["active", "candidate", "conflicted", "superseded"])
    list_cmd.add_argument("--kind", choices=["preference", "decision", "fact", "procedure", "pitfall"])
    list_cmd.add_argument("--limit", type=int, default=200)
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.set_defaults(func=cmd_list)

    show = sub.add_parser("show", help="Tek kaydı kanıtıyla göster")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_show)

    search = sub.add_parser("search", help="Bellekte ara")
    search.add_argument("query")
    search.add_argument("--scope", choices=["global", "project", "all"], default="all")
    search.add_argument("--status", default="active")
    search.add_argument("--limit", type=int, default=30)
    search.add_argument("--json", action="store_true")
    search.set_defaults(func=cmd_search)

    for name, func, label in (
        ("candidates", cmd_candidates, "Etkinleştirilmemiş adaylar"),
        ("conflicts", cmd_conflicts, "Çelişen kayıtlar"),
    ):
        item = sub.add_parser(name, help=label)
        item.add_argument("--limit", type=int, default=200)
        item.add_argument("--json", action="store_true")
        item.set_defaults(func=func)

    edit = sub.add_parser("edit", help="Kaydı yeni sürüm olarak düzenle")
    edit.add_argument("id")
    edit.add_argument("--title")
    edit.add_argument("--statement")
    edit.add_argument("--kind", choices=["preference", "decision", "fact", "procedure", "pitfall"])
    edit.add_argument("--pin", action="store_true")
    edit.add_argument("--unpin", action="store_true")
    edit.add_argument("--json", action="store_true")
    edit.set_defaults(func=cmd_edit)

    confirm = sub.add_parser("confirm", help="Adayı etkinleştir")
    confirm.add_argument("id")
    confirm.add_argument("--json", action="store_true")
    confirm.set_defaults(func=cmd_confirm)

    forget = sub.add_parser("forget", help="Kaydı ve tüm kopyalarını unuttur")
    forget.add_argument("id")
    forget.add_argument("--yes", action="store_true")
    forget.add_argument("--json", action="store_true")
    forget.set_defaults(func=cmd_forget)

    forget_topic = sub.add_parser("forget-topic", help="Bir anahtardaki kayıtları unuttur")
    forget_topic.add_argument("key")
    forget_topic.add_argument("--scope", choices=["global", "project"])
    forget_topic.add_argument("--yes", action="store_true")
    forget_topic.add_argument("--json", action="store_true")
    forget_topic.set_defaults(func=cmd_forget_topic)

    relearn = sub.add_parser("relearn", help="Unutulmuş bir anahtar için açık yeniden öğrenme izni ver")
    relearn.add_argument("key")
    relearn.add_argument("--scope", choices=["global", "project"])
    relearn.add_argument("--json", action="store_true")
    relearn.set_defaults(func=cmd_relearn)

    pause = sub.add_parser("pause", help="Öğrenmeyi duraklat")
    pause.add_argument("--scope", choices=["global", "project"])
    pause.add_argument("--json", action="store_true")
    pause.set_defaults(func=cmd_pause, action="pause")
    resume = sub.add_parser("resume", help="Öğrenmeyi sürdür")
    resume.add_argument("--scope", choices=["global", "project"])
    resume.add_argument("--json", action="store_true")
    resume.set_defaults(func=cmd_pause, action="resume")

    preview = sub.add_parser("preview", help="Eklenecek bağlamı göster")
    preview.add_argument("--prompt")
    preview.add_argument("--json", action="store_true")
    preview.set_defaults(func=cmd_preview)

    dry = sub.add_parser("dry-run", help="API'ye gidecek maskeli yükü göster")
    dry.add_argument("--job")
    dry.add_argument("--json", action="store_true")
    dry.set_defaults(func=cmd_dry_run)

    tidy = sub.add_parser("tidy", help="Tekrarları ve eski adayları temizle")
    tidy.add_argument("--apply", action="store_true")
    tidy.add_argument("--json", action="store_true")
    tidy.set_defaults(func=cmd_tidy)

    promote = sub.add_parser("promote", help="AGENTS.md için taslak diff üret (hedefi değiştirmez)")
    promote.add_argument("id")
    promote.add_argument("--target", default="AGENTS.md")
    promote.add_argument("--out")
    promote.add_argument("--json", action="store_true")
    promote.set_defaults(func=cmd_promote)

    export = sub.add_parser("export", help="Kayıtları JSON olarak dışa aktar")
    export.add_argument("--out")
    export.add_argument("--scope", choices=["global", "project", "all"], default="all")
    export.add_argument("--include-candidates", action="store_true")
    export.set_defaults(func=cmd_export)

    import_cmd = sub.add_parser("import", help="JSON kayıtlarını içe aktar")
    import_cmd.add_argument("file")
    import_cmd.add_argument("--apply", action="store_true")
    import_cmd.add_argument("--activate", action="store_true", help="İçe aktarılan active kayıtları doğrudan etkinleştir")
    import_cmd.add_argument("--project-map", action="append")
    import_cmd.add_argument("--json", action="store_true")
    import_cmd.set_defaults(func=cmd_import)

    install = sub.add_parser("install", help="Aracı kur ve hook bloğunu birleştir")
    install.add_argument("--mode", default=None, choices=MODES, help="Varsayılan: mevcut kipi koru; yeni kurulumda observe")
    install.add_argument("--project", action="append")
    install.add_argument("--existing-root")
    install.add_argument("--demo", action="store_true")
    install.add_argument("--service", action="store_true")
    install.add_argument("--no-hooks", action="store_true")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--config")
    install.add_argument("--json", action="store_true")
    install.set_defaults(func=cmd_install)

    uninstall = sub.add_parser("uninstall", help="Hook bloğunu ve isteğe bağlı servisi kaldır")
    uninstall.add_argument("--service", action="store_true")
    uninstall.add_argument("--purge-data", action="store_true")
    uninstall.add_argument("--yes", action="store_true")
    uninstall.add_argument("--config")
    uninstall.add_argument("--json", action="store_true")
    uninstall.set_defaults(func=cmd_uninstall)

    worker = sub.add_parser("worker", help="Öğrenme worker'ı")
    worker.add_argument("action", choices=["run", "stop", "status"])
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--drain", action="store_true")
    worker.add_argument("--forever", action="store_true")
    worker.add_argument("--poll", type=int)
    worker.add_argument("--json", action="store_true")
    worker.set_defaults(func=cmd_worker)

    service = sub.add_parser("service", help="Windows oturum açılış görevi")
    service.add_argument("action", choices=["status", "install", "remove"])
    service.add_argument("--json", action="store_true")
    service.set_defaults(func=cmd_service)

    alias = sub.add_parser("alias", help="Proje alias'ları")
    alias.add_argument("action", choices=["list", "add"])
    alias.add_argument("path", nargs="?")
    alias.add_argument("--project")
    alias.add_argument("--json", action="store_true")
    alias.set_defaults(func=cmd_alias)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigError, StoreError, IdentityError, WorkerError) as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def worker_main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "worker":
        return main(args)
    return main(["worker", *args])


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
