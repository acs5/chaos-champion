"""Chaos Champion - stop spamming orbs the moment Path of Exile 2 rolls what you want.

Pick an item class and target mods (from poe2db), mark the tooltip area on
screen, then arm. While armed, every left click into the game is followed by
a screen read of the tooltip; when a target mod at the wanted tier shows up,
left clicks into the game are blocked until you dismiss the alert here.
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from ctypes import wintypes
from tkinter import messagebox, ttk

# Must happen before Tk starts so screen coordinates are real pixels.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from PIL import Image, ImageTk

import poe2db
from engine import Scanner
from matcher import Matcher, Target, format_mod
from keyhold import ShiftHolder
from mouseblock import MouseGate, find_poe_window, monitor_work_area, poe_is_foreground
from ocr import Capturer
import sound
import theme
from rolllog import LOG_DIR, format_entry, list_sessions, mod_summary, read_session

SETTINGS_FILE = poe2db.DATA_DIR / "settings.json"
MADE_BY = "Alex Carlton"
VERSION = "1.4.3"
ICON_FILE = Path(__file__).resolve().parent / "assets" / "icon.ico"
COUNTDOWN_S = 3


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def mod_tag(g: poe2db.ModGroup) -> str:
    """Short source label: P / S for normal affixes, the socketable's name otherwise."""
    return g.affix[0] if g.source == poe2db.BASE_SOURCE else g.source


class RegionPicker(tk.Toplevel):
    """Full-screen frozen screenshot; drag a rectangle around the tooltip."""

    def __init__(self, master, shot: Image.Image, origin: tuple[int, int], on_done):
        super().__init__(master)
        self.on_done = on_done
        self.origin = origin
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{shot.width}x{shot.height}+{origin[0]}+{origin[1]}")
        dim = Image.blend(shot, Image.new("RGB", shot.size, (0, 0, 0)), 0.35)
        self._bright = ImageTk.PhotoImage(shot)
        self._dim = ImageTk.PhotoImage(dim)
        self.canvas = tk.Canvas(self, width=shot.width, height=shot.height, highlightthickness=0, cursor="cross")
        self.canvas.pack()
        self.canvas.create_image(0, 0, image=self._dim, anchor="nw")
        self.canvas.create_text(
            shot.width // 2, 40,
            text="Drag a box around the item's modifier lines.  Esc = cancel",
            fill="#ffd36b", font=("Segoe UI", 18, "bold"),
        )
        self._start = None
        self._rect = None
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.bind("<Escape>", lambda e: self._finish(None))
        self.focus_force()

    def _press(self, e):
        self._start = (e.x, e.y)
        if self._rect:
            self.canvas.delete(self._rect)
        self._rect = self.canvas.create_rectangle(e.x, e.y, e.x, e.y, outline="#ff4040", width=2)

    def _drag(self, e):
        if self._start:
            self.canvas.coords(self._rect, *self._start, e.x, e.y)

    def _release(self, e):
        if not self._start:
            return
        x0, y0 = self._start
        x1, y1 = e.x, e.y
        left, top = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w < 20 or h < 10:
            self._start = None
            return
        self._finish((left + self.origin[0], top + self.origin[1], w, h))

    def _finish(self, region):
        self.destroy()
        self.on_done(region)


# NeverSink filter (FilterBlade) Divine Orb label: red text + border on white.
DIVINE_RED = "#ff0000"
DIVINE_BG = "#ffffff"
LABEL_FONT = ("Georgia", 13, "bold")


class HighlightOverlay(tk.Toplevel):
    """Click-through red outline around the matched mod line(s) on screen."""

    KEY = "#010203"  # drawn in this colour = fully transparent

    def __init__(self, master, boxes: list[tuple[int, int, int, int]]):
        super().__init__(master)
        pad = 6
        x0 = min(b[0] for b in boxes) - pad
        y0 = min(b[1] for b in boxes) - pad
        x1 = max(b[0] + b[2] for b in boxes) + pad
        y1 = max(b[1] + b[3] for b in boxes) + pad
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=self.KEY)
        self.attributes("-transparentcolor", self.KEY)
        self.geometry(f"{x1 - x0}x{y1 - y0}+{x0}+{y0}")
        c = tk.Canvas(self, width=x1 - x0, height=y1 - y0, bg=self.KEY, highlightthickness=0)
        c.pack()
        for x, y, w, h in boxes:
            c.create_rectangle(x - x0 - pad + 2, y - y0 - pad + 2, x - x0 + w + pad - 2, y - y0 + h + pad - 2,
                               outline=DIVINE_RED, width=2)


class AlertWindow(tk.Toplevel):
    """Small loot-label style notice, styled like a Divine Orb drop."""

    def __init__(self, master, hits, on_close, boxes: list, region: tuple[int, int, int, int] | None):
        super().__init__(master)
        self.on_close = on_close
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=DIVINE_RED)
        self.inner = tk.Frame(self, bg=DIVINE_BG)
        self.inner.pack(padx=2, pady=2)
        tk.Label(self.inner, text="Target rolled", bg=DIVINE_BG, fg=DIVINE_RED,
                 font=("Georgia", 15, "bold")).pack(padx=18, pady=(10, 0))
        tk.Label(self.inner, text="Clicks into the game are paused", bg=DIVINE_BG, fg="#707070",
                 font=("Segoe UI", 9)).pack(padx=18)
        for _tgt, fm in hits:
            tier = "T?" if fm.approx else f"T{fm.tier.tier}"
            tk.Label(self.inner, text=f"{tier}  {format_mod(fm)}", bg=DIVINE_BG,
                     fg=DIVINE_RED, font=LABEL_FONT).pack(padx=18, pady=(6, 0))
            if fm.group.source != poe2db.BASE_SOURCE:
                tk.Label(self.inner, text=fm.group.source, bg=DIVINE_BG, fg="#707070",
                         font=("Segoe UI", 9)).pack(padx=18)
            if fm.approx:
                tk.Label(self.inner, text="Tier unclear - the numbers may be summed with another mod. Check it.",
                         bg=DIVINE_BG, fg="#707070", font=("Segoe UI", 9)).pack(padx=18)
        btns = tk.Frame(self.inner, bg=DIVINE_BG)
        btns.pack(padx=14, pady=12)
        btn = dict(font=("Segoe UI", 9, "bold"), bd=0, padx=12, pady=5, cursor="hand2", relief="flat")
        tk.Button(btns, text="Done", bg=DIVINE_RED, fg=DIVINE_BG, activebackground="#cc0000",
                  activeforeground=DIVINE_BG, command=lambda: self._close(disarm=True), **btn).pack(side="left", padx=4)
        tk.Button(btns, text="Keep rolling", bg=DIVINE_BG, fg=DIVINE_RED, activebackground="#ffe5e5",
                  activeforeground=DIVINE_RED, highlightthickness=1, highlightbackground=DIVINE_RED,
                  command=lambda: self._close(disarm=False), **btn).pack(side="left", padx=4)
        self.bind("<Escape>", lambda e: self._close(disarm=True))
        self.highlight = HighlightOverlay(master, boxes) if boxes else None
        self._place(boxes, region)

    def _place(self, boxes, region):
        """Centred on the monitor the game is on, away from the mouse and the item."""
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        if boxes:
            ref = boxes[0]
        elif region:
            ref = region
        else:
            pt = wintypes.POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            ref = (pt.x, pt.y, 0, 0)
        left, top, right, bottom = monitor_work_area(ref[0] + ref[2] // 2, ref[1] + ref[3] // 2)
        x = left + (right - left - w) // 2
        y = top + (bottom - top - h) // 2
        self.geometry(f"+{x}+{y}")
        # Make sure it ends up above the game even if the game grabbed focus.
        self.after(50, self.nudge)

    def nudge(self):
        """Clicked the game while paused: bring the label back on top, gently."""
        if self.highlight:
            self.highlight.lift()
        self.lift()
        self.attributes("-topmost", True)

    def destroy(self):
        if self.highlight and self.highlight.winfo_exists():
            self.highlight.destroy()
        super().destroy()

    def _close(self, disarm: bool):
        self.destroy()
        self.on_close(disarm)


class LogPage(tk.Frame):
    """Roll log: scroll and search through this session or earlier ones."""

    def __init__(self, parent, app: "App"):
        super().__init__(parent, bg=theme.BG_DEFAULT)
        self.app = app
        self.sessions: list = []
        self.entries: list[dict] = []
        self.live_entries: list[dict] = []  # this session, kept in memory
        self._matches: list[str] = []
        self._cur = -1
        self._search_job = None
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        card = theme.Card(self, "Roll log")
        card.grid(row=0, column=0, sticky="nsew")
        b = card.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(2, weight=1)

        bar = tk.Frame(b, bg=theme.BG_PAPER)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew")
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="\U0001F50D", style="Card.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.query = tk.StringVar()
        self.query.trace_add("write", lambda *a: self._schedule_search())
        self.search_entry = ttk.Entry(bar, textvariable=self.query)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.search_entry.bind("<Return>", lambda e: self.next_match(1))
        self.search_entry.bind("<Shift-Return>", lambda e: self.next_match(-1))
        self.search_entry.bind("<Escape>", lambda e: self.query.set(""))
        ttk.Button(bar, text="▲", width=3, command=lambda: self.next_match(-1)).grid(row=0, column=2, padx=(6, 2))
        ttk.Button(bar, text="▼", width=3, command=lambda: self.next_match(1)).grid(row=0, column=3)
        self.count_lbl = ttk.Label(bar, text="", style="Muted.TLabel", width=22, anchor="e")
        self.count_lbl.grid(row=0, column=4, padx=(8, 0))
        ttk.Label(bar, text="Search mods, hit / miss, tiers (T1)... all words must match. Enter = next match.",
                  style="Muted.TLabel", wraplength=theme.px(self, 260)).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=(2, 0))

        opts = tk.Frame(b, bg=theme.BG_PAPER)
        opts.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 8))
        opts.columnconfigure(1, weight=1)
        ttk.Label(opts, text="Session", style="Card.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.session_box = ttk.Combobox(opts, state="readonly", width=24)
        self.session_box.grid(row=0, column=1, sticky="w")
        self.session_box.bind("<<ComboboxSelected>>", lambda e: self.load_selected())
        self.hits_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Hits only", variable=self.hits_only, command=self.render).grid(
            row=0, column=2, padx=(12, 0))
        self.raw = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Raw OCR text", variable=self.raw, command=self.render).grid(
            row=0, column=3, padx=(12, 0))
        ttk.Button(opts, text="Refresh", command=self.refresh).grid(row=0, column=4, padx=(12, 4))
        ttk.Button(opts, text="Open folder", command=self._open_folder).grid(row=0, column=5)

        self.text = theme.text_widget(b, height=10)
        sb = ttk.Scrollbar(b, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set, state="disabled")
        self.text.grid(row=2, column=0, sticky="nsew")
        sb.grid(row=2, column=1, sticky="ns")
        t = self.text
        t.tag_configure("head", foreground=theme.TEXT_PRIMARY, font=(theme.MONO_FONT, 10, "bold"))
        t.tag_configure("body", foreground=theme.LOG_TEXT)
        t.tag_configure("raw", foreground=theme.TEXT_SECONDARY)
        t.tag_configure("hit", foreground=theme.ERROR, font=(theme.MONO_FONT, 10, "bold"))
        t.tag_configure("note", foreground=theme.TEXT_SECONDARY)
        t.tag_configure("match", background=theme.PRIMARY_DARK, foreground="white")
        t.tag_configure("current", background=theme.PRIMARY_LIGHT, foreground=theme.BG_DEFAULT)
        t.tag_raise("match")
        t.tag_raise("current")
        self.refresh()

    # ---- sessions
    def _is_live(self) -> bool:
        i = self.session_box.current()
        return 0 <= i < len(self.sessions) and self.sessions[i] == self.app.scanner.log.dir

    def refresh(self):
        self.sessions = list_sessions()
        live = self.app.scanner.log.dir
        if live not in self.sessions:
            self.sessions.insert(0, live)  # nothing written yet this session
        names = [self._session_name(d) + ("  • now" if d == live else "") for d in self.sessions]
        keep = self.session_box.current()
        self.session_box["values"] = names
        self.session_box.current(keep if 0 <= keep < len(names) else 0)
        self.load_selected()

    @staticmethod
    def _session_name(folder) -> str:
        try:
            return time.strftime("%b %d, %H:%M:%S", time.strptime(folder.name, "%Y-%m-%d_%H%M%S"))
        except ValueError:
            return folder.name

    def load_selected(self):
        if self._is_live():
            self.entries = self.live_entries
        else:
            i = self.session_box.current()
            self.entries = read_session(self.sessions[i]) if 0 <= i < len(self.sessions) else []
        self.render()

    def add_live(self, entry: dict):
        self.live_entries.append(entry)
        if len(self.live_entries) > 5000:
            del self.live_entries[:1000]
        if not self._is_live():
            return
        if not self._passes(entry, self._terms()):
            self._update_count()
            return
        t = self.text
        at_bottom = t.yview()[1] >= 0.999
        t.config(state="normal")
        start = t.index("end-1c")
        self._insert(entry)
        self._highlight(start, "end-1c", self._terms())
        t.config(state="disabled")
        self._update_count()
        if at_bottom and self._cur < 0:
            t.see("end")

    # ---- rendering
    def _terms(self) -> list[str]:
        return self.query.get().lower().split()

    def _passes(self, e: dict, terms: list[str]) -> bool:
        if self.hits_only.get() and e["result"] != "HIT":
            return False
        if not terms:
            return True
        hay = format_entry(e, self.raw.get()).lower()
        return all(term in hay for term in terms)

    def _insert(self, e: dict):
        t = self.text
        lines = format_entry(e, self.raw.get()).splitlines(keepends=True)
        hit = e["result"] == "HIT"
        for i, line in enumerate(lines):
            if not e["roll"]:
                tag = "note"
            elif hit:
                tag = "hit"
            elif i == 0:
                tag = "head"
            else:
                tag = "raw" if line.lstrip().startswith("|") else "body"
            t.insert("end", line, tag)

    def render(self):
        t = self.text
        terms = self._terms()
        t.config(state="normal")
        t.delete("1.0", "end")
        shown = 0
        for e in self.entries:
            if self._passes(e, terms):
                self._insert(e)
                shown += 1
        if not shown:
            t.insert("end", "No rolls logged yet." if not self.entries else "No rolls match.", "note")
        self._highlight("1.0", "end-1c", terms)
        t.config(state="disabled")
        self._cur = -1
        self._update_count()
        t.see("end")

    def _highlight(self, start, end, terms):
        t = self.text
        for term in terms:
            idx = start
            while True:
                idx = t.search(term, idx, stopindex=end, nocase=True)
                if not idx:
                    break
                stop = f"{idx}+{len(term)}c"
                t.tag_add("match", idx, stop)
                idx = stop

    def _update_count(self):
        rolls = [e for e in self.entries if e["roll"]]
        hits = sum(1 for e in rolls if e["result"] == "HIT")
        terms = self._terms()
        if terms or self.hits_only.get():
            shown = sum(1 for e in rolls if self._passes(e, terms))
            self.count_lbl.config(text=f"{shown} of {len(rolls)} rolls")
        else:
            self.count_lbl.config(text=f"{len(rolls)} rolls · {hits} hits")

    def _schedule_search(self):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(180, self.render)

    def next_match(self, step: int):
        t = self.text
        ranges = t.tag_ranges("match")
        if not ranges:
            return
        starts = [str(ranges[i]) for i in range(0, len(ranges), 2)]
        self._cur = (self._cur + step) % len(starts) if self._cur >= 0 else (len(starts) - 1 if step < 0 else 0)
        t.tag_remove("current", "1.0", "end")
        i = self._cur
        t.tag_add("current", ranges[2 * i], ranges[2 * i + 1])
        t.see(starts[i])

    def _open_folder(self):
        i = self.session_box.current()
        folder = self.sessions[i] if 0 <= i < len(self.sessions) else LOG_DIR
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Chaos Champion  —  made by {MADE_BY}")
        try:
            self.iconbitmap(default=str(ICON_FILE))  # also used by every popup window
        except tk.TclError:
            pass
        sound.prefetch()
        self.settings = load_settings()
        theme.apply(self)

        self.ui_q: queue.Queue = queue.Queue()
        self.gate = MouseGate()
        self.scanner = Scanner(self.gate, self.ui_q)
        self.classes: list[dict] = []
        self.groups: list[poe2db.ModGroup] = []
        self.group_by_id: dict[str, poe2db.ModGroup] = {}
        self.targets: list[Target] = []
        self.region = tuple(self.settings["region"]) if self.settings.get("region") else None
        self.alert: AlertWindow | None = None
        self._last_hits = []
        self.blocked_gate = 0
        self._preview_img = None

        self._build_ui()
        # Never smaller than what the layout needs, so nothing gets cut off.
        self.update_idletasks()
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        geo = self.settings.get("geometry")
        if geo:
            self.geometry(geo)
        self._apply_scanner_settings()
        try:
            self.gate.start()
        except Exception as e:
            messagebox.showerror("Chaos Champion", f"Could not install the mouse hook:\n{e}")
        self.scanner.start()
        self.protocol("WM_DELETE_WINDOW", self._on_quit)
        self.after(30, self._poll)
        self.after(500, self._check_game)
        self.shift = ShiftHolder()
        self.after(40, self._shift_tick)
        self._load_classes(refresh=False)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        content = tk.Frame(self, bg=theme.BG_DEFAULT)
        pad = theme.px(self, 12)
        content.grid(row=0, column=1, sticky="nsew", padx=pad, pady=pad)
        content.rowconfigure(0, weight=1)
        content.columnconfigure(0, weight=1)
        self.pages = {
            "craft": self._build_craft_page(content),
            "scanner": self._build_scanner_page(content),
            "log": LogPage(content, self),
        }
        for p in self.pages.values():
            p.grid(row=0, column=0, sticky="nsew")
        self.log_page: LogPage = self.pages["log"]
        self._show_page(self.settings.get("page", "craft"))

    def _build_sidebar(self):
        side = tk.Frame(self, bg=theme.BG_PAPER, width=theme.px(self, 150))
        side.grid(row=0, column=0, sticky="nsew")
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(5, weight=1)
        logo = tk.Frame(side, bg=theme.BG_PAPER)
        logo.grid(row=0, column=0, sticky="ew", padx=theme.px(self, 11), pady=(theme.px(self, 12), theme.px(self, 8)))
        tk.Label(logo, text="Chaos Champion", bg=theme.BG_PAPER, fg=theme.TEXT_PRIMARY,
                 font=(theme.UI_FONT, 14, "bold")).pack(anchor="w")
        tk.Label(logo, text="PoE2 craft stopper", bg=theme.BG_PAPER, fg=theme.TEXT_SECONDARY,
                 font=(theme.UI_FONT, 9)).pack(anchor="w")
        tag = tk.Label(logo, text=f"made by {MADE_BY}", bg=theme.BG_PAPER_LIGHT, fg=theme.PRIMARY_LIGHT,
                       font=(theme.UI_FONT, 8, "bold"), padx=theme.px(self, 5), pady=theme.px(self, 1))
        tag.pack(anchor="w", pady=(theme.px(self, 4), 0))
        tk.Frame(side, bg=theme.DIVIDER, height=1).grid(row=1, column=0, sticky="ew", pady=(0, theme.px(self, 6)))
        self.nav = {
            "craft": theme.NavButton(side, "Craft", "◆", lambda: self._show_page("craft")),
            "scanner": theme.NavButton(side, "Scanner", "◎", lambda: self._show_page("scanner")),
            "log": theme.NavButton(side, "Roll log", "☰", lambda: self._show_page("log")),
        }
        for i, nb in enumerate(self.nav.values()):
            nb.grid(row=2 + i, column=0, sticky="ew")

        # Always-visible status + arm control.
        st = tk.Frame(side, bg=theme.BG_PAPER)
        p = theme.px(self, 11)
        st.grid(row=6, column=0, sticky="ew", padx=p, pady=(0, p))
        st.columnconfigure(0, weight=1)
        tk.Frame(st, bg=theme.DIVIDER, height=1).grid(row=0, column=0, sticky="ew", pady=(0, theme.px(self, 8)))
        self.status_pill = theme.StatusPill(st)
        self.status_pill.grid(row=1, column=0, sticky="ew")
        # Detail lines only take up space when they have something to say.
        self.rolls_lbl = ttk.Label(st, text="", style="Muted.TLabel")
        self.last_lbl = ttk.Label(st, text="", style="Muted.TLabel")
        self.shift_lbl = ttk.Label(st, text="", style="Muted.TLabel", foreground=theme.PRIMARY_LIGHT)
        self.region_warn = ttk.Label(st, text="", style="Muted.TLabel", foreground=theme.WARNING)
        for row, lbl in ((2, self.rolls_lbl), (3, self.last_lbl), (5, self.shift_lbl), (6, self.region_warn)):
            lbl.grid(row=row, column=0, sticky="w")
            lbl.grid_remove()
        self.game_lbl = ttk.Label(st, text="", style="Muted.TLabel")
        self.game_lbl.grid(row=4, column=0, sticky="w", pady=(theme.px(self, 2), 0))
        self.arm_btn = ttk.Button(st, text="ARM", style="Big.Primary.TButton", command=self._toggle_arm,
                                  cursor="hand2")
        self.arm_btn.grid(row=7, column=0, sticky="ew", pady=(theme.px(self, 8), 0))
        tk.Label(side, text=f"v{VERSION}  •  © {MADE_BY}", bg=theme.BG_PAPER, fg=theme.TEXT_SECONDARY,
                 font=(theme.UI_FONT, 8)).grid(row=7, column=0, pady=(0, theme.px(self, 6)))

    def _build_craft_page(self, parent):
        page = tk.Frame(parent, bg=theme.BG_DEFAULT)
        page.columnconfigure(0, weight=3, uniform="cols")
        page.columnconfigure(1, weight=2, uniform="cols")
        page.rowconfigure(1, weight=1)
        gap = theme.px(self, 8)

        item = theme.Card(page, "Item being crafted")
        item.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, gap))
        b = item.body
        b.columnconfigure(1, weight=1)
        ttk.Label(b, text="Item class (poe2db)", style="Card.TLabel").grid(row=0, column=0, padx=(0, 8))
        self.class_var = tk.StringVar()
        self.class_box = ttk.Combobox(b, textvariable=self.class_var, state="readonly", width=24)
        self.class_box.grid(row=0, column=1, sticky="ew")
        self.class_box.bind("<<ComboboxSelected>>", lambda e: self._load_mods(refresh=False))
        ttk.Button(b, text="Re-download", command=lambda: self._load_mods(refresh=True)).grid(
            row=0, column=2, padx=(8, 4))
        ttk.Button(b, text="Refresh classes", command=lambda: self._load_classes(refresh=True)).grid(
            row=0, column=3)
        self.load_status = ttk.Label(b, text="", style="Muted.TLabel")
        self.load_status.grid(row=1, column=0, columnspan=4, sticky="w", pady=(4, 0))

        # ---- available mods
        mods = theme.Card(page, "Modifiers this item can roll")
        mods.grid(row=1, column=0, sticky="nsew", padx=(0, gap // 2))
        b = mods.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(1, weight=1)
        sf = tk.Frame(b, bg=theme.BG_PAPER)
        sf.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        sf.columnconfigure(1, weight=1)
        ttk.Label(sf, text="\U0001F50D", style="Card.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self._fill_mod_tree())
        ttk.Entry(sf, textvariable=self.search_var).grid(row=0, column=1, sticky="ew")
        self.mod_tree = ttk.Treeview(b, columns=("info",), show="tree headings", selectmode="browse", height=6)
        self.mod_tree.heading("#0", text="Modifier / tier")
        self.mod_tree.heading("info", text="Tiers / ilvl")
        self.mod_tree.column("#0", width=theme.px(self, 150), minwidth=theme.px(self, 100), stretch=True)
        self.mod_tree.column("info", width=theme.px(self, 55), minwidth=theme.px(self, 45), anchor="center",
                             stretch=False)
        sb = ttk.Scrollbar(b, orient="vertical", command=self.mod_tree.yview)
        self.mod_tree.configure(yscrollcommand=sb.set)
        self.mod_tree.grid(row=1, column=0, sticky="nsew")
        sb.grid(row=1, column=1, sticky="ns")
        self.mod_tree.bind("<Double-1>", self._on_mod_double)
        bf = tk.Frame(b, bg=theme.BG_PAPER)
        bf.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        bf.columnconfigure(0, weight=1)
        ttk.Label(bf, text="Double-click a tier to target it", style="Muted.TLabel").grid(row=0, column=0,
                                                                                       sticky="w")
        ttk.Button(bf, text="Add selected  →", style="Primary.TButton", command=self._add_selected,
                   cursor="hand2").grid(row=0, column=1)

        # ---- targets
        tg = theme.Card(page, "Stop when the item rolls")
        tg.grid(row=1, column=1, sticky="nsew", padx=(gap // 2, 0))
        b = tg.body
        b.columnconfigure(0, weight=1)
        b.rowconfigure(0, weight=1)
        self.tgt_tree = ttk.Treeview(b, columns=("tier",), show="tree headings", selectmode="browse", height=6)
        self.tgt_tree.heading("#0", text="Modifier")
        self.tgt_tree.heading("tier", text="Accept")
        self.tgt_tree.column("#0", width=theme.px(self, 120), minwidth=theme.px(self, 80), stretch=True)
        self.tgt_tree.column("tier", width=theme.px(self, 70), minwidth=theme.px(self, 55), anchor="center",
                             stretch=False)
        tsb = ttk.Scrollbar(b, orient="vertical", command=self.tgt_tree.yview)
        self.tgt_tree.configure(yscrollcommand=tsb.set)
        self.tgt_tree.grid(row=0, column=0, sticky="nsew")
        tsb.grid(row=0, column=1, sticky="ns")
        self.tgt_tree.bind("<<TreeviewSelect>>", self._on_target_select)
        tr = tk.Frame(b, bg=theme.BG_PAPER)
        tr.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        tr.columnconfigure(1, weight=1)
        ttk.Label(tr, text="Accept", style="Card.TLabel").grid(row=0, column=0, padx=(0, 6))
        self.tier_var = tk.StringVar()
        self.tier_box = ttk.Combobox(tr, textvariable=self.tier_var, state="readonly", width=10)
        self.tier_box.grid(row=0, column=1, sticky="ew")
        self.tier_box.bind("<<ComboboxSelected>>", self._on_tier_change)
        br = tk.Frame(b, bg=theme.BG_PAPER)
        br.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(br, text="Remove", command=self._remove_target).pack(side="left")
        ttk.Button(br, text="Clear", command=self._clear_targets).pack(side="left", padx=(6, 0))
        nf = tk.Frame(b, bg=theme.BG_PAPER)
        nf.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Label(nf, text="Stop when", style="Card.TLabel").pack(side="left")
        self.need_var = tk.IntVar(value=int(self.settings.get("need", 1)))
        self.need_var.trace_add("write", lambda *a: self._apply_scanner_settings())
        ttk.Spinbox(nf, from_=1, to=6, width=3, textvariable=self.need_var,
                    command=self._apply_scanner_settings).pack(side="left", padx=6)
        ttk.Label(nf, text="of these are on it", style="Card.TLabel").pack(side="left")
        return page

    def _build_scanner_page(self, parent):
        page = tk.Frame(parent, bg=theme.BG_DEFAULT)
        page.columnconfigure(0, weight=1, uniform="cols")
        page.columnconfigure(1, weight=1, uniform="cols")
        page.rowconfigure(1, weight=1)
        gap = theme.px(self, 8)

        reg = theme.Card(page, "Tooltip region")
        reg.grid(row=0, column=0, sticky="nsew", padx=(0, gap // 2), pady=(0, gap))
        b = reg.body
        b.columnconfigure(0, weight=1)
        self.region_lbl = ttk.Label(b, text=self._region_text(), style="Value.TLabel")
        self.region_lbl.grid(row=0, column=0, sticky="w")
        ttk.Label(b, text="Box the item's modifier lines. You get 3 seconds to hover the item first.",
                  style="Muted.TLabel", wraplength=theme.px(self, 210)).grid(row=1, column=0, sticky="w",
                                                                             pady=(2, 8))
        ttk.Button(b, text=f"Select tooltip region ({COUNTDOWN_S}s)", style="Primary.TButton",
                   command=self._pick_region, cursor="hand2").grid(row=2, column=0, sticky="ew")
        ttk.Button(b, text=f"Test scan ({COUNTDOWN_S}s)", command=self._test_scan).grid(
            row=3, column=0, sticky="ew", pady=(6, 0))

        op = theme.Card(page, "Options")
        op.grid(row=0, column=1, sticky="nsew", padx=(gap // 2, 0), pady=(0, gap))
        b = op.body
        b.columnconfigure(1, weight=1)
        self.gate_var = tk.BooleanVar(value=self.settings.get("gate", True))
        ttk.Checkbutton(b, text="Safety gate: hold each click until its roll is checked",
                        variable=self.gate_var, command=self._apply_scanner_settings).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(b, text="Divine sound", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.volume_var = tk.IntVar(value=int(self.settings.get("volume", 35)))
        ttk.Scale(b, from_=0, to=100, variable=self.volume_var, orient="horizontal").grid(
            row=1, column=1, sticky="ew", padx=8, pady=(10, 0))
        ttk.Button(b, text="Test", command=lambda: sound.play(self.volume_var.get())).grid(
            row=1, column=2, pady=(10, 0))
        ttk.Label(b, text="Wait for update (ms)", style="Card.TLabel").grid(row=2, column=0, sticky="w",
                                                                         pady=(10, 0))
        self.timeout_var = tk.IntVar(value=int(self.settings.get("timeout_ms", 1200)))
        self.timeout_var.trace_add("write", lambda *a: self._apply_scanner_settings())
        ttk.Spinbox(b, from_=200, to=3000, increment=100, width=6, textvariable=self.timeout_var,
                    command=self._apply_scanner_settings).grid(row=2, column=1, sticky="w", padx=8, pady=(10, 0))
        self.hold_shift_var = tk.BooleanVar(value=self.settings.get("hold_shift", False))
        ttk.Checkbutton(b, text="Hold Shift for me while armed", variable=self.hold_shift_var).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(12, 0))
        ttk.Label(b, text="Keeps the orb on your cursor so you only click. Only while PoE2 is the active "
                          "window; let go as soon as a target hits or you disarm.",
                  style="Muted.TLabel", wraplength=theme.px(self, 230)).grid(
            row=4, column=0, columnspan=3, sticky="w", padx=(theme.px(self, 14), 0))

        last = theme.Card(page, "Last scan")
        last.grid(row=1, column=0, columnspan=2, sticky="nsew")
        b = last.body
        b.columnconfigure(1, weight=1)
        b.rowconfigure(0, weight=1)
        self.preview = tk.Label(b, text="capture preview", bg=theme.BG_PAPER_LIGHT, fg=theme.TEXT_SECONDARY,
                                width=24, font=(theme.UI_FONT, 9))
        self.preview.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        self.log = theme.text_widget(b, height=9)
        lsb = ttk.Scrollbar(b, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=lsb.set)
        self.log.grid(row=0, column=1, sticky="nsew")
        lsb.grid(row=0, column=2, sticky="ns")
        self.log.tag_configure("mod", foreground=theme.LOG_TEXT)
        self.log.tag_configure("hit", foreground=theme.ERROR, font=(theme.MONO_FONT, 10, "bold"))
        self.log.tag_configure("dim", foreground=theme.TEXT_SECONDARY)
        self.log.tag_configure("err", foreground=theme.WARNING)
        self._log("Nothing scanned yet.\n\nUse Test scan (or arm and roll) to see exactly what the scanner reads:\n"
                  "the mods it recognised with their tiers, and the raw text.\n", "dim")
        return page

    def _show_page(self, name: str):
        if name not in self.pages:
            name = "craft"
        self.current_page = name
        self.pages[name].tkraise()
        for key, nb in self.nav.items():
            nb.set_selected(key == name)
        if name == "log":
            self.log_page.search_entry.focus_set()

    def _region_text(self):
        if not self.region:
            return "Not set yet"
        x, y, w, h = self.region
        return f"{w} × {h}  at  ({x}, {y})"

    @staticmethod
    def _detail(lbl, text: str):
        lbl.config(text=text)
        if text:
            lbl.grid()
        else:
            lbl.grid_remove()

    def _set_status(self, text: str | None = None, kind: str | None = None):
        if text is None:
            text, kind = self._armed_status()
        self.status_pill.set(text, kind)
        self._detail(self.rolls_lbl, f"{self.scanner.rolls} rolls checked" if self.gate.armed else "")

    # ------------------------------------------------------------ loading
    def _run_bg(self, fn, done):
        def worker():
            try:
                res = fn()
                self.ui_q.put(("call", done, res, None))
            except Exception as e:
                self.ui_q.put(("call", done, None, e))

        threading.Thread(target=worker, daemon=True).start()

    def _load_classes(self, refresh: bool):
        self.load_status.config(text="Loading item classes...")
        self._run_bg(lambda: poe2db.list_item_classes(refresh), self._classes_loaded)

    def _classes_loaded(self, classes, err):
        if err:
            self.load_status.config(text="")
            messagebox.showerror("poe2db", f"Could not load item classes:\n{err}")
            return
        self.classes = classes
        self.class_box["values"] = [c["name"] for c in classes]
        self.load_status.config(text=f"{len(classes)} item classes from poe2db")
        last = self.settings.get("class_slug")
        names = {c["slug"]: c["name"] for c in classes}
        if last in names and not self.class_var.get():
            self.class_var.set(names[last])
            self._load_mods(refresh=False)

    def _current_slug(self) -> str | None:
        name = self.class_var.get()
        return next((c["slug"] for c in self.classes if c["name"] == name), None)

    def _load_mods(self, refresh: bool):
        slug = self._current_slug()
        if not slug:
            return
        self._save_targets()
        self.load_status.config(text=f"Loading {slug} from poe2db...")
        self._run_bg(lambda: (slug, poe2db.load_item_class(slug, refresh)), self._mods_loaded)

    def _mods_loaded(self, res, err):
        if err:
            self.load_status.config(text="")
            messagebox.showerror("poe2db", f"Could not load modifiers:\n{err}")
            return
        slug, groups = res
        if slug != self._current_slug():
            return
        self.groups = groups
        self.group_by_id = {g.id: g for g in groups}
        self.scanner.matcher = Matcher(groups)
        self.scanner.reset_baseline()
        sockets = sorted({g.source for g in groups if g.source != poe2db.BASE_SOURCE})
        extra = f"  ·  socketables: {', '.join(sockets)}" if sockets else ""
        self.load_status.config(text=f"{len(groups)} modifier groups{extra}")
        saved = self.settings.get("targets", {}).get(slug, [])
        self.targets = [Target(**t) for t in saved if t["group_id"] in self.group_by_id]
        self._fill_mod_tree()
        self._fill_targets()

    # ---------------------------------------------------------- mod tree
    def _fill_mod_tree(self):
        tree = self.mod_tree
        tree.delete(*tree.get_children())
        q = self.search_var.get().strip().lower()
        parents = {}
        for affix in ("Prefix", "Suffix"):
            parents[(poe2db.BASE_SOURCE, affix)] = tree.insert("", "end", text=affix + "es", open=True)
        for g in self.groups:  # one section per socketable, e.g. Katla's Gloom
            if g.source != poe2db.BASE_SOURCE and (g.source, None) not in parents:
                parents[(g.source, None)] = tree.insert("", "end", text=f"{g.source}  (socketable)", open=bool(q))
        for g in self.groups:
            if q and q not in g.label.lower() and not any(q in t.name.lower() for t in g.tiers):
                continue
            parent = parents[(g.source, g.affix if g.source == poe2db.BASE_SOURCE else None)]
            gi = tree.insert(parent, "end", iid="g:" + g.id, text=g.label, values=(len(g.tiers),))
            for t in g.tiers:
                tree.insert(gi, "end", iid=f"t:{t.tier}:{g.id}", text=f"T{t.tier}  {t.name}:  {t.text}",
                            values=(t.level,))

    def _selected_mod(self) -> tuple[poe2db.ModGroup, int] | None:
        sel = self.mod_tree.selection()
        if not sel:
            return None
        iid = sel[0]
        if iid.startswith("t:"):
            _, tier, gid = iid.split(":", 2)
            return self.group_by_id[gid], int(tier)
        if iid.startswith("g:"):
            g = self.group_by_id[iid[2:]]
            return g, len(g.tiers)
        return None

    def _on_mod_double(self, e):
        iid = self.mod_tree.identify_row(e.y)
        if iid.startswith("t:"):
            self.mod_tree.selection_set(iid)
            self._add_selected()

    def _add_selected(self):
        s = self._selected_mod()
        if not s:
            return
        g, tier = s
        for t in self.targets:
            if t.group_id == g.id:
                t.max_tier = tier
                break
        else:
            self.targets.append(Target(g.id, tier))
        self._fill_targets(select=g.id)

    # ------------------------------------------------------------ targets
    def _tier_text(self, g: poe2db.ModGroup, tier: int) -> str:
        if tier >= len(g.tiers):
            return "Any tier"
        return f"T{tier}+"

    def _fill_targets(self, select: str | None = None):
        tree = self.tgt_tree
        tree.delete(*tree.get_children())
        for t in self.targets:
            g = self.group_by_id[t.group_id]
            tree.insert("", "end", iid=t.group_id, text=f"[{mod_tag(g)}] {g.label}",
                        values=(self._tier_text(g, t.max_tier),))
        if select and tree.exists(select):
            tree.selection_set(select)
        self._apply_scanner_settings()
        self._save_targets()

    def _target_for(self, gid) -> Target | None:
        return next((t for t in self.targets if t.group_id == gid), None)

    def _on_target_select(self, e=None):
        sel = self.tgt_tree.selection()
        if not sel:
            self.tier_box["values"] = []
            self.tier_var.set("")
            return
        g = self.group_by_id[sel[0]]
        t = self._target_for(sel[0])
        values = [f"T{x.tier} or better  (ilvl {x.level}: {x.text})" for x in g.tiers]
        values[-1] = f"Any tier  (T{g.tiers[-1].tier}: {g.tiers[-1].text})"
        self.tier_box["values"] = values
        self.tier_var.set(values[min(t.max_tier, len(values)) - 1])

    def _on_tier_change(self, e=None):
        sel = self.tgt_tree.selection()
        if not sel:
            return
        t = self._target_for(sel[0])
        t.max_tier = self.tier_box.current() + 1
        self._fill_targets(select=sel[0])

    def _remove_target(self):
        sel = self.tgt_tree.selection()
        if sel:
            self.targets = [t for t in self.targets if t.group_id != sel[0]]
            self._fill_targets()
            self._on_target_select()

    def _clear_targets(self):
        self.targets = []
        self._fill_targets()
        self._on_target_select()

    def _save_targets(self):
        slug = self._current_slug()
        if slug and self.groups:
            self.settings.setdefault("targets", {})[slug] = [t.__dict__ for t in self.targets]

    # ------------------------------------------------------------ scanner
    def _apply_scanner_settings(self):
        try:
            need = int(self.need_var.get())
        except (tk.TclError, ValueError):
            need = 1
        try:
            timeout = int(self.timeout_var.get())
        except (tk.TclError, ValueError):
            timeout = 1200
        self.scanner.region = self.region
        self.gate.set_region(self.region)
        self.scanner.targets = [Target(t.group_id, t.max_tier) for t in self.targets]
        self.scanner.need = need
        self.scanner.timeout_s = timeout / 1000
        self.gate.gate_enabled = self.gate_var.get()

    def _countdown(self, label: str, then, n=COUNTDOWN_S):
        if n <= 0:
            self._set_status()
            then()
            return
        self._set_status(f"{label} in {n}…", "wait")
        self._detail(self.last_lbl, "hover the item in game")
        self.after(1000, lambda: self._countdown(label, then, n - 1))

    def _pick_region(self):
        def grab():
            self._detail(self.last_lbl, "")
            cap = Capturer()
            try:
                pt = wintypes.POINT()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
                shot, origin = cap.grab_monitor_at(pt.x, pt.y)
            finally:
                cap.close()
            RegionPicker(self, shot, origin, self._region_picked)

        self._countdown("Capture", grab)

    def _region_picked(self, region):
        if region:
            self.region = region
            self.region_lbl.config(text=self._region_text())
            self.settings["region"] = list(region)
            self.scanner.reset_baseline()
            self._apply_scanner_settings()
            self._test_scan(delay=False)

    def _test_scan(self, delay=True):
        if not self.region:
            messagebox.showinfo("Chaos Champion", "Select the tooltip region first.")
            return
        self._apply_scanner_settings()
        self._show_page("scanner")
        if delay:
            self._countdown("Test scan", lambda: (self._detail(self.last_lbl, ""), self.scanner.request_test()))
        else:
            self.scanner.request_test()

    def _armed_status(self) -> tuple[str, str]:
        if self.gate.locked:
            return "Target hit", "hit"
        return ("Armed", "on") if self.gate.armed else ("Disarmed", "off")

    def _toggle_arm(self):
        if self.gate.armed:
            self._set_armed(False)
            return
        problems = []
        if not self.region:
            problems.append("select the tooltip region")
        if not self.targets:
            problems.append("add at least one target modifier")
        if not self.scanner.matcher:
            problems.append("choose an item class")
        if problems:
            messagebox.showinfo("Chaos Champion", "Before arming: " + ", ".join(problems) + ".")
            return
        self._set_armed(True)

    def _set_armed(self, on: bool):
        self._apply_scanner_settings()
        self.scanner.reset_baseline()
        self.scanner.rolls = 0
        self.blocked_gate = 0
        self.gate.armed = on
        self.scanner.clear_ignored()
        if not on:
            self.gate.release_gate()
        self.arm_btn.config(text="DISARM" if on else "ARM", style="Big.Danger.TButton" if on else "Big.Primary.TButton")
        self._detail(self.last_lbl, "")
        self._set_status()

    def _shift_tick(self):
        hold = (self.hold_shift_var.get() and self.gate.armed and not self.gate.locked
                and poe_is_foreground())
        self.shift.want(hold)
        self._detail(self.shift_lbl, "\u21e7 Holding Shift for you" if hold else "")
        self.after(40, self._shift_tick)

    def _check_game(self):
        found = find_poe_window()
        self.game_lbl.config(text="PoE2 window found" if found else "PoE2 window not found",
                             foreground=theme.TEXT_SECONDARY if found else theme.WARNING)
        self.after(2000, self._check_game)

    # ------------------------------------------------------------ events
    def _poll(self):
        try:
            while True:
                msg = self.ui_q.get_nowait()
                self._handle(msg)
        except queue.Empty:
            pass
        self.after(30, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "call":
            _, fn, res, err = msg
            fn(res, err)
        elif kind == "scan":
            _, entry, found, hits, timed_out, img, skipped, cut_off, quality = msg
            self._show_result(f"Roll #{entry['roll']}  {entry['ms']} ms  {entry['result']}", entry["raw"], found,
                              hits, img, cut_off=cut_off, quality=quality)
            self.log_page.add_live(entry)
            self._detail(self.last_lbl, f"#{entry['roll']} {entry['result']} · {entry['ms']} ms")
            self._set_status()
        elif kind == "test":
            _, lines, found, hits, elapsed, img, skipped, cut_off, quality = msg
            self._show_result(f"Test scan  OCR {elapsed * 1000:.0f} ms", lines, found, hits, img, skipped,
                              cut_off, quality)
        elif kind == "match":
            self._on_match(msg[1], msg[2])
        elif kind == "blocked_lock":
            if self.alert and self.alert.winfo_exists():
                self.alert.nudge()
        elif kind == "note":
            self.log_page.add_live(msg[1])
        elif kind == "blocked_gate":
            self.blocked_gate += 1
        elif kind == "error":
            self._log(msg[1] + "\n", "err")

    def _log(self, text, tag=None):
        self.log.insert("end", text, tag)

    def _show_result(self, header, lines, found, hits, img, skipped=0, cut_off=False, quality=None):
        self.log.delete("1.0", "end")
        self._log(header + "\n", "dim")
        if quality:
            boosted = sum(1 for fm in found if fm.boosted)
            self._log(f"Quality ({quality[0].title()} Modifiers) +{quality[1]:g}% read - tiers of {quality[0]} mods "
                      f"are judged with it ({boosted} on this item, marked q).\n", "dim")
        if cut_off:
            self._log("\u26a0 The tooltip runs off the side of your region, so lines are cut short.\n"
                      "  Select the tooltip region again with some margin around the whole tooltip.\n", "err")
        self._detail(self.region_warn, "\u26a0 Region cuts the tooltip" if cut_off else "")
        hit_ids = {fm.group.id for _, fm in hits}
        if found:
            self._log("Recognised modifiers:\n", "dim")
            for fm in found:
                tag = "hit" if fm.group.id in hit_ids else "mod"
                mark = ">> " if fm.group.id in hit_ids else "   "
                self._log(f"{mark}{mod_summary(fm)}\n", tag)
        else:
            self._log("No modifiers recognised - check the region covers the mod lines.\n", "err")
        self._log("\nRaw OCR text:\n", "dim")
        if skipped:
            self._log("   (above the last gold separator - runes, base stats, implicit - not checked)\n", "dim")
        for i, l in enumerate(lines):
            self._log(("   - " if i < skipped else "   ") + l + "\n", "dim" if i < skipped else "mod")
            if skipped and i == skipped - 1:
                self._log("   ---- rolled mods ----\n", "dim")
        if img is not None:
            pv = img.copy()
            pv.thumbnail((theme.px(self, 150), theme.px(self, 150)))
            self._preview_img = ImageTk.PhotoImage(pv)
            self.preview.config(image=self._preview_img, text="", width=0)

    def _on_match(self, hits, boxes):
        self._last_hits = hits
        self._set_status("Target hit", "hit")
        sound.play(self.volume_var.get())
        if self.alert and self.alert.winfo_exists():
            self.alert.destroy()
        self.alert = AlertWindow(self, hits, self._alert_closed, boxes, self.region)

    def _alert_closed(self, disarm: bool):
        hits = self._last_hits
        self.alert = None
        self.gate.unlock()
        self.scanner.reset_baseline()
        if disarm:
            self._set_armed(False)
        else:
            # Chaos Orbs replace one mod at a time, so the hit is likely still
            # on the item - don't stop for that same mod again.
            self.scanner.ignore_hits(hits)
        self._set_status()

    def _on_quit(self):
        self.shift.release()
        self._save_targets()
        self.settings.update(
            geometry=self.geometry(),
            class_slug=self._current_slug(),
            need=self.need_var.get(),
            gate=self.gate_var.get(),
            volume=self.volume_var.get(),
            timeout_ms=self.timeout_var.get(),
            hold_shift=self.hold_shift_var.get(),
            page=self.current_page,
        )
        try:
            poe2db.DATA_DIR.mkdir(parents=True, exist_ok=True)
            SETTINGS_FILE.write_text(json.dumps(self.settings, indent=1), encoding="utf-8")
        except Exception:
            pass
        self.gate.armed = False
        self.gate.unlock()
        self.scanner.stop()
        self.gate.stop()
        self.destroy()


def selftest() -> int:
    """`ChaosChampion.exe --selftest`: check OCR and the data folder without the UI.

    Writes the result to selftest.txt in the data folder; handy when helping
    someone whose scans come back empty.
    """
    import sys
    from PIL import ImageDraw, ImageFont
    from ocr import WindowsOcr, preprocess

    lines = []
    ok = True
    try:
        img = Image.new("RGB", (520, 60), (12, 10, 8))
        font = ImageFont.truetype("C:/Windows/Fonts/georgia.ttf", 22)
        ImageDraw.Draw(img).text((16, 14), "+38% to Fire Resistance", fill=(136, 136, 255), font=font)
        read = WindowsOcr().recognize(preprocess(img, 1.0))
        ok = any("fire resistance" in l.lower() for l in read)
        lines.append(f"OCR: {'ok' if ok else 'FAILED'} - read {read!r}")
    except Exception as e:  # report, don't crash
        ok = False
        lines.append(f"OCR: FAILED - {e}")
    lines.append(f"Data folder: {poe2db.DATA_DIR}")
    lines.append(f"Divine sound: {sound.divine_sound() or sound.fetch_divine() or 'not downloaded'}")
    lines.append(f"Made by {MADE_BY}, v{VERSION}")
    poe2db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (poe2db.DATA_DIR / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        sys.exit(selftest())
    App().mainloop()
