"""Tab 1: Macro Creator supporting Live Recorder and Methodical Script Builder (with If-Else)."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Dict, List, Optional, Tuple

from PIL import Image

from src.adb.client import AdbError
from src.adb.stream import InputDispatcher, ScreenFrame, ScreenStream
from src.config import AppConfig
from src.core.matcher import compare_images
from src.core.models import (
    MACRO_MODE_RECORDED,
    MACRO_MODE_SCRIPTED,
    MATCH_SOURCE_REFERENCE,
    MATCH_SOURCE_STATIC,
    OCR_MODE_NUMBER,
    OCR_MODE_STRING,
    ROI,
    STEP_DELAY,
    STEP_IF_ELSE,
    STEP_IF_OCR,
    STEP_STOP_MACRO,
    STEP_TAP,
    STEP_WAIT_AND_TAP,
    STEP_WHILE,
    Macro,
    RecordedStep,
    ScriptStep,
)
from src.core.ocr import (
    NUMBER_OPERATORS,
    STRING_OPERATORS,
    evaluate_ocr_condition,
    get_ocr_backend,
    parse_ocr_number,
    read_region_text,
)
from src.core.storage import MacroStorage
from src.ui.theme import COLORS, FONTS
from src.ui.widgets.screen_canvas import ScreenCanvas


MATCH_SOURCE_LABELS = [
    ("Reference Screen", MATCH_SOURCE_REFERENCE),
    ("Screen Unchanged (Static)", MATCH_SOURCE_STATIC),
]
MATCH_LABEL_TO_SOURCE = {label: val for label, val in MATCH_SOURCE_LABELS}
MATCH_SOURCE_TO_LABEL = {val: label for label, val in MATCH_SOURCE_LABELS}

OCR_MODE_LABELS = [
    ("Number", OCR_MODE_NUMBER),
    ("String", OCR_MODE_STRING),
]
OCR_LABEL_TO_MODE = {label: val for label, val in OCR_MODE_LABELS}
OCR_MODE_TO_LABEL = {val: label for label, val in OCR_MODE_LABELS}


class CreatorTab(tk.Frame):
    """Macro Creator tab combining Mode 1 (Live Recorder) and Mode 2 (Scripted Screen Match)."""

    def __init__(
        self,
        parent: tk.Misc,
        config: AppConfig,
        storage: MacroStorage,
        screen_stream: ScreenStream,
        input_dispatcher: InputDispatcher,
        get_device_serial: Callable[[], Optional[str]],
        on_macro_saved: Callable[[Macro], None],
    ) -> None:
        super().__init__(parent, bg=COLORS["bg"])
        self._config = config
        self._storage = storage
        self._stream = screen_stream
        self._input = input_dispatcher
        self._get_serial = get_device_serial
        self._on_macro_saved = on_macro_saved

        self._macro = Macro(name="New Macro", mode=MACRO_MODE_RECORDED)
        self._mode_var = tk.StringVar(value=MACRO_MODE_RECORDED)
        self._name_var = tk.StringVar(value=self._macro.name)
        self._feedback_var = tk.StringVar(value="")

        # Recorder state
        self._is_recording = False
        self._last_record_ts: float = 0.0
        self._pass_clicks_idle_var = tk.BooleanVar(value=True)
        self._rec_name_var = tk.StringVar(value="")
        self._rec_delay_var = tk.StringVar(value="0.0")
        self._rec_selected_idx: Optional[int] = None

        # Scripted builder state
        self._tree_meta: Dict[str, tuple] = {}  # iid -> ("step", step, parent_list, idx) | ("branch", step, "then"|"else")
        self._selected_step: Optional[ScriptStep] = None
        self._selected_target_list: List[ScriptStep] = self._macro.script_steps
        self._selected_insert_index: Optional[int] = None
        self._script_tool_var = tk.StringVar(value="pick_point")
        self._step_name_var = tk.StringVar(value="")
        self._threshold_var = tk.DoubleVar(value=round(config.default_threshold * 100.0, 1))
        self._post_delay_var = tk.StringVar(value=str(config.default_post_delay))
        self._timeout_var = tk.StringVar(value="0.0")
        self._check_timeout_var = tk.StringVar(value=str(config.default_check_timeout))
        self._hold_duration_var = tk.StringVar(value="0.0")
        self._max_iter_var = tk.StringVar(value="0")
        self._match_source_var = tk.StringVar(value=MATCH_SOURCE_TO_LABEL[MATCH_SOURCE_REFERENCE])
        self._ocr_mode_var = tk.StringVar(value=OCR_MODE_TO_LABEL[OCR_MODE_NUMBER])
        self._ocr_op_var = tk.StringVar(value=">=")
        self._ocr_target_var = tk.StringVar(value="")
        self._ocr_case_var = tk.BooleanVar(value=False)
        self._delay_sec_var = tk.StringVar(value="1.0")
        self._match_test_var = tk.StringVar(value="")
        self._coords_var = tk.StringVar(value="Tap: not placed")
        self._roi_status_var = tk.StringVar(value="Region: Full Screen")
        self._target_hint_var = tk.StringVar(value="Adding to: Root Script")
        self._updating_inspector = False

        self._build_header()
        self._body = tk.Frame(self, bg=COLORS["bg"])
        self._body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        self._recorder_frame = tk.Frame(self._body, bg=COLORS["bg"])
        self._scripted_frame = tk.Frame(self._body, bg=COLORS["bg"])

        self._build_recorder_view(self._recorder_frame)
        self._build_scripted_view(self._scripted_frame)
        self._show_active_mode_frame()

    # ------------------------------------------------------------------
    # Top Header (Mode Switch, Macro Name, New / Load / Save)
    # ------------------------------------------------------------------

    def _build_header(self) -> None:
        header = tk.Frame(
            self,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        header.pack(fill=tk.X, padx=10, pady=10)

        # Row 1: Mode switcher + actions
        row1 = tk.Frame(header, bg=COLORS["surface"])
        row1.pack(fill=tk.X)

        tk.Label(
            row1,
            text="Creation Mode:",
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["subheading"],
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Radiobutton(
            row1,
            text="1. Live Recorder (Click & Timing)",
            variable=self._mode_var,
            value=MACRO_MODE_RECORDED,
            command=self._on_mode_switched,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Radiobutton(
            row1,
            text="2. Scripted Builder (Screen Match, If / While)",
            variable=self._mode_var,
            value=MACRO_MODE_SCRIPTED,
            command=self._on_mode_switched,
        ).pack(side=tk.LEFT)

        # Right side buttons
        ttk.Button(row1, text="Save Macro", style="Success.TButton", command=self._save_macro).pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        ttk.Button(row1, text="Load...", command=self._open_load_dialog).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(row1, text="New", command=self._new_macro).pack(side=tk.RIGHT)

        # Row 2: Macro Name + Feedback
        row2 = tk.Frame(header, bg=COLORS["surface"])
        row2.pack(fill=tk.X, pady=(8, 0))

        tk.Label(
            row2,
            text="Macro Name:",
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["small"],
        ).pack(side=tk.LEFT, padx=(0, 8))

        name_entry = ttk.Entry(row2, textvariable=self._name_var, width=36)
        name_entry.pack(side=tk.LEFT, padx=(0, 12))

        self._feedback_label = tk.Label(
            row2,
            textvariable=self._feedback_var,
            bg=COLORS["surface"],
            fg=COLORS["success"],
            font=FONTS["small"],
            anchor="w",
        )
        self._feedback_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

    def _set_feedback(self, message: str, color: str = COLORS["success"]) -> None:
        self._feedback_var.set(message)
        self._feedback_label.configure(fg=color)

    def _show_active_mode_frame(self) -> None:
        self._recorder_frame.pack_forget()
        self._scripted_frame.pack_forget()
        if self._mode_var.get() == MACRO_MODE_RECORDED:
            self._recorder_frame.pack(fill=tk.BOTH, expand=True)
        else:
            self._scripted_frame.pack(fill=tk.BOTH, expand=True)

    def _on_mode_switched(self) -> None:
        new_mode = self._mode_var.get()
        if new_mode == self._macro.mode:
            self._show_active_mode_frame()
            return
        if self._is_recording:
            self._stop_recording()

        if self._macro.step_count > 0:
            proceed = messagebox.askyesno(
                "Switch Creation Mode",
                "Switching modes starts a new macro draft in the selected mode.\n"
                "Any unsaved changes to the current draft will be cleared. Continue?",
                parent=self,
            )
            if not proceed:
                self._mode_var.set(self._macro.mode)
                return

        self._macro = Macro(name=self._name_var.get().strip() or "New Macro", mode=new_mode)
        self._refresh_all()
        self._show_active_mode_frame()

    def _new_macro(self) -> None:
        if self._is_recording:
            self._stop_recording()
        if self._macro.step_count > 0:
            if not messagebox.askyesno("New Macro", "Start a new blank macro?", parent=self):
                return
        mode = self._mode_var.get()
        self._macro = Macro(name="New Macro", mode=mode)
        self._name_var.set(self._macro.name)
        self._set_feedback("Started new macro draft.", COLORS["text_muted"])
        self._refresh_all()

    def load_macro_for_editing(self, macro: Macro) -> None:
        """Load an existing saved macro into the editor (also callable from Runner tab)."""
        if self._is_recording:
            self._stop_recording()
        # Reload fresh copy from storage so edits don't mutate runner's object
        try:
            fresh = self._storage.load_macro(macro.id)
        except OSError:
            fresh = Macro.from_dict(macro.to_dict())
        self._macro = fresh
        self._mode_var.set(fresh.mode)
        self._name_var.set(fresh.name)
        self._show_active_mode_frame()
        self._refresh_all()
        self._set_feedback(f"Loaded '{fresh.name}' ({fresh.step_count} steps).", COLORS["primary_hover"])

    def _open_load_dialog(self) -> None:
        macros = self._storage.list_macros()
        if not macros:
            messagebox.showinfo("No Saved Macros", "No saved macros found yet.", parent=self)
            return

        dlg = tk.Toplevel(self)
        dlg.title("Load Saved Macro")
        dlg.configure(bg=COLORS["bg"])
        dlg.geometry("460x360")
        dlg.transient(self.winfo_toplevel())
        dlg.grab_set()

        tk.Label(
            dlg,
            text="Select a macro to edit:",
            bg=COLORS["bg"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
        ).pack(anchor="w", padx=14, pady=(12, 6))

        tree = ttk.Treeview(dlg, columns=("name", "mode", "steps"), show="headings", selectmode="browse")
        tree.heading("name", text="Name")
        tree.heading("mode", text="Mode")
        tree.heading("steps", text="Steps")
        tree.column("name", width=240)
        tree.column("mode", width=110, anchor="center")
        tree.column("steps", width=70, anchor="center")
        tree.pack(fill=tk.BOTH, expand=True, padx=14, pady=6)

        id_map: Dict[str, Macro] = {}
        for m in macros:
            mode_label = "Live Recorded" if m.mode == MACRO_MODE_RECORDED else "Scripted"
            iid = tree.insert("", tk.END, values=(m.name, mode_label, str(m.step_count)))
            id_map[iid] = m

        def _confirm() -> None:
            sel = tree.selection()
            if not sel:
                return
            chosen = id_map[sel[0]]
            dlg.destroy()
            self.load_macro_for_editing(chosen)

        tree.bind("<Double-1>", lambda _e: _confirm())

        btns = tk.Frame(dlg, bg=COLORS["bg"])
        btns.pack(fill=tk.X, padx=14, pady=(6, 12))
        ttk.Button(btns, text="Load", style="Primary.TButton", command=_confirm).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btns, text="Cancel", command=dlg.destroy).pack(side=tk.RIGHT)

    def _save_macro(self) -> None:
        if self._is_recording:
            self._stop_recording()

        name = self._name_var.get().strip()
        if not name:
            messagebox.showwarning("Macro Name Required", "Please enter a name for the macro.", parent=self)
            return

        self._macro.name = name
        self._macro.mode = self._mode_var.get()

        if self._macro.step_count == 0:
            messagebox.showwarning("Empty Macro", "Add at least one step before saving.", parent=self)
            return

        if self._macro.mode == MACRO_MODE_RECORDED:
            self._apply_rec_step_edit()
        elif self._macro.mode == MACRO_MODE_SCRIPTED:
            # Flush current inspector edits before validation
            self._apply_inspector_fields()
            for step in self._macro.iter_script_steps():
                if step.requires_reference_image():
                    has_img = (
                        step.pending_image is not None
                        or self._storage.resolve_image_path(self._macro.id, step.reference_image) is not None
                    )
                    if not has_img:
                        messagebox.showwarning(
                            "Missing Screenshot",
                            f"Step '{step.name}' requires a reference screenshot.\n\n"
                            "Select that step and click 'Capture Screenshot' first.",
                            parent=self,
                        )
                        return
                if step.step_type == STEP_IF_OCR:
                    if not step.ocr_target.strip():
                        messagebox.showwarning(
                            "Missing OCR Target",
                            f"Step '{step.name}' needs a target value to compare against.",
                            parent=self,
                        )
                        return
                    if step.ocr_mode == OCR_MODE_NUMBER and parse_ocr_number(step.ocr_target) is None:
                        messagebox.showwarning(
                            "Invalid OCR Target Number",
                            f"Step '{step.name}' is set to Number mode, but '{step.ocr_target}' is not a valid number.",
                            parent=self,
                        )
                        return

        try:
            self._storage.save_macro(self._macro)
        except OSError as exc:
            messagebox.showerror("Save Failed", f"Could not save macro:\n{exc}", parent=self)
            return

        self._set_feedback(f"Saved '{self._macro.name}' ({self._macro.step_count} steps).", COLORS["success"])
        self._on_macro_saved(self._macro)

    def _refresh_all(self) -> None:
        self._refresh_recorded_tree()
        self._selected_step = None
        self._selected_target_list = self._macro.script_steps
        self._selected_insert_index = None
        self._refresh_script_tree()
        self._populate_inspector(None)

    def update_live_frame(self, frame: Optional[ScreenFrame]) -> None:
        """Called periodically by MainApp with the latest ADB screen frame."""
        if frame is None:
            return
        if self._mode_var.get() == MACRO_MODE_RECORDED:
            self._rec_canvas.set_image(frame.image)
            self._rec_res_var.set(f"{frame.width}x{frame.height}  ({frame.capture_ms:.0f} ms)")

    # ==================================================================
    # MODE 1: LIVE RECORDER
    # ==================================================================

    def _build_recorder_view(self, parent: tk.Frame) -> None:
        parent.columnconfigure(0, weight=3)
        parent.columnconfigure(1, weight=2)
        parent.rowconfigure(0, weight=1)

        # Left panel: Interactive live screen
        left = tk.Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=10,
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        top_bar = tk.Frame(left, bg=COLORS["surface"])
        top_bar.pack(fill=tk.X, pady=(0, 8))

        self._rec_badge = tk.Label(
            top_bar,
            text="LIVE SCREEN",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            padx=8,
            pady=3,
        )
        self._rec_badge.pack(side=tk.LEFT)

        ttk.Checkbutton(
            top_bar,
            text="Send clicks while idle",
            variable=self._pass_clicks_idle_var,
        ).pack(side=tk.LEFT, padx=(12, 0))

        ttk.Button(
            top_bar,
            text="Android Back",
            style="Small.TButton",
            command=self._send_android_back,
        ).pack(side=tk.RIGHT, padx=(6, 0))

        self._rec_res_var = tk.StringVar(value="")
        tk.Label(
            top_bar,
            textvariable=self._rec_res_var,
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["mono"],
        ).pack(side=tk.RIGHT)

        self._rec_canvas = ScreenCanvas(
            left,
            interaction_mode="tap_or_swipe",
            on_tap=self._on_live_tap,
            on_swipe=self._on_live_swipe,
            placeholder_title="Receiving phone screen...",
            placeholder_subtitle="Click or drag directly on the screen to control your phone and record actions.",
        )
        self._rec_canvas.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            left,
            text="Tip: Click to tap or click-and-drag to swipe. Every touch is sent live to the phone.",
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X, pady=(6, 0))

        # Right panel: Recording controls & step table
        right = tk.Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        right.grid(row=0, column=1, sticky="nsew")

        ctrl_row = tk.Frame(right, bg=COLORS["surface"])
        ctrl_row.pack(fill=tk.X, pady=(0, 10))

        self._rec_toggle_btn = ttk.Button(
            ctrl_row,
            text="● Start Recording",
            style="Danger.TButton",
            command=self._toggle_recording,
        )
        self._rec_toggle_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))

        ttk.Button(ctrl_row, text="Clear All", command=self._clear_recorded_steps).pack(side=tk.RIGHT)

        tk.Label(
            right,
            text="Recorded Actions",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        tree_wrap = tk.Frame(right, bg=COLORS["surface"])
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        self._rec_tree = ttk.Treeview(
            tree_wrap,
            columns=("idx", "name", "action", "pos", "delay"),
            show="headings",
            selectmode="browse",
        )
        self._rec_tree.heading("idx", text="#")
        self._rec_tree.heading("name", text="Label")
        self._rec_tree.heading("action", text="Type")
        self._rec_tree.heading("pos", text="Coords")
        self._rec_tree.heading("delay", text="Delay (s)")
        self._rec_tree.column("idx", width=34, anchor="center")
        self._rec_tree.column("name", width=110)
        self._rec_tree.column("action", width=55, anchor="center")
        self._rec_tree.column("pos", width=95, anchor="center")
        self._rec_tree.column("delay", width=65, anchor="e")

        rec_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._rec_tree.yview)
        self._rec_tree.configure(yscrollcommand=rec_scroll.set)
        self._rec_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        rec_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._rec_tree.bind("<<TreeviewSelect>>", self._on_rec_step_selected)

        # Selected recorded step editor
        editor = tk.Frame(
            right,
            bg=COLORS["surface_alt"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=10,
        )
        editor.pack(fill=tk.X, pady=(10, 0))

        tk.Label(
            editor,
            text="Edit Selected Action",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 6))

        fields = tk.Frame(editor, bg=COLORS["surface_alt"])
        fields.pack(fill=tk.X)

        tk.Label(fields, text="Label:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).grid(
            row=0, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Entry(fields, textvariable=self._rec_name_var, width=18).grid(row=0, column=1, sticky="ew", pady=3)

        tk.Label(fields, text="Delay (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=3
        )
        ttk.Spinbox(fields, from_=0.0, to=3600.0, increment=0.1, textvariable=self._rec_delay_var, width=10).grid(
            row=1, column=1, sticky="w", pady=3
        )
        fields.columnconfigure(1, weight=1)

        btn_row = tk.Frame(editor, bg=COLORS["surface_alt"])
        btn_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(btn_row, text="Apply", style="Small.TButton", command=self._apply_rec_step_edit).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(btn_row, text="Test", style="Small.TButton", command=self._test_rec_step).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(btn_row, text="↑", style="Small.TButton", width=3, command=lambda: self._move_rec_step(-1)).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(btn_row, text="↓", style="Small.TButton", width=3, command=lambda: self._move_rec_step(1)).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        ttk.Button(
            btn_row,
            text="-",
            style="SmallDanger.TButton",
            width=3,
            command=self._delete_rec_step,
        ).pack(side=tk.RIGHT)

        self._rec_summary_var = tk.StringVar(value="0 actions  |  Total cycle: 0.0s")
        tk.Label(
            right,
            textvariable=self._rec_summary_var,
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X, pady=(8, 0))

    def _toggle_recording(self) -> None:
        if self._is_recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        if not self._get_serial():
            messagebox.showwarning("No Device", "Connect an Android device before recording.", parent=self)
            return
        self._is_recording = True
        self._last_record_ts = time.monotonic()
        self._rec_canvas.set_recording_highlight(True)
        self._rec_badge.configure(text="● RECORDING", bg=COLORS["danger"], fg="#FFFFFF")
        self._rec_toggle_btn.configure(text="■ Stop Recording", style="Warning.TButton")
        self._set_feedback("Recording active — click on the phone screen to capture taps and delays.", COLORS["danger"])

    def _stop_recording(self) -> None:
        self._is_recording = False
        self._rec_canvas.set_recording_highlight(False)
        self._rec_badge.configure(text="LIVE SCREEN", bg=COLORS["surface_alt"], fg=COLORS["text_muted"])
        self._rec_toggle_btn.configure(text="● Start Recording", style="Danger.TButton")
        self._set_feedback(f"Recording stopped ({len(self._macro.recorded_steps)} actions).", COLORS["text_muted"])

    def _send_android_back(self) -> None:
        serial = self._get_serial()
        if serial:
            self._input.send_keyevent(serial, 4)

    def _on_live_tap(self, nx: float, ny: float, px: int, py: int) -> None:
        serial = self._get_serial()
        if not serial:
            return
        if not self._is_recording and not self._pass_clicks_idle_var.get():
            return

        w, h = self._rec_canvas.get_image_size()
        self._input.send_tap(serial, px, py, screen_w=w or None, screen_h=h or None)

        if self._is_recording:
            now = time.monotonic()
            delay = round(max(0.0, now - self._last_record_ts), 2)
            self._last_record_ts = now
            if w > 0 and h > 0:
                self._macro.ref_width = w
                self._macro.ref_height = h
            step_num = len(self._macro.recorded_steps) + 1
            step = RecordedStep(
                x=nx,
                y=ny,
                delay_before=delay,
                action="tap",
                name=f"Tap #{step_num}",
            )
            self._macro.recorded_steps.append(step)
            self._refresh_recorded_tree(select_index=len(self._macro.recorded_steps) - 1)

    def _on_live_swipe(
        self,
        nx1: float,
        ny1: float,
        nx2: float,
        ny2: float,
        px1: int,
        py1: int,
        px2: int,
        py2: int,
        duration_ms: int,
    ) -> None:
        serial = self._get_serial()
        if not serial:
            return
        if not self._is_recording and not self._pass_clicks_idle_var.get():
            return

        w, h = self._rec_canvas.get_image_size()
        self._input.send_swipe(serial, px1, py1, px2, py2, duration_ms, screen_w=w or None, screen_h=h or None)

        if self._is_recording:
            now = time.monotonic()
            delay = round(max(0.0, now - self._last_record_ts), 2)
            self._last_record_ts = now
            if w > 0 and h > 0:
                self._macro.ref_width = w
                self._macro.ref_height = h
            step_num = len(self._macro.recorded_steps) + 1
            step = RecordedStep(
                x=nx1,
                y=ny1,
                end_x=nx2,
                end_y=ny2,
                duration_ms=duration_ms,
                delay_before=delay,
                action="swipe",
                name=f"Swipe #{step_num}",
            )
            self._macro.recorded_steps.append(step)
            self._refresh_recorded_tree(select_index=len(self._macro.recorded_steps) - 1)

    def _refresh_recorded_tree(self, select_index: Optional[int] = None) -> None:
        self._rec_tree.delete(*self._rec_tree.get_children())
        w = self._macro.ref_width or self._rec_canvas.get_image_size()[0]
        h = self._macro.ref_height or self._rec_canvas.get_image_size()[1]

        total_time = 0.0
        iids: List[str] = []
        for idx, step in enumerate(self._macro.recorded_steps):
            total_time += step.delay_before
            if w > 0 and h > 0:
                pos = f"({int(round(step.x * w))}, {int(round(step.y * h))})"
            else:
                pos = f"({step.x * 100:.0f}%, {step.y * 100:.0f}%)"
            iid = self._rec_tree.insert(
                "",
                tk.END,
                values=(idx + 1, step.name, step.action.upper(), pos, f"{step.delay_before:.2f}"),
            )
            iids.append(iid)

        count = len(self._macro.recorded_steps)
        self._rec_summary_var.set(f"{count} action(s)  |  Total cycle delay: {total_time:.2f}s")

        if select_index is not None and 0 <= select_index < len(iids):
            self._rec_tree.selection_set(iids[select_index])
            self._rec_tree.see(iids[select_index])
            self._rec_selected_idx = select_index
            self._load_rec_editor(select_index)
        else:
            self._rec_selected_idx = None
            self._rec_name_var.set("")
            self._rec_delay_var.set("0.00")

    def _on_rec_step_selected(self, _event: tk.Event) -> None:
        sel = self._rec_tree.selection()
        if not sel:
            self._rec_selected_idx = None
            return
        idx = self._rec_tree.index(sel[0])
        self._rec_selected_idx = idx
        self._load_rec_editor(idx)

    def _load_rec_editor(self, idx: int) -> None:
        if not (0 <= idx < len(self._macro.recorded_steps)):
            return
        step = self._macro.recorded_steps[idx]
        self._rec_name_var.set(step.name)
        self._rec_delay_var.set(f"{step.delay_before:.2f}")

    def _apply_rec_step_edit(self) -> None:
        if self._rec_selected_idx is None:
            return
        idx = self._rec_selected_idx
        if not (0 <= idx < len(self._macro.recorded_steps)):
            return
        step = self._macro.recorded_steps[idx]
        step.name = self._rec_name_var.get().strip() or step.name
        try:
            step.delay_before = max(0.0, float(self._rec_delay_var.get()))
        except ValueError:
            pass
        self._refresh_recorded_tree(select_index=idx)

    def _test_rec_step(self) -> None:
        serial = self._get_serial()
        if not serial or self._rec_selected_idx is None:
            return
        if not (0 <= self._rec_selected_idx < len(self._macro.recorded_steps)):
            return
        step = self._macro.recorded_steps[self._rec_selected_idx]
        w, h = self._rec_canvas.get_image_size()
        if w <= 0 or h <= 0:
            w, h = self._macro.ref_width, self._macro.ref_height
        if w <= 0 or h <= 0:
            return
        px, py = int(round(step.x * w)), int(round(step.y * h))
        if step.action == "swipe" and step.end_x is not None and step.end_y is not None:
            ex, ey = int(round(step.end_x * w)), int(round(step.end_y * h))
            self._input.send_swipe(serial, px, py, ex, ey, step.duration_ms, screen_w=w, screen_h=h)
        else:
            self._input.send_tap(serial, px, py, screen_w=w, screen_h=h)
            self._rec_canvas.flash_ripple(step.x, step.y, color=COLORS["success"])

    def _move_rec_step(self, delta: int) -> None:
        if self._rec_selected_idx is None:
            return
        idx = self._rec_selected_idx
        new_idx = idx + delta
        steps = self._macro.recorded_steps
        if 0 <= new_idx < len(steps):
            steps[idx], steps[new_idx] = steps[new_idx], steps[idx]
            self._refresh_recorded_tree(select_index=new_idx)

    def _delete_rec_step(self) -> None:
        if self._rec_selected_idx is None:
            return
        idx = self._rec_selected_idx
        steps = self._macro.recorded_steps
        if 0 <= idx < len(steps):
            steps.pop(idx)
            next_idx = min(idx, len(steps) - 1) if steps else None
            self._refresh_recorded_tree(select_index=next_idx)

    def _clear_recorded_steps(self) -> None:
        if not self._macro.recorded_steps:
            return
        if messagebox.askyesno("Clear Recorded Actions", "Remove all recorded actions?", parent=self):
            self._macro.recorded_steps.clear()
            self._refresh_recorded_tree()

    # ==================================================================
    # MODE 2: SCRIPTED BUILDER (SCREEN MATCH & IF-ELSE)
    # ==================================================================

    def _build_scripted_view(self, parent: tk.Frame) -> None:
        parent.columnconfigure(0, weight=0)
        parent.columnconfigure(1, weight=1)
        parent.rowconfigure(0, weight=1)

        # --- Left panel: Script Tree & Step Add Buttons ---
        left = tk.Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=10,
            pady=10,
            width=395,
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.pack_propagate(False)

        tk.Label(
            left,
            text="Script Steps (Execution Order)",
            bg=COLORS["surface"],
            fg=COLORS["text"],
            font=FONTS["subheading"],
            anchor="w",
        ).pack(fill=tk.X)

        tk.Label(
            left,
            textvariable=self._target_hint_var,
            bg=COLORS["surface"],
            fg=COLORS["primary_hover"],
            font=FONTS["tiny"],
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 8))

        # Add buttons (Row 1: Wait & Tap + If / Else, Row 2: If Held + If OCR + While, Row 3: Simple + Stop + Reorder/Delete)
        add_row1 = tk.Frame(left, bg=COLORS["surface"])
        add_row1.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            add_row1,
            text="+ Wait & Tap",
            style="Primary.TButton",
            command=lambda: self._add_script_step(STEP_WAIT_AND_TAP),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        ttk.Button(
            add_row1,
            text="+ If / Else",
            style="Warning.TButton",
            command=lambda: self._add_script_step(STEP_IF_ELSE),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        add_row2 = tk.Frame(left, bg=COLORS["surface"])
        add_row2.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            add_row2,
            text="+ If Held",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_IF_ELSE, preset_hold=True),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            add_row2,
            text="+ If OCR",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_IF_OCR),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            add_row2,
            text="+ While",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_WHILE),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        add_row3 = tk.Frame(left, bg=COLORS["surface"])
        add_row3.pack(fill=tk.X, pady=(0, 8))
        ttk.Button(
            add_row3,
            text="+ Tap",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_TAP),
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            add_row3,
            text="+ Delay",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_DELAY),
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            add_row3,
            text="+ Stop",
            style="Small.TButton",
            command=lambda: self._add_script_step(STEP_STOP_MACRO),
        ).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(
            add_row3,
            text="-",
            style="SmallDanger.TButton",
            width=3,
            command=self._delete_script_step,
        ).pack(side=tk.RIGHT)
        ttk.Button(
            add_row3,
            text="↓",
            style="Small.TButton",
            width=3,
            command=lambda: self._move_script_step(1),
        ).pack(side=tk.RIGHT, padx=(0, 4))
        ttk.Button(
            add_row3,
            text="↑",
            style="Small.TButton",
            width=3,
            command=lambda: self._move_script_step(-1),
        ).pack(side=tk.RIGHT, padx=(0, 3))

        # Treeview
        tree_wrap = tk.Frame(left, bg=COLORS["surface"])
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        self._script_tree = ttk.Treeview(
            tree_wrap,
            columns=("detail",),
            show="tree headings",
            selectmode="browse",
        )
        self._script_tree.heading("#0", text="Step / Branch")
        self._script_tree.heading("detail", text="Condition / Target")
        self._script_tree.column("#0", width=220, stretch=True)
        self._script_tree.column("detail", width=135, anchor="e")

        self._script_tree.tag_configure("branch_if", foreground=COLORS["success"])
        self._script_tree.tag_configure("branch_else", foreground=COLORS["warning"])
        self._script_tree.tag_configure("branch_while", foreground=COLORS["roi"])
        self._script_tree.tag_configure("stop_step", foreground=COLORS["danger_hover"])
        self._script_tree.tag_configure("missing_img", foreground=COLORS["danger"])

        sc_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self._script_tree.yview)
        self._script_tree.configure(yscrollcommand=sc_scroll.set)
        self._script_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._script_tree.bind("<<TreeviewSelect>>", self._on_script_tree_select)

        tk.Label(
            left,
            text="Tip: Select 'IF (Matched)', 'ELSE (Not Matched)', or 'DO (While Matched)' in the tree, then click a '+' button to add steps inside it.",
            bg=COLORS["surface"],
            fg=COLORS["text_dim"],
            font=FONTS["tiny"],
            wraplength=355,
            justify="left",
            anchor="w",
        ).pack(fill=tk.X, pady=(8, 0))

        # --- Right panel: Screenshot Canvas + Step Inspector ---
        right = tk.Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        right.grid(row=0, column=1, sticky="nsew")

        # Top tool bar for screenshot capture & interaction mode
        tools = tk.Frame(right, bg=COLORS["surface"])
        tools.pack(fill=tk.X, pady=(0, 8))

        self._capture_btn = ttk.Button(
            tools,
            text="Capture Screenshot",
            style="Primary.TButton",
            command=self._capture_step_screenshot,
        )
        self._capture_btn.pack(side=tk.LEFT, padx=(0, 8))

        self._test_match_btn = ttk.Button(
            tools,
            text="Test Match Live",
            style="Small.TButton",
            command=self._test_step_match_live,
        )
        self._test_match_btn.pack(side=tk.LEFT, padx=(0, 12))

        ttk.Radiobutton(
            tools,
            text="Pick Tap Point",
            variable=self._script_tool_var,
            value="pick_point",
            command=self._on_script_tool_changed,
        ).pack(side=tk.LEFT, padx=(0, 8))

        ttk.Radiobutton(
            tools,
            text="Draw Match Region (ROI)",
            variable=self._script_tool_var,
            value="draw_roi",
            command=self._on_script_tool_changed,
        ).pack(side=tk.LEFT, padx=(0, 8))

        self._clear_roi_btn = ttk.Button(
            tools,
            text="Full Screen",
            style="Small.TButton",
            command=self._clear_step_roi,
        )
        self._clear_roi_btn.pack(side=tk.LEFT)

        # Live match test readout
        self._match_test_label = tk.Label(
            right,
            textvariable=self._match_test_var,
            bg=COLORS["surface"],
            fg=COLORS["primary_hover"],
            font=FONTS["small"],
            anchor="w",
        )
        self._match_test_label.pack(fill=tk.X, pady=(0, 6))

        # Screenshot canvas
        self._script_canvas = ScreenCanvas(
            right,
            interaction_mode="pick_point",
            on_tap=self._on_script_canvas_tap,
            on_roi_changed=self._on_script_roi_changed,
            placeholder_title="No step selected",
            placeholder_subtitle="Add a step on the left, click 'Capture Screenshot', then click where you want to tap.",
        )
        self._script_canvas.pack(fill=tk.BOTH, expand=True)

        # Bottom step properties inspector
        self._inspector = tk.Frame(
            right,
            bg=COLORS["surface_alt"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        self._inspector.pack(fill=tk.X, pady=(10, 0))

        # Row 0: Name + Coords + Test Tap
        r0 = tk.Frame(self._inspector, bg=COLORS["surface_alt"])
        r0.pack(fill=tk.X, pady=(0, 6))

        tk.Label(r0, text="Step Name:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._step_name_entry = ttk.Entry(r0, textvariable=self._step_name_var, width=26)
        self._step_name_entry.pack(side=tk.LEFT, padx=(0, 12))
        self._step_name_entry.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        self._step_name_entry.bind("<KeyRelease>", lambda _e: self._apply_inspector_fields())
        self._step_name_entry.bind("<Return>", lambda _e: self._apply_inspector_fields())

        tk.Label(r0, textvariable=self._coords_var, bg=COLORS["surface_alt"], fg=COLORS["text_muted"], font=FONTS["mono"]).pack(
            side=tk.LEFT, padx=(0, 10)
        )
        tk.Label(r0, textvariable=self._roi_status_var, bg=COLORS["surface_alt"], fg=COLORS["roi"], font=FONTS["tiny"]).pack(
            side=tk.LEFT
        )

        self._test_tap_btn = ttk.Button(
            r0,
            text="Test Tap on Phone",
            style="Small.TButton",
            command=self._test_script_tap,
        )
        self._test_tap_btn.pack(side=tk.RIGHT)

        # Row 1: Dynamic step-type specific controls
        self._dyn_params = tk.Frame(self._inspector, bg=COLORS["surface_alt"])
        self._dyn_params.pack(fill=tk.X)

        # Sub-frame: Match threshold & params (Wait & Tap)
        self._match_row = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])
        tk.Label(self._match_row, text="Similarity:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._thresh_scale = ttk.Scale(
            self._match_row,
            from_=50.0,
            to=99.0,
            variable=self._threshold_var,
            command=self._on_threshold_changed,
            length=140,
        )
        self._thresh_scale.pack(side=tk.LEFT, padx=(0, 6))
        self._thresh_label = tk.Label(
            self._match_row,
            text="88%",
            bg=COLORS["surface_alt"],
            fg=COLORS["primary_hover"],
            font=FONTS["mono_bold"],
            width=5,
        )
        self._thresh_label.pack(side=tk.LEFT, padx=(0, 12))

        # Wait & Tap extras
        self._wait_extras = tk.Frame(self._match_row, bg=COLORS["surface_alt"])
        tk.Label(self._wait_extras, text="Post-Tap Delay (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_post = ttk.Spinbox(
            self._wait_extras,
            from_=0.0,
            to=120.0,
            increment=0.1,
            textvariable=self._post_delay_var,
            width=6,
            command=self._apply_inspector_fields,
        )
        sp_post.pack(side=tk.LEFT, padx=(0, 12))
        sp_post.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())

        tk.Label(self._wait_extras, text="Timeout (s, 0=∞):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_to = ttk.Spinbox(
            self._wait_extras,
            from_=0.0,
            to=3600.0,
            increment=1.0,
            textvariable=self._timeout_var,
            width=6,
            command=self._apply_inspector_fields,
        )
        sp_to.pack(side=tk.LEFT)
        sp_to.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())

        # Conditional / Loop panel (If / Else, If Held, While Loop) — 2 neat rows so nothing overflows
        self._cond_panel = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])

        cond_row1 = tk.Frame(self._cond_panel, bg=COLORS["surface_alt"])
        cond_row1.pack(fill=tk.X, pady=(0, 6))

        tk.Label(cond_row1, text="Check:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._match_source_combo = ttk.Combobox(
            cond_row1,
            textvariable=self._match_source_var,
            values=[label for label, _ in MATCH_SOURCE_LABELS],
            state="readonly",
            width=23,
        )
        self._match_source_combo.pack(side=tk.LEFT, padx=(0, 12))
        self._match_source_combo.bind("<<ComboboxSelected>>", self._on_match_source_changed)

        tk.Label(cond_row1, text="Similarity:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._cond_thresh_scale = ttk.Scale(
            cond_row1,
            from_=50.0,
            to=99.0,
            variable=self._threshold_var,
            command=self._on_threshold_changed,
            length=130,
        )
        self._cond_thresh_scale.pack(side=tk.LEFT, padx=(0, 6))
        self._cond_thresh_label = tk.Label(
            cond_row1,
            text="88%",
            bg=COLORS["surface_alt"],
            fg=COLORS["primary_hover"],
            font=FONTS["mono_bold"],
            width=5,
        )
        self._cond_thresh_label.pack(side=tk.LEFT)

        cond_row2 = tk.Frame(self._cond_panel, bg=COLORS["surface_alt"])
        cond_row2.pack(fill=tk.X)

        tk.Label(cond_row2, text="Check Timeout (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_chk = ttk.Spinbox(
            cond_row2,
            from_=0.0,
            to=120.0,
            increment=0.5,
            textvariable=self._check_timeout_var,
            width=5,
            command=self._apply_inspector_fields,
        )
        sp_chk.pack(side=tk.LEFT, padx=(0, 10))
        sp_chk.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        sp_chk.bind("<Return>", lambda _e: self._apply_inspector_fields())

        tk.Label(cond_row2, text="Hold (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_hold = ttk.Spinbox(
            cond_row2,
            from_=0.0,
            to=120.0,
            increment=0.5,
            textvariable=self._hold_duration_var,
            width=5,
            command=self._apply_inspector_fields,
        )
        sp_hold.pack(side=tk.LEFT, padx=(0, 10))
        sp_hold.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        sp_hold.bind("<Return>", lambda _e: self._apply_inspector_fields())

        # Max iterations (shown only for While Loop)
        self._while_max_wrap = tk.Frame(cond_row2, bg=COLORS["surface_alt"])
        tk.Label(self._while_max_wrap, text="Max Loops (0=∞):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_max = ttk.Spinbox(
            self._while_max_wrap,
            from_=0,
            to=9999,
            increment=1,
            textvariable=self._max_iter_var,
            width=5,
            command=self._apply_inspector_fields,
        )
        sp_max.pack(side=tk.LEFT, padx=(0, 10))
        sp_max.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        sp_max.bind("<Return>", lambda _e: self._apply_inspector_fields())

        self._quick_branch_tap_btn = ttk.Button(
            cond_row2,
            text="+ Add Tap at Spot to IF",
            style="Small.TButton",
            command=self._quick_add_tap_to_branch,
        )
        self._quick_branch_tap_btn.pack(side=tk.RIGHT)

        # Direct Tap row
        self._tap_row = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])
        tk.Label(self._tap_row, text="Post-Tap Delay (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        sp_tp = ttk.Spinbox(
            self._tap_row,
            from_=0.0,
            to=120.0,
            increment=0.1,
            textvariable=self._post_delay_var,
            width=7,
            command=self._apply_inspector_fields,
        )
        sp_tp.pack(side=tk.LEFT, padx=(0, 12))
        sp_tp.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        tk.Label(
            self._tap_row,
            text="Executes tap immediately without waiting for a screen match.",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
        ).pack(side=tk.LEFT)

        # Delay row
        self._delay_row = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])
        tk.Label(self._delay_row, text="Wait Duration (seconds):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        sp_dl = ttk.Spinbox(
            self._delay_row,
            from_=0.1,
            to=3600.0,
            increment=0.5,
            textvariable=self._delay_sec_var,
            width=8,
            command=self._apply_inspector_fields,
        )
        sp_dl.pack(side=tk.LEFT)
        sp_dl.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())

        # Stop Macro row
        self._stop_row = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])
        tk.Label(
            self._stop_row,
            text="Immediately stops the entire macro (including infinite or remaining loops) and marks the run Completed.",
            bg=COLORS["surface_alt"],
            fg=COLORS["danger_hover"],
            font=FONTS["small"],
            anchor="w",
        ).pack(fill=tk.X)

        # If OCR Region panel (2 neat rows)
        self._ocr_panel = tk.Frame(self._dyn_params, bg=COLORS["surface_alt"])

        ocr_row1 = tk.Frame(self._ocr_panel, bg=COLORS["surface_alt"])
        ocr_row1.pack(fill=tk.X, pady=(0, 6))

        tk.Label(ocr_row1, text="Read as:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._ocr_mode_combo = ttk.Combobox(
            ocr_row1,
            textvariable=self._ocr_mode_var,
            values=[label for label, _ in OCR_MODE_LABELS],
            state="readonly",
            width=9,
        )
        self._ocr_mode_combo.pack(side=tk.LEFT, padx=(0, 10))
        self._ocr_mode_combo.bind("<<ComboboxSelected>>", self._on_ocr_mode_changed)

        tk.Label(ocr_row1, text="Compare:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._ocr_op_combo = ttk.Combobox(
            ocr_row1,
            textvariable=self._ocr_op_var,
            values=list(NUMBER_OPERATORS),
            state="readonly",
            width=12,
        )
        self._ocr_op_combo.pack(side=tk.LEFT, padx=(0, 10))
        self._ocr_op_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_inspector_fields())

        tk.Label(ocr_row1, text="Target:", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        self._ocr_target_entry = ttk.Entry(ocr_row1, textvariable=self._ocr_target_var, width=18)
        self._ocr_target_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._ocr_target_entry.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        self._ocr_target_entry.bind("<KeyRelease>", lambda _e: self._apply_inspector_fields())
        self._ocr_target_entry.bind("<Return>", lambda _e: self._apply_inspector_fields())

        ocr_row2 = tk.Frame(self._ocr_panel, bg=COLORS["surface_alt"])
        ocr_row2.pack(fill=tk.X)

        tk.Label(ocr_row2, text="Check Timeout (s):", bg=COLORS["surface_alt"], fg=COLORS["text"], font=FONTS["small"]).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        sp_ocr_chk = ttk.Spinbox(
            ocr_row2,
            from_=0.0,
            to=120.0,
            increment=0.5,
            textvariable=self._check_timeout_var,
            width=5,
            command=self._apply_inspector_fields,
        )
        sp_ocr_chk.pack(side=tk.LEFT, padx=(0, 12))
        sp_ocr_chk.bind("<FocusOut>", lambda _e: self._apply_inspector_fields())
        sp_ocr_chk.bind("<Return>", lambda _e: self._apply_inspector_fields())

        self._ocr_case_cb = ttk.Checkbutton(
            ocr_row2,
            text="Case Sensitive",
            variable=self._ocr_case_var,
            style="CardAlt.TCheckbutton",
            command=self._apply_inspector_fields,
        )

        ttk.Button(
            ocr_row2,
            text="+ Add Stop Macro to IF",
            style="Small.TButton",
            command=self._quick_add_stop_to_if,
        ).pack(side=tk.RIGHT)

        self._populate_inspector(None)

    def _step_badge(self, step: ScriptStep) -> str:
        if step.step_type == STEP_IF_ELSE:
            if step.hold_duration > 0.0 or step.match_source == MATCH_SOURCE_STATIC:
                return "[IF HELD]"
            return "[IF / ELSE]"
        mapping = {
            STEP_WAIT_AND_TAP: "[WAIT & TAP]",
            STEP_IF_OCR: "[IF OCR]",
            STEP_WHILE: "[WHILE]",
            STEP_TAP: "[TAP]",
            STEP_DELAY: "[DELAY]",
            STEP_STOP_MACRO: "[STOP MACRO]",
        }
        return mapping.get(step.step_type, "[STEP]")

    def _step_detail_text(self, step: ScriptStep) -> str:
        if step.step_type == STEP_WAIT_AND_TAP:
            has_img = (
                step.pending_image is not None
                or self._storage.resolve_image_path(self._macro.id, step.reference_image) is not None
            )
            if not has_img:
                return "No screenshot!"
            return f">={step.threshold * 100:.0f}% | ({step.tap_x * 100:.0f}%,{step.tap_y * 100:.0f}%)"
        if step.step_type in (STEP_IF_ELSE, STEP_WHILE):
            if step.requires_reference_image():
                has_img = (
                    step.pending_image is not None
                    or self._storage.resolve_image_path(self._macro.id, step.reference_image) is not None
                )
                if not has_img:
                    return "No screenshot!"
            if step.match_source == MATCH_SOURCE_STATIC:
                return f"static {max(0.1, step.hold_duration):.1f}s | >={step.threshold * 100:.0f}%"
            if step.hold_duration > 0.0:
                return f"hold {step.hold_duration:.1f}s | >={step.threshold * 100:.0f}%"
            return f">={step.threshold * 100:.0f}% | {step.check_timeout:.1f}s"
        if step.step_type == STEP_IF_OCR:
            target = step.ocr_target.strip()
            if not target:
                return "Set target!"
            prefix = "num" if step.ocr_mode == OCR_MODE_NUMBER else "str"
            return f"{prefix} {step.ocr_operator} {target}"
        if step.step_type == STEP_TAP:
            return f"({step.tap_x * 100:.0f}%,{step.tap_y * 100:.0f}%)"
        if step.step_type == STEP_DELAY:
            return f"{step.delay_seconds:.1f}s"
        if step.step_type == STEP_STOP_MACRO:
            return "stops macro"
        return ""

    def _refresh_script_tree(self, select_step_id: Optional[str] = None) -> None:
        self._script_tree.delete(*self._script_tree.get_children())
        self._tree_meta.clear()
        select_iid: Optional[str] = None

        def _insert_list(parent_iid: str, steps: List[ScriptStep]) -> None:
            nonlocal select_iid
            for idx, step in enumerate(steps):
                tags: List[str] = []
                if step.requires_reference_image():
                    has_img = (
                        step.pending_image is not None
                        or self._storage.resolve_image_path(self._macro.id, step.reference_image) is not None
                    )
                    if not has_img:
                        tags.append("missing_img")
                elif step.step_type == STEP_IF_OCR and not step.ocr_target.strip():
                    tags.append("missing_img")
                elif step.step_type == STEP_STOP_MACRO:
                    tags.append("stop_step")

                iid = self._script_tree.insert(
                    parent_iid,
                    tk.END,
                    text=f"{self._step_badge(step)} {step.name}",
                    values=(self._step_detail_text(step),),
                    open=True,
                    tags=tuple(tags),
                )
                self._tree_meta[iid] = ("step", step, steps, idx)
                if select_step_id and step.id == select_step_id:
                    select_iid = iid

                if step.step_type in (STEP_IF_ELSE, STEP_IF_OCR):
                    if_iid = self._script_tree.insert(
                        iid,
                        tk.END,
                        text=f"IF (Matched) [{len(step.then_steps)}]",
                        values=("runs if condition true",),
                        open=True,
                        tags=("branch_if",),
                    )
                    self._tree_meta[if_iid] = ("branch", step, "then")
                    _insert_list(if_iid, step.then_steps)

                    else_iid = self._script_tree.insert(
                        iid,
                        tk.END,
                        text=f"ELSE (Not Matched) [{len(step.else_steps)}]",
                        values=("runs if condition false",),
                        open=True,
                        tags=("branch_else",),
                    )
                    self._tree_meta[else_iid] = ("branch", step, "else")
                    _insert_list(else_iid, step.else_steps)
                elif step.step_type == STEP_WHILE:
                    body_iid = self._script_tree.insert(
                        iid,
                        tk.END,
                        text=f"DO (While Matched) [{len(step.body_steps)}]",
                        values=("repeats while true",),
                        open=True,
                        tags=("branch_while",),
                    )
                    self._tree_meta[body_iid] = ("branch", step, "body")
                    _insert_list(body_iid, step.body_steps)

        _insert_list("", self._macro.script_steps)

        if select_iid:
            self._script_tree.selection_set(select_iid)
            self._script_tree.see(select_iid)
            self._on_script_tree_select()

    def _on_script_tree_select(self, _event: Optional[tk.Event] = None) -> None:
        if self._selected_step is not None and not self._updating_inspector:
            self._apply_inspector_fields()
        sel = self._script_tree.selection()
        if not sel:
            self._selected_step = None
            self._selected_target_list = self._macro.script_steps
            self._selected_insert_index = None
            self._target_hint_var.set("Adding to: Root Script")
            self._populate_inspector(None)
            return

        meta = self._tree_meta.get(sel[0])
        if not meta:
            return

        if meta[0] == "branch":
            parent_step: ScriptStep = meta[1]
            branch_kind: str = meta[2]
            self._selected_step = parent_step
            if branch_kind == "then":
                self._selected_target_list = parent_step.then_steps
                branch_label = "IF (Matched)"
            elif branch_kind == "else":
                self._selected_target_list = parent_step.else_steps
                branch_label = "ELSE (Not Matched)"
            else:
                self._selected_target_list = parent_step.body_steps
                branch_label = "DO (While Matched)"
            self._selected_insert_index = None
            self._target_hint_var.set(f"Adding to: {branch_label} of '{parent_step.name}'")
            self._populate_inspector(parent_step)
            return

        _, step, parent_list, idx = meta
        self._selected_step = step
        self._selected_target_list = parent_list
        self._selected_insert_index = idx + 1
        if parent_list is self._macro.script_steps:
            self._target_hint_var.set(f"Adding after: '{step.name}' (Root Script)")
        else:
            self._target_hint_var.set(f"Adding after: '{step.name}' (Inside Branch / Loop)")
        self._populate_inspector(step)

    def _add_script_step(self, step_type: str, preset_hold: bool = False) -> None:
        self._apply_inspector_fields()
        count = self._macro.step_count + 1
        if step_type == STEP_IF_ELSE and preset_hold:
            name = f"If Screen Held #{count}"
            hold_dur = 2.0
            chk_timeout = max(3.0, self._config.default_check_timeout)
        else:
            default_names = {
                STEP_WAIT_AND_TAP: f"Screen Tap #{count}",
                STEP_IF_ELSE: f"Check Condition #{count}",
                STEP_IF_OCR: f"If OCR Region #{count}",
                STEP_WHILE: f"While Loop #{count}",
                STEP_TAP: f"Direct Tap #{count}",
                STEP_DELAY: f"Wait #{count}",
                STEP_STOP_MACRO: "Stop Macro",
            }
            name = default_names.get(step_type, f"Step #{count}")
            hold_dur = 0.0
            chk_timeout = 1.5 if step_type == STEP_IF_OCR else self._config.default_check_timeout

        step = ScriptStep(
            step_type=step_type,
            name=name,
            threshold=self._config.default_threshold,
            post_delay=self._config.default_post_delay,
            check_timeout=chk_timeout,
            hold_duration=hold_dur,
        )

        target_list = self._selected_target_list
        if self._selected_insert_index is not None and 0 <= self._selected_insert_index <= len(target_list):
            target_list.insert(self._selected_insert_index, step)
        else:
            target_list.append(step)

        if step_type == STEP_IF_OCR:
            self._script_tool_var.set("draw_roi")

        self._refresh_script_tree(select_step_id=step.id)

    def _quick_add_stop_to_if(self) -> None:
        if self._selected_step is None or self._selected_step.step_type not in (STEP_IF_ELSE, STEP_IF_OCR):
            return
        parent_step = self._selected_step
        stop_step = ScriptStep(step_type=STEP_STOP_MACRO, name=f"Stop ({parent_step.name})")
        parent_step.then_steps.append(stop_step)
        self._refresh_script_tree(select_step_id=stop_step.id)
        self._set_feedback(f"Added Stop Macro inside IF branch of '{parent_step.name}'.", COLORS["success"])

    def _quick_add_tap_to_branch(self) -> None:
        if self._selected_step is None or self._selected_step.step_type not in (STEP_IF_ELSE, STEP_WHILE):
            return
        parent_step = self._selected_step
        ref_img = self._storage.load_step_image(self._macro.id, parent_step)
        tap_step = ScriptStep(
            step_type=STEP_TAP,
            name=f"Tap {parent_step.name}",
            tap_x=parent_step.tap_x,
            tap_y=parent_step.tap_y,
            post_delay=self._config.default_post_delay,
            pending_image=ref_img.copy() if ref_img is not None else None,
        )
        if parent_step.step_type == STEP_WHILE:
            parent_step.body_steps.append(tap_step)
            msg = f"Added tap step inside WHILE loop '{parent_step.name}'."
        else:
            parent_step.then_steps.append(tap_step)
            msg = f"Added tap step inside IF branch of '{parent_step.name}'."
        self._refresh_script_tree(select_step_id=tap_step.id)
        self._set_feedback(msg, COLORS["success"])

    def _move_script_step(self, delta: int) -> None:
        sel = self._script_tree.selection()
        if not sel:
            return
        meta = self._tree_meta.get(sel[0])
        if not meta or meta[0] != "step":
            return
        _, step, parent_list, idx = meta
        new_idx = idx + delta
        if 0 <= new_idx < len(parent_list):
            parent_list[idx], parent_list[new_idx] = parent_list[new_idx], parent_list[idx]
            self._refresh_script_tree(select_step_id=step.id)

    def _delete_script_step(self) -> None:
        sel = self._script_tree.selection()
        if not sel:
            return
        meta = self._tree_meta.get(sel[0])
        if not meta or meta[0] != "step":
            return
        _, step, parent_list, idx = meta
        if step.step_type in (STEP_IF_ELSE, STEP_IF_OCR) and (step.then_steps or step.else_steps):
            if not messagebox.askyesno(
                "Delete Conditional Step",
                f"Delete '{step.name}' and all steps inside its IF / ELSE branches?",
                parent=self,
            ):
                return
        if step.step_type == STEP_WHILE and step.body_steps:
            if not messagebox.askyesno(
                "Delete While Loop",
                f"Delete '{step.name}' and all steps inside its loop body?",
                parent=self,
            ):
                return
        parent_list.pop(idx)
        next_select_id = parent_list[min(idx, len(parent_list) - 1)].id if parent_list else None
        self._refresh_script_tree(select_step_id=next_select_id)
        if next_select_id is None:
            self._selected_step = None
            self._selected_target_list = self._macro.script_steps
            self._selected_insert_index = None
            self._target_hint_var.set("Adding to: Root Script")
            self._populate_inspector(None)

    def _populate_inspector(self, step: Optional[ScriptStep]) -> None:
        self._updating_inspector = True
        self._match_test_var.set("")

        # Hide all dynamic parameter sub-rows first
        self._match_row.pack_forget()
        self._wait_extras.pack_forget()
        self._cond_panel.pack_forget()
        self._while_max_wrap.pack_forget()
        self._ocr_panel.pack_forget()
        self._ocr_case_cb.pack_forget()
        self._tap_row.pack_forget()
        self._delay_row.pack_forget()
        self._stop_row.pack_forget()
        self._test_match_btn.configure(text="Test Match Live")

        if step is None:
            self._step_name_var.set("")
            self._coords_var.set("No step selected")
            self._roi_status_var.set("")
            self._script_canvas.set_image(None)
            self._script_canvas.set_primary_marker(None, None)
            self._script_canvas.set_roi(None)
            self._script_canvas.set_placeholder(
                "No step selected",
                "Add a Wait & Tap, If / Else, If Held, If OCR, or While step on the left to build your script.",
            )
            self._capture_btn.configure(state=tk.DISABLED)
            self._test_match_btn.configure(state=tk.DISABLED)
            self._test_tap_btn.configure(state=tk.DISABLED)
            self._clear_roi_btn.configure(state=tk.DISABLED)
            self._step_name_entry.configure(state=tk.DISABLED)
            self._updating_inspector = False
            return

        self._step_name_entry.configure(state=tk.NORMAL)
        self._step_name_var.set(step.name)
        pct = round(step.threshold * 100.0, 1)
        self._threshold_var.set(pct)
        self._thresh_label.configure(text=f"{pct:.0f}%")
        self._cond_thresh_label.configure(text=f"{pct:.0f}%")
        self._post_delay_var.set(f"{step.post_delay:.2f}")
        self._timeout_var.set(f"{step.timeout:.1f}")
        self._check_timeout_var.set(f"{step.check_timeout:.1f}")
        self._hold_duration_var.set(f"{step.hold_duration:.1f}")
        self._max_iter_var.set(str(step.max_iterations))
        self._match_source_var.set(MATCH_SOURCE_TO_LABEL.get(step.match_source, "Reference Screen"))
        self._ocr_mode_var.set(OCR_MODE_TO_LABEL.get(step.ocr_mode, "Number"))
        ops = list(NUMBER_OPERATORS if step.ocr_mode == OCR_MODE_NUMBER else STRING_OPERATORS)
        self._ocr_op_combo.configure(values=ops)
        self._ocr_op_var.set(step.ocr_operator if step.ocr_operator in ops else ops[0])
        self._ocr_target_var.set(step.ocr_target)
        self._ocr_case_var.set(step.ocr_case_sensitive)
        self._delay_sec_var.set(f"{step.delay_seconds:.1f}")

        img = self._storage.load_step_image(self._macro.id, step)
        self._script_canvas.set_image(img)
        is_cond = step.step_type in (STEP_IF_ELSE, STEP_WHILE)
        has_roi = step.step_type in (STEP_WAIT_AND_TAP, STEP_IF_ELSE, STEP_IF_OCR, STEP_WHILE)
        self._script_canvas.set_roi(step.roi if has_roi else None)

        if step.step_type == STEP_DELAY:
            self._script_canvas.set_primary_marker(None, None)
            self._script_canvas.set_placeholder(
                f"Delay Step: {step.delay_seconds:.1f}s",
                "Pauses script execution for the configured duration before moving to the next step.",
            )
            self._capture_btn.configure(state=tk.DISABLED)
            self._test_match_btn.configure(state=tk.DISABLED)
            self._test_tap_btn.configure(state=tk.DISABLED)
            self._clear_roi_btn.configure(state=tk.DISABLED)
            self._coords_var.set("No tap")
            self._roi_status_var.set("")
            self._delay_row.pack(fill=tk.X)
        elif step.step_type == STEP_STOP_MACRO:
            self._script_canvas.set_primary_marker(None, None)
            self._script_canvas.set_placeholder(
                "Stop Macro Action",
                "Place inside an IF or IF OCR branch to stop farming automatically once your target is reached.",
            )
            self._capture_btn.configure(state=tk.DISABLED)
            self._test_match_btn.configure(state=tk.DISABLED)
            self._test_tap_btn.configure(state=tk.DISABLED)
            self._clear_roi_btn.configure(state=tk.DISABLED)
            self._coords_var.set("Stops macro")
            self._roi_status_var.set("")
            self._stop_row.pack(fill=tk.X)
        elif step.step_type == STEP_IF_OCR:
            self._capture_btn.configure(state=tk.NORMAL)
            self._test_match_btn.configure(text="Test OCR Live", state=tk.NORMAL)
            self._test_tap_btn.configure(state=tk.DISABLED)
            self._clear_roi_btn.configure(state=tk.NORMAL)
            self._script_canvas.set_primary_marker(None, None)
            self._coords_var.set(f"OCR: {get_ocr_backend()}")
            self._update_roi_label(step)
            if img is None:
                self._script_canvas.set_placeholder(
                    "If OCR Region — Capture a screenshot to draw the text/score region",
                    "Click 'Capture Screenshot', select 'Draw Match Region (ROI)', drag a box around the score/text, "
                    "then enter your target value below and click 'Test OCR Live'.",
                )
            self._ocr_panel.pack(fill=tk.X)
            if step.ocr_mode == OCR_MODE_STRING:
                self._ocr_case_cb.pack(side=tk.LEFT, padx=(0, 8))
            self._script_tool_var.set("draw_roi")
        else:
            self._capture_btn.configure(state=tk.NORMAL)
            self._test_tap_btn.configure(state=tk.NORMAL)

            if img is not None:
                px = int(round(step.tap_x * img.width))
                py = int(round(step.tap_y * img.height))
                marker_label = f"Spot ({px}, {py})" if is_cond else f"Tap ({px}, {py})"
                self._script_canvas.set_primary_marker(step.tap_x, step.tap_y, label=marker_label)
                self._coords_var.set(f"Tap: ({px}, {py})")
            else:
                self._script_canvas.set_primary_marker(None, None)
                self._coords_var.set(f"Tap: ({step.tap_x * 100:.0f}%, {step.tap_y * 100:.0f}%)")
                if is_cond and step.match_source == MATCH_SOURCE_STATIC:
                    self._script_canvas.set_placeholder(
                        "Static Screen Hold Mode (No screenshot required)",
                        "Checks whether the live screen stays unchanged for Hold (s). "
                        "Optionally capture a screenshot only if you want to draw a custom Match Region (ROI).",
                    )
                else:
                    self._script_canvas.set_placeholder(
                        "No screenshot captured yet",
                        "Navigate your phone to the target game screen and click 'Capture Screenshot' above.",
                    )

            if step.step_type == STEP_WAIT_AND_TAP:
                self._test_match_btn.configure(state=tk.NORMAL if img is not None else tk.DISABLED)
                self._clear_roi_btn.configure(state=tk.NORMAL)
                self._update_roi_label(step)
                self._match_row.pack(fill=tk.X)
                self._wait_extras.pack(side=tk.LEFT)
            elif is_cond:
                can_test = (step.match_source == MATCH_SOURCE_REFERENCE) and (img is not None)
                self._test_match_btn.configure(state=tk.NORMAL if can_test else tk.DISABLED)
                self._clear_roi_btn.configure(state=tk.NORMAL)
                self._update_roi_label(step)
                self._cond_panel.pack(fill=tk.X)
                if step.step_type == STEP_WHILE:
                    self._while_max_wrap.pack(side=tk.LEFT)
                    self._quick_branch_tap_btn.configure(text="+ Add Tap at Spot to Loop")
                else:
                    self._quick_branch_tap_btn.configure(text="+ Add Tap at Spot to IF")
            else:
                # STEP_TAP
                self._test_match_btn.configure(state=tk.DISABLED)
                self._clear_roi_btn.configure(state=tk.DISABLED)
                self._roi_status_var.set("No screen match required")
                self._tap_row.pack(fill=tk.X)

        self._on_script_tool_changed()
        self._updating_inspector = False

    def _update_roi_label(self, step: ScriptStep) -> None:
        if step.roi is not None and step.roi.is_valid():
            w_pct = (step.roi.x2 - step.roi.x1) * 100.0
            h_pct = (step.roi.y2 - step.roi.y1) * 100.0
            self._roi_status_var.set(f"Region: Custom ROI ({w_pct:.0f}% x {h_pct:.0f}%)")
        else:
            self._roi_status_var.set("Region: Full Screen")

    def _on_script_tool_changed(self) -> None:
        if self._selected_step is None or self._selected_step.step_type in (STEP_DELAY, STEP_STOP_MACRO):
            self._script_canvas.set_interaction_mode("none")
            return
        if self._selected_step.step_type == STEP_IF_OCR:
            self._script_canvas.set_interaction_mode("draw_roi")
            return
        tool = self._script_tool_var.get()
        if tool == "draw_roi" and self._selected_step.step_type in (STEP_WAIT_AND_TAP, STEP_IF_ELSE, STEP_WHILE):
            self._script_canvas.set_interaction_mode("draw_roi")
        else:
            self._script_canvas.set_interaction_mode("pick_point")

    def _on_ocr_mode_changed(self, _event: tk.Event) -> None:
        if self._updating_inspector or self._selected_step is None:
            return
        mode = OCR_LABEL_TO_MODE.get(self._ocr_mode_var.get(), OCR_MODE_NUMBER)
        self._selected_step.ocr_mode = mode
        ops = list(NUMBER_OPERATORS if mode == OCR_MODE_NUMBER else STRING_OPERATORS)
        self._ocr_op_combo.configure(values=ops)
        if self._selected_step.ocr_operator not in ops:
            self._selected_step.ocr_operator = ops[0]
            self._ocr_op_var.set(ops[0])
        if mode == OCR_MODE_STRING:
            self._ocr_case_cb.pack(side=tk.LEFT, padx=(0, 8))
        else:
            self._ocr_case_cb.pack_forget()
        self._update_selected_tree_row()

    def _on_match_source_changed(self, _event: tk.Event) -> None:
        if self._updating_inspector or self._selected_step is None:
            return
        source = MATCH_LABEL_TO_SOURCE.get(self._match_source_var.get(), MATCH_SOURCE_REFERENCE)
        self._selected_step.match_source = source
        if source == MATCH_SOURCE_STATIC and self._selected_step.hold_duration <= 0.0:
            self._selected_step.hold_duration = 2.0
            self._hold_duration_var.set("2.0")
        self._refresh_script_tree(select_step_id=self._selected_step.id)

    def _on_threshold_changed(self, _value: str) -> None:
        if self._updating_inspector or self._selected_step is None:
            return
        val = float(self._threshold_var.get())
        self._thresh_label.configure(text=f"{val:.0f}%")
        self._cond_thresh_label.configure(text=f"{val:.0f}%")
        self._selected_step.threshold = max(0.30, min(0.995, val / 100.0))
        self._update_selected_tree_row()

    def _apply_inspector_fields(self) -> None:
        if self._updating_inspector or self._selected_step is None:
            return
        step = self._selected_step
        new_name = self._step_name_var.get().strip()
        if new_name:
            step.name = new_name

        try:
            step.post_delay = max(0.0, float(self._post_delay_var.get()))
        except ValueError:
            pass
        try:
            step.timeout = max(0.0, float(self._timeout_var.get()))
        except ValueError:
            pass
        try:
            step.check_timeout = max(0.0, float(self._check_timeout_var.get()))
        except ValueError:
            pass
        try:
            step.hold_duration = max(0.0, float(self._hold_duration_var.get()))
        except ValueError:
            pass
        try:
            step.max_iterations = max(0, int(self._max_iter_var.get()))
        except ValueError:
            pass
        try:
            step.delay_seconds = max(0.0, float(self._delay_sec_var.get()))
        except ValueError:
            pass
        if step.step_type == STEP_IF_OCR:
            step.ocr_mode = OCR_LABEL_TO_MODE.get(self._ocr_mode_var.get(), OCR_MODE_NUMBER)
            step.ocr_operator = self._ocr_op_var.get() or (">=" if step.ocr_mode == OCR_MODE_NUMBER else "contains")
            step.ocr_target = self._ocr_target_var.get()
            step.ocr_case_sensitive = bool(self._ocr_case_var.get())
        self._update_selected_tree_row()

    def _update_selected_tree_row(self) -> None:
        if self._selected_step is None:
            return
        target_id = self._selected_step.id
        for iid, meta in self._tree_meta.items():
            if meta[0] == "step" and meta[1].id == target_id:
                step = meta[1]
                self._script_tree.item(
                    iid,
                    text=f"{self._step_badge(step)} {step.name}",
                    values=(self._step_detail_text(step),),
                )
                break

    def _capture_step_screenshot(self) -> None:
        step = self._selected_step
        if step is None or step.step_type in (STEP_DELAY, STEP_STOP_MACRO):
            return
        if not self._get_serial():
            messagebox.showwarning("No Device", "No Android device connected.", parent=self)
            return

        self._capture_btn.configure(state=tk.DISABLED, text="Capturing...")

        def _worker() -> None:
            try:
                frame = self._stream.capture_fresh_frame()
                self.after(0, lambda: self._on_screenshot_captured(step, frame.image, None))
            except AdbError as exc:
                self.after(0, lambda err=str(exc): self._on_screenshot_captured(step, None, err))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_screenshot_captured(self, step: ScriptStep, image: Optional[Image.Image], error: Optional[str]) -> None:
        if not self.winfo_exists():
            return
        self._capture_btn.configure(state=tk.NORMAL, text="Capture Screenshot")
        if error or image is None:
            messagebox.showerror("Capture Failed", f"Could not capture screenshot:\n{error}", parent=self)
            return

        step.pending_image = image
        self._macro.ref_width = image.width
        self._macro.ref_height = image.height
        self._set_feedback(f"Captured {image.width}x{image.height} screenshot for '{step.name}'.", COLORS["primary_hover"])
        self._refresh_script_tree(select_step_id=step.id)

    def _on_script_canvas_tap(self, nx: float, ny: float, px: int, py: int) -> None:
        if self._selected_step is None:
            return
        self._selected_step.tap_x = nx
        self._selected_step.tap_y = ny
        self._coords_var.set(f"Tap: ({px}, {py})")
        marker_label = (
            f"Spot ({px}, {py})"
            if self._selected_step.step_type in (STEP_IF_ELSE, STEP_WHILE)
            else f"Tap ({px}, {py})"
        )
        self._script_canvas.set_primary_marker(nx, ny, label=marker_label)
        self._update_selected_tree_row()

    def _on_script_roi_changed(self, roi: Optional[ROI]) -> None:
        if self._selected_step is None:
            return
        self._selected_step.roi = roi
        self._update_roi_label(self._selected_step)
        if self._selected_step.step_type == STEP_IF_OCR:
            self._match_test_var.set("OCR region updated. Click 'Test OCR Live' to check the reading.")
        else:
            self._match_test_var.set("Custom match region updated. Click 'Test Match Live' to verify.")

    def _clear_step_roi(self) -> None:
        if self._selected_step is None:
            return
        self._selected_step.roi = None
        self._script_canvas.set_roi(None)
        self._update_roi_label(self._selected_step)

    def _test_step_match_live(self) -> None:
        step = self._selected_step
        if step is None:
            return
        if step.step_type == STEP_IF_OCR:
            self._apply_inspector_fields()
            self._test_ocr_step(step)
            return
        ref_img = self._storage.load_step_image(self._macro.id, step)
        if ref_img is None:
            self._match_test_var.set("Capture a screenshot for this step first.")
            self._match_test_label.configure(fg=COLORS["warning"])
            return
        frame = self._stream.get_latest_frame()
        if frame is None:
            self._match_test_var.set("No live frame available yet from the phone.")
            self._match_test_label.configure(fg=COLORS["warning"])
            return

        score = compare_images(frame.image, ref_img, roi=step.roi)
        matched = score >= step.threshold
        verdict = "MATCH" if matched else "NO MATCH"
        self._match_test_var.set(
            f"Live Screen Similarity: {score * 100:.1f}%  (Threshold: {step.threshold * 100:.0f}%)  ->  {verdict}"
        )
        self._match_test_label.configure(fg=COLORS["success"] if matched else COLORS["danger"])

    def _test_ocr_step(self, step: ScriptStep) -> None:
        frame = self._stream.get_latest_frame()
        source_label = "live screen"
        target_img = frame.image if frame is not None else self._storage.load_step_image(self._macro.id, step)
        if frame is None and target_img is not None:
            source_label = "captured screenshot"
        if target_img is None:
            self._match_test_var.set("No live frame or captured screenshot available to run OCR.")
            self._match_test_label.configure(fg=COLORS["warning"])
            return

        self._test_match_btn.configure(state=tk.DISABLED, text="Reading...")
        self._match_test_var.set(f"Running OCR on {source_label}...")
        self._match_test_label.configure(fg=COLORS["primary_hover"])

        roi = step.roi
        mode = step.ocr_mode
        op = step.ocr_operator
        target = step.ocr_target
        case_sens = step.ocr_case_sensitive

        def _worker() -> None:
            try:
                raw_text = read_region_text(target_img, roi=roi, numeric_hint=(mode == OCR_MODE_NUMBER))
                if target.strip():
                    matched, detail = evaluate_ocr_condition(raw_text, mode, op, target, case_sens)
                    verdict = "MATCH" if matched else "NO MATCH"
                    msg = f"OCR ({source_label}): \"{raw_text}\"  ->  {detail}  ->  {verdict}"
                    color = COLORS["success"] if matched else COLORS["danger"]
                else:
                    msg = f"OCR ({source_label}): \"{raw_text or '<empty>'}\"  (set a Target to compare)"
                    color = COLORS["primary_hover"]
            except Exception as exc:
                msg = f"OCR error: {exc}"
                color = COLORS["danger"]

            def _apply() -> None:
                if not self.winfo_exists():
                    return
                if self._selected_step is not None and self._selected_step.step_type == STEP_IF_OCR:
                    self._test_match_btn.configure(state=tk.NORMAL, text="Test OCR Live")
                self._match_test_var.set(msg)
                self._match_test_label.configure(fg=color)

            self.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _test_script_tap(self) -> None:
        serial = self._get_serial()
        step = self._selected_step
        if not serial or step is None or step.step_type in (STEP_DELAY, STEP_STOP_MACRO, STEP_IF_OCR):
            return
        frame = self._stream.get_latest_frame()
        if frame is not None:
            w, h = frame.width, frame.height
        else:
            w, h = self._script_canvas.get_image_size()
        if w <= 0 or h <= 0:
            return
        px = int(round(step.tap_x * w))
        py = int(round(step.tap_y * h))
        self._input.send_tap(serial, px, py, screen_w=w, screen_h=h)
        self._set_feedback(f"Sent test tap ({px}, {py}) to phone.", COLORS["primary_hover"])
