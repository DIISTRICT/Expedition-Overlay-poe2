<div align="center">
<img width="128" alt="icon" src="https://github.com/user-attachments/assets/2a7c53b6-a9a8-46bf-bda0-ace16702f88e" />

# PoE2 Expedition Overlay

**External Windows overlay for Expedition remnants in *Path of Exile 2*.**  
Reads options solely from the visible screen and displays current prices right next to them — with zero memory access or game file modifications.

[![Latest Release](https://img.shields.io/github/v/release/DIISTRICT/Expedition-Overlay-poe2?label=Release&color=blue)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest)
[![Python](https://img.shields.io/badge/Built%20with-Python%20%2F%20PyQt6-3776AB?logo=python&logoColor=white)](#technical-overview)

<br>

[![Download Latest Setup](https://img.shields.io/badge/⬇_Download_Setup.exe-Windows_64--bit-2ea44f?style=for-the-badge&logo=windows&logoColor=white)](https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/PoE2Overlay-Setup.exe)

<br>

[Usage](#usage) • [Technical Overview](#technical-overview) • [Security & Privacy](#security--privacy) • [Report an Issue](https://github.com/DIISTRICT/Expedition-Overlay-poe2/issues)

</div>

---

## Preview

<p align="center">
  <img width="24%" alt="Overlay preview" src="https://github.com/user-attachments/assets/374fe7a0-5660-4aed-9176-4891eec252bb" />
  <img width="33%" alt="Settings menu" src="https://github.com/user-attachments/assets/47a4a522-d2c6-4876-bcd4-80351c7f6c6d" />
  <img width="39%" alt="Price overview" src="https://github.com/user-attachments/assets/119a9d94-cb71-4bf1-87fa-1b95d6c77fbb" />
</p>

---

## Installation & Download

<p align="center">
  <a href="https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/PoE2Overlay-Setup.exe">
    <img src="https://img.shields.io/badge/⬇_Download_PoE2Overlay--Setup.exe-Latest_Release-2ea44f?style=for-the-badge" alt="Download PoE2Overlay-Setup.exe" />
  </a>
</p>

- **Requirement:** *Path of Exile 2* must be running in **Borderless Window** mode.
- **Permissions:** Installation does **not** require administrator privileges.

> **Note on Windows SmartScreen:**  
> Since the installer is not code-signed with a paid certificate, Windows may show a warning on first launch. Click **More info** → **Run anyway** to proceed with the installation.

### Automatic Updates
New versions are downloaded in the background and automatically installed **only when you close the app**. The application does **not** restart itself afterward.

---

## Usage

| Action | Default Key |
| :--- | :--- |
| Toggle manual scan | `F8` |
| Open settings window | `F9` |
| Exit overlay | Via the system tray icon |

- All hotkeys can be freely customized inside the settings window.
- **Important:** After making changes in the settings window, you must click **"Save"**.

---

## Technical Overview

The overlay is a standalone **Python** desktop application that runs completely outside the game process and analyzes *Path of Exile 2* strictly from visible screen content.

- **UI & Overlay (`PyQt6`):** Frameless, transparent always-on-top window with multi-language UI, hover effects, settings tabs, and system tray integration. Background tasks (image analysis, API requests) run separately from the UI thread via PyQt signals/slots to prevent freezes and crashes.
- **Image Recognition & OCR (`OpenCV` + `RapidOCR`):** Relevant screen regions for Expedition remnants are automatically detected via template matching and read locally in memory via OCR — with no access to game memory or game files.
- **Pricing Data:** A separate module fetches league-specific market prices via community APIs and matches them directly against the detected entries.
- **Updates & Diagnostics:** New versions are checked via GitHub Releases and silently installed in the background using **Inno Setup**. Local error logging records technical issues for troubleshooting.

---

## Security & Privacy

This tool is fully open source and operates exclusively on visible screen content — without interfering with *Path of Exile 2* and without hidden data transfers.

### What the overlay does — and does not do
- **No game memory access:** It does not read process memory, inject DLLs, or modify game files.
- **No automation / no macros:** The program does not simulate mouse or keyboard inputs and is strictly for displaying pricing information.
- **No keylogger & no tracking:** No keystrokes are logged, and no telemetry or user data is collected. Screenshots are processed strictly locally in memory via OpenCV and RapidOCR and are never uploaded.
- **Global hotkeys:** The overlay only listens for the configured hotkeys (default `F8` and `F9`); all other inputs are ignored.
