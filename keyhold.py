"""Hold the Shift key down on the user's behalf (so currency stays on the cursor).

This only changes the Shift key's up/down state; it never clicks or presses
anything else. The app decides when Shift should be held (armed, PoE2 is the
active window, no target hit) and calls :meth:`ShiftHolder.want` regularly.
"""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
MAPVK_VK_TO_VSC = 0


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):  # only here so the union has the right size
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

_SCAN = user32.MapVirtualKeyW(VK_LSHIFT, MAPVK_VK_TO_VSC)


def _send_shift(up: bool):
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.u.ki = KEYBDINPUT(wVk=VK_LSHIFT, wScan=_SCAN, dwFlags=KEYEVENTF_KEYUP if up else 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def shift_is_down() -> bool:
    return bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)


class ShiftHolder:
    def __init__(self):
        self.holding = False
        atexit.register(self.release)  # never leave Shift stuck down

    def want(self, hold: bool):
        """Call regularly with whether Shift should be held right now."""
        if hold:
            # Press again if it isn't down - e.g. you tapped Shift yourself,
            # and letting go of it released ours too.
            if not self.holding or not shift_is_down():
                _send_shift(up=False)
                self.holding = True
        else:
            self.release()

    def release(self):
        if self.holding:
            _send_shift(up=True)
            self.holding = False
