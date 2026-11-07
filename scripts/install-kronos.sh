#!/usr/bin/env bash
#
# Installs Kronos (https://github.com/shiyu-coder/Kronos), the foundation model
# for financial candlestick (OHLCV) forecasting, into its own Python venv.
#
# Usage:
#   ./scripts/install-kronos.sh [--test]
#
#   --test   Also run Kronos's regression tests (downloads ~110 MB of weights
#            from Hugging Face and checks predictions against reference output).
#
# Env vars:
#   KRONOS_DIR       Where to clone Kronos (default: $HOME/Kronos)
#   KRONOS_REF       Git commit/branch to check out (default: pinned commit below)
#   KRONOS_PYTHON    Python version for the venv (default: 3.12)
#   TORCH_INDEX_URL  Optional extra index for torch, e.g.
#                    https://download.pytorch.org/whl/cpu for a ~1 GB CPU-only
#                    build instead of the ~5 GB CUDA build from PyPI.
#
# Notes:
#   - Python 3.12, not 3.13: Kronos pins pandas==2.2.2, which has no 3.13 wheels.
#   - Weights live on Hugging Face. A network-restricted environment needs
#     huggingface.co and its CDN (us.aws.cdn.hf.co) allowed.
#   - HF_HUB_DISABLE_XET=1 makes huggingface_hub download over plain HTTPS
#     instead of the Xet protocol, which needs extra hosts (cas-server.xethub.hf.co).

set -euo pipefail

KRONOS_REPO="https://github.com/shiyu-coder/Kronos.git"
KRONOS_DIR="${KRONOS_DIR:-${HOME}/Kronos}"
KRONOS_REF="${KRONOS_REF:-67b630e67f6a18c9e9be918d9b4337c960db1e9a}"
KRONOS_PYTHON="${KRONOS_PYTHON:-3.12}"
VENV_DIR="${KRONOS_DIR}/.venv"
RUN_TESTS=0

for arg in "$@"; do
  case "$arg" in
    --test) RUN_TESTS=1 ;;
    -h|--help) awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

log() { printf '[install-kronos] %s\n' "$1"; }

command -v git >/dev/null 2>&1 || { log "Missing required command: git"; exit 1; }

# --- Clone / update source ---
if [ -d "${KRONOS_DIR}/.git" ]; then
  log "Updating existing checkout in ${KRONOS_DIR}"
  git -C "${KRONOS_DIR}" fetch --quiet origin
else
  log "Cloning ${KRONOS_REPO} into ${KRONOS_DIR}"
  git clone --quiet "${KRONOS_REPO}" "${KRONOS_DIR}"
fi
git -C "${KRONOS_DIR}" -c advice.detachedHead=false checkout --quiet "${KRONOS_REF}"
log "Checked out $(git -C "${KRONOS_DIR}" rev-parse --short HEAD)"

# --- Create venv and install dependencies ---
torch_args=()
[ -n "${TORCH_INDEX_URL:-}" ] && torch_args=(--extra-index-url "${TORCH_INDEX_URL}")

if command -v uv >/dev/null 2>&1; then
  log "Creating Python ${KRONOS_PYTHON} venv with uv"
  uv venv --quiet --allow-existing --python "${KRONOS_PYTHON}" "${VENV_DIR}"
  VIRTUAL_ENV="${VENV_DIR}" uv pip install --quiet ${torch_args[@]+"${torch_args[@]}"} \
    -r "${KRONOS_DIR}/requirements.txt" pytest
else
  py="python${KRONOS_PYTHON}"
  command -v "$py" >/dev/null 2>&1 || {
    log "Need uv or ${py} on PATH (Kronos's pinned pandas has no Python 3.13 wheels)"
    exit 1
  }
  log "Creating Python ${KRONOS_PYTHON} venv with ${py}"
  "$py" -m venv "${VENV_DIR}"
  "${VENV_DIR}/bin/pip" install --quiet --upgrade pip
  "${VENV_DIR}/bin/pip" install --quiet ${torch_args[@]+"${torch_args[@]}"} \
    -r "${KRONOS_DIR}/requirements.txt" pytest
fi

# --- Sanity check ---
(cd "${KRONOS_DIR}" && "${VENV_DIR}/bin/python" -c \
  "import torch; from model import Kronos, KronosTokenizer, KronosPredictor; \
print(f'[install-kronos] torch {torch.__version__}, CUDA available: {torch.cuda.is_available()}')")

if [ "${RUN_TESTS}" -eq 1 ]; then
  log "Running regression tests (downloads weights from Hugging Face)"
  (cd "${KRONOS_DIR}" && HF_HUB_DISABLE_XET=1 "${VENV_DIR}/bin/python" -m pytest tests/ -q -p no:cacheprovider -W ignore)
fi

cat <<EOF
[install-kronos] Done. Forecast a ticker with Yahoo Finance data:

  ${VENV_DIR}/bin/python scripts/kronos_forecast.py BTC-USD --backtest
  ${VENV_DIR}/bin/python scripts/kronos_forecast.py BTC-USD

Or use Kronos from your own Python code:

  cd ${KRONOS_DIR} && source .venv/bin/activate && export HF_HUB_DISABLE_XET=1
  python -c "from model import Kronos, KronosTokenizer, KronosPredictor"
EOF
