#!/usr/bin/env bash
# Yerel Hindsight API sunucusunu tekil kilit (flock) ile başlatma şablonu.
# Kullanmak için `start-hindsight.sh` olarak kopyalayıp kendi LLM sağlayıcınıza göre düzenleyin.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${HINDSIGHT_ENV_FILE:-$HOME/.config/hindsight/env}"

if [[ -f "$ENV_FILE" ]]; then
  mode="$(stat -c '%a' "$ENV_FILE")"
  if [[ "$mode" != "600" && "$mode" != "400" ]]; then
    echo "HATA: $ENV_FILE izinleri 600 veya 400 olmalı (bulunan: $mode)" >&2
    exit 1
  fi
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

if [[ -z "${HINDSIGHT_API_LLM_API_KEY:-}" ]]; then
  echo "HATA: HINDSIGHT_API_LLM_API_KEY eksik. $ENV_FILE içine ekleyin veya ortam değişkeni olarak dışa aktarın." >&2
  exit 1
fi

export HINDSIGHT_API_LLM_PROVIDER="${HINDSIGHT_API_LLM_PROVIDER:-openai}"
export HINDSIGHT_API_LLM_BASE_URL="${HINDSIGHT_API_LLM_BASE_URL:-https://api.openai.com/v1}"
export HINDSIGHT_API_LLM_MODEL="${HINDSIGHT_API_LLM_MODEL:-gpt-4o-mini}"
export HINDSIGHT_API_EMBEDDINGS_PROVIDER="${HINDSIGHT_API_EMBEDDINGS_PROVIDER:-onnx}"
export HINDSIGHT_API_EMBEDDINGS_ONNX_MODEL_ID="${HINDSIGHT_API_EMBEDDINGS_ONNX_MODEL_ID:-intfloat/multilingual-e5-small}"
export HINDSIGHT_API_RERANKER_PROVIDER="${HINDSIGHT_API_RERANKER_PROVIDER:-onnx}"
export HINDSIGHT_API_HOST="${HINDSIGHT_API_HOST:-127.0.0.1}"
export HINDSIGHT_API_PORT="${HINDSIGHT_API_PORT:-8888}"
export PYTHONUTF8='1'

STATE_DIR="$HOME/.local/state/hindsight"
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
exec 9>"$STATE_DIR/start.lock"
flock -n 9 || exit 0

if curl -fsS --max-time 1 "http://${HINDSIGHT_API_HOST}:${HINDSIGHT_API_PORT}/health" >/dev/null 2>&1; then
  exit 0
fi

# Kendi yerel Hindsight Python sanal ortamınızın yolunu belirtin:
HINDSIGHT_VENV="${HINDSIGHT_VENV:-$HOME/.local/share/hindsight/venv}"
HINDSIGHT_API_SCRIPT="${HINDSIGHT_API_SCRIPT:-$HOME/.local/share/hindsight/memory_api.py}"

cd "$ROOT"
exec "$HINDSIGHT_VENV/bin/python" -I -B "$HINDSIGHT_API_SCRIPT" \
  --host "$HINDSIGHT_API_HOST" \
  --port "$HINDSIGHT_API_PORT"
