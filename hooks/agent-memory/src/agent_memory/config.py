"""Agent Memory yapılandırma yükleme ve doğrulama modülü.

Araç kendi yapılandırmasını ``$CODEX_HOME/agent-memory`` altında tutar;
Codex'in yerleşik ``memories`` veya ``memories_v2`` depolarına yazmaz.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOL_VERSION = "0.1.0"
SCHEMA_VERSION = 1
DEFAULT_VAULT_FOLDER = "knowledge/agent-memory"

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_API_BASE_URL = "https://api.openai.com/v1"
DEFAULT_API_KEY_ENV = "AGENT_MEMORY_API_KEY"

MODES = ("off", "observe", "active")
PROJECT_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


class ConfigError(Exception):
    """Yapılandırma eksik veya geçersiz olduğunda fırlatılır."""


def codex_home() -> Path:
    override = os.environ.get("CODEX_HOME")
    if override:
        return Path(os.path.expandvars(os.path.expanduser(override))).resolve()
    return (Path.home() / ".codex").resolve()


def default_data_dir() -> Path:
    return codex_home() / "agent-memory"


def default_config_path() -> Path:
    return default_data_dir() / "config.toml"


@dataclass(frozen=True)
class Limits:
    daily_calls: int = 50
    max_candidates_per_request: int = 12
    max_input_bytes: int = 32768
    context_token_target: int = 1500
    context_char_limit: int = 6000
    request_timeout_seconds: int = 60
    max_output_tokens: int = 2048
    job_retention_days: int = 7
    failed_job_retention_days: int = 7
    max_attempts: int = 3
    candidate_retention_days: int = 30


@dataclass(frozen=True)
class QueueSettings:
    poll_seconds: int = 5
    lease_seconds: int = 120
    turn_merge_seconds: int = 30


@dataclass(frozen=True)
class Config:
    path: Path
    exists: bool
    version: int = SCHEMA_VERSION
    mode: str = "off"
    learn: bool = True
    use: bool = True
    data_dir: Path = field(default_factory=default_data_dir)
    model_name: str = DEFAULT_MODEL
    model_base_url: str = DEFAULT_API_BASE_URL
    fallback_models: tuple[str, ...] = ()
    codex_fallback_models: tuple[str, ...] = ()
    codex_python: str = ""
    codex_home: str = ""
    api_key_env: str = DEFAULT_API_KEY_ENV
    api_key_file: Path | None = None
    limits: Limits = field(default_factory=Limits)
    queue: QueueSettings = field(default_factory=QueueSettings)
    allow_projects: tuple[str, ...] = ()
    global_scope_enabled: bool = True
    vault_dir: Path | None = None
    vault_folder: str = DEFAULT_VAULT_FOLDER
    vault_enabled: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / "memory.sqlite3"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def views_dir(self) -> Path:
        return self.data_dir / "views"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def is_enabled(self) -> bool:
        return self.mode in ("observe", "active")

    @property
    def capture_enabled(self) -> bool:
        return self.is_enabled and self.learn

    @property
    def inject_enabled(self) -> bool:
        return self.mode == "active" and self.use

    def project_allowed(self, project_id: str | None) -> bool:
        if not project_id:
            return False
        return project_id.lower() in {p.lower() for p in self.allow_projects}

    def api_key(self) -> str | None:
        value = os.environ.get(self.api_key_env)
        if value and value.strip():
            return value.strip()
        if os.name == "nt":
            value = _windows_user_env(self.api_key_env)
            if value and value.strip():
                return value.strip()
        if self.api_key_file:
            try:
                value = self.api_key_file.read_text(encoding="utf-8").strip()
            except OSError:
                return None
            return value or None
        return None

    def api_key_source(self) -> str | None:
        if os.environ.get(self.api_key_env):
            return "process-env"
        if os.name == "nt" and _windows_user_env(self.api_key_env):
            return "windows-user-env"
        if self.api_key_file and self.api_key_file.exists():
            return "file"
        return None


ALLOWED_TOP = {
    "version",
    "mode",
    "learn",
    "use",
    "data_dir",
    "model",
    "limits",
    "queue",
    "projects",
    "scopes",
    "vault",
}
ALLOWED_MODEL = {
    "name",
    "base_url",
    "fallback_models",
    "codex_fallback_models",
    "codex_python",
    "codex_home",
    "api_key_env",
    "api_key_file",
}
ALLOWED_LIMITS = {
    "daily_calls",
    "max_candidates_per_request",
    "max_input_bytes",
    "context_token_target",
    "context_char_limit",
    "request_timeout_seconds",
    "max_output_tokens",
    "job_retention_days",
    "failed_job_retention_days",
    "max_attempts",
    "candidate_retention_days",
}
ALLOWED_QUEUE = {"poll_seconds", "lease_seconds", "turn_merge_seconds"}
ALLOWED_PROJECTS = {"allow"}
ALLOWED_SCOPES = {"global"}
ALLOWED_VAULT = {"enabled", "path", "folder"}


def _unknown(section: str, keys: set[str], allowed: set[str]) -> None:
    extra = sorted(keys - allowed)
    if extra:
        raise ConfigError(f"{section} bölümünde bilinmeyen ayar: {', '.join(extra)}")


def _as_int(value: Any, name: str, minimum: int, maximum: int = 10_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} bir tam sayı olmalı")
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} {minimum} ile {maximum} arasında olmalı")
    return value


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{name} true veya false olmalı")
    return value


def _as_str(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{name} bir metin olmalı")
    return value


def _resolve_path(raw: str, base: Path) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw.strip()))
    path = Path(expanded)
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def validate_vault_folder(value: str) -> str:
    """Kasa kökünden dışarı çıkmayan göreli klasör doğrulaması."""
    normalized = value.strip().replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ConfigError("vault.folder kasa içinde göreli bir klasör olmalı")
    parts = normalized.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ConfigError("vault.folder '..' veya boş parça içermemeli")
    return "/".join(parts)


def load_config(path: str | Path | None = None) -> Config:
    config_path = Path(path) if path else default_config_path()
    config_path = config_path.expanduser()
    if not config_path.exists():
        return Config(path=config_path, exists=False)

    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Ayarlar okunamadı ({config_path}): {exc}") from exc

    _unknown("kök", set(raw), ALLOWED_TOP)
    version = raw.get("version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        raise ConfigError(f"Desteklenmeyen ayar sürümü: {version!r}")

    mode = raw.get("mode", "off")
    if mode not in MODES:
        raise ConfigError(f"mode şunlardan biri olmalı: {', '.join(MODES)}")
    learn = _as_bool(raw.get("learn", True), "learn")
    use = _as_bool(raw.get("use", True), "use")

    data_raw = raw.get("data_dir")
    data_dir = _resolve_path(data_raw, config_path.parent) if data_raw else config_path.parent

    model = raw.get("model", {})
    if not isinstance(model, dict):
        raise ConfigError("model bir tablo olmalı")
    _unknown("model", set(model), ALLOWED_MODEL)
    model_name = _as_str(model.get("name", DEFAULT_MODEL), "model.name").strip()
    if not model_name:
        raise ConfigError("model.name boş olamaz")
    model_base_url = _as_str(model.get("base_url", DEFAULT_API_BASE_URL), "model.base_url").strip().rstrip("/")
    if not model_base_url.startswith(("http://", "https://")):
        raise ConfigError("model.base_url http:// veya https:// ile başlamalı")
    fallbacks_raw = model.get("fallback_models", [])
    if not isinstance(fallbacks_raw, list) or not all(isinstance(item, str) and item.strip() for item in fallbacks_raw):
        raise ConfigError("model.fallback_models boş olmayan metin listesi olmalı")
    fallback_models = tuple(item.strip() for item in fallbacks_raw)
    codex_fallbacks_raw = model.get("codex_fallback_models", [])
    if not isinstance(codex_fallbacks_raw, list) or not all(
        isinstance(item, str) and item.strip() for item in codex_fallbacks_raw
    ):
        raise ConfigError("model.codex_fallback_models boş olmayan metin listesi olmalı")
    codex_fallback_models = tuple(item.strip() for item in codex_fallbacks_raw)
    codex_python = _as_str(model.get("codex_python", ""), "model.codex_python").strip()
    codex_home_value = _as_str(model.get("codex_home", ""), "model.codex_home").strip()
    api_key_env = _as_str(model.get("api_key_env", DEFAULT_API_KEY_ENV), "model.api_key_env")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", api_key_env):
        raise ConfigError("model.api_key_env geçerli bir ortam değişkeni adı olmalı")
    api_key_file = None
    if model.get("api_key_file"):
        api_key_file = _resolve_path(_as_str(model["api_key_file"], "model.api_key_file"), config_path.parent)

    limits_raw = raw.get("limits", {})
    if not isinstance(limits_raw, dict):
        raise ConfigError("limits bir tablo olmalı")
    _unknown("limits", set(limits_raw), ALLOWED_LIMITS)
    default_limits = Limits()
    limits = Limits(
        daily_calls=_as_int(limits_raw.get("daily_calls", default_limits.daily_calls), "limits.daily_calls", 0, 10_000),
        max_candidates_per_request=_as_int(
            limits_raw.get("max_candidates_per_request", default_limits.max_candidates_per_request),
            "limits.max_candidates_per_request",
            1,
            100,
        ),
        max_input_bytes=_as_int(
            limits_raw.get("max_input_bytes", default_limits.max_input_bytes),
            "limits.max_input_bytes",
            1024,
            1_048_576,
        ),
        context_token_target=_as_int(
            limits_raw.get("context_token_target", default_limits.context_token_target),
            "limits.context_token_target",
            100,
            100_000,
        ),
        context_char_limit=_as_int(
            limits_raw.get("context_char_limit", default_limits.context_char_limit),
            "limits.context_char_limit",
            400,
            400_000,
        ),
        request_timeout_seconds=_as_int(
            limits_raw.get("request_timeout_seconds", default_limits.request_timeout_seconds),
            "limits.request_timeout_seconds",
            5,
            600,
        ),
        max_output_tokens=_as_int(
            limits_raw.get("max_output_tokens", default_limits.max_output_tokens),
            "limits.max_output_tokens",
            64,
            32_768,
        ),
        job_retention_days=_as_int(
            limits_raw.get("job_retention_days", default_limits.job_retention_days),
            "limits.job_retention_days",
            1,
            3650,
        ),
        failed_job_retention_days=_as_int(
            limits_raw.get("failed_job_retention_days", default_limits.failed_job_retention_days),
            "limits.failed_job_retention_days",
            1,
            3650,
        ),
        max_attempts=_as_int(
            limits_raw.get("max_attempts", default_limits.max_attempts), "limits.max_attempts", 1, 10
        ),
        candidate_retention_days=_as_int(
            limits_raw.get("candidate_retention_days", default_limits.candidate_retention_days),
            "limits.candidate_retention_days",
            1,
            3650,
        ),
    )

    queue_raw = raw.get("queue", {})
    if not isinstance(queue_raw, dict):
        raise ConfigError("queue bir tablo olmalı")
    _unknown("queue", set(queue_raw), ALLOWED_QUEUE)
    default_queue = QueueSettings()
    queue = QueueSettings(
        poll_seconds=_as_int(queue_raw.get("poll_seconds", default_queue.poll_seconds), "queue.poll_seconds", 1, 3600),
        lease_seconds=_as_int(queue_raw.get("lease_seconds", default_queue.lease_seconds), "queue.lease_seconds", 10, 3600),
        turn_merge_seconds=_as_int(
            queue_raw.get("turn_merge_seconds", default_queue.turn_merge_seconds), "queue.turn_merge_seconds", 0, 3600
        ),
    )

    projects_raw = raw.get("projects", {})
    if not isinstance(projects_raw, dict):
        raise ConfigError("projects bir tablo olmalı")
    _unknown("projects", set(projects_raw), ALLOWED_PROJECTS)
    allow_raw = projects_raw.get("allow", [])
    if not isinstance(allow_raw, list) or not all(isinstance(item, str) for item in allow_raw):
        raise ConfigError("projects.allow bir metin listesi olmalı")
    allow: list[str] = []
    for item in allow_raw:
        if not PROJECT_ID_RE.fullmatch(item):
            raise ConfigError(f"projects.allow geçersiz proje kimliği içeriyor: {item!r}")
        if item.lower() not in {a.lower() for a in allow}:
            allow.append(item.lower())

    scopes_raw = raw.get("scopes", {})
    if not isinstance(scopes_raw, dict):
        raise ConfigError("scopes bir tablo olmalı")
    _unknown("scopes", set(scopes_raw), ALLOWED_SCOPES)
    global_scope = _as_bool(scopes_raw.get("global", True), "scopes.global")

    vault_raw = raw.get("vault", {})
    if not isinstance(vault_raw, dict):
        raise ConfigError("vault bir tablo olmalı")
    _unknown("vault", set(vault_raw), ALLOWED_VAULT)
    vault_enabled = _as_bool(vault_raw.get("enabled", False), "vault.enabled")
    vault_dir = None
    if vault_raw.get("path"):
        vault_dir = _resolve_path(_as_str(vault_raw["path"], "vault.path"), config_path.parent)
    vault_folder = validate_vault_folder(
        _as_str(vault_raw.get("folder", DEFAULT_VAULT_FOLDER), "vault.folder")
    )

    return Config(
        path=config_path,
        exists=True,
        version=version,
        mode=mode,
        learn=learn,
        use=use,
        data_dir=data_dir,
        model_name=model_name,
        model_base_url=model_base_url,
        fallback_models=fallback_models,
        codex_fallback_models=codex_fallback_models,
        codex_python=codex_python,
        codex_home=codex_home_value,
        api_key_env=api_key_env,
        api_key_file=api_key_file,
        limits=limits,
        queue=queue,
        allow_projects=tuple(allow),
        global_scope_enabled=global_scope,
        vault_dir=vault_dir,
        vault_folder=vault_folder,
        vault_enabled=vault_enabled,
    )


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_config(config: Config) -> str:
    allow = ", ".join(_toml_string(item) for item in config.allow_projects)
    fallbacks = ", ".join(_toml_string(item) for item in config.fallback_models)
    codex_fallbacks = ", ".join(_toml_string(item) for item in config.codex_fallback_models)
    key_file = _toml_string(str(config.api_key_file)) if config.api_key_file else '""'
    data_line = ""
    if config.data_dir.resolve() != config.path.parent.resolve():
        data_line = f"data_dir = {_toml_string(str(config.data_dir))}\n"
    vault_path = _toml_string(str(config.vault_dir)) if config.vault_dir else '""'
    return f"""# Agent Memory yapılandırması (araca ait dosya).
# Codex'in yerleşik yapılandırma dosyası değildir.
version = {config.version}
mode = {_toml_string(config.mode)}          # off | observe | active
# Etkin oturum ajanının bilinçli kayıt izni; otomatik worker çağrısı yoktur.
learn = {str(config.learn).lower()}
use = {str(config.use).lower()}
{data_line}
[model]
# OpenAI-uyumlu herhangi bir Chat Completions uç noktası kullanılabilir.
name = {_toml_string(config.model_name)}
base_url = {_toml_string(config.model_base_url)}
fallback_models = [{fallbacks}]
# İsteğe bağlı Codex CLI auth yedekleri; `openai-codex/<model>` rotasıyla sırayla denenir.
# Birincil ve fallback_models tükendiğinde yalnız kota/geçici hatalarda devreye girer.
codex_fallback_models = [{codex_fallbacks}]
# Codex yardımcısını çalıştıracak Hindsight Python yorumlayıcısı (boş: otomatik algıla).
codex_python = {_toml_string(config.codex_python)}
# Codex kimlik dizini (boş: CODEX_HOME veya ~/.codex).
codex_home = {_toml_string(config.codex_home)}
api_key_env = {_toml_string(config.api_key_env)}
api_key_file = {key_file}

[limits]
daily_calls = {config.limits.daily_calls}
max_candidates_per_request = {config.limits.max_candidates_per_request}
max_input_bytes = {config.limits.max_input_bytes}
context_token_target = {config.limits.context_token_target}
context_char_limit = {config.limits.context_char_limit}
request_timeout_seconds = {config.limits.request_timeout_seconds}
max_output_tokens = {config.limits.max_output_tokens}
job_retention_days = {config.limits.job_retention_days}
failed_job_retention_days = {config.limits.failed_job_retention_days}
max_attempts = {config.limits.max_attempts}
candidate_retention_days = {config.limits.candidate_retention_days}

[queue]
poll_seconds = {config.queue.poll_seconds}
lease_seconds = {config.queue.lease_seconds}
turn_merge_seconds = {config.queue.turn_merge_seconds}

[projects]
allow = [{allow}]

[scopes]
global = {str(config.global_scope_enabled).lower()}

[vault]
# Yalnızca mevcut bir Markdown/Obsidian kasa klasörüne yansıtır; klasörü kendi oluşturmaz.
enabled = {str(config.vault_enabled).lower()}
path = {vault_path}
folder = {_toml_string(config.vault_folder)}
"""


def write_config(config: Config, path: str | Path | None = None) -> Path:
    import tempfile

    target = Path(path) if path else config.path
    target.parent.mkdir(parents=True, exist_ok=True)
    text = render_config(config)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return target


def ensure_data_dirs(config: Config) -> None:
    for path in (config.data_dir, config.log_dir, config.views_dir, config.backups_dir, config.data_dir / "tmp"):
        path.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        for path in (config.data_dir, config.log_dir):
            try:
                path.chmod(0o700)
            except OSError:
                pass


def default_config(mode: str = "off", data_dir: Path | None = None) -> Config:
    if mode not in MODES:
        raise ConfigError(f"mode şunlardan biri olmalı: {', '.join(MODES)}")
    root = data_dir or default_data_dir()
    return Config(path=root / "config.toml", exists=False, mode=mode, data_dir=root)


def mask_key_for_display(value: str | None) -> str:
    if not value:
        return "(yok)"
    return "***"


def _windows_user_env(name: str) -> str | None:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return value if isinstance(value, str) else None
    except (OSError, ImportError, PermissionError):
        return None
