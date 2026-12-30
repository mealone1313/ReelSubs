# ReelSubs

ReelSubs is a Linux PySide6 desktop app for creating speaker-labeled subtitles. Its
processing workflow includes strong noise reduction, Demucs, direct WhisperX,
pyannote diarization and Qwen3 translation and cleanup.

The current prepared release is **1.2.0 (unreleased)**. See
[CHANGELOG.md](CHANGELOG.md) for user-visible changes,
[CONTRIBUTING.md](CONTRIBUTING.md) for development guidance, and
[SUPPORT.md](SUPPORT.md) for help reporting.

## Features

- Queue multiple video or audio files and process them sequentially, either
  with the file picker or by dragging files into the media queue.
- Process all `.mp4` files in a folder in sorted order.
- Save each approved final SRT beside its original media file.
- Transcribe speech with WhisperX large-v3 and produce English subtitles.
- Add speaker labels using pyannote diarization.
- Tune speaker-count constraints, clustering sensitivity, and short-gap
  handling from the desktop interface.
- Translate non-English speech and polish English subtitles with Ollama and pinned `qwen3:8b`.
- Optionally create a detected-language transcript without speaker labels,
  translation, pyannote access, or Qwen3.
- Optionally create English subtitles without speaker labels or pyannote access.
- Require human approval of each generated SRT before treating it as final.
- Choose processing profiles (`quality`, `balanced`, `fast`) to balance speed and output quality.
- Use a theater-inspired dark interface with charcoal surfaces, red controls,
  gold headings, and blue accents.
- Switch to the electric-blue and magenta theme from the footer toggle.
- Keep processing in the background while the desktop window remains responsive.
- Cancel active processing or setup downloads safely before closing the app.
- Retain only bounded, redacted diagnostics for failed jobs.
- Launch ReelSubs from your desktop applications menu with its custom icon.
- Open at a standard 1210×728 desktop window size, with scrolling available
  when the desktop is smaller.

## Requirements

- Windows and macOS desktop archives are distributed separately; the
  requirements below describe installing from source on Linux.
- Fedora or another `dnf`-based Linux distribution for the source installer.
- Internet access for installing packages and downloading model weights.
- Several gigabytes of free disk space for Python packages and model weights.
- Python dependencies are installed in an isolated virtual environment, with
  PySide6 for the desktop interface and pyannote.audio 3.x for the supported
  pipeline API.
- Torch and Torchaudio 2.11.0 are declared in `pyproject.toml`; installers
  select the tested `+cpu` wheels on Linux and Windows while Apple Silicon
  uses native macOS wheels.
- PyAV is constrained below version 19 for compatibility with Faster-Whisper.
- Full mode requires a Hugging Face account and access to both
  [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)
  and [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0).
- Every mode requires FFmpeg, Demucs, and WhisperX 3.4.2. English and
  full modes also require Qwen3. The setup wizard installs and manages a
  pinned Ollama runtime; an existing Ollama service is optional. The installer uses a separate WhisperX
  environment; its executable can also be supplied through the
  `REELSUB_WHISPERX` environment variable. Model downloads require substantial
  space. The system text editor is used for manual review.

## Download and install

### Linux AppImage

The x86-64 AppImage bundles ReelSubs, its Python dependencies, FFmpeg, and
WhisperX. Download the `.AppImage` from a GitHub release, make
it executable, and launch it:

```bash
chmod +x ReelSubs-v1.2.0-linux-x86_64.AppImage
./ReelSubs-v1.2.0-linux-x86_64.AppImage
```

To download the latest released AppImage directly onto a USB drive:

```bash
REELSUB_USB_DIR=/run/media/"$USER"/USB_LABEL ./download-appimage-to-usb.sh
```

The script downloads to a temporary `.part` file, requires the release's
`SHA256SUMS` manifest, and verifies the AppImage before placing the executable
AppImage on the drive. It requires `curl`, `python3`, an internet connection,
and an explicitly selected writable USB mount that permits executable files.
Pass the destination as the second argument or set `REELSUB_USB_DIR`; the
script never guesses a device path.

On first launch, the setup wizard checks the computer and guides you through
the gated Hugging Face model access and model downloads. ReelSubs downloads a
pinned Ollama runtime into the per-user cache, starts it only while needed, and
stores Qwen3 in the same ReelSubs-managed cache. These downloads need
internet access and at least 25 GiB of recommended cache space. The checks
report missing runtime commands, available memory, cache space, and whether
the WhisperX, pyannote, Demucs, and Qwen3 models are already cached. Download
failures can be retried without re-entering the setup state; completed files
are reused. A separately installed Ollama service remains supported as an
optional backend, but it is no longer required. Hugging Face tokens are only
saved locally if you opt in; the wizard can also use a token already
configured for ReelSubs or Hugging Face.

After the wizard reports that every model is ready, normal WhisperX, pyannote,
Demucs, and Qwen3 processing uses the local caches. WhisperX may still download
a language-specific word-alignment model the first time a new language is
processed. To prepare a specific language for offline use, process a short
sample while connected once, then confirm the language is available before
disconnecting.

The AppImage build runs from the **AppImage** GitHub Actions workflow. Release
tags build the AppImage and desktop archives together, validate the complete
asset set, write `SHA256SUMS`, and create a **draft** release. A maintainer must
review that draft and publish it explicitly; publication is never automatic.

### Windows and macOS

The **Desktop builds** workflow produces ZIP archives for Windows x86-64 and
macOS Apple Silicon (ARM64). Each package includes ReelSubs, Python dependencies, WhisperX,
and a platform-specific FFmpeg binary. On first launch, the setup wizard
downloads the matching Ollama runtime and models.

Download the archive for your platform from a release, extract it, and run the
`ReelSubs` executable. The builds are currently unsigned, so Windows SmartScreen
or macOS Gatekeeper may ask you to confirm that you trust the release. Only
run builds obtained from the project's GitHub releases.

Intel macOS is not currently distributed because the pinned WhisperX/PyTorch
stack no longer publishes compatible Intel-macOS wheels. Apple Silicon Macs
use the native ARM64 application archive and managed Ollama runtime.

For a USB-oriented setup on compatible Linux computers, see
[README-usb.md](README-usb.md). Run `./make-usb-bundle.sh`
to create or refresh that folder from the current source.

Download the source from GitHub using **Code → Download ZIP**, extract it, open
a terminal in the extracted folder, and run:

```bash
./install.sh
```

Alternatively, if you have a `ReelSubs-linux.tar.gz` installer bundle, extract
and install it with:

```bash
tar -xzf ReelSubs-linux.tar.gz
cd ReelSubs
./install.sh
```

The installer installs system dependencies and Python packages, creates
`~/ReelSubs`, and adds ReelSubs to your desktop applications menu. It uses
`sudo` to install Fedora packages and may prompt for your system password. You
can also start the app from a terminal:

```bash
~/ReelSubs/launch.sh
```

The download is an installer bundle, not a fully offline standalone executable:
installation needs internet access, and the large Whisper and pyannote models
are downloaded on first use.
The installer creates `~/ReelSubs/venv` for the app and
`~/ReelSubs/whisperx-venv` for WhisperX. An existing installation may use
different working environment paths in its launcher; copying updated source
files does not automatically rebuild those environments.

To create a Linux installer bundle from a checkout, run `./package.sh`. It
creates `dist/ReelSubs-linux.tar.gz`; the generated `dist/` folder is not
included in Git. This source-installer bundle is not a release asset by
default; attach it separately only after the same version and checksum review.

The installer asks whether you accepted the model conditions and records your
confirmation in `~/.config/ReelSubs/model_access_accepted`. It also offers to
save an optional Hugging Face access token in
`~/.config/ReelSubs/huggingface_token` with owner-only permissions. Press Enter
at the token prompt to skip saving it there. ReelSubs can also use an `HF_TOKEN`
environment variable or an existing Hugging Face CLI login from
`$HF_HOME/token` (or `~/.cache/huggingface/token`); otherwise, enter one in the
app.

## First use

1. For full mode, sign in to Hugging Face and accept the model access conditions on both the
   [pyannote/speaker-diarization-3.1 page](https://huggingface.co/pyannote/speaker-diarization-3.1)
   and the
   [pyannote/segmentation-3.0 page](https://huggingface.co/pyannote/segmentation-3.0).
   The installer cannot accept them for you; it only records your confirmation.
2. For full mode, create a Hugging Face access token for the account that has
   model access.
3. Open ReelSubs, choose an output mode, add or drag in media files, and enter
   the token only when using full mode.

All media use the same WhisperX large-v3 transcription pipeline. Non-English
source cues are translated to English in the English and full modes; English
source cues skip translation. ReelSubs pins
`qwen3:8b` for both translation and polish stages. The legacy pipeline and its model, translation,
and optional proofreading controls are no longer available. Qwen3 is required,
but its Ollama-compatible runtime can be managed by ReelSubs or supplied
externally. Source mode does not require Qwen3 or pyannote. There is no fallback
to the legacy pipeline.

Use the **Output mode** selector to control dependencies and output:

- `full`: speaker-labeled English subtitles; requires Hugging Face/pyannote and Qwen3.
- `english`: English subtitles without speaker labels; requires Qwen3, but not Hugging Face/pyannote.
- `source`: detected-language transcription without speaker labels, translation, Hugging Face/pyannote, or Qwen3.

Use the **Processing profile** selector to control runtime behavior:

- `quality`: stronger denoise, smaller WhisperX batches, polish enabled.
- `balanced`: default profile tuned for stable quality and runtime.
- `fast`: lighter denoise, larger WhisperX batches, and skips polish for speed.
- Optional queue mode: enable **2-worker parallel queue mode** in the app to
  process up to two files concurrently during batch runs.

In full mode, diarization controls can constrain the exact number of speakers
or a minimum/maximum range. Leave counts on **automatic** when the recording
is not known in advance. The advanced defaults match
`pyannote/speaker-diarization-3.1`: centroid clustering, threshold `0.704565`,
minimum cluster size `12`, and `0` seconds of short-gap filling. Lower clustering
thresholds tend to split voices into more speakers; higher values tend to merge
voices. These are per-file tuning controls, not retrained model weights.

ReelSubs also tunes WhisperX CPU settings to available hardware each run. For
high-core systems it increases batch and thread counts automatically; for lower
core systems it clamps thread usage to avoid oversubscription. If needed, set
`REELSUB_WHISPERX_BATCH_SIZE` and/or `REELSUB_WHISPERX_THREADS` to force
specific values.

To process a folder, select **Process MP4 folder** and choose a folder. The app
processes its `.mp4` files in sorted order, without changing the media queue.
folder processing saves each approved SRT beside its video and skips existing
output files.

## Runtime configuration

Most installations require no environment overrides. These variables are
available for portable, development, and advanced installations:

| Variable | Purpose |
| --- | --- |
| `REELSUB_CONFIG_DIR` | Store ReelSubs acceptance state, saved token, and reference library in a different directory. |
| `REELSUB_FFMPEG` | Use a specific FFmpeg executable instead of `PATH` or the packaged fallback. |
| `REELSUB_WHISPERX` | Use a specific WhisperX executable. |
| `REELSUB_WHISPERX_BATCH_SIZE` | Override the automatically selected WhisperX batch size. |
| `REELSUB_WHISPERX_THREADS` | Override the automatically selected WhisperX CPU thread count. |
| `REELSUB_OLLAMA` | Use a specific Ollama-compatible executable. |
| `REELSUB_OLLAMA_BASE_URL` | Override the managed/external Ollama-compatible API base URL. |
| `REELSUB_OLLAMA_HOME` | Override the managed Ollama/model data directory. |
| `REELSUB_SETUP_WIZARD` | Set to `1` in launchers that should offer setup on first use. |
| `REELSUB_APPIMAGE_URL` | Download a specific AppImage; `REELSUB_CHECKSUMS_URL` is then required. |
| `REELSUB_CHECKSUMS_URL` | SHA-256 manifest URL for a directly selected AppImage. |
| `REELSUB_RELEASE_TAG` | Resolve a specific public release tag instead of the latest stable release. Drafts are not downloadable anonymously. |
| `REELSUB_USB_DIR` | Select the destination for `download-appimage-to-usb.sh`. |
| `HF_TOKEN` | Provide a Hugging Face token without storing it in ReelSubs configuration. |

Standard cache variables including `HF_HOME`, `HUGGINGFACE_HUB_CACHE`,
`TORCH_HOME`, and `XDG_CACHE_HOME` are also respected. Never place a token in
a command history, repository file, or public issue. Saved ReelSubs tokens and
model-access state use owner-only permissions under
`~/.config/ReelSubs` unless `REELSUB_CONFIG_DIR` is set.

## Human-verified reference SRT library

Select **Import source + English SRT…** to save a verified reference sample.
ReelSubs asks for the source-language SRT, the matching English SRT, and the WAV
used to create them. Name the sample so the source language is clear, for
example `Spanish - Interview 01`.

The app validates that both SRT files have the same cue numbers, timestamps,
and speaker labels, and that all subtitle cues fit within the WAV duration.
Each saved sample contains exactly:

```text
source.srt
english.srt
audio.wav
```

References are stored under `~/.config/ReelSubs/reference-srt/`, or under the
`REELSUB_CONFIG_DIR` override. Use **Open library folder…** to browse them.
Importing the same name twice is rejected so verified references are not
silently overwritten.

After each media file finishes, ReelSubs pauses that job and shows a
translation-verification dialog with `source.srt` and `final.srt` previews.
Each file can be opened in the system text editor for verification and
correction. After saving external changes, select **Reload
previews**, then **Translation verified — continue**. ReelSubs revalidates both
files and asks for final approval only at that point. Approve saves the
verified final English SRT beside the original media, then asks whether to add
the verified files to the reference library. If Yes, ReelSubs:

1. Saves the source-language subtitle as `source.srt`.
2. Saves the approved final English subtitle as `english.srt`.
3. Saves the processed input as `audio.wav`.
4. Keeps the final English SRT beside the original media file. No source SRT
   or WAV is saved beside the media.

If the user chooses not to update the library, only the approved final English
SRT is saved beside the original media; the source SRT and WAV remain temporary
and are discarded.

## Processing pipeline

For each file in every mode, ReelSubs extracts a 44.1 kHz stereo WAV, applies strong FFmpeg
`afftdn` noise reduction, and separates all four Demucs `htdemucs` stems.
WhisperX large-v3 detects the source language, transcribes and aligns source
words. Full mode runs pyannote on the vocal stem. Aligned words are assigned by
accumulated temporal overlap, and transcript segments are split at reliable
speaker changes. A segment with incomplete word timing retains its original
timing and receives the speaker with greatest total overlap.
English mode omits this stage. English and full modes translate each source
cue with context using `qwen3:8b`, then ask
`qwen3:8b` to polish the English text. It rejects changed cue numbers,
timestamps,
speaker labels, missing entries, malformed timestamps or overlapping cues.
Ollama translation/polish calls are chunked and retried with backoff to reduce
long-job timeout and malformed-response failures.
Processing intermediates use a temporary scratch directory. Successful jobs
delete it without retaining processing-sensitive data. Failed jobs retain a
redacted diagnostic bundle under `~/.config/ReelSubs/diagnostics/` (or the
`REELSUB_CONFIG_DIR` override). Bundles contain bounded command metadata,
stage/error details, relevant logs, and model/quality metadata, never media,
subtitles, reference text, model files, credentials, tokens, or a full
environment. ReelSubs keeps at most 20 bundles for 30 days and 10 MiB total;
**Open diagnostics…** opens the folder, and failure messages include the
retained path. The final approved SRT is retained outside the scratch
directory. Reference-library copies are retained only when the user explicitly
approves that choice. Existing subtitle files are not overwritten.

Closing the main window while processing is active asks whether to cancel and
wait for worker subprocesses to stop. Active FFmpeg, WhisperX, and Demucs
process groups are terminated, and queued jobs do not start after cancellation.
The setup dialog similarly offers to cancel or keep downloads running and does
not close until its worker has stopped.

Source mode preserves the detected language and writes unlabeled speaker-free text.
WhisperX word timestamps apply to **source-language words**, not English
translation. English cues use source segment boundaries. Detection is based on
the first 30 seconds; low-confidence language detection is flagged for review.
Some source words may not align. Strong denoising may remove speech. Qwen3
preserves cue boundaries; long cues
are flagged rather than split without reliable timing. A JSON report flags
durations outside 1–7 seconds, reading speed above 20 characters/second, more
than two lines and lines above 42 characters. These are review heuristics, not
guarantees of quality. Open the generated draft in the system text editor for
**manual final review and fixes**; ReelSubs does not claim that review was
performed. Revalidate after manual edits, which can change timestamps or cues.
Translation, speakers and timing remain unverified without a reference.

The resulting approved SRT is saved beside its media file. Existing files at
those paths are skipped and left unchanged.

ReelSubs processes queued files one by one and reports any individual failures
after continuing with the rest of the queue. It shows the saved model access
confirmation and requires it before starting diarization. The confirmation is
stored only on this computer; Hugging Face still verifies model access using
your account and token.

Model weights are downloaded by their respective libraries on first use.
ReelSubs pins pyannote.audio to its supported 3.x pipeline API and includes a
compatibility adapter for newer torchaudio versions that removed legacy
audio-backend APIs. The adapter uses SoundFile for the PCM WAV files prepared
for processing. It also maps pyannote's legacy Hugging Face authentication
arguments to the current Hugging Face Hub `token` argument and allowlists the
pyannote checkpoint metadata types required by recent PyTorch safe loading.

## Run tests

The complete tests use the Python standard library and the isolated test
dependencies in `requirements-test.txt`. Create a virtual environment and run:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -v
```

## Notes

- PyTorch and model downloads are large. The pipeline runs Demucs and WhisperX
  on CPU; speaker diarization uses its own device configuration.
- Speaker labels are assigned to aligned words by accumulated overlap. Cues are
  split at speaker changes; segments lacking complete word alignment use a
  segment-level overlap fallback.
- Translation and speaker labels are model-generated and may contain errors.
- AI-generated subtitles must be reviewed by a person, especially before
  accessibility, legal, medical, educational, or public-facing use.
- Do not process recordings or add reference material without the rights and
  consent required to use the audio and transcript.
- Do not use ReelSubs to create or support prohibited sexual, exploitative,
  violent-extremist, deceptive, harassing, or otherwise unlawful content.

See [RESPONSIBLE_AI.md](RESPONSIBLE_AI.md) for AI limitations, privacy,
human-oversight, intellectual-property, and acceptable-use guidance.

## License

ReelSubs is available under the [MIT License](LICENSE). Dependencies and
downloaded models have their own licenses and access conditions. Verify that
each media file, subtitle, dataset, model, and included asset may lawfully be
processed and redistributed for the intended use.

The ReelSubs application icon is provided in [PNG](icons/reelsubs.png) and
[SVG](icons/reelsubs.svg) formats. It is distributed under the project's MIT
License to the extent permitted by applicable law.
