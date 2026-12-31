"""Editable notes in project samples and a small polyphonic synthesizer."""
from bisect import bisect_right
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache

import numpy as np
from scipy import signal

import kurve
import sampler
import synth
from pegel import RATE, resample


# The sounds on offer. A track plays one of them.
LOW_SOUNDS = ("808", "Bass")
MELODIES = ("Klavier", "E-Piano", "Gitarre", "E-Gitarre", "Zerrgitarre", "Pluck", "Fläche", "Bläser")
DRUMS = ("Kick", "Clap", "Hi-Hat", "Crash")
SOUNDS = LOW_SOUNDS + MELODIES + DRUMS
# No longer on offer, but older projects keep playing them unchanged.
OLD_SOUNDS = ("E-Bass", "Pick-Bass", "Wurli", "Riser", "808 Slide", "Hi-Hat offen")
BASSES = LOW_SOUNDS + ("E-Bass", "Pick-Bass", "808 Slide")
# Their notes say nothing about the harmony of a song.
UNPITCHED = DRUMS + ("Riser", "Hi-Hat offen")
# Older versions cannot open a project with these.
NEW_SOUNDS = ("808 Slide", "Bläser", "Riser", "Hi-Hat offen") + DRUMS
ELECTRIC = ("E-Gitarre", "Zerrgitarre")  # new in 0.8.3
PIANO = ("Klavier",)  # new in 0.8.6
# An imported snippet played at any pitch. The track keeps the audio as a Sample.
CUSTOM = "Eigener Klang"
INSTRUMENTS = SOUNDS + OLD_SOUNDS + (CUSTOM,)
SAMPLE_SECONDS = 20
DEFAULT_TIMBRE = (55, 40, 22)
LOW, HIGH = 24, 96
NAMES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "B", "H")


def name(pitch):
    return NAMES[pitch % 12] + str(pitch // 12 - 1)


@dataclass(frozen=True, order=True)
class Note:
    start: int
    end: int
    pitch: int
    velocity: int = 96
    curve: tuple = ()

    def __post_init__(self):
        if self.curve:
            object.__setattr__(self, "curve", kurve.checked(self.curve))
        if (not all(type(n) is int for n in (self.start, self.end, self.pitch, self.velocity))
                or not 0 <= self.start < self.end <= RATE*60*60*6
                or not LOW <= self.pitch <= HIGH or not 1 <= self.velocity <= 127):
            raise ValueError("Ungültige Note in der Instrumentenspur.")

    def shift(self, frames):
        return replace(self, start=self.start+frames, end=self.end+frames)


def finest_grid(notes, beat):
    """The coarsest grid from 1/8 on that shows every note, its start as well as its end."""
    # Cutting can leave slivers of a note. They say nothing about the grid.
    spans = [(n.start/beat, n.end/beat) for n in notes if n.end-n.start >= .04*beat]
    if not spans:
        return "1/8"
    def on(at, steps, slack=.015):
        return abs(at-round(at*steps)/steps) < slack
    shortest = min(b-a for a, b in spans)
    fine = next((steps for steps in (2,4) if shortest*steps >= .6), 8)
    starts = [a for a, _ in spans if on(a,8) or on(a,3)]
    ends = [b for _, b in spans]
    if 2*len(starts) < len(spans):
        # Freely moved clips lie on no grid. Then only the lengths count.
        starts, ends = [], [b-a for a, b in spans]
    points = starts+[b for b in ends if starts and (on(b,8,.004) or on(b,3,.004))]
    if shortest*3 >= .6 and sum(not on(p,8) for p in points) > sum(on(p,8) and not on(p,1) for p in points):
        return "Triolen"
    # Few ends lie right on a line. A note that ends closer to a thirty-second needs that grid.
    edges = [p for p in starts if on(p,8)]+[b for b in ends if on(b,8) or not on(b,3,.004)]
    return next((name for steps, name in ((2,"1/8"),(4,"1/16"))
                 if steps >= fine and all(on(p,steps,.056) for p in edges)), "1/32")


def retime(notes, old, new):
    # Round absolute boundaries so a long sequence never accumulates beat drift.
    for note in notes:
        start = round(note.start*old/new)
        yield replace(note, start=start, end=max(start+1, round(note.end*old/new)))


def clip_notes(clips):
    for clip in clips:
        for n in clip.asset.score:
            a, b = max(n.start, clip.start), min(n.end, clip.stop)
            if a < b:
                delta = clip.offset-clip.start
                length = n.end-n.start
                yield replace(n, start=a+delta, end=b+delta,
                              curve=kurve.section(n.curve,(a-n.start)/length,(b-n.start)/length))


def chords(notes):
    """Render overlapping notes together, with no silent buffers between phrases."""
    group = []
    end = 0
    for note in sorted(notes):
        if group and note.start >= end:
            yield group[0].start, tuple(n.shift(-group[0].start) for n in group)
            group = []
        end = max(end, note.end)
        group.append(note)
    if group:
        yield group[0].start, tuple(n.shift(-group[0].start) for n in group)


def note_blocks(notes, blocks, bar):
    """Group notes into clips like audio clips: (start, end, notes).

    A note belongs to the clip it starts in, which grows to hold it. Other notes get
    whole bars that never reach into a neighbouring clip. Clips without notes vanish.
    """
    spans = sorted([lo, hi, []] for lo, hi in blocks if lo < hi)
    starts = [s[0] for s in spans]
    fresh = []
    for n in sorted(notes):
        k = bisect_right(starts, n.start)-1
        if k >= 0 and n.start < spans[k][1]:
            spans[k][2].append(n)
            continue
        lo = max(n.start//bar*bar, spans[k][1] if k >= 0 else 0)
        hi = -(-n.end//bar)*bar
        if k+1 < len(spans):
            hi = min(hi, spans[k+1][0])
        hi = max(hi, n.end)
        if fresh and lo <= fresh[-1][1]:
            fresh[-1][1] = max(fresh[-1][1], hi)
            fresh[-1][2].append(n)
        else:
            fresh.append([lo, hi, [n]])
    merged = []
    for lo, hi, group in sorted(spans+fresh, key=lambda s: (s[0], s[1])):
        if not group:
            continue
        hi = max(hi, max(n.end for n in group))
        if merged and lo < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], hi)
            merged[-1][2].extend(group)
        else:
            merged.append([lo, hi, list(group)])
    return [(lo, hi, tuple(sorted(group))) for lo, hi, group in merged]


@dataclass(frozen=True, eq=False)
class Sample:
    """An imported sound. Played unchanged at root plus cents, resampled for other pitches."""
    samples: np.ndarray
    root: int = 60
    cents: int = 0
    name: str = ""

    def __post_init__(self):
        x = np.asarray(self.samples, dtype=np.float32)
        if x.ndim != 2 or x.shape[1] not in (1, 2) or not len(x):
            raise ValueError("Der eigene Klang braucht eine Mono- oder Stereoaufnahme.")
        if len(x) > RATE*SAMPLE_SECONDS:
            raise ValueError(f"Bitte einen kurzen Klang bis {SAMPLE_SECONDS} Sekunden wählen.")
        if not np.isfinite(x).all():
            raise ValueError("Der eigene Klang enthält ungültige Samples.")
        if (type(self.root) is not int or not LOW <= self.root <= HIGH
                or type(self.cents) is not int or not -50 <= self.cents <= 50):
            raise ValueError("Ungültiger Grundton für den eigenen Klang.")
        x = np.ascontiguousarray(x)
        x.flags.writeable = False
        object.__setattr__(self, "samples", x)
        object.__setattr__(self, "name", str(self.name)[:80])

    @classmethod
    def imported(cls, samples, name=""):
        """Trim silence, level the peak and find the root note of a fresh import."""
        x = np.asarray(samples, dtype=np.float32)
        if x.ndim != 2 or not len(x):
            raise ValueError("Der eigene Klang braucht eine Mono- oder Stereoaufnahme.")
        level = np.abs(x).max(axis=1)
        peak = float(level.max()) if np.isfinite(level).all() else 0
        if peak < 1e-4:
            raise ValueError("Die Datei ist stumm. Bitte einen hörbaren Klang wählen.")
        loud = np.flatnonzero(level > peak*10**(-50/20))
        lead = round(.002*RATE)
        x = x[max(0, loud[0]-lead):loud[-1]+1]
        if len(x) > RATE*SAMPLE_SECONDS:
            raise ValueError(f"Bitte einen kurzen Klang bis {SAMPLE_SECONDS} Sekunden wählen.")
        x = x * (.7/peak)
        fade = min(len(x), round(.004*RATE))
        x[len(x)-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
        root, cents = detect_root(x)
        return cls(x, root, cents, name)


def detect_root(samples):
    """The steady pitch of a snippet as (MIDI note, cents). Unpitched sounds count as C4."""
    if len(samples) < RATE//20:
        return 60, 0
    import melodie
    hz, error, voiced = melodie.analyse_pitch(melodie.mono(samples).astype(np.float64))
    if voiced.sum() < 5:
        return 60, 0
    midi = 69 + 12*np.log2(hz[voiced]/440)
    weight = np.maximum(.21 - error[voiced], .01)
    order = np.argsort(midi)
    middle = np.searchsorted(np.cumsum(weight[order]), weight.sum()/2)
    exact = float(np.clip(midi[order][min(middle, len(order)-1)], LOW, HIGH))
    root = int(round(exact))
    return root, int(np.clip(round((exact-root)*100), -50, 50))


@lru_cache(maxsize=96)
def _pitched(sample, pitch):
    """The whole sample at another pitch, resampled with a polyphase filter."""
    speed = 2**((pitch-sample.root-sample.cents/100)/12)
    if abs(speed-1) < 1e-4:
        return sample.samples
    step = Fraction(1/speed).limit_denominator(1200)
    out = resample(sample.samples, step.numerator, step.denominator)
    out = np.ascontiguousarray(out, dtype=np.float32)
    out.flags.writeable = False
    return out


def _sampled(sample, pitch, frames, brightness):
    played = _pitched(sample, pitch)
    body = np.zeros((frames, played.shape[1]), np.float32)
    body[:min(frames, len(played))] = played[:frames]
    if brightness != 55:
        gain = 10**((brightness-55)*.18/20)
        pole = np.exp(-2*np.pi*1500/RATE)
        low = signal.lfilter([1-pole], [1, -pole], body, axis=0)
        body = low + (body-low)*gain
    return body, .001


TOO_LONG = "Ein einzelner Ton darf höchstens zwei Minuten dauern."


def tone(sound, pitch, frames, velocity=96, brightness=55, release=0):
    """Render a single dry voice as (frames, channels), including its release."""
    if frames-release > RATE*120:
        raise ValueError(TOO_LONG)
    render = _short_tone if frames <= RATE*5 else _voice
    return render(sound, pitch, frames, velocity, brightness, release)


# Treble lift in dB. The recordings were made without any studio processing.
PRESENCE = {"Klavier":2, "E-Piano":4.5, "Wurli":2.5, "Gitarre":2, "E-Bass":7, "Pick-Bass":3}


def _recorded(sound, pitch, frames, velocity, brightness):
    body = sampler.sample(sampler.MODELS[sound],pitch,velocity,frames)
    if sound in BASSES:
        body = .58*np.tanh(2.15*body)
    db = PRESENCE[sound] + (brightness-55)*.18 + (velocity-96)*.05
    gain = 10**(db/20)
    pole = np.exp(-2*np.pi*(520 if sound in BASSES else 1350)/RATE)
    low = signal.lfilter([1-pole],[1,-pole],body,axis=0)
    body = (low + (body-low)*gain) * gain**(-.18)
    return body if body.ndim > 1 else body[:,None], .0015


def _voice(sound, pitch, frames, velocity, brightness, release):
    if isinstance(sound, Sample):
        body, attack = _sampled(sound,pitch,frames,brightness)
    elif sound in synth.SOUNDS:
        body, attack = synth.voice(sound,pitch,frames,velocity,brightness,release)
    elif sound in sampler.MODELS:
        body, attack = _recorded(sound,pitch,frames,velocity,brightness)
    else:
        raise ValueError("Unbekannter Instrumentenklang.")
    body *= velocity/96
    onset = min(frames,round(attack*RATE))
    body[:onset] *= (.5-.5*np.cos(np.linspace(0,np.pi,onset)))[:,None]
    tail = release or min(max(1,frames//2),round(.018*RATE))
    if sound in synth.DRUMS and sound not in synth.DAMPED:
        tail = min(frames,round(.004*RATE))  # it decays by itself
    decay = np.linspace(0,1,tail)
    body[-tail:] *= ((1-decay)**2 * np.exp(-2.2*decay))[:,None]
    result = body.astype(np.float32)
    result.flags.writeable = False
    return result


_short_tone = lru_cache(maxsize=64)(_voice)


def room_seconds(large):
    return 1.5 if large else .34


ROOM_DELAY = round(.014*RATE)


@lru_cache(maxsize=2)
def room_impulse(large):
    """Stereo reflections without dry signal or low end. Treble dies away first."""
    rng = np.random.default_rng(647)
    seconds, early = room_seconds(large), .55 if large else .8
    t = np.arange(round(seconds*RATE))/RATE
    ir = np.zeros((len(t),2),np.float32)
    for channel in range(2):
        tail = np.zeros(len(t))
        for low, high, speed in ((240,900,1.),(900,3200,1.25),(3200,8500,2.2)):
            band = signal.butter(2,(low,high),fs=RATE,btype="bandpass",output="sos")
            part = signal.sosfilt(band,rng.standard_normal(len(t)))
            tail += part/np.std(part) * np.exp(-6.9*speed*t/seconds)
        tail *= np.minimum(1,t/.02)*np.minimum(1,(seconds-t)/.05)
        tail /= np.linalg.norm(tail)
        taps = np.zeros(len(t))
        for ms in (5,11,17,26,37):
            taps[round((ms+rng.uniform(-2,2))*RATE/1000)] = rng.choice((-1,1))*.9**ms
        band = signal.butter(1,(300,6000),fs=RATE,btype="bandpass",output="sos")
        taps = signal.sosfilt(band,taps)
        mixed = tail+early*taps/np.linalg.norm(taps)
        ir[:,channel] = mixed/np.linalg.norm(mixed)
    return ir


def release_frames(sound, sustain):
    """How long a voice sounds after its note, for "Ausklang" from 0 to 100."""
    if sound in synth.DRUMS:
        return round(RATE*synth.DAMPED.get(sound,synth.DRUMS[sound])*2**((sustain-40)/40))
    scale = {"Bass":.25, "808":.85, "808 Slide":.6, "E-Bass":.32, "Pick-Bass":.30, "Pluck":.85,
             "Fläche":2.1, "Bläser":.55, "Riser":.3, "E-Gitarre":.8, "Zerrgitarre":.45}.get(sound,1)
    return round(RATE*scale*(.045+1.35*(sustain/100)**2))


def amplified(score, voices, frames, brightness):
    """All strings through one amplifier, with the volume curves and the touch behind it.

    The amplifier evens out what comes in. A curve in front of it would only change
    the sound, so the volume of the audible strings is taken out and put back afterwards.
    """
    hop = 256
    dry = np.zeros((frames,voices[0].shape[1]),np.float32)
    level = np.zeros(frames//hop+2)
    heard, total, touch = level.copy(), level.copy(), level.copy()
    parts = []
    for n, samples in zip(score,voices):
        first = n.start//hop
        lead = n.start-first*hop
        power = np.concatenate((np.zeros(lead),np.abs(samples).max(axis=1)))
        power = np.maximum.reduceat(power,np.arange(0,len(power),hop))+1e-9
        gains = kurve.envelope(n.curve,n.end-n.start,len(samples)) if n.curve else None
        curve = 1. if gains is None else np.interp(np.arange(len(power))*hop-lead,np.arange(len(samples)),gains)
        span = slice(first,first+len(power))
        total[span] += power
        heard[span] += power*curve
        level[span] += power*curve**2  # a silent string does not turn down the others
        touch[span] += power*(n.velocity/96)**.6
        parts.append((n.start,samples,gains))
    sounding = np.maximum(total,1e-12)
    at = np.arange(frames)/hop
    volume = np.interp(at,np.arange(len(level)),np.where(total>0,level/np.maximum(heard,1e-12),1))
    for start, samples, gains in parts:
        if gains is not None:
            samples = samples*(gains/np.maximum(volume[start:start+len(samples)],1e-4))[:,None]
        dry[start:start+len(samples)] += samples
    volume *= np.interp(at,np.arange(len(touch)),np.where(total>0,touch/sounding,1))
    return synth.amp(dry,brightness)*volume[:,None].astype(np.float32)


def shape(sound, score, timbre=DEFAULT_TIMBRE):
    """(frames, channels) of what synthesize() returns, known without rendering a tone.

    Raises for the notes that synthesize() cannot play.
    """
    _, sustain, room = timbre
    if max(n.end-n.start for n in score) > RATE*120:
        raise ValueError(TOO_LONG)
    frames = max(n.end for n in score)+release_frames(sound,sustain)
    if room:
        return frames+ROOM_DELAY+round(room_seconds(sound not in BASSES)*RATE)-1, 2
    if isinstance(sound,Sample):
        return frames, sound.samples.shape[1]
    return frames, 2 if sound in synth.STEREO+sampler.STEREO else 1


def synthesize(sound, score, timbre=DEFAULT_TIMBRE):
    brightness, sustain, room = timbre
    length = max(n.end for n in score)
    if length > RATE*60*30:
        raise ValueError("Bitte die zusammenhängende Notenfolge in kürzere Abschnitte teilen.")
    release = release_frames(sound,sustain)
    voices = [tone(sound,n.pitch,n.end-n.start+release,n.velocity,brightness,release) for n in score]
    if sound == "Zerrgitarre":
        dry = amplified(score,voices,length+release,brightness)
    else:
        voices = [v*kurve.envelope(n.curve,n.end-n.start,len(v))[:,None] if n.curve else v
                  for n,v in zip(score,voices)]
        dry = np.zeros((length+release,voices[0].shape[1]), np.float32)
        for n, samples in zip(score,voices):
            dry[n.start:n.end+release] += samples
    if not room:
        return dry
    impulse = room_impulse(sound not in BASSES)
    delay = ROOM_DELAY
    stereo = np.zeros((len(dry)+delay+len(impulse)-1,2),np.float32)
    stereo[:len(dry)] = dry
    mono = dry.mean(axis=1)
    for ch in range(2):
        stereo[delay:,ch] += signal.oaconvolve(mono,impulse[:,ch]) * (.55*room/100)
    return stereo
