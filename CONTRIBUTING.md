# Contributing to ReelSubs

## Development setup

Use Python 3.11 or newer on a supported Linux desktop for the complete
development workflow. Install the lightweight test dependencies in an
isolated environment:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
```

The full runtime additionally uses `requirements.txt` and
`requirements-whisperx.txt`. Keep WhisperX in a separate environment where
possible because its PyTorch requirements can differ from platform-specific
desktop builds. Declare Torch and Torchaudio only in `pyproject.toml`; all
source, USB, and desktop paths must install them through
`packaging/install_torch.py`.

## Validate a change

Run the checks that cover the files you changed:

```bash
QT_QPA_PLATFORM=offscreen python3 -m unittest -q
python3 -m py_compile ollama_runtime.py reelsubs_core.py reelsubs_qt.py \
  setup_wizard.py standard_pipeline.py
bash -n install.sh setup-usb.sh launch-usb.sh package.sh \
  download-appimage-to-usb.sh packaging/AppRun packaging/pre_package.sh
REELSUB_INSTALL_SKIP_DISTRO_CHECK=1 ./install.sh --preflight
./setup-usb.sh --preflight
./launch-usb.sh --preflight
```

Tests that exercise a dependency fallback may require the corresponding
runtime package. GitHub Actions installs the declared test dependencies.

## Change guidelines

- Keep subtitle cue numbers, timestamps, and speaker labels stable unless a
  feature explicitly changes subtitle structure.
- Preserve media and subtitle inputs. Write generated output to a new path
  rather than overwriting existing user data.
- Never commit access tokens, personal recordings, local cache contents,
  generated model weights, or private subtitle references.
- Add focused regression tests for behavior changes.
- Keep new shell behavior non-destructive and provide preflight validation.
- Include licensing and responsible-use notices in every distributed package.

## Pull requests

Describe the user-visible behavior, affected platform, validation performed,
and any external credential or model-access requirement. Do not include
secrets or personal media in logs or screenshots. Link related issues and
note any validation that could not be run locally.

## Releases

Release preparation must keep `reelsubs_core.__version__`, package metadata,
the changelog, and the `vMAJOR.MINOR.PATCH` tag aligned. Pushing that tag runs
the **Draft release** workflow, which builds all AppImage/desktop archives
from the tag and creates a draft only after the complete deterministic asset
set and `SHA256SUMS` validation pass. Review the draft and publish it in a
separate explicit maintainer action. Re-running the workflow refuses to modify
an already published release.

After verifying the draft assets and its `SHA256SUMS`, publish the reviewed
release from the GitHub UI or explicitly run
`gh release edit vMAJOR.MINOR.PATCH --draft=false` from an authenticated
maintainer account. Do not publish as a side effect of the build workflow.
