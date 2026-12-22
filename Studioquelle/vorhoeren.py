"""Schnelle Wiedergabe vor der Tonhöhenanalyse. Keine dieser Summen geht in den Export."""
import numpy as np
import effekte
import pegel


def normalize(mix):
    if mix.size:
        peak = max(float(mix.max()), -float(mix.min()))
        if peak > .98:
            mix *= .98 / peak
    return mix


def add_track(mix, track, music=None):
    for clip in track.takes():
        gain = 10 ** (track.gain/20)
        audio = clip.asset.samples[clip.start:clip.stop]
        if music is not None and track.balance and not track.dry and len(music):
            gain *= pegel.match(pegel.levels(audio), music, clip.offset)
        audio = track.shaped(audio, clip.offset)
        mix[clip.offset:clip.end] += audio if gain == 1 else audio * gain


def original(tracks):
    return prepare(tracks)[:3]


def prepare(tracks):
    musical = [t for t in tracks if t.role != "Melodievorlage" and t.clips]
    solo = any(t.solo for t in musical)
    playing = [t.preview() for t in musical if not t.mute and (not solo or t.solo)]
    guides = [t for t in tracks if t.role == "Melodievorlage" and t.monitor_guide and t.clips and not solo]
    song_end = max((t.sound_end for t in musical), default=0)
    length = max(song_end, max((t.clips[-1].end for t in guides), default=0))
    voices = [t for t in playing if t.role == "Gesang" and not t.dry]
    for t in voices:
        length = max(length, t.clips[-1].end + effekte.tail(t.hall, t.choir))
    mix = np.zeros((length, 2), np.float32)
    music = pegel.backing(musical, mix[:song_end])
    if solo and not any(t.role in ("Beat", "Keyboard") for t in playing):
        mix.fill(0)
    for t in playing:
        if t.role == "Gesang":
            add_track(mix, t, music)
    for t in guides:
        add_track(mix, t)
    return normalize(mix), guides, bool(voices), music


def monitor(mix, guides, length):
    if not guides and len(mix) == length:
        return mix
    result = np.zeros((length, 2), np.float32)
    result[:min(length, len(mix))] = mix[:length]
    for t in guides:
        add_track(result, t)
    return normalize(result)
