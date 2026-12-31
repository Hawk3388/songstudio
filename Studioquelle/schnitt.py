"""Schnittoperationen in Projekt-Samples. Clips verweisen auf unveränderte Aufnahmen."""
from dataclasses import dataclass, replace
import re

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


# A selection consists of parts: (row, start, end). They can lie on any tracks.

def add(parts, extra):
    """Both selections together. Parts of one row that overlap become one."""
    result = []
    for row, lo, hi in sorted({*parts, *extra}):
        if result and result[-1][0] == row and lo < result[-1][2]:
            result[-1] = row, result[-1][1], max(hi, result[-1][2])
        else:
            result.append((row, lo, hi))
    return tuple(result)


def remove(parts, part):
    """The selection without one part."""
    row, lo, hi = part
    result = []
    for r, a, b in parts:
        if r != row or b <= lo or hi <= a:
            result.append((r, a, b))
        else:
            result += [(r, x, y) for x, y in ((a, min(b, lo)), (max(a, hi), b)) if x < y]
    return tuple(result)


def holds(parts, part):
    """Whether all of a part is marked."""
    row, lo, hi = part
    return any(r == row and a <= lo and hi <= b for r, a, b in parts)


def rows_of(parts):
    return tuple(sorted({row for row, _, _ in parts}))


def hull(parts):
    return (min(lo for _, lo, _ in parts), max(hi for _, _, hi in parts)) if parts else None


@dataclass(frozen=True)
class Clipboard:
    """Copied lanes from the frame start on, and the rows they come from.

    parts are the copied places: (number of the lane, start, end), counted from start.
    """
    length: int
    lanes: tuple
    start: int = 0
    rows: tuple = (0,)
    parts: tuple = ()

    def places(self):
        return self.parts or tuple((n, 0, self.length) for n in range(len(self.lanes)))


def at_tempo(clipboard, bpm):
    """Copied notes at another tempo. Recordings stay as long as they are."""
    old = next((lane.bpm for lane in clipboard.lanes if lane.instrument), bpm)
    if old == bpm:
        return clipboard
    ratio = old/bpm if all(lane.instrument for lane in clipboard.lanes) else 1
    return replace(clipboard, length=round(clipboard.length*ratio), start=round(clipboard.start*ratio),
                   lanes=tuple(lane.retimed(bpm) if lane.instrument else lane for lane in clipboard.lanes),
                   parts=tuple((n, round(lo*ratio), round(hi*ratio)) for n, lo, hi in clipboard.parts))


def grab(tracks, parts):
    start, end = hull(parts)
    rows = rows_of(parts)
    lanes = tuple(tracks[row].with_clips(clip for r, lo, hi in parts if r == row
                                         for clip in section(tracks[row].clips, lo, hi, -start)) for row in rows)
    return Clipboard(end-start, lanes, start, rows,
                     tuple((rows.index(row), lo-start, hi-start) for row, lo, hi in parts))


def copy_range(tracks, rows, left, right):
    return grab(tracks, [(row, left, right) for row in rows])


def clear(tracks, parts, close=False):
    """Remove the parts. Everything behind them stays in place, or moves up with close."""
    tracks = list(tracks)
    for row, lo, hi in sorted(parts, reverse=True):
        tracks[row] = splice(tracks[row], lo, hi, length=0 if close else hi-lo)
    return tracks


def splice(track, left, right, insert=(), length=0):
    before = section(track.clips, 0, left)
    after = section(track.clips, right, None, left + length - right)
    middle = (replace(clip, offset=left+clip.offset) for clip in insert)
    return track.with_clips((*before, *middle, *after))


def free(track, left, right):
    return not any(clip.offset < right and clip.end > left for clip in track.clips)


def join(track, at, source):
    """Put clips on a track. Notes that meet others there join them in one clip."""
    clips = [replace(clip, offset=clip.offset+at) for clip in source.clips]
    if all(free(track, clip.offset, clip.end) for clip in clips):
        return track.with_clips((*track.clips, *clips))
    if not track.instrument:
        raise ValueError("Hier liegt schon eine Aufnahme.")
    blocks = []
    for lo, hi in sorted((clip.offset, clip.end) for clip in (*track.clips, *clips)):
        if blocks and lo < blocks[-1][1]:
            blocks[-1][1] = max(blocks[-1][1], hi)
        else:
            blocks.append([lo, hi])
    return track.with_notes({*track.notes, *(n.shift(at) for n in source.notes)},
                            blocks=[(lo, hi, joined_curve(track.clips, clips, lo, hi)) for lo, hi in blocks])


def joined_curve(own, added, left, right):
    """The volume curve of a clip that note clips merged into: of one that was as long, or that was there first."""
    whole = [clip.curve for clip in (*own, *added) if clip.offset == left and clip.end == right]
    return (whole or [clip.curve for clip in own if clip.curve and left <= clip.offset < right] or [()])[0]


def room(tracks, clipboard, at, targets, notes=False, forward=False):
    """The nearest place where recordings do not lie on others, with notes for notes too."""
    taken = sorted((other.offset-clip.end, other.end-clip.offset)
                   for lane, row in zip(clipboard.lanes, targets) if row < len(tracks) and (notes or not lane.instrument)
                   for clip in lane.clips for other in tracks[row].clips)
    gaps = []
    for lo, hi in taken:
        if gaps and lo < gaps[-1][1]:
            gaps[-1][1] = max(gaps[-1][1], hi)
        else:
            gaps.append([lo, hi])
    for lo, hi in gaps:
        if lo < at < hi:
            return hi if forward or lo < 0 or hi-at <= at-lo else lo
    return at


def copy_name(tracks, name):
    """A name for a copied track that no other has."""
    name = re.sub(r" \(Kopie( \d+)?\)$", "", name)
    base, n = name+" (Kopie)", 1
    while any(t.name == base for t in tracks):
        n += 1
        base = f"{name} (Kopie {n})"
    return base


def put(tracks, clipboard, at, targets):
    """Put every lane on its row. Rows behind the last track become new tracks."""
    tracks = list(tracks)
    filled = []
    for source, row in zip(clipboard.lanes, targets):
        if row >= len(tracks):
            row = len(tracks)
            # Two tracks on solo or with one name would be hard to tell apart.
            tracks.append(replace(source.with_clips(()), name=copy_name(tracks, source.name), solo=False))
        tracks[row] = join(tracks[row], at, source)
        filled.append(row)
    return tracks, tuple(filled)


def fits(track, source):
    return bool(track.instrument) == bool(source.instrument)


def move(tracks, parts, at, down, copy=False):
    """Move or copy the parts: the first starts at the frame at, all go down by some rows.

    Everything else stays in place. Returns the tracks and the parts at their new places.
    """
    clipboard = grab(tracks, parts)
    base = list(tracks) if copy else clear(tracks, parts)
    targets = [row+down for row in clipboard.rows]
    for source, row in zip(clipboard.lanes, targets):
        if row < len(base) and not fits(base[row], source):
            raise ValueError("Noten passen nur auf Notenspuren." if source.instrument else
                             "Aufnahmen passen nur auf Audiospuren.")
    at = room(base, clipboard, at, targets)
    tracks, filled = put(base, clipboard, at, targets)
    return tracks, tuple((filled[n], at+lo, at+hi) for n, lo, hi in clipboard.places())


OVERLAP = 441  # 10 ms: rounded or slightly held notes do not count as sounding on


def split(track, positions):
    if track.instrument:
        # What reaches a few samples over a cut would become a note of its own.
        def tidy(n):
            for at in positions:
                if n.start < at < n.end and n.end-n.start > 2*OVERLAP:
                    if n.end-at <= OVERLAP:
                        n = replace(n, end=at)
                    elif at-n.start <= OVERLAP:
                        n = replace(n, start=at)
            return n
        notes = tuple(sorted(map(tidy, track.notes)))
        if notes != track.notes:
            track = track.with_notes(notes)
    clips = []
    for clip in track.clips:
        cuts = sorted({p for p in positions if clip.offset < p < clip.end})
        for lo, hi in zip([clip.offset]+cuts, cuts+[clip.end]):
            clips.extend(section((clip,), lo, hi))
    return track.with_clips(clips)


def places(track, spans):
    """Where a volume curve for the marked spans runs: (start, end, curve) in the clips they touch.

    An edge never cuts a note. It moves out to where none sounds, or to the end of the clip.
    """
    result = []
    for clip in track.clips:
        found = []
        for lo, hi in sorted(spans):
            lo, hi = max(lo, clip.offset), min(hi, clip.end)
            if lo >= hi:
                continue
            if track.instrument:
                notes = [n for n in track.notes if clip.offset <= n.start < clip.end]
                lo, hi = (min((n.start for n in notes), key=lambda s: abs(s-at), default=at) if any(
                    abs(n.start-at) <= OVERLAP for n in notes) else at for at in (lo, hi))
                for n in sorted(notes, key=lambda n: -n.end):
                    lo = n.start if n.start < lo < n.end-OVERLAP else lo
                for n in sorted(notes):
                    hi = n.end if n.start < hi < n.end-OVERLAP else hi
                lo = lo if any(n.start < lo for n in notes) else clip.offset
                hi = hi if any(n.start >= hi for n in notes) else clip.end
                if not any(lo <= n.start < hi for n in notes):
                    continue
            if found and lo < found[-1][1]:
                found[-1] = [min(found[-1][0], lo), max(found[-1][1], hi)]
            else:
                found.append([lo, hi])
        length = clip.end-clip.offset
        result += [(lo, hi, kurve.section(clip.curve, (lo-clip.offset)/length, (hi-clip.offset)/length))
                   for lo, hi in found]
    return result


def shade(track, spots, curve):
    """Give the places from places() a volume curve. The rest of their clips becomes clips of its own."""
    track = split(track, {edge for lo, hi, _ in spots for edge in (lo, hi)})
    return track.with_clips(replace(clip, curve=curve) if any(lo <= clip.offset < hi for lo, hi, _ in spots) else clip
                            for clip in track.clips)


def paste(tracks, rows, left, right, clipboard, gap=False):
    """Insert at left and replace what is marked up to right. Nothing behind it moves.

    Recordings go to the next gap if there is no room, with gap notes do so as well.
    Returns the tracks and the parts that were filled.
    """
    tracks = list(tracks)
    lanes = clipboard.lanes
    targets = list(rows)
    if len(lanes) == 1 and targets:
        clipboard = replace(clipboard, lanes=lanes*len(targets),
                            parts=tuple((n, lo, hi) for n in range(len(targets)) for _, lo, hi in clipboard.places()))
        lanes = clipboard.lanes
    elif targets and len(targets) != len(lanes):
        # The first track is the target, the others keep their distance to it.
        targets = [targets[0]+row-clipboard.rows[0] for row in clipboard.rows]
    fresh = len(tracks)
    for n, source in enumerate(lanes):
        row = targets[n] if n < len(targets) else fresh
        # Notes and recordings cannot share a track. They get a new one.
        if row >= len(tracks) or not fits(tracks[row], source):
            row, fresh = fresh, fresh+1
        targets[n:n+1] = [row]
    if left < right:
        # Only replace what is marked if everything has room there.
        cleared = clear(tracks, [(row, left, right) for row in targets if row < len(tracks)])
        if room(cleared, clipboard, left, targets) == left:
            tracks = cleared
    at = room(tracks, clipboard, left, targets, notes=gap, forward=True)
    tracks, filled = put(tracks, clipboard, at, targets)
    return tracks, tuple((filled[n], at+lo, at+hi) for n, lo, hi in clipboard.places())
