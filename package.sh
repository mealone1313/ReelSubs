#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUTPUT_DIR="${1:-$SCRIPT_DIR/dist}"
OUTPUT_FILE="$OUTPUT_DIR/ReelSubs-linux.tar.gz"

mkdir -p "$OUTPUT_DIR"
tar -C "$SCRIPT_DIR" -czf "$OUTPUT_FILE" \
    --transform='s,^,ReelSubs/,' \
    app.py \
    reelsubs_core.py \
    reelsubs_qt.py \
    standard_pipeline.py \
    icons/reelsubs.png \
    install.sh \
    make-usb-bundle.sh \
    setup-usb.sh \
    launch-usb.sh \
    README-usb.md \
    package.sh \
    requirements.txt \
    requirements-whisperx.txt \
    README.md \
    RESPONSIBLE_AI.md \
    .github/SECURITY.md \
    noise_reduce.py \
    NOISE_REDUCTION.md \
    LICENSE \
    test_app.py \
    test_standard_pipeline.py \
    .gitignore

printf 'Created Linux installer bundle: %s\n' "$OUTPUT_FILE"
