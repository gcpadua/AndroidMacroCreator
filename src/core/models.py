"""Data models and JSON serialization for recorded and scripted macros."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple
import uuid

from PIL import Image


MACRO_MODE_RECORDED = "recorded"
MACRO_MODE_SCRIPTED = "scripted"

STEP_WAIT_AND_TAP = "wait_and_tap"
STEP_IF_ELSE = "if_else"
STEP_IF_OCR = "if_ocr"
STEP_WHILE = "while_loop"
STEP_TAP = "tap"
STEP_DELAY = "delay"
STEP_STOP_MACRO = "stop_macro"

MATCH_SOURCE_REFERENCE = "reference"
MATCH_SOURCE_STATIC = "static"

OCR_MODE_NUMBER = "number"
OCR_MODE_STRING = "string"


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


@dataclass
class ROI:
    """Normalized region of interest (0.0..1.0) on a device screen."""

    x1: float
    y1: float
    x2: float
    y2: float

    def __post_init__(self) -> None:
        a_x1, a_x2 = _clamp01(self.x1), _clamp01(self.x2)
        a_y1, a_y2 = _clamp01(self.y1), _clamp01(self.y2)
        self.x1, self.x2 = (a_x1, a_x2) if a_x1 <= a_x2 else (a_x2, a_x1)
        self.y1, self.y2 = (a_y1, a_y2) if a_y1 <= a_y2 else (a_y2, a_y1)

    def is_valid(self, min_span: float = 0.01) -> bool:
        return (self.x2 - self.x1) >= min_span and (self.y2 - self.y1) >= min_span

    def crop_box(self, width: int, height: int) -> Tuple[int, int, int, int]:
        left = max(0, min(width - 2, int(round(self.x1 * width))))
        top = max(0, min(height - 2, int(round(self.y1 * height))))
        right = max(left + 2, min(width, int(round(self.x2 * width))))
        bottom = max(top + 2, min(height, int(round(self.y2 * height))))
        return left, top, right, bottom

    def to_dict(self) -> Dict[str, float]:
        return {
            "x1": round(self.x1, 5),
            "y1": round(self.y1, 5),
            "x2": round(self.x2, 5),
            "y2": round(self.y2, 5),
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> Optional["ROI"]:
        if not data:
            return None
        return cls(
            x1=float(data.get("x1", 0.0)),
            y1=float(data.get("y1", 0.0)),
            x2=float(data.get("x2", 1.0)),
            y2=float(data.get("y2", 1.0)),
        )


@dataclass
class RecordedStep:
    """Single timed touch action captured in Live Recorder mode."""

    x: float
    y: float
    delay_before: float = 0.0
    action: str = "tap"  # "tap" or "swipe"
    end_x: Optional[float] = None
    end_y: Optional[float] = None
    duration_ms: int = 300
    name: str = ""
    id: str = field(default_factory=new_id)

    def __post_init__(self) -> None:
        self.x = _clamp01(self.x)
        self.y = _clamp01(self.y)
        if self.end_x is not None:
            self.end_x = _clamp01(self.end_x)
        if self.end_y is not None:
            self.end_y = _clamp01(self.end_y)
        self.delay_before = max(0.0, float(self.delay_before))
        self.duration_ms = max(20, int(self.duration_ms))
        if not self.name:
            self.name = "Swipe" if self.action == "swipe" else "Tap"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "action": self.action,
            "x": round(self.x, 5),
            "y": round(self.y, 5),
            "end_x": round(self.end_x, 5) if self.end_x is not None else None,
            "end_y": round(self.end_y, 5) if self.end_y is not None else None,
            "duration_ms": self.duration_ms,
            "delay_before": round(self.delay_before, 3),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RecordedStep":
        return cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name") or ""),
            action=str(data.get("action") or "tap"),
            x=float(data.get("x", 0.5)),
            y=float(data.get("y", 0.5)),
            end_x=float(data["end_x"]) if data.get("end_x") is not None else None,
            end_y=float(data["end_y"]) if data.get("end_y") is not None else None,
            duration_ms=int(data.get("duration_ms", 300)),
            delay_before=float(data.get("delay_before", 0.0)),
        )


@dataclass
class ScriptStep:
    """Node in a methodical screen-matching macro script (supports recursive if-else)."""

    step_type: str = STEP_WAIT_AND_TAP
    name: str = ""
    id: str = field(default_factory=new_id)

    # Matching properties (used by wait_and_tap, if_else, and while_loop)
    reference_image: str = ""
    threshold: float = 0.88
    roi: Optional[ROI] = None
    match_source: str = MATCH_SOURCE_REFERENCE  # "reference" or "static" (unchanged screen)

    # Tap target (used by wait_and_tap and tap; also optional helper point for if_else/while_loop editor)
    tap_x: float = 0.5
    tap_y: float = 0.5
    post_delay: float = 0.8

    # Timing properties
    timeout: float = 0.0  # wait_and_tap: 0.0 means wait indefinitely
    check_timeout: float = 2.5  # if_else / while_loop: seconds to check before returning false
    hold_duration: float = 0.0  # seconds screen must stay matched continuously (0.0 = instant match)
    max_iterations: int = 0  # while_loop: 0 means unlimited iterations while condition holds
    delay_seconds: float = 1.0  # delay step duration

    # OCR properties (used by if_ocr)
    ocr_mode: str = OCR_MODE_NUMBER  # "number" or "string"
    ocr_operator: str = ">="  # number: >=, >, <=, <, ==, != ; string: contains, equals, not_contains, not_equals, starts_with, ends_with
    ocr_target: str = ""
    ocr_case_sensitive: bool = False

    # Conditional & loop branches
    then_steps: List["ScriptStep"] = field(default_factory=list)
    else_steps: List["ScriptStep"] = field(default_factory=list)
    body_steps: List["ScriptStep"] = field(default_factory=list)

    # Transient unsaved screenshot captured in the editor (never serialized to JSON)
    pending_image: Optional[Image.Image] = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.tap_x = _clamp01(self.tap_x)
        self.tap_y = _clamp01(self.tap_y)
        self.threshold = max(0.30, min(0.995, float(self.threshold)))
        if self.match_source not in (MATCH_SOURCE_REFERENCE, MATCH_SOURCE_STATIC):
            self.match_source = MATCH_SOURCE_REFERENCE
        if self.ocr_mode not in (OCR_MODE_NUMBER, OCR_MODE_STRING):
            self.ocr_mode = OCR_MODE_NUMBER
        if not self.ocr_operator:
            self.ocr_operator = ">=" if self.ocr_mode == OCR_MODE_NUMBER else "contains"
        self.post_delay = max(0.0, float(self.post_delay))
        self.timeout = max(0.0, float(self.timeout))
        self.check_timeout = max(0.0, float(self.check_timeout))
        self.hold_duration = max(0.0, float(self.hold_duration))
        self.max_iterations = max(0, int(self.max_iterations))
        self.delay_seconds = max(0.0, float(self.delay_seconds))
        if not self.name:
            defaults = {
                STEP_WAIT_AND_TAP: "Wait & Tap",
                STEP_IF_ELSE: "If Screen Held" if self.hold_duration > 0 else "If Screen Matches",
                STEP_IF_OCR: "If OCR Region",
                STEP_WHILE: "While Screen Matches",
                STEP_TAP: "Direct Tap",
                STEP_DELAY: "Wait Delay",
                STEP_STOP_MACRO: "Stop Macro",
            }
            self.name = defaults.get(self.step_type, "Step")

    def requires_reference_image(self) -> bool:
        if self.step_type == STEP_WAIT_AND_TAP:
            return True
        if self.step_type in (STEP_IF_ELSE, STEP_WHILE):
            return self.match_source == MATCH_SOURCE_REFERENCE
        return False

    def iter_all_steps(self) -> Iterator["ScriptStep"]:
        yield self
        for child in self.then_steps:
            yield from child.iter_all_steps()
        for child in self.else_steps:
            yield from child.iter_all_steps()
        for child in self.body_steps:
            yield from child.iter_all_steps()

    def count_steps(self) -> int:
        return (
            1
            + sum(s.count_steps() for s in self.then_steps)
            + sum(s.count_steps() for s in self.else_steps)
            + sum(s.count_steps() for s in self.body_steps)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "step_type": self.step_type,
            "name": self.name,
            "reference_image": self.reference_image,
            "threshold": round(self.threshold, 4),
            "roi": self.roi.to_dict() if self.roi else None,
            "match_source": self.match_source,
            "tap_x": round(self.tap_x, 5),
            "tap_y": round(self.tap_y, 5),
            "post_delay": round(self.post_delay, 3),
            "timeout": round(self.timeout, 3),
            "check_timeout": round(self.check_timeout, 3),
            "hold_duration": round(self.hold_duration, 3),
            "max_iterations": self.max_iterations,
            "delay_seconds": round(self.delay_seconds, 3),
            "ocr_mode": self.ocr_mode,
            "ocr_operator": self.ocr_operator,
            "ocr_target": self.ocr_target,
            "ocr_case_sensitive": self.ocr_case_sensitive,
            "then_steps": [s.to_dict() for s in self.then_steps],
            "else_steps": [s.to_dict() for s in self.else_steps],
            "body_steps": [s.to_dict() for s in self.body_steps],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ScriptStep":
        return cls(
            id=str(data.get("id") or new_id()),
            step_type=str(data.get("step_type") or STEP_WAIT_AND_TAP),
            name=str(data.get("name") or ""),
            reference_image=str(data.get("reference_image") or ""),
            threshold=float(data.get("threshold", 0.88)),
            roi=ROI.from_dict(data.get("roi")),
            match_source=str(data.get("match_source") or MATCH_SOURCE_REFERENCE),
            tap_x=float(data.get("tap_x", 0.5)),
            tap_y=float(data.get("tap_y", 0.5)),
            post_delay=float(data.get("post_delay", 0.8)),
            timeout=float(data.get("timeout", 0.0)),
            check_timeout=float(data.get("check_timeout", 2.5)),
            hold_duration=float(data.get("hold_duration", 0.0)),
            max_iterations=int(data.get("max_iterations", 0)),
            delay_seconds=float(data.get("delay_seconds", 1.0)),
            ocr_mode=str(data.get("ocr_mode") or OCR_MODE_NUMBER),
            ocr_operator=str(data.get("ocr_operator") or ""),
            ocr_target=str(data.get("ocr_target") or ""),
            ocr_case_sensitive=bool(data.get("ocr_case_sensitive", False)),
            then_steps=[cls.from_dict(s) for s in data.get("then_steps", [])],
            else_steps=[cls.from_dict(s) for s in data.get("else_steps", [])],
            body_steps=[cls.from_dict(s) for s in data.get("body_steps", [])],
        )


@dataclass
class Macro:
    """Complete saved macro definition (either recorded or scripted)."""

    name: str
    mode: str = MACRO_MODE_RECORDED
    id: str = field(default_factory=new_id)
    description: str = ""
    ref_width: int = 0
    ref_height: int = 0
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    recorded_steps: List[RecordedStep] = field(default_factory=list)
    script_steps: List[ScriptStep] = field(default_factory=list)

    @property
    def step_count(self) -> int:
        if self.mode == MACRO_MODE_RECORDED:
            return len(self.recorded_steps)
        return sum(step.count_steps() for step in self.script_steps)

    def iter_script_steps(self) -> Iterator[ScriptStep]:
        for step in self.script_steps:
            yield from step.iter_all_steps()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "id": self.id,
            "name": self.name,
            "mode": self.mode,
            "description": self.description,
            "ref_width": self.ref_width,
            "ref_height": self.ref_height,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "recorded_steps": [s.to_dict() for s in self.recorded_steps],
            "script_steps": [s.to_dict() for s in self.script_steps],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Macro":
        return cls(
            id=str(data.get("id") or new_id()),
            name=str(data.get("name") or "Untitled Macro"),
            mode=str(data.get("mode") or MACRO_MODE_RECORDED),
            description=str(data.get("description") or ""),
            ref_width=int(data.get("ref_width", 0)),
            ref_height=int(data.get("ref_height", 0)),
            created_at=str(data.get("created_at") or utc_now_iso()),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
            recorded_steps=[RecordedStep.from_dict(s) for s in data.get("recorded_steps", [])],
            script_steps=[ScriptStep.from_dict(s) for s in data.get("script_steps", [])],
        )
