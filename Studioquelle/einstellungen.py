"""Songstudio preferences and update dialog."""
from pathlib import Path
import json
from sounddevice import PortAudioError
from transport import devices
from threading import Event
import tkinter as tk
from tkinter import ttk

from mischpult import atomic_file
from oberflaeche import BG, PAPER, INK, SOFT, ACCENT, FIELD, LIGHT, Window, button, label, message
import updates
from version import VERSION


EXPORT_TYPES = (("WAV · 24 Bit", "*.wav"), ("MP3", "*.mp3"))
PREFERENCE = updates.APP_DATA / "exportformat.txt"


def export_types():
    try:
        if PREFERENCE.read_text(encoding="utf-8").strip() == ".mp3":
            return EXPORT_TYPES[::-1]
    except (OSError, UnicodeError):
        pass
    return EXPORT_TYPES


DEVICE_FILE = updates.APP_DATA / "audio.json"


def device_choices():
    available = devices()
    return [[(None, "Systemstandard")] + [(i, name) for i, name, info in available
                                         if info["max_" + kind + "_channels"] > 0]
            for kind in ("input", "output")]


def saved_devices():
    try:
        names = json.loads(DEVICE_FILE.read_text(encoding="utf-8"))
        if isinstance(names, list) and len(names) == 2:
            return tuple(next((i for i, name in options if name == saved), None)
                         for options, saved in zip(device_choices(), names))
    except (OSError, ValueError, RuntimeError, PortAudioError):
        pass
    return None, None


class Settings(Window):
    def __init__(self, studio):
        super().__init__(studio.root, "Einstellungen")
        self.studio = studio
        self.cancelled = Event()
        self.available = None
        self.running = False
        preferences = tk.Frame(self.body, bg=PAPER, padx=18, pady=16)
        preferences.pack(fill="x")
        label(preferences, "Standardformat für den Export", 10, INK, True).pack(side="left")
        self.format = ttk.Combobox(preferences, state="readonly", width=16,
                                   values=[name for name, _ in EXPORT_TYPES])
        self.format.set(export_types()[0][0])
        self.format.pack(side="right", padx=(22, 0))
        self.format.bind("<<ComboboxSelected>>", self.save_format)

        audio = tk.Frame(self.body, bg=PAPER, padx=18, pady=14)
        audio.pack(fill="x", pady=(12, 0))
        label(audio, "Audiogeräte", 11, INK, True).pack(anchor="w")
        self.selectors = []
        try:
            self.options = device_choices()
        except Exception:
            self.options = []
            label(audio, "Geräteliste nicht verfügbar", 10, SOFT).pack(anchor="w")
        for caption, options, current in zip(("Eingang", "Ausgang"), self.options,
                                             (studio.input_id, studio.output_id)):
            row = tk.Frame(audio, bg=PAPER)
            row.pack(fill="x", pady=(8, 0))
            label(row, caption, 10, LIGHT).pack(side="left")
            box = ttk.Combobox(row, state="readonly", width=48, font=("Segoe UI", 10),
                               values=[name for _, name in options])
            box.current(next((n for n, (i, _) in enumerate(options) if i == current), 0))
            box.pack(side="right", padx=(16, 0))
            box.bind("<<ComboboxSelected>>", self.save_devices)
            self.selectors.append(box)
        label(audio, "Für Aufnahmen mit Begleitung denselben Treibertyp wählen.", 9, SOFT).pack(anchor="w", pady=(8,0))

        card = tk.Frame(self.body, bg=PAPER, padx=18, pady=18)
        card.pack(fill="x", pady=(12, 0))
        title = tk.Frame(card, bg=PAPER)
        title.pack(fill="x")
        self.cover = tk.PhotoImage(file=Path(__file__).with_name("medien") / "session.png").subsample(3)
        tk.Label(title, image=self.cover, bg=PAPER, bd=0).pack(side="left", padx=(0, 14))
        label(title, "Songstudio", 15, INK, True).pack(anchor="w")
        label(title, f"Version {VERSION}  ·  Windows x64", 10, SOFT).pack(anchor="w")
        self.status = label(card, "Suche nach einer neuen Version von Songstudio.", 10, LIGHT)
        self.status.configure(width=53, height=3, wraplength=410, justify="left")
        self.status.pack(fill="x", pady=(16, 10))
        ttk.Style(self).configure("Update.Horizontal.TProgressbar", background=ACCENT,
                                  troughcolor=FIELD, borderwidth=0, thickness=6)
        self.progress = ttk.Progressbar(card, style="Update.Horizontal.TProgressbar")
        self.action = button(card, "Nach Updates suchen", self.run_action, ACCENT, BG)
        self.action.pack(anchor="w", pady=(4, 0))
        self.dismiss_button = button(self.body, "Schließen", self.dismiss, FIELD, INK)
        self.dismiss_button.pack(anchor="e", pady=(16, 0))
        credits = button(title,"Klänge",self.show_credits,PAPER,SOFT)
        credits.place(relx=1,y=5,anchor="ne")
        self.present(self.action)

    def show_credits(self):
        media = Path(__file__).with_name("medien")
        # The last paragraph of each file explains the editing. It is too long for this window.
        text = "\n\n".join((media/f).read_text(encoding="utf-8").strip().rpartition("\n\n")[0]
                           for f in ("Klavier.txt","E-Pianos.txt","Saiten.txt"))
        message(self,"Instrumente und Lizenzen",text+"\n\nSongstudio enthält eine bearbeitete Auswahl dieser Aufnahmen.")

    def save_devices(self, _):
        selected = [options[box.current()] for options, box in zip(self.options, self.selectors)]
        self.studio.input_id, self.studio.output_id = [i for i, _ in selected]
        try:
            DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps([name for _, name in selected])
            atomic_file(DEVICE_FILE, lambda temp: Path(temp).write_text(data, encoding="utf-8"))
        except OSError:
            self.status.config(text="Die Geräteauswahl gilt nur für diese Sitzung.")

    def save_format(self, _):
        extension = EXPORT_TYPES[self.format.current()][1][1:]
        try:
            PREFERENCE.parent.mkdir(parents=True, exist_ok=True)
            atomic_file(PREFERENCE, lambda temp: Path(temp).write_text(extension, encoding="utf-8"))
        except OSError:
            self.format.set(export_types()[0][0])
            self.status.config(text="Das Exportformat konnte nicht gespeichert werden.")

    def dismiss(self):
        if self.running:
            self.cancelled.set()
            self.status.config(text="Vorgang wird abgebrochen …")
            self.dismiss_button.config(state="disabled")
        else:
            self.destroy()

    def run_action(self):
        if self.running:
            return
        self.running = self.studio.busy = True
        self.action.config(state="disabled")
        self.dismiss_button.config(text="Abbrechen")
        if self.available is None:
            self.status.config(text="Suche nach Updates …")
            self.studio.work(updates.check_update, self.checked, self.failed)
        else:
            self.status.config(text="Update wird heruntergeladen …")
            self.progress.config(maximum=self.available.size, value=0)
            self.progress.pack(fill="x", before=self.action, pady=(0, 10))
            def progress(received):
                self.studio.results.put((self.show_progress, received))
            self.studio.work(lambda: updates.download(self.available, progress, self.cancelled),
                             self.downloaded, self.failed)

    def show_progress(self, received):
        if not self.cancelled.is_set():
            self.progress.config(value=received)
            self.status.config(text=f"Download  ·  {received/1e6:.1f} von {self.available.size/1e6:.1f} MB")

    def finish(self):
        self.running = self.studio.busy = False
        if self.cancelled.is_set():
            self.destroy()
            return False
        self.progress.pack_forget()
        self.action.config(state="normal")
        self.dismiss_button.config(text="Schließen")
        return True

    def failed(self, exc):
        if self.finish():
            self.status.config(text=updates.error_message(exc))
            self.available = None
            self.action.config(text="Erneut prüfen")

    def checked(self, update):
        if not self.finish():
            return
        self.available = update
        if update is None:
            self.status.config(text="Songstudio ist auf dem neuesten Stand.")
            self.action.config(text="Erneut prüfen")
        else:
            self.status.config(text=f"Version {update.version} ist verfügbar ({update.size/1e6:.1f} MB). "
                                    "Songstudio wird installiert und anschließend neu gestartet.")
            self.action.config(text="Update installieren")

    def downloaded(self, path):
        if self.finish() and path:
            self.destroy()
            self.studio.close(update=self.available)
