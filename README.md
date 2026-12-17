# web-cam-upload

Foto-Aktion für den Aktionsstand: Foto aufnehmen → QR-Code erscheint → Besucher scannen ihn mit dem eigenen Handy und landen auf einer Seite mit **Vorschau, Filtern und Download-Button**.

- **Alles wird am Laptop gesteuert.** Das Handy ist nur eine externe Kamera (Livebild, Auslösen und Kamerawechsel kommen vom Laptop). Ausgelöst wird mit der **Enter-Taste** oder dem Auslöseknopf im Admin-Fenster (wenn die Laptop-Seite geöffnet ist).
- **Funk-Auslöser:** Im Admin-Fenster unten im Kasten „Kamera verwenden“ auf **Funk-Auslöser anlernen** klicken und die Taste am Auslöser (z. B. Presenter, Bluetooth-Fernauslöser) drücken. Die Taste wird gespeichert und löst danach genauso aus wie Enter (Enter bleibt immer aktiv). Sie wirkt, wenn das Admin-Fenster oder die Laptop-Seite im Vordergrund ist. Mit **✕** wird sie entfernt. Esc bricht das Anlernen ab.
- **Fernsteuerung:** Im Admin-Fenster oben **📱 Fernsteuerung** öffnet einen QR-Code. Mit dem eigenen Handy (selbes WLAN) scannen: Dort kann man auslösen und Fotos ansehen und löschen. Der Link hat einen eigenen Schlüssel (nicht der der Handy-Kamera), die Seite geht nur im WLAN, nicht über den Tunnel.
- **Standardkamera:** Im Admin-Fenster über **Einstellungen** eine Standardkamera festlegen. Sie wird sofort aktiviert und lokal gespeichert (`.camera-settings.json`), damit sie beim nächsten Start wieder ausgewählt wird.
- **Wintermodus:** Unter **Einstellungen** Schneeflocken, einen frostigen Rand und ein eigenes Winter-Rentier auf der Laptop-Anzeige ein- oder ausschalten. Die Einstellung bleibt nach einem Neustart erhalten; der QR-Code wird nicht verdeckt.
- **Für den Stand gebaut:** Ist das Handy (quer gehalten) verbunden, zeigt der Laptop nur noch dessen Livebild im Vollbild. Transparente weiße Rahmen markieren die mittigen **3:4- und 9:16-Hochkant-Ausschnitte**. Besucher laden ihr Foto **quer oder hochkant** (Mitte des Querbilds) herunter.
- **Alles läuft lokal.** Nur das Abholen der Fotos geht über das Internet (GitHub-Pages-Seite + Tunnel).
- **ngrok ist der Standard-Tunnel.** ngrok muss installiert und mit einem eigenen Authtoken eingerichtet sein. Alternativ kann Cloudflare gewählt werden. Wenn der gewählte Tunnel nicht klappt, versucht der Server automatisch `ssh` (localhost.run).
- Die Fotos liegen ausschließlich auf dem Laptop und sind nur mit dem Token im QR-Code abrufbar.

## Inhalt

1. [Überblick](#überblick)
2. [Einrichtung](#einrichtung)
3. [Am Stand](#am-stand)
4. [Einstellungen](#einstellungen)
5. [Sicherheit und Datenschutz](#sicherheit-und-datenschutz)
6. [Probleme und Lösungen](#probleme-und-lösungen)
7. [Technik im Detail](#technik-im-detail)
8. [Testliste vor dem Einsatz](#testliste-vor-dem-einsatz)
9. [Anpassen](#anpassen)

---

## Überblick

```
   Laptop-Browser  http://localhost:8765/   ◄── Steuerung: Auslöser, Countdown, Kamerawechsel, Löschen
        │                                        zeigt Livebild (Laptop-Kamera ODER Handy)
        ▼
   foto_server.py  (Python auf dem Laptop)  ── speichert photos/<Token>.jpg
        ▲                          │
        │  https, nur im WLAN      │  Tunnel (Cloudflare oder ngrok), nur GET /img/<Token>
   Handy = externe Kamera          ▼
   sendet Livebild,        Besucher scannt QR ─► foto.html#s=<Tunnel>&t=<Token>  (GitHub Pages)
   löst auf Befehl aus                              └─► Vorschau, Filter, Download
```

**Laptop-Seite ohne Bedienelemente:** Das Livebild (Handy oder Laptop-Kamera) bleibt vollständig sichtbar; der QR-Code zum letzten Foto erscheint je nach Layout rechts oder unten. Es gibt keine Knöpfe, Menüs oder Einstellungen. Ausgelöst wird nur mit **Enter**.

**Kameraquelle im Admin-Fenster wählen:** „Automatik“ bevorzugt ein verbundenes WLAN-Handy und nutzt sonst die Laptop-Kamera. Du kannst auch direkt das WLAN-Handy oder eine Laptop-/USB-Kamera auswählen. Die Laptop-Seite muss geöffnet sein und Kamerazugriff haben, damit die Kameraliste im Admin-Fenster erscheint.

**Position der Fotoanzeige:** Im Admin-Fenster unter „Kamera verwenden“ kannst du „Automatisch (größtes Bild)“, „Manuell: rechts“ oder „Manuell: unten“ wählen. Automatik wählt die Position, in der das vollständige Kamerabild am größten dargestellt wird.

| Datei | Aufgabe |
|---|---|
| `foto_server.py` | Der Server. Liefert die Seiten aus, nimmt Livebild und Fotos entgegen, gibt Fotos nur per Token heraus, löscht sie nach Ablauf, erzeugt das Zertifikat für das Handy und hält den Tunnel am Laufen. |
| `laptop.html` | Steuerzentrale auf dem Laptop. |
| `handy.html` | Externe Kamera auf dem Handy. Zeigt nur das Kamerabild, keine Bedienelemente. |
| `foto.html` | Seite für Besucher nach dem Scannen (läuft auf GitHub Pages): Vorschau, 9 Filter, Herunterladen, Teilen. |
| `run.py` | **Einheitlicher Start:** startet Foto-Server und Admin-Fenster in einem Programm. |
| `admin_gui.py` | Das Admin-Fenster (wird von `run.py` bzw. dem Server geladen). |
| `start.bat` / `start.sh` | Doppelklick-Start für Windows bzw. Linux/macOS (rufen `run.py` auf). |
| `config.js` | Einstellungen (Seiten-Adresse, Countdown, Foto-Größe, Titel). |
| `common.js`, `style.css`, `lib/qrcode.js` | Gemeinsamer Code, Aussehen, QR-Erzeugung (alles lokal, kein CDN). |
| `index.html` | Startseite für GitHub Pages. |

---

## Einrichtung

Nur zwei Dinge sind nötig. Alles andere macht der Server beim ersten Start selbst.

### 1. GitHub Pages einschalten (einmalig)

Repo auf GitHub → **Settings → Pages** → Source **Deploy from a branch**, Branch **main**, Ordner **/ (root)** → Save. Nach ein bis zwei Minuten ist die Seite erreichbar unter:

```
https://schnax3.github.io/web-cam-upload/
```

Sie wird nur für `foto.html` gebraucht (die Seite, die der QR-Code zum Abholen öffnet). Heißt dein Repo oder Benutzername anders, `PAGES_URL` in `config.js` anpassen (mit `/` am Ende) und den Server mit `--origin` starten.

### 2. Python 3.9 oder neuer

```
python --version
```

(Unter Linux/macOS `python3`.) Windows: <https://www.python.org/downloads/>, beim Installieren „Add python.exe to PATH“ anhaken.

### Was beim ersten Start automatisch passiert

| Schritt | Was der Server tut |
|---|---|
| **cloudflared** | Findet er das Programm nicht (weder im PATH noch in `bin/`), lädt er es von der offiziellen GitHub-Release-Seite von Cloudflare herunter (ca. 40 MB, passend zu Windows/macOS/Linux und deiner Prozessorart) und legt es in `bin/` ab. |
| **Tunnel** | Startet ngrok (Installation und Konto-Authtoken erforderlich). Alternativ: `python run.py --tunnel-provider cloudflare` für einen Cloudflare-Quick-Tunnel ohne Konto. Bricht der Tunnel ab, wird er automatisch neu gestartet. |
| **Zertifikat** | Browser erlauben die Handy-Kamera nur über https. Der Server installiert dafür einmalig das Python-Paket `cryptography` und stellt ein eigenes Zertifikat für die WLAN-Adresse des Laptops aus (`certs/`, gültig 1 Jahr, wird bei neuer WLAN-Adresse neu erzeugt). |
| **Schlüssel** | Erzeugt einen zufälligen Kopplungsschlüssel (`.pairkey`). |
| **Browser** | Öffnet die Laptop-Seite. |

**Komponenten beim ersten Start** (soweit möglich automatisch, Internet nötig):

| Was | Wofür | Wie |
|---|---|---|
| `cryptography` | https-Zertifikat für das Handy | per pip |
| `segno` | QR-Code im Admin-Fenster | per pip |
| `pillow` | Foto-Vorschau im Admin-Fenster | per pip |
| `ngrok` | Standard-Tunnel für die Foto-Abholung | Vor dem Start manuell installieren und mit einem ngrok-Konto-Authtoken einrichten; wird nicht automatisch heruntergeladen. Unter Windows wird auch eine WinGet-Installation erkannt, selbst wenn deren Ordner nicht im `PATH` steht. |
| `cloudflared` | Optionaler Tunnel-Anbieter | Wird bei Auswahl automatisch von GitHub nach `bin/` heruntergeladen. |
| `tkinter` | Admin-Fenster | Windows/macOS-Python von python.org bringen es mit. Bei Linux (`apt`/`dnf`) und Homebrew wird es nachinstalliert, wenn dafür Rechte vorhanden sind (root oder `sudo` ohne Passwort). Sonst Hinweis im Terminal. |

Fehlt pip selbst, wird es über `ensurepip` nachgeholt. Schlägt eine Installation fehl, steht im Terminal, was manuell zu tun ist; der Server läuft trotzdem (ohne diese Funktion). Mit `--no-install` wird nichts automatisch heruntergeladen oder installiert. ngrok wird unabhängig davon nie automatisch installiert.

### Windows-Firewall (nur beim ersten Start)

Windows fragt, ob Python im Netzwerk kommunizieren darf. **Zugriff in privaten Netzwerken erlauben**, sonst erreicht das Handy den Laptop nicht.

---

## Am Stand

### Starten

Windows: Doppelklick auf **`start.bat`**. Linux/macOS: **`./start.sh`**. Beide Startskripte laden den Server bei Änderungen an Python-, HTML-, CSS-, JavaScript- oder SVG-Dateien automatisch neu; die Laptop-Seite wird dabei aktualisiert. Ohne automatisches Neuladen direkt mit `python run.py` starten. Oder im Terminal:

```
python run.py --reload
```

Ausgabe, z. B.:

```
Foto-Server läuft (Fotos werden nach 10 Minuten gelöscht)
Starte Tunnel …

Laptop-Seite:  http://localhost:8765/
Handy-Seite:   https://192.168.1.23:8766/handy.html#k3Jd8sLq0xw   (QR dafür steht auf der Laptop-Seite)
Abhol-Adresse (nur per Token): https://xyz-abc.ngrok-free.app
```

Es öffnen sich von selbst zwei Fenster. Der Browser wird gebeten, ein vorhandenes Fenster zu verwenden; ob dabei ein neuer Tab entsteht, hängt vom Browser ab.

- die **Laptop-Seite** im Browser (Kamera + QR, siehe unten) und
- das **Admin-Fenster**, ein eigenes Python-Fenster (kein Browser, siehe unten).

Das Terminal-Fenster muss während der Aktion offen bleiben. Mit `--no-admin` wird kein Admin-Fenster geöffnet, mit `--no-browser` nicht die Laptop-Seite.

### Das Admin-Fenster

Das Admin-Fenster ist ein normales Programmfenster (Python/tkinter) und läuft im selben Programm wie der Server. Hier stehen alle Dinge, die nicht auf die Laptop-Seite sollen, einschließlich Kamera-, Aufnahme- und Verbindungsfehlern. Es ist von außen nicht erreichbar, weil es keine Netzwerkschnittstelle hat. Beim ersten Start werden die kleinen Pakete `segno` (QR-Code) und `pillow` (Foto-Vorschau) automatisch installiert. Ohne `pillow` fehlt nur die Vorschau.

- **Handy koppeln:** der QR-Code (mit Link und Hinweis zur Zertifikatswarnung). Er ist **nicht mehr** auf der Laptop-Seite zu sehen.
- **Status:** Server, Tunnel, Handy verbunden, aktuelle Abhol-Adresse.
- **Fotos:** Liste aller gespeicherten Fotos mit Uhrzeit, Restzeit und Größe, Vorschau des ausgewählten Fotos, **Auswahl löschen** (Mehrfachauswahl mit Strg/Umschalt) und **Alle löschen**. Wird das Foto gelöscht, das auf der Laptop-Seite als QR steht, geht diese Hälfte wieder auf „Gleich geht's los“.
- **Protokoll:** Fotos gespeichert/gelöscht, Handy verbunden/getrennt, Tunnel-Adresse und Fehler.

Schließt du das Admin-Fenster, fragt es „Server beenden?“. Bei „Ja“ endet der Server (wie Strg+C im Terminal). Fehlt `tkinter` (bei Windows/macOS mit Python von python.org immer dabei; Linux: `sudo apt install python3-tk`) oder gibt es keinen Bildschirm, läuft der Server ohne Admin-Fenster weiter und schreibt einen Hinweis ins Terminal.

### Die Laptop-Seite

Der Bildschirm hat zwei Hälften (im Hochformat untereinander):

- **Eine Hälfte: Livebild** der aktiven Kamera (Handy oder Laptop). Der Countdown erscheint groß über dem Bild.
- **Andere Hälfte: QR-Code zum letzten Foto** mit „Scannen & Foto holen“. Er bleibt stehen, bis das nächste Foto gemacht wird, und kommt auch nach Neuladen der Seite wieder. Davor steht dort „Gleich geht's los“.
- Probleme (Server oder Tunnel nicht bereit) erscheinen als kleine Meldung unten, sonst ist nichts zu sehen. Der Mauszeiger verschwindet nach 2 Sekunden.

Es gibt **keine Knöpfe**, keine Kamera-Umschaltung, keine Einstellungen und keine Löschfunktion. Nur zwei Tasten:

| Taste | Wirkung |
|---|---|
| **Enter** | Foto auslösen (Countdown, dann Foto mit der aktiven Kamera). Prellen und gehaltene Taste lösen nur einmal aus. |
| **F** | Vollbild des Browsers ein/aus. |

Countdown (`COUNTDOWN`) und Bildausschnitt (`VIEW_FIT`) stellst du in `config.js` ein.

Tipp für den Stand: **F** drücken, ab jetzt nur noch **Enter**.

### Foto aufnehmen und abholen

1. **Enter** drücken, der Countdown läuft über dem Livebild.
2. Rechts erscheint der **QR-Code** des neuen Fotos. Der Besucher scannt ihn mit der Handy-Kamera.
3. Der QR bleibt, das Livebild läuft weiter. Nächste Person, wieder **Enter**: der QR wird durch den des neuen Fotos ersetzt.

### Handy als externe Kamera hinzufügen (jederzeit)

1. Handy ins **selbe WLAN** wie der Laptop. Das Handy wird **quer** gehalten (16:9). Hält man es hochkant, zeigt es den Hinweis „Bitte das Handy quer halten“. Bildschirmdrehung am Handy einschalten, am besten das Handy fest aufstellen (Stativ/Halterung).
2. Den QR-Code im **Admin-Fenster** („Handy koppeln“) mit dem Handy scannen.
3. **Beim ersten Mal** zeigt das Handy eine Zertifikatswarnung („Verbindung nicht privat“ / „Nicht sicher“), weil der Laptop sein Zertifikat selbst ausstellt: Android/Chrome „Erweitert → Weiter zu … (unsicher)“, iPhone/Safari „Details einblenden → Diese Website besuchen“. Das ist nur für das eigene Handy nötig und wird später nicht mehr gefragt. Danach noch die Kamera erlauben.
4. Das Handy zeigt das Kamerabild vollflächig und oben „Mit Laptop verbunden ✓“. Der Bildschirm bleibt an.
5. Im Admin-Fenster unter **Kamera verwenden** „Handy über WLAN“ oder „Automatik“ wählen. Bei Automatik wechselt die Vorschau zum verbundenen Handy; eine explizite Laptop-/USB-Auswahl bleibt dagegen aktiv.
6. Ab jetzt alles am Laptop: **Enter** = Foto. Das Foto kommt in hoher Auflösung (`MAX_SIZE`, Standard 3840 px) vom Handy und erscheint mit QR-Code am Laptop.

Zurück zur Laptop-Kamera: Im Admin-Fenster unter **Kamera verwenden** die gewünschte Laptop-Kamera auswählen. „Automatik“ wechselt nach dem Trennen des Handys ebenfalls zurück.

Die Kopplung bleibt auch nach Neustart des Servers gültig (der Schlüssel steht in `.pairkey`), solange sich die WLAN-Adresse des Laptops nicht ändert.

### Android-Handy per USB als Kamera verwenden

Unterstützte Android-Geräte können sich als USB-Webcam am Laptop anmelden. Das Handy muss dafür einen Webcam-/UVC-Modus anbieten (z. B. unterstützte Geräte ab Android 14 QPR1); die Verfügbarkeit hängt vom Hersteller ab.

1. Handy mit einem **Daten-USB-Kabel** verbinden und entsperren.
2. In der USB-Benachrichtigung des Handys **Webcam** als USB-Modus wählen.
3. Im Admin-Fenster unter **Kamera verwenden** die Android-Kamera wählen. Erlaube den Kamerazugriff auf der Laptop-Seite, damit sie die angeschlossenen Geräte erkennen kann.
4. **Enter** löst das Foto aus. Die Handy-Kopplung per QR und das WLAN-Livebild werden dafür nicht benötigt.

Falls kein Webcam-Modus angeboten wird, unterstützt das Gerät diese Funktion nicht nativ. Eine Webcam-App mit passendem Windows-Client kann ebenfalls funktionieren, sofern sie dort eine Kamera bereitstellt. Dann weiterhin die Handy-Kopplung über WLAN verwenden. Die USB-Kamera muss von Windows und dem Browser als Kamera erkannt werden; deren maximale Ausgabeauflösung hängt vom Handy ab.

### Was der Besucher sieht

Nach dem Scannen öffnet sich `foto.html`:

- Vorschau des Fotos
- **Format:** **Quer** (Original, 16:9), **Hochkant 3:4** oder **Hochkant 9:16**. Hochkant ist immer ein Ausschnitt aus der **Mitte des Querbilds** in voller Höhe (bei 3840 × 2160 px: 3:4 = 1620 × 2160, 9:16 = 1215 × 2160). Die Vorschau zeigt genau den Ausschnitt, der heruntergeladen wird.
- Filterleiste mit Mini-Vorschauen: Original, Schwarz-Weiß, Sepia, Vintage, Lebendig, Warm, Kühl, Dramatisch, Pastell
- **⬇️ Herunterladen** speichert das Foto im gewählten Format mit dem gewählten Filter als JPG (z. B. `foto-quer.jpg`, `foto-hochkant-9x16-sepia.jpg`)
- **📤 Teilen / Sichern** (nur auf Handys, die das können) öffnet das Teilen-Menü, dort „Bild sichern“ bzw. direkt in die Fotos-App

### Beenden

Im Terminal **Strg+C**. Der Tunnel wird mitbeendet. Die Fotos im Ordner `photos/` werden nach 10 Minuten (`--ttl`) automatisch gelöscht. Sofort löschen: im Admin-Fenster „Alle löschen“.

---

## Einstellungen

### `config.js`

| Eintrag | Standard | Bedeutung |
|---|---|---|
| `PAGES_URL` | `https://schnax3.github.io/web-cam-upload/` | Adresse der GitHub-Pages-Seite. Dorthin führt der QR-Code zum Abholen. Mit `/` am Ende. |
| `LOCAL_SERVER` | leer | Adresse des Foto-Servers. Leer = derselbe Server, von dem die Seite kommt. Normalerweise nie ändern. |
| `MAX_SIZE` | `3840` | Maximale längste Kante des Fotos in Pixeln. Die Kamera muss diese Auflösung liefern; sonst bleibt das Foto bei ihrer nativen Auflösung. JPEG-Qualität ist auf 94 % erhöht. Größere Fotos benötigen mehr Speicher und Übertragungszeit. |
| `COUNTDOWN` | `3` | Countdown in Sekunden (`0` = sofort). |
| `VIEW_FIT` | `contain` | `contain` = ganzes Bild unverzerrt mit schwarzen Balken, `cover` = Livebild füllt den Bereich (Ränder werden abgeschnitten). |
| `TITLE` | `Foto-Aktion` | Titel oben auf der Laptop-Seite. |

Die Laptop- und Handy-Seite kommen direkt vom Server, Änderungen wirken nach Neuladen. `foto.html` auf GitHub Pages liest `config.js` nicht.

### `theme.css`

Alle Oberflächenfarben und Verläufe stehen zentral in `theme.css` als CSS-Farbvariablen. Ändere dort Werte wie `--accent`, `--background`, `--panel`, `--text`, `--ok`, `--err` oder `--warning`; `--background`/`--background-end` steuern den Seitenverlauf und `--accent`/`--accent-end` den Verlauf der Hauptschaltflächen. Auch Fotorahmen, Statusanzeigen und Konfetti sind dort anpassbar. Die Browserseiten und das Admin-Fenster lesen dieselbe Datei; das native Admin-Fenster stellt Verläufe als Vollfarben dar. Die QR-Codes bleiben absichtlich schwarz auf weiß, damit sie zuverlässig scannbar sind. Nach einer Änderung die Browserseite neu laden und das Programm für die Admin-Farben neu starten.

### `run.py` (Optionen, gelten auch für `foto_server.py`)

| Option | Standard | Bedeutung |
|---|---|---|
| `--ttl 30` | `10` | **Minuten**, nach denen Fotos automatisch gelöscht werden (Bruchteile gehen auch). Besucher sehen auf der Foto-Seite die Restzeit. |
| `--visitor-size 2560` | `2560` | Längste Seite der **WebP-Kopie**, die über den Tunnel zum Handy geht (ca. 3–5× kleiner als das JPEG, der Browser entpackt sie selbst). Das Original-JPEG bleibt auf dem Laptop. `0` = Original ausliefern. Braucht Pillow (wird automatisch installiert). |
| `--visitor-quality 85` | `85` | WebP-Qualität der Besucher-Kopie (1–100). |
| `--port 8766` | `8765` | Port der Laptop-Seite (nur lokal erreichbar). |
| `--phone-port 8767` | `8766` | Port für das Handy im WLAN (https). |
| `--origin https://...` | `https://schnax3.github.io` | Adresse der Pages-Seite (nur Protokoll + Domain, ohne Pfad). Nur diese Seite darf Fotos im Browser abrufen. |
| `--public-url https://...` | automatischer Tunnel | Eigene öffentliche https-Adresse (z. B. Tailscale Funnel) statt Cloudflare-Tunnel. |
| `--tunnel-provider cloudflare` | `ngrok` | Cloudflare statt ngrok verwenden. ngrok ist der Standard und muss installiert sowie mit Authtoken eingerichtet sein. |
| `--no-tunnel` | aus | Keinen Tunnel starten (zum Testen). |
| `--tunnel-port 8767` | `8767` | Interner Port (nur `127.0.0.1`), auf den die Tunnel zeigen. Dort gilt **jede** Anfrage als „von außen“: nur Fotos per Token. |
| `--no-lan` | aus | Kein Handy zulassen. Nur Laptop-Kamera. |
| `--lan-ip 192.168.1.23` | automatisch | WLAN-Adresse des Laptops, falls die automatische Erkennung die falsche nimmt (VPN, mehrere Netzwerkkarten). |
| `--key abc123` | zufällig | Eigener Kopplungsschlüssel (6–64 Zeichen: Buchstaben, Ziffern, `_`, `-`). |
| `--no-install` | aus | Nichts automatisch herunterladen/installieren (cloudflared, cryptography, segno, pillow, tkinter). ngrok muss immer separat installiert werden. |
| `--no-browser` | aus | Laptop-Seite nicht automatisch im Browser öffnen. |
| `--no-admin` | aus | Admin-Fenster nicht automatisch öffnen. |

---

## Sicherheit und Datenschutz

### Wer darf was?

Der Server prüft bei **jeder** Anfrage, woher sie kommt, und die Laptop-Seite ist nur lokal erreichbar (Port 8765 hört nur auf `127.0.0.1`):

| Herkunft | Erkennung | Erlaubt |
|---|---|---|
| **Laptop selbst** | Loopback-Adresse, kein Tunnel-Header | Alles: Seite, Steuerbefehle, Livebild, Foto hochladen, Löschen. |
| **Handy im WLAN** | private Adresse, kein Tunnel-Header | Nur `handy.html` (samt `style.css`, `config.js`), Livebild senden und Foto senden, **und nur mit dem Kopplungsschlüssel**. Es kann nichts steuern, nichts ansehen, nichts löschen. |
| **Internet (Tunnel)** | Tunnel-Header (`Cf-Ray`, `X-Forwarded-For`, …) | Nur `GET /img/<Token>`. Alles andere: 403/404. |

Weitere Schutzmaßnahmen:

- Der Schlüssel fürs Handy ist zufällig (ca. 72 Bit). Wer im selben WLAN die Handy-Adresse ohne Schlüssel aufruft, kann nichts senden.
- Die Verbindung Handy ↔ Laptop ist per TLS verschlüsselt.
- Der `Host`-Header muss `localhost` bzw. eine IP-Adresse sein (Schutz vor DNS-Rebinding), und ein Browser-`Origin` muss zur Seite passen (fremde Webseiten können im Browser des Laptops nichts auslösen).
- Es werden nur JPEG-Dateien angenommen (Foto max. 24 MB, Livebild-Einzelbild max. 3 MB).
- Über den Tunnel ist **nichts außer den Fotos** erreichbar: Weder die Laptop-Seite noch das Livebild noch `foto_server.py` noch der Ordner `photos/`.
- Das Livebild des Handys wird nie gespeichert, nur das jeweils letzte Einzelbild liegt kurz im Arbeitsspeicher.

### Wer kann Fotos sehen?

- Jedes Foto bekommt beim Speichern einen zufälligen Token (128 Bit). Der ist nicht erratbar.
- Der Token steht nur im QR-Code, im `#`-Teil des Links. Dieser Teil wird vom Browser nie an einen Server geschickt, taucht also in keinen Zugriffsprotokollen auf.
- Es gibt keine Liste, keinen Ordnerinhalt, keine Suche. Falscher Token = 404.
- Wer den QR-Code fotografiert oder den Link weitergibt, kann das Foto bis zum Ablauf sehen. Das ist bei „nur mit QR-Code“ nicht vermeidbar.

### Welche Dienste sind beteiligt?

| Dienst | Was er sieht |
|---|---|
| **GitHub** | Liefert `foto.html` (Code) über GitHub Pages und beim ersten Start gegebenenfalls die cloudflared-Programmdatei. Fotos laufen nie darüber. |
| **Cloudflare oder ngrok (Tunnel)** | Leitet die Abrufe der Fotos durch. Der jeweilige Anbieter sieht den Datenverkehr, wie bei jedem Tunnel/Proxy. |
| **PyPI** | Einmalig beim Installieren von `cryptography`, `segno` und `pillow`. |

Kamera, Livebild, Steuerung und Speicherung laufen komplett im lokalen Netz.

### Hinweise für den Stand

- Es werden Fotos von Personen gemacht. Ein gut sichtbares Schild hilft: „Foto wird bis zu 10 Minuten auf dem Laptop gespeichert und danach gelöscht; nur mit dem QR-Code abrufbar.“ Bei Minderjährigen vorher klären, ob das für eure Veranstaltung eine Einwilligung der Eltern braucht.
- Fotos werden nach 10 Minuten automatisch gelöscht; sofort löschen geht im Admin-Fenster.
- Das WLAN sollte nicht für Fremde offen sein. Am besten eigenes WLAN oder Handy-Hotspot für den Stand.
- Der Laptop sollte während der Aktion nicht in den Ruhezustand gehen (Energieeinstellungen).

---

## Probleme und Lösungen

**Laptop-Seite zeigt „Server nicht erreichbar“**
- Läuft `run.py` noch? Das Terminal-Fenster darf nicht geschlossen sein.
- Die Seite muss unter `http://localhost:8765/` geöffnet sein, nicht unter der GitHub-Pages-Adresse.
- Port belegt? Mit `--port 8770` starten und `http://localhost:8770/` öffnen.

**„Tunnel startet …“ bleibt stehen**
- Standardmäßig wird **ngrok** gestartet. Installiere ngrok und richte einen Authtoken ein: <https://ngrok.com/download> und `ngrok config add-authtoken <TOKEN>`. Den Token nicht in Projektdateien oder öffentlichen Chats speichern.
- Ohne ngrok oder wenn ngrok nicht erreichbar ist, versucht der Server automatisch **`ssh`** über localhost.run. Dafür braucht Windows den OpenSSH-Client (Windows 10/11: Einstellungen → Apps → Optionale Features → „OpenSSH-Client“; meist schon vorhanden, Test: `ssh -V`).
- Reihenfolge: **ngrok → cloudflared → ssh (localhost.run)**. Mit `--tunnel-provider cloudflare` kommt Cloudflare zuerst. Ein Anbieter, der abgelehnt wird (z. B. Cloudflare „429“ oder ngrok ohne Authtoken), wird 15 Minuten bzw. 1 Stunde übersprungen, der nächste wird sofort versucht. Nicht dauernd neu starten, jeder Start fragt erneut an.
- **Besucher-Kopie:** Der Server legt zu jedem Foto eine kleine WebP-Datei an (`--visitor-size`, `--visitor-quality`). Auf der Foto-Seite kann man den Download als JPEG (klein, Standard) oder PNG (verlustfrei, große Datei) wählen; die Umwandlung passiert am Handy.
- **Datenmenge:** Das kostenlose ngrok-Konto hat ca. 1 GB Datenverkehr pro Monat. Ein 4K-Foto hat 3–5 MB, das reicht für etwa 250 Abrufe. Bei vielen Besuchern `MAX_SIZE` in `config.js` auf 2560 oder 1920 senken.
- Im Terminal steht der Grund. Meist keine Internetverbindung oder ein Netz, das Cloudflare-Tunnel blockiert (Firmen-/Schulnetz). Dann Handy-Hotspot für den Laptop nutzen. Der Server versucht es automatisch weiter.
- Cloudflare-Tunnel nicht möglich? Manuell installieren (`winget install Cloudflare.cloudflared` bzw. `brew install cloudflared`) oder `--public-url` mit einem eigenen Tunnel angeben.
- Die Tunnel-Adresse ändert sich bei jedem Start und jedem automatischen Neustart des Tunnels. **Bereits angezeigte QR-Codes funktionieren danach nicht mehr.** Neue Fotos bekommen immer die aktuelle Adresse.

**Handy lädt die Seite nicht**
- Handy und Laptop müssen im **selben WLAN** sein (nicht Mobilfunk, nicht Gast-WLAN mit Geräteisolation). Manche öffentlichen/Schul-WLANs trennen Geräte voneinander: dann Handy-Hotspot für beide nutzen (Laptop ins Hotspot-WLAN).
- Windows-Firewall: Python für **private Netzwerke** erlauben (Einstellungen → Firewall → App zulassen).
- Falsche Adresse im QR (z. B. VPN-Adapter)? Server mit `--lan-ip <richtige WLAN-IP>` starten. Die IP zeigt `ipconfig` (Windows) bzw. `ip a` (Linux).

**Handy meldet „Kamera nicht erlaubt“ / „braucht https“**
- Der Server konnte das Zertifikat nicht erzeugen. Im Terminal `pip install cryptography` ausführen (nicht mit `--no-install` gestartet?), Server neu starten, QR neu scannen.

**Handy meldet „Schlüssel falsch – QR neu scannen“**
- Der Schlüssel hat sich geändert (z. B. `.pairkey` gelöscht). QR auf der Laptop-Seite neu scannen.

**Handy zeigt „Keine Verbindung zum Laptop“**
- Laptop im WLAN erreichbar? Bei geänderter WLAN-Adresse des Laptops den QR neu scannen. Handy-Bildschirm muss an sein und die Seite im Vordergrund.

**Das Handy-Livebild ruckelt**
- Das Livebild läuft mit bis zu 15 Bildern pro Sekunde bei 640 Pixeln (`FPS`, `LIVE_DIM`, `LIVE_Q` oben im Skript von `handy.html`), um Verzögerungen auf schwächeren WLANs zu reduzieren. Das Foto selbst kommt unabhängig davon in voller Qualität.

**Enter tut nichts**
- Das Browserfenster der Laptop-Seite muss im Vordergrund sein (einmal ins Fenster klicken). Läuft schon ein Countdown oder wird gerade ein Foto angezeigt, schließt Enter zuerst die Anzeige.
- Unter dem Livebild erscheint eine rote Meldung, wenn kein Handy antwortet („Das Handy hat kein Foto geschickt“). Dann ist die Handy-Seite zu oder das Handy im Ruhezustand.

**Das Hochkant-Bild ist zu schmal/unscharf**
- Hochkant ist ein Ausschnitt aus der Mitte. Personen beim Fotografieren in die Bildmitte stellen. `MAX_SIZE` ist standardmäßig 3840 px; die Kamera muss die Auflösung liefern (der Browser fragt 3840 × 2160 an). Eine USB-Webcam kann je nach Handy auf eine geringere Auflösung begrenzt sein.

**Das Handy zeigt „Bitte das Handy quer halten“**
- Das Handy ist hochkant. Das Foto soll quer sein: Handy drehen und die Bildschirmdrehung aktivieren.

**Ich will wieder die Laptop-Kamera**
- Handy-Seite schließen. Nach ca. 4 Sekunden ist die Laptop-Kamera wieder aktiv.

**Laptop-Kamera zeigt schwarzes Bild oder Fehlermeldung**
- Kamera-Zugriff im Browser erlauben (Schloss-Symbol in der Adresszeile). Wird die Kamera von einem anderen Programm benutzt (Teams, Zoom, OBS)? Dort beenden.
- Kameras im Admin-Fenster fehlen? Laptop-Seite geöffnet lassen und Kamerazugriff erlauben; angeschlossene USB-Kameras danach erneut verbinden oder die Seite neu laden.

**Foto-Seite meldet „Dieses Foto gibt es nicht mehr“**
- Abgelaufen (Standard: 10 Minuten, `--ttl`) oder im Admin-Fenster gelöscht. Besucher sollten das Foto gleich nach dem Scannen speichern.

**Foto-Seite meldet „Der Foto-Server ist gerade nicht erreichbar“**
- Laptop aus, offline oder Tunnel gerade neu gestartet (siehe oben, alte QR-Codes sind dann ungültig).

**Der QR-Code lässt sich schlecht scannen**
- Browserfenster größer machen oder Bildschirm heller stellen. Der QR-Code skaliert mit dem Fenster und ist weiß hinterlegt.

**Download-Button macht am iPhone nichts Sichtbares**
- Das iPhone legt die Datei in der Dateien-App unter „Downloads“ ab. Besser: **📤 Teilen / Sichern** nehmen und „Bild sichern“ wählen, dann landet es in Fotos.

---

## Technik im Detail

### Zwei Server-Ports

| Port | Adresse | Zweck |
|---|---|---|
| `8765` (HTTP) | nur `127.0.0.1` | Laptop-Seite und Steuerung. `localhost` zählt für Browser als sicher (Kamera funktioniert). Die Tunnel zeigen **nicht** auf diesen Port, sondern auf `8767` (`--tunnel-port`). |
| `8767` (HTTP) | nur `127.0.0.1` | Nur für die Tunnel. Jede Anfrage gilt hier als „von außen“: nur `GET /img/<Token>` geht durch, auch wenn ein Tunnel keine Kopfzeilen mitschickt. |
| `8766` (HTTPS) | WLAN (`0.0.0.0`) | Nur für das Handy. Selbstsigniertes Zertifikat für die WLAN-Adresse, weil Browser die Kamera nur über https erlauben. |

### Handy → Laptop

Das Handy schickt bis zu 15-mal pro Sekunde ein verkleinertes Einzelbild (`POST /phone/frame`, 640 px). Solange ein Bild übertragen wird, überspringt das Handy weitere Frames, statt sie in eine Warteschlange zu legen. So bleibt das Livebild bei langsamer Verbindung aktueller. Die Antwort enthält die offenen Befehle des Laptops (`shoot`). So braucht es keine dauerhafte Verbindung und keinen zusätzlichen Dienst. Der Server reicht die Einzelbilder als Motion-JPEG an den Laptop weiter (`GET /stream`). Bei `shoot` nimmt das Handy ein Foto in voller Auflösung (längste Kante `MAX_SIZE`) und sendet es per `POST /phone/photo`. Nach 4 Sekunden ohne Livebild gilt das Handy als getrennt.

### Der Link im QR-Code zum Abholen

```
https://schnax3.github.io/web-cam-upload/foto.html#s=<Tunnel-Adresse>&t=<Token>
```

`foto.html` akzeptiert nur `https`-Server und Token aus 16–64 Zeichen `A-Z a-z 0-9 _ -`. Es holt `GET <Tunnel>/img/<Token>` und verarbeitet das Bild komplett im Browser.

### Filter

Die Filter rechnen jeden Pixel selbst (Sepia, Graustufen, Sättigung, Kontrast, Helligkeit, Farbtönung, Vignette). Sie nutzen bewusst nicht `canvas.filter`, das auf iPhones fehlt. Der Download enthält exakt das, was die Vorschau zeigt.

### Server-Schnittstellen

| Anfrage | Wer darf | Zweck |
|---|---|---|
| `GET /info` | Laptop | Abhol-Adresse, Aufbewahrungszeit, Handy-Link. |
| `GET /status` | Laptop | Handy verbunden?, Zähler/Foto-Token, Tunnelstatus, ausgewählte Kameraquelle und Platzierung der Fotoanzeige. Die Laptop-Seite fragt das jede Sekunde ab. |
| `GET /stream` | Laptop | Livebild des Handys (Motion-JPEG). |
| `POST /camera-devices` | Laptop | Vom Browser erkannte Laptop-/USB-Kameras an das Admin-Fenster melden. |
| `POST /camera-selection` | Laptop | Kameraauswahl nach einem nicht verfügbaren Gerät auf Automatik zurücksetzen. |
| `POST /cmd` | Laptop | Befehl `shoot` an das Handy. |
| `POST /upload` | Laptop | Foto der Laptop-Kamera speichern. |
| `POST /phone/frame` | Handy + Schlüssel | Livebild-Einzelbild senden, Befehle abholen. |
| `POST /phone/photo` | Handy + Schlüssel | Foto in voller Größe senden. |
| `GET /img/<Token>` | jeder mit Token | Liefert das Foto. Nur diese Anfrage erreicht den Server über den Tunnel. |
| `GET /`, `*.html`, `*.js`, `*.css` | Laptop alles, Handy nur `handy.html`, `style.css`, `config.js` | Seiten ausliefern. Nie `.py`, Fotos oder Schlüssel. |

Fotos liegen als `photos/<Token>.jpg`. Ein Hintergrund-Thread löscht alle paar Sekunden alles, was älter als `--ttl` ist. `GET /img/<Token>` liefert die Restzeit im Header `X-Expires-In` (die Foto-Seite zeigt sie an). `photos/`, `bin/`, `certs/` und `.pairkey` stehen in `.gitignore` und werden nie committet.

---

## Testliste vor dem Einsatz

Am besten am Vortag mit dem echten Laptop, dem echten WLAN und einem fremden Handy:

- [ ] GitHub Pages ist an, `https://schnax3.github.io/web-cam-upload/` öffnet sich
- [ ] `start.bat` / `start.sh` startet ohne Fehler, Laptop-Seite und Admin-Fenster öffnen sich, keine Fehlermeldung unten auf der Laptop-Seite
- [ ] Windows-Firewall: Python in privaten Netzwerken erlaubt
- [ ] Foto mit der Laptop-Kamera, QR erscheint
- [ ] QR mit einem fremden Handy **im Mobilfunk** (WLAN aus) scannen, Foto lädt
- [ ] Filter wechseln, Herunterladen funktioniert, Datei ist in der Foto-App/Downloads
- [ ] Eigenes Handy koppeln (Zertifikatswarnung bestätigen, Kamera erlauben): Livebild erscheint am Laptop, Laptop-Kamera pausiert
- [ ] Handy quer halten: Admin-Fenster zeigt „Handy verbunden ✓“, Laptop-Seite zeigt das Livebild des Handys (Vollbild mit **F**)
- [ ] **Enter** löst am Handy aus (Countdown), der QR des Fotos erscheint in der anderen Hälfte
- [ ] Mit dem fremden Handy: Format **Quer**, **Hochkant 3:4** und **9:16** herunterladen, Ausschnitt stimmt (Mitte des Querbilds)
- [ ] Handy-Seite schließen: nach ca. 4 s ist wieder die Laptop-Kamera aktiv
- [ ] Seite neu laden: QR des letzten Fotos ist wieder da
- [ ] Admin-Fenster: Foto einzeln löschen und „Alle löschen“ funktionieren, Protokoll füllt sich
- [ ] Foto nach 10 Minuten weg: Foto-Link meldet „gibt es nicht mehr“
- [ ] Logo-Schalter („Logo: an/aus“) auf der Foto-Seite funktioniert (falls Logos vorhanden)
- [ ] Server beenden und neu starten: neues Foto geht, alter QR sagt sauber „nicht erreichbar“
- [ ] Laptop-Ruhezustand ist aus, Netzteil steckt

---

## Anpassen

- **Filter ändern oder ergänzen:** In `foto.html` die Liste `FILTERS` bearbeiten. Jeder Eintrag hat einen Namen und beliebige der Werte `gray`, `sepia` (0 bis 1), `sat`, `contrast`, `bright` (Faktoren, 1 = unverändert), `tint` (Faktoren für Rot, Grün, Blau) und `vignette` (0 bis 1). Änderungen an `foto.html` müssen nach GitHub gepusht werden.
- **Logo über dem Foto:** `logo-quer.svg` (Quer) und `logo-hochkant.svg` (Hochkant) liegen lokal neben `run.py` und werden von der Fotoseite über den Foto-Tunnel abgerufen. Die Dateien stehen in `.gitignore` und müssen nicht nach GitHub hochgeladen werden. Bearbeite sie in Inkscape, Illustrator oder einem Texteditor; transparente Stellen zeigen das Foto. Das Logo ist in Vorschau und Download enthalten und lässt sich mit „Logo: an/aus“ abschalten. Fehlt eine Datei, gibt es für dieses Format einfach kein Logo. Text im SVG vorher in Pfade umwandeln (Inkscape: Objekt → Objekt in Pfad), sonst ersetzt das Handy die Schrift durch eine eigene. Externe Bilder in der SVG werden nicht geladen, Bilder bitte einbetten (base64).
- **Rand und Beschriftung (wie bei Sofortbildern):** In `config.js` `FRAME_TEXT` (z. B. Veranstaltungsname), `FRAME_DATE` (Datum), `FRAME_DEFAULT` (beim Öffnen schon an) und `FRAME_PLAIN` (nur weißer Rand ohne Text). Text und Datum sind fest eingebaut, Besucher können den Rand nur mit **„Rand: an/aus“** schalten. `config.js` liegt auf GitHub Pages, also nach der Änderung pushen. Die Datei heißt mit Rand `…-rand.jpg`.
- **Gesichter im Hochkant-Ausschnitt:** Der Server erkennt Gesichter (OpenCV, wird automatisch installiert, ca. 50 MB) und legt den Hochkant-Ausschnitt (3:4, 9:16) so, dass möglichst alle Gesichter im Bild bleiben, statt immer die Mitte zu nehmen. Besucher können mit **„Gesichter im Bild“** auf die Bildmitte umschalten. Das Original bleibt unverändert. Ohne Gesichter oder ohne OpenCV wird wie bisher aus der Mitte geschnitten. Abschalten: `--no-faces`. Es wird OpenCV 4 benötigt (`opencv-python-headless<5`), ab Version 5 fehlen die Erkennungsdateien.
- **Foto-Seite (Abholen):** Das Foto steht groß oben, die Optionen (Format, Filter, Extras als Ein/Aus-Schalter) darunter, und **Herunterladen** bleibt als große Schaltfläche unten fest sichtbar. Oben rechts zeigt ein Zeitbalken die Restzeit (ab 2 Minuten orange, ab 1 Minute rot mit „Jetzt speichern!“). Auf dem iPhone steht **In Fotos sichern** (Teilen-Menü) vorn, weil ein normaler Download dort nur in „Dateien“ landet. Abgelaufene Fotos und Verbindungsfehler haben eigene, verständliche Meldungen.
- **Filter:** Auf der Foto-Seite in drei Reitern (Klassisch, Farbe, Effekte) mit je höchstens fünf Filtern, ohne Scrollen. Neu sind Retro, Abendrot, S/W Körnung, Comic, Pop-Art und Film. Eigene Filter in `FILTERS` in `foto.html` mit `group` (Reiter) und den Werten `fade`, `grain`, `poster`, `edges` zusätzlich zu den alten.
- **Aussehen:** Farben stehen oben in `style.css` unter `:root`.
- **Titel, Countdown, Foto-Größe:** `config.js`.
- **Eigene Adresse der Seite (z. B. eigene Domain):** `PAGES_URL` in `config.js` und `--origin` beim Server setzen.

## Automatische Tests

`python tests/test_server.py` startet den Server mit eigenem, temporärem Datenordner (kein Tunnel, kein Fenster) und prüft Upload, Abruf (WebP-Kopie), Rechte bei Anfragen von außen, Ablauf nach der Aufbewahrungszeit, Löschen, Fernsteuerung, Logo-Caching und den Funk-Auslöser. Dauert etwa 12 Sekunden. Nach Änderungen am Server einmal laufen lassen. Die Logo-Dateien (`logo-*.svg`) werden dabei nur vorübergehend angelegt, falls sie fehlen.

## Weitere Funktionen

**Bessere Fotos**
- Serienbild: Das Handy nimmt `BURST` (config.js, Standard 3) Bilder auf, der Server wählt das schärfste. Ist in der Kamera-Hardware kein Zoom/Autofokus nötig, kostet das nur etwa eine halbe Sekunde.
- Augen-Check: Sind in allen Bildern Augen geschlossen, fordert der Server eine Wiederholung an. Mit Haar-Cascades ist das **nicht zuverlässig** (Brillen, Seitenansicht). Abschalten mit `--no-eye-retake`.
- Unscharf-Warnung im Admin-Fenster und auf der Fernsteuerung (Spalte „Hinweis“).
- Verbindungsabbruch am Handy: Fotos kommen in eine Warteschlange und werden automatisch nachgesendet (älter als 3 Minuten werden verworfen).
- Gesichtserkennung braucht OpenCV 4 (`opencv-python-headless<5`), `--no-faces` schaltet sie ab.

**Abholseite (foto.html)**
- Helligkeit/Kontrast, Zoom und Verschieben (Ziehen, zwei Finger, Mausrad, Tastatur), seitliches Wischen wechselt den Filter, Vorher/Nachher-Regler.
- Konfetti und Vibration nach dem Speichern (nicht bei „Bewegung reduzieren“), 👍/👎-Feedback, Links, Hashtag im Rand, große Schrift (A+), Tastatur- und Screenreader-Bedienung.
- `sw.js` (Service Worker): Seite funktioniert bei kurzem Verbindungsabbruch weiter. Foto, Logos und Profil werden **nur im Browser des Besuchers** bis zu 15 Minuten zwischengespeichert (ein Foto nur bis zum Ablauf der Server-Frist).

**Betrieb**
- Laptop und Handy bleiben wach (`--no-keep-awake` zum Abschalten). Windows, macOS und Linux (systemd-inhibit) sind vorgesehen, getestet ist nur Linux nicht einmal vollständig.
- Lösch-PIN (Admin-Fenster → Einstellungen), nach 5 Fehlversuchen 60 s gesperrt. Gilt für Admin-Fenster und Fernsteuerung.
- Öffnungszeiten (`--hours 10:00-17:00` oder Einstellungen): Außerhalb werden keine Fotos angenommen, beim Schließen werden alle Fotos gelöscht.
- Watchdog: `run.py` startet den Server nach einem Absturz neu (nach mehr als 5 Abstürzen in 10 Minuten gibt er auf). `FOTO_NO_WATCHDOG=1` schaltet ihn ab.
- „📦 Protokoll exportieren“ erzeugt ein ZIP mit Log und Statistik.

**Veranstaltung**
- Zähler: Die „Wartenummer“ ist ein Tageszähler („📸 N heute“) plus Statistik (abgeholt, 👍/👎, Einverständnisse), keine Warteschlange.
- „🏆 Foto des Tages“ im Admin-Fenster: Foto aus den Einverständnissen wählen.
- Einverständnis: Nur sichtbar, wenn das Profil einen `consent_text` hat. Dann wird bei Zustimmung eine Kopie in `consent/` abgelegt. Den Text bitte rechtlich prüfen (Datenschutz). Widerruf geht nur, solange das Foto noch abrufbar ist.
- Profile: `profiles/<Name>/profile.json` (Beispiel: `profiles/beispiel`) mit `frame_text`, `frame_tag`, `frame_date`, `feedback`, `consent_text`, `ttl_minutes`, `links` und optional `logo-quer.svg` / `logo-hochkant.svg`. Auswahl im Admin-Fenster oder mit `--profile Name`.

**Selbsttest und Update-Hinweis**
- „🩺 Selbsttest“ im Admin-Fenster prüft Speicherplatz, Foto-Ordner, Kamera, Handy, Tunnel, Gesichtserkennung und Öffnungszeiten (✓ in Ordnung, ! Hinweis, ✗ Fehler). Er läuft auch automatisch 25 Sekunden nach dem Start (Ergebnis im Protokoll) und öffnet sich dann von selbst, wenn etwas rot ist.
- Update-Hinweis: Alle 6 Stunden fragt der Server bei GitHub, ob es neuere Änderungen gibt, und zeigt dann ein orangenes Band im Admin-Fenster. Aktualisiert wird von Hand mit `git pull` und Neustart. Das geht nur, wenn der Ordner per `git clone` angelegt wurde. `--no-update-check` schaltet die Abfrage ab.

**Nicht getestet:** echtes Handy, Windows, echter Tunnel, Qualität der Augenerkennung, Service Worker im echten Browser.
