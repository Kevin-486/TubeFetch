"""TubeFetch desktop application (Tkinter).

A local video downloader UI on top of yt-dlp with cookie-session based
YouTube login, optional bgutil PO-token support and an ffmpeg converter.
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk, font as tkfont

import tubefetch_core as core
from ui_helpers import (
    AMBER_BG, AMBER_BORDER, BG, BORDER, CARD_BG, DANGER, MUTED, PRIMARY,
    PRIMARY_SOFT, SUBTLE, SUCCESS, TEXT, WARN, WHITE,
    ProgressBar, RoundButton, ScrollableFrame, ThumbWidget,
    bind_mousewheel_recursive, flat_button, style_ttk,
)

QUALITY_LABEL_TO_KEY = {label: key for key, label in core.QUALITY_CHOICES}
CONTAINER_LABEL_TO_KEY = {label: key for key, label in core.CONTAINER_CHOICES}
AUDIO_LABEL_TO_KEY = {label: key for key, label in core.AUDIO_FORMATS}
BITRATE_LABEL_TO_KEY = {label: key for key, label in core.AUDIO_BITRATES}
CONVERT_LABEL_TO_KEY = {label: key for key, label, _ext in core.CONVERSION_TARGETS}

NAV_ITEMS = [
    ("downloads", "↓", "下载中"),
    ("completed", "✓", "已完成"),
    ("convert", "⇄", "转换"),
    ("settings", "⚙", "设置"),
]

PAGE_TITLES = {
    "downloads": ("下载任务", "粘贴链接，自动解析高清视频、字幕与封面"),
    "completed": ("已完成", "下载记录保存在本机，可随时打开或转换格式"),
    "convert": ("格式转换", "使用内置 ffmpeg 提取音频或转换视频格式"),
    "settings": ("设置", "下载质量、登录会话与反机器人选项"),
}


class FormatOptions(tk.Frame):
    """Quality / container / audio controls shared by all link dialogs."""

    def __init__(self, parent, app, *, quality=None, container=None,
                 audio_format=None, audio_quality=None, bg=WHITE):
        super().__init__(parent, bg=bg)
        self.app = app
        self.quality_keys = [k for k, _ in core.QUALITY_CHOICES]
        self.quality_labels = [label for _, label in core.QUALITY_CHOICES]
        self.container_keys = [k for k, _ in core.CONTAINER_CHOICES]
        self.container_labels = [label for _, label in core.CONTAINER_CHOICES]
        self.audio_keys = [k for k, _ in core.AUDIO_FORMATS]
        self.audio_labels = [label for _, label in core.AUDIO_FORMATS]
        self.bitrate_keys = [k for k, _ in core.AUDIO_BITRATES]
        self.bitrate_labels = [label for _, label in core.AUDIO_BITRATES]

        self.quality_var = tk.StringVar(
            value=core.QUALITY_LABELS.get(str(quality or "1080"), self.quality_labels[3]))
        self.container_var = tk.StringVar(
            value=core.CONTAINER_LABELS.get(str(container or "mp4"), self.container_labels[1]))
        self.audio_format_var = tk.StringVar(
            value=core.AUDIO_FORMAT_LABELS.get(str(audio_format or "mp3"), self.audio_labels[0]))
        self.audio_quality_var = tk.StringVar(
            value=core.AUDIO_BITRATE_LABELS.get(str(audio_quality or "192"), self.bitrate_labels[1]))

        labels = ["清晰度", "视频封装", "音频格式", "音频码率"]
        for col, text in enumerate(labels):
            tk.Label(self, text=text, bg=bg, fg=MUTED, font=app.fonts["small"],
                     anchor="w").grid(row=0, column=col, sticky="w",
                                      padx=(0, 10) if col < 3 else 0, pady=(0, 4))
        self.quality_combo = ttk.Combobox(
            self, textvariable=self.quality_var, values=self.quality_labels,
            state="readonly", font=app.fonts["small"], width=22)
        self.container_combo = ttk.Combobox(
            self, textvariable=self.container_var, values=self.container_labels,
            state="readonly", font=app.fonts["small"], width=18)
        self.audio_format_combo = ttk.Combobox(
            self, textvariable=self.audio_format_var, values=self.audio_labels,
            state="readonly", font=app.fonts["small"], width=12)
        self.audio_quality_combo = ttk.Combobox(
            self, textvariable=self.audio_quality_var, values=self.bitrate_labels,
            state="readonly", font=app.fonts["small"], width=14)
        combos = [self.quality_combo, self.container_combo,
                  self.audio_format_combo, self.audio_quality_combo]
        for col, combo in enumerate(combos):
            combo.grid(row=1, column=col, sticky="ew",
                       padx=(0, 10) if col < 3 else 0)
        self.columnconfigure(0, weight=2)
        self.columnconfigure(1, weight=2)
        self.columnconfigure(2, weight=1)
        self.columnconfigure(3, weight=1)
        self.quality_combo.bind("<<ComboboxSelected>>", lambda _e: self._sync())
        self._sync()

    def _sync(self):
        is_audio = self.quality_var.get() == core.QUALITY_LABELS["audio"]
        self.container_combo.configure(state="disabled" if is_audio else "readonly")
        audio_state = "readonly" if is_audio else "disabled"
        self.audio_format_combo.configure(state=audio_state)
        self.audio_quality_combo.configure(state=audio_state)

    def values(self) -> dict:
        quality = QUALITY_LABEL_TO_KEY.get(self.quality_var.get(), "1080")
        return {
            "quality": quality,
            "is_audio": quality == "audio",
            "container": CONTAINER_LABEL_TO_KEY.get(self.container_var.get(), "mp4"),
            "audio_format": AUDIO_LABEL_TO_KEY.get(self.audio_format_var.get(), "mp3"),
            "audio_quality": BITRATE_LABEL_TO_KEY.get(self.audio_quality_var.get(), "192"),
        }


class TaskCard(tk.Frame):
    """One row in the active download list."""

    def __init__(self, parent, app, task: core.Task):
        super().__init__(parent, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        self.app = app
        self.task = task
        self.tid = task.id
        self._wrap = 0
        self._action_sig = None
        self._texts: dict[str, str] = {}
        self._progress_state = (0.0, PRIMARY)
        self._thumb_key = None

        self.body = tk.Frame(self, bg=CARD_BG)
        self.body.pack(fill="both", expand=True, padx=14, pady=12)
        self.thumb = ThumbWidget(self.body, 160, 90, bg=CARD_BG)
        self.thumb.pack(side="left", anchor="n", padx=(0, 14))
        self.info = tk.Frame(self.body, bg=CARD_BG)
        self.info.pack(side="left", fill="both", expand=True)

        self.title_lbl = tk.Label(self.info, text="", bg=CARD_BG, fg=TEXT,
                                  font=app.fonts["card_title"], anchor="w",
                                  justify="left", wraplength=520)
        self.title_lbl.pack(fill="x", anchor="w")
        self.meta_lbl = tk.Label(self.info, text="", bg=CARD_BG, fg=MUTED,
                                 font=app.fonts["small"], anchor="w", justify="left")
        self.meta_lbl.pack(fill="x", anchor="w", pady=(4, 0))
        self.progress = ProgressBar(self.info, 10, bg=CARD_BG)
        self.progress.pack(fill="x", pady=(10, 6))
        self.status_row = tk.Frame(self.info, bg=CARD_BG)
        self.status_row.pack(fill="x")
        self.status_lbl = tk.Label(self.status_row, text="", bg=CARD_BG, fg=MUTED,
                                   font=app.fonts["small"], anchor="w", justify="left",
                                   wraplength=400)
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.actions = tk.Frame(self.status_row, bg=CARD_BG)
        self.actions.pack(side="right", anchor="e")

        self.info.bind("<Configure>", self._on_info_configure)
        self.update_view()

    def _on_info_configure(self, event):
        wrap = max(240, int(event.width) - 8)
        if wrap != self._wrap:
            self._wrap = wrap
            self.title_lbl.configure(wraplength=wrap)
            self.meta_lbl.configure(wraplength=wrap)
            self.status_lbl.configure(
                wraplength=max(180, wrap - self.actions.winfo_reqwidth() - 16))

    def _set_label(self, key: str, label: tk.Label, text: str, fg: str | None = None):
        if self._texts.get(key) != text:
            self._texts[key] = text
            label.configure(text=text)
        if fg is not None and str(label.cget("fg")) != fg:
            label.configure(fg=fg)

    def update_view(self):
        task = self.task
        title = task.title or "正在获取视频信息…"
        if len(title) > 140:
            title = title[:137] + "…"
        self._set_label("title", self.title_lbl, title)

        meta_parts = []
        if task.uploader:
            meta_parts.append(task.uploader)
        if task.duration:
            meta_parts.append(core.format_duration(task.duration))
        meta_parts.append(task.quality_label())
        if task.playlist_title:
            meta_parts.append(f"播放列表：{task.playlist_title}")
        self._set_label("meta", self.meta_lbl, "  ·  ".join(meta_parts))

        status = task.status
        status_text = task.status_label()
        details: list[str] = []
        fg = MUTED
        if status in ("downloading", "pausing"):
            fg = PRIMARY if status == "downloading" else WARN
            if task.speed:
                details.append(core.format_speed(task.speed))
            if task.eta:
                details.append(f"剩余 {core.format_duration(task.eta)}")
            if task.total:
                details.append(f"{core.format_bytes(task.downloaded)} / {core.format_bytes(task.total)}")
            elif task.downloaded:
                details.append(core.format_bytes(task.downloaded))
            if task.progress:
                details.append(f"{task.progress:.0f}%")
        elif status == "paused":
            fg = WARN
            if task.progress:
                details.append(f"{task.progress:.0f}%")
        elif status == "error":
            fg = DANGER
            first = (task.error or "下载失败").splitlines()[0]
            status_text = first[:160]
        elif status == "queued":
            fg = MUTED
        line = status_text + ("  ·  " + "  ·  ".join(details) if details else "")
        self._set_label("status", self.status_lbl, line, fg)

        color = PRIMARY
        if status == "error":
            color = DANGER
        elif status in ("paused", "pausing"):
            color = WARN
        self.progress.set_progress(task.progress, color)

        sig = (status,)
        if sig != self._action_sig:
            self._action_sig = sig
            for child in self.actions.winfo_children():
                child.destroy()
            buttons = self._buttons_for_status(status)
            for text, command, fg_color in buttons:
                btn = flat_button(self.actions, text, command, fg=fg_color, bg=CARD_BG,
                                  font=self.app.fonts["small"], padx=7, pady=3)
                btn.pack(side="left", padx=(4, 0))
            self.status_lbl.configure(
                wraplength=max(180, self._wrap - self.actions.winfo_reqwidth() - 16) if self._wrap else 400)

    def _buttons_for_status(self, status: str) -> list[tuple[str, callable, str]]:
        app = self.app
        tid = self.tid
        if status in ("downloading", "pausing"):
            result = []
            if status == "downloading":
                result.append(("暂停", lambda: app.manager.pause_task(tid), PRIMARY))
            result.append(("移除", lambda: app.manager.remove_task(tid), MUTED))
            return result
        if status == "paused":
            return [("继续", lambda: app.manager.start_task(tid), PRIMARY),
                    ("移除", lambda: app.manager.remove_task(tid), MUTED)]
        if status == "error":
            return [("重试", lambda: app.manager.retry_task(tid), PRIMARY),
                    ("详情", lambda: app.show_task_details(tid), MUTED),
                    ("移除", lambda: app.manager.remove_task(tid), MUTED)]
        return [("暂停", lambda: app.manager.pause_task(tid), PRIMARY),
                ("移除", lambda: app.manager.remove_task(tid), MUTED)]

    def refresh_thumb(self):
        path = self.app.thumb_paths.get(self.tid)
        if not path:
            return
        if self._thumb_key == path:
            return
        photo = self.app.get_photo(path)
        if photo is not None:
            self.thumb.set_photo(photo)
            self._thumb_key = path


class CompletedCard(tk.Frame):
    """One row in the completed list."""

    def __init__(self, parent, app, task: core.Task):
        super().__init__(parent, bg=CARD_BG, highlightbackground=BORDER, highlightthickness=1)
        self.app = app
        self.task = task
        self.tid = task.id
        self._wrap = 0
        self._thumb_key = None
        self._texts: dict[str, str] = {}
        self.path = Path(task.filename) if task.filename else None
        self.exists = bool(self.path and self.path.is_file())

        self.body = tk.Frame(self, bg=CARD_BG)
        self.body.pack(fill="both", expand=True, padx=14, pady=12)
        self.thumb = ThumbWidget(self.body, 160, 90, bg=CARD_BG)
        self.thumb.pack(side="left", anchor="n", padx=(0, 14))
        self.info = tk.Frame(self.body, bg=CARD_BG)
        self.info.pack(side="left", fill="both", expand=True)

        title = task.title or "未命名视频"
        if len(title) > 140:
            title = title[:137] + "…"
        self.title_lbl = tk.Label(self.info, text=title, bg=CARD_BG, fg=TEXT,
                                  font=app.fonts["card_title"], anchor="w",
                                  justify="left", wraplength=520)
        self.title_lbl.pack(fill="x", anchor="w")
        meta_parts = []
        if task.uploader:
            meta_parts.append(task.uploader)
        if task.duration:
            meta_parts.append(core.format_duration(task.duration))
        meta_parts.append(task.quality_label())
        self.meta_lbl = tk.Label(self.info, text="  ·  ".join(meta_parts), bg=CARD_BG,
                                 fg=MUTED, font=app.fonts["small"], anchor="w",
                                 justify="left")
        self.meta_lbl.pack(fill="x", anchor="w", pady=(4, 0))

        self.bottom = tk.Frame(self.info, bg=CARD_BG)
        self.bottom.pack(fill="x", pady=(10, 0))
        date = time.strftime("%Y-%m-%d %H:%M", time.localtime(task.completed_at)) if task.completed_at else ""
        size = core.format_bytes(task.file_size)
        if self.exists:
            detail = f"{size}  ·  {date}" if date else size
        else:
            detail = "文件已被移动或删除"
        self.detail_lbl = tk.Label(self.bottom, text=detail, bg=CARD_BG,
                                   fg=MUTED if self.exists else DANGER,
                                   font=app.fonts["small"], anchor="w")
        self.detail_lbl.pack(side="left")

        self.actions = tk.Frame(self.bottom, bg=CARD_BG)
        self.actions.pack(side="right", anchor="e")
        if self.exists:
            self._add_action("打开文件", lambda: app.open_file(self.path), PRIMARY)
            self._add_action("打开文件夹", lambda: app.open_file_location(self.path), MUTED)
            self._add_action("转换", lambda: app.goto_convert(str(self.path)), MUTED)
        else:
            self._add_action("打开文件夹", lambda: app.open_folder(), MUTED)
        self._add_action("移除记录", lambda: app.remove_history_task(self.tid), MUTED)

        self.info.bind("<Configure>", self._on_info_configure)

    def _add_action(self, text, command, fg):
        btn = flat_button(self.actions, text, command, fg=fg, bg=CARD_BG,
                          font=self.app.fonts["small"], padx=7, pady=3)
        btn.pack(side="left", padx=(4, 0))

    def _on_info_configure(self, event):
        wrap = max(240, int(event.width) - 8)
        if wrap != self._wrap:
            self._wrap = wrap
            self.title_lbl.configure(wraplength=wrap)
            self.meta_lbl.configure(wraplength=wrap)

    def refresh_thumb(self):
        path = self.app.thumb_paths.get(self.tid)
        if not path or self._thumb_key == path:
            return
        photo = self.app.get_photo(path)
        if photo is not None:
            self.thumb.set_photo(photo)
            self._thumb_key = path


class TubeFetchApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TubeFetch · 视频下载")
        self.geometry("1240x820")
        self.minsize(1060, 700)
        self.configure(bg=BG)
        self._apply_window_icon(self)
        # Tk destroys the window directly on WM_CLOSE unless a handler is
        # registered; without this, the PO-token Node process would be orphaned.
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self.option_add("*TCombobox*Listbox.font", ("Microsoft YaHei UI", 9))
            self.option_add("*TCombobox*Listbox.background", WHITE)
            self.option_add("*TCombobox*Listbox.foreground", TEXT)
            self.option_add("*TCombobox*Listbox.selectBackground", PRIMARY)
            self.option_add("*TCombobox*Listbox.selectForeground", WHITE)
        except tk.TclError:
            pass

        self.events: queue.Queue = queue.Queue()
        self.config_model = core.Config()
        self.manager = core.DownloadManager(self.config_model, self.events)
        self.pot = core.PotServer(self.config_model)
        self.config = self.config_model  # convenience alias

        self.current_page = "downloads"
        self.page_frames: dict[str, tk.Frame] = {}
        self.nav_buttons: dict[str, tk.Button] = {}
        self.cards: dict[str, TaskCard] = {}
        self.completed_cards: dict[str, CompletedCard] = {}
        self.thumb_paths: dict[str, str] = {}
        self._photo_cache: dict[str, tk.PhotoImage] = {}
        self._thumb_requested: set[str] = set()
        self._active_dialog: tk.Toplevel | None = None
        self._busy_dialog: tk.Toplevel | None = None
        self._busy_bar: ttk.Progressbar | None = None
        self._modal_open = False
        self._pending_parse = False
        self._last_clip = ""
        self._clip_handled: set[str] = set()
        self._last_clip_check = 0.0
        self._login_action: str | None = None
        self._notice_dismissed = False
        self._notice_shown = False
        self._toast_until = 0.0
        self._ui_tick_busy = False
        self._nav_sig = None
        self._sidebar_sig = None
        self._cookie_cache_key = None
        self._cookie_cache: dict = {}
        self._last_settings_status_at = 0.0
        self._statusbar_sig = None

        self._conv_running = False
        self._conv_state: dict = {}
        self._conv_log_pos = 0

        self._setup_fonts()
        style_ttk(self)
        self.clipboard_var = tk.BooleanVar(value=bool(self.config_model.get("clipboard_watch")))

        self._build_ui()
        self._refresh_nav(force=True)
        self._show_page("downloads", force=True)
        self._refresh_sidebar_status(force=True)
        self._refresh_settings_status(full=True)
        self._update_notice(force=True)
        self.after(280, self._tick)

        if self.config_model.get("use_pot", True):
            self.pot.ensure_async()
        if self.clipboard_var.get():
            self._last_clip = self._clipboard_text()
        self.after(450, self._startup_checks)

    # ------------------------------------------------------------------
    # fonts / general helpers
    # ------------------------------------------------------------------
    def _apply_window_icon(self, window):
        """Set the real Win32 window icon (title bar / taskbar) for a Tk window."""
        ico = core.APP_DIR / "assets" / "tubefetch.ico"
        if not ico.is_file():
            return
        try:
            window.iconbitmap(str(ico))
        except tk.TclError:
            pass

    def _setup_fonts(self):
        try:
            families = set(tkfont.families(self))
        except tk.TclError:
            families = set()
        family = "Microsoft YaHei UI"
        if family not in families:
            for candidate in ("Microsoft YaHei", "Segoe UI", "PingFang SC", "Noto Sans CJK SC", "Arial"):
                if candidate in families:
                    family = candidate
                    break
        self.ui_family = family
        self.fonts = {
            "body": (family, 10),
            "body_bold": (family, 10, "bold"),
            "small": (family, 9),
            "small_bold": (family, 9, "bold"),
            "tiny": (family, 8),
            "card_title": (family, 11, "bold"),
            "section": (family, 11, "bold"),
            "h1": (family, 20, "bold"),
            "h2": (family, 14, "bold"),
            "hero": (family, 16, "bold"),
            "button": (family, 10, "bold"),
            "button_small": (family, 9, "bold"),
            "nav": (family, 10),
            "nav_selected": (family, 10, "bold"),
            "mono": ("Consolas", 9) if "Consolas" in families else (family, 9),
        }

    def _make_entry(self, parent, var, *, width=30, bg=WHITE):
        return tk.Entry(
            parent, textvariable=var, width=width, relief="flat", bd=0,
            bg=bg, fg=TEXT, insertbackground=TEXT, font=self.fonts["body"],
            highlightthickness=1, highlightbackground=BORDER,
            highlightcolor=PRIMARY, disabledbackground="#F1F5F9",
            disabledforeground=SUBTLE,
        )

    def _make_check(self, parent, text, var, *, bg=WHITE, command=None):
        return tk.Checkbutton(
            parent, text=text, variable=var, command=command, bg=bg, fg=TEXT,
            activebackground=bg, activeforeground=TEXT, selectcolor=WHITE,
            font=self.fonts["body"], highlightthickness=0, bd=0,
            cursor="hand2", takefocus=0,
        )

    def _make_file_row(self, parent, var, button_text, command, *, bg=WHITE):
        row = tk.Frame(parent, bg=bg)
        entry = self._make_entry(row, var, bg=bg)
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        RoundButton(row, button_text, command, kind="secondary",
                    font=self.fonts["button_small"], height=32, padx=14,
                    parent_bg=bg).pack(side="left", padx=(8, 0))
        return row, entry

    def _toast(self, text: str, hold: float = 4.0):
        self.toast_var.set(text)
        self._toast_until = time.time() + hold

    def _message(self, fn, *args, **kwargs):
        parent = self._active_dialog if (self._active_dialog and self._active_dialog.winfo_exists()) else self
        kwargs.setdefault("parent", parent)
        return fn(*args, **kwargs)

    # ------------------------------------------------------------------
    # main UI skeleton
    # ------------------------------------------------------------------
    def _build_ui(self):
        self._build_sidebar()
        self.main = tk.Frame(self, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self._build_topbar()
        self.statusbar = tk.Frame(self.main, bg=WHITE, height=34)
        self.statusbar.pack(side="bottom", fill="x")
        self.statusbar.pack_propagate(False)
        tk.Frame(self.main, bg=BORDER, height=1).pack(side="bottom", fill="x")
        self._build_statusbar_content()
        self.page_host = tk.Frame(self.main, bg=BG)
        self.page_host.pack(fill="both", expand=True)
        self._build_downloads_page()
        self._build_completed_page()
        self._build_convert_page()
        self._build_settings_page()

    def _build_sidebar(self):
        self.sidebar = tk.Frame(self, bg=WHITE, width=224)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        logo = tk.Frame(self.sidebar, bg=WHITE)
        logo.pack(fill="x", padx=15, pady=(24, 22))
        icon = tk.Canvas(logo, width=40, height=40, bg=WHITE, highlightthickness=0)
        icon.pack(side="left")
        from ui_helpers import round_rect
        round_rect(icon, 1, 1, 39, 39, 11, fill=PRIMARY, outline=PRIMARY)
        icon.create_line(20, 10, 20, 26, fill=WHITE, width=4, capstyle="round")
        icon.create_line(13, 20, 20, 27, fill=WHITE, width=4, capstyle="round")
        icon.create_line(27, 20, 20, 27, fill=WHITE, width=4, capstyle="round")
        brand = tk.Frame(logo, bg=WHITE)
        brand.pack(side="left", padx=(10, 0))
        tk.Label(brand, text="TubeFetch", bg=WHITE, fg=TEXT,
                 font=(self.ui_family, 14, "bold")).pack(anchor="w")
        tk.Label(brand, text="本地视频下载器", bg=WHITE, fg=MUTED,
                 font=self.fonts["small"]).pack(anchor="w", pady=(1, 0))

        nav_wrap = tk.Frame(self.sidebar, bg=WHITE)
        nav_wrap.pack(fill="x", padx=10, pady=(6, 0))
        for key, icon_char, label in NAV_ITEMS:
            btn = tk.Button(
                nav_wrap, text=f"  {icon_char}    {label}", command=lambda k=key: self._show_page(k),
                anchor="w", relief="flat", bd=0, bg=WHITE, fg=TEXT,
                activebackground=PRIMARY_SOFT, activeforeground=PRIMARY,
                font=self.fonts["nav"], padx=18, pady=13, cursor="hand2",
                highlightthickness=0, takefocus=0,
            )
            btn.pack(fill="x", pady=2)
            btn.bind("<Enter>", lambda _e, k=key: self._nav_hover(k, True))
            btn.bind("<Leave>", lambda _e, k=key: self._nav_hover(k, False))
            self.nav_buttons[key] = btn

        footer = tk.Frame(self.sidebar, bg=WHITE)
        footer.pack(side="bottom", fill="x", padx=18, pady=(0, 18))
        tk.Frame(footer, bg=BORDER, height=1).pack(fill="x", pady=(0, 14))
        tk.Label(footer, text="运行状态", bg=WHITE, fg=SUBTLE,
                 font=self.fonts["small_bold"]).pack(anchor="w", pady=(0, 6))
        self.side_pot_label = tk.Label(footer, text="● PO Token：检测中…", bg=WHITE,
                                       fg=MUTED, font=self.fonts["small"], anchor="w",
                                       justify="left", wraplength=186)
        self.side_pot_label.pack(anchor="w", pady=2)
        self.side_login_label = tk.Label(footer, text="● 登录：未检查", bg=WHITE,
                                         fg=MUTED, font=self.fonts["small"], anchor="w",
                                         justify="left", wraplength=186)
        self.side_login_label.pack(anchor="w", pady=2)
        tk.Label(footer, text=f"yt-dlp {core.YTDLP_VERSION or '不可用'}  ·  本地运行",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["tiny"],
                 justify="left", wraplength=186).pack(anchor="w", pady=(10, 0))

    def _nav_hover(self, key, entering):
        if key == self.current_page:
            return
        btn = self.nav_buttons[key]
        btn.configure(bg="#F5F8FD" if entering else WHITE)

    def _build_topbar(self):
        self.topbar = tk.Frame(self.main, bg=BG)
        self.topbar.pack(fill="x", padx=28, pady=(22, 10))
        left = tk.Frame(self.topbar, bg=BG)
        left.pack(side="left")
        self.page_title_lbl = tk.Label(left, text="", bg=BG, fg=TEXT, font=self.fonts["h1"], anchor="w")
        self.page_title_lbl.pack(anchor="w")
        self.page_sub_lbl = tk.Label(left, text="", bg=BG, fg=MUTED, font=self.fonts["small"], anchor="w")
        self.page_sub_lbl.pack(anchor="w", pady=(4, 0))
        right = tk.Frame(self.topbar, bg=BG)
        right.pack(side="right")
        self.clip_chk_top = self._make_check(right, "监测剪贴板", self.clipboard_var, bg=BG,
                                             command=self._toggle_clipboard)
        self.clip_chk_top.pack(side="right", pady=(8, 0))

    def _build_statusbar_content(self):
        self.toast_var = tk.StringVar(value="就绪")
        self.sb_tasks_var = tk.StringVar(value="任务数：0")
        self.sb_speed_var = tk.StringVar(value="速度：0 B/s")
        self.sb_toast_lbl = tk.Label(self.statusbar, textvariable=self.toast_var, bg=WHITE,
                                     fg=MUTED, font=self.fonts["small"], anchor="w")
        self.sb_toast_lbl.pack(side="left", padx=(28, 0))
        tk.Label(self.statusbar, textvariable=self.sb_speed_var, bg=WHITE, fg=MUTED,
                 font=self.fonts["small"]).pack(side="right", padx=(0, 28))
        tk.Label(self.statusbar, textvariable=self.sb_tasks_var, bg=WHITE, fg=MUTED,
                 font=self.fonts["small"]).pack(side="right", padx=(0, 22))

    # ------------------------------------------------------------------
    # downloads page
    # ------------------------------------------------------------------
    def _build_downloads_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        self.page_frames["downloads"] = page

        toolbar = tk.Frame(page, bg=BG)
        toolbar.pack(fill="x", padx=28, pady=(0, 12))
        self.btn_paste = RoundButton(toolbar, "+  粘贴 URL", self.paste_url, kind="primary",
                                     font=self.fonts["button"], height=38, min_width=136)
        self.btn_paste.pack(side="left")
        self.btn_batch = RoundButton(toolbar, "批量导入", self.batch_import, kind="secondary",
                                     font=self.fonts["button"], height=38)
        self.btn_batch.pack(side="left", padx=(8, 0))
        self.btn_start_all = RoundButton(toolbar, "开始全部", self.start_all, kind="secondary",
                                         font=self.fonts["button"], height=38)
        self.btn_start_all.pack(side="left", padx=(22, 0))
        self.btn_pause_all = RoundButton(toolbar, "暂停全部", self.pause_all, kind="ghost",
                                         font=self.fonts["button"], height=38, parent_bg=BG)
        self.btn_pause_all.pack(side="left", padx=(8, 0))
        hint = tk.Label(toolbar, text="支持画质选择 · 仅音频 · 字幕 · 播放列表", bg=BG,
                        fg=SUBTLE, font=self.fonts["small"])
        hint.pack(side="right", pady=(8, 0))

        self.notice = tk.Frame(page, bg=AMBER_BG, highlightbackground=AMBER_BORDER,
                               highlightthickness=1)
        notice_body = tk.Frame(self.notice, bg=AMBER_BG)
        notice_body.pack(fill="x", padx=14, pady=10)
        self.notice_label = tk.Label(
            notice_body, text="", bg=AMBER_BG, fg="#92400E", font=self.fonts["small"],
            anchor="w", justify="left", wraplength=700)
        self.notice_label.pack(side="left", fill="x", expand=True)
        flat_button(notice_body, "前往设置登录", lambda: self._show_page("settings"),
                    fg=WARN, bg=AMBER_BG, font=self.fonts["small_bold"], padx=10, pady=3,
                    hover_bg="#FDEBD0").pack(side="left", padx=(10, 0))
        flat_button(notice_body, "×", self._dismiss_notice, fg=WARN, bg=AMBER_BG,
                    font=self.fonts["body_bold"], padx=8, pady=0,
                    hover_bg="#FDEBD0").pack(side="left", padx=(2, 0))

        self.dl_scroll = ScrollableFrame(page, bg=BG)
        self.dl_scroll.pack(fill="both", expand=True, padx=(28, 14), pady=(0, 8))
        self.dl_inner = self.dl_scroll.inner
        self.dl_empty = self._make_empty_state(
            self.dl_inner, "没有下载任务",
            "复制视频链接后点击「+ 粘贴 URL」，支持批量链接与播放列表。\n也可以直接刷新页面地址或从浏览器的分享菜单复制链接。",
            "支持 YouTube 等 1800+ 站点")
        self.dl_empty.pack(pady=(46, 20))

    def _make_empty_state(self, parent, title, subtitle, footnote=None):
        frame = tk.Frame(parent, bg=BG)
        canvas = tk.Canvas(frame, width=240, height=150, bg=BG, highlightthickness=0)
        canvas.pack()
        canvas.create_oval(124, 38, 196, 110, fill="#E4EEFF", outline="")
        canvas.create_oval(38, 58, 72, 92, fill="#EEF4FF", outline="")
        canvas.create_oval(168, 96, 192, 120, fill="#F1F6FF", outline="")
        canvas.create_line(160, 56, 160, 88, fill=PRIMARY, width=4, capstyle="round")
        canvas.create_line(148, 77, 160, 89, fill=PRIMARY, width=4, capstyle="round")
        canvas.create_line(172, 77, 160, 89, fill=PRIMARY, width=4, capstyle="round")
        tk.Label(frame, text=title, bg=BG, fg=TEXT, font=self.fonts["h2"]).pack(pady=(8, 6))
        tk.Label(frame, text=subtitle, bg=BG, fg=MUTED, font=self.fonts["body"],
                 justify="center").pack()
        if footnote:
            tk.Label(frame, text=footnote, bg=BG, fg=SUBTLE,
                     font=self.fonts["small"]).pack(pady=(16, 0))
        return frame

    def _dismiss_notice(self):
        self._notice_dismissed = True
        self._update_notice(force=True)

    # ------------------------------------------------------------------
    # completed page
    # ------------------------------------------------------------------
    def _build_completed_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        self.page_frames["completed"] = page
        toolbar = tk.Frame(page, bg=BG)
        toolbar.pack(fill="x", padx=28, pady=(0, 12))
        RoundButton(toolbar, "打开下载文件夹", self.open_folder, kind="secondary",
                    font=self.fonts["button"], height=38).pack(side="left")
        RoundButton(toolbar, "清空记录", self.clear_history, kind="ghost",
                    font=self.fonts["button"], height=38, parent_bg=BG).pack(side="left", padx=(10, 0))
        tk.Label(toolbar, text="清除记录不会删除磁盘上的文件", bg=BG, fg=SUBTLE,
                 font=self.fonts["small"]).pack(side="right", pady=(8, 0))

        self.completed_scroll = ScrollableFrame(page, bg=BG)
        self.completed_scroll.pack(fill="both", expand=True, padx=(28, 14), pady=(0, 8))
        self.completed_inner = self.completed_scroll.inner
        self.completed_empty = self._make_empty_state(
            self.completed_inner, "还没有完成的下载",
            "任务下载完成后会出现在这里，可以随时打开文件或转换为其他格式。")
        self.completed_empty.pack(pady=(46, 20))

    def _rebuild_completed(self):
        if self.current_page != "completed":
            return
        for child in list(self.completed_inner.winfo_children()):
            if child is not self.completed_empty:
                child.destroy()
        self.completed_cards.clear()
        history = self.manager.history_tasks()
        if not history:
            if not self.completed_empty.winfo_manager():
                self.completed_empty.pack(pady=(46, 20))
            return
        if self.completed_empty.winfo_manager():
            self.completed_empty.pack_forget()
        for task in history:
            card = CompletedCard(self.completed_inner, self, task)
            card.pack(fill="x", padx=(0, 12), pady=(0, 10))
            self.completed_cards[task.id] = card
            self._request_thumbnail(task)
            card.refresh_thumb()
            bind_mousewheel_recursive(card, self.completed_scroll._on_wheel)

    def open_file(self, path):
        if not path:
            return
        p = Path(path)
        if not p.exists():
            messagebox.showwarning("文件不存在", f"文件已被移动或删除：\n{p}", parent=self)
            return
        try:
            if os.name == "nt":
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as exc:
            messagebox.showerror("无法打开文件", str(exc), parent=self)

    def open_file_location(self, path):
        p = Path(path)
        try:
            if os.name == "nt" and p.exists():
                subprocess.Popen(["explorer", "/select,", str(p)])
            else:
                folder = p.parent if p.parent.exists() else Path(self.config_model.get("download_dir") or core.APP_DIR / "downloads")
                self.open_folder(str(folder))
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", str(exc), parent=self)

    def open_folder(self, path=None):
        target = Path(path) if path else Path(self.config_model.get("download_dir") or (core.APP_DIR / "downloads"))
        if target.suffix and target.name.count(".") > 0 and not target.exists():
            target = target.parent
        try:
            target.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", str(exc), parent=self)

    def clear_history(self):
        if not self.manager.history_tasks():
            self._toast("没有可清空的记录")
            return
        if not messagebox.askyesno("清空下载记录", "确定清空所有已完成的下载记录吗？\n\n磁盘上的视频文件不会被删除。",
                                   parent=self):
            return
        self.manager.clear_history()
        self._rebuild_completed()
        self._toast("已清空下载记录")

    def remove_history_task(self, tid):
        task = self.manager.get_task(tid)
        self.manager.remove_task(tid)
        self._rebuild_completed()
        if task:
            self._toast(f"已移除记录：{task.title[:40]}")

    # ------------------------------------------------------------------
    # conversion page
    # ------------------------------------------------------------------
    def _build_convert_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        self.page_frames["convert"] = page
        self.conv_scroll = ScrollableFrame(page, bg=BG)
        self.conv_scroll.pack(fill="both", expand=True, padx=(28, 14), pady=(0, 8))
        outer = tk.Frame(self.conv_scroll.inner, bg=WHITE, highlightbackground=BORDER,
                         highlightthickness=1)
        outer.pack(fill="x", padx=(0, 12), pady=(0, 14))
        body = tk.Frame(outer, bg=WHITE)
        body.pack(fill="x", padx=24, pady=22)

        tk.Label(body, text="本地格式转换", bg=WHITE, fg=TEXT, font=self.fonts["h2"]).pack(anchor="w")
        tk.Label(body, text="将已下载的视频转换为 MP3、MP4 等格式，全部使用内置 ffmpeg 在本机完成。",
                 bg=WHITE, fg=MUTED, font=self.fonts["small"]).pack(anchor="w", pady=(4, 18))

        self.conv_src_var = tk.StringVar()
        self.conv_format_var = tk.StringVar(value=core.CONVERSION_LABELS["mp3"])
        self.conv_out_var = tk.StringVar(value=str(self.config_model.get("download_dir")))
        self.conv_status_var = tk.StringVar(value="选择文件并设置输出格式后开始转换")

        tk.Label(body, text="输入文件", bg=WHITE, fg=TEXT, font=self.fonts["body_bold"]).pack(anchor="w")
        src_row = tk.Frame(body, bg=WHITE)
        src_row.pack(fill="x", pady=(6, 4))
        self.conv_src_entry = self._make_entry(src_row, self.conv_src_var)
        self.conv_src_entry.pack(side="left", fill="x", expand=True, ipady=5)
        RoundButton(src_row, "浏览…", self._browse_conv_src, kind="secondary",
                    font=self.fonts["button_small"], height=32, padx=14).pack(side="left", padx=(8, 0))
        RoundButton(src_row, "从已完成选择", self._pick_completed_for_convert, kind="secondary",
                    font=self.fonts["button_small"], height=32, padx=14).pack(side="left", padx=(8, 0))
        self.conv_info_lbl = tk.Label(body, text="尚未选择文件", bg=WHITE, fg=SUBTLE,
                                      font=self.fonts["small"], anchor="w")
        self.conv_info_lbl.pack(anchor="w", pady=(0, 14))

        grid = tk.Frame(body, bg=WHITE)
        grid.pack(fill="x")
        grid.columnconfigure(1, weight=1)
        tk.Label(grid, text="目标格式", bg=WHITE, fg=TEXT,
                 font=self.fonts["body_bold"]).grid(row=0, column=0, sticky="w", padx=(0, 18), pady=6)
        self.conv_format_combo = ttk.Combobox(
            grid, textvariable=self.conv_format_var,
            values=[label for _, label, _ in core.CONVERSION_TARGETS],
            state="readonly", font=self.fonts["body"], width=38)
        self.conv_format_combo.grid(row=0, column=1, sticky="w", pady=6)
        tk.Label(grid, text="输出文件夹", bg=WHITE, fg=TEXT,
                 font=self.fonts["body_bold"]).grid(row=1, column=0, sticky="w", padx=(0, 18), pady=6)
        out_row = tk.Frame(grid, bg=WHITE)
        out_row.grid(row=1, column=1, sticky="ew", pady=6)
        self.conv_out_entry = self._make_entry(out_row, self.conv_out_var)
        self.conv_out_entry.pack(side="left", fill="x", expand=True, ipady=5)
        round_btn_holder = tk.Frame(out_row, bg=WHITE)
        round_btn_holder.pack(side="left", padx=(8, 0))
        RoundButton(round_btn_holder, "浏览…", self._browse_conv_out, kind="secondary",
                    font=self.fonts["button_small"], height=32, padx=14).pack(side="left")
        RoundButton(round_btn_holder, "打开", lambda: self.open_folder(self.conv_out_var.get().strip()),
                    kind="secondary", font=self.fonts["button_small"], height=32, padx=14).pack(side="left", padx=(8, 0))

        action_row = tk.Frame(body, bg=WHITE)
        action_row.pack(fill="x", pady=(18, 8))
        self.btn_conv_start = RoundButton(action_row, "开始转换", self._start_conversion,
                                           kind="primary", font=self.fonts["button"], height=38,
                                           min_width=128)
        self.btn_conv_start.pack(side="left")
        RoundButton(action_row, "打开输出文件夹", lambda: self.open_folder(self.conv_out_var.get().strip()),
                    kind="secondary", font=self.fonts["button"], height=38).pack(side="left", padx=(10, 0))
        self.btn_conv_pick = None

        self.conv_progress = ProgressBar(body, 10, bg=WHITE)
        self.conv_progress.pack(fill="x", pady=(10, 8))
        tk.Label(body, textvariable=self.conv_status_var, bg=WHITE, fg=MUTED,
                 font=self.fonts["small"], anchor="w", justify="left").pack(fill="x")

        log_wrap = tk.Frame(body, bg="#F8FAFC", highlightbackground=BORDER, highlightthickness=1)
        log_wrap.pack(fill="both", expand=True, pady=(14, 0))
        self.conv_log = tk.Text(log_wrap, height=10, bg="#F8FAFC", fg="#334155",
                                relief="flat", bd=0, wrap="word", state="disabled",
                                font=self.fonts["mono"], padx=10, pady=8,
                                insertbackground=TEXT)
        log_scroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.conv_log.yview)
        self.conv_log.configure(yscrollcommand=log_scroll.set)
        self.conv_log.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")
        self.conv_src_entry.bind("<Return>", lambda _e: self._update_conv_info())
        bind_mousewheel_recursive(self.conv_scroll.inner, self.conv_scroll._on_wheel)

    def _update_conv_info(self):
        raw = self.conv_src_var.get().strip()
        if not raw:
            self.conv_info_lbl.configure(text="尚未选择文件", fg=SUBTLE)
            return
        p = Path(raw)
        if p.is_file():
            try:
                size = core.format_bytes(p.stat().st_size)
            except OSError:
                size = "未知大小"
            self.conv_info_lbl.configure(text=f"{p.name}  ·  {size}  ·  {p.suffix.upper().lstrip('.') or '文件'}",
                                         fg=MUTED)
        else:
            self.conv_info_lbl.configure(text="找不到该文件", fg=DANGER)

    def _browse_conv_src(self):
        path = filedialog.askopenfilename(
            parent=self, title="选择要转换的文件",
            filetypes=[("媒体文件", "*.mp4 *.mkv *.webm *.mov *.avi *.ts *.m4v *.mp3 *.m4a *.flac *.wav *.opus *.ogg *.aac"),
                       ("所有文件", "*.*")])
        if path:
            self._set_conv_source(path)

    def _set_conv_source(self, path: str):
        self.conv_src_var.set(path)
        self._update_conv_info()
        ext = Path(path).suffix.lower()
        audio_exts = {".mp3", ".m4a", ".flac", ".wav", ".opus", ".ogg", ".aac"}
        if ext in audio_exts:
            self.conv_format_var.set(core.CONVERSION_LABELS["mp3"])
        elif self.conv_format_var.get() in (core.CONVERSION_LABELS["mp3"], core.CONVERSION_LABELS["m4a"],
                                           core.CONVERSION_LABELS["wav"], core.CONVERSION_LABELS["flac"]):
            self.conv_format_var.set(core.CONVERSION_LABELS["mp4_h264"])

    def _pick_completed_for_convert(self):
        history = self.manager.history_tasks()
        if not history:
            messagebox.showinfo("从已完成选择", "还没有已完成的下载记录。", parent=self)
            return
        dlg = self._open_modal("从已完成选择", 680, 480)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        tk.Label(body, text="选择一条已完成的下载记录", bg=WHITE, fg=TEXT,
                 font=self.fonts["h2"]).pack(anchor="w")
        list_wrap = tk.Frame(body, bg=WHITE)
        list_wrap.pack(fill="both", expand=True, pady=(12, 0))
        lb = tk.Listbox(list_wrap, bg="#F8FAFC", fg=TEXT, font=self.fonts["body"],
                        relief="flat", highlightthickness=1, highlightbackground=BORDER,
                        activestyle="none", selectbackground=PRIMARY_SOFT,
                        selectforeground=PRIMARY, exportselection=False)
        lb.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(list_wrap, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        for task in history:
            title = task.title if len(task.title) <= 70 else task.title[:67] + "…"
            lb.insert("end", title)
        def choose():
            selection = lb.curselection()
            if not selection:
                messagebox.showinfo("从已完成选择", "请先选择一条记录。", parent=dlg)
                return
            task = history[selection[0]]
            if not task.filename or not Path(task.filename).is_file():
                messagebox.showwarning("文件不存在", "这条记录对应的文件已被移动或删除。", parent=dlg)
                return
            path = task.filename
            dlg._close()
            self._set_conv_source(path)
        lb.bind("<Double-Button-1>", lambda _e: choose())
        RoundButton(actions, "选择", choose, kind="primary",
                    font=self.fonts["button"]).pack(side="right")
        RoundButton(actions, "取消", dlg._close, kind="secondary",
                    font=self.fonts["button"]).pack(side="right", padx=(0, 8))

    def _browse_conv_out(self):
        path = filedialog.askdirectory(parent=self, title="选择输出文件夹",
                                       initialdir=self.conv_out_var.get() or str(core.APP_DIR))
        if path:
            self.conv_out_var.set(path)

    def goto_convert(self, path: str):
        self.conv_out_var.set(str(self.config_model.get("download_dir") or (core.APP_DIR / "downloads")))
        self._set_conv_source(path)
        self._show_page("convert")

    def _append_conv_log(self, text: str):
        if not text:
            return
        try:
            self.conv_log.configure(state="normal")
            self.conv_log.insert("end", text.rstrip("\n") + "\n")
            self.conv_log.see("end")
            self.conv_log.configure(state="disabled")
        except tk.TclError:
            pass

    def _start_conversion(self):
        if self._conv_running:
            return
        src_raw = self.conv_src_var.get().strip()
        if not src_raw or not Path(src_raw).is_file():
            messagebox.showwarning("无法转换", "请先选择一个存在的输入文件。", parent=self)
            return
        target = CONVERT_LABEL_TO_KEY.get(self.conv_format_var.get())
        if not target:
            messagebox.showwarning("无法转换", "请选择目标格式。", parent=self)
            return
        out_raw = self.conv_out_var.get().strip() or str(self.config_model.get("download_dir"))
        out_dir = Path(out_raw)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("无法创建输出文件夹", str(exc), parent=self)
            return
        self._conv_running = True
        self._conv_state = {"progress": 0.0, "status": "正在启动 ffmpeg…", "logs": [], "lock": threading.Lock()}
        self._conv_log_pos = 0
        self.btn_conv_start.set_enabled(False)
        self.btn_conv_start.set_text("转换中…")
        self.conv_progress.set_progress(0, PRIMARY)
        self.conv_status_var.set("正在启动 ffmpeg…")
        try:
            self.conv_log.configure(state="normal")
            self.conv_log.delete("1.0", "end")
            self.conv_log.configure(state="disabled")
        except tk.TclError:
            pass

        state = self._conv_state

        def progress_cb(pct, status):
            with state["lock"]:
                state["progress"] = float(pct or 0)
                state["status"] = status or "转换中"

        def log_cb(line):
            with state["lock"]:
                state["logs"].append(str(line))

        def worker():
            try:
                out = core.convert_file(src_raw, target, out_dir, progress_cb=progress_cb, log_cb=log_cb)
            except Exception as exc:
                self.events.put(("conv_done", {"ok": False, "error": str(exc), "src": src_raw, "target": target}))
            else:
                self.events.put(("conv_done", {"ok": True, "path": str(out), "src": src_raw, "target": target}))

        threading.Thread(target=worker, daemon=True, name="tf-convert").start()

    def _flush_conv_state(self):
        state = self._conv_state
        if not state:
            return
        with state["lock"]:
            logs = state["logs"]
            new_logs = logs[self._conv_log_pos:]
            self._conv_log_pos = len(logs)
            pct = state.get("progress", 0.0)
            status = state.get("status", "")
        for line in new_logs:
            self._append_conv_log(line)
        if self._conv_running:
            self.conv_progress.set_progress(pct, PRIMARY)
            self.conv_status_var.set(f"{status or '转换中'}  ·  {pct:.0f}%")

    def _poll_conversion(self):
        if self._conv_running:
            self._flush_conv_state()

    # ------------------------------------------------------------------
    # settings page
    # ------------------------------------------------------------------
    def _build_settings_page(self):
        page = tk.Frame(self.page_host, bg=BG)
        self.page_frames["settings"] = page

        footer = tk.Frame(page, bg=BG)
        footer.pack(side="bottom", fill="x", padx=28, pady=(8, 10))
        self.btn_save_settings = RoundButton(footer, "保存设置", self._save_settings,
                                             kind="primary", font=self.fonts["button"], height=38,
                                             min_width=130)
        self.btn_save_settings.pack(side="left")
        tk.Label(footer, text="设置只保存在本机 data\\config.json，不会上传到任何服务器。",
                 bg=BG, fg=SUBTLE, font=self.fonts["small"]).pack(side="left", padx=(14, 0), pady=(8, 0))

        self.settings_scroll = ScrollableFrame(page, bg=BG)
        self.settings_scroll.pack(fill="both", expand=True, padx=(28, 14), pady=(0, 4))
        root = self.settings_scroll.inner
        cfg = self.config_model.snapshot()

        # variables
        self.v_download_dir = tk.StringVar(value=str(cfg.get("download_dir")))
        self.v_quality = tk.StringVar(value=core.QUALITY_LABELS.get(str(cfg.get("quality")), list(QUALITY_LABEL_TO_KEY)[3]))
        self.v_container = tk.StringVar(value=core.CONTAINER_LABELS.get(str(cfg.get("container")), list(CONTAINER_LABEL_TO_KEY)[1]))
        self.v_audio_format = tk.StringVar(value=core.AUDIO_FORMAT_LABELS.get(str(cfg.get("audio_format")), list(AUDIO_LABEL_TO_KEY)[0]))
        self.v_audio_quality = tk.StringVar(value=core.AUDIO_BITRATE_LABELS.get(str(cfg.get("audio_quality")), list(BITRATE_LABEL_TO_KEY)[1]))
        self.v_concurrent = tk.StringVar(value=str(cfg.get("concurrent", 1)))
        self.v_sleep = tk.StringVar(value=str(cfg.get("sleep_interval", 1.5)))
        self.v_retries = tk.StringVar(value=str(cfg.get("retries", 5)))
        self.v_limit = tk.StringVar(value=str(cfg.get("speed_limit_kb", 0)))
        self.v_sub_langs = tk.StringVar(value=str(cfg.get("subtitle_langs") or ""))
        self.v_use_cookies = tk.BooleanVar(value=bool(cfg.get("use_cookies", True)))
        self.v_auto_sync = tk.BooleanVar(value=bool(cfg.get("auto_sync_cookies", True)))
        self.v_use_pot = tk.BooleanVar(value=bool(cfg.get("use_pot", True)))
        self.v_use_js = tk.BooleanVar(value=bool(cfg.get("use_js_runtimes", True)))
        self.v_write_subs = tk.BooleanVar(value=bool(cfg.get("write_subtitles", True)))
        self.v_auto_subs = tk.BooleanVar(value=bool(cfg.get("auto_subtitles", True)))
        self.v_embed_subs = tk.BooleanVar(value=bool(cfg.get("embed_subtitles", False)))
        self.v_write_thumb = tk.BooleanVar(value=bool(cfg.get("write_thumbnail", False)))
        self.v_embed_thumb = tk.BooleanVar(value=bool(cfg.get("embed_thumbnail", False)))
        self.v_write_meta = tk.BooleanVar(value=bool(cfg.get("write_metadata", True)))
        self.v_playlist = tk.BooleanVar(value=bool(cfg.get("download_playlist", False)))
        self.v_proxy = tk.StringVar(value=str(cfg.get("proxy") or ""))
        self.v_pot_url = tk.StringVar(value=str(cfg.get("pot_url") or "http://127.0.0.1:4416"))

        # -- download section -------------------------------------------
        inner = self._settings_section(root, "下载",
                                       "更改设置后对之后添加的任务生效；已开始的任务保留创建时的选项。")
        form = tk.Frame(inner, bg=WHITE)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        row = 0
        tk.Label(form, text="下载文件夹", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
        file_row, _entry = self._make_file_row(form, self.v_download_dir, "浏览…", self._browse_download_dir)
        file_row.grid(row=row, column=1, sticky="ew", pady=6)
        row += 1
        tk.Label(form, text="默认清晰度", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
        combo = ttk.Combobox(form, textvariable=self.v_quality, values=list(QUALITY_LABEL_TO_KEY.keys()),
                             state="readonly", font=self.fonts["body"], width=30)
        combo.grid(row=row, column=1, sticky="w", pady=6)
        row += 1
        tk.Label(form, text="视频封装", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
        combo = ttk.Combobox(form, textvariable=self.v_container, values=list(CONTAINER_LABEL_TO_KEY.keys()),
                             state="readonly", font=self.fonts["body"], width=30)
        combo.grid(row=row, column=1, sticky="w", pady=6)
        row += 1
        tk.Label(form, text="音频（仅音频时）", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
        audio_row = tk.Frame(form, bg=WHITE)
        audio_row.grid(row=row, column=1, sticky="w", pady=6)
        ttk.Combobox(audio_row, textvariable=self.v_audio_format, values=list(AUDIO_LABEL_TO_KEY.keys()),
                     state="readonly", font=self.fonts["body"], width=16).pack(side="left")
        ttk.Combobox(audio_row, textvariable=self.v_audio_quality, values=list(BITRATE_LABEL_TO_KEY.keys()),
                     state="readonly", font=self.fonts["body"], width=16).pack(side="left", padx=(10, 0))
        row += 1
        small_form = tk.Frame(form, bg=WHITE)
        small_form.grid(row=row, column=0, columnspan=2, sticky="ew", pady=2)
        for idx in range(4):
            small_form.columnconfigure(idx * 2 + 1, weight=1)
        def add_small(col, label, widget, suffix=""):
            tk.Label(small_form, text=label, bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(
                row=0, column=col, sticky="w", padx=(0, 8), pady=6)
            widget.grid(row=0, column=col + 1, sticky="w", padx=(0, 16), pady=6)
            if suffix:
                tk.Label(small_form, text=suffix, bg=WHITE, fg=MUTED, font=self.fonts["small"]).grid(
                    row=0, column=col + 2, sticky="w", padx=(0, 16), pady=6)
        concurrent = ttk.Combobox(small_form, textvariable=self.v_concurrent, values=["1", "2", "3", "4"],
                                  state="readonly", font=self.fonts["body"], width=5)
        add_small(0, "同时下载数量", concurrent)
        sleep_entry = self._make_entry(small_form, self.v_sleep, width=6)
        add_small(2, "请求间隔（秒）", sleep_entry, "秒")
        retry_entry = self._make_entry(small_form, self.v_retries, width=6)
        retry_entry.grid(row=1, column=1, sticky="w", pady=6)
        tk.Label(small_form, text="重试次数", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=6)
        limit_entry = self._make_entry(small_form, self.v_limit, width=8)
        limit_entry.grid(row=1, column=3, sticky="w", pady=6)
        tk.Label(small_form, text="限速（KB/s）", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=1, column=2, sticky="w", padx=(0, 8), pady=6)
        tk.Label(small_form, text="0 表示不限速", bg=WHITE, fg=SUBTLE, font=self.fonts["small"]).grid(row=1, column=4, sticky="w", padx=(8, 0), pady=6)
        row += 1
        tk.Label(form, text="字幕语言", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=6)
        entry = self._make_entry(form, self.v_sub_langs)
        entry.grid(row=row, column=1, sticky="ew", pady=6, ipady=5)
        row += 1
        checks = tk.Frame(form, bg=WHITE)
        checks.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        check_items = [
            ("下载字幕", self.v_write_subs), ("自动生成字幕", self.v_auto_subs),
            ("嵌入字幕", self.v_embed_subs), ("下载整个播放列表", self.v_playlist),
            ("保存封面图片", self.v_write_thumb), ("嵌入封面", self.v_embed_thumb),
            ("写入元数据", self.v_write_meta),
        ]
        for idx, (text, var) in enumerate(check_items):
            self._make_check(checks, text, var, bg=WHITE).grid(row=idx // 4, column=idx % 4, sticky="w", padx=(0, 18), pady=4)
        row += 1
        tk.Label(form, text="字幕语言用逗号分隔，例如 zh-Hans,en；嵌入封面通常需要额外的 MKV 格式支持。",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], anchor="w",
                 justify="left").grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))

        # -- login / anti-bot section -----------------------------------
        inner = self._settings_section(root, "登录与反机器人",
                                       "YouTube 对未登录、无令牌的下载请求可能触发人机验证。建议保存登录会话，并保持同时下载数量为 1。")
        status_grid = tk.Frame(inner, bg=WHITE)
        status_grid.pack(fill="x")
        status_grid.columnconfigure(1, weight=1)
        self.status_cookie_lbl = tk.Label(status_grid, text="检查中…", bg=WHITE, fg=MUTED, font=self.fonts["small"], anchor="w", justify="left", wraplength=560)
        self.status_browser_lbl = tk.Label(status_grid, text="检查中…", bg=WHITE, fg=MUTED, font=self.fonts["small"], anchor="w", justify="left", wraplength=560)
        self.status_pot_lbl = tk.Label(status_grid, text="检查中…", bg=WHITE, fg=MUTED, font=self.fonts["small"], anchor="w", justify="left", wraplength=560)
        self.status_tool_lbl = tk.Label(status_grid, text="检查中…", bg=WHITE, fg=MUTED, font=self.fonts["small"], anchor="w", justify="left", wraplength=560)
        for r, (name, lbl) in enumerate([
            ("Cookies", self.status_cookie_lbl), ("登录浏览器", self.status_browser_lbl),
            ("PO Token 服务", self.status_pot_lbl), ("运行环境", self.status_tool_lbl),
        ]):
            tk.Label(status_grid, text=name, bg=WHITE, fg=TEXT, font=self.fonts["small_bold"]).grid(
                row=r, column=0, sticky="nw", padx=(0, 16), pady=(0, 6))
            lbl.grid(row=r, column=1, sticky="w", pady=(0, 6))

        btn_row = tk.Frame(inner, bg=WHITE)
        btn_row.pack(fill="x", pady=(12, 0))
        self.btn_open_browser = RoundButton(btn_row, "打开登录浏览器", self._open_login_browser,
                                            kind="primary", font=self.fonts["button_small"],
                                            height=34, padx=16)
        self.btn_open_browser.pack(side="left")
        self.btn_save_session = RoundButton(btn_row, "保存登录会话", self._save_login_session,
                                            kind="secondary", font=self.fonts["button_small"],
                                            height=34, padx=16)
        self.btn_save_session.pack(side="left", padx=(8, 0))
        self.btn_import_cookies = RoundButton(btn_row, "导入 cookies.txt", self._import_cookies,
                                              kind="secondary", font=self.fonts["button_small"],
                                              height=34, padx=16)
        self.btn_import_cookies.pack(side="left", padx=(8, 0))
        clear_row = tk.Frame(inner, bg=WHITE)
        clear_row.pack(fill="x", pady=(8, 0))
        RoundButton(clear_row, "清除 Cookies", self._clear_cookies, kind="danger",
                    font=self.fonts["button_small"], height=34, padx=16).pack(side="left")
        RoundButton(clear_row, "重启 PO 服务", self._restart_pot, kind="ghost",
                    font=self.fonts["button_small"], height=34, padx=16, parent_bg=WHITE).pack(side="left", padx=(8, 0))

        sec_checks = tk.Frame(inner, bg=WHITE)
        sec_checks.pack(fill="x", pady=(14, 0))
        for idx, (text, var) in enumerate([
            ("使用 Cookies", self.v_use_cookies),
            ("下载前自动同步登录会话", self.v_auto_sync),
            ("启用 PO Token（推荐）", self.v_use_pot),
            ("启用 JS 运行时（Node.js）", self.v_use_js),
        ]):
            self._make_check(sec_checks, text, var, bg=WHITE).grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 22), pady=4)

        pot_row = tk.Frame(inner, bg=WHITE)
        pot_row.pack(fill="x", pady=(10, 0))
        tk.Label(pot_row, text="PO 服务地址", bg=WHITE, fg=TEXT, font=self.fonts["body"]).pack(side="left", padx=(0, 12))
        self.pot_url_entry = self._make_entry(pot_row, self.v_pot_url)
        self.pot_url_entry.pack(side="left", fill="x", expand=True, ipady=5)
        tk.Label(inner, text=("登录会话仅保存在本机 data\\browser-profile 中。\n"
                              "PO Token 可降低 YouTube 对下载请求的人机验证概率，但不保证绕过验证；"
                              "建议同时保存登录会话，并保持并发数为 1。"),
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], justify="left").pack(anchor="w", pady=(12, 0))

        # -- network section --------------------------------------------
        inner = self._settings_section(root, "网络与行为", None)
        net = tk.Frame(inner, bg=WHITE)
        net.pack(fill="x")
        net.columnconfigure(1, weight=1)
        tk.Label(net, text="代理", bg=WHITE, fg=TEXT, font=self.fonts["body"]).grid(row=0, column=0, sticky="w", padx=(0, 18), pady=6)
        proxy_entry = self._make_entry(net, self.v_proxy)
        proxy_entry.grid(row=0, column=1, sticky="ew", pady=6, ipady=5)
        tk.Label(net, text="留空 = 跟随系统/环境变量；direct = 直连；http://127.0.0.1:7890 = 自定义 HTTP 代理。\n请求间隔默认 1.5 秒，同时下载数量建议保持 1，可降低触发 429/人机验证的概率。",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], justify="left").grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 0))
        self._make_check(net, "监测剪贴板（复制链接后自动识别）", self.clipboard_var, bg=WHITE,
                         command=self._toggle_clipboard).grid(row=2, column=0, columnspan=2, sticky="w", pady=(12, 0))

        bind_mousewheel_recursive(self.settings_scroll.inner, self.settings_scroll._on_wheel)

    def _settings_section(self, parent, title, subtitle=None):
        card = tk.Frame(parent, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill="x", padx=(0, 12), pady=(0, 14))
        body = tk.Frame(card, bg=WHITE)
        body.pack(fill="x", padx=22, pady=18)
        tk.Label(body, text=title, bg=WHITE, fg=TEXT, font=self.fonts["section"], anchor="w").pack(anchor="w")
        if subtitle:
            tk.Label(body, text=subtitle, bg=WHITE, fg=MUTED, font=self.fonts["small"],
                     anchor="w", justify="left").pack(anchor="w", pady=(4, 0))
        inner = tk.Frame(body, bg=WHITE)
        inner.pack(fill="x", pady=(12, 0))
        return inner

    def _browse_download_dir(self):
        path = filedialog.askdirectory(parent=self, title="选择下载文件夹",
                                       initialdir=self.v_download_dir.get() or str(core.APP_DIR))
        if path:
            self.v_download_dir.set(path)

    # ------------------------------------------------------------------
    # status refresh
    # ------------------------------------------------------------------
    def _cookie_info(self) -> dict:
        path = self.config_model.get("cookies_file") or (core.DATA_DIR / "cookies.txt")
        try:
            st = Path(path).stat()
            key = (str(path), st.st_mtime, st.st_size)
        except OSError:
            key = (str(path), 0, 0)
        if key != self._cookie_cache_key:
            self._cookie_cache_key = key
            self._cookie_cache = core.inspect_cookies(path)
        return self._cookie_cache

    def _pot_display(self) -> tuple[str, str]:
        if not self.config_model.get("use_pot", True):
            return "已禁用", MUTED
        status, message = self.pot.status, self.pot.message
        if status == "running":
            return f"运行中（{message}）", SUCCESS
        if status == "starting":
            return message or "启动中…", WARN
        if status == "error":
            return f"异常（{message}）", DANGER
        return "未启动（若不需要可关闭）", MUTED

    def _login_display(self) -> tuple[str, str]:
        cookie = self._cookie_info()
        if not self.config_model.get("use_cookies", True):
            return "已关闭 Cookie（遇到人机验证的概率较高）", WARN
        if cookie.get("has_login"):
            return f"已登录 · {cookie.get('youtube', 0)} 个 YouTube/Google Cookie", SUCCESS
        if cookie.get("youtube", 0) > 0:
            return f"已导入 {cookie.get('youtube', 0)} 个 Cookie · 未检测到登录令牌 LOGIN_INFO", WARN
        return "未设置登录会话（建议打开登录浏览器登录一次）", WARN

    def _refresh_settings_status(self, full=False):
        if not hasattr(self, "status_cookie_lbl"):
            return
        self._last_settings_status_at = time.time()
        cookie_text, cookie_fg = self._login_display()
        self._set_status_label(self.status_cookie_lbl, cookie_text, cookie_fg)
        self._set_status_label(self.status_pot_lbl, *self._pot_display())

        if full or not self.config_model.get("_browser_checked"):
            tools = core.probe_tools(self.config_model)
            self._last_tools = tools
        tools = getattr(self, "_last_tools", None)
        if tools is None:
            tools = core.probe_tools(self.config_model)
            self._last_tools = tools
        if tools.get("browser_running"):
            self._set_status_label(self.status_browser_lbl,
                                   f"运行中（调试端口 {tools.get('browser_port')}）", SUCCESS)
        else:
            self._set_status_label(self.status_browser_lbl,
                                   "未启动（点击“打开登录浏览器”登录 YouTube）", MUTED)
        parts = []
        ytdlp_ok = bool(tools.get("yt_dlp"))
        node_ok = bool(tools.get("node"))
        ffmpeg_ok = bool(tools.get("ffmpeg"))
        parts.append(f"yt-dlp {tools.get('yt_dlp_version') or '不可用'}")
        parts.append("Node.js " + ("已找到" if node_ok else "缺失"))
        parts.append("ffmpeg " + ("已找到" if ffmpeg_ok else "缺失"))
        tool_fg = SUCCESS if (ytdlp_ok and node_ok and ffmpeg_ok) else (DANGER if not ytdlp_ok else WARN)
        self._set_status_label(self.status_tool_lbl, "  ·  ".join(parts), tool_fg)

    def _set_status_label(self, label, text, fg):
        if label.cget("text") != text:
            label.configure(text=text)
        if str(label.cget("fg")) != fg:
            label.configure(fg=fg)

    def _refresh_sidebar_status(self, force=False):
        now = time.time()
        if not force and now - getattr(self, "_last_sidebar_refresh", 0) < 1.0:
            return
        self._last_sidebar_refresh = now
        cookie = self._cookie_info()
        pot_text, pot_fg = self._pot_display()
        cookie_ok = bool(cookie.get("has_login")) and self.config_model.get("use_cookies", True)
        if not self.config_model.get("use_cookies", True):
            login_text, login_fg = "已关闭 Cookie", MUTED
        elif cookie.get("has_login"):
            login_text, login_fg = "已登录（Cookie 就绪）", SUCCESS
        elif cookie.get("youtube", 0) > 0:
            login_text, login_fg = "Cookie 已导入", WARN
        else:
            login_text, login_fg = "未设置", WARN
        short_pot = pot_text.split("（")[0]
        if short_pot.startswith("异常"):
            short_pot = "异常"
        if short_pot.startswith("运行中"):
            short_pot = "运行中"
        sig = (short_pot, pot_fg, login_text, login_fg)
        if sig == self._sidebar_sig:
            return
        self._sidebar_sig = sig
        self._set_status_label(self.side_pot_label, f"● PO Token：{short_pot}", pot_fg)
        self._set_status_label(self.side_login_label, f"● 登录：{login_text}", login_fg)

    def _update_notice(self, force=False):
        if self.current_page != "downloads":
            if self._notice_shown:
                self.notice.pack_forget()
                self._notice_shown = False
            return
        cookie = self._cookie_info()
        need = (not self.config_model.get("use_cookies", True)) or (not cookie.get("has_login")) or (cookie.get("youtube", 0) == 0)
        show = need and not self._notice_dismissed
        if show:
            if not self.config_model.get("use_cookies", True) or cookie.get("youtube", 0) == 0:
                text = "未检测到 YouTube 登录会话。建议到「设置」登录浏览器并保存会话，可降低人机验证概率。"
            else:
                text = "Cookie 中未发现 YouTube 登录令牌。下载若遇人机验证，请重新登录并保存会话。"
            if self.notice_label.cget("text") != text:
                self.notice_label.configure(text=text)
            if not self._notice_shown:
                self.notice.pack(fill="x", padx=28, pady=(0, 12), before=self.dl_scroll)
                self._notice_shown = True
        else:
            if self._notice_shown:
                self.notice.pack_forget()
                self._notice_shown = False

    # ------------------------------------------------------------------
    # page navigation / tick
    # ------------------------------------------------------------------
    def _show_page(self, name: str, force: bool = False):
        if not force and name == self.current_page:
            return
        old = self.page_frames.get(self.current_page)
        if old is not None and old.winfo_manager():
            old.pack_forget()
        self.current_page = name
        page = self.page_frames[name]
        page.pack(fill="both", expand=True)
        title, subtitle = PAGE_TITLES.get(name, ("", ""))
        self.page_title_lbl.configure(text=title)
        self.page_sub_lbl.configure(text=subtitle)
        if name == "completed":
            self._rebuild_completed()
        elif name == "settings":
            self._refresh_settings_status(full=True)
        elif name == "downloads":
            self._refresh_notice_now()
        self._refresh_nav(force=True)
        self._update_notice(force=True)

    def _refresh_notice_now(self):
        self._last_sidebar_refresh = 0
        self._update_notice(force=True)

    def _refresh_nav(self, force=False):
        active = len(self.manager.active_tasks())
        history = len(self.manager.history_tasks())
        sig = (self.current_page, active, history)
        if not force and sig == self._nav_sig:
            return
        self._nav_sig = sig
        for key, icon_char, label in NAV_ITEMS:
            selected = key == self.current_page
            text = f"  {icon_char}    {label}"
            if key == "downloads" and active:
                text += f"    {active}"
            elif key == "completed" and history:
                text += f"    {history}"
            btn = self.nav_buttons[key]
            btn.configure(text=text, bg=PRIMARY_SOFT if selected else WHITE,
                          fg=PRIMARY if selected else TEXT,
                          font=self.fonts["nav_selected"] if selected else self.fonts["nav"])

    def _refresh_statusbar(self):
        now = time.time()
        if self._toast_until and now > self._toast_until:
            self._toast_until = 0.0
            self.toast_var.set("就绪")
        active = self.manager.active_tasks()
        speed = sum((t.speed or 0) for t in active if t.status == "downloading")
        sig = (len(active), round(speed))
        self.sb_tasks_var.set(f"任务数：{len(active)}")
        self.sb_speed_var.set(f"速度：{core.format_speed(speed) or '0 B/s'}")

    def _refresh_download_cards(self):
        active = self.manager.active_tasks()
        active_ids = {t.id for t in active}
        for tid, card in list(self.cards.items()):
            if tid not in active_ids:
                card.destroy()
                del self.cards[tid]
        if self.current_page != "downloads":
            return
        for task in active:
            card = self.cards.get(task.id)
            if card is None:
                card = TaskCard(self.dl_inner, self, task)
                self.cards[task.id] = card
                card.pack(fill="x", padx=(0, 12), pady=(0, 10))
                bind_mousewheel_recursive(card, self.dl_scroll._on_wheel)
            card.update_view()
            self._request_thumbnail(task)
            card.refresh_thumb()
        if active:
            if self.dl_empty.winfo_manager():
                self.dl_empty.pack_forget()
        else:
            if not self.dl_empty.winfo_manager():
                self.dl_empty.pack(pady=(46, 20))

    def _tick(self):
        if self._ui_tick_busy:
            return
        self._ui_tick_busy = True
        try:
            self._process_events()
            self._refresh_download_cards()
            self._refresh_nav()
            self._refresh_statusbar()
            self._refresh_sidebar_status()
            if self.current_page == "settings" and time.time() - self._last_settings_status_at > 2.5:
                self._refresh_settings_status(full=False)
            if self._conv_running:
                self._poll_conversion()
            self._check_clipboard()
            self._update_notice()
        except Exception as exc:
            core.log_line(f"UI tick 异常: {exc}")
        finally:
            self._ui_tick_busy = False
            self.after(280, self._tick)

    # ------------------------------------------------------------------
    # task thumbnail handling
    # ------------------------------------------------------------------
    def _thumb_key_for(self, task) -> str:
        return str(task.video_id or task.id)

    def _thumb_path(self, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(key))[:80]
        return core.THUMBS_DIR / f"{safe}.png"

    def _request_thumbnail(self, task):
        if not task.thumbnail:
            return
        if task.id in self.thumb_paths:
            return
        key = self._thumb_key_for(task)
        path = self._thumb_path(key)
        if path.exists() and path.stat().st_size > 0:
            self.thumb_paths[task.id] = str(path)
            return
        if task.id in self._thumb_requested:
            return
        self._thumb_requested.add(task.id)
        url = task.thumbnail

        def worker():
            p = None
            try:
                p = core.download_thumbnail_png(url, key, self.config_model)
            except Exception as exc:
                core.log_line(f"缩略图任务异常: {exc}")
            self.events.put(("thumb_ready", {"task_id": task.id, "path": str(p) if p else ""}))

        threading.Thread(target=worker, daemon=True, name="tf-thumb").start()

    def get_photo(self, path: str):
        if path in self._photo_cache:
            return self._photo_cache[path]
        try:
            base = tk.PhotoImage(file=path)
            factor = max(1, base.width() // 160)
            photo = base.subsample(factor, factor) if factor > 1 else base
        except Exception as exc:
            core.log_line(f"加载缩略图失败 {path}: {exc}")
            return None
        self._photo_cache[path] = photo
        return photo

    # ------------------------------------------------------------------
    # link parsing / dialog flows
    # ------------------------------------------------------------------
    def _clipboard_text(self) -> str:
        try:
            return str(self.clipboard_get())
        except tk.TclError:
            return ""

    def _toggle_clipboard(self):
        enabled = bool(self.clipboard_var.get())
        self.config_model.update({"clipboard_watch": enabled})
        self._last_clip = self._clipboard_text() if enabled else ""
        self._toast("已开启剪贴板监测" if enabled else "已关闭剪贴板监测")

    def _check_clipboard(self):
        if not self.clipboard_var.get() or self._modal_open or self._pending_parse or self._active_dialog or self._busy_dialog:
            return
        now = time.time()
        if now - self._last_clip_check < 0.7:
            return
        self._last_clip_check = now
        text = self._clipboard_text()
        if not text or text == self._last_clip:
            return
        self._last_clip = text
        urls = [u for u in core.extract_urls(text) if u not in self._clip_handled]
        if not urls:
            return
        for u in urls:
            self._clip_handled.add(u)
        self._handle_urls(urls)

    def paste_url(self):
        if self._modal_open or self._pending_parse:
            return
        urls = core.extract_urls(self._clipboard_text())
        if not urls:
            messagebox.showinfo("粘贴 URL", "剪贴板里没有识别到链接。\n\n请先复制视频页面地址，再点击「粘贴 URL」。", parent=self)
            return
        self._handle_urls(urls)

    def batch_import(self):
        if self._modal_open or self._pending_parse:
            return
        self._show_batch_text_dialog()

    def _handle_urls(self, urls: list[str]):
        cleaned: list[str] = []
        for raw in urls:
            u = (raw or "").strip()
            if not u:
                continue
            if u not in cleaned and not self.manager.has_active_url(u):
                cleaned.append(u)
        if not cleaned:
            messagebox.showinfo("添加链接", "这些链接已经在下载列表里了。", parent=self)
            return
        if len(cleaned) == 1:
            self._start_parse_single(cleaned[0])
        else:
            self._show_batch_dialog(cleaned)

    def _show_batch_text_dialog(self):
        dlg = self._open_modal("批量导入链接", 660, 450)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        tk.Label(body, text="批量导入", bg=WHITE, fg=TEXT, font=self.fonts["h2"]).pack(anchor="w")
        tk.Label(body, text="每行粘贴一个视频链接（也可以直接粘贴包含多个链接的文本）。",
                 bg=WHITE, fg=MUTED, font=self.fonts["small"]).pack(anchor="w", pady=(4, 10))
        text_wrap = tk.Frame(body, bg=WHITE, highlightbackground=BORDER, highlightthickness=1)
        text_wrap.pack(fill="both", expand=True)
        txt = tk.Text(text_wrap, bg="#F8FAFC", fg=TEXT, relief="flat", bd=0,
                      font=self.fonts["body"], wrap="word", padx=10, pady=8,
                      insertbackground=TEXT, highlightthickness=0)
        sb = ttk.Scrollbar(text_wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        txt.focus_set()

        def submit():
            urls = core.extract_urls(txt.get("1.0", "end"))
            if not urls:
                messagebox.showinfo("批量导入", "没有识别到链接，请检查输入。", parent=dlg)
                return
            dlg._close()
            self.after(30, lambda: self._handle_urls(urls))

        RoundButton(actions, "添加链接", submit, kind="primary", font=self.fonts["button"]).pack(side="right")
        RoundButton(actions, "取消", dlg._close, kind="secondary", font=self.fonts["button"]).pack(side="right", padx=(0, 8))

    def _parse_worker(self, url: str):
        try:
            playlist = bool(self.config_model.get("download_playlist")) and core.looks_like_playlist(url)
            if playlist:
                info = core.parse_url_info(url, self.config_model, playlist=True, flat=True)
            else:
                info = core.parse_url_info(url, self.config_model, playlist=False, flat=False)
            summary = core.summarize_info(info)
            if not str(summary.get("url") or "").startswith("http"):
                summary["url"] = url
            self.events.put(("parse_ok", {"url": url, "summary": summary, "playlist_mode": playlist}))
        except Exception as exc:
            self.events.put(("parse_error", {"url": url, "error": str(exc)}))

    def _start_parse_single(self, url: str):
        if self._pending_parse:
            return
        self._pending_parse = True
        self._show_busy("正在解析链接信息…")
        threading.Thread(target=self._parse_worker, args=(url,), daemon=True, name="tf-parse").start()

    def _on_parse_ok(self, payload: dict):
        self._pending_parse = False
        self._close_busy()
        url = payload.get("url", "")
        summary = payload.get("summary") or {}
        if summary.get("is_playlist"):
            if not summary.get("entries"):
                self._show_error_dialog(
                    "无法解析播放列表",
                    "这个播放列表里没有找到可下载的视频，或者它需要登录才能查看。\n"
                    "请确认链接有效，并在「设置」中保存 YouTube 登录会话后重试。",
                    details=summary.get("title") or "", retry=lambda: self._start_parse_single(url))
                return
            self._show_playlist_dialog(summary, url)
        else:
            self._show_single_dialog(summary, url)

    def _on_parse_error(self, payload: dict):
        self._pending_parse = False
        self._close_busy()
        url = payload.get("url", "")
        raw = payload.get("error", "未知错误")
        self._show_error_dialog(
            "解析链接失败", core.friendly_error(raw, self.config_model),
            details=raw, retry=lambda: self._start_parse_single(url))

    def _enqueue_single(self, summary: dict, url: str, opts: dict, *, start: bool) -> core.Task | None:
        canonical = summary.get("url") if str(summary.get("url") or "").startswith("http") else url
        task = self.manager.add_task(
            canonical,
            title=summary.get("title") or "",
            quality=opts.get("quality"),
            is_audio=bool(opts.get("is_audio")),
            audio_format=opts.get("audio_format"),
            container=opts.get("container"),
            uploader=summary.get("uploader") or "",
            duration=summary.get("duration") or 0,
            thumbnail=summary.get("thumbnail") or "",
            video_id=summary.get("id") or core.youtube_video_id(canonical) or core.youtube_video_id(url),
            start=start,
        )
        if task is None:
            self._message(messagebox.showwarning, "添加链接", "这个视频已经在下载列表里了。")
            return None
        self._toast(f"已{'开始下载' if start else '加入队列'}：{(task.title or '视频')[:40]}")
        return task

    def _enqueue_playlist(self, summary: dict, opts: dict, *, start: bool) -> tuple[int, int]:
        added = 0
        skipped = 0
        for entry in summary.get("entries") or []:
            url = entry.get("url") or ""
            if not url:
                continue
            task = self.manager.add_task(
                url,
                title=entry.get("title") or "",
                quality=opts.get("quality"),
                is_audio=bool(opts.get("is_audio")),
                audio_format=opts.get("audio_format"),
                container=opts.get("container"),
                uploader=entry.get("uploader") or "",
                duration=entry.get("duration") or 0,
                video_id=entry.get("id") or core.youtube_video_id(url),
                start=start,
                playlist_title=summary.get("title") or "",
            )
            if task is None:
                skipped += 1
            else:
                added += 1
        return added, skipped

    def _show_single_dialog(self, summary: dict, url: str):
        dlg = self._open_modal("下载设置", 700, 470)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        title = summary.get("title") or "未命名视频"
        tk.Label(body, text=title, bg=WHITE, fg=TEXT, font=self.fonts["h2"],
                 anchor="w", justify="left", wraplength=640).pack(anchor="w")
        meta_parts = []
        if summary.get("uploader"):
            meta_parts.append(summary["uploader"])
        if summary.get("duration"):
            meta_parts.append(core.format_duration(summary["duration"]))
        if summary.get("id"):
            meta_parts.append(f"ID: {summary['id']}")
        tk.Label(body, text="  ·  ".join(meta_parts) or "已解析视频信息", bg=WHITE, fg=MUTED,
                 font=self.fonts["small"], anchor="w", justify="left",
                 wraplength=640).pack(anchor="w", pady=(6, 14))
        tk.Frame(body, bg=BORDER, height=1).pack(fill="x", pady=(0, 16))
        opts = FormatOptions(body, self, quality=self.config_model.get("quality"),
                             container=self.config_model.get("container"),
                             audio_format=self.config_model.get("audio_format"),
                             audio_quality=self.config_model.get("audio_quality"))
        opts.pack(fill="x")
        tk.Label(body, text="视频封装仅对视频生效；音频格式仅在选择“仅音频”时生效。清晰度不可用时会自动回退到最佳可用格式。",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], anchor="w",
                 justify="left", wraplength=640).pack(anchor="w", pady=(14, 0))

        def enqueue(start: bool):
            task = self._enqueue_single(summary, url, opts.values(), start=start)
            if task is not None:
                dlg._close()
                self._show_page("downloads")

        RoundButton(actions, "开始下载", lambda: enqueue(True), kind="primary",
                    font=self.fonts["button"]).pack(side="left")
        RoundButton(actions, "仅加入队列", lambda: enqueue(False), kind="secondary",
                    font=self.fonts["button"]).pack(side="left", padx=(10, 0))
        RoundButton(actions, "取消", dlg._close, kind="ghost", parent_bg=WHITE,
                    font=self.fonts["button"]).pack(side="right")

    def _show_playlist_dialog(self, summary: dict, url: str):
        entries = summary.get("entries") or []
        count = len(entries)
        dlg = self._open_modal("播放列表下载", 720, 610)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        title = summary.get("title") or "播放列表"
        tk.Label(body, text=title, bg=WHITE, fg=TEXT, font=self.fonts["h2"],
                 anchor="w", justify="left", wraplength=660).pack(anchor="w")
        meta_parts = ["播放列表", f"{count} 个视频"]
        if summary.get("uploader"):
            meta_parts.insert(0, summary["uploader"])
        tk.Label(body, text="  ·  ".join(meta_parts), bg=WHITE, fg=MUTED,
                 font=self.fonts["small"]).pack(anchor="w", pady=(6, 12))
        preview_wrap = tk.Frame(body, bg="#F8FAFC", highlightbackground=BORDER, highlightthickness=1)
        preview_wrap.pack(fill="x", pady=(0, 14))
        preview = tk.Text(preview_wrap, height=7, bg="#F8FAFC", fg=TEXT, relief="flat",
                          bd=0, font=self.fonts["small"], wrap="none", state="normal",
                          highlightthickness=0, padx=10, pady=8)
        preview.pack(side="left", fill="both", expand=True)
        for idx, entry in enumerate(entries[:8], 1):
            preview.insert("end", f"{idx:>2}.  {entry.get('title') or '未命名视频'}\n")
        if count > 8:
            preview.insert("end", f"    … 还有另外 {count - 8} 个视频\n")
        preview.configure(state="disabled")
        tk.Label(body, text="下载选项（应用到播放列表中的全部视频）", bg=WHITE, fg=TEXT,
                 font=self.fonts["body_bold"], anchor="w").pack(anchor="w", pady=(0, 8))
        opts = FormatOptions(body, self, quality=self.config_model.get("quality"),
                             container=self.config_model.get("container"),
                             audio_format=self.config_model.get("audio_format"),
                             audio_quality=self.config_model.get("audio_quality"))
        opts.pack(fill="x")
        tk.Label(body, text="注意：如果这个播放列表需要登录或更容易触发人机验证，建议先把并发设为 1，并保存登录会话。",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], anchor="w",
                 justify="left", wraplength=660).pack(anchor="w", pady=(12, 0))

        def confirm(start: bool):
            if count > 100:
                if not messagebox.askyesno(
                    "大型播放列表",
                    f"这个播放列表共有 {count} 个视频，将全部{'开始下载' if start else '加入队列'}。\n\n"
                    "任务较多时可能需要较长时间，也可能提高触发请求限制的概率。继续吗？",
                    parent=dlg):
                    return
            values = opts.values()
            dlg._close()
            added, skipped = self._enqueue_playlist(summary, values, start=start)
            self._show_page("downloads")
            if added:
                self._toast(f"已{'开始下载' if start else '加入队列'} {added} 个视频" + (f"，跳过 {skipped} 个重复项" if skipped else ""))
            elif skipped:
                self._message(messagebox.showinfo, "播放列表", "列表中的视频都已经在下载列表里了。")

        RoundButton(actions, f"{'开始下载' if False else ''}全部 {count} 个视频", lambda: confirm(True),
                    kind="primary", font=self.fonts["button"]).pack(side="left")
        RoundButton(actions, "仅加入队列", lambda: confirm(False), kind="secondary",
                    font=self.fonts["button"]).pack(side="left", padx=(10, 0))
        RoundButton(actions, "取消", dlg._close, kind="ghost", parent_bg=WHITE,
                    font=self.fonts["button"]).pack(side="right")

    def _show_batch_dialog(self, urls: list[str]):
        dlg = self._open_modal("批量下载", 720, 400)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        tk.Label(body, text=f"批量添加 {len(urls)} 个链接", bg=WHITE, fg=TEXT,
                 font=self.fonts["h2"]).pack(anchor="w")
        tk.Label(body, text="这些链接会使用同一组下载选项。若链接是播放列表且设置中开启了“下载整个播放列表”，会自动展开。",
                 bg=WHITE, fg=MUTED, font=self.fonts["small"], justify="left",
                 wraplength=660).pack(anchor="w", pady=(6, 14))
        opts = FormatOptions(body, self, quality=self.config_model.get("quality"),
                             container=self.config_model.get("container"),
                             audio_format=self.config_model.get("audio_format"),
                             audio_quality=self.config_model.get("audio_quality"))
        opts.pack(fill="x")
        tk.Label(body, text="提示：批量任务不会逐个弹出解析窗口，缺少标题的链接会在下载时自动解析。",
                 bg=WHITE, fg=SUBTLE, font=self.fonts["small"], anchor="w",
                 justify="left", wraplength=660).pack(anchor="w", pady=(14, 0))

        def go(start: bool):
            values = opts.values()
            dlg._close()
            self._start_batch_after_dialog(urls, values, start)

        RoundButton(actions, "开始下载", lambda: go(True), kind="primary",
                    font=self.fonts["button"]).pack(side="left")
        RoundButton(actions, "仅加入队列", lambda: go(False), kind="secondary",
                    font=self.fonts["button"]).pack(side="left", padx=(10, 0))
        RoundButton(actions, "取消", dlg._close, kind="ghost", parent_bg=WHITE,
                    font=self.fonts["button"]).pack(side="right")

    def _start_batch_after_dialog(self, urls: list[str], opts: dict, start: bool):
        if self.config_model.get("download_playlist") and any(core.looks_like_playlist(u) for u in urls):
            self._show_busy("正在解析播放列表…")

            def worker():
                items = []
                warnings = []
                for u in urls:
                    if core.looks_like_playlist(u):
                        try:
                            info = core.parse_url_info(u, self.config_model, playlist=True, flat=True)
                            summary = core.summarize_info(info)
                            if summary.get("is_playlist") and summary.get("entries"):
                                for e in summary["entries"]:
                                    items.append({
                                        "url": e.get("url") or "", "title": e.get("title") or "",
                                        "uploader": e.get("uploader") or "", "duration": e.get("duration") or 0,
                                        "id": e.get("id") or "", "playlist_title": summary.get("title") or "",
                                    })
                                continue
                        except Exception as exc:
                            warnings.append(core.friendly_error(str(exc), self.config_model))
                    items.append({
                        "url": u, "title": "", "uploader": "", "duration": 0,
                        "id": core.youtube_video_id(u), "playlist_title": "",
                    })
                self.events.put(("batch_ready", {
                    "items": items, "opts": opts, "start": start, "warnings": warnings,
                }))
            threading.Thread(target=worker, daemon=True, name="tf-batch").start()
            return
        self._enqueue_batch_items(
            [{"url": u, "title": "", "uploader": "", "duration": 0,
              "id": core.youtube_video_id(u), "playlist_title": ""} for u in urls],
            opts, start)

    def _enqueue_batch_items(self, items: list[dict], opts: dict, start: bool) -> tuple[int, int]:
        added = 0
        skipped = 0
        for item in items:
            url = item.get("url") or ""
            if not url:
                continue
            task = self.manager.add_task(
                url,
                title=item.get("title") or "",
                quality=opts.get("quality"),
                is_audio=bool(opts.get("is_audio")),
                audio_format=opts.get("audio_format"),
                container=opts.get("container"),
                uploader=item.get("uploader") or "",
                duration=item.get("duration") or 0,
                video_id=item.get("id") or core.youtube_video_id(url),
                start=start,
                playlist_title=item.get("playlist_title") or "",
            )
            if task is None:
                skipped += 1
            else:
                added += 1
        return added, skipped

    def _on_batch_ready(self, payload: dict):
        self._close_busy()
        self._modal_open = False
        items = payload.get("items") or []
        opts = payload.get("opts") or {}
        start = bool(payload.get("start"))
        warnings = payload.get("warnings") or []
        added, skipped = self._enqueue_batch_items(items, opts, start)
        self._show_page("downloads")
        if added:
            msg = f"已{'开始下载' if start else '加入队列'} {added} 个任务"
            if skipped:
                msg += f"，跳过 {skipped} 个重复项"
            if warnings:
                msg += f"；{len(warnings)} 个播放列表解析失败"
            self._toast(msg, hold=6)
        else:
            self._message(messagebox.showinfo, "批量下载", "没有可添加的新任务（可能都已在下载列表中）。")

    # ------------------------------------------------------------------
    # task actions / detail dialogs
    # ------------------------------------------------------------------
    def start_all(self):
        self.manager.start_all()
        self._toast("已开始全部等待中的任务")

    def pause_all(self):
        self.manager.pause_all()
        self._toast("已暂停全部任务")

    def show_task_details(self, tid: str):
        task = self.manager.get_task(tid)
        if not task:
            return
        details = []
        if task.error_raw:
            details.append(task.error_raw)
        if task.log_tail:
            details.append("\n--- 最近日志 ---\n" + "\n".join(task.log_tail[-30:]))
        text = "\n\n".join(details) or (task.error or "暂无详情")
        dlg = self._show_error_dialog(
            "任务详情", task.title or "未命名视频", details=text,
            message=task.error or ("下载失败：" + task.status_label()))
        _ = dlg

    # ------------------------------------------------------------------
    # settings actions
    # ------------------------------------------------------------------
    def _save_settings(self):
        try:
            download_dir = self.v_download_dir.get().strip()
            if not download_dir:
                raise ValueError("下载文件夹不能为空")
            Path(download_dir).mkdir(parents=True, exist_ok=True)
            concurrent = int(self.v_concurrent.get())
            if concurrent not in (1, 2, 3, 4):
                raise ValueError("同时下载数量必须在 1–4 之间")
            sleep = float(str(self.v_sleep.get()).replace(",", "."))
            if sleep < 0 or sleep > 60:
                raise ValueError("请求间隔必须在 0–60 秒之间")
            retries = int(self.v_retries.get())
            if retries < 0 or retries > 50:
                raise ValueError("重试次数必须在 0–50 之间")
            limit = int(self.v_limit.get())
            if limit < 0:
                raise ValueError("限速不能为负数")
            pot_url = self.v_pot_url.get().strip() or "http://127.0.0.1:4416"
            if not pot_url.startswith(("http://", "https://")):
                raise ValueError("PO 服务地址必须以 http:// 或 https:// 开头")
            quality = QUALITY_LABEL_TO_KEY.get(self.v_quality.get(), "1080")
            container = CONTAINER_LABEL_TO_KEY.get(self.v_container.get(), "mp4")
            audio_format = AUDIO_LABEL_TO_KEY.get(self.v_audio_format.get(), "mp3")
            audio_quality = BITRATE_LABEL_TO_KEY.get(self.v_audio_quality.get(), "192")
        except (ValueError, OSError) as exc:
            messagebox.showwarning("设置无效", f"请检查以下输入：\n{exc}", parent=self)
            return

        old = self.config_model.snapshot()
        new = {
            "download_dir": download_dir,
            "quality": quality,
            "container": container,
            "audio_format": audio_format,
            "audio_quality": audio_quality,
            "concurrent": concurrent,
            "sleep_interval": sleep,
            "retries": retries,
            "speed_limit_kb": limit,
            "subtitle_langs": self.v_sub_langs.get().strip(),
            "write_subtitles": bool(self.v_write_subs.get()),
            "auto_subtitles": bool(self.v_auto_subs.get()),
            "embed_subtitles": bool(self.v_embed_subs.get()),
            "write_thumbnail": bool(self.v_write_thumb.get()),
            "embed_thumbnail": bool(self.v_embed_thumb.get()),
            "write_metadata": bool(self.v_write_meta.get()),
            "download_playlist": bool(self.v_playlist.get()),
            "use_cookies": bool(self.v_use_cookies.get()),
            "auto_sync_cookies": bool(self.v_auto_sync.get()),
            "use_pot": bool(self.v_use_pot.get()),
            "use_js_runtimes": bool(self.v_use_js.get()),
            "pot_url": pot_url,
            "proxy": self.v_proxy.get().strip(),
            "clipboard_watch": bool(self.clipboard_var.get()),
        }
        self.config_model.update(new)
        self.manager.poke()

        pot_changed = (old.get("use_pot") != new["use_pot"]) or (str(old.get("pot_url")) != new["pot_url"])
        if pot_changed or not new["use_pot"]:
            if self.pot.proc is not None or self.pot.status in ("running", "starting"):
                self.pot.stop()
                self.pot.message = "已重新启动" if new["use_pot"] else "已禁用"
            if new["use_pot"]:
                self.pot.ensure_async()
        self._refresh_settings_status(full=True)
        self._last_sidebar_refresh = 0
        self._last_clip = self._clipboard_text() if self.clipboard_var.get() else ""
        self._update_notice(force=True)
        self._toast("设置已保存")

    def _set_login_busy(self, busy: bool, message: str = ""):
        for btn in (self.btn_open_browser, self.btn_save_session, self.btn_import_cookies):
            if hasattr(self, "btn_open_browser"):
                btn.set_enabled(not busy)
        if message and hasattr(self, "status_cookie_lbl"):
            self.status_cookie_lbl.configure(text=message, fg=WARN)

    def _open_login_browser(self):
        if self._login_action:
            return
        self._login_action = "open"
        self._set_login_busy(True, "正在打开登录浏览器…")

        def worker():
            try:
                port, _proc, msg = core.launch_login_browser(self.config_model)
            except Exception as exc:
                self.events.put(("login_browser_error", str(exc)))
            else:
                self.events.put(("login_browser_opened", {"port": port, "message": msg}))

        threading.Thread(target=worker, daemon=True, name="tf-login-open").start()

    def _on_login_browser_opened(self, payload: dict):
        self._login_action = None
        self._set_login_busy(False)
        self._refresh_settings_status(full=True)
        port = payload.get("port")
        message = payload.get("message") or "登录浏览器已打开"
        compat_note = ""
        if "兼容模式" in message:
            compat_note = (
                "\n注意：兼容模式关闭了浏览器沙盒保护，仅用于登录 YouTube。"
                "登录后请关闭这个浏览器窗口，不要用它访问其他网站。\n"
            )
        messagebox.showinfo(
            "登录浏览器",
            f"{message}（调试端口 {port}）。{compat_note}\n"
            "1. 在打开的浏览器中登录你的 YouTube 账号。\n"
            "2. 登录完成后回到 TubeFetch，点击「保存登录会话」。\n"
            "3. 保存成功后可以关闭该浏览器窗口。\n\n"
            "登录会话只保存在本机，不会上传。",
            parent=self,
        )

    def _on_login_browser_error(self, message: str):
        self._login_action = None
        self._set_login_busy(False)
        self._refresh_settings_status(full=True)
        messagebox.showerror("打开登录浏览器失败", message, parent=self)

    def _save_login_session(self):
        if self._login_action:
            return
        self._login_action = "export"
        self._set_login_busy(True, "正在导出登录会话…")

        def worker():
            ok, msg = core.ensure_session_export(self.config_model, force=True)
            self.events.put(("login_export_done", {"ok": ok, "message": msg}))

        threading.Thread(target=worker, daemon=True, name="tf-login-export").start()

    def _on_login_export_done(self, payload: dict):
        self._login_action = None
        self._set_login_busy(False)
        ok = bool(payload.get("ok"))
        message = payload.get("message") or ""
        self._refresh_settings_status(full=True)
        self._refresh_sidebar_status(force=True)
        self._update_notice(force=True)
        if ok:
            self.v_use_cookies.set(True)
            messagebox.showinfo("保存登录会话", message + "\n\n后续下载会自动使用这份登录会话。", parent=self)
        else:
            messagebox.showerror(
                "保存登录会话失败",
                message + "\n\n请确认已经点击「打开登录浏览器」并在浏览器中登录了 YouTube，然后再保存。",
                parent=self,
            )

    def _import_cookies(self):
        if self._login_action:
            return
        path = filedialog.askopenfilename(
            parent=self, title="选择 cookies.txt",
            filetypes=[("Netscape cookies.txt", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            info = core.copy_cookies_file(path, self.config_model.get("cookies_file") or (core.DATA_DIR / "cookies.txt"))
        except Exception as exc:
            messagebox.showerror("导入 Cookies 失败", str(exc), parent=self)
            return
        self.config_model.update({"use_cookies": True})
        self.v_use_cookies.set(True)
        self._last_status_refresh = 0
        self._refresh_settings_status(full=True)
        self._refresh_sidebar_status(force=True)
        self._update_notice(force=True)
        login_note = "检测到 LOGIN_INFO 登录令牌。" if info.get("has_login") else "未检测到 LOGIN_INFO 登录令牌，下载时仍可能触发人机验证。"
        messagebox.showinfo(
            "导入 Cookies 成功",
            f"已导入 {info.get('total', 0)} 个 Cookie，其中 YouTube/Google 相关 {info.get('youtube', 0)} 个。\n{login_note}",
            parent=self,
        )

    def _clear_cookies(self):
        if self._login_action:
            return
        if not messagebox.askyesno("清除 Cookies", "确定删除本机保存的 cookies.txt 吗？\n\n这不会退出登录浏览器中的账号。", parent=self):
            return
        path = Path(self.config_model.get("cookies_file") or (core.DATA_DIR / "cookies.txt"))
        try:
            if path.exists():
                path.unlink()
        except OSError as exc:
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self._refresh_settings_status(full=True)
        self._refresh_sidebar_status(force=True)
        self._update_notice(force=True)
        self._toast("已清除 Cookies")

    def _restart_pot(self):
        if not self.v_use_pot.get():
            messagebox.showinfo("PO Token 服务", "当前未勾选“启用 PO Token”。请先勾选并保存设置。", parent=self)
            return
        try:
            self.pot.stop()
        except Exception:
            pass
        self.pot.status = "starting"
        self.pot.message = "正在重新启动 PO Token 服务…"
        self.pot.ensure_async()
        self._last_settings_status_at = 0
        self._refresh_settings_status(full=True)
        self._refresh_sidebar_status(force=True)
        self._toast("正在重启 PO Token 服务")

    # ------------------------------------------------------------------
    # dialog infrastructure
    # ------------------------------------------------------------------
    def _center_window(self, win, width: int, height: int):
        try:
            self.update_idletasks()
            x = self.winfo_rootx() + max(0, (self.winfo_width() - width) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - height) // 2)
        except tk.TclError:
            x = (self.winfo_screenwidth() - width) // 2
            y = (self.winfo_screenheight() - height) // 2
        win.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

    def _open_modal(self, title: str, width: int, height: int, *, resizable: bool = False):
        if self._busy_dialog is not None:
            self._close_busy()
        if self._active_dialog is not None and self._active_dialog.winfo_exists():
            try:
                self._active_dialog.grab_release()
                self._active_dialog.destroy()
            except tk.TclError:
                pass
            self._active_dialog = None
        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title(f"TubeFetch · {title}")
        dlg.configure(bg=WHITE)
        self._apply_window_icon(dlg)
        dlg.transient(self)
        dlg.resizable(bool(resizable), bool(resizable))
        self._center_window(dlg, width, height)
        dlg.deiconify()
        dlg.update_idletasks()
        try:
            dlg.grab_set()
        except tk.TclError:
            pass
        dlg.focus_set()

        def close():
            if self._active_dialog is dlg:
                self._active_dialog = None
            self._modal_open = False
            try:
                dlg.grab_release()
            except tk.TclError:
                pass
            try:
                dlg.destroy()
            except tk.TclError:
                pass

        dlg._close = close  # type: ignore[attr-defined]
        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.bind("<Escape>", lambda _e: close())
        self._active_dialog = dlg
        self._modal_open = True
        return dlg

    def _show_busy(self, text: str = "请稍候…"):
        if self._busy_dialog is not None:
            self._close_busy()
        dlg = tk.Toplevel(self)
        dlg.withdraw()
        dlg.title("TubeFetch")
        dlg.configure(bg=WHITE)
        self._apply_window_icon(dlg)
        dlg.transient(self)
        dlg.resizable(False, False)
        frame = tk.Frame(dlg, bg=WHITE)
        frame.pack(fill="both", expand=True, padx=26, pady=22)
        tk.Label(frame, text=text, bg=WHITE, fg=TEXT, font=self.fonts["body"]).pack(anchor="w")
        bar = ttk.Progressbar(frame, mode="indeterminate", length=330)
        bar.pack(pady=(16, 0))
        self._center_window(dlg, 400, 130)
        dlg.deiconify()
        dlg.update_idletasks()
        try:
            dlg.grab_set()
        except tk.TclError:
            pass
        dlg.protocol("WM_DELETE_WINDOW", lambda: None)
        bar.start(12)
        self._busy_dialog = dlg
        self._busy_bar = bar
        self._modal_open = True

    def _close_busy(self):
        if self._busy_dialog is None:
            return
        dlg, bar = self._busy_dialog, self._busy_bar
        self._busy_dialog = None
        self._busy_bar = None
        try:
            if bar is not None:
                bar.stop()
            dlg.grab_release()
            dlg.destroy()
        except tk.TclError:
            pass

    def _show_error_dialog(self, title: str, message: str, *, details: str = "",
                           retry=None):
        dlg = self._open_modal(title, 700, 500, resizable=True)
        actions = tk.Frame(dlg, bg=WHITE)
        actions.pack(side="bottom", fill="x", padx=24, pady=(10, 18))
        body = tk.Frame(dlg, bg=WHITE)
        body.pack(fill="both", expand=True, padx=24, pady=(20, 0))
        tk.Label(body, text=message, bg=WHITE, fg=TEXT, font=self.fonts["body"],
                 anchor="w", justify="left", wraplength=640).pack(anchor="w")
        if details:
            tk.Label(body, text="技术详情", bg=WHITE, fg=MUTED,
                     font=self.fonts["small_bold"]).pack(anchor="w", pady=(14, 4))
            text_wrap = tk.Frame(body, bg="#F8FAFC", highlightbackground=BORDER, highlightthickness=1)
            text_wrap.pack(fill="both", expand=True)
            txt = tk.Text(text_wrap, bg="#F8FAFC", fg="#334155", relief="flat", bd=0,
                          wrap="word", state="normal", font=self.fonts["mono"],
                          padx=10, pady=8, highlightthickness=0)
            sb = ttk.Scrollbar(text_wrap, orient="vertical", command=txt.yview)
            txt.configure(yscrollcommand=sb.set)
            txt.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            txt.insert("1.0", details.strip())
            txt.configure(state="disabled")

        def do_retry():
            dlg._close()
            if retry is not None:
                self.after(40, retry)

        if retry is not None:
            RoundButton(actions, "重试", do_retry, kind="primary",
                        font=self.fonts["button"]).pack(side="left")
        RoundButton(actions, "关闭", dlg._close, kind="secondary",
                    font=self.fonts["button"]).pack(side="left" if retry is None else "right")
        return dlg

    def _startup_checks(self):
        if not core.YTDLP_AVAILABLE:
            self._show_error_dialog(
                "yt-dlp 运行时不可用",
                "TubeFetch 无法加载 yt-dlp，下载和解析功能暂时不可用。\n"
                "请确认 runtime\\pydeps 目录完整。",
                details=str(core._YTDLP_IMPORT_ERROR or ""))

    # ------------------------------------------------------------------
    # event pump
    # ------------------------------------------------------------------
    def _process_events(self):
        for _ in range(250):
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "task_added":
                pass
            elif kind == "task_updated":
                pass
            elif kind == "task_removed":
                if self.current_page == "completed":
                    self._rebuild_completed()
                if self._active_dialog is not None and getattr(self._active_dialog, "_task_dialog", None) == payload:
                    try:
                        self._active_dialog._close()
                    except Exception:
                        pass
            elif kind == "task_completed":
                task = self.manager.get_task(payload)
                title = (task.title if task else "视频")
                self._toast(f"下载完成：{title[:50]}", hold=6)
                if self.current_page == "completed":
                    self._rebuild_completed()
            elif kind == "tasks_bulk":
                pass
            elif kind == "history_cleared":
                if self.current_page == "completed":
                    self._rebuild_completed()
            elif kind == "parse_ok":
                self._on_parse_ok(payload)
            elif kind == "parse_error":
                self._on_parse_error(payload)
            elif kind == "batch_ready":
                self._on_batch_ready(payload)
            elif kind == "thumb_ready":
                tid = payload.get("task_id")
                path = payload.get("path") or ""
                if tid and path:
                    self.thumb_paths[tid] = path
                    card = self.cards.get(tid) or self.completed_cards.get(tid)
                    if card is not None:
                        card.refresh_thumb()
            elif kind == "login_browser_opened":
                self._on_login_browser_opened(payload)
            elif kind == "login_browser_error":
                self._on_login_browser_error(payload)
            elif kind == "login_export_done":
                self._on_login_export_done(payload)
            elif kind == "conv_done":
                self._on_conv_done(payload)

    def _on_conv_done(self, payload: dict):
        if self._conv_running:
            self._flush_conv_state()
        self._conv_running = False
        try:
            self.btn_conv_start.set_enabled(True)
            self.btn_conv_start.set_text("开始转换")
        except tk.TclError:
            pass
        if payload.get("ok"):
            path = payload.get("path") or ""
            self.conv_progress.set_progress(100, SUCCESS)
            self.conv_status_var.set(f"转换完成：{path}")
            self._toast(f"转换完成：{Path(path).name if path else ''}", hold=6)
        else:
            error = payload.get("error") or "转换失败"
            self.conv_progress.set_progress(100, DANGER)
            self.conv_status_var.set("转换失败，详情见下方日志")
            self._show_error_dialog("转换失败", "ffmpeg 转换失败，请查看下方日志或技术详情。",
                                    details=error)

    # ------------------------------------------------------------------
    # window close
    # ------------------------------------------------------------------
    def _on_close(self):
        active = self.manager.active_tasks()
        if active:
            downloading = any(t.status in ("downloading", "pausing") for t in active)
            msg = ("还有任务正在下载，确定退出吗？\n\n未完成的任务不会保留，下次需要重新添加。"
                   if downloading else "还有任务在等待队列中，确定退出吗？")
            if not messagebox.askyesno("退出 TubeFetch", msg, parent=self):
                return
        try:
            self.config_model.update({"clipboard_watch": bool(self.clipboard_var.get())})
        except Exception:
            pass
        try:
            self.manager.shutdown()
        except Exception:
            pass
        try:
            self.pot.stop()
        except Exception:
            pass
        self.destroy()


_SINGLE_INSTANCE_HANDLE = None


def _focus_existing_window() -> None:
    """Bring the already-running TubeFetch window to the foreground."""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        hwnd = user32.FindWindowW(None, "TubeFetch · 视频下载")
        if hwnd:
            user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    except Exception:
        pass


def _acquire_single_instance() -> bool:
    """Keep a Windows named mutex for the lifetime of the process."""
    global _SINGLE_INSTANCE_HANDLE
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        handle = kernel32.CreateMutexW(None, False, "Local\\TubeFetch_SingleInstance_v1")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        _SINGLE_INSTANCE_HANDLE = handle
        return True
    except Exception:
        return True


def main():
    if os.name == "nt":
        try:
            # The layout uses fixed pixel dimensions while Tk font sizes are in
            # points.  Staying DPI-unaware lets Windows scale the whole window
            # uniformly at 125%/150%/175%; with per-monitor awareness the fonts
            # grow but the sidebar and paddings do not, clipping the brand and
            # wrapping the sidebar status text.
            ctypes.windll.shcore.SetProcessDpiAwareness(0)  # type: ignore[attr-defined]
        except Exception:
            pass
    if not _acquire_single_instance():
        _focus_existing_window()
        return
    app = TubeFetchApp()
    app.mainloop()


if __name__ == "__main__":
    main()
