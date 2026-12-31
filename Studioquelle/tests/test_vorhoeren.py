from dataclasses import replace
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import vorhoeren
import einstellungen
from autoexport import export_mix, export_master, timeline
import schnitt
from mischpult import Asset, Track, Mixer, RATE, atomic_file
from transport import DeviceAudio, Transport, output_audio


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.beat = Track(Asset(np.full((RATE, 2), .1, np.float32)), "Beat", "Beat", RATE)
        self.guide = replace(self.beat, role="Melodievorlage", monitor_guide=True, offset=RATE//2)

    def test_guide_only_and_guide_in_mix_never_leak_into_export(self):
        for tracks in ([self.guide], [self.beat, self.guide]):
            raw, refs, _ = vorhoeren.original(tracks)
            clean, _ = Mixer().render(tracks)
            live = vorhoeren.monitor(clean, refs, len(raw))
            np.testing.assert_array_equal(raw, live)
            self.assertEqual(len(raw), RATE + RATE//2)
            self.assertAlmostEqual(live[-1, 0], .1)
            if len(tracks) == 1:
                self.assertFalse(len(clean))
            else:
                with tempfile.TemporaryDirectory() as folder:
                    dest = Path(folder) / "mix.wav"
                    steps = []
                    export_mix(dest, tracks, Mixer(), clean, progress=lambda v, _: steps.append(v))
                    np.testing.assert_allclose(sf.read(dest)[0], self.beat.clip, atol=2e-7)
                    self.assertEqual(steps, sorted(steps))
                    self.assertEqual(steps[-1], 100)
        self.assertEqual(vorhoeren.original([self.guide, replace(self.beat, solo=True)])[1], [])

    def test_volume_curve_of_a_clip_is_the_same_everywhere(self):
        fade = replace(self.beat, clip_curve=((0,0),(100,100)))
        gain = np.linspace(0, 1, RATE, endpoint=False)**2
        expected = np.repeat((.1*gain)[:,None], 2, axis=1)
        rendered = Mixer().render([fade])[0]
        np.testing.assert_allclose(rendered, expected, atol=1e-5)
        np.testing.assert_array_equal(rendered, vorhoeren.original([fade])[0])
        np.testing.assert_array_equal(rendered, timeline([fade], RATE, 2, True))
        self.assertEqual(timeline([fade], RATE, 2, False).min(), np.float32(.1))
        guide = replace(self.guide, offset=0, clip_curve=((0,0),(100,100)))
        np.testing.assert_allclose(vorhoeren.monitor(np.zeros((0,2),np.float32), [guide], RATE), expected, atol=1e-5)
        # Cutting anywhere keeps the sound, and each half can get its own curve.
        cut = schnitt.split(fade, (RATE//4, RATE//2))
        np.testing.assert_allclose(Mixer().render([cut])[0], rendered, atol=.002)
        one = cut.with_clips([replace(c, curve=((0,30),(100,30)) if i == 1 else ()) for i, c in enumerate(cut.clips)])
        mix = Mixer().render([one])[0][:,0]
        np.testing.assert_allclose(mix[[100, 3*RATE//8, RATE-100]], [.1, .009, .1], atol=1e-6)
        self.assertLess(np.abs(np.diff(mix)).max(), .001)
        self.assertEqual([c.curve for c in schnitt.move([one], [(0, one.clips[2].offset, one.clips[2].end)], RATE, 0)[0][0].clips], [(), ((0,30),(100,30)), ()])

    def test_volume_curve_of_a_voice_follows_the_effects(self):
        time = np.arange(2*RATE)/RATE
        voice = Track(Asset((.2*np.sin(2*np.pi*225*time)).astype(np.float32)[:,None]), "Take", "Gesang", 2*RATE,
                      hall=60, choir=30, room=True)
        beat = replace(self.beat, asset=Asset(np.full((2*RATE,2), .1, np.float32)), stop=2*RATE, mute=False)
        fade = replace(voice, clip_curve=((0,100),(100,0)))
        silent = replace(voice, clip_curve=((0,0),(100,0)))
        mixer = Mixer()
        for curve in (voice, fade, silent):
            curve = replace(curve, gain=-12)
            np.testing.assert_array_equal(mixer.render([beat, curve])[0], Mixer().render([beat, curve])[0])
        base = Mixer().render([beat])[0]
        def heard(track):
            mix = Mixer().render([beat, replace(track, gain=-12)])[0]
            mix[:len(base)] -= base
            return mix
        plain, faded = heard(voice), heard(fade)
        level = lambda x, at: np.sqrt(np.mean(x[at:at+RATE//5]**2))
        self.assertGreater(level(plain, 0), .003)
        self.assertGreater(level(faded, 0)/level(plain, 0), .75)
        self.assertLess(level(faded, 9*RATE//5)/level(plain, 9*RATE//5), .25)
        self.assertLess(level(faded, 2*RATE)/level(plain, 2*RATE), .5)
        self.assertFalse(heard(silent).any())
        dry = replace(fade, dry=True, gain=0)
        np.testing.assert_allclose(Mixer().render([dry])[0][:,0], dry.clip[:,0]*dry.volume(0, 2*RATE), atol=1e-6)

    def test_audition_does_not_change_position_or_restart_loop(self):
        t = Transport()
        t.out_channels = 2
        t.set_audio(self.beat.clip, np.zeros_like(self.beat.clip))
        t.position, t.loop_start = RATE-10, 4
        out = np.empty((650,2), np.float32)
        t.blend = 0.
        t.send(out, len(out))
        self.assertEqual(t.position, 644)
        self.assertAlmostEqual(out[-1,0], 0.)
        self.assertTrue(np.all(np.diff(out[:,0]) <= 0))
        for target in (.5, 1.):
            t.blend = target
            t.send(out, len(out))
            self.assertAlmostEqual(out[-1,1], .1*target)
        self.assertEqual(t.position, 1944)

    def test_device_blocks_match_whole_resample_even_after_seek(self):
        audio = np.random.default_rng(42).standard_normal((RATE,2)).astype(np.float32)
        for rate in (48000, 32000, 96000, 44100):
            for channels in (1, 2):
                live = DeviceAudio(audio, rate, channels)
                expected = output_audio(audio, rate, channels)
                self.assertEqual(len(live), len(expected))
                for start in (0, 511, 17700, len(live)-201):
                    np.testing.assert_allclose(live[start:start+1024], expected[start:start+1024], atol=2e-6)

    def test_device_preferences_survive_renumbering_and_missing_hardware(self):
        mic = dict(max_input_channels=1, max_output_channels=0)
        phones = dict(max_input_channels=0, max_output_channels=2)
        with tempfile.TemporaryDirectory() as folder, patch.object(einstellungen, "DEVICE_FILE", Path(folder)/"audio.json"):
            einstellungen.DEVICE_FILE.write_text('["USB Mic", "Kopfhoerer"]')
            with patch.object(einstellungen, "devices", return_value=[(2,"Kopfhoerer",phones),(7,"USB Mic",mic)]):
                self.assertEqual(einstellungen.saved_devices(), (7,2))
                self.assertEqual(len(einstellungen.device_choices()[0]),2)
            with patch.object(einstellungen, "devices", return_value=[]):
                self.assertEqual(einstellungen.saved_devices(), (None,None))

    def test_locked_output_retries_and_keeps_existing_file(self):
        with tempfile.TemporaryDirectory() as folder, patch("mischpult.time.sleep"):
            dest = Path(folder)/"mix.mp3"
            dest.write_bytes(b"before")
            actual = os.replace
            attempts = []
            def locked(src, dst):
                attempts.append(src)
                if len(attempts) < 3:
                    raise PermissionError("locked")
                actual(src, dst)
            with patch("mischpult.os.replace", side_effect=locked):
                atomic_file(dest, lambda temp: Path(temp).write_bytes(b"after"))
            self.assertEqual(len(attempts), 3)
            self.assertEqual(dest.read_bytes(), b"after")
            with patch("mischpult.os.replace", side_effect=PermissionError("locked")):
                with self.assertRaisesRegex(PermissionError, "mix.mp3"):
                    atomic_file(dest, lambda temp: Path(temp).write_bytes(b"broken"))
            self.assertEqual(dest.read_bytes(), b"after")
            self.assertEqual(list(dest.parent.iterdir()), [dest])

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation")
    def test_short_windows_sharing_violation(self):
        from threading import Timer
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)/"audio.mp3"
            def write(temp):
                Path(temp).write_bytes(b"mp3")
                lock = open(temp, "rb")
                Timer(.16, lock.close).start()
            atomic_file(dest, write)
            self.assertEqual(dest.read_bytes(), b"mp3")

    def test_cached_master_outputs_same_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)/"master.wav"
            export_master(dest, self.beat.clip, lambda *_:None)
            np.testing.assert_allclose(sf.read(dest)[0], self.beat.clip, atol=2e-7)
