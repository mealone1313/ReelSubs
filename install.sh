#!/usr/bin/env bash
set -euo pipefail

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

PROJECT_DIR="${HOME}/ReelSubs"
TOKEN_DIR="${HOME}/.config/ReelSubs"
TOKEN_FILE="${TOKEN_DIR}/huggingface_token"
MODEL_ACCESS_FILE="${TOKEN_DIR}/model_access_accepted"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

preflight() {
    if ! command -v dnf >/dev/null 2>&1; then
        if [[ "${REELSUB_INSTALL_SKIP_DISTRO_CHECK:-}" == "1" ]]; then
            printf '%s\n' "Preflight note: skipping dnf distro check (REELSUB_INSTALL_SKIP_DISTRO_CHECK=1)."
        else
            fail "This installer requires Fedora or another dnf-based distribution."
        fi
    fi
    if ! command -v sudo >/dev/null 2>&1; then
        if [[ "${REELSUB_INSTALL_SKIP_DISTRO_CHECK:-}" == "1" ]]; then
            printf '%s\n' "Preflight note: skipping sudo requirement (REELSUB_INSTALL_SKIP_DISTRO_CHECK=1)."
        else
            fail "sudo is required to install system packages."
        fi
    fi
    command -v python3 >/dev/null 2>&1 ||
        fail "python3 is required before installation can continue."
    python3 -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' ||
        fail "ReelSubs requires Python 3.11 or newer."

    local required_files=(
        reelsubs_core.py
        reelsubs_qt.py
        setup_wizard.py
        ollama_runtime.py
        standard_pipeline.py
        requirements.txt
        requirements-whisperx.txt
        pyproject.toml
        packaging/install_torch.py
        icons/reelsubs.png
        README.md
        CHANGELOG.md
        SUPPORT.md
        LICENSE
        RESPONSIBLE_AI.md
        packaging/THIRD_PARTY_NOTICES.md
    )
    for relative_path in "${required_files[@]}"; do
        [[ -f "$SCRIPT_DIR/$relative_path" ]] ||
            fail "Missing required installer asset: $SCRIPT_DIR/$relative_path"
    done
}

if [[ "${1:-}" == "--preflight" ]]; then
    preflight
    printf 'Installer preflight checks passed.\n'
    exit 0
fi

preflight

sudo dnf install -y \
    ffmpeg \
    python3 \
    python3-pip \
    python3-devel \
    gcc \
    gcc-c++ \
    cmake \
    make

mkdir -p "$PROJECT_DIR"
cp "$SCRIPT_DIR/ollama_runtime.py" "$SCRIPT_DIR/reelsubs_core.py" "$SCRIPT_DIR/reelsubs_qt.py" \
    "$SCRIPT_DIR/setup_wizard.py" "$SCRIPT_DIR/standard_pipeline.py" \
    "$SCRIPT_DIR/requirements.txt" "$SCRIPT_DIR/requirements-whisperx.txt" \
    "$SCRIPT_DIR/pyproject.toml" \
    "$SCRIPT_DIR/README.md" "$SCRIPT_DIR/CHANGELOG.md" \
    "$SCRIPT_DIR/SUPPORT.md" "$SCRIPT_DIR/LICENSE" \
    "$SCRIPT_DIR/RESPONSIBLE_AI.md" \
    "$PROJECT_DIR/"
install -d -m 755 "$PROJECT_DIR/packaging"
install -m 644 "$SCRIPT_DIR/packaging/install_torch.py" \
    "$PROJECT_DIR/packaging/install_torch.py"
install -m 644 "$SCRIPT_DIR/packaging/THIRD_PARTY_NOTICES.md" \
    "$PROJECT_DIR/packaging/THIRD_PARTY_NOTICES.md"
install -d -m 755 "$PROJECT_DIR/icons"
install -m 644 "$SCRIPT_DIR/icons/reelsubs.png" "$PROJECT_DIR/icons/reelsubs.png"

cd "$PROJECT_DIR"
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip setuptools wheel
python packaging/install_torch.py
python -m pip install -r requirements.txt
python -m pip check
python3 -m venv "$PROJECT_DIR/whisperx-venv"
"$PROJECT_DIR/whisperx-venv/bin/python" "$PROJECT_DIR/packaging/install_torch.py" \
    --project-file "$PROJECT_DIR/pyproject.toml"
"$PROJECT_DIR/whisperx-venv/bin/python" -m pip install -r "$PROJECT_DIR/requirements-whisperx.txt"
"$PROJECT_DIR/whisperx-venv/bin/python" -m pip check

mkdir -p input output cache

cat > "$PROJECT_DIR/launch.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
cd "$PROJECT_DIR"
export REELSUB_WHISPERX="$PROJECT_DIR/whisperx-venv/bin/whisperx"
export REELSUB_SETUP_WIZARD=1
export TORCH_HOME="\${TORCH_HOME:-$HOME/.cache/torch}"
"$PROJECT_DIR/venv/bin/python" "$PROJECT_DIR/reelsubs_qt.py" "\$@"
EOF
chmod 755 "$PROJECT_DIR/launch.sh"

APPLICATIONS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
install -d -m 755 "$APPLICATIONS_DIR"
python3 - "$PROJECT_DIR/launch.sh" "$PROJECT_DIR/icons/reelsubs.png" "$APPLICATIONS_DIR/reelsubs.desktop" <<'PY'
import sys
from pathlib import Path


def quote_exec_arg(argument: str) -> str:
    escaped = (
        argument.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
        .replace("%", "%%")
    )
    return f'"{escaped}"'


def desktop_string(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )


launcher, icon, desktop_file = map(Path, sys.argv[1:])
desktop_file.write_text(
    "[Desktop Entry]\n"
    "Type=Application\n"
    "Name=ReelSubs\n"
    "Comment=Transcribe media and create speaker-labeled subtitles\n"
    f"Exec={quote_exec_arg(str(launcher))}\n"
    f"Icon={desktop_string(str(icon))}\n"
    "Terminal=false\n"
    "Categories=AudioVideo;Video;\n",
    encoding="utf-8",
)
PY

cat <<EOF
Before configuring your token, sign in to Hugging Face and accept the access
conditions for both models:
  https://huggingface.co/pyannote/speaker-diarization-3.1
  https://huggingface.co/pyannote/segmentation-3.0

The installer cannot accept these conditions for you. The token must belong to
an account that has been granted access to the model.

EOF

read -r -p "Have you accepted both model conditions on Hugging Face? [y/N] " MODEL_ACCEPTED
if [[ "$MODEL_ACCEPTED" =~ ^[Yy]$ ]]; then
    install -d -m 700 "$TOKEN_DIR"
    (umask 077; printf 'accepted\n' > "$MODEL_ACCESS_FILE")
    chmod 600 "$MODEL_ACCESS_FILE"
    MODEL_ACCESS_STATUS="Model access acceptance recorded locally."
else
    if [[ -e "$MODEL_ACCESS_FILE" ]]; then
        rm -- "$MODEL_ACCESS_FILE"
    fi
    MODEL_ACCESS_STATUS="Model access acceptance not recorded; confirm it in the app after accepting on Hugging Face."
fi

printf "Hugging Face access token (press Enter to configure it later): "
if ! read -r -s HF_TOKEN; then
    printf "\nUnable to read the Hugging Face token.\n" >&2
    exit 1
fi
printf "\n"

if [[ -n "$HF_TOKEN" ]]; then
    install -d -m 700 "$TOKEN_DIR"
    (umask 077; printf '%s\n' "$HF_TOKEN" > "$TOKEN_FILE")
    chmod 600 "$TOKEN_FILE"
    unset HF_TOKEN
    TOKEN_STATUS="Saved the token in $TOKEN_FILE with owner-only permissions."
else
    TOKEN_STATUS="No token saved; enter one in the app when you use diarization."
fi

cat <<EOF

Installation complete.

Project: $PROJECT_DIR
$MODEL_ACCESS_STATUS
$TOKEN_STATUS
Launch from the desktop applications menu or run:
  "$PROJECT_DIR/launch.sh"

EOF
