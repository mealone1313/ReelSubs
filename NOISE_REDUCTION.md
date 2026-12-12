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
