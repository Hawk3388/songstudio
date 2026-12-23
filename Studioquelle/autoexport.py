"""Exportiert geschnittene Gesangstakes mit dem Automix aus dem Projektordner."""
from dataclasses import replace
from pathlib import Path
import tempfile

import numpy as np
import soundfile as sf

import effekte
import instrumente
from mischpult import KEYS, Mixer, RATE, atomic_file, export, music_key
import vorhoeren


def load_processor():
    import profi_mix
    return profi_mix


def timeline(tracks, length, channels, use_gain):
    """use_gain: with the fader and the volume curves, otherwise as recorded."""
    audio = np.zeros((length, channels), np.float32)
    for t in tracks:
        gain = 10 ** (t.gain / 20) if use_gain else 1
        for clip in t.takes():
            end = min(length, clip.end)
            if end <= clip.offset:
                continue
            samples = clip.asset.samples[clip.start:clip.start + end - clip.offset]
            if channels == 1 and samples.shape[1] == 2:
                samples = samples.mean(axis=1, keepdims=True)
            if use_gain:
                samples = t.shaped(samples, clip.offset)
            audio[clip.offset:end] += samples * gain
    return audio


def export_master(path, master, progress):
    """Reuse the 24-bit master that was auditioned, including its exact gain."""
    progress(20, "Master übernehmen")
    if Path(path).suffix.lower() == ".wav":
        export(path, master)
    elif Path(path).suffix.lower() == ".mp3":
        with tempfile.TemporaryDirectory(prefix="songstudio-master-") as folder:
            wav = str(Path(folder) / "master.wav")
            sf.write(wav, master, RATE, subtype="PCM_24")
            progress(60, "MP3 kodieren")
            atomic_file(path, lambda temp: load_processor().ffmpeg(
                ["-i", wav, "-c:a", "libmp3lame", "-b:a", "320k", temp]))
    else:
        raise ValueError("Bitte WAV oder MP3 als Dateiendung wählen.")
    progress(100, "Export abgeschlossen")
    return "Referenz-Automix"


def blend_name(blend, vocals=True):
    if not vocals:
        return "Spurmix"
    if blend >= 1:
        return "Mix mit Auto-Tune"
    return "Original" if blend <= 0 else f"Mix aus Original und Auto-Tune ({round(blend*100)} % Auto-Tune)"


def export_blend(path, tracks, mixer, cached, blend, progress=lambda value, text: None, vocals=True):
    """Export exactly what playback sounds like with the current settings.

    The Original/Auto-Tune control mixes the processed and the unprocessed version,
    as the transport does. The melody guide is only for listening and stays out.
    """
    if Path(path).suffix.lower() not in (".mp3", ".wav"):
        raise ValueError("Bitte WAV oder MP3 als Dateiendung wählen.")
    audio = None
    if blend > 0:
        progress(20, "Spuren mischen")
        audio = vorhoeren.normalize(np.array(cached if cached is not None else mixer.render(tracks)[0],
                                             dtype=np.float32, copy=True))
    if blend < 1:
        progress(45, "Original mischen")
        raw = vorhoeren.prepare([t for t in tracks if t.role != "Melodievorlage"])[0]
        if audio is None:
            audio = raw
        else:
            mixed = np.zeros((max(len(audio), len(raw)), 2), np.float32)
            mixed[:len(raw)] += raw*(1-blend)
            mixed[:len(audio)] += audio*blend
            audio = vorhoeren.normalize(mixed)
    progress(75, "Audiodatei schreiben")
    export(path, audio)
    progress(100, "Export abgeschlossen")
    return blend_name(blend, vocals)


def audition(tracks, mixer, cached, progress):
    with tempfile.TemporaryDirectory(prefix="songstudio-preview-") as folder:
        wav = Path(folder) / "preview.wav"
        mode = export_mix(wav, tracks, mixer, cached, progress=progress)
        if mode == "Referenz-Automix":
            return sf.read(wav, dtype="float32", always_2d=True)[0]
    return None


def export_mix(path, tracks, mixer, cached=None, status=lambda message: None, progress=lambda value, text: None):
    if Path(path).suffix.lower() not in (".mp3", ".wav"):
        raise ValueError("Bitte WAV oder MP3 als Dateiendung wählen.")
    musical = [t for t in tracks if t.role != "Melodievorlage" and t.clips]
    solo = any(t.solo for t in musical)
    audible = [t for t in musical if not t.mute and (not solo or t.solo)]
    takes = [t for t in audible if t.role == "Gesang" and t.auto_mix and not t.dry]
    def write_mix():
        progress(20, "Spuren mischen")
        audio = cached if cached is not None else mixer.render(tracks)[0]
        progress(75, "Audiodatei schreiben")
        export(path, audio)
        progress(100, "Export abgeschlossen")

    progress(3, "Spuren vorbereiten")
    if not takes:
        write_mix()
        return "Spurmix"

    length = max(t.sound_end for t in musical)
    song_length = length
    for t in audible:
        if t.role == "Gesang" and not t.dry:
            length = max(length, t.clips[-1].end + effekte.tail(t.hall,t.choir))
    guides = [t for t in tracks if t.role == "Melodievorlage" and not t.mute and t.clips]
    backing = [t for t in audible if t.role in ("Beat", "Keyboard")]
    status("Automix · Gesang und Begleitung werden vorbereitet …")
    if guides and backing and song_length >= RATE:
        with tempfile.TemporaryDirectory(prefix="songstudio-mix-") as folder:
            folder = Path(folder)
            references = ((guides, "vorlage.wav", False), (backing, "musik.wav", True))
            for lanes, name, use_gain in references:
                audio = timeline(lanes, length, 2, use_gain)
                audio[song_length:] = 0
                if np.max(np.abs(audio.mean(axis=1))) < 1e-4:
                    break
                sf.write(folder / name, audio, RATE, subtype="FLOAT")
                del audio
            else:
                inputs = []
                for i, t in enumerate(takes):
                    audio = timeline([t], length, 1, False)
                    if np.max(np.abs(audio)) >= 1e-4:
                        source = folder / f"take-{i}.wav"
                        sf.write(source, audio, RATE, subtype="FLOAT")
                        inputs.append(dict(pfad=str(source), name=t.name, db=t.gain - t.import_gain,
                                           hall=t.hall, choir=t.choir, room=t.room, strength=t.strength/100,
                                           volume=t.volume(0, length)))
                    del audio
                if inputs:
                    # Preserve manually mixed or bypassed vocals as a separate bus.
                    others = [t for t in audible if t.role == "Gesang" and t not in takes]
                    extra = None
                    if others:
                        context = [replace(t, solo=t in others, mute=t.mute or t in takes)
                                   for t in tracks]
                        extra = Mixer().render(context)[0]
                    processor = load_processor()
                    # The editor owns the timeline. Neither the combined take nor
                    # individual tracks or phrases may be moved to match a guide.
                    options = dict(automatisch=True, autotune_tempo_ms=None,
                                   auto_ausrichten=False, timing_angleichen=False,
                                   melodie_stellen="auto",
                                   klarer_mix=True, zerr_stellen=[], ballern_stellen=[],
                                   hall=0., klang_wie_original=.48, abschnitt_klang=.35)
                    if any(t.exact for t in backing):
                        # The key follows from the notes. Without a beat they also set the tuning.
                        parts = [t._replace_clips((c,)) for t in backing for c in t.takes()]
                        key = music_key(parts)
                        if key:
                            options["tonart"] = KEYS[key]
                        if all(t.exact or t.instrument in instrumente.UNPITCHED for t in backing):
                            options["stimmung_cent"] = 0.
                    def render(temp):
                        processor.process(inputs, options, extra_vocals=extra, out_name="Mix",
                                          inst_path=str(folder / "musik.wav"), voc_path=str(folder / "vorlage.wav"),
                                          output_path=temp, brackets=False, status=status, progress=progress)
                        progress(99, "Datei speichern")
                    atomic_file(path, render)
                    progress(100, "Export abgeschlossen")
                    return "Referenz-Automix"

    # No usable vocal reference, or only a short fragment. The editor's tuner
    # can also follow the instrumental, and supports solo takes and short clips.
    status("Automix · Tonhöhe und Gesangspegel werden im Spurmix abgestimmt …")
    write_mix()
    return "Gesangs-Automix"
