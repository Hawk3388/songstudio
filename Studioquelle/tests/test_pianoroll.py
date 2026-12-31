"""Instrumentenspuren im Editor, Projekt und fertigen Audiomix."""
from dataclasses import replace
import gc
import json
from pathlib import Path
import sys
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import soundfile as sf

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from arrangement import LEFT
from autoexport import export_mix
from autoexport import timeline
import instrumente
from instrumente import BASSES, DRUMS, ELECTRIC, NEW_SOUNDS, Note, OLD_SOUNDS, PIANO, SOUNDS, retime
from klangabgleich import loudness
import kurve
import sampler
from mischpult import Asset, Clip, Mixer, RATE, Track, load_project, save_project
from pianoroll import KEY, ROW
from songstudio import Studio
import schnitt
import vorhoeren


def tone(*args):
    """Mono sum of one note, as heard on a phone."""
    return instrumente.tone(*args).mean(axis=1)


def treble(samples):
    spectrum = abs(np.fft.rfft(samples*np.hanning(len(samples))))**2
    return spectrum[round(1500*len(samples)/RATE):].sum()/spectrum.sum()


# Drums and moving sounds have no steady pitch to measure.
PITCHED = tuple(s for s in SOUNDS+OLD_SOUNDS if s not in DRUMS+("808 Slide","Riser","Hi-Hat offen"))


class InstrumentTests(unittest.TestCase):
    def test_sounds_are_in_tune_and_balanced_across_the_keyboard(self):
        for sound in PITCHED:
            levels = []
            for pitch in range(28,53,3) if sound in BASSES else range(48,91,3):
                with self.subTest(sound=sound,pitch=pitch):
                    note = tone(sound,pitch,RATE)
                    levels.append(loudness(note.astype(float)))
                    hz = 440*2**((pitch-69)/12)
                    size = 2**19
                    spectrum = abs(np.fft.rfft(note*np.hanning(RATE),size))
                    # The second partial carries the pitch of low recorded strings.
                    cents = []
                    for k in (1,2):
                        low, high = (round(k*hz*f*size/RATE) for f in (.975,1.025))
                        peak = low+np.argmax(spectrum[low:high])
                        cents.append(abs(1200*np.log2(peak*RATE/size/(k*hz))))
                    self.assertLess(min(cents),6)
            self.assertLess(max(levels)-min(levels),4.5,sound)

    def test_recorded_notes_speak_immediately(self):
        for sound in sampler.MODELS:
            for pitch in range(28,53) if sound in BASSES else range(40,90):
                attack = abs(tone(sound,pitch,RATE//5))
                self.assertLess(np.argmax(attack > .15*attack.max()),.008*RATE,(sound,pitch))

    def test_piano_is_stereo_changes_with_the_touch_and_rings_on(self):
        self.assertEqual(len(sampler.regions()["Klavier"][1]),100)
        for pitch in range(24,97,4):
            for velocity in (40,70,96,120):
                note = instrumente.tone("Klavier",pitch,RATE,velocity)
                self.assertEqual(note.shape,(RATE,2))
                self.assertLess(np.corrcoef(note.T)[0,1],.98)
                # The microphones must not cancel each other on a phone.
                self.assertGreater(np.std(note.mean(axis=1)),.84*np.sqrt(np.mean(note**2)),pitch)
        soft, hard = (treble(tone("Klavier",60,RATE,v)) for v in (40,120))
        self.assertGreater(hard,2*soft)
        # A key held longer than its recording fades on without a jump or a gap.
        for pitch in (24,60,96):
            held = instrumente.tone("Klavier",pitch,14*RATE)
            level = 20*np.log10(np.sqrt(np.add.reduceat((held**2).mean(axis=1),np.arange(0,12*RATE,RATE)))+1e-9)
            self.assertLess(np.diff(level).max(),2,pitch)
            if pitch < 90:  # the highest strings die away within a second
                self.assertGreater(np.diff(level[:10]).min(),-22,pitch)

    def test_pluck_opens_bright_and_pad_swells_in_stereo(self):
        for pitch in (48,60,72):
            note = tone("Pluck",pitch,RATE)
            self.assertGreater(treble(note[:4096]),8*treble(note[RATE//2:RATE//2+4096]))
            self.assertGreater(np.std(note[:4096]),3*np.std(note[-9000:-2000]))
            pad = tone("Fläche",pitch,2*RATE)
            self.assertLess(np.std(pad[:1000]),.2*np.std(pad[RATE:]))
        for sound in ("Pluck","Fläche"):
            left, right = instrumente.tone(sound,60,RATE).T
            self.assertLess(np.corrcoef(left,right)[0,1],.9)
            # Nothing may vanish when a club system or phone sums both channels.
            self.assertGreater(np.std(left+right),1.6*np.std(left))
            self.assertGreater(treble(tone(sound,60,RATE,96,90)),4*treble(tone(sound,60,RATE,96,20)))

    def test_synthesizers_do_not_alias(self):
        for sound in ("Pluck","Fläche","Bass"):
            note = instrumente.tone(sound,93,RATE,127,100)[:,0]
            spectrum = abs(np.fft.rfft(note*np.blackman(RATE)))
            # Reflections of missing overtones would land below the fundamental.
            self.assertLess(spectrum[200:1500].max(),.003*spectrum.max(),sound)

    def test_bass_sources_do_not_change_in_the_upper_register(self):
        raw = sampler.sample
        with patch("sampler.sample",wraps=raw) as played:
            for sound, source in (("Bass",None),("808",None),("E-Bass","Finger"),("Pick-Bass","Pick")):
                played.reset_mock()
                for pitch in (24,36,44,45,51,52,60,69,96):
                    tone(sound,pitch,8371,93)
                self.assertEqual([call.args[0] for call in played.call_args_list],
                                 [source]*9 if source else [])

    def test_electronic_bass_holds_pitch_and_808_decays(self):
        for sound in ("Bass","808"):
            note = tone(sound,33,RATE)
            self.assertEqual(np.argmax(abs(np.fft.rfft(note))),55)
            first = np.std(note[2000:9000])
            last = np.std(note[-9000:-2000])
            if sound=="808":
                self.assertLess(last,.5*first)
            else:
                self.assertGreater(last,.75*first)
                self.assertLess(np.max(abs(note[:30])),.01)

    def test_every_sound_stops_with_its_tile(self):
        def heard(sound, seconds):
            """Seconds until the sound stays 35 dB below its peak."""
            pitch = 36 if sound in BASSES else 60
            audio = instrumente.synthesize(sound,(Note(0,round(seconds*RATE),pitch),),(55,40,0))
            level = np.sqrt([np.mean(part**2) for part in np.array_split(audio,max(1,len(audio)//441))])
            return np.nonzero(level > level.max()*10**(-35/20))[0][-1]*.01
        for sound in SOUNDS+OLD_SOUNDS:
            with self.subTest(sound=sound):
                self.assertLess(heard(sound,.1),.1+(.45 if sound in ("Fläche","Crash") else .25))
                if sound != "Hi-Hat":  # it is over sooner than any tile
                    self.assertLess(heard(sound,.05),heard(sound,.4)-.05)

    def test_drums_begin_alike_and_decay_by_themselves(self):
        for sound, tile in (("Kick",.1),("Clap",.1),("Hi-Hat",.03),("Hi-Hat offen",.1),("Crash",.8)):
            with self.subTest(sound=sound):
                n = round(tile*RATE)
                short, long, more = (instrumente.synthesize(sound,(Note(0,length,60),),(55,ring,0))
                                     for length, ring in ((n,40),(4*RATE,40),(4*RATE,80)))
                np.testing.assert_allclose(short[:n],long[:n],atol=1e-6)
                self.assertLess(np.argmax(abs(short).max(axis=1)),.1*RATE)
                self.assertLess(np.std(long[3*RATE:4*RATE]),.02*np.std(long[:n]))
                self.assertGreater(np.sum(more**2),1.2*np.sum(long**2))

    def test_a_crash_stops_with_its_tile(self):
        def level(audio, seconds):
            at = round(seconds*RATE)
            return np.std(audio[at:at+2000])
        short, long = (instrumente.synthesize("Crash",(Note(0,round(s*RATE),60),),(52,56,0)) for s in (.8,4))
        # While the tile lasts both ring alike. Then the short one is damped without a click.
        np.testing.assert_allclose(short[:round(.8*RATE)],long[:round(.8*RATE)],atol=1e-6)
        self.assertLess(level(short,1.2),.05*level(long,1.2))
        self.assertLess(len(short),1.6*RATE)
        self.assertGreater(level(short,.85),.3*level(long,.85))
        # A long tile decays by itself, "Ausklang" makes that slower.
        dry = instrumente.synthesize("Crash",(Note(0,4*RATE,60),),(52,16,0))
        self.assertLess(level(long,2.5),.1*level(long,.1))
        self.assertGreater(level(long,1.5),3*level(dry,1.5))

    def test_riser_and_slide_follow_the_length_of_the_tile(self):
        for seconds in (1,4):
            n = seconds*RATE
            riser = instrumente.synthesize("Riser",(Note(0,n,60),),(55,40,0))
            levels = [np.std(riser[n*k//4:n*(k+1)//4]) for k in range(4)]
            self.assertEqual(levels,sorted(levels))
            self.assertLess(len(riser)-n,.2*RATE)
            slide = instrumente.synthesize("808 Slide",(Note(0,n,36),),(55,40,0)).mean(axis=1)
            for part, hz in ((slide[round(.2*n):round(.4*n)],65.41),(slide[round(.8*n):n],130.81)):
                spectrum = abs(np.fft.rfft(part*np.hanning(len(part)),2**18))
                self.assertAlmostEqual(np.argmax(spectrum)*RATE/2**18,hz,delta=2.5)

    def test_horns_hold_long_notes_and_scoop_into_them(self):
        note = tone("Bläser",60,8*RATE)
        self.assertGreater(np.std(note[6*RATE:7*RATE]),.7*np.std(note[RATE:2*RATE]))
        self.assertLess(np.std(note[:200]),.3*np.std(note[RATE:2*RATE]))

    def test_removed_sounds_still_play_and_new_ones_need_a_newer_version(self):
        self.assertFalse(set(OLD_SOUNDS)&set(SOUNDS))
        with tempfile.TemporaryDirectory() as folder:
            for sound in set(OLD_SOUNDS+NEW_SOUNDS+ELECTRIC+PIANO):
                path = Path(folder)/"Klang.songstudio"
                lane = Track.instrument_track("Spur",sound).with_notes([Note(0,RATE//2,48)])
                save_project(path,[lane])
                with ZipFile(path) as archive:
                    version = json.loads(archive.read("projekt.json"))["version"]
                if sound in ("Riser","808 Slide","Hi-Hat offen"):
                    self.assertNotIn(sound,SOUNDS)
                self.assertEqual(version,13 if sound in PIANO else 12 if sound in ELECTRIC else 10 if sound in NEW_SOUNDS else 7)
                loaded, = load_project(path)
                self.assertEqual(loaded.instrument,sound)
                self.assertGreater(abs(loaded.asset.samples).max(),.01)

    def test_driven_guitar_shares_one_amplifier_and_keeps_curves_and_touch(self):
        def play(*notes, timbre=(55,40,0)):
            return instrumente.synthesize("Zerrgitarre",notes,timbre)
        def loud(samples, a, b):
            return 20*np.log10(np.std(samples[round(a*RATE):round(b*RATE)]))
        fifth = [Note(0,2*RATE,p) for p in (40,47)]
        chord = play(*fifth)
        # Two strings in one amplifier make new tones, here the octave below the root.
        def below(samples):
            part = samples[RATE//4:RATE+RATE//4].mean(axis=1)*np.hanning(RATE)
            return np.abs(np.fft.rfft(part))[38:45].max()
        self.assertGreater(below(chord),5*below(sum(play(n) for n in fifth)))
        self.assertLess(np.abs(chord).max(),.9)
        # The distortion evens out the input, but not the curve and the touch.
        rise = kurve.PRESETS["Lauter"]
        gains = 20*np.log10(kurve.envelope(rise,2*RATE,2*RATE))
        louder = play(*(replace(n,curve=rise) for n in fifth))
        for at in (.4,1.,1.7):
            change = loud(louder,at,at+.1)-loud(chord,at,at+.1)
            self.assertAlmostEqual(change,gains[round((at+.05)*RATE)],delta=.7)
        self.assertGreater(loud(play(Note(0,RATE,40,120)),0,1),loud(play(Note(0,RATE,40,50)),0,1)+4)
        # A string that is turned down fades from the chord and leaves the others alone.
        silent = play(fifth[0],replace(fifth[1],curve=((0,0),(100,0))))
        self.assertAlmostEqual(loud(silent,.3,1.5),loud(play(fifth[0]),.3,1.5),delta=.5)
        # Both guitars are stereo, start and end in silence and add no disharmonic noise.
        for sound in ELECTRIC:
            for pitch in (28,40,64,88):
                data = instrumente.synthesize(sound,(Note(0,2*RATE,pitch),),(55,40,0))
                self.assertGreater(np.std(data[:,0]-data[:,1]),.002)
                self.assertLess(np.abs(data[[0,-1]]).max(),1e-3)
                part = data[RATE//2:RATE+RATE//2].mean(axis=1)*np.blackman(RATE)
                power = np.abs(np.fft.rfft(part))**2
                hz = 440*2**((pitch-69)/12)
                at = np.arange(len(power))
                foreign = (np.abs(at-np.rint(at/hz)*hz) > min(12,hz*.4))&(at > 30)
                self.assertLess(power[foreign].sum()/power.sum(),1e-4)

    def test_curve_runs_over_every_note_and_keeps_its_last_value(self):
        rise = kurve.PRESETS["Lauter"]
        for length in (RATE//2,3*RATE):
            notes = (Note(0,length,60,96,rise),Note(length,2*length,64,96,rise))
            sound = instrumente.synthesize("Fläche",notes,(55,0,0)).mean(axis=1)
            plain = instrumente.synthesize("Fläche",tuple(replace(n,curve=()) for n in notes),(55,0,0)).mean(axis=1)
            for start in (0,length):
                early, late = (np.std(sound[start+round(a*length):start+round(b*length)]) for a,b in ((.15,.3),(.8,.98)))
                self.assertGreater(late,4*early)
            np.testing.assert_allclose(sound[2*length:],plain[2*length:],atol=1e-6)
        self.assertEqual(kurve.checked([[0,100],[40,100],[100,100]]),())
        for wrong in ([[0,0]],[[0,0],[50,101],[100,0]],[[0,0],[0,5],[100,0]],[[5,0],[100,0]],[[0,.5],[100,1]],"x"):
            with self.assertRaises(ValueError):
                kurve.checked(wrong)
        # Smooth, but never above or below the points that were set.
        for curve in kurve.PRESETS.values():
            line = kurve.values(curve,np.linspace(0,100,500))
            heights = [y for _,y in curve or kurve.STRAIGHT]
            self.assertGreaterEqual(line.min(),min(heights)-1e-9)
            self.assertLessEqual(line.max(),max(heights)+1e-9)

    def test_curves_belong_to_single_blocks_and_survive_cuts_and_saving(self):
        rise, fall = kurve.PRESETS["Lauter"], kurve.PRESETS["Leiser"]
        lane = Track.instrument_track("Melodie","Fläche").with_notes(
            [Note(0,2*RATE,60,96,rise),Note(2*RATE,3*RATE,62),Note(8*RATE,9*RATE,64,96,fall)])
        self.assertEqual([n.curve for n in lane.notes],[rise,(),fall])
        halves = schnitt.split(lane,(RATE,)).notes
        self.assertEqual([n.curve for n in halves[:2]],[((0,0),(100,50)),((0,50),(100,100))])
        self.assertEqual(lane.retimed(90).notes[0].curve,rise)
        self.assertEqual(schnitt.move([lane],[(0,8*RATE,10*RATE)],12*RATE,0)[0][0].notes[-1].curve,fall)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Kurve.songstudio"
            save_project(path,[lane])
            loaded, = load_project(path)
            self.assertEqual(loaded.notes,lane.notes)
            np.testing.assert_array_equal(Mixer().render([loaded])[0],Mixer().render([lane])[0])
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read("projekt.json"))["version"],11)

    def test_a_block_curve_runs_once_over_all_its_notes(self):
        fall, rise = kurve.PRESETS["Leiser"], kurve.PRESETS["Lauter"]
        beat = RATE//2
        plain = Track.instrument_track("Klavier","Klavier").with_notes([Note(k*beat,(k+1)*beat,60) for k in range(8)])
        clip, = plain.clips
        soft = plain.with_clips([replace(clip,curve=fall)])
        self.assertIs(soft.clips[0].asset,clip.asset)  # nothing is rendered again
        whole, quiet = (np.abs(Mixer().render([t])[0]).max(axis=1) for t in (plain,soft))
        ratios = [quiet[k*beat:(k+1)*beat].max()/whole[k*beat:(k+1)*beat].max() for k in range(8)]
        self.assertEqual(ratios,sorted(ratios,reverse=True))
        self.assertGreater(ratios[0],.8)
        self.assertLess(ratios[-1],.05)
        # Notes that overlap by a rounded sample do not count as held across the edge.
        rough = Track.instrument_track("Klavier","Klavier").with_notes([Note(k*beat,(k+1)*beat+1,60) for k in range(8)])
        spots = schnitt.places(rough,[(2*beat,4*beat)])
        self.assertEqual(spots,[(2*beat,4*beat,())])
        self.assertEqual([len(c.asset.score) for c in schnitt.shade(rough,spots,rise).clips],[2,2,4])
        # Every way to hear it sounds the same.
        import autoexport, vorhoeren
        mix = np.zeros((soft.sound_end,2),np.float32)
        vorhoeren.add_track(mix,soft)
        np.testing.assert_allclose(mix,Mixer().render([soft])[0],atol=1e-6)
        np.testing.assert_allclose(autoexport.timeline([soft],len(mix),2,True),mix,atol=1e-6)
        # It stays with its block, whatever is edited.
        self.assertEqual(soft.retimed(90).clips[0].curve,fall)
        self.assertEqual(soft.with_notes(soft.notes[1:]).clips[0].curve,fall)
        self.assertEqual([c.curve for c in schnitt.split(soft,(4*beat,)).clips],
                         [((0,100),(100,50)),((0,50),(100,0))])
        moved = schnitt.move([soft],[(0,clip.offset,clip.end)],20*beat,0)[0][0]
        self.assertEqual([c.curve for c in moved.clips],[fall])
        copy = schnitt.grab([Track.instrument_track("Neu","Klavier").with_notes([Note(0,beat,72)],blocks=[(0,beat)])],[(0,0,beat)])
        joined, _ = schnitt.paste([soft],(0,),2*beat,2*beat,copy)
        self.assertEqual([(c.end,c.curve) for c in joined[0].clips],[(clip.end,fall)])
        # A marked part gets the curve alone. No note is cut for it.
        spots = schnitt.places(plain,[(2*beat+beat//3,5*beat)])
        self.assertEqual(spots,[(2*beat,5*beat,())])
        part = schnitt.shade(plain,spots,rise)
        self.assertEqual([c.curve for c in part.clips],[(),rise,()])
        self.assertEqual(part.notes,plain.notes)
        self.assertEqual(schnitt.places(part,[(2*beat+beat//3,5*beat)]),[(2*beat,5*beat,rise)])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Blockkurve.songstudio"
            save_project(path,[part])
            loaded, = load_project(path)
            self.assertEqual([(c.offset,c.end,c.curve) for c in loaded.clips],[(c.offset,c.end,c.curve) for c in part.clips])
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read("projekt.json"))["version"],14)

    def test_velocity_changes_character_and_long_notes_decay(self):
        for sound in SOUNDS+OLD_SOUNDS:
            with self.subTest(sound=sound):
                pitch = 36 if sound in BASSES else 64
                quiet = tone(sound,pitch,RATE,32)
                hard = tone(sound,pitch,RATE,124)
                self.assertGreater(np.std(hard),np.std(quiet))
                self.assertLess(np.corrcoef(quiet,hard)[0,1],.9999)
                for key in (24,96):
                    sustained = tone(sound,key,3*RATE)
                    self.assertTrue(np.all(np.isfinite(sustained)))
                    self.assertGreater(np.max(np.abs(sustained)),.01)

    def test_release_plays_past_key_up_without_moving_notes(self):
        notes = (Note(0,RATE//4,60),Note(RATE//4,RATE//2,67))
        piano = Track.instrument_track("Piano","E-Piano").with_notes(notes,timbre=(74,70,44))
        samples = Mixer().render([piano])[0]
        self.assertEqual(piano.notes,notes)
        # Both notes share one clip that spans the whole bar, like an audio clip.
        self.assertEqual([(c.offset,c.end) for c in piano.clips],[(0,piano.bar)])
        self.assertGreater(piano.takes()[0].end,RATE//2)
        self.assertGreater(np.std(samples[RATE//2:]),.001)
        self.assertGreater(np.std(samples[:,0]-samples[:,1]),.001)
        np.testing.assert_allclose(samples,vorhoeren.original([piano])[0])
        np.testing.assert_allclose(samples,timeline([piano],len(samples),2,True))
        dry = piano.with_notes(notes,timbre=(74,0,0))
        self.assertLess(dry.sound_end,piano.sound_end)
        self.assertEqual(dry.asset.samples.shape[1],1)
        edited = piano.with_notes(notes+(Note(5*RATE,6*RATE,71),))
        self.assertIs(edited.asset,piano.asset)
        self.assertEqual(len(edited.clips),2)
        with self.assertRaises(ValueError):
            replace(piano,timbre=(50,200,0))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Klang.songstudio"
            save_project(path,[piano])
            loaded, = load_project(path)
            self.assertEqual(loaded.timbre,piano.timbre)
            np.testing.assert_array_equal(samples,Mixer().render([loaded])[0])

    def test_pitch_and_envelope(self):
        for sound in SOUNDS+OLD_SOUNDS:
            data = tone(sound,69,RATE)
            self.assertEqual(len(data),RATE)
            self.assertEqual(data[0],0)
            self.assertEqual(data[-1],0)
            if sound in PITCHED:
                # Through a pickup the octave can be louder than the root.
                loudest = np.argmax(np.abs(np.fft.rfft(data)))
                self.assertAlmostEqual(loudest/2 if sound in ELECTRIC and loudest > 600 else loudest,440,delta=2)
        with self.assertRaises(ValueError):
            Note(0,0,45)
        with self.assertRaises(ValueError):
            Note(20,40,400)
        with self.assertRaises(ValueError):
            tone("Bass",36,RATE*1000)

    def test_score_roundtrip_and_export(self):
        bass = Track.instrument_track("Bass","Bass",98).with_notes([
            Note(0,RATE,36,55),Note(RATE,2*RATE,43)])
        keys = Track.instrument_track("Melodie","E-Piano",98).with_notes([
            Note(RATE//2,RATE,60),Note(RATE//2,3*RATE//2,67,124)])
        empty = Track.instrument_track("Leer","Pluck",98)
        original = Mixer().render([bass,keys])[0]
        self.assertEqual(original.shape,(max(bass.sound_end,keys.sound_end),2))
        self.assertGreater(len(original),2*RATE)
        np.testing.assert_allclose(original,vorhoeren.original([bass,keys])[0])
        base = Mixer().render([bass,replace(keys,mute=True)])[0]
        np.testing.assert_allclose(original[:RATE//2],base[:RATE//2])
        self.assertGreater(np.max(np.abs(original-base)),.05)
        np.testing.assert_allclose(base,Mixer().render([replace(bass,solo=True),keys])[0])
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)/"Demo.songstudio"
            save_project(project,[bass,keys,empty])
            with ZipFile(project) as archive:
                self.assertEqual(archive.namelist(),["projekt.json"])
            tracks = load_project(project)
            for before, after in zip((bass,keys,empty),tracks):
                self.assertEqual(after.notes,before.notes)
                self.assertEqual(after.instrument,before.instrument)
                self.assertEqual(after.bpm,98)
            for ext in (".wav",".mp3"):
                dest = project.with_suffix(ext)
                export_mix(dest,tracks,Mixer())
                data, rate = sf.read(dest)
                self.assertEqual(rate,RATE)
                self.assertEqual(data.shape,original.shape)
                self.assertGreater(np.corrcoef(original[:,0],data[:,0])[0,1],.98)
                if ext==".wav":
                    np.testing.assert_allclose(data,original,atol=2e-7)

    def test_slicing_chords_timing_and_paste(self):
        notes = (Note(0,RATE,60),Note(RATE//2,2*RATE,64))
        t = Track.instrument_track("Melodie","Pluck").with_notes(notes)
        self.assertEqual(len(t.clips),1)
        self.assertEqual(t.notes,notes)
        result = t.with_clips(schnitt.section(t.clips,RATE//2,2*RATE,-RATE//2))
        self.assertEqual(result.notes,(Note(0,RATE//2,60),Note(0,3*RATE//2,64)))
        self.assertEqual(tuple(retime(notes,120,60)),(Note(0,2*RATE,60),Note(RATE,4*RATE,64)))
        with self.assertRaises(ValueError):
            t.with_clips([Clip(Asset(np.zeros((500,1),np.float32)),0,500,0)])

    def test_note_clips_split_move_grow_and_save_like_audio_clips(self):
        bar = 2*RATE
        notes = (Note(0,RATE,60),Note(RATE,bar,62),Note(3*bar,3*bar+RATE,64))
        t = Track.instrument_track("Bass 1","Bass").with_notes(notes)
        # A gap of a whole bar separates two clips. Each clip spans whole bars.
        self.assertEqual([(c.offset,c.end) for c in t.clips],[(0,bar),(3*bar,4*bar)])
        self.assertEqual(t.notes,notes)
        split = schnitt.split(t,(RATE,))
        self.assertEqual([(c.offset,c.end) for c in split.clips],[(0,RATE),(RATE,bar),(3*bar,4*bar)])
        self.assertEqual(split.notes,notes)
        (moved,),_ = schnitt.move([split],[(0,RATE,bar)],2*bar,0)
        self.assertEqual([(c.offset,c.end) for c in moved.clips],[(0,RATE),(2*bar,2*bar+RATE),(3*bar,4*bar)])
        self.assertEqual(moved.notes,(Note(0,RATE,60),Note(2*bar,2*bar+RATE,62),Note(3*bar,3*bar+RATE,64)))
        # Roll edits: a note grows its clip, a loose note gets its own bar, an emptied clip goes.
        edited = moved.with_notes((Note(0,RATE+100,60),Note(2*bar,2*bar+RATE,62),
                                   Note(3*bar,3*bar+RATE,64),Note(5*bar+10,5*bar+RATE,67)))
        self.assertEqual([(c.offset,c.end) for c in edited.clips],
                         [(0,RATE+100),(2*bar,2*bar+RATE),(3*bar,4*bar),(5*bar,6*bar)])
        self.assertEqual(len(edited.with_notes(edited.notes[1:]).clips),3)
        # A note across two clips joins them.
        joined = edited.with_notes(edited.notes+(Note(2*bar+100,3*bar+100,70),))
        self.assertEqual([(c.offset,c.end) for c in joined.clips][1],(2*bar,4*bar))
        slow = moved.retimed(60)
        self.assertEqual([(c.offset,c.end) for c in slow.clips],[(0,bar),(4*bar,4*bar+bar),(6*bar,8*bar)])
        self.assertEqual(slow.bpm,60)
        self.assertEqual(slow.notes[1],Note(4*bar,5*bar,62))
        with tempfile.TemporaryDirectory() as folder:
            plain, edited_path = Path(folder)/"plain.songstudio", Path(folder)/"moved.songstudio"
            save_project(plain,[t])
            save_project(edited_path,[moved])
            for path, version, track in ((plain,7,t),(edited_path,8,moved)):
                with ZipFile(path) as archive:
                    manifest = __import__("json").loads(archive.read("projekt.json"))
                self.assertEqual(manifest["version"],version)
                self.assertEqual("blocks" in manifest["tracks"][0],version==8)
                loaded, = load_project(path)
                self.assertEqual([(c.offset,c.end) for c in loaded.clips],[(c.offset,c.end) for c in track.clips])
                self.assertEqual(loaded.notes,track.notes)
        mix = Mixer().render([moved])[0]
        self.assertGreater(np.std(mix[2*bar:2*bar+RATE]),.001)
        self.assertLess(np.std(mix[bar+RATE//2:2*bar-RATE//4]),np.std(mix[2*bar:2*bar+RATE])/20)


    def test_custom_sound_is_tuned_played_at_every_pitch_and_saved(self):
        t = np.arange(int(.6*RATE))/RATE
        hz = 220*2**(30/1200)
        snippet = np.r_[np.zeros(2000), np.sin(2*np.pi*hz*t)*np.exp(-3*t), np.zeros(9000)]
        sample = instrumente.Sample.imported(np.c_[snippet, .5*snippet].astype(np.float32), "Chop")
        self.assertEqual((sample.root, sample.cents, sample.name), (57, 30, "Chop"))
        self.assertLess(len(sample.samples), len(snippet)-9000)
        self.assertAlmostEqual(float(np.abs(sample.samples).max()), .7, places=3)
        for pitch in (45, 57, 64, 76):
            played = instrumente.tone(sample, pitch, RATE//2, 96, 55, 100)
            self.assertEqual(played.shape[1], 2)
            spectrum = abs(np.fft.rfft(played[:, 0]*np.hanning(len(played)), 2**19))
            peak = np.argmax(spectrum)*RATE/2**19
            self.assertLess(abs(1200*np.log2(peak/(440*2**((pitch-69)/12)))), 5, pitch)
        noise = np.random.default_rng(3).standard_normal((RATE//4, 1)).astype(np.float32)
        self.assertEqual(instrumente.Sample.imported(noise).root, 60)
        with self.assertRaises(ValueError):
            instrumente.Sample.imported(np.zeros((RATE, 1), np.float32))
        with self.assertRaises(ValueError):
            instrumente.Sample(np.zeros((RATE*21, 1), np.float32))
        with self.assertRaises(ValueError):
            Track.instrument_track("Leer", instrumente.CUSTOM)

        lane = Track.instrument_track("Chop", instrumente.CUSTOM, sample=sample)
        lane = lane.with_notes((Note(0, RATE//4, 57), Note(RATE//2, RATE, 69, 80)))
        self.assertEqual(lane.notes[1].pitch, 69)
        audio = lane.clips[0].asset.samples
        self.assertGreater(np.abs(audio[RATE//2+2000:RATE//2+6000]).max(), .1)
        piano = lane.with_notes(lane.notes, "E-Piano")
        self.assertIs(piano.sample, sample)
        self.assertIs(piano.with_notes(piano.notes, instrumente.CUSTOM).voice, sample)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"klang.songstudio"
            save_project(path, (lane, replace(lane, name="Kopie"), piano))
            with ZipFile(path) as archive:
                import json
                manifest = json.loads(archive.read("projekt.json"))
                self.assertEqual(manifest["version"], 9)
                self.assertEqual(manifest["tracks"][0]["sample"],
                                 dict(file="klaenge/0.wav", root=57, cents=30, name="Chop"))
                self.assertEqual(manifest["tracks"][1]["sample"]["file"], "klaenge/0.wav")
                self.assertNotIn("sample", manifest["tracks"][2])
                self.assertEqual(len([n for n in archive.namelist() if n.startswith("klaenge/")]), 1)
            loaded = load_project(path)
            self.assertEqual(loaded[0].notes, lane.notes)
            self.assertEqual((loaded[0].sample.root, loaded[0].sample.cents), (57, 30))
            np.testing.assert_array_equal(loaded[0].sample.samples, sample.samples)
            np.testing.assert_allclose(loaded[0].clips[0].asset.samples, audio, atol=1e-6)
            self.assertIsNone(loaded[2].sample)
            save_project(path, (piano,))
            with ZipFile(path) as archive:
                self.assertLess(json.loads(archive.read("projekt.json"))["version"], 9)


class RollTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.app = Studio(self.root)
        self.addCleanup(self.close)
        self.root.geometry("940x620")
        self.root.update()
        for target in ("pianoroll.audio_rate","transport.audio_rate","pianoroll.sd.play",
                       "pianoroll.sd.stop","transport.sd.OutputStream"):
            mock = patch(target,return_value=(RATE,2)) if target.endswith("rate") else patch(target)
            mock.start()
            self.addCleanup(mock.stop)
        self.app.track_menu.invoke("Bass")
        self.root.update()
        self.roll = self.app.roll
        self.canvas = self.roll.canvas
        self.assertEqual(self.roll.track.instrument,"Bass")
        self.clock = 1000

    def close(self):
        self.app.stop()
        self.app.closed = True
        self.app.executor.shutdown(wait=True,cancel_futures=True)
        self.app.files.shutdown(wait=True,cancel_futures=True)
        self.root.destroy()
        # Collect Tk objects here. A worker thread of the next window must not free them.
        del self.app, self.roll, self.canvas, self.root
        gc.collect()

    def gesture(self,x,y,dx=0,dy=0):
        self.clock += 1000
        self.canvas.event_generate("<Button-1>",x=x,y=y,time=self.clock)
        if dx or dy:
            self.canvas.event_generate("<B1-Motion>",x=x+dx,y=y+dy,time=self.clock+20)
        self.canvas.event_generate("<ButtonRelease-1>",x=x+dx,y=y+dy,time=self.clock+50)
        self.root.update()

    def key(self,key):
        # Windows does not dispatch synthetic keystrokes to a background Tk window.
        self.canvas.focus_force()
        self.root.update()
        self.assertIs(self.root.focus_get(),self.canvas)
        self.canvas.event_generate(key)
        self.root.update()

    def test_both_edges_frame_selection_group_move_and_erase(self):
        roll = self.roll
        y = roll.y(36)+10
        for k in (1,2):
            self.gesture(KEY+roll.beat_px*k+5,y)
        self.assertEqual(roll.notes,(Note(RATE//2,3*RATE//4,36),Note(RATE,5*RATE//4,36)))
        # The left edge moves the start, the end stays.
        self.gesture(int(roll.x(RATE//2))+2,y,-38)
        self.assertEqual(roll.notes[0],Note(RATE//4,3*RATE//4,36))
        # The select tool frames notes and never creates one.
        roll.set_tool("select")
        self.gesture(KEY+2,roll.y(40)+5,roll.beat_px*3,6*ROW)
        self.assertEqual(len(roll.notes),2)
        self.assertEqual(roll.selection,set(roll.notes))
        self.assertIn("2 Noten markiert",roll.hint["text"])
        # Dragging one marked note moves all of them.
        before = roll.notes
        middle = int((roll.x(RATE)+roll.x(5*RATE//4))/2)
        self.gesture(middle,y,roll.beat_px)
        self.assertEqual(roll.notes,tuple(sorted(n.shift(RATE//2) for n in before)))
        # Both edges of all marked notes change together.
        self.gesture(int(roll.x(roll.notes[1].end))-2,y,38)
        self.assertEqual([n.end-n.start for n in roll.notes],[3*RATE//4,RATE//2])
        # In the draw tool Ctrl adds a frame to the marking.
        roll.set_tool("draw")
        first, second = roll.notes
        self.gesture(int(roll.x(first.start))+20,y)
        self.assertEqual(roll.selection,{first})
        self.clock += 1000
        x = int(roll.x(second.start))-4
        self.canvas.event_generate("<Button-1>",x=x,y=y-ROW,time=self.clock,state=4)
        self.canvas.event_generate("<B1-Motion>",x=x+60,y=y+ROW,time=self.clock+20,state=4)
        self.canvas.event_generate("<ButtonRelease-1>",x=x+60,y=y+ROW,time=self.clock+50,state=4)
        self.root.update()
        self.assertEqual(roll.selection,{first,second})
        self.assertEqual(len(roll.notes),2)
        # A right drag deletes every note it touches, undone in one step.
        self.canvas.event_generate("<Button-3>",x=int(roll.x(first.start))+10,y=y)
        self.canvas.event_generate("<B3-Motion>",x=int(roll.x(second.start))+10,y=y)
        self.canvas.event_generate("<ButtonRelease-3>",x=int(roll.x(second.start))+10,y=y)
        self.root.update()
        self.assertEqual(roll.notes,())
        self.key("<Control-z>")
        self.assertEqual(roll.notes,(first,second))
        # Ctrl+click never zooms. The keys Ctrl+1 and Ctrl+3 still do.
        width = roll.beat_px
        self.key("<Control-Key-1>")
        self.assertGreater(roll.beat_px,width)

    def test_new_note_after_deleting_a_long_one_is_one_grid_step(self):
        roll = self.roll
        y = roll.y(36)+10
        self.gesture(KEY+5,y,4*roll.beat_px)
        self.assertGreater(roll.notes[0].end,RATE)
        self.canvas.event_generate("<Button-3>",x=KEY+20,y=y)
        self.canvas.event_generate("<ButtonRelease-3>",x=KEY+20,y=y)
        self.root.update()
        self.assertEqual(roll.notes,())
        self.gesture(KEY+6*roll.beat_px+3,roll.y(40)+10)
        self.assertEqual(len(roll.notes),1)
        self.assertEqual(roll.notes[0].end-roll.notes[0].start,RATE//4)

    def test_empty_instrument_switch_centres_bass_register(self):
        roll = self.roll
        roll.set_sound("E-Piano")
        self.assertEqual(roll.top-roll.rows()//2,60)
        roll.set_sound("808")
        self.assertEqual(roll.top-roll.rows()//2,36)
        self.gesture(KEY+4,roll.y(36)+10)
        original = roll.notes
        self.assertEqual(original[0].pitch,36)
        for sound in BASSES:
            roll.set_sound(sound)
            self.assertEqual(roll.notes,original)
        offered = roll.sound.cget("values")
        self.assertEqual(tuple(offered[:len(SOUNDS)]),SOUNDS)
        # These are no longer on offer, but a track that has one still shows it.
        for sound in OLD_SOUNDS:
            roll.set_sound(sound)
            self.assertNotIn(sound,offered)
            self.assertEqual(roll.sound.get(),sound)

    def test_grid_and_background_follow_the_notes(self):
        app, beat = self.app, RATE//2
        lane = lambda name,sound,*notes: Track.instrument_track(name,sound).with_notes(notes)
        app.stop()
        self.roll.leave()
        app.change((lane("Lead","Pluck",Note(0,beat,60),Note(beat,beat+beat//4,62)),
                    lane("Bass","Bass",Note(0,beat,40)),
                    lane("Kick","Kick",Note(0,beat//4,60)),
                    replace(lane("Still","Pluck",Note(0,beat,70)),mute=True)),0)
        app.open_roll(1)
        self.root.update()
        self.assertEqual((app.roll.grid_box.get(),app.roll.division),("1/8",2))
        app.roll.leave()
        app.open_roll(0)
        self.root.update()
        roll = app.roll
        self.assertEqual((roll.grid_box.get(),roll.division),("1/16",4))
        shown = lambda: sorted(n.pitch for n,_ in roll.ghosts)
        self.assertEqual(shown(),[40,60])  # muted tracks only when picked
        self.assertEqual(len({color for _,color in roll.ghosts}),2)

        def pick(text):
            roll.ghost_entries()
            menu = roll.ghost_menu
            menu.invoke(next(i for i in range(menu.index("end")+1)
                             if menu.type(i)!="separator" and menu.entrycget(i,"label")==text))
            self.root.update()
            menu.dismiss()
        pick("Bass")
        self.assertEqual(shown(),[40])
        pick("Still")
        self.assertEqual(shown(),[40,70])
        pick("Bass")
        self.assertEqual(shown(),[70])
        pick("Keine")
        self.assertEqual(shown(),[])
        # The choice stays for the next track.
        pick("Kick")
        roll.leave()
        app.open_roll(1)
        self.root.update()
        self.assertEqual([n.pitch for n,_ in app.roll.ghosts],[60])
        self.roll = app.roll

    def test_every_grid_holds_its_notes(self):
        grid = lambda *notes: instrumente.finest_grid([Note(round(a*RATE/2),round((a+b)*RATE/2),60) for a,b in notes],RATE/2)
        self.assertEqual(instrumente.finest_grid([],RATE/2),"1/8")
        self.assertEqual(grid((0,1),(1,.5)),"1/8")
        self.assertEqual(grid((0,1),(1.25,.5)),"1/16")
        self.assertEqual(grid((0,1),(1,.25)),"1/16")
        self.assertEqual(grid((0,.125)),"1/32")
        self.assertEqual(grid((0,1/3),(1/3,1/3)),"Triolen")
        self.assertEqual(grid((.09,.25),(1.59,1)),"1/16")
        # The end counts as well, and one note that lies on no grid does not spoil it.
        self.assertEqual(grid((0,1),(1,.375)),"1/32")
        self.assertEqual(grid((0,1),(1.125,1)),"1/32")
        self.assertEqual(grid((0,1),(1.125,.5),(2.06,.5)),"1/32")
        # Notes rarely end right on a line. The closest one decides: 5/32, 3.4/32, 11.2/32.
        self.assertEqual(grid((0,1),(1,.625)),"1/32")
        self.assertEqual(grid((0,1),(1,.425)),"1/32")
        self.assertEqual(grid((0,1.4),(2,1)),"1/32")
        self.assertEqual(grid((.09,.625),(1.59,1)),"1/32")
        self.assertEqual(grid((0,.7),(1,1)),"1/16")
        # A note played a little short and the rest of a cut do not make it finer.
        self.assertEqual(grid((0,.45),(1,.96),(2,.002)),"1/8")

    def test_notes_travel_between_piano_rolls_and_refine_the_grid(self):
        app, roll = self.app, self.roll
        beat = RATE//2
        roll.edit((Note(0,beat,40),Note(beat,beat+round(beat/8),43)))
        self.assertEqual(roll.grid_box.get(),"1/32")
        self.key("<Control-a>")
        self.key("<Control-c>")
        roll.leave()
        app.track_menu.invoke("Melodie")
        self.root.update()
        self.roll = roll = app.roll
        self.canvas = roll.canvas
        self.assertEqual((app.roll.index,roll.grid_box.get()),(1,"1/8"))
        roll.mouse_x = KEY+roll.beat_px*4+5
        self.key("<Control-v>")
        self.assertEqual([(n.start,n.pitch) for n in roll.notes],[(4*beat,40),(5*beat,43)])
        self.assertEqual((roll.grid_box.get(),roll.division),("1/32",8))
        # A grid chosen by hand stays.
        roll.set_grid("1/4")
        roll.edit(roll.notes+(Note(8*beat,8*beat+round(beat/8),50),))
        self.assertEqual(roll.division,1)

    def test_a_phrase_from_the_overview_keeps_its_rest_and_beat(self):
        app, roll = self.app, self.roll
        beat = RATE//2
        roll.edit((Note(round(2.25*beat),3*beat,40),))
        roll.leave()
        app.selected, app.rows, app.region = 0,(0,),(2*beat+30,4*beat)
        app.range_edit("copy")
        app.cursor = 6*beat
        app.open_roll(0)
        self.root.update()
        self.roll, self.canvas = app.roll, app.roll.canvas
        self.key("<Control-v>")
        self.assertEqual([n.start for n in app.roll.notes],[round(2.25*beat),round(6.25*beat)])

    def test_pause_in_the_piano_roll(self):
        app, roll = self.app, self.roll
        roll.edit((Note(0,RATE,40),Note(4*RATE,5*RATE,43)))
        while app.rendering:
            app.executor.submit(lambda:None).result(timeout=10)
            app.advance()
        roll.play_song()
        app.transport.position = 2*RATE
        roll.shortcut("<p>")
        self.assertTrue(app.paused)
        self.assertIn("Pause bei",roll.hint["text"])
        with patch("pianoroll.sd.play") as heard:
            roll.hear(40)  # keys can be tried out meanwhile
            heard.assert_called_once()
        roll.shortcut("<space>")
        self.assertEqual((app.paused,app.transport.location()),(False,2*RATE))
        roll.pause.invoke()
        roll.play.invoke()
        self.assertEqual((app.transport.mode,app.cursor),("",0))

    def test_edit_return_reopen(self):
        app, roll = self.app, self.roll
        y = roll.y(36)+10
        self.gesture(KEY+5,y)
        self.assertEqual(roll.notes,(Note(0,RATE//4,36),))
        self.gesture(KEY+36,y,38)
        self.assertEqual(roll.notes,(Note(0,RATE//2,36),))
        self.gesture(KEY+12,y,76,-2*ROW)
        self.assertEqual(roll.notes,(Note(RATE//2,RATE,38),))
        roll.set_velocity("Leise")
        self.assertEqual(roll.notes[0].velocity,55)
        self.key("<Control-d>")
        self.assertEqual(len(roll.notes),2)
        self.key("<Delete>")
        self.assertEqual(len(roll.notes),1)
        self.key("<Control-z>")
        self.assertEqual(len(roll.notes),2)
        self.key("<Control-y>")
        self.assertEqual(len(roll.notes),1)
        self.key("<Control-a>")
        self.key("<Control-c>")
        self.key("<Escape>")
        self.assertIsNone(app.roll)
        self.assertTrue(app.board.find_withtag("note"))
        app.track_menu.invoke("Melodie")
        self.root.update()
        other = app.roll
        self.assertEqual(tuple(n for n,_ in other.ghosts),app.tracks[0].notes)
        other.shortcut("<Control-v>")
        self.assertEqual(other.notes,(Note(0,RATE//2,38,55),))
        other.tempo.delete(0,"end")
        other.tempo.insert(0,"60")
        other.set_tempo()
        self.assertEqual(app.tracks[0].notes,(Note(RATE,2*RATE,38,55),))
        self.assertEqual(other.notes,(Note(0,RATE,38,55),))
        other.set_sound("Fläche")
        self.assertEqual(app.tracks[1].instrument,"Fläche")
        other.leave()
        self.root.update()
        # A click on the clip title selects the note clip. A double click opens it.
        app.board.event_generate("<Button-1>",x=app.x_at(RATE*3//2),y=app.row_tops[0]+10,time=20000)
        app.board.event_generate("<ButtonRelease-1>",x=app.x_at(RATE*3//2),y=app.row_tops[0]+10,time=20050)
        self.root.update()
        self.assertIsNone(app.roll)
        self.assertEqual(app.region,(app.tracks[0].clips[0].offset,app.tracks[0].clips[0].end))
        from types import SimpleNamespace
        app.double_click(SimpleNamespace(x=app.x_at(RATE*3//2),y=app.row_tops[0]+50,state=0))
        self.root.update()
        self.assertEqual(app.roll.notes,(Note(RATE,2*RATE,38,55),))
        self.assertEqual(app.roll.track.bpm,60)

    def wait(self):
        import time
        for _ in range(400):
            self.root.update()
            if not self.app.busy:
                return
            time.sleep(.02)
        self.fail("Hintergrundaufgabe hängt.")

    def test_custom_sound_from_menu_roll_and_panel(self):
        app, roll = self.app, self.roll
        t = np.arange(int(.4*RATE))/RATE
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Vocal Chop.wav"
            sf.write(path, np.sin(2*np.pi*440*t)*np.exp(-4*t), RATE)
            self.gesture(KEY+5,roll.y(36)+10)
            with patch("songstudio.filedialog.askopenfilename",return_value=str(path)):
                roll.set_sound("Klang laden …")
                self.wait()
                self.assertEqual(roll.track.instrument,instrumente.CUSTOM)
                self.assertEqual((roll.track.sample.root,roll.track.sample.name),(69,"Vocal Chop"))
                self.assertEqual(roll.notes[0].pitch,36)
                self.assertEqual(roll.sound.get(),instrumente.CUSTOM)
                roll.set_sound("Pluck")
                roll.set_sound(instrumente.CUSTOM)
                self.assertEqual(roll.track.instrument,instrumente.CUSTOM)
                self.key("<Control-z>")
                self.key("<Control-z>")
                self.assertEqual(roll.track.instrument,instrumente.CUSTOM)
                self.key("<Control-z>")
                self.assertEqual(roll.track.instrument,"Bass")
                roll.leave()
                self.root.update()
                app.instrument_commands(menu := tk.Menu(self.root))
                menu.invoke("Eigener Klang …")
                self.wait()
            self.assertEqual(len(app.tracks),2)
            self.assertEqual(app.tracks[1].name,"Vocal Chop")
            self.assertIs(app.roll.track,app.tracks[1])
            self.assertEqual(app.roll.top-app.roll.rows()//2,69)
            app.roll.leave()
            self.root.update()
            app.selected = 1
            app.set_root(57)
            self.assertEqual(app.tracks[1].sample.root,57)
            app.undo()
            self.assertEqual(app.tracks[1].sample.root,69)

    def test_paste_at_mouse_at_playhead_and_behind(self):
        app,roll = self.app,self.roll
        roll.paste()
        self.assertIn("Markiere zuerst",roll.hint["text"])
        self.gesture(KEY+5,roll.y(36)+10)
        self.gesture(KEY+45,roll.y(38)+10)
        step = RATE//4
        self.key("<Control-a>")
        self.key("<Control-c>")
        roll.mouse_x = None
        for count in (4,6):
            self.key("<Control-v>")
            self.assertEqual([n.start for n in roll.notes],[i*step for i in range(count)])
        roll.mouse_x = KEY+roll.beat_px*5+3
        self.key("<Control-v>")
        self.assertEqual([n.start for n in roll.notes][-2:],[10*step,11*step])
        # A playhead set after copying wins over the mouse.
        self.canvas.event_generate("<Button-1>",x=KEY+roll.beat_px*7,y=10,time=90000)
        self.canvas.event_generate("<ButtonRelease-1>",x=KEY+roll.beat_px*7,y=10,time=90050)
        roll.mouse_x = KEY+30
        self.key("<Control-v>")
        self.assertEqual([n.start for n in roll.notes][-2:],[14*step,15*step])
        # The same phrase is available in the overview.
        self.assertEqual([n.pitch for n in app.clipboard.lanes[0].notes],[36,38])
        roll.leave()
        app.selected,app.rows,app.region = -1,(),None
        app.range_edit("paste")
        self.assertEqual([n.pitch for n in app.tracks[1].notes],[36,38])

    def test_transport_and_live_edits(self):
        app,roll = self.app,self.roll
        def ready():
            while app.rendering:
                app.executor.submit(lambda:None).result(timeout=10)
                while not app.results.empty():
                    callback,result = app.results.get()
                    callback(result)

        self.gesture(KEY+5,roll.y(36)+10,60)
        self.gesture(KEY+5,roll.y(40)+10)
        self.assertEqual(len(roll.notes),2)
        ready()
        roll.toggle_loop()
        roll.play_song()
        self.assertEqual(app.transport.mode,"play")
        self.assertEqual(len(app.transport.audio),2*RATE)
        self.assertFalse(app.transport.audio[RATE:].any())
        roll.toggle_loop()
        self.assertEqual(len(app.transport.audio),roll.track.sound_end)
        self.assertGreater(roll.track.sound_end,RATE//2)
        roll.toggle_loop()
        self.gesture(KEY+160,roll.y(43)+10)
        ready()
        self.assertTrue(app.transport.audio[RATE:].any())
        roll.play_song()
        self.gesture(KEY+38,12,114)
        self.assertEqual(app.region,(RATE//4,RATE))
        roll.play_song()
        self.assertEqual(app.transport.loop_start,RATE//4)
        self.assertEqual(len(app.transport.audio),RATE)
        app.transport.position = RATE-50
        block = np.empty((400,2),np.float32)
        app.transport.send(block,len(block))
        np.testing.assert_array_equal(block[49:51],0)
        self.assertEqual(app.transport.position,RATE//4+350)
        roll.play_song()
        self.assertEqual(app.cursor,RATE//4)
        self.canvas.event_generate("<Button-3>",x=KEY+5,y=roll.y(36)+10)
        self.canvas.event_generate("<ButtonRelease-3>",x=KEY+5,y=roll.y(36)+10)
        self.assertEqual(len(roll.notes),2)

    def test_phrase_selection_and_timbre_controls(self):
        roll = self.roll
        roll.toggle_shape()
        self.root.update()
        self.assertTrue(roll.panel.winfo_ismapped())
        self.gesture(KEY+4,roll.y(36)+10)
        self.gesture(KEY+42,roll.y(38)+10)
        self.gesture(KEY+130,roll.y(42)+10)
        self.canvas.event_generate("<Shift-Button-1>",x=KEY+1,y=roll.y(39)+5)
        self.canvas.event_generate("<ButtonRelease-1>",x=KEY+80,y=roll.y(35)+10)
        self.assertEqual(len(roll.selection),2)
        roll.set_velocity(73)
        self.assertEqual([n.velocity for n in roll.notes],[73,73,96])
        roll.nudge(0,2)
        self.assertEqual([n.pitch for n in roll.notes],[38,40,42])
        roll.change_shape((72,66,0))
        self.assertEqual(roll.track.timbre,(72,66,0))
        roll.history(False)
        self.assertEqual(roll.track.timbre,(55,40,22))

    def test_curve_editor_changes_marked_notes_and_blocks(self):
        app, roll = self.app, self.roll
        a, b = Note(0,RATE//2,60), Note(RATE//2,RATE,64)
        far = Note(8*RATE,9*RATE,60)
        roll.edit((a,b,far))
        roll.toggle_curve()
        self.root.update()
        self.assertEqual(roll.curve_label.cget("text"),"Nächste neue Noten")
        roll.selection = {a}
        roll.draw()
        self.assertEqual(roll.curve_label.cget("text"),"1 markierte Note")
        editor = roll.curve_editor
        def drag(start, end):
            c = editor.canvas
            (x1,y1),(x2,y2) = map(editor.place_of,(start,end))
            for event,x,y in (("<Button-1>",x1,y1),("<B1-Motion>",x2,y2),("<ButtonRelease-1>",x2,y2)):
                c.event_generate(event,x=round(x),y=round(y))
        drag((0,100),(30,0))
        self.assertEqual([n.curve for n in roll.notes],[((0,0),(100,100)),(),()])
        drag((50,20),(50,20))
        self.assertEqual(len(roll.notes[0].curve),3)
        x,y = map(round,editor.place_of(roll.notes[0].curve[1]))
        editor.canvas.event_generate("<Button-3>",x=x,y=y)
        self.assertEqual(roll.notes[0].curve,((0,0),(100,100)))
        roll.selection = {a for a in roll.notes[:2]}
        roll.draw()
        self.assertTrue(editor.mixed)
        roll.leave()
        self.root.update()
        # In the overview the curve is for the marked block, without one for the whole track.
        first, second = app.tracks[app.selected].clips
        self.assertEqual(app.curve_label.cget("text"),"Alle Blöcke dieser Spur")
        app.region = (second.offset,second.end)
        app.range_overlay()
        self.root.update()
        self.assertEqual(app.curve_label.cget("text"),"Nur der markierte Block")
        app.curve_editor.presets[2].invoke()
        self.root.update()
        lane = app.tracks[app.selected]
        # It runs once over the block. The curves of single notes stay as they are.
        self.assertEqual([c.curve for c in lane.clips],[(),((0,100),(100,0))])
        self.assertEqual([n.curve for n in lane.notes],[((0,0),(100,100)),(),()])
        self.assertEqual(app.region,(second.offset,second.end))
        self.assertFalse(app.noted_box.winfo_manager())
        app.region = None
        app.range_overlay()
        self.root.update()
        app.curve_editor.presets[0].invoke()
        self.assertEqual([c.curve for c in app.tracks[app.selected].clips],[(),()])
        app.undo()
        self.assertEqual(len({c.curve for c in app.tracks[app.selected].clips}),2)
        self.root.update()
        self.assertEqual(app.noted_box.winfo_manager(),"pack")
        app.clear_noted_curves()
        self.assertEqual({n.curve for n in app.tracks[app.selected].notes},{()})
        self.root.update()
        self.assertFalse(app.noted_box.winfo_manager())
        app.undo()
        self.assertEqual([n.curve for n in app.tracks[app.selected].notes],[((0,0),(100,100)),(),()])

    def test_curve_editor_works_for_every_audio_track(self):
        app = self.app
        rise, fall = kurve.PRESETS["Lauter"], kurve.PRESETS["Leiser"]
        sound = np.full((RATE,1),.2,np.float32)
        for role in ("Beat","Gesang","Keyboard","Melodievorlage"):
            with self.subTest(role=role):
                lane = schnitt.split(Track(Asset(sound),role,role,RATE),(RATE//2,))
                app.change([lane],0,((0,),None,0))
                app.inspector()
                self.assertEqual(app.curve_label.cget("text"),"Alle Blöcke dieser Spur")
                app.curve_editor.presets[1].invoke()
                self.assertEqual([c.curve for c in app.tracks[0].clips],[rise,rise])
                second = app.tracks[0].clips[1]
                app.region = (second.offset,second.end)
                app.draw()
                app.root.update_idletasks()
                self.assertEqual(app.curve_label.cget("text"),"Nur der markierte Block")
                app.curve_editor.presets[2].invoke()
                self.assertEqual([c.curve for c in app.tracks[0].clips],[rise,fall])
                app.undo()
                self.assertEqual([c.curve for c in app.tracks[0].clips],[rise,rise])
        app.change([replace(lane,role="Beat").with_clips(())],0,((0,),None,0))
        app.inspector()
        self.assertIsNone(app.curve_editor)

    def test_tempo_grid_and_recorded_audio(self):
        app = self.app
        self.roll.leave()
        beat = Track(Asset(np.full((RATE,2),.1,np.float32)),"Beat","Beat",RATE,offset=RATE)
        app.reset_project([beat],None)
        app.add_instrument("E-Piano")
        self.root.update()
        roll = app.roll
        roll.set_grid("1/16")
        self.canvas = roll.canvas
        self.gesture(KEY+77,roll.y(60)+5)
        self.assertEqual(roll.notes,(Note(RATE//2,round(RATE*5/8),60),))
        roll.tempo.delete(0,"end")
        roll.tempo.insert(0,"90")
        roll.set_tempo()
        self.assertIs(app.tracks[0],beat)
        self.assertEqual(roll.notes[0].start,round(RATE*60/90))
        roll.leave()
        app.add_instrument("Kick")
        self.assertEqual((app.roll.track.name,app.roll.track.bpm),("Drums 1",90))
        app.roll.leave()
        app.undo()
        self.root.update()
        app.add_instrument("Bass")
        self.assertEqual(app.roll.track.bpm,90)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Song.songstudio"
            save_project(path,app.tracks)
            backing, keys, bass = load_project(path)
            self.assertEqual(backing.offset,RATE)
            np.testing.assert_array_equal(backing.asset.samples,beat.asset.samples)
            self.assertEqual(keys.notes,app.tracks[1].notes)
            self.assertEqual(bass.notes,())
