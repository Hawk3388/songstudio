"""Samplegenauer Mehrspurschnitt und Projektkompatibilität."""
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import schnitt
from mischpult import Asset, Clip, Mixer, Track, load_project, save_project


class SchnittTests(unittest.TestCase):
    def test_empty_formats_survive_save_without_wav_placeholders(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"leer.songstudio"
            save_project(path,[Track.empty("Mikro",1),Track.empty("Keys",2)])
            with ZipFile(path) as archive:
                self.assertEqual(archive.namelist(),["projekt.json"])
            self.assertEqual([(t.name,t.channels,t.clips) for t in load_project(path)],
                             [("Mikro",1,()),("Keys",2,())])

    def setUp(self):
        samples = np.arange(1,21,dtype="float32")[:,None]/100
        self.take = Track(Asset(samples),"Piano","Keyboard",16,start=2,offset=4)
        self.empty = self.take.with_clips(())

    def test_cut_and_insert_restore_original_samples_and_gaps(self):
        other = self.take.with_clips([Clip(self.take.asset,5,11,8)])
        before = (self.take,other)
        copied = schnitt.copy_range(before,(0,1),2,12)
        cut = schnitt.clear(before,[(0,2,12),(1,2,12)])
        after,parts = schnitt.paste(cut,(0,1),2,2,copied)
        self.assertEqual([row for row,_,_ in parts],[0,1])
        for old,new in zip(before,after):
            np.testing.assert_array_equal(Mixer().render([old])[0], Mixer().render([new])[0])

    def test_a_cut_never_leaves_tiny_notes(self):
        from instrumente import Note
        lane = Track.instrument_track("Bass","Bass").with_notes(
            [Note(0,22050+200,40),Note(22050+200,44100,43),Note(44100-300,66150,45)])
        ends = [(c.offset,c.end) for c in lane.clips]
        cut = schnitt.split(lane,(22050,44100))
        self.assertEqual([(n.start,n.end) for n in cut.notes],[(0,22050),(22250,44100),(44100,66150)])
        self.assertEqual([(c.offset,c.end) for c in cut.clips],[(0,22050),(22050,44100),(44100,ends[-1][1])])
        # A note that really sounds across the place is cut there.
        self.assertEqual([(n.start,n.end) for n in schnitt.split(lane,(11025,)).notes][:2],[(0,11025),(11025,22250)])

    def test_gap_and_split(self):
        divided = schnitt.split(self.take,(7,10))
        self.assertEqual([(c.offset,c.end) for c in divided.clips],[(4,7),(7,10),(10,18)])
        # A part moves past the others, and everything else stays in place.
        moved,parts = schnitt.move([divided],[(0,7,10)],30,0)
        self.assertEqual(([(c.offset,c.end) for c in moved[0].clips],parts),([(4,7),(10,18),(30,33)],((0,30,33),)))
        # Recordings never lie on each other. They take the nearest gap.
        for at, start in ((8,7),(11,7),(13,18),(5,7),(2,1),(1,1)):
            moved,parts = schnitt.move([divided],[(0,7,10)],at,0)
            self.assertEqual(parts,((0,start,start+3),))
            self.assertEqual(sum(c.end-c.offset for c in moved[0].clips),14)
        gap = schnitt.splice(self.take,7,10,length=3)
        audio = Mixer().render([gap])[0]
        self.assertTrue(np.all(audio[7:10]==0))
        self.assertEqual(len(audio),18)
        (moved,),_ = schnitt.move([gap],[(0,10,18)],8,0)
        self.assertEqual(moved.clips[1].offset,8)
        self.assertIs(moved.clips[1].asset,self.take.asset)

    def test_parts_on_several_tracks_belong_together(self):
        other = self.take.with_clips([Clip(self.take.asset,0,4,20)])
        parts = schnitt.add(schnitt.add((),[(1,20,24)]),[(0,4,18)])
        self.assertEqual(parts,((0,4,18),(1,20,24)))
        self.assertEqual(schnitt.add(parts,[(0,10,19)]),((0,4,19),(1,20,24)))
        self.assertEqual(schnitt.remove(parts,(0,4,18)),((1,20,24),))
        self.assertEqual(schnitt.remove(parts,(0,8,10)),((0,4,8),(0,10,18),(1,20,24)))
        moved,places = schnitt.move([self.take,other],parts,10,1)
        self.assertEqual([[c.offset for c in t.clips] for t in moved],[[],[10],[26]])
        self.assertEqual(places,((1,10,24),(2,26,30)))
        copied,_ = schnitt.move([self.take,other],parts,40,0,True)
        self.assertEqual([[c.offset for c in t.clips] for t in copied],[[4,40],[20,56]])
        # Pasting keeps the distance of the tracks and never moves what is already there.
        clipboard = schnitt.grab([self.take,other],parts)
        pasted,places = schnitt.paste([self.take,other,self.empty],(1,),30,30,clipboard)
        self.assertEqual([[c.offset for c in t.clips] for t in pasted],[[4],[20,30],[46]])
        pasted,places = schnitt.paste([self.take],(0,),6,6,schnitt.grab([other],[(0,20,24)]))
        self.assertEqual([c.offset for c in pasted[0].clips],[4,18])
        cleared = schnitt.clear([self.take,other],parts[:1])
        self.assertEqual([t.clips for t in cleared],[(),other.clips])

    def test_duplicate_of_complete_take_adds_both_lanes_to_mix(self):
        mixer = Mixer()
        single,_ = mixer.render([self.take])
        doubled,_ = mixer.render([self.take,self.take])
        np.testing.assert_array_equal(doubled,2*single)

    def test_empty_and_multichannel_paste(self):
        stereo = Track(Asset(np.full((8,2),(.1,.2),dtype="float32")), "Stereo","Beat",8)
        clipboard = schnitt.copy_range([self.take,stereo],(0,1),0,18)
        lanes,parts = schnitt.paste([],(),3,3,clipboard)
        self.assertEqual([row for row,_,_ in parts],[0,1])
        np.testing.assert_array_equal(Mixer().render(lanes)[0][3:],Mixer().render([self.take,stereo])[0])
        single = schnitt.copy_range([stereo],(0,),0,8)
        replaced,_ = schnitt.paste(lanes,(0,1),0,30,single)
        for lane in replaced:
            np.testing.assert_array_equal(Mixer().render([lane])[0],stereo.clip)

    def test_copied_notes_follow_a_new_tempo(self):
        from instrumente import Note
        lane = Track.instrument_track("Bass","Bass",120).with_notes([Note(22050,44100,40)],blocks=[(0,88200)])
        copy = schnitt.at_tempo(schnitt.grab([lane],[(0,0,88200)]),60)
        self.assertEqual((copy.length,copy.parts),(176400,((0,0,176400),)))
        self.assertEqual([(n.start,n.end) for n in copy.lanes[0].notes],[(44100,88200)])
        self.assertIs(schnitt.at_tempo(copy,60),copy)

    def test_a_new_track_for_moved_clips_has_its_own_name_and_no_solo(self):
        lane = replace(self.take.with_clips([Clip(self.take.asset,0,10,0),Clip(self.take.asset,10,20,30)]),name="Eins",solo=True)
        moved, _ = schnitt.move([lane],[(0,30,40)],30,1)
        again, _ = schnitt.move(moved,[(1,30,40)],30,1,True)
        self.assertEqual([(t.name,t.solo) for t in again],[("Eins",True),("Eins (Kopie)",False),("Eins (Kopie 2)",False)])

    def test_volume_curves_of_clips_survive_cuts_and_saving(self):
        rise, fall = ((0,0),(100,100)), ((0,100),(100,0))
        lane = self.take.with_clips([Clip(self.take.asset,0,10,0,"A",rise),Clip(self.take.asset,0,8,10,"B",fall)])
        self.assertEqual([c.curve for c in schnitt.split(lane,(5,)).clips],[((0,0),(100,50)),((0,50),(100,100)),fall])
        copied = schnitt.copy_range([lane],(0,),10,18)
        pasted,_ = schnitt.paste([lane],(0,),20,20,copied)
        self.assertEqual([c.curve for c in pasted[0].clips],[rise,fall,fall])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"kurve.songstudio"
            for tracks,version in (([lane,self.take],11),([self.take],5)):
                save_project(path,tracks)
                with ZipFile(path) as archive:
                    manifest = json.loads(archive.read("projekt.json"))
                self.assertEqual(manifest["version"],version)
                self.assertNotIn("clip_curve",manifest["tracks"][0])
                back = load_project(path)
                self.assertEqual([[(c.name,c.curve) for c in t.clips] for t in back],
                                 [[(c.name,c.curve) for c in t.clips] for t in tracks])
                np.testing.assert_array_equal(Mixer().render(back)[0],Mixer().render(tracks)[0])
            manifest["tracks"][0]["clips"][0]["curve"] = [[0,0],[100,101]]
            with ZipFile(path) as archive:
                wav = archive.read("spuren/0.wav")
            with ZipFile(path,"w") as archive:
                archive.writestr("projekt.json",json.dumps(manifest))
                archive.writestr("spuren/0.wav",wav)
            with self.assertRaisesRegex(ValueError,"Lautstärkekurve"):
                load_project(path)

    def test_shared_originals_and_empty_lane_survive_save(self):
        lanes = [schnitt.split(self.take,(9,)),self.empty,self.take]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"test.songstudio"
            save_project(path,lanes)
            with ZipFile(path) as archive:
                self.assertEqual(len([s for s in archive.namelist() if s.endswith(".wav")]),1)
            loaded = load_project(path)
        self.assertEqual(loaded[1].clips,())
        self.assertIs(loaded[0].clips[1].asset,loaded[2].asset)
        self.assertEqual(len(loaded[0].clips),2)
        np.testing.assert_array_equal(Mixer().render(lanes)[0],Mixer().render(loaded)[0])

    def test_older_project_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"source.songstudio"
            old = Path(folder)/"old.songstudio"
            save_project(path,[self.take])
            with ZipFile(path) as archive:
                data = archive.read("spuren/0.wav")
                lane = json.loads(archive.read("projekt.json"))["tracks"][0]
            lane.update(lane.pop("clips")[0])
            for version in (2,1):
                if version == 1:
                    del lane["tuning_mode"]
                with ZipFile(old,"w") as archive:
                    archive.writestr("spuren/0.wav",data)
                    archive.writestr("projekt.json",json.dumps(dict(version=version,tracks=[lane])))
                loaded, = load_project(old)
                self.assertEqual(loaded.tuning_mode,"scale" if version==1 else "music")
                np.testing.assert_array_equal(loaded.clip,self.take.clip)
