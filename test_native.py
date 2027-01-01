"""Opt-in native recognition smoke test. Requires installed models and eSpeak NG."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from captions import Timeline
from player import ROOT, Worker, read_clock, supervise

ENGLISH = "The weather is beautiful today. We can walk to the park."
PERSIAN = "سلام. امروز هوا خیلی خوب است."


def fixture(folder):
    for language, text in [("en-gb", ENGLISH), ("fa", PERSIAN)]:
        subprocess.run(["espeak-ng", "-v", language, "-s", "145",
                        "-w", str(folder / (language+".wav")), text], check=True)
    target = folder / "speech.mkv"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        "color=black:s=400x240:r=20:d=30", "-i", str(folder / "en-gb.wav"),
        "-i", str(folder / "fa.wav"), "-filter_complex",
        "[1:a]adelay=800:all=1[a];[2:a]adelay=6800:all=1[b];"
        "[1:a]adelay=12800:all=1[c];[2:a]adelay=24800:all=1[d];"
        "[a][b][c][d]amix=inputs=4:normalize=0,apad=whole_dur=30[mix]",
        "-map", "0:v", "-map", "[mix]", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(target)
    ], check=True)
    return target


def snapshot(directory, video):
    """Observe the same sequence and half-open cue intervals as the Lua interface."""
    try:
        seq, index, ms, _, state = read_clock(directory / "clock", {str(video): 0})
        rows = (directory / "cues").read_text(encoding="utf-8").split("\n")
    except FileNotFoundError:
        return None
    if rows[0] != str(seq) or index != 0 or state != "playing":
        return None
    cues = []
    for row in rows[1:]:
        if row:
            start, end, text = row.split("\t")
            cues.append((int(start), int(end), text.replace("\x1f", " ")))
    return ms, cues


def rendered(path):
    # Black FFV1, 400 x 240, I420, 20 frames/s. Only captions light the lower third.
    with path.open("rb") as frames:
        header = frames.readline()
        assert b"W400 H240" in header and b"F20:1" in header, header
        while line := frames.readline():
            assert line.startswith(b"FRAME"), line[:32]
            pixels = frames.read(144000)
            assert len(pixels) == 144000
            yield max(pixels[400*160:96000]) > 140


def playback(folder, video, args):
    output = folder / "captions.yuv"
    command = [sys.executable, str(ROOT / "player.py"), "--headless", str(output),
               "--engine-root", str(args.engine_root), "--subtitles-root",
               str(args.subtitles_root), "--languages", "fa,en", str(video)]
    seen = {}
    with subprocess.Popen(command, env=dict(os.environ, TMPDIR=str(folder))) as process:
        try:
            deadline = time.monotonic() + 100
            while process.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError("native VLC playback stalled")
                for directory in folder.glob("tinyasr-vlc-*"):
                    state = snapshot(directory, video)
                    if state:
                        ms, cues = state
                        for cue in cues:
                            seen.setdefault(cue, ms)
                time.sleep(.04)
            if process.returncode:
                raise RuntimeError(f"player.py exited {process.returncode}")
        finally:
            if process.poll() is None:
                process.send_signal(2)

    active = list(rendered(output))
    assert abs(len(active)-600) <= 5, len(active)
    ranges = []
    for lit, group in groupby(enumerate(active), key=lambda pair: pair[1]):
        indices = [i for i, _ in group]
        if lit:
            ranges.append((indices[0], indices[-1]))
    print("Rendered frames", ranges)
    for (a, b, text), ms in sorted(seen.items()):
        print(f"{a}..{b} ms, first seen at {ms} ms, lead {a-ms} ms | {text}")
    for onset, token in [(800, "park"), (6800, "سلام"), (12800, "park"), (24800, "سلام")]:
        hits = [cue for cue in seen if abs(cue[0]-onset) <= 550 and token in cue[2].lower()]
        assert hits, (onset, token, seen)
        a, b, text = hits[0]
        assert seen[hits[0]] < a, (a, seen)
        assert any(abs(start*50-a) < 400 and abs(end*50-b) < 400
                   for start, end in ranges), (a, b, ranges)
    assert not any(active[360:470]), "caption remained in the silent block"


def seeks(folder, video, args):
    """Repeat with VLC's stdin test controller to force cold and cached seeks."""
    directory = folder / "seek"
    scripts = directory / "vlc/lua/intf"
    scripts.mkdir(parents=True)
    shutil.copyfile(ROOT / "tinyasr.lua", scripts / "tinyasr.lua")
    output = directory / "seek.yuv"
    env = dict(os.environ, XDG_DATA_HOME=str(directory), TINYASR_SESSION=str(directory))
    command = ["vlc", "--ignore-config", "--no-one-instance", "--osd", "--no-video-title-show",
               "--no-metadata-network-access", "--no-media-library", "--extraintf=luaintf",
               "--lua-intf=tinyasr", "-I", "oldrc", "--rc-fake-tty", "--aout=dummy",
               "--avcodec-hw=none", "--vout=yuv", "--yuv-file", str(output), str(video)]
    media = [(str(video), 30000)]
    worker = Worker(directory, dict(media=media, engine=str(args.engine_root),
                                   subtitles=str(args.subtitles_root), track=0, threads=2,
                                   languages="fa,en", demo=False, corrector=None))
    timeline = Timeline()
    with ThreadPoolExecutor(1) as pool, subprocess.Popen(
            command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True) as vlc:
        future = pool.submit(supervise, vlc, worker, timeline, directory, media, False)

        def wait_cue(token, lo, hi):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if future.done():
                    raise RuntimeError(f"supervisor stopped early: {future.result()}")
                state = snapshot(directory, video)
                if state:
                    ms, cues = state
                    for a, b, text in cues:
                        if lo <= ms < hi and a <= ms < b and token in text.lower():
                            print(f"At {ms} ms | {text}", flush=True)
                            return text
                time.sleep(.035)
            raise TimeoutError(f"missing {token} in [{lo}, {hi})")

        try:
            first = wait_cue("park", 1500, 4500)
            assert (0, 24000) not in timeline.cache
            print("seek 23", file=vlc.stdin, flush=True)
            wait_cue("امروز", 25500, 28300)
            time.sleep(.55)
            print("seek 1", file=vlc.stdin, flush=True)
            replay = wait_cue("park", 1100, 4500)
            assert replay == first
            time.sleep(.8)
        finally:
            vlc.terminate()
            try:
                vlc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                vlc.kill()
                vlc.wait()
            try:
                future.result(timeout=5)
            finally:
                worker.close()
    blocks = [(lit, len(list(group))) for lit, group in groupby(rendered(output))]
    print("Seek capture (caption present, frames)", blocks)
    assert len([n for lit, n in blocks if lit and n >= 5]) >= 3, blocks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-root", required=True, type=Path)
    parser.add_argument("--subtitles-root", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run with assertions enabled")
    with tempfile.TemporaryDirectory(prefix="native-test-") as tmp:
        folder = Path(tmp).resolve()
        video = fixture(folder)
        playback(folder, video, args)
        seeks(folder, video, args)
    print("Native smoke test passed")
