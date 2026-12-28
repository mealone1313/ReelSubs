# Test audio data

## Mozilla Common Voice Spontaneous Speech

The single-speaker fixtures in `audio/common-voice-spontaneous/` are copied
unchanged from the English test split of Mozilla Common Voice Spontaneous
Speech corpus release `sps-corpus-6.0-2026-12-04-en`.

Common Voice releases this dataset under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).
Attribution is not a condition of that license, but we acknowledge Mozilla
Common Voice as the source. The dataset's license notice also says not to
determine the identity of speakers. No speaker identifiers or demographic
fields are included here.

Source: [Mozilla Common Voice datasets](https://commonvoice.mozilla.org/en/datasets).

| File | Audio ID | Duration | Reference transcript |
| --- | ---: | ---: | --- |
| `spontaneous-speech-en-14.mp3` | 14 | 16.236 s | More often than I'd like to admit, certainly daily, uh for both work and uh communicating with friends and family, news, music and uhm sometimes, ah, some like YouTube videos. |
| `spontaneous-speech-en-545.mp3` | 545 | 13.248 s | We worry a lot about childhood obesity because it is on the rise in the UK because children are not getting enough exercise and they are eating lots of sugar and fast food |
| `spontaneous-speech-en-553.mp3` | 553 | 12.960 s | I think we could have more ipads in classrooms so that children from a younger age could get used to clicking on things, swiping things, and using a screen for their education. |

## CHiME-6 overlapping speech

The clips in `audio/chime6-overlap/` are excerpts from the CHiME-6 evaluation
split. Each is cropped from one 16 kHz mono Kinect-array channel; overlapping
speech, background room sound, and the original transcript speaker labels are
retained. Clip-relative segment times and reference text are in
[`chime6-overlap-labels.json`](chime6-overlap-labels.json). The crops are
modified excerpts, not complete recordings.

Source: [CHiME-6 dataset on Hugging Face](https://huggingface.co/datasets/chimechallenge/chime6),
revision `efe5ac217c6d630ecd9cb94786baa8cd355cce4b`.
The CHiME-6 audio and labels are licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The sample audio was
cropped to the intervals recorded in the label manifest; the original transcript
text and dataset speaker codes are retained, with segment times made
clip-relative. No speaker identities are inferred.

Please credit the CHiME-6 dataset and cite:

- Barker, J., Watanabe, S., Vincent, E., & Trmal, J. (2018). “The Fifth CHiME
  Speech Separation and Recognition Challenge: Dataset, Task and Baselines.”
  *Interspeech 2018*, 1561–1565. <https://doi.org/10.21437/Interspeech.2018-1768>
- Watanabe, S., Mandel, M., Barker, J., Vincent, E., Arora, A., Chang, X.,
  Khudanpur, S., Manohar, V., Povey, D., Raj, D., et al. (2020). “CHiME-6
  Challenge: Tackling multispeaker speech recognition for unsegmented
  recordings.” *CHiME 2020, 6th International Workshop on Speech Processing in
  Everyday Environments*.
