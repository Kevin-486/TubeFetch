"""Reusable Tkinter widgets and colour palette for TubeFetch."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, font as tkfont
from typing import Callable, Optional

BG = "#F3F6FB"
WHITE = "#FFFFFF"
PRIMARY = "#2563EB"
PRIMARY_DARK = "#1D4ED8"
PRIMARY_SOFT = "#EAF2FF"
TEXT = "#0F172A"
MUTED = "#64748B"
SUBTLE = "#94A3B8"
BORDER = "#E2E8F0"
CARD_BG = "#FFFFFF"
SUCCESS = "#16A34A"
DANGER = "#DC2626"
WARN = "#D97706"
AMBER_BG = "#FFF7ED"
AMBER_BORDER = "#FDE68A"


def blend(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))

    def rgb(c: str):
        c = c.lstrip("#")
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))

    a, b = rgb(c1), rgb(c2)
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float,
               r: float, **kwargs):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
        x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2,
        x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kwargs)


_BUTTON_KINDS = {
    "primary": (PRIMARY, PRIMARY_DARK, WHITE, ""),
    "secondary": (WHITE, "#EEF4FF", PRIMARY, "#C7D7FE"),
    "ghost": (None, "#E8EDF6", MUTED, ""),
    "soft": (PRIMARY_SOFT, "#DBEAFE", PRIMARY, ""),
    "danger": ("#FEF2F2", "#FEE2E2", DANGER, "#FECACA"),
    "success": (SUCCESS, "#15803D", WHITE, ""),
}


class RoundButton(tk.Canvas):
    def __init__(self, parent, text: str, command: Callable[[], None], *,
                 kind: str = "primary", font=None, height: int = 36,
                 padx: int = 20, min_width: int = 0, parent_bg: Optional[str] = None):
        self._parent_bg = parent_bg or _safe_bg(parent)
        self.font = font or ("Microsoft YaHei UI", 10, "bold")
        measured = tkfont.Font(font=self.font).measure(text)
        self._width = max(min_width, measured + padx * 2)
        self._height = height
        super().__init__(parent, width=self._width, height=height, bg=self._parent_bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.text = text
        self.command = command
        self.kind = kind if kind in _BUTTON_KINDS else "primary"
        self.padx = padx
        self._enabled = True
        self._hover = False
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), self._width)
        h = max(self.winfo_height(), self._height)
        base, hover, fg, outline = _BUTTON_KINDS.get(self.kind, _BUTTON_KINDS["primary"])
        if base is None:
            base = self._parent_bg
        bg = hover if (self._hover and self._enabled) else base
        text_fg = fg
        if not self._enabled:
            bg, text_fg, outline = "#E5EAF3", "#9AA7BA", ""
        radius = h / 2
        round_rect(self, 1, 1, w - 1, h - 1, radius, fill=bg, outline=outline or bg)
        self.create_text(w / 2, h / 2 + 0.5, text=self.text, fill=text_fg, font=self.font)

    def _on_enter(self, _e=None):
        if self._enabled:
            self._hover = True
            self._redraw()

    def _on_leave(self, _e=None):
        self._hover = False
        self._redraw()

    def _on_click(self, _e=None):
        if self._enabled and self.command:
            self.command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self._redraw()

    def set_text(self, text: str) -> None:
        if text == self.text:
            return
        self.text = text
        measured = tkfont.Font(font=self.font).measure(text)
        self._width = max(self._width if len(text) < len(self.text) else 0, measured + self.padx * 2)
        self.configure(width=self._width)
        self._redraw()


def _safe_bg(widget) -> str:
    try:
        return str(widget.cget("bg"))
    except Exception:
        return BG


def flat_button(parent, text: str, command: Callable[[], None], *,
                fg: str = PRIMARY, bg: Optional[str] = None, font=None,
                padx: int = 8, pady: int = 4, hover_bg: str = "#EFF6FF"):
    bg = bg or _safe_bg(parent)
    btn = tk.Button(
        parent, text=text, command=command, relief="flat", bd=0, bg=bg, fg=fg,
        activebackground=hover_bg, activeforeground=fg, cursor="hand2",
        font=font or ("Microsoft YaHei UI", 9), padx=padx, pady=pady,
        highlightthickness=0, takefocus=0,
    )
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg), add="+")
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg), add="+")
    return btn


class ScrollableFrame(tk.Frame):
    def __init__(self, parent, bg: str = BG):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vbar.pack(side="right", fill="y")
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.inner.bind("<MouseWheel>", self._on_wheel)

    def _on_inner_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._win, width=event.width)

    def _on_wheel(self, event):
        delta = int(-event.delta / 120) if event.delta else 0
        if delta:
            self.canvas.yview_scroll(delta * 2, "units")
        return "break"


def bind_mousewheel_recursive(widget, handler) -> None:
    try:
        widget.bind("<MouseWheel>", handler, add="+")
    except Exception:
        pass
    for child in widget.winfo_children():
        bind_mousewheel_recursive(child, handler)


class ProgressBar(tk.Canvas):
    def __init__(self, parent, height: int = 10, bg: str = CARD_BG, bar_bg: str = "#E8EEF7"):
        super().__init__(parent, height=height, bg=bg, highlightthickness=0, bd=0)
        self._height = height
        self._bg = bg
        self._bar_bg = bar_bg
        self._pct = 0.0
        self._color = PRIMARY
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def set_progress(self, pct: float, color: Optional[str] = None) -> None:
        pct = max(0.0, min(100.0, float(pct or 0)))
        if color is None:
            color = self._color
        if abs(pct - self._pct) < 0.2 and color == self._color:
            return
        self._pct = pct
        self._color = color
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), 20)
        h = self._height
        round_rect(self, 0, 0, w, h, h / 2, fill=self._bar_bg, outline=self._bar_bg)
        if self._pct > 0:
            fill_w = max(h, w * self._pct / 100.0)
            fill_w = min(w, fill_w)
            round_rect(self, 0, 0, fill_w, h, h / 2, fill=self._color, outline=self._color)


class ThumbWidget(tk.Canvas):
    def __init__(self, parent, width: int = 160, height: int = 90, bg: str = CARD_BG):
        super().__init__(parent, width=width, height=height, bg=bg,
                         highlightthickness=0, bd=0)
        # Do not use self._w: Tkinter widgets use _w for their Tcl path name.
        self._thumb_w, self._thumb_h = width, height
        self._photo = None
        self.show_placeholder()

    def show_placeholder(self) -> None:
        self.delete("all")
        steps = 45
        for i in range(steps):
            color = blend("#DCE9FF", "#F1F6FF", i / (steps - 1))
            y1 = self._thumb_h * i / steps
            y2 = self._thumb_h * (i + 1) / steps + 1
            self.create_rectangle(0, y1, self._thumb_w, y2, outline="", fill=color)
        # soft decorative shapes
        self.create_oval(self._thumb_w - 66, -26, self._thumb_w + 26, 66, outline="", fill="#E5EFFF")
        self.create_oval(-34, self._thumb_h - 46, 56, self._thumb_h + 32, outline="", fill="#E7F0FF")
        cx, cy, r = self._thumb_w // 2, self._thumb_h // 2, 19
        self.create_oval(cx - r, cy - r, cx + r, cy + r, outline="", fill="#FFFFFF")
        self.create_polygon(cx - 5, cy - 9, cx - 5, cy + 9, cx + 10, cy,
                            outline="", fill=PRIMARY)
        self._photo = None

    def set_photo(self, photo) -> None:
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)
        self._photo = photo


def style_ttk(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(
        "TCombobox", padding=5, relief="flat", borderwidth=1,
        fieldbackground=WHITE, background=WHITE, foreground=TEXT,
        arrowcolor=MUTED, bordercolor=BORDER, lightcolor=BORDER,
        darkcolor=BORDER, insertcolor=TEXT,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", WHITE), ("disabled", "#F1F5F9")],
        foreground=[("readonly", TEXT), ("disabled", "#94A3B8")],
        selectbackground=[("readonly", WHITE)],
        selectforeground=[("readonly", TEXT)],
        bordercolor=[("focus", PRIMARY), ("active", "#CBD5E1")],
        arrowcolor=[("disabled", "#CBD5E1")],
        background=[("active", WHITE), ("readonly", WHITE)],
    )
    style.configure(
        "Vertical.TScrollbar", gripcount=0, arrowsize=12, borderwidth=0,
        background="#CBD5E1", darkcolor=BG, lightcolor=BG, troughcolor=BG,
        bordercolor=BG, relief="flat",
    )
    style.map("Vertical.TScrollbar", background=[("active", "#94A3B8"), ("pressed", "#64748B")])
    style.configure("Horizontal.TScrollbar", gripcount=0, arrowsize=12, borderwidth=0,
                    background="#CBD5E1", darkcolor=BG, lightcolor=BG, troughcolor=BG,
                    bordercolor=BG, relief="flat")
    style.configure("TPanedwindow", background=BG)
