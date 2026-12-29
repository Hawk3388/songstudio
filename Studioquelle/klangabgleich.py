"""Vermisst die Instrumentenaufnahmen und schreibt medien/Abgleich.json.

Nur nach Änderungen an den Klangbanken ausführen: python klangabgleich.py
Jede Zeile enthält Startsample, Stimmkorrektur in Cent und Pegel in dB.
Aufnahmen ohne Eintrag sind in sich verstimmt. Dann spielt die Nachbartaste.
"""
import json

import numpy as np
from scipy import signal

import sampler
from pegel import RATE

TARGET = -15.  # K-weighted level of the first 400 ms
FFT = 2**20


def onset(data):
    """Cut scrapes and silence so every key speaks at the same time."""
    level = np.abs(data[:round(.2*RATE)])
    if data.ndim > 1:
        level = level.max(axis=1)
    return max(0,int(np.argmax(level > .2*level.max()))-round(.002*RATE))


def loudness(data):
    shelf = signal.sosfilt(signal.butter(1,1500,"highpass",fs=RATE,output="sos"),data,axis=0)
    data = signal.sosfilt(signal.butter(2,38,"highpass",fs=RATE,output="sos"),data+.585*shelf,axis=0)
    return -.691+10*np.log10(np.mean(data[:round(.4*RATE)]**2))


def partials(data, hz):
    """Deviation and level of the first four partials in a steady section."""
    part = data[round(.05*RATE):round(1.25*RATE)]
    if part.ndim > 1:
        part = part.mean(axis=1)
    spectrum = np.abs(np.fft.rfft(part*np.hanning(len(part)),FFT))
    for k in range(1,5):
        low, high = (round(hz*k*f*FFT/RATE) for f in (.97,1.03))
        peak = low+int(np.argmax(spectrum[low:high]))
        yield 1200*np.log2(peak*RATE/FFT/(hz*k)), 20*np.log10(spectrum[peak]+1e-9)


def measure(model, root, data):
    hz = 440*2**((root-69)/12)
    start = onset(data)
    data = sampler.clean(data[start:],root)
    found = list(partials(data,hz))
    top = max(db for _,db in found)
    # Piano strings are stiff. Upper partials are sharp by design, so tune the lowest strong one.
    strong = [cents for cents,db in found[:2] if db > top-9]
    if not strong:
        strong = [cents for cents,db in found if db > top-9]
    if model == "Nylon" and max(strong)-min(strong) > 8:
        return None
    # Keep a hint of stretched piano tuning without clashing with the synthesizers.
    stretch = np.clip((root-60)/9,-4,4) if model in ("Klavier","CP80") else 0
    cents = stretch-(strong[0] if model in ("Klavier","CP80","EP200") else np.mean(strong))
    # High keys sit slightly back, as on the real instrument.
    level = TARGET-max(0,root-72)*.1
    return [start,round(float(cents),1),round(float(level-loudness(data)),2)]


def main():
    table = {}
    for model, (path, rows) in sampler.banks().items():
        for _, _, root, _, _, filename in rows:
            result = measure(model,root,sampler.read(path,filename))
            if result is None:
                print("Ausgelassen:",filename)
            else:
                table[filename] = result
    lines = ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k,v in table.items())
    (sampler.MEDIA/"Abgleich.json").write_text("{\n"+lines+"\n}\n",encoding="utf-8")


if __name__ == "__main__":
    main()
