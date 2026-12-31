"""Start VLC with a private Lua interface and a cancellable offline ASR worker."""
import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

from captions import CORE, Cue, Recognizer, Timeline, duration_ms

ROOT = Path(__file__).resolve().parent


def publish(path, text):
    staging = path.with_suffix(".tmp")
    staging.write_text(text, encoding="utf-8")
    staging.replace(path)


def recognize(directory):
    options = json.loads(sys.stdin.readline())
    recognizer = Recognizer(options)
    try:
        for line in sys.stdin:
            index, left = json.loads(line)
            path, duration = options["media"][index]
            cues = recognizer.window(path, left, duration)
            publish(directory / "result", json.dumps([asdict(c) for c in cues]))
    finally:
        recognizer.close()


class Worker:
    """A single warm model. Kill the worker AND its decoder on obsolete jobs."""
    def __init__(self, directory, options):
        self.directory = directory
        self.options = options
        self.result = directory / "result"
        self.process = self.job = None

    def start(self, key):
        assert self.job is None
        self.result.unlink(missing_ok=True)
        if self.process is None:
            self.process = subprocess.Popen(
                [sys.executable, str(ROOT / "player.py"), "_worker", str(self.directory)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
                start_new_session=True)
            self.process.stdin.write(json.dumps(self.options) + "\n")
        self.job = key
        self.started = time.monotonic()
        self.process.stdin.write(json.dumps(key) + "\n")
        self.process.stdin.flush()

    def poll(self, timeline):
        if self.process and self.process.poll() is not None:
            raise RuntimeError("Caption worker exited. Check FFmpeg, engine and model packs.")
        if self.job is None:
            return
        elapsed = (time.monotonic() - self.started) * 1000
        if self.result.exists():
            cues = json.loads(self.result.read_text(encoding="utf-8"))
            timeline.finish(self.job, [Cue(**c) for c in cues], elapsed)
            self.job = None
        elif elapsed > 120000:
            raise TimeoutError("Caption window exceeded 120 seconds")

    def close(self):
        if self.process is None:
            return
        process = self.process
        try:
            if self.job is None and process.poll() is None:
                process.stdin.close()
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
            if self.job or process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait()
        finally:
            process.stdin.close()
            self.process = self.job = None


def read_clock(clock, allowed):
    seq, ms, speed, state, uri = clock.read_text(encoding="utf-8").split("\n", 4)
    url = urlsplit(uri.rstrip("\n"))
    index = None
    if (url.scheme == "file" and not url.netloc and not url.query and not url.fragment
            and state in ("playing", "paused")):
        index = allowed.get(unquote(url.path))
    rate = float(speed)
    if not math.isfinite(rate) or rate <= 0:
        rate = 1.0
    return int(seq), index, max(0, int(ms)), rate, state


def schedule(seq, cues):
    lines = [str(seq)]
    for cue in cues:
        text = "\x1f".join(" ".join(line.split()) for line in cue.text.splitlines())
        lines.append(f"{cue.start}\t{cue.end}\t{text}")
    return "\n".join(lines) + "\n"


def supervise(player, worker, timeline, directory, media, verbose):
    allowed = {path: i for i, (path, _) in enumerate(media)}
    clock = directory / "clock"
    last = previous = None
    heartbeat = time.monotonic()
    stamp = None
    while player.poll() is None:
        time.sleep(0.04)
        if time.monotonic() - heartbeat > 10:
            raise RuntimeError("VLC Lua clock missing. Check VLC 3, Lua and XDG_DATA_HOME.")
        if not clock.exists():
            continue
        changed = clock.stat().st_mtime_ns
        if changed != stamp:
            stamp, heartbeat = changed, time.monotonic()
        seq, index, ms, rate, state = read_clock(clock, allowed)
        worker.poll(timeline)
        keys = [] if index is None else timeline.plan(index, ms, rate, media[index][1])
        # On a backwards seek a future job can still be in range. Give
        # priority to the earliest missing window at the new playhead.
        missing = next((key for key in keys if key not in timeline.cache), None)
        if worker.job and worker.job != missing:
            worker.close()
        if missing is not None and worker.job is None:
            worker.start(missing)
        # Keep the preceding core for deterministic deduplication at crossings.
        if keys and keys[0][1] >= CORE:
            keys.insert(0, (index, keys[0][1]-CORE))
        cues = timeline.visible(keys)
        message = schedule(seq, cues)
        if message != last:
            publish(directory / "cues", message)
            last = message
        signature = (seq, index, state, rate, ms // 1000, len(cues))
        if verbose and previous != signature:
            print(f"media={index} state={state} ms={ms} rate={rate:g} "
                  f"cues={len(cues)} job={worker.job}", flush=True)
            previous = signature
    if stamp is None and player.returncode == 0:
        raise RuntimeError("VLC exited without starting the Lua interface")
    return player.returncode


def launch(args, options):
    media = options["media"]
    with tempfile.TemporaryDirectory(prefix="tinyasr-vlc-") as tmp:
        directory = Path(tmp).resolve()
        scripts = directory / "vlc/lua/intf"
        scripts.mkdir(parents=True)
        shutil.copyfile(ROOT / "tinyasr.lua", scripts / "tinyasr.lua")
        environment = dict(os.environ, XDG_DATA_HOME=str(directory),
                           TINYASR_SESSION=str(directory))
        command = ["vlc", "--ignore-config", "--no-one-instance", "--osd",
                   "--no-video-title-show", "--no-metadata-network-access",
                   "--no-media-library", "--extraintf=luaintf", "--lua-intf=tinyasr",
                   "--audio-track", str(options["track"])]
        if args.headless:
            command.extend(["-I", "dummy", "--aout=dummy", "--vout=yuv",
                            "--avcodec-hw=none", "--play-and-exit",
                            "--yuv-file", str(directory / "frames.yuv")])
        command.extend(path for path, _ in media)
        worker = Worker(directory, options)
        timeline = Timeline()
        player = None
        try:
            # Prime before playback, without pausing or resuming a user's player.
            worker.start((0, 0))
            while worker.job:
                time.sleep(0.025)
                worker.poll(timeline)
            player = subprocess.Popen(command, env=environment)
            code = supervise(player, worker, timeline, directory, media, args.verbose)
            if args.headless and code == 0:
                with (directory / "frames.yuv").open("rb") as src, args.headless.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
            return code
        finally:
            worker.close()
            if player and player.poll() is None:
                player.terminate()
                try:
                    player.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    player.kill()
                    player.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", nargs="+", type=Path, help="Local video file(s)")
    parser.add_argument("--track", type=int, default=0, help="Zero-based audio track")
    parser.add_argument("--languages", default="fa,en")
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--engine-root", type=Path)
    parser.add_argument("--subtitles-root", type=Path, default=ROOT.parent / "TinyASR-Subtitles")
    parser.add_argument("--corrector", type=Path, help="Trusted local Python correct(text) hook")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--demo", action="store_true", help="Diagnostic labels only, no recognition")
    parser.add_argument("--headless", type=Path, metavar="NEW_YUV", help="Short demo test only")
    args = parser.parse_args(argv)
    if args.track < 0 or args.threads < 1:
        parser.error("Use a nonnegative track and at least one thread")
    if args.headless and (not args.demo or args.headless.exists()):
        parser.error("--headless requires --demo and a new output path")
    if not args.demo and not (args.subtitles_root / "subtitles.py").is_file():
        parser.error("Install TinyASR-Subtitles or set --subtitles-root (see README)")
    if args.demo and args.corrector:
        parser.error("--corrector requires recognition")
    try:
        media = []
        for source in args.media:
            path = source.resolve(strict=True)
            if not path.is_file() or "\n" in str(path) or "\r" in str(path):
                parser.error("Expected a regular local media file")
            media.append((str(path), duration_ms(path, args.track)))
        if args.headless and sum(d for _, d in media) > 30000:
            parser.error("Use short fixtures (30 seconds total maximum)")
        return launch(args, dict(media=media, demo=args.demo, languages=args.languages,
                                 track=args.track, threads=args.threads,
                                 engine=str(args.engine_root.resolve()) if args.engine_root else None,
                                 subtitles=str(args.subtitles_root.resolve()),
                                 corrector=str(args.corrector.resolve()) if args.corrector else None))
    except subprocess.CalledProcessError as e:
        print(e.stderr.decode(errors="replace").strip(), file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        print(f"TinyASR-VLC: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "_worker":
        recognize(Path(sys.argv[2]))
    else:
        sys.exit(main())
