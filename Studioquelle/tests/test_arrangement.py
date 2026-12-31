"""Mausgesten und Transport über die Studio-Oberfläche, mit simuliertem Audiogerät."""
from dataclasses import replace
import gc
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from arrangement import CLIP_INSET, ROW, RULER
import schnitt
from mischpult import Asset, RATE, Track, load_project, save_project
from songstudio import Studio
from transport import Transport
from test_audacity_import import small_project


class ArrangementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc))
        cls.studio = Studio(cls.root)
        cls.root.update()
        cls.event_time = 1000

    @classmethod
    def tearDownClass(cls):
        cls.studio.closed = True
        cls.studio.executor.shutdown(wait=True,cancel_futures=True)
        cls.studio.files.shutdown(wait=True,cancel_futures=True)
        cls.root.destroy()
        # Collect Tk objects here. A worker thread of the next window must not free them.
        del cls.studio, cls.root
        gc.collect()

    def setUp(self):
        app = self.studio
        asset = Asset(np.full((6*RATE,1),.2,dtype="float32"))
        tracks = (Track(asset,"Beat","Beat",6*RATE), Track(asset,"Einsatz","Keyboard",2*RATE,offset=RATE))
        app.reset_project(tracks,None)
        app.snap_enabled.set(True)
        # Drain the background render before testing immediate transport controls.
        while app.rendering:
            app.executor.submit(lambda:None).result(timeout=10)
            while not app.results.empty():
                callback, result = app.results.get()
                callback(result)
        self.root.update_idletasks()

    def mouse(self, sequence, x, row=0):
        type(self).event_time += 600
        self.studio.board.event_generate(sequence,x=round(x),y=RULER+row*ROW+45,time=self.event_time)

    def test_a_track_is_never_muted_and_on_solo(self):
        app = self.studio
        app.selected = 0
        state = lambda: (app.tracks[0].mute,app.tracks[0].solo)
        app.edit(mute=True)
        self.assertEqual(state(),(True,False))
        app.edit(solo=True)
        self.assertEqual(state(),(False,True))
        app.edit(mute=True)
        self.assertEqual(state(),(True,False))
        app.edit(mute=False)
        self.assertEqual(state(),(False,False))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"alt.songstudio"
            save_project(path,[replace(app.tracks[0],mute=True,solo=True)])
            old, = load_project(path)
            self.assertEqual((old.mute,old.solo),(False,True))

    def test_the_device_pauses_and_continues_without_a_gap(self):
        ramp = np.repeat(np.arange(1,RATE+1,dtype=np.float32)[:,None],2,axis=1)
        for loop in (False,True):
            transport = Transport()
            with patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream"):
                transport.begin(ramp,1000,None,loop=loop)
            def block(frames=1024):
                out = np.empty((frames,2),np.float32)
                transport.output(out,frames,None,None)
                return out[:,0]
            self.assertEqual(block()[0],1001)
            transport.paused = True
            fading = block()
            fade = round(.008*RATE)
            self.assertTrue((fading[fade:]==0).all())
            self.assertLess(fading[fade-1],fading[0])
            place = transport.location()
            self.assertEqual(place,1000+1024+fade)
            for _ in range(100):
                self.assertFalse(block().any())
            self.assertEqual(transport.location(),place)
            self.assertEqual(transport.output_peaks,(0,0))
            transport.paused = False
            resumed = block()
            np.testing.assert_allclose(resumed[fade:],np.arange(place+fade,place+1024)+1)
            np.testing.assert_array_equal(block(),np.arange(place+1024,place+2048)+1)
            transport.stop()
            self.assertFalse(transport.paused)

    def test_pause_keeps_the_place_until_stop(self):
        app = self.studio
        self.assertTrue(self.root.bind("<p>"))
        with patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream"):
            app.pause()
            self.assertEqual(app.transport.mode,"")
            app.seek(RATE)
            app.play()
            self.assertFalse(app.paused)
            app.transport.position = 3*RATE
            app.pause()
            self.assertTrue(app.paused)
            self.assertIn("0:03.000",app.status["text"])
            app.tick()
            self.assertEqual((app.transport.mode,app.transport.location()),("play",3*RATE))
            # Setting another start point and editing do not lose the place.
            self.mouse("<Button-1>",app.x_at(2*RATE))
            self.mouse("<ButtonRelease-1>",app.x_at(2*RATE))
            self.assertAlmostEqual(app.cursor,2*RATE,delta=RATE//10)
            app.edit(gain=-6)
            self.drain()
            self.assertEqual((app.paused,app.transport.location()),(True,3*RATE))
            app.play()  # the space bar continues
            self.assertEqual((app.paused,app.transport.mode,app.transport.location()),(False,"play",3*RATE))
            app.pause_btn.invoke()
            self.assertTrue(app.paused)
            app.pause_btn.invoke()
            self.assertFalse(app.paused)
            # The time ruler moves the place while the song stays paused.
            app.pause()
            app.seek(4*RATE)
            self.assertEqual((app.paused,app.transport.location()),(True,4*RATE))
            app.toggle_loop()
            self.assertTrue(app.paused)
            app.toggle_loop()
            app.play_btn.invoke()  # shows the stop sign
            self.assertEqual((app.transport.mode,app.paused,app.cursor),("",False,4*RATE))

    def test_only_one_track_is_on_solo(self):
        app = self.studio
        solos = lambda: [t.solo for t in app.tracks]
        def press(row):
            type(self).event_time += 600
            app.board.event_generate("<Button-1>",x=100,y=RULER+row*ROW+65,time=self.event_time)
        press(0)
        self.assertEqual(solos(),[True,False])
        press(1)
        self.assertEqual(solos(),[False,True])
        app.undo()
        self.assertEqual(solos(),[True,False])
        press(1)
        press(1)
        self.assertEqual(solos(),[False,False])
        press(0)
        app.rows, app.region = (0,), (0,RATE)
        app.range_edit("duplicate")
        self.assertEqual(solos(),[True,False,False])

    def test_project_button_opens_aup4_and_empty_canvas_has_no_overlay(self):
        app = self.studio
        app.reset_project([], None)
        self.root.update_idletasks()
        self.assertNotIn("window", [app.board.type(i) for i in app.board.find_all()])
        buttons = {w.cget("text").strip():w for w in app.start_buttons if w.winfo_ismapped()}
        self.assertEqual(set(buttons),{"Instrumental laden","Aufnehmen","Projekt öffnen"})
        self.assertFalse(app.toolbar.winfo_ismapped())
        self.assertFalse(app.sidebar.winfo_ismapped())
        with patch("songstudio.filedialog.askopenfilenames", return_value=()) as pick:
            buttons["Instrumental laden"].invoke()
            self.assertEqual(pick.call_args.kwargs["title"], "Instrumental laden")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"Gesang.aup4"
            small_project(path, thumbnail=b"\x89PNG\r\n\x1a\n\x00\x10\xff")
            with patch("songstudio.filedialog.askopenfilename", return_value=str(path)) as choose:
                buttons["Projekt öffnen"].invoke()
                filters = choose.call_args.kwargs["filetypes"]
                self.assertIn("*.aup4", filters[0][1].split())
                self.assertIn("*.aup4", filters[1][1].split())
            app.files.submit(lambda: None).result(timeout=10)
            while not app.results.empty():
                callback, result = app.results.get()
                callback(result)
            self.root.update_idletasks()
            self.assertTrue(app.toolbar.winfo_ismapped())
            self.assertTrue(app.sidebar.winfo_ismapped())
            self.assertFalse(any(w.winfo_ismapped() for w in app.start_buttons))
            self.assertEqual(app.project_name(), "Gesang")
            self.assertEqual(app.tracks[0].channels, 2)
            self.assertIsNone(app.path)

    def test_effect_preset_and_comparison_keep_auto_mix_and_undo(self):
        from dataclasses import replace
        app=self.studio
        voice=replace(app.tracks[0],role="Gesang",gain=13,import_gain=13,auto_mix=True,tune=False)
        app.reset_project([voice],None)
        def click(parent,text):
            for w in parent.winfo_children():
                if w.winfo_class()=="TButton" and w.cget("text").strip()==text:
                    w.invoke()
                    return True
                if click(w,text):
                    return True
            return False
        self.assertTrue(click(app.side,"Effekte"))
        self.assertTrue(click(app.side,"Breiter Refrain"))
        lane,=app.tracks
        self.assertEqual((lane.hall,lane.choir,lane.auto_mix),(27,45,True))
        app.edit(dry=True)
        self.assertTrue(app.tracks[0].dry)
        app.undo()
        self.assertIs(app.tracks[0],lane)
        self.assertTrue(click(app.side,"Stimme"))
        self.assertTrue(click(app.side,"Natürlich"))
        self.assertTrue(app.tracks[0].auto_mix)
        app.edit(tune=False)
        self.assertFalse(app.tracks[0].auto_mix)
        self.assertFalse(app.tracks[0].tune)
        self.assertTrue(app.tracks[0].balance)
        self.assertEqual(app.tracks[0].gain,0)

    def test_compact_editor_keeps_zoom_and_hides_advanced_controls(self):
        app=self.studio
        old=self.root.geometry()
        try:
            self.root.geometry("940x620")
            app.add_empty_track(1)
            app.edit(tune=True)
            self.root.update()
            bar = [w for w in app.toolbar.winfo_children() if w.winfo_manager()]
            self.assertTrue(all(w.winfo_ismapped() and w.winfo_width()>=min(w.winfo_reqwidth(),9) for w in bar))
            self.assertLessEqual(max(w.winfo_x()+w.winfo_width() for w in bar),app.toolbar.winfo_width())
            packed = sorted((w.winfo_x(),w.winfo_x()+w.winfo_width()) for w in bar)
            self.assertTrue(all(a[1]<=b[0] for a,b in zip(packed,packed[1:])))
            self.assertTrue(all(app.zoom_items[k].winfo_ismapped() for k in ("−","+")))
            self.assertFalse(app.advanced)
            self.assertIsNone(app.hint)
            app.more_settings()
            self.assertIsNotNone(app.hint)
            app.more_settings()
            self.assertIsNone(app.hint)
        finally:
            self.root.geometry(old)
            self.root.update_idletasks()

    def test_loop_is_bound_to_selection_and_stop_returns_to_start(self):
        app=self.studio
        self.mouse("<Button-1>",app.x_at(RATE))
        self.mouse("<ButtonRelease-1>",app.x_at(3*RATE))
        with patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream"):
            app.loop_button.invoke()
            app.play()
            self.assertEqual(app.transport.loop_start,RATE)
            app.transport.position=3*RATE-7
            app.transport.send(np.zeros((12,2),np.float32),12)
            self.assertEqual(app.transport.location(),RATE+5)
            app.loop_button.invoke()
            self.assertIsNone(app.transport.loop_start)
            app.stop()
            self.assertEqual(app.cursor,RATE)

    def test_clip_title_selects_copies_and_deletes_and_lane_moves_together(self):
        from mischpult import Clip
        app = self.studio
        t = app.tracks[0]
        clips = [Clip(t.asset, 0, RATE, offset) for offset in (RATE, 4*RATE)]
        app.reset_project([t.with_clips(clips)], None)
        def drag(x, delta=0):
            type(self).event_time += 600
            for event, pos in (("<Button-1>", x), ("<ButtonRelease-1>", x+delta)):
                app.board.event_generate(event, x=round(pos), y=RULER+9, time=self.event_time)
        drag(app.x_at(1.5*RATE))
        self.assertEqual(app.region, (RATE, 2*RATE))
        self.assertTrue(app.board.find_withtag("selection"))
        app.range_edit("copy")
        self.assertEqual(app.clipboard.length, RATE)
        app.range_edit("delete")
        self.assertEqual(len(app.tracks[0].clips), 1)
        app.undo()
        drag(38)
        self.assertEqual(app.region, (RATE, 5*RATE))
        drag(38, 22)
        first, second = app.tracks[0].clips
        self.assertGreater(first.offset, RATE)
        self.assertEqual(second.offset-first.offset, 3*RATE)
        self.assertEqual(app.region, (first.offset, second.end))
        drag(app.x_at(first.offset+RATE//2), 18)
        self.assertGreater(app.tracks[0].clips[0].offset, first.offset)

    def test_live_preview_then_master_and_cached_export(self):
        from dataclasses import replace
        from threading import Event
        import soundfile as sf
        app = self.studio
        voice = replace(app.tracks[0], role="Gesang", auto_mix=True)
        guide = replace(app.tracks[0], role="Melodievorlage", monitor_guide=True)
        master = np.full((6*RATE,2), .125, np.float32)
        waiting, resume = Event(), Event()
        render = app.mixer.render
        def delayed(*args):
            waiting.set()
            resume.wait(5)
            return render(*args)
        def drain():
            app.executor.submit(lambda:None).result(timeout=10)
            while not app.results.empty():
                callback,result=app.results.get()
                callback(result)
        with (patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream") as stream,
              patch.object(app.mixer,"render",side_effect=delayed), patch("songstudio.audition",return_value=master),
              tempfile.TemporaryDirectory() as folder):
            app.reset_project([app.tracks[0], guide, voice],None)
            app.play()
            try:
                self.assertTrue(waiting.wait(5))
                while not app.results.empty():
                    callback,result=app.results.get()
                    callback(result)
                self.assertEqual(app.transport.mode, "play")
                app.transport.send(np.zeros((500,2),np.float32),500)
            finally:
                resume.set()
            drain()
            self.assertEqual(app.transport.position, 500)
            self.assertEqual(stream.call_count, 1)
            app.export_dialog(preview=True)
            drain()
            self.assertIs(app.master, master)
            self.assertFalse(np.array_equal(app.listen_mix, app.master))
            self.assertEqual(app.transport.mode,"play")
            # The export is what playback plays: the master on the right, the original on the left.
            dest=Path(folder)/"mix.wav"
            with patch("songstudio.filedialog.asksaveasfilename", return_value=str(dest)):
                app.export_dialog()
                drain()
            self.assertIsNone(self.root.grab_current())
            np.testing.assert_array_equal(sf.read(dest)[0], master)
            app.compare.set(0)
            with patch("songstudio.filedialog.asksaveasfilename", return_value=str(dest)):
                app.export_dialog()
                drain()
            import vorhoeren
            original = vorhoeren.prepare([app.tracks[0], voice])[0]
            np.testing.assert_allclose(sf.read(dest, dtype="float32")[0], original, atol=1e-4)
            app.compare.set(1)
            # Buttons in the main window keep no keyboard focus, so the space bar stays play and stop.
            self.assertIn(str(app.record_btn.cget("takefocus")), ("0","False"))
            app.edit(gain=-3)
            self.assertIsNone(app.master)
            drain()

    def test_dropdown_disabled_items_and_keyboard_navigation(self):
        app = self.studio
        app.clipboard = None
        app.edit_btn.invoke()
        self.root.update()
        menu = app.edit_menu
        self.assertNotIn(menu.index("Kopieren"),menu.rows)
        menu.step(1)
        self.assertEqual(menu.current,menu.index("Alles auswählen"))
        menu.choose(menu.current)
        self.assertIsNone(menu.popup)
        self.assertEqual(app.region,(0,app.duration()))
        self.assertIsNone(app.root.grab_current())

    def test_snap_at_other_tracks_and_solid_selection(self):
        app, canvas = self.studio,self.studio.board
        app.set_view(RATE//2,4*RATE)
        first,last = app.x_at(RATE)+4,app.x_at(3*RATE)-5
        self.mouse("<Motion>",first)
        guide, = canvas.find_withtag("snap")
        self.assertAlmostEqual(canvas.coords(guide)[0],app.x_at(RATE))
        self.mouse("<Button-1>",last)
        self.mouse("<B1-Motion>",first,1)
        self.mouse("<ButtonRelease-1>",first,1)
        self.assertEqual(app.region,(RATE,3*RATE))
        self.assertEqual(app.rows,(0,1))
        areas = canvas.find_withtag("selection")
        bands = [canvas.coords(item) for item in areas if canvas.itemcget(item,"fill")=="#385c83"]
        for i in range(2):
            np.testing.assert_allclose(bands[i],[app.x_at(RATE),RULER+i*ROW+CLIP_INSET,
                                                 app.x_at(3*RATE),RULER+(i+1)*ROW-CLIP_INSET])
        self.assertTrue(all(not canvas.itemcget(item,"stipple") for item in areas))
        order = canvas.find_all()
        self.assertLess(max(map(order.index,areas)),min(map(order.index,canvas.find_withtag("clip_detail"))))
        app.snap_enabled.set(False)
        self.mouse("<Button-1>",first)
        self.mouse("<ButtonRelease-1>",first)
        self.assertEqual(app.cursor,app.frame_at(round(first)))
        self.assertNotEqual(app.cursor,RATE)

    def test_stop_and_natural_end_return_to_clicked_sample(self):
        app = self.studio
        self.mouse("<Button-1>",app.x_at(RATE)+3)
        self.mouse("<ButtonRelease-1>",app.x_at(RATE)+3)
        with patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream"):
            app.play()
            app.transport.send(np.zeros((500,2),dtype="float32"),500)
            self.assertEqual(app.transport.location(),RATE+500)
            app.set_view(3*RATE,RATE)
            app.stop()
            self.assertEqual(app.cursor,RATE)
            self.assertLessEqual(app.view_start,app.cursor)
            self.assertLess(app.cursor,app.view_start+app.span())
            app.play()
            self.assertEqual(app.transport.location(),RATE)
            app.transport.position = len(app.transport.audio)
            app.transport.finished.set()
            app.root.after_cancel(app.tick_job)
            app.tick()
            self.assertFalse(app.transport.mode)
            self.assertEqual(app.cursor,RATE)

    def test_two_takes_keep_start_and_selection(self):
        app = self.studio
        old_role,old_listen = app.record_role,app.listen
        app.record_role,app.listen = "Keyboard",False
        self.addCleanup(lambda:vars(app).update(record_role=old_role,listen=old_listen))
        self.mouse("<Button-1>",app.x_at(RATE)+3)
        self.mouse("<ButtonRelease-1>",app.x_at(3*RATE)-3)
        with patch("transport.audio_rate",return_value=(RATE,0)), patch("transport.sd.InputStream"):
            for _ in range(2):
                app.begin_recording(0,None)
                frames = np.ones((1024,1),dtype="float32")*.1
                app.transport.input(frames,len(frames),None,SimpleNamespace(input_overflow=False))
                app.stop()
                self.assertEqual(app.tracks[-1].offset,RATE)
                self.assertEqual(app.cursor,RATE)
                self.assertEqual(app.region,(RATE,3*RATE))
                self.assertEqual(app.tracks[-1].stop,1024)

    def test_recording_shows_a_new_track_and_never_touches_the_beat(self):
        app = self.studio
        beat,keys = app.tracks
        app.record_role = "Gesang"
        old_input,old_listen = app.input_id,app.listen
        app.input_id,app.listen = 42,False
        try:
            with patch("transport.audio_rate",return_value=(RATE,0)), patch("transport.sd.InputStream"):
                for select in (0,-1):
                    app.reset_project((beat,keys),None)
                    app.selected,app.cursor = select,RATE
                    app.record_btn.invoke()
                    self.assertEqual([t.name for t in app.tracks],["Beat","Einsatz","Gesang 1"])
                    self.assertEqual((app.record_row,app.selected),(2,2))
                    texts = [app.board.itemcget(i,"text") for i in app.board.find_all() if app.board.type(i)=="text"]
                    self.assertIn("●  Nimmt auf",texts)
                    self.assertIn("Gesang 1",app.status["text"])
                    chunk = np.full((2048,1),.3,np.float32)
                    app.transport.input(chunk,len(chunk),None,SimpleNamespace(input_overflow=False))
                    app.mark_cursor()
                    self.assertTrue(any(app.board.itemcget(i,"fill")=="#ffaba8" for i in app.board.find_withtag("cursor")))
                    app.record_btn.invoke()
                    self.assertEqual(app.tracks[:2],(beat,keys))
                    self.assertEqual((app.tracks[2].offset,app.tracks[2].stop),(RATE,2048))
                    app.undo()
                    self.assertEqual(app.tracks,(beat,keys))
                    app.redo()
                    self.assertEqual(len(app.tracks),3)
                # Stopping before any sound arrives leaves the project as it was.
                app.reset_project((beat,keys),None)
                app.record_btn.invoke()
                app.stop()
                self.assertEqual(app.tracks,(beat,keys))
                self.assertFalse(app.undo_stack)
        finally:
            app.input_id,app.listen = old_input,old_listen

    def test_copy_then_paste_at_click_behind_itself_and_below_the_tracks(self):
        app = self.studio
        def click(x,y):
            type(self).event_time += 600
            for event in ("<Button-1>","<ButtonRelease-1>"):
                app.board.event_generate(event,x=round(x),y=round(y),time=self.event_time)
        title = RULER+ROW+9
        click(app.x_at(2*RATE),title)
        app.range_edit("copy")
        # Without a new position the copy goes behind the original, again and again.
        for n in (2,3):
            app.range_edit("paste")
            self.assertEqual([c.offset for c in app.tracks[1].clips],[RATE+2*RATE*i for i in range(n)])
        app.undo()
        app.undo()
        click(app.x_at(5*RATE),RULER+ROW+60)
        app.range_edit("paste")
        self.assertAlmostEqual(app.tracks[1].clips[-1].offset,5*RATE,delta=RATE//50)
        app.undo()
        click(app.x_at(4*RATE),app.row_tops[-1]+40)
        self.assertEqual((app.selected,app.region),(-1,None))
        app.range_edit("paste")
        self.assertEqual(len(app.tracks),3)
        self.assertAlmostEqual(app.tracks[2].offset,4*RATE,delta=RATE//50)

    def test_notes_and_audio_share_one_clipboard_but_no_track(self):
        from instrumente import Note
        app = self.studio
        lane = Track.instrument_track("Melodie 1","Pluck").with_notes([Note(0,RATE,60),Note(RATE,2*RATE,64)])
        app.reset_project((app.tracks[0],lane),None)
        self.root.update_idletasks()
        app.press(SimpleNamespace(x=40,y=app.row_tops[1]+20,state=0))
        app.release(SimpleNamespace(x=40,y=app.row_tops[1]+20,state=0))
        app.range_edit("copy")
        self.assertEqual(app.note_copy,lane.notes)
        # A click beside the notes sets the playhead and stays in the overview.
        for x,y in ((app.x_at(4*RATE),app.row_tops[1]+60),):
            app.press(SimpleNamespace(x=x,y=y,state=0))
            app.release(SimpleNamespace(x=x,y=y,state=0))
        self.assertIsNone(app.roll)
        app.range_edit("paste")
        self.assertEqual([n.pitch for n in app.tracks[1].notes],[60,64,60,64])
        app.selected,app.rows,app.region = 0,(0,),None
        app.range_edit("paste")
        self.assertEqual(app.tracks[0].instrument,"")
        self.assertEqual(len(app.tracks[0].clips),1)
        self.assertEqual(app.tracks[2].instrument,"Pluck")

    def test_note_clips_select_move_copy_and_open_like_audio_clips(self):
        from instrumente import Note
        app = self.studio
        lane = Track.instrument_track("Bass 1","Bass").with_notes([Note(0,RATE,40),Note(RATE,2*RATE,43)])
        app.reset_project((app.tracks[0],lane),None)
        self.root.update_idletasks()
        y = app.row_tops[1]+9-app.board.canvasy(0)
        def gesture(x, dx=0):
            app.press(SimpleNamespace(x=x,y=y,state=0))
            app.move(SimpleNamespace(x=x+dx,y=y,state=0))
            app.release(SimpleNamespace(x=x+dx,y=y,state=0))
        # The title of a note clip selects it like an audio clip, without opening the roll.
        gesture(app.x_at(RATE))
        self.assertIsNone(app.roll)
        self.assertEqual((app.rows,app.region),((1,),(0,2*RATE)))
        gesture(app.x_at(RATE), app.x_at(2*RATE)-app.x_at(0))
        moved = app.tracks[1]
        self.assertAlmostEqual(moved.clips[0].offset/RATE,2,delta=.05)
        self.assertEqual([n.start-moved.clips[0].offset for n in moved.notes],[0,RATE])
        app.range_edit("copy")
        app.range_edit("paste")
        self.assertEqual(len(app.tracks[1].clips),2)
        self.assertEqual(app.tracks[1].clips[1].offset,moved.clips[0].end)
        app.selected,app.rows,app.region = 1,(1,),(moved.clips[0].offset+RATE//2,moved.clips[0].offset+RATE)
        app.range_edit("delete")
        self.assertEqual(len(app.tracks[1].notes),4)
        self.assertEqual(app.tracks[1].clips[0].end-app.tracks[1].clips[0].offset,RATE//2)
        app.double_click(SimpleNamespace(x=app.x_at(app.tracks[1].clips[0].offset+100),y=y+40,state=0))
        self.assertIsNotNone(app.roll)
        app.roll.leave()
        self.assertIsNone(app.roll)

    def notes_app(self):
        """Piano with quarter notes at 120 BPM, an empty track and one with other notes."""
        from instrumente import Note
        app, beat = self.studio, RATE//2
        piano = Track.instrument_track("Klavier","Pluck").with_notes(
            [Note(i*beat,i*beat+beat//2,60+i) for i in range(8)])
        keys = Track.instrument_track("E-Piano","E-Piano")
        bass = Track.instrument_track("Bass 1","Bass").with_notes([Note(0,beat,40),Note(12*beat,13*beat,43)])
        app.reset_project((piano,keys,bass,app.tracks[0]),None)
        self.root.update_idletasks()
        self.addCleanup(lambda:app.roll and app.roll.leave())
        def click(x, row, dy=50, dx=0, to=None, state=0):
            y = app.row_tops[row]+dy-app.board.canvasy(0)
            end = y if to is None else app.row_tops[to]+dy-app.board.canvasy(0)
            app.press(SimpleNamespace(x=x,y=y,state=state))
            app.move(SimpleNamespace(x=x+dx,y=end,state=state))
            app.release(SimpleNamespace(x=x+dx,y=end,state=state))
        return app, beat, click

    def right_click(self, row, frame, dy=50):
        app = self.studio
        with patch.object(app.spot_menu,"tk_popup") as popup:
            app.context_menu(SimpleNamespace(x_root=round(app.board.winfo_rootx()+app.x_at(frame)),
                y_root=round(app.board.winfo_rooty()+app.row_tops[row]+dy-app.board.canvasy(0))))
        popup.assert_called_once()
        app.spot_state()
        return lambda title: app.spot_menu.entrycget(title,"state") != "disabled"

    def test_the_right_click_cuts_where_it_was_made(self):
        app, beat, click = self.notes_app()
        before, app.clipboard = app.tracks, None
        enabled = self.right_click(0,3*beat)
        # The playhead is there, nothing is marked and no piano roll opens.
        self.assertEqual((app.cursor,app.region,app.selected,app.roll),(3*beat,None,0,None))
        self.assertTrue(enabled("Hier teilen") and enabled("Löschen"))
        self.assertFalse(enabled("Hier einfügen"))
        app.spot_menu.invoke("Hier teilen")
        end = before[0].clips[0].end
        self.assertEqual([(c.offset,c.end) for c in app.tracks[0].clips],[(0,3*beat),(3*beat,end)])
        self.assertEqual(app.tracks[0].notes,before[0].notes)
        self.assertEqual(app.tracks[1:],before[1:])
        self.assertEqual(app.cursor,3*beat)
        # At the cut itself there is nothing left to cut on this track.
        self.assertFalse(self.right_click(0,3*beat)("Hier teilen"))
        self.assertIn("Blockgrenze",app.spot_menu.entrycget(0,"label"))
        app.undo()
        self.assertEqual(app.tracks,before)
        # On an empty place of a track only the others can be cut.
        enabled = self.right_click(1,3*beat)
        self.assertFalse(enabled("Hier teilen") or enabled("Löschen"))
        app.spot_menu.invoke("Alle Spuren hier teilen")
        self.assertEqual([len(t.clips) for t in app.tracks[:2]],[2,0])
        self.assertTrue(all(new is old for new,old in zip(app.tracks,before) if not any(
            c.offset < 3*beat < c.end for c in old.clips)))

    def test_the_right_click_still_edits_the_block_and_the_selection(self):
        app, beat, click = self.notes_app()
        before = app.tracks
        self.right_click(2,12.5*beat)
        app.spot_menu.invoke("Löschen")
        self.assertEqual([n.start for n in app.tracks[2].notes],[0])
        app.undo()
        # Inside a selection it stays, and the place is still the clicked one.
        app.choose(((0,2*beat,6*beat),))
        self.right_click(0,4*beat)
        self.assertEqual(app.region,(2*beat,6*beat))
        self.assertTrue(app.board.find_withtag("snap"))
        app.spot_menu.invoke("Kopieren")
        self.right_click(0,4*beat)
        app.spot_menu.invoke("Hier teilen")
        self.assertIn(4*beat,[c.offset for c in app.tracks[0].clips])
        app.undo()
        self.assertEqual(app.tracks,before)
        self.right_click(1,4*beat)
        app.spot_menu.invoke("Hier einfügen")
        self.assertEqual([n.start for n in app.tracks[1].notes],[at*beat for at in (4,5,6,7)])

    def test_everything_behind_a_place_moves_together(self):
        app, beat, click = self.notes_app()
        front = [[n.start for n in t.notes if n.start < 4*beat] for t in app.tracks]
        back = [[n.start for n in t.notes if n.start >= 4*beat] for t in app.tracks]
        self.right_click(1,4*beat)
        app.spot_menu.invoke("Alles ab hier markieren")
        self.assertEqual((app.region,app.rows),((4*beat,app.project_end),tuple(range(4))))
        width = app.x_at(8*beat)-app.x_at(4*beat)
        click(app.x_at(5*beat),0,dy=9,dx=width)
        self.assertEqual([[n.start for n in t.notes] for t in app.tracks],
                         [a+[at+4*beat for at in b] for a,b in zip(front,back)])

    def test_a_marked_part_is_pasted_on_another_note_track(self):
        app, beat, click = self.notes_app()
        def mark():
            app.selected, app.rows, app.region, app.cursor = 0,(0,),(2*beat,4*beat),2*beat
            app.range_edit("copy")
        # After copying a click on a note track chooses the place, even on the empty one.
        mark()
        click(app.x_at(4*beat)+3,1)
        self.assertIsNone(app.roll)
        self.assertEqual(app.selected,1)
        app.range_edit("paste")
        self.assertEqual([(n.start,n.pitch) for n in app.tracks[1].notes],[(4*beat,62),(5*beat,63)])
        self.assertEqual(app.tracks[1].instrument,"E-Piano")
        self.assertEqual(len(app.tracks),4)
        # The pasted notes open with one click, all others keep choosing a place.
        self.assertFalse(app.opens_roll(2,beat//2))
        click(app.x_at(4.5*beat),1)
        self.assertIsNotNone(app.roll)
        app.roll.leave()
        self.assertTrue(app.opens_roll(2,beat//2))
        # A click on the name keeps the original time. Notes that are there stay.
        mark()
        click(100,2,20)
        app.range_edit("paste")
        self.assertEqual([n.start for n in app.tracks[2].notes],[0,2*beat,3*beat,12*beat])
        mark()
        click(app.x_at(0)+2,2)
        app.range_edit("paste")
        self.assertEqual([n.start for n in app.tracks[2].notes],[0,0,beat,2*beat,3*beat,12*beat])
        # Escape ends choosing a place.
        mark()
        app.escape()
        click(app.x_at(beat//2),0)
        self.assertIsNotNone(app.roll)

    def test_deleting_leaves_everything_behind_in_place(self):
        app, beat, click = self.notes_app()
        audio = app.tracks[3]
        app.reset_project((app.tracks[0],schnitt.split(audio,(audio.offset+RATE//2,audio.offset+RATE))),None)
        self.root.update_idletasks()
        before = app.tracks
        starts = lambda: [n.start//beat for n in app.tracks[0].notes]
        def edit(action, row=0, region=(2*beat,4*beat)):
            app.selected, app.rows, app.region = row,(row,),region
            app.range_edit(action)
        for action in ("delete","cut"):
            edit(action)
            self.assertEqual(starts(),[0,1,4,5,6,7])
            if action == "cut":
                # Without a new place it goes back to where it was.
                app.range_edit("paste")
                self.assertEqual([(n.start,n.end,n.pitch) for n in app.tracks[0].notes],
                                 [(n.start,n.end,n.pitch) for n in before[0].notes])
                app.undo()
            app.undo()
        clips = before[1].clips
        edit("delete",1,(clips[0].offset,clips[0].end))
        self.assertEqual(app.tracks[1].clips,clips[1:])
        app.undo()
        edit("close")
        self.assertEqual(starts(),[0,1,2,3,4,5])

    def test_copy_first_then_add_the_track(self):
        app, beat, click = self.notes_app()
        app.selected, app.rows, app.region, app.cursor = 0,(0,),(2*beat,4*beat),2*beat
        app.range_edit("copy")
        app.add_instrument("Klavier")
        app.roll.leave()
        self.root.update_idletasks()
        click(app.x_at(6*beat),4)
        self.assertIsNone(app.roll)
        app.range_edit("paste")
        self.assertEqual([n.start for n in app.tracks[4].notes],[6*beat,7*beat])
        # Notes on a recording go to a track of their own, and the app says so.
        app.selected, app.rows, app.region = 3,(3,),None
        app.range_edit("paste")
        self.assertEqual(len(app.tracks),6)
        self.assertIn("neuen Spur",app.status["text"])

    def test_dragging_between_tracks_locks_to_the_beat(self):
        app, beat, click = self.notes_app()
        before = app.tracks
        # Straight down keeps the time, even a few pixels beside it.
        click(app.x_at(beat),0,9,dx=5,to=1)
        self.assertEqual([n.start for n in app.tracks[1].notes],[i*beat for i in range(8)])
        self.assertEqual((len(app.tracks[0].notes),app.tracks[1].instrument,app.rows),(0,"E-Piano",(1,)))
        app.undo()
        self.assertEqual(app.tracks,before)
        # Ctrl copies. Sideways the notes stay on the grid.
        click(app.x_at(beat),0,9,dx=app.x_at(4*beat)-app.x_at(0)+3,to=1,state=4)
        self.assertEqual(app.tracks[0],before[0])
        self.assertEqual([n.start for n in app.tracks[1].notes],[(i+4)*beat for i in range(8)])
        app.undo()
        click(app.x_at(beat),0,9,dx=app.x_at(4*beat)-app.x_at(0)+3)
        self.assertEqual(app.tracks[0].notes[0].start,4*beat)
        app.undo()
        # Only the marked part moves. A plain click on it marks the whole clip.
        app.selected, app.rows, app.region = 0,(0,),(2*beat,4*beat)
        click(app.x_at(3*beat),0,9,to=1)
        self.assertEqual([[n.start//beat for n in t.notes] for t in app.tracks[:2]],[[0,1,4,5,6,7],[2,3]])
        app.undo()
        app.selected, app.rows, app.region = 0,(0,),(2*beat,4*beat)
        click(app.x_at(3*beat),0,9)
        self.assertEqual(app.region,(app.tracks[0].clips[0].offset,app.tracks[0].clips[0].end))
        self.assertEqual(app.tracks,before)
        # On other notes both sound. On a recording nothing changes.
        click(app.x_at(beat),0,9,to=2)
        self.assertEqual(len(app.tracks[2].notes),10)
        app.undo()
        click(app.x_at(beat),0,9,to=3)
        self.assertEqual(app.tracks,before)
        self.assertIn("Notenspuren",app.status["text"])
        # Below the last track a new one appears. The name drags the whole track.
        y = app.row_tops[-1]+20-app.board.canvasy(0)
        app.press(SimpleNamespace(x=100,y=app.row_tops[0]+20-app.board.canvasy(0),state=4))
        app.move(SimpleNamespace(x=100,y=y,state=4))
        app.release(SimpleNamespace(x=100,y=y,state=4))
        self.assertEqual(len(app.tracks),5)
        self.assertEqual(app.tracks[4].notes,before[0].notes)
        self.assertFalse(app.board.find_withtag("move"))

    def test_a_marked_part_can_be_pulled_down_anywhere(self):
        app, beat, click = self.notes_app()
        app.selected, app.rows, app.region = 0,(0,),(2*beat,4*beat)
        click(app.x_at(3*beat),0,50,dx=4,to=1)
        self.assertEqual([[n.start//beat for n in t.notes] for t in app.tracks[:2]],[[0,1,4,5,6,7],[2,3]])
        app.undo()
        # Sideways a new range starts, and a click still opens the notes.
        app.selected, app.rows, app.region = 0,(0,),(0,4*beat)
        click(app.x_at(beat),0,50,dx=app.x_at(beat)-app.x_at(0))
        self.assertEqual(app.region,(beat,2*beat))
        click(app.x_at(1.5*beat),0,50)
        self.assertIsNotNone(app.roll)

    def test_a_range_on_notes_starts_on_the_beat(self):
        app, beat, click = self.notes_app()
        click(app.x_at(2*beat)+3,0,dx=app.x_at(2*beat)-app.x_at(0)-2)
        self.assertEqual(app.region,(2*beat,4*beat))
        app.range_edit("cut")
        self.assertEqual([n.end-n.start for n in app.clipboard.lanes[0].notes],[beat//2]*2)
        app.undo()
        app.snap_enabled.set(False)
        self.addCleanup(app.snap_enabled.set,True)
        click(app.x_at(2*beat)+3,0,dx=40)
        self.assertNotEqual(app.region[0],2*beat)

    def test_clips_move_past_each_other_and_beyond_the_end(self):
        app, beat, click = self.notes_app()
        lane = app.tracks[2]
        first, last = [(c.offset,c.end) for c in lane.clips]
        size = first[1]-first[0]
        # Beyond the last clip of the same track. The view keeps its scale while dragging.
        x = app.x_at(beat*.2)
        y = app.row_tops[2]+9-app.board.canvasy(0)
        px = app.geometry()[1]
        app.press(SimpleNamespace(x=x,y=y,state=0))
        app.move(SimpleNamespace(x=x+200,y=y,state=0))
        self.assertEqual(app.geometry()[1],px)
        self.assertTrue(app.board.find_withtag("move"))
        to = x+(last[1]-first[0])*px
        app.move(SimpleNamespace(x=to,y=y,state=0))
        app.release(SimpleNamespace(x=to,y=y,state=0))
        self.assertEqual([n.start for n in app.tracks[2].notes],[12*beat,last[1]])
        self.assertEqual(app.region,(last[1],last[1]+size))
        self.assertIsNone(app.view_span)
        self.assertFalse(app.board.find_withtag("move"))
        app.undo()
        self.assertEqual(app.tracks[2],lane)
        # At the edge of the window it scrolls on, further than the song is long.
        app.press(SimpleNamespace(x=x,y=y,state=0))
        app.move(SimpleNamespace(x=app.board.winfo_width()+5,y=y,state=0))
        for _ in range(20):
            app.go_on()
        app.release(SimpleNamespace(x=app.board.winfo_width()+5,y=y,state=0))
        self.assertGreater(app.tracks[2].notes[-1].start,last[1]+4*beat)
        self.assertEqual(app.tracks[2].notes[-1].start%(beat//2),0)
        self.assertIsNone(app.edge_job)
        app.undo()
        # Escape stops a drag and changes nothing.
        app.press(SimpleNamespace(x=x,y=y,state=0))
        app.move(SimpleNamespace(x=x+200,y=y,state=0))
        app.escape()
        app.release(SimpleNamespace(x=x+200,y=y,state=0))
        self.assertEqual(app.tracks[2],lane)
        self.assertIsNone(app.view_span)

    def test_ctrl_marks_several_clips_that_move_together(self):
        app, beat, click = self.notes_app()
        before = app.tracks
        piano, (one,two) = before[0].clips[0], before[2].clips
        parts = (0,piano.offset,piano.end), (2,two.offset,two.end)
        click(app.x_at(beat),0,9)
        # On the name or in the notes, both add the clip. It does not open.
        click(app.x_at(12.5*beat),2,50,state=4)
        self.assertIsNone(app.roll)
        self.assertEqual(app.selection(),parts)
        click(app.x_at(.5*beat),2,9,state=4)
        self.assertEqual(len(app.selection()),3)
        click(app.x_at(.5*beat),2,9,state=4)
        self.assertEqual(app.selection(),parts)
        self.assertEqual(app.tracks,before)
        # Only what is marked is lit up, not the clip between.
        lit = [app.board.coords(item) for item in app.board.find_withtag("selection")]
        self.assertFalse([box for box in lit if box[1] >= app.row_tops[1] and box[0] < app.x_at(4*beat)])
        # All of it moves together, everything else stays.
        click(app.x_at(beat),0,9,dx=app.x_at(4*beat)-app.x_at(0)+2)
        self.assertEqual(app.tracks[0].notes[0].start,4*beat)
        self.assertEqual([n.start for n in app.tracks[2].notes],[0,16*beat])
        self.assertEqual(app.selection(),tuple((row,lo+4*beat,hi+4*beat) for row,lo,hi in parts))
        app.undo()
        self.assertEqual((app.tracks,app.selection()),(before,parts))
        # Copy and paste keep the shape. Delete takes only the marked clips.
        app.range_edit("copy")
        app.range_edit("paste")
        self.assertEqual([len(t.notes) for t in app.tracks[:3]],[16,0,3])
        app.undo()
        app.range_edit("delete")
        self.assertEqual([len(t.notes) for t in app.tracks[:3]],[0,0,1])
        app.undo()
        app.range_edit("duplicate")
        self.assertEqual([[n.start//beat for n in t.notes] for t in app.tracks[4:]],[list(range(8)),[12]])
        app.undo()
        # A plain click marks only one again. Ctrl on a track name takes all its clips.
        click(app.x_at(beat),0,9)
        self.assertEqual(app.selection(),parts[:1])
        click(100,2,20,state=4)
        self.assertEqual(len(app.selection()),3)
        click(100,2,20,state=4)
        self.assertEqual(app.selection(),parts[:1])
        # Dragging with Ctrl from an empty place adds a range.
        click(app.x_at(12*beat)+2,2,50,dx=app.x_at(beat)-app.x_at(0),state=4)
        self.assertEqual(app.selection(),(parts[0],(2,12*beat,13*beat)))
        click(app.x_at(beat),0,9,state=4)
        app.select_all()
        self.assertEqual(len(app.selection()),4)

    def test_a_curve_goes_only_to_the_marked_clips(self):
        app, beat, click = self.notes_app()
        app.selected = 2
        first, last = app.tracks[2].clips
        click(app.x_at(12.5*beat),2,9)
        click(app.x_at(beat),0,9,state=4)
        app.selected = 2
        self.assertEqual(app.curve_target(),([(last.offset,last.end,())],"Nur der markierte Block"))

    def test_a_recording_moves_only_to_a_free_place(self):
        app = self.studio
        t = app.tracks[0]
        other = Track.empty("Leer",2)
        app.reset_project((t,t,other),None)
        self.root.update_idletasks()
        before = app.tracks
        x = app.x_at(t.offset+t.length//2)
        def drag(to):
            app.press(SimpleNamespace(x=x,y=app.row_tops[0]+9-app.board.canvasy(0),state=0))
            app.release(SimpleNamespace(x=x+2,y=app.row_tops[to]+9-app.board.canvasy(0),state=0))
        # It goes next to the other one, never over it.
        drag(1)
        self.assertEqual(app.tracks[0].clips,())
        self.assertEqual(sorted((c.offset,c.end) for c in app.tracks[1].clips),
                         [(t.offset,t.clips[0].end),(t.clips[0].end,2*t.clips[0].end-t.offset)])
        app.undo()
        self.assertEqual(app.tracks,before)
        drag(2)
        self.assertEqual((app.tracks[0].clips,app.tracks[2].offset),((),t.offset))

    def drain(self):
        app = self.studio
        while app.rendering:
            app.executor.submit(lambda:None).result(timeout=10)
            while not app.results.empty():
                callback, result = app.results.get()
                callback(result)

    def test_clicks_while_playing_never_interrupt_the_song(self):
        from instrumente import Note
        app = self.studio
        lane = Track.instrument_track("Bass 1","Bass").with_notes([Note(0,RATE,40),Note(RATE,2*RATE,43)])
        app.reset_project((app.tracks[0],lane),None)
        self.root.update_idletasks()
        self.drain()
        self.addCleanup(lambda:app.roll and app.roll.leave())
        def click(x, y, dx=0):
            for step, at in ((app.press,x),(app.move,x+dx),(app.release,x+dx)):
                step(SimpleNamespace(x=at,y=y-app.board.canvasy(0),state=0))
        with (patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream") as stream,
              patch("pianoroll.sd.play"), patch("pianoroll.sd.stop")):
            app.seek(RATE)
            app.play()
            app.transport.position = 3*RATE
            # A click into a recording or beside the notes only sets the next start point.
            for row, at in ((0,2),(1,5)):
                click(app.x_at(at*RATE),app.row_tops[row]+50)
                self.assertAlmostEqual(app.start_point()/RATE,at,delta=.05)
            app.mark_cursor()
            self.assertGreater(len(app.board.find_withtag("cursor")),3)
            # Marking a clip or a range does not stop either.
            click(app.x_at(RATE),app.row_tops[1]+9)
            self.assertEqual(app.region,(0,2*RATE))
            click(app.x_at(RATE),app.row_tops[1]+50,40)
            self.assertIsNone(app.roll)
            self.assertAlmostEqual(app.region[0]/RATE,1,delta=.05)
            click(app.x_at(4*RATE),app.row_tops[0]+50)
            # One click opens the notes. The second click of a double click sets no note.
            click(app.x_at(RATE//2),app.row_tops[1]+50)
            roll = app.roll
            self.assertIsNotNone(roll)
            press = SimpleNamespace(x=300,y=150,state=0)
            roll.press(press)
            roll.release(press)
            self.assertEqual(len(roll.notes),2)
            # The guard ends by itself once the view is drawn.
            limit = time.monotonic()+5
            while roll.quiet_until > time.monotonic() and time.monotonic() < limit:
                self.root.update()
            press.y = roll.y(47)+5
            roll.press(press)
            roll.release(press)
            self.assertEqual(len(roll.notes),3)
            self.drain()
            self.assertFalse(roll.chase)
            app.undo()
            self.drain()
            roll.sync()
            self.assertEqual(len(roll.notes),2)
            roll.leave()
            self.assertEqual((app.transport.mode,app.transport.position,stream.call_count),("play",3*RATE,1))
            self.assertAlmostEqual(app.start_point()/RATE,4,delta=.05)
            # The ruler jumps there and plays on.
            app.press(SimpleNamespace(x=app.x_at(2*RATE),y=10,state=0))
            self.assertEqual(app.transport.mode,"play")
            self.assertAlmostEqual(app.transport.location()/RATE,2,delta=.05)
            # A loop turned on now runs over the range that was marked while playing.
            click(app.x_at(3*RATE),app.row_tops[0]+50,60)
            region = app.region
            app.toggle_loop()
            self.assertEqual((app.transport.loop_start,len(app.transport.audio)),region)
            app.toggle_loop()
            app.stop()
        # Without playback the notes open with the start point where the click was.
        app.region = None
        click(app.x_at(RATE//2),app.row_tops[1]+50)
        self.assertAlmostEqual(app.cursor/RATE,.5,delta=.05)
        app.roll.leave()

    def test_the_clock_survives_opening_notes_and_errors(self):
        from instrumente import Note
        app = self.studio
        lane = Track.instrument_track("Bass 1","Bass").with_notes([Note(0,2*RATE,40)])
        app.reset_project((app.tracks[0],lane),None)
        self.root.update_idletasks()
        self.drain()
        self.addCleanup(lambda:app.roll and app.roll.leave())
        def tick():
            before = app.tick_job
            app.root.after_cancel(before)
            app.tick()
            self.assertNotEqual(app.tick_job,before)
        with (patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.OutputStream"),
              patch("pianoroll.sd.play"), patch("pianoroll.sd.stop")):
            app.play()
            app.transport.position = RATE
            app.open_roll(1,RATE,True)
            # The clock can come round before the notes were drawn for the first time.
            self.assertIsNone(app.roll.top)
            tick()
            self.root.update()
            app.roll.edit([Note(0,RATE,43)])
            app.roll.leave()
            app.stop()
            # An error in one round loses neither the clock nor the finished mix.
            with patch.object(app,"paint_meter",side_effect=ValueError), self.assertRaises(ValueError):
                app.tick()
            app.play()
            limit = time.monotonic()+10
            while app.transport.mode != "play" and time.monotonic() < limit:
                self.root.update()
            self.assertEqual(app.transport.mode,"play")
            app.stop()

    def test_menus_and_dialogs_stay_on_the_monitor_of_the_window(self):
        import oberflaeche
        app = self.studio
        with patch.object(oberflaeche,"work_area",return_value=(-2560,0,0,1400)) as area:
            app.edit_menu.tk_popup(-1500,300)
            self.root.update()
            self.assertEqual(area.call_args.args[1:],(-1500,300))
            self.assertTrue(-1510 <= app.edit_menu.popup.winfo_rootx() <= -1490)
            app.edit_menu.dismiss()
            app.edit_menu.tk_popup(-5,300)
            self.root.update()
            menu = app.edit_menu.popup
            self.assertLessEqual(menu.winfo_rootx()+menu.winfo_width(),0)
            app.edit_menu.dismiss()
        left,top,right,bottom = oberflaeche.work_area(self.root,10,10)
        self.assertTrue(left <= 10 < right and top <= 10 < bottom)

    def test_shortcuts_work_with_caps_lock(self):
        app = self.studio
        for key in ("c","C","v","V","x","s","S"):
            self.assertTrue(self.root.bind(f"<Control-{key}>"))

    def test_each_function_has_one_place(self):
        app = self.studio
        def entries(menu):
            return [menu.entrycget(i,"label") for i in range(menu.index("end")+1) if menu.type(i)!="separator"]
        labels = sum((entries(m) for m in (app.file_menu,app.edit_menu,app.track_menu,app.lane_menu)),[])
        self.assertEqual(len(labels),len(set(labels)))
        def captions(parent):
            for w in parent.winfo_children():
                if w.winfo_class()=="TButton" and w.cget("text").strip():
                    yield w.cget("text").replace("▾","").strip()
                yield from captions(w)
        bar = list(captions(app.toolbar.master))
        self.assertEqual(sorted(bar),sorted(["Datei","Bearbeiten","Aufnehmen","Loop","Spur hinzufügen","Exportieren"]))

    def test_dialogs_use_the_own_window_and_return_answers(self):
        from oberflaeche import Window, message, prompt
        root = self.root
        def answer(action):
            def run():
                win = root.grab_current()
                self.assertIsInstance(win,Window)
                self.assertTrue(win.overrideredirect())
                action(win)
            root.after(60,run)
        def press(text):
            def find(w):
                for child in w.winfo_children():
                    if child.winfo_class()=="TButton" and child.cget("text")==text:
                        return child
                    if found := find(child):
                        return found
            return lambda win:find(win).invoke()
        choices = (("Ja",True),("Nein",False))
        for text, value in (("Ja",True),("Nein",False),("✕",None)):
            answer(press(text))
            self.assertIs(message(root,"Frage","Text",choices),value)
        answer(press("Übernehmen"))
        self.assertEqual(prompt(root,"Name","Name","Lead"),"Lead")
        answer(press("Abbrechen"))
        self.assertIsNone(prompt(root,"Name","Name","Lead"))
        self.assertIsNone(root.grab_current())
        # A message above another dialog gives the input back to it.
        below = Window(root,"Unten")
        below.present()
        answer(press("OK"))
        message(below,"Oben","Text")
        self.assertEqual(root.grab_current(),below)
        below.dismiss()
        self.assertIsNone(root.grab_current())

    def test_empty_space_context_menu_records_into_clicked_mono_lane(self):
        app=self.studio
        app.reset_project([],None)
        event=SimpleNamespace(x_root=app.board.winfo_rootx()+200,y_root=app.board.winfo_rooty()+100)
        with patch.object(app.track_menu,"tk_popup") as popup:
            app.context_menu(event)
            popup.assert_called_once()
        app.track_menu.invoke("Leere Mono-Spur")
        self.assertEqual((len(app.tracks),app.tracks[0].channels,app.tracks[0].clips),(1,1,()))
        self.mouse("<Button-1>",app.x_at(3*RATE))
        self.mouse("<ButtonRelease-1>",app.x_at(3*RATE))
        start=app.cursor
        self.assertLess(abs(start-3*RATE),RATE//25)
        old_input,old_listen=app.input_id,app.listen
        app.input_id,app.listen=42,False
        try:
            with patch("transport.audio_rate",return_value=(RATE,0)), patch("transport.sd.InputStream") as stream:
                for level in (.25,.5):
                    app.record_btn.invoke()
                    self.assertEqual(app.record_row,0)
                    self.assertEqual(stream.call_args.kwargs["device"],42)
                    self.assertEqual(stream.call_args.kwargs["channels"],1)
                    chunk=np.full((2048,1),level,dtype="float32")
                    app.transport.input(chunk,len(chunk),None,SimpleNamespace(input_overflow=False))
                    app.mark_cursor()
                    app.stop()
                    clip,=app.tracks[0].clips
                    self.assertEqual((app.selected,app.cursor,clip.offset),(0,start,start))
                    np.testing.assert_array_equal(clip.asset.samples,chunk)
                    if level==.25:
                        self.assertEqual(len(app.tracks),1)
                self.assertEqual(len(app.tracks),2)
                self.assertTrue(app.tracks[1].mute)
                np.testing.assert_array_equal(app.tracks[1].clip,np.full((2048,1),.25))
                app.undo()
                self.assertEqual(len(app.tracks),1)
        finally:
            app.input_id,app.listen=old_input,old_listen

    def test_stereo_lanes_draw_two_independent_waveforms_at_each_zoom(self):
        app=self.studio
        app.reset_project([],None)
        app.track_menu.invoke("Leere Stereo-Spur")
        old_input,old_listen=app.input_id,app.listen
        app.input_id,app.listen=42,False
        try:
            with patch("transport.audio_rate",return_value=(RATE,0)), patch("transport.sd.InputStream") as stream:
                app.record_btn.invoke()
                self.assertEqual(stream.call_args.kwargs["channels"],2)
                left=np.sin(np.arange(RATE*4)*.1).astype("float32")
                chunk=np.column_stack((left,np.zeros_like(left)))
                app.transport.input(chunk,len(chunk),None,SimpleNamespace(input_overflow=False))
                app.stop()
        finally:
            app.input_id,app.listen=old_input,old_listen
        self.assertEqual(len(app.tracks),1)
        self.assertEqual(app.tracks[0].channels,2)
        np.testing.assert_array_equal(app.tracks[0].clip,chunk)
        for span in (RATE*20,RATE,64):
            app.set_view(0,span)
            kind="line" if span==64 else "polygon"
            items=[i for i in app.board.find_withtag("clip_detail")
                   if app.board.type(i)==kind and len(app.board.coords(i))>4]
            self.assertEqual(len(items),2)
            ly,ry=[app.board.coords(i)[1::2] for i in items]
            self.assertGreater(max(ly)-min(ly),10)
            self.assertLess(max(ly),min(ry))
            self.assertEqual(max(ry),min(ry))
        app.track_menu.invoke("Leere Mono-Spur")
        self.assertEqual(app.row_at(app.row_tops[1]-1),0)
        self.assertEqual(app.row_at(app.row_tops[1]+1),1)

    def test_microphone_and_backing_remain_separate_in_duplex_recording(self):
        app=self.studio
        backing=app.tracks
        app.add_empty_track(1)
        self.mouse("<Button-1>",app.x_at(RATE),row=2)
        self.mouse("<ButtonRelease-1>",app.x_at(RATE),row=2)
        previous=(app.input_id,app.listen)
        app.input_id,app.listen=42,True
        try:
            with patch("transport.audio_rate",return_value=(RATE,2)), patch("transport.sd.Stream") as stream:
                app.record_btn.invoke()
                while app.rendering:
                    app.executor.submit(lambda:None).result(timeout=10)
                    while not app.results.empty():
                        callback,result=app.results.get()
                        callback(result)
                self.assertEqual(stream.call_args.kwargs["channels"],(1,2))
                voice=np.full((RATE//2,1),.05,dtype="float32")
                output=np.empty((len(voice),2),dtype="float32")
                app.transport.duplex(voice,output,len(voice),SimpleNamespace(outputBufferDacTime=0,inputBufferAdcTime=0),
                                     SimpleNamespace(input_overflow=False))
                np.testing.assert_allclose(output,.4)
                app.root.after_cancel(app.tick_job)
                app.tick()
                self.assertIn("Auto-Pegel +17.1 dB",app.status["text"])
                app.record_btn.invoke()
                self.assertEqual(app.tracks[:2],backing)
                self.assertEqual(len(app.tracks),3)
                self.assertEqual(app.tracks[2].offset,RATE)
                np.testing.assert_array_equal(app.tracks[2].clip,voice)
                while app.rendering:
                    app.executor.submit(lambda:None).result(timeout=10)
                    while not app.results.empty():
                        callback,result=app.results.get()
                        callback(result)
                for mix in (app.original,app.listen_mix,app.mix):
                    np.testing.assert_allclose(mix[RATE:RATE+len(voice)],.76,atol=1e-6)
        finally:
            app.input_id,app.listen=previous
