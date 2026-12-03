# ReelSubs USB

This folder keeps the ReelSubs app, a per-Linux-system Python environment,
model downloads, Hugging Face settings, and temporary audio files on the USB
drive. It is designed for compatible Linux computers; it is not a standalone
app for Windows or macOS.

## First use

1. Copy the complete `ReelSub USB` folder to a writable USB drive. A USB SSD is
   recommended; model downloads and processing can be slow on a thumb drive.
2. On a Fedora or other Linux computer, ensure Python 3, Tkinter, and FFmpeg are
   installed. The setup script reports missing system prerequisites.
3. Connect to the internet, then run `./launch-usb.sh` from a terminal in this
   folder. The first launch installs Python packages into this folder and
   downloads model weights on first use.
4. Accept the required pyannote model conditions on Hugging Face, then enter a
   Hugging Face token in ReelSubs. The acceptance record and token are stored
   under `data/config` on this drive.

The Python environment is kept on the USB drive per Linux architecture and
Python version. Run `./launch-usb.sh` on each compatible system; setup may need
internet access when that system's environment has not been installed yet.
Keep the drive mounted at a writable location while using the app.

## What stays on the USB

- `app.py`, `standard_pipeline.py`, the icon, and Python dependency list
- The app environment in `venv-*` and the separate WhisperX environment in
  `whisperx-*`
- Hugging Face, Whisper, and PyTorch caches in `data/cache`
- Token and model-access settings in `data/config`
- Temporary extracted audio in `data/tmp`
- Optional media staging and subtitle output folders in `data/input` and
  `data/output`

By default, subtitles are saved beside their source media. Choose `data/output`
in the app if you want output files on the USB instead.

FFmpeg, Python/Tkinter, graphics drivers, and Ollama/qwen3 are
computer-level dependencies and are not bundled. The pipeline runs Demucs and
WhisperX on CPU; speaker diarization uses its own device configuration.
All media use the same pipeline, which runs WhisperX large-v3 after strong noise
reduction and Demucs; source-language word alignment does not align English
words. Non-English speech is translated to English, and Qwen3 polishes the
English subtitles. Subtitle Edit is optional for manual final review. Translation, speaker
labels and timing require human verification. Intermediate files are written
to a temporary scratch directory and deleted after processing. The final SRT
is the only processing file retained beside the chosen subtitle output.

The Hugging Face token is stored on the drive with owner-only permissions where
the USB filesystem supports Unix permissions. Protect the drive like a secret,
or remove `data/config/huggingface_token` when finished. Do not use a shared
computer if you cannot protect the token.

The USB must have several gigabytes free for dependencies and model weights.
Large media files and optional Ollama models can require substantially more.

## Preflight checks

Before first launch (or in CI), you can run setup diagnostics without installing
packages:

- `./setup-usb.sh --preflight`
- `./launch-usb.sh --preflight`

For the Fedora installer script, run:

- `./install.sh --preflight`

If you run preflight on a non-Fedora CI system, set
`REELSUB_INSTALL_SKIP_DISTRO_CHECK=1` for validation-only mode.
