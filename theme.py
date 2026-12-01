"""Dark purple look shared with KirbyKlient (EAM / Materio palette).

Provides the palette, ttk styles on top of the 'clam' theme, and a few
custom widgets: Card (bordered panel with a gradient title strip), NavButton
(sidebar entry with a gradient pill when selected) and StatusPill.
"""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

BG_DEFAULT = "#28243D"
BG_PAPER = "#312D4B"
BG_PAPER_LIGHT = "#3D3759"
BG_HOVER = "#48416A"
PRIMARY = "#9155FD"
PRIMARY_LIGHT = "#C6A7FE"
PRIMARY_DARK = "#7B46E8"
TEXT_PRIMARY = "#E7E3FC"
TEXT_SECONDARY = "#ACAAB8"
DIVIDER = "#3A3541"
SUCCESS = "#56CA00"
WARNING = "#FFB400"
ERROR = "#FF4C51"
LOG_TEXT = "#A5D6A7"  # soft green console text

UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"


def _rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def mix(a: str, b: str, t: float) -> str:
    """Colour between a (t=0) and b (t=1)."""
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return "#%02x%02x%02x" % (round(ra + (rb - ra) * t), round(ga + (gb - ga) * t), round(ba + (bb - ba) * t))


def px(widget, points: float) -> int:
    """Points -> pixels at the current Tk scaling (keeps sizes right on high-DPI screens)."""
    return round(points * float(widget.tk.call("tk", "scaling")))


def apply(root: tk.Tk):
    root.configure(bg=BG_DEFAULT)
    style = ttk.Style(root)
    style.theme_use("clam")
    base = (UI_FONT, 10)
    line = tkfont.Font(root, font=base).metrics("linespace")

    style.configure(".", background=BG_DEFAULT, foreground=TEXT_PRIMARY, fieldbackground=BG_PAPER_LIGHT,
                    bordercolor=DIVIDER, lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT,
                    troughcolor=BG_PAPER, focuscolor=PRIMARY, selectbackground=PRIMARY,
                    selectforeground="white", insertcolor=TEXT_PRIMARY, font=base, arrowcolor=TEXT_SECONDARY)
    style.configure("TFrame", background=BG_DEFAULT)
    style.configure("Card.TFrame", background=BG_PAPER)
    style.configure("TLabel", background=BG_DEFAULT, foreground=TEXT_PRIMARY)
    style.configure("Card.TLabel", background=BG_PAPER, foreground=TEXT_PRIMARY)
    style.configure("Muted.TLabel", background=BG_PAPER, foreground=TEXT_SECONDARY, font=(UI_FONT, 9))
    style.configure("Value.TLabel", background=BG_PAPER, foreground=TEXT_PRIMARY, font=(UI_FONT, 10, "bold"))

    # Buttons
    pad = (px(root, 9), px(root, 4))
    style.configure("TButton", background=BG_PAPER_LIGHT, foreground=TEXT_PRIMARY, bordercolor=DIVIDER,
                    lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT, padding=pad, relief="flat",
                    focusthickness=0)
    style.map("TButton", background=[("pressed", PRIMARY_DARK), ("active", BG_HOVER)],
              lightcolor=[("active", BG_HOVER)], darkcolor=[("active", BG_HOVER)])
    for name, bg, active in (("Primary", PRIMARY, PRIMARY_DARK), ("Danger", ERROR, "#d93a3f")):
        style.configure(f"{name}.TButton", background=bg, foreground="white", bordercolor=bg,
                        lightcolor=bg, darkcolor=bg, font=(UI_FONT, 10, "bold"))
        style.map(f"{name}.TButton", background=[("pressed", active), ("active", active)],
                  lightcolor=[("active", active)], darkcolor=[("active", active)],
                  bordercolor=[("active", active)])
    style.configure("Big.Primary.TButton", font=(UI_FONT, 14, "bold"), padding=(pad[0], px(root, 8)))
    style.configure("Big.Danger.TButton", font=(UI_FONT, 14, "bold"), padding=(pad[0], px(root, 8)))

    # Inputs
    for w in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(w, fieldbackground=BG_PAPER_LIGHT, background=BG_PAPER_LIGHT, foreground=TEXT_PRIMARY,
                        bordercolor=DIVIDER, lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT,
                        arrowcolor=TEXT_SECONDARY, padding=px(root, 3), insertcolor=TEXT_PRIMARY)
        style.map(w, bordercolor=[("focus", PRIMARY)], lightcolor=[("focus", PRIMARY)],
                  fieldbackground=[("readonly", BG_PAPER_LIGHT)], foreground=[("readonly", TEXT_PRIMARY)],
                  selectbackground=[("readonly", BG_PAPER_LIGHT)], selectforeground=[("readonly", TEXT_PRIMARY)],
                  arrowcolor=[("active", PRIMARY_LIGHT)], background=[("active", BG_HOVER)])
    root.option_add("*TCombobox*Listbox.background", BG_PAPER_LIGHT)
    root.option_add("*TCombobox*Listbox.foreground", TEXT_PRIMARY)
    root.option_add("*TCombobox*Listbox.selectBackground", PRIMARY)
    root.option_add("*TCombobox*Listbox.selectForeground", "white")
    root.option_add("*TCombobox*Listbox.font", base)

    style.configure("TCheckbutton", background=BG_PAPER, foreground=TEXT_PRIMARY,
                    indicatorbackground=BG_PAPER_LIGHT, indicatorforeground="white", focuscolor=BG_PAPER,
                    indicatorsize=px(root, 9), indicatormargin=(0, 0, px(root, 4), 0), upperbordercolor=DIVIDER,
                    lowerbordercolor=DIVIDER)
    style.map("TCheckbutton", indicatorbackground=[("selected", PRIMARY)], background=[("active", BG_PAPER)])
    style.configure("Horizontal.TScale", background=PRIMARY, troughcolor=BG_PAPER_LIGHT, bordercolor=PRIMARY,
                    lightcolor=PRIMARY, darkcolor=PRIMARY, gripcount=0, sliderlength=px(root, 12))
    style.map("Horizontal.TScale", background=[("active", PRIMARY_LIGHT)])

    # Lists
    style.configure("Treeview", background=BG_PAPER, fieldbackground=BG_PAPER, foreground=TEXT_PRIMARY,
                    bordercolor=BG_PAPER, lightcolor=BG_PAPER, darkcolor=BG_PAPER, rowheight=line + px(root, 6))
    style.map("Treeview", background=[("selected", PRIMARY)], foreground=[("selected", "white")])
    style.configure("Treeview.Heading", background=BG_PAPER_LIGHT, foreground=TEXT_SECONDARY,
                    bordercolor=DIVIDER, lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT,
                    font=(UI_FONT, 9, "bold"), relief="flat", padding=px(root, 3))
    style.map("Treeview.Heading", background=[("active", BG_HOVER)])
    style.configure("Vertical.TScrollbar", background=BG_PAPER_LIGHT, troughcolor=BG_PAPER, bordercolor=BG_PAPER,
                    lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT, arrowcolor=TEXT_SECONDARY, gripcount=0)
    style.map("Vertical.TScrollbar", background=[("active", BG_HOVER)])
    style.configure("Horizontal.TScrollbar", background=BG_PAPER_LIGHT, troughcolor=BG_PAPER,
                    bordercolor=BG_PAPER, lightcolor=BG_PAPER_LIGHT, darkcolor=BG_PAPER_LIGHT,
                    arrowcolor=TEXT_SECONDARY, gripcount=0)


def text_widget(parent, **kw) -> tk.Text:
    """Console-style text box (KirbyKlient's log look)."""
    opts = dict(bg=BG_PAPER, fg=LOG_TEXT, insertbackground=TEXT_PRIMARY, relief="flat", borderwidth=0,
                highlightthickness=0, font=(MONO_FONT, 10), wrap="none", width=1, height=1,
                selectbackground=PRIMARY, selectforeground="white", padx=8, pady=6)
    opts.update(kw)
    return tk.Text(parent, **opts)


class Card(tk.Frame):
    """Panel with a 1px border and a faint purple gradient title strip.

    Put content in ``card.body``.
    """

    def __init__(self, parent, title: str, **kw):
        super().__init__(parent, bg=BG_PAPER, highlightthickness=1, highlightbackground=DIVIDER,
                         highlightcolor=DIVIDER, **kw)
        self.title = title
        f = tkfont.Font(self, font=(UI_FONT, 9, "bold"))
        self._font = f
        self.header = tk.Canvas(self, width=1, height=f.metrics("linespace") + px(self, 10), bg=BG_PAPER,
                                highlightthickness=0, borderwidth=0)
        self.header.pack(fill="x")
        self.header.bind("<Configure>", lambda e: self._draw())
        self.body = tk.Frame(self, bg=BG_PAPER)
        pad = px(self, 8)
        self.body.pack(fill="both", expand=True, padx=pad, pady=(px(self, 2), pad))

    def set_title(self, title: str):
        self.title = title
        self._draw()

    def _draw(self):
        c = self.header
        c.delete("all")
        w, h = c.winfo_width(), int(c["height"])
        start = mix(BG_PAPER, PRIMARY, 30 / 255 * 1.6)
        steps = 48
        for i in range(steps):
            x0 = w * i / steps
            c.create_rectangle(x0, 0, w * (i + 1) / steps + 1, h, outline="",
                               fill=mix(start, BG_PAPER, i / (steps - 1)))
        c.create_line(0, h - 1, w, h - 1, fill=DIVIDER)
        c.create_text(px(self, 9), h // 2, text=self.title.upper(), anchor="w", fill=TEXT_SECONDARY,
                      font=self._font)


class NavButton(tk.Canvas):
    """Sidebar entry: gradient pill with rounded right corners when selected."""

    def __init__(self, parent, label: str, icon: str, command):
        self._font = tkfont.Font(parent, font=(UI_FONT, 10))
        self._bold = tkfont.Font(parent, font=(UI_FONT, 10, "bold"))
        self._icon_font = tkfont.Font(parent, font=(UI_FONT, 12))
        h = self._font.metrics("linespace") + px(parent, 18)
        super().__init__(parent, width=1, height=h, bg=BG_PAPER, highlightthickness=0, borderwidth=0,
                         cursor="hand2")
        self.label, self.icon, self.command = label, icon, command
        self.selected = False
        self._hover = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Button-1>", lambda e: self.command())

    def _set_hover(self, on: bool):
        self._hover = on
        self._draw()

    def set_selected(self, on: bool):
        self.selected = on
        self._draw()

    def _draw(self):
        self.delete("all")
        w, h = self.winfo_width(), int(self["height"])
        top, bot = px(self, 2), h - px(self, 2)
        r = (bot - top) / 2
        right = w - px(self, 10)
        if self.selected or self._hover:
            # Strips of colour, trimmed at the right end to make the round cap.
            step = 2
            for x in range(0, int(right), step):
                if x > right - r:
                    dx = x - (right - r)
                    dy = r - math.sqrt(max(0.0, r * r - dx * dx))
                else:
                    dy = 0
                colour = mix(PRIMARY_LIGHT, PRIMARY, x / max(1, right)) if self.selected else BG_PAPER_LIGHT
                self.create_rectangle(x, top + dy, x + step, bot - dy, outline="", fill=colour)
        fg = "white" if self.selected else TEXT_SECONDARY
        self.create_text(px(self, 14), h // 2, text=self.icon, fill=fg, font=self._icon_font, anchor="w")
        self.create_text(px(self, 38), h // 2, text=self.label, fill=fg,
                         font=self._bold if self.selected else self._font, anchor="w")


class StatusPill(tk.Canvas):
    """Coloured dot + text, e.g. '● Armed'."""

    COLOURS = {"off": TEXT_SECONDARY, "on": SUCCESS, "wait": WARNING, "hit": ERROR}

    def __init__(self, parent, bg=BG_PAPER):
        self._font = tkfont.Font(parent, font=(UI_FONT, 12, "bold"))
        super().__init__(parent, width=1, height=self._font.metrics("linespace") + px(parent, 6), bg=bg,
                         highlightthickness=0, borderwidth=0)
        self.text, self.kind = "Disarmed", "off"
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, text: str, kind: str):
        self.text, self.kind = text, kind
        self._draw()

    def _draw(self):
        self.delete("all")
        h = int(self["height"])
        d = px(self, 7)
        colour = self.COLOURS.get(self.kind, TEXT_SECONDARY)
        self.create_oval(1, h / 2 - d / 2, 1 + d, h / 2 + d / 2, fill=colour, outline="")
        self.create_text(d + px(self, 6), h / 2, text=self.text, fill=colour if self.kind != "off" else TEXT_PRIMARY,
                         font=self._font, anchor="w")
