# Songstudio

Songstudio ist ein Mehrspur-Editor für Windows. Du kannst Mikrofon oder Keyboard aufnehmen, Clips schneiden und Gesang auf ein Instrumental abstimmen. Der Automix kann eine separate Originalstimme als Melodie- und Klangvorlage verwenden. Bis Version 0.5.5 hieß Songstudio noch Spurwerk.

## Download

Lade **Songstudio-Setup.exe** für Windows x64 herunter. Der Installer richtet Songstudio für dein Windows-Konto ein und legt auf Wunsch eine Desktop-Verknüpfung an. Als portable Ausgabe steht **Songstudio.exe** bereit. Sie entpackt sich bei jedem Start und braucht dafür einige Sekunden länger als die installierte Version. Beide enthalten Python, FFmpeg und die Audio-Laufzeit. [Windows-Installer](https://github.com/Hawk3388/songstudio/releases/latest/download/Songstudio-Setup.exe) · [Alle Downloads](https://github.com/Hawk3388/songstudio/releases/latest)

Öffne **Datei → Einstellungen** oder mit **Strg+,**. Über **Nach Updates suchen** prüfst du die aktuelle stabile GitHub-Version. **Update installieren** lädt das Setup, vergleicht Größe und SHA-256-Prüfsumme und startet Songstudio nach der Installation neu. Bei offenen Änderungen kannst du vorher speichern oder abbrechen. Auch aus der portablen Ausgabe startet das Update eine Installation für dein Windows-Konto.

Über **Projekt öffnen** (Strg+O) lädst du Audacity-Projekte (`.aup4`, `.aup3`, `.aup`) oder eigene `.songstudio`-Projekte. Über **Spur hinzufügen** lädst du Instrumental, Gesang, Keyboard oder Melodievorlage, startest eine Aufnahme oder legst eine Notenspur an. Beim Exportieren als WAV oder MP3 klingt die Datei genau so wie die Wiedergabe mit deinen aktuellen Einstellungen. [Schnellstart und Tastenkürzel](Schnellstart.txt)

## Aufnehmen, kopieren und einfügen

**Aufnehmen** (R) legt eine neue Gesangsspur an und hebt sie während der Aufnahme rot hervor. Ist bereits eine Gesangs- oder Keyboardspur ausgewählt, landet die Aufnahme dort. Den Eingang wählst du über **Spur hinzufügen → Mikrofon oder Keyboard …**.

Ein Klick auf einen Clipnamen markiert den Clip. **Strg+Klick** nimmt weitere Clips dazu oder heraus, auch auf anderen Spuren. Mit Strg auf den Spurnamen sind es alle Clips der Spur, und mit Strg ziehst du einen zusätzlichen Bereich auf. Was markiert ist, verschiebst, kopierst, teilst oder löschst du zusammen.

**Ziehe am Clipnamen**, um alles Markierte zu verschieben, auch an anderen Clips vorbei und bis hinter das Ende des Songs. Am Fensterrand läuft die Ansicht mit, Esc bricht ab. Andere Clips bleiben immer an ihrem Platz. Aufnahmen rutschen in die nächste Lücke, wenn an der Stelle schon eine liegt. Noten kommen zu den vorhandenen dazu.

Markiere einen Bereich, kopiere ihn mit **Strg+C**, klicke an die Zielstelle und füge ihn mit **Strg+V** ein. Ohne neue Zielstelle setzt Songstudio die Kopie direkt hinter das Original oder in die nächste freie Lücke. Mehrere Spuren behalten beim Einfügen ihren Abstand. Ein Klick unter die letzte Spur fügt auf einer neuen Spur ein. Noten und Aufnahmen bleiben immer auf getrennten Spuren.

**Entf** löscht die Auswahl, **Strg+X** schneidet sie aus. Alles dahinter bleibt an seinem Platz. Soll es nachrücken, nimm **Strg+Alt+K** oder **Bearbeiten → Löschen und Lücke schließen**.

So kommt ein Teil auf eine andere Spur, zum Beispiel vom Klavier aufs E-Piano:

- **Ziehen:** Ziehe den Clip am Namen auf die andere Spur. Einen markierten Teil kannst du überall anfassen und nach oben oder unten ziehen. Mit gedrückter **Strg**-Taste entsteht eine Kopie. Unter der letzten Spur entsteht eine neue. Ein gestrichelter Rahmen zeigt vorher, wo die Clips landen.
- **Kopieren:** Nach Strg+C wählt ein Klick in eine Notenspur die Zielstelle, statt die Piano-Roll zu öffnen. Ein Klick auf den Spurnamen links behält die ursprüngliche Zeit bei. Ein Klick auf die eingefügten Noten oder ein Doppelklick auf andere öffnet die Piano-Roll, Esc beendet das Auswählen.

Noten rasten dabei im Takt ein, auch schon beim Markieren. Je weiter du hineinzoomst, desto feiner wird es, bis zu 1/16. Gerade nach unten gezogen behalten sie ihre Zeit. Liegen auf der Zielspur schon Noten, bleiben sie erhalten. **Bearbeiten → An Clipgrenzen und Takt einrasten** schaltet das Einrasten ab.

## Bass und Melodie schreiben

Wähle auf der Startseite **Notenspur erstellen** oder im Projekt **Spur hinzufügen → Bass** oder **Melodie**. In der Piano-Roll läuft die Zeit nach rechts. Je höher ein Balken liegt, desto höher klingt der Ton.

- Klicke links auf eine Taste zum Vorhören. Klicke ins Raster für eine Note oder ziehe für einen längeren Ton. Mehrere Töne übereinander ergeben einen Akkord.
- Ziehe einen Balken zum Verschieben. Ziehe seinen linken Rand für den Anfang oder den rechten Rand für das Ende. Rechtsklick löscht eine Note. Ziehe mit der rechten Maustaste über mehrere Noten, um sie in einem Schritt zu löschen.
- Mit **Auswählen** oben ziehst du einen Rahmen um mehrere Noten. Im Modus **Zeichnen** geht das mit gedrückter Umschalttaste. Mit Strg kommt der Rahmen zur Auswahl dazu. Umschalt+Klick oder Strg+Klick nimmt eine Note dazu oder heraus. Ziehe eine markierte Note, um alle gemeinsam zu verschieben. Ein Rand ändert die Länge aller markierten Noten. Ein einfacher Klick auf eine markierte Note behält nur diese. Mit Strg+D wiederholst du die Auswahl direkt dahinter.
- Die Leertaste spielt alle hörbaren Spuren zusammen. Ziehe oben auf der Taktleiste einen Bereich auf und aktiviere **Loop** mit **L**. Mit **Alle Spuren** kehrst du zur Übersicht zurück. Ein Klick auf die Noten oder **Noten bearbeiten** rechts öffnet sie wieder. Läuft der Song gerade, spielt er dabei weiter, auch während du Noten änderst.
- Mit **Strg+C** und **Strg+V** kopierst du markierte Noten, auch in die Piano-Roll einer anderen Spur. Sie landen an der Maus. Hast du sie in der Übersicht kopiert oder oben in die Taktleiste geklickt, landen sie am Startpunkt.
- Das **Raster** richtet sich nach den Noten der Spur, von 1/8 bis 1/32. Es zählt, wo Noten anfangen und enden: Liegt das Ende einer Note näher an einer 1/32-Linie als an einer gröberen, stellt es sich auf 1/32. Kommen feinere Noten dazu, zieht es mit, bis du es selbst umstellst.
- **Schatten** legt die Noten anderer Spuren farbig in den Hintergrund. Wähle dort eine oder mehrere Spuren aus, alle oder keine.
- In der Übersicht bearbeitest du Notenspuren wie Aufnahmen. Die Noten liegen dort in Notenclips. Ein Klick auf den Clipnamen markiert den Clip, Ziehen am Namen verschiebt ihn. Kopieren, Einfügen, Teilen, Duplizieren und Löschen funktionieren wie bei Audioclips. Ein Rechtsklick auf eine Stelle in der Spur setzt den Abspielkopf dorthin. Im Menü teilst du dort diese Spur oder alle Spuren, oder du markierst alles ab dieser Stelle, um den Rest des Songs gemeinsam zu verschieben. Neue Noten außerhalb der Clips bekommen in der Piano-Roll einen eigenen Clip. Projekte mit verschobenen oder geteilten Notenclips brauchen mindestens Songstudio 0.5.5.

Die Klangauswahl enthält das, was man für einen kompletten Song braucht:

- **Bass:** **808** beginnt mit einem kurzen Tonhöhenabfall und klingt danach langsam aus. **Bass** ist ein runder, gehaltener Synthbass.
- **Melodie:** **Klavier** (echter Flügel), **E-Piano**, **Gitarre** (Nylonsaiten), **E-Gitarre** (clean), **Zerrgitarre** (E-Gitarre mit verzerrtem Verstärker), **Pluck** (kurzer, breiter Synthesizerton), **Fläche** (schwillt an, für lange Akkorde) und **Bläser** (rutschen kurz in den Ton, für Riffs).
- **Drums und Effekte:** **Kick**, **Clap** und **Hi-Hat** klingen immer ganz aus, egal wie kurz die Note ist. **Crash** klingt so lange wie seine Note und wird dann weich gestoppt. Für ein langes Ausklingen ziehe die Note länger. In Originalhöhe spielen sie auf C4. Lege für jeden Schlagzeugklang eine eigene Spur an, über **Spur hinzufügen → Drums**.

E-Bass, Pick-Bass, Wurli, Riser, 808 Slide und Hi-Hat offen stehen nicht mehr in der Auswahl. Ältere Projekte spielen sie unverändert. Projekte mit 808 Slide, Bläser oder einem Klang aus Drums und Effekte lassen sich mit Version 0.6.1 und älter nicht öffnen. Projekte mit E-Gitarre oder Zerrgitarre lassen sich mit Version 0.8.2 und älter nicht öffnen, Projekte mit Klavier nicht mit 0.8.5 und älter.

Bei der Zerrgitarre laufen alle gleichzeitigen Noten durch einen gemeinsamen Verstärker. Am besten klingen Powerchords aus Grundton, Quinte und Oktave, zum Beispiel E2, H2 und E3. **Brillanz** unter **Formen** macht den Klang schärfer oder dunkler.

Bei den Synthesizerklängen öffnen Brillanz und Anschlag das Filter: Höhere Werte klingen heller und schärfer. Bei Klavier und E-Piano wechseln je nach Anschlag die Aufnahmen. Über **Formen** regelst du Brillanz, Ausklang und Raum pro Spur. **Anschlag** bestimmt die Stärke der ausgewählten und der nächsten Noten. Beginne für eine ruhigere Melodie mit „Leise“ und betone einzelne Noten mit „Normal“ oder „Kräftig“.

### Lautstärkekurve

Auf jeder Spur kannst du die Lautstärke über die Zeit verändern, zum Beispiel gleichmäßig lauter werden lassen. Das geht mit Beat, Gesang, Keyboard, Melodievorlage und Notenspuren. Die Kurve findest du rechts in den Einstellungen der Spur, beim Gesang unter **Stimme**. Anfangs ist sie eine gerade Linie bei voller Lautstärke. Ziehe einen Punkt, klicke für einen neuen Punkt ins Feld und lösche ihn mit Rechtsklick. Fertige Formen sind **Gerade**, **Lauter**, **Leiser**, **Bogen**, **Welle** und **Pumpen**.

- Hast du einen Block in der Übersicht markiert, gilt die Kurve nur für ihn. Ohne Markierung gilt sie für alle Blöcke der Spur.
- Sie läuft einmal über den ganzen Block, bei Aufnahmen genauso wie bei Noten. Markierst du nur einen Teil eines Blocks, bekommt nur dieser Abschnitt die Kurve und wird dafür zu einem eigenen Block. Bei Noten liegt die Grenze immer zwischen den Tönen.
- Bei Aufnahmen zeigt die Wellenform, wie laut der Block an jeder Stelle ist, bei Noten eine Linie im Block.
- Beim Gesang wirkt sie nach Auto-Tune und Pegelanpassung. Der Hall wird mit der Stimme leiser und lauter, auch im Automix.
- Einzelne Noten formst du in der Piano-Roll mit **Kurve**. Dort läuft sie über jede markierte Note, sonst über die nächsten neuen. Die Form siehst du auch in den Noten selbst. Haben Noten in einem Block eigene Kurven, steht das in den Einstellungen der Spur, und **Notenkurven entfernen** löscht sie.
- Bei langen Noten verläuft die Kurve einer Note langsamer als bei kurzen. Anschwellen hörst du am besten bei gehaltenen Klängen wie Fläche, Bläser und Bass. Pluck, E-Piano und Drums klingen von selbst aus und lassen sich nur begrenzt anheben.

Projekte mit Kurven lassen sich mit Version 0.7.0 und älter nicht öffnen, mit Kurven über Notenblöcke nicht mit 0.8.11 und älter.

### Eigener Klang

Mit **Spur hinzufügen → Eigener Klang …** lädst du einen kurzen Sound bis 20 Sekunden als Instrument, zum Beispiel einen Vocal-Chop, einen Synthton oder ein Geräusch. In der Piano-Roll spielst du ihn dann auf allen Tasten wie mit einem Sampler. Höhere Töne spielen ihn schneller ab, tiefere langsamer. Songstudio schneidet Stille am Anfang und Ende ab, gleicht die Lautstärke an und erkennt den Grundton samt Feinstimmung. Auf dieser Taste klingt der Sound unverändert. Liegt die Erkennung daneben, stellst du den **Grundton** rechts in den Spureinstellungen ein. Geräusche ohne klare Tonhöhe liegen auf C4. Bei einer bestehenden Notenspur wählst du **Eigenen Klang laden …** rechts oder **Klang → Klang laden …** in der Piano-Roll. Eine Note spielt den Sound höchstens bis zu ihrem Ende plus Ausklang. Brillanz, Ausklang und Raum wirken wie bei den anderen Klängen. Der Sound wird im Projekt mitgespeichert. Solche Projekte brauchen mindestens Songstudio 0.6.0.

Markiere eine Passage mit **Auswählen** oder mit Umschalt und einem Rahmen im freien Raster. Die Pfeiltasten verschieben die Auswahl, Umschalt+↑ oder Umschalt+↓ versetzt sie um eine Oktave. Die Position der Noten bleibt beim Ändern des Ausklangs erhalten.

Alle Notenspuren verwenden denselben 4/4-Takt und starten bei 120 BPM. Stelle das Tempo passend zu deinem Beat ein. Aufnahmen und importierte Audiodateien behalten ihre Position und Geschwindigkeit. Speichere als `.songstudio`, damit die Noten bearbeitbar bleiben. Ältere Projekte verwenden beim Öffnen die neuen Klänge. Neu gespeicherte Projekte mit Notenspuren benötigen mindestens Songstudio 0.5.0. WAV und MP3 enthalten den fertigen Mix.

Beim ersten Öffnen siehst du dein Projekt sofort, die Töne der Notenspuren berechnet Songstudio im Hintergrund. Unten links zeigt ein Balken, wie weit das ist. Danach liegen der fertige Song und seine Notenclips in `%LOCALAPPDATA%\Songstudio\Klangspeicher`, damit das gespeicherte Projekt beim nächsten Öffnen gleich spielbereit ist. Der Ordner wird höchstens 400 MB groß. Du kannst ihn jederzeit löschen, deine Projekte stecken nicht darin.

### Instrumentenaufnahmen

Das Klavier ist ein Yamaha-Flügel, aufgenommen von Alexander Holm, für SFZ aufbereitet von kinwie. [Salamander Grand Piano V3](https://github.com/sfzinstruments/SalamanderGrandPiano) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) · [Bearbeitungen und Quellen](Studioquelle/medien/Klavier.txt)

E-Piano und Wurli verwenden Aufnahmen von Greg Sullivan, für SFZ aufbereitet von kinwie. [Greg Sullivan’s E-Pianos](https://github.com/sfzinstruments/GregSullivan.E-Pianos) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) · [Bearbeitungen und Quellen](Studioquelle/medien/E-Pianos.txt)

Die Saiteninstrumente verwenden FreePats-Aufnahmen von Andrea Biasior und Roberto. [Bass Guitar YR](https://freepats.zenvoid.org/ElectricGuitar/clean-electric-bass.html) · [Spanish classical guitar](https://freepats.zenvoid.org/Guitar/acoustic-guitar.html) · [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) · [Bearbeitungen](Studioquelle/medien/Saiten.txt)

Startpunkt, Stimmung und Pegel jeder Aufnahme stehen in `Studioquelle/medien/Abgleich.json`. Nach Änderungen an den Klangbanken schreibt `Studioquelle/klangabgleich.py` diese Datei neu.

## Stimme und Effekte

Beim Laden oder Aufnehmen von Gesang passt Songstudio den Pegel jedes Takes an die gleichzeitig spielende Musik an. Die Originalaufnahme bleibt erhalten. **Auto-Pegel · Korrektur** regelt die Lautstärke relativ zum automatischen Vorschlag. Über **Stimme → Mehr → Pegel zur Musik** kannst du den Abgleich ausschalten.

Wähle die Gesangsspur und starte unter **Stimme** mit **Natürlich**. Unter **Mehr** findest du die Tonart, die Melodievorlage und weitere Klangregler. Markiere einen Refrain und aktiviere **Loop** mit **L**. Der Regler **Original / Auto-Tune** unten macht die Bearbeitung beim Abspielen hörbar. Der Export übernimmt seine Stellung: Ganz links exportierst du das Original, ganz rechts die Fassung mit Auto-Tune und dazwischen genau die gehörte Mischung. Für den vollständig gemasterten Referenz-Automix wähle **Datei → Exportklang vorhören**. Danach spielt Songstudio diesen Master, und der Export übernimmt ihn, solange du nichts änderst. **Spur ohne Effekte** deaktiviert die Bearbeitung einer einzelnen Spur auch im Export.

Über **Stumm** kannst du die Melodievorlage mithören. **Aktiv** bestimmt unabhängig davon, ob sie zur Tonhöhenkorrektur dient. Die Vorlage selbst bleibt aus dem Export heraus. In den **Einstellungen** kannst du Eingang und Ausgang für Aufnahme und Wiedergabe auswählen.

Klicke oben auf den Clipnamen zum Markieren oder links auf den Spurnamen für alle Clips dieser Spur. Ziehe am jeweiligen Namen, um die Auswahl zu verschieben. Ein Klick in die Wellenform oder auf eine leere Stelle setzt den Startpunkt. Dort beginnt die Wiedergabe, und dorthin kehrt sie nach dem Stoppen zurück. Beim Abspielen bleibt er als grüne gestrichelte Linie sichtbar, die weiße Linie zeigt die laufende Stelle. Ein Klick während der Wiedergabe unterbricht nichts und legt nur fest, wo es beim nächsten Mal losgeht. Ein Klick oben in die Zeitleiste springt sofort dorthin und spielt weiter.

**Pause** neben Stopp oder die Taste **P** hält den Song an. P oder die Leertaste setzt genau dort fort, der Stopp-Knopf springt zum Startpunkt zurück. In der Pause kannst du bearbeiten, und ein Klick in die Zeitleiste verschiebt die Stelle. **Stumm** und **Solo** schließen sich auf einer Spur gegenseitig aus.

**Natürlich** korrigiert die Mitte gesungener Töne. Bei kurzen Silben, Glissandi und unsicherer Tonhöhe greift es weniger ein. Ohne Melodievorlage hilft die Begleitung bei der Notenwahl. Bei Notenspuren nutzt Songstudio direkt die eingezeichneten Noten: Sie bestimmen die Tonart, und Auto-Tune kennt an jeder Stelle den gespielten Akkord. Kick, Clap, Hi-Hat und Crash zählen dabei nicht mit. Änderst du die Noten, passt sich Auto-Tune an. Sauber gesungene Töne bleiben auch dann erhalten, wenn in der Begleitung eine Nachbarnote dominiert. **Pop** zieht stärker nach. **Hart** bei 100 % bleibt für einen bewusst deutlich hörbaren Effekt verfügbar.

Unter **Effekte** kannst du Stereo-Hall und Chor unabhängig dosieren oder **Breiter Refrain** auswählen. Die vier leicht versetzten Begleitstimmen folgen der Hauptstimme im Unisono. Die Einstellungen gelten für die gesamte Spur. Für einzelne Abschnitte kannst du mit Strg+D eine Auswahl auf eine eigene Spur kopieren und sie im Original mit Entf löschen.

## Aus dem Quellcode starten

Die folgenden PowerShell-Befehle laufen im Stammverzeichnis des Repositorys unter Windows x64 mit Python 3.12. Für den Referenz-Automix muss `ffmpeg.exe` beim Start aus dem Quellcode über den PATH erreichbar sein.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\Studioquelle\requirements.txt
.\.venv\Scripts\python.exe .\Studioquelle\songstudio.py
```

## Tests und Windows-Build

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .\Studioquelle\tests
.\Studioquelle\Bauen.ps1 -Python (Resolve-Path .\.venv\Scripts\python.exe).Path -FFmpegOrdner 'C:\Tools\ffmpeg'
```

Songstudio braucht von FFmpeg nur Ton. `bash Studioquelle/ffmpeg-bauen.sh ARBEITSORDNER` baut in Git Bash eine passende kleine Fassung unter LGPL 2.1 nach `StudioLaufzeit/ffmpeg`, die der Build von selbst findet. Dann entfällt `-FFmpegOrdner`. Du kannst stattdessen eine fertige statische Windows-x64-Distribution mit `bin/ffmpeg.exe` und `LICENSE` angeben, sie macht die App aber rund 80 MB größer. [FFmpeg für Windows](https://www.gyan.dev/ffmpeg/builds/)

Der Build erzeugt unter `Studioquelle/build/dist` den fertig entpackten Ordner `Songstudio` für das Setup und die portable `Songstudio.exe`.

Mit dem zusätzlichen Parameter `-Installer` baut das Skript auch `Songstudio-Setup.exe` mit Inno Setup 6. Für ein Release die Versionsnummer in `Studioquelle/version.py` setzen und `Songstudio-Setup.exe` und `Songstudio.exe` unter dem Tag `vX.Y.Z` veröffentlichen. Die Updateprüfung verwendet das neueste stabile Release mit diesem Setup-Dateinamen.

Bei 100 % Stärke im reinen Tonartmodus verwendet Songstudio x42-Autotune. [Lizenz](Studioquelle/x42/COPYING) · [Zugehöriger Quellstand](https://github.com/x42/fat1.lv2/tree/96b3da42673b8bb270e49acc6727ee7f9d53a20d)
