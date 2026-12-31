"""Schnelles Öffnen und Speichern: Notenclips erst bei Bedarf, Klangspeicher, eigener Dateithread."""
import gc
from pathlib import Path
import sys
import tempfile
from threading import Event
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import instrumente
from instrumente import CUSTOM, Note, OLD_SOUNDS, SOUNDS, Sample
import klangspeicher
import mischpult
from mischpult import Asset, Mixer, RATE, Track, load_project, render_tracks, save_project, store_tracks
from songstudio import Studio


def forget():
    """As after a restart of the app."""
    mischpult.living_clips.clear()
    for cache in (mischpult.note_clip_asset,mischpult.short_chord,mischpult.long_chord):
        cache.cache_clear()


def song():
    notes = [Note(0,RATE//2,60),Note(0,RATE//3,64,80,((0,100),(100,20))),Note(3*RATE,4*RATE,55)]
    return (Track.instrument_track("Pluck","Pluck").with_notes(notes),
            Track.instrument_track("Bass","Bass").with_notes(notes[2:]))


class NoteClipTests(unittest.TestCase):
    def setUp(self):
        forget()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.addCleanup(setattr,klangspeicher,"folder",None)

    def test_length_and_channels_are_known_before_rendering(self):
        sample = Sample(np.full((4000,2),.1,np.float32))
        score = (Note(0,3000,60),Note(500,9000,64))
        for sound in SOUNDS+OLD_SOUNDS+(sample,):
            for timbre in ((55,40,0),(55,0,30),(20,90,22)):
                with self.subTest(sound=str(sound)[:12],timbre=timbre):
                    self.assertEqual(instrumente.shape(sound,score,timbre),
                                     instrumente.synthesize(sound,score,timbre).shape)

    def test_opening_and_saving_render_no_tone(self):
        path = self.folder/"lied.songstudio"
        with patch("instrumente.synthesize",side_effect=AssertionError("zu früh")):
            save_project(path,song())
            forget()
            tracks = load_project(path)
            save_project(path,tracks)
            self.assertEqual([t.notes for t in tracks],[t.notes for t in song()])
            self.assertGreater(tracks[0].sound_end,4*RATE)
        self.assertGreater(np.abs(Mixer().render(tracks)[0]).max(),.01)

    def test_unplayable_notes_are_refused_at_once(self):
        with self.assertRaises(ValueError):
            Track.instrument_track("Bass","Bass").with_notes([Note(0,121*RATE,40)])

    def test_an_overtaken_calculation_stops(self):
        tracks = song()
        render_tracks(tracks,lambda: True)
        self.assertIsNone(tracks[0].asset.rendered)
        self.assertIsNone(Mixer().render(tracks,lambda: True))
        render_tracks(tracks)
        self.assertIsNotNone(tracks[0].asset.rendered)

    def test_the_same_notes_share_one_sound(self):
        first = song()[0]
        mischpult.note_clip_asset.cache_clear()
        self.assertIs(song()[0].asset,first.asset)

    def test_the_second_time_the_sound_comes_from_the_disk(self):
        klangspeicher.enable(self.folder/"klang")
        tracks = song()
        render_tracks(tracks)
        store_tracks(tracks)
        before = Mixer().render(tracks)[0]
        forget()
        with patch("instrumente.synthesize",side_effect=AssertionError("steht im Speicher")):
            again = Mixer().render(song())[0]
        np.testing.assert_allclose(again,before,atol=5e-5)  # stored with 16 bits
        # Another setting is another sound.
        self.assertIsNone(klangspeicher.load("Bass",tracks[1].asset.score,(56,40,22),(1,1)))

    def test_damaged_files_are_rendered_again(self):
        klangspeicher.enable(self.folder/"klang")
        tracks = song()
        before = Mixer().render(tracks)[0]
        store_tracks(tracks)
        files = list(klangspeicher.folder.iterdir())
        self.assertEqual(len(files),sum(len(t.clips) for t in tracks))
        files[0].write_bytes(b"kaputt")
        files[1].write_bytes(files[1].read_bytes()[:300])
        forget()
        np.testing.assert_allclose(Mixer().render(song())[0],before,atol=5e-5)

    def test_the_store_keeps_its_limit(self):
        klangspeicher.enable(self.folder/"klang")
        tracks = song()
        render_tracks(tracks)
        with patch("klangspeicher.LIMIT",0):
            store_tracks(tracks)
        self.assertEqual(list(klangspeicher.folder.iterdir()),[])

    def test_recordings_are_stored_bit_by_bit(self):
        rng = np.random.default_rng(5)
        for channels in (1,2):
            samples = rng.uniform(-1.5,1.5,(70001,channels)).astype(np.float32)
            path = self.folder/f"{channels}.wav"
            with open(path,"wb") as dest:
                mischpult.write_wav(dest,samples)
            self.assertEqual((sf.info(path).samplerate,sf.info(path).subtype),(RATE,"FLOAT"))
            np.testing.assert_array_equal(sf.read(path,dtype="float32",always_2d=True)[0],samples)
            save_project(self.folder/"a.songstudio",[Track(Asset(samples),"Take","Gesang",len(samples))])
            np.testing.assert_array_equal(load_project(self.folder/"a.songstudio")[0].asset.samples,samples)


class FileThreadTests(unittest.TestCase):
    def test_saving_does_not_wait_for_the_mix(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        app = Studio(root)
        release = Event()
        with tempfile.TemporaryDirectory() as folder:
            try:
                app.reset_project(song(),None)
                app.path = str(Path(folder)/"lied.songstudio")
                app.executor.submit(release.wait,30)  # a long Auto-Tune calculation
                app.save()
                limit = time.monotonic()+15
                while app.busy and time.monotonic() < limit:
                    root.update()
                    time.sleep(.01)
                self.assertFalse(app.busy)
                self.assertFalse(release.is_set())
                self.assertEqual(len(load_project(app.path)),2)
            finally:
                release.set()
                app.closed = True
                app.executor.shutdown(wait=True,cancel_futures=True)
                app.files.shutdown(wait=True,cancel_futures=True)
                root.destroy()
                del app, root
                gc.collect()


if __name__ == "__main__":
    unittest.main()
