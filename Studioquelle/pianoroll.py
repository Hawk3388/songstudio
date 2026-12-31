"""Piano-Roll mit gemeinsamem Transport und editierbaren Instrumentenspuren."""
from dataclasses import replace
import math
import time
import tkinter as tk
from tkinter import font, ttk

import numpy as np
import sounddevice as sd

from arrangement import timestamp
import kurve
import schnitt
from instrumente import BASSES, CUSTOM, DEFAULT_TIMBRE, HIGH, LOW, Note, SOUNDS, finest_grid, name, synthesize

LOAD_SOUND = "Klang laden …"
from mischpult import RATE
from oberflaeche import BG, PAPER, INK, SOFT, DARK, LIGHT, ACCENT, SUB, FIELD, CurveEditor, Dropdown, Progress, button, label, rule
from transport import audio_rate, output_audio

KEY, RULER, ROW = 90, 38, 22
BLACK = {1, 3, 6, 8, 10}
GRIDS = {"1/4": 1, "1/8": 2, "1/16": 4, "1/32": 8, "Triolen": 3}
TOUCH = {"Sanft":32, "Leise":55, "Normal":96, "Kräftig":124}
# Quiet enough to stay behind the notes of this track, yet different from each other.
GHOSTS = ("#46608f","#80603f","#4d7a4b","#7b4f80","#7d7538","#35747f","#8a4f58","#5f5ba6")
HINT_DRAW = "Klick setzt Note   ·   Ränder ziehen ändert Anfang oder Ende   ·   Markierte Noten gemeinsam ziehen   ·   Rechts ziehen löscht"
HINT_SELECT = "Rahmen ziehen markiert   ·   Markierte Noten ziehen oder mit Pfeiltasten verschieben   ·   Strg+D wiederholt   ·   Entf löscht"


class PianoRoll(tk.Frame):
    def __init__(self, studio, index, frame=None, clicked=False):
        super().__init__(studio.root, bg=BG)
        self.app, self.index = studio, index
        self.selection = set()
        self.drag = None
        self.mouse_x = None
        # Notes copied in the overview go to the start point, others to the mouse.
        self.paste_at_head = studio.note_origin is not None
        self.undo_count = self.redo_count = 0
        self.beat_px = 76
        # Fine enough for every note. It becomes finer by itself until a grid is chosen.
        self.grid_name = finest_grid(studio.tracks[index].notes,RATE*60/studio.tracks[index].bpm)
        self.division = GRIDS[self.grid_name]
        self.grid_chosen = False
        self.velocity = 96
        # Like the velocity, the curve applies to marked and to new notes.
        curves = {n.curve for n in studio.tracks[index].notes}
        self.curve = curves.pop() if len(curves)==1 else ()
        self.top = None
        # Opened at a place, the view stays there. Otherwise it follows a running song.
        self.focus, self.chase = frame, frame is None
        if frame is None:
            frame = studio.transport.location() if studio.transport.mode=="play" else studio.cursor
        self.start = max(0, int(frame/self.beat)//4*4)
        self.preview_device = None
        self.previewing = False
        self.ghosts = ()
        self.count_text = ""
        self.tool = "draw"
        self.erasing = None
        head = studio.title_bar.height  # the title bar stays visible
        self.place(x=0,y=head,relwidth=1,relheight=1,height=-head)
        self.lift()
        self.build()
        self.sync()
        self.canvas.focus_set()
        # The second click of a double click must not set a note. The time counts from
        # the finished drawing, because a slow computer handles that click only then.
        self.quiet_until = float("inf") if clicked else 0
        if clicked:
            studio.root.after_idle(lambda: studio.root.after(1,self.wake))

    def wake(self):
        self.quiet_until = time.monotonic()+.4

    @property
    def track(self):
        return self.app.tracks[self.index]

    @property
    def beat(self):
        return RATE*60/self.track.bpm

    def build(self):
        icon = self.app.art.icon
        bar = tk.Frame(self,bg=BG,padx=14,pady=10)
        bar.pack(fill="x")
        # The transport sits where it is in the overview. The name fills the space before it.
        self.lead = tk.Frame(bar,bg=BG,width=254,height=34)
        self.lead.pack_propagate(False)
        self.lead.pack(side="left",fill="y")
        self.back = button(self.lead,"‹  Alle Spuren",self.leave,FIELD,INK)
        self.back.pack(side="left")
        tk.Label(self.lead,bg=BG,bd=0,image=icon("keys","accent")).pack(side="left",padx=(12,6))
        self.title = label(self.lead,"",11,INK,True)
        self.title.pack(side="left")
        bar.bind("<Configure>",self.align)
        button(bar,"",lambda:self.seek(0),BG,INK,icon("back")).pack(side="left",padx=1)
        self.play = button(bar,"",self.play_or_stop,ACCENT,BG,icon("play","dark"))
        self.play.pack(side="left",padx=4)
        self.pause = button(bar,"",self.pause_song,BG,INK,icon("pause"))
        self.pause.pack(side="left",padx=1)
        self.loop = button(bar,"Loop",self.toggle_loop,BG,LIGHT)
        self.loop.config(width=7,padding=(4,6))
        self.loop.pack(side="left",padx=(4,0))
        self.timer = label(bar,"00:00.000",14,ACCENT)
        self.timer.config(font=("Cascadia Mono",14))
        self.timer.pack(side="left",padx=(8,6))
        rule(bar,True).pack(side="left",fill="y",padx=10,pady=5)
        self.tool_buttons = {}
        for tool, text in (("draw","Zeichnen"),("select","Auswählen")):
            w = button(bar,text,lambda t=tool:self.set_tool(t),FIELD,INK)
            w.pack(side="left",padx=2)
            self.tool_buttons[tool] = w
        probe = button(bar,"",None,ACCENT,BG)
        self.tool_styles = (self.tool_buttons["draw"].cget("style"),probe.cget("style"))
        probe.destroy()
        self.save_btn = button(bar,"  Speichern",self.save,BG,LIGHT,icon("save","muted"))
        self.save_btn.pack(side="right")
        self.redo_btn = button(bar,"",lambda:self.history(True),BG,LIGHT,icon("redo"))
        self.undo_btn = button(bar,"",lambda:self.history(False),BG,LIGHT,icon("undo"))
        for w,name in ((self.redo_btn,"redo"),(self.undo_btn,"undo")):
            w.configure(image=(icon(name),"disabled",icon(name,"disabled")))
            w.pack(side="right",padx=2)
        controls = tk.Frame(self,bg=SUB,padx=16,pady=9)
        controls.pack(fill="x")

        def choice(caption, values, width, changed):
            title = label(controls,caption,9,SOFT)
            title.pack(side="left",padx=(0,7))
            w = ttk.Combobox(controls,values=values,state="readonly",width=width,height=len(values),
                             font=("Segoe UI",10))
            w.pack(side="left",padx=(0,20))
            w.bind("<<ComboboxSelected>>",lambda _:changed(w.get()))
            self.captions.append((title,caption))
            return w

        self.captions = []

        self.sound = choice("Klang",SOUNDS+(CUSTOM,LOAD_SOUND),12,self.set_sound)
        self.shape = button(controls,"  Formen",self.toggle_shape,FIELD,INK,icon("sliders","muted"))
        self.shape.pack(side="left",padx=(0,16))
        self.shape.configure(padding=(6,3))
        self.controls = controls
        self.bend = button(controls,"Kurve",self.toggle_curve,FIELD,INK)
        self.bend.pack(side="left",padx=(0,16))
        self.bend.configure(padding=(8,3))
        self.curve_panel = tk.Frame(self,bg=PAPER,padx=16,pady=8)
        text = tk.Frame(self.curve_panel,bg=PAPER)
        text.pack(side="left",padx=(0,16),anchor="n")
        label(text,"Lautstärkekurve",10,INK,True).pack(anchor="w")
        self.curve_label = label(text,"",10,ACCENT)
        self.curve_label.config(width=24)
        self.curve_label.pack(anchor="w",pady=(3,5))
        help_text = label(text,"Punkt ziehen, Klick setzt neuen,\nRechtsklick löscht ihn.",9,SOFT)
        help_text.config(justify="left")
        help_text.pack(anchor="w")
        self.curve_editor = CurveEditor(self.curve_panel,self.set_curve,86,True)
        self.curve_editor.pack(side="left",fill="x",expand=True)
        self.panel = tk.Frame(self,bg=PAPER,padx=12,pady=8)
        self.knobs = []
        for i, caption in enumerate(("Brillanz","Ausklang","Raum","Anschlag")):
            self.make_slider(i, caption)
        button(self.panel,"Standard",lambda:self.change_shape(DEFAULT_TIMBRE),FIELD,LIGHT).pack(side="right",padx=5)
        label(controls,"Tempo",9,SOFT).pack(side="left",padx=(0,7))
        self.tempo = tk.Spinbox(controls,from_=30,to=300,width=4,justify="center",relief="flat",
                                bg=FIELD,fg=INK,buttonbackground=FIELD,insertbackground=ACCENT,
                                font=("Segoe UI",11),command=self.set_tempo)
        self.tempo.pack(side="left",ipady=3)
        self.tempo.bind("<Return>",lambda _:(self.set_tempo(),self.canvas.focus_set()))
        self.tempo.bind("<FocusOut>",lambda _:self.set_tempo())
        self.meter = label(controls,"BPM   ·   4/4",9,SOFT)
        self.meter.pack(side="left",padx=(6,20))
        self.grid_box = choice("Raster",tuple(GRIDS),7,self.set_grid)
        self.grid_box.set(self.grid_name)
        self.touch = choice("Anschlag",tuple(TOUCH),7,self.set_velocity)
        self.touch.set("Normal")
        self.ghost_btn = button(controls,"",None,FIELD,INK)
        self.ghost_btn.pack(side="left",padx=(0,16))
        self.ghost_btn.configure(padding=(8,3))
        self.ghost_menu = Dropdown(self.ghost_btn,self.ghost_entries)
        for text, factor in (("+",1.3),("−",1/1.3)):
            button(controls,text,lambda f=factor:self.zoom(f),FIELD,INK).pack(side="right",padx=2)
        self.count = label(controls,"",9,SOFT)
        self.count.pack(side="right",padx=10)
        foot = tk.Frame(self,bg=BG,padx=15,pady=8)
        foot.pack(side="bottom",fill="x")
        self.progress = Progress(foot)
        self.hint = label(foot,"",9,SOFT)
        self.hint.pack(side="left",fill="x",expand=True)
        self.readout = label(foot,"",9,ACCENT,True)
        self.readout.pack(side="right")
        self.hbar = ttk.Scrollbar(self,orient="horizontal",command=self.pan)
        self.hbar.pack(side="bottom",fill="x",padx=(KEY,0))
        self.vbar = ttk.Scrollbar(self,command=self.vertical)
        self.vbar.pack(side="right",fill="y")
        c = self.canvas = tk.Canvas(self,highlightthickness=0,bg=DARK,takefocus=True)
        c.pack(fill="both",expand=True)
        for event,fn in (("<Configure>",self.resize),("<Button-1>",self.press),
                         ("<B1-Motion>",self.move),("<ButtonRelease-1>",self.release),
                         ("<Motion>",self.hover),("<Leave>",self.unhover),("<Button-3>",self.erase_start),("<B3-Motion>",self.erase_move),("<ButtonRelease-3>",self.erase_end),
                         ("<MouseWheel>",self.wheel)):
            c.bind(event,fn)
        for key,dx,dy in (("Left",-1,0),("Right",1,0),("Up",0,1),("Down",0,-1)):
            c.bind("<"+key+">",lambda e,x=dx,y=dy:self.nudge(x,y*(12 if e.state & 1 else 1)))

    def align(self, _=None):
        """Put the transport under the one of the overview, so the hand finds it in both views."""
        place = self.app.back_btn.winfo_rootx()-self.winfo_rootx()-15
        if self.app.back_btn.winfo_ismapped() and place > self.back.winfo_reqwidth()+60:
            self.lead.config(width=place)
        # Narrow windows lose captions, never a button.
        narrow = self.winfo_width() < 1180
        self.save_btn.config(text="" if narrow else "  Speichern")
        self.meter.config(text="BPM" if narrow else "BPM   ·   4/4")
        for title, caption in self.captions:
            title.config(text="" if narrow and caption != "Raster" else caption)
        self.count.config(text="" if narrow else self.count_text)
        self.show_ghosts()
        self.show_name()

    def show_name(self):
        text, face = self.track.name, font.Font(font=self.title["font"])
        room = int(self.lead["width"])-self.back.winfo_reqwidth()-44
        while text and face.measure(text) > room:
            text = text[:-2].rstrip()+"…" if text.endswith("…") else text[:-1].rstrip()+"…"
            if text == "…":
                break
        self.title.config(text=text)

    def make_slider(self, index, caption):
        frame = tk.Frame(self.panel,bg=PAPER)
        frame.pack(side="left",fill="x",expand=True,padx=10)
        label(frame,caption,9,LIGHT).pack(anchor="w")
        value = label(frame,"",9,ACCENT,True)
        value.place(relx=1,y=0,anchor="ne")
        rail = tk.Canvas(frame,bg=PAPER,width=80,height=20,highlightthickness=0,cursor="hand2")
        rail.pack(fill="x")
        lo,hi = (1,127) if index==3 else (0,100)

        def draw(v):
            rail.delete("all")
            end = max(12,rail.winfo_width()-8)
            x = 7+(end-7)*(v-lo)/(hi-lo)
            rail.create_line(7,10,end,10,fill=FIELD,width=4,capstyle="round")
            rail.create_line(7,10,x,10,fill=ACCENT,width=4,capstyle="round")
            rail.create_oval(x-5,5,x+5,15,fill=INK,outline="")
            value.config(text=str(v))

        def at(e):
            return round(lo+(hi-lo)*max(0,min(1,(e.x-7)/max(1,rail.winfo_width()-15))))

        def apply(e):
            if index==3:
                self.set_velocity(at(e))
            else:
                values = list(self.track.timbre)
                values[index] = at(e)
                self.change_shape(tuple(values))
            self.refresh_controls()

        self.knobs.append(draw)
        rail.bind("<Configure>",lambda _:self.refresh_controls())
        rail.bind("<Button-1>",lambda e:draw(at(e)))
        rail.bind("<B1-Motion>",lambda e:draw(at(e)))
        rail.bind("<ButtonRelease-1>",apply)

    def toggle_shape(self):
        if self.panel.winfo_manager():
            self.panel.pack_forget()
        else:
            self.panel.pack(after=self.controls,fill="x")
        self.canvas.focus_set()

    def toggle_curve(self):
        if self.curve_panel.winfo_manager():
            self.curve_panel.pack_forget()
        else:
            self.curve_panel.pack(before=self.vbar,fill="x")
            self.show_curve()
        self.canvas.focus_set()

    def show_curve(self):
        if not self.curve_panel.winfo_manager():
            return
        count = len(self.selection)
        curves = {n.curve for n in self.selection} or {self.curve}
        self.curve_label.config(text="1 markierte Note" if count==1 else f"{count} markierte Noten" if count else "Nächste neue Noten")
        self.curve_editor.show(next(iter(curves)) if len(curves)==1 else (),len(curves)>1)

    def set_curve(self, curve):
        self.curve = curve
        if self.selection:
            self.replace_selection({replace(n,curve=curve) for n in self.selection})
        else:
            self.show_curve()
            self.hint.config(text="Die Kurve gilt für neue Noten   ·   Markiere Noten, um ihre Kurve zu ändern   ·   Strg+A markiert alle")
        self.hear(self.centre_pitch())
        self.canvas.focus_set()

    def refresh_controls(self):
        for draw,v in zip(self.knobs,self.track.timbre+(self.velocity,)):
            draw(v)
        self.touch.set(next((s for s,v in TOUCH.items() if v==self.velocity),str(self.velocity)))

    def change_shape(self, timbre):
        if timbre != self.track.timbre:
            self.edit(self.notes,timbre=timbre)
        self.hear(self.centre_pitch())

    def sync(self):
        t = self.track
        self.notes = t.notes
        found = finest_grid(self.notes,self.beat)
        if not self.grid_chosen and GRIDS[found] > self.division:
            self.division = GRIDS[found]
            self.grid_box.set(found)
        self.show_ghosts()
        self.show_name()
        self.sound.set(t.instrument)
        self.tempo.delete(0,"end")
        self.tempo.insert(0,str(t.bpm))
        self.undo_btn.config(state="normal" if self.undo_count else "disabled")
        self.redo_btn.config(state="normal" if self.redo_count else "disabled")
        self.count_text = f"{len(self.notes)} Noten" if len(self.notes)!=1 else "1 Note"
        self.count.config(text="" if self.winfo_width() < 1180 else self.count_text)
        self.show_tool()
        if not self.notes and self.tool == "draw":
            self.hint.config(text="Links Töne vorhören   ·   Im Raster Noten zeichnen   ·   Leertaste spielt den Song ab")
        self.selection.intersection_update(self.notes)
        if len(self.selection)==1:
            self.velocity = next(iter(self.selection)).velocity
            self.curve = next(iter(self.selection)).curve
        self.refresh_controls()
        self.draw()

    def other_tracks(self):
        """Index and track of every other track with notes."""
        return [(i,t) for i,t in enumerate(self.app.tracks) if t.instrument and i != self.index and t.notes]

    def show_ghosts(self):
        """The notes of the chosen tracks lie behind the own ones, each track in its color."""
        chosen, others = self.app.ghosts, self.other_tracks()
        shown = [(i,t) for i,t in others if (not t.mute if chosen is None else t.name in chosen)]
        self.ghosts = tuple((n,GHOSTS[i%len(GHOSTS)]) for i,t in shown for n in t.notes)
        text = "Alle" if chosen is None else "Keine" if not shown else shown[0][1].name if len(shown)==1 else f"{len(shown)} Spuren"
        if self.winfo_width() < 1180:
            text = "Schatten"
        else:
            text = "Schatten: "+(text if len(text)<15 else text[:13].rstrip()+"…")
        self.ghost_btn.config(text=text+"  ▾",
                              state="normal" if others else "disabled")

    def ghost_entries(self):
        menu, chosen = self.ghost_menu, self.app.ghosts
        menu.delete(0,"end")
        menu.headings.clear()
        self.ghost_marks = []
        def add(text, on, choose, color=None):
            mark = tk.BooleanVar(menu,on)
            swatch = tk.PhotoImage(master=menu,width=12,height=12)
            if color:
                swatch.put(color,to=(0,0,12,12))
            self.ghost_marks += (mark,swatch)
            menu.add_checkbutton(label=text,variable=mark,image=swatch,compound="left",command=lambda:self.choose_ghosts(choose))
        menu.add_heading("Noten anderer Spuren im Hintergrund")
        add("Alle hörbaren Spuren",chosen is None,None)
        add("Keine",chosen is not None and not chosen,frozenset())
        menu.add_separator()
        for i,t in self.other_tracks():
            # The first pick shows only that track. More clicks add or remove others.
            add(t.name,chosen is not None and t.name in chosen,(chosen or frozenset())^{t.name},GHOSTS[i%len(GHOSTS)])

    def choose_ghosts(self, names):
        self.app.ghosts = names
        self.show_ghosts()
        self.draw()
        if names:
            # Stays open, so that several tracks can be picked in a row.
            self.ghost_btn.after_idle(self.ghost_menu.open)
        else:
            self.canvas.focus_set()

    def set_tool(self, tool):
        self.tool = tool
        self.drag = None
        self.show_tool()
        self.canvas.focus_set()
        self.draw()

    def show_tool(self):
        for tool, w in self.tool_buttons.items():
            w.configure(style=self.tool_styles[tool == self.tool])
        self.hint.config(text=HINT_DRAW if self.tool == "draw" else HINT_SELECT)

    def leave(self):
        if not self.app.editable():
            return
        self.set_tempo()
        self.silence()
        self.app.roll = None
        self.destroy()
        self.app.region = None
        self.app.refresh()
        self.app.board.focus_set()
        self.app.info("Noten übernommen · Klicke auf die Noten, um sie wieder zu öffnen.")

    def save(self, as_new=False):
        self.set_tempo()
        self.canvas.focus_set()
        self.app.save(as_new)

    def silence(self):
        if self.previewing:
            sd.stop()
            self.previewing = False

    def hear(self, pitch):
        if self.app.transport.mode and not self.app.paused or self.app.pending:
            return
        try:
            if self.preview_device is None:
                self.preview_device = audio_rate(None,self.app.output_id,1,True)
            rate, channels = self.preview_device
            length = round(.55*RATE)
            if self.track.instrument == CUSTOM:
                # A sampled sound is heard whole, up to two seconds.
                played = len(self.track.sample.samples) * 2**((self.track.sample.root-pitch)/12)
                length = max(round(.1*RATE), min(2*RATE, round(played)))
            elif self.track.instrument in ("Riser","808 Slide"):
                length = 2*RATE if self.track.instrument=="Riser" else RATE  # time to climb
            if self.curve:
                length = max(length,RATE)  # long enough to hear it move
            note = Note(0,length,pitch,self.velocity,self.curve)
            data = synthesize(self.track.voice,(note,),self.track.timbre)
            if data.shape[1]==1:
                data = np.repeat(data,2,axis=1)
            data *= 10**(self.track.gain/20)
            sd.play(output_audio(np.clip(data,-.95,.95),rate,channels),rate,device=self.app.output_id)
            self.previewing = True
        except (sd.PortAudioError, ValueError, OSError) as exc:
            self.hint.config(text=f"Vorhören nicht verfügbar · {str(exc)[:65]}")

    def commit(self, tracks, location=None):
        if not self.app.editable():
            return
        self.undo_count = min(20,self.undo_count+1)
        self.redo_count = 0
        self.app.change(tracks, location=location)
        self.canvas.focus_set()

    def edit(self, notes, sound=None, timbre=None):
        notes = tuple(sorted(set(notes)))
        if notes == self.notes and not sound and timbre is None:
            self.draw()
            return
        tracks = list(self.app.tracks)
        try:
            tracks[self.index] = self.track.with_notes(notes,sound,timbre)
        except ValueError as exc:
            self.sync()
            self.hint.config(text=str(exc))
            return
        self.commit(tracks)

    def history(self, redo):
        if not self.app.editable() or not (self.redo_count if redo else self.undo_count):
            return
        self.drag = None
        self.selection.clear()
        change = 1 if redo else -1
        self.undo_count += change
        self.redo_count -= change
        (self.app.redo if redo else self.app.undo)()
        self.canvas.focus_set()

    def set_sound(self, sound):
        if sound == LOAD_SOUND or (sound == CUSTOM and self.track.sample is None):
            self.sound.set(self.track.instrument)
            self.app.load_sample(self.index)
            return
        if sound != self.track.instrument:
            if not self.notes and (sound in BASSES) != (self.track.instrument in BASSES):
                self.top = None
            self.edit(self.notes,sound)
            if self.top is None:
                self.resize(None)
            self.hear(self.centre_pitch())
        self.canvas.focus_set()

    def set_grid(self, grid):
        self.division = GRIDS[grid]
        self.grid_chosen = True
        self.canvas.focus_set()
        self.draw()

    def set_tempo(self):
        if self.app.roll is not self:
            return
        try:
            bpm = int(self.tempo.get())
            if not 30 <= bpm <= 300:
                raise ValueError
        except ValueError:
            self.sync()
            self.hint.config(text="Bitte ein Tempo zwischen 30 und 300 BPM wählen.")
            return
        if bpm != self.track.bpm:
            self.app.stop()
            try:
                tracks = [t.retimed(bpm) if t.instrument else t for t in self.app.tracks]
            except ValueError as exc:
                self.sync()
                self.hint.config(text=str(exc))
                return
            ratio = self.track.bpm/bpm
            cursor = round(self.app.cursor*ratio)
            parts = [(row,round(lo*ratio),round(hi*ratio)) for row,lo,hi in self.app.selection()]
            self.selection.clear()
            self.commit(tracks, self.app.location(parts,cursor) if parts else (self.app.rows,None,cursor))
            self.hint.config(text="Tempo für alle Notenspuren geändert · Aufnahmen bleiben an ihrer Position.")

    def set_velocity(self, value):
        self.velocity = TOUCH.get(value,value)
        if self.selection:
            self.replace_selection({replace(n,velocity=self.velocity) for n in self.selection})
        self.refresh_controls()
        self.hear(self.centre_pitch())
        self.canvas.focus_set()

    def centre_pitch(self):
        if self.selection:
            return min(self.selection).pitch
        if self.notes:
            return self.notes[0].pitch
        if self.track.instrument == CUSTOM:
            return self.track.sample.root
        return 36 if self.track.instrument in BASSES else 60

    def resize(self, _):
        if self.top is None:
            near = min(self.notes,key=lambda n:abs(n.start-self.focus)) if self.notes and self.focus is not None else None
            self.top = (near.pitch if near else self.centre_pitch())+self.rows()//2
        self.draw()

    def rows(self):
        return max(1,(self.canvas.winfo_height()-RULER)//ROW)

    def span(self):
        return max(1,(self.canvas.winfo_width()-KEY)/self.beat_px)

    def extent(self):
        end = max(self.app.duration(),self.app.cursor)
        return max(64, math.ceil(end/self.beat/4)*4+16, self.span())

    def vertical(self, mode, amount, unit=None):
        if mode=="moveto":
            self.top = HIGH-round(float(amount)*(HIGH-LOW+1))
        else:
            self.top -= int(amount)*(self.rows()-1 if unit=="pages" else 2)
        self.draw()

    def pan(self, mode, amount, unit=None):
        if mode=="moveto":
            self.start = float(amount)*self.extent()
        else:
            self.start += int(amount)*(self.span()*.8 if unit=="pages" else 1)
        self.start = max(0,min(self.start,self.extent()-self.span()))
        self.keep_view()
        self.draw()

    def keep_view(self):
        """After scrolling, the view follows a running song only if it is still in sight."""
        self.chase = self.head_visible()

    def head_visible(self):
        app = self.app
        return KEY <= self.x(app.transport.location() if app.transport.mode=="play" else app.cursor) < self.canvas.winfo_width()

    def zoom(self, factor, x=None):
        at = (x-KEY) if x is not None and x>KEY else 0
        beat = self.start+at/self.beat_px
        self.beat_px = min(260,max(30,round(self.beat_px*factor)))
        self.start = max(0,beat-at/self.beat_px)
        self.keep_view()
        self.draw()

    def wheel(self, e):
        steps = -1 if e.delta>0 else 1
        if e.state & 4:
            self.zoom(1.25**(-steps),e.x)
        elif e.state & 1:
            self.pan("scroll",2*steps)
        else:
            self.vertical("scroll",steps)
        return "break"

    def x(self, frame):
        return KEY+(frame/self.beat-self.start)*self.beat_px

    def frame(self, x, nearest=False):
        step = max(0,(self.start+(x-KEY)/self.beat_px)*self.division)
        return round((round(step) if nearest else math.floor(step))*self.beat/self.division)

    def pitch(self, y):
        return min(HIGH,max(LOW,self.top-(y-RULER)//ROW))

    def y(self, pitch):
        return RULER+(self.top-pitch)*ROW

    def hit(self, e):
        if e.x<KEY or e.y<RULER or self.top is None:
            return None
        pitch = self.pitch(e.y)
        return next((n for n in reversed(self.notes) if n.pitch==pitch and
                     self.x(n.start)<=e.x<max(self.x(n.end),self.x(n.start)+3)),None)

    def seek(self, frame):
        self.chase = True
        self.app.seek(frame)
        self.canvas.focus_set()
        self.draw()

    def pause_song(self):
        self.app.pause()
        self.hint.config(text=self.app.status["text"])
        self.canvas.focus_set()

    def play_or_stop(self):
        if self.app.paused:
            self.app.stop()
            self.canvas.focus_set()
            self.position()
        else:
            self.play_song()

    def play_song(self, paused=False):
        self.set_tempo()
        self.silence()
        self.canvas.focus_set()
        self.chase = True
        if not self.app.duration():
            self.hint.config(text="Setze zuerst eine Note ins Raster oder lade eine Audiospur.")
            return
        self.app.play(paused)
        self.position()

    def toggle_loop(self):
        self.app.toggle_loop()
        self.canvas.focus_set()
        self.position()

    def unhover(self, _):
        self.mouse_x = None

    def hover(self, e):
        self.mouse_x = e.x if e.x>=KEY and e.y>=RULER else None
        n = self.hit(e)
        if e.y<RULER or e.x<KEY:
            cursor = "hand2"
        elif n:
            cursor = "fleur" if self.edge(n,e.x)=="move" else "sb_h_double_arrow"
        else:
            cursor = "crosshair" if self.tool=="draw" else "arrow"
        self.canvas.config(cursor=cursor)
        self.canvas.delete("hover")
        if e.y>=RULER:
            pitch = self.pitch(e.y)
            y = self.y(pitch)
            self.canvas.create_rectangle(0,y,4,y+ROW,fill=ACCENT,outline="",tags="hover")
            self.readout.config(text=name(pitch)+"   ·   "+timestamp(n.start if n else self.frame(max(KEY,e.x))))

    def press(self, e):
        if not self.app.editable():
            return
        self.canvas.focus_set()
        self.drag = None
        if self.top is None or time.monotonic() < self.quiet_until:
            return
        if e.y<RULER:
            if e.x<KEY:
                self.start = 0
            start = self.frame(max(e.x,KEY),True)
            paused = self.app.paused
            resume = self.app.transport.mode=="play" or bool(self.app.pending)
            if resume:
                self.app.stop(reveal=False)
            self.seek(start)
            self.paste_at_head = True
            self.drag = ("ruler",start,resume,paused)
            return
        pitch = self.pitch(e.y)
        if e.x<KEY:
            self.hear(pitch)
            return
        # Whoever edits here wants to stay here, even when the song plays on.
        self.chase = False
        n = self.hit(e)
        if n is None and (e.state & 5 or self.tool=="select"):
            # A frame in the empty grid marks notes. With Ctrl it adds to the marking.
            base = set(self.selection) if e.state & 4 else set()
            self.drag = ("box",e.x,e.y,base)
            self.selection = set(base)
            self.draw()
            return
        if n is None:
            start = self.frame(e.x)
            step = self.beat/self.division
            end = round((round(start/step)+1)*step)
            n = Note(start,end,pitch,self.velocity,self.curve)
            self.selection.clear()
            mode = "new"
        else:
            if e.state & 5:
                self.selection.symmetric_difference_update({n})
                self.draw()
                return
            if n not in self.selection:
                self.selection = {n}
            self.velocity, self.curve = n.velocity, n.curve
            self.refresh_controls()
            mode = self.edge(n,e.x)
        self.drag = (mode,n,e.x,pitch)
        self.pending = {n} if mode=="new" else self.selection.copy()
        self.draw()
        self.hear(pitch)

    def edge(self, n, x):
        """Both ends of a note can be dragged. Short notes keep a middle for moving."""
        left, right = self.x(n.start), self.x(n.end)
        grip = min(7,(right-left)*.3)
        return "resize" if x>=right-grip else "start" if x<=left+grip else "move"

    def moved(self, dx, dy):
        dy = min(HIGH-max(n.pitch for n in self.selection),max(LOW-min(n.pitch for n in self.selection),dy))
        step = self.beat/self.division
        first = min(n.start for n in self.selection)/step
        # Several notes keep their rhythm, even off the grid. A single one snaps to it.
        loose = len(self.selection) > 1 and any(abs(n.start-round(n.start/step)*step) >= 2 for n in self.selection)
        dx = max(dx,-int(first+.01) if loose else -round(first))
        def shifted(n):
            if loose:
                by = round(dx*step)
                return replace(n,start=max(0,n.start+by),end=n.end+by,pitch=n.pitch+dy)
            start = max(0,round((round(n.start/step)+dx)*step)) if dx else n.start
            end = start+n.end-n.start
            if dx and abs(n.end-round(n.end/step)*step)<1:
                end = max(start+1,round((round(n.end/step)+dx)*step))
            return replace(n,start=start,end=end,pitch=n.pitch+dy)
        return {shifted(n) for n in self.selection}

    def move(self, e):
        if not self.drag:
            return
        mode,n,*rest = self.drag
        if mode=="box":
            left,right = sorted((n,max(KEY,e.x)))
            top,bottom = sorted((rest[0],max(RULER,e.y)))
            self.selection = rest[1] | {a for a in self.notes if self.x(a.end)>left and self.x(a.start)<right
                                        and self.y(a.pitch)+ROW>top and self.y(a.pitch)<bottom}
            self.draw()
            self.canvas.create_rectangle(left,top,right,bottom,outline="#8ecbff",dash=(4,2))
            return
        if mode=="ruler":
            end = self.frame(max(KEY,e.x),True)
            self.app.region = tuple(sorted((n,end))) if end!=n else None
            self.app.cursor = min(n,end)
        else:
            x,pitch = rest
            step = self.beat/self.division
            if mode=="new":
                if abs(e.x-x)>3:
                    start = min(n.start,self.frame(max(KEY,e.x)))
                    end = max(n.end,self.frame(e.x+self.beat_px/self.division))
                    self.pending = {replace(n,start=start,end=end)}
            elif mode=="resize":
                delta = self.frame(e.x,True)-n.end
                self.pending = {replace(a,end=max(a.start+round(step),a.end+delta)) for a in self.selection}
            elif mode=="start":
                delta = self.frame(e.x,True)-n.start
                self.pending = {replace(a,start=max(0,min(a.end-min(round(step),a.end-a.start),a.start+delta)))
                                for a in self.selection}
            else:
                self.pending = self.moved(round((e.x-x)*self.division/self.beat_px),self.pitch(e.y)-pitch)
            first = min(self.pending)
            self.readout.config(text=f"{name(first.pitch)}   ·   {timestamp(first.start)}")
        self.draw()

    def release(self, e):
        if not self.drag:
            return
        mode,n = self.drag[:2]
        if mode=="box":
            self.move(e)
            self.drag = None
            if self.selection:
                self.velocity, self.curve = min(self.selection).velocity, min(self.selection).curve
                self.refresh_controls()
                count = len(self.selection)
                self.hint.config(text=f"{count} {'Note' if count==1 else 'Noten'} markiert   ·   Eine davon ziehen oder Pfeiltasten verschiebt alle"
                                 "   ·   Ränder ziehen ändert die Länge   ·   Entf löscht")
            self.draw()
            return
        resume, paused = self.drag[2:4] if mode=="ruler" else (False,False)
        still = mode!="ruler" and abs(e.x-self.drag[2])<=3 and self.pitch(e.y)==self.drag[3]
        if mode=="move" and still and len(self.selection)>1:
            # A plain click on a marked note keeps only that note.
            self.drag = None
            self.selection = {n}
            self.draw()
            return
        if mode!="ruler" and not still:
            self.move(e)
        self.drag = None
        if mode=="ruler":
            if resume:
                self.play_song(paused)
            self.draw()
        else:
            self.replace_selection(self.pending)
            if mode=="move" and self.pitch(e.y)!=n.pitch:
                self.hear(self.pitch(e.y))

    def erase_start(self, e):
        """Right click deletes a note. Dragging deletes every note it touches, as one step."""
        if not self.app.editable():
            return
        self.canvas.focus_set()
        self.erasing = set()
        self.erase_move(e)

    def erase_move(self, e):
        if self.erasing is None:
            return
        n = self.hit(e)
        if n and n not in self.erasing:
            self.erasing.add(n)
            self.draw()

    def erase_end(self, e):
        erased, self.erasing = self.erasing or set(), None
        if not erased:
            return
        self.selection -= erased
        self.edit(set(self.notes)-erased)
        self.hint.config(text=f"{len(erased)} {'Note' if len(erased)==1 else 'Noten'} gelöscht   ·   Strg+Z holt sie zurück")

    def replace_selection(self, notes):
        unchanged = set(self.notes)-self.selection
        self.selection = set(notes)
        self.edit(unchanged | self.selection)

    def copy(self):
        left = min(self.selection).start
        notes = self.app.note_copy = tuple(sorted(n.shift(-left) for n in self.selection))
        # The overview pastes the same phrase as a section of a note track.
        length = max(n.end for n in notes)
        self.app.clipboard = schnitt.Clipboard(length,(self.track.with_clips(()).with_notes(notes),),left,(self.index,))
        self.app.copied = self.app.note_origin = None
        self.paste_at_head = False

    def paste(self):
        """Insert at the mouse, or at the playhead if it was set after copying."""
        self.app.fit_copy()
        copied = self.app.note_copy
        if not copied:
            self.hint.config(text="Markiere zuerst Noten und kopiere sie mit Strg+C." if not self.app.clipboard else
                             "In die Piano-Roll passen nur Noten. Füge Aufnahmen in der Übersicht ein.")
            return
        self.app.placing = None
        origin = self.app.note_origin
        if origin and self.paste_at_head:
            # The phrase keeps the rest before its first note and, moved, its place in the bar.
            sixteenth = self.beat/4
            start = max(0,origin[1]+round(round((self.app.cursor-origin[0])/sixteenth)*sixteenth))
        elif self.mouse_x is None or self.paste_at_head:
            start = self.frame(self.x(self.app.cursor),True)
        else:
            start = self.frame(self.mouse_x)
        step = self.beat/self.division
        steps = max(1,math.ceil(max(n.end for n in copied)/step-.01))
        first = round(start/step)
        present = set(self.notes)
        # Repeated pasting continues behind the phrase instead of hiding copies on top of it.
        while {n.shift(start) for n in copied} <= present:
            first += steps
            start = round(first*step)
        self.selection.clear()
        pitch = copied[0].pitch
        if not self.top-self.rows()<pitch<=self.top:
            self.top = pitch+self.rows()//2
        if not self.start <= start/self.beat < self.start+self.span()-.5:
            self.start = max(0,int(start/self.beat)//4*4)
        self.replace_selection({n.shift(start) for n in copied})
        self.hint.config(text=f"{len(copied)} {'Note' if len(copied)==1 else 'Noten'} eingefügt · Strg+Z macht den Schritt rückgängig.")

    def nudge(self, dx, dy):
        if self.selection:
            self.replace_selection(self.moved(dx,dy))
            if dy:
                self.hear(min(self.selection).pitch)
        return "break"

    def shortcut(self, key):
        if key == "<space>":
            self.play_song()
        elif key == "<p>":
            self.pause_song()
        elif key == "<Escape>":
            if self.drag:
                self.drag = None
                self.draw()
            elif self.app.transport.mode or self.app.pending:
                self.app.stop()
            else:
                self.leave()
        elif key == "<l>":
            self.toggle_loop()
        elif key == "<Home>":
            self.start = 0
            self.seek(0)
        elif key == "<End>":
            self.start = max(0,self.app.duration()/self.beat-self.span()+1)
            self.seek(self.app.duration())
        elif key == "<Control-s>":
            self.save()
        elif key == "<Control-Shift-S>":
            self.save(True)
        elif key in ("<Control-y>","<Control-z>","<Control-Shift-Z>"):
            self.history(key!="<Control-z>")
        elif key in ("<Control-Key-1>","<Control-Key-3>"):
            self.zoom(1.3 if key=="<Control-Key-1>" else 1/1.3)
        elif key == "<Control-a>":
            self.selection = set(self.notes)
            self.draw()
        elif key == "<Control-v>":
            self.paste()
        elif self.selection:
            left = min(self.selection).start
            if key in ("<Control-c>","<Control-x>"):
                self.copy()
                copied = f"{len(self.selection)} {'Note' if len(self.selection)==1 else 'Noten'}"
            if key in ("<Delete>","<BackSpace>","<Control-x>","<Control-k>"):
                self.replace_selection(set())
            if key in ("<Control-c>","<Control-x>"):
                self.hint.config(text=copied+" kopiert · Zeige hier oder in einer anderen Notenspur auf die Zielstelle und drücke Strg+V.")
            elif key=="<Control-d>":
                step = self.beat/self.division
                length = round(math.ceil((max(n.end for n in self.selection)-left)/step-.01)*step)
                copied = {n.shift(length) for n in self.selection}
                self.selection.clear()
                self.replace_selection(copied)

    def draw(self):
        if self.top is None:
            return
        c = self.canvas
        c.delete("all")
        width,height = c.winfo_width(), c.winfo_height()
        self.start = max(0,min(self.start,self.extent()-self.span()))
        self.top = min(HIGH,max(LOW+self.rows()-1,self.top))
        total = HIGH-LOW+1
        self.vbar.set((HIGH-self.top)/total,min(1,(HIGH-self.top+self.rows())/total))
        self.hbar.set(self.start/self.extent(),(self.start+self.span())/self.extent())
        c.create_rectangle(0,0,width,RULER,fill=PAPER,outline="")
        c.create_text(KEY/2,RULER/2,text="Start",font=("Segoe UI",9,"bold"),fill=SOFT)
        for pitch in range(self.top,max(LOW-1,self.top-self.rows()-2),-1):
            y = self.y(pitch)
            dark = pitch%12 in BLACK
            c.create_rectangle(KEY,y,width,y+ROW,fill="#111623" if dark else "#191f2e",outline="")
            if pitch%12 == 0:
                c.create_line(KEY,y+ROW-1,width,y+ROW-1,fill="#394762")
            c.create_rectangle(0,y,KEY-1,y+ROW-1,fill="#273147" if dark else "#c5d0e3",outline="")
            if dark:
                c.create_rectangle(0,y,58,y+ROW-1,fill="#0b101b",outline="")
            if pitch%12==0:
                c.create_rectangle(0,y,KEY-1,y+ROW-1,fill="#91e4d7",outline="")
            c.create_text(46 if dark else KEY-13,y+ROW/2,text=name(pitch),anchor="e",
                          font=("Segoe UI",9,"bold" if pitch%12==0 else "normal"),
                          fill=LIGHT if dark else "#1c2a43")
        div = self.division
        for step in range(math.ceil(self.start*div), math.ceil((self.start+self.span())*div)):
            x = KEY+(step/div-self.start)*self.beat_px
            bar, beat = div*4, step%div==0
            major = step%bar==0
            c.create_line(x,0 if major else RULER-6 if beat else RULER,x,height,
                          fill="#424f69" if major else "#313d55" if beat else "#21293b")
            if major or (beat and self.beat_px>66):
                text = f"Takt {step//bar+1}" if major else str((step//div)%4+1)
                c.create_text(x+7,RULER/2,text=text,anchor="w",fill=INK if major else "#8493ae",
                              font=("Segoe UI",11,"bold") if major else ("Segoe UI",8))
        if self.app.region:
            a,b = self.app.region
            c.create_rectangle(max(KEY,self.x(a)),RULER-5,max(KEY,self.x(b)),RULER,fill=ACCENT,outline="")
        self.show_curve()
        moving = self.drag and self.drag[0] not in ("ruler","box")
        for n, color in self.ghosts:
            self.bar(n,width,height,ghost=color)
        for n in self.notes:
            if self.erasing and n in self.erasing:
                continue
            if not moving or n not in self.selection:
                self.bar(n,width,height,n in self.selection)
        if moving:
            for n in self.pending:
                self.bar(n,width,height,True)
        self.position(False)

    def bar(self, n, width, height, selected=False, ghost=None):
        a,b,y = max(KEY,self.x(n.start)), min(width,self.x(n.end)), self.y(n.pitch)
        if b<=a or y>=height or y<RULER:
            return
        c = self.canvas
        color = ghost if ghost else "#8ecbff" if selected else ACCENT
        if not selected and not ghost and self.track.instrument in BASSES:
            color="#b9a2ff"
        shaped = n.curve and not ghost and b-a > 6
        c.create_rectangle(a+1,y+2,max(a+3,b-1),y+ROW-2,outline=INK if selected else "",
                           fill={ACCENT:"#24574e","#b9a2ff":"#483f6b"}.get(color,"#35587a") if shaped else color)
        ink = BG
        if shaped:
            # The bright part of the tile is its volume over time.
            whole = self.x(n.end)-self.x(n.start)
            xs = [a+1+(b-a-2)*k/24 for k in range(25)]
            heights = kurve.values(n.curve,[100*(x-self.x(n.start))/whole for x in xs])
            low, tall = y+ROW-2, ROW-4
            c.create_polygon([(a+1,low)]+[(x,low-tall*v/100) for x,v in zip(xs,heights)]+[(b-1,low)],
                             fill=color,outline="")
            ink = BG if heights[min(24,round(24*16/(b-a)))] > 60 else INK
        if b-a>35 and not ghost:
            c.create_text(a+6,y+ROW/2,anchor="w",text=name(n.pitch),font=("Segoe UI",8,"bold"),fill=ink)
        if b-a>15 and not ghost:
            c.create_line(b-5,y+7,b-5,y+ROW-7,fill="#345570")
            if self.panel.winfo_manager():
                c.create_line(a+2,y+ROW-3,a+2+(b-a-4)*n.velocity/127,y+ROW-3,fill="#345570",width=2)

    def position(self, follow=True):
        app = self.app
        playing = app.transport.mode=="play"
        frame = app.transport.location() if playing else app.cursor
        self.timer.config(text=timestamp(frame).zfill(9))
        self.play.config(image=app.art.icon("stop" if playing or app.pending else "play","dark"))
        app.show_pause(self.pause)
        self.loop.config(text="Loop an" if app.loop else "Loop",
                         style=self.play.cget("style") if app.loop else self.app.loop_style)
        c = self.canvas
        if self.top is None:
            return  # Just opened: the first drawing is still to come.
        x = self.x(frame)
        if playing and follow and self.chase and not self.drag and not KEY<=x<c.winfo_width():
            self.start = max(0,int(frame/self.beat))
            self.draw()
            return
        c.delete("head")
        if playing:
            for n in self.notes:
                if n.start>frame:
                    break
                if frame<n.end and self.y(n.pitch)>=RULER:
                    y = self.y(n.pitch)
                    c.create_rectangle(1,y,KEY-1,y+ROW-1,fill=ACCENT,outline="",tags="head")
                    c.create_text(KEY-13,y+ROW/2,text=name(n.pitch),anchor="e",
                                  font=("Segoe UI",9,"bold"),fill=BG,tags="head")
            # The start point stays visible: Stop returns to it and Play starts there again.
            start = self.x(app.start_point())
            if KEY<=start<c.winfo_width():
                c.create_line(start,0,start,c.winfo_height(),fill=ACCENT,dash=(3,4),tags="head")
                c.create_polygon(start-6,1,start+6,1,start,11,fill=ACCENT,tags="head")
        if KEY<=x<c.winfo_width():
            color = INK if playing else ACCENT
            c.create_line(x,0,x,c.winfo_height(),fill=color,width=1,tags="head")
            c.create_polygon(x-6,1,x+6,1,x,9,fill=color,tags="head")
