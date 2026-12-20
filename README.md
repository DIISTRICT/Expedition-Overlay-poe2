
# PoE2 Expedition Overlay

Externes Windows-Overlay für Expedition-Remnants in Path of Exile 2. Es liest den Bildschirm und zeigt Preise neben den Optionen. Es gibt keinen Speicherzugriff und keine Änderung an Spieldateien.

Das Spiel muss im **Borderless-Window**-Modus laufen.

## Download

[PoE2Overlay-Setup.exe](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/PoE2Overlay-Setup.exe)

Die Installation braucht keine Administratorrechte.

## Bedienung

Wichtig: Nach Änderungen innerhalb des Einstellungsfensters ist zwingend der "Speichern"-Button zu betätigen

- `F8` schaltet den manuellen Scan um.
- `F9` öffnet das Einstellungsfenster.
- Beenden über das Tray-Symbol.
- Hotkeys sind innerhalb des Einstellungsfensters frei wählbar.

## Updates

Neue Versionen werden im Hintergrund geladen und erst beim Beenden installiert. Die App startet danach NICHT von selbst neu.

## Windows SmartScreen

Die Setup-Datei ist nicht signiert. SmartScreen kann beim ersten Start warnen. Über **Weitere Informationen** und **Trotzdem ausführen** lässt sich die Installation fortsetzen.

## Galerie

<p align="center">
  <img width="24%" alt="Screenshot 2026-12-21 004223" src="https://github.com/user-attachments/assets/374fe7a0-5660-4aed-9176-4891eec252bb" />
  <img width="33%" alt="image" src="https://github.com/user-attachments/assets/47a4a522-d2c6-4876-bcd4-80351c7f6c6d" />
  <img width="39%" alt="image4" src="https://github.com/user-attachments/assets/119a9d94-cb71-4bf1-87fa-1b95d6c77fbb" />
</p>



## Sicherheit & Datenschutz

Dieses Tool ist vollständig Open Source und arbeitet ausschließlich über sichtbare Bildschirminhalte – ohne Eingriff in *Path of Exile 2* und ohne versteckte Datenübertragungen.

### Was das Overlay tut – und was nicht
* **Kein Zugriff auf den Spielspeicher:** Es werden weder der Arbeitsspeicher ausgelesen noch DLLs injiziert oder Spieldateien verändert.
* **Keine Automatisierung / keine Makros:** Das Programm simuliert keine Maus- oder Tastatureingaben und dient ausschließlich der Anzeige von Preisinformationen.
* **Kein Keylogger & kein Tracking:** Es werden keine Tastatureingaben protokolliert und keine Telemetrie- oder Nutzerdaten erhoben. Screenshots werden nur lokal im Arbeitsspeicher per OpenCV und RapidOCR ausgewertet und nicht hochgeladen.
* *(Nur behalten, falls genutzt:)* **Globale Tastenkombination:** Das Overlay reagiert ausschließlich auf den konfigurierten Hotkey (`[z. B. Strg+Shift+E]`), um den Scan auszulösen; alle übrigen Eingaben werden ignoriert.

### Netzwerkverbindungen
Verbindungen werden ausschließlich zu diesen Zielen aufgebaut:
* **Preisdaten:** `[exakte Community-API-Domain eintragen]` (nur zum Abruf ligenspezifischer Expedition-Preise)
* **Updates:** `github.com` / `api.github.com` (Versionsprüfung und Download neuer Releases)

### Lokale Dateien
* **Einstellungen:** `[Pfad eintragen, z. B. %APPDATA%\...]`
* **Fehler-Logs:** `[Pfad eintragen, z. B. %LOCALAPPDATA%\...\logs]` – ausschließlich lokal zur Fehlersuche, kein automatischer Versand.

### Hinweise zu Virenscannern & SmartScreen
* **Windows SmartScreen:** Da die `.exe` bzw. der Inno-Setup-Installer nicht kostenpflichtig code-signiert ist, kann Windows beim ersten Start *„Unbekannter Herausgeber“* anzeigen.
* **Fehlalarme:** Zu einer `.exe` gepackte Python-Anwendungen (z. B. mit PyInstaller) lösen bei einzelnen Virenscannern gelegentlich *False Positives* aus.
* **Überprüfbarkeit:** Die SHA-256-Prüfsummen und der VirusTotal-Link stehen in den jeweiligen Release Notes. Wer der fertigen `.exe` nicht vertrauen möchte, kann den Quellcode direkt ausführen:

```bash
git clone [https://github.com/](https://github.com/)[dein-username]/poe2-expedition-overlay.git
cd poe2-expedition-overlay
pip install -r requirements.txt
python [startskript].py
```

### Fehler & Sicherheitsbedenken melden
Bei Auffälligkeiten oder verdächtigem Verhalten bitte ein Issue im Repository öffnen oder direkt an `[Kontakt/GitHub-Hinweis]` wenden.
