"""Global low-level mouse hook that can swallow left clicks aimed at Path of Exile 2.

Only left clicks whose target window is the game are ever touched; clicks on
this app, the desktop or anything else always pass through. The hook does not
generate any input - it only drops the user's own clicks while blocking.
"""

from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_MOUSE_LL = 14
HC_ACTION = 0
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
DOWN_TO_UP = {WM_LBUTTONDOWN: WM_LBUTTONUP, WM_RBUTTONDOWN: WM_RBUTTONUP}
UP_MSGS = {WM_LBUTTONUP, WM_RBUTTONUP}
# A right click this close (px) to where the last roll was applied is treated
# as applying currency too; right clicks elsewhere (picking up an orb) aren't.
APPLY_RADIUS = 60
WM_QUIT = 0x0012
WM_TIMER = 0x0113
GA_ROOT = 2
THREAD_PRIORITY_TIME_CRITICAL = 15
REHOOK_MS = 15000
MONITOR_DEFAULTTONEAREST = 2

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
kernel32.GetCurrentThread.restype = wintypes.HANDLE
kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE

POE_WINDOW_CLASS = "POEWindowClass"


def is_poe_window(hwnd) -> bool:
    if not hwnd:
        return False
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    if buf.value == POE_WINDOW_CLASS:
        return True
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value.startswith("Path of Exile 2")


def monitor_work_area(x: int, y: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the work area of the monitor at (x, y)."""
    mon = user32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def find_poe_window():
    hwnd = user32.FindWindowW(POE_WINDOW_CLASS, None)
    return hwnd or None


def poe_is_foreground() -> bool:
    return is_poe_window(user32.GetForegroundWindow())


class MouseGate:
    """Owns the hook thread.

    * ``locked``  - a target mod was found; every left and right click into the
      game is dropped until :meth:`unlock` is called from the app.
    * ``gate``    - when enabled and armed, each click that applies currency
      closes the gate, and further left/right clicks into the game are dropped
      until the scanner has checked the result (:meth:`release_gate`). This
      stops fast spam from rolling past a good item before the OCR has seen it.

    Left clicks always count as applying currency. Right clicks count when
    they land on the item being rolled (near the last applying click), so
    right-clicking an orb in the stash stays instant.

    Events are pushed to ``events`` as ``(kind, timestamp)`` tuples, where kind
    is "click" (a click reached the game) or "blocked_lock"/"blocked_gate".
    """

    def __init__(self):
        self.events: queue.Queue = queue.Queue()
        self.armed = False
        self.gate_enabled = True
        self._locked = False
        self._gate_closed = False
        self._gate_closed_at = 0.0
        self.gate_timeout = 3.0  # failsafe: never hold the gate longer than this
        self._swallow_up: set[int] = set()  # up-messages to drop (their down was dropped)
        self._apply_pt: tuple[int, int] | None = None
        # Screen area around the tooltip region; the item you're rolling sits
        # right next to its tooltip, so right clicks here count as applying.
        self.apply_area: tuple[int, int, int, int] | None = None
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook = None
        self._proc = HOOKPROC(self._callback)  # keep a reference alive
        self._root_cache: tuple[int, bool] = (0, False)
        self.error: str | None = None
        self._started = threading.Event()

    # ----- state used by the app / scanner --------------------------------
    @property
    def locked(self) -> bool:
        return self._locked

    def lock(self):
        self._locked = True

    def unlock(self):
        self._locked = False
        self._gate_closed = False

    def release_gate(self):
        self._gate_closed = False

    def _blocking(self) -> str | None:
        if self._locked:
            return "blocked_lock"
        if self._gate_closed:
            if time.monotonic() - self._gate_closed_at > self.gate_timeout:
                self._gate_closed = False
                return None
            return "blocked_gate"
        return None

    # ----- hook -------------------------------------------------------------
    def _target_is_poe(self, pt: wintypes.POINT) -> bool:
        hwnd = user32.WindowFromPoint(pt)
        root = user32.GetAncestor(hwnd, GA_ROOT) if hwnd else None
        key = root or 0
        if key == self._root_cache[0]:
            return self._root_cache[1]
        res = is_poe_window(root)
        self._root_cache = (key, res)
        return res

    def set_region(self, region: tuple[int, int, int, int] | None):
        if not region:
            self.apply_area = None
            return
        x, y, w, h = region
        mx, my = int(w * 0.15), int(h * 0.5)
        self.apply_area = (x - mx, y - my, x + w + mx, y + h + my)

    def _near_apply_point(self, x: int, y: int) -> bool:
        a = self.apply_area
        if a and a[0] <= x <= a[2] and a[1] <= y <= a[3]:
            return True
        if self._apply_pt is None:
            return False
        return abs(x - self._apply_pt[0]) <= APPLY_RADIUS and abs(y - self._apply_pt[1]) <= APPLY_RADIUS

    def _callback(self, n_code, w_param, l_param):
        try:
            if n_code == HC_ACTION:
                if w_param in UP_MSGS:
                    if w_param in self._swallow_up:
                        self._swallow_up.discard(w_param)
                        return 1
                elif w_param in DOWN_TO_UP:
                    info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    if self._target_is_poe(info.pt):
                        reason = self._blocking()
                        if reason:
                            self._swallow_up.add(DOWN_TO_UP[w_param])
                            self.events.put_nowait((reason, time.monotonic()))
                            return 1
                        x, y = info.pt.x, info.pt.y
                        applies = w_param == WM_LBUTTONDOWN or self._near_apply_point(x, y)
                        if self.armed and applies:
                            self._apply_pt = (x, y)
                            if self.gate_enabled:
                                self._gate_closed = True
                                self._gate_closed_at = time.monotonic()
                            self.events.put_nowait(("click", time.monotonic()))
        except Exception:  # never let an exception kill system input
            pass
        return user32.CallNextHookEx(self._hook, n_code, w_param, l_param)

    def _install(self):
        return user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc, kernel32.GetModuleHandleW(None), 0)

    def _run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        # Windows silently drops a low-level hook that answers too slowly, so
        # run this thread ahead of everything else in the app...
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL)
        self._hook = self._install()
        if not self._hook:
            self.error = f"SetWindowsHookEx failed (error {ctypes.get_last_error()})"
            self._started.set()
            return
        self._started.set()
        # ...and re-install it regularly in case Windows dropped it anyway.
        user32.SetTimer(None, 0, REHOOK_MS, None)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER:
                new = self._install()
                if new:
                    old, self._hook = self._hook, new
                    user32.UnhookWindowsHookEx(old)
        user32.UnhookWindowsHookEx(self._hook)
        self._hook = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._started.clear()
        self._thread = threading.Thread(target=self._run, name="mouse-hook", daemon=True)
        self._thread.start()
        self._started.wait(2.0)
        if self.error:
            raise RuntimeError(self.error)

    def stop(self):
        if self._thread and self._thread.is_alive():
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread.join(2.0)
