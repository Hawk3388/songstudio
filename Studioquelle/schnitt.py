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
    """Copied lanes. start and rows say where they come from, if that is known."""
    length: int
    lanes: tuple
    start: int | None = None
    rows: tuple = ()
    cut: bool = False


def copy_range(tracks, rows, left, right, cut=False):
    return Clipboard(right-left, tuple(tracks[i].with_clips(section(tracks[i].clips, left, right, -left))
                                       for i in rows), left, tuple(rows), cut)


def splice(track, left, right, insert=(), length=0):
    before = section(track.clips, 0, left)
    after = section(track.clips, right, None, left + length - right)
    middle = (replace(clip, offset=left+clip.offset) for clip in insert)
    return track.with_clips((*before, *middle, *after))


def insert(track, at, source, clipboard, foreign):
    """Insert at one place. Where the gap is large enough, later clips stay in time."""
    end = at+clipboard.length
    if free(track, at, end) and (foreign or not clipboard.cut):
        return splice(track, at, end, source.clips, clipboard.length)
    if foreign and track.instrument:
        # Notes from another track join the ones that are already there.
        return track.with_notes({*track.notes, *(n.shift(at) for n in source.notes)})
    return splice(track, at, at, source.clips, clipboard.length)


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
        if left == right:
            tracks[i] = insert(tracks[i], left, source, clipboard, i not in clipboard.rows)
        else:
            tracks[i] = splice(tracks[i], left, right, source.clips, clipboard.length)
        filled.append(i)
    return tracks, tuple(filled)


def free(track, left, right):
    return not any(clip.offset < right and clip.end > left for clip in track.clips)


def drop(tracks, rows, left, right, at, down, copy=False):
    """Put a range on another place or track. Everything else stays where it is."""
    tracks = list(tracks)
    lanes = copy_range(tracks, rows, left, right).lanes
    length = right-left
    if not copy:
        for i in rows:
            tracks[i] = splice(tracks[i], left, right, length=length)
    filled = []
    for i, source in zip(rows, lanes):
        i = min(i+down, len(tracks))
        if i == len(tracks):
            tracks.append(source.with_clips(()))
        target = tracks[i]
        if bool(target.instrument) != bool(source.instrument):
            raise ValueError("Noten passen nur auf Notenspuren." if source.instrument else
                             "Aufnahmen passen nur auf Audiospuren.")
        if free(target, at, at+length):
            tracks[i] = splice(target, at, at+length, source.clips, length)
        elif target.instrument:
            # Notes join the ones that are already there.
            tracks[i] = target.with_notes({*target.notes, *(n.shift(at) for n in source.notes)})
        else:
            raise ValueError("Hier liegt schon eine Aufnahme. Ziehe auf eine freie Stelle.")
        filled.append(i)
    return tracks, tuple(filled)
