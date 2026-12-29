#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: download-appimage-to-usb.sh [APPIMAGE_URL] [USB_DIRECTORY]

Download the latest ReelSubs x86-64 AppImage release to a writable USB
directory. Set USB_DIRECTORY explicitly, or provide REELSUB_USB_DIR. If
APPIMAGE_URL is supplied, download that exact file instead.
EOF
}

if [[ $# -gt 2 ]]; then
    usage >&2
    exit 2
fi

APPIMAGE_URL="${1:-${REELSUB_APPIMAGE_URL:-}}"
USB_DIR="${2:-${REELSUB_USB_DIR:-}}"
API_URL="https://api.github.com/repos/mealone1313/ReelSubs/releases/latest"

command -v curl >/dev/null 2>&1 || {
    printf 'curl is required to download the AppImage.\n' >&2
    exit 1
}
command -v python3 >/dev/null 2>&1 || {
    printf 'python3 is required to read GitHub release metadata.\n' >&2
    exit 1
}
[[ -n "$USB_DIR" ]] || {
    usage >&2
    printf '\nSet USB_DIRECTORY or REELSUB_USB_DIR to the destination directory.\n' >&2
    exit 2
}
[[ -d "$USB_DIR" ]] || {
    printf 'USB directory does not exist: %s\n' "$USB_DIR" >&2
    exit 1
}
[[ -w "$USB_DIR" ]] || {
    printf 'USB directory is not writable: %s\n' "$USB_DIR" >&2
    exit 1
}

metadata_file="$(mktemp "$USB_DIR/.reelsubs-release.XXXXXX")"
partial_file=""
cleanup() {
    rm -f -- "$metadata_file"
    if [[ -n "$partial_file" ]]; then
        rm -f -- "$partial_file"
    fi
}
trap cleanup EXIT

asset_name=""
asset_digest=""
if [[ -z "$APPIMAGE_URL" ]]; then
    curl --fail --silent --show-error --location --retry 3 \
        --header "Accept: application/vnd.github+json" \
        "$API_URL" --output "$metadata_file"
    mapfile -t asset < <(
        python3 - "$metadata_file" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    release = json.load(stream)

matches = [
    item
    for item in release.get("assets", [])
    if item.get("name", "").lower().endswith("x86_64.appimage")
]
if len(matches) != 1:
    raise SystemExit(
        "The latest GitHub release must contain exactly one x86_64 AppImage."
    )
asset = matches[0]
print(asset["name"])
print(asset["browser_download_url"])
print(asset.get("digest") or "")
PY
    )
    asset_name="${asset[0]:-}"
    APPIMAGE_URL="${asset[1]:-}"
    asset_digest="${asset[2]:-}"
else
    asset_name="${APPIMAGE_URL##*/}"
    asset_name="${asset_name%%\?*}"
fi

if [[ -z "$asset_name" || -z "$APPIMAGE_URL" ]]; then
    printf 'Could not determine the AppImage download name and URL.\n' >&2
    exit 1
fi

partial_file="$USB_DIR/$asset_name.part"
destination="$USB_DIR/$asset_name"
rm -f -- "$partial_file"
printf 'Downloading %s to %s\n' "$asset_name" "$USB_DIR"
curl --fail --location --retry 3 --output "$partial_file" "$APPIMAGE_URL"

if [[ "$asset_digest" == sha256:* ]]; then
    printf '%s  %s\n' "${asset_digest#sha256:}" "$partial_file" |
        sha256sum --check --status
fi

chmod 755 "$partial_file"
mv -f -- "$partial_file" "$destination"
partial_file=""

printf 'AppImage downloaded successfully: %s\n' "$destination"
