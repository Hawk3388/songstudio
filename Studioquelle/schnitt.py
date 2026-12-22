"""Schnittoperationen in Projekt-Samples. Clips verweisen auf unveränderte Aufnahmen."""
from dataclasses import dataclass, replace

import kurve


def section(clips, left, right, shift=0):
    """Intersect with [left, right), translate onto the destination timeline."""
    for clip in clips:
        lo = max(left, clip.offset)
        hi = clip.end if right is None else min(right, clip.end)
        if lo < hi:
            length = clip.end - clip.offset
            yield replace(clip, start=clip.start + lo - clip.offset,
                          stop=clip.start + hi - clip.offset, offset=lo + shift,
                          curve=kurve.section(clip.curve, (lo-clip.offset)/length, (hi-clip.offset)/length))


@dataclass(frozen=True)
class Clipboard:
    length: int
    lanes: tuple


def copy_range(tracks, rows, left, right):
    return Clipboard(right-left, tuple(tracks[i].with_clips(section(tracks[i].clips, left, right, -left))
                                       for i in rows))


def splice(track, left, right, insert=(), length=0):
    before = section(track.clips, 0, left)
    after = section(track.clips, right, None, left + length - right)
    middle = (replace(clip, offset=left+clip.offset) for clip in insert)
    return track.with_clips((*before, *middle, *after))


def split(track, positions):
    clips = []
    for clip in track.clips:
        cuts = sorted({p for p in positions if clip.offset < p < clip.end})
        for lo, hi in zip([clip.offset]+cuts, cuts+[clip.end]):
            clips.extend(section((clip,), lo, hi))
    return track.with_clips(clips)


def move_clip(track, index, offset):
    clips = list(track.clips)
    clip = clips[index]
    lo = clips[index-1].end if index else 0
    offset = max(lo, offset)
    if index+1 < len(clips):
        offset = min(offset, clips[index+1].offset - (clip.end-clip.offset))
    clips[index] = replace(clip, offset=offset)
    return track.with_clips(clips)


def paste(tracks, rows, left, right, clipboard):
    tracks = list(tracks)
    targets = list(rows)
    sources = clipboard.lanes
    if len(sources) == 1 and targets:
        sources = sources * len(targets)
    elif len(targets) > 1 and len(targets) != len(sources):
        raise ValueError("Wähle eine Zielspur oder genauso viele Spuren wie beim Kopieren.")
    if len(targets) == 1 and len(sources) > 1:
        targets = list(range(targets[0], min(len(tracks), targets[0]+len(sources))))
    filled = []
    for n, source in enumerate(sources):
        i = targets[n] if n < len(targets) else len(tracks)
        # Notes and recordings cannot share a track. Keep both on their own.
        if i == len(tracks) or bool(tracks[i].instrument) != bool(source.instrument):
            i = len(tracks)
            tracks.append(source.with_clips(()))
        tracks[i] = splice(tracks[i], left, right, source.clips, clipboard.length)
        filled.append(i)
    return tracks, tuple(filled)
