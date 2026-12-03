# Standalone noise reduction

`noise_reduce.py` creates a separate WAV using FFmpeg's `afftdn` noise filter.
It works on the first audio stream of an audio or video file and leaves the
original untouched. The standalone script is independent of the app; the
standard ReelSubs pipeline separately applies strong `afftdn` noise reduction
before Demucs.

```bash
python3 "./noise_reduce.py" \
  "/path/to/video.mp4" "/path/to/cleaned.wav"
```

Choose `--strength light`, `medium`, or `strong` (default). Compare the result
with the original and try a lighter setting if speech is distorted. This filter is intended
primarily for relatively steady background noise; it does not reliably remove
music, other speakers, or sudden sounds, and stronger settings can distort
speech or worsen recognition. For separating vocals from music, compare it
with a Demucs vocal stem instead. Supply a new `.wav` output path; existing
files are never overwritten. FFmpeg must be available on PATH.

The standalone tests reduced low-level synthetic steady noise, but a louder
synthetic noise sample was only slightly reduced with the medium filter
setting. This does not establish how well the filter works on a real video.

## WhisperX TorchCodec compatibility

The FFmpeg 9 system command was already working. TorchCodec 0.7.0 in the
`~/.venvs/reelsubs-whisperx` environment needed FFmpeg 7 shared libraries.
Compatible libraries from the PyAV 13.1.0 manylinux wheel were placed in that
environment's `torchcodec/ffmpeg7` directory, and the TorchCodec 7 shared
objects were given an environment-local library search path. The original
three shared objects were backed up under `torchcodec/reelsubs-original-binaries`.
This does not replace system FFmpeg or modify the separate ReelSubs environment.
Direct TorchCodec audio decoding, pyannote import, and a short WhisperX
large-v3 run passed without the warning.

Reinstalling or upgrading TorchCodec, PyTorch, or the virtual environment may
remove or invalidate this local fix; retest after changes. A different FFmpeg
error in another application requires a separate diagnosis.
