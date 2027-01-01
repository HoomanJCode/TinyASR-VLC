"""Generate fixtures locally. Opt in to the real VLC and wrapper checks."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from captions import CORE, Cue, Recognizer, Timeline, corrected, decode, duration_ms, owned
from player import ROOT, Worker, read_clock, schedule


class TimelineTests(unittest.TestCase):
    def test_seek_pause_rate_and_cache(self):
        line = Timeline()
        normal = line.plan(0, 0, 1, 200000)
        self.assertEqual(normal, [(0, 0), (0, CORE)])
        self.assertEqual(normal, line.plan(0, 0, 1, 200000))
        self.assertGreater(len(line.plan(0, 0, 2, 200000)), len(normal))
        line.finish(normal[0], [], 5000)
        self.assertGreater(line.horizon(1), 12000)
        self.assertEqual(line.horizon(30), 36000)
        self.assertEqual(line.plan(0, 199100, 1, 200000), [(0, 198000)])
        self.assertEqual(line.plan(0, 200000, 1, 200000), [])
        self.assertIn(normal[0], line.cache)
        self.assertNotIn((1, 0), line.cache)
        for t in range(120):
            line.finish((1, CORE*t), [], 1)
        self.assertEqual(len(line.cache), 96)
        self.assertNotIn(normal[0], line.cache)

    def test_overlap_midpoint_and_jitter(self):
        raw = [{"words": [dict(text="word", start=5.8, end=6.2)], "language": "en"}]
        self.assertFalse(list(owned(raw, 0, 0, CORE, lambda *x: x)))
        self.assertEqual(list(owned(raw, 0, CORE, 2*CORE, lambda *x: x)),
                         [("word", 6, 6.2, "en", False)])
        line = Timeline()
        line.finish((0, 0), [Cue(5700, 6000, "One word")], 1)
        line.finish((0, CORE), [Cue(6000, 6700, "Word again")], 1)
        self.assertEqual(line.visible([(0, 0), (0, CORE)])[-1], Cue(6000, 6700, "again"))

    def test_local_correction(self):
        cue = Cue(1, 10, "hello 42")
        self.assertEqual(corrected(cue, lambda _: "Hello, 42."), Cue(1, 10, "Hello, 42."))
        for fn in (None, lambda _: "hello 43", lambda _: "goodbye", lambda _: 1/0):
            self.assertEqual(corrected(cue, fn), cue)
        decimal = Cue(1, 10, "1.2")
        self.assertEqual(corrected(decimal, lambda _: "12"), decimal)
        self.assertEqual(schedule(7, [Cue(2, 5, "سلام\nworld")]), "7\n2\t5\tسلام\x1fworld\n")

    def test_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            clock = Path(tmp) / "clock"
            for uri, index in [("file:///a%20b", 0), ("file:///other", None),
                               ("file://host/a%20b", None), ("https://host/a", None)]:
                clock.write_text("3\n3100\n1.5\npaused\n" + uri + "\n")
                self.assertEqual(read_clock(clock, {"/a b": 0}), (3, index, 3100, 1.5, "paused"))

    def test_retry_audible_empty_window_only_once(self):
        r = Recognizer(dict(track=0, demo=True))
        r.engine = object()
        r.subtitles = Mock()
        r.subtitles.make_cues.return_value = []
        r.infer = Mock(return_value=[])
        with patch("captions.decode", return_value=[0.1]*144000):
            r.window("fixture", 6000, 20000)
        self.assertEqual([len(c.args[0]) for c in r.infer.call_args_list], [144000, 96000])
        with patch("captions.decode", return_value=[0.0]*144000):
            r.window("fixture", 6000, 20000)
        self.assertEqual(r.infer.call_count, 3)

    def test_worker_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker = Worker(Path(tmp), dict(demo=True, track=0, media=[["unused", 9000]]))
            worker.start((0, 0))
            child = worker.process
            worker.close()
            self.assertIsNotNone(child.poll())
            self.assertIsNone(worker.job)


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.video = cls.folder / "test سلام #1.mkv"
        sound = cls.folder / "speech.wav"
        if shutil.which("espeak-ng"):
            subprocess.run(["espeak-ng", "-w", str(sound), "Hello, this is a local caption test."],
                           check=True)
        else:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "sine=frequency=440:duration=2", str(sound)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=black:s=400x240:r=20:d=10", "-f", "lavfi", "-i",
                        "anullsrc=r=16000:cl=mono:d=10", "-itsoffset", "6.8", "-i", str(sound),
                        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "ffv1",
                        "-c:a", "pcm_s16le", str(cls.video)], check=True)

    def test_delayed_second_stream(self):
        self.assertEqual(duration_ms(self.video, 1), 10000)
        with self.assertRaises(ValueError):
            duration_ms(self.video, 2)
        self.assertEqual(max(decode(self.video, 0, 4500, 9000)), 0)
        onsets = []
        for lo in (0, 4500, 6700):
            pcm = decode(self.video, 1, lo, 9000)
            onsets.append(lo + next(i for i, v in enumerate(pcm) if abs(v) > .01) / 16)
        print("Absolute onset ms", onsets, flush=True)
        self.assertLess(max(onsets)-min(onsets), 5)
        self.assertAlmostEqual(onsets[0], 6800, delta=120)

    def test_mp4_nonzero_container_origin(self):
        target = self.folder / "nonzero.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.video), "-map", "0:v",
                        "-map", "0:a:1", "-c:v", "mpeg4", "-c:a", "aac",
                        "-output_ts_offset", "2", str(target)], check=True)
        origin = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                          "format=start_time", "-of", "csv=p=0", str(target)])
        self.assertAlmostEqual(float(origin), 2, delta=.05)
        for lo in (0, 4500, 6700):
            pcm = decode(target, 0, lo, 9000)
            onset = lo + next(i for i, v in enumerate(pcm) if abs(v) > .01) / 16
            self.assertAlmostEqual(onset, 6800, delta=120)

    @unittest.skipUnless(os.getenv("SWITCH_ROOT"), "requires both private Python wrappers")
    def test_wrapper_contract(self):
        # Use actual transcribe_audio and make_cues. Stub ONLY the native model.
        sys.path.insert(0, os.environ["SWITCH_ROOT"])
        self.addCleanup(sys.path.pop, 0)
        import tinyasr_models

        class Stub:
            def __init__(self, base, threads, languages, models):
                self.languages = languages

            def transcribe(self, pcm, language):
                onset = next(i for i, v in enumerate(pcm) if abs(v) > .01) / 16000
                return [dict(text="fixture", start=onset, end=onset+.5)]

            def close(self):
                pass

        with patch.object(tinyasr_models, "TinyASR", Stub):
            rec = Recognizer(dict(track=1, demo=False, threads=2, corrector=None,
                                  languages="en", engine=os.environ["SWITCH_ROOT"],
                                  subtitles=os.environ["SUBTITLES_ROOT"]))
            self.addCleanup(rec.close)
            self.assertEqual(rec.window(self.video, 0, 10000), [])
            cue, = rec.window(self.video, CORE, 10000)
            self.assertEqual(cue.text, "fixture")
            self.assertAlmostEqual(cue.start, 6800, delta=120)
            self.assertEqual(cue.end-cue.start, 500)

    @unittest.skipUnless(os.getenv("TEST_VLC"), "set TEST_VLC=1 to run VLC 3")
    def test_entry_point_render(self):
        frames = self.folder / "demo.yuv"
        run = subprocess.run([sys.executable, str(ROOT / "player.py"), "--demo", "--track", "1",
                              "--verbose", "--headless", str(frames), str(self.video)],
                             timeout=30, text=True, capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr[-1200:])
        self.assertIn("cues=2", run.stdout)
        # VLC's YUV output includes a stream header and FRAME delimiters.
        data = frames.read_bytes().split(b"FRAME\n")[1:]
        self.assertAlmostEqual(len(data), 200, delta=5)
        lit = [i for i, frame in enumerate(data) if max(frame[400*160:400*240]) > 140]
        self.assertTrue(lit)
        for offset in (0, 120):
            group = [i for i in lit if offset <= i < offset+120]
            print("20 fps caption frame range", group[0], group[-1], flush=True)
            self.assertAlmostEqual(group[0], offset + 14, delta=7)
            self.assertAlmostEqual(group[-1], offset + 54, delta=7)
            self.assertGreater(len(group), 31)

    @unittest.skipUnless(os.getenv("TEST_VLC"), "requires VLC 3 oldrc and Lua")
    def test_player_controls(self):
        # Send ordinary VLC controls over stdin. No TCP listener.
        second = self.folder / "second.mkv"
        shutil.copyfile(self.video, second)
        scripts = self.folder / "vlc/lua/intf"
        scripts.mkdir(parents=True)
        shutil.copyfile(ROOT / "tinyasr.lua", scripts / "tinyasr.lua")
        env = dict(os.environ, XDG_DATA_HOME=str(self.folder), TINYASR_SESSION=str(self.folder))
        allowed = {str(self.video): 0, str(second): 1}
        command = ["vlc", "--ignore-config", "--no-one-instance", "-I", "oldrc", "--rc-fake-tty",
                   "--no-metadata-network-access", "--extraintf=luaintf", "--lua-intf=tinyasr",
                   "--aout=dummy", "--vout=dummy", str(self.video), str(second)]
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, text=True) as proc:
            def wait_for(predicate):
                end = time.monotonic() + 4
                clock = self.folder / "clock"
                sample = None
                while time.monotonic() < end:
                    if clock.exists():
                        sample = read_clock(clock, allowed)
                        if predicate(*sample):
                            return sample
                    time.sleep(.04)
                self.fail(f"unexpected VLC clock {sample}")

            def send(command):
                print(command, file=proc.stdin, flush=True)

            try:
                seq, *_ = wait_for(lambda s, i, t, r, state: i == 0 and t > 600)
                send("pause")
                paused = wait_for(lambda s, i, t, r, state: state == "paused")
                time.sleep(.4)
                self.assertEqual(read_clock(self.folder / "clock", allowed), paused)
                send("pause")
                wait_for(lambda s, i, t, r, state: state == "playing" and t > paused[2])
                send("seek 6")
                wait_for(lambda s, i, t, r, state: 5900 <= t < 7600)
                send("faster")
                wait_for(lambda s, i, t, r, state: r > 1.2)
                send("seek 1")
                wait_for(lambda s, i, t, r, state: 900 <= t < 2500)
                send("next")
                wait_for(lambda s, i, t, r, state: s > seq and i == 1)
            finally:
                proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    unittest.main()
