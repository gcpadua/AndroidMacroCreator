"""Persistent filesystem storage for macros and their reference screenshots."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from typing import List, Optional, Set

from PIL import Image

from .models import Macro, ScriptStep, utc_now_iso


class MacroStorage:
    """Manages saving, loading, listing, and deleting macros in `macros/<macro_id>/`."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def macro_dir(self, macro_id: str) -> Path:
        return self.base_dir / macro_id

    def macro_json_path(self, macro_id: str) -> Path:
        return self.macro_dir(macro_id) / "macro.json"

    def images_dir(self, macro_id: str) -> Path:
        return self.macro_dir(macro_id) / "images"

    def resolve_image_path(self, macro_id: str, rel_path: str) -> Optional[Path]:
        if not rel_path:
            return None
        candidate = Path(rel_path)
        if not candidate.is_absolute():
            candidate = self.macro_dir(macro_id) / candidate
        return candidate if candidate.is_file() else None

    def load_step_image(self, macro_id: str, step: ScriptStep) -> Optional[Image.Image]:
        if step.pending_image is not None:
            return step.pending_image
        img_path = self.resolve_image_path(macro_id, step.reference_image)
        if img_path is None:
            return None
        try:
            with Image.open(img_path) as img:
                return img.convert("RGB")
        except OSError:
            return None

    def save_macro(self, macro: Macro) -> Path:
        m_dir = self.macro_dir(macro.id)
        img_dir = self.images_dir(macro.id)
        m_dir.mkdir(parents=True, exist_ok=True)
        img_dir.mkdir(parents=True, exist_ok=True)

        referenced_files: Set[str] = set()
        for step in macro.iter_script_steps():
            target_filename = f"{step.id}.png"
            target_path = img_dir / target_filename
            if step.pending_image is not None:
                step.pending_image.convert("RGB").save(target_path, format="PNG")
                step.reference_image = f"images/{target_filename}"
                step.pending_image = None
                referenced_files.add(target_filename)
            elif step.reference_image:
                existing = self.resolve_image_path(macro.id, step.reference_image)
                if existing is not None:
                    if existing.resolve() != target_path.resolve():
                        shutil.copy2(existing, target_path)
                    step.reference_image = f"images/{target_filename}"
                    referenced_files.add(target_filename)

        # Clean up unused screenshots left over from deleted steps
        for existing_file in img_dir.iterdir():
            if existing_file.is_file() and existing_file.name not in referenced_files:
                try:
                    existing_file.unlink()
                except OSError:
                    pass

        macro.updated_at = utc_now_iso()
        json_path = self.macro_json_path(macro.id)
        tmp_path = json_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(macro.to_dict(), fh, indent=2)
        os.replace(tmp_path, json_path)
        return json_path

    def load_macro(self, macro_id: str) -> Macro:
        json_path = self.macro_json_path(macro_id)
        if not json_path.is_file():
            raise FileNotFoundError(f"Macro not found: {macro_id}")
        with json_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return Macro.from_dict(data)

    def list_macros(self) -> List[Macro]:
        macros: List[Macro] = []
        if not self.base_dir.is_dir():
            return macros
        for entry in self.base_dir.iterdir():
            if not entry.is_dir():
                continue
            json_path = entry / "macro.json"
            if not json_path.is_file():
                continue
            try:
                with json_path.open("r", encoding="utf-8") as fh:
                    macros.append(Macro.from_dict(json.load(fh)))
            except (OSError, ValueError, TypeError):
                continue
        macros.sort(key=lambda m: m.updated_at, reverse=True)
        return macros

    def delete_macro(self, macro_id: str) -> bool:
        m_dir = self.macro_dir(macro_id)
        if not m_dir.exists():
            return False
        shutil.rmtree(m_dir, ignore_errors=True)
        return True
