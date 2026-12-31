"""Audio, nichtdestruktive Spuren und selbstenthaltende Songstudio-Projekte."""
from dataclasses import dataclass, field, fields, replace
from functools import cached_property, lru_cache
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import struct
import tempfile
from threading import Lock
import time
from weakref import WeakValueDictionary
from zipfile import ZipFile

import numpy as np
from scipy import signal
from scipy.ndimage import gaussian_filter1d
import soundfile as sf

from stimmen import correct
import melodie
import effekte
import pegel
import instrumente
import klangspeicher
import kurve
from vorhoeren import normalize

RATE = pegel.RATE
BLEND = round(.005*RATE)  # between the volumes of two joined clips
ROLES = ("Beat", "Gesang", "Keyboard", "Melodievorlage")
NOTES = ("C", "Des", "D", "Es", "E", "F", "Fis", "G", "As", "A", "B", "H")
KEYS = ("Alle Halbtöne",) + tuple(n + "-Dur" for n in NOTES) + tuple(n + "-Moll" for n in NOTES)
MAJOR = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
MINOR = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)


def resample(audio, source_rate, target_rate):
    if source_rate == target_rate:
        return np.ascontiguousarray(audio, dtype=np.float32)
    gcd = math.gcd(int(source_rate), int(target_rate))
    return np.ascontiguousarray(signal.resample_poly(audio, target_rate // gcd, source_rate // gcd, axis=0), dtype=np.float32)


@dataclass(eq=False)
class Asset:
    samples: np.ndarray
    score: tuple = ()
    peaks: np.ndarray = field(init=False)

    def __post_init__(self):
        if self.samples.ndim != 2 or self.samples.shape[1] not in (1, 2) or not len(self.samples):
            raise ValueError("Eine nichtleere Mono- oder Stereospur wird benötigt.")
        self.samples = np.ascontiguousarray(self.samples, dtype=np.float32)
        if not np.isfinite(self.samples).all():
            raise ValueError("Die Aufnahme enthält ungültige Samples.")
        self.samples.flags.writeable = False
        self.peaks = np.maximum.reduceat(np.abs(self.samples), np.arange(0,len(self.samples),512), axis=0)

    @property
    def frames(self):
        return len(self.samples)

    @property
    def channels(self):
        return self.samples.shape[1]


class NoteAsset:
    """The sound of a note clip. It is rendered when somebody first listens to it.

    Length and channels are known right away, so a project opens and an edit shows
    before any tone is calculated.
    """
    def __init__(self, sound, score, timbre):
        self.sound, self.score, self.timbre = sound, score, timbre
        self.chords = list(instrumente.chords(score))
        shapes = [(at, *instrumente.shape(sound, chord, timbre)) for at, chord in self.chords]
        self.frames = max(at+frames for at, frames, _ in shapes)
        self.channels = max(channels for *_, channels in shapes)
        self.rendered = None
        self.lock = Lock()

    def parts(self):
        return [(self.sound, chord, self.timbre) for _, chord in self.chords]

    def join(self, sounds):
        """Sum the finished chords with their release tails."""
        if len(self.chords) == 1 and not self.chords[0][0]:
            out = sounds[0]
        else:
            out = np.zeros((self.frames, self.channels), dtype=np.float32)
            for (at, _), samples in zip(self.chords, sounds):
                out[at:at+len(samples)] += samples
        self.finish(out)

    def finish(self, samples):
        out = Asset(samples, self.score)
        with self.lock:
            # Two threads may have rendered the same clip. All listeners get the first one.
            if self.rendered is None:
                self.rendered = out

    @property
    def samples(self):
        if self.rendered is None:
            render_notes([self])
        return self.rendered.samples

    @property
    def peaks(self):
        self.samples
        return self.rendered.peaks


@lru_cache(maxsize=72)
def short_chord(sound, score, timbre):
    return instrumente.synthesize(sound, score, timbre)


@lru_cache(maxsize=32)
def long_chord(sound, score, timbre):
    return instrumente.synthesize(sound, score, timbre)


def render_chord(part):
    return (short_chord if max(n.end for n in part[1]) <= 2*RATE else long_chord)(*part)


# More threads would only wait for each other and slow the window down.
RENDERERS = max(1, min(4, (os.cpu_count() or 2)-1))


def silent(fraction):
    """For callers that show no progress."""


def render_notes(assets, stale=lambda: False, progress=silent):
    """Render the note clips that nobody has heard yet, several chords at a time.

    Stops when stale() says so. The clips finished until then stay finished.
    progress gets the finished share from 0 to 1.
    """
    waiting = [a for a in dict.fromkeys(assets) if isinstance(a, NoteAsset) and a.rendered is None]
    if not waiting:
        return
    pool = ThreadPoolExecutor(max_workers=RENDERERS)
    try:
        if klangspeicher.folder:
            stored = [pool.submit(klangspeicher.load, a.sound, a.score, a.timbre, (a.frames, a.channels))
                      for a in waiting]
            for a, job in zip(waiting, stored):
                samples = job.result()
                if samples is not None:
                    a.finish(samples)
            waiting = [a for a in waiting if a.rendered is None]
        # A repeated chord sounds the same in every clip.
        sounds = {part: pool.submit(render_chord, part)
                  for part in dict.fromkeys(p for a in waiting for p in a.parts())}
        finished = set()
        for a in waiting:
            ready = []
            for part in a.parts():
                if stale():
                    return
                ready.append(sounds[part].result())
                finished.add(part)
                progress(len(finished)/len(sounds))
            a.join(ready)
    finally:
        pool.shutdown(cancel_futures=True)


def render_tracks(tracks, stale=lambda: False, progress=silent):
    """Everything the mix of these tracks needs."""
    render_notes((c.asset for t in tracks if t.instrument and not t.mute for c in t.clips), stale, progress)


def unheard(tracks):
    """Seconds of note clips that render_tracks() still has to render or load."""
    assets = {c.asset for t in tracks if t.instrument and not t.mute for c in t.clips}
    return sum(a.frames for a in assets if isinstance(a, NoteAsset) and a.rendered is None)/RATE


def store_tracks(tracks, stale=lambda: False):
    """Keep the finished note clips of a project for the next time it is opened."""
    for asset in dict.fromkeys(c.asset for t in tracks if t.instrument for c in t.clips):
        if stale():
            return
        if asset.rendered is not None:
            klangspeicher.store(asset.sound, asset.score, asset.timbre, asset.samples)
    klangspeicher.tidy()


living_clips = WeakValueDictionary()


@lru_cache(maxsize=48)
def note_clip_asset(sound, score, timbre):
    """One clip of a note track. The same notes share one sound as long as it is in use."""
    key = sound, score, timbre
    asset = living_clips.get(key)
    if asset is None:
        asset = living_clips[key] = NoteAsset(sound, score, timbre)
    return asset


@dataclass(frozen=True)
class Clip:
    asset: Asset
    start: int
    stop: int
    offset: int
    name: str = ""
    curve: tuple = ()

    @property
    def end(self):
        return self.offset + self.stop - self.start


@dataclass(frozen=True, eq=False)
class Track:
    asset: Asset
    name: str
    role: str
    stop: int
    start: int = 0
    offset: int = 0
    gain: float = 0.0
    mute: bool = False
    solo: bool = False
    tune: bool = True
    strength: int = 65
    key: int = -1
    clarity: bool = True
    balance: bool = True
    room: bool = False
    dry: bool = False
    tuning_mode: str = "music"
    extra_clips: tuple = ()
    clip_name: str = ""
    clip_curve: tuple = ()
    channels: int = 0
    auto_mix: bool = False
    import_gain: float = 0.0
    hall: int = 0
    choir: int = 0
    monitor_guide: bool = False
    instrument: str = ""
    bpm: int = 120
    timbre: tuple = instrumente.DEFAULT_TIMBRE
    sample: instrumente.Sample | None = None

    def preview(self):
        if self.role == "Gesang" and self.auto_mix and not self.dry:
            return replace(self, tune=True, clarity=True, balance=True, gain=self.gain-self.import_gain,
                           tuning_mode="music", key=-1)
        return self

    def __post_init__(self):
        if (not isinstance(self.timbre, (tuple,list)) or len(self.timbre)!=3
                or any(type(v) is not int or not 0 <= v <= 100 for v in self.timbre)):
            raise ValueError("Ungültige Klangeinstellungen für die Notenspur.")
        object.__setattr__(self,"timbre",tuple(self.timbre))
        if self.instrument and (self.instrument not in instrumente.INSTRUMENTS or self.role != "Keyboard"
                                or type(self.bpm) is not int or not 30 <= self.bpm <= 300):
            raise ValueError("Ungültige Instrumentenspur oder ungültiges Tempo.")
        if self.sample is not None and not isinstance(self.sample, instrumente.Sample):
            raise ValueError("Ungültiger eigener Klang.")
        if self.instrument == instrumente.CUSTOM and self.sample is None:
            raise ValueError("Für einen eigenen Klang bitte zuerst eine Audiodatei laden.")
        if self.channels not in (0,1,2):
            raise ValueError("Eine Audiospur benötigt einen oder zwei Kanäle.")
        channels = max(self.channels,self.asset.channels)
        for clip in self.extra_clips:
            channels = max(channels,clip.asset.channels)
        object.__setattr__(self,"channels",channels)

    @classmethod
    def empty(cls, name, channels):
        return cls(Asset(np.zeros((1,channels),dtype="float32")),name,"Gesang",0,
                   tune=False,clarity=False,balance=True)

    @classmethod
    def instrument_track(cls, name, sound, bpm=120, sample=None):
        return replace(cls.empty(name,1), role="Keyboard", instrument=sound, bpm=bpm, balance=False, sample=sample)

    @property
    def voice(self):
        """What renders the notes: a sound name or the imported Sample."""
        return self.sample if self.instrument == instrumente.CUSTOM else self.instrument

    @property
    def exact(self):
        """Whether the notes of this track are the tones one hears. An own sound can be anything."""
        return bool(self.instrument) and self.instrument not in instrumente.UNPITCHED + (instrumente.CUSTOM,)

    @cached_property
    def notes(self):
        # A track never changes, so its notes are worked out once.
        return tuple(instrumente.clip_notes(self.clips)) if self.instrument else ()

    @property
    def bar(self):
        return round(RATE*240/self.bpm)

    def with_notes(self, notes, sound=None, timbre=None, blocks=None, sample=None):
        """Edited notes stay in their clips. Notes outside every clip get new ones.

        blocks are the clip edges and, if they have one, the volume curve: (start, end, curve).
        """
        lane = replace(self, instrument=sound or self.instrument,
                       timbre=self.timbre if timbre is None else timbre,
                       sample=self.sample if sample is None else sample)
        if blocks is None:
            blocks = [(c.offset, c.end, c.curve) for c in self.clips]
        # A clip never changes its start here, so its volume curve finds it again.
        curves = {b[0]: b[2] for b in blocks if len(b) > 2}
        return lane._note_clips((lo, hi, group, curves.get(lo, ()))
                                for lo, hi, group in instrumente.note_blocks(notes, [b[:2] for b in blocks], lane.bar))

    def retimed(self, bpm):
        """Change the tempo of a note track. Notes and clip edges keep their beat."""
        ratio = self.bpm/bpm
        blocks = [(round(c.offset*ratio), round(c.end*ratio), c.curve) for c in self.clips]
        notes = instrumente.retime(self.notes, self.bpm, bpm)
        return replace(self, bpm=bpm).with_notes(notes, blocks=blocks)

    def _note_clips(self, blocks):
        return self._replace_clips(tuple(
            Clip(note_clip_asset(self.voice, tuple(n.shift(-lo) for n in notes), self.timbre), 0, hi-lo, lo, curve=curve)
            for lo, hi, notes, curve in blocks))

    @property
    def clips(self):
        if self.stop == self.start:
            return ()
        return (Clip(self.asset, self.start, self.stop, self.offset, self.clip_name, self.clip_curve),) + self.extra_clips

    @property
    def sound_end(self):
        if not self.clips:
            return 0
        if self.instrument:
            return max(c.offset+c.asset.frames for c in self.clips)
        return self.clips[-1].end

    def takes(self):
        # A key release may overlap the following note without changing edit points.
        if self.instrument:
            return [replace(c,stop=c.asset.frames) for c in self.clips]
        # A split without a gap must not change gain or restart the effects.
        # The volume curves of the clips are applied afterwards, see shaped().
        runs = []
        for clip in self.clips:
            if (runs and runs[-1].asset is clip.asset and runs[-1].end == clip.offset
                    and runs[-1].stop == clip.start):
                runs[-1] = replace(runs[-1], stop=clip.stop)
            else:
                runs.append(clip)
        return runs

    def curves(self, start, stop):
        """The volume curves within a take, relative to its start."""
        if not any(c.curve for c in self.clips):
            return ()
        return tuple((c.curve, c.offset-start, c.end-start) for c in self.clips if c.offset < stop and c.end > start)

    def volume(self, start, stop):
        """Gain of the volume curves for each sample of the timeline, or None for full volume.

        Only for audio. Note clips ring on over the next one, so each has its own, see shaped().
        """
        if self.instrument or not any(c.curve for c in self.clips):
            return None
        out = np.ones(stop-start, np.float32)
        end = last = None
        for c in self.clips:
            frames = c.end-c.offset
            if c.offset < stop and c.end > start and (c.curve or c.offset == end):
                gains = kurve.envelope(c.curve, frames, frames) if c.curve else np.ones(frames, np.float32)
                if c.offset == end:
                    # A sudden step between two joined clips would click.
                    n = min(BLEND, frames)
                    gains[:n] = np.linspace(last, gains[n-1], n)
                lo, hi = max(start, c.offset), min(stop, c.end)
                out[lo-start:hi-start] = gains[lo-c.offset:hi-c.offset]
            end, last = c.end, float(kurve.gains(c.curve)[-1])
        return out

    def shaped(self, audio, offset):
        """Audio of this track from a timeline position on, with the volume curves of its clips.

        On a note track the audio is that of the clip which starts there. Its curve runs once
        over the clip, and what still rings afterwards keeps the last volume.
        """
        if self.instrument:
            clip = next((c for c in self.clips if c.offset == offset), None)
            if clip is None or not clip.curve:
                return audio
            return np.multiply(audio, kurve.envelope(clip.curve, clip.end-offset, len(audio))[:,None], dtype=np.float32)
        volume = self.volume(offset, offset+len(audio))
        return audio if volume is None else np.multiply(audio, volume[:,None], dtype=np.float32)

    def with_clips(self, clips):
        clips = tuple(sorted(clips, key=lambda clip: clip.offset))
        if clips == self.clips:
            return self
        if self.instrument:
            if any(not c.asset.score for c in clips):
                raise ValueError("Für Aufnahmen und Audiodateien bitte eine Audiospur wählen.")
            # Each clip keeps its own edges, like a cut or moved audio clip.
            blocks = ((c.offset, c.end, tuple(sorted(instrumente.clip_notes((c,)))), c.curve) for c in clips)
            return self._note_clips([b for b in blocks if b[2]])
        return self._replace_clips(clips)

    def _replace_clips(self, clips):
        if not clips:
            return replace(self, start=0, stop=0, offset=0, extra_clips=(), clip_name="", clip_curve=())
        first = clips[0]
        return replace(self, asset=first.asset, start=first.start, stop=first.stop,
                       offset=first.offset, extra_clips=clips[1:], clip_name=first.name,
                       clip_curve=first.curve)

    @property
    def length(self):
        return self.stop - self.start

    @property
    def clip(self):
        return self.asset.samples[self.start:self.stop]


def read_audio(file):
    samples, sr = sf.read(file, always_2d=True, dtype="float32")
    if samples.shape[1] > 2:
        raise ValueError("Bitte eine Mono- oder Stereodatei wählen.")
    return Asset(resample(samples, sr, RATE))


def read_sample(path):
    """A short sound for a note track, trimmed and with its root note found."""
    try:
        seconds = sf.info(path).duration
    except (RuntimeError, sf.LibsndfileError):
        seconds = 0
    if seconds > 3*instrumente.SAMPLE_SECONDS:
        raise ValueError(f"Bitte einen kurzen Klang bis {instrumente.SAMPLE_SECONDS} Sekunden wählen.")
    return instrumente.Sample.imported(read_audio(path).samples, Path(path).stem)


def from_file(path, role):
    asset = read_audio(path)
    return Track(asset, Path(path).stem, role, len(asset.samples))


@lru_cache(maxsize=24)
def chroma(asset, start, stop):
    """Sample spectral peaks across the arrangement; weight sustained tonal material."""
    x = asset.samples[start:stop]
    window_size = 8192
    hist = np.zeros(12)
    if len(x) < window_size:
        return hist
    window = np.hanning(window_size)
    for i in np.linspace(0, len(x) - window_size, min(160, 1 + len(x) // 4096), dtype=int):
        frame = x[i:i + window_size]
        # Use magnitudes from both channels to avoid stereo phase cancellation.
        mag = np.abs(np.fft.rfft(frame * window[:, None], axis=0)).mean(axis=1)
        band = mag[12:365]
        if band.max() < .05 or band.max() < 5 * max(band.mean(), 1e-8):
            continue
        peaks, _ = signal.find_peaks(band, height=band.max() * .10, prominence=band.max() * .045)
        if not len(peaks):
            continue
        peaks = peaks[np.argsort(band[peaks])[-10:]] + 12
        a, b, c = np.log(np.maximum(1e-9, mag[np.stack((peaks-1, peaks, peaks+1))]))
        shift = np.clip(.5 * (a-c) / np.minimum(a-2*b+c, -1e-9), -.5, .5)
        notes = np.rint(69 + 12 * np.log2((peaks + shift) * RATE / (window_size * 440))).astype(int)
        weights = mag[peaks] ** 0.8
        np.add.at(hist, notes % 12, weights / weights.sum())
    return hist


def music_key(backing):
    """Key of the accompaniment: from the written notes of note tracks, else from the sound."""
    written = np.zeros(12)
    heard = np.zeros(12)
    for t in backing:
        if t.exact:
            for n in t.asset.score:
                # One second of a note weighs as much as one second of analysed sound.
                written[n.pitch % 12] += max(0, min(n.end, t.stop)-max(n.start, t.start)) / 4096
        elif t.instrument not in instrumente.UNPITCHED:
            heard += chroma(t.asset, t.start, t.stop)
    hist = written + heard
    if hist.sum() < 2 or (hist > hist.max() * .10).sum() < 3:
        return 0
    scores = np.array([np.corrcoef(hist, np.roll(profile, root))[0, 1]
                       for profile in (MAJOR, MINOR) for root in range(12)])
    fits = scores.copy()
    if written.any():
        # Written notes are certain, so a key that contains them comes first.
        fits += [written[melodie.scale_notes(key)].sum() / written.sum() for key in range(1, 25)]
    best = int(np.argmax(fits))
    return best + 1 if scores[best] >= .53 else 0


def polish(audio):
    # Bound temporary filter and interpolation buffers on long vocal recordings.
    if len(audio) > RATE*20:
        result = np.empty_like(audio)
        block = RATE*15
        margin = 32*256
        for start in range(0,len(audio),block):
            end = min(start+block,len(audio))
            lo = max(0,start-margin)
            result[start:end] = polish(audio[lo:end+margin])[start-lo:end-lo]
        return result
    # Low-cut, gentle compression with a smoothed gain envelope, then presence.
    filtered = signal.sosfilt(signal.butter(2, 75, "highpass", fs=RATE, output="sos"), audio, axis=0).astype("float32")
    hop = 256
    frames = np.arange(0, len(filtered), hop)
    power = np.mean(filtered * filtered, axis=1)
    rms = np.sqrt(np.add.reduceat(power, frames) / np.minimum(hop, len(power)-frames))
    gain_db = -0.55 * np.maximum(20*np.log10(np.maximum(rms, 1e-7)) + 18, 0)
    envelope = np.interp(np.arange(len(audio)), frames, gaussian_filter1d(gain_db, 2.5))
    presence = signal.sosfilt(signal.butter(2, [2000, 5800], "bandpass", fs=RATE, output="sos"), filtered, axis=0)
    # Reduce harsh sibilants only when the high band dominates a voiced phrase.
    hiss = signal.sosfilt(signal.butter(2, 5500, "highpass", fs=RATE, output="sos"), filtered, axis=0)
    bright = np.sqrt(np.add.reduceat(np.mean(hiss*hiss,axis=1),frames) / np.minimum(hop,len(hiss)-frames))
    ratio = bright/np.maximum(.002,rms)
    tame = gaussian_filter1d(np.clip((ratio-.45)*.7,0,.33),1.2)
    reduction = np.interp(np.arange(len(audio)),frames,tame)[:,None]
    clear = filtered + .18*presence - reduction*hiss
    return (clear * (10 ** ((envelope + 1.5) / 20))[:, None]).astype("float32")


class Mixer:
    def __init__(self):
        self.cache = {}
        self.analysis = {}
        self.previous = {}

    @staticmethod
    def song_key(parts):
        """Key of the accompaniment, for single takes of the tracks."""
        backing = [t for t in parts if t.role not in ("Gesang", "Melodievorlage") and not t.mute]
        # A recorded keyboard only sets the key when there is no beat.
        beat = [t for t in backing if t.role == "Beat" or t.exact]
        return backing, music_key(beat if any(t.role == "Beat" for t in beat) else backing)

    def instrumental(self, tracks):
        """The key of a song without vocals. Its mix is the one of vorhoeren.prepare()."""
        self.cache, self.previous, self.analysis = {}, {}, {}
        return self.song_key([lane._replace_clips((clip,)).preview() for lane in tracks for clip in lane.takes()])[1]

    def render(self, tracks, stale=lambda: False, music=None, progress=silent):
        render_tracks(tracks, stale)
        if stale():
            return None
        owners = {}
        parts = []
        for lane in tracks:
            for clip in lane.takes():
                part = lane._replace_clips((clip,)).preview()
                parts.append(part)
                owners[part] = lane
        tracks = tuple(parts)
        musical = [t for t in tracks if t.role != "Melodievorlage"]
        solo = any(t.solo for t in musical)
        audible = [t for t in musical if not t.mute and (not solo or t.solo)]
        length = max((t.offset + t.length for t in musical), default=0)
        for t in audible:
            if t.role == "Gesang" and not t.dry:
                length = max(length, t.offset+t.length+effekte.tail(t.hall,t.choir))
        mix = np.zeros((length, 2), dtype="float32")
        backing, key = self.song_key(musical)
        # Keep the musical reference when a vocal is soloed for comparison.
        if music is None and any(t.role == "Gesang" and t.balance and not t.dry for t in audible):
            music = pegel.backing(backing, mix)
            mix.fill(0)
        used = {}
        analysis = {}
        total = max(1, sum(t.length for t in audible if t.role == "Gesang"))
        heard = 0
        for t in audible:
            if stale():
                return None
            progress(heard/total)
            heard += t.length if t.role == "Gesang" else 0
            audio = t.clip
            gain = 10 ** (t.gain/20)
            if t.role == "Gesang" and not t.dry:
                selected_key = key if t.key == -1 else t.key
                sources = melodie.context(tracks,t,t.tuning_mode) if t.tune and t.strength else ()
                signature = (t.asset, t.start, t.stop, selected_key, t.strength if t.tune else 0,
                             t.clarity, t.room, t.tuning_mode, sources, t.offset if sources else 0, t.key >= 0)
                entry = used.get(signature) or self.cache.get(signature) or self.previous.get(signature)
                if entry is None:
                    counts = (0,0,0)
                    if t.tune and t.strength:
                        if t.tuning_mode == "music" or t.strength < 100:
                            hz, voiced, ratios, counts = melodie.correction_plan(t,selected_key,sources)
                            audio = melodie.apply_contour(audio,hz,voiced,ratios)
                        else:
                            audio = correct(audio, RATE, selected_key, t.strength)
                    if t.clarity:
                        audio = polish(audio)
                    if t.room:
                        audio = effekte.space(audio)
                    entry = audio, pegel.levels(audio), counts
                used[signature] = entry
                audio, level, counts = entry
                owner = owners[t]
                analysis[owner] = tuple(a+b for a,b in zip(analysis.get(owner, (0,0,0)), counts))
                if t.balance:
                    gain *= pegel.match(level, music, t.offset)
                # After the effects and their levels, or they would even the curve out again.
                # Before the hall, which fades with the voice.
                audio = owner.shaped(audio, t.offset)
                if t.hall or t.choir:
                    wet_key = (signature, t.hall, t.choir, owner.curves(t.offset, t.offset+t.length))
                    wet = self.cache.get(wet_key)
                    if wet is None:
                        wet = self.previous.get(wet_key)
                    if wet is None:
                        wet = effekte.send(audio, t.hall, t.choir)
                    used[wet_key] = wet
                    mix[t.offset:t.offset+len(wet)] += wet * gain
            else:
                audio = owners[t].shaped(audio, t.offset)
            mix[t.offset:t.offset+t.length] += audio if gain == 1 else audio * gain
        # Retain the previous wet take for a quick A/B comparison, only while bypassed.
        dry_assets = {t.asset for t in audible if t.role=="Gesang" and t.dry}
        self.previous = {k:v for k,v in {**self.previous, **self.cache}.items()
                         if (k[0][0] if isinstance(k[0], tuple) else k[0]) in dry_assets}
        self.cache = used
        self.analysis = analysis
        return normalize(mix), key


def retry_file(operation):
    # Explorer, sync clients and virus scanners can briefly hold a new file.
    for delay in (.04, .08, .16, .32, .64, 1., 1., None):
        try:
            return operation()
        except OSError as exc:
            if delay is None or not (isinstance(exc, PermissionError) or getattr(exc, "winerror", 0) in (32, 33)):
                raise
            time.sleep(delay)


def atomic_file(path, write):
    path = Path(path)
    # Keep incomplete media out of the directory watched by music players.
    # A private directory on the same volume also allows an atomic rename.
    folder = Path(tempfile.mkdtemp(prefix=".songstudio-", dir=path.parent))
    temp = folder / ("ausgabe" + path.suffix)
    try:
        write(str(temp))
        try:
            retry_file(lambda: os.replace(temp, path))
        except OSError as exc:
            if isinstance(exc, PermissionError) or getattr(exc, "winerror", 0) in (32, 33):
                raise PermissionError(f"„{path.name}“ konnte nicht gespeichert werden. "
                                      "Schließe die Datei in anderen Programmen oder wähle einen anderen Namen.") from exc
            raise
    finally:
        # Cleanup must never mask an encoder error or invalidate a completed export.
        try:
            retry_file(lambda: temp.unlink(missing_ok=True))
            retry_file(folder.rmdir)
        except OSError:
            pass


def write_wav(dest, samples):
    """32-bit float WAV straight from memory, without a second copy on the disk."""
    channels, size = samples.shape[1], samples.nbytes
    if size > 2**32-100:
        raise ValueError("Eine Aufnahme ist zu lang für eine WAV-Datei.")
    dest.write(b"RIFF" + struct.pack("<I", 50+size) + b"WAVE"
               + b"fmt " + struct.pack("<IHHIIHHH", 18, 3, channels, RATE, RATE*channels*4, channels*4, 32, 0)
               + b"fact" + struct.pack("<II", 4, len(samples)) + b"data" + struct.pack("<I", size))
    data = memoryview(np.ascontiguousarray(samples, dtype="<f4")).cast("B")
    for start in range(0, size, 2**22):
        dest.write(data[start:start+2**22])


def save_project(path, tracks, progress=silent):
    def write(temp):
        with ZipFile(temp, "w", allowZip64=True) as archive:
            entries = []
            assets = {}
            sounds = {}
            for t in tracks:
                # Only real fields: cached values such as notes stay out of the file.
                entry = {f.name: getattr(t, f.name) for f in fields(t)
                         if f.name not in ("asset", "start", "stop", "offset", "extra_clips","clip_name","clip_curve","sample")}
                entry["clips"] = []
                if t.instrument:
                    notes = t.notes
                    entry["notes"] = [[n.start,n.end,n.pitch,n.velocity]+([n.curve] if n.curve else []) for n in notes]
                    # Moved or split note clips need 0.5.5 or newer. Untouched ones stay readable for 0.5.0.
                    blocks = [[c.offset,c.end]+([c.curve] if c.curve else []) for c in t.clips]
                    if blocks != [[lo,hi] for lo,hi,_ in instrumente.note_blocks(notes,(),t.bar)]:
                        entry["blocks"] = blocks
                    if t.instrument == instrumente.CUSTOM:
                        # Imported sounds need 0.6.0 or newer.
                        member = sounds.setdefault(t.sample, f"klaenge/{len(sounds)}.wav")
                        entry["sample"] = dict(file=member, root=t.sample.root, cents=t.sample.cents,
                                               name=t.sample.name)
                    entries.append(entry)
                    continue
                entry.pop("instrument")
                entry.pop("bpm")
                entry.pop("timbre")
                for clip in t.clips:
                    member = assets.setdefault(clip.asset, f"spuren/{len(assets)}.wav")
                    part = dict(file=member, start=clip.start, stop=clip.stop, offset=clip.offset, name=clip.name)
                    if clip.curve:
                        part["curve"] = clip.curve
                    entry["clips"].append(part)
                entries.append(entry)
            stored = [(a.samples, m) for a, m in assets.items()] + [(s.samples, m) for s, m in sounds.items()]
            total, written = max(1, sum(s.nbytes for s, _ in stored)), 0
            for samples, member in stored:
                with archive.open(member, "w", force_zip64=True) as dest:
                    write_wav(dest, samples)
                written += samples.nbytes
                progress(written/total)
            # The horns, drums and slides are unknown to 0.6.1 and older.
            new = any(t.instrument in instrumente.NEW_SOUNDS for t in tracks)
            # Volume curves are unknown to 0.7.0 and older.
            curves = any(part.curve for t in tracks for part in (*t.notes, *t.clips))
            # The electric guitars are unknown to 0.8.2 and older.
            electric = any(t.instrument in instrumente.ELECTRIC for t in tracks)
            # The piano is unknown to 0.8.5 and older.
            piano = any(t.instrument in instrumente.PIANO for t in tracks)
            # Volume curves over whole note clips are unknown to 0.8.11 and older.
            shaded = any(c.curve for t in tracks if t.instrument for c in t.clips)
            version = (14 if shaded else 13 if piano else 12 if electric else 11 if curves else 10 if new else 9 if sounds else 8 if any("blocks" in e for e in entries)
                       else 7 if any(t.instrument for t in tracks) else 5)
            archive.writestr("projekt.json", json.dumps({"version": version, "tracks": entries}, ensure_ascii=False))
    atomic_file(path, write)


def load_project(path, progress=silent):
    tracks = []
    with ZipFile(path) as archive:
        total, done = max(1, sum(i.file_size for i in archive.infolist())), 0
        def audio(name):
            nonlocal done
            with archive.open(name) as member:
                asset = read_audio(member)
            done += archive.getinfo(name).file_size
            progress(done/total)
            return asset
        manifest = json.loads(archive.read("projekt.json"))
        if manifest.get("version") not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14):
            raise ValueError("Diese Projektversion wird nicht unterstützt.")
        assets = {}
        empty = Asset(np.zeros((1,1), dtype="float32"))
        for entry in manifest["tracks"]:
            data = dict(entry)
            if manifest["version"] == 1:
                data.setdefault("tuning_mode", "scale")
            if manifest["version"] >= 3:
                parts = data.pop("clips")
            else:
                parts = [dict(file=data.pop("file"), start=data.pop("start",0),
                              stop=data.pop("stop"), offset=data.pop("offset",0))]
            if data.get("mute") and data.get("solo") and data.get("role") != "Melodievorlage":
                data["mute"] = False  # up to 0.8.4 both buttons could be on
            score = data.pop("notes", None)
            blocks = data.pop("blocks", None)
            sound = data.pop("sample", None)
            if sound is not None:
                if (not isinstance(sound, dict) or not isinstance(sound.get("file"), str)
                        or type(sound.get("root")) is not int or type(sound.get("cents", 0)) is not int):
                    raise ValueError("Ungültiger eigener Klang im Projekt.")
                if sound["file"] not in assets:
                    assets[sound["file"]] = audio(sound["file"])
                data["sample"] = instrumente.Sample(assets[sound["file"]].samples, sound["root"],
                                                    sound.get("cents", 0), str(sound.get("name", "")))
            clips = []
            for part in parts:
                name = part["file"]
                if name not in assets:
                    assets[name] = audio(name)
                clip = Clip(assets[name], part["start"], part["stop"], part["offset"], str(part.get("name","")),
                            kurve.checked(part.get("curve", [])))
                if (not all(type(v) is int for v in (clip.start, clip.stop, clip.offset))
                        or not 0 <= clip.start < clip.stop <= clip.asset.frames
                        or clip.offset < (clips[-1].end if clips else 0)):
                    raise ValueError("Ungültige Clipposition im Projekt.")
                clips.append(clip)
            track = Track(asset=empty, stop=0, **data)
            if track.instrument:
                if clips or not isinstance(score,list) or any(not isinstance(n,list) or len(n) not in (4,5) for n in score):
                    raise ValueError("Ungültige Noten im Projekt.")
                if blocks is not None and (not isinstance(blocks,list) or any(
                        not isinstance(b,list) or len(b) not in (2,3) or not all(type(v) is int for v in b[:2])
                        or not 0 <= b[0] < b[1] for b in blocks)):
                    raise ValueError("Ungültige Notenclips im Projekt.")
                track = track.with_notes((instrumente.Note(*n) for n in score),
                                         blocks=None if blocks is None else [(b[0],b[1],kurve.checked(b[2]) if len(b)>2 else ()) for b in blocks])
            else:
                track = track.with_clips(clips)
            if (track.role not in ROLES or track.tuning_mode not in ("scale", "music")
                    or not 0 <= track.offset or not -1 <= track.key < len(KEYS)
                    or not all(type(v) is int and 0 <= v <= 100 for v in (track.hall, track.choir))
                    or not 0 <= track.strength <= 100 or not -60 <= track.gain <= 24):
                raise ValueError("Ungültige Spurdaten im Projekt.")
            tracks.append(track)
    return tracks


def export(path, mix):
    if not len(mix):
        raise ValueError("Das Projekt enthält noch keine Audiospur.")
    def write(temp):
        if Path(path).suffix.lower() == ".mp3":
            sf.write(temp, mix, RATE, format="MP3")
        else:
            sf.write(temp, mix, RATE, format="WAV", subtype="PCM_24")
    atomic_file(path, write)

