#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT_DIR="${1:-$SCRIPT_DIR/dist}"
OUTPUT_FILE="$OUTPUT_DIR/ReelSubs-linux.tar.gz"

mkdir -p "$OUTPUT_DIR"
tar -C "$SCRIPT_DIR" -czf "$OUTPUT_FILE" \
    --transform='s,^,ReelSubs/,' \
    reelsubs_core.py \
    ollama_runtime.py \
    reelsubs_qt.py \
    setup_wizard.py \
    standard_pipeline.py \
    icons/reelsubs.png \
    icons/reelsubs.svg \
    install.sh \
    make-usb-bundle.sh \
    setup-usb.sh \
    launch-usb.sh \
    download-appimage-to-usb.sh \
    README-usb.md \
    package.sh \
    requirements.txt \
    requirements-whisperx.txt \
    pyproject.toml \
    README.md \
    CHANGELOG.md \
    CONTRIBUTING.md \
    SUPPORT.md \
    RESPONSIBLE_AI.md \
    pyproject.toml \
    packaging/AppRun \
    packaging/pre_package.sh \
    packaging/install_torch.py \
    packaging/reelsubs.spec \
    packaging/THIRD_PARTY_NOTICES.md \
    .github/SECURITY.md \
    noise_reduce.py \
    NOISE_REDUCTION.md \
    LICENSE \
    test_app.py \
    test_standard_pipeline.py \
    test_ollama_runtime.py \
    .gitignore

printf 'Created Linux installer bundle: %s\n' "$OUTPUT_FILE"
