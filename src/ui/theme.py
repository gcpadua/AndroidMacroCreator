"""Modern dark ttk theme and cross-platform UI helpers for Linux & Windows."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk


COLORS = {
    "bg": "#11141C",
    "surface": "#1A1F2C",
    "surface_alt": "#22293A",
    "surface_hover": "#2B344A",
    "border": "#303950",
    "text": "#EDF2F7",
    "text_muted": "#94A3B8",
    "text_dim": "#64748B",
    "primary": "#4F8BFF",
    "primary_hover": "#6BA0FF",
    "success": "#22C55E",
    "success_hover": "#34D399",
    "warning": "#F59E0B",
    "warning_hover": "#FBBF24",
    "danger": "#EF4444",
    "danger_hover": "#F87171",
    "canvas_bg": "#0B0D13",
    "roi": "#38BDF8",
    "tap": "#F43F5E",
    "next_tap": "#F59E0B",
    "last_tap": "#22C55E",
}

FONT_FAMILY = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
MONO_FAMILY = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"

FONTS = {
    "title": (FONT_FAMILY, 16, "bold"),
    "heading": (FONT_FAMILY, 12, "bold"),
    "subheading": (FONT_FAMILY, 10, "bold"),
    "body": (FONT_FAMILY, 10),
    "small": (FONT_FAMILY, 9),
    "tiny": (FONT_FAMILY, 8),
    "mono": (MONO_FAMILY, 9),
    "mono_bold": (MONO_FAMILY, 9, "bold"),
}


def apply_dark_theme(root: tk.Tk) -> ttk.Style:
    """Configure a consistent dark ttk theme across Linux and Windows."""
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    root.configure(bg=COLORS["bg"])
    root.option_add("*Font", FONTS["body"])
    root.option_add("*TCombobox*Listbox.background", COLORS["surface_alt"])
    root.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", COLORS["primary"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")

    style.configure(
        ".",
        background=COLORS["bg"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        darkcolor=COLORS["surface"],
        lightcolor=COLORS["surface_alt"],
        troughcolor=COLORS["surface"],
        focuscolor=COLORS["primary"],
        font=FONTS["body"],
    )

    # Frames
    style.configure("TFrame", background=COLORS["bg"])
    style.configure("Surface.TFrame", background=COLORS["surface"])
    style.configure("Card.TFrame", background=COLORS["surface"], relief="flat")
    style.configure("CardAlt.TFrame", background=COLORS["surface_alt"], relief="flat")

    # LabelFrames
    style.configure(
        "TLabelframe",
        background=COLORS["surface"],
        foreground=COLORS["text_muted"],
        bordercolor=COLORS["border"],
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background=COLORS["surface"],
        foreground=COLORS["text_muted"],
        font=FONTS["subheading"],
    )

    # Labels
    style.configure("TLabel", background=COLORS["bg"], foreground=COLORS["text"])
    style.configure("Surface.TLabel", background=COLORS["surface"], foreground=COLORS["text"])
    style.configure("CardAlt.TLabel", background=COLORS["surface_alt"], foreground=COLORS["text"])
    style.configure("Muted.TLabel", background=COLORS["bg"], foreground=COLORS["text_muted"], font=FONTS["small"])
    style.configure("SurfaceMuted.TLabel", background=COLORS["surface"], foreground=COLORS["text_muted"], font=FONTS["small"])
    style.configure("Heading.TLabel", background=COLORS["surface"], foreground=COLORS["text"], font=FONTS["heading"])
    style.configure("Subheading.TLabel", background=COLORS["surface"], foreground=COLORS["text"], font=FONTS["subheading"])

    # Buttons
    style.configure(
        "TButton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        padding=(10, 6),
        relief="flat",
        font=FONTS["body"],
    )
    style.map(
        "TButton",
        background=[("disabled", COLORS["surface"]), ("active", COLORS["surface_hover"])],
        foreground=[("disabled", COLORS["text_dim"])],
    )

    for name, bg_key, hover_key in [
        ("Primary.TButton", "primary", "primary_hover"),
        ("Success.TButton", "success", "success_hover"),
        ("Warning.TButton", "warning", "warning_hover"),
        ("Danger.TButton", "danger", "danger_hover"),
    ]:
        fg = "#0B0D13" if bg_key in ("success", "warning") else "#FFFFFF"
        style.configure(
            name,
            background=COLORS[bg_key],
            foreground=fg,
            bordercolor=COLORS[bg_key],
            padding=(12, 7),
            font=FONTS["subheading"],
        )
        style.map(
            name,
            background=[("disabled", COLORS["surface_alt"]), ("active", COLORS[hover_key])],
            foreground=[("disabled", COLORS["text_dim"])],
        )

    style.configure(
        "Small.TButton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        padding=(7, 4),
        font=FONTS["small"],
    )
    style.map(
        "Small.TButton",
        background=[("disabled", COLORS["surface"]), ("active", COLORS["surface_hover"])],
        foreground=[("disabled", COLORS["text_dim"])],
    )

    style.configure(
        "SmallDanger.TButton",
        background=COLORS["danger"],
        foreground="#FFFFFF",
        bordercolor=COLORS["danger"],
        padding=(4, 4),
        font=FONTS["subheading"],
    )
    style.map(
        "SmallDanger.TButton",
        background=[("disabled", COLORS["surface"]), ("active", COLORS["danger_hover"])],
        foreground=[("disabled", COLORS["text_dim"])],
    )

    # Notebook (Main 2-tab bar)
    style.configure(
        "TNotebook",
        background=COLORS["bg"],
        borderwidth=0,
        tabmargins=(6, 6, 6, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=COLORS["surface"],
        foreground=COLORS["text_muted"],
        padding=(18, 9),
        font=FONTS["subheading"],
        borderwidth=0,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", COLORS["primary"]), ("active", COLORS["surface_hover"])],
        foreground=[("selected", "#FFFFFF"), ("active", COLORS["text"])],
    )

    # Inputs
    for widget_style in ("TEntry", "TSpinbox", "TCombobox"):
        style.configure(
            widget_style,
            fieldbackground=COLORS["surface_alt"],
            background=COLORS["surface_alt"],
            foreground=COLORS["text"],
            insertcolor=COLORS["text"],
            bordercolor=COLORS["border"],
            arrowcolor=COLORS["text"],
            padding=4,
        )
        style.map(
            widget_style,
            fieldbackground=[("disabled", COLORS["surface"])],
            foreground=[("disabled", COLORS["text_dim"])],
        )

    # Checkbutton / Radiobutton
    for btn_style in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            btn_style,
            background=COLORS["surface"],
            foreground=COLORS["text"],
            indicatorcolor=COLORS["surface_alt"],
            font=FONTS["body"],
        )
        style.map(
            btn_style,
            background=[("active", COLORS["surface"])],
            indicatorcolor=[("selected", COLORS["primary"])],
        )

    style.configure(
        "CardAlt.TRadiobutton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        indicatorcolor=COLORS["bg"],
        font=FONTS["body"],
    )
    style.map(
        "CardAlt.TRadiobutton",
        background=[("active", COLORS["surface_alt"])],
        indicatorcolor=[("selected", COLORS["primary"])],
    )

    style.configure(
        "CardAlt.TCheckbutton",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        indicatorcolor=COLORS["bg"],
        font=FONTS["small"],
    )
    style.map(
        "CardAlt.TCheckbutton",
        background=[("active", COLORS["surface_alt"])],
        indicatorcolor=[("selected", COLORS["primary"])],
    )

    # Treeview
    style.configure(
        "Treeview",
        background=COLORS["surface_alt"],
        foreground=COLORS["text"],
        fieldbackground=COLORS["surface_alt"],
        bordercolor=COLORS["border"],
        rowheight=26,
        font=FONTS["small"],
    )
    style.configure(
        "Treeview.Heading",
        background=COLORS["surface"],
        foreground=COLORS["text_muted"],
        bordercolor=COLORS["border"],
        font=FONTS["subheading"],
        relief="flat",
        padding=(6, 5),
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["primary"])],
        foreground=[("selected", "#FFFFFF")],
    )

    # Progressbar & Scale
    style.configure(
        "Horizontal.TProgressbar",
        background=COLORS["primary"],
        troughcolor=COLORS["surface_alt"],
        bordercolor=COLORS["border"],
        thickness=8,
    )
    style.configure(
        "Success.Horizontal.TProgressbar",
        background=COLORS["success"],
        troughcolor=COLORS["surface_alt"],
        bordercolor=COLORS["border"],
        thickness=8,
    )
    style.configure(
        "Horizontal.TScale",
        background=COLORS["surface"],
        troughcolor=COLORS["surface_alt"],
    )

    # Scrollbar
    style.configure(
        "Vertical.TScrollbar",
        background=COLORS["surface_alt"],
        troughcolor=COLORS["surface"],
        bordercolor=COLORS["surface"],
        arrowcolor=COLORS["text_muted"],
    )

    return style


def bind_mousewheel(widget: tk.Widget, scrollable: tk.Canvas) -> None:
    """Bind cross-platform vertical mouse wheel scrolling (Linux X11/Wayland & Windows)."""

    def _on_mousewheel(event: tk.Event) -> None:
        if getattr(event, "num", None) == 4:
            scrollable.yview_scroll(-3, "units")
        elif getattr(event, "num", None) == 5:
            scrollable.yview_scroll(3, "units")
        elif getattr(event, "delta", 0):
            step = -1 if event.delta > 0 else 1
            scrollable.yview_scroll(step * 3, "units")

    def _bind(_event: tk.Event) -> None:
        scrollable.bind_all("<MouseWheel>", _on_mousewheel)
        scrollable.bind_all("<Button-4>", _on_mousewheel)
        scrollable.bind_all("<Button-5>", _on_mousewheel)

    def _unbind(_event: tk.Event) -> None:
        scrollable.unbind_all("<MouseWheel>")
        scrollable.unbind_all("<Button-4>")
        scrollable.unbind_all("<Button-5>")

    widget.bind("<Enter>", _bind)
    widget.bind("<Leave>", _unbind)
