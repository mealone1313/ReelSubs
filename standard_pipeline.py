"""ReelSubs standard pipeline with direct WhisperX transcription."""

from __future__ import annotations

import json
import inspect
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import reelsubs_core
import ollama_runtime


WHISPERX_MODEL = "large-v3"
DEMUC_MODEL = "htdemucs"
QWEN_TRANSLATE_MODEL = reelsubs_core.OLLAMA_MODEL
QWEN_POLISH_MODEL = reelsubs_core.OLLAMA_MODEL
PYANNOTE_MODEL = "pyannote/speaker-diarization-3.1"
DIARIZATION_DEFAULTS: dict[str, Any] = {
    "num_speakers": None,
    "min_speakers": None,
    "max_speakers": None,
    "clustering_threshold": 0.704565,
    "clustering_min_cluster_size": 12,
    "clustering_method": "centroid",
    "min_duration_off": 0.0,
}
DIARIZATION_METHODS = (
    "average",
    "centroid",
    "complete",
    "median",
    "single",
    "ward",
    "weighted",
)

PROCESSING_PROFILES: dict[str, dict[str, Any]] = {
    "quality": {
        "noise_filter": "afftdn=nr=24:tn=1",
        "whisper_batch_size": 2,
        "whisper_threads": 6,
        "translation_temperature": 0.0,
        "polish_temperature": 0.0,
        "skip_polish": False,
    },
    "balanced": {
        "noise_filter": "afftdn=nr=20:tn=1",
        "whisper_batch_size": 4,
        "whisper_threads": 4,
        "translation_temperature": 0.0,
        "polish_temperature": 0.0,
        "skip_polish": False,
    },
    "fast": {
        "noise_filter": "afftdn=nr=12:tn=1",
        "whisper_batch_size": 8,
        "whisper_threads": 2,
        "translation_temperature": 0.1,
        "polish_temperature": 0.2,
        "skip_polish": True,
    },
}

PROCESSING_MODES: dict[str, dict[str, Any]] = {
    "full": {
        "speaker_labels": True,
        "translate": True,
        "polish": True,
        "description": "speaker-labeled English subtitles",
    },
    "source": {
        "speaker_labels": False,
        "translate": False,
        "polish": False,
        "description": "source-language transcript without speaker labels",
    },
    "english": {
        "speaker_labels": False,
        "translate": True,
        "polish": True,
        "description": "English subtitles without speaker labels",
    },
}

OLLAMA_MAX_RETRIES = 3
OLLAMA_BASE_BACKOFF_SECONDS = 2
OLLAMA_CHUNK_SIZE = 80
WHISPERX_SAFE_OUTPUT_CODE = """
import builtins
from whisperx.__main__ import cli
original_print = builtins.print
def safe_print(*args, **kwargs):
    if args and "Transcript:" in " ".join(map(str, args)):
        return None
    return original_print(*args, **kwargs)
builtins.print = safe_print
cli()
"""


class ProcessingCancelled(RuntimeError):
    """Raised when the user cancels the active processing queue."""


def check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ProcessingCancelled("Processing cancelled.")


def ffmpeg_executable() -> str:
    configured = os.environ.get("REELSUB_FFMPEG")
    candidate = configured or shutil.which("ffmpeg")
    if candidate:
        return candidate
    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as error:
        raise RuntimeError(
            "FFmpeg is unavailable. Install FFmpeg or include imageio-ffmpeg."
        ) from error
    if not Path(bundled).is_file():
        raise RuntimeError("The bundled FFmpeg executable was not found.")
    return bundled


def audio_duration(path: Path) -> float:
    import wave

    try:
        with wave.open(str(path), "rb") as audio_file:
            frame_rate = audio_file.getframerate()
            return audio_file.getnframes() / frame_rate
    except (EOFError, OSError, wave.Error) as error:
        raise RuntimeError(f"Could not read WAV duration: {path}: {error}") from error


def profile_settings(profile: str) -> tuple[str, dict[str, Any]]:
    normalized = profile.strip().lower()
    settings = PROCESSING_PROFILES.get(normalized)
    if settings is None:
        choices = ", ".join(sorted(PROCESSING_PROFILES))
        raise ValueError(f"Unknown processing profile '{profile}'. Choose from: {choices}.")
    return normalized, settings


def mode_settings(mode: str) -> tuple[str, dict[str, Any]]:
    normalized = mode.strip().lower()
    settings = PROCESSING_MODES.get(normalized)
    if settings is None:
        choices = ", ".join(sorted(PROCESSING_MODES))
        raise ValueError(f"Unknown processing mode '{mode}'. Choose from: {choices}.")
    return normalized, settings


def diarization_settings(
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    values = {**DIARIZATION_DEFAULTS, **(settings or {})}
    for name in ("num_speakers", "min_speakers", "max_speakers"):
        value = values[name]
        if value in (None, 0, ""):
            values[name] = None
            continue
        if isinstance(value, bool):
            raise ValueError(f"{name} must be an integer or automatic.")
        try:
            value = int(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{name} must be an integer or automatic.") from error
        if value < 1 or value > 100:
            raise ValueError(f"{name} must be between 1 and 100.")
        values[name] = value
    if (
        values["num_speakers"] is not None
        and (
            values["min_speakers"] is not None
            or values["max_speakers"] is not None
        )
    ):
        raise ValueError(
            "Use either an exact speaker count or speaker range, not both."
        )
    if (
        values["min_speakers"] is not None
        and values["max_speakers"] is not None
        and values["min_speakers"] > values["max_speakers"]
    ):
        raise ValueError("Minimum speakers cannot exceed maximum speakers.")

    try:
        threshold = float(values["clustering_threshold"])
        min_duration_off = float(values["min_duration_off"])
        min_cluster_size = int(values["clustering_min_cluster_size"])
    except (TypeError, ValueError) as error:
        raise ValueError("Diarization tuning values are invalid.") from error
    if not 0.0 <= threshold <= 2.0:
        raise ValueError("Clustering threshold must be between 0 and 2.")
    if not 0.0 <= min_duration_off <= 5.0:
        raise ValueError("Minimum silence duration must be between 0 and 5 seconds.")
    if not 1 <= min_cluster_size <= 20:
        raise ValueError("Minimum cluster size must be between 1 and 20.")
    method = str(values["clustering_method"]).strip().lower()
    if method not in DIARIZATION_METHODS:
        raise ValueError(
            f"Unknown clustering method '{method}'. Choose from: "
            + ", ".join(DIARIZATION_METHODS)
            + "."
        )
    values.update(
        {
            "clustering_threshold": threshold,
            "clustering_min_cluster_size": min_cluster_size,
            "clustering_method": method,
            "min_duration_off": min_duration_off,
        }
    )
    return values


def tuned_whisperx_settings(settings: dict[str, Any]) -> tuple[int, int, int]:
    cores = max(2, os.cpu_count() or 4)
    batch_size = int(settings["whisper_batch_size"])
    threads = int(settings["whisper_threads"])

    if cores >= 16:
        batch_size = min(16, batch_size * 2)
        threads = min(12, max(threads, cores // 2))
    elif cores >= 8:
        batch_size = min(12, batch_size + max(1, batch_size // 2))
        threads = min(8, max(threads, cores // 2))
    else:
        threads = min(threads, cores)

    batch_override = os.environ.get("REELSUB_WHISPERX_BATCH_SIZE")
    if batch_override and batch_override.isdigit() and int(batch_override) > 0:
        batch_size = int(batch_override)
    threads_override = os.environ.get("REELSUB_WHISPERX_THREADS")
    if threads_override and threads_override.isdigit() and int(threads_override) > 0:
        threads = int(threads_override)
    return cores, batch_size, threads


def write_model_versions(work: Path, mode: str = "full") -> None:
    _, mode_config = mode_settings(mode)
    with (work / "model_versions.json").open("x", encoding="utf-8") as file:
        json.dump(
            {
                "whisperx": WHISPERX_MODEL,
                "demucs": DEMUC_MODEL,
                "translation": (
                    QWEN_TRANSLATE_MODEL if mode_config["translate"] else None
                ),
                "polish": (
                    QWEN_POLISH_MODEL if mode_config["polish"] else None
                ),
                "pyannote": (
                    PYANNOTE_MODEL if mode_config["speaker_labels"] else None
                ),
                "processing_mode": mode,
            },
            file,
            indent=2,
        )


def parse_srt(text: str) -> list[dict[str, Any]]:
    valid, reason = reelsubs_core.validate_srt(text)
    if not valid:
        raise ValueError(reason)
    segments = []
    previous_end = 0
    for index, block in enumerate(re.split(r"\n\s*\n", text.strip()), 1):
        lines = block.splitlines()
        parts = re.findall(r"\d+", lines[1])
        if len(parts) != 8:
            raise ValueError(f"Cue {index}: invalid timestamp.")
        values = [int(value) for value in parts]
        for offset in (0, 4):
            if values[offset + 1] >= 60 or values[offset + 2] >= 60:
                raise ValueError(f"Cue {index}: invalid timestamp component.")

        def seconds(v: list[int]) -> float:
            return v[0] * 3600 + v[1] * 60 + v[2] + v[3] / 1000

        start, end = seconds(values[:4]), seconds(values[4:])
        if end <= start or start < previous_end:
            raise ValueError(f"Cue {index}: reversed timestamp or overlap.")
        content = " ".join(line.strip() for line in lines[2:]).strip()
        if not re.sub(r"^\[[^\]]+\]\s*", "", content).strip():
            raise ValueError(f"Cue {index}: empty text.")
        segments.append({"start": start, "end": end, "text": content})
        previous_end = end
    return segments


def quality_checks(text: str) -> list[str]:
    segments = parse_srt(text)
    warnings = []
    for index, (segment, block) in enumerate(
        zip(segments, re.split(r"\n\s*\n", text.strip())), 1
    ):
        duration = segment["end"] - segment["start"]
        lines = block.splitlines()[2:]
        content = re.sub(r"^\[[^\]]+\]\s*", "", segment["text"])
        if duration < 1 or duration > 7:
            warnings.append(f"Cue {index}: duration {duration:.2f}s outside 1–7s.")
        if len(content) / duration > 20:
            warnings.append(f"Cue {index}: reading speed over 20 characters/second.")
        if len(lines) > 2 or any(len(line) > 42 for line in lines):
            warnings.append(f"Cue {index}: more than two lines or a line over 42 characters.")
    return warnings


def check_duration(segments: list[dict[str, Any]], duration: float) -> None:
    if duration <= 0 or any(segment["end"] > duration + 0.001 for segment in segments):
        raise ValueError("Subtitle timestamp exceeds audio duration.")


def run_command(
    command: list[str],
    stage: str,
    log_path: Path,
    cancel_event: threading.Event | None = None,
) -> None:
    check_cancelled(cancel_event)
    metadata_path = log_path.parent / "command_metadata.jsonl"
    with metadata_path.open("a", encoding="utf-8") as metadata:
        metadata.write(
            json.dumps(
                {
                    "stage": stage,
                    "command": reelsubs_core.redact_command(command),
                },
                ensure_ascii=True,
            )
            + "\n"
        )
    with log_path.open("x", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            **reelsubs_core.process_group_kwargs(),
        )
        while process.poll() is None:
            if cancel_event is None:
                time.sleep(0.1)
                continue
            if cancel_event.wait(0.1):
                reelsubs_core.terminate_process_group(process)
                raise ProcessingCancelled(f"Cancelled during {stage}.")
    if process.returncode:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        details = reelsubs_core.redact_diagnostic_text(
            "\n".join(lines[-20:]).strip()
        )
        suffix = f"\nLast {stage} log lines:\n{details}" if details else ""
        raise RuntimeError(
            f"{stage} failed (exit {process.returncode}).{suffix}"
        )


def whisperx_executable() -> str:
    if getattr(sys, "frozen", False):
        return sys.executable
    configured = os.environ.get("REELSUB_WHISPERX")
    candidate = configured or shutil.which("whisperx")
    if not candidate or not Path(candidate).is_file() or not os.access(candidate, os.X_OK):
        raise RuntimeError("WhisperX executable not found. Configure REELSUB_WHISPERX or install whisperx on PATH.")
    return candidate


def whisperx_command(executable: str, arguments: list[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [executable, "--reelsubs-worker", "whisperx", *arguments]
    executable_path = Path(executable).resolve()
    python_name = "python.exe" if os.name == "nt" else "python"
    python_path = executable_path.parent / python_name
    if python_path.is_file():
        return [str(python_path), "-c", WHISPERX_SAFE_OUTPUT_CODE, *arguments]
    return [executable, *arguments]


def demucs_command(clean_audio: Path, output_directory: Path) -> list[str]:
    if getattr(sys, "frozen", False):
        return [
            sys.executable,
            "--reelsubs-worker",
            "demucs",
            "-n",
            DEMUC_MODEL,
            "-d",
            "cpu",
            "-o",
            str(output_directory),
            str(clean_audio),
        ]
    disable_nnpack = (
        "import torch; "
        "torch.backends.nnpack.set_flags(False); "
        "from demucs.separate import main; "
        "main()"
    )
    return [
        sys.executable,
        "-c",
        disable_nnpack,
        "-n",
        DEMUC_MODEL,
        "-d",
        "cpu",
        "-o",
        str(output_directory),
        str(clean_audio),
    ]


def transcribe(
    vocals: Path,
    work: Path,
    log: Callable[[str], None],
    settings: dict[str, Any],
    cancel_event: threading.Event | None = None,
) -> tuple[list[dict[str, Any]], str, list[str]]:
    cores, batch_size, threads = tuned_whisperx_settings(settings)
    log(f"WhisperX hardware tuning: cpu_cores={cores}, batch_size={batch_size}, threads={threads}.")
    executable = whisperx_executable()

    def run_whisperx(
        audio: Path, name: str, *, align: bool = True
    ) -> tuple[list[dict[str, Any]], str]:
        output = work / name
        output.mkdir()
        log_path = work / f"{name}.log"
        arguments = [
            str(audio), "--model", WHISPERX_MODEL,
            "--device", "cpu", "--compute_type", "int8",
            "--batch_size", str(batch_size), "--threads", str(threads),
            "--vad_method", "silero", "--task", "transcribe",
            "--output_format", "json", "--output_dir", str(output),
        ]
        if not align:
            arguments.append("--no_align")
        command = whisperx_command(executable, arguments)
        if cancel_event is None:
            run_command(command, "WhisperX", log_path)
        else:
            run_command(command, "WhisperX", log_path, cancel_event)
        data = json.loads(
            (output / f"{audio.stem}.json").read_text(encoding="utf-8")
        )
        segments = data.get("segments")
        if not isinstance(segments, list):
            raise ValueError("WhisperX returned an invalid transcript.")
        return segments, log_path.read_text(encoding="utf-8")

    check_cancelled(cancel_event)
    try:
        segments, text = run_whisperx(vocals, "whisperx")
    except ProcessingCancelled:
        raise
    except RuntimeError:
        first_log = (work / "whisperx.log").read_text(
            encoding="utf-8", errors="replace"
        )
        alignment_unavailable = (
            "No default alignment model" in first_log
            or "No align model for language" in first_log
        )
        if alignment_unavailable:
            log(
                "WhisperX has no alignment model for the detected language; "
                "retrying without word-level alignment."
            )
        else:
            log("WhisperX failed once; retrying with the same conservative settings.")
        segments, text = run_whisperx(
            vocals, "whisperx-retry", align=not alignment_unavailable
        )
    check_cancelled(cancel_event)
    fallback = work / "denoised.wav"
    if not segments and fallback.is_file() and fallback != vocals:
        log(
            "WhisperX found no speech in the Demucs vocal track; "
            "retrying with the full denoised audio."
        )
        segments, text = run_whisperx(fallback, "whisperx-full-audio")
    if not segments:
        raise ValueError(
            "WhisperX found no transcript segments in the supplied audio. "
            "The file may be silent or may not contain detectable speech."
        )

    match = re.search(r"Detected language:\s*([a-z]+)\s*\(([0-9.]+)\)", text, re.IGNORECASE)
    if not match:
        raise ValueError("WhisperX did not report detected language and confidence; see whisperx.log.")
    language, confidence = match.group(1).lower(), float(match.group(2))
    missing = sum(1 for s in segments for w in s.get("words", [])
                  if "start" not in w or "end" not in w)
    aligned = sum(1 for s in segments for w in s.get("words", [])
                  if "start" in w and "end" in w)
    warnings = []
    if confidence < 0.8:
        warnings.append(f"Language detection confidence is low ({language}: {confidence:.2f}); review language.")
    if not aligned:
        warnings.append("WhisperX produced no aligned word timestamps; review timing.")
    elif missing:
        warnings.append(f"{missing} source words have no timestamps; review alignment.")
    log(f"Detected language: {language} (confidence {confidence:.2f}); {aligned} source words aligned.")
    with (work / "language_detection.json").open("x", encoding="utf-8") as file:
        json.dump({"language": language, "confidence": confidence,
                   "source": "WhisperX log; first 30 seconds; probability rounded to two decimals",
                   "aligned_words": aligned, "words_without_timestamps": missing}, file, indent=2)
    return segments, language, warnings


def request_ollama_edits(
    prompt: str,
    model: str,
    temperature: float,
    prefix: str,
    chunk_index: int,
    work: Path,
) -> list[dict[str, Any]]:
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": False,
        "format": "json",
        "options": {"temperature": temperature},
    }
    request = urllib.request.Request(
        f"{ollama_runtime.base_url()}/api/generate",
        method="POST",
        headers={"Content-Type": "application/json"},
        data=json.dumps(payload, ensure_ascii=False).encode(),
    )
    last_error: Exception | None = None
    for attempt in range(1, OLLAMA_MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=1800) as response:
                result = json.load(response)
            raw = result["response"]
            translated = json.loads(raw)["translations"]
            if not isinstance(translated, list):
                raise ValueError("Qwen3 returned non-list translations payload.")
            with (work / f"{prefix}_model_output_chunk_{chunk_index:03}.json").open(
                "x", encoding="utf-8"
            ) as file:
                file.write(raw + "\n")
            return translated
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            KeyError,
            ValueError,
        ) as error:
            last_error = error
            if attempt == OLLAMA_MAX_RETRIES:
                break
            delay = OLLAMA_BASE_BACKOFF_SECONDS ** attempt
            time.sleep(delay)
    raise ValueError(
        f"Qwen3 {prefix} failed after {OLLAMA_MAX_RETRIES} attempts: {last_error}"
    )


def edit_source(
    source: str,
    language: str,
    work: Path,
    *,
    polish: bool = False,
    temperature: float = 0.0,
    speaker_labels: bool = True,
) -> str:
    segments = parse_srt(source)
    if language == "en" and not polish:
        return source
    inputs = []
    for index, segment in enumerate(segments, 1):
        text = segment["text"]
        if speaker_labels:
            text = re.sub(r"^\[[^\]]+\]\s*", "", text)
        inputs.append({"id": index, "text": text})
    instruction = (
        "Polish each English subtitle for grammar, clarity and readability without changing meaning."
        if polish else f"Translate each source subtitle into English. Source language code: {language}."
    )
    prefix = "polish" if polish else "translation"
    model = QWEN_POLISH_MODEL if polish else QWEN_TRANSLATE_MODEL
    translated: list[dict[str, Any]] = []
    for chunk_index, start in enumerate(range(0, len(inputs), OLLAMA_CHUNK_SIZE), 1):
        chunk = inputs[start:start + OLLAMA_CHUNK_SIZE]
        prompt = (
            instruction
            + " Read all cues for context, but edit each independently. "
            "Do not invent, combine, drop or repeat meaning. "
            "Return JSON with key 'translations', an array "
            "of objects with integer 'id' and nonempty English 'text' in the original order.\n"
            + json.dumps(chunk, ensure_ascii=False)
        )
        with (work / f"{prefix}_prompt_chunk_{chunk_index:03}.txt").open(
            "x", encoding="utf-8"
        ) as file:
            file.write(prompt)
        translated.extend(
            request_ollama_edits(
                prompt,
                model,
                temperature,
                prefix,
                chunk_index,
                work,
            )
        )
    if len(translated) != len(segments):
        raise ValueError("Qwen3 translation cue count differs from source.")
    blocks = re.split(r"\n\s*\n", source.strip())
    output = []
    for index, (block, item) in enumerate(zip(blocks, translated), 1):
        if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] != index:
            raise ValueError(f"Qwen3 returned an invalid cue ID at position {index}.")
        text = item.get("text")
        if not isinstance(text, str) or not text.strip() or "\n" in text or "\r" in text:
            raise ValueError(f"Qwen3 returned invalid text for cue {index}.")
        lines = block.splitlines()
        prefix = ""
        if speaker_labels:
            label = re.match(r"^\[[^\]]+\]", lines[2])
            prefix = f"{label.group(0)} " if label else ""
        output.append(f"{lines[0]}\n{lines[1]}\n{prefix}{text.strip()}")
    result = "\n\n".join(output) + "\n"
    if not reelsubs_core.structure_matches(
        source, result, speaker_labels=speaker_labels
    ):
        raise ValueError("Translation changed subtitle structure.")
    return result


def translate_source(
    source: str,
    language: str,
    work: Path,
    *,
    temperature: float = 0.0,
    speaker_labels: bool = True,
) -> str:
    return edit_source(
        source,
        language,
        work,
        temperature=temperature,
        speaker_labels=speaker_labels,
    )


def polish_source(
    source: str,
    work: Path,
    *,
    temperature: float = 0.0,
    speaker_labels: bool = True,
) -> str:
    return edit_source(
        source,
        "en",
        work,
        polish=True,
        temperature=temperature,
        speaker_labels=speaker_labels,
    )


def process(
    video: Path,
    output: Path,
    diarizer: Any,
    log: Callable[[str], None],
    profile: str = "balanced",
    reviewer: Callable[[Path, Path, Path, Path, Path], bool] | None = None,
    mode: str = "full",
    diarization: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    profile_name, settings = profile_settings(profile)
    mode_name, mode_config = mode_settings(mode)
    if output.exists():
        raise FileExistsError(f"Subtitle output already exists: {output}")
    with tempfile.TemporaryDirectory(prefix=f"{output.stem}_reelsubs-") as directory:
        work = Path(directory)
        stage = "initialization"
        try:
            check_cancelled(cancel_event)
            audio = work / "audio.wav"
            clean = work / "denoised.wav"
            stage = "audio extraction"
            log(f"Extracting audio: {video.name}")
            extraction = [
                ffmpeg_executable(), "-nostdin", "-hide_banner", "-loglevel",
                "error", "-n", "-i", str(video), "-vn", "-c:a", "pcm_s16le",
                "-ar", "44100", "-ac", "2", str(audio),
            ]
            if cancel_event is None:
                run_command(extraction, "FFmpeg extraction", work / "extract.log")
            else:
                run_command(
                    extraction,
                    "FFmpeg extraction",
                    work / "extract.log",
                    cancel_event,
                )
            check_cancelled(cancel_event)
            stage = "noise reduction"
            log(f"Applying '{profile_name}' processing profile.")
            denoise = [
                ffmpeg_executable(), "-nostdin", "-hide_banner", "-loglevel",
                "error", "-n", "-i", str(audio), "-af",
                settings["noise_filter"], "-c:a", "pcm_s16le", str(clean),
            ]
            if cancel_event is None:
                run_command(denoise, "Noise reduction", work / "denoise.log")
            else:
                run_command(
                    denoise, "Noise reduction", work / "denoise.log", cancel_event
                )
            check_cancelled(cancel_event)
            write_model_versions(work, mode_name)
            log(
                f"Output mode: {mode_name} ({mode_config['description']}); "
                f"profile: {profile_name}."
            )
            stage = "audio separation"
            log(f"Separating audio with Demucs {DEMUC_MODEL}.")
            if cancel_event is None:
                run_command(
                    demucs_command(clean, work / "separated"),
                    "Demucs",
                    work / "demucs.log",
                )
            else:
                run_command(
                    demucs_command(clean, work / "separated"),
                    "Demucs",
                    work / "demucs.log",
                    cancel_event,
                )
            check_cancelled(cancel_event)
            stem_dir = work / "separated/htdemucs/denoised"
            for stem in ("vocals", "drums", "bass", "other"):
                stem_path = stem_dir / f"{stem}.wav"
                if not stem_path.is_file() or stem_path.stat().st_size == 0:
                    raise RuntimeError(f"Demucs did not produce {stem}.wav.")
            stage = "transcription and subtitles"
            return finish(
                stem_dir / "vocals.wav",
                work,
                output,
                diarizer,
                log,
                profile_name,
                settings,
                reviewer,
                video,
                mode_name,
                diarization,
                cancel_event,
            )
        except ProcessingCancelled:
            raise
        except Exception as error:
            try:
                diagnostic_path = reelsubs_core.retain_diagnostic_bundle(
                    work,
                    error,
                    profile=profile_name,
                    mode=mode_name,
                    stage=stage,
                    private_paths=(video, output),
                )
                setattr(error, "diagnostics_path", diagnostic_path)
            except OSError as diagnostic_error:
                log(f"Could not retain diagnostic bundle: {diagnostic_error}")
            raise


def finish(vocals: Path, work: Path, output: Path, diarizer: Any,
           log: Callable[[str], None], profile: str,
           settings: dict[str, Any],
           reviewer: Callable[[Path, Path, Path, Path, Path], bool] | None = None,
           video: Path | None = None,
           mode: str = "full",
           diarization: dict[str, Any] | None = None,
           cancel_event: threading.Event | None = None) -> list[str]:
    mode_name, mode_config = mode_settings(mode)
    diarization_config = diarization_settings(diarization)
    log(f"Transcribing and aligning source language with WhisperX {WHISPERX_MODEL}.")
    check_cancelled(cancel_event)
    if cancel_event is None:
        segments, language, warnings = transcribe(vocals, work, log, settings)
    else:
        segments, language, warnings = transcribe(
            vocals, work, log, settings, cancel_event
        )
    check_cancelled(cancel_event)
    for segment in segments:
        if not all(key in segment for key in ("start", "end", "text")):
            raise ValueError("WhisperX produced a segment without cue timing or text.")
    check_duration(segments, audio_duration(vocals))
    if mode_config["speaker_labels"]:
        log("Running pyannote speaker diarization on vocals.")
        if diarizer is None:
            raise RuntimeError("Full mode requires a configured pyannote diarizer.")
        speaker_limits = {
            key: value
            for key in ("num_speakers", "min_speakers", "max_speakers")
            if (value := diarization_config[key]) is not None
        }
        annotation = diarizer(str(vocals), **speaker_limits)
        check_cancelled(cancel_event)
        turns = [(float(turn.start), float(turn.end), label)
                 for turn, _, label in annotation.itertracks(yield_label=True)]
        with (work / "speaker_segments.json").open("x", encoding="utf-8") as f:
            json.dump([{"start": start, "end": end, "speaker": label}
                       for start, end, label in turns], f, indent=2)
        source = reelsubs_core.build_srt(segments, turns)
    else:
        log("Skipping speaker diarization for this output mode.")
        source = reelsubs_core.build_transcript_srt(segments)
    parse_srt(source)
    with (work / "source.srt").open("x", encoding="utf-8") as f:
        f.write(source)
    if mode_config["translate"]:
        check_cancelled(cancel_event)
        log(f"Translating source cues from {language} to English with {QWEN_TRANSLATE_MODEL}.")
        translation_kwargs = {
            "temperature": settings["translation_temperature"],
        }
        if not mode_config["speaker_labels"]:
            translation_kwargs["speaker_labels"] = False
        translated = translate_source(
            source, language, work, **translation_kwargs
        )
    else:
        log("Keeping detected source language; translation is disabled.")
        translated = source
    check_cancelled(cancel_event)
    with (work / "translated.srt").open("x", encoding="utf-8") as f:
        f.write(translated)
    if settings["skip_polish"] or not mode_config["polish"]:
        log("Skipping polish stage for this output mode or profile.")
        polished = translated
    else:
        check_cancelled(cancel_event)
        log(f"Polishing English subtitles with {QWEN_POLISH_MODEL}.")
        polish_kwargs = {"temperature": settings["polish_temperature"]}
        if not mode_config["speaker_labels"]:
            polish_kwargs["speaker_labels"] = False
        polished = polish_source(translated, work, **polish_kwargs)
    check_cancelled(cancel_event)
    with (work / "final.srt").open("x", encoding="utf-8") as f:
        f.write(polished)
    parse_srt(polished)
    if not reelsubs_core.structure_matches(
        translated,
        polished,
        speaker_labels=mode_config["speaker_labels"],
    ):
        raise ValueError("Qwen3 changed cue count, timestamps, or speaker labels; candidate rejected.")
    warnings += quality_checks(polished)
    with (work / "quality_report.json").open("x", encoding="utf-8") as f:
        json.dump({"warnings": warnings, "word_timestamps": "source language only; see whisperx/vocals.json",
                   "text_editor_final_review": "pending approval",
                   "processing_profile": profile,
                   "processing_mode": mode_name,
                   "speaker_labels": mode_config["speaker_labels"],
                   "diarization": diarization_config,
                   "translated_to_english": mode_config["translate"] and language != "en"}, f, indent=2)
    if reviewer is not None and video is not None:
        check_cancelled(cancel_event)
        log(f"Waiting for approval of generated subtitles: {output}")
        approved = reviewer(
            video,
            output,
            work / "source.srt",
            work / "audio.wav",
            work / "final.srt",
        )
        if not approved:
            return warnings
        check_cancelled(cancel_event)
        approved_text = (work / "final.srt").read_text(encoding="utf-8-sig")
        parse_srt(approved_text)
        final_text = approved_text
    else:
        final_text = polished
    with output.open("x", encoding="utf-8") as f:
        f.write(final_text.rstrip() + "\n")
    return warnings


def process_batch(
    gui: Any,
    jobs: list[tuple[Path, Path]],
    token: str,
    profile: str = "balanced",
    max_workers: int = 1,
    mode: str = "full",
    diarization: dict[str, Any] | None = None,
) -> None:
    ollama_server: ollama_runtime.OllamaServer | None = None
    cancel_event = getattr(gui, "cancel_event", None)
    try:
        check_cancelled(cancel_event)
        profile_name, _ = profile_settings(profile)
        mode_name, mode_config = mode_settings(mode)
        diarization_config = diarization_settings(diarization)
        ffmpeg_executable()
        whisperx_executable()
        check_cancelled(cancel_event)
        if mode_config["translate"]:
            ollama_server = ollama_runtime.OllamaServer()
            ollama_server.__enter__()
            check_cancelled(cancel_event)
            ready, reason = reelsubs_core.check_ollama()
            if not ready:
                raise RuntimeError(f"Ollama/Qwen3 is required: {reason}")
        if mode_config["speaker_labels"]:
            reelsubs_core.ensure_torchaudio_legacy_io()
            reelsubs_core.ensure_huggingface_hub_auth_compatibility()
            reelsubs_core.ensure_pyannote_checkpoint_compatibility()
            from pyannote.audio import Pipeline
        else:
            Pipeline = None

        local_state = threading.local()

        def diarizer_for_thread() -> Any:
            if Pipeline is None:
                return None
            pipeline = getattr(local_state, "pipeline", None)
            if pipeline is None:
                parameters = inspect.signature(Pipeline.from_pretrained).parameters
                auth_argument = "token" if "token" in parameters else "use_auth_token"
                pipeline = Pipeline.from_pretrained(
                    PYANNOTE_MODEL, **{auth_argument: token}
                )
                if pipeline is None:
                    raise RuntimeError(
                        "Could not load pyannote diarization; verify model access."
                    )
                instantiate = getattr(pipeline, "instantiate", None)
                if callable(instantiate):
                    instantiate(
                        {
                            "segmentation": {
                                "min_duration_off": diarization_config[
                                    "min_duration_off"
                                ],
                            },
                            "clustering": {
                                "method": diarization_config["clustering_method"],
                                "min_cluster_size": diarization_config[
                                    "clustering_min_cluster_size"
                                ],
                                "threshold": diarization_config[
                                    "clustering_threshold"
                                ],
                            },
                        }
                    )

                def diarize(audio: str, **speaker_limits: int) -> Any:
                    import torchaudio

                    waveform, sample_rate = torchaudio.load(audio)
                    return pipeline(
                        {"waveform": waveform, "sample_rate": sample_rate},
                        **speaker_limits,
                    )

                local_state.pipeline = diarize
            return local_state.pipeline

        requested_workers = 2 if max_workers >= 2 else 1

        def review_output(
            video: Path,
            output: Path,
            source_srt: Path,
            audio_wav: Path,
            english_srt: Path,
        ) -> bool:
            completed = threading.Event()
            request: dict[str, Any] = {
                "video": video,
                "output": output,
                "source_srt": source_srt,
                "audio_wav": audio_wav,
                "english_srt": english_srt,
                "completed": completed,
                "approved": False,
                "processing_mode": mode_name,
                "cancel_event": cancel_event,
            }
            gui.events.put(("review_srt", request))
            completed.wait()
            return bool(request["approved"])

        def process_job(video: Path, output: Path) -> tuple[str, Path, list[str] | str]:
            check_cancelled(cancel_event)
            if output.exists():
                return "skipped", output, []
            arguments = (
                video,
                output,
                diarizer_for_thread(),
                lambda message: gui.events.put(("log", message)),
                profile_name,
                review_output,
                mode_name,
                diarization_config,
            )
            if cancel_event is None:
                warnings = process(*arguments)
            else:
                warnings = process(*arguments, cancel_event=cancel_event)
            if not output.exists():
                check_cancelled(cancel_event)
                return "deleted", output, warnings
            return "completed", output, warnings

        failures = []
        completed = skipped = deleted = cancelled = 0
        gui.events.put(("log", f"Processing profile: {profile_name}"))
        gui.events.put(
            ("log", f"Output mode: {mode_name} ({mode_config['description']})")
        )
        gui.events.put(("log", f"Queue workers: {requested_workers}"))
        if mode_config["speaker_labels"]:
            limits = [
                f"{key}={value}"
                for key in ("num_speakers", "min_speakers", "max_speakers")
                if (value := diarization_config[key]) is not None
            ]
            gui.events.put(
                (
                    "log",
                    "Diarization tuning: "
                    + (
                        ", ".join(limits)
                        if limits
                        else "speaker count=automatic"
                    )
                    + f"; clustering threshold={diarization_config['clustering_threshold']:.3f}"
                    + f"; min cluster={diarization_config['clustering_min_cluster_size']}"
                    + f"; gap fill={diarization_config['min_duration_off']:.2f}s.",
                )
            )
        if requested_workers == 1:
            for video, output in jobs:
                if cancel_event is not None and cancel_event.is_set():
                    break
                if output.exists():
                    gui.events.put(("log", f"Skipping existing file: {output}"))
                    skipped += 1
                    continue
                try:
                    status, saved_output, warnings = process_job(video, output)
                    if status == "deleted":
                        deleted += 1
                        gui.events.put(("log", f"Deleted generated subtitles for {video}."))
                        continue
                    completed += 1
                    gui.events.put(
                        ("log", f"Approved and saved verified subtitles: {saved_output}.")
                    )
                    for warning in warnings:
                        gui.events.put(("log", warning))
                except ProcessingCancelled:
                    cancelled += 1
                    gui.events.put(("log", f"Cancelled processing: {video}"))
                    break
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                    failures.append(
                        f"{video}: {type(error).__name__}: "
                        f"{reelsubs_core.processing_error_message(error)}"
                    )
                    gui.events.put(("log", f"Failed: {failures[-1]}"))
        else:
            with ThreadPoolExecutor(max_workers=requested_workers) as executor:
                future_to_job = {
                    executor.submit(process_job, video, output): (video, output)
                    for video, output in jobs
                }
                for future in as_completed(future_to_job):
                    video, output = future_to_job[future]
                    try:
                        status, saved_output, warnings = future.result()
                        if status == "skipped":
                            skipped += 1
                            gui.events.put(("log", f"Skipping existing file: {output}"))
                            continue
                        if status == "deleted":
                            deleted += 1
                            gui.events.put(
                                ("log", f"Deleted generated subtitles for {video}.")
                            )
                            continue
                        completed += 1
                        gui.events.put(
                            ("log", f"Approved and saved verified subtitles: {saved_output}.")
                        )
                        for warning in warnings:
                            gui.events.put(("log", warning))
                    except ProcessingCancelled:
                        cancelled += 1
                        gui.events.put(("log", f"Cancelled processing: {video}"))
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                        failures.append(
                            f"{video}: {type(error).__name__}: "
                            f"{reelsubs_core.processing_error_message(error)}"
                        )
                        gui.events.put(("log", f"Failed: {failures[-1]}"))
        was_cancelled = cancel_event is not None and cancel_event.is_set()
        interrupted = (
            f" {cancelled} active job(s) interrupted." if cancelled else ""
        )
        message = (
            f"{'Processing cancelled. ' if was_cancelled else ''}"
            f"Approved {completed} review draft(s); {skipped} skipped; "
            f"{deleted} deleted.{interrupted}"
        )
        if failures:
            gui.events.put(("error", message + "\n" + "\n".join(failures)))
        elif was_cancelled:
            gui.events.put(("cancelled", message))
        else:
            gui.events.put(("done", message))
    except ProcessingCancelled:
        gui.events.put(("cancelled", "Processing cancelled."))
    except Exception as error:
        if not getattr(error, "diagnostics_path", None):
            try:
                diagnostic_path = reelsubs_core.retain_diagnostic_bundle(
                    None,
                    error,
                    profile=profile,
                    mode=mode,
                    stage="queue initialization",
                    private_paths=tuple(path for job in jobs for path in job),
                )
                setattr(error, "diagnostics_path", diagnostic_path)
            except OSError:
                pass
        gui.events.put(
            (
                "error",
                f"Standard pipeline failed: {type(error).__name__}: "
                f"{reelsubs_core.processing_error_message(error)}",
            )
        )
    finally:
        try:
            if ollama_server is not None:
                ollama_server.__exit__(None, None, None)
        finally:
            gui.events.put(("worker_stopped", ""))
