# Songstudio Web

Songstudio im Browser, ohne Installation. Die Oberfläche entspricht der Desktop-App: oben eine Leiste mit **Datei**, **Bearbeiten**, Transport und **Spur hinzufügen**, in der Mitte die Spuren, rechts die Einstellungen der gewählten Spur.

**Alles bleibt auf dem eigenen Gerät.** Audiodateien und Aufnahmen werden im Browser verarbeitet und nur dort gespeichert (IndexedDB). Die Seite schickt nichts an einen Server. Jede Änderung wird automatisch gespeichert, auch wenn du den Tab direkt danach schließt. Nach dem Schließen und erneuten Öffnen ist der letzte Song wieder da, solange du denselben Browser mit demselben Profil nutzt. Ein privates Fenster oder das Löschen der Websitedaten entfernt die Sitzung. Mit **Datei → Projekt speichern** lädst du ihn als `.songstudio` herunter.

## Was geht

- Audiodateien laden: WAV, MP3, FLAC, OGG und alles, was der Browser abspielen kann. Du kannst Dateien auch einfach ins Fenster ziehen.
- Mikrofon oder Keyboard aufnehmen. **Aufnehmen** legt eine neue Spur an und zeigt die Aufnahme live.
- Schneiden wie in der Desktop-App: Bereich markieren, Strg+C, an die Zielstelle klicken, Strg+V. Dazu Ausschneiden, Teilen (Rechtsklick auf die Stelle oder Strg+I), alles ab einer Stelle markieren und verschieben, Duplizieren (Strg+D), Löschen mit und ohne Lücke, mehrere Clips mit Strg+Klick markieren und zusammen verschieben, auch an anderen vorbei, Rückgängig. Die Wiedergabe läuft beim Bearbeiten weiter.
- Bass-, Melodie- und Drumspuren in der Piano-Roll mit allen Klängen der Desktop-App. Über **Eigener Klang …** wird ein kurzer Sound zum Instrument, das du auf allen Tasten spielst. Der Grundton wird erkannt und lässt sich einstellen. In der Übersicht liegen die Noten in Notenclips, die du wie Audioclips markierst, verschiebst, kopierst und teilst.
- Lautstärkekurve für jede Spur: einmal über den ganzen Block, bei Aufnahmen und Noten, oder in der Piano-Roll über einzelne Noten.
- Lautstärke, Stumm, Solo, Pause (P), Loop und Zoom.
- Export als WAV (24 Bit). Die Melodievorlage kommt nicht in den Export.
- `.songstudio`-Projekte öffnen und speichern, in beide Richtungen mit der Desktop-App. Desktop-Einstellungen wie Auto-Tune-Stärke, Hall oder Chor bleiben beim Speichern im Web erhalten.

## Was nur die Desktop-App kann

Auto-Tune, Hall und Chor, Automix, Pegelanpassung des Gesangs, MP3-Export und Audacity-Import. E-Piano und Gitarre klingen im Browser ähnlich, sind aber nachgebaut statt aufgenommen. Das Klavier spielt echte Aufnahmen, im Web mit einer statt vier Anschlagstärken. Sie werden erst geladen, wenn eine Spur das Klavier benutzt (gut 1 MB).

## Starten

Doppelklick auf `index.html` genügt. Zum Testen über einen lokalen Server:

```powershell
.\.venv\Scripts\python.exe -m http.server 8765 --directory Webseite
```

Danach `http://localhost:8765` öffnen. Für andere Geräte muss der Ordner über **https** erreichbar sein, sonst erlaubt der Browser kein Mikrofon. Jeder statische Hoster reicht, zum Beispiel GitHub Pages. Einen Build-Schritt gibt es nicht.

Getestet mit Microsoft Edge (Chromium). Chrome sollte sich gleich verhalten, Firefox und Safari sind ungetestet.

## Aufbau

| Datei | Inhalt |
| --- | --- |
| `js/kurve.js` | Lautstärkekurven der Noten und Blöcke und ihr Editor (wie `Studioquelle/kurve.py`) |
| `js/model.js` | Spuren, Clips, Noten und alle Schnittoperationen (wie `Studioquelle/schnitt.py`) |
| `js/files.js` | WAV, ZIP und das `.songstudio`-Format |
| `js/engine.js` | Wiedergabe, Aufnahme und Export mit der Web-Audio-API |
| `js/synth.js` | Klänge der Notenspuren |
| `js/klavier.js` | Aufnahmen für das Klavier: [Salamander Grand Piano V3](https://github.com/sfzinstruments/SalamanderGrandPiano) von Alexander Holm, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) |
| `js/store.js` | Sitzung im Browser (IndexedDB) |
| `js/board.js` | Spuransicht |
| `js/roll.js` | Piano-Roll |
| `js/app.js` | Menüs, Befehle, Tastenkürzel, Dialoge |

## Tests

```powershell
node --test Webseite/tests/model.test.js
.\.venv\Scripts\python.exe Webseite/tests/austausch.py
```

Der zweite Test speichert ein Projekt mit der Desktop-App, öffnet es mit dem Web-Code, speichert es dort und lädt es wieder in der Desktop-App.
