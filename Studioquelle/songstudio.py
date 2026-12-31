"""Songstudio – eigenständiger Mehrspur-Editor für Gesang, Beats und Keyboard."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import fields, replace
from pathlib import Path
import math
import queue
import sys
import time
import tkinter as tk
from tkinter import filedialog, ttk

import start  # before sounddevice
import numpy as np
import sounddevice as sd

from mischpult import Asset, Clip, KEYS, Mixer, RATE, ROLES, Track, chroma, from_file, load_project, read_sample, render_tracks, save_project, store_tracks, unheard
from autoexport import audition, export_blend, export_master
from einstellungen import Settings, export_types, saved_devices
import updates
from transport import Transport, devices
import vorhoeren
import klangspeicher
import pegel
from audacity_import import load_audacity

import melodie
import schnitt
from arrangement import Arrangement, CLIP_INSET, HEADER_BOTTOM, LEFT, ROW, RULER, timestamp
from fenster import TitleBar
from pianoroll import PianoRoll
from instrumente import BASSES, CUSTOM, DRUMS, HIGH, LOW, name as note_name
from oberflaeche import (CurveEditor, BG, PAPER, INK, SOFT, DARK, GRID, LIGHT, ACCENT, SUB, FIELD,
                        EDGE, COLORS, ROLE_ICON, Dropdown, Compare, ExportProgress, Progress, Artwork, Window,
                        message, prompt, style, button, label, rule, toggle)
AUDIO = [("Audiodateien", "*.wav *.mp3 *.flac *.ogg *.aif *.aiff *.opus"), ("Alle Dateien", "*.*")]
PROJECT = [("Songstudio-Projekt", "*.songstudio")]
AUDACITY_SUFFIXES = (".aup4", ".aup3", ".aup")
PROJECT_SUFFIXES = (".songstudio", *AUDACITY_SUFFIXES)
OPEN_PROJECT = [
    ("Alle Projekte", " ".join("*" + ext for ext in PROJECT_SUFFIXES)),
    ("Audacity-Projekt", " ".join("*" + ext for ext in AUDACITY_SUFFIXES)),
    *PROJECT,
]
FX_PRESETS = (("Intim",12,0),("Breiter Refrain",27,45),("Große Bühne",52,26))
# Fields of a track that the side panel updates in place or does not show at all, see Studio.inspector.
PANEL_LIVE = frozenset(("name","gain","import_gain","strength","hall","choir","mute","solo","bpm","timbre","channels",
                        "asset","start","stop","offset","extra_clips","clip_name","clip_curve","instrument"))


def clock(frame):
    seconds = max(frame, 0) / RATE
    return f"{int(seconds)//60:02}:{seconds%60:04.1f}"




class Studio(Arrangement):
    def __init__(self, root):
        self.root = root
        self.tracks = ()
        self.project_end = 0
        self.saved = self.tracks
        self.path = None
        self.import_name = None
        self.selected = -1
        self.roll = None
        self.note_copy = ()
        # Start of the copied range and of its first note, if they come from the overview.
        self.note_origin = None
        self.undo_stack, self.redo_stack = [], []
        self.cursor = 0
        self.mixer, self.transport = Mixer(), Transport()
        self.executor = ThreadPoolExecutor(max_workers=1)
        # Saving and opening must not queue up behind the mix or Auto-Tune.
        self.files = ThreadPoolExecutor(max_workers=1)
        self.results = queue.Queue()
        self.rev = 0
        self.rendering = False
        self.mix_rev = 0
        self.mix = np.zeros((0, 2), dtype="float32")
        self.master = None
        self.listen_mix = self.mix
        self.music_levels = np.empty(0)
        self.record_level = None
        self.original = None
        self.guides = []
        self.listen_rev = 0
        self.key = 0
        self.analysis = {}
        self.pending = None
        self.ghosts = None  # names of the tracks shown in the piano roll, None for all
        self.loop = False
        self.busy = False
        self.file_job = None  # (text, start, share) of what the file thread is doing
        self.mix_share, self.mix_started = 0., 0.
        self.ready_song = None  # the finished mix of a project that is just being opened
        self.tuned = False  # whether listen_mix already has Auto-Tune
        self.closed = False
        self.init_arrangement()
        self.input_id, self.output_id = saved_devices()
        self.channels = 1
        self.listen = True
        self.record_role = "Gesang"
        self.record_row = None
        self.record_before = None
        self.record_view = None
        self.last_folder = str(Path.home())
        self.root.title("Songstudio")
        self.root.geometry(f"{min(1320,root.winfo_screenwidth()-40)}x{min(840,root.winfo_screenheight()-90)}")
        self.root.minsize(940, 620)
        self.root.configure(bg=BG)
        icon = Path(__file__).with_name("songstudio.ico")
        if icon.exists():
            self.root.iconbitmap(str(icon))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.build()
        self.refresh()
        self.bind()
        self.tick_job = self.root.after(50, self.tick)
        self.root.bind("<Destroy>", self.cancel_tick, add="+")

    def cancel_tick(self, event):
        if event.widget is self.root:
            self.root.after_cancel(self.tick_job)

    def bind(self):
        actions = {"<Control-s>": self.save, "<Control-Shift-S>": lambda: self.save(as_new=True),
                   "<Control-o>": self.open_project, "<Control-n>": self.new,
                   "<Control-comma>": self.settings,
                   "<Control-z>": self.undo, "<Control-y>": self.redo,
                   "<Control-Shift-Z>": self.redo, "<space>": self.play,
                   "<Home>": lambda: self.jump(0), "<End>": lambda: self.jump(self.duration()),
                   "<Escape>": self.escape, "<Delete>": lambda: self.range_edit("delete"),
                   "<BackSpace>": lambda: self.range_edit("delete"), "<Control-k>": lambda: self.range_edit("delete"),
                   # "Key" matters: Tk reads <Control-1> as Ctrl plus the left mouse button.
                   "<Control-Key-1>": lambda: self.zoom(.5), "<Control-Key-3>": lambda: self.zoom(2),
                   "<Control-Key-2>": lambda: self.set_view(self.cursor-5*RATE,10*RATE),
                   "<l>": self.toggle_loop, "<p>": self.pause, "<Control-f>": self.fit_project, "<Control-e>": self.fit_selection, "<r>": self.record}
        self.root.bind("<Button>",self.regain,add="+")
        for _, _, key, action in self.commands:
            if key:
                actions["<Control-"+key+">"] = action
        for key, action in actions.items():
            def handler(event, act=action, shortcut=key):
                widget = event.widget
                if isinstance(widget, str):
                    # The focused widget was just rebuilt, for example in the side panel.
                    widget = self.root
                if widget.winfo_toplevel() != self.root:
                    return
                kind = widget.winfo_class()
                if self.roll is not None:
                    if kind=="Spinbox" and shortcut not in ("<Escape>","<space>","<Control-s>"):
                        return
                    self.roll.shortcut(shortcut)
                    return "break"
                if kind in ("Entry","TEntry","Text","Spinbox","TSpinbox"):
                    return
                if kind=="TCombobox" and not shortcut.startswith("<Control-"):
                    return
                # In the main window the space bar always starts and stops playback or a
                # recording, even when a clicked button still has the keyboard focus.
                act()
                return "break"
            self.root.bind(key, handler)
            if key[-2].isalpha() and key[-3] in "<-":
                # With Caps Lock on, Tk reports the other case for the same key.
                self.root.bind(key[:-2]+key[-2].swapcase()+">", handler)

    def regain(self, _):
        """Whoever clicks into the window also types there, even if Tk has lost track of it."""
        try:
            if self.root.focus_get() is None:
                (self.root.focus_lastfor() or self.root).focus_force()
        except KeyError:
            pass  # The list of a combobox has it.

    def escape(self):
        if self.transport.mode or self.pending:
            self.stop()
        else:
            self.region = self.placing = None
            self.let_go()
            self.draw()

    def jump(self, frame):
        if self.transport.mode == "record":
            return
        self.seek(frame)
        if not self.view_start <= frame < self.view_start+self.span():
            self.set_view(frame-self.span()/2,self.span())

    def tool(self, parent, symbol, action, help_text, bg=SUB):
        item=button(parent,"",action,bg,INK,self.art.icon(symbol))
        item.pack(side="left",padx=1)
        def hint(_):
            self._previous_status=self.status["text"]
            self.info(help_text)
        def restore(_):
            if self.status["text"]==help_text:
                self.info(self._previous_status)
        item.bind("<Enter>",hint)
        item.bind("<Leave>",restore)
        return item

    def build(self):
        r = self.root
        style(r)
        self.title_bar = TitleBar(r)
        self.art = Artwork(r)
        icon = self.art.icon
        top = tk.Frame(r,bg=BG,padx=18,pady=11)
        top.pack(fill="x")
        brand = tk.Canvas(top,width=34,height=34,bg=BG,highlightthickness=0)
        brand.pack(side="left")
        for i,h in enumerate((5,14,24,12,19,7)):
            x=4+5*i
            brand.create_line(x,17-h/2,x,17+h/2,width=3,capstyle="round",
                              fill=(ACCENT,ACCENT,ACCENT,"#71dbe4","#7ac2ff","#b49aff")[i])
        self.brand=label(top,"Songstudio",16,INK,True)
        self.file_btn=button(top,"Datei  ▾",None,BG,LIGHT)
        self.file_btn.pack(side="left",padx=(10,0))
        files=self.file_menu=Dropdown(self.file_btn)
        for text,shortcut,action in (("Neuer Song","Strg+N",self.new),("Projekt öffnen …","Strg+O",self.open_project),
                                     ("Speichern","Strg+S",self.save),("Speichern unter …","Strg+Umschalt+S",lambda:self.save(True))):
            files.add_command(label=text,accelerator=shortcut,command=action)
        files.add_separator()
        files.add_command(label="Exportklang vorhören",command=lambda:self.export_dialog(preview=True))
        files.add_command(label="Einstellungen …",accelerator="Strg+,",command=self.settings)
        # Everything that needs a song sits in one bar and appears with the first track.
        bar=self.toolbar=tk.Frame(top,bg=BG)
        self.edit_btn=button(bar,"Bearbeiten  ▾",None,BG,LIGHT)
        self.edit_btn.pack(side="left")
        self.edit_menu=Dropdown(self.edit_btn,self.menu_state)
        self.edit_commands(self.edit_menu)
        self.spot_menu=Dropdown(self.root,self.spot_state)
        self.spot_commands(self.spot_menu)
        button(bar,"  Exportieren",self.export_dialog,ACCENT,BG,icon("export","dark")).pack(side="right",padx=(10,0))
        self.lead_rule=rule(bar,True)
        self.lead_rule.pack(side="left",fill="y",padx=10,pady=5)
        self.back_btn=self.tool(bar,"back",lambda:self.jump(0),"Zum Anfang   ·   Pos1",BG)
        self.play_btn=button(bar,"",self.play_or_stop,ACCENT,BG,icon("play","dark"))
        self.play_btn.pack(side="left",padx=4)
        self.pause_btn=self.tool(bar,"pause",self.pause,"Pause und an derselben Stelle weiter   ·   P",BG)
        self.pause_style=self.pause_btn.cget("style")
        self.record_btn=button(bar,"  Aufnehmen",self.record,"#482934","#ffb5b4",icon("record","accent"))
        self.record_btn.pack(side="left",padx=(4,3))
        self.loop_button=button(bar,"Loop",self.toggle_loop,BG,LIGHT)
        self.loop_style=self.loop_button.cget("style")
        self.loop_button.config(width=7,padding=(4,6))
        self.loop_button.pack(side="left",padx=(2,0))
        self.timer=label(bar,"00:00.000",14,ACCENT)
        self.timer.config(font=("Cascadia Mono",14))
        self.timer.pack(side="left",padx=(8,6))
        self.total=label(bar,"",10,SOFT)
        self.divider=rule(bar,True)
        self.divider.pack(side="left",fill="y",padx=10,pady=5)
        self.add=button(bar,"  Spur hinzufügen  ▾",None,FIELD,INK,icon("plus"))
        self.add.pack(side="left",padx=(0,6))
        self.undo_btn=self.tool(bar,"undo",self.undo,"Rückgängig   ·   Strg+Z",BG)
        self.redo_btn=self.tool(bar,"redo",self.redo,"Wiederherstellen   ·   Strg+Y",BG)
        for w,name in ((self.undo_btn,"undo"),(self.redo_btn,"redo")):
            w.configure(image=(icon(name,"light"),"disabled",icon(name,"disabled")))
        bar.bind("<Configure>",self.fit_toolbar)
        rule(r).pack(fill="x")
        footer=tk.Frame(r,bg=BG,padx=16,pady=5)
        footer.pack(side="bottom",fill="x")
        # Listening and viewing controls stay out of the way of the editing bar.
        view=self.view_bar=tk.Frame(footer,bg=BG)
        zoom=tk.Frame(view,bg=BG)
        zoom.pack(side="right",padx=(14,0))
        self.zoom_bar(zoom)
        self.meter=tk.Canvas(view,width=98,height=18,bg=BG,highlightthickness=0)
        self.meter.pack(side="right")
        self.meter_title=label(view,"AUSGANG",8,SOFT,True)
        self.meter_title.pack(side="right",padx=8)
        self.compare=Compare(view,self.transport)
        self.range_label=label(view,"",9,ACCENT)
        self.range_label.pack(side="right",padx=12)
        self.progress=Progress(footer)
        self.status=label(footer,"",9,SOFT)
        self.status.pack(side="left",fill="x",expand=True,padx=(0,12))
        body=self.body=tk.Frame(r,bg=BG)
        body.pack(fill="both",expand=True)
        sidebar=self.sidebar=tk.Frame(body,bg=PAPER,width=300)
        sidebar.pack_propagate(False)
        self.fx_tab = self.advanced = False
        self.shown_track = -1
        self.side_layout, self.side_live, self.curve_editor, self.hint = None, [], None, None
        self.side_view=tk.Canvas(sidebar,bg=PAPER,bd=0,highlightthickness=0)
        side_scroll=ttk.Scrollbar(sidebar,command=self.side_view.yview)
        def scroll_extent(lo,hi):
            side_scroll.set(lo,hi)
            if float(lo)>0 or float(hi)<.999:
                if not side_scroll.winfo_manager():
                    side_scroll.pack(side="right",fill="y",before=self.side_view)
            elif side_scroll.winfo_manager():
                side_scroll.pack_forget()
        self.side_view.configure(yscrollcommand=scroll_extent)
        self.side_view.pack(fill="both",expand=True)
        self.side=tk.Frame(self.side_view,bg=PAPER,padx=16,pady=14)
        anchor=self.side_view.create_window(0,0,anchor="nw",window=self.side)
        self.side.bind("<Configure>",lambda _:self.side_view.configure(scrollregion=self.side_view.bbox("all")))
        self.side_view.bind("<Configure>",lambda e:self.side_view.itemconfig(anchor,width=e.width))
        def scroll_inspector(e):
            if str(e.widget).startswith(str(self.side_view)) and self.side.winfo_height()>self.side_view.winfo_height():
                self.side_view.yview_scroll(-int(e.delta/120),"units")
        r.bind_all("<MouseWheel>",scroll_inspector,add="+")
        editor=self.editor=tk.Frame(body,bg=DARK)
        editor.pack(side="left",fill="both",expand=True)
        self.hscroll=ttk.Scrollbar(editor,orient="horizontal",command=self.scroll_time)

        self.board=tk.Canvas(editor,bg=DARK,highlightthickness=0,takefocus=True)
        scroll=ttk.Scrollbar(editor,command=self.board.yview)
        def board_extent(lo,hi):
            scroll.set(lo,hi)
            if float(lo)>0 or float(hi)<.999:
                if not scroll.winfo_manager():
                    scroll.pack(side="right",fill="y",before=self.board)
            elif scroll.winfo_manager():
                scroll.pack_forget()
        self.board.configure(yscrollcommand=board_extent)
        self.board.pack(fill="both",expand=True)
        self.start_buttons = [
            button(self.board, "  Projekt öffnen", self.open_project, ACCENT, BG, icon("open","dark")),
            button(self.board, "  Instrumental laden", lambda:self.import_audio("Beat"), FIELD, INK, icon("beat")),
            button(self.board, "  Aufnehmen", self.record, FIELD, INK, icon("record","accent"))]
        self.note_start = button(self.board,"  Notenspur erstellen  ▾",None,DARK,ACCENT,icon("keys","accent"))
        self.instrument_commands(Dropdown(self.note_start))
        # Drawing at once saves the old picture from being painted in the new size first.
        self.board.bind("<Configure>", lambda _: self.draw())
        self.board.bind("<Button-1>",self.press)
        self.board.bind("<B1-Motion>",self.move)
        self.board.bind("<ButtonRelease-1>",self.release)
        self.board.bind("<Button-3>",self.context_menu)
        self.track_menu=Dropdown(self.add)
        self.track_commands(self.track_menu)
        self.lane_menu=Dropdown(self.board)
        self.lane_menu.add_command(label="Umbenennen …",command=self.rename)
        self.lane_menu.add_command(label="Anfang am Abspielkopf kürzen",command=lambda:self.trim(True))
        self.lane_menu.add_command(label="Ende am Abspielkopf kürzen",command=lambda:self.trim(False))
        self.lane_menu.add_separator()
        self.lane_menu.add_command(label="Spur entfernen",
                                   command=lambda:self.change(self.tracks[:self.selected]+self.tracks[self.selected+1:]))
        self.board.bind("<MouseWheel>",lambda e:self.board.yview_scroll(-int(e.delta/120),"units"))
        self.board.bind("<Double-Button-1>",self.double_click)
        self.board.bind("<Motion>",self.pointer)
        self.board.bind("<Leave>",lambda _:self.clear_snap())
        self.board.bind("<Control-MouseWheel>",self.wheel_zoom)
        self.board.bind("<Shift-MouseWheel>",self.wheel_pan)
        for key,direction in (("Left",-1),("Right",1)):
            self.board.bind("<"+key+">",lambda e,d=direction:self.nudge(d,False))
            self.board.bind("<Shift-"+key+">",lambda e,d=direction:self.nudge(d,True))

    def settings(self):
        if self.editable():
            self.stop()
            Settings(self)

    def instrument_commands(self, menu):
        for text, sound in (("Bass","Bass"),("Melodie","E-Piano"),("Drums","Kick")):
            menu.add_command(label=text,image=self.art.icon("keys","muted"),compound="left",
                             command=lambda s=sound:self.add_instrument(s))
        menu.add_command(label="Eigener Klang …",image=self.art.icon("keys","muted"),compound="left",
                         command=self.load_sample)

    def track_commands(self, menu):
        """The single place for everything that creates a track."""
        menu.add_heading("Audiodatei laden")
        for role in ROLES:
            name = "Instrumental" if role=="Beat" else role
            menu.add_command(label=name+" …",image=self.art.icon(ROLE_ICON[role],"muted"),compound="left",
                             command=lambda r=role:self.import_audio(r))
        menu.add_heading("Selbst aufnehmen")
        menu.add_command(label="Mikrofon oder Keyboard …",image=self.art.icon("record","muted"),compound="left",
                         command=self.record_dialog)
        for text, channels in (("Leere Mono-Spur",1),("Leere Stereo-Spur",2)):
            menu.add_command(label=text,image=self.art.icon("plus","muted"),compound="left",
                             command=lambda n=channels:self.add_empty_track(n))
        menu.add_heading("Noten schreiben")
        self.instrument_commands(menu)

    def fit_toolbar(self, _=None):
        """Shorten captions on narrow windows. No button ever disappears."""
        width = self.toolbar.winfo_width()
        wide = width >= 1040
        recording = self.transport.mode == "record"
        state = wide, width < 890, recording
        if _ is not None and state == getattr(self,"toolbar_state",None):
            return
        self.toolbar_state = state
        # A fixed width keeps the bar still when the caption changes.
        self.record_btn.config(text="" if width < 890 else "  Stopp" if recording else "  Aufnehmen",width=0 if width < 890 else 12,
                               image=self.art.icon("stop" if recording else "record","accent"))
        self.add.config(text="  Spur hinzufügen  ▾" if wide else "  Spur  ▾")
        narrow = width < 890
        self.timer.config(font=("Cascadia Mono",12 if narrow else 14))
        if narrow:
            self.lead_rule.pack_forget()
        elif not self.lead_rule.winfo_manager():
            self.lead_rule.pack(side="left",fill="y",padx=10,pady=5,before=self.back_btn)
        if wide and not self.total.winfo_manager():
            self.total.pack(side="left",before=self.divider)
        elif not wide:
            self.total.pack_forget()

    def free_name(self, prefix):
        names = {t.name for t in self.tracks}
        number = 1
        while f"{prefix} {number}" in names:
            number += 1
        return f"{prefix} {number}"

    def add_instrument(self, sound):
        if not self.editable():
            return
        self.stop()
        name = self.free_name("Bass" if sound in BASSES else "Drums" if sound in DRUMS else "Melodie")
        bpm = next((t.bpm for t in self.tracks if t.instrument),120)
        t = Track.instrument_track(name,sound,bpm)
        row = len(self.tracks)
        self.change(self.tracks+(t,),row,((row,),None,self.cursor))
        self.board.yview_moveto(1)
        placing = self.placing
        self.open_roll(row)
        # Copied before: back in the overview a click still chooses where to paste.
        self.placing = placing

    def load_sample(self, row=None):
        """Import a short sound for the piano roll. Without a row it gets a new note track."""
        if not self.editable():
            return
        path = filedialog.askopenfilename(parent=self.root, title="Eigenen Klang laden", filetypes=AUDIO,
                                          initialdir=self.last_folder)
        if not path:
            return
        self.last_folder = str(Path(path).parent)
        self.stop()
        def done(sample):
            found = f"Grundton {note_name(sample.root)}" + (f" {sample.cents:+d} Cent" if sample.cents else "")
            if row is None:
                bpm = next((t.bpm for t in self.tracks if t.instrument),120)
                title = sample.name or "Klang"
                if title in {t.name for t in self.tracks}:
                    title = self.free_name(title)
                t = Track.instrument_track(title,CUSTOM,bpm,sample)
                new = len(self.tracks)
                self.change(self.tracks+(t,),new,((new,),None,self.cursor))
                self.board.yview_moveto(1)
                self.open_roll(new)
            else:
                t = self.tracks[row]
                tracks = list(self.tracks)
                tracks[row] = t.with_notes(t.notes,CUSTOM,sample=sample)
                if self.roll is not None and self.roll.index == row:
                    self.roll.commit(tracks)
                    self.roll.hear(sample.root)
                else:
                    self.change(tracks)
            self.info(f"Eigener Klang „{sample.name}“ geladen · {found} · Spiele ihn auf den Tasten.")
        self.task("Klang wird geladen", lambda progress: read_sample(path), done)

    def set_root(self, root):
        t = self.tracks[self.selected] if 0 <= self.selected < len(self.tracks) else None
        if t is None or t.instrument != CUSTOM or not self.editable() or root == t.sample.root:
            return
        tracks = list(self.tracks)
        tracks[self.selected] = t.with_notes(t.notes,sample=replace(t.sample,root=root))
        self.change(tracks)

    def open_roll(self, row, frame=None, clicked=False):
        """Show the notes from a frame on. A running song keeps playing and keeps its start point.

        clicked: a single click opened it, so a second one belongs to a double click.
        """
        if not self.editable() or self.roll is not None:
            return
        playing = self.transport.mode == "play"
        self.selected, self.rows, self.region = row,(row,),self.play_range if playing else None
        self.drag = self.placing = self.named = None
        if frame is not None and not playing:
            self.cursor = max(0,frame)
        self.roll = PianoRoll(self,row,frame,clicked)

    def add_empty_track(self, channels):
        if not self.editable():
            return
        self.stop()
        track = Track.empty(self.free_name("Mono" if channels==1 else "Stereo"),channels)
        i = len(self.tracks)
        self.change(self.tracks+(track,),i,location=((i,),None,self.cursor))
        self.reveal_row(i)
        self.board.focus_set()
        self.info(f"{track.name} · Klicke an den Einsatz und dann auf Aufnehmen.")

    def info(self, text):
        self.status.config(text=text)
        if self.roll and (self.busy or text.startswith("Projekt gespeichert")):
            self.roll.hint.config(text=text)

    def error(self, exc):
        self.info("Vorgang angehalten.")
        message(self.root, "Das hat nicht geklappt", str(exc))

    def work(self, job, done, failed=None, executor=None):
        def run():
            try:
                result = job()
                self.results.put((done, result))
            except Exception as exc:
                self.results.put((failed or self.error, exc))
        (executor or self.executor).submit(run)

    def task(self, text, job, done):
        """Run job(progress) in the file thread. It may report its finished share from 0 to 1."""
        self.busy = True
        self.info("")
        started = time.monotonic()
        self.file_job = text, started, None
        def progress(share):
            self.file_job = text, started, share
        def finish(result):
            self.busy, self.file_job = False, None
            done(result)
        def fail(exc):
            self.busy, self.file_job = False, None
            self.error(exc)
        self.work(lambda: job(progress), finish, fail, self.files)

    def loading(self):
        """What the bar in the footer shows: (text, share) or None. Short work does not flash up."""
        now = time.monotonic()
        if self.file_job is not None:
            text, started, share = self.file_job
            return (text, share) if now-started > .3 else None
        if self.mix_rev == self.rev or not self.tracks or now-self.mix_started < .3:
            return None
        if self.listen_rev != self.rev:
            return "Song wird vorbereitet", self.mix_share
        if not self.tuned:
            return "Auto-Tune wird berechnet · Original ist schon abspielbar", self.mix_share
        # It plays already. The rest is only for the next change, unless somebody waits for it.
        return ("Song wird vorbereitet", self.mix_share) if self.pending else None

    def show_progress(self):
        state = self.loading()
        self.progress.show(state, self.status)
        if self.roll:
            self.roll.progress.show(state, self.roll.hint)

    def editable(self):
        if self.transport.mode == "record":
            self.info("Beende zuerst die Aufnahme mit Stopp.")
            return False
        if self.busy:
            self.info("Der aktuelle Dateivorgang läuft.")
            return False
        return True

    def snapshot(self):
        return self.tracks, self.selected, (self.rows, self.region, self.cursor, self.picked)

    def change(self, tracks, selection=None, location=None):
        if not self.editable():
            return
        self.undo_stack.append(self.snapshot())
        del self.undo_stack[:-20]
        self.redo_stack.clear()
        selected = self.selected if selection is None else selection
        if location is None and (len(tracks) != len(self.tracks) or selected != self.selected):
            location = ((), None, self.cursor)
        self.install(tuple(tracks), selected, location)

    def layout(self, tracks):
        self.tracks = tracks
        tops = [RULER]
        for track in tracks:
            tops.append(tops[-1]+ROW+(52 if track.channels==2 and not track.instrument else 0))
        self.row_tops = tuple(tops)
        self.clip_edges = tuple(sorted({edge for t in tracks for clip in t.clips
                                       for edge in (clip.offset,clip.end)}))
        self.project_end = self.clip_edges[-1] if self.clip_edges else 0

    def install(self, tracks, selection, location=None):
        self.layout(tracks)
        self.selected = min(selection, len(tracks)-1)
        if location is not None:
            self.rows, self.region, self.cursor, self.picked = (*location,None)[:4]
        self.rows = tuple(i for i in self.rows if i < len(tracks))
        self.drag = None
        self.view_start = min(self.view_start,max(0,self.full_span()-self.span()))
        self.rev += 1
        self.master = None
        self.refresh()
        self.render()

    def undo(self):
        if self.editable() and self.undo_stack:
            self.redo_stack.append(self.snapshot())
            self.install(*self.undo_stack.pop())

    def redo(self):
        if self.editable() and self.redo_stack:
            self.undo_stack.append(self.snapshot())
            self.install(*self.redo_stack.pop())

    def edit(self, **changes):
        if self.selected < 0 or not self.editable():
            return
        old = self.tracks[self.selected]
        if changes.get("role") == "Gesang" and old.role != "Gesang":
            changes.setdefault("balance", True)
        if old.auto_mix and old.role=="Gesang":
            if "gain" in changes:
                changes["gain"]=min(24,max(-60,changes["gain"]+old.import_gain))
            if changes.keys() & {"key","tuning_mode"} or any(
                    changes.get(option) is False for option in ("tune","clarity","balance")):
                changes["auto_mix"]=False
            if changes.get("auto_mix") is False:
                old=replace(old,dry=False).preview()
                old=replace(old,dry=self.tracks[self.selected].dry,gain=min(24,max(-60,old.gain)))
        elif changes.get("auto_mix"):
            changes["import_gain"]=0.
        if all(getattr(old, k) == v for k, v in changes.items()):
            return
        # Muted and on solo contradict each other. The button pressed last counts.
        if changes.get("solo"):
            changes["mute"] = False
        elif changes.get("mute"):
            changes["solo"] = False
        tracks = list(self.tracks)
        if changes.get("solo"):
            # Only one track is on solo at a time.
            tracks = [replace(t, solo=False) if t.solo else t for t in tracks]
        tracks[self.selected] = replace(old, **changes)
        self.change(tracks)

    def render(self):
        if self.closed:
            return
        if self.ready_song is not None:
            # An opened project plays at once. The calculation below goes on for the next change.
            (self.listen_mix, self.original, self.music_levels), self.ready_song = self.ready_song, None
            self.listen_rev, self.tuned = self.rev, True
            self.start_pending()
        elif self.listen_rev != self.rev:
            self.tuned = False
            self.compare.right.config(text="Analyse …")
        if self.rendering or self.mix_rev == self.rev:
            return
        self.rendering = True
        self.mix_share, self.mix_started = 0., time.monotonic()
        revision, tracks = self.rev, self.tracks
        def stale():
            return revision != self.rev or self.closed

        def calculate():
            if stale():
                return None
            # Rough shares of the work, so that the bar moves evenly.
            notes = unheard(tracks)*.006
            voices = sum(t.length for t in tracks if t.role=="Gesang" and not t.mute and not t.dry)/RATE*.01
            mixing = .3
            def part(before, size):
                def report(share):
                    if not stale():
                        self.mix_share = (before+size*share)/(notes+mixing+voices)
                return report
            render_tracks(tracks, stale, part(0,notes))
            if stale():
                return None
            part(notes,0)(1)
            raw, guides, has_voices, music = vorhoeren.prepare(tracks)
            if has_voices:
                self.results.put((early, (raw, music)))
            if guides or any(t.role=="Gesang" for t in tracks):
                result = self.mixer.render(tracks, stale, music, part(notes+mixing,voices))
                if stale():
                    return None
                mix, key = result
            else:
                mix, key = raw, self.mixer.instrumental(tracks)
            wet = vorhoeren.monitor(mix, guides, len(raw))
            return mix, key, wet, raw if has_voices else None, dict(self.mixer.analysis), guides, music

        def early(result):
            if stale() or self.tuned:
                return
            raw, self.music_levels = result
            self.listen_mix, self.original = raw, None
            self.listen_rev = revision
            if self.roll and self.transport.mode=="play":
                self.transport.set_audio(*self.playback_buffers())
            self.start_pending()

        def finished(result):
            self.rendering = False
            if stale():
                self.render()
                return
            (self.mix, self.key, self.listen_mix, self.original, self.analysis,
             self.guides, self.music_levels) = result
            self.mix_rev = self.listen_rev = revision
            self.tuned = True
            self.total.config(text="/  "+clock(len(self.listen_mix)))
            self.compare.right.config(text="Auto-Tune")
            if self.transport.mode == "play":
                self.transport.set_audio(*self.playback_buffers())
                self.info(self.play_hint())
            self.key_hint()
            self.start_pending()
            self.keep_sounds()

        def failed(exc):
            self.rendering = False
            if stale():
                self.render()
            else:
                self.pending = None
                self.compare.right.config(text="Fehler")
                self.error(exc)
        self.work(calculate, finished, failed)

    def keep_sounds(self):
        """The next time this project is opened, its notes need not be rendered again."""
        tracks = self.tracks
        if klangspeicher.folder and self.path and tracks is self.saved and self.mix_rev == self.rev:
            song = None if self.master is not None else (self.listen_mix, self.original, self.music_levels)
            def store():
                store_tracks(tracks, lambda: self.busy or self.closed or self.tracks is not tracks)
                if song:
                    klangspeicher.store_song(tracks, *song)
                    klangspeicher.tidy()
            self.files.submit(store)

    def playback_buffers(self):
        self.transport.smooth_loop = any(t.instrument for t in self.tracks)
        if not self.play_range and (self.roll or self.transport.smooth_loop):
            self.play_end = None
            if self.loop:
                bpm = next((t.bpm for t in self.tracks if t.instrument),120)
                bar = RATE*240/bpm
                bars = max(1,math.ceil((self.duration()-.5)/bar))
                self.play_end = round(bars*bar)
        def part(audio):
            if self.play_end and self.play_end>len(audio) and (self.roll or self.loop):
                return np.pad(audio, ((0,self.play_end-len(audio)),(0,0)))
            return audio[:self.play_end]
        return part(self.listen_mix), part(self.original) if self.original is not None else None

    def start_pending(self):
        if self.pending:
            action, self.pending = self.pending, None
            action()

    def ready(self, action):
        if self.listen_rev == self.rev:
            action()
        else:
            self.pending = action
            self.info("Startet, sobald der Song bereit ist.")
            self.render()

    def choose_dirty(self, action):
        if not self.editable():
            return
        self.stop()
        if self.tracks != self.saved:
            choice = message(self.root, "Änderungen speichern?",
                             f"„{self.project_name()}“ enthält Änderungen, die noch nicht gespeichert sind.",
                             (("Speichern",True),("Nicht speichern",False),("Abbrechen",None)))
            if choice is None:
                return
            if choice:
                self.save(after=action)
                return
        action()

    def reset_project(self, tracks, path, import_name=None, song=None):
        """song: its finished mix from the sound cache, if there is one."""
        self.undo_stack.clear()
        self.redo_stack.clear()
        chroma.cache_clear()
        melodie.clear_cache()
        self.path = path
        self.ghosts = self.placing = self.named = None
        self.import_name = import_name
        tracks = tuple(tracks)
        self.saved = None if import_name else tracks
        self.view_start, self.view_span = 0, None
        self.compare.set(1)
        self.ready_song = song
        self.install(tracks, 0 if tracks else -1, ((),None,0))
        self.info("Projekt geöffnet." if path else "")

    def new(self):
        self.choose_dirty(lambda: self.reset_project([], None))

    def open_project(self):
        if not self.editable():
            return
        path = filedialog.askopenfilename(parent=self.root, title="Projekt öffnen", filetypes=OPEN_PROJECT, initialdir=self.last_folder)
        if path:
            self.open_file(path)

    def open_file(self, path):
        if Path(path).suffix.lower() in PROJECT_SUFFIXES:
            self.choose_dirty(lambda: self.open_path(path))
        else:
            self.import_paths([path], "Beat")

    def open_path(self, path):
        self.last_folder = str(Path(path).parent)
        if Path(path).suffix.lower() in AUDACITY_SUFFIXES:
            def imported(result):
                tracks,notes = result
                self.reset_project(tracks,None,Path(path).stem)
                n = sum(t.auto_mix and not t.mute for t in tracks)
                self.info(f"Audacity-Import · {len(tracks)} Spuren · Automix für {n} Gesangsspur(en)."
                          if n else f"Audacity-Import · {len(tracks)} Spuren · Export mit den Spureinstellungen.")
                if notes:
                    message(self.root,"Hinweise zum Audacity-Import","\n\n".join(notes))
            self.task("Audacity-Projekt wird geladen",lambda progress:load_audacity(path),imported)
            return
        def load(progress):
            tracks = tuple(load_project(path, progress))
            return tracks, klangspeicher.load_song(tracks)
        self.task("Projekt wird geöffnet", load, lambda result: self.reset_project(result[0], path, song=result[1]))

    def save(self, as_new=False, after=None):
        if not self.editable():
            return
        path = None if as_new else self.path
        if not path:
            path = filedialog.asksaveasfilename(parent=self.root, title="Projekt speichern", initialdir=self.last_folder,
                                                initialfile=self.project_name()+".songstudio", filetypes=PROJECT, defaultextension=".songstudio")
        if not path:
            return
        if Path(path).suffix.lower()!=".songstudio":
            self.error("Bitte für das Songstudio-Projekt die Dateiendung .songstudio verwenden.")
            return
        tracks = self.tracks
        def done(_):
            self.saved, self.path = tracks, path
            self.last_folder = str(Path(path).parent)
            self.refresh()
            self.info("Projekt gespeichert · " + Path(path).name)
            self.keep_sounds()
            if after:
                after()
        self.task("Projekt wird gespeichert", lambda progress: save_project(path, tracks, progress), done)

    def import_audio(self, role):
        if not self.editable():
            return
        title = "Instrumental laden" if role == "Beat" else role + " importieren"
        paths = filedialog.askopenfilenames(parent=self.root, title=title, filetypes=AUDIO, initialdir=self.last_folder)
        if any(Path(p).suffix.lower() in PROJECT_SUFFIXES for p in paths):
            if len(paths) == 1:
                self.open_file(paths[0])
            else:
                self.info("Bitte öffne ein Projekt einzeln über „Projekt öffnen“.")
        elif paths:
            self.import_paths(paths, role)

    def import_paths(self, paths, role):
        self.last_folder = str(Path(paths[0]).parent)
        def done(items):
            selection=self.selected if role=="Melodievorlage" and self.selected>=0 and self.tracks[self.selected].role=="Gesang" else len(self.tracks)
            self.change(self.tracks + tuple(items), selection)
            self.info(f"{len(items)} Spur(en) hinzugefügt.")
        def load(progress):
            items = []
            for p in paths:
                if items:
                    progress(len(items)/len(paths))
                items.append(from_file(p, role))
            return items
        self.task("Audiodateien werden eingelesen", load, done)

    def export_dialog(self, preview=False):
        if not self.editable():
            return
        if not any(t.role!="Melodievorlage" and t.clips for t in self.tracks):
            self.info("Für den Export eine Musik- oder Gesangsspur hinzufügen.")
            return
        path = None
        if not preview:
            formats = export_types()
            path = filedialog.asksaveasfilename(parent=self.root, title="Mix exportieren", initialdir=self.last_folder,
                       initialfile=self.project_name(),
                       filetypes=formats, defaultextension=formats[0][1][1:])
            if not path:
                return
        self.stop()
        if preview and self.mix_rev != self.rev:
            self.info("Auto-Tune wird vorbereitet …")
            self.pending = lambda: self.export_dialog(preview=True)
            self.render()
            return
        if preview and self.master is not None:
            self.compare.set(1)
            self.play()
            return
        tracks, cached = self.tracks, self.mix if self.rev == self.mix_rev else None
        master = self.master
        # The export is what playback sounds like now, including the Original/Auto-Tune control.
        vocals = any(t.role=="Gesang" and t.clips for t in tracks)
        blend = self.transport.blend if vocals else 1
        guides, length = self.guides, len(self.listen_mix)
        self.busy = True
        dialog = ExportProgress(self.root, self.project_name() if preview else Path(path).name, preview)
        self.info("Exportklang wird vorbereitet …" if preview else "Mix wird exportiert …")

        def progress(value, text):
            self.results.put((dialog.advance, (value, text)))

        def run():
            if preview:
                audio = audition(tracks, self.mixer, cached, progress)
                return audio, (vorhoeren.monitor(audio, guides, length)
                               if audio is not None else None)
            # After "Exportklang vorhören" playback is the master, so the export is too.
            if master is not None and blend >= 1:
                return export_master(path, master, progress)
            return export_blend(path, tracks, self.mixer, master if master is not None else cached,
                                blend, progress, vocals)

        def finish(result):
            self.busy = False
            dialog.destroy()
            if isinstance(result, Exception):
                self.error(result)
            elif preview:
                self.master, monitor = result
                if monitor is not None:
                    self.listen_mix = monitor
                    self.compare.right.config(text="Master")
                self.compare.set(1)
                self.play()
            else:
                self.info(f"{result} exportiert · {path}")

        self.work(run, finish, finish)

    def toggle_loop(self):
        if self.transport.mode=="record":
            return
        self.loop = not self.loop
        self.loop_button.configure(text="Loop an" if self.loop else "Loop",
                                   style=self.play_btn.cget("style") if self.loop else self.loop_style)
        if self.transport.mode=="play" and self.loop and self.region and self.region != self.play_range:
            # Marked while playing: the loop runs over the new range.
            paused = self.paused
            self.stop(reveal=False)
            self.play(paused)
        elif self.transport.mode=="play":
            self.transport.loop_start = round(self.transport.record_start*self.transport.rate/RATE) if self.loop else None
            if self.roll or any(t.instrument for t in self.tracks):
                self.transport.set_audio(*self.playback_buffers())
        self.info("Loop aktiv · Die Auswahl oder der Abschnitt ab dem Startpunkt wiederholt sich." if self.loop else "Loop aus.")

    @property
    def paused(self):
        return self.transport.mode == "play" and self.transport.paused

    def show_pause(self, button):
        """While paused the pause button is lit and continues, next to the stop button."""
        button.configure(image=self.art.icon("play","dark") if self.paused else self.art.icon("pause"),
                         style=self.play_btn.cget("style") if self.paused else self.pause_style)

    def pause(self):
        """Hold the song where it is, or continue from there."""
        if self.transport.mode == "record":
            self.info("Eine Aufnahme lässt sich nicht pausieren · Stopp übernimmt sie.")
            return
        if self.transport.mode != "play":
            self.info("Die Wiedergabe startet gleich." if self.pending else
                      "Pause hält einen laufenden Song an · Leertaste startet die Wiedergabe.")
            return
        if self.paused and self.roll:
            self.roll.silence()
        self.transport.paused = not self.transport.paused
        self.show_pause(self.pause_btn)
        self.info(self.play_hint())
        self.mark_cursor()

    def play_or_stop(self):
        """The button. While paused it stops, the button next to it continues."""
        if self.paused:
            self.stop()
        else:
            self.play()

    def play_hint(self):
        if self.paused:
            return f"Pause bei {timestamp(self.transport.location())} · Weiter mit P oder Leertaste"
        vocals = any(t.role=="Gesang" and t.clips for t in self.tracks)
        return "Wiedergabe · Original und Auto-Tune unten direkt vergleichen." if vocals else "Wiedergabe läuft."

    def play(self, paused=False):
        """Start, stop, or continue after a pause. paused: be ready at the start point, but silent."""
        if self.transport.mode == "record":
            self.stop()
            return
        if self.paused:
            self.pause()
            return
        if not self.editable():
            return
        if self.transport.mode or self.pending:
            self.stop()
            return
        if not self.tracks:
            self.info("Füge zuerst eine Spur hinzu.")
            return
        def start():
            if not len(self.listen_mix):
                self.info("Eine Spur hinzufügen oder die Melodievorlage zum Mithören einschalten.")
                return
            self.play_range = self.region
            self.play_end = self.region[1] if self.region else None
            start_frame = self.cursor
            if self.region:
                start_frame = self.region[0]
                if start_frame >= len(self.listen_mix):
                    self.info("Die Auswahl liegt hinter dem hörbaren Mix.")
                    return
            elif start_frame >= len(self.listen_mix):
                start_frame = 0
            try:
                self.clear_snap()
                audio, raw = self.playback_buffers()
                self.transport.begin(audio, start_frame, self.output_id, loop=self.loop, original=raw, paused=paused)
                self.show_pause(self.pause_btn)
                self.play_btn.config(image=self.art.icon("stop","dark"))
                self.info(self.play_hint() if self.mix_rev == self.rev or self.tuned or paused
                          else "Original läuft · Auto-Tune wird vorbereitet …")
            except Exception as exc:
                self.error(exc)
        self.ready(start)

    def seek(self, frame):
        if self.transport.mode == "record":
            return
        was_playing, paused = self.transport.mode == "play", self.paused
        if was_playing:
            self.stop(reveal=False)
        self.region = None
        self.cursor = max(0, frame)
        self.range_overlay()
        self.mark_cursor()
        if was_playing:
            self.play(paused)

    def stop(self, reveal=True):
        if self.pending:
            self.pending = None
            self.info("")
        mode = self.transport.mode
        if not mode:
            return
        samples = self.transport.stop()
        self.play_end = None
        self.play_btn.config(image=self.art.icon("play","dark"))
        self.show_pause(self.pause_btn)
        if mode == "record":
            self.record_level = None
            self.cursor = self.transport.record_start
            row, self.record_row = self.record_row, None
            if self.record_view is not None:
                self.view_start,self.view_span = self.record_view
                self.record_view = None
            self.fit_toolbar()
        tracks = list(self.tracks)
        if self.record_before is not None:
            # Undo removes a new recording together with the track made for it.
            before, self.selected, (self.rows, *_) = self.record_before
            self.record_before = None
            self.layout(before)
        if mode == "record" and samples is not None:
            note = ""
            target = tracks[row]
            end = self.cursor+len(samples)
            covered = tuple(schnitt.section(target.clips,self.cursor,end))
            if covered:
                tracks.append(replace(target.with_clips(covered),name=target.name+" · vorheriger Take",mute=True,solo=False))
                note = " · Überlappender Take auf stummer Spur gesichert"
            clip = Clip(Asset(samples),0,len(samples),0,target.name)
            tracks[row] = schnitt.splice(target,self.cursor,end,(clip,),len(samples))
            self.change(tracks,row,location=((row,), self.region, self.cursor))
            self.info(self.transport.warning or f"Aufnahme in {tracks[row].name} übernommen"+note)
        else:
            self.info("Angehalten.")
        if mode=="record" and samples is None:
            self.refresh()
        if reveal and not self.view_start <= self.cursor < self.view_start+self.span():
            self.set_view(self.cursor-self.span()*.15,self.span())
        else:
            self.mark_cursor()



    def project_name(self):
        return Path(self.path).stem if self.path else self.import_name or "Neuer Song"

    def refresh(self):
        name = self.project_name()
        if self.tracks != self.saved:
            name += "  •"
        self.workspace()
        self.title_bar.title = name + " – Songstudio"
        self.root.title(self.title_bar.title)
        self.undo_btn.config(state="normal" if self.undo_stack else "disabled")
        self.redo_btn.config(state="normal" if self.redo_stack else "disabled")

        self.total.config(text="/  "+clock(self.duration()))
        if any(t.role=="Gesang" and t.clips for t in self.tracks):
            self.compare.pack(side="right",padx=(0,14),before=self.range_label)
        else:
            self.compare.pack_forget()
        if self.roll:
            self.roll.sync()
            return
        self.inspector()
        self.draw()



    def welcome(self, width, height):
        """Empty timeline with native, keyboard-accessible entry points."""
        c = self.board
        cx, cy = width//2, height//2
        c.create_image(cx,cy-72,image=self.art.wave)
        c.create_text(cx,cy+18,text="Dein neuer Song",fill=INK,font=("Segoe UI",21,"bold"))
        for w,dx in zip(self.start_buttons,(-173,0,173)):
            w.place(x=cx+dx,y=cy+82,anchor="center",width=162,height=42)
        self.note_start.place(x=cx,y=cy+137,anchor="center")

    def draw(self):
        c=self.board
        self.note_start.place_forget()
        c.delete("all")
        left,scale=self.geometry()
        width=max(c.winfo_width(),left+2)
        height=max(c.winfo_height(),self.row_tops[-1]+4)
        c.configure(scrollregion=(0,0,width-1,height))
        if not self.tracks:
            self.hscroll.pack_forget()
            self.range_overlay()
            self.mark_cursor()
            self.welcome(width,height)
            return
        for w in self.start_buttons:
            w.place_forget()
        ruler="#1c2332"
        c.create_rectangle(0,0,width,RULER,fill=ruler,outline="")
        c.create_rectangle(0,RULER,left,height,fill=SUB,outline="")
        c.create_text(16,RULER//2,text=f"SPUREN    {len(self.tracks):02d}",fill=SOFT,anchor="w",font=("Segoe UI",9))
        target = 90 / scale
        unit = 1 if target < RATE*.001 else RATE
        decade = 10 ** math.floor(math.log10(target/unit))
        spacing = max(1,next(s for s in (1,2,5,10) if s*decade >= target/unit)*decade*unit)
        for index in range(math.ceil(self.view_start/spacing), math.floor((self.view_start+self.span())/spacing)+1):
            frame = round(index*spacing)
            x = self.x_at(frame)
            if x < left:
                continue
            c.create_line(x,RULER-6,x,height,fill=GRID)
            tick = (str(frame)+" smp" if unit==1 else timestamp(frame) if spacing<RATE
                    else clock(frame))
            c.create_text(x+4,RULER//2,text=tick,fill=SOFT,anchor="w",font=("Cascadia Mono",8))
            gx=x+spacing*scale/2
            c.create_line(gx,RULER-4,gx,RULER,fill=SOFT)
        extent = max(self.full_span(),self.span())
        if extent>self.span() and not self.hscroll.winfo_manager():
            self.hscroll.pack(side="bottom",fill="x",padx=(LEFT,0),before=self.board)
        elif extent<=self.span() and self.hscroll.winfo_manager():
            self.hscroll.pack_forget()
        self.hscroll.set(self.view_start/extent,min(1,(self.view_start+self.span())/extent))
        for y in self.row_tops:
            c.create_line(0,y,width,y,fill="#2a3038")
        c.create_line(left,0,left,height,fill=EDGE)
        for i,t in enumerate(self.tracks):
            y,bottom=self.row_tops[i:i+2]
            color="#b9a2ff" if t.instrument in BASSES else COLORS[t.role]
            selected=i in self.selected_rows()
            recording=i==self.record_row
            if recording:
                color="#f37873"
            row="#482934" if recording else "#27334a" if selected else SUB
            c.create_rectangle(0,y+1,left-1,bottom-1,fill=row,outline="")
            c.create_rectangle(0,y+1,4 if selected else 2,bottom-1,fill=color,outline="")
            c.create_image(22,y+21,image=self.art.icon(ROLE_ICON[t.role],"light" if selected else "muted"))
            name=t.name if len(t.name)<18 else t.name[:14]+"…"
            c.create_text(40,y+21,text=name,fill=INK,anchor="w",font=("Segoe UI",10,"bold"))
            kind = "Mono" if t.channels==1 else "Stereo"
            caption = "●  Nimmt auf" if recording else f"{t.instrument} · {t.bpm} BPM" if t.instrument else f"{t.role} · {kind}"
            c.create_text(13,y+43,text=caption,fill=color,anchor="w",font=("Segoe UI",9))
            if t.channels==2 and not t.instrument:
                caption="Referenz" if t.role=="Melodievorlage" else f"{t.gain:+.1f} dB"
                c.create_text(14,y+104,text=caption,fill=SOFT,anchor="w",font=("Segoe UI",9))
            if not t.clips and not t.instrument and not recording and width-left>325:
                c.create_text(left+15,(y+bottom)//2,anchor="w",text="Zum Aufnehmen Startpunkt anklicken und R drücken",
                              fill=SOFT,font=("Segoe UI",10))
            wave_top=y+HEADER_BOTTOM
            c.create_rectangle(left,y+CLIP_INSET,width,wave_top,fill=SUB,outline="")
            band=(bottom-CLIP_INSET-wave_top)/t.channels
            for ch in range(0 if t.instrument else t.channels):
                mid=wave_top+band*(ch+.5)
                c.create_line(left+1,mid,width,mid,fill=GRID)
                if t.channels==2:
                    c.create_text(left-8,mid,text=("L","R")[ch],fill=SOFT,anchor="e",font=("Segoe UI",9))
            buttons=((12,"Stumm",not t.monitor_guide),(77,"Aus" if t.mute else "Aktiv",not t.mute)) if t.role=="Melodievorlage" else ((12,"Stumm",t.mute),(77,"Solo",t.solo))
            for x,txt,on in buttons:
                c.create_rectangle(x,y+58,x+54,y+77,fill=color if on else FIELD,outline=color if on else "#3c4861")
                c.create_text(x+27,y+67,text=txt,fill=BG if on else LIGHT,font=("Segoe UI",8))
            if t.instrument and not t.clips:
                self.draw_notes(t,y,bottom,color)
            else:
                notes = t.notes
                pitches = (min(n.pitch for n in notes),max(n.pitch for n in notes)) if notes else None
                for clip in t.clips:
                    self.draw_clip(clip,t,y,bottom-CLIP_INSET,selected,pitches)
        self.range_overlay()
        self.mark_cursor()

    def start_point(self):
        """Where the next playback starts."""
        return self.region[0] if self.region else self.cursor

    def mark_cursor(self):
        if self.roll:
            self.roll.position()
            return
        self.board.delete("cursor")
        frame = self.transport.location() if self.transport.mode else self.cursor
        self.timer.config(text=timestamp(frame).zfill(9))
        x = self.x_at(frame)
        running = bool(self.transport.mode)
        bottom = max(self.board.winfo_height(),self.row_tops[-1])
        if self.transport.mode=="record" and self.record_row is not None:
            self.draw_recording(self.record_row,frame)
        if not self.tracks:
            return
        start = self.x_at(self.start_point())
        if running and LEFT <= start <= self.board.winfo_width():
            # The start point stays visible: Stop returns to it and Play starts there again.
            self.board.create_line(start,23,start,bottom,fill=ACCENT,dash=(3,4),tags="cursor")
            self.board.create_polygon(start-6,17,start+6,17,start,27,fill=ACCENT,outline="",tags="cursor")
        if x < LEFT or x > self.board.winfo_width():
            return
        self.board.create_line(x, 23, x, bottom, fill=INK if running else ACCENT, width=1, tags="cursor")
        self.board.create_polygon(x-5,21,x+5,21,x,28,fill=INK if running else ACCENT,outline="",tags="cursor")



    def rename(self):
        t = self.tracks[self.selected]
        value = prompt(self.root, "Spur umbenennen", "Name der Spur", t.name)
        if value and value.strip():
            if self.ghosts and t.name in self.ghosts:
                self.ghosts = self.ghosts-{t.name} | {value.strip()}
            self.edit(name=value.strip())

    def trim(self, front):
        t = self.tracks[self.selected]
        j,clip = self.clip_at(self.selected,self.cursor)
        if clip is None or self.cursor <= clip.offset:
            self.info("Setze den Abspielkopf innerhalb des Clips an die Schnittstelle.")
            return
        clips = list(t.clips)
        lo,hi = (self.cursor,clip.end) if front else (clip.offset,self.cursor)
        clips[j], = schnitt.section((clip,),lo,hi)
        tracks = list(self.tracks)
        tracks[self.selected] = t.with_clips(clips)
        self.change(tracks)

    def section(self, text):
        row=tk.Frame(self.side,bg=PAPER)
        row.pack(fill="x",pady=(9,5))
        title=label(row,text.upper(),9,SOFT,True)
        title.pack(side="left",padx=(0,10))
        rule(row).pack(side="left",fill="x",expand=True)
        return title

    def explanation(self, text):
        msg=label(self.side,text,10,SOFT)
        msg.config(wraplength=258,justify="left")
        msg.pack(anchor="w",pady=(2,10))

    def show_fx(self, enabled):
        self.fx_tab = enabled
        self.side_view.yview_moveto(0)
        self.inspector()

    def workspace(self):
        active=bool(self.tracks)
        if active == getattr(self,"workspace_active",None):
            return
        self.workspace_active=active
        if active:
            self.brand.pack_forget()
            self.toolbar.pack(side="left",fill="x",expand=True)
            self.sidebar.pack(side="right",fill="y",before=self.editor)
            self.view_bar.pack(side="right",before=self.status)
        else:
            for w in (self.toolbar,self.sidebar,self.view_bar):
                w.pack_forget()
            self.brand.pack(side="left",padx=(8,8),before=self.file_btn)
            self.fx_tab=self.advanced=False
            self.info("")

    def more_settings(self):
        self.advanced=not self.advanced
        self.inspector()
        if self.advanced:
            self.side_view.update_idletasks()
            self.side_view.yview_moveto(1)

    def inspector_soon(self):
        """Rebuild the side panel after the board has shown the new selection.

        A click then answers at once. Quick clicks on several tracks build the panel once.
        """
        if getattr(self,"inspector_job",None) is None:
            self.inspector_job=self.root.after_idle(self.inspector)

    def curve_target(self):
        """The places the curve in the side panel is for, as schnitt.places() gives them, and what to call them."""
        t = self.tracks[self.selected] if 0<=self.selected<len(self.tracks) else None
        if t is None:
            return [],""
        spans = [(lo,hi) for row,lo,hi in self.selection() if row==self.selected] if self.region else [(0,t.sound_end)]
        spots = schnitt.places(t,spans)
        whole = {(c.offset,c.end) for c in t.clips}
        if not spots:
            return spots,"Kein Block markiert"
        if any((lo,hi) not in whole for lo,hi,_ in spots):
            return spots,"Nur der markierte Abschnitt"
        if len(spots)==1:
            return spots,"Nur der markierte Block" if len(whole)>1 else "Der ganze Block"
        return spots,"Alle Blöcke dieser Spur" if len(spots)==len(whole) else f"{len(spots)} markierte Blöcke"

    def noted_curves(self):
        """The notes at these places that have a volume curve of their own, from the piano roll."""
        spots,_ = self.curve_target()
        return {n for n in self.tracks[self.selected].notes
                if n.curve and any(lo<=n.start<hi for lo,hi,_ in spots)} if spots else set()

    def clear_noted_curves(self):
        noted = self.noted_curves()
        if noted and self.editable():
            t = self.tracks[self.selected]
            tracks = list(self.tracks)
            tracks[self.selected] = t.with_notes([replace(n,curve=()) if n in noted else n for n in t.notes])
            self.change(tracks,location=(self.rows,self.region,self.cursor,self.picked))
            self.info("Kurven der einzelnen Noten entfernt · Strg+Z macht den Schritt rückgängig.")

    def curve_soon(self):
        if getattr(self,"curve_job",None) is None and getattr(self,"curve_editor",None) is not None:
            self.curve_job=self.root.after_idle(self.refresh_curve)

    def refresh_curve(self):
        self.curve_job=None
        if self.curve_editor is None or not self.curve_editor.winfo_exists():
            return
        spots,text = self.curve_target()
        curves = {curve for _,_,curve in spots}
        self.curve_label.config(text=text)
        self.curve_editor.show(next(iter(curves)) if len(curves)==1 else (),len(curves)>1,bool(spots))
        noted = len(self.noted_curves())
        if noted:
            self.noted_label.config(text="1 Note hat zusätzlich eine eigene Kurve." if noted==1 else
                                    f"{noted} Noten haben zusätzlich eigene Kurven.")
            self.noted_box.pack(fill="x",pady=(8,0),after=self.curve_editor)
        else:
            self.noted_box.pack_forget()

    def set_curve(self, curve):
        if not self.editable():
            self.refresh_curve()
            return
        spots = self.curve_target()[0]
        if all(old==curve for _,_,old in spots):
            self.refresh_curve()
            return
        tracks = list(self.tracks)
        tracks[self.selected] = schnitt.shade(tracks[self.selected],spots,curve)
        self.change(tracks,location=(self.rows,self.region,self.cursor,self.picked))
        self.info("Lautstärkekurve geändert · Sie läuft einmal über den Block." if len(spots)==1 else
                  "Lautstärkekurve geändert · Sie läuft einmal über jeden Block.")

    def curve_section(self, t):
        """The volume curve in the side panel. Every track with notes or recordings has it."""
        if not t.instrument and not t.clips:
            return
        p = self.side
        self.section("Lautstärkekurve")
        self.curve_label=label(p,"",10,ACCENT)
        self.curve_label.pack(anchor="w",pady=(0,5))
        self.curve_editor=CurveEditor(p,self.set_curve,empty="Kein Block")
        self.curve_editor.pack(fill="x")
        self.noted_box=tk.Frame(p,bg=PAPER)
        self.noted_label=label(self.noted_box,"",10,SOFT)
        self.noted_label.pack(anchor="w",pady=(0,4))
        button(self.noted_box,"Notenkurven entfernen",self.clear_noted_curves,FIELD,INK).pack(fill="x")
        self.refresh_curve()
        self.explanation("Läuft einmal über jeden Block. Punkt ziehen, Klick setzt einen neuen, Rechtsklick löscht ihn. "
                         "Klicke einen Block an, um nur ihn zu ändern."
                         + (" Einzelne Noten änderst du in der Piano-Roll." if t.instrument else ""))

    def panel_layout(self, t):
        """Everything that decides which widgets the side panel shows and what is fixed in them.

        The rest runs through self.side_live. Fields that are new in Track count as fixed.
        """
        if t is None:
            return None
        fixed=tuple(getattr(t,f.name) for f in fields(Track) if f.name not in PANEL_LIVE)
        chosen=(t.strength in (65,76,100) and t.strength,
                [(t.hall,t.choir)==(hall,choir) for _,hall,choir in FX_PRESETS],
                t.role=="Melodievorlage" and t.mute,bool(t.instrument),t.instrument==CUSTOM)
        return fixed,bool(t.clips),self.gain_range(t),chosen,self.fx_tab,self.advanced

    def gain_range(self, t):
        """(title, base, lowest, highest) of the volume slider."""
        base=t.import_gain if t.role=="Gesang" and t.auto_mix else 0
        gain=t.gain-base
        balanced = (t.role == "Gesang" and t.preview().balance and not t.dry
                    and any(b.role in ("Beat","Keyboard") and b.clips and not b.mute for b in self.tracks))
        return ("Auto-Pegel · Korrektur" if balanced else "Lautstärke",base,
                min(-36,math.floor(gain)),min(24-base,max(12,math.ceil(gain))))

    def live(self, update):
        """Run update(track) now and whenever the panel shows a changed track."""
        self.side_live.append(update)
        update(self.tracks[self.selected])

    def inspector(self):
        """Show the selected track in the side panel. Its widgets stay as long as they fit."""
        job=getattr(self,"inspector_job",None)
        if job is not None:
            self.inspector_job=None
            self.root.after_cancel(job)
        if self.selected != self.shown_track:
            self.side_view.yview_moveto(0)
            self.shown_track=self.selected
            self.advanced=False
        t=self.tracks[self.selected] if 0<=self.selected<len(self.tracks) else None
        layout=self.panel_layout(t)
        if self.side_layout==(layout,):
            for update in self.side_live:
                update(t)
            if self.curve_editor is not None:
                self.refresh_curve()
            self.key_hint()
            return
        self.side_layout=(layout,)
        self.side_live=[]
        self.curve_editor=self.hint=None
        p=self.side
        for w in p.winfo_children():
            w.destroy()
        if t is None:
            label(p,"Keine Spur ausgewählt",13,INK,True).pack(anchor="w",pady=(2,6))
            self.explanation("Eine Aufnahme oder eingefügte Auswahl bekommt hier eine neue Spur.")
            return
        header=tk.Frame(p,bg=PAPER)
        header.pack(fill="x")
        if t.instrument:
            label(header,"Notenspur",10,ACCENT,True).pack(side="left")
        else:
            role=button(header,t.role+"  ▾",None,PAPER,COLORS[t.role])
            role.configure(padding=(3,3))
            role.pack(side="left")
            roles=Dropdown(role)
            for name in ROLES:
                roles.add_command(label=name,command=lambda r=name:self.edit(role=r))
        menu=button(header,"",lambda:self.lane_menu.open(menu),PAPER,INK,self.art.icon("more","muted"))
        menu.configure(padding=(4,3))
        menu.pack(side="right")
        title=label(p,"",14,INK,True)
        self.live(lambda t:title.config(text=t.name if len(t.name)<=44 else t.name[:41]+"…"))
        title.config(wraplength=256,justify="left",cursor="hand2")
        title.bind("<Double-Button-1>",lambda e:self.rename())
        title.pack(anchor="w",pady=(2,9))
        if t.role=="Melodievorlage":
            self.switch("Vorlage anhören","monitor_guide",t)
            self.switch("Tonvorgabe deaktivieren","mute",t)
            self.explanation("Nur zum Mithören. Die Vorlage wird nie mit exportiert.")
            self.curve_section(t)
            return
        title_text,base,low,high=self.gain_range(t)
        self.slider(title_text,"gain",lambda t:t.gain-base,low,high,"dB")
        if t.instrument:
            sound=self.section("")
            self.live(lambda t:sound.config(text=t.instrument.upper()))
            button(p,"  Noten bearbeiten",lambda:self.open_roll(self.selected),FIELD,INK,
                   self.art.icon("keys","accent")).pack(fill="x",pady=6)
            count=label(p,"",10,SOFT)
            count.pack(anchor="w",pady=5)
            self.live(lambda t:count.config(
                text=("1 Note" if len(t.notes)==1 else f"{len(t.notes)} Noten")+f"   ·   {t.bpm} BPM"))
            if t.instrument == CUSTOM:
                shown = t.sample.name if len(t.sample.name) <= 34 else t.sample.name[:31]+"…"
                label(p,f"„{shown}“   ·   {len(t.sample.samples)/RATE:.2f} s",10,LIGHT).pack(anchor="w",pady=(8,2))
                row=tk.Frame(p,bg=PAPER)
                row.pack(fill="x",pady=4)
                label(row,"Grundton",10,LIGHT).pack(side="left")
                names=[note_name(n) for n in range(LOW,HIGH+1)]
                rootbox=ttk.Combobox(row,state="readonly",values=names,width=6,font=("Segoe UI",10))
                rootbox.current(t.sample.root-LOW)
                rootbox.pack(side="right")
                rootbox.bind("<<ComboboxSelected>>",lambda _:self.set_root(LOW+rootbox.current()))
                self.explanation("Auf dem Grundton spielt der Klang in Originalhöhe. "
                                 "Erkennt Songstudio ihn falsch, stelle ihn hier ein.")
            self.curve_section(t)
            button(p,"  Anderen Klang laden …" if t.instrument == CUSTOM else "  Eigenen Klang laden …",
                   lambda:self.load_sample(self.selected),FIELD,INK,self.art.icon("open","muted")).pack(fill="x",pady=6)
            return
        if t.role!="Gesang":
            self.curve_section(t)
            return
        tabs=tk.Frame(p,bg=BG,padx=3,pady=3)
        tabs.pack(fill="x",pady=(10,8))
        for text,fx in (("Stimme",False),("Effekte",True)):
            chosen=self.fx_tab==fx
            b=button(tabs,text,lambda f=fx:self.show_fx(f),FIELD if chosen else BG,ACCENT if chosen else SOFT)
            b.configure(padding=(9,5))
            b.pack(side="left",expand=True,fill="x")
        self.switch("Spur ohne Effekte","dry",t)
        if t.dry:
            self.explanation("Alle Stimmeffekte sind beim Abspielen und Exportieren aus.")
        if self.fx_tab:
            self.slider("Stereo-Hall","hall",lambda t:t.hall,0,100,"%")
            self.slider("Chor","choir",lambda t:t.choir,0,100,"%")
            self.switch("Kurzer Raum","room",t)
            self.section("Vorgaben")
            for text,hall,choir in FX_PRESETS:
                active=(hall,choir)==(t.hall,t.choir) and not t.room and not t.dry
                button(p,text,lambda h=hall,c=choir:self.edit(hall=h,choir=c,room=False,dry=False),
                       FIELD if active else SUB,ACCENT if active else LIGHT).pack(fill="x",pady=2)
            button(p,"Effekte zurücksetzen",lambda:self.edit(hall=0,choir=0,room=False),PAPER,SOFT).pack(fill="x",pady=4)
            return
        self.switch("Automix","auto_mix",t)
        self.section("Tonhöhe")
        presets=tk.Frame(p,bg=SUB,padx=3,pady=3)
        presets.pack(fill="x",pady=(2,7))
        for name,strength in (("Natürlich",65),("Pop",76),("Hart",100)):
            chosen=not t.dry and (t.tune or t.auto_mix) and t.strength==strength
            item=button(presets,name,lambda s=strength:self.edit(
                tune=True,clarity=True,balance=True,dry=False,strength=s),
                "#204741" if chosen else SUB,ACCENT if chosen else LIGHT)
            item.config(padding=(6,4))
            item.pack(side="left",expand=True,fill="x")
        v=t.preview() if not t.dry else replace(t,dry=False).preview()
        if v.tune:
            self.slider("Stärke","strength",lambda t:t.strength,0,100,"%")
        else:
            self.switch("Tonhöhe korrigieren","tune",v)
        self.curve_section(t)
        button(p,"Weniger  ▴" if self.advanced else "Mehr  ▾",self.more_settings,PAPER,SOFT).pack(anchor="w",pady=6)
        if not self.advanced:
            return
        if v.tune:
            self.switch("Tonhöhe korrigieren","tune",v)
            self.switch("Melodie folgen","tuning_mode",v)
            keybox=ttk.Combobox(p,state="readonly",values=("Tonart automatisch",)+KEYS,font=("Segoe UI",10))
            keybox.current(v.key+1)
            keybox.pack(fill="x",pady=(6,1))
            keybox.bind("<<ComboboxSelected>>",lambda _:self.edit(key=keybox.current()-1))
            self.hint=label(p,"",9,SOFT)
            self.hint.config(wraplength=258,justify="left")
            self.hint.pack(anchor="w",pady=(3,2))
            self.key_hint()
        self.section("Klang")
        self.switch("Stimme klarer","clarity",v)
        self.switch("Pegel zur Musik","balance",v)

    def switch(self,title,field,t):
        mode=field=="tuning_mode"
        on=(t.tuning_mode=="music") if mode else getattr(t,field)
        def change():
            value=("scale" if on else "music") if mode else not on
            self.edit(**{field:value})
        toggle(self.side,title,on,change).pack(fill="x",pady=3)

    def slider(self,title,field,read,low,high,unit):
        """A slider for one field. read(track) gives the value to show."""
        value=read(self.tracks[self.selected])
        row=tk.Frame(self.side,bg=PAPER)
        row.pack(fill="x",pady=(7,0))
        label(row,title,10,LIGHT).pack(side="left")
        readout=label(row,f"{value:.0f} {unit}",9,ACCENT,True)
        readout.pack(side="right")
        rail=tk.Canvas(self.side,height=20,bg=PAPER,highlightthickness=1,
                       highlightbackground=PAPER,highlightcolor=SOFT,takefocus=True,cursor="hand2")
        rail.pack(fill="x")
        def draw(v):
            rail.delete("all")
            end=max(12,rail.winfo_width()-8)
            x=7+(end-7)*(v-low)/(high-low)
            rail.create_line(7,10,end,10,fill=FIELD,width=4,capstyle="round")
            rail.create_line(7,10,x,10,fill=ACCENT,width=4,capstyle="round")
            rail.create_oval(x-5,5,x+5,15,fill=INK,outline="")
            readout.config(text=f"{v:.0f} {unit}")
        def at(x):
            return round(low+(high-low)*max(0,min(1,(x-7)/max(1,rail.winfo_width()-15))))
        def show(t):
            nonlocal value
            value=read(t)
            draw(value)
        self.live(show)
        rail.bind("<Configure>",lambda _:draw(value))
        rail.bind("<Button-1>",lambda e:(rail.focus_set(),draw(at(e.x))))
        rail.bind("<B1-Motion>",lambda e:draw(at(e.x)))
        rail.bind("<ButtonRelease-1>",lambda e:self.edit(**{field:at(e.x)}))
        rail.bind("<Left>",lambda _:self.edit(**{field:max(low,value-1)}))
        rail.bind("<Right>",lambda _:self.edit(**{field:min(high,value+1)}))

    def key_hint(self):
        if self.hint is None or not 0<=self.selected<len(self.tracks):
            return
        t=self.tracks[self.selected]
        if self.mix_rev!=self.rev:
            self.hint.config(text="Tonhöhen werden analysiert …")
            return
        key=self.key if t.key<0 or t.auto_mix else t.key
        lines=[KEYS[key] if key else "Chromatisch"]
        if t.dry:
            lines.append("Original aktiv")
        elif (t.tuning_mode=="music" or t.auto_mix) and t in self.analysis:
            local,guide,voiced=self.analysis[t]
            if guide:
                lines.append(f"Vorlage {round(100*guide/voiced)} %")
            if local:
                lines.append(f"Begleitung {round(100*local/voiced)} %")
            if not (guide or local):
                lines.append("Tonart als Ziel")
        self.hint.config(text="  ·  ".join(lines))

    def record(self):
        if self.transport.mode=="record":
            self.stop()
            return
        if not self.editable():
            return
        self.stop()
        # Record into the chosen voice or keyboard track. Beats, guides and notes stay untouched.
        target = self.tracks[self.selected] if self.selected>=0 else None
        row = self.selected if target and target.role in ("Gesang","Keyboard") and not target.instrument else None
        try:
            device = self.input_id if self.input_id is not None else sd.default.device[0]
            if device is None or device<0:
                self.record_dialog()
                return
            self.begin_recording(device,row)
        except Exception as exc:
            self.error(exc)

    def begin_recording(self, input_id, row):
        frame = self.cursor
        target = self.tracks[row] if row is not None else None
        channels = target.channels if target else self.channels
        def begin():
            if target is not None and (self.selected!=row or self.tracks[row] is not target):
                self.info("Zielspur geändert. Starte die Aufnahme erneut.")
                return
            try:
                self.clear_snap()
                self.transport.begin(self.listen_mix,frame,self.output_id,input_id,channels,self.listen,original=self.original)
            except Exception as exc:
                self.error(f"{exc}\n\nÜber „Spur hinzufügen → Mikrofon oder Keyboard“ wählst du das Aufnahmegerät.")
                return
            lane = target
            if lane is None:
                # Show the new track at once, not only after the take has ended.
                self.record_before = self.snapshot()
                lane = replace(Track.empty(self.free_name(self.record_role),channels),
                               role=self.record_role,tune=True,clarity=True)
                self.layout(self.tracks+(lane,))
                self.selected = len(self.tracks)-1
            self.record_row = self.selected
            self.rows = (self.record_row,)
            if lane.role == "Gesang" and lane.preview().balance and not lane.dry:
                self.record_level = pegel.RecordingLevel()
                self.next_level = frame + RATE//4
            self.record_view = (self.view_start,self.view_span)
            self.view_span = self.span()
            self.fit_toolbar()
            self.refresh()
            self.reveal_row(self.record_row)
            self.info(f"Aufnahme läuft in „{lane.name}“ · Start bei {timestamp(frame)}")
        if self.listen:
            self.ready(begin)
        else:
            begin()

    def record_dialog(self):
        if not self.editable():
            return
        self.stop()
        try:
            devs = devices()
        except Exception as exc:
            self.error(exc)
            return
        ins = [(i,n,d) for i,n,d in devs if d["max_input_channels"]]
        outs = [(i,n,d) for i,n,d in devs if d["max_output_channels"]]
        if not ins:
            self.error("Windows meldet keinen Audioeingang. Prüfe Mikrofon oder Line-In und öffne die Aufnahme erneut.")
            return
        window=Window(self.root,"Neue Aufnahme")
        dlg=window.body
        def combo(title, choices):
            label(dlg,title,10,INK,True).pack(anchor="w",pady=(6,3))
            w=ttk.Combobox(dlg,state="readonly",values=choices,width=57)
            w.pack(fill="x")
            return w
        role=combo("Neue Spur", ("Gesang","Keyboard"))
        role.set(self.record_role)
        source=combo("Eingang", [n for _,n,_ in ins])
        channel=combo("Kanäle", ("Mono","Stereo"))
        dest=combo("Ausgang für die Begleitung", [n for _,n,_ in outs])
        default_in, default_out = sd.default.device
        def pick(box, options, idx):
            match=next((k for k,(i,_,_) in enumerate(options) if i==idx), None)
            if match is not None:
                box.current(match)
            elif options:
                box.current(0)
        pick(dest,outs,self.output_id if self.output_id is not None else default_out)
        def set_channels(*_):
            j=source.current()
            stereo=j>=0 and ins[j][2]["max_input_channels"]>=2
            channel.config(values=("Mono","Stereo") if stereo else ("Mono",))
            channel.current(1 if stereo and role.get()=="Keyboard" else 0)
            if j>=0 and outs:
                host = ins[j][2]["hostapi"]
                current = dest.current()
                if current < 0 or outs[current][2]["hostapi"] != host:
                    same = [(k, i) for k,(i,_,dev) in enumerate(outs) if dev["hostapi"] == host]
                    if same:
                        preferred = sd.query_hostapis(host)["default_output_device"]
                        dest.current(next((k for k,i in same if i==preferred), same[0][0]))
        def set_source(*_):
            if role.get()=="Keyboard":
                line=next((k for k,(_,name,_) in enumerate(ins) if any(s in name.lower() for s in ("line in","line-in","line input","line eingang","line-eingang"))),None)
                if line is None:
                    source.set("")
                else:
                    source.current(line)
            else:
                pick(source,ins,self.input_id if self.input_id is not None else default_in)
            set_channels()
        role.bind("<<ComboboxSelected>>",set_source)
        source.bind("<<ComboboxSelected>>",set_channels)
        set_source()
        if self.input_id is not None:
            pick(source,ins,self.input_id)
            set_channels()
            if self.channels==2 and len(channel["values"])==2:
                channel.current(1)
        backing=tk.BooleanVar(value=self.listen and bool(outs))
        monitor=tk.Frame(dlg,bg=BG)
        monitor.pack(fill="x",pady=(14,0))
        def show_monitor(flip=False):
            if flip:
                backing.set(not backing.get())
            for w in monitor.winfo_children():
                w.destroy()
            toggle(monitor,"Vorhandene Spuren beim Aufnehmen hören",backing.get(),lambda:show_monitor(True)).pack(fill="x")
        show_monitor()
        hint=label(dlg,"Verbinde LINE OUT oder PHONES am Keyboard mit LINE IN.\nDen Eingang kannst du auch ohne Begleitung aufnehmen.",9,SOFT)
        hint.config(justify="left")
        hint.pack(anchor="w",pady=8)
        def start():
            if source.current()<0 or (backing.get() and dest.current()<0):
                hint.config(text="Wähle den angeschlossenen Ein- und Ausgang.",fg=ACCENT)
                return
            if channel.current()+1 > ins[source.current()][2]["max_input_channels"]:
                hint.config(text="Für diese Stereo-Spur einen Eingang mit zwei Kanälen wählen.",fg=ACCENT)
                return
            self.input_id=ins[source.current()][0]
            self.output_id=outs[dest.current()][0] if dest.current()>=0 else None
            self.record_role=role.get()
            self.channels=channel.current()+1
            self.listen=backing.get()
            window.destroy()
            self.begin_recording(self.input_id,None)
        actions=tk.Frame(dlg,bg=BG)
        actions.pack(fill="x")
        button(actions,"Aufnahme starten",start,ACCENT,BG,self.art.icon("record","dark")).pack(side="right")
        button(actions,"Abbrechen",window.dismiss).pack(side="right",padx=8)
        window.present(source)

    def tick(self):
        # Playback, finished mixes and the display depend on this clock.
        # An error in one round must never stop it.
        try:
            self.advance()
        finally:
            if not self.closed:
                self.tick_job = self.root.after(50,self.tick)

    def advance(self):
        if self.closed:
            return
        while not self.results.empty():
            callback, result = self.results.get()
            callback(result)
            if self.closed:
                return
        if self.transport.mode:
            frame = self.transport.location()
            if (self.transport.mode == "record" and self.record_level is not None
                    and self.listen_rev == self.rev and frame >= self.next_level):
                self.next_level = frame + RATE//4
                gain = self.record_level.update(self.transport, self.music_levels)
                if gain is not None:
                    name = self.tracks[self.record_row].name
                    self.info(f"Aufnahme läuft in „{name}“ · Auto-Pegel {20*math.log10(gain):+.1f} dB"
                              f" · Start bei {timestamp(self.transport.record_start)}")
            if self.roll:
                self.roll.position()
            elif self.transport.mode=="play" and not self.paused and self.loop and self.view_span and frame < self.view_start:
                self.set_view(frame-self.view_span*.05,self.view_span)
            elif self.transport.mode=="record" and self.view_span and frame>=self.view_start+self.view_span:
                self.view_start = frame-self.view_span//8
                self.draw()
            elif (self.transport.mode=="play" and not self.paused and self.view_span is not None and not self.drag
                    and self.view_start+self.span() <= frame < self.duration()
                    and frame < (self.play_end or self.duration())):
                self.set_view(frame-self.span()*.05,self.span())
            else:
                self.mark_cursor()
            if self.transport.finished.is_set():
                self.stop()
        self.paint_meter()
        self.show_progress()
        self.title_bar.refresh()

    def paint_meter(self):
        mode=self.transport.mode
        peaks=self.transport.input_peaks if mode=="record" else self.transport.output_peaks if mode=="play" else (0.,0.)
        steps=tuple(int(np.clip((20*np.log10(max(.001,float(v)))+54)/54,0,1)*16) for v in peaks)
        state=(mode,steps,self.meter["width"])
        if state==getattr(self,"meter_state",None):
            return
        self.meter_state=state
        self.meter_title.config(text="EINGANG" if mode=="record" else "AUSGANG")
        self.meter.delete("all")
        for ch,level in enumerate(steps):
            for i in range(16):
                tint=("#82c7a6" if i<12 else ACCENT if i<15 else "#f37873") if i<level else "#363e47"
                step=max(1,int(self.meter["width"])//16)
                self.meter.create_rectangle(step*i,2+ch*8,step*i+step-2,7+ch*8,fill=tint,outline="")

    def close(self, update=None):
        dialog = self.root.grab_current()
        if isinstance(dialog, Window):
            dialog.lift()
            dialog.focus_force()
            return
        if self.busy:
            self.info("Der Dateivorgang wird abgeschlossen. Danach kannst du schließen.")
            return
        if self.transport.mode=="record":
            self.stop()
        def finish():
            if update is not None:
                try:
                    updates.install(update)
                except (OSError, ValueError) as exc:
                    self.error(updates.error_message(exc))
                    return
            self.closed=True
            if self.roll:
                self.roll.silence()
            self.executor.shutdown(wait=False,cancel_futures=True)
            self.files.shutdown(wait=False,cancel_futures=True)
            self.root.destroy()
        self.choose_dirty(finish)


def main():
    updates.remove_installed_setup()
    klangspeicher.enable(updates.APP_DATA/"Klangspeicher")
    root=tk.Tk()
    app=Studio(root)
    if len(sys.argv)>1:
        root.after_idle(lambda: app.open_file(sys.argv[1]))
    root.mainloop()


if __name__=="__main__":
    main()

