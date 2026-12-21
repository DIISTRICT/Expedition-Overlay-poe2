"""Einzige Versions- und Release-Quelle für App, Installer und version_info."""

APP_VERSION = "1.2.1"

APP_NAME = "PoE2 Expedition pricing"
APP_PUBLISHER = "DIISTRICT"
APP_EXE_NAME = "PoE2Overlay"
APP_MUTEX_NAME = "PoE2ExpeditionOverlay"
APP_USER_MODEL_ID = "DIISTRICT.PoE2ExpeditionOverlay"
APP_DATA_DIR_NAME = "PoE2ExpeditionOverlay"

GITHUB_USER = "DIISTRICT"
RELEASE_REPO = "Expedition-Overlay-poe2"
MANIFEST_URL = (
    f"https://github.com/{GITHUB_USER}/{RELEASE_REPO}/releases/latest/download/version.json"
)
SETUP_URL = (
    f"https://github.com/{GITHUB_USER}/{RELEASE_REPO}/releases/latest/download/PoE2Overlay-Setup.exe"
)
