#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
USB_DIR="${1:-$SCRIPT_DIR/ReelSub USB}"

mkdir -p "$USB_DIR/icons" "$USB_DIR/packaging" \
    "$USB_DIR/data/cache" "$USB_DIR/data/config" \
    "$USB_DIR/data/input" "$USB_DIR/data/output" "$USB_DIR/data/tmp"
cp "$SCRIPT_DIR/reelsubs_core.py" "$SCRIPT_DIR/reelsubs_qt.py" \
    "$SCRIPT_DIR/setup_wizard.py" "$SCRIPT_DIR/ollama_runtime.py" \
    "$SCRIPT_DIR/standard_pipeline.py" \
    "$SCRIPT_DIR/requirements.txt" "$SCRIPT_DIR/requirements-whisperx.txt" \
    "$SCRIPT_DIR/pyproject.toml" \
    "$USB_DIR/"
cp "$SCRIPT_DIR/icons/reelsubs.png" "$USB_DIR/icons/reelsubs.png"
cp "$SCRIPT_DIR/setup-usb.sh" "$SCRIPT_DIR/launch-usb.sh" "$USB_DIR/"
cp "$SCRIPT_DIR/README-usb.md" "$USB_DIR/README.md"
cp "$SCRIPT_DIR/RESPONSIBLE_AI.md" "$USB_DIR/RESPONSIBLE_AI.md"
cp "$SCRIPT_DIR/LICENSE" "$USB_DIR/LICENSE"
cp "$SCRIPT_DIR/packaging/THIRD_PARTY_NOTICES.md" \
    "$USB_DIR/packaging/THIRD_PARTY_NOTICES.md"
cp "$SCRIPT_DIR/packaging/install_torch.py" \
    "$USB_DIR/packaging/install_torch.py"
chmod 755 "$USB_DIR/setup-usb.sh" "$USB_DIR/launch-usb.sh"

printf 'Created/refreshed USB folder: %s\n' "$USB_DIR"
