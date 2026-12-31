"""Eigene Kopfzeile, Hintergrund beim Größenändern, Ladeanzeige und sofort abspielbare Projekte."""
import ctypes
from ctypes import wintypes
import gc
from pathlib import Path
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import fenster
import klangspeicher
import mischpult
from mischpult import Asset, RATE, Track, load_project, save_project
from instrumente import Note
from songstudio import Studio


def song():
    notes = [Note(k*RATE//4,k*RATE//4+RATE//5,60+k%7) for k in range(16)]
    return (Track.instrument_track("Pluck","Pluck").with_notes(notes),
            Track.instrument_track("Bass","Bass").with_notes(notes[::4]))


def forget():
    mischpult.living_clips.clear()
    for cache in (mischpult.note_clip_asset,mischpult.short_chord,mischpult.long_chord):
        cache.cache_clear()


class ZoneTests(unittest.TestCase):
    def test_every_part_of_the_bar_does_what_windows_expects(self):
        w = 1000
        for x,y,zoomed,code in ((995,15,False,fenster.CLOSE),(994,3,True,fenster.CLOSE),(930,15,False,fenster.MAXIMISE),
                                (890,15,False,fenster.MINIMISE),(300,15,False,fenster.CAPTION),(5,20,True,fenster.CAPTION),
                                (500,2,False,fenster.TOP),(3,2,False,fenster.TOPLEFT),(998,2,False,fenster.TOPRIGHT),
                                (500,2,True,fenster.CAPTION),(500,fenster.HEIGHT,False,None),(995,400,True,None)):
            with self.subTest(x=x,y=y,zoomed=zoomed):
                self.assertEqual(fenster.zone(x,y,w,zoomed),code)


class WindowTests(unittest.TestCase):
    def setUp(self):
        forget()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.addCleanup(setattr,klangspeicher,"folder",None)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.app = Studio(self.root)
        self.root.update()

    def tearDown(self):
        app = self.app
        app.closed = True
        app.executor.shutdown(wait=True,cancel_futures=True)
        app.files.shutdown(wait=True,cancel_futures=True)
        self.root.destroy()
        del self.app, self.root, app
        gc.collect()

    def until(self, ready, seconds=20):
        limit = time.monotonic()+seconds
        while not ready() and time.monotonic() < limit:
            self.root.update()
            time.sleep(.005)
        self.assertTrue(ready())

    @unittest.skipUnless(sys.platform=="win32","nur unter Windows")
    def test_the_bar_answers_windows_and_its_buttons_work(self):
        bar, root = self.app.title_bar, self.root
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes, send.restype = (wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM), ctypes.c_ssize_t
        self.assertEqual((bar.height,bar.canvas.winfo_height()),(fenster.HEIGHT,fenster.HEIGHT))
        def at(window, x, y):
            x, y = root.winfo_rootx()+x, root.winfo_rooty()+y
            return send(window,0x84,0,(y&0xffff)<<16 | x&0xffff)
        width = root.winfo_width()
        self.assertEqual([at(bar.handle,x,16) for x in (width-10,width-60,width-110,200)],
                         [fenster.CLOSE,fenster.MAXIMISE,fenster.MINIMISE,fenster.CAPTION])
        # The windows of Tk above the frame pass the bar on, but keep everything below it.
        for window in (bar.canvas.winfo_id(),root.winfo_id()):
            self.assertEqual(at(window,200,16),-1)
        self.assertNotEqual(at(root.winfo_id(),200,200),-1)
        def click(button):
            send(bar.handle,0xA1,button,0)
            send(bar.handle,0xA2,button,0)
        click(fenster.MAXIMISE)
        self.until(lambda: root.state()=="zoomed")
        self.root.update()
        self.assertTrue(bar.zoomed)
        self.assertEqual(at(bar.handle,root.winfo_width()-10,2),fenster.CLOSE)  # up to the screen edge
        click(fenster.MAXIMISE)
        self.until(lambda: root.state()=="normal")
        click(fenster.MINIMISE)
        self.until(lambda: root.state()=="iconic")
        root.deiconify()
        self.until(lambda: root.state()=="normal")
        with patch.object(self.app,"choose_dirty") as asked:
            click(fenster.CLOSE)
            self.until(lambda: asked.called)
        # Pressed on one button, released on another: nothing happens.
        send(bar.handle,0xA1,fenster.MAXIMISE,0)
        send(bar.handle,0xA2,fenster.MINIMISE,0)
        self.root.update()
        self.assertEqual(root.state(),"normal")

    @unittest.skipUnless(sys.platform=="win32","nur unter Windows")
    def test_the_keyboard_comes_back_after_menus_and_dialogs(self):
        """Never force the focus here after the start: exactly that would hide a lost keyboard."""
        from oberflaeche import Window
        app, root = self.app, self.root
        app.reset_project(song(),None)
        root.focus_force()
        root.update()
        def pick(menu, title):
            menu.open(app.track_menu.master)
            root.update()
            menu.choose(next(i for i in menu.rows if menu.entrycget(i,"label").strip() == title))
            root.update()
        def click(x, row):
            for event in ("<Button-1>","<ButtonRelease-1>"):
                app.board.event_generate(event,x=round(x),y=round(app.row_tops[row]+9-app.board.canvasy(0)))
            root.update()
        def key(name):
            holder = root.focus_get()
            self.assertIsNotNone(holder,"Die Tastatur ist verloren")
            holder.event_generate(name)
            root.update()
        app.track_menu.open()
        root.update()
        app.track_menu.dismiss()
        self.assertIsNotNone(root.focus_get())
        dialog = Window(root,"Test")
        dialog.present()
        dialog.dismiss()
        self.assertIsNotNone(root.focus_get())
        # A new track from the menu, back to the overview, copy a clip and paste it there.
        pick(app.track_menu,"Melodie")
        app.roll.leave()
        root.update()
        click(app.x_at(RATE//2),0)
        key("<Control-c>")
        click(90,2)
        key("<Control-v>")
        self.assertEqual(app.tracks[2].notes,app.tracks[0].notes)
        # Even if Tk has lost track of the keyboard, a click brings it back.
        other = tk.Toplevel(root)
        other.focus_force()
        root.update()
        other.destroy()
        root.update()
        click(app.x_at(RATE//2),0)
        self.assertIs(root.focus_get(),app.board)

    def test_new_areas_get_the_background_instead_of_black(self):
        user = ctypes.WinDLL("user32")
        user.GetClassLongPtrW.argtypes, user.GetClassLongPtrW.restype = (wintypes.HWND,ctypes.c_int), ctypes.c_void_p
        for window in (self.app.title_bar.handle,self.root.winfo_id()):
            self.assertTrue(user.GetClassLongPtrW(window,-10))

    def test_the_piano_roll_leaves_the_bar_visible(self):
        self.app.reset_project(song(),None)
        self.app.open_roll(0)
        self.root.update()
        self.assertEqual(self.app.roll.winfo_y(),self.app.title_bar.height)
        self.assertEqual(self.app.roll.winfo_y()+self.app.roll.winfo_height(),self.root.winfo_height())

    def test_a_project_opens_with_its_finished_song(self):
        klangspeicher.enable(self.folder/"klang")
        path = str(self.folder/"lied.songstudio")
        rng = np.random.default_rng(1)
        take = Track(Asset(rng.uniform(-.2,.2,(RATE,1)).astype(np.float32)),"Take","Gesang",RATE,dry=True)
        save_project(path,song()+(take,))
        app = self.app
        app.open_path(path)
        self.until(lambda: app.tracks and app.mix_rev==app.rev)
        app.files.submit(int).result(20)
        before = app.listen_mix
        self.assertEqual(len(list((self.folder/"klang").glob("*.lied"))),1)
        app.reset_project((),None)
        forget()
        # The calculation cannot even start, and yet the song is ready.
        with patch.object(app,"work",side_effect=lambda *a: None if len(a)<4 else Studio.work(app,*a)):
            app.open_path(path)
            self.until(lambda: app.tracks)
            self.assertEqual(app.listen_rev,app.rev)
            self.assertLess(app.mix_rev,app.rev)
            np.testing.assert_allclose(app.listen_mix,before,atol=1e-4)
            self.assertIsNone(app.loading())
            app.rendering = False
        app.render()
        self.until(lambda: app.mix_rev==app.rev)
        np.testing.assert_allclose(app.mix,before,atol=5e-5)  # from clips with 16 bits
        # Any change that can be heard is another song. A new name is not.
        tracks = app.tracks
        self.assertIsNotNone(klangspeicher.load_song(tracks))
        self.assertIsNotNone(klangspeicher.load_song((mischpult.replace(tracks[0],name="Neu"),)+tracks[1:]))
        self.assertIsNone(klangspeicher.load_song((mischpult.replace(tracks[0],gain=-3.),)+tracks[1:]))
        self.assertIsNone(klangspeicher.load_song(tracks[1:]))

    def test_the_bar_in_the_footer_comes_and_goes(self):
        app = self.app
        shares = []
        seen = threading.Event()  # on a busy computer the work must not end before anybody looked
        render = mischpult.render_notes
        def slow(assets, stale, progress):
            def count(share):
                shares.append(share)
                progress(share)
                if share < 1:
                    seen.wait(20)
            render(assets,stale,count)
        with patch("mischpult.render_notes",slow):
            app.reset_project(song(),None)
            app.play()
            self.until(lambda: app.progress.winfo_ismapped())
            text, share = app.loading()
            self.assertEqual(text,"Song wird vorbereitet")
            self.assertTrue(0 <= share <= 1)
            self.assertTrue(app.status["text"])
            seen.set()
            app.stop()  # nobody waits any more, so the message must go
            self.assertEqual(app.status["text"],"")
            self.until(lambda: app.mix_rev==app.rev)
        self.assertEqual((shares,shares[-1]),(sorted(shares),1))
        self.until(lambda: not app.progress.winfo_ismapped())
        self.assertIsNone(app.loading())

    def test_file_work_shows_its_share(self):
        app = self.app
        steps = []
        def job(progress):
            for k in range(8):
                progress(k/8)
                time.sleep(.08)
            return "fertig"
        done = []
        app.task("Projekt wird gespeichert",job,done.append)
        while not done:
            self.root.update()
            if app.progress.winfo_ismapped():
                steps.append(app.progress.shown)
            time.sleep(.01)
        self.assertGreater(len(set(steps)),2)
        self.assertEqual(done,["fertig"])
        self.until(lambda: not app.progress.winfo_ismapped())

    def test_loading_and_saving_report_every_recording(self):
        tracks = [Track(Asset(np.full((9000,1),.1*k,np.float32)),str(k),"Beat",9000) for k in range(1,4)]
        saved, loaded = [], []
        save_project(self.folder/"a.songstudio",tracks,saved.append)
        load_project(self.folder/"a.songstudio",loaded.append)
        self.assertEqual((len(saved),saved[-1]),(3,1))
        self.assertEqual((len(loaded),loaded),(3,sorted(loaded)))
        self.assertGreater(loaded[-1],.9)

    def test_many_notes_need_few_shapes(self):
        notes = [Note(k*RATE//8,k*RATE//8+RATE//9,48+(k*5)%24) for k in range(400)]
        self.app.reset_project((Track.instrument_track("Pluck","Pluck").with_notes(notes),),None)
        self.root.update()
        shapes = self.app.board.find_withtag("note")
        self.assertTrue(0 < len(shapes) < 60)


if __name__ == "__main__":
    unittest.main()
