"""Auswahl, Clipbearbeitung und horizontaler Ausschnitt der Zeitleiste."""
import math
from bisect import bisect_left, bisect_right
from dataclasses import replace
import tkinter as tk

import numpy as np

import kurve
import schnitt
from instrumente import BASSES, retime
from mischpult import RATE
from oberflaeche import ACCENT, COLORS, EDGE, FIELD, INK, LIGHT, SOFT, button

LEFT, ROW, RULER = 182, 96, 32
CLIP_INSET, HEADER_BOTTOM = 1, 21
SNAP_PIXELS = 8


def timestamp(frame):
    millis = round(frame * 1000 / RATE)
    return f"{millis//60000}:{millis//1000%60:02}.{millis%1000:03}"


class Arrangement:
    def init_arrangement(self):
        self.region = None
        self.rows = ()
        # Single parts on any tracks, marked with Ctrl: (rows, region, parts). The region then
        # spans all of them. It only counts as long as rows and region are still the same.
        self.picked = None
        self.clipboard = None
        # The rows and range last copied or pasted. Pasting again continues behind them.
        self.copied = None
        # After copying in the overview a click on notes chooses the target. "copy" or "paste".
        self.placing = None
        # The row that was chosen by its name. Pasting there keeps the original time.
        self.named = None
        self.view_start = 0
        self.view_span = None
        self.play_end = self.play_range = self.tap = None
        # The selection under the pressed mouse. Pulled up or down, it moves to another track.
        self.marked = None
        # The selection before a press with Ctrl, and the clip under the mouse.
        self.pick = None
        # While clips are dragged: the edges they lock to. The whole view keeps its scale.
        self.edges = self.edge = self.edge_job = None
        self.whole = False
        # Where the context menu was opened: (row, place in the beat) and the frame under the mouse.
        self.spot = None
        self.spot_mouse = 0
        self.drag = None
        self.clip_edges = ()
        self.row_tops = (RULER,)
        self.snap_enabled = tk.BooleanVar(master=self.root, value=True)

    def edit_commands(self, menu):
        groups = (
            (("Ausschneiden", "Strg+X", "x", lambda: self.range_edit("cut")),
             ("Kopieren", "Strg+C", "c", lambda: self.range_edit("copy")),
             ("Einfügen", "Strg+V", "v", lambda: self.range_edit("paste")),
             ("Auf neue Spur duplizieren", "Strg+D", "d", lambda: self.range_edit("duplicate")),
             ("Alles auswählen", "Strg+A", "a", self.select_all)),
            (("An Auswahlgrenzen teilen", "Strg+I", "i", lambda: self.range_edit("split")),
             ("Auf Auswahl zuschneiden", "Strg+T", "t", lambda: self.range_edit("trim")),
             ("Löschen", "Entf", None, lambda: self.range_edit("delete")),
             ("Löschen und Lücke schließen", "Strg+Alt+K", "Alt-k", lambda: self.range_edit("close"))))
        self.commands = tuple(command for group in groups for command in group)
        for group in groups:
            for title, hotkey, _, action in group:
                menu.add_command(label=title, accelerator=hotkey, command=action)
            menu.add_separator()
        menu.add_command(label="Auswahl vergrößern",accelerator="Strg+E",command=self.fit_selection)
        menu.add_checkbutton(label="An Clipgrenzen und Takt einrasten",variable=self.snap_enabled,command=self.clear_snap)

    def zoom_bar(self, parent):
        self.zoom_items = {}
        for title, action in (("−", lambda: self.zoom(2)), ("+", lambda: self.zoom(.5)),
                              ("Gesamt", self.fit_project)):
            w = self.zoom_items[title] = button(parent, title, action, FIELD, INK)
            w.configure(padding=(8,2))
            w.pack(side="left",padx=2)

    def menu_state(self):
        for title, _, key, _ in self.commands:
            enabled = bool(self.region)
            if key == "v":
                enabled = self.clipboard is not None
            elif key in ("i","a"):
                enabled = bool(self.tracks)
            self.edit_menu.entryconfigure(title,state="normal" if enabled else "disabled")
        self.edit_menu.entryconfigure("Auswahl vergrößern",state="normal" if self.region else "disabled")

    def spot_commands(self, menu):
        """The right click in a track: first what concerns this place, then the clip or the selection."""
        menu.add_heading("Stelle")
        menu.add_command(label="Hier teilen",command=self.split_here)
        menu.add_command(label="Alle Spuren hier teilen",command=lambda:self.split_here(True))
        menu.add_command(label="Alles ab hier markieren",command=self.mark_from_here)
        menu.add_command(label="Hier einfügen",accelerator="Strg+V",command=lambda:self.edit_here("paste"))
        menu.add_heading("Block")
        for title, hotkey, action in (("Ausschneiden","Strg+X","cut"),("Kopieren","Strg+C","copy"),
                                      ("Auf neue Spur duplizieren","Strg+D","duplicate"),
                                      ("Löschen","Entf","delete"),("Löschen und Lücke schließen","Strg+Alt+K","close")):
            menu.add_command(label=title,accelerator=hotkey,command=lambda a=action:self.edit_here(a))

    def spot_state(self):
        i, frame = self.spot
        marked, block = bool(self.region), self.clip_at(i,self.spot_mouse)[1]
        menu = self.spot_menu
        edge = any(frame in (c.offset,c.end) for c in self.tracks[i].clips)
        menu.entryconfigure(0,label="Stelle "+timestamp(frame)+(" · Blockgrenze" if edge else ""))
        menu.entryconfigure(5,label="Auswahl" if marked else "Block")
        for title, enabled in (("Hier teilen",self.sounds_over(i,frame)),
                               ("Alle Spuren hier teilen",any(self.sounds_over(r,frame) for r in range(len(self.tracks)))),
                               ("Alles ab hier markieren",frame < self.project_end),
                               ("Hier einfügen",self.clipboard),
                               *((title,marked or block) for title in (
                                   "Ausschneiden","Kopieren","Auf neue Spur duplizieren","Löschen","Löschen und Lücke schließen"))):
            menu.entryconfigure(title,state="normal" if enabled else "disabled")

    def sounds_over(self, row, frame):
        return any(c.offset < frame < c.end for c in self.tracks[row].clips)

    def split_here(self, everywhere=False):
        """Cut the clicked track, or all of them, at the place of the right click."""
        if not self.editable() or not self.spot:
            return
        (row, frame), self.spot = self.spot, None
        rows = [i for i in (range(len(self.tracks)) if everywhere else (row,)) if self.sounds_over(i,frame)]
        tracks = list(self.tracks)
        for i in rows:
            tracks[i] = schnitt.split(tracks[i],(frame,))
        self.change(tracks,row,location=((row,),None,frame))
        self.info(f"Bei {timestamp(frame)} geteilt"+(f" · {len(rows)} Spur{'en' if len(rows) != 1 else ''}" if everywhere else "")
                  +" · Strg+Z macht den Schritt rückgängig.")

    def mark_from_here(self):
        """Everything behind the place of the right click, on all tracks."""
        if not self.editable() or not self.spot:
            return
        frame, self.spot = self.spot[1], None
        self.choose(tuple((row,frame,self.project_end) for row in range(len(self.tracks))))
        self.draw()
        self.curve_soon()
        self.info("Alles ab hier markiert · Ziehe einen der Blöcke oben am Namen, dann wandert alles zusammen.")

    def edit_here(self, action):
        """Without a selection the clip under the right click is meant. Pasting goes to the place itself."""
        if action == "paste":
            self.rows, self.region, self.cursor, self.picked, self.named = (self.spot[0],),None,self.spot[1],None,None
        elif not self.region:
            _,clip = self.clip_at(self.spot[0],self.spot_mouse)
            if clip is None:
                return
            self.choose(((self.spot[0],clip.offset,clip.end),))
            self.draw()
        self.range_edit(action)

    def context_menu(self, event):
        if not self.editable():
            return
        x = event.x_root-self.board.winfo_rootx()
        i = self.row_at(event.y_root-self.board.winfo_rooty())
        self.board.focus_set()
        menu = self.edit_menu
        if not 0 <= i < len(self.tracks):
            menu = self.track_menu
        elif x < LEFT:
            menu = self.lane_menu
            self.selected, self.rows, self.region, self.named = i,(i,),None,i
            self.inspector()
            self.draw()
        else:
            menu = self.spot_menu
            self.spot_mouse = self.frame_at(x)
            self.spot = i,self.selection_frame(x,i)
            _,clip = self.clip_at(i,self.spot_mouse)
            only = clip is not None and self.selection() == ((i,clip.offset,clip.end),)
            if only or not self.contains(i,self.spot_mouse):
                # The playhead goes to the place, so that one sees where a cut will be.
                self.selected, self.rows, self.named, self.picked = i,(i,),None,None
                self.cursor, self.region = self.spot[1],None
                self.inspector()
                self.draw()
            # With a selection or while playing the playhead is elsewhere. This line always shows the place.
            self.clear_snap()
            pos = self.x_at(self.spot[1])
            self.board.create_line(pos,RULER-5,pos,self.row_tops[-1],fill=ACCENT,width=2,tags="snap")
        menu.tk_popup(event.x_root,event.y_root)

    def selected_rows(self):
        return self.rows or ((self.selected,) if self.selected >= 0 else ())

    def selection(self):
        """The marked parts: (row, start, end)."""
        if not self.region:
            return ()
        if self.picked and self.picked[:2] == (self.rows,self.region):
            return self.picked[2]
        return tuple((row,*self.region) for row in self.selected_rows())

    def location(self, parts, cursor=None):
        """Rows, region, start point and parts of a selection, as change() takes them."""
        rows, region = schnitt.rows_of(parts), schnitt.hull(parts)
        return rows, region, region[0] if cursor is None else cursor, (rows,region,tuple(parts))

    def choose(self, parts):
        if parts:
            self.rows, self.region, self.cursor, self.picked = self.location(parts)
        else:
            self.rows, self.region, self.picked = (self.selected,) if self.selected >= 0 else (),None,None

    def contains(self, row, frame):
        return any(r == row and lo <= frame < hi for r,lo,hi in self.selection())

    def select_all(self):
        if self.tracks and self.editable():
            self.rows, self.picked, self.spot = tuple(range(len(self.tracks))),None,None
            self.region = (0, self.duration()) if self.duration() else None
            self.cursor = 0
            self.draw()

    def range_edit(self, action):
        if not self.editable():
            return
        spot, self.spot = self.spot, None
        rows, parts = self.selected_rows(), self.selection()
        if action == "paste" and not self.clipboard:
            self.info("Markiere zuerst einen Bereich und kopiere ihn mit Strg+C.")
            return
        if action not in ("paste", "split") and not parts:
            self.info("Klicke auf einen Clipnamen oder ziehe in der Spur, um etwas zu markieren.")
            return
        tracks = list(self.tracks)
        cursor = self.region[0] if self.region else self.cursor
        message = ""
        if action in ("copy", "cut"):
            self.clipboard = schnitt.grab(tracks, parts)
            notes = next((t.notes for t in self.clipboard.lanes if t.notes), ())
            self.note_copy = tuple(n.shift(-notes[0].start) for n in notes)
            self.note_origin = (cursor, cursor+notes[0].start) if notes else None
            self.copied = parts if action == "copy" else None
            self.named = None
            if action == "copy":
                self.placing = "copy"
                self.draw()
                self.info("Kopiert · Klicke in die Zielspur und drücke Strg+V · Ein Klick auf den Spurnamen behält die Zeit bei.")
                return
        if action == "paste":
            self.fit_copy()
            behind = bool(parts) and self.copied == parts
            left, right = self.region or (self.cursor, self.cursor)
            if behind:
                left = right
            elif spot:
                rows, left = (spot[0],), self.in_time(spot[1])
                right = left
            elif self.named is not None and rows == (self.named,):
                left = right = self.clipboard.start
            elif left == right:
                left = right = self.in_time(left)
            tracks, parts = schnitt.paste(tracks, rows, left, right, self.clipboard, behind)
            cursor = schnitt.hull(parts)[0]
            self.copied, self.named = parts, None
            if rows and rows[0] not in schnitt.rows_of(parts):
                message = "Noten und Aufnahmen brauchen eigene Spuren · Unten auf einer neuen Spur eingefügt."
            elif cursor != left:
                message = "Eingefügt · Weil dort kein Platz war, in der nächsten Lücke."
        elif action == "duplicate":
            first = len(tracks)
            rows = schnitt.rows_of(parts)
            lanes = schnitt.grab(tracks, parts)
            for row, lane in zip(rows, lanes.lanes):
                copy = lane.with_clips(replace(c,offset=c.offset+lanes.start) for c in lane.clips)
                tracks.append(replace(copy,name=schnitt.copy_name(tracks,tracks[row].name),solo=False))
            parts = tuple((first+rows.index(row),lo,hi) for row,lo,hi in parts)
        elif action == "split":
            for row in rows:
                cuts = [at for r,lo,hi in parts if r == row for at in (lo,hi)] or [self.cursor]
                tracks[row] = schnitt.split(tracks[row], cuts)
        elif action == "trim":
            for row in schnitt.rows_of(parts):
                tracks[row] = tracks[row].with_clips(clip for r,lo,hi in parts if r == row
                                                     for clip in schnitt.section(tracks[row].clips,lo,hi))
        else:
            # Later clips stay where they are. Only "close" lets them move up.
            tracks = schnitt.clear(tracks, parts, action == "close")
            parts = ()
        if tuple(tracks) == self.tracks:
            self.info("An dieser Stelle gibt es nichts zu bearbeiten.")
            return
        self.placing = action if action in ("cut", "paste") else None
        location = self.location(parts,cursor) if parts else (rows,None,cursor)
        self.change(tracks, location[0][0], location=location)
        messages = dict(cut="Ausgeschnitten", paste="Eingefügt", delete="Gelöscht", close="Gelöscht und Lücke geschlossen",
                        trim="Zugeschnitten", split="Clip geteilt", duplicate="Auswahl dupliziert")
        hint = "Klicke in die Zielspur und drücke Strg+V." if action == "cut" else "Strg+Z macht den Schritt rückgängig."
        self.info(message or messages[action] + " · " + hint)
        if action in ("paste", "duplicate"):
            self.reveal_row(location[0][0])

    def fit_copy(self):
        """Notes copied before a change of the tempo fit the new one."""
        bpm = next((t.bpm for t in self.tracks if t.instrument),None)
        old = next((t.bpm for t in self.clipboard.lanes if t.instrument),None) if self.clipboard else None
        if None in (bpm,old) or bpm == old:
            return
        self.note_copy = tuple(sorted(retime(self.note_copy,old,bpm)))
        if self.note_origin:
            self.note_origin = tuple(round(at*old/bpm) for at in self.note_origin)
        self.clipboard = schnitt.at_tempo(self.clipboard,bpm)

    def in_time(self, frame):
        """Copied notes keep their place in the beat when put near a click."""
        start = self.clipboard.start
        if start is None or frame in self.clip_edges or not all(t.instrument for t in self.clipboard.lanes):
            return frame
        return start+self.on_beat(frame-start,start,self.clipboard.lanes[0].bpm)

    def on_beat(self, delta, start, bpm):
        """Round a shift to the finest step that is easy to hit: sixteenth, eighth, half bar, bar."""
        if not self.snap_enabled.get():
            return max(-start,delta)
        beat = RATE*60/bpm
        px = self.geometry()[1]*beat
        step = beat*next((part for part in (.25,.5,1,2) if part*px >= SNAP_PIXELS),4)
        return round(max(math.ceil(-start/step),round(delta/step))*step)

    def duration(self):
        return self.project_end

    def nudge(self, direction, extend):
        if not self.editable() or not self.tracks:
            return "break"
        self.named = self.spot = None
        step = max(1, round(1/self.geometry()[1]))
        if extend:
            lo,hi = self.region or (self.cursor,self.cursor)
            if direction < 0:
                lo = max(0,lo-step)
                edge = lo
            else:
                hi += step
                edge = hi
            self.region = (lo,hi) if lo<hi else None
            self.cursor = lo
        else:
            if self.region:
                self.cursor = self.region[0 if direction<0 else 1]
                self.region = None
            else:
                self.cursor = max(0,self.cursor+direction*step)
            edge = self.cursor
        if not self.view_start <= edge <= self.view_start+self.span():
            self.set_view(edge-self.span()/2,self.span())
        else:
            self.draw()
        return "break"

    def wheel_zoom(self, event):
        self.zoom(.5 if event.delta>0 else 2,event.x)
        return "break"

    def wheel_pan(self, event):
        self.scroll_time("scroll",-1 if event.delta>0 else 1,"units")
        return "break"

    def full_span(self):
        extent = max(self.duration(), self.cursor, self.region[1] if self.region else 0)
        if self.view_span is not None and (self.transport.mode=="record" or self.drag and self.drag[0]=="move"):
            # Clips can be dragged beyond the end.
            extent = max(extent,self.view_start+self.view_span*1.1)
        return max(RATE if self.duration() else 15*RATE, math.ceil(extent*1.03))

    def span(self):
        if self.view_span is None and self.drag and self.drag[0]=="range":
            return self.drag[3]
        return self.view_span or self.full_span()

    def geometry(self):
        return LEFT, max(1, self.board.winfo_width()-LEFT-2) / self.span()

    def frame_at(self, x):
        return max(0, round(self.view_start+(x-LEFT)/self.geometry()[1]))

    def x_at(self, frame):
        return LEFT+(frame-self.view_start)*self.geometry()[1]

    def snap_edge(self, x):
        if not self.snap_enabled.get() or not self.clip_edges or x < LEFT:
            return None
        frame = self.frame_at(x)
        index = bisect_left(self.clip_edges,frame)
        neighbors = self.clip_edges[max(0,index-1):index+1]
        visible = (edge for edge in neighbors if self.view_start <= edge <= self.view_start+self.span())
        nearest = min(visible,key=lambda edge:abs(self.x_at(edge)-x),default=None)
        if nearest is not None and abs(self.x_at(nearest)-x) <= SNAP_PIXELS:
            return nearest
        return None

    def selection_frame(self, x, row=-1):
        """On note tracks the beat counts, so that no marked range cuts a note at its start."""
        edge, frame = self.snap_edge(x), self.frame_at(x)
        track = self.tracks[row] if 0 <= row < len(self.tracks) else None
        if track and track.instrument and not any(edge in (c.offset,c.end) for c in track.clips):
            return self.on_beat(frame,0,track.bpm)
        return frame if edge is None else edge

    def clear_snap(self):
        self.board.delete("snap")

    def snap_guide(self, x):
        self.clear_snap()
        edge = self.snap_edge(x)
        if edge is not None:
            pos = self.x_at(edge)
            self.board.create_line(pos,RULER-5,pos,self.row_tops[-1],fill="#85decf",
                                   dash=(4,3),width=1,tags="snap")

    def set_view(self, start, span):
        self.view_span = max(16, min(round(span), max(60*RATE, self.full_span()*4)))
        self.view_start = round(max(0, min(start, self.full_span()-self.view_span)))
        self.draw()

    def zoom(self, factor, x=None):
        if x is None:
            focus = sum(self.region)/2 if self.region else self.cursor
            if not self.view_start <= focus <= self.view_start + self.span():
                focus = self.view_start+self.span()/2
        else:
            focus = self.frame_at(max(LEFT,x))
        fraction = (focus-self.view_start)/self.span()
        span = max(16, round(self.span()*factor))
        self.set_view(focus-fraction*span, span)

    def fit_project(self):
        self.view_span, self.view_start = None, 0
        self.draw()

    def fit_selection(self):
        if self.region:
            lo,hi = self.region
            self.set_view(lo, hi-lo)
        else:
            self.info("Ziehe zuerst einen Zeitbereich in der Wellenform auf.")

    def scroll_time(self, mode, amount, unit=None):
        if mode == "moveto":
            start = float(amount)*max(self.full_span(), self.span())
        else:
            start = self.view_start+int(amount)*self.span()*(.85 if unit=="pages" else .08)
        self.set_view(start, self.span())

    def range_overlay(self):
        c = self.board
        c.delete("selection")
        self.curve_soon()
        if not self.region:
            self.range_label.config(text="")
            return
        lo,hi = self.region
        value = (f"{lo} – {hi} smp" if hi-lo<RATE*.001 else timestamp(lo)+" – "+timestamp(hi))
        self.range_label.config(text=value+"   ·   "+timestamp(hi-lo))
        for i, lo, hi in self.selection():
            x1,x2 = max(LEFT,self.x_at(lo)), min(c.winfo_width(),self.x_at(hi))
            if x2 <= x1:
                continue
            y = self.row_tops[i]
            top, bottom = y+CLIP_INSET, self.row_tops[i+1]-CLIP_INSET
            c.create_rectangle(x1,top,x2,bottom,fill="#273848",outline="",tags="selection")
            for clip in self.tracks[i].clips:
                a,b = max(x1,self.x_at(clip.offset)), min(x2,self.x_at(clip.end))
                if b <= a:
                    continue
                c.create_rectangle(a,top,b,bottom,fill="#385c83",outline="",tags="selection")
                c.create_rectangle(a,top,b,y+HEADER_BOTTOM,fill="#2465ab",outline="",tags="selection")
        # Keep names and sample traces in front during both dragging and repainting.
        c.tag_raise("clip_detail")

    def draw_notes(self, track, y, bottom, color):
        """An empty note track invites drawing. Filled ones show note clips like audio clips."""
        c = self.board
        if track.mute:
            color = "#858d96"
        c.create_text(LEFT+12,y+11,text="Noten einzeichnen  ›",anchor="w",fill=color,
                      font=("Segoe UI",9,"bold"),tags="clip_detail")
        c.create_text(LEFT+15,(y+HEADER_BOTTOM+bottom)/2,anchor="w",fill=SOFT,font=("Segoe UI",10),
                      text="Klicke hier und drücke Strg+V" if self.placing else "Klick öffnet die Piano-Roll")

    def draw_clip_notes(self, clip, y, bottom, a, b, color, pitches):
        c = self.board
        low, high = pitches
        centre = (y+HEADER_BOTTOM+bottom)/2
        scale = (bottom-y-HEADER_BOTTOM-16)/max(12,high-low)
        px = self.geometry()[1]
        origin = LEFT+(clip.offset-clip.start-self.view_start)*px
        # Read the clip's score directly. Notes of one pitch that are only a few pixels
        # wide join into one bar, so a long bass line stays quick to draw when zoomed out.
        runs = {}
        for n in clip.asset.score:
            s, e = max(n.start,clip.start), min(n.end,clip.stop)
            na, nb = max(a,origin+s*px), min(b,origin+e*px)
            if s >= e or nb <= na:
                continue
            row = runs.setdefault(n.pitch,[])
            if row and nb-na < 4 and na <= row[-1][1]+1:
                row[-1][1] = max(row[-1][1],nb)
            else:
                row.append([na,nb])
        # One polygon holds many notes: it goes down to the base line and back between them,
        # which covers no area. Overlapping notes would cancel out, so neighbouring rows
        # that lie closer than a note is high go into different polygons.
        layers = max(1,math.ceil(4.5/scale))
        shapes = {}
        for pitch in sorted(runs):
            mid = centre+((low+high)/2-pitch)*scale
            line = shapes.setdefault(pitch%layers,[a,bottom])
            for na, nb in runs[pitch]:
                nb = max(na+2,nb-1)
                line += (na,bottom,na,mid-2,nb,mid-2,nb,mid+2,na,mid+2,na,bottom)
        for line in shapes.values():
            c.create_polygon(line,fill=color,outline="",tags=("clip_detail","note"))

    def draw_clip(self, clip, t, y, bottom, selected, pitches=None):
        c = self.board
        start = max(clip.offset, self.view_start)
        end = min(clip.end, self.view_start+self.span())
        if end <= start:
            return
        a,b = self.x_at(start), self.x_at(end)
        colors = {"Beat":"#19344f","Gesang":"#432f31","Keyboard":"#153c3b","Melodievorlage":"#322a4d"}
        bass = t.instrument in BASSES
        color = "#858d96" if t.mute else "#b9a2ff" if bass else COLORS[t.role]
        fill = "#30353b" if t.mute else "#2a2546" if bass else colors[t.role]
        c.create_rectangle(a,y+CLIP_INSET,max(a+1,b-1),bottom,fill=fill,outline="")
        c.create_rectangle(a,y+CLIP_INSET,max(a+1,b-1),y+HEADER_BOTTOM,
                           fill="#664139" if selected and t.role=="Gesang" else FIELD if selected else fill,outline="")
        c.create_line(a,y+CLIP_INSET,b-1,y+CLIP_INSET,fill=color)
        if b-a>24:
            c.create_line(a,y+CLIP_INSET,a,bottom,fill=color if selected else EDGE)
        if b-a>35:
            c.create_text(a+6,y+(CLIP_INSET+HEADER_BOTTOM)/2,text=(clip.name or t.name)[:max(1,int((b-a-12)/8))],anchor="w",fill=LIGHT,font=("Segoe UI",8,"bold"),tags="clip_detail")
        if t.instrument:
            self.draw_clip_notes(clip,y,bottom,a,b,color,pitches)
            if clip.curve and b-a>6:
                # The volume curve as a line from silent at the bottom to full at the top.
                xs = np.linspace(a,b-1,max(2,min(120,int((b-a)/4))))
                at = np.interp(xs,(a,b),((start-clip.offset),(end-clip.offset)))/(clip.end-clip.offset)
                low, high = bottom-3, y+HEADER_BOTTOM+3
                ys = low-(low-high)*kurve.values(clip.curve,100*at)/100
                c.create_line(np.column_stack((xs,ys)).ravel().tolist(),fill=LIGHT,width=2,tags="clip_detail")
            return
        source = clip.start + start-clip.offset
        length = end-start
        n = max(1,min(length, math.ceil(b-a)))
        bounds = np.linspace(source,source+length,n+1,dtype=np.int64)
        # The waveform shows the volume curve, as you will hear it.
        def louder(at):
            return kurve.level(clip.curve,(at-clip.start)/(clip.stop-clip.start))[:,None]
        wave_top = y+HEADER_BOTTOM
        band = (bottom-wave_top)/t.channels
        mids = [wave_top+(i+.5)*band for i in range(t.channels)]
        if t.channels==2:
            c.create_line(a,wave_top+band,b,wave_top+band,fill=EDGE,tags="clip_detail")
        if length <= n*2:
            # At sample zoom show the actual signed waveform (both channels if stereo).
            samples = clip.asset.samples[source:source+length]
            if clip.curve:
                samples = samples*louder(np.arange(source,source+length))
            xs = np.linspace(a,b,len(samples),endpoint=False)
            for i,mid in enumerate(mids):
                channel = samples[:,min(i,samples.shape[1]-1)]
                points = np.column_stack((xs,mid-np.clip(channel,-1,1)*(band/2-1)))
                if len(points)>1:
                    c.create_line(points.ravel().tolist(),fill=color,tags="clip_detail")
                else:
                    c.create_oval(a-1,points[0][1]-1,a+1,points[0][1]+1,fill=color,outline="",tags="clip_detail")
            return
        if length/n >= 512:
            first = bounds[:-1]//512
            last = (bounds[1:]-1)//512
            peaks = clip.asset.peaks
            amp = np.maximum.reduceat(peaks[first[0]:last[-1]+1],first-first[0],axis=0)
            amp = np.maximum(amp,peaks[last])
        else:
            samples = clip.asset.samples[source:source+length]
            amp = np.maximum.reduceat(np.abs(samples),bounds[:-1]-source,axis=0)
        if clip.curve:
            amp = amp*louder((bounds[:-1]+bounds[1:])/2)
        xs = np.linspace(a,b,n)
        for i,mid in enumerate(mids):
            channel = amp[:,min(i,amp.shape[1]-1)]
            heights = np.clip(channel**.54,0,1)*(band/2-1)
            if n>1:
                points = np.column_stack((np.concatenate((xs,xs[::-1])), np.concatenate((mid-heights,mid+heights[::-1]))))
                c.create_polygon(points.ravel().tolist(),fill=color,outline="",tags="clip_detail")
            c.create_line(a,mid,b,mid,fill=color,tags="clip_detail")

    def reveal_row(self, row):
        c = self.board
        height = max(c.winfo_height(),self.row_tops[-1]+4)
        top, bottom = self.row_tops[row], self.row_tops[row+1]+4
        if bottom > c.canvasy(c.winfo_height()):
            c.yview_moveto((bottom-c.winfo_height())/height)
        elif top < c.canvasy(0):
            c.yview_moveto(top/height)

    def row_at(self, y):
        return bisect_right(self.row_tops,self.board.canvasy(y))-1

    def draw_recording(self, row, frame):
        transport = self.transport
        a = max(LEFT,self.x_at(transport.record_start))
        b = min(self.board.winfo_width(),self.x_at(frame))
        if b<=a:
            return
        top,bottom = self.row_tops[row]+HEADER_BOTTOM,self.row_tops[row+1]-CLIP_INSET
        self.board.create_rectangle(a,top,b,bottom,fill="#482e33",outline="",tags="cursor")
        # Show at most one captured block per screen pixel during a long take.
        peaks = transport.preview
        lo = max(0,bisect_left(peaks,(self.view_start,))-1)
        hi = bisect_right(peaks,(self.view_start+self.span()+1,))
        stride = max(1,math.ceil((hi-lo)/max(1,b-a)))
        visible = peaks[lo:hi:stride]
        if visible:
            channels = self.tracks[row].channels
            band = (bottom-top)/channels
            xs = np.clip([self.x_at(pos) for pos,_ in visible]+[b],a,b)
            for ch in range(channels):
                mid = top+(ch+.5)*band
                amp = np.array([v[ch] for _,v in visible]+[visible[-1][1][ch]])
                heights = np.clip(amp**.54,0,1)*(band/2-1)
                self.board.create_polygon(list(zip(xs,mid-heights))+list(zip(xs[::-1],mid+heights[::-1])),
                                          fill="#ffaba8",outline="",tags="cursor")
        self.board.create_line(a,bottom,b,bottom,fill="#f37873",width=2,tags="cursor")

    def clip_at(self, row, frame):
        return next(((j, clip) for j,clip in enumerate(self.tracks[row].clips)
                     if clip.offset <= frame < clip.end), (None,None))

    def press(self, event):
        if not self.editable():
            return
        self.board.focus_set()
        self.drag = self.tap = self.named = self.marked = self.pick = self.spot = self.edges = None
        self.grab = event.x, event.y
        i = self.row_at(event.y)
        frame = self.frame_at(event.x)
        if i < 0:
            if event.x >= LEFT:
                self.seek(self.selection_frame(event.x))
            return
        if i >= len(self.tracks):
            # Below the last track: set the playhead and leave every track unselected,
            # so recording and pasting create a new one here.
            self.selected, self.rows = -1,()
            self.seek(self.selection_frame(event.x) if event.x >= LEFT else self.cursor)
            self.inspector_soon()
            self.draw()
            return
        old_rows = self.selected_rows()
        old = self.selected
        before = self.selection()
        self.selected = i
        t = self.tracks[i]
        dy = self.board.canvasy(event.y)-self.row_tops[i]
        if self.opens_label(i, event.x, dy) and not event.state & 1:
            self.open_roll(i,clicked=True)
            return
        if event.x < LEFT:
            if event.state & 1 and old >= 0:
                self.rows = tuple(range(min(old,i),max(old,i)+1))
            else:
                self.rows = (i,)
            if 57 <= dy <= 78:
                if 12 <= event.x <= 67:
                    if t.role == "Melodievorlage":
                        self.edit(monitor_guide=not t.monitor_guide)
                    else:
                        self.edit(mute=not t.mute)
                    return
                if 77 <= event.x <= 132:
                    if t.role == "Melodievorlage":
                        self.edit(mute=not t.mute)
                    else:
                        self.edit(solo=not t.solo)
                    return
            if event.state & 4 and not event.state & 1 and t.clips:
                # Ctrl adds all clips of the track or takes them out.
                self.rows = old_rows
                self.pick = before, tuple((i,clip.offset,clip.end) for clip in t.clips)
                self.drag = ("move", i, None, self.view_start)
                if old != i:
                    self.inspector_soon()
                return
            clips = [clip for row in self.rows for clip in self.tracks[row].clips]
            self.region = self.picked = None
            if len(self.rows) == 1:
                self.named = i
                if self.placing:
                    self.info(f"„{t.name}“ gewählt · Strg+V fügt an der ursprünglichen Zeit ein.")
            if clips:
                self.cursor = min(clip.offset for clip in clips)
                self.region = (self.cursor, max(clip.end for clip in clips))
                self.drag = ("move", i, None, self.view_start)
        elif event.state & 4 and not event.state & 1:
            # Ctrl adds a clip to the selection or takes it out, on release. Dragging the name
            # copies, dragging anywhere else adds a range.
            _,clip = self.clip_at(i, frame)
            self.pick = before, ((i,clip.offset,clip.end),) if clip else ()
            self.drag = (("move", i, None, self.view_start) if clip and CLIP_INSET <= dy < HEADER_BOTTOM else
                         ("range", i, self.selection_frame(event.x,i), self.span()))
            if old != i:
                self.inspector_soon()
            return
        else:
            inside = self.contains(i, frame) and not event.state & 1
            if inside:
                self.marked = before
            _,clip = self.clip_at(i, frame)
            if clip and CLIP_INSET <= dy < HEADER_BOTTOM and not event.state & 1:
                # What is marked can be dragged together. A plain click marks only this clip.
                part = (i,clip.offset,clip.end)
                several = inside and before != (part,)
                if not several:
                    self.mark_clip(*part)
                self.drag = ("move", i, part if several else None, self.view_start)
                self.info("Clip markiert · Ziehen verschiebt ihn, auch auf eine andere Spur · Strg+Klick markiert weitere."
                          if not self.placing else "Clip markiert · Strg+V ersetzt ihn · Klicke daneben, um dort einzufügen.")
            elif self.opens_roll(i, frame) and not event.state & 1:
                # A plain click opens the notes on release. Dragging marks a range as on any track.
                self.drag = ("range", i, self.selection_frame(event.x,i), self.span())
                self.tap = (event.x, event.y, frame)
            else:
                frame = self.selection_frame(event.x,i)
                anchor = frame
                anchor_row = i
                if event.state & 1:
                    if self.region:
                        lo,hi = self.region
                        anchor = hi if abs(frame-lo) <= abs(frame-hi) else lo
                    else:
                        anchor = self.cursor
                    anchor_row = old if old >= 0 else i
                self.drag = ("range", anchor_row, anchor, self.span())
                self.update_range(anchor_row, i, anchor, frame)
                if self.placing and t.instrument and not event.state & 1:
                    self.info("Zielstelle gewählt · Strg+V fügt hier ein · Doppelklick öffnet die Noten.")
        if old != i:
            self.inspector_soon()
        if old_rows != self.selected_rows():
            self.draw()
        else:
            self.range_overlay()
            self.mark_cursor()
        if self.drag and self.drag[0]=="range" and not self.tap and not t.instrument:
            self.snap_guide(event.x)

    def opens_roll(self, row, frame):
        """Notes open with one click. Empty places next to them set the start point.

        After copying, a click chooses the place to paste instead. Just pasted notes open.
        """
        t = self.tracks[row]
        if not t.instrument or t.clips and self.clip_at(row,frame)[1] is None:
            return False
        return not self.placing or self.placing == "paste" and self.contains(row,frame)

    def opens_label(self, row, x, dy):
        """The words on an empty note track always open it."""
        t = self.tracks[row]
        return bool(t.instrument) and not t.clips and LEFT <= x < LEFT+150 and dy < HEADER_BOTTOM

    def mark_clip(self, row, start, end):
        self.rows, self.region, self.cursor, self.picked = (row,), (start,end), start, None

    def update_range(self, row1, row2, start, end):
        self.rows = tuple(range(min(row1,row2), max(row1,row2)+1))
        self.region = tuple(sorted((start,end))) if start!=end else None
        self.cursor = min(start,end)
        self.picked = None

    def move(self, event):
        if not self.drag:
            return
        far = max(abs(event.x-self.grab[0]),abs(event.y-self.grab[1])) >= 4
        if (self.pick or self.marked and self.drag[0] == "range") and not far:
            return
        if self.pick and self.drag[0] == "move":
            before, parts = self.pick
            self.pick = None
            if not all(schnitt.holds(before,part) for part in parts):
                self.choose(parts)
        elif self.marked and self.drag[0] == "range":
            if abs(event.y-self.grab[1]) > abs(event.x-self.grab[0]):
                self.choose(self.marked)
                self.tap = None
                self.drag = ("move", self.drag[1], None, self.view_start)
                self.range_overlay()
            self.marked = None
        if self.tap:
            if max(abs(event.x-self.tap[0]),abs(event.y-self.tap[1])) < 4:
                return
            self.tap = None
        kind, i, anchor, _ = self.drag
        width = self.board.winfo_width()
        if kind == "move":
            if self.edges is None:
                self.lift()
            if event.y > self.board.winfo_height()-6 or event.y < 6:
                # At the edge the tracks scroll along.
                self.board.yview_scroll(1 if event.y > 6 else -1,"units")
        if event.x >= width-1 or event.x < LEFT <= self.grab[0]:
            # The view moves along steadily, also while the mouse rests there.
            self.edge = event
            if self.edge_job is None:
                self.edge_job = self.root.after(40,self.go_on)
        elif self.edge_job is not None:
            self.root.after_cancel(self.edge_job)
            self.edge_job = None
        if kind == "move":
            self.show_drop(event)
            return
        x = max(LEFT,min(width-1,event.x))
        row = max(0,min(self.row_at(event.y),len(self.tracks)-1))
        self.update_range(i,row,anchor,self.selection_frame(x,i))
        if self.pick:
            self.choose(schnitt.add(self.pick[0],self.selection()))
        self.range_overlay()
        self.mark_cursor()
        if not self.tracks[i].instrument:
            self.snap_guide(x)

    def go_on(self):
        self.root.after_cancel(self.edge_job)
        self.edge_job = None
        if self.drag:
            self.set_view(self.view_start+(-1 if self.edge.x < LEFT else 1)*self.span()*.016,self.span())
            self.move(self.edge)

    def lift(self):
        """Clips begin to move. In the whole view the scale stays until they are dropped."""
        rest = schnitt.clear(self.tracks,self.selection())
        self.edges = tuple(sorted({edge for t in rest for clip in t.clips for edge in (clip.offset,clip.end)}))
        if self.view_span is None:
            self.view_span, self.whole = self.span(), True

    def let_go(self):
        """The mouse is done, whether something has moved or not."""
        self.drag = self.pick = self.marked = self.edges = None
        if self.edge_job is not None:
            self.root.after_cancel(self.edge_job)
            self.edge_job = None
        self.board.delete("move")
        if self.whole:
            self.whole = False
            self.fit_project()

    def dropped(self, event):
        """Where the dragged clips are heading: (start, rows down, copy)."""
        _, i, _, view = self.drag
        lo, hi = self.region
        rows = self.selected_rows()
        px = self.geometry()[1]
        down = max(-rows[0], max(0,min(self.row_at(event.y),len(self.tracks)))-i)
        copy = bool(event.state & 4)
        x = event.x if self.grab[0] < LEFT else max(LEFT,min(self.board.winfo_width()-1,event.x))
        delta = round((x-self.grab[0])/px+self.view_start-view)
        if self.snap_enabled.get():
            if down and abs(delta)*px <= SNAP_PIXELS:
                # Straight up or down keeps the time.
                return lo, down, copy
            notes = next((self.tracks[row] for row in rows if self.tracks[row].instrument),None)
            if notes:
                return lo+self.on_beat(delta,lo,notes.bpm), down, copy
            at = lo+delta
            near = min((edge-side for edge in self.edges or () for side in (0,hi-lo)),key=lambda a:abs(a-at),default=at)
            if near >= 0 and abs(near-at)*px <= SNAP_PIXELS:
                return near, down, copy
        return max(0,lo+delta), down, copy

    def show_drop(self, event):
        at, down, copy = self.dropped(event)
        c, count = self.board, len(self.tracks)
        c.delete("move")
        parts = self.selection()
        try:
            _, places = schnitt.move(self.tracks,parts,at,down,copy)
        except ValueError as exc:
            self.info(str(exc))
            return
        for row, lo, hi in places:
            # Rows behind the last track become new ones.
            top = self.row_tops[row] if row <= count else self.row_tops[-1]+(row-count)*ROW
            bottom = self.row_tops[row+1] if row < count else top+ROW
            a, b = max(LEFT,self.x_at(lo)), min(c.winfo_width(),self.x_at(hi))
            if b > a:
                c.create_rectangle(a,top+CLIP_INSET,b,bottom-CLIP_INSET,outline=ACCENT,width=2,dash=(4,3),tags="move")
            if self.x_at(lo) >= LEFT:
                c.create_line(a,top,a,bottom,fill=ACCENT,width=2,tags="move")
        row = self.drag[1]+down
        place = "" if not down else "Neue Spur  ·  " if row >= count else f"„{self.tracks[row].name}“  ·  "
        self.info(f"{'Kopie' if copy else 'Verschieben'}  ·  {place}Beginn  {timestamp(schnitt.hull(places)[0])}"
                  + ("" if copy else "  ·  Strg halten kopiert"))

    def release(self, event):
        if not self.drag:
            return
        kind, i, part, _ = self.drag
        if self.tap:
            frame, self.tap = self.tap[2], None
            self.open_roll(i,frame,True)
            return
        x, y = self.grab
        if self.pick and max(abs(event.x-x),abs(event.y-y)) < 4:
            before, parts = self.pick
            self.let_go()
            if parts:
                if all(schnitt.holds(before,part) for part in parts):
                    for part in parts:
                        before = schnitt.remove(before,part)
                    self.choose(before)
                else:
                    self.choose(schnitt.add(before,parts))
                count = len(self.selection())
                self.info(f"{count} {'Teil' if count == 1 else 'Teile'} markiert · Am Namen ziehen verschiebt alles zusammen · Strg+C kopiert, Entf löscht."
                          if count else "Nichts mehr markiert.")
            self.draw()
        elif kind == "range":
            self.move(event)
            old_span = self.span()
            self.let_go()
            if self.transport.mode == "play" and not self.region and not self.placing:
                self.info("Startpunkt gesetzt · P oder Leertaste setzt an der pausierten Stelle fort · Stopp springt hierher."
                          if self.paused else "Startpunkt gesetzt · Die Wiedergabe läuft weiter · Ein Klick oben in die Zeitleiste springt direkt dorthin.")
            if self.span() != old_span:
                self.draw()
        else:
            if abs(event.x-x) >= 3 or abs(event.y-y) >= 6 and self.row_at(event.y) != i:
                self.drop_clips(event)
            elif part:
                self.mark_clip(*part)
                self.draw()
            self.let_go()

    def drop_clips(self, event):
        if self.pick:
            self.move(event)
        if self.edges is None:
            self.lift()
        parts = self.selection()
        at, down, copy = self.dropped(event)
        if (at,down) == (self.region[0],0):
            return
        try:
            tracks, places = schnitt.move(self.tracks,parts,at,down,copy)
        except ValueError as exc:
            self.info(str(exc))
            return
        if places == parts:
            return
        self.placing = None
        location = self.location(places)
        self.change(tracks,location[0][0],location=location)
        self.info(("Kopiert" if copy else "Verschoben")+" · Strg+Z macht den Schritt rückgängig.")

    def double_click(self, event):
        if not self.editable():
            return
        if event.state & 4:
            # Two quick clicks with Ctrl are two clicks.
            self.press(event)
            return
        self.let_go()
        i = self.row_at(event.y)
        if not 0 <= i < len(self.tracks):
            return
        if event.x < LEFT:
            if self.board.canvasy(event.y)-self.row_tops[i] < 42:
                self.selected = i
                self.rename()
            return
        if self.tracks[i].instrument:
            self.open_roll(i,self.frame_at(event.x))
            return
        _,clip = self.clip_at(i,self.frame_at(event.x))
        if clip:
            self.selected = i
            self.mark_clip(i,clip.offset,clip.end)
            self.inspector_soon()
            self.draw()

    def pointer(self, event):
        i = self.row_at(event.y)
        cursor = "hand2" if i < 0 and event.x >= LEFT else ""
        if 0 <= i < len(self.tracks) and event.x >= LEFT:
            dy = self.board.canvasy(event.y)-self.row_tops[i]
            title = CLIP_INSET <= dy < HEADER_BOTTOM
            frame = self.frame_at(event.x)
            _,clip = self.clip_at(i,frame)
            cursor = ("fleur" if clip and title else
                      "hand2" if self.opens_label(i,event.x,dy) or self.opens_roll(i,frame) else "xterm")
        if (cursor=="xterm" and not self.tracks[i].instrument or i<0 and event.x>=LEFT) and not self.transport.mode:
            self.snap_guide(event.x)
        else:
            self.clear_snap()
        self.board.configure(cursor=cursor)
