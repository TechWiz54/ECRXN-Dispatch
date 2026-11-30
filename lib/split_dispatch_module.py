# lib/split_dispatch_module.py
"""
Split Dispatch: join a tones-only upload to the voice upload(s) that follow it on the same talkgroup.

Recorders (SDRTrunk, Trunk Recorder, ...) upload each transmission on its own, so a page that is keyed up twice
(tones, then the dispatcher's voice) arrives as two uploads. With Split Dispatch on:

  * a clip with tones but not enough voice after them is HELD;
  * the next clip on the same talkgroup that has real voice is joined to it - however short the voice
    ("Engine 5 respond") - and the joined call is processed;
  * more tones while only tones are held are stacked (Fire + EMS paged back to back, then the voice);
  * tones that arrive while the held call already has its voice start a NEW call (the held one is sent first),
    so two pages are never run together;
  * a held call that never gets more voice is sent on its own if it has some voice, and quietly dropped if it is
    only tones;
  * uploads on one talkgroup are decided in the order they arrived, so a voice clip that arrives while the tones
    before it are still being checked waits for them instead of being thrown away.

Clips are matched on the recorder's timestamps (start_time / dateTime) when it sends them: the voice must start
within the merge window after the held audio ends. Held calls live in this process's memory, so run one server
process (WEB_CONCURRENCY=1, the default) when Split Dispatch is used.
"""
from __future__ import annotations

import itertools
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import webrtcvad
from pydub import AudioSegment

module_logger = logging.getLogger("icad_dispatch.split_dispatch")

MIN_VOICE_S = 0.5        # less speech than this is a squelch tail or key-up, not voice
TONE_GUARD_S = 0.35      # skip this long after the last tone: its decay is heard as speech
VOICE_BAND_HZ = (400, 2800)  # judged in the core voice band, clear of radio filter edges, hum and rumble
MAX_TONALITY = 0.80      # a frame with this share of its energy in 3 FFT bins is a tone, not speech
RUN_MIN_S = 0.24         # speech only counts in runs at least this long (radio pops are shorter)
PEAK_RANGE_DB = 15.0     # ... with at least RUN_MIN_S of frames within this much of the run's loudest
SYLLABLE_SWING_DB = 3.0  # ... whose loudness varies at least this much (std, dB); static, even bursty, is flatter
MAX_FLATNESS = 0.40      # ... and a voice's harmonics in its spectrum (hiss, even fluttering, is ~0.5)
MORE_VOICE_WAIT_S = 12.0  # a held call with voice waits this long for more voice before it is sent
UPLOAD_GRACE_S = 60.0    # tones only: the voice still has to be spoken and uploaded, so wait this much longer
TURN_WAIT_S = 30.0       # longest a clip waits for earlier uploads on its talkgroup to be checked
CLOCK_SLACK_S = 2.0      # slack when comparing timestamps
JOIN_SILENCE_MS = 1500   # silence put between joined clips
DUPLICATE_OVERLAP = 0.5  # a clip overlapping a held or just-sent one by this share of the shorter is the same
                         # transmission uploaded again (the whole call after its tones, simulcast, two recorders)
RECENT_KEEP_S = 180.0    # how long sent clips are remembered for spotting duplicates

Key = Tuple[int, str]

_vad = webrtcvad.Vad(2)


def voice_seconds(seg: AudioSegment, start_s: float = 0.0, frame_ms: int = 20) -> float:
    """Seconds of real speech in *seg* from *start_s* on.

    WebRTC-VAD alone calls tones, steady static and a squelch crash speech. So frames that are a pure tone are
    dropped, and a run of the remaining VAD speech frames (gaps of up to two frames bridged) only counts when it is
    at least RUN_MIN_S long, at least RUN_MIN_S of it is within PEAK_RANGE_DB of its loudest, those loud frames rise
    and fall like syllables (a crash dropping to silence doesn't count: only the loud frames are compared), and
    their spectrum has a voice's peaks rather than hiss's spread. All judged in VOICE_BAND_HZ."""
    seg = seg[int(max(0.0, start_s) * 1000):]
    if len(seg) < frame_ms:
        return 0.0
    seg = seg.set_frame_rate(16_000).set_channels(1).set_sample_width(2)
    pcm = seg.raw_data
    step = int(16_000 * frame_ms / 1000) * 2
    frames = [pcm[i:i + step] for i in range(0, len(pcm) - step + 1, step)]
    samples = np.frombuffer(pcm[:len(frames) * step], dtype=np.int16).astype(np.float64).reshape(len(frames), -1)
    power = np.abs(np.fft.rfft(samples * np.hanning(samples.shape[1]), axis=1)) ** 2 + 1e-9
    hz_per_bin = 16_000 / samples.shape[1]
    power = power[:, int(VOICE_BAND_HZ[0] / hz_per_bin):int(VOICE_BAND_HZ[1] / hz_per_bin) + 1]
    level = 10 * np.log10(np.mean(power, axis=1))                                 # dB per frame
    flatness = np.exp(np.mean(np.log(power), axis=1)) / np.mean(power, axis=1)    # ~0.5 hiss, low for a voice
    tonality = np.sort(power, axis=1)[:, -3:].sum(axis=1) / power.sum(axis=1)     # ~1 for a pure tone

    flags = [_vad.is_speech(f, 16_000) and tonality[i] <= MAX_TONALITY for i, f in enumerate(frames)]

    # bridge 1-2 frame dropouts inside speech
    for i in range(1, len(flags) - 1):
        if not flags[i] and flags[i - 1]:
            j = i
            while j < len(flags) and not flags[j] and j - i < 2:
                j += 1
            if j < len(flags) and flags[j] and j - i <= 2:
                for k in range(i, j):
                    flags[k] = True

    min_run = max(1, int(round(RUN_MIN_S * 1000 / frame_ms)))
    total = 0
    start = None
    for i, f in enumerate(flags + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            run = level[start:i]
            loud = run >= run.max() - PEAK_RANGE_DB
            if (len(run) >= min_run
                    and np.count_nonzero(loud) >= min_run
                    and np.std(run[loud]) >= SYLLABLE_SWING_DB
                    and np.percentile(flatness[start:i][loud], 25) <= MAX_FLATNESS):
                total += len(run)
            start = None
    return total * frame_ms / 1000.0


@dataclass
class Clip:
    seg: AudioSegment
    duration: float
    call_data: Dict[str, Any]
    has_tones: bool
    voice_s: float          # real speech (after the last tone, for a clip with tones)
    start: float            # when it was spoken (recorder clock, else arrival - duration)
    arrived: float

    @property
    def end(self) -> float:
        return self.start + self.duration


def _same_transmission(a: "Clip", b: "Clip") -> bool:
    """Two uploads of one transmission: both with tones (or both without) and overlapping in time. Recorders often
    upload the tones, then the whole call again (tones + voice) with the same start; joining those would play the
    tones twice."""
    if a.has_tones != b.has_tones:
        return False
    overlap = min(a.end, b.end) - max(a.start, b.start)
    return overlap >= DUPLICATE_OVERLAP * max(0.1, min(a.duration, b.duration))


@dataclass
class Held:
    key: Key
    gen: int
    clips: List[Clip] = field(default_factory=list)
    timer: Optional[threading.Timer] = None

    @property
    def voice_s(self) -> float:
        return sum(c.voice_s for c in self.clips)

    @property
    def has_voice(self) -> bool:
        return self.voice_s >= MIN_VOICE_S

    @property
    def end(self) -> float:
        return max(c.end for c in self.clips)

    @property
    def last_arrived(self) -> float:
        return max(c.arrived for c in self.clips)

    def describe(self) -> str:
        return " + ".join(f"{'tones' if c.has_tones else 'voice'} {c.duration:.1f}s/{c.voice_s:.1f}s speech"
                          for c in self.clips)


@dataclass
class Decision:
    action: str                       # "hold" | "process" | "ignore" | "single"
    clips: List[Clip] = field(default_factory=list)
    reason: str = ""


class SplitTracker:
    """Held calls and upload order, per (system, talkgroup)."""

    def __init__(self):
        self._cv = threading.Condition()
        self._tickets: Dict[Key, List[int]] = {}
        self._held: Dict[Key, Held] = {}
        self._recent: Dict[Key, List[Clip]] = {}     # clips already sent, for spotting duplicates
        self._seq = itertools.count(1)
        self._gen = itertools.count(1)
        self._finish: Optional[Callable[[Held], None]] = None
        self._warned = False

    def set_finisher(self, fn: Callable[[Held], None]) -> None:
        """fn(held) processes a held call that has voice (called on a background thread)."""
        self._finish = fn

    # --- upload order ----------------------------------------------------------------------------------------
    def arrive(self, key: Key) -> int:
        with self._cv:
            t = next(self._seq)
            self._tickets.setdefault(key, []).append(t)
            return t

    def leave(self, key: Key, ticket: int) -> None:
        with self._cv:
            q = self._tickets.get(key) or []
            if ticket in q:
                q.remove(ticket)
            if not q:
                self._tickets.pop(key, None)
            self._cv.notify_all()

    def wait_turn(self, key: Key, ticket: int, timeout: float = TURN_WAIT_S) -> bool:
        """Wait until every upload that arrived before *ticket* on this talkgroup has been decided."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                q = self._tickets.get(key) or []
                if not q or q[0] == ticket or ticket not in q:
                    return True
                left = deadline - time.monotonic()
                if left <= 0:
                    module_logger.warning("[split][%s/%s] waited %.0fs for an earlier upload; going ahead",
                                          key[0], key[1], timeout)
                    return False
                self._cv.wait(left)

    # --- deciding --------------------------------------------------------------------------------------------
    def decide(self, key: Key, clip: Clip, window_s: float, need_voice_s: float) -> Decision:
        """Hold, join or pass on *clip*. Held calls that this clip closes are sent (or dropped) here too."""
        self._warn_workers()
        need_voice_s = max(need_voice_s, MIN_VOICE_S)    # tones alone are never a complete call
        with self._cv:
            held = self._held.get(key)

            # the same transmission uploaded twice: don't make it a second page
            recent = [c for c in self._recent.get(key, []) if clip.arrived - c.arrived <= RECENT_KEEP_S]
            self._recent[key] = recent
            if any(_same_transmission(clip, c) for c in recent):
                return Decision("ignore", reason="duplicate of a clip already sent")
            if held:
                twin = next((c for c in held.clips if _same_transmission(clip, c)), None)
                if twin is not None:
                    if clip.duration <= twin.duration + 0.5 and clip.voice_s <= twin.voice_s + MIN_VOICE_S:
                        return Decision("ignore", reason="duplicate of a held clip")
                    held.clips[held.clips.index(twin)] = clip          # this copy has more: keep it instead
                    if held.voice_s >= need_voice_s:
                        self._take(held)
                        return Decision("process", list(held.clips), f"joined {held.describe()}")
                    self._hold(held, window_s)
                    return Decision("hold", reason=f"holding {held.describe()} (fuller copy of a held clip)")

            if held and not self._can_join(held, clip, window_s):
                gap = clip.start - held.end
                self._release(held, f"next clip came {gap:.1f}s after it (window {window_s:.0f}s)")
                held = None

            if clip.has_tones:
                if held and held.has_voice:
                    # a new page after a call that already has its voice: that call is done
                    self._release(held, "new tones on the talkgroup")
                    held = None
                if held is None:
                    held = Held(key=key, gen=next(self._gen))
                held.clips.append(clip)
                if held.voice_s >= need_voice_s:
                    self._take(held)
                    return Decision("process", list(held.clips),
                                    "tones with voice" if len(held.clips) == 1 else f"joined {held.describe()}")
                self._hold(held, window_s)
                return Decision("hold", reason=f"holding {held.describe()}")

            # no tones
            if held is None:
                return Decision("single")
            if clip.voice_s < MIN_VOICE_S:
                return Decision("ignore", reason=f"no voice in it ({clip.voice_s:.1f}s speech); still holding")
            held.clips.append(clip)
            if held.voice_s >= need_voice_s:
                self._take(held)
                return Decision("process", list(held.clips), f"joined {held.describe()}")
            self._hold(held, window_s)
            return Decision("hold", reason=f"holding {held.describe()} for more voice")

    # --- internals (call with the lock held) -----------------------------------------------------------------
    @staticmethod
    def _can_join(held: Held, clip: Clip, window_s: float) -> bool:
        gap = clip.start - held.end
        if gap > window_s + CLOCK_SLACK_S:
            return False
        # wall-clock check too, in case the recorder's timestamps are off
        return clip.arrived - held.last_arrived <= window_s + clip.duration + UPLOAD_GRACE_S

    def _hold(self, held: Held, window_s: float) -> None:
        if held.timer:
            held.timer.cancel()
        held.gen = next(self._gen)
        wait = min(window_s, MORE_VOICE_WAIT_S) if held.has_voice else window_s + UPLOAD_GRACE_S
        t = threading.Timer(wait, self._expire, args=(held.key, held.gen))
        t.daemon = True
        held.timer = t
        self._held[held.key] = held
        t.start()
        module_logger.info("[split][%s/%s] holding %s (up to %.0fs)", held.key[0], held.key[1], held.describe(), wait)

    def _take(self, held: Held) -> None:
        """Stop holding *held* because it is being sent now."""
        self._recent.setdefault(held.key, []).extend(held.clips)
        if held.timer:
            held.timer.cancel()
            held.timer = None
        if self._held.get(held.key) is held:
            del self._held[held.key]

    def _release(self, held: Held, why: str) -> None:
        """Stop holding: send it on its own if it has voice, drop it if it is only tones."""
        self._take(held)
        if held.has_voice:
            module_logger.info("[split][%s/%s] sending held %s on its own: %s",
                               held.key[0], held.key[1], held.describe(), why)
            self._run_finish(held)
        else:
            module_logger.info("[split][%s/%s] dropping held tones with no voice (%s): %s",
                               held.key[0], held.key[1], held.describe(), why)

    def _expire(self, key: Key, gen: int) -> None:
        with self._cv:
            held = self._held.get(key)
            if not held or held.gen != gen:
                return
            self._release(held, "no more voice came")

    def _run_finish(self, held: Held) -> None:
        if not self._finish:
            module_logger.error("[split] no finisher set; held call lost")
            return
        threading.Thread(target=self._finish, args=(held,), daemon=True, name="split-finish").start()

    def _warn_workers(self) -> None:
        if self._warned:
            return
        self._warned = True
        try:
            workers = int(os.getenv("WEB_CONCURRENCY", "1"))
        except ValueError:
            workers = 1
        if workers > 1:
            module_logger.warning("Split Dispatch holds calls in memory, but WEB_CONCURRENCY=%s runs several "
                                  "server processes: tones and voice can land in different ones and not be "
                                  "joined. Set WEB_CONCURRENCY=1.", workers)


def join_clips(clips: List[Clip]) -> Tuple[AudioSegment, float, Dict[str, Any]]:
    """One recording from clips in the order they were spoken, with a short silence between them."""
    clips = sorted(clips, key=lambda c: (c.start, c.arrived))
    seg = clips[0].seg
    silence = AudioSegment.silent(duration=JOIN_SILENCE_MS, frame_rate=seg.frame_rate)
    for c in clips[1:]:
        seg = seg + silence + c.seg
    cd: Dict[str, Any] = {}
    for c in reversed(clips):          # the first clip's fields win, gaps filled from the later ones
        cd.update({k: v for k, v in c.call_data.items() if v not in (None, "")})
    cd["start_time"] = clips[0].call_data.get("start_time", clips[0].start)
    cd["duration"] = seg.duration_seconds
    return seg, seg.duration_seconds, cd


tracker = SplitTracker()
