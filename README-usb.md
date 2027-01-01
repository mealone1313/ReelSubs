# ReelSubs USB

This folder keeps the ReelSubs app, a per-Linux-system Python environment,
model downloads, Hugging Face settings, and temporary audio files on the USB
drive. It is designed for compatible Linux computers; it is not a standalone
app for Windows or macOS. Use the platform ZIP release for those systems.

## First use

1. Copy the complete `ReelSub USB` folder to a writable USB drive. A USB SSD is
   recommended; model downloads and processing can be slow on a thumb drive.
2. On a Fedora or other Linux computer, ensure Python 3 and FFmpeg are
   installed. The setup script reports missing system prerequisites.
3. Connect to the internet, then run `./launch-usb.sh` from a terminal in this
   folder. The first launch installs Python packages into this folder and opens
   the setup wizard to check prerequisites and guide model downloads.
4. Accept the required pyannote model conditions on Hugging Face, then enter a
   Hugging Face token in ReelSubs. The acceptance record and token are stored
   under `data/config` on this drive.
   This is required only for full output mode. Source transcript mode requires
   neither pyannote access nor the managed Qwen3 runtime.

The wizard resumes interrupted downloads from the on-drive caches. Retry the
download if the network disconnects instead of recreating the USB environment.
After setup, standard processing uses the cached models. A WhisperX
word-alignment model may still be fetched the first time a new source language
is encountered, so process one short online sample for each language that will
be used offline.

The Python environment is kept on the USB drive per Linux architecture and
Python version. Run `./launch-usb.sh` on each compatible system; setup may need
internet access when that system's environment has not been installed yet.
Keep the drive mounted at a writable location while using the app.

The ReelSubs footer includes an **Electric mode** toggle. It switches the
theater-inspired charcoal, red, and gold interface to deep navy surfaces with
electric blue and magenta accents without interrupting the current media queue.

## What stays on the USB

- `reelsubs_qt.py`, `reelsubs_core.py`, `standard_pipeline.py`, the icon, and
  Python dependency list
- `RESPONSIBLE_AI.md` with human-oversight, privacy, rights, and acceptable-use guidance
- The app environment in `venv-*` and the separate WhisperX environment in
  `whisperx-*`
- Hugging Face, Whisper, and PyTorch caches in `data/cache`
- Token and model-access settings in `data/config`
- Bounded failed-job diagnostics in `data/config/diagnostics`
- Temporary extracted audio in `data/tmp`
Approved subtitles are always saved beside their source media. Before approval,
the verification dialog can open `source.srt` and `final.srt` in the system
text editor. The files are reloaded and validated before ReelSubs
asks whether the verified final SRT should be saved.

For this Linux USB mode, FFmpeg, Python, and graphics drivers are
computer-level dependencies. The
setup wizard downloads a pinned Ollama runtime and Qwen3 into the drive's
managed cache, so no system Ollama installation is required. The pipeline runs Demucs and
WhisperX on CPU; speaker diarization uses its own device configuration.
All media use the same transcription pipeline, which runs WhisperX large-v3 after strong noise
reduction and Demucs; source-language word alignment does not align English
words. Full output mode adds speaker labels and translates to English. English
output mode translates without speaker labels. Source output mode keeps the
detected language and needs no Qwen3 or pyannote access. The system text editor
is used for manual final review. Translation, speaker
labels and timing require human verification. Intermediate files are written
to a temporary scratch directory and deleted after processing. The approved
final SRT is the only processing file retained beside the source media.
The source SRT is saved to the reference library only when the user explicitly
chooses Yes after approval; otherwise it is discarded with the scratch files.
Failed jobs can retain redacted logs and model/quality metadata, but never
media, subtitles, reference text, credentials, or model data. The app keeps a
bounded diagnostic history and provides **Open diagnostics…**.

The Hugging Face token is stored on the drive with owner-only permissions where
the USB filesystem supports Unix permissions. Protect the drive like a secret,
or remove `data/config/huggingface_token` when finished. Do not use a shared
computer if you cannot protect the token.

The USB must have several gigabytes free for dependencies and model weights.
Large media files and the managed Qwen3 model can require substantially more.

Review `RESPONSIBLE_AI.md` before distributing the application or publishing
model-generated subtitles. AI output can be inaccurate or biased, and users
must have the rights and consent needed to process each recording.

## Preflight checks

Before first launch (or in CI), you can run setup diagnostics without installing
packages:

- `./setup-usb.sh --preflight`
- `./launch-usb.sh --preflight`

For the Fedora installer script, run:

- `./install.sh --preflight`

If you run preflight on a non-Fedora CI system, set
`REELSUB_INSTALL_SKIP_DISTRO_CHECK=1` for validation-only mode.
