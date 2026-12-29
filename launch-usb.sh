#!/usr/bin/env bash
set -euo pipefail

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

USB_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_VERSION="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || true)"

[[ -n "$PYTHON_VERSION" ]] ||
    fail "python3 is required to launch ReelSubs USB mode."
python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' ||
    fail "ReelSubs requires Python 3.11 or newer."

VENV_DIR="$USB_DIR/venv-linux-$(uname -m)-py${PYTHON_VERSION}"
WHISPERX_BIN="$USB_DIR/whisperx-$(uname -m)-py${PYTHON_VERSION}/bin/whisperx"

preflight() {
    [[ -x "$USB_DIR/setup-usb.sh" ]] ||
        fail "Missing setup script: $USB_DIR/setup-usb.sh"
    [[ -f "$USB_DIR/reelsubs_qt.py" ]] ||
        fail "Missing application entry point: $USB_DIR/reelsubs_qt.py"
    [[ -f "$USB_DIR/reelsubs_core.py" ]] ||
        fail "Missing shared application module: $USB_DIR/reelsubs_core.py"
    [[ -f "$USB_DIR/setup_wizard.py" ]] ||
        fail "Missing setup wizard: $USB_DIR/setup_wizard.py"
    [[ -f "$USB_DIR/ollama_runtime.py" ]] ||
        fail "Missing Ollama runtime manager: $USB_DIR/ollama_runtime.py"
}

if [[ "${1:-}" == "--preflight" ]]; then
    preflight
    "$USB_DIR/setup-usb.sh" --preflight
    printf 'USB launcher preflight checks passed.\n'
    exit 0
fi

preflight

if [[ ! -x "$VENV_DIR/bin/python" || ! -x "$WHISPERX_BIN" ]] ||
    ! "$VENV_DIR/bin/python" -c "import zstandard" >/dev/null 2>&1; then
    "$USB_DIR/setup-usb.sh"
fi

export REELSUB_CONFIG_DIR="$USB_DIR/data/config"
export REELSUB_WHISPERX="$WHISPERX_BIN"
export REELSUB_SETUP_WIZARD=1
export XDG_CACHE_HOME="$USB_DIR/data/cache"
export HF_HOME="$USB_DIR/data/cache/huggingface"
export TORCH_HOME="$USB_DIR/data/cache/torch"
export TMPDIR="$USB_DIR/data/tmp"
mkdir -p "$HF_HOME" "$TORCH_HOME" "$TMPDIR" "$REELSUB_CONFIG_DIR"

exec "$VENV_DIR/bin/python" "$USB_DIR/reelsubs_qt.py" "$@"
