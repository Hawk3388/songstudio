"""
Profi-Mix: Deine Stimme rein -> fertiger Song raus.
            if sp.get("room"):
                d = effekte.space(d[:,None])[:,0]
Benutzung:
  - Deine Gesangsaufnahme (ohne Musik) auf "Song fertig machen.bat" ziehen, oder
  - python profi_mix.py meine_stimme.wav   (ohne Datei -> Auswahlfenster)

Was automatisch passiert:
  1. Stimme wird zeitlich an den Song angelegt (falls sie verschoben ist)
  2. Aufräumen: Rumpeln weg, Rauschen weg, Pausen leiser (Gate)
  3. Tonart erkennen + Autotune (Tonhöhe auf die Noten der Tonart ziehen)
  4. Stimmklang an das Original angleichen (Match-EQ)
  5. De-Esser, 2 Kompressoren, Glanz in den Höhen
  6. Dopplung (Stereo-Breite), Hall, Delay im Songtempo
  7. Lautstärke-Verhältnis Stimme/Beat wie im Original, Beat duckt leicht unter der Stimme
  8. Mastering auf die Lautheit des Originals -> WAV, MP3 und MP4 (mit Video) im Ordner "export"
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import numpy as np
import soundfile as sf
from scipy import signal
from scipy.ndimage import maximum_filter1d, median_filter, uniform_filter1d
from melodie import (MIN_HZ, MAX_HZ, HOP, analyse_pitch, apply_contour,
                     note_centre, scale_support, expressive_delta)
import effekte

SR = 44100
BASE = os.path.dirname(os.path.abspath(__file__))
_bundled_ffmpeg = os.path.join(BASE, "ffmpeg", "ffmpeg.exe")
FFMPEG = _bundled_ffmpeg if os.path.isfile(_bundled_ffmpeg) else "ffmpeg"
_creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EXPORT_DIR = os.path.join(BASE, "export")
AUDIO_EXT = (".mp3", ".wav", ".flac", ".m4a", ".ogg")

# ============================== EINSTELLUNGEN ==============================
EINSTELLUNGEN = {
    "automatisch": False,       # True = allgemeine Regeln: Original messen und danach einstellen (Autotune-Härte,
                                # Hooks verzerren ja/nein, Lautheit, Rap-Stellen weicher) – siehe regeln_aus_original
    "autotune_art": "fliessend",   # "fliessend"  = wie im Original: laufend sanft auf die Note (gemessen: gleich
                                   #                genau wie Drakes Stimme, mehr natürliche Bewegung)
                                   # "natuerlich" = nur gehaltene Töne, Rap bleibt komplett unberührt (ungenauer)
                                   # "hart"       = Roboter-/T-Pain-Effekt (mit autotune_tempo_ms 5)
    "autotune_staerke": 1.0,    # 0 = aus, 1 = voll auf die Note
    "autotune_tempo_ms": 32,    # wie schnell korrigiert wird: 0-15 = Roboter, 32 = wie Original, 80 = sehr weich
    "tonart": None,             # None = automatisch, sonst z.B. "A moll", "Es dur"
    "stimmung_cent": None,      # None = automatisch erkennen (God's Plan liegt ca. +48 Cent über A=440!)
    "entrauschen": "auto",      # Mikrofon-Rauschen entfernen ("nie" = aus)
    "timing_angleichen": True,  # deine Phrasen zeitlich an die Originalstimme anlegen (nur wenn eindeutig)
    "klammer_ohne_autotune": True,  # Zeilen in (Klammern) aus Text.txt bekommen kein Autotune
                                    # (Zeiten kommen aus dem Dub-Studio-Timing, dub_projekt.json)
    "melodie_wie_original": False,
    "melodie_klar": True,           # an den Melodie-Stellen Atem/Rauschen zwischen den Silben entfernen
    "melodie_stellen": None,        # "auto" = in den Hook-Stellen (häufigste Silbe) auf die Original-Melodie tunen,
                                    # oder [(t0, t1), ...]; sonst nur auf die Tonleiter  # True = Töne auf die Noten/Tonlage des Originals ziehen (kann verziehen!)
    "stimme_db": -1.5,          # Stimme lauter (+) / leiser (-) als die Originalstimme. -1,5, weil die
                                # Original-Vocalspur auch Backing-Vocals/Ad-libs enthält
    "hall": 0.4,                # 0 = trocken, 1 = normal, 2 = viel (deine Aufnahme hat schon etwas Raum)
    "delay": 0.0,               # 0 = aus, 1 = normal
    "dopplung": 0.0,            # 0 = aus, 1 = normal (Stereo-Breite)
    "breite_wie_original": True,  # Stereo-Breite der Stimme wie im Original (Drake ist fast mono)
    "klang_wie_original": 0.8,  # 0..1: wie stark der Stimmklang (EQ) ans Original angepasst wird
    "drake_stimmfarbe": 0.0,    # 0..1: Stimmfarbe (Formanten) Richtung Original verschieben (kann verziehen!)
    "lautstaerke_verlauf": 1.0, # 0..1: Lautstärke folgt dem Verlauf der Originalstimme (gleicht Clip-Sprünge aus)
    "ducking_db": 0.0,          # so viel wird der Beat unter der Stimme leiser (0 = wie im Original)
    "ziel_lufs": None,          # None = so laut wie das Original (zwischen -14 und -9)
    "auto_ausrichten": True,    # Stimme automatisch zeitlich an den Song anlegen
    "zerr_stellen": None,       # "auto" = Hook-Stellen (häufigste Silbe, z.B. FE!N) übersteuern, oder [(t0, t1), ...]
    "zerr_drive": None,         # None = automatisch (Obertöne wie im Original), sonst fester Drive in dB
    "zerren": 1.0,              # 0..1: wie stark übersteuert wird (1 = so viel Obertöne wie im Original)
    "abschnitt_klang": 0.0,     # 0..1: Klang zusätzlich Abschnitt für Abschnitt ans Original angleichen
    "ballern_stellen": None,    # "auto" = Hook-Stellen fett + lauter machen (ohne Verzerrung), oder [(t0, t1), ...]
    "ballern_db": 3.0,          # so viel lauter wird die Stimme an den Ballern-Stellen
    "ballern_fett": True,       # False = an den Ballern-Stellen nur lauter, Klang wie überall sonst
    "ballern_hell_max": None,   # Höchst-Helligkeit (blech_db) an den Ballern-Stellen, z.B. -3
    "ballern_zerren": 0.0,      # 0..1: Anteil fetter Verzerrung an den Ballern-Stellen
    "ballern_drive": 20,        # wie stark diese Verzerrung zerrt (dB)
    "lufs_max": -9,             # lauter wird nicht gemastert (laute Songs wie FE!N: -6)
    "master_saettigung": False, # Master leicht in die Sättigung fahren (lauter, dreckiger)
}
# ==========================================================================

NOTE_NAMES = ["C", "Cis", "D", "Es", "E", "F", "Fis", "G", "As", "A", "B", "H"]
NOTE_PARSE = {"c": 0, "cis": 1, "des": 1, "c#": 1, "db": 1, "d": 2, "dis": 3, "es": 3, "d#": 3, "eb": 3,
              "e": 4, "f": 5, "fis": 6, "ges": 6, "f#": 6, "gb": 6, "g": 7, "gis": 8, "as": 8, "g#": 8,
              "ab": 8, "a": 9, "ais": 10, "b": 10, "a#": 10, "bb": 10, "h": 11}
PROFILE_MAJ = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
PROFILE_MIN = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
SCALE_MAJ = [0, 2, 4, 5, 7, 9, 11]
SCALE_MIN = [0, 2, 3, 5, 7, 8, 10]


def db(x):
    return 10 ** (x / 20)


def log(msg):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("ascii", "replace").decode(), flush=True)


if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ----------------------------------------------------------------- Dateien
def find_media(keyword):
    for name in sorted(os.listdir(BASE)):
        if keyword.lower() in name.lower() and name.lower().endswith(AUDIO_EXT):
            return os.path.join(BASE, name)
    return None


def find_video():
    for name in sorted(os.listdir(BASE)):
        if name.lower().endswith((".mp4", ".mkv", ".mov", ".webm")) and "fertig" not in name.lower():
            return os.path.join(BASE, name)
    return None


def decode(path, channels):
    cmd = [FFMPEG, "-v", "error", "-i", path, "-f", "f32le", "-ac", str(channels), "-ar", str(SR), "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True, creationflags=_creationflags).stdout
    a = np.frombuffer(raw, dtype=np.float32)
    return a.reshape(-1, channels).copy() if channels > 1 else a.copy()


def ffmpeg(args):
    r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-nostats"] + args, capture_output=True,
                       encoding="utf-8", errors="replace", creationflags=_creationflags)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg-Fehler:\n" + r.stderr[-2000:])
    return r.stderr


def loudness(path, pre_filter=""):
    """Integrierte Lautheit (LUFS) mit ffmpeg loudnorm messen."""
    af = (pre_filter + "," if pre_filter else "") + "loudnorm=print_format=json"
    err = ffmpeg(["-i", path, "-af", af, "-vn", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    return float(json.loads(m.group(0))["input_i"])


def write_tmp(a, tmpdir, name):
    p = os.path.join(tmpdir, name)
    sf.write(p, a, SR, subtype="FLOAT")
    return p


def read_back(p, channels=1):
    a, _ = sf.read(p, dtype="float32")
    if channels == 1 and a.ndim > 1:
        a = a.mean(axis=1)
    return a


# ----------------------------------------------------------------- Analyse
def frame_rms(x, hop):
    n = len(x) // hop
    return np.sqrt(np.mean(x[:n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)


def align_offset(user, ref):
    """Wie viele Sekunden ist die Nutzerstimme gegenüber dem Original verschoben? (+ = zu spät)"""
    hop = 441  # 10 ms
    def env(x):
        e = 20 * np.log10(frame_rms(x, hop))
        e = np.clip(e, e.max() - 50, None)
        return (e - e.mean()) / (e.std() + 1e-9)
    eu, er = env(user), env(ref)
    corr = signal.fftconvolve(eu, er[::-1], mode="full")
    lags = np.arange(-len(er) + 1, len(eu))
    k = int(np.argmax(corr))
    conf = (corr[k] - np.median(corr)) / (corr.std() + 1e-9)
    return lags[k] * hop / SR, conf


def yin(x, fmin=MIN_HZ, fmax=MAX_HZ):
    """Same pitch range and confidence mask as in the editor."""
    return (*analyse_pitch(x, fmin, fmax), HOP / SR)


def voiced_runs(v):
    d = np.diff(np.concatenate([[0], v.astype(np.int8), [0]]))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def circ_cents(c, w=None):
    """Mittlere Abweichung vom Halbton-Raster in Cent (zirkulär) + Deutlichkeit 0..1."""
    z = np.exp(2j * np.pi * np.asarray(c) / 100)
    w = np.ones(len(z)) if w is None else np.asarray(w)
    m = np.sum(w * z) / np.sum(w)
    return float(np.angle(m) * 100 / (2 * np.pi)), float(np.abs(m))


def detect_tuning(rf0, rap, rvoiced, inst_mono):
    """Auf welche Stimmung ist der Song gestimmt? (Cent gegenüber A=440)"""
    st = rvoiced & (rap < 0.1)
    if st.sum() > 200:
        mid = 69 + 12 * np.log2(rf0[st] / 440)
        off, R = circ_cents((mid - np.round(mid)) * 100)
        if R > 0.2:
            return off, "Originalgesang"
    f, _, Z = signal.stft(inst_mono[::2].astype(np.float32), SR / 2, nperseg=16384, noverlap=8192)
    M = np.abs(Z)
    df = f[1] - f[0]
    cents, wts = [], []
    for k in range(0, M.shape[1], 4):
        col = M[:, k]
        pk, _ = signal.find_peaks(col, height=col.max() * 0.1, distance=3)
        pk = pk[(f[pk] > 80) & (f[pk] < 2000) & (pk > 0) & (pk < len(col) - 1)]
        for p in pk:
            a, b, c = np.log(col[p - 1:p + 2] + 1e-12)
            fr = (p + 0.5 * (a - c) / (a - 2 * b + c)) * df
            mid = 69 + 12 * np.log2(fr / 440)
            cents.append((mid - np.round(mid)) * 100)
            wts.append(col[p])
    if not cents:
        return 0.0, "Standard"
    return circ_cents(cents, wts)[0], "Instrumental"


def detect_key(f0, ap, voiced, inst_mono, tuning=0.0):
    hist = np.zeros(12)
    midi = 69 + 12 * np.log2(f0[voiced] / 440) - tuning / 100
    np.add.at(hist, np.round(midi).astype(int) % 12, 1 - ap[voiced])
    f, _, Z = signal.stft(inst_mono[::2].astype(np.float32), SR / 2, nperseg=8192, noverlap=4096)
    mag = np.abs(Z).mean(axis=1)
    sel = (f > 80) & (f < 2000)
    chroma = np.zeros(12)
    np.add.at(chroma, np.round(69 + 12 * np.log2(f[sel] / 440) - tuning / 100).astype(int) % 12, mag[sel])
    combined = hist / (hist.sum() + 1e-9) + chroma / (chroma.sum() + 1e-9)
    best = max(((np.corrcoef(np.roll(prof, k), combined)[0, 1], k, mode)
                for prof, mode in [(PROFILE_MAJ, "dur"), (PROFILE_MIN, "moll")] for k in range(12)))
    return best[1], best[2]


def parse_key(s):
    m = re.match(r"\s*([a-hA-H][#b]?(?:is|es|s)?)[\s\-_]*(dur|moll|major|minor|m)?\s*$", s.strip(), re.I)
    if not m or m.group(1).lower() not in NOTE_PARSE:
        raise ValueError(f"Tonart nicht verstanden: {s!r} (Beispiel: 'A moll', 'Es dur')")
    mode = "moll" if (m.group(2) or "").lower() in ("moll", "minor", "m") else "dur"
    return NOTE_PARSE[m.group(1).lower()], mode


def detect_bpm(inst_mono):
    hop = 441
    e = np.log(frame_rms(signal.sosfilt(signal.butter(2, 150, "hp", fs=SR, output="sos"), inst_mono), hop))
    onset = np.maximum(np.diff(e), 0)
    onset -= onset.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(onset, 2 * len(onset))) ** 2)[:len(onset)]
    lo, hi = int(6000 / 180), int(6000 / 60)
    lag = lo + int(np.argmax(ac[lo:hi]))
    bpm = 6000 / lag
    while bpm > 140:
        bpm /= 2
    while bpm < 70:
        bpm *= 2
    return bpm


# ----------------------------------------------------------------- Autotune
def autotune_ratios(f0, voiced, hop_s, scale_pcs, strength, retune_ms, ref_midi=None, tuning=0.0, error=None):
    """Pro 10-ms-Frame: Faktor, um den die Tonhöhe verschoben werden soll.
    ref_midi: Tonhöhe der Originalstimme (NaN = keine Melodie, schon auf die Stimmung umgerechnet).
    tuning: Stimmung des Songs in Cent gegenüber A=440."""
    midi = np.where(voiced, 69 + 12 * np.log2(np.maximum(f0, 1) / 440) - tuning / 100, 0)
    allowed = np.zeros(12, bool)
    allowed[scale_pcs] = True
    corr = np.zeros(len(f0))
    melody = np.zeros(len(f0), bool)
    tempo_f = np.broadcast_to(np.asarray(retune_ms, float), (len(f0),))  # auch pro Frame möglich (Rap-Stellen)

    def nearest(m):
        base = int(np.round(m))
        return min((c for c in range(base - 2, base + 3) if allowed[c % 12]), key=lambda c: abs(c - m))

    for s, e in voiced_runs(voiced):
        prev = None
        notes = np.zeros(e - s)
        centre = note_centre(midi[s:e], strength, hop_s) if strength < 1 else midi[s:e]
        for j, m in enumerate(centre):
            rm = ref_midi[s + j] if ref_midi is not None and s + j < len(ref_midi) else np.nan
            q = m
            if not np.isnan(rm):
                t = rm + 12 * np.round((m - rm) / 12)  # Melodie des Originals, Oktave mit kleinstem Sprung
                if t - m > 6:
                    t -= 12
                if abs(t - m) <= 1.4 + 3.6*strength**2:
                    q = t
                    melody[s + j] = True
            n = nearest(q)
            if strength < 1 and not melody[s + j] and abs(q-n) > .67:
                n = round(q)
            if prev is not None and n != prev and abs(q - prev) < 0.65:  # Hysterese: nicht flattern
                n = prev
            prev = n
            notes[j] = n
        corr[s:e] = expressive_delta(midi[s:e], notes, strength, tempo_f[s:e], hop_s,
                                     None if error is None else error[s:e],
                                     melody[s:e], scale_support(centre, notes, allowed), centre,
                                     ~allowed[notes.astype(int) % 12])
    return 2 ** (corr / 12), corr, melody


def rap_stellen(voiced, hop_s=0.01, fenster_s=4.0, lang_ms=250, grenze=0.3):
    """Frames, an denen gerappt statt gesungen wird: in der Umgebung (4 s) liegt weniger als 30 % der
    Stimme in lang gehaltenen Tönen. Gemessen: Rap-Spur 15 %, gesungene Spuren 42-81 %."""
    lang = np.zeros(len(voiced))
    for s, e in voiced_runs(voiced):
        if (e - s) * hop_s * 1000 >= lang_ms:
            lang[s:e] = 1
    w = int(fenster_s / hop_s)
    v = uniform_filter1d(voiced.astype(float), w)
    anteil = uniform_filter1d(lang, w) / np.maximum(v, 1e-9)
    return voiced & (v > 0.15) & (anteil < grenze)


def regeln_aus_original(o, ref, rf0, rap, rvoiced, tuning, lufs_orig, status):
    """Allgemeine Regeln (aus dem Feedback zu God's Plan, FE!N und 194 Länder abgeleitet, gelten für jeden Song):
    - Ein Song gilt als "laut/aggressiv", wenn das Original lauter als -8,5 LUFS ist (FE!N -6,8;
      194 Länder -8,8; God's Plan -13). Jede Messung allein gibt Fehlalarme, zusammen mit der Lautheit nicht.
    - Autotune-Härte: je mehr Töne im Original exakt auf der Note kleben, desto schneller wird korrigiert
      (gemessen: FE!N 75 % -> 8 ms hart, God's Plan 62 % / 194 Länder 57 % -> ~30 ms natürlich).
      Richtig hart (unter 24 ms) nur bei lauten Songs.
    - Hooks: sind die sich wiederholenden Hook-Stellen im Original heller (= verzerrt) als der Rest und ist der
      Song laut, werden sie bei dir genauso verzerrt und etwas lauter gemacht, aber nicht blechern.
    - Lautheit: so laut wie das Original (bis -6 LUFS), sehr laute Songs bekommen Sättigung statt Quetschen.
    - Abschnitt für Abschnitt: wo das Original selbst klar ungetunt ist (unter 40-50 % der Töne auf der Note,
      z.B. ein zweiter Rapper ohne Autotune wie Bonez in "Palmen aus Plastik"), wird dort natürlich korrigiert.
    - Rap-Stellen (kaum gehaltene Töne) werden weicher korrigiert, Hook-Stellen nie.
    - Harte Autotune-Songs bekommen Delay und etwas mehr Raum.
    Werte, die von außen fest vorgegeben sind (z.B. autotune_tempo_ms), bleiben."""
    laut = lufs_orig > -8.5
    m = 69 + 12 * np.log2(np.maximum(rf0, 1) / 440) - tuning / 100
    st = rvoiced & (rap < 0.15)
    if o.get("autotune_tempo_ms") is None:
        if st.sum() > 300:
            treffer = float(np.mean(np.abs(m - np.round(m))[st] < 0.15))
            haerte = float(np.interp(treffer, [0.60, 0.72], [0, 1])) * (1.0 if laut else 0.33)
            o["autotune_tempo_ms"] = 32 - 24 * haerte
            art = "hart" if o["autotune_tempo_ms"] <= 12 else "natürlich" if o["autotune_tempo_ms"] >= 28 else "mittel"
            status(f"      Regel Autotune: {treffer * 100:.0f}% der Original-Töne exakt auf der Note -> "
                   f"{art} ({o['autotune_tempo_ms']:.0f} ms)")
            # Abschnitt für Abschnitt (8 s): klar ungetunte Stellen im Original -> dort natürlich
            okf = (st & (np.abs(m - np.round(m)) < 0.15)).astype(float)
            w = 800
            dicht = uniform_filter1d(st.astype(float), w)
            lokal = uniform_filter1d(okf, w) / np.maximum(dicht, 1e-9)
            lokal = np.where(dicht > 0.03, lokal, treffer)  # zu wenig Töne -> wie der ganze Song
            faktor = np.interp(lokal, [0.40, 0.50], [0, 1])
            tempo_f = uniform_filter1d(32 - 24 * haerte * faktor, 100)  # 1 s weich überblenden
            if haerte > 0 and (faktor < 0.5).mean() > 0.02:
                o["_tempo_frames"] = tempo_f
                weich = faktor < 0.5
                kanten = np.flatnonzero(np.diff(np.concatenate([[0], weich.astype(int), [0]])))
                status("      Regel Abschnitte: im Original ungetunt -> dort natürlich bei " + ", ".join(
                    f"{int(a / 6000)}:{int(a / 100 % 60):02d}-{int(b / 6000)}:{int(b / 100 % 60):02d}"
                    for a, b in zip(kanten[::2], kanten[1::2]) if b - a > 300))
        else:
            o["autotune_tempo_ms"] = 32.0
    zonen = wiederhol_stellen(ref)
    o["_hooks"] = zonen  # Hooks bleiben immer voll hart (nie als Rap weicher gemacht)
    if o["zerr_stellen"] is None and o["ballern_stellen"] is None:
        if zonen:
            mask = zonen_maske(len(ref), zonen, 0) > 0
            rest = ~mask & (np.abs(ref) > 1e-3)
            hell = hf_db(ref[mask]) - hf_db(ref[rest]) if rest.sum() > SR * 5 else 0.0
            if hell > 1.0 and laut:
                o.update(zerr_stellen=zonen, ballern_stellen=zonen, ballern_fett=False,
                         ballern_hell_max=o["ballern_hell_max"] if o["ballern_hell_max"] is not None else -3.0)
                o["zerr_drive"] = o["zerr_drive"] or 26
                o["ballern_db"] = 3.5
                status(f"      Regel Hooks: im Original {hell:+.1f} dB heller (verzerrt) -> bei dir auch verzerrt "
                       f"und +{o['ballern_db']:.1f} dB")
            else:
                status(f"      Regel Hooks: im Original {'sauber' if hell <= 1 else 'heller, aber Song nicht laut'} "
                       f"({hell:+.1f} dB) -> keine Verzerrung")
        else:
            status("      Regel Hooks: keine sich wiederholende Hook-Silbe gefunden")
    if o.get("klarer_mix"):
        o["autotune_tempo_ms"] = max(22, o["autotune_tempo_ms"])
        o["lufs_max"] = -10
        return
    o["lufs_max"] = max(o["lufs_max"], -6)
    if laut:
        o["master_saettigung"] = True
    status(f"      Regel Lautheit: Original {lufs_orig:.1f} LUFS"
           f"{' -> laut, mit Sättigung' if o['master_saettigung'] else ''}")
    if o["autotune_tempo_ms"] <= 12 and o["autotune_staerke"] > 0:
        o["delay"] = max(o["delay"], 0.25)
        o["hall"] = max(o["hall"], 1.2)
    o["abschnitt_klang"] = max(o["abschnitt_klang"], 1.0)


def autotune_natural(f0, voiced, hop_s, scale_pcs, strength, smooth_ms, tuning=0.0):
    """Natürliches Tuning: nur gehaltene, gesungene Töne werden als Ganzes auf die Note geschoben.
    Vibrato, Gleiten und Betonung bleiben erhalten; Rap/Sprechen (instabile Tonhöhe) bleibt unberührt."""
    midi = np.where(voiced, 69 + 12 * np.log2(np.maximum(f0, 1) / 440) - tuning / 100, 0)
    allowed = np.zeros(12, bool)
    allowed[scale_pcs] = True
    corr = np.zeros(len(f0))

    def nearest(m):
        base = int(np.round(m))
        return min((c for c in range(base - 2, base + 3) if allowed[c % 12]), key=lambda c: abs(c - m))

    for s, e in voiced_runs(voiced):
        m = midi[s:e]
        ms = signal.medfilt(m, 5) if len(m) >= 5 else m
        # in Töne zerlegen: neuer Ton, wenn die Tonhöhe deutlich springt
        bounds = [0]
        for j in range(1, len(ms)):
            if abs(ms[j] - np.median(ms[bounds[-1]:j])) > 0.7:
                bounds.append(j)
        bounds.append(len(ms))
        for a, b in zip(bounds[:-1], bounds[1:]):
            if b - a < 12:                          # kürzer als 120 ms -> gesprochen/Übergang
                continue
            seg = ms[a:b]
            med = float(np.median(seg))
            if np.percentile(np.abs(seg - med), 80) > 0.45:  # wackelt zu sehr -> kein gehaltener Ton
                continue
            off = nearest(med) - med
            if abs(off) < 0.1:                       # unter 10 Cent daneben -> nicht anfassen
                continue
            corr[s + a:s + b] = off * strength
    if smooth_ms > 0:  # weiche Übergänge
        alpha = np.exp(-hop_s / (smooth_ms / 1000))
        corr = signal.lfilter([1 - alpha], [1, -alpha], corr)
        corr = signal.lfilter([1 - alpha], [1, -alpha], corr[::-1])[::-1]
    corr = np.where(voiced, corr, 0)
    return 2 ** (corr / 12), corr, np.zeros(len(f0), bool)


def bracket_ranges():
    """Zeitbereiche der Zeilen in (Klammern) aus dem Dub-Studio-Projekt. Gibt (Bereiche, Zeilen ohne Timing)."""
    path = os.path.join(BASE, "dub_projekt.json")
    if not os.path.exists(path):
        return [], []
    with open(path, encoding="utf-8") as f:
        lines = json.load(f).get("lines", [])
    ranges, missing, inside = [], [], False
    for i, ln in enumerate(lines):
        t = ln["text"].strip()
        is_br = inside or t.startswith("(")
        if t.startswith("("):
            inside = True
        if ")" in t:
            inside = False
        if not is_br:
            continue
        if ln.get("start") is None:
            missing.append(i + 1)
            continue
        nxt = next((l2["start"] for l2 in lines[i + 1:] if l2.get("start") is not None), None)
        end = ln.get("end") or ln["start"]
        t1 = max(end, nxt - 0.05 if nxt is not None else end + 2.0)
        ranges.append((ln["start"] - 0.2, min(t1, ln["start"] + 8.0) + 0.1))
    return ranges, missing


def psola(x, f0, voiced, ratios, hop_s, formant=1.0):
    """Use the same pitch marks and overlap transitions as the stereo editor."""
    return apply_contour(x[:, None], f0, voiced, ratios, round(hop_s * SR), formant)[:, 0]


# ----------------------------------------------------------------- Klang
def align_phrases(user, ref, max_ms=250, min_corr=0.4):
    """Jede Phrase (Abschnitt zwischen Pausen) zeitlich an die Originalstimme anlegen – nur wenn der
    Rhythmus eindeutig übereinstimmt. Gibt (Audio, Liste der Verschiebungen) zurück."""
    hop = 441  # 10 ms
    bp = signal.butter(2, [200, 4000], "bandpass", fs=SR, output="sos")

    def onset(x):
        e = np.log(frame_rms(signal.sosfilt(bp, x), hop) + 1e-5)
        return uniform_filter1d(np.maximum(np.diff(e, prepend=e[0]), 0), 3)
    ou, orf = onset(user), onset(ref)
    env = 20 * np.log10(frame_rms(user, hop))
    loud = env[env > -90]
    if len(loud) == 0:
        return user, []
    act = env > np.percentile(loud, 95) - 30
    # Never split a sustained vowel. Short syllables also reserve their space.
    phrases = voiced_runs(maximum_filter1d(act.astype(float), 15, mode="constant") > 0)
    out = user.copy()
    fade = int(0.015 * SR)
    shifts = []
    maxl = max_ms // 10
    for k, (s, e) in enumerate(phrases):
        if e - s < 60 or s == 0 or e == len(env):
            continue
        a = ou[s:e]
        best_c, best_l = -1.0, 0
        for lag in range(-maxl, maxl + 1):
            if s + lag < 0 or e + lag > len(orf):
                continue
            b = orf[s + lag:e + lag]
            if b.std() == 0 or a.std() == 0:
                continue
            c = np.corrcoef(a, b)[0, 1]
            if c > best_c:
                best_c, best_l = c, lag
        b0 = orf[s:e]
        c0 = np.corrcoef(a, b0)[0, 1] if b0.std() > 0 and a.std() > 0 else 0.0
        # nur verschieben, wenn eindeutig besser als vorher und nicht am Rand des Suchbereichs
        if best_c < min_corr or abs(best_l) < 2 or best_c - c0 < 0.08 or abs(best_l) >= maxl:
            continue
        # Share the silence between adjacent phrases, even if both move.
        left = (phrases[k - 1][1] + s) // 2 if k else 0
        right = (e + phrases[k + 1][0]) // 2 if k + 1 < len(phrases) else len(env)
        if s + best_l < left or e + best_l > right:
            continue
        lo, hi = s * hop, e * hop
        w = np.ones(hi - lo, np.float32)
        f = min(fade, (hi - lo) // 4)
        w[:f], w[-f:] = np.linspace(0, 1, f), np.linspace(1, 0, f)
        piece = user[lo:hi] * w
        out[lo:hi] -= piece
        sh = best_l * hop
        a2, b2 = max(lo + sh, 0), min(hi + sh, len(out))
        out[a2:b2] += piece[a2 - (lo + sh):b2 - (lo + sh)]
        shifts.append((s / 100, best_l * 10, best_c))
    return out, shifts


def track_offset(user, ref, max_ms=400):
    """Liegt eine ganze Spur gleichmäßig zu früh/zu spät? Rhythmus-Vergleich über die ganze Spur.
    Gibt (Verschiebung in s, Übereinstimmung) zurück; 0, wenn nicht eindeutig."""
    hop = 441
    bp = signal.butter(2, [200, 4000], "bandpass", fs=SR, output="sos")

    def onset(x):
        e = np.log(frame_rms(signal.sosfilt(bp, x), hop) + 1e-5)
        return uniform_filter1d(np.maximum(np.diff(e, prepend=e[0]), 0), 3)
    ou, orf = onset(user), onset(ref)
    env = 20 * np.log10(frame_rms(user, hop))
    loud = env[env > -90]
    if len(loud) == 0:
        return 0.0, 0.0
    act = uniform_filter1d((env > np.percentile(loud, 95) - 30).astype(float), 15) > 0.02
    idx = np.nonzero(act)[0]
    maxl = max_ms // 10
    idx = idx[(idx >= maxl) & (idx < len(orf) - maxl)]
    if len(idx) < 200:
        return 0.0, 0.0
    a = ou[idx]
    if a.std() < 1e-8:
        return 0.0, 0.0
    cs = np.zeros(2 * maxl + 1)
    for i, lag in enumerate(range(-maxl, maxl + 1)):
        target = orf[idx + lag]
        if target.std() >= 1e-8:
            cs[i] = np.corrcoef(a, target)[0, 1]
    k = int(np.argmax(cs))
    lag = k - maxl
    if abs(lag) < 2 or abs(lag) >= maxl or cs[k] - cs[maxl] < 0.05 or cs[k] < 0.3:
        return 0.0, float(cs[k])
    # Leave an active first/last syllable intact when shifting a full track.
    edge = act[-lag:] if lag > 0 else act[:-lag]
    if edge.any():
        return 0.0, float(cs[k])
    return lag * hop / SR, float(cs[k])


def match_width(bus, ref2):
    """Stereo-Breite der Stimme höchstens so breit wie im Original."""
    mid, side = bus.mean(axis=1), (bus[:, 0] - bus[:, 1]) / 2
    rm, rs = ref2.mean(axis=1), (ref2[:, 0] - ref2[:, 1]) / 2
    target = np.sqrt(np.sum(rs.astype(np.float64) ** 2) / (np.sum(rm.astype(np.float64) ** 2) + 1e-12))
    cur = np.sqrt(np.sum(side.astype(np.float64) ** 2) / (np.sum(mid.astype(np.float64) ** 2) + 1e-12))
    if cur > target:
        side = side * (target / cur)
    return np.stack([mid + side, mid - side], axis=1).astype(np.float32), 20 * np.log10(max(target, 1e-6))


def gate(x, floor_db=-26):
    """Pausen leiser machen (Raumrauschen, Kabelbrummen, leise Geräusche)."""
    energy = uniform_filter1d(x.astype(np.float64) ** 2, int(0.02 * SR))
    env = np.sqrt(np.maximum(energy, 0) + 1e-12)
    loud = env[env > 1e-5]
    if len(loud) == 0:
        return x
    # A continuous take may have no noise-only frames. Keep the gate well
    # below normal syllable level and use a soft 12 dB transition.
    low, high = np.percentile(loud, [10, 95])
    thr = np.clip(low * db(12), high * db(-45), high * db(-30))
    opening = np.clip((20 * np.log10(env / thr) + 6) / 12, 0, 1)
    g = db(floor_db * (1 - opening))
    g = maximum_filter1d(g, int(0.15 * SR))           # offen halten (Release / Hold)
    g = uniform_filter1d(g, int(0.02 * SR))           # weich
    return (x * g).astype(np.float32)


def spectrum_db(x):
    f, _, Z = signal.stft(x.astype(np.float32), SR, nperseg=4096, noverlap=2048)
    P = np.abs(Z) ** 2
    e = P.sum(axis=0)
    active = e > np.percentile(e, 95) * 10 ** (-30 / 10)
    return f, 10 * np.log10(P[:, active].mean(axis=1) + 1e-14)


def match_eq(user, ref, amount):
    """Klangfarbe der Stimme an die Originalstimme angleichen (geglättet, max. ±8 dB)."""
    if amount <= 0:
        return user
    f, u = spectrum_db(user)
    _, r = spectrum_db(ref)
    grid = np.geomspace(50, 16000, 150)
    def smooth(s):  # 1/6-Oktave glätten; zu schmale Bänder -> interpolieren
        res = []
        for g in grid:
            band = s[(f >= g / 2 ** (1 / 12)) & (f <= g * 2 ** (1 / 12))]
            res.append(band.mean() if len(band) else np.interp(g, f, s))
        return np.array(res)
    diff = smooth(r) - smooth(u)
    diff -= np.median(diff[(grid > 500) & (grid < 3000)])
    diff = np.clip(np.nan_to_num(diff), -10, 10) * amount
    freqs = np.concatenate([[0], grid, [SR / 2]]) / (SR / 2)
    gains = db(np.concatenate([[diff[0]], diff, [diff[-1]]]))
    fir = signal.firwin2(2047, freqs, gains)
    return signal.oaconvolve(user, fir, mode="same").astype(np.float32)


def wiederhol_stellen(ref, min_treffer=4):
    """Stellen finden, an denen die häufigste Silbe des Songs gesungen wird (z.B. "FE!N FE!N FE!N").
    Gibt Zeitbereiche [(t0, t1), ...] in Sekunden zurück."""
    from scipy.fft import dct
    hop, nfft = 441, 2048
    f, _, Z = signal.stft(ref.astype(np.float32), SR, nperseg=nfft, noverlap=nfft - hop)
    P = np.abs(Z) ** 2
    mel = lambda x: 2595 * np.log10(1 + x / 700)  # noqa: E731
    imel = lambda m: 700 * (10 ** (m / 2595) - 1)  # noqa: E731
    pts = imel(np.linspace(mel(80), mel(8000), 42))
    fb = np.array([np.clip(np.minimum((f - l) / (c - l), (r - f) / (r - c)), 0, None)
                   for l, c, r in zip(pts[:-2], pts[1:-1], pts[2:])])
    C = dct(np.log(fb @ P + 1e-10), axis=0, norm="ortho")[1:14]
    e = uniform_filter1d(10 * np.log10(P[(f > 200) & (f < 4000)].sum(0) + 1e-12), 3)
    on = uniform_filter1d(np.maximum(np.diff(e, prepend=e[0]), 0), 3)
    thr = np.percentile(e, 95) - 25
    peaks, _ = signal.find_peaks(on, height=np.percentile(on, 85), distance=12)
    peaks = [q for q in peaks if e[min(q + 5, len(e) - 1)] > thr]
    segs = []
    for i, q in enumerate(peaks):
        r_ = min(peaks[i + 1] if i + 1 < len(peaks) else q + 40, q + 40)
        if r_ - q >= 8:
            segs.append((q, r_))
    if len(segs) < 30:
        return []
    feats = np.array([np.concatenate([C[:, a:a + 8].mean(1), C[:, a + 8:b].mean(1)]) for a, b in segs])
    feats = (feats - feats.mean(0)) / (feats.std(0) + 1e-9)
    from scipy.spatial.distance import cdist
    D = cdist(feats, feats)
    dk = np.sort(D, 1)[:, 10]
    c = int(np.argmin(dk))
    mem = D[c] < max(np.percentile(D[c], 12), dk[c] * 1.3)
    zonen = []
    for (a, b), m in zip(segs, mem):
        if not m:
            continue
        t0, t1 = a * hop / SR, b * hop / SR
        if zonen and t0 - zonen[-1][1] < 3:
            zonen[-1][1], zonen[-1][2] = t1, zonen[-1][2] + 1
        else:
            zonen.append([t0, t1, 1])
    return [(max(0, a - 0.3), b + 0.3) for a, b, k in zonen if k >= min_treffer]


def zerren(x, drive_db, voll=False):
    """Übersteuerung wie ein angezerrter Vorverstärker (4x Oversampling, leicht unsymmetrisch).
    voll=True: ganzes Frequenzband wird gezerrt (fetter, weniger blechern)."""
    if drive_db <= 0:
        return x
    up = signal.resample_poly(x, 4, 1)
    act = np.abs(up) > 1e-4
    rms = np.sqrt(np.mean(up[act] ** 2)) if act.any() else 1.0
    hp = signal.butter(1, 300, "highpass", fs=4 * SR, output="sos")
    drive_in = up if voll else signal.sosfilt(hp, up) * 0.6 + up * 0.4  # Mitten zerren mehr als der Bass
    g = db(drive_db) * 0.25 / max(rms, 1e-6)
    y = np.tanh(g * drive_in + 0.2) - np.tanh(0.2)
    lp = signal.butter(2, 13000, "lowpass", fs=4 * SR, output="sos")
    y = signal.resample_poly(signal.sosfilt(lp, y), 1, 4)[:len(x)].astype(np.float32)
    ya = np.abs(y) > 1e-5
    if ya.any():
        y *= rms / np.sqrt(np.mean(y[ya] ** 2))
    return y


def hf_db(x):
    """Helligkeit: Energie 3-10 kHz gegenüber 300-3000 Hz (dB), nur laute Stellen."""
    f, _, Z = signal.stft(x.astype(np.float32), SR, nperseg=2048, noverlap=1024)
    P = np.abs(Z) ** 2
    e = P.sum(0)
    m = e > np.percentile(e, 50)
    P = P[:, m]
    return 10 * np.log10(P[(f > 3000) & (f < 10000)].sum() / (P[(f > 300) & (f < 3000)].sum() + 1e-15) + 1e-15)


def zerr_abschnitte(dry, ref, zonen, staerke=1.0, drive_fest=None):
    """Stimme in den Zonen übersteuern. Stärke automatisch so, dass die Obertöne (Helligkeit)
    in den Zonen wie im Original sind. Gibt (Audio, Drive in dB, Helligkeit vorher/nachher/Original)."""
    mask = np.zeros(len(dry), np.float32)
    for t0, t1 in zonen:
        mask[int(t0 * SR):int(t1 * SR)] = 1
    if not mask.any() or staerke <= 0:
        return dry, 0.0, None
    sel = mask > 0
    ziel, vorher = hf_db(ref[:len(dry)][sel]), hf_db(dry[sel])
    best, best_d, best_h = None, 0.0, vorher
    for d in ((drive_fest,) if drive_fest else (6, 10, 14, 18, 22, 26)):
        z = zerren(dry, d)
        h = hf_db(z[sel])
        if best is None or abs(h - ziel) < abs(best_h - ziel):
            best, best_d, best_h = z, d, h
    d = best_d * staerke
    z = zerren(dry, d) if staerke != 1 else best
    w = uniform_filter1d(mask, int(0.04 * SR))  # 40 ms weich überblenden
    return (dry * (1 - w) + z * w).astype(np.float32), d, (vorher, best_h, ziel)


def zonen_maske_frames(n, zonen, hop_s=0.01):
    m = np.zeros(n, bool)
    for t0, t1 in zonen:
        m[int(t0 / hop_s):int(t1 / hop_s)] = True
    return m


def melodie_in_zonen(rf0, rap, rvoiced, tuning, zonen, n, luecke=40):
    """Melodie der Originalstimme (MIDI, auf die Stimmung umgerechnet) nur in den Zonen, NaN sonst.
    Unsichere Stellen werden mit dem nächsten sicheren Ton (max. 400 ms entfernt) gefüllt."""
    stable = rvoiced & (rap < 0.3)
    rm = signal.medfilt(np.where(stable, 69 + 12 * np.log2(np.maximum(rf0, 1) / 440), 0), 9)
    rm = np.where(stable & (rm > 0), rm - tuning / 100, np.nan)
    ok = np.nonzero(~np.isnan(rm))[0]
    if len(ok):
        idx = np.arange(len(rm))
        pos = np.clip(np.searchsorted(ok, idx), 1, len(ok) - 1) if len(ok) > 1 else np.zeros(len(rm), int)
        links, rechts = ok[np.maximum(pos - 1, 0)], ok[pos]
        naechst = np.where(np.abs(idx - links) <= np.abs(rechts - idx), links, rechts)
        fuell = np.abs(naechst - idx) <= luecke
        rm = np.where(np.isnan(rm) & fuell, rm[naechst], rm)
    out = np.full(n, np.nan)
    m = zonen_maske_frames(n, zonen)[:len(rm)]
    out[:len(rm)][m] = rm[m]
    return out


def ref_noten(rf0, rap, rvoiced, tuning, zonen):
    """Noten der Originalstimme in den Zonen als Ereignisse [(start, ende, midi)] (Frames à 10 ms).
    Nur sicher erkannte, stabile Töne."""
    rm = np.where(rvoiced & (rap < 0.3), 69 + 12 * np.log2(np.maximum(rf0, 1) / 440) - tuning / 100, np.nan)
    rm[~zonen_maske_frames(len(rm), zonen)] = np.nan
    ev, cur = [], None
    for i, v in enumerate(rm):
        if np.isnan(v):
            if cur and i - cur[1] > 5:
                ev.append(cur)
                cur = None
            continue
        if cur and abs(v - np.median(cur[2])) < 0.6 and i - cur[1] <= 5:
            cur[1] = i
            cur[2].append(v)
        else:
            if cur:
                ev.append(cur)
            cur = [i, i, [v]]
    if cur:
        ev.append(cur)
    return [(a, b + 1, float(np.median(v))) for a, b, v in ev if len(v) >= 3]


def melodie_silben(f0, voiced, noten, zonen):
    """Use only stable reference notes that overlap an actual sung passage."""
    target = np.full(len(f0), np.nan)
    in_hook = zonen_maske_frames(len(f0), zonen)
    for start, stop, note in noten:
        if stop - start >= 5:
            target[start:stop] = note
    target[~(in_hook & voiced)] = np.nan
    for start, stop in voiced_runs(np.isfinite(target)):
        if stop - start < 4:
            target[start:stop] = np.nan
    return target


def brumm_entfernen(x, min_db=10.0):
    """Netzbrummen (Vielfache von 50 bzw. 60 Hz) in den Pausen erkennen und sehr schmal herausfiltern.
    Gibt (Audio, Liste der entfernten Frequenzen) zurück."""
    e = 20 * np.log10(frame_rms(x, 441) + 1e-9)
    lebt = e > e.max() - 90
    if lebt.sum() < 100:
        return x, []
    ruhig = np.nonzero(lebt & (e < np.percentile(e[lebt], 30)))[0]
    idx = (ruhig[:, None] * 441 + np.arange(441)[None]).ravel()
    seg = x[idx[idx < len(x)]]
    if len(seg) < 32768:
        return x, []
    f, P = signal.welch(seg, SR, nperseg=32768)
    Pd = 10 * np.log10(P + 1e-20)
    weg = []
    for netz in (50, 60):
        for k in range(1, 9):
            hz = netz * k
            i = int(np.argmin(np.abs(f - hz)))
            if Pd[i - 3:i + 4].max() - np.median(Pd[i - 30:i + 30]) > min_db:
                weg.append(hz)
    y = x.astype(np.float64)
    for hz in weg:
        b_, a_ = signal.iirnotch(hz, 35, SR)
        y = signal.filtfilt(b_, a_, y)
    return y.astype(np.float32), weg


def entrauschen_spektral(x, max_db=12.0):
    """Rauschen der Aufnahme (Mikro/Vorverstärker) überall entfernen, auch unter dem Gesang.
    Das Rauschprofil wird aus den leisesten Stellen gelernt; gemäßigt (max. 12 dB), weich geglättet,
    damit keine metallischen Artefakte entstehen. Gibt (Audio, Rauschabstand vorher in dB) zurück."""
    nps, hop = 2048, 512
    f, _, Z = signal.stft(x.astype(np.float32), SR, nperseg=nps, noverlap=nps - hop)
    P = np.abs(Z) ** 2
    e = P.sum(0)
    lebt = e > (np.max(e) * 1e-9 if e.max() > 0 else 1)  # digitale Stille (zwischen Clips) ignorieren
    pos = e[lebt]
    if len(pos) < 50:
        return x, 0.0
    ruhig = lebt & (e <= np.percentile(pos, 20))
    N = np.median(P[:, ruhig], axis=1, keepdims=True) * 2.5 + 1e-20
    G = np.maximum(1 - N / np.maximum(P, 1e-20), 0) ** 0.5           # Wiener (Amplitude)
    G = uniform_filter1d(uniform_filter1d(G, 3, axis=1), 5, axis=0)  # glätten: kein "Blubbern"
    G = np.maximum(G, db(-max_db))
    _, y = signal.istft(Z * G, SR, nperseg=nps, noverlap=nps - hop)
    y = np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)].astype(np.float32)
    snr = 10 * np.log10(np.percentile(pos, 95) / (np.median(pos[pos <= np.percentile(pos, 12)]) + 1e-20))
    return y, float(snr)


def klar_machen(x, zonen, luecke_db=-6, zwischen_db=-6):
    """Für gesungene Stellen ohne Zischlaute (z.B. "La La La"): in den Zonen alles, was kein Ton ist
    (Atem, Luft, Rauschen zwischen den Silben), absenken und in den Tönen das Rauschen zwischen den
    Obertönen (ab 1 kHz) leicht reduzieren. Macht nichts lauter."""
    f0, ap, v, hop_s = yin(x)
    n = len(f0)
    zm = zonen_maske_frames(n, zonen)
    if not zm.any():
        return x, 0.0
    # Ton-Maske: Ton (mit 100 ms Vorlauf für Anlaute wie "L", 30 ms Ausklang) ODER laut genug
    # (höchstens 20 dB leiser als die lauteste Stelle der letzten/nächsten 0,3 s)
    vv = v.astype(np.uint8)
    vor = np.concatenate([vv[10:], np.zeros(10, np.uint8)])  # 100 ms nach vorne verschoben
    ton = maximum_filter1d(np.maximum(vv, maximum_filter1d(vor, 11)), 7).astype(float)
    e = 20 * np.log10(frame_rms(x, int(hop_s * SR)) + 1e-9)
    e = np.pad(e, (0, max(0, n - len(e))), constant_values=-200)[:n]
    laut = e > maximum_filter1d(e, 61) - 20
    ton = np.maximum(ton, laut.astype(float))
    g_frame = np.where(zm, np.where(ton > 0, 1.0, db(luecke_db)), 1.0)
    g = np.interp(np.arange(len(x)) / SR, np.arange(n) * hop_s, uniform_filter1d(g_frame, 2))
    g = uniform_filter1d(g, int(0.01 * SR))
    y = x * g
    # Obertöne betonen: Rauschen zwischen den Obertönen in stimmhaften Zonen-Frames absenken
    nps, hop = 2048, int(hop_s * SR)
    f, _, Z = signal.stft(y, SR, nperseg=nps, noverlap=nps - hop)
    m = min(Z.shape[1], n)
    floor = db(zwischen_db)
    hi = f > 1000
    for i in np.nonzero(zm[:m] & v[:m])[0]:
        k = f[hi] / f0[i]
        dist = np.abs(k - np.round(k))
        Z[hi, i] *= floor + (1 - floor) * np.exp(-(dist / 0.12) ** 2)
    _, y2 = signal.istft(Z, SR, nperseg=nps, noverlap=nps - hop)
    y2 = np.pad(y2, (0, max(0, len(x) - len(y2))))[:len(x)].astype(np.float32)
    # außerhalb der Zonen exakt das Original behalten
    w = zonen_maske(len(x), zonen, 0.03)
    out = (x * (1 - w) + y2 * w).astype(np.float32)
    return out, float(np.mean(ton[zm] == 0) * 100)


def zonen_maske(n, zonen, fade_s=0.06):
    m = np.zeros(n, np.float32)
    for t0, t1 in zonen:
        m[int(t0 * SR):int(t1 * SR)] = 1
    return uniform_filter1d(m, max(1, int(fade_s * SR)))


def fett(x, tmpdir):
    """Stimme fett und druckvoll machen (für Hooks, die "ballern" sollen) – ohne Blech/Verzerrung:
    Tiefmitten rauf, harte Höhen leicht runter, warme Sättigung + parallele Kompression."""
    act = np.abs(x) > 1e-4
    if not act.any():
        return x
    rms = np.sqrt(np.mean(x[act] ** 2))
    p = write_tmp(x, tmpdir, "fett_in.wav")
    ffmpeg(["-i", p, "-af", "equalizer=f=200:t=q:w=0.8:g=3.5,equalizer=f=4000:t=q:w=1.2:g=-2.5,"
            "equalizer=f=9000:t=q:w=1:g=-1.5", "-c:a", "pcm_f32le", os.path.join(tmpdir, "fett_eq.wav")])
    eq = read_back(os.path.join(tmpdir, "fett_eq.wav"))[:len(x)]
    eq = np.pad(eq, (0, len(x) - len(eq)))
    # warme Sättigung (ganzes Band, sanft), nur zu einem Teil beigemischt
    g = 0.5 / max(np.sqrt(np.mean(eq[act] ** 2)), 1e-6)
    warm = np.tanh(eq * g) / g
    # parallele Kompression: stark gequetschte Kopie drunter = Wucht
    p = write_tmp(eq, tmpdir, "fett_eq2.wav")
    ffmpeg(["-i", p, "-af", "acompressor=threshold=0.03:ratio=10:attack=2:release=80:knee=2:makeup=4",
            "-c:a", "pcm_f32le", os.path.join(tmpdir, "fett_pc.wav")])
    pc = read_back(os.path.join(tmpdir, "fett_pc.wav"))[:len(x)]
    pc = np.pad(pc, (0, len(x) - len(pc)))
    pa = np.abs(pc) > 1e-5
    pc *= np.sqrt(np.mean(eq[act] ** 2)) / max(np.sqrt(np.mean(pc[pa] ** 2)), 1e-6) if pa.any() else 0
    y = 0.55 * eq + 0.25 * warm + 0.45 * pc
    ya = np.abs(y) > 1e-5
    y *= rms / max(np.sqrt(np.mean(y[ya] ** 2)), 1e-6)
    return y.astype(np.float32)


def blech_db(x):
    """Verhältnis Präsenz/Blech (2,5-6 kHz) zu Tiefmitten (150-400 Hz) in dB."""
    f, P = signal.welch(x, SR, nperseg=4096)
    return 10 * np.log10(P[(f > 2500) & (f < 6000)].sum() / (P[(f > 150) & (f < 400)].sum() + 1e-15) + 1e-15)


def hell_anpassen(x, delta_db):
    """Höhen ab ca. 2 kHz um delta_db anheben/absenken (weicher Übergang ab 700 Hz)."""
    if abs(delta_db) < 0.3:
        return x
    g = db(delta_db)
    fir = signal.firwin2(1023, [0, 700 / (SR / 2), 2500 / (SR / 2), 1], [1, 1, g, g])
    return signal.oaconvolve(x, fir, mode="same").astype(np.float32)


def abschnitt_eq(user, ref, amount, fenster_s=8.0, schritt_s=2.0, max_db=6.0):
    """Klang abschnittsweise ans Original angleichen (das Original klingt in jedem Teil anders).
    Gleicht nur die Klangfarbe an, nicht die Lautstärke."""
    if amount <= 0:
        return user
    nps, hop = 4096, 1024
    f, _, U = signal.stft(user.astype(np.float32), SR, nperseg=nps, noverlap=nps - hop)
    _, _, R = signal.stft(ref[:len(user)].astype(np.float32), SR, nperseg=nps, noverlap=nps - hop)
    n = min(U.shape[1], R.shape[1])
    Pu, Pr = np.abs(U[:, :n]) ** 2, np.abs(R[:, :n]) ** 2
    edges = np.geomspace(80, 14000, 22)
    centers = np.sqrt(edges[:-1] * edges[1:])
    bands = [(f >= a) & (f < b) for a, b in zip(edges[:-1], edges[1:])]
    Bu = np.array([Pu[b].sum(0) for b in bands])
    Br = np.array([Pr[b].sum(0) for b in bands])
    eu, er = Bu.sum(0), Br.sum(0)
    au = eu > np.percentile(eu[eu > 0], 95) * 10 ** (-3) if (eu > 0).any() else eu > 0
    ar = er > np.percentile(er[er > 0], 95) * 10 ** (-3) if (er > 0).any() else er > 0
    both = au & ar
    fps = SR / hop
    mitten = np.arange(0, n, int(schritt_s * fps))
    half = int(fenster_s * fps / 2)
    curves = []
    mid = (centers > 500) & (centers < 3000)
    for c in mitten:
        sl = slice(max(0, c - half), min(n, c + half))
        m = both[sl]
        if m.sum() < fps * 1.5:
            curves.append(np.zeros(len(centers)))
            continue
        d = 10 * np.log10(Br[:, sl][:, m].mean(1) + 1e-15) - 10 * np.log10(Bu[:, sl][:, m].mean(1) + 1e-15)
        d -= np.median(d[mid])
        d = np.convolve(np.pad(d, 1, mode="edge"), [0.25, 0.5, 0.25], "valid")
        curves.append(np.clip(d, -max_db, max_db) * amount)
    curves = np.array(curves)
    frames = np.arange(n)
    G = np.array([np.interp(frames, mitten, curves[:, k]) for k in range(len(centers))])  # Bänder x Frames
    G = uniform_filter1d(G, int(fps), axis=1)
    logf = np.log(np.maximum(f, 20))
    Gf = np.array([np.interp(logf, np.log(centers), G[:, t]) for t in range(n)]).T
    U2 = U[:, :n] * db(Gf)
    _, y = signal.istft(U2, SR, nperseg=nps, noverlap=nps - hop)
    y = np.pad(y, (0, max(0, len(user) - len(y))))[:len(user)]
    return y.astype(np.float32)


def doubler(v, amount):
    if amount <= 0:
        return np.zeros((len(v), 2), np.float32)
    n = len(v)
    idx = np.arange(n, dtype=np.float64)
    t = idx / SR
    hp = signal.butter(2, 300, "hp", fs=SR, output="sos")
    vv = signal.sosfilt(hp, v)
    out = np.zeros((n, 2), np.float32)
    for ch, (d0, depth, rate, ph) in enumerate([(0.013, 0.0015, 0.31, 0.0), (0.019, 0.0017, 0.23, 1.3)]):
        d = (d0 + depth * np.sin(2 * np.pi * rate * t + ph)) * SR
        out[:, ch] = np.interp(idx - d, idx, vv, left=0) * db(-15) * amount
    return out


def reverb(v, amount, decay=1.7, predelay=0.025):
    if amount <= 0:
        return np.zeros((len(v), 2), np.float32)
    rng = np.random.default_rng(7)
    n = int(decay * 1.3 * SR)
    env = np.exp(-6.91 * np.arange(n) / SR / decay)
    bp = signal.butter(2, [250, 6500], "bandpass", fs=SR, output="sos")
    out = np.zeros((len(v), 2), np.float32)
    for ch in range(2):
        ir = signal.sosfilt(bp, rng.standard_normal(n) * env)
        ir = np.concatenate([np.zeros(int(predelay * SR)), ir])
        ir /= np.sqrt(np.sum(ir ** 2))
        out[:, ch] = signal.oaconvolve(v, ir.astype(np.float32))[:len(v)] * db(-16) * amount
    return out


def delay(v, amount, bpm):
    if amount <= 0:
        return np.zeros((len(v), 2), np.float32)
    d = int(round(60 / bpm / 2 * SR))  # Achtelnote
    bp = signal.butter(2, [400, 5000], "bandpass", fs=SR, output="sos")
    src = signal.sosfilt(bp, v).astype(np.float32) * db(-21) * amount
    out = np.zeros((len(v), 2), np.float32)
    for k in range(1, 6):  # Ping-Pong links/rechts
        sh = k * d
        if sh >= len(v):
            break
        out[sh:, (k - 1) % 2] += src[:-sh] * 0.45 ** (k - 1)
    return out


def k_weight(x):
    """K-Filter nach ITU BS.1770 (so misst auch LUFS) – bewertet Lautstärke wie das Ohr."""
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    A, w0 = 10 ** (G / 40), 2 * np.pi * f0 / SR
    al, cw, sa = np.sin(w0) / (2 * Q), np.cos(w0), np.sqrt(A)
    b = [A * ((A + 1) + (A - 1) * cw + 2 * sa * al), -2 * A * ((A - 1) + (A + 1) * cw),
         A * ((A + 1) + (A - 1) * cw - 2 * sa * al)]
    a = [(A + 1) - (A - 1) * cw + 2 * sa * al, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - 2 * sa * al]
    y = signal.lfilter(b, a, x)
    f0, Q = 38.13547087602444, 0.5003270373238773
    w0 = 2 * np.pi * f0 / SR
    al, cw = np.sin(w0) / (2 * Q), np.cos(w0)
    return signal.lfilter([(1 + cw) / 2, -(1 + cw), (1 + cw) / 2], [1 + al, -2 * cw, 1 - al], y)


def match_level(voc, ref, ride_amount):
    """Stimme genau so laut wie die Originalstimme – verglichen an den Stellen, wo beide singen.
    Gibt (Gain-Kurve pro Sample, mittlerer Gain dB, Anteil gemeinsamer Stellen) zurück, oder None."""
    hop = int(0.4 * SR)
    u = frame_rms(k_weight(voc), hop) ** 2
    r = frame_rms(k_weight(ref), hop) ** 2
    n = min(len(u), len(r))
    u, r = u[:n], r[:n]
    ua = u > np.percentile(u, 95) * 10 ** (-20 / 10)
    ra = r > np.percentile(r, 95) * 10 ** (-20 / 10)
    common = ua & ra
    if common.sum() < 5:
        return None
    g_db = 10 * np.log10(r[common].sum() / u[common].sum())
    d = np.where(common, 10 * np.log10(np.maximum(r,1e-14) / np.maximum(u, 1e-14)) - g_db, 0.0)
    w = common.astype(float)
    num, den = uniform_filter1d(d * w, 5), uniform_filter1d(w, 5)  # ~2 s glätten
    ride = np.clip(np.where(den > 0.2, num / np.maximum(den, 1e-9), 0), -6, 6) * ride_amount
    gain = g_db + ride
    # Phrase für Phrase nachkorrigieren (gleicht lautere/leisere Aufnahme-Teile aus)
    if ride_amount > 0:
        for s, e in voiced_runs(uniform_filter1d(ua.astype(float), 2) > 0.3):
            c = common[s:e]
            if c.sum() < 2:
                continue
            ua_ = u[s:e][c] * db(gain[s:e][c]) ** 2
            resid = 10 * np.log10(r[s:e][c].sum() / ua_.sum())
            gain[s:e] += np.clip(resid, -6, 6) * ride_amount
    # Gesamtpegel exakt auf das Original (Energie, nicht dB-Mittelwert)
    gain += 10 * np.log10(r[common].sum() / (u[common] * db(gain[common]) ** 2).sum())
    gain = uniform_filter1d(gain, 2)
    centers = (np.arange(n) + 0.5) * hop
    curve = db(np.interp(np.arange(len(voc)), centers, gain)).astype(np.float32)
    return curve, g_db, common.mean() / max(ua.mean(), 1e-9)


def estimate_formant_factor(user, ref):
    """Um welchen Faktor müssen die Formanten (Stimmfarbe) verschoben werden, damit sie zum Original passen?"""
    f, u = spectrum_db(user)
    _, r = spectrum_db(ref)
    grid = np.geomspace(250, 4000, 200)
    lg = np.log(grid)

    def prep(s, scale=1.0):
        v = uniform_filter1d(np.interp(np.log(grid / scale), np.log(f[1:]), s[1:]), 9)
        return v - np.polyval(np.polyfit(lg, v, 1), lg)  # Grundneigung raus, nur die Form zählt
    R = prep(r)
    scores = [(np.corrcoef(prep(u, a), R)[0, 1], a) for a in np.linspace(0.84, 1.10, 53)]
    base = np.corrcoef(prep(u), R)[0, 1]
    best, alpha = max(scores)
    return (alpha if best - base > 0.02 else 1.0), base, best


def active_ratio_db(voc, inst_mono):
    """Lautheitsverhältnis Stimme/Beat in den Stellen, wo gesungen wird."""
    hp = signal.butter(2, 120, "hp", fs=SR, output="sos")
    hop = int(0.4 * SR)
    rv = frame_rms(signal.sosfilt(hp, voc), hop)
    ri = frame_rms(signal.sosfilt(hp, inst_mono), hop)
    n = min(len(rv), len(ri))
    rv, ri = rv[:n], ri[:n]
    act = rv > np.percentile(rv, 95) * db(-25)
    return 20 * np.log10(np.sqrt(np.mean(rv[act] ** 2)) / np.sqrt(np.mean(ri[act] ** 2) + 1e-12))


# ----------------------------------------------------------------- Ablauf
def process(vocal_path, opts=None, extra_vocals=None, out_name=None, status=log,
            inst_path=None, voc_path=None, video=None, loud_ref=None, brackets=None, export_dir=None,
            output_path=None, progress=lambda value, text: None):
    """Erstellt den fertigen Song. extra_vocals: optional (n,2)-Array, wird unbearbeitet dazugemischt.
    inst_path/voc_path/video: Beat, Original-Gesang und Video des Referenz-Songs
    (ohne Angabe: die Dateien hier im Ordner). loud_ref: Datei, deren Lautheit das Ziel ist."""
    o = dict(EINSTELLUNGEN)
    o.update(opts or {})
    t_start = time.time()
    eigener_ordner = inst_path is None and voc_path is None
    if eigener_ordner:
        inst_path, voc_path, video = find_media("instrumental"), find_media("vocals"), find_video()
    if brackets is None:
        brackets = eigener_ordner  # Klammer-Timing aus dem Dub-Studio gilt nur für den Song hier im Ordner
    if not brackets:
        o["klammer_ohne_autotune"] = False
    if not inst_path or not voc_path:
        raise FileNotFoundError("Beat- oder Original-Gesang-Datei nicht gefunden.")
    out_dir = os.path.dirname(os.path.abspath(output_path)) if output_path else export_dir or EXPORT_DIR
    os.makedirs(out_dir, exist_ok=True)
    name = out_name

    progress(8, "Audio einlesen")
    status("1/8  Lade Dateien ...")
    inst = decode(inst_path, 2)
    inst_mono = inst.mean(axis=1)
    ref2 = decode(voc_path, 2)
    n = len(inst)
    ref2 = np.pad(ref2, ((0, max(0, n - len(ref2))), (0, 0)))[:n]
    ref = ref2.mean(axis=1)
    # Eine Stimmdatei oder mehrere Spuren: [{"pfad": ..., "autotune": True/False, "name": ...}, ...]
    spuren = vocal_path if isinstance(vocal_path, (list, tuple)) else [{"pfad": vocal_path, "autotune": True}]
    for sp in spuren:
        sp["audio"] = decode(sp["pfad"], 1)
        sp.setdefault("name", os.path.splitext(os.path.basename(sp["pfad"]))[0])
    viele = len(spuren) > 1
    if not name:
        name = os.path.splitext(os.path.basename(spuren[0]["pfad"]))[0] + "_FERTIG"

    if o["auto_ausrichten"]:
        progress(12, "Tonart und Melodie analysieren")
        status("2/8  Lege Stimme an den Song an ...")
        laenge = max(len(sp["audio"]) for sp in spuren)
        summe = sum(np.pad(sp["audio"], (0, laenge - len(sp["audio"]))) for sp in spuren)
        off, conf = align_offset(summe, ref)
        if abs(off) >= 0.02 and conf > 6:
            k = int(round(off * SR))
            for sp in spuren:
                u = sp["audio"]
                sp["audio"] = u[k:] if k > 0 else np.concatenate([np.zeros(-k, np.float32), u])
            status(f"      Stimme um {off:+.2f} s verschoben (Sicherheit {conf:.0f}).")
        elif abs(off) >= 0.02:
            status(f"      Verschiebung unsicher ({off:+.2f} s) – lasse die Stimme wie sie ist.")
        else:
            status("      Passt schon.")
    for sp in spuren:
        sp["audio"] = np.pad(sp["audio"], (0, max(0, n - len(sp["audio"]))))[:n].astype(np.float32)
    if all(np.abs(sp["audio"]).max() < 1e-4 for sp in spuren):
        raise ValueError("Die Stimmdatei ist stumm.")

    with tempfile.TemporaryDirectory() as tmp:
        rf0, rap, rvoiced, _ = yin(ref)
        if o["stimmung_cent"] is None:
            tuning, src = detect_tuning(rf0, rap, rvoiced, inst_mono)
            status(f"      Stimmung des Songs: {tuning:+.0f} Cent gegenüber A=440 (erkannt aus {src})")
        else:
            tuning = float(o["stimmung_cent"])
        if o["tonart"]:
            tonic, mode = parse_key(o["tonart"])
            status(f"      Tonart (vorgegeben): {NOTE_NAMES[tonic]}-{mode}")
        else:
            tonic, mode = detect_key(rf0, rap, rvoiced, inst_mono, tuning)
            status(f"      Tonart erkannt: {NOTE_NAMES[tonic]}-{mode}")
        scale = [(tonic + i) % 12 for i in (SCALE_MAJ if mode == "dur" else SCALE_MIN)]

        ref_src = loud_ref or video
        if not ref_src:  # Original = Beat + Gesang
            ref_src = write_tmp((inst + ref2).astype(np.float32), tmp, "orig.wav")
        lufs_orig = loudness(ref_src)
        if o["automatisch"]:
            status("      Messe das Original und stelle danach ein:")
            regeln_aus_original(o, ref, rf0, rap, rvoiced, tuning, lufs_orig, status)
        elif o["autotune_tempo_ms"] is None:
            o["autotune_tempo_ms"] = 32.0

        zonen_m, noten = [], []
        if o["melodie_stellen"]:
            zonen_m = wiederhol_stellen(ref) if o["melodie_stellen"] == "auto" else list(o["melodie_stellen"])
            if zonen_m:
                noten = ref_noten(rf0, rap, rvoiced, tuning, zonen_m)
                status("      Melodie wie im Original bei " + ", ".join(
                    f"{int(a // 60)}:{int(a % 60):02d}-{int(b // 60)}:{int(b % 60):02d}" for a, b in zonen_m) +
                    f" ({len(noten)} Original-Töne erkannt)")

        # Outside hooks, follow only stable notes from the matching passage.
        guide = None
        if o.get("klarer_mix"):
            whole = [(0, n/SR)]
            guide = np.full(len(rf0), np.nan)
            for a,b,note in ref_noten(rf0,rap,rvoiced,tuning,whole):
                if b-a >= 10:
                    guide[a:b] = note
            guide[~rvoiced | (rap > .12)] = np.nan

        dry = np.zeros(n, np.float32)
        wet = None
        # Mit den Lautstärkekurven aus Songstudio. Abgestimmt wird an der Stimme ohne Kurven,
        # sonst würde der Pegelabgleich sie wieder ausgleichen.
        kurven = any(sp.get("volume") is not None for sp in spuren)
        geformt, wet_geformt = np.zeros(n, np.float32), None
        spur_pegel = []  # (Hüllkurve, dB) für Spuren mit eigener Lautstärke
        for nr, sp in enumerate(spuren):
            user = sp["audio"]
            if np.abs(user).max() < 1e-4:
                continue
            if viele:
                status(f"   --- Spur {nr + 1}/{len(spuren)}: {sp['name']} "
                       f"({'mit' if sp.get('autotune', True) else 'ohne'} Autotune) ---")
            def stage(fraction, title):
                progress(round(24 + 52 * (nr + fraction) / len(spuren)), f"{title} · Spur {nr+1} von {len(spuren)}")
            stage(0, "Stimme bereinigen")
            status("3/8  Aufräumen (Rumpeln, Rauschen, Pausen) ...")
            p = write_tmp(user, tmp, "v0.wav")
            e_ = 20 * np.log10(frame_rms(user, 441))
            e_ = e_[e_ > -100]
            abstand = np.percentile(e_, 95) - np.percentile(e_, 8) if len(e_) else 0
            ffmpeg(["-i", p, "-af", "highpass=f=80:poles=2", "-c:a", "pcm_f32le", os.path.join(tmp, "v1.wav")])
            user = read_back(os.path.join(tmp, "v1.wav"))
            if o["entrauschen"] != "nie":
                user, brumm = brumm_entfernen(user)
                if brumm:
                    status(f"      Netzbrummen entfernt bei {', '.join(f'{h} Hz' for h in brumm)}")
                user, _ = entrauschen_spektral(user)
                status(f"      Mikrofon-Rauschen entfernt (Rauschprofil aus den Pausen gelernt, Rauschabstand vorher "
                       f"{abstand:.0f} dB)")
            user = gate(user)
            active = np.abs(user[np.abs(user) > 1e-4])
            if not active.size:
                continue
            user /= max(np.percentile(active, 99.5), 1e-4) / 0.5

            if o["timing_angleichen"]:
                off, c = track_offset(user, ref)
                if off:
                    k = int(round(off * SR))  # off > 0: Original kommt später -> Spur nach hinten
                    if k > 0:
                        user = np.concatenate([np.zeros(k, np.float32), user[:-k]])
                    else:
                        user = np.concatenate([user[-k:], np.zeros(-k, np.float32)])
                    status(f"      Ganze Spur {'zu früh' if off > 0 else 'zu spät'}: um {off * 1000:+.0f} ms verschoben")
                user, shifts = align_phrases(user, ref)
                if shifts:
                    status(f"      Timing: {len(shifts)} Phrasen an das Original angelegt: " +
                           ", ".join(f"{t:.0f}s {ms:+d}ms" for t, ms, c in shifts))
                else:
                    status("      Timing: keine eindeutige Abweichung gefunden, nichts verschoben.")

            stage(.22, "Tonhöhe korrigieren")
            status("4/8  Tonhöhe erkennen + Autotune ...")
            f0, ap, voiced, hop_s = yin(user)
            fmt = 1.0
            if o["drake_stimmfarbe"] > 0:
                alpha, c0, c1 = estimate_formant_factor(user, ref)
                fmt = float(alpha ** o["drake_stimmfarbe"])
                if fmt != 1.0:
                    status(f"      Stimmfarbe: Formanten x{fmt:.3f} ({'tiefer/voller' if fmt < 1 else 'heller'}), "
                           f"Ähnlichkeit zum Original {c0:.2f} -> {c1:.2f}")
                else:
                    status("      Stimmfarbe passt schon gut zum Original.")
            ratios, corr = np.ones(len(f0)), np.zeros(len(f0))
            strength = sp.get("strength", o["autotune_staerke"])
            tune = (strength > 0 or o["melodie_wie_original"]) and sp.get("autotune", True)
            if tune:
                ref_midi = None
                if zonen_m:
                    ref_midi = melodie_silben(f0, voiced, noten, zonen_m)
                if guide is not None:
                    own = 69 + 12*np.log2(np.maximum(f0,1)/440) - tuning/100
                    target = np.pad(guide, (0,max(0,len(f0)-len(guide))),constant_values=np.nan)[:len(f0)]
                    distance = np.abs((target-own+6)%12-6)
                    close = np.where(voiced & (distance<=1.5), target, np.nan)
                    ref_midi = close if ref_midi is None else np.where(np.isfinite(ref_midi),ref_midi,close)
                if o["melodie_wie_original"]:
                    # nur klare, gesungene Stellen des Originals als Melodie verwenden
                    stable = rvoiced & (rap < 0.12)
                    rm = signal.medfilt(np.where(stable, 69 + 12 * np.log2(np.maximum(rf0, 1) / 440), 0), 7)
                    ref_midi = np.where(stable & (rm > 0), rm - tuning / 100, np.nan)
                if o["autotune_art"] != "natuerlich" or o["melodie_wie_original"]:
                    tempo = sp.get("tempo_ms", o["autotune_tempo_ms"])  # eigene Geschwindigkeit pro Spur möglich
                    if "tempo_ms" not in sp and o.get("_tempo_frames") is not None:  # pro Abschnitt
                        tf = o["_tempo_frames"]
                        tempo = np.pad(tf, (0, max(0, len(f0) - len(tf))), mode="edge")[:len(f0)]
                    if sp.get("rap"):
                        tempo = np.maximum(tempo, 15.0)
                        status(f"      Rap-Spur: weicher korrigiert (mind. 15 ms)")
                    elif "tempo_ms" in sp:
                        status(f"      Autotune-Geschwindigkeit für diese Spur: {tempo:.0f} ms")
                    elif o["automatisch"] and np.min(tempo) < 15:
                        rs = rap_stellen(voiced, hop_s) & ~zonen_maske_frames(len(voiced), o.get("_hooks", []), hop_s)
                        if rs.any():  # Rap weicher nachziehen, sonst klingt er abgehackt
                            tempo = np.where(rs, np.maximum(tempo, 15.0), tempo)
                            status(f"      Regel Rap: {rs.sum() * hop_s:.0f} s gerappt erkannt -> dort weicher (15 ms)")
                    ratios, corr, melody = autotune_ratios(f0, voiced, hop_s, scale, strength,
                                                           tempo, ref_midi, tuning, ap)
                else:
                    ratios, corr, melody = autotune_natural(f0, voiced, hop_s, scale, o["autotune_staerke"],
                                                            min(o["autotune_tempo_ms"], 60), tuning)
                if o["klammer_ohne_autotune"]:
                    ranges, missing = bracket_ranges()
                    if ranges:
                        keep = np.zeros(len(corr))
                        times = np.arange(len(corr)) * hop_s
                        for t0, t1 in ranges:
                            keep[(times >= t0) & (times < t1)] = 1
                        keep = uniform_filter1d(keep, 5)  # weicher Übergang
                        corr *= 1 - keep
                        ratios = 2 ** (corr / 12)
                        status(f"      {len(ranges)} Klammer-Zeilen ohne Autotune")
                    if missing:
                        status(f"      Hinweis: Klammer-Zeilen {', '.join(map(str, missing))} haben noch kein "
                               f"Timing im Dub-Studio – dort würde Autotune wirken.")
            elif not sp.get("autotune", True):
                status("      Diese Spur bleibt ohne Autotune.")
            if tune or fmt != 1.0:
                user = psola(user, f0, voiced, ratios, hop_s, formant=fmt)
            if tune and voiced.any():
                touched = np.abs(corr) > 0.03
                if touched.any():
                    status(f"      {touched[voiced].mean() * 100:.0f}% der Töne korrigiert, "
                           f"im Schnitt um {np.mean(np.abs(corr[touched])) * 100:.0f} Cent")
                else:
                    status("      Alles schon sauber – nichts korrigiert.")
                if melody.any():
                    status(f"      Melodie wie im Original: {melody[voiced].mean() * 100:.0f}% deiner Töne, "
                           f"Tonlage im Schnitt {np.median(corr[melody]):+.1f} Halbtöne")

            stage(.78, "Klang abstimmen")
            status("5/8  Klang wie im Original + Kompressor ...")
            # Klang nur an den Stellen des Originals messen, die diese Spur singt (wichtig bei Gast-Spuren)
            pegel = maximum_filter1d(np.abs(user), int(0.5 * SR))
            ref_hier = ref * (uniform_filter1d((pegel > pegel.max() * 0.03).astype(np.float32), int(SR)) > 0.5)
            if np.abs(ref_hier).max() < 1e-4:
                ref_hier = ref
            user = match_eq(user, ref_hier, o["klang_wie_original"])
            act = np.abs(user) > 1e-4
            if not act.any():
                continue
            user *= 0.1 / max(np.sqrt(np.mean(user[act] ** 2)), 1e-5)  # auf ca. -20 dBFS einpegeln
            p = write_tmp(user, tmp, "v2.wav")
            chain = ("deesser=i=0.45:m=0.5:f=0.5:s=o,"
                     "acompressor=threshold=0.1:ratio=4:attack=4:release=60:knee=4:makeup=2,"
                     "acompressor=threshold=0.2:ratio=2:attack=25:release=250:knee=6:makeup=1.3")
            ffmpeg(["-i", p, "-af", chain, "-c:a", "pcm_f32le", os.path.join(tmp, "v3.wav")])
            d = read_back(os.path.join(tmp, "v3.wav"))[:n]
            d = np.pad(d, (0, n - len(d)))
            d = match_eq(d, ref_hier, o["klang_wie_original"])  # 2. Durchgang: Rest nach dem Kompressor
            dry += d
            hoerbar = d
            if kurven:
                if sp.get("volume") is not None:
                    hoerbar = d * sp["volume"][:n]
                geformt += hoerbar
            if sp.get("hall") or sp.get("choir"):
                fx = effekte.send(d, sp.get("hall", 0), sp.get("choir", 0))[:n]
                wet = fx if wet is None else wet + fx
                if kurven:
                    if hoerbar is not d:
                        fx = effekte.send(hoerbar, sp.get("hall", 0), sp.get("choir", 0))[:n]
                    wet_geformt = fx if wet_geformt is None else wet_geformt + fx
            if sp.get("db"):
                spur_pegel.append((uniform_filter1d(np.abs(d), int(0.3 * SR)), float(sp["db"])))
                status(f"      Eigene Lautstärke für diese Spur: {sp['db']:+.1f} dB")
        if viele:
            status("   --- alle Spuren zusammen ---")
        dry_ohne = dry.copy()
        ballern = []
        if o["ballern_stellen"]:
            ballern = wiederhol_stellen(ref) if o["ballern_stellen"] == "auto" else list(o["ballern_stellen"])
        if o["zerr_stellen"] and o["zerren"] > 0:
            zonen = wiederhol_stellen(ref) if o["zerr_stellen"] == "auto" else list(o["zerr_stellen"])
            if zonen:
                dry, drive, hf = zerr_abschnitte(dry, ref, zonen, o["zerren"], o["zerr_drive"])
                status("      Übersteuert (wie im Original) bei " +
                       ", ".join(f"{int(a // 60)}:{int(a % 60):02d}-{int(b // 60)}:{int(b % 60):02d}" for a, b in zonen) +
                       f"  – Drive {drive:.0f} dB, Obertöne {hf[0]:.1f} -> {hf[1]:.1f} dB (Original {hf[2]:.1f})")
            else:
                status("      Keine sich wiederholende Hook-Silbe gefunden – nichts übersteuert.")
        if o["abschnitt_klang"] > 0:
            dry = abschnitt_eq(dry, ref, o["abschnitt_klang"])
            if kurven:
                geformt = abschnitt_eq(geformt, ref, o["abschnitt_klang"])
            status("      Klang Abschnitt für Abschnitt ans Original angeglichen")
        if zonen_m and o["melodie_klar"]:
            dry, anteil = klar_machen(dry, zonen_m)
            status(f"      Melodie-Stellen: leise Pausen bis zu 6 dB abgesenkt "
                   f"({anteil:.0f}% der Zeit), Obertöne betont")
        if ballern and not o["ballern_fett"] and o["ballern_hell_max"] is not None:
            for z in ballern:  # nicht heller als erlaubt (sonst klingt die Verzerrung blechern)
                s_ = slice(int(z[0] * SR), int(z[1] * SR))
                seg = dry[s_].copy()
                h0 = blech_db(seg)
                if h0 > o["ballern_hell_max"]:
                    for _ in range(2):
                        seg = hell_anpassen(seg, np.clip(o["ballern_hell_max"] - blech_db(seg), -10, 0))
                    w = zonen_maske(n, [z])[s_]
                    dry[s_] = dry[s_] * (1 - w) + seg * w
                    status(f"      Helligkeit {int(z[0] // 60)}:{int(z[0] % 60):02d}: {h0:+.1f} -> {blech_db(seg):+.1f} dB")
        if ballern and not o["ballern_fett"]:
            status("      Lauter (+%.1f dB) bei " % o["ballern_db"] +
                   ", ".join(f"{int(a // 60)}:{int(a % 60):02d}-{int(b // 60)}:{int(b % 60):02d}" for a, b in ballern))
        if ballern and o["ballern_fett"]:
            fe = fett(dry_ohne, tmp)
            if o["ballern_zerren"] > 0:  # fette Verzerrung parallel drunter
                fe = (1 - o["ballern_zerren"]) * fe + o["ballern_zerren"] * zerren(fe, o["ballern_drive"], voll=True)
            # Helligkeit der Hooks wie in den übrigen Teilen der Stimme: klar, aber nicht blechern
            rest = 1 - zonen_maske(n, ballern + [(0, 0)])
            aktiv = (rest > 0.99) & (np.abs(dry) > 1e-4)
            ziel_hell = blech_db(dry[aktiv]) if aktiv.sum() > SR * 5 else -6.0
            for z in ballern:
                s_ = slice(int(z[0] * SR), int(z[1] * SR))
                seg = fe[s_]
                for _ in range(2):
                    seg = hell_anpassen(seg, np.clip(ziel_hell - blech_db(seg), -10, 10))
                fe[s_] = seg
            w = zonen_maske(n, ballern)
            dry = (dry * (1 - w) + fe * w).astype(np.float32)
            status("      Ballern (fett, druckvoll%s, +%.1f dB) bei " % (
                   f", {o['ballern_zerren'] * 100:.0f}% Verzerrung" if o["ballern_zerren"] > 0 else "", o["ballern_db"]) +
                   ", ".join(f"{int(a // 60)}:{int(a % 60):02d}-{int(b // 60)}:{int(b % 60):02d}" for a, b in ballern))

        progress(76, "Raum und Stereobreite")
        status("6/8  Raum (Hall/Delay) und Stereo-Breite ...")
        if o["delay"] > 0:
            bpm = detect_bpm(inst_mono)
            status(f"      Tempo: {bpm:.0f} BPM")

        def raum(stimme, effekt):
            bus = np.repeat(stimme[:, None], 2, axis=1)
            bus += doubler(stimme, o["dopplung"])
            bus += reverb(stimme, o["hall"])
            if o["delay"] > 0:
                bus += delay(stimme, o["delay"], bpm)
            if o["breite_wie_original"]:
                bus, w_db = match_width(bus, ref2)
                status(f"      Stereo-Breite wie im Original (Seitenanteil {w_db:.0f} dB = fast mono)")
            if effekt is not None:
                bus += effekt
            return bus
        bus = raum(dry, wet)
        mono = bus.mean(axis=1)
        if kurven:
            dry, bus = geformt, raum(geformt, wet_geformt)
        progress(80, "Lautstärke abstimmen")
        status("7/8  Stimme und Beat ausbalancieren ...")
        res = match_level(mono, ref, o["lautstaerke_verlauf"])
        extra = "" if not o["stimme_db"] else f", {o['stimme_db']:+.1f} dB extra"
        if res is not None:
            curve, g_mean, frac = res
            curve = curve * db(o["stimme_db"])
            status(f"      Stimme genau so laut wie die Originalstimme (Ausgleich {g_mean:+.1f} dB, "
                   f"Verlauf angepasst{extra})")
        else:  # kaum gemeinsame Stellen -> Verhältnis Stimme/Beat wie im Original
            target = active_ratio_db(ref, inst_mono)
            g = target - active_ratio_db(mono, inst_mono) + o["stimme_db"]
            curve = np.full(n, db(g), np.float32)
            status(f"      Stimme {target:+.1f} dB zum Beat (wie im Original){extra}")
        if ballern and o["ballern_db"]:
            curve = curve * db(o["ballern_db"] * zonen_maske(n, ballern, 0.15))
        if spur_pegel:  # Lautstärke pro Spur NACH dem Angleichen (sonst würde es wieder ausgeglichen)
            ges = uniform_filter1d(np.abs(dry_ohne), int(0.3 * SR)) + 1e-6
            for env_s, g_s in spur_pegel:
                anteil = np.clip(env_s / ges, 0, 1)
                curve = curve * db(g_s * uniform_filter1d(anteil, int(0.2 * SR)))
        bus *= curve[:, None]
        env = maximum_filter1d(np.abs(dry * curve), int(0.05 * SR))
        env = uniform_filter1d(env, int(0.15 * SR))
        env = np.clip(env / (np.percentile(env[env > 1e-5], 90) + 1e-9), 0, 1) if (env > 1e-5).any() else env * 0
        duck = 1 - (1 - db(-o["ducking_db"])) * env
        mix = inst * duck[:, None] + bus
        if extra_vocals is not None:
            ev = np.zeros_like(mix)
            m = min(len(ev), len(extra_vocals))
            ev[:m] = extra_vocals[:m]
            mix += ev
        mix_path = write_tmp(mix.astype(np.float32), tmp, "mix.wav")

        progress(86, "Mastering")
        status("8/8  Mastering ...")
        if o["ziel_lufs"] is None:
            ziel = float(np.clip(lufs_orig, -14, o["lufs_max"]))
        else:
            ziel = float(o["ziel_lufs"])
        glue = "acompressor=threshold=0.18:ratio=1.6:attack=30:release=300:knee=6:makeup=1"
        now = loudness(mix_path, glue)
        sat = ""
        limit = 0.891
        if o["master_saettigung"]:  # laut wie das Original: weiche Sättigung statt Kompressor, Dynamik bleibt
            glue, sat, limit = "anull", "asoftclip=type=tanh:threshold=0.9:output=1.07,", 0.966
        wav = os.path.join(out_dir, name + ".wav")
        mp3 = os.path.join(out_dir, name + ".mp3")
        if output_path:
            wav = output_path if str(output_path).lower().endswith(".wav") else os.path.join(tmp, "master.wav")
            mp3 = output_path if str(output_path).lower().endswith(".mp3") else None
        if not np.isfinite(now):
            raise ValueError("Der Mix ist zu leise für eine Lautheitsmessung.")
        gain = ziel - now + 0.4
        for iteration in range(3):  # Limiter/Sättigung kosten Lautheit -> nachmessen und nachregeln
            progress(89 + iteration * 2, "Lautheit prüfen")
            # Compensate lookahead and flush the buffered end of the song.
            master = f"{glue},volume={gain:.2f}dB,{sat}alimiter=limit={limit}:attack=3:release=60:level=0:latency=1"
            ffmpeg(["-i", mix_path, "-af", master, "-c:a", "pcm_s24le" if output_path else "pcm_s16le", wav])
            ist = loudness(wav)
            if abs(ist - ziel) < 0.3 or gain > ziel - now + 8:
                break
            gain += (ziel - ist) * 1.3
        if mp3:
            progress(95, "MP3 kodieren")
            ffmpeg(["-i", wav, "-c:a", "libmp3lame", "-b:a", "320k", mp3])
        outputs = [os.fspath(output_path)] if output_path else [wav, mp3]
        if video:
            mp4 = os.path.join(out_dir, name + ".mp4")
            ffmpeg(["-i", video, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                    "-b:a", "256k", "-shortest", mp4])
            outputs.insert(0, mp4)
        final = loudness(wav)
    status(f"Fertig in {time.time() - t_start:.0f} s  –  Lautheit {final:.1f} LUFS (Ziel {ziel:.1f})")
    for p in outputs:
        status("   → " + p)
    return outputs


def main():
    ap = argparse.ArgumentParser(description="Deine Stimme rein -> fertiger Song raus.")
    ap.add_argument("stimme", nargs="?", help="Deine Gesangsaufnahme (wav/mp3/...)")
    ap.add_argument("--autotune", type=float, help="Stärke 0..1 (Standard 0.8)")
    ap.add_argument("--tempo", type=float, help="Autotune-Geschwindigkeit in ms (Standard 50)")
    ap.add_argument("--roboter", action="store_true", help="harter Autotune-Effekt")
    ap.add_argument("--kein-autotune", action="store_true")
    ap.add_argument("--tonart", help="z.B. 'A moll' (Standard: automatisch)")
    ap.add_argument("--stimme-db", type=float, help="Stimme lauter/leiser in dB")
    ap.add_argument("--hall", type=float, help="0..2 (Standard 1)")
    ap.add_argument("--nicht-ausrichten", action="store_true")
    ap.add_argument("--eigene-melodie", action="store_true", help="Töne NICHT auf die Melodie des Originals ziehen")
    ap.add_argument("--eigene-stimmfarbe", action="store_true", help="Stimmfarbe nicht Richtung Original verändern")
    a = ap.parse_args()

    path = a.stimme
    if not path:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        path = filedialog.askopenfilename(title="Deine Gesangsaufnahme (ohne Musik) auswählen", initialdir=BASE,
                                          filetypes=[("Audio", "*.wav *.mp3 *.flac *.m4a *.ogg"), ("Alle", "*.*")])
        root.destroy()
        if not path:
            return
    opts = {}
    if a.autotune is not None:
        opts["autotune_staerke"] = a.autotune
    if a.tempo is not None:
        opts["autotune_tempo_ms"] = a.tempo
    if a.roboter:
        opts.update(autotune_art="hart", autotune_staerke=1.0, autotune_tempo_ms=5)
    if a.kein_autotune:
        opts["autotune_staerke"] = 0
    if a.tonart:
        opts["tonart"] = a.tonart
    if a.stimme_db is not None:
        opts["stimme_db"] = a.stimme_db
    if a.hall is not None:
        opts["hall"] = a.hall
    if a.nicht_ausrichten:
        opts["auto_ausrichten"] = False
        opts["timing_angleichen"] = False
    if a.eigene_melodie:
        opts["melodie_wie_original"] = False
    if a.eigene_stimmfarbe:
        opts["drake_stimmfarbe"] = 0
    log(f"Stimme: {path}\n")
    process(path, opts)
    if sys.platform == "win32":
        os.startfile(EXPORT_DIR)


if __name__ == "__main__":
    main()
