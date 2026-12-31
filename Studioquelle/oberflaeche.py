"""Gemeinsames Erscheinungsbild für Studio, Spurkanal und Aufnahmefenster."""
from pathlib import Path
import math
import sys
import time
import tkinter as tk
from tkinter import font, ttk

import kurve

BG, PAPER, INK, SOFT = "#10131c", "#191e2b", "#f0f4fc", "#a4b1ca"
DARK, GRID, LIGHT, ACCENT = "#111621", "#232b3e", "#d4dff2", "#62e2c2"
SUB, FIELD, EDGE = "#161b28", "#293247", "#30394e"
COLORS = {"Beat":"#78bbff","Gesang":"#ffad88","Keyboard":"#61dfc1","Melodievorlage":"#b9a2ff"}
ROLE_ICON = {"Beat":"beat","Gesang":"mic","Keyboard":"keys","Melodievorlage":"guide"}
SYMBOLS = "wave new open save export plus down undo redo play pause stop record back mic keys guide beat sliders more volume compare check arrow".split()


def welcome_wave(root):
    """Render the start screen's ribbon once, using subpixel coverage for the fine lines."""
    import numpy as np
    w,h = 580,130
    canvas=np.empty((h,w,3),float)
    canvas[:]=[int(DARK[i:i+2],16) for i in (1,3,5)]
    u=np.linspace(-1,1,w)
    x=np.arange(w)
    for phase in np.linspace(0,1,25):
        wave=np.sin(10*u+phase*3.4)+.43*np.sin(21*u-phase*3.2)
        y=h/2+(1-abs(u))**1.7*(39*wave+20*(phase-.5))
        color=np.array((94+70*phase,235-91*phase,199+56*phase))
        for offset in (-1,0,1):
            row=np.rint(y).astype(int)+offset
            opacity=(.88*np.maximum(0,1.12-abs(row-y))*(1-u**4))[:,None]
            canvas[row,x]+=opacity*(color-canvas[row,x])
    pixels=f"P6 {w} {h} 255\n".encode()+canvas.astype("uint8").tobytes()
    return tk.PhotoImage(master=root,data=pixels,format="PPM")


class Artwork:
    def __init__(self,root):
        folder=Path(__file__).parent/"medien"
        atlas=tk.PhotoImage(master=root,file=folder/"symbole.png")
        self.symbols={}
        self.wave=welcome_wave(root)
        for i,name in enumerate(SYMBOLS):
            for row,tone in enumerate(("light","muted","dark","accent","disabled")):
                icon=tk.PhotoImage(master=root,width=20,height=20)
                root.tk.call(icon,"copy",atlas,"-from",20*i,20*row,20*i+20,20*row+20)
                self.symbols[name,tone]=icon

    def icon(self,name,tone="light"):
        return self.symbols[name,tone]


def style(root):
    theme=ttk.Style(root)
    theme.theme_use("clam")
    theme.configure("TCombobox",fieldbackground=FIELD,background=FIELD,foreground=INK,
                    arrowcolor=SOFT,bordercolor=EDGE,lightcolor=EDGE,darkcolor=EDGE,padding=(7,4))
    theme.map("TCombobox",fieldbackground=[("readonly",FIELD)],foreground=[("readonly",INK)],
              selectbackground=[("readonly",FIELD)],selectforeground=[("readonly",INK)])
    for orient in ("Horizontal","Vertical"):
        name = orient+".TScrollbar"
        theme.configure(name,background="#414e67",troughcolor=BG,bordercolor=BG,
                        lightcolor=FIELD,darkcolor=FIELD,arrowsize=10,gripcount=0)
        theme.layout(name, [(name+".trough", {"sticky":"nswe","children":[
            (name+".thumb",{"expand":True,"sticky":"nswe"})]})])
        theme.map(name,background=[("active","#61738d")])
    root.option_add("*TCombobox*Listbox.font",("Segoe UI",10))
    root.option_add("*TCombobox*Listbox.background",PAPER)
    root.option_add("*TCombobox*Listbox.foreground",INK)
    root.option_add("*TCombobox*Listbox.selectBackground","#21645c")
    root.option_add("*TCombobox*Listbox.selectForeground",INK)
    if sys.platform=="win32":
        # Windows paints disabled menu entries with a light embossed edge.
        # Use the system surface and selection colors together for native menus.
        root.option_add("*Menu.background","SystemWindow")
        root.option_add("*Menu.foreground","SystemWindowText")
        menu_font = font.nametofont("TkMenuFont",root=root)
        if 0 < menu_font.cget("size") < 11:
            menu_font.configure(size=11)
        root.option_add("*Menu.font","TkMenuFont")
        root.after_idle(lambda:dark_titlebar(root))
    else:
        root.option_add("*Menu.background",PAPER)
        root.option_add("*Menu.foreground",INK)
        root.option_add("*Menu.activeBackground",FIELD)
        root.option_add("*Menu.activeForeground",INK)
        root.option_add("*Menu.font",("Segoe UI",10))


def work_area(widget, x, y):
    """Left, top, right and bottom of the monitor at a point, without the taskbar.

    Monitors left of or above the main one have negative coordinates. Tk only knows the main one.
    """
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class Info(ctypes.Structure):
            _fields_ = [("size",wintypes.DWORD),("monitor",wintypes.RECT),("work",wintypes.RECT),("flags",wintypes.DWORD)]
        user = ctypes.WinDLL("user32")
        user.MonitorFromPoint.argtypes, user.MonitorFromPoint.restype = (wintypes.POINT,wintypes.DWORD), wintypes.HMONITOR
        user.GetMonitorInfoW.argtypes = (wintypes.HMONITOR,ctypes.POINTER(Info))
        info = Info(size=ctypes.sizeof(Info))
        nearest = 2
        if user.GetMonitorInfoW(user.MonitorFromPoint(wintypes.POINT(int(x),int(y)),nearest),ctypes.byref(info)):
            return info.work.left, info.work.top, info.work.right, info.work.bottom
    return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


class Dropdown(tk.Menu):
    """Use Tk's command/shortcut model and draw the same menu on every platform."""
    def __init__(self, anchor, prepare=None):
        super().__init__(anchor, tearoff=False)
        self.prepare = prepare
        self.popup = None
        self.headings = set()
        if isinstance(anchor, ttk.Button):
            anchor.configure(command=self.open)
            anchor.bind("<Down>", lambda _: self.open())

    def add_heading(self, text):
        self.add_command(label=text, state="disabled")
        self.headings.add(self.index("end"))

    def open(self, anchor=None):
        w = anchor or self.master
        self.tk_popup(w.winfo_rootx(), w.winfo_rooty()+w.winfo_height()+5)

    def tk_popup(self, x, y):
        if self.prepare:
            self.prepare()
        if self.popup:
            self.dismiss()
        win = self.popup = tk.Toplevel(self.master, bg=EDGE, padx=1, pady=1)
        win.withdraw()
        win.overrideredirect(True)
        win.transient(self.master.winfo_toplevel())
        panel = tk.Frame(win, bg=PAPER, padx=5, pady=5)
        panel.pack()
        self.rows = {}
        self.current = None
        for i in range(self.index("end")+1):
            if self.type(i) == "separator":
                tk.Frame(panel, bg=EDGE, height=1).pack(fill="x", padx=8, pady=4)
                continue
            if i in self.headings:
                label(panel, self.entrycget(i,"label"), 9, SOFT, True).pack(anchor="w", padx=10, pady=(8 if i else 3,2))
                continue
            enabled = self.entrycget(i, "state") != "disabled"
            row = tk.Frame(panel, bg=PAPER, padx=10, pady=5, cursor="hand2" if enabled else "")
            row.pack(fill="x")
            text = self.entrycget(i,"label").strip()
            if self.type(i) == "checkbutton" and self.getvar(self.entrycget(i,"variable")):
                text = "✓  " + text
            icon = self.entrycget(i,"image")
            if icon:
                tk.Label(row, image=icon, bg=PAPER, bd=0).pack(side="left", padx=(0,8))
            label(row, text, 10, INK if enabled else "#73819d").pack(side="left")
            shortcut = self.entrycget(i,"accelerator")
            if shortcut:
                label(row, shortcut, 9, SOFT if enabled else "#73819d").pack(side="right", padx=(32,0))
            if enabled:
                self.rows[i] = row
            for w in [row, *row.winfo_children()]:
                w.bind("<Enter>", lambda _, n=i: self.highlight(n))
                w.bind("<Button-1>", lambda _, n=i: self.choose(n))
        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        left, top, right, bottom = work_area(win, x, y)
        x = max(left, min(x, right-width-6))
        y = max(top, min(y, bottom-height-8))
        win.geometry(f"+{x}+{y}")
        win.bind("<ButtonPress>", self.outside)
        win.bind("<Escape>", lambda _: self.dismiss())
        win.bind("<FocusOut>", lambda _: self.dismiss())
        win.bind("<Down>", lambda _: self.step(1))
        win.bind("<Up>", lambda _: self.step(-1))
        win.bind("<Return>", lambda _: self.choose(self.current))
        win.bind("<space>", lambda _: self.choose(self.current))
        win.deiconify()
        win.grab_set()
        win.focus_set()

    def outside(self, event):
        w = self.popup
        if w and not (0 <= event.x_root-w.winfo_rootx() < w.winfo_width() and
                      0 <= event.y_root-w.winfo_rooty() < w.winfo_height()):
            self.dismiss()

    def step(self, delta):
        if self.rows:
            ids = list(self.rows)
            pos = ids.index(self.current) if self.current in ids else (-1 if delta > 0 else 0)
            self.highlight(ids[(pos+delta) % len(ids)])

    def highlight(self, index):
        for i in (self.current, index):
            if i in self.rows:
                row = self.rows[i]
                for w in [row, *row.winfo_children()]:
                    w.config(bg=FIELD if i == index else PAPER)
        self.current = index

    def choose(self, index):
        if index in self.rows:
            self.dismiss()
            self.invoke(index)
        return "break"

    def dismiss(self):
        if self.popup:
            win, self.popup = self.popup, None
            self.rows = {}
            win.grab_release()
            # Hand the keyboard back first. Once the window that holds it is destroyed,
            # Tk no longer knows that the program has it, and every key is lost.
            self.master.focus_set()
            win.destroy()


class Compare(tk.Frame):
    """Blend between the original and the processed mix, for playback and for the export."""
    def __init__(self, parent, transport):
        super().__init__(parent, bg=BG)
        self.transport = transport
        self.left = label(self, "Original", 9, SOFT)
        self.right = label(self, "Auto-Tune", 9, ACCENT, True)
        self.rail = tk.Canvas(self, width=76, height=24, bg=BG, highlightthickness=1,
                              highlightbackground=BG, highlightcolor=SOFT, takefocus=True, cursor="hand2")
        for w in (self.left, self.rail, self.right):
            w.pack(side="left", padx=3)
        for w, value in ((self.left, 0), (self.right, 1)):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _, v=value: self.set(v))
        for event in ("<Button-1>", "<B1-Motion>"):
            self.rail.bind(event, lambda e: self.set((e.x-8)/60))
        self.rail.bind("<Left>", lambda _: self.set(transport.blend-.1))
        self.rail.bind("<Right>", lambda _: self.set(transport.blend+.1))
        self.set(1)

    def set(self, value):
        value = self.transport.blend = round(min(1, max(0, value)), 3)
        self.left.configure(fg=ACCENT if value < 1 else SOFT)
        self.right.configure(fg=ACCENT if value > 0 else SOFT)
        c = self.rail
        c.delete("all")
        x = 8+value*60
        c.create_line(8,12,68,12,fill=FIELD,width=5,capstyle="round")
        c.create_line(8,12,x,12,fill=ACCENT,width=5,capstyle="round")
        c.create_oval(x-6,6,x+6,18,fill=INK,outline="")


class Window(tk.Toplevel):
    """Every Songstudio dialog: own title row, no system frame, always above its parent."""
    def __init__(self, root, title, closable=True):
        super().__init__(root, bg=EDGE, padx=1, pady=1)
        self.withdraw()
        self.transient(root)
        self.overrideredirect(True)
        self.parent, self.previous = root, ""
        self.protocol("WM_DELETE_WINDOW", self.dismiss if closable else lambda: None)
        card = tk.Frame(self, bg=BG)
        card.pack(fill="both", expand=True)
        head = tk.Frame(card, bg=BG, padx=22, pady=14)
        head.pack(fill="x")
        heading = label(head, title, 15, INK, True)
        heading.pack(side="left")
        if closable:
            button(head, "✕", self.dismiss, BG, SOFT).pack(side="right", padx=(30,0))
            self.bind("<Escape>", lambda _: self.dismiss())
        for w in (head, heading):
            w.bind("<Button-1>", self.hold)
            w.bind("<B1-Motion>", self.drag)
        self.body = tk.Frame(card, bg=BG)
        self.body.pack(fill="both", expand=True, padx=22, pady=(0,20))

    def hold(self, event):
        self.grip = event.x_root-self.winfo_x(), event.y_root-self.winfo_y()

    def drag(self, event):
        self.geometry(f"+{event.x_root-self.grip[0]}+{event.y_root-self.grip[1]}")

    def present(self, focus=None):
        self.update_idletasks()
        top = self.parent.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - self.winfo_reqwidth()) // 2
        y = top.winfo_rooty() + (top.winfo_height() - self.winfo_reqheight()) // 2
        left, upper, *_ = work_area(self, top.winfo_rootx()+top.winfo_width()//2, top.winfo_rooty()+top.winfo_height()//2)
        self.geometry(f"+{max(left,x)}+{max(upper,y)}")
        self.deiconify()
        # A message can open above another dialog. Hand the input back afterwards.
        self.previous = str(self.tk.call("grab", "current", self._w) or "")
        self.grab_set()
        (focus or self).focus_force()

    def dismiss(self):
        self.destroy()

    def destroy(self):
        try:
            # Before the window goes, see Dropdown.dismiss().
            (self.parent.focus_lastfor() or self.parent).focus_set()
        except (tk.TclError, KeyError):
            pass
        super().destroy()
        try:
            if self.previous and int(self.tk.call("winfo", "exists", self.previous)):
                self.tk.call("grab", "set", self.previous)
                self.tk.call("focus", "-force", self.previous)
        except tk.TclError:
            pass


def message(root, title, text, choices=(("OK", True),)):
    """Ask and wait. Return the chosen value, or None after Escape or the close button."""
    win = Window(root, title)
    answer = []
    body = label(win.body, text, 10, LIGHT)
    body.config(wraplength=470, justify="left")
    body.pack(anchor="w", pady=(0,20))
    row = tk.Frame(win.body, bg=BG)
    row.pack(fill="x")
    def choose(value):
        answer.append(value)
        win.destroy()
    for i, (caption, value) in enumerate(choices):
        w = button(row, caption, lambda v=value: choose(v), *((FIELD, INK) if i else (ACCENT, BG)))
        w.config(padding=(16,6))
        w.pack(side="right", padx=(8,0))
        w.bind("<Return>", lambda _, v=value: choose(v))
        if not i:
            first = w
    win.present(first)
    root.wait_window(win)
    return answer[0] if answer else None


def prompt(root, title, caption, value=""):
    win = Window(root, title)
    answer = []
    label(win.body, caption, 10, LIGHT).pack(anchor="w", pady=(0,6))
    field = tk.Entry(win.body, width=42, bg=FIELD, fg=INK, insertbackground=ACCENT, relief="flat",
                     selectbackground="#21645c", selectforeground=INK, font=("Segoe UI",11))
    field.insert(0, value)
    field.select_range(0, "end")
    field.pack(fill="x", ipady=6, pady=(0,20))
    def accept(_=None):
        answer.append(field.get())
        win.destroy()
    field.bind("<Return>", accept)
    button(win.body, "Übernehmen", accept, ACCENT, BG).pack(side="right")
    button(win.body, "Abbrechen", win.dismiss).pack(side="right", padx=8)
    win.present(field)
    root.wait_window(win)
    return answer[0] if answer else None


class ExportProgress(Window):
    def __init__(self, root, filename, preview=False):
        super().__init__(root, "Exportklang vorbereiten" if preview else "Mix exportieren", closable=False)
        card = self.body
        label(card, filename if len(filename) < 51 else filename[:38]+"…"+filename[-10:], 10, SOFT).pack(anchor="w", pady=(0, 20))
        ttk.Style(self).configure("Mix.Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD,
                                  borderwidth=0, thickness=8)
        self.bar = ttk.Progressbar(card, style="Mix.Horizontal.TProgressbar", length=365)
        self.bar.pack(fill="x", pady=(0, 10))
        self.percent = label(card, "0 %", 10, ACCENT, True)
        self.percent.pack(side="right")
        self.stage = label(card, "Mix vorbereiten", 10, LIGHT)
        self.stage.pack(side="left")
        self.present()

    def advance(self, step):
        value, text = step
        self.bar.configure(value=value)
        self.percent.configure(text=f"{value} %")
        self.stage.configure(text=text)


class Progress(tk.Frame):
    """A bar for the footer. It only takes up space while something is loading."""
    WIDTH = 150

    def __init__(self, parent):
        super().__init__(parent, bg=parent["bg"])
        self.text = label(self, "", 9, LIGHT)
        self.text.pack(side="left")
        self.rail = tk.Canvas(self, width=self.WIDTH, height=6, bg=FIELD, highlightthickness=0)
        self.rail.pack(side="left", padx=10)
        self.fill = self.rail.create_rectangle(0,0,0,6,fill=ACCENT,outline="")
        self.percent = label(self, "", 9, ACCENT, True)
        self.percent.config(width=5)
        self.percent.pack(side="left")
        self.shown = None

    def show(self, state, before):
        """state: (text, share from 0 to 1) or (text, None) without a known end, or None. before: the widget to the right."""
        if state is None:
            if self.shown is not None:
                self.shown = None
                self.pack_forget()
            return
        text, share = state
        if share is None:
            # Nothing to count: a short piece runs through the bar.
            at = time.monotonic()*.7 % 1
            lo, hi, percent = max(0,at*1.3-.3), min(1,at*1.3), ""
        else:
            lo, hi = 0, min(1,max(0,share))
            percent = f"{int(100*hi)} %"
        step = text, round(lo*self.WIDTH), round(hi*self.WIDTH), percent
        if step == self.shown:
            return
        if self.shown is None:
            self.pack(side="left", padx=(0,14), before=before)
        if self.shown is None or self.shown[0] != text:
            self.text.config(text=text)
        self.shown = step
        self.rail.coords(self.fill, step[1], 0, step[2], 6)
        self.percent.config(text=percent)


def dark_titlebar(window):
    import ctypes as c
    from ctypes import wintypes
    ancestor=c.windll.user32.GetAncestor
    ancestor.argtypes=(wintypes.HWND,wintypes.UINT)
    ancestor.restype=wintypes.HWND
    handle=ancestor(window.winfo_id(),2)
    enabled=wintypes.BOOL(True)
    c.windll.dwmapi.DwmSetWindowAttribute(wintypes.HWND(handle),20,c.byref(enabled),c.sizeof(enabled))


def label(parent,text,size=10,color=INK,bold=False,bg=None):
    return tk.Label(parent,text=text,anchor="w",bg=bg or parent["bg"],fg=color,
                    font=("Segoe UI",size,"bold" if bold else "normal"),bd=0,padx=0,pady=0)


TILE_W, TILE_H, TILE_EDGE = 480, 64, 7


def rounded_tile(root,fill,surround):
    """Antialiased nine-slice surface; text and icons stay native at any width.

    ttk repeats the middle of the image to fill a button. A large middle needs one
    copy instead of hundreds, which keeps panels with many buttons fast to draw.
    """
    w,h,edge=TILE_W,TILE_H,TILE_EDGE
    image=tk.PhotoImage(master=root,width=w,height=h)
    image.put(fill,to=(0,0,w,h))
    colors=[[int(c[i:i+2],16) for i in (1,3,5)] for c in (fill,surround)]
    def shade(x,y):
        distance=math.hypot(max(0,5.5-x,x-(w-6.5)),max(0,5.5-y,y-(h-6.5)))
        coverage=min(1.,max(0.,6.-distance))
        return "#%02x%02x%02x"%tuple(round(a*coverage+b*(1-coverage)) for a,b in zip(*colors))
    sides=list(range(edge))+list(range(w-edge,w))
    caps=list(range(edge))+list(range(h-edge,h))
    for x in sides:
        image.put(shade(x,h//2),to=(x,edge,x+1,h-edge))
    for y in caps:
        image.put(shade(w//2,y),to=(edge,y,w-edge,y+1))
        for x in sides:
            image.put(shade(x,y),to=(x,y))
    return image


def button(parent,text,action,bg=FIELD,fg=INK,icon=None):
    root=parent._root()
    themes=root.__dict__.setdefault("_studio_buttons",{})
    surround=parent["bg"]
    key=(bg,fg,surround)
    if key not in themes:
        theme=ttk.Style(root)
        name=f"Studio{len(themes)}"
        hover="#87efd4" if bg==ACCENT else "#384660"
        tiles=[rounded_tile(root,tint,surround) for tint in (bg,hover,"#40c8ac" if bg==ACCENT else "#45536a")]
        theme.element_create(name,"image",tiles[0],("pressed",tiles[2]),("active",tiles[1]),
                             ("focus",tiles[1]),border=TILE_EDGE,padding=2,sticky="nsew",width=18,height=18)
        theme.layout(name+".TButton",[(name,{"sticky":"nsew","children":[
            ("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":""})]})]})])
        theme.configure(name+".TButton",foreground=fg,font=("Segoe UI",10),anchor="center")
        theme.map(name+".TButton",foreground=[("disabled","#737d89")])
        themes[key]=(name+".TButton",tiles)
    w=ttk.Button(parent,text=text,command=action,style=themes[key][0],image=icon or "",
                 compound="left",cursor="hand2",padding=(10,6) if text else (7,6),width=0)
    if str(parent.winfo_toplevel()) == ".":
        # A click must not keep the keyboard focus in the main window: the space bar
        # stays play and stop instead of pressing the last clicked button again.
        w.configure(takefocus=False)
    if icon:
        w.image=icon
    return w


class CurveEditor(tk.Frame):
    """Draw how the volume runs over a note or a clip. Hands every finished change to action(curve)."""
    PAD = 9

    def __init__(self, parent, action, height=104, wide=False, empty="Keine Noten"):
        super().__init__(parent,bg=parent["bg"])
        self.action, self.empty = action, empty
        self.points, self.mixed, self.active, self.held = kurve.STRAIGHT, False, True, None
        self.canvas = c = tk.Canvas(self,height=height,width=200,bg=DARK,highlightthickness=1,
                                    highlightbackground=EDGE,cursor="hand2")
        c.pack(side="left" if wide else "top",fill="x",expand=wide)
        row = tk.Frame(self,bg=self["bg"])
        row.pack(side="left" if wide else "top",fill="x",pady=0 if wide else (6,0),
                 padx=(12,0) if wide else 0)
        self.presets = []
        for i,(name,curve) in enumerate(kurve.PRESETS.items()):
            b = button(row,name,lambda v=curve:self.action(v),FIELD,LIGHT)
            b.configure(padding=(4,3))
            b.grid(row=i//3,column=i%3,sticky="ew",padx=(0 if i%3==0 else 4,0),pady=(0,4))
            row.columnconfigure(i%3,weight=1,uniform="preset")
            self.presets.append(b)
        c.bind("<Configure>",lambda _:self.draw())
        c.bind("<Button-1>",self.press)
        c.bind("<B1-Motion>",self.move)
        c.bind("<ButtonRelease-1>",self.release)
        c.bind("<Button-3>",self.remove)

    def show(self, curve, mixed=False, active=True):
        """mixed: the notes or clips have different curves. The first change gives all the same one."""
        if self.held is not None:
            return
        self.points, self.mixed, self.active = curve or kurve.STRAIGHT, mixed, active
        for b in self.presets:
            b.config(state="normal" if active else "disabled")
        self.draw()

    def place_of(self, point):
        w,h,p = self.canvas.winfo_width(),self.canvas.winfo_height(),self.PAD
        return p+(w-2*p)*point[0]/100, h-p-(h-2*p)*point[1]/100

    def value_at(self, e):
        w,h,p = self.canvas.winfo_width(),self.canvas.winfo_height(),self.PAD
        return tuple(max(0,min(100,round(100*v))) for v in ((e.x-p)/max(1,w-2*p),(h-p-e.y)/max(1,h-2*p)))

    def near(self, e):
        spots = [(math.hypot(x-e.x,y-e.y),i) for i,(x,y) in enumerate(map(self.place_of,self.points))]
        distance,i = min(spots)
        return i if distance <= 12 else None

    def draw(self):
        c = self.canvas
        c.delete("all")
        w,h,p = c.winfo_width(),c.winfo_height(),self.PAD
        if w < 30:
            return
        for k in range(5):
            x,y = p+(w-2*p)*k/4, p+(h-2*p)*k/4
            c.create_line(x,p,x,h-p,fill=GRID)
            c.create_line(p,y,w-p,y,fill=GRID)
        if not self.active or self.mixed and self.held is None:
            c.create_line(p,p,w-p,p,fill=SOFT,width=2,dash=(4,4))
            c.create_text(w/2,h/2,text="Verschiedene Kurven" if self.active else self.empty,fill=SOFT,
                          font=("Segoe UI",9))
            return
        n = max(2,(w-2*p)//3)
        at = [100*i/n for i in range(n+1)]
        line = [self.place_of(point) for point in zip(at,kurve.values(self.points,at))]
        c.create_polygon([(p,h-p)]+line+[(w-p,h-p)],fill="#1f4d45",outline="")
        c.create_line(line,fill=ACCENT,width=2)
        for x,y in map(self.place_of,self.points):
            c.create_oval(x-5,y-5,x+5,y+5,fill=INK,outline=DARK)

    def press(self, e):
        if not self.active:
            return
        if self.mixed:
            self.points = kurve.STRAIGHT
        self.held = self.near(e)
        if self.held is None and len(self.points) < kurve.MAX_POINTS:
            x,y = self.value_at(e)
            if 0 < x < 100 and x not in [q[0] for q in self.points]:
                self.points = tuple(sorted(self.points+((x,y),)))
                self.held = self.points.index((x,y))
        self.draw()

    def move(self, e):
        if self.held is None:
            return
        i,points = self.held,list(self.points)
        x,y = self.value_at(e)
        # The ends stay at the edges, the others between their neighbours.
        x = points[i][0] if i in (0,len(points)-1) else max(points[i-1][0]+1,min(points[i+1][0]-1,x))
        points[i] = (x,y)
        self.points = tuple(points)
        self.draw()

    def release(self, _):
        if self.held is not None:
            self.held = None
            self.action(kurve.checked(self.points))

    def remove(self, e):
        i = self.near(e) if self.active and not self.mixed and self.held is None else None
        if i not in (None,0,len(self.points)-1):
            self.action(kurve.checked(self.points[:i]+self.points[i+1:]))


def rule(parent,vertical=False):
    return tk.Frame(parent,bg=EDGE,width=1 if vertical else 0,height=0 if vertical else 1)


def toggle(parent,title,on,action):
    row=tk.Frame(parent,bg=parent["bg"],cursor="hand2",takefocus=True,highlightthickness=1,
                 highlightbackground=parent["bg"],highlightcolor=ACCENT)
    txt=label(row,title,10)
    txt.pack(side="left")
    track=tk.Canvas(row,width=33,height=19,bg=row["bg"],highlightthickness=0)
    track.pack(side="right")
    tint=ACCENT if on else "#414e68"
    track.create_line(9,9,24,9,fill=tint,width=15,capstyle="round")
    x=24 if on else 9
    track.create_oval(x-5,4,x+5,14,fill="#12322f" if on else "#ced9ee",outline="")
    for w in (row,txt,track):
        w.bind("<Button-1>",lambda _:action())
    row.bind("<space>",lambda _:(action(),"break")[1])
    row.bind("<Return>",lambda _:(action(),"break")[1])
    return row

