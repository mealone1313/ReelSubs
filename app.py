#!/usr/bin/env python3
"""Desktop video transcription and speaker diarization app."""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import tkinter as tk
import tkinter.font as tkfont
import wave
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any

SRT_TIMESTAMP_PATTERN = re.compile(
    r"^\d{2}:\d{2}:\d{2},\d{3}\s-->\s\d{2}:\d{2}:\d{2},\d{3}$"
)
UI_ZOOM = 1.0
MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v",
    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
}

LIGHT_COLORS = {
    "background": "#2F040E",
    "panel": "#4E1B1D",
    "panel_accent": "#6B3338",
    "field": "#120305",
    "text": "#FFFFD3",
    "text_on_accent": "#2F040E",
    "muted": "#FFD8A8",
    "terracotta": "#FFB800",
    "amber": "#FF69B4",
    "highlight": "#FFD700",
    "border": "#8D4C32",
    "disabled": "#A47768",
    "log_background": "#120305",
    "log_text": "#FFD8A8",
}

DARK_COLORS = {
    "background": "#000510",
    "panel": "#1F1F2E",
    "panel_accent": "#00BFFF",
    "field": "#0B1020",
    "text": "#ADD8E6",
    "text_on_accent": "#000510",
    "muted": "#85AAB7",
    "terracotta": "#00FFFF",
    "amber": "#FF1493",
    "highlight": "#00BFFF",
    "border": "#3B4561",
    "disabled": "#61717C",
    "log_background": "#050917",
    "log_text": "#ADD8E6",
}


class MediaQueue(ttk.Treeview):
    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(
            parent,
            columns=("file", "status"),
            displaycolumns=("file", "status"),
            show="",
            selectmode="extended",
            style="Queue.Treeview",
        )
        self.column("file", minwidth=260, stretch=True)
        self.column("status", width=100, minwidth=90, stretch=False, anchor="center")

    def insert(self, index: Any, text: str) -> str:
        del index
        return super().insert("", "end", values=(text, "READY"))

    def size(self) -> int:
        return len(self.get_children())

    def curselection(self) -> tuple[int, ...]:
        selected = set(self.selection())
        return tuple(
            index
            for index, item in enumerate(self.get_children())
            if item in selected
        )

    def selection_set(self, index: int) -> None:
        super().selection_set(self.get_children()[index])

    def delete(self, first: Any, last: Any | None = None) -> None:
        items = list(self.get_children())
        if last == "end":
            if items:
                super().delete(*items)
            return
        super().delete(items[int(first)])

    def get(self, index: int) -> str:
        return str(self.item(self.get_children()[index], "values")[0])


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
    """Return the speaker with the greatest time overlap with a transcript segment."""
    best_speaker = "UNKNOWN"
    greatest_overlap = 0.0
    for turn_start, turn_end, speaker in turns:
        overlap = max(0.0, min(end, turn_end) - max(start, turn_start))
        if overlap > greatest_overlap:
            greatest_overlap = overlap
            best_speaker = speaker
    return best_speaker


def build_srt(
    segments: list[dict[str, Any]], turns: list[tuple[float, float, str]]
) -> str:
    entries = []
    for segment in segments:
        start = float(segment["start"])
        end = float(segment["end"])
        text = str(segment["text"]).strip()
        speaker = speaker_for_segment(start, end, turns)
        if speaker.startswith("SPEAKER_"):
            number = int(speaker.replace("SPEAKER_", "")) + 1
            speaker = f"Speaker {number}"
        entries.append(
            f"{len(entries) + 1}\n"
            f"{format_srt_time(start)} --> {format_srt_time(end)}\n"
            f"[{speaker}] {text}\n"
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
    result = subprocess.run(
        ["ollama", "run", "qwen3", "--think=false"],
        input=prompt,
        capture_output=True,
        text=True,
        check=True,
    )

    return result.stdout.strip()


def check_ollama() -> tuple[bool, str]:
    """Report whether the Ollama command, its server and the qwen3 model are usable."""
    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
    except FileNotFoundError:
        return False, "the ollama command was not found on PATH"
    except subprocess.TimeoutExpired:
        return False, "the Ollama server did not respond"
    except subprocess.CalledProcessError as error:
        details = (error.stderr or "").strip() or str(error)
        return False, f"the Ollama server is not running ({details})"
    if not re.search(r"^qwen3(:|\s)", result.stdout, re.MULTILINE):
        return False, "the qwen3 model is not installed (run: ollama pull qwen3)"
    return True, "Ollama and qwen3 are ready"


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


def structure_matches(source_srt: str, new_srt: str) -> bool:
    """Check that numbers, timestamps and speaker labels survived editing."""

    def skeleton(text: str) -> list[tuple[str, str, str]]:
        entries = []
        for block in re.split(r"\n\s*\n", text.strip()):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if len(lines) < 3:
                return []
            label = re.match(r"\[[^\]]+\]", lines[2])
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
    if not structure_matches(source_text, english_text):
        raise ValueError(
            "The source and English SRT files must have matching cue numbers, "
            "timestamps, and speaker labels."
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
    from types import SimpleNamespace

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


class ReelSubsApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        current_scaling = self.root.tk.call("tk", "scaling")
        if isinstance(current_scaling, (int, float, str)):
            self.root.tk.call("tk", "scaling", float(current_scaling) * UI_ZOOM)
        self.root.title("ReelSubs")
        self.icon = tk.PhotoImage(file=Path(__file__).parent / "icons" / "reelsubs.png")
        self.root.iconphoto(True, self.icon)
        self.root.minsize(1000, 700)
        self.root.geometry("1210x728")
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.video_paths: list[Path] = []
        self.output_directory = tk.StringVar()
        self.processing_profile = tk.StringVar(value="balanced")
        self.parallel_queue_mode = tk.BooleanVar(value=False)
        self.dark_mode = tk.BooleanVar(value=False)
        self.colors = LIGHT_COLORS
        self.token = tk.StringVar(value=load_saved_token())
        self.model_access_accepted = tk.BooleanVar(
            value=is_model_access_accepted()
        )
        self.reference_library_count = tk.StringVar()
        self._build_ui()
        self._refresh_reference_library_count()
        self.root.after(100, self._drain_events)

    def _configure_theme(self) -> None:
        colors = self.colors
        self.root.configure(background=colors["background"])
        self.root.option_add("*TCombobox*Listbox.background", colors["field"])
        self.root.option_add("*TCombobox*Listbox.foreground", colors["text"])
        self.root.option_add(
            "*TCombobox*Listbox.selectBackground", colors["panel_accent"]
        )
        self.root.option_add("*TCombobox*Listbox.selectForeground", colors["text"])

        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=self.fonts["body"])
        style.configure("TFrame", background=colors["background"])
        style.configure("Panel.TFrame", background=colors["panel"])
        style.configure(
            "Card.TFrame",
            background=colors["panel"],
            bordercolor=colors["border"],
            lightcolor=colors["panel"],
            darkcolor=colors["border"],
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "BrandMark.TFrame",
            background=colors["panel"],
            bordercolor=colors["terracotta"],
            lightcolor=colors["terracotta"],
            darkcolor=colors["terracotta"],
            relief="solid",
            borderwidth=2,
        )
        style.configure(
            "BrandMark.TLabel",
            background=colors["panel"],
            foreground=colors["terracotta"],
            font=self.fonts["brand"],
            anchor="center",
            padding=(18, 12),
        )
        style.configure(
            "TLabel", background=colors["background"], foreground=colors["text"]
        )
        style.configure(
            "Title.TLabel",
            font=self.fonts["title"],
            foreground=colors["text"],
        )
        style.configure(
            "Subtitle.TLabel",
            foreground=colors["terracotta"],
            font=self.fonts["body"],
        )
        style.configure(
            "Tagline.TLabel",
            foreground=colors["muted"],
            font=self.fonts["body"],
        )
        style.configure(
            "Section.TLabel",
            background=colors["panel"],
            foreground=colors["terracotta"],
            font=self.fonts["card_heading"],
        )
        style.configure(
            "Panel.TLabel",
            background=colors["panel"],
            foreground=colors["text"],
            font=self.fonts["body"],
        )
        style.configure(
            "Hint.TLabel",
            background=colors["panel"],
            foreground=colors["muted"],
            font=self.fonts["body"],
        )
        style.configure(
            "TButton",
            background=colors["panel"],
            foreground=colors["text"],
            bordercolor=colors["border"],
            lightcolor=colors["panel"],
            darkcolor=colors["border"],
            padding=(15, 9),
            font=self.fonts["controls"],
        )
        style.map(
            "TButton",
            background=[
                ("disabled", colors["panel_accent"]),
                ("pressed", colors["panel_accent"]),
                ("active", colors["panel_accent"]),
            ],
            foreground=[("disabled", colors["disabled"])],
        )
        style.configure(
            "Accent.TButton",
            background=colors["terracotta"],
            foreground=colors["text_on_accent"],
            bordercolor=colors["terracotta"],
            lightcolor=colors["terracotta"],
            darkcolor=colors["terracotta"],
            font=self.fonts["controls"],
            padding=(22, 11),
        )
        style.map(
            "Accent.TButton",
            background=[
                ("disabled", colors["border"]),
                ("pressed", colors["terracotta"]),
                ("active", colors["amber"]),
            ],
            foreground=[
                ("disabled", colors["panel"]),
                ("!disabled", colors["text_on_accent"]),
            ],
        )
        style.configure(
            "TEntry",
            fieldbackground=colors["field"],
            foreground=colors["text"],
            insertcolor=colors["text"],
            bordercolor=colors["border"],
            lightcolor=colors["field"],
            darkcolor=colors["border"],
            padding=9,
            font=self.fonts["body"],
        )
        style.configure(
            "TCombobox",
            fieldbackground=colors["field"],
            foreground=colors["text"],
            background=colors["panel"],
            arrowcolor=colors["terracotta"],
            bordercolor=colors["border"],
            padding=8,
            font=self.fonts["body"],
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", colors["field"])],
            foreground=[("readonly", colors["text"])],
            selectbackground=[("readonly", colors["field"])],
            selectforeground=[("readonly", colors["text"])],
        )
        style.configure(
            "TCheckbutton",
            background=colors["panel"],
            foreground=colors["text"],
            indicatorbackground=colors["field"],
            indicatorcolor=colors["terracotta"],
            font=self.fonts["controls"],
        )
        style.map(
            "TCheckbutton",
            background=[("active", colors["panel"])],
            foreground=[("disabled", colors["disabled"])],
            indicatorbackground=[
                ("selected", colors["terracotta"]),
                ("!selected", colors["field"]),
            ],
            indicatorcolor=[
                ("selected", colors["text_on_accent"]),
                ("!selected", colors["terracotta"]),
            ],
        )
        style.configure(
            "Footer.TCheckbutton",
            background=colors["background"],
            foreground=colors["muted"],
            indicatorbackground=colors["field"],
            indicatorcolor=colors["terracotta"],
            font=self.fonts["controls"],
        )
        style.map(
            "Footer.TCheckbutton",
            background=[
                ("active", colors["background"]),
                ("!active", colors["background"]),
            ],
            foreground=[("disabled", colors["disabled"])],
            indicatorbackground=[
                ("selected", colors["terracotta"]),
                ("!selected", colors["field"]),
            ],
            indicatorcolor=[
                ("selected", colors["text_on_accent"]),
                ("!selected", colors["terracotta"]),
            ],
        )
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=colors["panel_accent"],
            background=colors["amber"],
            bordercolor=colors["border"],
            lightcolor=colors["highlight"],
            darkcolor=colors["terracotta"],
        )
        style.configure(
            "Queue.Treeview",
            background=colors["field"],
            fieldbackground=colors["field"],
            foreground=colors["text"],
            bordercolor=colors["border"],
            lightcolor=colors["field"],
            darkcolor=colors["border"],
            rowheight=28,
            font=self.fonts["body"],
        )
        style.map(
            "Queue.Treeview",
            background=[("selected", colors["panel_accent"])],
            foreground=[("selected", colors["text"])],
        )
        style.configure(
            "Vertical.TScrollbar",
            background=colors["border"],
            troughcolor=colors["field"],
            arrowcolor=colors["text"],
            bordercolor=colors["border"],
            lightcolor=colors["panel"],
            darkcolor=colors["border"],
        )
        style.map(
            "Vertical.TScrollbar",
            background=[("active", colors["terracotta"])],
            lightcolor=[("active", colors["amber"])],
            darkcolor=[("active", colors["terracotta"])],
        )

        self._apply_native_widget_theme()

    def _apply_native_widget_theme(self) -> None:
        colors = self.colors
        if hasattr(self, "content_scroll"):
            self.content_scroll.configure(background=colors["background"])
        if hasattr(self, "media_list"):
            self.media_list.tag_configure("ready", foreground=colors["terracotta"])
        if hasattr(self, "log"):
            self.log.configure(
                background=colors["log_background"],
                foreground=colors["log_text"],
                insertbackground=colors["log_text"],
                selectbackground=colors["amber"],
                selectforeground=colors["text"],
                highlightbackground=colors["border"],
                highlightcolor=colors["highlight"],
            )

    def _toggle_dark_mode(self) -> None:
        self.colors = DARK_COLORS if self.dark_mode.get() else LIGHT_COLORS
        self._configure_theme()

    def _build_ui(self) -> None:
        self.fonts = {
            "body": tkfont.Font(
                self.root, family="Liberation Sans", size=13
            ),
            "controls": tkfont.Font(
                self.root, family="Liberation Sans", size=13, weight="bold"
            ),
            "card_heading": tkfont.Font(
                self.root, family="Liberation Sans", size=14, weight="bold"
            ),
            "table_heading": tkfont.Font(
                self.root, family="Liberation Sans", size=12, weight="bold"
            ),
            "title": tkfont.Font(
                self.root, family="Liberation Sans", size=27, weight="bold"
            ),
            "page_heading": tkfont.Font(
                self.root, family="Liberation Sans", size=26, weight="bold"
            ),
            "brand": tkfont.Font(
                self.root, family="Liberation Sans", size=21, weight="bold"
            ),
            "fixed": tkfont.Font(
                self.root, family="Liberation Mono", size=13
            ),
            "file_picker": tkfont.Font(
                self.root, family="Liberation Sans", size=18, weight="bold"
            ),
        }
        self._configure_theme()
        shell = ttk.Frame(self.root)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(0, weight=1)
        content_scroll = tk.Canvas(
            shell,
            background=self.colors["background"],
            highlightthickness=0,
            borderwidth=0,
        )
        content_scroll.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(
            shell, orient="vertical", command=content_scroll.yview
        )
        scrollbar.grid(row=0, column=1, sticky="ns")
        horizontal_scrollbar = ttk.Scrollbar(
            shell, orient="horizontal", command=content_scroll.xview
        )
        horizontal_scrollbar.grid(row=1, column=0, sticky="ew")
        content_scroll.configure(
            yscrollcommand=scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        self.content_scroll = content_scroll
        frame = ttk.Frame(content_scroll, padding=(28, 20))
        content_window = content_scroll.create_window(0, 0, anchor="nw", window=frame)

        def update_scroll_region(_event: tk.Event | None = None) -> None:
            content_width = max(
                frame.winfo_reqwidth(), content_scroll.winfo_width()
            )
            content_height = max(
                frame.winfo_reqheight(), content_scroll.winfo_height()
            )
            content_scroll.itemconfigure(
                content_window, width=content_width, height=content_height
            )
            content_scroll.configure(scrollregion=(0, 0, content_width, content_height))

        def scroll_content(event: tk.Event) -> None:
            direction = -1 if event.delta > 0 else 1
            content_scroll.yview_scroll(direction, "units")

        frame.bind("<Configure>", update_scroll_region)
        content_scroll.bind("<Configure>", update_scroll_region)
        content_scroll.bind_all("<MouseWheel>", scroll_content)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)
        frame.rowconfigure(3, weight=2)

        header = ttk.Frame(frame)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        header.columnconfigure(1, weight=1)
        brand_mark = ttk.Frame(header, style="BrandMark.TFrame")
        brand_mark.grid(row=0, column=0, rowspan=3, padx=(0, 15), sticky="w")
        ttk.Label(brand_mark, text="R•", style="BrandMark.TLabel").pack()
        ttk.Label(
            header,
            text="SPEAKER-LABELED SUBTITLES",
            style="Subtitle.TLabel",
        ).grid(row=0, column=1, sticky="sw")
        ttk.Label(header, text="ReelSubs", style="Title.TLabel").grid(
            row=1, column=1, sticky="w"
        )
        ttk.Label(
            header,
            text=(
                "Transcribe, identify speakers, and prepare polished English "
                "subtitles."
            ),
            style="Tagline.TLabel",
        ).grid(row=2, column=1, sticky="nw", pady=(4, 0))

        queue_content = ttk.Frame(frame, style="Card.TFrame", padding=12)
        queue_content.grid(row=1, column=0, sticky="nsew", pady=(0, 10))
        queue_content.columnconfigure(0, weight=1)
        queue_content.rowconfigure(2, weight=1)
        queue_header = ttk.Frame(queue_content, style="Panel.TFrame")
        queue_header.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        queue_header.columnconfigure(0, weight=1)
        ttk.Label(
            queue_header, text="01 / MEDIA QUEUE", style="Section.TLabel"
        ).grid(row=0, column=0, sticky="w")
        queue_actions = ttk.Frame(queue_content, style="Panel.TFrame")
        queue_actions.grid(row=1, column=0, sticky="w", pady=(0, 8))
        ttk.Button(
            queue_actions, text="+ Add files", command=self._choose_input
        ).grid(row=0, column=0, padx=(0, 8))
        ttk.Button(
            queue_actions,
            text="Remove selected",
            command=self._remove_selected,
        ).grid(row=0, column=1, padx=(0, 8))
        ttk.Button(
            queue_actions, text="Clear list", command=self._clear_list
        ).grid(row=0, column=2)
        queue_list = ttk.Frame(queue_content, style="Panel.TFrame")
        queue_list.grid(row=2, column=0, sticky="nsew")
        queue_list.columnconfigure(0, weight=1)
        queue_list.rowconfigure(0, weight=1)
        self.media_list = MediaQueue(queue_list)
        self.media_list.configure(height=2)
        self.media_list.grid(row=0, column=0, sticky="nsew")
        queue_scroll = ttk.Scrollbar(queue_list, orient="vertical", command=self.media_list.yview)
        queue_scroll.grid(row=0, column=1, sticky="ns")
        self.media_list.configure(yscrollcommand=queue_scroll.set)

        settings = ttk.Frame(frame, style="Card.TFrame", padding=12)
        settings.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        settings.columnconfigure(1, weight=1)
        settings.columnconfigure(3, weight=1)
        ttk.Label(settings, text="02  /  SUBTITLE SETTINGS", style="Section.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6)
        )
        ttk.Label(
            settings,
            text="Approved final SRT files are always saved beside the source media.",
            style="Hint.TLabel",
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 2))
        ttk.Label(settings, text="Processing profile", style="Panel.TLabel").grid(
            row=2, column=0, sticky="w", pady=2
        )
        self.profile_combo = ttk.Combobox(
            settings,
            textvariable=self.processing_profile,
            state="readonly",
            values=("quality", "balanced", "fast"),
        )
        self.profile_combo.grid(row=2, column=1, sticky="w", padx=(12, 8))
        self.profile_combo.current(1)
        ttk.Label(
            settings,
            text="Quality = slower; Fast = skips polish stage.",
            style="Hint.TLabel",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 2))
        ttk.Checkbutton(
            settings,
            text="Enable 2-worker parallel queue mode (experimental)",
            variable=self.parallel_queue_mode,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(0, 4))

        ttk.Label(settings, text="Hugging Face token", style="Panel.TLabel").grid(
            row=2, column=2, sticky="w", padx=(12, 0), pady=2
        )
        ttk.Entry(settings, textvariable=self.token, show="•").grid(
            row=2, column=3, sticky="ew", padx=(12, 0)
        )
        ttk.Label(
            settings,
            text="Human-verified reference SRT library",
            style="Section.TLabel",
        ).grid(row=3, column=2, columnspan=2, sticky="w", padx=(12, 0))
        ttk.Label(
            settings, textvariable=self.reference_library_count,
            style="Hint.TLabel",
        ).grid(row=4, column=2, columnspan=2, sticky="w", padx=(12, 0), pady=(0, 2))
        reference_actions = ttk.Frame(settings, style="Panel.TFrame")
        reference_actions.grid(row=5, column=2, columnspan=2, sticky="w", padx=(12, 0))
        ttk.Button(
            reference_actions,
            text="Import source + English SRT…",
            command=self._import_reference_entry,
        ).grid(row=0, column=0)
        ttk.Button(
            reference_actions,
            text="Open library folder…",
            command=self._open_reference_library,
        ).grid(row=0, column=1, padx=(8, 0))

        ttk.Checkbutton(
            settings,
            text="I have accepted the pyannote model conditions on Hugging Face",
            variable=self.model_access_accepted,
            command=self._save_model_access_acceptance,
        ).grid(row=5, column=0, columnspan=2, sticky="w")
        ttk.Label(
            settings, text="WhisperX large-v3 transcription and English subtitles.",
            style="Hint.TLabel",
        ).grid(row=6, column=0, columnspan=4, sticky="w", pady=(4, 0))
        activity = ttk.Frame(frame, style="Card.TFrame", padding=12)
        activity.grid(row=3, column=0, sticky="nsew")
        activity.columnconfigure(0, weight=1)
        activity.rowconfigure(1, weight=1)
        ttk.Label(activity, text="03  /  ACTIVITY", style="Section.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8)
        )
        self.log = tk.Text(
            activity, height=3, wrap="word", state="disabled",
            background=self.colors["log_background"],
            foreground=self.colors["log_text"],
            insertbackground=self.colors["log_text"],
            selectbackground=self.colors["amber"],
            selectforeground=self.colors["text"], highlightthickness=1,
            highlightbackground=self.colors["border"],
            highlightcolor=self.colors["highlight"],
            borderwidth=0, padx=14, pady=10, font=self.fonts["body"],
        )
        self.log.grid(row=1, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(activity, orient="vertical", command=self.log.yview)
        log_scroll.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=log_scroll.set)

        footer = ttk.Frame(frame)
        footer.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        footer.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(footer, mode="indeterminate")
        self.progress.grid(row=0, column=0, sticky="ew", padx=(0, 14))
        self.start_button = ttk.Button(
            footer,
            text="▶ Process media queue",
            command=self._start,
            style="Accent.TButton",
        )
        self.start_button.grid(row=0, column=1, sticky="e")
        self.folder_button = ttk.Button(
            footer, text="Process MP4 folder…", command=self._choose_folder
        )
        self.folder_button.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self.dark_mode_toggle = ttk.Checkbutton(
            footer,
            text="Dark mode",
            variable=self.dark_mode,
            command=self._toggle_dark_mode,
            style="Footer.TCheckbutton",
        )
        self.dark_mode_toggle.grid(
            row=1, column=0, columnspan=3, sticky="e", pady=(8, 0)
        )
    def _choose_input(self) -> None:
        selected = self._choose_media_files()
        for path in selected:
            video = Path(path)
            if video not in self.video_paths:
                self.video_paths.append(video)
                self.media_list.insert("end", str(video))

    def _choose_media_files(self) -> tuple[str, ...]:
        dialog = tk.Toplevel(self.root)
        dialog.title("Add media files")
        dialog.transient(self.root)
        dialog.geometry("1100x700")
        dialog.minsize(900, 550)
        dialog.configure(background=self.colors["background"])
        selected_files: list[str] = []
        current_directory = Path.home()

        content = ttk.Frame(dialog, style="Panel.TFrame", padding=18)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.rowconfigure(2, weight=1)

        path_value = tk.StringVar(value=str(current_directory))
        path_entry = tk.Entry(
            content,
            textvariable=path_value,
            font=self.fonts["file_picker"],
            background=self.colors["field"],
            foreground=self.colors["text"],
            insertbackground=self.colors["text"],
            highlightbackground=self.colors["border"],
            highlightcolor=self.colors["terracotta"],
            relief="flat",
            borderwidth=6,
        )
        path_entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        ttk.Button(
            content,
            text="Open",
            command=lambda: populate(Path(path_value.get()).expanduser()),
        ).grid(row=0, column=1)
        navigation = ttk.Frame(content, style="Panel.TFrame")
        navigation.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 10))
        ttk.Button(
            navigation,
            text="Up",
            command=lambda: populate(current_directory.parent),
        ).grid(row=0, column=0)
        ttk.Button(
            navigation,
            text="Home",
            command=lambda: populate(Path.home()),
        ).grid(row=0, column=1, padx=(10, 0))

        tree_frame = ttk.Frame(content, style="Panel.TFrame")
        tree_frame.grid(row=2, column=0, columnspan=2, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(
            tree_frame,
            columns=("name",),
            show="headings",
            selectmode="extended",
            style="FilePicker.Treeview",
        )
        tree.heading("name", text="Name")
        tree.column("name", stretch=True)
        tree.grid(row=0, column=0, sticky="nsew")
        tree_scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=tree.yview
        )
        tree_scroll.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=tree_scroll.set)

        style = ttk.Style(dialog)
        style.configure(
            "FilePicker.Treeview",
            background=self.colors["field"],
            fieldbackground=self.colors["field"],
            foreground=self.colors["text"],
            bordercolor=self.colors["border"],
            rowheight=48,
            font=self.fonts["file_picker"],
        )
        style.configure(
            "FilePicker.Treeview.Heading",
            background=self.colors["panel_accent"],
            foreground=self.colors["text"],
            font=self.fonts["file_picker"],
        )
        style.map(
            "FilePicker.Treeview",
            background=[("selected", self.colors["terracotta"])],
            foreground=[("selected", self.colors["text_on_accent"])],
        )
        tree.tag_configure(
            "file",
            font=self.fonts["file_picker"],
            foreground=self.colors["text"],
        )
        tree.tag_configure(
            "selected_file",
            font=self.fonts["file_picker"],
            foreground=self.colors["text_on_accent"],
        )

        def populate(directory: Path) -> None:
            nonlocal current_directory
            if not directory.is_dir():
                messagebox.showerror(
                    "Folder not found", f"Folder not found: {directory}", parent=dialog
                )
                return
            current_directory = directory
            path_value.set(str(directory))
            tree.delete(*tree.get_children())
            try:
                entries = sorted(
                    directory.iterdir(),
                    key=lambda entry: (not entry.is_dir(), entry.name.lower()),
                )
            except OSError as error:
                messagebox.showerror(
                    "Could not open folder", str(error), parent=dialog
                )
                return
            for entry in entries:
                if entry.is_dir() or entry.suffix.lower() in MEDIA_EXTENSIONS:
                    tree.insert(
                        "",
                        "end",
                        iid=str(entry),
                        values=(f"{entry.name}/" if entry.is_dir() else entry.name,),
                        tags=("file",),
                    )

        def open_selected(_event: tk.Event | None = None) -> None:
            selection = tree.selection()
            if len(selection) == 1:
                selected_path = Path(selection[0])
                if selected_path.is_dir():
                    populate(selected_path)

        def accept() -> None:
            selected_files.extend(
                item for item in tree.selection() if Path(item).is_file()
            )
            dialog.destroy()

        actions = ttk.Frame(content, style="Panel.TFrame")
        actions.grid(row=3, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(actions, text="Cancel", command=dialog.destroy).grid(
            row=0, column=0
        )
        ttk.Button(
            actions, text="Add selected files", command=accept, style="Accent.TButton"
        ).grid(row=0, column=1, padx=(10, 0))

        tree.bind("<Double-1>", open_selected)
        path_entry.bind("<Return>", lambda _: populate(Path(path_value.get()).expanduser()))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        populate(current_directory)
        dialog.grab_set()
        path_entry.focus_set()
        self.root.wait_window(dialog)
        return tuple(selected_files)

    def _remove_selected(self) -> None:
        selected = list(self.media_list.curselection())
        for index in reversed(selected):
            self.media_list.delete(index)
            del self.video_paths[index]

    def _clear_list(self) -> None:
        self.video_paths.clear()
        self.media_list.delete(0, "end")

    def _choose_output(self) -> None:
        selected = filedialog.askdirectory(
            title="Choose a folder for the generated SRT files",
            mustexist=True,
        )
        if selected:
            self.output_directory.set(selected)

    def _choose_folder(self) -> None:
        selected = filedialog.askdirectory(title="Choose a folder of MP4 files", mustexist=True)
        if selected:
            self.process_folder(Path(selected))

    def _refresh_reference_library_count(self) -> None:
        count = len(reference_library_entries())
        self.reference_library_count.set(
            f"{count} saved reference{'s' if count != 1 else ''} "
            "(source.srt, english.srt, audio.wav)"
        )

    def _import_reference_entry(self) -> None:
        source = filedialog.askopenfilename(
            title="Choose the verified source-language SRT",
            filetypes=(("SRT subtitles", "*.srt"),),
        )
        if not source:
            return
        english = filedialog.askopenfilename(
            title="Choose the matching verified English SRT",
            filetypes=(("SRT subtitles", "*.srt"),),
        )
        if not english:
            return
        audio = filedialog.askopenfilename(
            title="Choose the matching WAV used for the subtitles",
            filetypes=(("WAV audio", "*.wav"),),
        )
        if not audio:
            return
        label = simpledialog.askstring(
            "Reference name",
            "Name this verified sample, including the source language:\n"
            "(for example: Spanish - Interview 01)",
            parent=self.root,
        )
        if not label:
            return
        try:
            destination = import_reference_entry(
                Path(source), Path(english), Path(audio), label
            )
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror("Could not import reference", str(error))
            return
        self._refresh_reference_library_count()
        self._write_log(f"Saved reference SRT library entry: {destination.name}")
        messagebox.showinfo(
            "Reference imported",
            f"Saved '{destination.name}' with source.srt, english.srt, and audio.wav.",
        )

    def _open_reference_library(self) -> None:
        library = reference_library_directory()
        try:
            library.mkdir(mode=0o700, parents=True, exist_ok=True)
            subprocess.Popen(["xdg-open", str(library)])
        except OSError as error:
            messagebox.showerror(
                "Could not open reference library",
                f"Open this folder manually:\n{library}\n\n{error}",
            )

    def process_folder(self, folder: Path) -> None:
        if not folder.is_dir():
            messagebox.showerror("Folder not found", f"Folder not found: {folder}")
            return
        videos = sorted(video for video in folder.glob("*.mp4") if video.is_file())
        if not videos:
            messagebox.showerror("No MP4 files", f"No MP4 files found in {folder}.")
            return
        self._start(videos, beside_media=True)

    def _save_model_access_acceptance(self) -> None:
        try:
            save_model_access_acceptance(self.model_access_accepted.get())
        except OSError as error:
            messagebox.showerror(
                "Could not save model access status",
                f"Unable to update the local acceptance record: {error}",
            )
            self.model_access_accepted.set(
                is_model_access_accepted()
            )

    def _show_srt_approval_dialog(
        self, output: Path, source: Path, candidate: Path
    ) -> bool:
        dialog = tk.Toplevel(self.root)
        dialog.title("Verify translations before approval")
        dialog.transient(self.root)
        dialog.resizable(True, True)
        dialog.geometry("1100x700")
        dialog.minsize(800, 500)
        dialog.configure(background=self.colors["background"])
        result = {"approved": False}

        content = ttk.Frame(dialog, style="Panel.TFrame", padding=18)
        content.pack(fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(2, weight=1)
        ttk.Label(
            content,
            text="Verify both SRT files before approval",
            style="Section.TLabel",
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            content,
            text=f"Final destination: {output}",
            style="Panel.TLabel",
            wraplength=1000,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 10))

        def select_all(editor: tk.Text) -> str:
            editor.tag_add("sel", "1.0", "end-1c")
            editor.mark_set("insert", "1.0")
            editor.see("insert")
            return "break"

        def subtitle_editor(
            column: int, heading: str, path: Path
        ) -> tk.Text:
            frame = ttk.Frame(content, style="Panel.TFrame")
            frame.grid(
                row=2,
                column=column,
                sticky="nsew",
                padx=(0, 10) if column == 0 else (10, 0),
                pady=(0, 14),
            )
            frame.columnconfigure(0, weight=1)
            frame.rowconfigure(1, weight=1)
            ttk.Label(frame, text=heading, style="Panel.TLabel").grid(
                row=0, column=0, sticky="w", pady=(0, 5)
            )
            editor = tk.Text(
                frame,
                wrap="word",
                background=self.colors["field"],
                foreground=self.colors["text"],
                insertbackground=self.colors["text"],
                selectbackground=self.colors["panel_accent"],
                selectforeground=self.colors["text"],
                highlightthickness=1,
                highlightbackground=self.colors["border"],
                highlightcolor=self.colors["terracotta"],
                borderwidth=0,
                padx=10,
                pady=8,
                font=self.fonts["fixed"],
            )
            editor.grid(row=1, column=0, sticky="nsew")
            editor.insert("1.0", path.read_text(encoding="utf-8-sig"))
            editor.configure(state="disabled")
            editor.bind("<Control-a>", lambda _: select_all(editor))
            editor.bind("<Command-a>", lambda _: select_all(editor))
            scrollbar = ttk.Scrollbar(
                frame, orient="vertical", command=editor.yview
            )
            scrollbar.grid(row=1, column=1, sticky="ns")
            editor.configure(yscrollcommand=scrollbar.set)
            open_actions = ttk.Frame(frame, style="Panel.TFrame")
            open_actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
            open_actions.columnconfigure(0, weight=1)
            ttk.Button(
                open_actions,
                text="Open in text editor",
                command=lambda: self._open_srt_for_verification(path),
            ).grid(row=0, column=0, sticky="ew")
            return editor

        source_editor = subtitle_editor(
            0, f"Source SRT (read-only preview): {source.name}", source
        )
        final_editor = subtitle_editor(
            1, f"Final SRT (review and edit externally): {candidate.name}", candidate
        )

        def refresh_previews() -> bool:
            try:
                texts = (
                    source.read_text(encoding="utf-8-sig"),
                    candidate.read_text(encoding="utf-8-sig"),
                )
            except (OSError, UnicodeError) as error:
                messagebox.showerror(
                    "Could not reload SRT files", str(error), parent=dialog
                )
                return False
            for editor, text in zip(
                (source_editor, final_editor), texts, strict=True
            ):
                editor.configure(state="normal")
                editor.delete("1.0", "end")
                editor.insert("1.0", text)
                editor.configure(state="disabled")
            return True

        def discard() -> None:
            result["approved"] = False
            dialog.destroy()

        def ask_for_approval() -> None:
            if not refresh_previews():
                return
            try:
                source_text = source.read_text(encoding="utf-8-sig")
                final_text = candidate.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                messagebox.showerror(
                    "Could not reload SRT files", str(error), parent=dialog
                )
                return
            for description, text in (
                ("source SRT", source_text),
                ("final SRT", final_text),
            ):
                valid, reason = validate_srt(text)
                if not valid:
                    messagebox.showerror(
                        "Invalid SRT", f"The {description} is invalid: {reason}",
                        parent=dialog,
                    )
                    return
            if messagebox.askyesno(
                "Approve verified subtitles?",
                "Have you verified the translation and edits in both files, "
                "and do you approve final.srt for saving?",
                parent=dialog,
            ):
                result["approved"] = True
                dialog.destroy()

        actions = ttk.Frame(content, style="Panel.TFrame")
        actions.grid(row=3, column=0, columnspan=2, sticky="ew")
        actions.columnconfigure(0, weight=2)
        actions.columnconfigure(1, weight=2)
        actions.columnconfigure(2, weight=1)
        ttk.Button(
            actions, text="Reload previews", command=refresh_previews,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ttk.Button(
            actions, text="Translation verified — continue", command=ask_for_approval,
            style="Accent.TButton",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))
        ttk.Button(
            actions, text="Discard", command=discard,
        ).grid(row=0, column=2, sticky="ew")
        dialog.protocol("WM_DELETE_WINDOW", discard)
        dialog.bind("<Escape>", lambda _: discard())
        dialog.grab_set()
        dialog.focus_set()
        self.root.wait_window(dialog)
        return result["approved"]

    def _open_srt_for_verification(self, path: Path) -> None:
        if not path.is_file():
            messagebox.showerror(
                "SRT file not found", f"The review file no longer exists:\n{path}",
                parent=self.root,
            )
            return
        try:
            if not shutil.which("xdg-open"):
                raise FileNotFoundError("No system text editor launcher was found.")
            subprocess.Popen(["xdg-open", str(path)])
            self._write_log(f"Opened {path.name} in the system text editor.")
        except OSError as error:
            messagebox.showerror(
                "Could not open SRT",
                str(error),
                parent=self.root,
            )

    def _review_srt_request(self, request: dict[str, Any]) -> None:
        try:
            output = Path(request["output"])
            source = Path(request["source_srt"])
            candidate = Path(request["english_srt"])
            approved = self._show_srt_approval_dialog(output, source, candidate)
            request["approved"] = approved
            if not approved:
                self._write_log(f"Deletion approved for generated subtitles: {output}")
                return

            update_library = messagebox.askyesno(
                "Update reference library?",
                "Add the verified source-language SRT, English SRT, and matching "
                "WAV to the reference library?",
                parent=self.root,
            )
            if not update_library:
                self._write_log(f"Approved subtitles without updating library: {output}")
                return

            library = reference_library_directory()
            label = Path(request["video"]).stem
            counter = 2
            while (library / label).exists():
                label = f"{Path(request['video']).stem}-{counter}"
                counter += 1
            import_reference_entry(
                Path(request["source_srt"]),
                Path(request["english_srt"]),
                Path(request["audio_wav"]),
                label,
                library,
            )
            request["library_added"] = True
            self._refresh_reference_library_count()
            self._write_log(
                f"Added '{label}' to the reference library; the final SRT will "
                "be saved beside the source media."
            )
        except (OSError, UnicodeError, ValueError) as error:
            if request.get("approved"):
                messagebox.showerror(
                    "Could not update reference library",
                    f"{error}\n\nThe generated SRT will be kept at its final destination.",
                    parent=self.root,
                )
            else:
                messagebox.showerror(
                    "Could not review subtitles",
                    f"{error}\n\nThe generated SRT was not saved.",
                    parent=self.root,
                )
        finally:
            request["completed"].set()

    def _start(
        self, videos: list[Path] | None = None, *, beside_media: bool = False
    ) -> None:
        videos = [video.expanduser() for video in (
            self.video_paths if videos is None else videos
        )]
        token = self.token.get().strip()
        profile = self.processing_profile.get().strip().lower()
        if not videos:
            messagebox.showerror("Add media", "Add at least one media file.")
            return
        missing_videos = [str(video) for video in videos if not video.is_file()]
        if missing_videos:
            messagebox.showerror(
                "Media files not found",
                "These files are no longer available:\n" + "\n".join(missing_videos),
            )
            return
        try:
            outputs = subtitle_output_paths(videos)
        except ValueError as error:
            messagebox.showerror("Duplicate subtitle filenames", str(error))
            return
        if not self.model_access_accepted.get():
            messagebox.showerror(
                "Model conditions not confirmed",
                "Accept the model conditions on Hugging Face, then check the "
                "confirmation box in ReelSubs.",
            )
            return
        if not token:
            messagebox.showerror(
                "Hugging Face token required",
                "Enter a Hugging Face token with access to the diarization model.",
            )
            return
        if shutil.which("ffmpeg") is None:
            messagebox.showerror(
                "FFmpeg not found",
                "Install FFmpeg and make sure the ffmpeg command is on PATH.",
            )
            return

        self.start_button.configure(state="disabled")
        self.folder_button.configure(state="disabled")
        self.progress.start(10)
        self._write_log(f"Starting processing for {len(videos)} media file(s)…")
        import standard_pipeline

        workers = 2 if self.parallel_queue_mode.get() else 1

        threading.Thread(
            target=standard_pipeline.process_batch,
            args=(self, list(zip(videos, outputs)), token, profile, workers),
            daemon=True,
        ).start()

    def _write_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_events(self) -> None:
        try:
            while True:
                kind, message = self.events.get_nowait()
                if kind == "review_srt":
                    self._review_srt_request(message)
                    continue
                self._write_log(str(message))
                if kind in ("done", "error"):
                    self.progress.stop()
                    self.start_button.configure(state="normal")
                    self.folder_button.configure(state="normal")
                    if kind == "done":
                        messagebox.showinfo("Complete", message)
                    else:
                        messagebox.showerror("Processing failed", message)
        except queue.Empty:
            pass
        self.root.after(100, self._drain_events)


def main() -> None:
    root = tk.Tk()
    ReelSubsApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
