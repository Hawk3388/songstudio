"""The main window under Windows: a title bar of today's height, and no black areas while resizing.

Windows draws the title bar of a maximised window only 23 pixels high, newer programs use 32.
The app therefore draws its own bar and tells Windows which part of it does what. Moving,
snapping, double clicks and the system menu still come from Windows itself.

The window procedures below run in the middle of Tk. They must never call Tk, they only
note what has changed. TitleBar.refresh() draws it, the clock of the app calls that.
"""
import sys
import tkinter as tk

from oberflaeche import ACCENT, BG, FIELD, INK, SOFT

HEIGHT, BUTTON = 32, 46
EDGE = 6  # the upper border that changes the size
CAPTION, MINIMISE, MAXIMISE, CLOSE = 2, 8, 9, 20
TOP, TOPLEFT, TOPRIGHT = 12, 13, 14
BUTTONS = (CLOSE, MAXIMISE, MINIMISE)  # from the right
COMMANDS = {MINIMISE:0xF020, MAXIMISE:0xF030, CLOSE:0xF060}
RESTORE = 0xF120
keep = []  # Windows may call the procedures as long as the program runs


def zone(x, y, width, zoomed):
    """What Windows should take a point for, counted from the upper left corner. None below the bar."""
    if not zoomed and y < EDGE:
        return TOPLEFT if x < 2*EDGE else TOPRIGHT if x >= width-2*EDGE else TOP
    if y >= HEIGHT:
        return None
    k = int((width-1-x)//BUTTON)
    return BUTTONS[k] if 0 <= k < 3 else CAPTION


class TitleBar:
    def __init__(self, root):
        self.root = root
        self.title = "Songstudio"
        self.hover = self.pressed = 0
        self.active = True
        self.zoomed = False
        self.handle = None
        self.shown = None
        self.canvas = tk.Canvas(root,height=HEIGHT,bg=BG,highlightthickness=0,bd=0)
        if sys.platform == "win32":
            root.bind("<Map>",self.install,add="+")

    @property
    def height(self):
        return HEIGHT if self.handle else 0

    def install(self, event):
        if event.widget is not self.root or self.handle:
            return
        import ctypes as c
        from ctypes import wintypes as w
        user, gdi = c.WinDLL("user32"), c.WinDLL("gdi32")
        number, pointer = c.c_ssize_t, c.c_void_p
        user.GetAncestor.argtypes, user.GetAncestor.restype = (w.HWND,w.UINT), w.HWND
        user.SetWindowLongPtrW.argtypes, user.SetWindowLongPtrW.restype = (w.HWND,c.c_int,pointer), pointer
        user.CallWindowProcW.argtypes, user.CallWindowProcW.restype = (pointer,w.HWND,w.UINT,w.WPARAM,w.LPARAM), number
        user.SetClassLongPtrW.argtypes, user.SetClassLongPtrW.restype = (w.HWND,c.c_int,pointer), pointer
        user.SetWindowPos.argtypes = (w.HWND,w.HWND,c.c_int,c.c_int,c.c_int,c.c_int,w.UINT)
        user.DefWindowProcW.argtypes, user.DefWindowProcW.restype = (w.HWND,w.UINT,w.WPARAM,w.LPARAM), number
        user.PostMessageW.argtypes = (w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        user.GetWindowRect.argtypes = (w.HWND,c.POINTER(w.RECT))
        user.IsZoomed.argtypes = (w.HWND,)
        gdi.CreateSolidBrush.argtypes, gdi.CreateSolidBrush.restype = (w.DWORD,), pointer
        procedure = c.WINFUNCTYPE(number,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
        class Track(c.Structure):
            _fields_ = [("size",w.DWORD),("flags",w.DWORD),("window",w.HWND),("time",w.DWORD)]
        user.TrackMouseEvent.argtypes = (c.POINTER(Track),)

        self.canvas.update_idletasks()
        client, bar = self.root.winfo_id(), self.canvas.winfo_id()
        handle = user.GetAncestor(client,2)
        # Windows fills areas that Tk has not painted yet. Without a colour they stay black.
        r, g, b = (int(BG[i:i+2],16) for i in (1,3,5))
        brush = gdi.CreateSolidBrush(r | g<<8 | b<<16)
        for window in (handle,client):
            user.SetClassLongPtrW(window,-10,brush)

        def place(window, position):
            """Point of a message relative to the visible window, its width, and whether it is maximised."""
            zoomed = bool(user.IsZoomed(handle))
            rect = w.RECT()
            user.GetWindowRect(handle,c.byref(rect))
            border = user.GetSystemMetrics(33)+user.GetSystemMetrics(92) if zoomed else 0
            x, y = c.c_short(position & 0xffff).value, c.c_short(position>>16 & 0xffff).value
            return x-rect.left-border, y-rect.top-border, rect.right-rect.left-2*border, zoomed

        def hook(window, react):
            """React first. Everything it answers with None goes to Tk."""
            before = pointer()
            def run(target, message, wide, position):
                old = lambda: user.CallWindowProcW(before.value,target,message,wide,position)
                answer = react(old,target,message,wide,position)
                return old() if answer is None else answer
            call = procedure(run)
            keep.append((call,before))
            before.value = user.SetWindowLongPtrW(window,-4,c.cast(call,pointer))

        def frame(old, target, message, wide, position):
            if message == 0x83 and wide:  # WM_NCCALCSIZE: the bar belongs to the app
                rect = c.cast(position,c.POINTER(w.RECT))[0]
                top = rect.top
                answer = old()
                self.zoomed = bool(user.IsZoomed(target))
                rect.top = top+(user.GetSystemMetrics(33)+user.GetSystemMetrics(92) if self.zoomed else 0)
                return answer
            if message == 0x84:  # WM_NCHITTEST
                return zone(*place(target,position))
            if message == 0x86:  # WM_NCACTIVATE, without painting the old bar
                self.active = bool(wide)
                return user.DefWindowProcW(target,message,wide,-1)
            if message == 0xA0:  # WM_NCMOUSEMOVE
                self.hover = wide if wide in COMMANDS else 0
                user.TrackMouseEvent(c.byref(Track(c.sizeof(Track),0x12,target,0)))
                return 0 if self.hover else None
            if message == 0x2A2:  # WM_NCMOUSELEAVE
                self.hover = self.pressed = 0
            elif message in (0xA1,0xA3) and wide in COMMANDS:  # left button down, also twice
                self.pressed = wide
                return 0
            elif message == 0xA2 and wide in COMMANDS:  # left button up
                if self.pressed == wide:
                    command = RESTORE if wide == MAXIMISE and user.IsZoomed(target) else COMMANDS[wide]
                    user.PostMessageW(target,0x112,command,0)
                self.pressed = 0
                return 0
            return None

        def through(old, target, message, wide, position):
            """Let the frame decide about points in the bar, although a window of Tk covers it."""
            if message == 0x84 and zone(*place(target,position)) is not None:
                return -1
            return None

        self.canvas.pack(fill="x",before=self.root.pack_slaves()[0])
        self.handle = handle
        hook(handle,frame)
        hook(client,through)
        hook(bar,through)
        user.SetWindowPos(handle,None,0,0,0,0,0x37)  # ask for the new frame at once
        self.refresh()

    def refresh(self):
        """Draw the bar if something about it has changed."""
        if not self.handle:
            return
        c = self.canvas
        width = c.winfo_width()
        state = width, self.title, self.hover, self.pressed, self.active, self.zoomed
        if state == self.shown:
            return
        self.shown = state
        c.delete("all")
        middle = HEIGHT//2
        for i, h in enumerate((4,10,15,8,12)):
            c.create_line(13+3*i,middle-h/2,13+3*i,middle+h/2,width=2,fill=ACCENT if self.active else SOFT)
        title = self.title
        room = (width-3*BUTTON-46)//7
        c.create_text(36,middle,anchor="w",text=title if len(title) <= room else title[:max(0,room-1)]+"…",
                      fill=INK if self.active else SOFT,font=("Segoe UI",9))
        for k, code in enumerate(BUTTONS):
            x = width-(k+1)*BUTTON
            lit = self.hover == code
            if lit:
                fill = ("#c42b1c","#a5281b") if code == CLOSE else (FIELD,"#3b4763")
                c.create_rectangle(x,0,x+BUTTON,HEIGHT,fill=fill[self.pressed == code],outline="")
            tint = "#ffffff" if lit else INK if self.active else SOFT
            x, y = x+BUTTON//2-5, middle-5
            if code == MINIMISE:
                c.create_line(x,middle,x+10,middle,fill=tint)
            elif code == CLOSE:
                c.create_line(x,y,x+10,y+10,fill=tint)
                c.create_line(x,y+9,x+10,y-1,fill=tint)
            elif self.zoomed:
                c.create_line(x+2,y+1,x+2,y,x+9,y,x+9,y+7,x+7,y+7,fill=tint)
                c.create_rectangle(x,y+2,x+7,y+9,outline=tint)
            else:
                c.create_rectangle(x,y,x+9,y+9,outline=tint)
