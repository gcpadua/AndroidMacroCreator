"""Main application window coordinating ADB device discovery, connection screen, and 2-tab workspace."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Dict, List, Optional

from src import __version__
from src.adb.client import AdbClient, AdbError, AdbNotFoundError, DeviceInfo
from src.adb.stream import InputDispatcher, ScreenStream
from src.config import AppConfig, get_bundle_dir
from src.core.models import Macro
from src.core.runner import MacroRunner
from src.core.storage import MacroStorage
from src.ui.connection_view import ConnectionView
from src.ui.creator_tab import CreatorTab
from src.ui.runner_tab import RunnerTab
from src.ui.theme import COLORS, FONTS, apply_dark_theme


CAPTURE_MODE_OPTIONS = [
    ("scrcpy (Low Latency)", "scrcpy"),
    ("ADB Auto (Fallback)", "adb_auto"),
    ("ADB PNG", "png"),
    ("ADB Raw", "raw"),
]
CAPTURE_LABEL_TO_MODE = {label: mode for label, mode in CAPTURE_MODE_OPTIONS}
CAPTURE_MODE_TO_LABEL = {mode: label for label, mode in CAPTURE_MODE_OPTIONS}


class AndroidMacroApp:
    """Top-level Tkinter application controller."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"Android Macro Creator v{__version__}")
        self.root.geometry("1220x780")
        self.root.minsize(960, 640)
        apply_dark_theme(self.root)
        self._apply_window_icon()

        self.config = AppConfig.load()
        self.adb = AdbClient(custom_adb_path=self.config.adb_path)
        self.storage = MacroStorage(self.config.resolved_macros_dir())
        self.stream = ScreenStream(
            self.adb,
            interval_ms=self.config.stream_interval_ms,
            capture_mode=self.config.capture_mode,
            scrcpy_server_path=self.config.scrcpy_server_path,
            ffmpeg_path=self.config.ffmpeg_path,
            scrcpy_max_size=self.config.scrcpy_max_size,
            scrcpy_max_fps=self.config.scrcpy_max_fps,
        )
        self.input_dispatcher = InputDispatcher(self.adb, screen_stream=self.stream)
        self.runner = MacroRunner(self.adb, self.stream, self.storage)

        # Device monitoring state
        self._monitor_lock = threading.Lock()
        self._monitor_stop = threading.Event()
        self._monitor_wake = threading.Event()
        self._latest_adb_available = self.adb.is_available()
        self._latest_adb_path = self.adb.adb_path
        self._latest_devices: List[DeviceInfo] = []
        self._latest_error = ""
        self._active_serial: Optional[str] = None
        self._device_display_to_serial: Dict[str, str] = {}
        self._last_rendered_frame_id = -1
        self._showing_workspace = False

        # Root container
        self._container = tk.Frame(self.root, bg=COLORS["bg"])
        self._container.pack(fill=tk.BOTH, expand=True)

        # View 1: Waiting for device connection screen
        self._connection_view = ConnectionView(
            self._container,
            on_check_now=self._trigger_device_check,
            on_restart_adb=self._restart_adb_async,
            on_select_adb_path=self._set_custom_adb_path,
        )

        # View 2: Main 2-tab workspace (shown once an authorized device is connected)
        self._workspace_view = tk.Frame(self._container, bg=COLORS["bg"])
        self._build_workspace(self._workspace_view)

        # Start showing ConnectionView until first poll confirms device
        self._connection_view.pack(fill=tk.BOTH, expand=True)

        # Start background workers
        self.stream.start()
        self._monitor_thread = threading.Thread(
            target=self._device_monitor_loop,
            name="DeviceMonitor",
            daemon=True,
        )
        self._monitor_thread.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._ui_tick()

    def _apply_window_icon(self) -> None:
        icon_path = get_bundle_dir() / "assets" / "icon.png"
        if not icon_path.is_file():
            return
        try:
            self._window_icon = tk.PhotoImage(file=str(icon_path))
            self.root.iconphoto(True, self._window_icon)
        except tk.TclError:
            pass

    def _build_workspace(self, parent: tk.Frame) -> None:
        # Top device & stream bar
        topbar = tk.Frame(
            parent,
            bg=COLORS["surface"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        topbar.pack(fill=tk.X)

        dot = tk.Canvas(topbar, width=10, height=10, bg=COLORS["surface"], highlightthickness=0)
        dot.create_oval(1, 1, 9, 9, fill=COLORS["success"], outline="")
        dot.pack(side=tk.LEFT, padx=(0, 6))

        tk.Label(
            topbar,
            text="Connected Device:",
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["small"],
        ).pack(side=tk.LEFT, padx=(0, 6))

        self._device_var = tk.StringVar(value="")
        self._device_combo = ttk.Combobox(
            topbar,
            textvariable=self._device_var,
            state="readonly",
            width=28,
        )
        self._device_combo.pack(side=tk.LEFT, padx=(0, 12))
        self._device_combo.bind("<<ComboboxSelected>>", self._on_device_combo_changed)

        # Live backend status pill
        self._backend_pill = tk.Label(
            topbar,
            text="Connecting stream...",
            bg=COLORS["surface_alt"],
            fg=COLORS["text_muted"],
            font=FONTS["tiny"],
            padx=8,
            pady=3,
        )
        self._backend_pill.pack(side=tk.LEFT)

        # Right side stream controls
        initial_mode_label = CAPTURE_MODE_TO_LABEL.get(self.config.capture_mode, "scrcpy (Low Latency)")
        self._capture_mode_var = tk.StringVar(value=initial_mode_label)
        self._fps_var = tk.StringVar(value=self._fps_to_label(self.config.scrcpy_max_fps))

        fps_combo = ttk.Combobox(
            topbar,
            textvariable=self._fps_var,
            values=["30 FPS (Smooth)", "20 FPS (Balanced)", "15 FPS (Low CPU)"],
            state="readonly",
            width=17,
        )
        fps_combo.pack(side=tk.RIGHT)
        fps_combo.bind("<<ComboboxSelected>>", self._on_stream_settings_changed)

        tk.Label(
            topbar,
            text="Speed:",
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["small"],
        ).pack(side=tk.RIGHT, padx=(12, 4))

        mode_combo = ttk.Combobox(
            topbar,
            textvariable=self._capture_mode_var,
            values=[label for label, _ in CAPTURE_MODE_OPTIONS],
            state="readonly",
            width=20,
        )
        mode_combo.pack(side=tk.RIGHT)
        mode_combo.bind("<<ComboboxSelected>>", self._on_stream_settings_changed)

        tk.Label(
            topbar,
            text="Stream:",
            bg=COLORS["surface"],
            fg=COLORS["text_muted"],
            font=FONTS["small"],
        ).pack(side=tk.RIGHT, padx=(10, 4))

        # 2-Tab Notebook
        self._notebook = ttk.Notebook(parent)
        self._notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=(6, 0))

        self._creator_tab = CreatorTab(
            self._notebook,
            config=self.config,
            storage=self.storage,
            screen_stream=self.stream,
            input_dispatcher=self.input_dispatcher,
            get_device_serial=self._get_active_serial,
            on_macro_saved=self._on_macro_saved,
        )
        self._runner_tab = RunnerTab(
            self._notebook,
            storage=self.storage,
            runner=self.runner,
            get_device_serial=self._get_active_serial,
            on_edit_macro=self._open_macro_in_creator,
        )

        self._notebook.add(self._creator_tab, text="  Create Macros  ")
        self._notebook.add(self._runner_tab, text="  Run Macros  ")
        self._notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    def _on_tab_changed(self, _event: tk.Event) -> None:
        frame = self.stream.get_latest_frame()
        if frame is not None:
            self._push_frame_to_active_tab(frame)

    def _push_frame_to_active_tab(self, frame) -> None:
        active_tab = self._notebook.select()
        if active_tab == str(self._creator_tab):
            self._creator_tab.update_live_frame(frame)
        elif active_tab == str(self._runner_tab):
            self._runner_tab.update_live_frame(frame)

    def _fps_to_label(self, fps: int) -> str:
        if fps >= 25:
            return "30 FPS (Smooth)"
        if fps <= 16:
            return "15 FPS (Low CPU)"
        return "20 FPS (Balanced)"

    def _label_to_fps_and_interval(self, label: str) -> tuple[int, int]:
        if "30" in label:
            return 30, 120
        if "15" in label:
            return 15, 350
        return 20, 200

    def _get_active_serial(self) -> Optional[str]:
        return self._active_serial

    def _on_stream_settings_changed(self, _event: tk.Event) -> None:
        mode = CAPTURE_LABEL_TO_MODE.get(self._capture_mode_var.get(), "scrcpy")
        fps, interval = self._label_to_fps_and_interval(self._fps_var.get())
        self.config.capture_mode = mode
        self.config.scrcpy_max_fps = fps
        self.config.stream_interval_ms = interval
        self.config.save()
        self.stream.set_capture_mode(mode)
        self.stream.set_scrcpy_fps(fps)
        self.stream.set_interval_ms(interval)

    def _on_device_combo_changed(self, _event: tk.Event) -> None:
        chosen_display = self._device_var.get()
        new_serial = self._device_display_to_serial.get(chosen_display)
        if new_serial and new_serial != self._active_serial:
            if self.runner.is_running():
                self.runner.stop(wait_timeout=1.0)
            self._active_serial = new_serial
            self.stream.set_device(new_serial)
            self._last_rendered_frame_id = -1

    def _on_macro_saved(self, macro: Macro) -> None:
        self._runner_tab.refresh_macro_list(select_macro_id=macro.id)

    def _open_macro_in_creator(self, macro: Macro) -> None:
        self._creator_tab.load_macro_for_editing(macro)
        self._notebook.select(self._creator_tab)

    def _trigger_device_check(self) -> None:
        self._monitor_wake.set()

    def _restart_adb_async(self) -> None:
        def _worker() -> None:
            try:
                self.adb.restart_server()
            except AdbError as exc:
                with self._monitor_lock:
                    self._latest_error = str(exc)
            finally:
                self._monitor_wake.set()

        threading.Thread(target=_worker, daemon=True).start()

    def _set_custom_adb_path(self, path: str) -> None:
        resolved = self.adb.set_adb_path(path)
        if resolved:
            self.config.adb_path = resolved
            self.config.save()
        else:
            messagebox.showwarning("Invalid ADB Path", f"File not found:\n{path}", parent=self.root)
        self._monitor_wake.set()

    def _device_monitor_loop(self) -> None:
        while not self._monitor_stop.is_set():
            adb_path = self.adb.adb_path
            available = adb_path is not None
            devices: List[DeviceInfo] = []
            err = ""
            if available:
                try:
                    devices = self.adb.list_devices()
                except AdbNotFoundError as exc:
                    available = False
                    adb_path = None
                    err = str(exc)
                except AdbError as exc:
                    err = str(exc)

            with self._monitor_lock:
                self._latest_adb_available = available
                self._latest_adb_path = adb_path
                self._latest_devices = devices
                self._latest_error = err

            self._monitor_wake.wait(timeout=1.5)
            self._monitor_wake.clear()

    def _update_backend_pill(self) -> None:
        backend = self.stream.active_backend
        detail = self.stream.backend_detail
        if backend == "scrcpy":
            self._backend_pill.configure(text=f"● {detail}", bg=COLORS["surface_alt"], fg=COLORS["success"])
        elif backend == "adb":
            self._backend_pill.configure(text=f"● {detail}", bg=COLORS["surface_alt"], fg=COLORS["warning"])
        else:
            self._backend_pill.configure(text="Connecting stream...", bg=COLORS["surface_alt"], fg=COLORS["text_muted"])

    def _ui_tick(self) -> None:
        if self._monitor_stop.is_set():
            return

        with self._monitor_lock:
            adb_avail = self._latest_adb_available
            adb_path = self._latest_adb_path
            devices = list(self._latest_devices)
            err = self._latest_error

        authorized = [d for d in devices if d.is_authorized]

        if not authorized:
            if self._showing_workspace:
                if self.runner.is_running():
                    self.runner.stop()
                self._active_serial = None
                self.stream.set_device(None)
                self._workspace_view.pack_forget()
                self._connection_view.pack(fill=tk.BOTH, expand=True)
                self._showing_workspace = False
            self._connection_view.update_connection_state(adb_avail, adb_path, devices, err)
        else:
            if not self._showing_workspace:
                self._connection_view.pack_forget()
                self._workspace_view.pack(fill=tk.BOTH, expand=True)
                self._showing_workspace = True

            # Update device dropdown list
            self._device_display_to_serial = {d.display_name: d.serial for d in authorized}
            displays = list(self._device_display_to_serial.keys())
            if list(self._device_combo.cget("values")) != displays:
                self._device_combo.configure(values=displays)

            serials = [d.serial for d in authorized]
            if self._active_serial not in serials:
                self._active_serial = authorized[0].serial
                self._device_var.set(authorized[0].display_name)
                self.stream.set_device(self._active_serial)
                self._last_rendered_frame_id = -1
            else:
                for d in authorized:
                    if d.serial == self._active_serial and self._device_var.get() != d.display_name:
                        self._device_var.set(d.display_name)

            self._update_backend_pill()

            # Push new screen frame only to the currently visible tab at up to ~33 FPS
            frame = self.stream.get_latest_frame()
            if frame is not None and frame.frame_id != self._last_rendered_frame_id:
                self._last_rendered_frame_id = frame.frame_id
                self._push_frame_to_active_tab(frame)

            # Update Runner timeline & controls
            self._runner_tab.update_runner_status(self.runner.get_status())

        # ~33 Hz UI refresh for low-latency live preview & tap responsiveness
        self.root.after(30, self._ui_tick)

    def _on_close(self) -> None:
        self._monitor_stop.set()
        self._monitor_wake.set()
        self.runner.stop(wait_timeout=1.5)
        self.stream.stop()
        self.input_dispatcher.stop()
        self.root.destroy()


def run_app() -> None:
    root = tk.Tk()
    AndroidMacroApp(root)
    root.mainloop()
