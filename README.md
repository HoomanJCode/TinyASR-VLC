# TinyASR-VLC

Watch a local video in VLC 3 with captions prepared ahead of playback.
A Lua interface running inside VLC displays the current cue at the bottom
of the picture. A Python worker decodes upcoming audio with FFmpeg and
calls TinyASR on the CPU. The playback clock comes from VLC.

**Access requirement.** The playback demo below works with this repository
and local system tools. Speech recognition also requires access to the
private TinyASR-Subtitles wrapper. Without it, the setup commands for
recognition and the native smoke test cannot run.

**Experimental Linux MVP.** Launch through `player.py`. This is a VLC Lua
**interface** with a companion process. It does not install a compiled
module or a View-menu extension. Captions are an on-screen display (OSD)
overlay, so VLC's subtitle track menu, subtitle delay, saving and subtitle
styling do not control them. For offline SRT or WebVTT, see the private
[TinyASR-Subtitles](https://github.com/HoomanJCode/TinyASR-Subtitles).

## Check playback first

Use Linux x86_64, Python 3.10+, FFmpeg and FFprobe, and desktop VLC 3 with
Lua, a video output and a text renderer. All executables must be on PATH.
Run as an ordinary user. No Python packages are needed for the demo.

```bash
git clone https://github.com/HoomanJCode/TinyASR-VLC.git
cd TinyASR-VLC
python3 player.py --demo --verbose "/path/to/a local film.mp4"
```

Look for **DEMO TinyASR VLC** from about 0.7 to 2.7 seconds in each
six-second block with audio. This test decodes real audio but displays a
fixed diagnostic label. It never loads an ASR model.

## Enable local recognition

If you have access to TinyASR-Subtitles, start inside TinyASR-VLC in a
fresh workspace and use the reference revisions below.
The setup step needs Git, Bash, Rust/Cargo (tested with 1.93.1), a C
compiler, gzip and sha256sum. Review the dependency scripts before running.
Setup downloads native source and model packs. This repository ships neither.

```bash
git clone https://github.com/HoomanJCode/TinyASR-Subtitles.git ../TinyASR-Subtitles
git -C ../TinyASR-Subtitles checkout --detach 04acfdf0027413c4444d1ca51b4dda48e26f6594
(cd ../TinyASR-Subtitles && bash scripts/setup.sh en-fa)
python3 ../TinyASR-Subtitles/subtitles.py --list-languages
python3 player.py --languages fa,en --verbose "/path/to/interview.mkv"
```

The dependency setup uses the public
[TinyASR-Switch at c5cfb21](https://github.com/HoomanJCode/TinyASR-Switch/commit/c5cfb217a3ce127cff7d2f58b6c14a817aecadf1).
For existing installations use `--subtitles-root /path/to/TinyASR-Subtitles`
and `--engine-root /path/to/TinyASR-Switch`. The latter should contain the
built engine under `.deps/tinyasr`. Install packs for every requested code.
TinyASR-Switch selects decoders by phrase. Timing, language detection and
captions are estimates. There is no translation.

```bash
python3 player.py --track 1 --languages en --threads 2 first.mkv second.mp4
```

Tracks are zero-based. The first is the default. The chosen index is passed
to both VLC and FFmpeg for every listed file. Check stream ordering on
multi-track files. If you manually change audio in VLC, restart with the
corresponding `--track` to move the recognizer. Use trusted, finite, seekable
local files with known duration, preferably Matroska or MP4. URLs, playlists,
DVD navigation and live sources are outside this MVP.

## How playback works

1. The launcher checks each file and primes the first six seconds of the
   first video before opening a dedicated VLC instance. Startup includes
   model loading. Normal playback keeps one warm worker.
2. FFmpeg seeks to a window with up to 1.5 seconds of extra context on each
   side. It normalizes the container clock, shifts timestamps into window
   coordinates and resamples to mono 16 kHz PCM with gap compensation.
   Words belong to the block containing their midpoint. The wrapper groups
   them into cues. When no words survive and there are at least 200 ms
   worth of samples above 1% amplitude, the worker retries once without
   neighboring context. This extra inference costs time and can still miss
   speech. A repeated word touching an adjacent boundary is suppressed.
3. The worker targets 12–36 seconds ahead using playback rate and smoothed
   window cost, rounded up to whole blocks plus context. It caches up to 96
   finalized blocks, including silence, across the listed files. During a
   pause only the bounded buffer fills. A seek or file change cancels obsolete
   work, including the decoder. A cold seek may require reloading models.
4. Lua samples VLC every 50 ms, interpolating up to 250 ms between coarse
   playback updates. It looks up the current cue by media time, refreshing a
   short-lived OSD on its own channel. A file change invalidates the previous
   schedule. An unlisted item receives no captions.

A slow CPU, a cold seek or fast playback can miss cues. Late results do not
shift the timeline. Window boundaries can truncate phrases or lose genuine
word repetitions. OSD timing depends on VLC's clock and renderer. Audio
delay adjustments, unusual edit lists, discontinuities and changing a file's
contents during playback are untested. VLC 4, sandboxed packages, Windows
and macOS are unverified.

## Privacy and optional correction

The launcher uses argument arrays and a per-session private temporary
directory for the Lua script, playback clock and cue snapshots. No network
listener, API key, automatic media upload or model download is used during
playback. FFmpeg is limited to file/pipe protocols and a container allowlist.
The backend accepts only filenames explicitly supplied when launching. The
session directory is normally removed on exit. A crash may leave files.
VLC runs with its ordinary configuration ignored for this instance.

By default no text corrector runs. An optional **trusted local Python file**
can provide `correct(text: str) -> str` for a local model or a simple rule.
For example, save this as `punctuate.py` and add `--corrector ./punctuate.py`.

```python
def correct(text):
    return text.replace(",,", ",")
```

The hook sees one cue's text and cannot return new timestamps. The adapter
accepts small case and trailing punctuation edits only, compares individual
words and preserves interior punctuation and numbers. Exceptions and rejected
edits fall back to the original. Punctuation can still alter meaning. No
quality improvement is claimed. Hooks execute arbitrary Python with your
permissions, so use only reviewed offline code. Slow hooks consume lookahead.

## Verification and troubleshooting

The [native smoke test](VERIFICATION.md#native-english-and-persian-smoke-test)
ran the English/Persian model through the launcher and VLC 3.0.24 on Linux.
It checked the rendered captions, lookahead and seeks on generated speech.
The decoder missed some speech and made English and Persian word errors.
Desktop GUI operation remains unverified. Rust 1.85.1 failed to compile
the pinned CPU kernels. Use the tested 1.93.1 toolchain for setup.

To reproduce after installing the models, eSpeak NG and VLC 3 with the
YUV output and oldrc interface, run the following from this repository.
Adjust the engine path if setup used a sibling checkout.

```bash
python3 test_native.py --subtitles-root ../TinyASR-Subtitles \
  --engine-root ../TinyASR-Subtitles/.deps/TinyASR-Switch
```

The diagnostic `--headless NEW_YUV` option also works without `--demo`.
It writes raw video frames to a new local file. Limit this to small
test clips of at most 30 seconds total. Captures can be very large and
contain video content as well as recognized captions.

If VLC opens without captions, run the demo with `--verbose`. Check for a
matching media index, nonzero cue count and advancing time. A missing Lua
heartbeat usually means the VLC build lacks Lua or cannot see the temporary
XDG data directory. Audio-only playback lacks a video output for the OSD.
Close the launched VLC instance or interrupt the launcher to end the session.

## Dependencies and licensing

The public [TinyASR engine and model files at the pinned revision](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/README.md#license)
are listed by upstream under [Apache 2.0](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/LICENSE).
[TinyASR-Switch's attribution notes](https://github.com/HoomanJCode/TinyASR-Switch/blob/c5cfb217a3ce127cff7d2f58b6c14a817aecadf1/README.md#dependencies-and-attribution)
identify Silero VAD as MIT-licensed. The two Python wrappers list license
selection as pending at the referenced revisions. Their source, the engine
and model weights are separate dependencies. TinyASR-VLC has no separate
license file at present.
