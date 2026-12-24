"""Non-destructive vocal gain relative to the simultaneous backing."""
from functools import lru_cache

import numpy as np
from scipy import signal


RATE = 44100
BLOCK = RATE // 20


@lru_cache(maxsize=128)
def _lowpass(rate):
    return signal.firwin(20*rate+1, 1/rate, window=("kaiser",5.0)).astype(np.float32)


def resample(audio, up, down):
    """Like scipy's resample_poly for float32, but its filter is only designed once.

    A note track asks for the same few ratios again and again.
    """
    if up == down:
        return audio
    return signal.resample_poly(audio, up, down, axis=0, window=_lowpass(max(up,down)))


def levels(audio, block=BLOCK):
    """Stereo-safe RMS at 50 ms intervals. Never sum opposite-phase channels."""
    starts = np.arange(0, len(audio), block)
    power = np.einsum("ij,ij->i", audio, audio) / audio.shape[1]
    return np.sqrt(np.add.reduceat(power, starts) / np.minimum(block, len(audio)-starts))


def backing(tracks, mix):
    """Sum the backing in an empty scratch buffer before adding vocals or guides."""
    instruments = [t for t in tracks if t.role in ("Beat", "Keyboard") and not t.mute and t.clips]
    solo = any(t.solo for t in instruments)
    for t in instruments:
        if solo and not t.solo:
            continue
        gain = 10 ** (t.gain/20)
        for clip in t.takes():
            end = min(clip.end,len(mix))
            if end <= clip.offset:
                continue
            audio = t.shaped(clip.asset.samples[clip.start:clip.start+end-clip.offset], clip.offset)
            mix[clip.offset:end] += audio if gain == 1 else audio * gain
    return levels(mix) if instruments else np.empty(0)


def match(voice, music, offset):
    """One gain per take. Preserve dynamics and apply the user's fader separately."""
    start = (offset + BLOCK//2) // BLOCK
    beat = music[start:start+len(voice)]
    if not len(beat):
        return 1.
    voice = voice[:len(beat)]
    # Ignore pauses, room noise and isolated peaks when finding typical levels.
    active = (voice > max(.0005, np.percentile(voice, 95)*.12))
    active &= beat > max(.0003, np.percentile(beat, 95)*.06)
    if not active.any():
        return 1.
    # Use the stronger syllables so quiet breaths do not set the gain.
    ratio = .9 * np.median(beat[active]) / np.percentile(voice[active], 75)
    return float(np.clip(ratio, 1/16, 16))


class RecordingLevel:
    """Measure only newly captured blocks outside the device callback."""
    def __init__(self):
        self.seen = 0
        self.tail = None
        self.measured = []

    def update(self, transport, music):
        end = len(transport.blocks)
        if end <= self.seen or not len(music):
            return None
        rate = transport.rate
        blocks = transport.blocks[self.seen:end]
        if self.tail is not None:
            blocks.insert(0, self.tail)
        samples = np.concatenate(blocks)
        if not self.seen:
            if len(samples) <= transport.trim_latency:
                return None
            samples = samples[transport.trim_latency:]
        self.seen = end
        block = round(rate / 20)
        count = len(samples) // block
        self.tail = samples[count*block:].copy()
        if count == 0:
            return None
        self.measured.extend(levels(samples[:count*block], block))
        return match(np.asarray(self.measured), music, transport.record_start)
