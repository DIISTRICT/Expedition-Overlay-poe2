
<div align="center">
<img width="128" alt="icon" src="https://github.com/user-attachments/assets/2a7c53b6-a9a8-46bf-bda0-ace16702f88e" />

## PoE2 Expedition Overlay

**Externes Windows-Overlay für Expedition-Remnants in *Path of Exile 2*.**  
Erkennt Optionen rein über den sichtbaren Bildschirm und blendet aktuelle Preise direkt daneben ein – ganz ohne Speicherzugriff oder Eingriff in Spieldateien.

[![Latest Release](https://img.shields.io/github/v/release/DIISTRICT/Expedition-Overlay-poe2?label=Release&color=blue)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest)
[![Python](https://img.shields.io/badge/Built%20with-Python%20%2F%20PyQt6-3776AB?logo=python&logoColor=white)](#technischer-hintergrund)

[Download (Setup.exe)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/PoE2Overlay-Setup.exe) • [Bedienung](#bedienung) • [Technischer Hintergrund](#technischer-hintergrund) • [Sicherheit & Datenschutz](#sicherheit--datenschutz) • [Issue melden](https://github.com/DIISTRICT/Expedition-Overlay-poe2/issues)

</div>

---

## Vorschau

<p align="center">
  <img width="24%" alt="Screenshot 2026-12-21 004223" src="https://github.com/user-attachments/assets/374fe7a0-5660-4aed-9176-4891eec252bb" />
  <img width="33%" alt="image" src="https://github.com/user-attachments/assets/47a4a522-d2c6-4876-bcd4-80351c7f6c6d" />
  <img width="39%" alt="image4" src="https://github.com/user-attachments/assets/119a9d94-cb71-4bf1-87fa-1b95d6c77fbb" />
</p>

---

## Installation & Download

* **Aktuelle Version:** [`PoE2Overlay-Setup.exe`](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/PoE2Overlay-Setup.exe)
* **Voraussetzung:** *Path of Exile 2* muss im **Borderless-Window**-Modus laufen.
* **Rechte:** Die Installation benötigt **keine Administratorrechte**.

> **Hinweis zu Windows SmartScreen:**  
> Da die Setup-Datei nicht kostenpflichtig code-signiert ist, kann Windows beim ersten Start warnen. Über **Weitere Informationen** → **Trotzdem ausführen** lässt sich die Installation fortsetzen.

### Automatische Updates
Neue Versionen werden im Hintergrund heruntergeladen und **erst beim Beenden der App** automatisch installiert. Die Anwendung startet danach **nicht** von selbst neu.

---

## Bedienung

| Aktion | Standard-Taste |
| :--- | :--- |
| Manuellen Scan umschalten | `F8` |
| Einstellungsfenster öffnen | `F9` |
| Overlay beenden | Über das System-Tray-Symbol |

* Alle Hotkeys sind innerhalb des Einstellungsfensters frei wählbar.
* **Wichtig:** Nach Änderungen im Einstellungsfenster muss zwingend auf **„Speichern“** geklickt werden.

---

## Technischer Hintergrund

Das Overlay ist eine eigenständige **Python**-Desktop-Anwendung, die vollständig außerhalb des Spielprozesses läuft und *Path of Exile 2* ausschließlich anhand sichtbarer Bildschirminhalte auswertet.

* **Oberfläche & Overlay (`PyQt6`):** Rahmenloses, transparentes Always-on-Top-Fenster mit mehrsprachiger UI, Hover-Effekten, Einstellungs-Tabs und System-Tray-Anbindung. Hintergrundaufgaben (Bildanalyse, API-Abrufe) laufen getrennt vom UI-Thread über PyQt-Signals/Slots, um Hänger und Abstürze zu vermeiden.
* **Bilderkennung & OCR (`OpenCV` + `RapidOCR`):** Die relevanten Bildschirmbereiche der Expedition-Remnants werden per Template Matching automatisch erkannt und lokal im Arbeitsspeicher per OCR ausgelesen – ohne Zugriff auf den Spielspeicher oder Spieldateien.
* **Preisdaten:** Ein separates Modul ruft ligenspezifische Marktpreise über Community-APIs ab und gleicht sie direkt mit den erkannten Einträgen ab.
* **Updates & Fehlerdiagnose:** Neue Versionen werden über GitHub Releases geprüft und per **Inno Setup** still im Hintergrund installiert. Ein lokales Error-Logging protokolliert technische Fehler für die Fehlersuche.

---

## Sicherheit & Datenschutz

Dieses Tool ist vollständig Open Source und arbeitet ausschließlich über sichtbare Bildschirminhalte – ohne Eingriff in *Path of Exile 2* und ohne versteckte Datenübertragungen.

### Was das Overlay tut – und was nicht
* **Kein Zugriff auf den Spielspeicher:** Es werden weder der Arbeitsspeicher ausgelesen noch DLLs injiziert oder Spieldateien verändert.
* **Keine Automatisierung / keine Makros:** Das Programm simuliert keine Maus- oder Tastatureingaben und dient ausschließlich der Anzeige von Preisinformationen.
* **Kein Keylogger & kein Tracking:** Es werden keine Tastatureingaben protokolliert und keine Telemetrie- oder Nutzerdaten erhoben. Screenshots werden nur lokal im Arbeitsspeicher per OpenCV und RapidOCR ausgewertet und nicht hochgeladen.
* **Globale Hotkeys:**
