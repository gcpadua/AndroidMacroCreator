"""Waiting-for-device screen with live ADB status and step-by-step USB debugging guide."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable, List, Optional

from src.adb.client import DeviceInfo
from src.ui.theme import COLORS, FONTS, bind_mousewheel


SETUP_STEPS = [
    (
        "1. Enable Developer Options",
        "On your Android phone, open Settings -> About phone (or Software information) and tap "
        "'Build number' 7 times until you see 'You are now a developer!'.",
    ),
    (
        "2. Turn On USB Debugging",
        "Open Settings -> System -> Developer options (or Additional settings -> Developer options) "
        "and enable 'USB debugging'.\n"
        "Tip (Xiaomi / MIUI / HyperOS / OPPO): Also enable 'USB debugging (Security settings)' "
        "or 'Disable permission monitoring' so ADB can inject taps into games.",
    ),
    (
        "3. Connect Your Phone via USB",
        "Connect your phone to this computer with a data-capable USB cable. "
        "If Android asks how to use the USB connection, choose 'File Transfer (MTP)'.",
    ),
    (
        "4. Accept the Authorization Prompt",
        "Unlock your phone screen. When the 'Allow USB debugging?' dialog pops up, "
        "check 'Always allow from this computer' and tap 'Allow'.",
    ),
    (
        "5. Computer Setup (Linux & Windows)",
        "Windows: Install Android Platform Tools (adb.exe) and your phone manufacturer's USB driver "
        "(or Google USB Driver) if the device is not listed.\n"
        "Linux: Install 'android-tools' (e.g., sudo apt install adb / sudo pacman -S android-tools) "
        "and ensure your user has USB udev permissions.",
    ),
]


class ConnectionView(tk.Frame):
    """Displayed automatically while no authorized ADB device is connected."""

    def __init__(
        self,
        parent: tk.Misc,
        on_check_now: Callable[[], None],
        on_restart_adb: Callable[[], None],
        on_select_adb_path: Callable[[str], None],
    ) -> None:
        super().__init__(parent, bg=COLORS["bg"])
        self._on_check_now = on_check_now
        self._on_restart_adb = on_restart_adb
        self._on_select_adb_path = on_select_adb_path
        self._dot_phase = 0

        # Scrollable centered wrapper so smaller screens still read comfortably
        self._canvas = tk.Canvas(self, bg=COLORS["bg"], highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._inner = tk.Frame(self._canvas, bg=COLORS["bg"], padx=28, pady=24)
        self._window_id = self._canvas.create_window((0, 0), window=self._inner, anchor="n")

        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        bind_mousewheel(self._inner, self._canvas)

        container = tk.Frame(self._inner, bg=COLORS["bg"])
        container.pack(fill=tk.X, expand=True)

        # Header
        tk.Label(
            container,
            text="Android Macro Creator",
            bg=COLORS["bg"],
            fg=COLORS["text"],
            font=FONTS["title"],
        ).pack(anchor="w")
        tk.Label(
            container,
            text="Connect your Android device via ADB to start creating and running game farming macros.",
            bg=COLORS["bg"],
            fg=COLORS["text_muted"],
            font=FONTS["body"],
        ).pack(anchor="w", pady=(2, 16))

        # Status Card
        self._status_card = tk.Frame(
            container,
            bg=COLORS["surface"],
            highlightbackground=COLORS["primary"],
            highlightthickness=2,
            padx=18,
            pady=14,
        )
        self._status_card.pack(fill=tk.X, pady=(0, 18))

        top_row = tk.Frame(self._status_card, bg=COLORS["surface"])
        top_row.pack(fill=tk.X)

        self._status_pill = tk.Label(
            top_row,
            text="WAITING FOR DEVICE",
            bg=COLORS["primary"],
            fg="#FFFFFF",
            font=FONTS["tiny"],
            padx=8,
            pady=3,
        )
        self._status_pill.pack(side=tk.LEFT)

        self._adb_path_var = tk.StringVar(value="")
        tk.Label(
            top_row,
            textvariable=self._adb_path_var,
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["mono"],
        ).pack(side=tk.RIGHT)

        self._headline_var = tk.StringVar(value="Waiting for Android device connection...")
        tk.Label(
            self._status_card,
            textvariable=self._headline_var,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["heading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(10, 4))

        self._detail_var = tk.StringVar(
            value="Plug in your Android device with USB Debugging enabled. This screen will continue automatically."
        )
        tk.Label(
            self._status_card,
            textvariable=self._detail_var,
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["body"],
            anchor="w",
            justify="left",
            wraplength=760,
        ).pack(fill=tk.X)

        # Detected non-ready devices box (shown when unauthorized/offline devices exist)
        self._devices_var = tk.StringVar(value="")
        self._devices_label = tk.Label(
            self._status_card,
            textvariable=self._devices_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["warning"],
            font=FONTS["mono"],
            anchor="w",
            justify="left",
            padx=10,
            pady=6,
        )

        # Action Buttons
        actions = tk.Frame(self._status_card, bg=COLORS["surface"])
        actions.pack(fill=tk.X, pady=(12, 0))

        ttk.Button(actions, text="Check Now", style="Primary.TButton", command=self._on_check_now).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(actions, text="Restart ADB Server", command=self._on_restart_adb).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(actions, text="Browse ADB Executable...", command=self._browse_adb).pack(side=tk.LEFT)

        # Step-by-Step Guide Card
        guide_card = tk.Frame(
            container,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=18,
            pady=16,
        )
        guide_card.pack(fill=tk.X)

        tk.Label(
            guide_card,
            text="Step-by-Step: How to Enable ADB & Connect Your Phone",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["heading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 12))

        for title, desc in SETUP_STEPS:
            row = tk.Frame(guide_card, bg=COLORS["surface_alt"], padx=12, pady=9)
            row.pack(fill=tk.X, pady=(0, 8))
            tk.Label(
                row,
                text=title,
                bg=COLORS["surface_alt"],
                fg=COLORS["primary_hover"],
                font=FONTS["subheading"],
                anchor="w",
            ).pack(fill=tk.X)
            tk.Label(
                row,
                text=desc,
                bg=COLORS["surface_alt"],
                fg=COLORS["text_muted"],
                font=FONTS["small"],
                anchor="w",
                justify="left",
                wraplength=740,
            ).pack(fill=tk.X, pady=(3, 0))

        self._base_headline = "Waiting for Android device connection"
        self._animate_dots()

    def _on_inner_configure(self, _event: tk.Event) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event) -> None:
        width = min(860, max(540, event.width - 24))
        self._canvas.itemconfigure(self._window_id, width=width)
        self._canvas.coords(self._window_id, event.width // 2, 0)

    def _animate_dots(self) -> None:
        if not self.winfo_exists():
            return
        if self.winfo_ismapped() and self._base_headline.endswith("..."):
            self._dot_phase = (self._dot_phase + 1) % 4
            stem = self._base_headline[:-3]
            self._headline_var.set(stem + "." * self._dot_phase)
        self.after(500, self._animate_dots)

    def _browse_adb(self) -> None:
        filetypes = (
            [("ADB Executable", "adb.exe"), ("All Files", "*.*")]
            if sys.platform == "win32"
            else [("ADB Executable", "adb"), ("All Files", "*")]
        )
        chosen = filedialog.askopenfilename(
            title="Select ADB Executable",
            filetypes=filetypes,
        )
        if chosen:
            self._on_select_adb_path(chosen)

    def update_connection_state(
        self,
        adb_available: bool,
        adb_path: Optional[str],
        devices: List[DeviceInfo],
        error_msg: str = "",
    ) -> None:
        self._adb_path_var.set(f"ADB: {adb_path}" if adb_path else "ADB: Not found")

        if not adb_available:
            self._status_card.configure(highlightbackground=COLORS["danger"])
            self._status_pill.configure(text="ADB NOT FOUND", bg=COLORS["danger"], fg="#FFFFFF")
            self._base_headline = "ADB executable could not be found"
            self._headline_var.set(self._base_headline)
            self._detail_var.set(
                "Install Android Platform Tools and add 'adb' to your system PATH, "
                "or click 'Browse ADB Executable...' to select adb manually."
            )
            self._devices_label.pack_forget()
            return

        unauthorized = [d for d in devices if d.is_unauthorized]
        offline = [d for d in devices if d.is_offline]

        if unauthorized:
            self._status_card.configure(highlightbackground=COLORS["warning"])
            self._status_pill.configure(text="AUTHORIZATION REQUIRED", bg=COLORS["warning"], fg="#0B0D13")
            self._base_headline = "Waiting for you to tap 'Allow' on your phone..."
            self._headline_var.set(self._base_headline)
            self._detail_var.set(
                "Your Android phone was detected, but USB debugging permission has not been accepted yet. "
                "Unlock your phone and tap 'Allow' on the 'Allow USB debugging?' dialog."
            )
            lines = [f"Detected (unauthorized): {d.serial}" for d in unauthorized]
            self._devices_var.set("\n".join(lines))
            self._devices_label.pack(fill=tk.X, pady=(10, 0))
            return

        if offline:
            self._status_card.configure(highlightbackground=COLORS["warning"])
            self._status_pill.configure(text="DEVICE OFFLINE", bg=COLORS["warning"], fg="#0B0D13")
            self._base_headline = "Device detected but currently offline..."
            self._headline_var.set(self._base_headline)
            self._detail_var.set(
                "Try unplugging and reconnecting the USB cable, toggling USB Debugging off and on, "
                "or clicking 'Restart ADB Server' below."
            )
            lines = [f"Detected (offline): {d.serial}" for d in offline]
            self._devices_var.set("\n".join(lines))
            self._devices_label.pack(fill=tk.X, pady=(10, 0))
            return

        if error_msg:
            self._status_card.configure(highlightbackground=COLORS["danger"])
            self._status_pill.configure(text="ADB ERROR", bg=COLORS["danger"], fg="#FFFFFF")
            self._base_headline = "Error communicating with ADB"
            self._headline_var.set(self._base_headline)
            self._detail_var.set(error_msg)
            self._devices_label.pack_forget()
            return

        self._status_card.configure(highlightbackground=COLORS["primary"])
        self._status_pill.configure(text="WAITING FOR DEVICE", bg=COLORS["primary"], fg="#FFFFFF")
        self._base_headline = "Waiting for Android device connection..."
        self._detail_var.set(
            "No Android device detected yet. Connect your phone via USB and follow the step-by-step guide below. "
            "The app will automatically open as soon as the device is ready."
        )
        self._devices_label.pack_forget()
