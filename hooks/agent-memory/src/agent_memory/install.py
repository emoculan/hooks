"""Install, uninstall and managed-block handling for Codex hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import MODES, Config, codex_home, ensure_data_dirs, load_config, write_config
from .identity import preview_project, resolve_project
from .store import Store, utc_now
from .vault import vault_target

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNNER = PROJECT_ROOT / "bin" / "agent_memory_hook.py"
CLI_RUNNER = PROJECT_ROOT / "bin" / "agent_memory.py"
WORKER_RUNNER = PROJECT_ROOT / "bin" / "agent_memory_worker.py"

BLOCK_START = "# >>> agent-memory hooks (managed) >>>"
BLOCK_END = "# <<< agent-memory hooks <<<"
BLOCK_RE = re.compile(
    r"(?ms)^# >>> agent-memory hooks \(managed\) >>>.*?^# <<< agent-memory hooks <<<[ \t]*\n?"
)


class InstallError(Exception):
    """Raised when installation cannot proceed safely."""


def _toml(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _posix_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def _powershell_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _as_posix(value: str | Path) -> str:
    return Path(value).as_posix()


def _hook_commands(python_executable: str, runner: str) -> tuple[str, str]:
    posix = f"'/usr/bin/env' 'python3' -S {_posix_quote(_as_posix(runner))}"
    windows = f"& {_powershell_quote(_as_posix(python_executable))} -S {_powershell_quote(_as_posix(runner))}"
    return posix, windows


def managed_block(python_executable: str | None = None) -> str:
    python_executable = python_executable or sys.executable
    posix, windows = _hook_commands(python_executable, str(RUNNER))

    def event(name: str, matcher: str | None, timeout: int, context_limit: int | None = None) -> str:
        lines = [f"[[hooks.{name}]]"]
        if matcher is not None:
            lines.append(f"matcher = {_toml(matcher)}")
        lines.append(f"[[hooks.{name}.hooks]]")
        lines.append('type = "command"')
        lines.append(f"command = {_toml(posix)}")
        lines.append(f"command_windows = {_toml(windows)}")
        lines.append(f"timeout = {timeout}")
        if context_limit is not None:
            lines.append(f"additionalContextLimit = {context_limit}")
        return "\n".join(lines)

    parts = [BLOCK_START]
    parts.append(event("SessionStart", "startup|resume|clear|compact|fork", 5, 2500))
    parts.append("")
    parts.append(event("UserPromptSubmit", None, 5, 2500))
    parts.append("")
    parts.append(event("Stop", None, 5))
    parts.append("")
    parts.append(event("SessionEnd", None, 3))
    parts.append("")
    parts.append(event("PreCompact", "manual|auto", 3))
    parts.append("")
    parts.append(event("Interrupt", None, 3))
    parts.append(BLOCK_END)
    return "\n".join(parts) + "\n"


def _backup(path: Path, backup_dir: Path) -> Path | None:
    if not path.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = backup_dir / f"{path.name}.{stamp}.bak"
    shutil.copy2(path, target)
    return target


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def install_hooks(config_path: Path, backup_dir: Path, *, python_executable: str | None = None) -> dict[str, Any]:
    original = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    backup = _backup(config_path, backup_dir)
    without = BLOCK_RE.sub("", original).rstrip() + "\n"
    block = managed_block(python_executable)
    updated = without + ("\n" if without else "") + block
    try:
        tomllib.loads(updated)
    except tomllib.TOMLDecodeError as exc:
        raise InstallError(f"Birleştirilmiş config.toml geçersiz: {exc}") from exc
    if updated == original:
        return {"changed": False, "path": str(config_path), "backup": str(backup) if backup else None}
    _atomic_write(config_path, updated)
    return {
        "changed": True,
        "path": str(config_path),
        "backup": str(backup) if backup else None,
        "block_hash": hashlib.sha256(block.encode("utf-8")).hexdigest(),
    }


def uninstall_hooks(config_path: Path, backup_dir: Path) -> dict[str, Any]:
    if not config_path.exists():
        return {"changed": False, "path": str(config_path), "reason": "missing"}
    original = config_path.read_text(encoding="utf-8")
    if BLOCK_START not in original:
        return {"changed": False, "path": str(config_path), "reason": "no-managed-block"}
    backup = _backup(config_path, backup_dir)
    updated = BLOCK_RE.sub("", original).rstrip() + "\n"
    try:
        tomllib.loads(updated)
    except tomllib.TOMLDecodeError as exc:
        raise InstallError(f"Kaldırma sonrası config.toml geçersiz: {exc}") from exc
    _atomic_write(config_path, updated)
    return {"changed": True, "path": str(config_path), "backup": str(backup) if backup else None}


def hooks_installed(config_path: Path) -> bool:
    try:
        return BLOCK_START in config_path.read_text(encoding="utf-8")
    except OSError:
        return False


def _write_windows_wrapper(path: Path, python: str, runner: str) -> None:
    text = f'@echo off\r\nset PYTHONUTF8=1\r\n"{python}" -S "{runner}" %*\r\n'
    path.write_text(text, encoding="utf-8", newline="")


def _write_powershell_wrapper(path: Path, python: str, runner: str) -> None:
    text = f"$env:PYTHONUTF8='1'\n& '{python}' -S '{runner}' @args\nexit $LASTEXITCODE\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_posix_wrapper(path: Path, python: str, runner: str) -> None:
    text = f"#!/bin/sh\nPYTHONUTF8=1 exec '{python}' -S '{runner}' \"$@\"\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    try:
        path.chmod(0o755)
    except OSError:
        pass


def write_wrappers(config: Config, *, python_executable: str | None = None) -> dict[str, str]:
    python_executable = python_executable or sys.executable
    bin_dir = config.data_dir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    created: dict[str, str] = {}
    if os.name == "nt":
        cli = bin_dir / "agent-memory.cmd"
        hook = bin_dir / "agent-memory-hook.cmd"
        worker = bin_dir / "agent-memory-worker.cmd"
        _write_windows_wrapper(cli, python_executable, str(CLI_RUNNER))
        _write_windows_wrapper(hook, python_executable, str(RUNNER))
        pythonw = Path(python_executable).with_name("pythonw.exe")
        worker_python = str(pythonw if pythonw.exists() else Path(python_executable))
        _write_windows_wrapper(worker, worker_python, str(WORKER_RUNNER))
        created.update({"cli": str(cli), "hook": str(hook), "worker": str(worker)})
    else:
        cli = bin_dir / "agent-memory"
        hook = bin_dir / "agent-memory-hook"
        worker = bin_dir / "agent-memory-worker"
        _write_posix_wrapper(cli, python_executable, str(CLI_RUNNER))
        _write_posix_wrapper(hook, python_executable, str(RUNNER))
        _write_posix_wrapper(worker, python_executable, str(WORKER_RUNNER))
        created.update({"cli": str(cli), "hook": str(hook), "worker": str(worker)})
    # PowerShell convenience wrapper for interactive use.
    ps1 = bin_dir / "agent-memory.ps1"
    _write_powershell_wrapper(ps1, python_executable, str(CLI_RUNNER))
    created["powershell"] = str(ps1)
    return created


def register_project(config: Config, path: str | Path) -> dict[str, Any]:
    identity = resolve_project(path)
    store = Store(config.db_path)
    store.init()
    project_id = store.get_or_create_project(identity.canonical_key, identity.display_name, identity.root)
    return {
        "id": project_id,
        "canonical_key": identity.canonical_key,
        "root": identity.root,
        "display_name": identity.display_name,
        "is_git": identity.is_git,
        "branch": identity.branch,
    }


def discover_git_projects(root: str | Path, max_depth: int = 2) -> list[Path]:
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return []
    found: list[Path] = []
    if (base / ".git").exists():
        found.append(base)
    try:
        for child in sorted(base.iterdir(), key=lambda item: item.name.lower()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if (child / ".git").exists():
                found.append(child)
    except OSError:
        pass
    return found


def install(
    *,
    config_path: Path | None = None,
    mode: str | None = None,
    project_paths: list[str] | None = None,
    existing_root: str | None = None,
    demo: bool = False,
    install_hook_files: bool = True,
    service: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    existing = load_config(config_path) if config_path else load_config()
    if mode is None:
        mode = existing.mode if existing.exists else "observe"
    if mode not in MODES:
        raise InstallError(f"mode şunlardan biri olmalı: {', '.join(MODES)}")
    config = Config(
        path=existing.path,
        exists=True,
        version=1,
        mode=mode,
        learn=existing.learn if existing.exists else True,
        use=existing.use if existing.exists else True,
        data_dir=existing.data_dir if existing.exists else existing.data_dir,
        model_name=existing.model_name,
        model_base_url=existing.model_base_url,
        fallback_models=existing.fallback_models,
        api_key_env=existing.api_key_env,
        api_key_file=existing.api_key_file,
        limits=existing.limits,
        queue=existing.queue,
        allow_projects=existing.allow_projects,
        global_scope_enabled=existing.global_scope_enabled,
        vault_dir=existing.vault_dir,
        vault_folder=existing.vault_folder,
        vault_enabled=existing.vault_enabled,
    )
    roots: list[str] = list(project_paths or [])
    if existing_root:
        roots.extend(str(path) for path in discover_git_projects(existing_root))
    if demo:
        demo_root = config.data_dir / "demo-project"
        roots.append(str(demo_root))
    roots = _dedupe(roots)
    if dry_run:
        registered = []
        for root in roots:
            identity = preview_project(root)
            preview_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "agent-memory:" + identity.canonical_key))
            registered.append(
                {
                    "id": preview_id,
                    "canonical_key": identity.canonical_key,
                    "root": identity.root,
                    "display_name": identity.display_name,
                    "is_git": identity.is_git,
                    "branch": identity.branch,
                }
            )
        plan = {
            "config_path": str(config.path),
            "data_dir": str(config.data_dir),
            "mode": config.mode,
            "projects": registered,
            "allow_count": len(config.allow_projects) + len(registered),
            "hooks": str(RUNNER),
            "service": service,
            "dry_run": True,
            "block": managed_block(),
            "wrappers": {
                "cli": str(config.data_dir / "bin" / ("agent-memory.cmd" if os.name == "nt" else "agent-memory")),
                "hook": str(config.data_dir / "bin" / ("agent-memory-hook.cmd" if os.name == "nt" else "agent-memory-hook")),
            },
        }
        return plan

    ensure_data_dirs(config)
    store = Store(config.db_path)
    store.init()
    if demo:
        demo_root = config.data_dir / "demo-project"
        demo_root.mkdir(parents=True, exist_ok=True)
        (demo_root / "README.md").write_text(
            "# Agent Memory Demo\n\nThis directory exists only for the local memory demonstration.\n",
            encoding="utf-8",
        )
    registered = [register_project(config, root) for root in roots]
    allow = list(config.allow_projects)
    for project in registered:
        if project["id"].lower() not in {item.lower() for item in allow}:
            allow.append(project["id"].lower())
    config = Config(
        path=config.path,
        exists=True,
        version=config.version,
        mode=config.mode,
        learn=config.learn,
        use=config.use,
        data_dir=config.data_dir,
        model_name=config.model_name,
        model_base_url=config.model_base_url,
        fallback_models=config.fallback_models,
        api_key_env=config.api_key_env,
        api_key_file=config.api_key_file,
        limits=config.limits,
        queue=config.queue,
        allow_projects=tuple(allow),
        global_scope_enabled=config.global_scope_enabled,
        vault_dir=config.vault_dir,
        vault_folder=config.vault_folder,
        vault_enabled=config.vault_enabled,
    )

    plan = {
        "config_path": str(config.path),
        "data_dir": str(config.data_dir),
        "mode": config.mode,
        "projects": registered,
        "allow_count": len(config.allow_projects),
        "hooks": str(RUNNER),
        "service": service,
        "dry_run": dry_run,
    }
    write_config(config)
    plan["wrappers"] = write_wrappers(config)
    if install_hook_files:
        plan["hook_install"] = install_hooks(codex_home() / "config.toml", config.backups_dir)
    if service:
        plan["service_install"] = install_service(config)
    manifest = {
        "tool": "codex-agent-memory",
        "version": "0.1.0",
        "installed_at": utc_now(),
        "source_root": str(PROJECT_ROOT),
        "config_path": str(config.path),
        "data_dir": str(config.data_dir),
        "python": sys.executable,
        "service": service,
        "projects": registered,
    }
    (config.data_dir / "install-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    store.set_vault_target(vault_target(config))
    store.render_views()
    return plan


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        key = os.path.normcase(os.path.realpath(value))
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def uninstall(
    *,
    config_path: Path | None = None,
    remove_service: bool = False,
    purge_data: bool = False,
) -> dict[str, Any]:
    config = load_config(config_path) if config_path else load_config()
    result: dict[str, Any] = {"config": str(config.path), "data_dir": str(config.data_dir)}
    codex_config = codex_home() / "config.toml"
    result["hooks"] = uninstall_hooks(codex_config, config.backups_dir)
    if remove_service:
        result["service"] = uninstall_service()
    if purge_data:
        if config.data_dir.exists():
            shutil.rmtree(config.data_dir)
        result["data"] = "purged"
    else:
        result["data"] = "kept"
    return result


TASK_NAME = "CodexAgentMemoryWorker"


def _task_action(config: Config) -> str:
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    executable = str(pythonw if pythonw.exists() else python)
    return f"\"{executable}\" -S \"{WORKER_RUNNER}\" run --forever"


def install_service(config: Config) -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "unsupported", "reason": "Windows logon task is Windows-only"}
    action = _task_action(config)
    script = (
        "$ErrorActionPreference='Stop'; "
        f"$action = New-ScheduledTaskAction -Execute {_powershell_quote(str(Path(sys.executable).with_name('pythonw.exe') if Path(sys.executable).with_name('pythonw.exe').exists() else Path(sys.executable)))} "
        f"-Argument {_powershell_quote('-S ' + str(WORKER_RUNNER) + ' run --forever')} -WorkingDirectory {_powershell_quote(str(config.data_dir))}; "
        "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; "
        f"Register-ScheduledTask -TaskName {_powershell_quote(TASK_NAME)} -Action $action -Trigger $trigger -Description 'Codex agent memory learning worker' -RunLevel Limited -Force | Out-Null; "
        f"Get-ScheduledTask -TaskName {_powershell_quote(TASK_NAME)} | Select-Object TaskName,State | ConvertTo-Json -Compress"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "error", "reason": str(exc), "action": action}
    if completed.returncode != 0:
        fallback = _schtasks_create(config)
        if fallback.get("status") == "installed":
            fallback["powershell_error"] = (completed.stderr or completed.stdout or "Register-ScheduledTask failed")[:300]
            return fallback
        startup = _install_startup_entry()
        if startup.get("status") == "installed":
            startup["task_scheduler_error"] = (completed.stderr or completed.stdout or "Register-ScheduledTask failed")[:300]
            startup["schtasks_error"] = fallback.get("reason")
            return startup
        return {
            "status": "error",
            "reason": (completed.stderr or completed.stdout or "Register-ScheduledTask failed")[:500],
            "fallback": fallback,
            "startup": startup,
            "action": action,
        }
    return {"status": "installed", "task": TASK_NAME, "action": action, "output": completed.stdout.strip()[:500]}


def _schtasks_create(config: Config) -> dict[str, Any]:
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    executable = str(pythonw if pythonw.exists() else python)
    action = f'"{executable}" -S "{WORKER_RUNNER}" run --forever'
    try:
        completed = subprocess.run(
            ["schtasks", "/Create", "/SC", "ONLOGON", "/TN", TASK_NAME, "/TR", action, "/F", "/RL", "LIMITED"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "error", "reason": str(exc), "action": action}
    if completed.returncode != 0:
        return {
            "status": "error",
            "reason": (completed.stderr or completed.stdout or "schtasks failed")[:500],
            "action": action,
        }
    return {"status": "installed", "task": TASK_NAME, "action": action, "output": (completed.stdout or "").strip()[:500]}


def _startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        appdata = str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_entry() -> Path:
    return _startup_dir() / "CodexAgentMemoryWorker.vbs"


def _install_startup_entry() -> dict[str, Any]:
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    executable = str(pythonw if pythonw.exists() else python)
    entry = _startup_entry()
    try:
        entry.parent.mkdir(parents=True, exist_ok=True)
        text = (
            'Set shell = CreateObject("WScript.Shell")\n'
            f'shell.Run """{executable}"" -S ""{WORKER_RUNNER}"" run --forever", 0, False\n'
        )
        entry.write_text(text, encoding="mbcs")
    except (OSError, UnicodeError, LookupError) as exc:
        return {"status": "error", "mechanism": "startup-folder", "reason": str(exc), "path": str(entry)}
    return {"status": "installed", "mechanism": "startup-folder", "path": str(entry)}


def uninstall_service() -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "unsupported"}
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"Unregister-ScheduledTask -TaskName '{TASK_NAME}' -Confirm:$false -ErrorAction SilentlyContinue"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "error", "reason": str(exc)}
    startup_removed = False
    try:
        _startup_entry().unlink(missing_ok=True)
        startup_removed = not _startup_entry().exists()
    except OSError:
        pass
    if completed.returncode != 0:
        try:
            fallback = subprocess.run(
                ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "error", "reason": str(exc)}
        return {"status": "removed", "task": TASK_NAME, "returncode": fallback.returncode, "startup_entry_removed": startup_removed, "output": (fallback.stdout or "").strip()[:300]}
    return {"status": "removed", "task": TASK_NAME, "returncode": completed.returncode, "startup_entry_removed": startup_removed}


def service_status() -> dict[str, Any]:
    if os.name != "nt":
        return {"status": "unsupported"}
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", f"Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue | Select-Object TaskName,State | ConvertTo-Json -Compress"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        completed = None
    value = completed.stdout.strip() if completed is not None else ""
    if not value or (completed is not None and completed.returncode != 0):
        try:
            fallback = subprocess.run(
                ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            fallback = None
        if fallback is not None and fallback.returncode == 0:
            return {"status": "present", "task": TASK_NAME, "detail": (fallback.stdout or "").strip()[:500]}
        if _startup_entry().exists():
            return {"status": "present", "mechanism": "startup-folder", "path": str(_startup_entry())}
        lock = codex_home() / "agent-memory" / "worker.lock"
        if lock.exists():
            try:
                info = json.loads(lock.read_text(encoding="utf-8"))
                heartbeat = str(info.get("heartbeat", ""))
                from datetime import datetime, timezone

                parsed = datetime.fromisoformat(heartbeat.replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - parsed).total_seconds() <= 90:
                    return {"status": "present", "mechanism": "worker-lock", "path": str(lock), "detail": info}
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        return {"status": "absent", "task": TASK_NAME}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    return {"status": "present", "task": TASK_NAME, "detail": parsed}

