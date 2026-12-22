"""Interactive aspect-ratio-preserving Android screen canvas widget."""

from __future__ import annotations

import math
import time
import tkinter as tk
from typing import Callable, Optional, Tuple

from PIL import Image, ImageTk

from src.core.models import ROI
from src.ui.theme import COLORS, FONTS


class ScreenCanvas(tk.Frame):
    """Displays a phone screenshot or live feed with coordinate mapping and visual overlays.

    Supported `interaction_mode` values:
      - "none": display only (used in Runner tab)
      - "tap_or_swipe": click triggers `on_tap`, drag triggers `on_swipe` (used in Live Recorder)
      - "pick_point": click sets tap point marker and calls `on_tap` (used in Scripted Builder)
      - "draw_roi": drag draws a normalized ROI box and calls `on_roi_changed` (used in Scripted Builder)
    """

    def __init__(
        self,
        parent: tk.Misc,
        interaction_mode: str = "none",
        on_tap: Optional[Callable[[float, float, int, int], None]] = None,
        on_swipe: Optional[Callable[[float, float, float, float, int, int, int, int, int], None]] = None,
        on_roi_changed: Optional[Callable[[Optional[ROI]], None]] = None,
        placeholder_title: str = "Waiting for device screen...",
        placeholder_subtitle: str = "Frames will appear automatically once connected.",
    ) -> None:
        super().__init__(parent, bg=COLORS["border"], padx=2, pady=2)
        self._interaction_mode = interaction_mode
        self._on_tap = on_tap
        self._on_swipe = on_swipe
        self._on_roi_changed = on_roi_changed
        self._placeholder_title = placeholder_title
        self._placeholder_subtitle = placeholder_subtitle

        self._canvas = tk.Canvas(
            self,
            bg=COLORS["canvas_bg"],
            highlightthickness=0,
            bd=0,
            cursor="crosshair" if interaction_mode != "none" else "arrow",
        )
        self._canvas.pack(fill=tk.BOTH, expand=True)

        self._source_image: Optional[Image.Image] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._last_render_size: Tuple[int, int] = (0, 0)
        self._image_rect: Optional[Tuple[int, int, int, int]] = None  # left, top, width, height
        self._image_item_id: Optional[int] = None
        self._border_item_id: Optional[int] = None
        self._frame_dirty = False

        # Overlay states
        self._primary_marker: Optional[Tuple[float, float, str, str]] = None
        self._secondary_marker: Optional[Tuple[float, float, str, str]] = None
        self._roi: Optional[ROI] = None
        self._draft_roi: Optional[ROI] = None
        self._ripple: Optional[Tuple[float, float, float, str]] = None  # x, y, expire_ts, color

        # Pointer tracking
        self._press_canvas: Optional[Tuple[int, int]] = None
        self._press_norm: Optional[Tuple[float, float]] = None
        self._press_time: float = 0.0

        self._canvas.bind("<Configure>", self._on_configure)
        self._canvas.bind("<ButtonPress-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)

    def set_interaction_mode(self, mode: str) -> None:
        self._interaction_mode = mode
        cursor = "arrow" if mode == "none" else ("tcross" if mode == "draw_roi" else "crosshair")
        self._canvas.configure(cursor=cursor)

    def set_recording_highlight(self, active: bool) -> None:
        self.configure(bg=COLORS["danger"] if active else COLORS["border"])

    def set_placeholder(self, title: str, subtitle: str = "") -> None:
        self._placeholder_title = title
        self._placeholder_subtitle = subtitle
        if self._source_image is None:
            self._redraw()

    def set_image(self, image: Optional[Image.Image]) -> None:
        self._source_image = image
        self._frame_dirty = True
        self._redraw()

    def get_image_size(self) -> Tuple[int, int]:
        if self._source_image is None:
            return (0, 0)
        return self._source_image.size

    def set_primary_marker(
        self,
        x_norm: Optional[float],
        y_norm: Optional[float],
        label: str = "",
        color: str = COLORS["tap"],
    ) -> None:
        if x_norm is None or y_norm is None:
            self._primary_marker = None
        else:
            self._primary_marker = (x_norm, y_norm, label, color)
        self._redraw_overlays()

    def set_secondary_marker(
        self,
        x_norm: Optional[float],
        y_norm: Optional[float],
        label: str = "",
        color: str = COLORS["last_tap"],
    ) -> None:
        if x_norm is None or y_norm is None:
            self._secondary_marker = None
        else:
            self._secondary_marker = (x_norm, y_norm, label, color)
        self._redraw_overlays()

    def set_roi(self, roi: Optional[ROI]) -> None:
        self._roi = roi
        self._draft_roi = None
        self._redraw_overlays()

    def flash_ripple(self, x_norm: float, y_norm: float, color: str = COLORS["primary"]) -> None:
        self._ripple = (x_norm, y_norm, time.monotonic() + 0.45, color)
        self._redraw_overlays()
        self.after(480, self._clear_expired_ripple)

    def _clear_expired_ripple(self) -> None:
        if self._ripple and time.monotonic() >= self._ripple[2]:
            self._ripple = None
            self._redraw_overlays()

    def canvas_to_norm(self, cx: int, cy: int) -> Optional[Tuple[float, float]]:
        if self._image_rect is None:
            return None
        left, top, width, height = self._image_rect
        if width <= 0 or height <= 0:
            return None
        if cx < left or cx > left + width or cy < top or cy > top + height:
            return None
        nx = max(0.0, min(1.0, (cx - left) / float(width)))
        ny = max(0.0, min(1.0, (cy - top) / float(height)))
        return nx, ny

    def norm_to_canvas(self, nx: float, ny: float) -> Optional[Tuple[float, float]]:
        if self._image_rect is None:
            return None
        left, top, width, height = self._image_rect
        return left + nx * width, top + ny * height

    def _on_configure(self, _event: tk.Event) -> None:
        self._redraw()

    def _redraw(self) -> None:
        cw = self._canvas.winfo_width()
        ch = self._canvas.winfo_height()
        if cw < 10 or ch < 10:
            return

        if self._source_image is None:
            self._canvas.delete("all")
            self._image_rect = None
            self._image_item_id = None
            self._border_item_id = None
            self._photo = None
            self._last_render_size = (0, 0)
            self._canvas.create_text(
                cw // 2,
                ch // 2 - 12,
                text=self._placeholder_title,
                fill=COLORS["text_muted"],
                font=FONTS["heading"],
                width=max(120, cw - 40),
                justify="center",
            )
            if self._placeholder_subtitle:
                self._canvas.create_text(
                    cw // 2,
                    ch // 2 + 18,
                    text=self._placeholder_subtitle,
                    fill=COLORS["text_dim"],
                    font=FONTS["small"],
                    width=max(120, cw - 40),
                    justify="center",
                )
            return

        iw, ih = self._source_image.size
        pad = 8
        avail_w = max(10, cw - pad * 2)
        avail_h = max(10, ch - pad * 2)
        scale = min(avail_w / float(iw), avail_h / float(ih))
        disp_w = max(1, int(round(iw * scale)))
        disp_h = max(1, int(round(ih * scale)))
        left = (cw - disp_w) // 2
        top = (ch - disp_h) // 2
        new_rect = (left, top, disp_w, disp_h)
        rect_changed = new_rect != self._image_rect
        self._image_rect = new_rect

        # Fast path: reuse existing Tk PhotoImage & canvas item in place for flicker-free 30 FPS updates
        if (
            self._image_item_id is not None
            and not rect_changed
            and self._photo is not None
            and self._last_render_size == (disp_w, disp_h)
        ):
            if self._frame_dirty:
                resized = self._source_image.resize((disp_w, disp_h), Image.Resampling.BILINEAR)
                self._photo.paste(resized)
                self._frame_dirty = False
            return

        if self._frame_dirty or self._last_render_size != (disp_w, disp_h) or self._photo is None:
            resized = self._source_image.resize((disp_w, disp_h), Image.Resampling.BILINEAR)
            if self._photo is not None and self._last_render_size == (disp_w, disp_h):
                self._photo.paste(resized)
            else:
                self._photo = ImageTk.PhotoImage(resized)
                self._last_render_size = (disp_w, disp_h)
            self._frame_dirty = False

        self._canvas.delete("all")
        self._image_item_id = self._canvas.create_image(left, top, anchor="nw", image=self._photo, tags="frame")
        self._border_item_id = self._canvas.create_rectangle(
            left - 1,
            top - 1,
            left + disp_w,
            top + disp_h,
            outline=COLORS["border"],
            width=1,
            tags="frame",
        )
        self._redraw_overlays()

    def _redraw_overlays(self) -> None:
        self._canvas.delete("overlay")
        if self._image_rect is None:
            return

        # ROI box (either active draft while dragging or saved ROI)
        active_roi = self._draft_roi or self._roi
        if active_roi is not None and active_roi.is_valid(min_span=0.005):
            p1 = self.norm_to_canvas(active_roi.x1, active_roi.y1)
            p2 = self.norm_to_canvas(active_roi.x2, active_roi.y2)
            if p1 and p2:
                self._canvas.create_rectangle(
                    p1[0],
                    p1[1],
                    p2[0],
                    p2[1],
                    outline=COLORS["roi"],
                    width=2,
                    dash=(6, 4),
                    tags="overlay",
                )
                label_y = max(self._image_rect[1] + 10, p1[1] - 10)
                self._canvas.create_text(
                    p1[0] + 4,
                    label_y,
                    anchor="w",
                    text="MATCH REGION",
                    fill=COLORS["roi"],
                    font=FONTS["tiny"],
                    tags="overlay",
                )

        # Secondary marker (e.g., last tap on Runner)
        if self._secondary_marker is not None:
            self._draw_marker(*self._secondary_marker, dashed=False)

        # Primary marker (e.g., target tap or next tap)
        if self._primary_marker is not None:
            self._draw_marker(*self._primary_marker, dashed=True)

        # Live tap ripple
        if self._ripple is not None and time.monotonic() < self._ripple[2]:
            pos = self.norm_to_canvas(self._ripple[0], self._ripple[1])
            if pos:
                x, y = pos
                col = self._ripple[3]
                self._canvas.create_oval(x - 18, y - 18, x + 18, y + 18, outline=col, width=2, tags="overlay")
                self._canvas.create_oval(x - 5, y - 5, x + 5, y + 5, fill=col, outline="", tags="overlay")

    def _draw_marker(self, x_norm: float, y_norm: float, label: str, color: str, dashed: bool) -> None:
        pos = self.norm_to_canvas(x_norm, y_norm)
        if not pos:
            return
        x, y = pos
        r = 12
        kwargs = {"dash": (4, 3)} if dashed else {}
        self._canvas.create_oval(x - r, y - r, x + r, y + r, outline=color, width=2, tags="overlay", **kwargs)
        self._canvas.create_line(x - 17, y, x - 5, y, fill=color, width=2, tags="overlay")
        self._canvas.create_line(x + 5, y, x + 17, y, fill=color, width=2, tags="overlay")
        self._canvas.create_line(x, y - 17, x, y - 5, fill=color, width=2, tags="overlay")
        self._canvas.create_line(x, y + 5, x, y + 17, fill=color, width=2, tags="overlay")
        self._canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=color, outline="#FFFFFF", width=1, tags="overlay")
        if label:
            text_id = self._canvas.create_text(
                x + 16,
                y - 14,
                anchor="w",
                text=label,
                fill="#FFFFFF",
                font=FONTS["tiny"],
                tags="overlay",
            )
            bbox = self._canvas.bbox(text_id)
            if bbox:
                bg_id = self._canvas.create_rectangle(
                    bbox[0] - 4,
                    bbox[1] - 2,
                    bbox[2] + 4,
                    bbox[3] + 2,
                    fill=COLORS["bg"],
                    outline=color,
                    width=1,
                    tags="overlay",
                )
                self._canvas.tag_raise(text_id, bg_id)

    def _on_press(self, event: tk.Event) -> None:
        if self._interaction_mode == "none" or self._source_image is None:
            return
        norm = self.canvas_to_norm(event.x, event.y)
        if norm is None:
            return
        self._press_canvas = (event.x, event.y)
        self._press_norm = norm
        self._press_time = time.monotonic()

    def _on_drag(self, event: tk.Event) -> None:
        if self._press_norm is None or self._source_image is None:
            return
        if self._interaction_mode == "draw_roi":
            # Clamp drag point into image bounds
            if self._image_rect is None:
                return
            left, top, width, height = self._image_rect
            cx = max(left, min(left + width, event.x))
            cy = max(top, min(top + height, event.y))
            norm = self.canvas_to_norm(cx, cy)
            if norm is not None:
                self._draft_roi = ROI(self._press_norm[0], self._press_norm[1], norm[0], norm[1])
                self._redraw_overlays()

    def _on_release(self, event: tk.Event) -> None:
        if self._press_norm is None or self._press_canvas is None or self._source_image is None:
            return

        start_cx, start_cy = self._press_canvas
        start_nx, start_ny = self._press_norm
        elapsed_ms = int(max(80, min(3000, (time.monotonic() - self._press_time) * 1000.0)))
        self._press_canvas = None
        self._press_norm = None

        iw, ih = self._source_image.size

        if self._interaction_mode == "draw_roi":
            roi = self._draft_roi
            self._draft_roi = None
            if roi is not None and roi.is_valid(min_span=0.02):
                self._roi = roi
                self._redraw_overlays()
                if self._on_roi_changed:
                    self._on_roi_changed(roi)
            else:
                self._redraw_overlays()
            return

        # Clamp release point to image area
        if self._image_rect is None:
            return
        left, top, width, height = self._image_rect
        end_cx = max(left, min(left + width, event.x))
        end_cy = max(top, min(top + height, event.y))
        end_norm = self.canvas_to_norm(end_cx, end_cy)
        if end_norm is None:
            return
        end_nx, end_ny = end_norm

        drag_dist = math.hypot(end_cx - start_cx, end_cy - start_cy)
        if self._interaction_mode == "tap_or_swipe" and drag_dist >= 16 and self._on_swipe:
            px1 = int(round(start_nx * iw))
            py1 = int(round(start_ny * ih))
            px2 = int(round(end_nx * iw))
            py2 = int(round(end_ny * ih))
            self.flash_ripple(end_nx, end_ny, color=COLORS["warning"])
            self._on_swipe(start_nx, start_ny, end_nx, end_ny, px1, py1, px2, py2, elapsed_ms)
            return

        px = int(round(end_nx * iw))
        py = int(round(end_ny * ih))
        if self._interaction_mode == "pick_point":
            self.set_primary_marker(end_nx, end_ny, label=f"Tap ({px}, {py})")
        else:
            self.flash_ripple(end_nx, end_ny, color=COLORS["primary"])
        if self._on_tap:
            self._on_tap(end_nx, end_ny, px, py)
