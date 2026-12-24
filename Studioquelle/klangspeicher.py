"""Finished note clips on the disk, so that a project plays at once when it is opened again.

Only the app switches this on, see enable(). A missing or damaged file just means that the
clip is rendered again. Files are lossless FLAC with 24 bits, scaled to the peak of the clip.
"""
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import struct

import numpy as np
import soundfile as sf

import instrumente
import kurve
import pegel
import sampler
import synth
from version import VERSION

LIMIT = 400*2**20  # bytes, about seven full songs
SUFFIX = ".klang"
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


def file(sound, score, timbre):
    if isinstance(sound, instrumente.Sample):
        sound = sha256(sound.samples.tobytes()).hexdigest(), sound.samples.shape, sound.root, sound.cents
    notes = tuple((n.start,n.end,n.pitch,n.velocity,n.curve) for n in score)
    digest = sha256(fingerprint())
    digest.update(repr((sound, notes, timbre)).encode())
    return folder/(digest.hexdigest()[:40]+SUFFIX)


def load(sound, score, timbre, shape):
    """The finished clip, or None."""
    if folder is None:
        return None
    path = file(sound, score, timbre)
    try:
        data = path.read_bytes()
        scale, = struct.unpack("<f", data[:4])
        samples = sf.read(BytesIO(data[4:]), dtype="float32", always_2d=True)[0]*np.float32(scale)
        if samples.shape != shape or not np.isfinite(samples).all():
            return None
        os.utime(path)  # the clips not used for the longest time make room first
        return samples
    except (OSError, struct.error, RuntimeError):
        return None


def store(sound, score, timbre, samples):
    if folder is None:
        return
    path = file(sound, score, timbre)
    if path.exists():
        return
    # A little headroom, or the peak itself would be clipped.
    scale = np.float32(max(float(samples.max()), -float(samples.min()))*1.001 or 1)
    data = BytesIO()
    sf.write(data, samples/scale, pegel.RATE, format="FLAC", subtype="PCM_24")
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(struct.pack("<f", scale)+data.getvalue())
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)


def tidy():
    """Keep the newest clips within the limit."""
    if folder is None or not folder.is_dir():
        return
    try:
        found = sorted(((e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(folder)
                        if e.name.endswith((SUFFIX,".tmp"))), reverse=True)
        total = 0
        for _, size, path in found:
            total += size
            if total > LIMIT:
                os.unlink(path)
    except OSError:
        pass
