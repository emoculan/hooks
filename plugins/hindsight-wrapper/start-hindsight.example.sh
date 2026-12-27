#!/usr/bin/env bash
# Yerel Hindsight sunucusunu açık ajan bellek erişimi için başlatır.
set -euo pipefail
umask 077

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${HINDSIGHT_ENV_FILE:-$HOME/.config/hindsight/env}"

if [[ -f "$ENV_FILE" ]]; then
  mode="$(stat -c '%a' "$ENV_FILE")"
  if [[ "$mode" != "600" && "$mode" != "400" ]]; then
    echo "HATA: $ENV_FILE izinleri 600 veya 400 olmalı" >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

export HINDSIGHT_API_HOST=127.0.0.1
export HINDSIGHT_API_PORT="${HINDSIGHT_API_PORT:-8888}"
export PYTHONUTF8=1
export HUGGINGFACE_HUB_DISABLE_TELEMETRY=1
export HF_HUB_DISABLE_TELEMETRY=1
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

if ! [[ "$HINDSIGHT_API_PORT" =~ ^[0-9]{1,5}$ ]] ||
   ((10#$HINDSIGHT_API_PORT < 1 || 10#$HINDSIGHT_API_PORT > 65535)); then
  echo "HATA: Hindsight portu geçersiz" >&2
  exit 1
fi
export HINDSIGHT_API_PORT="$((10#$HINDSIGHT_API_PORT))"

HINDSIGHT_VENV="${HINDSIGHT_VENV:-$HOME/.local/share/hindsight/venv}"
if [[ "${1:-}" == "--check-config" && "$#" == 1 ]]; then
  exec "$HINDSIGHT_VENV/bin/python" -I -B "$ROOT/memory_api_session.py" --check-config
fi
if [[ "${1:-}" == "--wait-ready" && "$#" == 2 ]]; then
  exec "$HINDSIGHT_VENV/bin/python" -I -B "$ROOT/wait-hindsight.py" "$2" "$HINDSIGHT_API_PORT"
fi
service_mode=false
if [[ "${1:-}" == "--service" && "$#" == 1 ]]; then
  service_mode=true
elif [[ "$#" != 0 ]]; then
  echo "Kullanım: $0 [--check-config | --wait-ready PID | --service]" >&2
  exit 2
fi

STATE_DIR="$HOME/.local/state/hindsight"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
if [[ "$service_mode" == true ]]; then
  log="$STATE_DIR/session-memory-systemd.log"
  if [[ -L "$log" || ( -e "$log" && ! -f "$log" ) ]]; then
    echo "HATA: Hindsight hizmet günlüğü normal dosya değil." >&2
    exit 73
  fi
  touch "$log"
  chmod 600 "$log"
  exec >>"$log" 2>&1
fi
exec 9>"$STATE_DIR/start.lock"
chmod 600 "$STATE_DIR/start.lock"
if ! flock -n 9; then
  echo "HATA: Hindsight başlatma kilidi tutuluyor; çalışan işlemi doğrulayın." >&2
  exit 73
fi

# Sağlıklı veya meşgul eski bir hizmet, no-LLM yapılandırması kanıtı değildir.
# Yeni Python giriş noktası yalnızca boş porta bağlanır; var olan işlemi sonlandırmaz.
cd "$ROOT"
exec "$HINDSIGHT_VENV/bin/python" -I -B "$ROOT/memory_api_session.py" \
  --host "$HINDSIGHT_API_HOST" --port "$HINDSIGHT_API_PORT" --workers 1
