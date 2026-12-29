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

See [README.md](README.md) for installation, configuration, and mode-specific
requirements. Report security vulnerabilities privately as described in
[.github/SECURITY.md](.github/SECURITY.md), not through a public support issue.
