"""Tkinter desktop interface for Stock Lens."""

from __future__ import annotations

import json
import math
import queue
import re
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
import tkinter as tk
from tkinter import messagebox, scrolledtext
from tkinter import ttk

from core import service
from core.storage import Database

# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------
BG = "#0b1220"
PANEL = "#101b2d"
CARD = "#15233a"
BORDER = "#24344d"
TEXT = "#e6edf7"
MUTED = "#8fa3bf"
DIM = "#64748b"
ACCENT = "#4cc9f0"
GREEN = "#34d399"
RED = "#f87171"
AMBER = "#fbbf24"
PURPLE = "#a78bfa"
WHITE = "#f8fafc"

FONT = "Segoe UI"
F_BODY = (FONT, 10)
F_SMALL = (FONT, 9)
F_TINY = (FONT, 8)
F_BOLD = (FONT, 10, "bold")
F_TITLE = (FONT, 13, "bold")
F_BIG = (FONT, 24, "bold")
F_MONO = ("Consolas", 9)

DEFAULT_WATCHLIST = ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA", "SPY"]
INTERVALS = [1, 5, 15, 30, 60]
POOLED = "All watched (pooled)"
TICKER_RE = re.compile(r"[A-Z0-9.\-^]{1,10}")


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def fmt_price(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    if abs(v) >= 1:
        return f"${v:,.2f}"
    return f"${v:,.4f}"


def fmt_mcap(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if abs(v) >= div:
            return f"${v / div:,.2f}{unit}"
    return f"${v:,.0f}"


def fmt_num(v, digits: int = 2) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    return f"{v:,.{digits}f}"


def fmt_frac_pct(v, digits: int = 1) -> str:
    """Format a fraction (0.123) as a percent (12.3%)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    return f"{v * 100:.{digits}f}%"


def fmt_pct_number(v, digits: int = 2) -> str:
    """Format a number that is already a percent (0.32 -> 0.32%)."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    return f"{v:.{digits}f}%"


def fmt_signed_pct(v, digits: int = 1) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    return f"{v * 100:+.{digits}f}%"


def signal_display(signal: str) -> str:
    return {"UP": "▲ UP", "DOWN": "▼ DOWN", "NEUTRAL": "● NEUTRAL"}.get(signal, "—")


def signal_color(signal: str) -> str:
    return {"UP": GREEN, "DOWN": RED, "NEUTRAL": MUTED}.get(signal, MUTED)


def make_button(parent, text, command, bg=ACCENT, fg="#04121f", **kw):
    return tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground="#7dd3fc" if bg == ACCENT else "#1f3350",
        activeforeground=fg, relief="flat", bd=0, padx=14, pady=6,
        font=(FONT, 10, "bold"), cursor="hand2", highlightthickness=0, **kw
    )


def style_option(menu: tk.OptionMenu) -> tk.OptionMenu:
    menu.config(
        bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground="#04121f",
        relief="flat", bd=0, highlightthickness=1, highlightbackground=BORDER,
        highlightcolor=ACCENT, font=F_BODY, padx=10, pady=5, cursor="hand2",
        anchor="w", width=16,
    )
    menu["menu"].config(bg=CARD, fg=TEXT, activebackground=ACCENT, activeforeground="#04121f", font=F_BODY, bd=0)
    return menu


class SummaryCard(tk.Frame):
    def __init__(self, parent, title: str, accent: str = ACCENT):
        super().__init__(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        tk.Frame(self, bg=accent, height=3).pack(fill="x")
        tk.Label(self, text=title.upper(), bg=CARD, fg=MUTED, font=(FONT, 8, "bold")).pack(
            anchor="w", padx=14, pady=(9, 0)
        )
        self.value_lbl = tk.Label(self, text="—", bg=CARD, fg=TEXT, font=(FONT, 18, "bold"))
        self.value_lbl.pack(anchor="w", padx=14, pady=(2, 0))
        self.sub_lbl = tk.Label(
            self, text="", bg=CARD, fg=MUTED, font=F_TINY, anchor="w", justify="left", wraplength=260
        )
        self.sub_lbl.pack(anchor="w", padx=14, pady=(0, 9))

    def set(self, value: str, sub: str = "", color: str = TEXT):
        self.value_lbl.config(text=value, fg=color)
        self.sub_lbl.config(text=sub)


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------

class StockLensApp:
    def __init__(self, root: tk.Tk, db_path: Path, smoke: bool = False, force_demo: bool = False):
        self.root = root
        self.smoke = smoke
        self.db = Database(db_path)
        self.queue: queue.Queue = queue.Queue()
        self.busy = False
        self.watch: list[str] = []
        self.stats: dict = {}
        self.selected: str | None = None
        self.chart_data = None
        self.last_refresh = 0.0
        self._loading = False
        self._dash_reloading = False
        self._conv_state = (0.0, MUTED)
        self._conv_canvas = None

        self.demo_var = tk.BooleanVar(value=False)
        self.auto_var = tk.BooleanVar(value=True)
        self.interval_var = tk.StringVar(value="15 min")
        self.detail_var = tk.StringVar(value="")
        self.patterns_var = tk.StringVar(value=POOLED)

        self.root.title("Stock Lens — Watch, Record, Learn, Predict")
        self.root.geometry("1340x880")
        self.root.minsize(1160, 780)
        self.root.configure(bg=BG)
        if force_demo:
            self.db.set_setting("demo_mode", "1")

        self._setup_style()
        self._build_ui()
        self._load_initial()
        if not smoke:
            self.root.after(150, self._poll_queue)
            self.root.after(1200, self._tick)

    # ------------------------------------------------------------------ setup
    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Dark.Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
            rowheight=28, borderwidth=0, font=F_BODY, bordercolor=BORDER,
        )
        style.configure(
            "Dark.Treeview.Heading", background=CARD, foreground=MUTED, relief="flat",
            borderwidth=0, font=(FONT, 9, "bold"), padding=(8, 6),
        )
        style.map("Dark.Treeview.Heading", background=[("active", "#1c2f4a")], foreground=[("active", TEXT)])
        style.map("Dark.Treeview", background=[("selected", "#1f3a5f")], foreground=[("selected", WHITE)])
        style.configure(
            "Dark.Vertical.TScrollbar", background=CARD, troughcolor=PANEL, bordercolor=PANEL,
            arrowcolor=MUTED, darkcolor=CARD, lightcolor=CARD, relief="flat",
        )
        style.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT)

    def _build_ui(self):
        self._build_topbar()
        self._build_status_strip()
        self._build_tabbar()

        self.tabs: dict[str, tk.Frame] = {}
        self.tab_btns: dict[str, tk.Button] = {}
        builders = [
            ("Dashboard", self._build_dashboard),
            ("Stock Detail", self._build_detail),
            ("Patterns", self._build_patterns),
            ("Model", self._build_model),
            ("Activity Log", self._build_log),
        ]
        for name, builder in builders:
            btn = tk.Button(
                self.tab_bar, text=name, command=lambda n=name: self.show_tab(n),
                bg=BG, fg=MUTED, activebackground=BG, activeforeground=TEXT,
                relief="flat", bd=0, font=(FONT, 10, "bold"), padx=16, pady=9, cursor="hand2",
                highlightthickness=0,
            )
            btn.pack(side="left", padx=(0, 2))
            frame = tk.Frame(self.container, bg=BG)
            frame.grid(row=0, column=0, sticky="nsew")
            self.tabs[name] = frame
            self.tab_btns[name] = btn
            builder(frame)
        self.show_tab("Dashboard")

    def _build_topbar(self):
        bar = tk.Frame(self.root, bg=PANEL)
        bar.pack(fill="x")
        inner = tk.Frame(bar, bg=PANEL)
        inner.pack(fill="x", padx=18, pady=11)

        left = tk.Frame(inner, bg=PANEL)
        left.pack(side="left")
        tk.Label(left, text="STOCK LENS", bg=PANEL, fg=TEXT, font=(FONT, 17, "bold")).pack(anchor="w")
        tk.Label(
            left, text="Watch · Record · Learn · Predict   |   analysis only, no trading",
            bg=PANEL, fg=MUTED, font=F_SMALL,
        ).pack(anchor="w")

        right = tk.Frame(inner, bg=PANEL)
        right.pack(side="right")

        self.btn_refresh = make_button(right, "Refresh Data", self.start_refresh, bg=ACCENT, fg="#04121f")
        self.btn_refresh.pack(side="right", padx=(8, 0))
        self.btn_learn = make_button(right, "Learn & Predict", self.start_learn, bg=CARD, fg=TEXT)
        self.btn_learn.pack(side="right", padx=(8, 0))

        self.demo_chk = tk.Checkbutton(
            right, text="Demo data", variable=self.demo_var, command=self._on_demo_toggle,
            bg=PANEL, fg=AMBER, selectcolor=CARD, activebackground=PANEL,
            activeforeground=AMBER, font=F_SMALL, bd=0, highlightthickness=0, cursor="hand2",
        )
        self.demo_chk.pack(side="right", padx=(12, 0))

        self.interval_menu = tk.OptionMenu(
            right, self.interval_var, *[f"{m} min" for m in INTERVALS],
            command=lambda _=None: self._on_interval_change(),
        )
        style_option(self.interval_menu)
        self.interval_menu.config(width=6)
        self.interval_menu.pack(side="right", padx=(6, 0))
        tk.Label(right, text="Every", bg=PANEL, fg=MUTED, font=F_SMALL).pack(side="right")

        self.auto_chk = tk.Checkbutton(
            right, text="Auto-watch", variable=self.auto_var, command=self._on_auto_change,
            bg=PANEL, fg=TEXT, selectcolor=CARD, activebackground=PANEL,
            activeforeground=TEXT, font=F_SMALL, bd=0, highlightthickness=0, cursor="hand2",
        )
        self.auto_chk.pack(side="right", padx=(12, 0))

    def _build_status_strip(self):
        strip = tk.Frame(self.root, bg=BG)
        strip.pack(fill="x", padx=18, pady=(8, 0))
        self.status_lbl = tk.Label(strip, text="Ready", bg=BG, fg=MUTED, font=F_SMALL, anchor="w")
        self.status_lbl.pack(side="left")
        self.last_lbl = tk.Label(strip, text="", bg=BG, fg=DIM, font=F_SMALL)
        self.last_lbl.pack(side="right")
        self.mode_lbl = tk.Label(strip, text="", bg=BG, fg=MUTED, font=F_SMALL)
        self.mode_lbl.pack(side="right", padx=(0, 16))

    def _build_tabbar(self):
        self.tab_bar = tk.Frame(self.root, bg=BG)
        self.tab_bar.pack(fill="x", padx=18, pady=(8, 0))
        self.container = tk.Frame(self.root, bg=BG)
        self.container.pack(fill="both", expand=True)
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)

    # ------------------------------------------------------------------ dashboard tab
    def _make_scrolled_tree(self, parent, columns, widths, anchors=None, height=None, selectmode="browse"):
        frame = tk.Frame(parent, bg=PANEL)
        tree = ttk.Treeview(frame, columns=columns, show="headings", style="Dark.Treeview",
                            selectmode=selectmode, height=height or 12)
        for i, col in enumerate(columns):
            tree.heading(col, text=col, anchor="center")
            anchor = anchors[i] if anchors else "center"
            tree.column(col, width=widths[i], anchor=anchor, minwidth=44, stretch=True)
        sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview, style="Dark.Vertical.TScrollbar")
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("up", foreground=GREEN)
        tree.tag_configure("down", foreground=RED)
        tree.tag_configure("neutral", foreground=MUTED)
        return frame, tree

    def _build_dashboard(self, parent):
        parent.configure(bg=BG)

        cards = tk.Frame(parent, bg=BG)
        cards.pack(fill="x", padx=18, pady=(12, 8))
        for i in range(4):
            cards.grid_columnconfigure(i, weight=1, uniform="card")
        self.card_watch = SummaryCard(cards, "Watched stocks", ACCENT)
        self.card_signals = SummaryCard(cards, "Latest signals", GREEN)
        self.card_acc = SummaryCard(cards, "Validation accuracy", AMBER)
        self.card_hits = SummaryCard(cards, "Recorded call hit rate", PURPLE)
        for i, c in enumerate((self.card_watch, self.card_signals, self.card_acc, self.card_hits)):
            c.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 5, 0 if i == 3 else 5))

        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill="x", padx=18, pady=(6, 6))
        tk.Label(bar, text="Watchlist", bg=BG, fg=TEXT, font=F_TITLE).pack(side="left")
        tk.Label(
            bar, text="  select a stock to see its chart, prediction and history",
            bg=BG, fg=MUTED, font=F_TINY,
        ).pack(side="left", pady=(4, 0))

        btn_remove = make_button(bar, "Remove selected", self.remove_ticker, bg=CARD, fg=TEXT)
        btn_remove.pack(side="right")
        btn_add = make_button(bar, "Add", self.add_ticker, bg=ACCENT, fg="#04121f")
        btn_add.pack(side="right", padx=(6, 8))
        self.ticker_entry = tk.Entry(
            bar, width=12, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat",
            highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACCENT,
            font=(FONT, 10), justify="center",
        )
        self.ticker_entry.pack(side="right", ipady=5)
        self.ticker_entry.bind("<Return>", lambda e: self.add_ticker())

        cols = ("Ticker", "Last price", "Day %", "Signal", "P(up)", "Conviction",
                "Val. accuracy", "Vs baseline", "Model", "As of")
        widths = [90, 110, 90, 120, 90, 100, 110, 110, 100, 110]
        frame, tree = self._make_scrolled_tree(parent, cols, widths)
        frame.pack(fill="both", expand=True, padx=18, pady=(0, 16))
        self.dash_tree = tree
        tree.bind("<<TreeviewSelect>>", self._on_dash_select)
        tree.bind("<Double-1>", lambda e: self.show_tab("Stock Detail"))

    # ------------------------------------------------------------------ detail tab
    def _build_detail(self, parent):
        parent.configure(bg=BG)

        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(top, text="Stock:", bg=BG, fg=MUTED, font=F_SMALL).pack(side="left", padx=(0, 6))
        self.detail_menu = tk.OptionMenu(top, self.detail_var, "")
        style_option(self.detail_menu)
        self.detail_menu.pack(side="left")
        self.detail_title = tk.Label(top, text="", bg=BG, fg=TEXT, font=F_TITLE)
        self.detail_title.pack(side="left", padx=(14, 10))
        self.detail_meta = tk.Label(top, text="", bg=BG, fg=MUTED, font=F_TINY)
        self.detail_meta.pack(side="left", pady=(4, 0))
        self.detail_price = tk.Label(top, text="", bg=BG, fg=TEXT, font=(FONT, 13, "bold"))
        self.detail_price.pack(side="right")
        tk.Label(
            top, text="Inputs: price · volume · technicals · S&P 500 · VIX",
            bg=BG, fg=DIM, font=F_TINY,
        ).pack(side="right", padx=(0, 16), pady=(4, 0))

        body = tk.Frame(parent, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        body.grid_columnconfigure(0, weight=3, uniform="detail")
        body.grid_columnconfigure(1, weight=2, uniform="detail")
        body.grid_rowconfigure(0, weight=1)

        # ----- left: chart
        left = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        chart_head = tk.Frame(left, bg=PANEL)
        chart_head.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(chart_head, text="PRICE HISTORY", bg=PANEL, fg=MUTED, font=(FONT, 8, "bold")).pack(side="left")
        legend = tk.Frame(chart_head, bg=PANEL)
        legend.pack(side="right")
        for label, color in (("Close", TEXT), ("SMA20", ACCENT), ("SMA50", AMBER), ("SMA200", PURPLE), ("Volume", "#3f7a52")):
            tk.Label(legend, text=f"● {label}", bg=PANEL, fg=color, font=F_TINY).pack(side="left", padx=(8, 0))
        self.chart_sub = tk.Label(left, text="", bg=PANEL, fg=DIM, font=F_TINY, anchor="w")
        self.chart_sub.pack(fill="x", padx=12, pady=(2, 0))
        self.chart = tk.Canvas(left, bg=PANEL, highlightthickness=0)
        self.chart.pack(fill="both", expand=True, padx=8, pady=(2, 6))
        self.chart.bind("<Configure>", lambda e: self._draw_chart())

        # ----- right: prediction, context, history
        right = tk.Frame(body, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")

        pred_card = tk.Frame(right, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        pred_card.pack(fill="x")
        ph = tk.Frame(pred_card, bg=CARD)
        ph.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(ph, text="LATEST PREDICTION", bg=CARD, fg=MUTED, font=(FONT, 8, "bold")).pack(side="left")
        self.pred_asof_lbl = tk.Label(ph, text="", bg=CARD, fg=MUTED, font=F_TINY)
        self.pred_asof_lbl.pack(side="right")

        row = tk.Frame(pred_card, bg=CARD)
        row.pack(fill="x", padx=14, pady=(4, 0))
        self.pred_signal_lbl = tk.Label(row, text="—", bg=CARD, fg=TEXT, font=F_BIG)
        self.pred_signal_lbl.pack(side="left")
        self.pred_prob_lbl = tk.Label(row, text="—", bg=CARD, fg=TEXT, font=F_BIG)
        self.pred_prob_lbl.pack(side="right")
        tk.Label(row, text="P(up) ", bg=CARD, fg=MUTED, font=F_SMALL).pack(side="right", pady=(10, 0))

        self._conv_canvas = tk.Canvas(pred_card, bg=CARD, height=8, highlightthickness=0)
        self._conv_canvas.pack(fill="x", padx=14, pady=(6, 2))
        self._conv_canvas.bind("<Configure>", lambda e: self._draw_conv_bar())

        self.pred_conv_lbl = tk.Label(pred_card, text="", bg=CARD, fg=MUTED, font=F_TINY, anchor="w")
        self.pred_conv_lbl.pack(fill="x", padx=14, pady=(0, 4))
        self.pred_detail_lbl = tk.Label(
            pred_card, text="", bg=CARD, fg=TEXT, font=F_SMALL, anchor="w",
            justify="left", wraplength=430,
        )
        self.pred_detail_lbl.pack(fill="x", padx=14, pady=(2, 2))
        self.pred_note_lbl = tk.Label(
            pred_card, text="", bg=CARD, fg=DIM, font=F_TINY, anchor="w",
            justify="left", wraplength=430,
        )
        self.pred_note_lbl.pack(fill="x", padx=14, pady=(0, 10))

        # Company context
        ctx = tk.Frame(right, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        ctx.pack(fill="x", pady=(10, 0))
        tk.Label(
            ctx, text="COMPANY CONTEXT  (shown as background, not used in training)",
            bg=CARD, fg=MUTED, font=(FONT, 8, "bold"), anchor="w",
        ).pack(fill="x", padx=14, pady=(9, 4))
        grid = tk.Frame(ctx, bg=CARD)
        grid.pack(fill="x", padx=10, pady=(0, 10))
        for c in (1, 3):
            grid.grid_columnconfigure(c, weight=1)
        self.context_keys = [
            "Sector", "Industry", "Market cap", "P/E trailing", "P/E forward", "EPS (TTM)",
            "Dividend yield", "Beta", "Profit margin", "Return on equity", "52-week range",
        ]
        self.context_labels: dict[str, tk.Label] = {}
        for i, key in enumerate(self.context_keys):
            r, c = divmod(i, 2)
            tk.Label(grid, text=key, bg=CARD, fg=MUTED, font=F_TINY, anchor="w").grid(
                row=r, column=c * 2, sticky="w", padx=(4, 6), pady=1
            )
            val = tk.Label(grid, text="—", bg=CARD, fg=TEXT, font=F_TINY, anchor="w")
            val.grid(row=r, column=c * 2 + 1, sticky="w", padx=(0, 10), pady=1)
            self.context_labels[key] = val

        # Recent predictions
        rec = tk.Frame(right, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        rec.pack(fill="both", expand=True, pady=(10, 0))
        tk.Label(
            rec, text="RECORDED PREDICTIONS  (checked against the next session)",
            bg=PANEL, fg=MUTED, font=(FONT, 8, "bold"), anchor="w",
        ).pack(fill="x", padx=12, pady=(8, 2))
        rcols = ("As of", "Signal", "P(up)", "Price", "Outcome")
        rwidths = [88, 78, 54, 84, 150]
        rframe, rtree = self._make_scrolled_tree(rec, rcols, rwidths, height=5)
        rframe.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.recent_tree = rtree

    # ------------------------------------------------------------------ patterns tab
    def _build_patterns(self, parent):
        parent.configure(bg=BG)
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(bar, text="Pattern Finder", bg=BG, fg=TEXT, font=F_TITLE).pack(side="left")
        self.btn_rescan = make_button(bar, "Rescan Patterns", self.rescan_patterns, bg=CARD, fg=TEXT)
        self.btn_rescan.pack(side="right")
        self.pattern_menu = tk.OptionMenu(bar, self.patterns_var, POOLED)
        style_option(self.pattern_menu)
        self.pattern_menu.pack(side="right", padx=(6, 10))
        tk.Label(bar, text="Scan:", bg=BG, fg=MUTED, font=F_SMALL).pack(side="right")

        self.pattern_note = tk.Label(
            parent, text="", bg=BG, fg=MUTED, font=F_TINY, anchor="w", justify="left",
        )
        self.pattern_note.pack(fill="x", padx=18, pady=(0, 6))

        body = tk.Frame(parent, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        body.grid_columnconfigure(0, weight=3, uniform="pat")
        body.grid_columnconfigure(1, weight=2, uniform="pat")
        body.grid_rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        tk.Label(
            left, text="DISCOVERED PATTERNS  (sorted by strength; green = more up days after, red = more down days)",
            bg=PANEL, fg=MUTED, font=(FONT, 8, "bold"), anchor="w",
        ).pack(fill="x", padx=12, pady=(9, 4))
        pcols = ("Pattern", "Sample", "Up rate", "Baseline", "Edge", "Avg next day", "Last seen", "Active now")
        pwidths = [300, 66, 74, 74, 92, 94, 92, 86]
        pframe, ptree = self._make_scrolled_tree(left, pcols, pwidths, anchors=["w"] + ["center"] * 7)
        pframe.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.pattern_tree = ptree

        right = tk.Frame(body, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew")
        self.drivers_head = tk.Label(
            right, text="WHAT THE MODEL WATCHES", bg=PANEL, fg=MUTED, font=(FONT, 8, "bold"), anchor="w",
        )
        self.drivers_head.pack(fill="x", padx=12, pady=(9, 2))
        self.drivers_note = tk.Label(
            right, text="", bg=PANEL, fg=DIM, font=F_TINY, anchor="w", justify="left", wraplength=330,
        )
        self.drivers_note.pack(fill="x", padx=12, pady=(0, 4))
        dcols = ("Feature", "Effect", "Weight")
        dwidths = [170, 140, 70]
        dframe, dtree = self._make_scrolled_tree(right, dcols, dwidths, anchors=["w", "w", "center"], height=10)
        dframe.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.drivers_tree = dtree

    # ------------------------------------------------------------------ model tab
    def _build_model(self, parent):
        parent.configure(bg=BG)
        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(top, text="Model Performance", bg=BG, fg=TEXT, font=F_TITLE).pack(side="left")
        self.btn_reeval = make_button(top, "Re-evaluate & Predict All", self.start_learn, bg=CARD, fg=TEXT)
        self.btn_reeval.pack(side="right")
        tk.Label(
            top, text="  walk-forward validation (older days train, later days test) · no shuffling",
            bg=BG, fg=MUTED, font=F_TINY,
        ).pack(side="left", pady=(4, 0))

        panel = tk.Frame(parent, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        panel.pack(fill="x", padx=18, pady=(4, 10))
        mcols = ("Ticker", "Model", "Days", "Val. accuracy", "Baseline", "Change", "AUC",
                 "Precision", "Recall", "F1", "Log loss", "Trained at")
        mwidths = [76, 104, 60, 96, 82, 90, 64, 84, 72, 58, 76, 140]
        mframe, mtree = self._make_scrolled_tree(panel, mcols, mwidths, height=7)
        mframe.pack(fill="both", expand=True, padx=8, pady=8)
        self.model_tree = mtree
        mtree.bind("<<TreeviewSelect>>", self._on_model_select)

        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        bottom.grid_columnconfigure(0, weight=3, uniform="mdl")
        bottom.grid_columnconfigure(1, weight=2, uniform="mdl")
        bottom.grid_rowconfigure(0, weight=1)

        folds = tk.Frame(bottom, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        folds.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        self.folds_head = tk.Label(
            folds, text="WALK-FORWARD BLOCKS", bg=PANEL, fg=MUTED, font=(FONT, 8, "bold"), anchor="w",
        )
        self.folds_head.pack(fill="x", padx=12, pady=(9, 4))
        fcols = ("Fold", "Train days", "Test days", "Test period", "Accuracy", "Baseline", "AUC")
        fwidths = [56, 82, 78, 190, 84, 82, 64]
        fframe, ftree = self._make_scrolled_tree(folds, fcols, fwidths, height=6)
        fframe.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.folds_tree = ftree

        notes = tk.Frame(bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        notes.grid(row=0, column=1, sticky="nsew")
        tk.Label(notes, text="HOW THIS IS EVALUATED", bg=CARD, fg=MUTED, font=(FONT, 8, "bold"), anchor="w").pack(
            fill="x", padx=14, pady=(10, 4)
        )
        note_text = (
            "• Time order only: the model trains on older days and is tested on later days.\n"
            "• 4 walk-forward blocks, 1-day gap. Each block trains on the past, tests on the next block, then rolls forward.\n"
            "• Baseline = always predict the direction that was more common in the training data.\n"
            "• AUC 0.50 = random ranking. AUC 0.55 is a small edge. Low scores are normal for daily stock direction.\n"
            "• Two models compete: Logistic Regression (simple, stable) and Gradient Boosting (finds curves). "
            "Logistic wins unless boosting is clearly better on AUC.\n"
            "• After validation, the winner trains on all usable history to predict the next session.\n"
            "• Features use only data known at that day's close. Company fundamentals are background only, "
            "because today's values are not historical.\n\n"
            "Not investment advice."
        )
        tk.Label(
            notes, text=note_text, bg=CARD, fg=TEXT, font=F_SMALL, anchor="nw", justify="left", wraplength=380,
        ).pack(fill="both", expand=True, padx=14, pady=(0, 10))

    # ------------------------------------------------------------------ log tab
    def _build_log(self, parent):
        parent.configure(bg=BG)
        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x", padx=18, pady=(12, 6))
        tk.Label(top, text="Activity Log", bg=BG, fg=TEXT, font=F_TITLE).pack(side="left")
        make_button(top, "Clear log", self._clear_log, bg=CARD, fg=TEXT).pack(side="right")
        self.log_text = scrolledtext.ScrolledText(
            parent, bg="#08101d", fg=TEXT, insertbackground=TEXT, relief="flat",
            font=F_MONO, wrap="word", highlightthickness=1, highlightbackground=BORDER,
            padx=12, pady=10, state="disabled",
        )
        self.log_text.pack(fill="both", expand=True, padx=18, pady=(0, 16))

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # ------------------------------------------------------------------ tabs
    def show_tab(self, name: str):
        self.tabs[name].tkraise()
        for n, btn in self.tab_btns.items():
            if n == name:
                btn.config(bg="#182a44", fg=TEXT)
            else:
                btn.config(bg=BG, fg=MUTED)

    # ------------------------------------------------------------------ startup
    def _load_initial(self):
        self._loading = True
        demo = self.db.get_setting("demo_mode", "0") == "1"
        self.demo_var.set(demo)
        self.auto_var.set(self.db.get_setting("auto_watch", "1") == "1")
        mins = self.db.get_setting("interval_min", "15")
        self.interval_var.set(f"{mins} min")
        last = self.db.get_setting("last_refresh")
        if last:
            try:
                self.last_refresh = datetime.fromisoformat(last).timestamp()
            except Exception:
                self.last_refresh = 0.0
        self._loading = False

        self.watch = self.db.list_watchlist()
        if not self.watch:
            for t in DEFAULT_WATCHLIST:
                self.db.add_ticker(t)
            self.watch = self.db.list_watchlist()

        self._update_mode_labels()
        self._update_last_refresh_label()
        self.selected = self.watch[0] if self.watch else None
        self._reload_all()
        if self.db.get_setting("has_data", "0") != "1" and not self.smoke:
            self.root.after(400, self.start_refresh)

    def _update_mode_labels(self):
        if self.demo_var.get():
            self.mode_lbl.config(text="DEMO DATA — simulated prices", fg=AMBER)
        else:
            self.mode_lbl.config(text="Live data: Yahoo Finance", fg=MUTED)

    def _update_last_refresh_label(self):
        if self.last_refresh:
            self.last_lbl.config(text=f"Last refresh: {datetime.fromtimestamp(self.last_refresh).strftime('%Y-%m-%d %H:%M:%S')}")
        else:
            self.last_lbl.config(text="No refresh yet")

    def _interval_minutes(self) -> int:
        try:
            return int(str(self.interval_var.get()).split()[0])
        except Exception:
            return 15

    # ------------------------------------------------------------------ option menus
    def _rebuild_menu(self, menu: tk.OptionMenu, values: list[str], on_pick, current: str):
        menu["menu"].delete(0, "end")
        for v in values:
            menu["menu"].add_command(label=v, command=lambda val=v: on_pick(val))
        if current not in values:
            current = values[0] if values else ""

    def _rebuild_detail_menu(self):
        if not self.watch:
            self.detail_var.set("")
            return
        self._rebuild_menu(self.detail_menu, self.watch, self._pick_detail, self.selected or self.watch[0])
        self.detail_var.set(self.selected or self.watch[0])

    def _rebuild_pattern_menu(self):
        current = self.patterns_var.get()
        values = [POOLED] + self.watch
        self._rebuild_menu(self.pattern_menu, values, self._pick_patterns, current)
        self.patterns_var.set(current if current in values else POOLED)

    def _pick_detail(self, value: str):
        self.selected = value
        self.detail_var.set(value)
        self._dash_reloading = True
        try:
            if self.dash_tree.exists(value):
                self.dash_tree.selection_set(value)
        finally:
            self._dash_reloading = False
        self.refresh_detail()
        self._refresh_drivers_table()

    def _pick_patterns(self, value: str):
        self.patterns_var.set(value)
        self.refresh_patterns_view()

    # ------------------------------------------------------------------ reload all views
    def _reload_all(self):
        self.stats = self.db.get_all_model_stats()
        if self.selected not in self.watch:
            self.selected = self.watch[0] if self.watch else None
        self._rebuild_detail_menu()
        self._rebuild_pattern_menu()
        self.refresh_dashboard()
        if self.selected:
            self.refresh_detail()
        else:
            self._clear_detail()
        self.refresh_patterns_view()
        self.refresh_model_view()

    def refresh_dashboard(self):
        tree = self.dash_tree
        self._dash_reloading = True
        try:
            tree.delete(*tree.get_children())
            up = down = neutral = 0
            accs = []
            for t in self.watch:
                prices = self.db.get_prices(t)
                pred = self.db.get_latest_prediction(t)
                stats = self.stats.get(t) or {}
                if prices.empty:
                    tree.insert("", "end", iid=t, values=(t, "—", "—", "—", "—", "—", "—", "—", "—", "—"))
                    continue
                last = float(prices["close"].iloc[-1])
                prev = float(prices["close"].iloc[-2]) if len(prices) > 1 else last
                day_chg = last / prev - 1.0 if prev else 0.0

                if pred:
                    sig = pred.get("signal") or "NEUTRAL"
                    prob_s = fmt_frac_pct(pred.get("prob_up"))
                    conv_s = f"{(pred.get('conviction') or 0) * 100:.0f}%"
                    asof = pred.get("as_of_date") or "—"
                    if sig == "UP":
                        up += 1
                    elif sig == "DOWN":
                        down += 1
                    else:
                        neutral += 1
                else:
                    sig, prob_s, conv_s, asof = "—", "—", "—", "—"

                m = stats.get("metrics") or {}
                acc, base = m.get("accuracy"), m.get("baseline_accuracy")
                if isinstance(acc, (int, float)):
                    acc_s = fmt_frac_pct(acc)
                    base_s = fmt_frac_pct(base)
                    accs.append((acc, base if isinstance(base, (int, float)) else acc))
                    vs_s = f"{(acc - base) * 100:+.1f} pts" if isinstance(base, (int, float)) else "—"
                else:
                    acc_s, base_s, vs_s = "—", "—", "—"

                model_name = stats.get("model_name") or (pred or {}).get("model_name") or "—"
                model_s = "Logistic" if model_name == "Logistic Regression" else ("Boosting" if model_name == "Gradient Boosting" else model_name)

                tree.insert("", "end", iid=t, values=(
                    t, fmt_price(last), fmt_signed_pct(day_chg), signal_display(sig),
                    prob_s, conv_s, acc_s, vs_s, model_s, asof,
                ))
            if self.selected and tree.exists(self.selected):
                tree.selection_set(self.selected)
        finally:
            self._dash_reloading = False

        total = len(self.watch)
        self.card_watch.set(str(total), "stocks on your watchlist")
        if up + down + neutral:
            self.card_signals.set(
                f"{up} UP · {down} DOWN",
                f"{neutral} neutral (probability between 45% and 55%)",
            )
        else:
            self.card_signals.set("—", "No predictions yet")
        if accs:
            mean_acc = sum(a for a, _ in accs) / len(accs)
            mean_base = sum(b for _, b in accs) / len(accs)
            self.card_acc.set(
                f"{mean_acc * 100:.1f}%",
                f"avg walk-forward validation accuracy · baseline {mean_base * 100:.1f}% · {len(accs)} stock(s)",
            )
        else:
            self.card_acc.set("—", "No learned models yet")
        resolved, calls, hits = self.db.prediction_hit_stats()
        if calls > 0:
            self.card_hits.set(
                f"{hits}/{calls}  ({hits / calls * 100:.0f}%)",
                f"recorded directional calls that were right · {resolved} predictions resolved so far",
            )
        else:
            self.card_hits.set("—", "No directional calls resolved yet. Calls resolve after the next session closes.")

    # ------------------------------------------------------------------ detail
    def _clear_detail(self):
        self.chart_data = None
        self.detail_title.config(text="No stock selected")
        self.detail_meta.config(text="")
        self.detail_price.config(text="")
        self._update_prediction_card(None, None)
        for lbl in self.context_labels.values():
            lbl.config(text="—")
        self.recent_tree.delete(*self.recent_tree.get_children())
        self._draw_chart()

    def refresh_detail(self):
        t = self.selected
        if not t:
            self._clear_detail()
            return
        self.detail_var.set(t)
        prices = self.db.get_prices(t)
        stats = self.stats.get(t)
        pred = self.db.get_latest_prediction(t)
        fund, _ = self.db.get_fundamentals(t)
        fund = fund or {}

        name = fund.get("name") or t
        self.detail_title.config(text=f"{t} — {name}")
        meta = [fund.get("sector") or "", fund.get("industry") or ""]
        if prices is not None and not prices.empty:
            meta.append(f"{len(prices)} days recorded")
        self.detail_meta.config(text="  ·  ".join(m for m in meta if m))

        if prices is not None and not prices.empty:
            last = float(prices["close"].iloc[-1])
            prev = float(prices["close"].iloc[-2]) if len(prices) > 1 else last
            chg = last / prev - 1.0 if prev else 0.0
            color = GREEN if chg > 0 else (RED if chg < 0 else MUTED)
            self.detail_price.config(text=f"{fmt_price(last)}  {fmt_signed_pct(chg)}", fg=color)
            full = prices.sort_index().copy()
            full["sma20"] = full["close"].rolling(20).mean()
            full["sma50"] = full["close"].rolling(50).mean()
            full["sma200"] = full["close"].rolling(200).mean()
            hist = full.tail(160)
            self.chart_data = {"hist": hist, "ticker": t, "pred": pred}
            self.chart_sub.config(
                text=f"Last {len(hist)} trading days · {hist.index[0].strftime('%Y-%m-%d')} to {hist.index[-1].strftime('%Y-%m-%d')} · lower panel: volume"
            )
        else:
            self.chart_data = None
            self.detail_price.config(text="", fg=TEXT)
            self.chart_sub.config(text="No price data recorded yet")
        self._draw_chart()

        self._update_prediction_card(stats, pred)
        self._update_context(fund, prices)
        self._update_recent(t)

    def _update_prediction_card(self, stats, pred):
        if pred:
            sig = pred.get("signal") or "NEUTRAL"
            prob = pred.get("prob_up") or 0.0
            color = signal_color(sig)
            self.pred_signal_lbl.config(text=signal_display(sig), fg=color)
            self.pred_prob_lbl.config(text=f"{prob * 100:.1f}%", fg=TEXT)
            self.pred_asof_lbl.config(text=f"as of {pred.get('as_of_date', '—')} close · next session")
            conv = float(pred.get("conviction") or 0.0)
            self._conv_state = (conv, color)
            self._draw_conv_bar()
            self.pred_conv_lbl.config(
                text=f"Conviction {conv * 100:.0f}%   ·   Neutral when P(up) is between 45% and 55%"
            )
            m = pred.get("metrics") or {}
            stats = stats or {}
            lines = []
            if isinstance(m.get("accuracy"), (int, float)):
                change = m.get("accuracy_change")
                change_s = f" ({change * 100:+.1f} pts vs baseline)" if isinstance(change, (int, float)) else ""
                lines.append(
                    f"Model: {pred.get('model_name') or '—'}  ·  Validation accuracy {m['accuracy'] * 100:.1f}% "
                    f"vs baseline {fmt_frac_pct(m.get('baseline_accuracy'))}{change_s}"
                )
                auc_s = f"{m['auc']:.3f}" if isinstance(m.get("auc"), (int, float)) else "—"
                arrow = "▲" if sig == "UP" else ("▼" if sig == "DOWN" else "●")
                lines.append(f"AUC {auc_s}  ·  learned from {stats.get('rows', '—')} days of history ({stats.get('history_start', '—')} onward)")
                lines.append(f"Signal: {signal_display(sig)} for the next session (next close vs latest close)")
            else:
                lines.append("Model metrics unavailable for this prediction.")
            self.pred_detail_lbl.config(text="\n".join(lines))
            self.pred_note_lbl.config(
                text=f"Latest close {fmt_price(pred.get('price'))}. A statistical estimate, not advice."
            )
        else:
            self.pred_signal_lbl.config(text="—", fg=MUTED)
            self.pred_prob_lbl.config(text="—", fg=TEXT)
            self.pred_asof_lbl.config(text="no prediction yet")
            self._conv_state = (0.0, MUTED)
            self._draw_conv_bar()
            self.pred_conv_lbl.config(text="Conviction —")
            self.pred_detail_lbl.config(
                text="No prediction yet. Click Refresh Data to watch, record, learn and predict."
            )
            self.pred_note_lbl.config(text="")

    def _draw_conv_bar(self):
        canvas = self._conv_canvas
        if canvas is None:
            return
        canvas.delete("all")
        w = max(canvas.winfo_width(), 60)
        h = 8
        conv, color = self._conv_state
        canvas.create_rectangle(0, 0, w, h, fill="#22324a", outline="")
        fill_w = int(w * max(0.0, min(1.0, conv)))
        if fill_w > 0:
            canvas.create_rectangle(0, 0, fill_w, h, fill=color, outline="")

    def _update_context(self, fund: dict, prices):
        high52 = fund.get("fiftyTwoWeekHigh")
        low52 = fund.get("fiftyTwoWeekLow")
        if (high52 is None or low52 is None) and prices is not None and not prices.empty:
            tail = prices["close"].tail(252)
            high52 = float(tail.max())
            low52 = float(tail.min())
        values = {
            "Sector": fund.get("sector") or "—",
            "Industry": fund.get("industry") or "—",
            "Market cap": fmt_mcap(fund.get("marketCap")),
            "P/E trailing": fmt_num(fund.get("trailingPE")),
            "P/E forward": fmt_num(fund.get("forwardPE")),
            "EPS (TTM)": fmt_num(fund.get("trailingEps")),
            "Dividend yield": fmt_pct_number(fund.get("dividendYield")),
            "Beta": fmt_num(fund.get("beta")),
            "Profit margin": fmt_frac_pct(fund.get("profitMargins")),
            "Return on equity": fmt_frac_pct(fund.get("returnOnEquity")),
            "52-week range": (
                f"{fmt_price(low52)} – {fmt_price(high52)}"
                if low52 is not None and high52 is not None else "—"
            ),
        }
        for key, lbl in self.context_labels.items():
            lbl.config(text=values.get(key, "—"))

    def _update_recent(self, ticker: str):
        tree = self.recent_tree
        tree.delete(*tree.get_children())
        for p in self.db.get_predictions(ticker, 10):
            prob_s = fmt_frac_pct(p.get("prob_up"))
            price_s = fmt_price(p.get("price"))
            if p.get("actual_direction"):
                ret = p.get("actual_return") or 0.0
                if p.get("correct") is None:
                    outcome = f"neutral · {p['actual_direction']} {ret * 100:+.2f}%"
                    tag = "neutral"
                elif p["correct"] == 1:
                    outcome = f"right · {p['actual_direction']} {ret * 100:+.2f}%"
                    tag = "up"
                else:
                    outcome = f"wrong · {p['actual_direction']} {ret * 100:+.2f}%"
                    tag = "down"
            else:
                outcome = "pending (next session)"
                tag = "neutral"
            tree.insert("", "end", values=(
                p.get("as_of_date", "—"), signal_display(p.get("signal")), prob_s, price_s, outcome,
            ), tags=(tag,))

    # ------------------------------------------------------------------ chart
    def _draw_chart(self):
        canvas = self.chart
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 60 or h < 60:
            return
        canvas.delete("all")
        state = self.chart_data
        if not state:
            canvas.create_text(
                w / 2, h / 2, text="No price history yet.\nClick 'Refresh Data' to watch this stock.",
                fill=MUTED, font=F_BODY, justify="center",
            )
            return
        hist = state["hist"]
        n = len(hist)
        if n < 2:
            return

        left, right_m = 10, 60
        top, bottom_pad, vol_gap = 10, 22, 10
        usable_h = h - top - bottom_pad - vol_gap
        vol_h = max(30, int(usable_h * 0.16))
        price_bottom = h - bottom_pad - vol_h - vol_gap
        plot_w = w - left - right_m
        plot_h = price_bottom - top
        if plot_w < 40 or plot_h < 30:
            return

        cols = [c for c in ("close", "sma20", "sma50", "sma200") if c in hist.columns]
        vals = hist[cols].to_numpy(dtype=float).ravel()
        vals = vals[np.isfinite(vals)]
        if vals.size == 0:
            return
        pmin, pmax = float(vals.min()), float(vals.max())
        if pmax <= pmin:
            pmax = pmin + 1.0
        pad = (pmax - pmin) * 0.05
        pmin -= pad
        pmax += pad

        def X(i):
            return left + (i / (n - 1)) * plot_w

        def Y(p):
            return top + (pmax - p) / (pmax - pmin) * plot_h

        # grid + price axis
        for g in range(5):
            p = pmin + (pmax - pmin) * g / 4.0
            y = Y(p)
            canvas.create_line(left, y, left + plot_w, y, fill="#1b2a42")
            label = f"{p:,.2f}" if p < 1000 else f"{p:,.0f}"
            canvas.create_text(left + plot_w + 6, y, text=label, anchor="w", fill=MUTED, font=F_TINY)

        # volume panel
        vol_top = h - bottom_pad - vol_h
        vmax = float(hist["volume"].max()) if "volume" in hist.columns else 0.0
        if not np.isfinite(vmax) or vmax <= 0:
            vmax = 1.0
        bw = max(1.0, plot_w / n * 0.65)
        opens = hist["open"] if "open" in hist.columns else hist["close"]
        for i in range(n):
            v = float(hist["volume"].iloc[i]) if "volume" in hist.columns else 0.0
            if not np.isfinite(v) or v <= 0:
                continue
            bar_h = max(1.0, (v / vmax) * (vol_h - 2))
            color = "#14532d" if hist["close"].iloc[i] >= opens.iloc[i] else "#7f1d1d"
            x = X(i)
            canvas.create_rectangle(x - bw / 2, vol_top + vol_h - bar_h, x + bw / 2, vol_top + vol_h,
                                    fill=color, outline="")

        # date labels
        tick_idx = sorted(set([0, n // 3, 2 * n // 3, n - 1]))
        for i in tick_idx:
            d = hist.index[i]
            canvas.create_text(X(i), h - 5, text=d.strftime("%b %d '%y"), fill=MUTED, font=F_TINY, anchor="s")

        # price lines
        for col, color, width in (("sma200", PURPLE, 1), ("sma50", AMBER, 1), ("sma20", ACCENT, 1), ("close", TEXT, 2)):
            if col not in hist.columns:
                continue
            ys = hist[col].to_numpy(dtype=float)
            pts = []
            for i in range(n):
                if np.isfinite(ys[i]):
                    pts.extend([X(i), Y(float(ys[i]))])
            if len(pts) >= 4:
                canvas.create_line(*pts, fill=color, width=width)

        # last close marker
        last_close = float(hist["close"].iloc[-1])
        lx, ly = X(n - 1), Y(last_close)
        canvas.create_oval(lx - 3, ly - 3, lx + 3, ly + 3, fill=TEXT, outline="")


    # ------------------------------------------------------------------ patterns
    def refresh_patterns_view(self):
        if not hasattr(self, "pattern_tree"):
            return
        sel = self.patterns_var.get()
        tree = self.pattern_tree
        tree.delete(*tree.get_children())
        if sel == POOLED:
            recs = self._pooled_patterns()
            if recs:
                total_n = sum(r["n"] for r in recs)
                self.pattern_note.config(
                    text=f"Pooled across all watched stocks · rates are historical tendencies · "
                         f"* = small sample (under 30) · many rules were tested, so treat edges as clues, not guarantees."
                )
            else:
                self.pattern_note.config(text="No pattern scans yet. Click Refresh Data, or press Rescan Patterns.")
        else:
            d = self.db.get_patterns(sel) or {}
            recs = d.get("patterns", [])
            base = d.get("baseline")
            if base is not None:
                scanned = str(d.get("scanned_at", ""))[:16].replace("T", " ")
                self.pattern_note.config(
                    text=f"{sel} · {d.get('rows', 0)} days ({d.get('start', '—')} to {d.get('end', '—')}) · "
                         f"normal up rate {base * 100:.1f}% · scanned {scanned} · "
                         f"* = small sample (under 30) · past tendencies are not guarantees."
                )
            else:
                self.pattern_note.config(text=f"No pattern scan yet for {sel}. Press Rescan Patterns.")

        for r in recs[:28]:
            star = "*" if r["n"] < 30 else ""
            row = (
                r["name"],
                f"{r['n']}{star}",
                f"{r['up_rate'] * 100:.1f}%",
                f"{r['baseline'] * 100:.1f}%",
                f"{r['edge'] * 100:+.1f} pts",
                f"{r['avg_next_ret'] * 100:+.2f}%",
                r["last_seen"],
                "● NOW" if r["active"] else "—",
            )
            tag = "up" if r["edge"] > 0 else "down"
            tree.insert("", "end", values=row, tags=(tag,))
        self._refresh_drivers_table()

    def _pooled_patterns(self) -> list[dict]:
        allp = self.db.get_all_patterns()
        pool: dict = {}
        for ticker in self.watch:
            d = allp.get(ticker)
            if not d:
                continue
            for r in d.get("patterns", []):
                key = (r["name"], r.get("kind", "single"))
                if key not in pool:
                    pool[key] = {
                        "name": r["name"], "kind": key[1], "n": 0, "up": 0,
                        "base_sum": 0.0, "ret_sum": 0.0, "last_seen": r["last_seen"], "active": False,
                    }
                p = pool[key]
                p["n"] += r["n"]
                p["up"] += r["up"]
                p["base_sum"] += r["baseline"] * r["n"]
                p["ret_sum"] += r["avg_next_ret"] * r["n"]
                p["last_seen"] = max(p["last_seen"], r["last_seen"])
                p["active"] = p["active"] or bool(r["active"])
        recs = []
        for p in pool.values():
            if p["n"] <= 0:
                continue
            up_rate = p["up"] / p["n"]
            baseline = p["base_sum"] / p["n"]
            edge = up_rate - baseline
            se = math.sqrt(max(baseline * (1.0 - baseline), 1e-6) / p["n"])
            z = edge / se if se > 0 else 0.0
            recs.append({
                "name": p["name"], "kind": p["kind"], "n": p["n"],
                "up_rate": up_rate, "baseline": baseline, "edge": edge,
                "avg_next_ret": p["ret_sum"] / p["n"], "last_seen": p["last_seen"],
                "active": p["active"], "z": z,
            })
        recs.sort(key=lambda r: abs(r["z"]) if r["kind"] == "single" else abs(r["z"]) * 0.6, reverse=True)
        return recs

    def _refresh_drivers_table(self):
        tree = self.drivers_tree
        tree.delete(*tree.get_children())
        t = self.selected
        stats = self.stats.get(t) if t else None
        if not stats:
            self.drivers_head.config(text="WHAT THE MODEL WATCHES")
            self.drivers_note.config(
                text="No learned model for the selected stock yet. Drivers appear after learning."
            )
            return
        model_name = stats.get("model_name") or ""
        pretty = "Logistic Regression" if model_name == "Logistic Regression" else ("Gradient Boosting" if model_name == "Gradient Boosting" else model_name)
        self.drivers_head.config(text=f"WHAT THE MODEL WATCHES — {t} ({pretty})")
        self.drivers_note.config(
            text="Features with the most influence on the prediction. Weight is a relative share of influence."
        )
        for d in stats.get("drivers", []):
            tree.insert("", "end", values=(
                d.get("label", d.get("feature", "")),
                d.get("direction", "—"),
                f"{d.get('importance', 0):.1f}%",
            ))

    def rescan_patterns(self):
        if self.busy:
            self.set_status("Busy — wait for the current job to finish.")
            return
        if self.db.get_setting("has_data", "0") != "1":
            messagebox.showinfo("No data yet", "Click Refresh Data first.")
            return
        sel = self.patterns_var.get()
        tickers = list(self.watch) if sel == POOLED else [sel]
        try:
            result = service.rescan_patterns(self.db, tickers)
        except Exception as exc:
            messagebox.showerror("Pattern scan failed", str(exc))
            return
        self.log("Patterns rescanned for: " + (", ".join(result["done"]) or "none"))
        for err in result.get("errors", []):
            self.log("Pattern scan skipped - " + err)
        self.refresh_patterns_view()

    # ------------------------------------------------------------------ model tab
    def refresh_model_view(self):
        tree = self.model_tree
        tree.delete(*tree.get_children())
        any_row = False
        for t in self.watch:
            s = self.stats.get(t)
            if not s:
                tree.insert("", "end", iid=t, values=(t, "—", "—", "—", "—", "—", "—", "—", "—", "—", "—", "—"))
                continue
            m = s.get("metrics") or {}
            model_name = s.get("model_name") or "—"
            model_s = "Logistic" if model_name == "Logistic Regression" else ("Boosting" if model_name == "Gradient Boosting" else model_name)
            change = m.get("accuracy_change")
            row = (
                t, model_s, str(s.get("rows", "—")),
                fmt_frac_pct(m.get("accuracy")), fmt_frac_pct(m.get("baseline_accuracy")),
                f"{change * 100:+.1f} pts" if isinstance(change, (int, float)) else "—",
                f"{m['auc']:.3f}" if isinstance(m.get("auc"), (int, float)) else "—",
                fmt_frac_pct(m.get("precision")), fmt_frac_pct(m.get("recall")),
                f"{m['f1']:.2f}" if isinstance(m.get("f1"), (int, float)) else "—",
                f"{m['log_loss']:.3f}" if isinstance(m.get("log_loss"), (int, float)) else "—",
                str(s.get("trained_at", "—"))[:16].replace("T", " "),
            )
            tree.insert("", "end", iid=t, values=row)
            any_row = True
        if any_row:
            pick = self.selected if (self.selected and tree.exists(self.selected)) else tree.get_children()[0]
            tree.selection_set(pick)
            self._fill_folds(pick)
        else:
            self.folds_tree.delete(*self.folds_tree.get_children())
            self.folds_head.config(text="WALK-FORWARD BLOCKS")

    def _on_model_select(self, _event=None):
        sel = self.model_tree.selection()
        if sel:
            self._fill_folds(sel[0])

    def _fill_folds(self, ticker: str):
        tree = self.folds_tree
        tree.delete(*tree.get_children())
        stats = self.stats.get(ticker)
        if not stats:
            self.folds_head.config(text="WALK-FORWARD BLOCKS")
            return
        model_name = stats.get("model_name") or ""
        pretty = "Logistic Regression" if model_name == "Logistic Regression" else ("Gradient Boosting" if model_name == "Gradient Boosting" else model_name)
        self.folds_head.config(text=f"WALK-FORWARD BLOCKS — {ticker} ({pretty})")
        for f in stats.get("folds", []):
            tree.insert("", "end", values=(
                str(f.get("fold", "")),
                str(f.get("train_days", "")),
                str(f.get("test_days", "")),
                f"{f.get('test_start', '')} → {f.get('test_end', '')}",
                fmt_frac_pct(f.get("accuracy")),
                fmt_frac_pct(f.get("baseline_accuracy")),
                f"{f['auc']:.3f}" if isinstance(f.get("auc"), (int, float)) else "—",
            ))

    # ------------------------------------------------------------------ actions
    def add_ticker(self):
        raw = self.ticker_entry.get().strip().upper()
        if not raw:
            return
        if not TICKER_RE.fullmatch(raw):
            messagebox.showwarning("Invalid ticker", "Use letters, numbers, or . - ^ only (for example AAPL or BRK-B).")
            return
        if raw in self.watch:
            self.log(f"{raw} is already on the watchlist.")
            self.ticker_entry.delete(0, "end")
            return
        self.db.add_ticker(raw)
        self.ticker_entry.delete(0, "end")
        self.watch = self.db.list_watchlist()
        self.selected = raw
        self.log(f"Added {raw} to the watchlist")
        self._reload_all()
        if not self.busy:
            self.start_refresh()
        else:
            self.log(f"{raw} will be fetched on the next refresh (a job is running now).")

    def remove_ticker(self):
        sel = self.dash_tree.selection()
        if not sel:
            messagebox.showinfo("Remove stock", "Select a stock in the watchlist table first.")
            return
        t = sel[0]
        if not messagebox.askyesno(
            "Remove stock",
            f"Remove {t} from the watchlist?\n\nRecorded data for {t} stays in the local database.",
        ):
            return
        self.db.remove_ticker(t)
        self.watch = self.db.list_watchlist()
        self.log(f"Removed {t} from the watchlist")
        if self.selected == t:
            self.selected = self.watch[0] if self.watch else None
        self._reload_all()

    def _on_dash_select(self, _event=None):
        if self._dash_reloading:
            return
        sel = self.dash_tree.selection()
        if not sel:
            return
        t = sel[0]
        if t != self.selected:
            self.selected = t
            self.detail_var.set(t)
            self.refresh_detail()
            self._refresh_drivers_table()

    # ------------------------------------------------------------------ tasks
    def _set_busy_ui(self, busy: bool):
        state = "disabled" if busy else "normal"
        for name in ("btn_refresh", "btn_learn", "btn_rescan", "btn_reeval"):
            btn = getattr(self, name, None)
            if btn is not None:
                btn.config(state=state)
        self.root.config(cursor="watch" if busy else "")

    def set_status(self, text: str):
        self.status_lbl.config(text=text)

    def log(self, message: str):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        try:
            print(line, flush=True)
        except Exception:
            pass
        if hasattr(self, "log_text"):
            try:
                self.log_text.configure(state="normal")
                self.log_text.insert("end", line + "\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
            except Exception:
                pass

    def _start_task(self, title: str, fn):
        if self.busy:
            self.set_status("Busy — wait for the current job to finish.")
            return False
        self.busy = True
        self._set_busy_ui(True)
        self.log(f"{title} started")
        self.set_status(f"{title}...")

        def worker():
            try:
                result = fn()
                self.queue.put(("done", {"title": title, "result": result}))
            except Exception as exc:
                self.queue.put(("error", {"title": title, "message": str(exc)}))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def start_refresh(self):
        if self.busy:
            self.set_status("Busy — wait for the current job to finish.")
            return
        watch = list(self.watch)
        if not watch:
            messagebox.showinfo("Watchlist empty", "Add a stock ticker first.")
            return
        demo = bool(self.demo_var.get())

        def task():
            return service.refresh_all(
                self.db, demo, watch, log=lambda m: self.queue.put(("log", m))
            )

        self._start_task("Refresh data & learn", task)

    def start_learn(self):
        if self.busy:
            self.set_status("Busy — wait for the current job to finish.")
            return
        if self.db.get_setting("has_data", "0") != "1":
            messagebox.showinfo("No data yet", "Click Refresh Data first to download and record market data.")
            return
        watch = list(self.watch)
        if not watch:
            messagebox.showinfo("Watchlist empty", "Add a stock ticker first.")
            return

        def task():
            return service.learn_all(self.db, watch, log=lambda m: self.queue.put(("log", m)))

        self._start_task("Learn & predict", task)

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "status":
                    self.set_status(payload)
                elif kind == "done":
                    self._on_task_done(payload)
                elif kind == "error":
                    self._on_task_error(payload)
                elif kind == "smoke":
                    pass
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _on_task_done(self, payload: dict):
        self.busy = False
        self._set_busy_ui(False)
        res = payload.get("result") or {}
        title = payload.get("title", "Task")
        self.last_refresh = time.time()
        self.db.set_setting("last_refresh", datetime.now().isoformat(timespec="seconds"))
        self._update_last_refresh_label()
        if "fetched" in res:
            summary = f"{res.get('fetched', 0)} stock(s) updated, {res.get('learned', 0)} learned"
        elif "learned" in res:
            summary = f"{res.get('learned', 0)} stock(s) learned"
        else:
            summary = "done"
        self.log(f"{title} finished: {summary}")
        self.set_status(f"Ready · {title} finished at {datetime.now().strftime('%H:%M:%S')}")
        self._reload_all()

    def _on_task_error(self, payload: dict):
        self.busy = False
        self._set_busy_ui(False)
        title = payload.get("title", "Task")
        message = payload.get("message", "Unknown error")
        self.log(f"{title} failed: {message}")
        self.set_status("Ready · last job failed — see Activity Log")
        messagebox.showerror(f"{title} failed", message)

    # ------------------------------------------------------------------ topbar events
    def _on_auto_change(self):
        if self._loading:
            return
        self.db.set_setting("auto_watch", "1" if self.auto_var.get() else "0")
        self.log("Auto-watch " + ("enabled" if self.auto_var.get() else "disabled"))

    def _on_interval_change(self):
        if self._loading:
            return
        mins = self._interval_minutes()
        self.db.set_setting("interval_min", str(mins))
        self.log(f"Auto-watch interval set to {mins} minute(s)")

    def _on_demo_toggle(self):
        if self._loading:
            return
        if self.busy:
            self.demo_var.set(not self.demo_var.get())
            self.set_status("Busy — wait for the current job before changing data mode.")
            return
        demo = bool(self.demo_var.get())
        self.db.set_setting("demo_mode", "1" if demo else "0")
        self.db.reset_market_data()
        self.stats = {}
        self.selected = None
        self.last_refresh = 0.0
        self.log(
            "Data mode changed to "
            + ("DEMO (simulated prices). " if demo else "LIVE (Yahoo Finance). ")
            + "Stored prices and predictions were cleared."
        )
        self._update_mode_labels()
        self._update_last_refresh_label()
        self._reload_all()
        self.start_refresh()

    def _tick(self):
        try:
            if (not self.busy) and self.auto_var.get() and self.watch:
                mins = self._interval_minutes()
                if time.time() - self.last_refresh >= mins * 60:
                    self.last_refresh = time.time()
                    self.log(f"Auto-watch: refreshing (every {mins} minute(s))")
                    self.start_refresh()
        finally:
            self.root.after(10000, self._tick)

    # ------------------------------------------------------------------ smoke test
    def run_smoke(self):
        """Synchronous end-to-end check (no mainloop). Prints one JSON summary line."""
        ok = False
        try:
            self.root.update_idletasks()
            self.root.update()
            self.set_status("Smoke test running...")
            demo = bool(self.demo_var.get())
            self.log("SMOKE: synchronous refresh beginning")
            res = service.refresh_all(
                self.db, demo, list(self.watch), log=lambda m: self.log("SMOKE " + m)
            )
            self.last_refresh = time.time()
            self.db.set_setting("last_refresh", datetime.now().isoformat(timespec="seconds"))
            self._reload_all()
            self.show_tab("Stock Detail")
            self.root.update_idletasks()
            self.root.update()
            self._draw_chart()
            self.root.update_idletasks()
            self.root.update()

            # Exercise tab views and option changes
            self.show_tab("Patterns")
            self._pick_patterns(POOLED)
            self.root.update()
            self.show_tab("Model")
            if self.watch and self.model_tree.exists(self.watch[0]):
                self.model_tree.selection_set(self.watch[0])
                self._fill_folds(self.watch[0])
            self.root.update()
            self.show_tab("Activity Log")
            self.root.update()
            self.show_tab("Stock Detail")
            self._pick_detail(self.watch[-1])
            self.root.update()
            self._pick_detail(self.watch[0])
            self.root.update()

            checks = {
                "dashboard_rows": len(self.dash_tree.get_children()),
                "watchlist_size": len(self.watch),
                "chart_items": len(self.chart.find_all()),
                "pattern_rows_pooled": len(self.pattern_tree.get_children()),
                "model_rows": len(self.model_tree.get_children()),
                "recent_rows": len(self.recent_tree.get_children()),
                "driver_rows": len(self.drivers_tree.get_children()),
                "fold_rows": len(self.folds_tree.get_children()),
            }
            tickers_info = {}
            for t in self.watch:
                s = self.stats.get(t) or {}
                pred = self.db.get_latest_prediction(t) or {}
                pats = (self.db.get_patterns(t) or {}).get("patterns", [])
                tickers_info[t] = {
                    "signal": pred.get("signal"),
                    "prob_up": round(pred.get("prob_up") or 0, 4),
                    "as_of": pred.get("as_of_date"),
                    "model": s.get("model_name"),
                    "val_accuracy": round((s.get("metrics") or {}).get("accuracy") or 0, 4),
                    "baseline_accuracy": round((s.get("metrics") or {}).get("baseline_accuracy") or 0, 4),
                    "auc": round((s.get("metrics") or {}).get("auc") or 0, 4),
                    "patterns": len(pats),
                    "price": pred.get("price"),
                }
            resolved, calls, hits = self.db.prediction_hit_stats()
            summary = {
                "demo": demo,
                "refresh": {"fetched": res.get("fetched"), "learned": res.get("learned"), "errors": res.get("errors")},
                "checks": checks,
                "tickers": tickers_info,
                "resolved_predictions": resolved,
                "directional_calls": calls,
                "hits": hits,
                "charts": {"width": self.chart.winfo_width(), "height": self.chart.winfo_height()},
            }
            problems = []
            if checks["dashboard_rows"] != len(self.watch):
                problems.append("dashboard row count mismatch")
            if checks["chart_items"] < 10:
                problems.append("chart did not draw")
            if checks["pattern_rows_pooled"] < 1:
                problems.append("no pooled patterns shown")
            if checks["model_rows"] != len(self.watch):
                problems.append("model rows mismatch")
            if res.get("learned", 0) < 1:
                problems.append("nothing learned")
            ok = not problems
            print("SMOKE_RESULT " + json.dumps({"ok": ok, "problems": problems, "summary": summary}), flush=True)
        except Exception as exc:
            traceback.print_exc()
            print("SMOKE_RESULT " + json.dumps({"ok": False, "problems": [f"{type(exc).__name__}: {exc}"]}), flush=True)
        finally:
            try:
                self.root.destroy()
            except Exception:
                pass
        if not ok:
            raise SystemExit(1)
