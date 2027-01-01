"""Finite media windows. All public timestamps are media milliseconds."""
import array
from collections import OrderedDict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import subprocess
import sys
import unicodedata

CORE = 6000
CONTEXT = 1500
RATE = 16000
FORMATS = "mov,matroska,webm,avi,mpeg,mpegts,flv,ogg,wav"


@dataclass(frozen=True)
class Cue:
    start: int
    end: int
    text: str


def input_flags():
    return ["-v", "error", "-protocol_whitelist", "file,pipe",
            "-format_whitelist", FORMATS]


def duration_ms(path, track):
    info = subprocess.run(
        ["ffprobe", *input_flags(), "-select_streams", f"a:{track}",
         "-show_entries", "stream=index:format=duration", "-of", "json", str(path)],
        capture_output=True, timeout=15, check=True)
    data = json.loads(info.stdout)
    if not data["streams"]:
        raise ValueError(f"No audio track {track} in {path.name}")
    seconds = float(data.get("format", {}).get("duration", 0))
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Need a finite, seekable file with known duration")
    return math.ceil(seconds * 1000)


def decode(path, track, lo, hi):
    """Seek in the container timeline. Keep any leading silence or PTS gaps."""
    start = f"{lo/1000:.3f}"
    filters = f"asetpts=PTS-{start}/TB,aresample=16000:async=1:first_pts=0"
    command = ["ffmpeg", "-nostdin", *input_flags(), "-copyts", "-start_at_zero",
               "-ss", start, "-i", str(path), "-map", f"0:a:{track}", "-vn",
               "-af", filters, "-t", f"{(hi-lo)/1000:.3f}", "-ac", "1",
               "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    raw = subprocess.run(command, capture_output=True, check=True, timeout=30).stdout
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    return array.array("f", (sample / 32768 for sample in samples))


def lettering(text):
    return "".join(c for c in text if not c.isspace()
                   and not unicodedata.category(c).startswith("P")).lower()


def vocabulary(text):
    # Preserve interior punctuation (e.g. decimals and contractions).
    return [word.rstrip(".,!?;:،؛؟。！？，").lower() for word in text.split()]


def corrected(cue, correct):
    """A trusted local callback may adjust punctuation/case, never timing."""
    if correct is None:
        return cue
    try:
        proposal = correct(cue.text)
        if (isinstance(proposal, str) and proposal.strip()
                and len(proposal) <= len(cue.text) + 10
                and all(c.isprintable() or c in "\n\u200c" for c in proposal)
                and vocabulary(proposal) == vocabulary(cue.text)):
            return Cue(cue.start, cue.end, proposal.strip())
    except Exception:
        pass
    return cue


def owned(records, lo, left, right, word_type):
    """Assign each estimated word to exactly one half-open core by midpoint."""
    for record in records:
        for w in record["words"]:
            a = float(w["start"]) * 1000 + lo
            b = float(w["end"]) * 1000 + lo
            if a < b and left <= (a+b)/2 < right:
                yield word_type(w["text"], max(left, a)/1000, min(right, b)/1000,
                                record["language"], w.get("join", False))


class Recognizer:
    def __init__(self, options):
        self.engine = self.correct = None
        self.track = options["track"]
        if options["demo"]:
            return
        sys.path.insert(0, options["subtitles"])
        import subtitles
        self.subtitles = subtitles
        root, model, parse, self.infer, _ = subtitles.resolve_engine(
            Path(options["engine"]) if options["engine"] else None)
        self.engine = model(root / ".deps/tinyasr", options["threads"],
                            parse(options["languages"]), None)
        if options["corrector"]:
            from runpy import run_path
            self.correct = run_path(options["corrector"])["correct"]

    def window(self, path, left, duration):
        right = min(left + CORE, duration)
        lo, hi = max(0, left-CONTEXT), min(duration, right+CONTEXT)
        pcm = decode(path, self.track, lo, hi)
        if not pcm:
            return []
        if self.engine is None:
            # Explicit diagnostic only. This label is never an ASR result.
            if right - left <= 800:
                return []
            return [Cue(left + 700, min(right, left + 2700), "DEMO   TinyASR VLC")]
        words = list(owned(self.infer(pcm, self.engine), lo, left, right,
                           self.subtitles.Word))
        # Context from an adjacent phrase can suppress all words in a
        # speech-bearing core. Retry once without padding, never merge drafts.
        if not words and (lo != left or hi != right):
            core = pcm[(left-lo)*RATE//1000:(right-lo)*RATE//1000]
            if sum(abs(sample) > .01 for sample in core) >= RATE // 5:
                words = list(owned(self.infer(core, self.engine), left, left, right,
                                   self.subtitles.Word))
        result = []
        for c in self.subtitles.make_cues(words, right / 1000, width=42):
            cue = Cue(max(left, c.start_ms), min(right, c.end_ms), c.text)
            if cue.end > cue.start:
                result.append(corrected(cue, self.correct))
        return result

    def close(self):
        if self.engine is not None:
            self.engine.close()


class Timeline:
    """Bounded lookahead, no backlog. Cache empty windows as well as speech."""
    def __init__(self):
        self.cache = OrderedDict()
        self.cost_ms = 2000

    def horizon(self, rate):
        return min(36000, max(12000, round((CORE + 3*self.cost_ms) * rate)))

    def plan(self, path, now, rate, duration):
        if now >= duration:
            return []
        start = now // CORE * CORE
        stop = min(duration, now + self.horizon(rate))
        return [(path, t) for t in range(start, stop, CORE)]

    def finish(self, key, cues, elapsed_ms):
        self.cache[key] = cues
        self.cache.move_to_end(key)
        if len(self.cache) > 96:
            self.cache.popitem(last=False)
        self.cost_ms = 0.75 * self.cost_ms + 0.25 * elapsed_ms

    def visible(self, keys):
        result = []
        for key in keys:
            if key not in self.cache:
                continue
            self.cache.move_to_end(key)
            for cue in self.cache[key]:
                # Suppress the same boundary word if ASR jitter moved its midpoint.
                if result and cue.start == result[-1].end == key[1]:
                    words = cue.text.split()
                    if words and lettering(words[0]) == lettering(result[-1].text.split()[-1]):
                        if len(words) == 1:
                            continue
                        cue = Cue(cue.start, cue.end, " ".join(words[1:]))
                result.append(cue)
        return result
