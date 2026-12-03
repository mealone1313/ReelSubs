#!/usr/bin/env python3
"""Create a noise-reduced WAV from an audio or video file using FFmpeg."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

PRESETS = {"light": 6, "medium": 12, "strong": 20}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Reduce steady background noise in the first audio stream and save a new WAV.",
        epilog="Listen to both versions: strong filtering can remove or distort speech. "
               "Music, other voices, and sudden sounds may not be removed.",
    )
    parser.add_argument("input", type=Path, help="input audio or video")
    parser.add_argument("output", type=Path, help="new .wav file (never overwritten)")
    parser.add_argument("--strength", choices=PRESETS, default="strong",
                        help="noise reduction strength (default: strong)")
    args = parser.parse_args(argv)
    if not args.input.is_file():
        parser.error(f"input file not found: {args.input}")
    if args.output.suffix.lower() != ".wav":
        parser.error("output must have a .wav extension")
    if args.input.resolve() == args.output.resolve():
        parser.error("input and output must be different files")
    if args.output.exists() or args.output.is_symlink():
        parser.error(f"output already exists: {args.output}")
    if not args.output.parent.is_dir():
        parser.error(f"output directory does not exist: {args.output.parent}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.error("ffmpeg was not found on PATH")
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
        "-i", str(args.input.resolve()), "-map", "0:a:0", "-vn",
        "-af", f"afftdn=nr={PRESETS[args.strength]}:tn=1",
        "-c:a", "pcm_s16le", str(args.output.resolve()),
    ]
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError:
        print("Noise reduction failed. FFmpeg's error is shown above; a partial "
              "output may remain. The input was not changed.", file=sys.stderr)
        return 1
    print(f"Saved noise-reduced WAV: {args.output}")
    print("Review against the original before using it for transcription.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
