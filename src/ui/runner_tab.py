"""Tab 2: Macro Runner with saved macro list, loop controls, live screen, and timeline bar."""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Dict, List, Optional

from src.adb.stream import ScreenFrame
from src.core.models import MACRO_MODE_RECORDED, Macro
from src.core.runner import MacroRunner, RunnerStatus
from src.core.storage import MacroStorage
from src.ui.theme import COLORS, FONTS
from src.ui.widgets.screen_canvas import ScreenCanvas
from src.ui.widgets.timeline_bar import TimelineBar


class RunnerTab(tk.Frame):
    """Macro Execution tab: left saved macros + loop controls, right live screen + timeline bar."""

    def __init__(
        self,
        parent: tk.Misc,
        storage: MacroStorage,
        runner: MacroRunner,
        get_device_serial: Callable[[], Optional[str]],
        on_edit_macro: Callable[[Macro], None],
    ) -> None:
        super().__init__(parent, bg=COLORS["bg"])
        self._storage = storage
        self._runner = runner
        self._get_serial = get_device_serial
        self._on_edit_macro = on_edit_macro

        self._macros_by_iid: Dict[str, Macro] = {}
        self._selected_macro: Optional[Macro] = None
        self._loop_mode_var = tk.StringVar(value="infinite")
        self._repeat_count_var = tk.StringVar(value="10")
        self._show_overlays_var = tk.BooleanVar(value=True)
        self._elapsed_var = tk.StringVar(value="Elapsed: 00:00")
        self._res_var = tk.StringVar(value="")

        self.columnconfigure(0, weight=0)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        self._build_left_panel()
        self._build_right_panel()
        self.refresh_macro_list()

    def _build_left_panel(self) -> None:
        left = tk.Frame(
            self,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=12,
            width=320,
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(10, 8), pady=10)
        left.grid_propagate(False)

        # Header
        hdr = tk.Frame(left, bg=COLORS["surface"])
        hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(
            hdr,
            text="Saved Macros",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["heading"],
        ).pack(side=tk.LEFT)
        ttk.Button(hdr, text="Refresh", style="Small.TButton", command=self.refresh_macro_list).pack(side=tk.RIGHT)

        # Saved macros list
        list_wrap = tk.Frame(left, bg=COLORS["surface"])
        list_wrap.pack(fill=tk.BOTH, expand=True)

        self._macro_tree = ttk.Treeview(
            list_wrap,
            columns=("name", "mode", "steps"),
            show="headings",
            selectmode="browse",
        )
        self._macro_tree.heading("name", text="Macro Name")
        self._macro_tree.heading("mode", text="Mode")
        self._macro_tree.heading("steps", text="Steps")
        self._macro_tree.column("name", width=150, stretch=True)
        self._macro_tree.column("mode", width=75, anchor="center")
        self._macro_tree.column("steps", width=50, anchor="center")

        scroll = ttk.Scrollbar(list_wrap, orient=tk.VERTICAL, command=self._macro_tree.yview)
        self._macro_tree.configure(yscrollcommand=scroll.set)
        self._macro_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._macro_tree.bind("<<TreeviewSelect>>", self._on_macro_selected)

        # List item management actions
        manage_row = tk.Frame(left, bg=COLORS["surface"])
        manage_row.pack(fill=tk.X, pady=(8, 12))
        self._edit_btn = ttk.Button(
            manage_row,
            text="Edit in Creator",
            style="Small.TButton",
            command=self._edit_selected,
            state=tk.DISABLED,
        )
        self._edit_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._delete_btn = ttk.Button(
            manage_row,
            text="Delete",
            style="Small.TButton",
            command=self._delete_selected,
            state=tk.DISABLED,
        )
        self._delete_btn.pack(side=tk.RIGHT)

        # Execution / Loop Options card
        loop_card = tk.Frame(
            left,
            bg=COLORS["surface_alt"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=12,
        )
        loop_card.pack(fill=tk.X)

        tk.Label(
            loop_card,
            text="Execution Settings",
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 8))

        rb_inf = tk.Radiobutton(
            loop_card,
            text="Infinite Loop (∞)",
            variable=self._loop_mode_var,
            value="infinite",
            command=self._update_loop_controls,
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            selectcolor=COLORS["bg"],
            activebackground=COLORS["surface_alt"],
            activeforeground=COLORS["text"],
            font=FONTS["body"],
            anchor="w",
        )
        rb_inf.pack(fill=tk.X, pady=(0, 6))

        count_row = tk.Frame(loop_card, bg=COLORS["surface_alt"])
        count_row.pack(fill=tk.X, pady=(0, 12))

        rb_cnt = tk.Radiobutton(
            count_row,
            text="Repeat:",
            variable=self._loop_mode_var,
            value="count",
            command=self._update_loop_controls,
            bg=COLORS["surface_alt"],
            fg=COLORS["text"],
            selectcolor=COLORS["bg"],
            activebackground=COLORS["surface_alt"],
            activeforeground=COLORS["text"],
            font=FONTS["body"],
        )
        rb_cnt.pack(side=tk.LEFT)

        self._repeat_spin = ttk.Spinbox(
            count_row,
            from_=1,
            to=99999,
            increment=1,
            textvariable=self._repeat_count_var,
            width=7,
            state=tk.DISABLED,
        )
        self._repeat_spin.pack(side=tk.LEFT, padx=(6, 6))

        tk.Label(
            count_row,
            text="time(s)",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["small"],
        ).pack(side=tk.LEFT)

        self._run_btn = ttk.Button(
            loop_card,
            text="▶ Run Macro",
            style="Success.TButton",
            command=self._start_selected_macro,
            state=tk.DISABLED,
        )
        self._run_btn.pack(fill=tk.X)

        tk.Label(
            loop_card,
            textvariable=self._elapsed_var,
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["mono"],
            anchor="w",
        ).pack(fill=tk.X, pady=(10, 0))

    def _build_right_panel(self) -> None:
        right = tk.Frame(self, bg=COLORS["bg"])
        right.grid(row=0, column=1, sticky="nsew", padx=(0, 10), pady=10)
        right.rowconfigure(0, weight=1)
        right.rowconfigure(1, weight=0)
        right.columnconfigure(0, weight=1)

        # Top: Live Phone Screen card
        screen_card = tk.Frame(
            right,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=10,
        )
        screen_card.grid(row=0, column=0, sticky="nsew", pady=(0, 8))

        top_bar = tk.Frame(screen_card, bg=COLORS["surface"])
        top_bar.pack(fill=tk.X, pady=(0, 6))

        tk.Label(
            top_bar,
            text="LIVE PHONE SCREEN",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            padx=8,
            pady=3,
        ).pack(side=tk.LEFT)

        ttk.Checkbutton(
            top_bar,
            text="Show Tap Overlays",
            variable=self._show_overlays_var,
            command=self._refresh_overlays,
        ).pack(side=tk.LEFT, padx=(12, 0))

        tk.Label(
            top_bar,
            textvariable=self._res_var,
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["mono"],
        ).pack(side=tk.RIGHT)

        self._screen_canvas = ScreenCanvas(
            screen_card,
            interaction_mode="none",
            placeholder_title="Receiving live phone screen...",
            placeholder_subtitle="Your device screen and touch overlays appear here during macro execution.",
        )
        self._screen_canvas.pack(fill=tk.BOTH, expand=True)

        # Bottom: Timeline Bar with Last Tap, Progress, Next Tap, Pause & Stop
        self._timeline = TimelineBar(
            right,
            on_toggle_pause=self._runner.toggle_pause,
            on_stop=self._runner.stop,
        )
        self._timeline.grid(row=1, column=0, sticky="ew")

    def refresh_macro_list(self, select_macro_id: Optional[str] = None) -> None:
        current_id = select_macro_id or (self._selected_macro.id if self._selected_macro else None)
        self._macro_tree.delete(*self._macro_tree.get_children())
        self._macros_by_iid.clear()

        macros: List[Macro] = self._storage.list_macros()
        reselect_iid: Optional[str] = None
        for m in macros:
            mode_str = "Recorded" if m.mode == MACRO_MODE_RECORDED else "Scripted"
            iid = self._macro_tree.insert("", tk.END, values=(m.name, mode_str, str(m.step_count)))
            self._macros_by_iid[iid] = m
            if current_id and m.id == current_id:
                reselect_iid = iid

        if reselect_iid:
            self._macro_tree.selection_set(reselect_iid)
            self._macro_tree.see(reselect_iid)
            self._selected_macro = self._macros_by_iid[reselect_iid]
        elif macros:
            first_iid = self._macro_tree.get_children()[0]
            self._macro_tree.selection_set(first_iid)
            self._selected_macro = self._macros_by_iid[first_iid]
        else:
            self._selected_macro = None

        self._sync_button_states(self._runner.get_status())

    def _on_macro_selected(self, _event: tk.Event) -> None:
        sel = self._macro_tree.selection()
        self._selected_macro = self._macros_by_iid.get(sel[0]) if sel else None
        self._sync_button_states(self._runner.get_status())

    def _update_loop_controls(self) -> None:
        is_running = self._runner.is_running()
        if not is_running and self._loop_mode_var.get() == "count":
            self._repeat_spin.configure(state=tk.NORMAL)
        else:
            self._repeat_spin.configure(state=tk.DISABLED)

    def _start_selected_macro(self) -> None:
        if self._selected_macro is None:
            return
        serial = self._get_serial()
        if not serial:
            messagebox.showwarning("No Device", "Connect an Android device before running a macro.", parent=self)
            return

        # Reload freshest version from disk in case it was edited
        try:
            macro = self._storage.load_macro(self._selected_macro.id)
        except OSError as exc:
            messagebox.showerror("Load Error", f"Could not load macro:\n{exc}", parent=self)
            return

        infinite = self._loop_mode_var.get() == "infinite"
        repeat_count = 1
        if not infinite:
            try:
                repeat_count = max(1, int(self._repeat_count_var.get()))
            except ValueError:
                messagebox.showwarning("Invalid Count", "Please enter a valid number of repeats (>= 1).", parent=self)
                return

        try:
            self._runner.start(macro, serial=serial, infinite=infinite, repeat_count=repeat_count)
        except (ValueError, RuntimeError) as exc:
            messagebox.showwarning("Cannot Run Macro", str(exc), parent=self)

    def _edit_selected(self) -> None:
        if self._selected_macro is None or self._runner.is_running():
            return
        self._on_edit_macro(self._selected_macro)

    def _delete_selected(self) -> None:
        if self._selected_macro is None or self._runner.is_running():
            return
        name = self._selected_macro.name
        if not messagebox.askyesno("Delete Macro", f"Permanently delete macro '{name}'?", parent=self):
            return
        self._storage.delete_macro(self._selected_macro.id)
        self._selected_macro = None
        self.refresh_macro_list()

    def update_live_frame(self, frame: Optional[ScreenFrame]) -> None:
        if frame is None:
            return
        self._screen_canvas.set_image(frame.image)
        self._res_var.set(f"{frame.width}x{frame.height}  ({frame.capture_ms:.0f} ms)")

    def update_runner_status(self, status: RunnerStatus) -> None:
        self._timeline.update_status(status)
        self._sync_button_states(status)
        self._refresh_overlays(status)

        if status.is_active and status.started_at > 0:
            secs = max(0, int(time.time() - status.started_at))
            mins, rem = divmod(secs, 60)
            hrs, mins = divmod(mins, 60)
            if hrs > 0:
                self._elapsed_var.set(f"Elapsed: {hrs:02d}:{mins:02d}:{rem:02d}")
            else:
                self._elapsed_var.set(f"Elapsed: {mins:02d}:{rem:02d}")
        elif status.state in ("idle", "stopped", "completed", "error") and status.started_at == 0:
            self._elapsed_var.set("Elapsed: 00:00")

    def _sync_button_states(self, status: RunnerStatus) -> None:
        active = status.is_active
        has_sel = self._selected_macro is not None
        self._run_btn.configure(state=tk.NORMAL if (has_sel and not active) else tk.DISABLED)
        self._edit_btn.configure(state=tk.NORMAL if (has_sel and not active) else tk.DISABLED)
        self._delete_btn.configure(state=tk.NORMAL if (has_sel and not active) else tk.DISABLED)
        self._update_loop_controls()

    def _refresh_overlays(self, status: Optional[RunnerStatus] = None) -> None:
        st = status or self._runner.get_status()
        if not self._show_overlays_var.get():
            self._screen_canvas.set_primary_marker(None, None)
            self._screen_canvas.set_secondary_marker(None, None)
            return

        if st.next_tap and st.next_tap.x_norm is not None and st.next_tap.y_norm is not None:
            self._screen_canvas.set_primary_marker(
                st.next_tap.x_norm,
                st.next_tap.y_norm,
                label=f"Next: {st.next_tap.step_name}",
                color=COLORS["next_tap"],
            )
        else:
            self._screen_canvas.set_primary_marker(None, None)

        if st.last_tap and st.last_tap.x_norm is not None and st.last_tap.y_norm is not None:
            self._screen_canvas.set_secondary_marker(
                st.last_tap.x_norm,
                st.last_tap.y_norm,
                label=f"Last: {st.last_tap.step_name}",
                color=COLORS["last_tap"],
            )
        else:
            self._screen_canvas.set_secondary_marker(None, None)
