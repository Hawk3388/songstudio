"""Multisample playback. See Klavier.txt, E-Pianos.txt and Saiten.txt in medien."""
from fractions import Fraction
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from scipy import signal
import soundfile as sf

from pegel import RATE, resample

MEDIA = Path(__file__).with_name("medien")
MODELS = {"Klavier": "Klavier", "E-Piano": "CP80", "Wurli": "EP200", "Gitarre": "Nylon",
          "E-Bass": "Finger", "Pick-Bass": "Pick"}
STEREO = ("Klavier",)


@lru_cache(maxsize=1)
def banks():
    models = {}
    for path in ("Klavier.zip","E-Pianos.zip","Saiten.zip"):
        with ZipFile(MEDIA/path) as bank:
            for model, rows in json.loads(bank.read("regions.json")).items():
                models[model] = (path, rows)
    return models


@lru_cache(maxsize=1)
def calibration():
    """Measured start, tuning and level of each recording. See klangabgleich.py."""
    return json.loads((MEDIA/"Abgleich.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def regions():
    usable = calibration()
    return {model: (path, [r for r in rows if r[5] in usable])
            for model, (path, rows) in banks().items()}


def read(path, filename):
    """Samples as (frames,), or (frames, 2) for the grand piano."""
    with ZipFile(MEDIA/path) as bank:
        data, rate = sf.read(BytesIO(bank.read(filename)), dtype="float32")
    if rate != RATE or data.shape[1:] not in ((), (2,)):
        raise ValueError("Unbekanntes Format in der Klangbank.")
    return data


def clean(data, root):
    """Remove key thumps and rumble below the recorded note."""
    cut = signal.butter(2,220*2**((root-69)/12),"highpass",fs=RATE,output="sos")
    return signal.sosfilt(cut,data,axis=0).astype(np.float32)


@lru_cache(maxsize=24)
def recording(path, filename, root):
    return clean(read(path,filename)[calibration()[filename][0]:],root)


def sustain(data, frames, hz):
    """Continue a held key from the recorded decay, matching phase across joins."""
    if frames <= len(data):
        return data[:frames]
    fade = min(RATE//12, len(data)//6)
    mono = data if data.ndim == 1 else data.mean(axis=1)
    target = mono[-fade:]
    # Find a similar passage about a quarter second earlier, within one period.
    centre = len(data)-fade-min(len(data)//2, RATE//4)
    radius = min(centre, round(RATE/hz))
    search = mono[centre-radius:centre+radius+fade]
    start = centre-radius + int(np.argmax(signal.correlate(search,target,mode="valid")))
    loop = data[start:-fade].copy()
    column = (-1,)+(1,)*(data.ndim-1)
    blend = np.linspace(0, 1, fade, dtype=np.float32).reshape(column)
    loop[:fade] = data[-fade:]*(1-blend)+loop[:fade]*blend
    out = np.empty((frames,)+data.shape[1:], np.float32)
    edge = len(data)-fade
    out[:edge] = data[:edge]
    out[edge:] = np.resize(loop, out[edge:].shape)  # repeats whole frames
    out[edge:] *= np.exp(-np.arange(frames-edge,dtype=np.float32)*(1.2/RATE)).reshape(column)
    return out


def sample(model, pitch, velocity, frames):
    # The table follows the original SFZ velocity bands and key ranges.
    path, rows = regions()[model]
    row = next(r for r in rows if velocity <= r[0] and pitch <= r[1])
    root, filename = row[2], row[5]
    _, cents, db = calibration()[filename]
    raw = recording(path, filename, root)
    ratio = 2**((root-pitch-cents/100)/12)
    if ratio != 1:
        # Filter before decimation. Include the FIR margin beyond the release.
        frac = Fraction(ratio).limit_denominator(1200)
        stop = int(frames/ratio)+48
        raw = resample(raw[:stop],frac.numerator,frac.denominator)
    data = sustain(raw,frames,440*2**((pitch-69)/12))
    return data * (.65 * 10**(db/20))
