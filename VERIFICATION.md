# Verification

The cloud run used Debian 13 x86_64, Python 3.12.16, FFmpeg 7.1.6,
eSpeak NG 1.52.0 and Debian VLC 3.0.24. VLC ran with a headless YUV
video output. No user media, desktop computer or model packs were used.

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

The complete run passed ten tests. A silent first track and delayed speech
on the second track let the test distinguish stream selection from seeking.
The first audible sample over threshold landed at 6813.1875 ms from three
different window starts. An MP4 remux with a two-second container origin
also retained the expected relative onset. The 20 fps diagnostic overlay
appeared in two distinct intervals with a clear gap. Frame indices can vary
with scheduling. These observations measure fixture behavior only.

```text
test_delayed_second_stream (test_player.MediaTests.test_delayed_second_stream) ... Absolute onset ms [6813.1875, 6813.1875, 6813.1875]
ok
test_entry_point_render (test_player.MediaTests.test_entry_point_render) ... 20 fps caption frame range 15 55
20 fps caption frame range 135 174
ok
test_mp4_nonzero_container_origin (test_player.MediaTests.test_mp4_nonzero_container_origin) ... ok
test_player_controls (test_player.MediaTests.test_player_controls) ... ok
test_wrapper_contract (test_player.MediaTests.test_wrapper_contract) ... ok
test_allowlist (test_player.TimelineTests.test_allowlist) ... ok
test_local_correction (test_player.TimelineTests.test_local_correction) ... ok
test_overlap_midpoint_and_jitter (test_player.TimelineTests.test_overlap_midpoint_and_jitter) ... ok
test_seek_pause_rate_and_cache (test_player.TimelineTests.test_seek_pause_rate_and_cache) ... ok
test_worker_cancellation (test_player.TimelineTests.test_worker_cancellation) ... ok

----------------------------------------------------------------------
Ran 10 tests in 13.796s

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

## Outstanding checks

With the native packs installed, run the recognition command from the
README against known English and Persian speech, including pauses and
code switches. Compare displayed words to the audio, seek outside the
cache, pause on a cue, change speed and switch to a second listed video.
Record model startup time, missed cues, readability, accuracy and sustained
throughput on that hardware. None of those model performance measurements
can be inferred from this diagnostic run.
