#!/usr/bin/env bash
set -euo pipefail

: "${APPDIR:?AppImage build did not set APPDIR}"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
TEMP_DIR="$(mktemp -d)"
trap 'rm -rf -- "$TEMP_DIR"' EXIT

rm -rf -- "$APPDIR/python/lib/python3.12/site-packages/PySide6/scripts"

FFMPEG_ARCHIVE="ffmpeg-n8.1.4-45-gf8dfad3613-linux64-lgpl-8.1.tar.xz"
FFMPEG_URL="https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-12-24-14-01/$FFMPEG_ARCHIVE"
FFMPEG_SHA256="6a8935c5cd57578ea89c78b0ba8a51ce381ccc25a91c86555c27fe042a9490c5"
curl --fail --location --retry 3 "$FFMPEG_URL" --output "$TEMP_DIR/$FFMPEG_ARCHIVE"
printf '%s  %s\n' "$FFMPEG_SHA256" "$TEMP_DIR/$FFMPEG_ARCHIVE" |
    sha256sum --check --status
mkdir "$TEMP_DIR/ffmpeg"
tar -xJf "$TEMP_DIR/$FFMPEG_ARCHIVE" -C "$TEMP_DIR/ffmpeg"
FFMPEG_BIN="$(find "$TEMP_DIR/ffmpeg" -type f -path '*/bin/ffmpeg' -print -quit)"
FFPROBE_BIN="$(find "$TEMP_DIR/ffmpeg" -type f -path '*/bin/ffprobe' -print -quit)"
[[ -n "$FFMPEG_BIN" && -n "$FFPROBE_BIN" ]] || {
    printf 'Pinned FFmpeg archive did not contain ffmpeg and ffprobe.\n' >&2
    exit 1
}

install -d -m 755 "$APPDIR/usr/bin" "$APPDIR/usr/share/licenses/ReelSubs/ffmpeg"
install -m 755 "$FFMPEG_BIN" "$APPDIR/usr/bin/ffmpeg"
install -m 755 "$FFPROBE_BIN" "$APPDIR/usr/bin/ffprobe"
while IFS= read -r -d '' license_file; do
    relative_path="${license_file#"$TEMP_DIR/ffmpeg/"}"
    install -D -m 644 "$license_file" \
        "$APPDIR/usr/share/licenses/ReelSubs/ffmpeg/$relative_path"
done < <(
    find "$TEMP_DIR/ffmpeg" -maxdepth 3 -type f \
        \( -iname 'license*' -o -iname 'copying*' -o -iname 'readme*' \) \
        -print0
)
cp "$PROJECT_DIR/packaging/THIRD_PARTY_NOTICES.md" \
    "$APPDIR/usr/share/licenses/ReelSubs/THIRD_PARTY_NOTICES.md"
install -D -m 644 "$PROJECT_DIR/LICENSE" \
    "$APPDIR/usr/share/licenses/ReelSubs/LICENSE"
install -D -m 644 "$PROJECT_DIR/RESPONSIBLE_AI.md" \
    "$APPDIR/usr/share/licenses/ReelSubs/RESPONSIBLE_AI.md"
