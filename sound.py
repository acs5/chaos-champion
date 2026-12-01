"""Play the alert sound (MP3) at a set volume using Windows MCI - no extra packages."""

from __future__ import annotations

import ctypes
import itertools
import threading
import urllib.request
from pathlib import Path

from poe2db import DATA_DIR, USER_AGENT

# FilterBlade's preview of PoE alert sound 6 - what NeverSink's filter plays
# for Divine Orbs ("PlayAlertSound 6 300"). It's game audio, so it isn't
# shipped with the app; each copy fetches it from FilterBlade on first use.
DIVINE_URL = "https://www.filterblade.xyz/assets/sounds/AlertSound6.mp3"
_NAME = "divine_AlertSound6.mp3"
_CANDIDATES = [Path(__file__).resolve().parent / "sounds" / _NAME, DATA_DIR / "sounds" / _NAME]
_fetch_lock = threading.Lock()


def divine_sound() -> Path | None:
    return next((p for p in _CANDIDATES if p.exists()), None)


def fetch_divine() -> Path | None:
    """Download the sound if no copy exists yet. Safe to call from any thread."""
    with _fetch_lock:
        found = divine_sound()
        if found:
            return found
        target = _CANDIDATES[-1]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(DIVINE_URL, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read()
            if not data.startswith((b"ID3", b"\xff")):  # MP3 header or frame sync
                return None
            target.write_bytes(data)
            return target
        except OSError:
            return None


def prefetch():
    threading.Thread(target=fetch_divine, daemon=True).start()


_winmm = ctypes.WinDLL("winmm")
_mci = _winmm.mciSendStringW
_mci.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
_ids = itertools.count()


def _play_blocking(path: Path, volume: int):
    alias = f"cc_alert_{next(_ids)}"
    if _mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, None) != 0:
        return
    try:
        _mci(f"setaudio {alias} volume to {max(0, min(100, volume)) * 10}", None, 0, None)
        _mci(f"play {alias} wait", None, 0, None)
    finally:
        _mci(f"close {alias}", None, 0, None)


def play(volume: int = 40):
    """Fire-and-forget playback of the Divine sound; volume is 0-100."""
    if volume <= 0:
        return

    def run():
        path = divine_sound() or fetch_divine()
        if path:
            _play_blocking(path, volume)

    threading.Thread(target=run, daemon=True).start()
