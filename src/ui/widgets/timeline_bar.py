"""Execution timeline bar showing Last Tap, Live Progress, Next Tap, and Pause/Stop controls."""

from __future__ import annotations

from datetime import datetime
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from src.core.runner import RunnerStatus, TapEventInfo
from src.ui.theme import COLORS, FONTS


class TimelineBar(tk.Frame):
    """Horizontal timeline displayed below the live phone preview in the Runner tab."""

    def __init__(
        self,
        parent: tk.Misc,
        on_toggle_pause: Callable[[], None],
        on_stop: Callable[[], None],
    ) -> None:
        super().__init__(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        self._on_toggle_pause = on_toggle_pause
        self._on_stop = on_stop

        self.columnconfigure(0, weight=1, uniform="node")
        self.columnconfigure(1, weight=2)
        self.columnconfigure(2, weight=1, uniform="node")
        self.columnconfigure(3, weight=0)

        # --- Left card: Last Tap ---
        self._last_card = self._build_tap_card(
            col=0,
            badge_text="LAST TAP",
            badge_color=COLORS["last_tap"],
        )
        self._last_title_var = tk.StringVar(value="None yet")
        self._last_sub_var = tk.StringVar(value="Waiting to start")
        tk.Label(
            self._last_card,
            textvariable=self._last_title_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(3, 0))
        tk.Label(
            self._last_card,
            textvariable=self._last_sub_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X)

        # --- Center connector: Progress & Status ---
        center = tk.Frame(self, bg=COLORS["surface"], padx=10)
        center.grid(row=0, column=1, sticky="nsew")

        arrow_row = tk.Frame(center, bg=COLORS["surface"])
        arrow_row.pack(fill=tk.X, pady=(2, 4))
        self._state_badge = tk.Label(
            arrow_row,
            text="IDLE",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            padx=7,
            pady=2,
        )
        self._state_badge.pack(side=tk.LEFT)

        self._loop_var = tk.StringVar(value="")
        tk.Label(
            arrow_row,
            textvariable=self._loop_var,
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["mono"],
        ).pack(side=tk.RIGHT)

        prog_row = tk.Frame(center, bg=COLORS["surface"])
        prog_row.pack(fill=tk.X, pady=(2, 4))
        tk.Label(
            prog_row,
            text="─▶",
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["tiny"],
        ).pack(side=tk.LEFT, padx=(0, 6))
        self._progress = ttk.Progressbar(prog_row, mode="determinate", maximum=100, value=0)
        self._progress.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            prog_row,
            text="─▶",
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["tiny"],
        ).pack(side=tk.LEFT, padx=(6, 0))

        self._status_var = tk.StringVar(value="Select a macro on the left and press Run.")
        self._status_label = tk.Label(
            center,
            textvariable=self._status_var,
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["small"],
            anchor="center",
            wraplength=260,
            justify="center",
        )
        self._status_label.pack(fill=tk.X)
        center.bind(
            "<Configure>",
            lambda e: self._status_label.configure(wraplength=max(160, e.width - 24)),
        )

        # --- Right card: Next Tap ---
        self._next_card = self._build_tap_card(
            col=2,
            badge_text="NEXT TAP",
            badge_color=COLORS["next_tap"],
        )
        self._next_title_var = tk.StringVar(value="—")
        self._next_sub_var = tk.StringVar(value="No upcoming step")
        tk.Label(
            self._next_card,
            textvariable=self._next_title_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(3, 0))
        tk.Label(
            self._next_card,
            textvariable=self._next_sub_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X)

        # --- Playback Controls: Pause & Stop ---
        controls = tk.Frame(self, bg=COLORS["surface"], padx=8)
        controls.grid(row=0, column=3, sticky="ns")

        self._pause_btn = ttk.Button(
            controls,
            text="Pause",
            style="Warning.TButton",
            width=10,
            command=self._on_toggle_pause,
            state=tk.DISABLED,
        )
        self._pause_btn.pack(side=tk.LEFT, padx=(4, 6), pady=8)

        self._stop_btn = ttk.Button(
            controls,
            text="Stop",
            style="Danger.TButton",
            width=9,
            command=self._on_stop,
            state=tk.DISABLED,
        )
        self._stop_btn.pack(side=tk.LEFT, pady=8)

    def _build_tap_card(self, col: int, badge_text: str, badge_color: str) -> tk.Frame:
        card = tk.Frame(
            self,
            bg=COLORS["surface_alt"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        card.grid(row=0, column=col, sticky="nsew", padx=4)
        header = tk.Frame(card, bg=COLORS["surface_alt"])
        header.pack(fill=tk.X)
        dot = tk.Canvas(header, width=8, height=8, bg=COLORS["surface_alt"], highlightthickness=0)
        dot.create_oval(1, 1, 7, 7, fill=badge_color, outline="")
        dot.pack(side=tk.LEFT, padx=(0, 5))
        tk.Label(
            header,
            text=badge_text,
            bg=COLORS["surface_alt"],
            fg=badge_color,
            font=FONTS["tiny"],
            anchor="w",
        ).pack(side=tk.LEFT)
        return card

    def _format_last(self, info: Optional[TapEventInfo]) -> tuple[str, str]:
        if info is None:
            return ("None yet", "No touch executed")
        title = info.step_name
        parts = []
        if info.coords_label:
            parts.append(info.coords_label)
        if info.detail:
            parts.append(info.detail)
        if info.timestamp:
            parts.append(datetime.fromtimestamp(info.timestamp).strftime("%H:%M:%S"))
        return (title, "  |  ".join(parts) if parts else info.action)

    def _format_next(self, info: Optional[TapEventInfo], state: str) -> tuple[str, str]:
        if info is None:
            if state == "completed":
                return ("Finished", "All loops completed")
            return ("—", "No upcoming action")
        title = info.step_name
        parts = []
        if info.coords_label:
            parts.append(info.coords_label)
        if info.detail:
            parts.append(info.detail)
        return (title, "  |  ".join(parts) if parts else info.action)

    def update_status(self, status: RunnerStatus) -> None:
        last_title, last_sub = self._format_last(status.last_tap)
        self._last_title_var.set(last_title)
        self._last_sub_var.set(last_sub)

        next_title, next_sub = self._format_next(status.next_tap, status.state)
        self._next_title_var.set(next_title)
        self._next_sub_var.set(next_sub)

        self._status_var.set(status.status_message)

        if status.current_loop > 0:
            total = "∞" if status.total_loops is None else str(status.total_loops)
            self._loop_var.set(f"Loop {status.current_loop} / {total}")
        else:
            self._loop_var.set("")

        # Badge color & text
        badge_map = {
            "idle": ("IDLE", COLORS["surface_alt"], COLORS["text_muted"]),
            "running": ("RUNNING", COLORS["primary"], "#FFFFFF"),
            "paused": ("PAUSED", COLORS["warning"], "#0B0D13"),
            "stopping": ("STOPPING", COLORS["danger"], "#FFFFFF"),
            "completed": ("COMPLETED", COLORS["success"], "#0B0D13"),
            "stopped": ("STOPPED", COLORS["surface_alt"], COLORS["text_muted"]),
            "error": ("ERROR", COLORS["danger"], "#FFFFFF"),
        }
        b_text, b_bg, b_fg = badge_map.get(status.state, ("IDLE", COLORS["surface_alt"], COLORS["text_muted"]))
        self._state_badge.configure(text=b_text, bg=b_bg, fg=b_fg)

        # Progress bar (either match score relative to threshold or wait progress)
        if status.match_score is not None:
            pct = max(0.0, min(100.0, status.match_score * 100.0))
            bar_style = (
                "Success.Horizontal.TProgressbar"
                if (status.match_threshold and status.match_score >= status.match_threshold)
                else "Horizontal.TProgressbar"
            )
            self._progress.configure(style=bar_style, value=pct)
        elif status.wait_progress is not None:
            self._progress.configure(
                style="Horizontal.TProgressbar",
                value=max(0.0, min(100.0, status.wait_progress * 100.0)),
            )
        elif status.state == "completed":
            self._progress.configure(style="Success.Horizontal.TProgressbar", value=100)
        else:
            self._progress.configure(style="Horizontal.TProgressbar", value=0)

        # Pause & Stop button states
        if status.state == "running":
            self._pause_btn.configure(text="Pause", style="Warning.TButton", state=tk.NORMAL)
            self._stop_btn.configure(state=tk.NORMAL)
        elif status.state == "paused":
            self._pause_btn.configure(text="Resume", style="Success.TButton", state=tk.NORMAL)
            self._stop_btn.configure(state=tk.NORMAL)
        elif status.state == "stopping":
            self._pause_btn.configure(text="Pause", style="Warning.TButton", state=tk.DISABLED)
            self._stop_btn.configure(state=tk.DISABLED)
        else:
            self._pause_btn.configure(text="Pause", style="Warning.TButton", state=tk.DISABLED)
            self._stop_btn.configure(state=tk.DISABLED)
