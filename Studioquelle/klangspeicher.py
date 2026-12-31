"""Finished note clips on the disk, so that a project plays at once when it is opened again.

Only the app switches this on, see enable(). A missing or damaged file just means that the
clip is rendered again. Files are FLAC with 16 bits, scaled to the peak of the clip. That is
far below anything audible and lets more than twice as many songs fit in as 24 bits.

Next to the clips lies the finished song. With it a project plays before its clips are loaded.
"""
from dataclasses import fields
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import struct
from weakref import WeakKeyDictionary
from zipfile import BadZipFile, ZipFile

import numpy as np
import soundfile as sf

import instrumente
import kurve
import pegel
import sampler
import synth
from version import VERSION

LIMIT = 400*2**20  # bytes, about eight full songs with all clips
SUFFIX, SONG = ".klang", ".lied"
folder = None


def enable(path):
    global folder
    folder = Path(path)


@lru_cache(maxsize=1)
def fingerprint():
    """Another version of the synthesizer must not find the old sounds."""
    digest = sha256(VERSION.encode())
    for module in (instrumente, kurve, pegel, sampler, synth):
        source = Path(module.__file__)
        if source.is_file():  # not in the installed app, where the version is enough
            digest.update(source.read_bytes())
    return digest.digest()


recorded = WeakKeyDictionary()


def content(asset):
    """Stands for the samples of a recording. They never change, so they are read once."""
    if asset not in recorded:
        recorded[asset] = sha256(asset.samples).hexdigest(), asset.samples.shape
    return recorded[asset]


def recipe(sound, score, timbre):
    """Everything that decides how a note clip sounds."""
    if isinstance(sound, instrumente.Sample):
        sound = *content(sound), sound.root, sound.cents
    return sound, tuple((n.start,n.end,n.pitch,n.velocity,n.curve) for n in score), timbre


def path_for(what, suffix):
    digest = sha256(fingerprint())
    digest.update(repr(what).encode())
    return folder/(digest.hexdigest()[:40]+suffix)


def file(sound, score, timbre):
    return path_for(recipe(sound, score, timbre), SUFFIX)


def song_file(tracks):
    what = []
    for t in tracks:
        settings = tuple(getattr(t, f.name) for f in fields(t) if f.name not in (
            "asset","start","stop","offset","extra_clips","name","clip_name","clip_curve","sample"))
        clips = tuple((c.start, c.stop, c.offset, c.curve, recipe(c.asset.sound, c.asset.score, c.asset.timbre)
                       if t.instrument else content(c.asset)) for c in t.clips)
        what.append((settings, clips))
    return path_for(what, SONG)


def pack(samples):
    # A little headroom, or the peak itself would be clipped.
    scale = np.float32(max(float(samples.max()), -float(samples.min()))*1.001 or 1)
    data = BytesIO()
    sf.write(data, samples/scale, pegel.RATE, format="FLAC", subtype="PCM_16")
    return struct.pack("<f", scale)+data.getvalue()


def unpack(data):
    scale, = struct.unpack("<f", data[:4])
    samples = sf.read(BytesIO(data[4:]), dtype="float32", always_2d=True)[0]*np.float32(scale)
    if not np.isfinite(samples).all():
        raise ValueError("Beschädigte Datei im Klangspeicher.")
    return samples


def write(path, fill):
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fill(temp)
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)


def load_song(tracks):
    """What playback needs of a project: (mix, mix without Auto-Tune or None, levels), or None."""
    if folder is None:
        return None
    path = song_file(tracks)
    try:
        with ZipFile(path) as archive:
            parts = [unpack(archive.read(name)) for name in archive.namelist() if name != "pegel"]
            levels = np.frombuffer(archive.read("pegel"), np.float64)
        os.utime(path)
        return parts[0], parts[1] if len(parts) > 1 else None, levels
    except (OSError, KeyError, IndexError, ValueError, struct.error, RuntimeError, BadZipFile):
        return None


def store_song(tracks, mix, raw, levels):
    if folder is None or not len(mix):
        return
    path = song_file(tracks)
    if path.exists():
        return
    def fill(temp):
        with ZipFile(temp, "w") as archive:
            archive.writestr("mix", pack(mix))
            if raw is not None:
                archive.writestr("original", pack(raw))
            archive.writestr("pegel", np.asarray(levels, np.float64).tobytes())
    write(path, fill)


def load(sound, score, timbre, shape):
    """The finished clip, or None."""
    if folder is None:
        return None
    path = file(sound, score, timbre)
    try:
        samples = unpack(path.read_bytes())
        if samples.shape != shape:
            return None
        os.utime(path)  # the clips not used for the longest time make room first
        return samples
    except (OSError, ValueError, struct.error, RuntimeError):
        return None


def store(sound, score, timbre, samples):
    if folder is None:
        return
    path = file(sound, score, timbre)
    if not path.exists():
        write(path, lambda temp: temp.write_bytes(pack(samples)))


def tidy():
    """Keep the newest clips within the limit."""
    if folder is None or not folder.is_dir():
        return
    try:
        found = sorted(((e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(folder)
                        if e.name.endswith((SUFFIX,SONG,".tmp"))), reverse=True)
        total = 0
        for _, size, path in found:
            total += size
            if total > LIMIT:
                os.unlink(path)
    except OSError:
        pass
