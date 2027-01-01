# Support

For normal usage questions, open a GitHub issue with the ReelSubs version,
Fedora or operating-system version, architecture, output mode, and the exact
error text. Remove tokens, recording names, personal data, and private
subtitle content from screenshots and logs.

Check these common requirements first:

- FFmpeg and the configured WhisperX executable are available.
- The output directory is writable and does not contain an existing final SRT.
- Full mode has accepted Hugging Face model access and a valid token with
  access to both pyannote models.
- English and full modes have a working Ollama-compatible backend and the
  pinned Qwen model.
- At least several gigabytes of cache space are available for model files.

For a failed processing job, copy the **Diagnostic bundle** path shown in the
error and use **Open diagnostics…** in ReelSubs to inspect it. Bundles are
stored under `~/.config/ReelSubs/diagnostics/`, or under
`REELSUB_CONFIG_DIR/diagnostics`, and are automatically bounded by age, count,
and total size. Review the bundle before sharing it: it contains only
redacted command metadata, failure-stage details, bounded logs, and
model/quality metadata. It does not intentionally contain media, subtitles,
reference text, model files, credentials, tokens, or the full environment.

See [README.md](README.md) for installation, configuration, and mode-specific
requirements. Report security vulnerabilities privately as described in
[.github/SECURITY.md](.github/SECURITY.md), not through a public support issue.
