# Changelog

ReelSubs follows semantic versioning for user-facing releases. Tags use the
`vMAJOR.MINOR.PATCH` form.

## 1.2.0 - unreleased

### Added

- Configurable exact speaker counts, speaker ranges, clustering thresholds,
  cluster sizes, methods, and short-gap handling for pyannote diarization.
- Word-level speaker attribution that splits aligned subtitle cues at speaker
  transitions.
- Queue cancellation that stops active subprocesses and prevents later jobs
  from starting.
- New SVG and optimized PNG desktop icons.
- Small, attributed test audio fixtures for Common Voice and CHiME-6 scenarios.
- Complete Python test discovery in CI and focused packaging regression tests.
- Bounded, redacted failure diagnostic bundles with an in-app folder action.
- A thumbnail media picker with five remembered icon sizes and drag-to-select
  multi-file selection.

### Fixed

- The complete media picker, including icon and detail views, sidebar,
  dropdowns, headers, and filename fields, now keeps readable foreground and
  background colors in both desktop themes.
- Drag-selection automatically scrolls near every viewport edge so one
  selection can include files beyond the currently visible rows. The same
  behavior works in icon and detail modes, including drags that begin on a
  file row.
- Desktop release tag validation now exits correctly for both matching and
  mismatching tags.
- AppImage CPU Torch and Torchaudio dependency versions are aligned.
- Installer and packaged builds include ReelSubs license and responsible-use
  documentation.
- Python 3.11+ requirements are checked consistently by source and USB
  installers.
- The USB AppImage downloader no longer assumes a user-specific mount path.
- App shutdown now cancels and waits for active processing and model-download
  workers instead of leaving owned subprocesses behind.
- Release assets are assembled and checksum-verified in a draft before an
  explicit maintainer publication step.

### Changed

- Package metadata now identifies the project as `reelsubs` and includes
  licensing, authorship, classifiers, and project links.
- AppImage and desktop build workflows validate normal main and pull-request
  changes before a release is published.
- Torch and Torchaudio use one declared version and a platform-aware installer
  that selects CPU wheels where tested without forcing them onto macOS.
- USB AppImage downloads require verified `SHA256SUMS` entries and reject
  draft, prerelease, or incomplete release state.

## 1.1.3 - 2026-12-26

- Unified release version metadata.
- Added release and desktop packaging improvements.
- Supported Apple Silicon desktop archives and portable USB workflows.

## 1.1.2 - 2026-12-26

- Refined AppImage and desktop release assets.

## 1.1.1 - 2026-12-26

- Added release packaging fixes and workflow validation.

## 1.1.0 - 2026-12-26

- Added the portable Linux and managed-runtime workflows.

## 1.0.0 - 2026-12-03

- Initial public release of the ReelSubs desktop transcription and subtitle
  workflow.
