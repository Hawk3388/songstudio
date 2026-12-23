"""Regressionen für zeitabhängige Ziele, Clippositionen und den stummen Referenzkanal."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import autoexport
import melodie
import profi_mix
from instrumente import Note
from mischpult import Asset, KEYS, Mixer, RATE, Track, music_key


def tone(hz):
    phase=2*np.pi*hz*np.arange(RATE)/RATE
    return (.2*np.sin(phase)+.04*np.sin(2*phase)).astype("float32")


def track(role,frequencies):
    samples=np.concatenate([tone(f) for f in frequencies])[:,None]
    return Track(Asset(samples),role,role,len(samples),clarity=False,balance=False,strength=100)


class MelodyTests(unittest.TestCase):
    def setUp(self):
        self.mixer=Mixer()
        self.voice=replace(track("Gesang",(452,452)),solo=True)
        self.beat=track("Beat",(440,493.88))
        self.guide=track("Melodievorlage",(392,523.25))

    def assert_notes(self,tracks,notes):
        audio,_=self.mixer.render(tracks)
        for second,expected in enumerate(notes):
            start=second*RATE+RATE//4
            part=audio[start:start+RATE//2,0]
            spectrum=np.abs(np.fft.rfft(part*np.hanning(len(part)),n=4*RATE))
            self.assertAlmostEqual(np.argmax(spectrum)/4,expected,delta=2.)

    def test_changing_instrumental_and_reference(self):
        self.assert_notes([self.voice,self.beat],(440,493.88))
        self.assert_notes([self.voice,self.beat,self.guide],(392,523.25))
        self.assert_notes([self.voice,self.beat,replace(self.guide,mute=True)],(440,493.88))

    def test_aligned_trimmed_reference_and_bypass(self):
        guide=replace(self.guide,start=RATE,offset=RATE)
        self.assert_notes([self.voice,self.beat,guide],(440,523.25))
        self.assert_notes([replace(self.voice,dry=True),self.beat,guide],(452,452))

    def test_guide_does_not_extend_or_enter_export(self):
        guide=replace(self.guide,offset=4*RATE,solo=True)
        actual,_=self.mixer.render([self.beat,guide])
        np.testing.assert_array_equal(actual[:,0],self.beat.clip[:,0])
        self.assertEqual(len(self.mixer.render([guide])[0]),0)

    def lane(self,sound,*notes):
        """Notes as (second, length, pitch)."""
        return Track.instrument_track(sound,sound).with_notes(
            [Note(round(a*RATE),round((a+length)*RATE),p) for a,length,p in notes])

    def song(self):
        chords=self.lane("Fläche",*[(i,1,p) for i,c in enumerate(((57,60,64),(53,57,60),(60,64,67),(55,59,62))) for p in c])
        bass=self.lane("808",*[(i,.5,p) for i,p in enumerate((33,29,36,31))])
        kick=self.lane("Kick",*[(i/2,.1,61) for i in range(8)])
        return chords,bass,kick

    def test_note_tracks_set_the_key_and_drums_do_not(self):
        chords,bass,kick=self.song()
        drums=track("Beat",(0,0,0,0))
        for tracks in ((chords,),(chords,bass,kick),(drums,chords,bass,kick)):
            _,key=self.mixer.render(tracks)
            self.assertIn(KEYS[key],("C-Dur","A-Moll"))
        # Three semitones higher, only the notes changed.
        higher=chords.with_notes([Note(n.start,n.end,n.pitch+3) for n in chords.notes])
        self.assertIn(KEYS[self.mixer.render((higher,kick))[1]],("Es-Dur","C-Moll"))
        self.assertEqual(self.mixer.render((kick,))[1],0)
        for key in KEYS[1:]:
            tonic,mode=profi_mix.parse_key(key)
            self.assertEqual(KEYS.index(key),tonic+1+12*(mode=="moll"))

    def test_voice_follows_the_written_notes(self):
        chords,bass,kick=self.song()
        # Sung 40 cents too high: a chord note, then D over F major, which belongs to the key.
        voice=replace(track("Gesang",[440*2**((p+.4-69)/12) for p in (69,62)]),solo=True)
        expected=[440*2**((p-69)/12) for p in (69,62)]
        for tracks in ((chords,bass,kick),(bass,kick,chords)):
            self.assert_notes([voice,*tracks],expected)
        # A lonely bass does not draw the melody to itself.
        self.assert_notes([replace(voice,key=1),self.lane("Bass",(0,2,36))],expected)
        # The notes count where the clip lies, and only while the track is not muted.
        part=voice.with_clips(voice.clips)
        source=melodie.context([chords],part,"music")
        self.assertEqual([s[4] for s in source],["Noten"])
        self.assertEqual(melodie.context([kick,replace(chords,mute=True)],part,"music"),())
        hist=melodie.written_frames(chords.notes,4*RATE)
        self.assertEqual(set(np.flatnonzero(hist[50])),{9,0,4})
        self.assertEqual(set(np.flatnonzero(hist[170]>.4)),{5,9,0})
        # Another sound needs no new correction.
        pluck=melodie.context([chords.with_notes(chords.notes,"Pluck")],part,"music")
        self.assertEqual(source,pluck)

    def test_automix_with_a_guide_gets_key_and_tuning_from_the_notes(self):
        chords,bass,kick=self.song()
        voice=replace(track("Gesang",(440,392)),auto_mix=True)
        seen=[]
        def process(inputs,options,**more):
            seen.append(options)
            Path(more["output_path"]).write_bytes(b"x")
        with (tempfile.TemporaryDirectory() as folder,
              patch("autoexport.load_processor",return_value=SimpleNamespace(process=process))):
            path=Path(folder)/"x.wav"
            for backing in ((chords,bass,kick),(self.beat,chords),(self.beat,)):
                autoexport.export_mix(path,[*backing,voice,self.guide],Mixer())
        self.assertIn(seen[0]["tonart"],("C-Dur","A-Moll"))
        self.assertEqual(seen[0]["stimmung_cent"],0)
        # A recorded beat may be tuned differently, and without notes nothing changes.
        self.assertNotIn("stimmung_cent",seen[1])
        self.assertNotIn("tonart",seen[2])


if __name__=="__main__":
    unittest.main()

