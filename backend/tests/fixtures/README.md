# Fixtures

`sample_16k_mono.wav` is not checked in. To run `test_transcribe_stream.py`
(opt-in, `RUN_LIVE_AWS_TESTS=1`), supply your own short WAV recording here:

- 16kHz sample rate, mono, 16-bit PCM
- A few seconds of clear speech (a synthesized tone won't produce a
  meaningful transcript and defeats the point of the test)

Quick way to record one from a Linux machine with a mic and ffmpeg:

```sh
ffmpeg -f pulse -i default -ar 16000 -ac 1 -sample_fmt s16 -t 5 sample_16k_mono.wav
```
