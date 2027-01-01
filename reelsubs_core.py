#!/usr/bin/env python3
"""Shared ReelSubs processing, subtitle, and configuration helpers."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import json
import uuid
import urllib.request
import wave
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import ollama_runtime

__version__ = "1.2.0"

SRT_TIMESTAMP_PATTERN = re.compile(
    r"^\d{2}:\d{2}:\d{2},\d{3}\s-->\s\d{2}:\d{2}:\d{2},\d{3}$"
)
MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
}
OLLAMA_MODEL = ollama_runtime.OLLAMA_MODEL
DIAGNOSTIC_MAX_AGE = timedelta(days=30)
DIAGNOSTIC_MAX_BUNDLES = 20
DIAGNOSTIC_MAX_TOTAL_BYTES = 10 * 1024 * 1024
DIAGNOSTIC_MAX_FILE_BYTES = 256 * 1024

LIGHT_COLORS = {
    "background": "#0D0F12",
    "panel": "#20252C",
    "panel_accent": "#2A313A",
    "sidebar": "#15181D",
    "selection": "#253648",
    "field": "#0D0F12",
    "text": "#F5F7FA",
    "text_on_accent": "#F5F7FA",
    "muted": "#9AA4B2",
    "terracotta": "#D4AF37",
    "primary": "#C62828",
    "primary_hover": "#A92323",
    "accent": "#4FC3F7",
    "amber": "#D4AF37",
    "border": "#343B45",
    "disabled": "#9AA4B2",
}

DARK_COLORS = {
    "background": "#000510",
    "panel": "#1F1F2E",
    "panel_accent": "#00BFFF",
    "sidebar": "#1F1F2E",
    "selection": "#00BFFF",
    "field": "#0B1020",
    "text": "#ADD8E6",
    "text_on_accent": "#000510",
    "muted": "#85AAB7",
    "terracotta": "#00FFFF",
    "primary": "#00FFFF",
    "primary_hover": "#FF1493",
    "accent": "#00FFFF",
    "amber": "#FF1493",
    "border": "#3B4561",
    "disabled": "#61717C",
}


def process_group_kwargs() -> dict[str, Any]:
    if os.name == "posix":
        return {"start_new_session": True}
    if os.name == "nt":
        return {
            "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        }
    return {}


def terminate_process_group(
    process: subprocess.Popen[Any], *, timeout: float = 5
) -> None:
    group_id = process.pid
    if os.name == "posix":
        def group_exists() -> bool:
            try:
                os.killpg(group_id, 0)
                return True
            except ProcessLookupError:
                return False

        try:
            os.killpg(group_id, signal.SIGTERM)
        except ProcessLookupError:
            pass
    elif os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill:
            subprocess.run(
                [taskkill, "/PID", str(process.pid), "/T"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            process.terminate()
    else:
        process.terminate()

    if os.name == "posix":
        deadline = time.monotonic() + timeout
        while process.poll() is None or group_exists():
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        process.poll()
        if not group_exists():
            try:
                process.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                pass
            return
        try:
            os.killpg(group_id, signal.SIGKILL)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + max(timeout, 1)
        while process.poll() is None or group_exists():
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        try:
            process.wait(timeout=0.1)
        except subprocess.TimeoutExpired:
            pass
        return
    elif os.name == "nt":
        taskkill = shutil.which("taskkill")
        if taskkill:
            subprocess.run(
                [taskkill, "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            process.kill()
    else:
        process.kill()
    process.wait(timeout=timeout)


def diagnostics_directory(config: Path | None = None) -> Path:
    return (config or config_directory()) / "diagnostics"


def redact_diagnostic_text(
    value: Any,
    *,
    limit: int | None = None,
    private_paths: tuple[Path | str, ...] = (),
) -> str:
    text = str(value)
    for private_path in sorted(
        (str(path).strip() for path in private_paths),
        key=len,
        reverse=True,
    ):
        if private_path:
            text = text.replace(private_path, "<private-path>")
    home = str(Path.home())
    if home:
        text = text.replace(home, "<private-path>")
    text = re.sub(
        r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+",
        "Bearer [redacted]",
        text,
    )
    credential_key = (
        r"[A-Za-z0-9_.-]*(?:token|api[-_]?key|password|secret|authorization)"
    )
    text = re.sub(
        rf"(?i)([\"']?{credential_key}[\"']?\s*[:=]\s*)([\"'])(.*?)(\2)",
        lambda match: (
            f"{match.group(1)}{match.group(2)}[redacted]{match.group(4)}"
        ),
        text,
    )
    text = re.sub(
        rf"(?i)(\b{credential_key}\s*[=:]\s*)[^\s,;}}\]\"']+",
        r"\1[redacted]",
        text,
    )
    text = re.sub(r"\bhf_[A-Za-z0-9_-]{8,}\b", "[redacted-hf-token]", text)
    text = re.sub(
        r"(?i)(https?://)[^/\s:@]+:[^@\s/]+@",
        r"\1[redacted]@",
        text,
    )
    text = re.sub(
        r"(?i)([\"'])((?:[A-Za-z]:[\\/]|/(?:home|Users|mnt|media|run/media|Volumes)/)"
        r".*?)\1",
        lambda match: f"{match.group(1)}<private-path>{match.group(1)}",
        text,
    )
    text = re.sub(
        r"(?i)(?:/(?:home|Users|mnt|media|run/media|Volumes)/)[^\n]+",
        "<private-path>",
        text,
    )
    text = re.sub(
        r"(?i)[A-Z]:\\[^\r\n]+",
        "<private-path>",
        text,
    )
    text = re.sub(r"/tmp/[^\r\n]+", "<temporary-path>", text)
    text = re.sub(
        r"(?im)^.*\bTranscript\s*:\s.*$",
        "[transcript omitted]",
        text,
    )
    if limit is not None:
        text = text[-limit:]
    return text


def redact_command(command: list[str]) -> list[str]:
    sensitive_flags = {
        "--token",
        "--access-token",
        "--auth-token",
        "--hf-token",
        "--password",
        "--secret",
        "--api-key",
    }
    redacted: list[str] = []
    redact_next = False
    for index, argument in enumerate(command):
        if redact_next:
            redacted.append("[redacted]")
            redact_next = False
            continue
        lowered = argument.casefold()
        if lowered in sensitive_flags:
            redacted.append(argument)
            redact_next = True
            continue
        if index == 0:
            redacted.append(Path(argument).name or "<executable>")
            continue
        if any(separator in argument for separator in ("/", "\\")):
            suffix = Path(argument).suffix.casefold()
            if suffix == ".wav":
                redacted.append("<audio-file>")
            elif suffix in MEDIA_EXTENSIONS:
                redacted.append("<media-file>")
            elif suffix == ".json":
                redacted.append("<json-file>")
            else:
                redacted.append("<path>")
            continue
        redacted.append(redact_diagnostic_text(argument))
    return redacted


def _write_diagnostic_file(path: Path, content: str) -> None:
    redacted = redact_diagnostic_text(content)
    encoded = redacted.encode("utf-8")
    if len(encoded) > DIAGNOSTIC_MAX_FILE_BYTES:
        encoded = encoded[-DIAGNOSTIC_MAX_FILE_BYTES:]
        redacted = encoded.decode("utf-8", errors="ignore")
    path.write_text(redacted, encoding="utf-8")
    path.chmod(0o600)


def _read_bounded_tail(
    path: Path, max_bytes: int = DIAGNOSTIC_MAX_FILE_BYTES
) -> str:
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(max(0, size - max_bytes - 4096))
        content = stream.read(max_bytes + 4096)
    if len(content) > max_bytes:
        content = content[-max_bytes:]
        newline = content.find(b"\n")
        if newline >= 0:
            content = content[newline + 1 :]
    return content.decode("utf-8", errors="replace")


def cleanup_diagnostic_bundles(
    directory: Path | None = None,
    *,
    now: datetime | None = None,
    max_age: timedelta = DIAGNOSTIC_MAX_AGE,
    max_bundles: int = DIAGNOSTIC_MAX_BUNDLES,
    max_total_bytes: int = DIAGNOSTIC_MAX_TOTAL_BYTES,
) -> list[Path]:
    directory = directory or diagnostics_directory()
    if not directory.is_dir():
        return []
    current_time = now or datetime.now(timezone.utc)
    bundles: list[tuple[float, Path, int]] = []
    for path in directory.iterdir():
        if (
            not path.name.startswith("failure-")
            or path.is_symlink()
            or not path.is_dir()
        ):
            continue
        files = [
            item
            for item in path.rglob("*")
            if item.is_file() and not item.is_symlink()
        ]
        size = sum(item.stat().st_size for item in files)
        modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        if current_time - modified > max_age:
            shutil.rmtree(path)
            continue
        bundles.append((path.stat().st_mtime, path, size))

    removed: list[Path] = []
    bundles.sort(key=lambda item: item[0], reverse=True)
    for _, path, _ in bundles[max_bundles:]:
        shutil.rmtree(path)
        removed.append(path)
    remaining = bundles[:max_bundles]
    retained_bytes = sum(size for _, _, size in remaining)
    for _, path, size in reversed(remaining):
        if retained_bytes <= max_total_bytes:
            break
        shutil.rmtree(path)
        removed.append(path)
        retained_bytes -= size
    return removed


def retain_diagnostic_bundle(
    work: Path | None,
    error: BaseException,
    *,
    profile: str,
    mode: str,
    stage: str = "processing",
    directory: Path | None = None,
    private_paths: tuple[Path | str, ...] = (),
) -> Path:
    directory = directory or diagnostics_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)
    timestamp = datetime.now(timezone.utc)
    bundle = directory / (
        f"failure-{timestamp:%Y%m%dT%H%M%S.%fZ}-{uuid.uuid4().hex[:8]}"
    )
    staging = directory / f".pending-{bundle.name}"
    staging.mkdir(mode=0o700)
    try:
        logs_directory = staging / "logs"
        logs_directory.mkdir(mode=0o700)
        copied_logs = 0
        if work is not None and work.is_dir():
            for index, log_path in enumerate(
                sorted(
                    path
                    for path in work.rglob("*.log")
                    if path.is_file() and not path.is_symlink()
                )
            ):
                if copied_logs >= 8:
                    break
                text = _read_bounded_tail(log_path)
                text = redact_diagnostic_text(
                    text, private_paths=(work, *private_paths)
                )
                _write_diagnostic_file(
                    logs_directory / f"{index:02d}-{log_path.name}", text
                )
                copied_logs += 1

            metadata_directory = staging / "metadata"
            metadata_directory.mkdir(mode=0o700)
            for name in ("model_versions.json", "quality_report.json"):
                metadata_path = work / name
                if not metadata_path.is_file() or metadata_path.is_symlink():
                    continue
                _write_diagnostic_file(
                    metadata_directory / name,
                    metadata_path.read_text(
                        encoding="utf-8", errors="replace"
                    ),
                )

            command_path = work / "command_metadata.jsonl"
            if command_path.is_file() and not command_path.is_symlink():
                _write_diagnostic_file(
                    staging / "commands.jsonl",
                    command_path.read_text(
                        encoding="utf-8", errors="replace"
                    ),
                )

        summary = {
            "created_at": timestamp.isoformat(),
            "version": __version__,
            "processing_profile": profile,
            "processing_mode": mode,
            "stage": redact_diagnostic_text(stage),
            "error_type": type(error).__name__,
            "error": redact_diagnostic_text(
                error,
                limit=8192,
                private_paths=private_paths + ((work,) if work else ()),
            ),
            "log_count": copied_logs,
        }
        _write_diagnostic_file(
            staging / "summary.json",
            json.dumps(summary, indent=2, sort_keys=True),
        )
        staging.chmod(0o700)
        staging.rename(bundle)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    try:
        cleanup_diagnostic_bundles(directory)
    except OSError:
        pass
    return bundle


def processing_error_message(error: BaseException) -> str:
    message = redact_diagnostic_text(error)
    diagnostic_path = getattr(error, "diagnostics_path", None)
    if diagnostic_path:
        return f"{message}\nDiagnostic bundle: {diagnostic_path}"
    return message


def format_srt_time(seconds: float) -> str:
    """Format seconds as an SRT timestamp, rounding to the nearest millisecond."""
    milliseconds = max(0, round(seconds * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{whole_seconds:02},{milliseconds:03}"


def speaker_for_segment(
    start: float, end: float, turns: list[tuple[float, float, str]]
) -> str:
    """Return the speaker with the greatest accumulated overlap."""
    overlaps: dict[str, float] = {}
    for turn_start, turn_end, speaker in turns:
        overlap = max(0.0, min(end, turn_end) - max(start, turn_start))
        if overlap > 0:
            overlaps[speaker] = overlaps.get(speaker, 0.0) + overlap
    if not overlaps:
        return "UNKNOWN"
    return max(overlaps, key=overlaps.get)


def _display_speaker(speaker: str) -> str:
    if speaker.startswith("SPEAKER_"):
        try:
            return f"Speaker {int(speaker.removeprefix('SPEAKER_')) + 1}"
        except ValueError:
            pass
    return speaker


def diarized_segments(
    segments: list[dict[str, Any]], turns: list[tuple[float, float, str]]
) -> list[dict[str, Any]]:
    """Assign speakers to aligned words and split at speaker changes."""
    result = []
    for segment in segments:
        start = float(segment["start"])
        end = float(segment["end"])
        text = str(segment["text"]).strip()
        words = segment.get("words")
        aligned_words = []
        if isinstance(words, list):
            for word in words:
                if not isinstance(word, dict):
                    continue
                try:
                    word_start = float(word["start"])
                    word_end = float(word["end"])
                except (KeyError, TypeError, ValueError):
                    aligned_words = []
                    break
                if word_end <= word_start or word_start < start or word_end > end:
                    aligned_words = []
                    break
                aligned_words.append((word_start, word_end, str(word.get("word", ""))))

        if not aligned_words or len(aligned_words) != len(words):
            result.append(
                {
                    "start": start,
                    "end": end,
                    "text": text,
                    "speaker": speaker_for_segment(start, end, turns),
                }
            )
            continue

        groups: list[dict[str, Any]] = []
        for word_start, word_end, word_text in aligned_words:
            speaker = speaker_for_segment(word_start, word_end, turns)
            if groups and groups[-1]["speaker"] == speaker:
                groups[-1]["end"] = word_end
                existing = groups[-1]["text"]
                if (
                    existing
                    and not existing[-1].isspace()
                    and word_text
                    and not word_text[0].isspace()
                    and word_text[0] not in ".,!?;:)]}"
                ):
                    groups[-1]["text"] += " "
                groups[-1]["text"] += word_text
            else:
                groups.append(
                    {
                        "start": word_start,
                        "end": word_end,
                        "text": word_text,
                        "speaker": speaker,
                    }
                )

        if len(groups) == 1:
            result.append(
                {
                    "start": start,
                    "end": end,
                    "text": text,
                    "speaker": groups[0]["speaker"],
                }
            )
            continue
        for group in groups:
            group["text"] = group["text"].strip()
            if group["text"]:
                result.append(group)
    return result


def build_srt(
    segments: list[dict[str, Any]], turns: list[tuple[float, float, str]]
) -> str:
    entries = []
    for segment in diarized_segments(segments, turns):
        start = float(segment["start"])
        end = float(segment["end"])
        text = str(segment["text"]).strip()
        speaker = _display_speaker(str(segment["speaker"]))
        entries.append(
            f"{len(entries) + 1}\n"
            f"{format_srt_time(start)} --> {format_srt_time(end)}\n"
            f"[{speaker}] {text}\n"
        )
    return "\n".join(entries)


def build_transcript_srt(segments: list[dict[str, Any]]) -> str:
    """Build a source-language SRT without speaker annotations."""
    entries = []
    for segment in segments:
        start = float(segment["start"])
        end = float(segment["end"])
        text = str(segment["text"]).strip()
        entries.append(
            f"{len(entries) + 1}\n"
            f"{format_srt_time(start)} --> {format_srt_time(end)}\n"
            f"{text}\n"
        )
    return "\n".join(entries)


def validate_srt(text: str) -> tuple[bool, str]:
    text = text.lstrip("\ufeff").strip()
    if not text:
        return False, "Subtitle file is empty."

    blocks = re.split(r"\n\s*\n", text)
    if not blocks:
        return False, "No subtitle entries found."

    for expected_index, block in enumerate(blocks, start=1):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3:
            return False, f"Subtitle {expected_index} is incomplete."
        try:
            actual_index = int(lines[0])
        except ValueError:
            return False, f"Subtitle {expected_index} has an invalid index."
        if actual_index != expected_index:
            return False, f"Expected subtitle {expected_index}, found {actual_index}."
        if not SRT_TIMESTAMP_PATTERN.match(lines[1]):
            return False, f"Subtitle {expected_index} has an invalid timestamp."
    return True, "Valid SRT."


LANGUAGE_NAMES = {
    "ar": "Arabic", "de": "German", "en": "English", "es": "Spanish",
    "fr": "French", "hi": "Hindi", "it": "Italian", "ja": "Japanese",
    "ko": "Korean", "nl": "Dutch", "pl": "Polish", "pt": "Portuguese",
    "ru": "Russian", "tr": "Turkish", "uk": "Ukrainian", "zh": "Chinese",
}


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(code, code)


def run_ollama(prompt: str) -> str:
    with ollama_runtime.OllamaServer():
        request = urllib.request.Request(
            f"{ollama_runtime.base_url()}/api/generate",
            method="POST",
            headers={"Content-Type": "application/json"},
            data=json.dumps(
                {
                    "model": OLLAMA_MODEL,
                    "prompt": prompt,
                    "stream": False,
                    "think": False,
                }
            ).encode(),
        )
        with urllib.request.urlopen(request, timeout=1800) as response:
            result = json.load(response)
    output = result.get("response") if isinstance(result, dict) else None
    if not isinstance(output, str):
        raise RuntimeError("Ollama returned an invalid text response.")
    return output.strip()


def check_ollama() -> tuple[bool, str]:
    """Report whether the configured Ollama-compatible runtime is usable."""
    return ollama_runtime.check_runtime()


def proofread_with_ollama(srt_text: str, language: str = "English") -> str:
    prompt = f"""
You are a professional subtitle editor.

Proofread this subtitle file.

RULES:

1. Preserve all subtitle numbers exactly.
2. Preserve all timestamps exactly.
3. Preserve all speaker labels exactly.
4. Do not add or remove subtitle entries.
5. Correct {language} grammar and spelling.
6. Improve awkward translations.
7. Keep subtitle text concise and natural.
8. Keep line lengths suitable for reading.
9. Mark subtitle lines that appear to be television audio, radio broadcasts,
   advertising, song lyrics, or other background media by appending the exact
   tag (BACKGROUND) to the subtitle text.
10. Do not modify timestamps or speaker labels when adding this tag.
11. Return ONLY the complete corrected SRT file.
12. Do NOT include explanations.
13. Do NOT include markdown.
14. Do NOT include code fences.

SRT FILE:

{srt_text}
"""

    return run_ollama(prompt)


def translate_with_ollama(srt_text: str, language: str) -> str:
    prompt = f"""
You are a professional subtitle translator.

Translate the text of this {language} subtitle file into natural English.

RULES:

1. Preserve all subtitle numbers exactly.
2. Preserve all timestamps exactly.
3. Preserve all speaker labels such as [Speaker 1] exactly.
4. Preserve every (BACKGROUND) tag exactly wherever it appears.
5. Do not add or remove subtitle entries.
6. Translate meaning faithfully; do not summarize or invent content.
7. Preserve the tense, mood, and meaning of each sentence exactly. Do not
   change present to past or future, or the reverse. For example,
   "vamos a caminar" means "we are going to walk", not "we were going to walk".
8. Translate each subtitle on its own; do not merge or split entries.
9. Keep subtitle text concise and natural.
10. Return ONLY the complete translated SRT file.
11. Do NOT include explanations.
12. Do NOT include markdown.
13. Do NOT include code fences.

SRT FILE:

{srt_text}
"""

    return run_ollama(prompt)


def structure_matches(
    source_srt: str, new_srt: str, *, speaker_labels: bool = True
) -> bool:
    """Check that numbers, timestamps and speaker labels survived editing."""

    def skeleton(text: str) -> list[tuple[str, str, str]]:
        entries = []
        for block in re.split(r"\n\s*\n", text.strip()):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if len(lines) < 3:
                return []
            label = re.match(r"\[[^\]]+\]", lines[2]) if speaker_labels else None
            entries.append((lines[0], lines[1], label.group(0) if label else ""))
        return entries

    expected = skeleton(source_srt)
    return bool(expected) and expected == skeleton(new_srt)


def subtitle_output_paths(
    videos: list[Path], output_directory: Path | None = None
) -> list[Path]:
    outputs = [
        (output_directory or video.parent) / f"{video.stem}.srt"
        for video in videos
    ]
    if len(set(outputs)) != len(outputs):
        raise ValueError(
            "The selected media files would create duplicate subtitle filenames. "
            "Choose a different output folder or remove duplicate filenames."
        )
    return outputs


def config_directory() -> Path:
    configured_directory = os.environ.get("REELSUB_CONFIG_DIR")
    if configured_directory:
        return Path(configured_directory).expanduser()
    return Path.home() / ".config" / "ReelSubs"


def load_saved_token(token_path: Path | None = None) -> str:
    if token_path is not None:
        try:
            return token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return ""

    token_paths = [config_directory() / "huggingface_token"]
    for environment_variable in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        token = os.environ.get(environment_variable, "").strip()
        if token:
            return token
    hf_home = os.environ.get("HF_HOME")
    token_paths.append(
        Path(hf_home).expanduser() / "token"
        if hf_home
        else Path.home() / ".cache" / "huggingface" / "token"
    )

    for token_path in token_paths:
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            continue
        if token:
            return token
    return ""


def save_token(token: str, token_path: Path | None = None) -> None:
    if token_path is None:
        token_path = config_directory() / "huggingface_token"
    if not token.strip():
        raise ValueError("A non-empty Hugging Face token is required.")
    token_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    token_path.write_text(token.strip() + "\n", encoding="utf-8")
    token_path.chmod(0o600)


def is_model_access_accepted(
    acceptance_path: Path | None = None,
) -> bool:
    if acceptance_path is None:
        acceptance_path = config_directory() / "model_access_accepted"
    try:
        return acceptance_path.read_text(encoding="utf-8").strip() == "accepted"
    except FileNotFoundError:
        return False


def save_model_access_acceptance(
    accepted: bool, acceptance_path: Path | None = None
) -> None:
    if acceptance_path is None:
        acceptance_path = config_directory() / "model_access_accepted"
    if accepted:
        acceptance_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        acceptance_path.write_text("accepted\n", encoding="utf-8")
        acceptance_path.chmod(0o600)
    elif acceptance_path.exists():
        acceptance_path.unlink()


def setup_wizard_dismissed(
    status_path: Path | None = None,
) -> bool:
    if status_path is None:
        status_path = config_directory() / "setup_wizard_dismissed"
    try:
        return status_path.read_text(encoding="utf-8").strip() == "dismissed"
    except FileNotFoundError:
        return False


def save_setup_wizard_dismissed(
    dismissed: bool, status_path: Path | None = None
) -> None:
    if status_path is None:
        status_path = config_directory() / "setup_wizard_dismissed"
    if dismissed:
        status_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        status_path.write_text("dismissed\n", encoding="utf-8")
        status_path.chmod(0o600)
    elif status_path.exists():
        status_path.unlink()


def reference_library_directory() -> Path:
    return config_directory() / "reference-srt"


def reference_library_entries(library: Path | None = None) -> list[Path]:
    if library is None:
        library = reference_library_directory()
    if not library.is_dir():
        return []
    return sorted(
        (
            entry
            for entry in library.iterdir()
            if entry.is_dir()
            and (entry / "source.srt").is_file()
            and (entry / "english.srt").is_file()
            and (entry / "audio.wav").is_file()
        ),
        key=lambda entry: entry.name.casefold(),
    )


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as audio:
            if not audio.getnframes() or audio.getframerate() <= 0:
                raise ValueError("The WAV file is empty.")
            return audio.getnframes() / audio.getframerate()
    except (EOFError, wave.Error) as error:
        raise ValueError("The selected WAV file is invalid or unsupported.") from error


def srt_end_time(text: str) -> float:
    end_times = [
        re.match(
            r"\d{2}:\d{2}:\d{2},\d{3}\s-->\s"
            r"(\d{2}):(\d{2}):(\d{2}),(\d{3})",
            block.splitlines()[1].strip(),
        )
        for block in re.split(r"\n\s*\n", text.strip())
    ]
    if not end_times or any(match is None for match in end_times):
        raise ValueError("The subtitle timing could not be read.")
    return max(
        int(match.group(1)) * 3600
        + int(match.group(2)) * 60
        + int(match.group(3))
        + int(match.group(4)) / 1000
        for match in end_times
        if match is not None
    )


def import_reference_entry(
    source_srt: Path,
    english_srt: Path,
    audio_wav: Path,
    label: str,
    library: Path | None = None,
    *,
    speaker_labels: bool = True,
) -> Path:
    files = (
        ("source SRT", source_srt, {".srt"}),
        ("English SRT", english_srt, {".srt"}),
        ("WAV audio", audio_wav, {".wav"}),
    )
    for description, path, allowed_suffixes in files:
        if not path.is_file():
            raise FileNotFoundError(f"The selected {description} file does not exist: {path}")
        if path.suffix.lower() not in allowed_suffixes:
            raise ValueError(f"The selected {description} file has an invalid extension.")

    source_text = source_srt.read_text(encoding="utf-8-sig")
    english_text = english_srt.read_text(encoding="utf-8-sig")
    for description, text in (("source SRT", source_text), ("English SRT", english_text)):
        valid, reason = validate_srt(text)
        if not valid:
            raise ValueError(f"The {description} is invalid: {reason}")
    if not structure_matches(
        source_text, english_text, speaker_labels=speaker_labels
    ):
        raise ValueError(
            "The source and English SRT files must have matching cue numbers, "
            "timestamps"
            + (", and speaker labels." if speaker_labels else ".")
        )

    audio_length = wav_duration(audio_wav)
    subtitle_length = srt_end_time(source_text)
    if subtitle_length > audio_length + 0.25:
        raise ValueError(
            f"The subtitles end at {subtitle_length:.2f}s, but the WAV is only "
            f"{audio_length:.2f}s. Select the WAV used for these subtitles."
        )

    safe_label = re.sub(r"[^A-Za-z0-9._ -]+", "-", label.strip()).strip(" .-")
    if not safe_label:
        raise ValueError("Enter a name for this reference.")
    if len(safe_label) > 100:
        raise ValueError("The reference name must be 100 characters or fewer.")

    if library is None:
        library = reference_library_directory()
    library.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination = library / safe_label
    if destination.exists():
        raise FileExistsError(f"A reference named '{safe_label}' already exists.")

    staging = Path(tempfile.mkdtemp(prefix=".import-", dir=library))
    try:
        shutil.copyfile(source_srt, staging / "source.srt")
        shutil.copyfile(english_srt, staging / "english.srt")
        shutil.copyfile(audio_wav, staging / "audio.wav")
        staging.rename(destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return destination


def ensure_torchaudio_legacy_io() -> None:
    import importlib
    import torch

    try:
        torchaudio = importlib.import_module("torchaudio")
    except ModuleNotFoundError as error:
        raise RuntimeError(
            "Torchaudio is required for audio processing. "
            "Install the 'torchaudio' package and try again."
        ) from error

    if hasattr(torchaudio, "list_audio_backends"):
        return

    try:
        import importlib

        soundfile = importlib.import_module("soundfile")
    except ModuleNotFoundError as error:
        raise RuntimeError(
            "SoundFile is required for legacy torchaudio audio support. "
            "Install the 'soundfile' package and try again."
        ) from error

    from numpy import ascontiguousarray

    def audio_info(file: Any, backend: str | None = None) -> SimpleNamespace:
        info = soundfile.info(file)
        subtype_bits = {
            "PCM_S8": 8,
            "PCM_16": 16,
            "PCM_24": 24,
            "PCM_32": 32,
            "FLOAT": 32,
            "DOUBLE": 64,
            "ULAW": 8,
            "ALAW": 8,
        }
        return SimpleNamespace(
            sample_rate=info.samplerate,
            num_frames=info.frames,
            num_channels=info.channels,
            bits_per_sample=subtype_bits.get(info.subtype, 0),
            encoding=info.subtype,
        )

    def audio_load(
        file: Any,
        frame_offset: int = 0,
        num_frames: int = -1,
        normalize: bool = True,
        channels_first: bool = True,
        format: str | None = None,
        buffer_size: int = 4096,
        backend: str | None = None,
    ) -> tuple[Any, int]:
        waveform, sample_rate = soundfile.read(
            file,
            start=frame_offset,
            frames=num_frames,
            dtype="float32",
            always_2d=True,
        )
        if channels_first:
            waveform = waveform.T
        return torch.from_numpy(ascontiguousarray(waveform)), sample_rate

    setattr(torchaudio, "list_audio_backends", lambda: ["soundfile"])
    setattr(torchaudio, "info", audio_info)
    setattr(torchaudio, "load", audio_load)
    setattr(torchaudio, "AudioMetaData", SimpleNamespace)


def ensure_huggingface_hub_auth_compatibility() -> None:
    import inspect
    import huggingface_hub

    if getattr(huggingface_hub, "_reelsubs_auth_compatibility_applied", False):
        return

    hf_hub_download = huggingface_hub.hf_hub_download
    parameters = inspect.signature(hf_hub_download).parameters
    legacy_auth_parameters = {"use_auth_token", "user_auth_token"}
    if legacy_auth_parameters.issubset(parameters):
        return
    if "token" not in parameters:
        raise RuntimeError(
            "The installed huggingface_hub version does not support the token "
            "argument required to load the pyannote model."
        )

    def compatible_hf_hub_download(*args: Any, **kwargs: Any) -> Any:
        legacy_tokens = [
            kwargs.pop(name)
            for name in legacy_auth_parameters
            if name in kwargs
        ]
        if len(legacy_tokens) > 1:
            raise TypeError("Only one legacy Hugging Face auth argument can be used.")
        if legacy_tokens:
            if "token" in kwargs:
                raise TypeError(
                    "Specify either token or a legacy Hugging Face auth argument, "
                    "not both."
                )
            kwargs["token"] = legacy_tokens[0]
        return hf_hub_download(*args, **kwargs)

    huggingface_hub.hf_hub_download = compatible_hf_hub_download
    setattr(huggingface_hub, "_reelsubs_auth_compatibility_applied", True)


def pyannote_model_access_error(error: AttributeError) -> str | None:
    if "'NoneType' object has no attribute 'eval'" not in str(error):
        return None
    return (
        "A required pyannote model could not be loaded. Accept the access "
        "conditions for pyannote/segmentation-3.0 at "
        "https://huggingface.co/pyannote/segmentation-3.0, then make sure the "
        "Hugging Face token entered in ReelSubs belongs to that account and try "
        "again. The speaker-diarization-3.1 model access must also be accepted."
    )


def ensure_pyannote_checkpoint_compatibility() -> None:
    import importlib
    import torch
    from torch.torch_version import TorchVersion

    task_module = importlib.import_module("pyannote.audio.core.task")
    task_types = [
        getattr(task_module, name)
        for name in ("Problem", "Resolution", "Specifications")
        if hasattr(task_module, name)
    ]

    torch.serialization.add_safe_globals([TorchVersion, *task_types])
