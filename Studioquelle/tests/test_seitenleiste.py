"""Die Seitenleiste behält ihre Knöpfe und Regler und zeigt trotzdem immer den aktuellen Stand."""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import tkinter as tk
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from instrumente import CUSTOM, Note, Sample
from mischpult import Asset, RATE, Track
from songstudio import Studio


class PanelTests(unittest.TestCase):
    """The side panel keeps its widgets. It must still show the same as a new one."""
    def setUp(self):
        self.root = tk.Tk()
        self.app = Studio(self.root)
        # A mix that gets ready between two looks would change the text about the key.
        self.app.render = lambda: None
        self.addCleanup(self.close)

    def close(self):
        self.app.saved = self.app.tracks
        self.app.closed = True
        self.app.executor.shutdown(wait=True)
        self.app.files.shutdown(wait=True)
        self.root.destroy()

    def looks(self):
        """Everything one can see in the panel, in order."""
        self.root.update()
        def read(w):
            seen = [w.winfo_class(),w.winfo_x(),w.winfo_y(),w.winfo_width(),w.winfo_height()]
            for option in ("text","bg","fg","state","style"):
                try:
                    seen.append((option,str(w.cget(option))))
                except tk.TclError:
                    pass
            if isinstance(w,tk.Canvas):
                for item in w.find_all():
                    seen.append((w.type(item),w.coords(item),w.itemcget(item,"fill")))
            if w.winfo_class() == "TCombobox":
                seen.append(w.get())
            return seen,[read(child) for child in w.winfo_children() if child.winfo_class() != "Toplevel"]
        return read(self.app.side)

    def check(self, what):
        kept = self.looks()
        self.app.side_layout = None
        self.app.inspector()
        self.assertEqual(kept,self.looks(),what)

    def test_kept_panel_looks_like_a_new_one(self):
        app = self.app
        sound = Asset(np.full((RATE,1),.2,np.float32))
        voice = Track(sound,"Stimme","Gesang",RATE)
        beat = Track(Asset(np.full((2*RATE,2),.1,np.float32)),"Beat","Beat",2*RATE)
        guide = replace(voice,name="Vorlage",role="Melodievorlage")
        notes = Track.instrument_track("Lead","Pluck").with_notes([Note(0,RATE//2,60)])
        own = Track.instrument_track("Eigen",CUSTOM,sample=Sample(sound.samples,60,0,"Chop")).with_notes([Note(0,RATE//2,60)])
        app.reset_project([voice,beat,guide,notes,own],None)
        changes = [dict(gain=-3.),dict(gain=20.),dict(name="Ein ganz neuer Name, der über zwei Zeilen läuft"),
                   dict(mute=True),dict(mute=False),dict(solo=True),dict(solo=False)]
        voices = changes+[dict(strength=76),dict(strength=80),dict(tune=False),dict(tune=True),dict(dry=True),
                          dict(dry=False),dict(auto_mix=True),dict(auto_mix=False),dict(key=3),dict(tuning_mode="scale"),
                          dict(hall=30),dict(hall=27,choir=45),dict(room=True),dict(balance=False),dict(clarity=False)]
        for i in range(len(app.tracks)):
            for fx, more in ((False,True),(True,False)) if i == 0 else ((False,False),):
                app.selected, app.rows, app.region = i,(i,),None
                app.fx_tab = fx
                app.inspector()
                app.advanced = more
                app.inspector()
                for change in voices if i == 0 else changes+[dict(monitor_guide=True)] if i == 2 else changes:
                    tracks = list(app.tracks)
                    tracks[i] = replace(tracks[i],**change)
                    app.change(tracks)
                    self.check((app.tracks[i].role,fx,more,change))
        # Notes, clips and the tracks around it change as well.
        app.selected = 3
        app.inspector()
        app.change([*app.tracks[:3],app.tracks[3].with_notes([Note(0,RATE,60),Note(5*RATE,6*RATE,62)]),app.tracks[4]])
        self.check("Noten")
        app.region = (app.tracks[3].clips[1].offset,app.tracks[3].clips[1].end)
        app.inspector()
        self.check("Block markiert")
        app.selected, app.region = 0,None
        app.inspector()
        app.change([app.tracks[0],replace(app.tracks[1],mute=True),*app.tracks[2:]])
        self.check("Beat stumm")
        app.change([app.tracks[0].with_clips(()),*app.tracks[1:]])
        self.check("Leere Spur")
        app.undo()
        self.check("Rückgängig")
        bass = Track.instrument_track("Bass","808").with_notes([Note(0,RATE,36)])
        app.change([*app.tracks,bass])
        for i in (3,5,4,3,0,1,5,2):
            app.selected = i
            app.inspector()
            self.check(("Spurwechsel",i))
        app.selected = -1
        app.inspector()
        self.check("Keine Spur")

    def test_plain_edits_keep_the_widgets_and_the_keyboard_focus(self):
        app = self.app
        app.reset_project([Track.instrument_track("Lead","Pluck").with_notes([Note(0,RATE//2,60)])],None)
        app.selected = 0
        app.inspector()
        self.root.update()
        before = app.side.winfo_children()
        rail = next(w for w in before if isinstance(w,tk.Canvas))
        rail.focus_force()
        self.root.update()
        for _ in range(3):
            rail.event_generate("<Right>")
        self.assertEqual(app.tracks[0].gain,3)
        self.assertEqual(self.root.focus_get(),rail)
        app.change([app.tracks[0].with_notes([Note(0,RATE,60),Note(RATE,2*RATE,62)])])
        self.assertEqual(app.side.winfo_children(),before)
        self.assertTrue(any("2 Noten" in str(w.cget("text")) for w in before if w.winfo_class() == "Label"))


class StartTests(unittest.TestCase):
    def test_import_asks_neither_the_management_service_nor_a_shell(self):
        code = """
import platform, subprocess, sys
def refuse(*args, **kwargs):
    raise SystemExit(f"langsame Abfrage beim Start: {args}")
platform._wmi_query = subprocess.Popen.__init__ = refuse
sys.path.insert(0, sys.argv[1])
import songstudio
print(platform.system(), platform.machine(), platform.release())
"""
        done = subprocess.run([sys.executable,"-c",code,str(Path(__file__).resolve().parents[1])],
                              capture_output=True,text=True)
        self.assertEqual(done.returncode,0,done.stderr[-800:])
        system, machine, release = done.stdout.split()
        self.assertEqual((system,machine),("Windows","AMD64"))
        self.assertIn(release,("10","11"))


if __name__ == "__main__":
    unittest.main()
