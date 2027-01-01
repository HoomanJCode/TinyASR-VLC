# Verification

The cloud run used Debian 13 x86_64, Python 3.12.16, FFmpeg 7.1.6,
eSpeak NG 1.52.0 and Debian VLC 3.0.24. VLC ran with a headless YUV
video output. No user media or personal computer was used.
The optional native test below used the published English/Persian pack.
The unit and integration suite runs independently of model weights.

## Reproduce

```bash
python3 -m unittest -v
TEST_VLC=1 python3 -m unittest -v
```

The first command requires FFmpeg and FFprobe and skips optional tests.
The second also requires VLC 3 on PATH with Lua, oldrc, FreeType, dummy
and YUV outputs. The control test sends commands to VLC on stdin. The
render test launches the same `player.py` entry point as normal playback
with `--demo --track 1 --headless` and an automatically generated video.
It checks actual luma values near the bottom of black video frames.
eSpeak NG generates a spoken phrase if installed, otherwise FFmpeg generates
a tone. Temporary captures can occupy tens of megabytes.

To include the wrapper contract test, point both variables at the source
directories for the [README revisions](README.md). If setup cloned Switch
under TinyASR-Subtitles, use that nested path instead of the sibling below.

```bash
TEST_VLC=1 SWITCH_ROOT="$PWD/../TinyASR-Switch" \
  SUBTITLES_ROOT="$PWD/../TinyASR-Subtitles" python3 -m unittest -v
```

The contract test imports the original Python modules. A substitute model
returns a synthetic word at detected signal onset. The actual
`transcribe_audio` and `make_cues` functions handle that word. This checks the
API, cue ownership and timeline conversion without evaluating a recognizer.

## Results

The suite passed eleven tests. A silent first track and delayed speech
on the second track let the test distinguish stream selection from seeking.
The first audible sample over threshold landed at 6813.1875 ms from three
different window starts. An MP4 remux with a two-second container origin
also retained the expected relative onset. The 20 fps diagnostic overlay
appeared in two distinct intervals with a clear gap. Frame indices can vary
with scheduling. These observations measure fixture behavior only.

```text
test_delayed_second_stream (test_player.MediaTests.test_delayed_second_stream) ... Absolute onset ms [6813.1875, 6813.1875, 6813.1875]
ok
test_entry_point_render (test_player.MediaTests.test_entry_point_render) ... 20 fps caption frame range 15 54
20 fps caption frame range 135 174
ok
test_mp4_nonzero_container_origin (test_player.MediaTests.test_mp4_nonzero_container_origin) ... ok
test_player_controls (test_player.MediaTests.test_player_controls) ... ok
test_wrapper_contract (test_player.MediaTests.test_wrapper_contract) ... ok
test_allowlist (test_player.TimelineTests.test_allowlist) ... ok
test_local_correction (test_player.TimelineTests.test_local_correction) ... ok
test_overlap_midpoint_and_jitter (test_player.TimelineTests.test_overlap_midpoint_and_jitter) ... ok
test_retry_audible_empty_window_only_once (test_player.TimelineTests.test_retry_audible_empty_window_only_once) ... ok
test_seek_pause_rate_and_cache (test_player.TimelineTests.test_seek_pause_rate_and_cache) ... ok
test_worker_cancellation (test_player.TimelineTests.test_worker_cancellation) ... ok

----------------------------------------------------------------------
Ran 11 tests in 13.410s

OK
```

The separate VLC control test exercises the unmodified Lua interface and
its clock with pause/resume, forward and backward seeks, faster playback,
and another explicitly listed item. It does not measure rendered frame
accuracy during these operations. The isolated renderer has no desktop
D-Bus or global hotkey service. Those optional interfaces were unavailable.

## Why this integration

- VideoLAN's [Lua API](https://github.com/videolan/vlc/blob/3.0.x/share/lua/README.txt)
  documents the interface-only wait functions and OSD operations. Its
  [interface guide](https://github.com/videolan/vlc/blob/3.0.x/share/lua/intf/README.txt)
  describes this script type. The bundled
  [HTTP interface](https://github.com/videolan/vlc/blob/3.0.x/share/lua/intf/modules/httprequests.lua)
  illustrates input time in microseconds and playback rate. This project
  does not enable HTTP.
- The [Lua OSD implementation](https://github.com/videolan/vlc/blob/3.0.x/modules/lua/libs/osd.c)
  requires a live video output for channel registration. Lua retries on
  later ticks as the player opens. A short display lifetime limits stale text.
- [LibVLC 3 media-player APIs](https://videolan.videolan.me/vlc-3.0/group__libvlc__media__player.html)
  include attaching subtitle sources to a player hosted by an application.
  [VLSub](https://github.com/exebetche/vlsub) illustrates a different use
  of VLC extensions for existing subtitle files. This project needs to
  replace cues during playback inside the stock player. Lua OSD achieves
  that without relying on subtitle file reloads or compiling a
  [native subpicture filter](https://github.com/videolan/vlc/blob/3.0.x/include/vlc_filter.h).
- [FFmpeg seeking and timestamp options](https://ffmpeg.org/ffmpeg.html)
  and [aresample](https://ffmpeg.org/ffmpeg-filters.html#aresample)
  underpin the window decoder.

## Native English and Persian smoke test

Run the model setup in the [README](README.md), then use the following
command with the actual paths to both dependencies.

```bash
python3 test_native.py --subtitles-root ../TinyASR-Subtitles \
  --engine-root ../TinyASR-Subtitles/.deps/TinyASR-Switch
```

The native run used the unmodified pinned wrapper sources and
[upstream c2e03f2](https://github.com/dkaraush/tinyasr/tree/c2e03f26442ab2e4b9e14c3919a85eede2f86d84).
Rust 1.85.1 failed on unstable x86 target features and AVX-512 intrinsics.
Rust and Cargo 1.93.1 built the C API in release mode with two build jobs.
The original Switch setup verified the Git blobs and SHA-256 checksums
for `en-fa.tzf.gz`, `tinylid.bin.gz` and `silero_vad.onnx.gz`. The installed
models occupied about 40 MiB. The native library reported English and Persian.

The test locally synthesizes a 30-second black video at 20 fps with eSpeak
NG 1.52.0 at speed 145. It uses two ASR threads, the default `fa,en`
candidate order and no corrector. Both runs use the native ASR engine.
Voice packages, hardware, renderer timing and model versions can change the
results. The test checks specific anchor words and broad timing windows.
It is a reproducibility check for this setup, not an accuracy benchmark.

| Voice | Audio placement | Requested speech |
| --- | --- | --- |
| en-gb | 0.8 and 12.8 s | The weather is beautiful today. We can walk to the park. |
| fa | 6.8 and 24.8 s | سلام. امروز هوا خیلی خوب است. |

The first run calls `player.py` without `--demo`, samples the private cue
schedule and compares it to bright pixels near the bottom of the actual
VLC YUV output. The observed lead is cue start minus VLC media time at first
observation. The first window is computed before launching VLC, so that lead
excludes startup cost. The next five cues were available 6.4 to 13.6 media
seconds in advance. First cues began 60 to 240 ms after the scheduled audio
placements. Placement includes any leading silence from speech synthesis.
The six visible intervals began roughly 60–100 ms after their cue timestamps
by frame index. These are approximate timings, not a calibrated latency
measurement.

The second run uses the same Lua script, supervisor and worker with VLC's
stdin-only oldrc controls. While the first English cue was visible it sought
to 23 s, outside the cached range, then back to 1 s during the final Persian
phrase. It checked the active schedule at both destinations, exact English
text reuse and visible caption intervals in the video output. Neither run
opened a desktop GUI.

```text
Rendered frames [(22, 90), (140, 146), (164, 202), (262, 330), (499, 505), (524, 550)]
1040..4480 ms, first seen at 0 ms, lead 1040 ms | Wember is beautiful today, we can walk to the park.
6900..7220 ms, first seen at 500 ms, lead 6400 ms | سلام،
8100..10060 ms, first seen at 500 ms, lead 7600 ms | امروز تنها خیلی دوتا
13040..16480 ms, first seen at 1293 ms, lead 11747 ms | Wember is beautiful today, we can walk to the park.
24860..25220 ms, first seen at 12500 ms, lead 12360 ms | سلام،
26100..27500 ms, first seen at 12500 ms, lead 13600 ms | امروز تنها خیلی دور
At 1500 ms | Wember is beautiful today, we can walk to the park.
At 26100 ms | امروز تنها خیلی دور
At 1100 ms | Wember is beautiful today, we can walk to the park.
Seek capture (caption present, frames) [(False, 22), (True, 10), (False, 40), (True, 7), (False, 17), (True, 12), (False, 3), (True, 17)]
Native smoke test passed
```

### Recognition limits observed

The first `en-us` voice trial produced no English cues for the weather
sentence, even after the retry. The final fixture uses `en-gb` to exercise
both scripts. On that voice the padded windows returned no English words
before the fix. Retrying just the audible core recovered most of the
sentence, but the opening became “Wember”. Persian preserved the greeting
and some words, with substantial errors in the remaining phrase. A silent
core stayed clear. The same decoded source can yield different text when
context changes. These samples cannot establish real-world accuracy,
sustained throughput, or desktop playback quality.

No local language model was installed or used. The optional hook remains
off. It permits punctuation and casing edits and cannot safely infer the
missing words from these results.
