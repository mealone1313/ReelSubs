#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: download-appimage-to-usb.sh [APPIMAGE_URL] [USB_DIRECTORY] [CHECKSUMS_URL]

Download a verified ReelSubs Linux x86-64 AppImage to a writable USB
directory. Set USB_DIRECTORY explicitly, or provide REELSUB_USB_DIR. Without
APPIMAGE_URL, the script resolves the latest published release and rejects
draft or incomplete releases. Direct downloads require CHECKSUMS_URL or
REELSUB_CHECKSUMS_URL.
EOF
}

if [[ $# -gt 3 ]]; then
    usage >&2
    exit 2
fi

APPIMAGE_URL="${1:-${REELSUB_APPIMAGE_URL:-}}"
USB_DIR="${2:-${REELSUB_USB_DIR:-}}"
CHECKSUMS_URL="${3:-${REELSUB_CHECKSUMS_URL:-}}"
RELEASE_TAG="${REELSUB_RELEASE_TAG:-}"
LATEST_API_URL="https://api.github.com/repos/mealone1313/ReelSubs/releases/latest"
API_URL="${REELSUB_RELEASE_API_URL:-$LATEST_API_URL}"

command -v curl >/dev/null 2>&1 || {
    printf 'curl is required to download the AppImage.\n' >&2
    exit 1
}
command -v python3 >/dev/null 2>&1 || {
    printf 'python3 is required to read release metadata and checksums.\n' >&2
    exit 1
}
command -v sha256sum >/dev/null 2>&1 || {
    printf 'sha256sum is required to verify the AppImage.\n' >&2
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
checksums_file="$(mktemp "$USB_DIR/.reelsubs-checksums.XXXXXX")"
partial_file=""
cleanup() {
    rm -f -- "$metadata_file" "$checksums_file"
    if [[ -n "$partial_file" ]]; then
        rm -f -- "$partial_file"
    fi
}
trap cleanup EXIT

asset_name=""
asset_digest=""
if [[ -z "$APPIMAGE_URL" ]]; then
    if [[ -n "$RELEASE_TAG" && -z "${REELSUB_RELEASE_API_URL:-}" ]]; then
        escaped_tag="$(python3 - "$RELEASE_TAG" <<'PY'
import sys
from urllib.parse import quote

print(quote(sys.argv[1], safe=""))
PY
)"
        API_URL="https://api.github.com/repos/mealone1313/ReelSubs/releases/tags/$escaped_tag"
    fi
    http_status="$(
        curl --silent --show-error --location --retry 3 \
            --header "Accept: application/vnd.github+json" \
            --output "$metadata_file" --write-out '%{http_code}' \
            "$API_URL"
    )"
    if [[ "$API_URL" == file://* && "$http_status" == "000" ]]; then
        http_status="200"
    fi
    if [[ "$http_status" != "200" ]]; then
        if [[ "$http_status" == "404" && -n "$RELEASE_TAG" ]]; then
            printf 'Release %s is not publicly available. Draft releases cannot be downloaded unauthenticated.\n' \
                "$RELEASE_TAG" >&2
        else
            printf 'GitHub release metadata request failed with HTTP %s.\n' \
                "$http_status" >&2
        fi
        exit 1
    fi
    if ! parsed_assets="$(
        python3 - "$metadata_file" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    release = json.load(stream)

tag = release.get("tag_name") or "<unknown>"
if release.get("draft"):
    raise SystemExit(
        f"Release {tag} is a draft and cannot be downloaded unauthenticated. "
        "Publish it explicitly only after all assets are ready."
    )
if release.get("prerelease"):
    raise SystemExit(
        f"Release {tag} is a prerelease; select a stable published release "
        "instead."
    )

assets = release.get("assets", [])
expected_names = [
    "SHA256SUMS",
    f"ReelSubs-{tag}-linux-x86_64.AppImage",
    f"ReelSubs-{tag}-macos-arm64.zip",
    f"ReelSubs-{tag}-windows-x86_64.zip",
]
actual_names = sorted(str(item.get("name") or "") for item in assets)
if actual_names != sorted(expected_names):
    raise SystemExit(
        f"Release {tag} is not ready: expected the complete tag-matched "
        "AppImage, desktop archives, and SHA256SUMS asset set."
    )
by_name = {item["name"]: item for item in assets}
appimage = by_name[expected_names[1]]
manifest = by_name["SHA256SUMS"]
print(appimage["name"])
print(appimage["browser_download_url"])
print(appimage.get("digest") or "")
print(manifest["browser_download_url"])
PY
    )"; then
        exit 1
    fi
    mapfile -t asset <<<"$parsed_assets"
    asset_name="${asset[0]:-}"
    APPIMAGE_URL="${asset[1]:-}"
    asset_digest="${asset[2]:-}"
    CHECKSUMS_URL="${asset[3]:-}"
else
    asset_name="${APPIMAGE_URL##*/}"
    asset_name="${asset_name%%\?*}"
fi

if [[ -z "$asset_name" || -z "$APPIMAGE_URL" || -z "$CHECKSUMS_URL" ]]; then
    printf 'An AppImage URL, destination name, and SHA-256 manifest URL are required.\n' >&2
    exit 1
fi
[[ "$asset_name" == ReelSubs-v*-linux-x86_64.AppImage ]] || {
    printf 'Unexpected AppImage asset name: %s\n' "$asset_name" >&2
    exit 1
}

curl --fail --silent --show-error --location --retry 3 \
    --output "$checksums_file" "$CHECKSUMS_URL"
expected_hash="$(
    python3 - "$checksums_file" "$asset_name" <<'PY'
import re
import sys
from pathlib import Path

manifest = Path(sys.argv[1]).read_text(encoding="ascii")
name = sys.argv[2]
matches = []
for line in manifest.splitlines():
    match = re.fullmatch(r"([0-9A-Fa-f]{64}) ([ *])(.+)", line)
    if match and match.group(3) == name:
        matches.append(match.group(1).lower())
if len(matches) != 1:
    raise SystemExit(
        f"SHA256SUMS must contain exactly one entry for {name}."
    )
print(matches[0])
PY
)"
if [[ "$asset_digest" == sha256:* &&
      "${asset_digest#sha256:}" != "$expected_hash" ]]; then
    printf 'GitHub asset digest disagrees with SHA256SUMS.\n' >&2
    exit 1
fi

partial_file="$USB_DIR/$asset_name.part"
destination="$USB_DIR/$asset_name"
rm -f -- "$partial_file"
printf 'Downloading and verifying %s in %s\n' "$asset_name" "$USB_DIR"
curl --fail --silent --show-error --location --retry 3 \
    --output "$partial_file" "$APPIMAGE_URL"
printf '%s  %s\n' "$expected_hash" "$partial_file" |
    sha256sum --check --status || {
        printf 'Checksum verification failed; the AppImage was not installed.\n' >&2
        exit 1
    }

chmod 755 "$partial_file"
mv -f -- "$partial_file" "$destination"
partial_file=""

printf 'AppImage downloaded and verified: %s\n' "$destination"
