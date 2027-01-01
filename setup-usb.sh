#!/usr/bin/env bash
set -euo pipefail

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

USB_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"

preflight() {
    [[ "$(uname -s)" == "Linux" ]] ||
        fail "ReelSubs USB currently supports Linux only."
    command -v "$PYTHON" >/dev/null 2>&1 ||
        fail "Python 3 was not found. Install Python 3 and try again."
    "$PYTHON" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' ||
        fail "ReelSubs requires Python 3.11 or newer."
    command -v ffmpeg >/dev/null 2>&1 ||
        fail "FFmpeg is missing. Install it with your Linux distribution's package manager."
    [[ -f "$USB_DIR/requirements.txt" ]] ||
        fail "Missing requirements file: $USB_DIR/requirements.txt"
    [[ -f "$USB_DIR/requirements-whisperx.txt" ]] ||
        fail "Missing requirements file: $USB_DIR/requirements-whisperx.txt"
    [[ -f "$USB_DIR/pyproject.toml" ]] ||
        fail "Missing project metadata: $USB_DIR/pyproject.toml"
    [[ -f "$USB_DIR/packaging/install_torch.py" ]] ||
        fail "Missing Torch installer: $USB_DIR/packaging/install_torch.py"
    [[ -f "$USB_DIR/setup_wizard.py" ]] ||
        fail "Missing setup wizard: $USB_DIR/setup_wizard.py"
    [[ -f "$USB_DIR/ollama_runtime.py" ]] ||
        fail "Missing Ollama runtime manager: $USB_DIR/ollama_runtime.py"
}

if [[ "${1:-}" == "--preflight" ]]; then
    preflight
    printf 'USB setup preflight checks passed.\n'
    exit 0
fi

preflight

PYTHON_VERSION="$("$PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
VENV_DIR="$USB_DIR/venv-$(uname -s | tr '[:upper:]' '[:lower:]')-$(uname -m)-py${PYTHON_VERSION}"

mkdir -p "$USB_DIR/data/cache/huggingface" "$USB_DIR/data/cache/torch" \
    "$USB_DIR/data/config" "$USB_DIR/data/input" "$USB_DIR/data/output" \
    "$USB_DIR/data/tmp"

if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    "$PYTHON" -m venv "$VENV_DIR"
    "$VENV_DIR/bin/python" -m pip install --upgrade pip setuptools wheel
fi
"$VENV_DIR/bin/python" "$USB_DIR/packaging/install_torch.py"
"$VENV_DIR/bin/python" -m pip install -r "$USB_DIR/requirements.txt"
"$VENV_DIR/bin/python" -m pip check

WHISPERX_VENV="$USB_DIR/whisperx-$(uname -m)-py${PYTHON_VERSION}"
if [[ ! -x "$WHISPERX_VENV/bin/whisperx" ]]; then
    "$PYTHON" -m venv "$WHISPERX_VENV"
fi
"$WHISPERX_VENV/bin/python" "$USB_DIR/packaging/install_torch.py"
"$WHISPERX_VENV/bin/python" -m pip install -r "$USB_DIR/requirements-whisperx.txt"
"$WHISPERX_VENV/bin/python" -m pip check

printf 'Setup complete for Python %s.\nLaunch with:\n  "%s/launch-usb.sh"\n' \
    "$PYTHON_VERSION" "$USB_DIR"
