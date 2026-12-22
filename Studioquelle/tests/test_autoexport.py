from dataclasses import replace
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audacity_import import assign_export_roles
from autoexport import export_blend, export_mix
import vorhoeren
from mischpult import Asset, Clip, Mixer, RATE, Track, load_project, save_project
import profi_mix


def track(name, hz, channels=1, **options):
    a = .12 * np.sin(np.arange(RATE) * (2 * np.pi * hz / RATE))
    samples = np.repeat(a.astype(np.float32)[:, None], channels, axis=1)
    return Track(Asset(samples), name, "Beat", RATE, **options)


class AutoexportTests(unittest.TestCase):
    def setUp(self):
        self.tracks = assign_export_roles([
            track("Song_(Instrumental)", 220, 2),
            track("Song_(Vocals)", 440, 2, mute=True),
            track("Audio 1", 401, gain=20),
            track("Gitarre", 330, mute=True),
        ])

    def test_imported_roles_gains_and_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Mix.songstudio"
            save_project(path, self.tracks)
            beat, guide, voice, guitar = load_project(path)
        self.assertEqual((beat.role, guide.role, voice.role, guitar.role),
                         ("Beat", "Melodievorlage", "Gesang", "Beat"))
        self.assertFalse(guide.mute)
        self.assertTrue(guitar.mute)
        self.assertTrue(voice.auto_mix)
        self.assertEqual(voice.import_gain, 20)
        original, = assign_export_roles([track("Band - Live", 440, 2)])
        self.assertFalse(original.auto_mix)

    def test_export_passes_edited_timeline_to_processor_and_publishes_atomically(self):
        beat, guide, voice, muted = self.tracks
        voice = replace(voice, gain=17,hall=23,choir=37,strength=62).with_clips([Clip(voice.asset, 300, 6000, 1000)])
        seen = []
        def process(takes, opts, **args):
            self.assertTrue(opts["automatisch"])
            self.assertTrue(opts["klarer_mix"])
            self.assertFalse(opts["auto_ausrichten"])
            self.assertFalse(opts["timing_angleichen"])
            self.assertEqual((takes[0]["hall"],takes[0]["choir"],takes[0]["strength"]),(23,37,.62))
            self.assertEqual([(t["name"], t["db"]) for t in takes], [("Audio 1", -3)])
            audio, _ = sf.read(takes[0]["pfad"], dtype="float32")
            np.testing.assert_array_equal(audio[1000:6700], voice.clip[:, 0])
            self.assertFalse(audio[:1000].any() or audio[6700:].any())
            for name,lane in (("inst_path",beat),("voc_path",guide)):
                reference=sf.read(args[name],dtype="float32")[0]
                self.assertGreater(len(reference),RATE)
                np.testing.assert_array_equal(reference[:RATE],lane.clip)
                self.assertFalse(reference[RATE:].any())
            seen.append(Path(args["inst_path"]))
            Path(args["output_path"]).write_bytes(b"finished")
        with tempfile.TemporaryDirectory() as folder, patch("autoexport.load_processor") as processor:
            dest = Path(folder) / "mix.wav"
            processor.return_value.process.side_effect = process
            export_mix(dest, [beat, guide, voice, muted], Mixer(), cached=np.zeros((1, 2)))
            self.assertEqual(dest.read_bytes(), b"finished")
            self.assertFalse(seen[0].exists())
            processor.return_value.process.side_effect = RuntimeError("DSP")
            with self.assertRaisesRegex(RuntimeError, "DSP"):
                export_mix(dest, self.tracks, Mixer())
            self.assertEqual(list(dest.parent.iterdir()), [dest])
            self.assertEqual(dest.read_bytes(), b"finished")

    def test_solo_backing_and_no_guide_fallback(self):
        beat, _, voice, _ = self.tracks
        with tempfile.TemporaryDirectory() as folder, patch("autoexport.load_processor") as processor:
            path = Path(folder) / "mix.wav"
            self.assertEqual(export_mix(path, [replace(beat, solo=True), voice], Mixer()), "Spurmix")
            np.testing.assert_allclose(sf.read(path)[0], beat.clip, atol=2e-7)
            self.assertEqual(export_mix(path, [beat, voice], Mixer()), "Gesangs-Automix")
            audio = sf.read(path)[0]
            self.assertTrue(np.isfinite(audio).all())
            self.assertGreater(np.max(np.abs(audio - beat.clip)), .02)
            processor.assert_not_called()

    def test_export_follows_original_autotune_control(self):
        beat, guide, voice, _ = self.tracks
        tracks = [beat, guide, voice]
        tuned = Mixer().render(tracks)[0]
        raw = vorhoeren.prepare([beat, voice])[0]
        self.assertGreater(np.max(np.abs(tuned[:len(raw)] - raw)), .01)
        with tempfile.TemporaryDirectory() as folder, patch("autoexport.load_processor") as processor:
            path = Path(folder) / "mix.wav"
            self.assertEqual(export_blend(path, tracks, Mixer(), tuned, 0), "Original")
            np.testing.assert_allclose(sf.read(path, dtype="float32")[0], raw, atol=1e-4)
            self.assertIn("50 %", export_blend(path, tracks, Mixer(), tuned, .5))
            expected = vorhoeren.normalize(.5*raw + .5*vorhoeren.normalize(tuned.copy())[:len(raw)])
            np.testing.assert_allclose(sf.read(path, dtype="float32")[0], expected, atol=1e-4)
            self.assertEqual(export_blend(path, tracks, Mixer(), tuned, 1), "Mix mit Auto-Tune")
            np.testing.assert_allclose(sf.read(path, dtype="float32")[0], vorhoeren.normalize(tuned.copy()), atol=1e-4)
            processor.assert_not_called()

    def test_reference_export_keeps_attacks_on_timeline(self):
        """A guide ahead of one take and behind another must never move either take."""
        ffmpeg = Path(__file__).resolve().parents[2] / "StudioLaufzeit/ffmpeg/ffmpeg.exe"
        binary = str(ffmpeg) if ffmpeg.is_file() else shutil.which("ffmpeg")
        if not binary:
            self.skipTest("FFmpeg is required for the reference mastering path")
        frames = 7 * RATE
        # Isolate the backing on the right so we can measure vocal attacks on the left.
        beat = np.zeros((frames, 2), np.float32)
        beat[:, 1] = .055 * np.sin(2*np.pi*110*np.arange(frames)/RATE)
        beat[RATE//2, 1] = .42
        ref = np.zeros((frames, 1), np.float32)
        starts = (RATE, 4*RATE)
        rng = np.random.default_rng(42)
        takes = []
        for i, (start, ms) in enumerate(zip(starts, (100, -120))):
            time = np.arange(2*RATE) / RATE
            points = np.arange(0, 2, .057)
            env = np.interp(time, points, rng.uniform(.35, 1, len(points)))
            wave = (.2*env*np.sin(2*np.pi*(192+i*42)*time)).astype(np.float32)
            wave[:400] = rng.uniform(-.24, .24, 400)
            wave[0] = .8
            target = start + round(ms*RATE/1000)
            ref[target:target+len(wave), 0] = wave
            takes.append(Track(Asset(wave[:,None]), f"Take {i}", "Gesang", len(wave),
                               offset=start, auto_mix=True, hall=i*22, choir=i*30))
        tracks = [Track(Asset(beat), "Beat", "Beat", frames),
                  Track(Asset(ref), "Guide", "Melodievorlage", frames), *takes]
        preview, _ = Mixer().render(tracks)
        with tempfile.TemporaryDirectory() as folder, patch.object(profi_mix, "FFMPEG", binary):
            for suffix in ("wav", "mp3"):
                with self.subTest(suffix=suffix):
                    dest = Path(folder) / ("Timing." + suffix)
                    steps = []
                    self.assertEqual(export_mix(dest, tracks, Mixer(), progress=lambda p, _:steps.append(p)), "Referenz-Automix")
                    self.assertEqual(steps, sorted(steps))
                    self.assertEqual(steps[-1], 100)
                    self.assertGreater(len(steps), 10)
                    audio, rate = sf.read(dest)
                    self.assertEqual((rate, audio.shape), (RATE, preview.shape))
                    marker = RATE//2
                    self.assertEqual(np.argmax(abs(audio[marker-500:marker+500,1])), 500)
                    for start in starts:
                        for mix in (preview, audio):
                            window = abs(mix[start-RATE//4:start+RATE//4, 0])
                            attack = np.flatnonzero(window > window.max()*.3)[0]
                            self.assertLessEqual(abs(attack-RATE//4), 2)
            # The automix levels the voice, but must not even out the volume curve of a clip.
            dest = Path(folder) / "Kurve.wav"
            export_mix(dest, [*tracks[:3], replace(takes[1], clip_curve=((0,100),(60,0),(100,0)))], Mixer())
            before, after = (sf.read(path)[0][:,0] for path in (Path(folder)/"Timing.wav", dest))
            level = lambda x, second: np.sqrt(np.mean(x[round(second*RATE):round((second+.3)*RATE)]**2))
            # Mastering turns the whole song up or down, so compare with the first take.
            start, middle, end = (level(after, s)/level(before, s)/(level(after, 1.5)/level(before, 1.5))
                                  for s in (4.02, 4.6, 5.6))
            self.assertGreater(start, .6)
            self.assertTrue(.05 < middle < .4, middle)
            self.assertLess(end, .02)
