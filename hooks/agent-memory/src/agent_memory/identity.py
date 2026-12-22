"""Canonical project identity resolution.

Git repositories are keyed by their real ``git-common-dir`` so linked
worktrees share one project UUID.  Different clones remain separate even when
their remote URL or folder name looks similar.  Non-git directories are keyed
by their canonical working directory path.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


class IdentityError(Exception):
    """Raised when a project identity cannot be resolved."""


def normalize_path(path: str | Path) -> str:
    resolved = os.path.realpath(os.path.abspath(os.path.expanduser(str(path))))
    return os.path.normcase(resolved)


def _git(args: list[str], cwd: Path, timeout: float = 2.0) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


@dataclass(frozen=True)
class ProjectIdentity:
    canonical_key: str
    root: str
    display_name: str
    is_git: bool
    git_common_dir: str | None = None
    branch: str | None = None

    @property
    def root_path(self) -> Path:
        return Path(self.root)


def resolve_project(cwd: str | Path) -> ProjectIdentity:
    raw = Path(cwd).expanduser()
    if not raw.exists():
        raise IdentityError(f"Çalışma klasörü bulunamadı: {raw}")
    base = raw.resolve()
    common = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], base)
    if common is None:
        # Older git versions do not support --path-format.
        common = _git(["rev-parse", "--git-common-dir"], base)
        if common and not os.path.isabs(common):
            common = os.path.join(str(base), common)
    if common:
        top = _git(["rev-parse", "--show-toplevel"], base) or str(base)
        branch = _git(["rev-parse", "--abbrev-ref", "HEAD"], base)
        canonical = normalize_path(common)
        return ProjectIdentity(
            canonical_key=f"git:{canonical}",
            root=os.path.normcase(os.path.realpath(top)),
            display_name=Path(top).name or Path(top).anchor or "project",
            is_git=True,
            git_common_dir=canonical,
            branch=branch,
        )

    canonical = normalize_path(base)
    return ProjectIdentity(
        canonical_key=f"path:{canonical}",
        root=canonical,
        display_name=base.name or str(base.anchor) or "project",
        is_git=False,
        branch=None,
    )


def preview_project(cwd: str | Path) -> ProjectIdentity:
    """Resolve a project for a read-only preview, allowing a missing path."""
    raw = Path(cwd).expanduser()
    if raw.exists():
        return resolve_project(raw)
    canonical = normalize_path(raw)
    return ProjectIdentity(
        canonical_key=f"path:{canonical}",
        root=canonical,
        display_name=raw.name or "project",
        is_git=False,
        branch=None,
    )


def current_branch(cwd: str | Path) -> str | None:
    try:
        return _git(["rev-parse", "--abbrev-ref", "HEAD"], Path(cwd), timeout=1.0)
    except IdentityError:
        return None

