"""Short, read-only checkout summary for a project handoff."""

import os
import subprocess
import time
from html import escape

from .masking import mask_text


def checkout_summary(cwd: str) -> str:
    deadline = time.monotonic() + 0.65

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", cwd, *args],
            capture_output=True, timeout=max(0.01, deadline - time.monotonic()),
            env={**os.environ, "LC_ALL": "C"}, check=False,
        )

    try:
        status = git("status", "--porcelain=v1", "--branch", "-z")
        if status.returncode and b"not a git repository" in status.stderr:
            return "Bu klasörde Git deposu yok."
        if status.returncode == 0:
            head, _, changes = status.stdout.partition(b"\x00")
            branch = head.removeprefix(b"## ").decode("utf-8", "replace")
            branch = escape(mask_text(branch, max_chars=160).text, quote=False)
            trees = git("worktree", "list", "--porcelain", "-z")
            if trees.returncode == 0:
                count = sum(field.startswith(b"worktree ") for field in trees.stdout.split(b"\x00"))
                dirty = "yerel değişiklik var" if changes else "temiz"
                return f"Git: {branch}, {dirty}. Worktree sayısı: {count}."
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "Git kontrolü tamamlanamadı. git status -sb ve git worktree list komutlarını çalıştır."
