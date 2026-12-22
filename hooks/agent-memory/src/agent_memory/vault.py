"""Publish approved memories to their human-readable paths in an existing vault."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterator, Mapping
from urllib.parse import quote
from uuid import UUID

from .config import Config, validate_vault_folder

MANAGED_PREFIX = "<!-- codex-agent-memory:managed v1"
_PROJECT_FILE_RE = re.compile(
    r"^project-[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\.md$",
    re.I,
)
GLOBAL_NOTE_PATH = PurePosixPath("Genel tercihler.md")
INDEX_NOTE_PATH = PurePosixPath("Projeler/Proje indeksi.md")
_LEARNED = "Öğrenilenler.md"
_UNSAFE = re.compile(r'[<>:"/\\|?*~\x00-\x1f\x7f]')
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])(?:\..*)?$", re.I)


def project_note_path(display_name: str, project_id: str, *, unique_name: bool = True) -> PurePosixPath:
    """Return a portable vault-relative path; uniqueness covers all registered projects."""
    ident = str(UUID(project_id))
    name = _UNSAFE.sub("_", unicodedata.normalize("NFC", display_name)).strip(" .")
    if not name or _DEVICE.fullmatch(name) or name.casefold() == INDEX_NOTE_PATH.name.casefold():
        name = "_" + (name or "Proje")
    # Keep components portable even after a UUID suffix (255 bytes on common filesystems).
    name = name.encode("utf-8")[:160].decode("utf-8", "ignore").rstrip(" .")
    if name != display_name or not unique_name:
        name += "~" + ident
    return INDEX_NOTE_PATH.parent / name / _LEARNED


class VaultError(Exception):
    """Raised when the configured vault target is unsafe or unusable."""


@dataclass(frozen=True)
class VaultTarget:
    root: Path
    folder: str
    allowed_projects: frozenset[str]
    global_scope_enabled: bool = True


def vault_target(config: Config) -> VaultTarget | None:
    if not config.vault_enabled or config.vault_dir is None:
        return None
    return VaultTarget(
        root=config.vault_dir,
        folder=validate_vault_folder(config.vault_folder),
        allowed_projects=frozenset(item.lower() for item in config.allow_projects),
        global_scope_enabled=config.global_scope_enabled,
    )


def managed_markdown(text: str, *, kind: str, scope: str | None = None, project_id: str | None = None, project_name: str | None = None) -> str:
    """Add a stable ownership marker while retaining the generated view body."""
    attributes = [f'kind="{kind}"']
    if scope:
        attributes.append(f'scope="{scope}"')
    if project_id:
        attributes.append(f'project_id="{project_id}"')
    marker = f"{MANAGED_PREFIX} {' '.join(attributes)} -->"
    project = "agent-memory-global" if scope == "global" else project_name
    header = f"---\nproject: {json.dumps(project, ensure_ascii=False)}\n---\n" if project else ""
    return header + marker + "\n" + text.rstrip() + "\n"


def _marker(text: str) -> str:
    if text.startswith("---\nproject: "):
        _, boundary, text = text.partition("\n---\n")
        if not boundary:
            return ""
    return text.partition("\n")[0] if text.startswith(MANAGED_PREFIX + " ") else ""


def _file_marker(path: Path) -> str:
    if _linked(path) or not path.is_file():
        return ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            return _marker(handle.read(4096))
    except OSError:
        return ""


def is_managed_file(path: Path) -> bool:
    return bool(_file_marker(path))


def _linked(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _local_path(root: Path, relative: PurePosixPath) -> Path:
    path = root
    for part in relative.parts:
        if part in {".", ".."} or Path(part).anchor or "/" in part or "\\" in part or ":" in part:
            raise VaultError("Kasa yolu geçersiz.")
        path = path / part
        if _linked(path):
            raise VaultError("Kasa yolu simgesel bağlantı içeriyor.")
    return path


def existing_handoff(root: Path, learned: PurePosixPath) -> PurePosixPath | None:
    relative = learned.with_name("Durum.md")
    try:
        return relative if _local_path(root, relative).is_file() else None
    except (OSError, VaultError):
        return None


def _atomic_write(path: Path, text: str) -> bool:
    fd, tmp_name = tempfile.mkstemp(prefix=".agent-memory-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        if not path.exists():
            # Publish a complete new file without replacing a note created concurrently.
            try:
                if os.name == "nt":
                    os.rename(tmp_name, path)
                else:
                    os.link(tmp_name, path)
                return True
            except FileExistsError:
                pass
        if _file_marker(path) != _marker(text):
            return False
        os.replace(tmp_name, path)
        return True
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _published_paths(root: Path) -> Iterator[PurePosixPath]:
    yield GLOBAL_NOTE_PATH
    yield INDEX_NOTE_PATH
    projects = _local_path(root, INDEX_NOTE_PATH.parent)
    if projects.is_dir():
        for folder in projects.iterdir():
            if not _linked(folder) and folder.is_dir():
                yield INDEX_NOTE_PATH.parent / folder.name / _LEARNED


def _legacy_paths(root: Path, folder: str) -> Iterator[PurePosixPath]:
    relative = PurePosixPath(validate_vault_folder(folder))
    legacy = _local_path(root, relative)
    if legacy.is_dir():
        for entry in legacy.iterdir():
            if entry.name in {"global.md", "index.md"} or _PROJECT_FILE_RE.fullmatch(entry.name):
                yield relative / entry.name


def _expected_marker(relative: PurePosixPath, marker: str, *, legacy: bool = False) -> bool:
    if legacy:
        global_note = relative.name == "global.md"
        index_note = relative.name == "index.md"
    else:
        global_note = relative == GLOBAL_NOTE_PATH
        index_note = relative == INDEX_NOTE_PATH
    if global_note:
        return marker == f'{MANAGED_PREFIX} kind="view" scope="global" -->'
    if index_note:
        return marker == f'{MANAGED_PREFIX} kind="index" -->'
    match = re.fullmatch(re.escape(MANAGED_PREFIX) + r' kind="view" scope="project" project_id="([^"]+)" -->', marker)
    if not match or not _PROJECT_FILE_RE.fullmatch(f"project-{match[1]}.md"):
        return False
    if legacy:
        return relative.name.lower() == f"project-{match[1]}.md".lower()
    return len(relative.parts) == 3 and relative.parts[0] == "Projeler" and relative.name == _LEARNED


def _index_text(root: Path, published: list[PurePosixPath], labels: Mapping[PurePosixPath, str]) -> str:
    lines: list[str] = []
    if GLOBAL_NOTE_PATH in published:
        lines.extend(["[Genel tercihler](../" + quote(GLOBAL_NOTE_PATH.name) + ")", ""])
    available = set(published) - {GLOBAL_NOTE_PATH}
    for path in sorted(available | labels.keys(), key=lambda p: p.as_posix().casefold()):
        label = labels.get(path, path.parent.name)
        label = label.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
        handoff = existing_handoff(root, path)
        if handoff:
            target = quote(handoff.relative_to(INDEX_NOTE_PATH.parent).as_posix())
            line = f"- [{label}]({target})"
            if path in available:
                target = quote(path.relative_to(INDEX_NOTE_PATH.parent).as_posix())
                line += f" · [Öğrenilenler]({target})"
            lines.append(line)
        elif path in available:
            lines.append(f"- [{label}]({quote(path.relative_to(INDEX_NOTE_PATH.parent).as_posix())})")
        else:
            lines.append(f"- {label}")
    if not labels and not available:
        lines.append("Henüz yetkili proje yok.")
    return managed_markdown("\n".join(lines), kind="index")


def sync_managed_views(target: VaultTarget, files: Mapping[PurePosixPath, str], *,
                       labels: Mapping[PurePosixPath, str] | None = None) -> dict[str, object]:
    root = target.root.resolve(strict=True)
    if not root.is_dir():
        raise VaultError("Kasa kökü bir klasör olmalı.")
    published: list[PurePosixPath] = []
    preserved: list[str] = []

    def publish(relative: PurePosixPath, content: str) -> None:
        marker = _marker(content)
        if not _expected_marker(relative, marker):
            raise VaultError("Yönetilen dosya yolu veya sahiplik işareti geçersiz.")
        destination = _local_path(root, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not _atomic_write(destination, content):
            preserved.append(relative.as_posix())
            return
        published.append(relative)

    for relative, content in files.items():
        publish(PurePosixPath(relative), content)
    publish(INDEX_NOTE_PATH, _index_text(root, published, labels or {}))

    # Retain migration inputs if a destination collided or a write failed.
    removed = 0
    wanted = {PurePosixPath(path) for path in files} | {INDEX_NOTE_PATH}
    for legacy, paths in ((False, _published_paths(root)), (True, _legacy_paths(root, target.folder))):
        if legacy and preserved:
            continue
        for relative in paths:
            if relative in wanted:
                continue
            item = root / relative
            if _expected_marker(relative, _file_marker(item), legacy=legacy):
                item.unlink()
                removed += 1
    return {"status": "conflict" if preserved else "ok", "root": str(root), "managed_dir": str(root),
            "written": len(published), "removed": removed, "preserved": preserved}


def vault_status(config: Config) -> dict[str, object]:
    target = vault_target(config)
    if target is None:
        return {"enabled": False, "path": str(config.vault_dir) if config.vault_dir else None}
    result = {"enabled": True, "path": str(target.root), "folder": target.folder, "available": False}
    if target.root.is_dir():
        try:
            root = target.root.resolve(strict=True)
            files = sorted(p.as_posix() for p in _published_paths(root)
                           if _expected_marker(p, _file_marker(_local_path(root, p))))
            result.update(available=True, managed_dir=str(root), files=files)
        except (OSError, VaultError) as exc:
            result["error"] = str(exc)
    return result
