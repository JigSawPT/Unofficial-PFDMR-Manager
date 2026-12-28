# Unofficial PFDMR Manager

[English](README.md)

**Setz dein Headset auf, um es zu genießen. Alles andere erledigst du am PC.**

Lass deine Play For Dream MR auf dem Schreibtisch liegen und bediene sie vom PC aus, mit Maus, Tastatur oder Gamepad: Apps öffnen, Einstellungen ändern, eine App installieren, ein PC-VR-Spiel zum Laufen bringen.
Wenn du das Headset aufsetzt, ist es bereit. Während du PC VR spielst, bleibt der Manager im Hintergrund, hält das WLAN des Headsets wach und hilft Steam Link, sich zu erholen, wenn es hängt.

Kostenlos und Open Source. Kein Root, keine veränderten Apps, nichts wird geflasht.

> Nicht von Play For Dream entwickelt, unterstützt oder befürwortet.

## Was er kann

**Wolltest du schon mal das Home und die Apps des Headsets vom PC aus bedienen, mit Maus und Tastatur?**

Der **Cursor mode** (Cursormodus) zeigt das Home auf deinem PC, und du kannst es mit der Maus anklicken. Öffne Apps, scrolle durch den App Store, ändere Android-Einstellungen, tippe mit deiner Tastatur.
Wenn eine 2D-App offen ist, erscheint über dem Bild ein Knopf mit ihrem Namen. Drück darauf, und die App wird gerade und live angezeigt, wie ein Fenster auf deinem PC: klicken, ziehen, scrollen, tippen und zwischen PC und App kopieren und einfügen.
Wenn Android oder das Headset eine Frage stellt, kannst du sie am PC lesen und beantworten.

**Hast du schon mal Steam Link geöffnet und bist in seinem Fenster hängen geblieben, ohne je bei SteamVR anzukommen? Oder hat sich das ganze Headset neu gestartet?**

Lass den Manager geöffnet, während du PC VR spielst, und er hilft, beides zu verhindern. [Mehr im Benutzerhandbuch](docs/user-guide.de.md#pc-vr).

**Wolltest du schon mal eine VR-App auf dem Headset testen, ohne es aufzusetzen oder die Controller anzufassen?**

Der **Motion controllers mode** (Modus mit Bewegungscontrollern) stellt zwei virtuelle Controller im Headset bereit.
Du zielst, drückst und bewegst dich mit Maus, Tastatur oder Gamepad deines PCs und siehst das Ergebnis am PC.
Wie gut das klappt, hängt von der App ab.

**Wolltest du schon mal ein SteamVR-Spiel prüfen und richtig einrichten, bevor du das Headset aufsetzt?**

**PC VR Direct** verbindet das Headset über Steam Link oder Virtual Desktop und zeigt das Spiel auf einem PC-Monitor.
Es kann außerdem zwei virtuelle Controller zu SteamVR hinzufügen, sodass du das Spiel mit Maus, Tastatur oder Gamepad deines PCs statt mit den Controllern des Headsets testest.
Geh durch die Menüs, ändere die Einstellungen und setz das Headset auf, wenn alles bereit ist.

**Hast du schon mal die WLAN-Verbindung zum Headset verloren und musstest von vorne anfangen?**

Das Headset vergisst deinen PC nach einer Woche ohne USB-Kabel und schaltet seine kabellose Verbindung jedes Mal ab, wenn sein WLAN abbricht oder es neu startet.
Der Manager kümmert sich um beides, sodass dein PC das Headset in den Netzwerken, in denen du es schon benutzt hast, von selbst wiederfindet.
Ist die Verbindung bereits verloren, stellt **Pair Wi-Fi by USB** (WLAN per USB koppeln) sie mit dem Kabel wieder her, und **Pair by code** (mit Code koppeln) ohne Kabel.

**Wolltest du schon mal mehr Kontrolle über den Akku und den Stromverbrauch deines Headsets?**

Lege ein Ladelimit fest, wähle, wie viel Rechenleistung genutzt wird, speichere eigene Energieprofile oder wähle einen von drei Modi:

- **Default** für 3D-Spiele auf dem Headset.
- **Eco** für PC-VR-Streaming.
- **Ultra eco** für 2D-Apps und leichtes Video.

Der Manager kann deinen Modus auch nach einem Neustart des Headsets wieder anwenden, bei niedrigem Akkustand mehr Strom sparen (experimentell) und dich warnen, wenn das Ladegerät langsam lädt, mit Hinweisen, was zu tun ist.

**Wolltest du schon mal, dass dein Headset bereit ist, bevor du es überhaupt in die Hand nimmst?**

Wecke es vom PC aus auf, prüfe Akku und Verbindung, öffne eine App und bereite SteamVR vor.

- **Beschlagen die Linsen?** Headset Care wärmt das vordere Visier ein paar Minuten lang an, bevor du das Headset aufsetzt. Die Bildschirme bleiben beim Aufwärmen aus, oder an, wenn es schneller gehen soll, und es hört von selbst auf, wenn du das Headset aufsetzt.
- **Hast du es schon mal ausgeschaltet vorgefunden, für deinen PC unerreichbar?** Overnight always-on (über Nacht immer an) verhindert, dass sich das Headset im Schlaf ausschaltet, und hält sein WLAN aktiv, sodass dein PC es auch am Morgen noch erreicht.

**Hattest du schon mal das Gefühl, dass der Horizont im Headset leicht schief ist?**

**Level headset view** (experimentell) richtet ihn im Headset gerade, bis zu 2° in jede Richtung. Im Steuerungsfenster heißt das **Adjust horizon in headset** (Horizont im Headset anpassen). Die Neigung, die du siehst, kann sich trotzdem noch ändern, wenn du den Kopf drehst.
Und wenn das Headset schräg auf deinem Schreibtisch liegt, richtet **Straighten picture on PC** (Bild am PC gerade richten) das Bild auf deinem PC aus, und deine Klicks folgen mit.

**Wolltest du schon mal genau sehen, was das Headset anzeigt?**

- Sieh das linke Auge in 2D oder beide Augen in 3D Half SBS, über WLAN oder USB.
- Wähle die Spiegelung. **Raw**, die Voreinstellung, ist schärfer und schont das Headset und das WLAN, aber die Startbildschirme mancher Spiele erscheinen darin nicht. **Standard** zeigt alles genau so, wie es im Headset erscheint.
- Wähle aus sechs Bildgrößen, bis zur größten, die das Headset liefert.
- Höre den Ton des Headsets an deinem PC, mach Screenshots und nimm zehn Sekunden lange Videos auf.
- Schalte die Displays des Headsets aus, während es auf dem Schreibtisch liegt.

**Wolltest du schon mal Headset-Einstellungen ändern, ohne dich in VR durch Menüs zu wühlen?**

Ändere sie vom PC aus, in einem einzigen Fenster: Renderauflösung, Bildwiederholrate des Home, wie stark das Home den Raum ersetzt, Lautstärke, Sicherheitsgrenze, Anzeige des Sichtfelds, Bewegungsausgleich, Low Light Mode und wann es sich im Schlaf ausschaltet.
Außerdem bekommst du ein paar Dinge, die das Headset nicht hat:

- **Ein leichteres Home.** Ein kleineres Home-Bild verlangt dem Headset weniger ab. Text im Home wird etwas weicher.
- **Ein besseres Bild auf deinem PC.** Wähle, wie viel von deinem WLAN das Bild nutzen darf. Und wenn Bilder zu spät ankommen, wähle zwischen einem flüssigeren Bild und einem mit weniger Verzögerung.
- **Live-Messwerte.** Sieh den Akkustand des Headsets und der Controller, die Bildrate, die Temperatur und wie schnell der Akku lädt oder sich entlädt. Du kannst die Messwerte des Headsets in einer Datei speichern und später vergleichen.

**Wolltest du schon mal Steam Link ohne Store installieren oder aktualisieren?**

Der Manager verwendet die Steam-Link-APK, die Valve innerhalb von SteamVR auf deinem PC mitliefert.
Nichts wird heruntergeladen, nichts wird verändert, die Signatur wird geprüft, deine App-Daten bleiben erhalten.
Ein kleiner Punkt am Knopf zeigt dir, wenn SteamVR eine neuere Version hat als das Headset.
Wenn sich ein neues Steam Link nicht verbinden will, kann derselbe Knopf eine frühere Version wiederherstellen, die der Manager gespeichert hat.

**Wolltest du schon mal eine App installieren und sie gleich ausprobieren?**

Zieh eine APK auf den Manager: Er sichert die bereits installierte Version, installiert die neue, öffnet sie auf dem Headset und macht sie bereit zur Steuerung vom PC aus.
In derselben Liste lassen sich Apps auch entfernen, mit einem zweiten Klick zur Bestätigung.

**Wolltest du schon mal deinen PC weiter nutzen, während du das Headset steuerst?**

Das Steuerungsfenster kann in der Windows-Sandbox laufen (experimentell). Dafür brauchst du Windows Pro, wo du die Windows-Sandbox einmal in den Windows-Features aktivierst.
Deine eigene Maus und Tastatur bleiben frei für deine Arbeit. Das Bild ist dort langsamer.

## Der Manager im Headset

Der Manager hat auch eine eigene App für das Headset. Sie ist optional und öffnet sich als Fenster im Home des Headsets, sodass du sie benutzen kannst, während du das Headset trägst:

- Öffne deine Apps aus einem Raster.
- Öffne Steam Link mit dem Schutz des Managers vor Neustarts des Headsets.
- Richte den Horizont gerade, während du ihn ansiehst (**Level headset view**).
- Halte das WLAN des Headsets ständig wach, damit auch andere Streaming-Apps weniger ruckeln.
- Beseitige eine hängende Lost-Tracking-Meldung.

Sie kommt von selbst zurück, wenn du ein VR-Spiel verlässt. Installiere sie am PC über **Manager → Headset app**. Öffne nach jedem Neustart des Headsets einmal den Manager auf deinem PC; von da an funktioniert die Headset-App auch bei ausgeschaltetem PC. Mehr im [Benutzerhandbuch](docs/user-guide.de.md#der-manager-im-headset).

## Was er noch kann

**Sharper picture through Steam Link** (schärferes Bild über Steam Link). Ein Kästchen in **PC VR Direct**, standardmäßig aus. SteamVR sendet dann 1920 Pixel pro Auge statt der bei Steam Link üblichen 1536, mit bis zu 400 Mbps und eigener Nachschärfung: Feiner Text und Kanten sehen deutlich schärfer aus. In unserem Test blieb das Bild bei 80 Bildern pro Sekunde, mit etwa 1 ms mehr Verzögerung. Es braucht ein starkes WLAN in der Nähe des Headsets und verlangt deiner Grafikkarte und dem Headset mehr ab: Wenn das Bild ruckelt oder zerfällt, entferne den Haken.

**Lost Tracking behoben, ohne das Headset zu tragen.** Hängt das Headset auf einer Lost-Tracking-Karte fest, behebt der Manager das beim Start einer Sitzung. In Sitzungen mit Cursor mode, Motion controllers mode und Spiegelung behebt er es auch von selbst, wenn die Karte 15 Sekunden lang stehen bleibt, und der Knopf **Fix tracking** (Tracking reparieren) behebt es sofort.

**Eine Ansicht, die stillhält.** Ein Headset, das auf dem Schreibtisch liegt, dreht seine Ansicht langsam von selbst. Der Manager stoppt das, sogar in einem dunklen Raum, sodass das Home und deine App vor dir bleiben. Im Home kannst du die Ansicht auch mit der Maus oder mit Q und E drehen und sie mit einem Knopf zurückholen.

**Apps laufen weiter, ohne dass du das Headset trägst.** Während einer Sitzung laufen Apps weiter, während das Headset auf deinem Schreibtisch liegt, und auch, wenn du es nach dem Tragen abnimmst. In den **Headset settings** (Headset-Einstellungen) kannst du wählen, dass sie beim Abnehmen pausieren, oder dass Apps dein Blinzeln sehen, während du es trägst (experimentell).

**WLAN-Verbindungstest.** Vergleiche in den **Headset settings** Ping und kurze Datenaussetzer mit und ohne die gewählte WLAN-Einstellung und sieh, ob niedrige Latenz in deinem Netzwerk hilft. Wenn du keine Dream Box benutzt, kannst du auch die Suche des Headsets nach einer solchen während Sitzungen pausieren.

**Ein Gamepad in 2D-Apps.** Benutze das Gamepad deines PCs in den 2D-Android-Apps des Headsets.

**Läuft im Hintergrund.** Schließ das Fenster, und der Manager läuft als Symbol neben der Uhr weiter. Er kann mit Windows starten, und jedes seiner Fenster öffnet sich auf dem Monitor, den du wählst.

**Bildschirme früher aus am Ladegerät (experimentell).** Eine Option in den **Headset settings**, standardmäßig aus: Wenn das Headset am Ladegerät aufwacht und niemand es trägt, sollen die Bildschirme nach etwa 20 Sekunden ausgehen. Nützlich, wenn **Screen off after** (Bildschirm aus nach) lang eingestellt ist. Es kann auch helfen, die Bildschirme vor Einbrennen zu schützen (nicht getestet).

**Fast jede Korrektur hat ihren eigenen Schalter.** Manches, was der Manager tut, umgeht nur Fehler in der Headset-Software, in Steam Link, SteamVR oder Virtual Desktop. **Manager → Manager functions and fixes** (Funktionen und Korrekturen des Managers) listet jede einzeln auf: was passiert, was der Manager tut und wo wir es gesehen haben. Wenn eine neue Version das Problem behebt, schalte diese Korrektur aus. Mit **Turn all fixes off** (alle Korrekturen ausschalten) kannst du eine neue Version so ausprobieren, wie sie ist. Vier automatische Aktionen haben keinen Schalter; der letzte Tab erklärt sie.

**Kommandozeile.** Das meiste von oben geht auch in einem Terminal mit `pfdm.ps1`, mit JSON-Ausgabe für deine eigenen Skripte. Im Ordner des Managers listet `powershell -ExecutionPolicy Bypass -File pfdm.ps1 help` auf, was er kann.

## Was wir bewusst nicht gebaut haben

Vollständige App-Verwaltung, das Headset-Mikrofon am PC und eine Leistungsanzeige (HUD) im Headset gibt es bereits in anderen Werkzeugen aus der Community. Benutze sie zusammen mit dem Manager.

## Was du brauchst

- Eine Play For Dream MR mit Firmware `D3_4.7.0.191` oder `D3_4.7.0.190`. Bei anderer Firmware warnt der Manager und lässt es dich versuchen; siehe [Eine Headset-Firmware, mit der dieser Manager nicht getestet wurde](docs/user-guide.de.md#eine-headset-firmware-mit-der-dieser-manager-nicht-getestet-wurde).
- Einen Windows-11-PC (64-Bit) im selben WLAN wie das Headset.
- Ein USB-Datenkabel für die erste Verbindung, oder **Pair by code**, wenn du keines hast.
- Im Headset aktiviertes USB Debugging: Settings → General → About → Developer Mode → USB Debugging.

Der Manager braucht außerdem die .NET 8 Desktop Runtime von Microsoft (oder eine neuere). Wenn dein PC sie nicht hat, fragt der Manager einmal und installiert sie, und Windows fragt nach deiner Erlaubnis.

## Erste Schritte

| Download | Größe | Was dich erwartet |
|---|---|---|
| `PFDM-Manager-program.zip` | Etwa 6 MB | Lädt die benötigten Werkzeuge (etwa 430 MB) herunter, wenn du ihn zum ersten Mal öffnest. |
| `PFDM-Manager-offline.zip` | Etwa 310 MB | Fast alles ist enthalten, auch .NET, aber dieser PC braucht einmal Internet: Es fehlen nur noch drei Downloads, zusammen etwa 191 MB (PyAV, FFmpeg und Android-APK-Werkzeuge). Sie sind aus Lizenzgründen nicht im ZIP. |

1. Lade eine der beiden Dateien herunter. Klick vor dem Entpacken mit der rechten Maustaste auf das ZIP, wähle **Eigenschaften** (Properties), setz den Haken bei **Zulassen** (Unblock) und drück **OK**. Das verhindert die Warnung „Der Computer wurde durch Windows geschützt“ („Windows protected your PC“), wenn du das Programm öffnest. Entpacke es dann an einem beliebigen Ort.
2. Öffne `Start-PFDM-Manager.cmd` (Doppelklick). Beim ersten Mal installiert es .NET, falls dein PC es braucht, und richtet die eigenen Werkzeuge des Managers in seinem Ordner ein. Es lädt sie bei ihren Herausgebern herunter und prüft jede Datei. Mit dem Offline-ZIP und ohne Internet setz den Haken bei **Work offline** (offline arbeiten) und drück **Prepare tools** (Werkzeuge vorbereiten): Der Manager öffnet sich und bietet diese drei Downloads an, wenn du sie zum ersten Mal brauchst. Das kleine ZIP braucht beim ersten Mal Internet.
3. Folge der Einrichtungshilfe: Steck das USB-Kabel ein, drück **Install USB driver** (USB-Treiber installieren; Windows verlangt Administratorrechte), erlaube diesen PC im Headset, koppel das WLAN, zieh das Kabel ab, sieh das Bild des Headsets. Ohne Kabel nimm **Pair by code**; dafür ist kein Treiber nötig.
4. Wenn Windows fragt, ob das adb des Managers das Netzwerk benutzen darf, wähle **Zulassen** (Allow), sonst kann der Manager das Headset nicht über WLAN finden.

Vielleicht musst du das Headset aufsetzen, um eine Berechtigung zu bestätigen. Du kannst die Einrichtungshilfe jederzeit mit **Setup guide** wieder öffnen.

**Wenn Windows dich warnt.** Der Manager ist freie Software und nicht mit einem Herausgeberzertifikat signiert, deshalb kennt Windows ihn noch nicht. Zeigt Windows „Der Computer wurde durch Windows geschützt“ („Windows protected your PC“) an, drück **Weitere Informationen** (More info) und dann **Trotzdem ausführen** (Run anyway). Zeigt es „Datei öffnen – Sicherheitswarnung“ („Open File - Security Warning“) an, drück **Ausführen** (Run). Wenn die Intelligente App-Steuerung (Smart App Control) ihn blockiert, lies zuerst [Ehrliche Grenzen](#ehrliche-grenzen).

## Das Hauptfenster

| Karte | Wofür sie da ist |
|---|---|
| **Headset connection** | WLAN oder USB, **Pair Wi-Fi by USB** und **Pair by code** |
| **Picture, tracking and sound** | Einstellungen für Spiegelung, Steuerung und PC VR auf diesem PC: 2D oder 3D, Tracking, Bildrate, Spiegelung Raw oder Standard, Qualität, Ton |
| **See or control the headset** | **Start mirroring** (nur ansehen), **Cursor mode** für Home und 2D-Apps, **Motion controllers** für immersive Apps |
| **PC VR games on this PC** | **PC VR Direct**: PC-VR-Spiele über SteamVR oder Virtual Desktop öffnen und steuern |
| **Apps on the headset** | Apps öffnen, eine APK installieren oder aktualisieren, Steam Link aktualisieren |

Unter den Karten: **Headset settings** und das Menü **Manager**. Ganz unten: **Stop session** (Sitzung beenden), **SOS · recovery controls** (Notfallsteuerung) und **Take back headset control (Ctrl+Alt+F10)** (Steuerung des Headsets zurückholen).

**Das Headset zurückbekommen.** **Stop session** beendet die Sitzung und stellt die Einstellungen wieder her, die sie geändert hat. Wenn etwas schiefgeht, holt **Take back headset control** oder Ctrl+Alt+F10 das Headset sofort zurück: Es gibt die PC-Maus frei, stoppt unsere Hilfsprogramme, geht zum Home, schaltet Tracking und Displays wieder ein und stellt das Hand-Tracking so wieder her, wie es war.
Wenn der Manager oder der PC mitten in einer Sitzung ausfällt, stellt das Headset Tracking, Hand-Tracking und seine Sensoren innerhalb von etwa 15 Sekunden selbst wieder her, und beim nächsten Öffnen des Managers bietet er an, auch den Rest wieder so herzustellen, wie er war.

Die ausführliche Anleitung steht im [Benutzerhandbuch](docs/user-guide.de.md).

## Gut zu wissen

- **Manche Aktionen brauchen eine kleine Hilfs-App auf dem Headset** (`pt.pfdm.standaloneinput`). Das Steuern des Headsets mit Maus und Tastatur braucht sie, und auch das Wiederfinden des Headsets, nachdem sein WLAN abgebrochen ist. Der Manager fragt zuerst und installiert sie nur, wenn du auf Continue drückst. Beim ersten Verbinden mit Steam Link installiert der Manager Steam Link noch einmal über sich selbst, damit es die Berechtigungen bekommt, die es verlangt; seine Daten bleiben. Deine anderen Apps werden weder verändert noch entfernt.
- **Deine echten Controller benutzen.** Bei Firmware 191 kannst du die echten Controller laden lassen, während du die virtuellen benutzt. Nimm einen echten Controller in die Hand, und er übernimmt die Steuerung. Wenn der Manager dich bittet, einen auszuschalten, halte seine Menu-Taste ein paar Sekunden lang gedrückt. Das Hand-Tracking ist aus, solange die virtuellen Controller laufen, und kommt zurück, wenn du sie beendest.
- **Manche Spiele werden über den Debugger von Android gesteuert.** Bei einigen Spielen hängt der Manager den Debugger an das laufende Spiel und lädt seine eigene Eingabebibliothek. Die Dateien des Spiels werden nicht verändert.
- **Das kabellose Debugging bleibt eingeschaltet.** Der Manager spricht mit dem Headset über das kabellose Debugging von Android. Nur ein PC, den du im Headset autorisiert hast, kann es nutzen, aber es ist in jedem Netzwerk erreichbar, mit dem sich das Headset verbindet. Schalte USB Debugging im Headset aus, bevor du es in ein Netzwerk mitnimmst, dem du nicht vertraust.
- **Dein PC bleibt erlaubt.** Android vergisst einen PC nach einer Woche ohne USB-Kabel. **Keep this PC allowed** (diesen PC erlaubt lassen) schaltet das im Headset ab, für jeden PC, den du autorisiert hast. Es ist von Anfang an eingeschaltet: Der Manager sagt es dir beim ersten Öffnen, und du kannst es dort ausschalten. Details stehen in den [Sicherheitshinweisen](docs/limites.md#security-notes).
- **Werkzeuge, die er in seinen eigenen Ordner herunterlädt:** scrcpy mit dem mitgelieferten adb (Genymobile), die Android build-tools (Google), FFmpeg, Python mit drei Modulen (Pillow, PyAV und NumPy) und eine Java-Laufzeitumgebung. Im Offline-Paket sind sie schon enthalten, außer PyAV, FFmpeg und den Android build-tools. Versionen und Lizenzen stehen in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Der eigene Code des Managers steht unter der MIT-Lizenz: siehe [LICENSE](LICENSE).
- **Quellcode der freien Softwareteile.** Die Java-Laufzeitumgebung im Offline-Paket steht unter der GPL (mit der Classpath Exception): Wir bieten ihren Quellcode schriftlich an, und Adoptium veröffentlicht ihn ebenfalls. PyAV und FFmpeg (GPL) werden bei ihren eigenen Herausgebern heruntergeladen, und die Bibliotheken in scrcpy stehen unter der LGPL. Siehe *Offer of source code* in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md#offer-of-source-code-gpl-and-lgpl-parts).
- **Bevor du den Ordner des Managers löschst,** drück **Manager → Remove everything the Manager added to this PC** (alles entfernen, was der Manager diesem PC hinzugefügt hat). Es listet auf, was der Manager außerhalb seines Ordners hinzugefügt hat, und entfernt es, mit einer einzigen Windows-Abfrage. Der USB-Treiber bleibt, außer du setzt den Haken bei **Also remove the USB driver** (auch den USB-Treiber entfernen), weil andere Android-Werkzeuge ihn vielleicht benutzen. Den Ordner schon gelöscht? Ein kleines Skript findet dieselben Dinge: siehe [What stays on this PC](docs/limites.md#what-stays-on-this-pc).

## Ehrliche Grenzen

- Für die Play For Dream MR mit Firmware 191 und 190 gemacht, von einer einzelnen Person: Rechne mit Ecken und Kanten.
- Er arbeitet um die Software des Headsets herum, statt sie zu verändern. Ein Firmware-Update kann dazu führen, dass eine Korrektur nicht mehr funktioniert, bis der Manager nachzieht.
- Virtuelle Controller funktionieren nicht in jeder App gleich. Das Zielen auf bewegte Ziele in Spielen ist noch nicht zuverlässig.
- Das Bild auf dem PC kommt mit Verzögerung an.
- Die Intelligente App-Steuerung (Smart App Control) von Windows blockiert Programme, die nicht von einem vertrauenswürdigen Herausgeber signiert sind und die Microsoft noch nicht kennt. PFDM Manager ist nicht signiert, daher blockiert Windows ihn, wenn die Intelligente App-Steuerung eingeschaltet ist, und das Startfenster des Managers sagt das auch. Die einzige Möglichkeit, ihn auszuführen, ist, die Intelligente App-Steuerung auszuschalten (Windows-Sicherheit > App- und Browsersteuerung > Einstellungen für die Intelligente App-Steuerung). Das ist deine Entscheidung. Unter einem aktuell gehaltenen Windows 11 kannst du sie später an derselben Stelle wieder einschalten; bei älteren Versionen lässt sie sich nicht wieder einschalten, ohne Windows neu zu installieren. Der Manager ändert diese Einstellung nie.
- Getestet auf einem Windows-11-PC und einer sauberen virtuellen Maschine, mit einem Headset. Wenn etwas kaputtgeht, sag uns bitte Bescheid: Eröffne ein GitHub-Issue in diesem Repository oder schreib auf dem Discord von Play For Dream. **Manager → Save logs for a problem report…** (Protokolle für eine Problemmeldung speichern) erstellt ein ZIP zum Anhängen, aus dem deine persönlichen Daten entfernt sind. Sicherheitsprobleme: siehe [SECURITY.md](SECURITY.md).

Die vollständige Liste steht unter [bekannte Grenzen](docs/limites.md).

## Geplant

Nicht in dieser Version:

- **Alternative Home-Umgebungen:** Wähle im Manager ein anderes Home für das Headset und kehre zum Original zurück, wann du willst.
- **Fenster im Home mit der Maus verschieben:** Greif ein Fenster an seiner Leiste, um es zu verschieben, hol es mit dem Rad näher heran oder schieb es weiter weg, und dreh oder vergrößere es mit Shift und dem Rad.
- **Andere PC-VR-Streaming-Apps:** mit anderen Wegen, PC VR aufs Headset zu streamen, zusammenarbeiten, so wie es der Manager schon mit Steam Link und Virtual Desktop tut.
- **Controller-Vibration, die nicht aufhört:** In manchen PC-VR-Spielen läuft eine Vibration weiter, bis die nächste kommt. Eine Möglichkeit, sie vom PC aus zu stoppen, ohne das SteamVR-Menü zu öffnen.
- **DeoVR-Fernsteuerung:** In DeoVR vom PC aus abspielen, pausieren und springen, über die eigene Fernsteuerungseinstellung von DeoVR. Es funktioniert, hat aber noch keinen Knopf; sag uns, ob du es nutzen würdest.

## Für Entwickler

| Pfad | Zweck |
|---|---|
| [`HeadsetLauncher/`](HeadsetLauncher/README.md) | Das Windows-Programm und der Python-Teil, der das Headset anzeigt und steuert |
| `.tools/` | Skripte, mit denen es mit dem Headset spricht, und jene, die die anderen Werkzeuge herunterladen |
| `docs/` | Benutzerhandbuch, bekannte Grenzen und ein Schnellstart für KI-Agenten |

Baue das Programm mit `powershell -NoProfile -ExecutionPolicy Bypass -File HeadsetLauncher/Build.ps1` (.NET 8 SDK). Am Ende führt es den eigenen Selbsttest des Programms aus. Die vollständigen Testsuiten sind nicht in diesem Repository: Die meisten brauchen das Headset und den PC, für die sie geschrieben wurden.

Root, das Entsperren des Bootloaders, das Flashen von Firmware und Änderungen an APKs von Drittanbietern gehören nicht zu diesem Projekt.

## Dokumentation

| Dokument | Inhalt |
|---|---|
| [Benutzerhandbuch](docs/user-guide.de.md) | Wie du jedes Fenster benutzt |
| [Was sich in jeder Version geändert hat](CHANGELOG.md) | Eine oder zwei Zeilen zu jeder Version, die neueste zuerst |
| [Bekannte Grenzen](docs/limites.md) | Was nicht funktioniert, was noch offen ist, und die Sicherheitshinweise |
| [Schnellstart für KI-Agenten](docs/ai-quickstart.md) | Ein PC-VR-Spiel aus einem anderen Projekt heraus starten und prüfen |
| [Sicherheit](SECURITY.md) | Wie du ein Sicherheitsproblem meldest |
