"""Portable Shadow preferences and saved recipes."""
from __future__ import annotations

import json
from pathlib import Path

from recipes import list_recipes, parse_recipe, recipe_path, serialize_recipe
from settings import DEFAULT_SETTINGS, load_settings, save_settings
from studio_runtime import StagedOutput


PORTABLE_SETTINGS = (
    "theme", "default_quality", "default_format", "play_sound", "enable_resize",
    "max_dimension", "scale_percent", "strip_metadata", "video_resolution", "video_fps",
    "enable_watermark", "watermark_type", "watermark_text", "watermark_position", "watermark_opacity",
)
_IDENTITY = "shadow-preferences"


def _portable_recipe(recipe):
    payload = serialize_recipe(recipe)
    for key in ("watermark_logo_path", "color_profile_custom"):
        payload["settings"].pop(key, None)
    return payload


def export_backup(destination: Path) -> Path:
    settings = load_settings()
    payload = {
        "schema": _IDENTITY, "version": 1,
        "settings": {key: settings[key] for key in PORTABLE_SETTINGS},
        "recipes": [_portable_recipe(recipe) for recipe in list_recipes()],
    }
    with StagedOutput(destination, overwrite=True) as stage:
        stage.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return stage.output


def restore_backup(source: Path) -> tuple[int, int]:
    if source.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("Choose a Shadow preferences backup smaller than 10 MiB.")
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != _IDENTITY or payload.get("version") != 1:
        raise ValueError("Choose a supported Shadow preferences backup.")
    preferences, raw_recipes = payload.get("settings"), payload.get("recipes")
    if not isinstance(preferences, dict) or not isinstance(raw_recipes, list):
        raise ValueError("This backup has an invalid settings or recipes section.")
    restored = {}
    for key in PORTABLE_SETTINGS:
        if key in preferences:
            value = preferences[key]
            expected = type(DEFAULT_SETTINGS[key])
            if type(value) is not expected or (key == "theme" and value not in {"Light", "Dark", "System"}):
                raise ValueError(f"Invalid preference in the backup: {key}.")
            if key == "default_quality" and not 1 <= value <= 100:
                raise ValueError("Invalid image quality in the backup.")
            if key == "watermark_opacity" and not 0 <= value <= 1:
                raise ValueError("Invalid watermark opacity in the backup.")
            restored[key] = value
    recipes = [parse_recipe(raw) for raw in raw_recipes]
    paths, skipped = [], 0
    try:
        for recipe in recipes:
            path = recipe_path(recipe.name)
            try:
                with path.open("x", encoding="utf-8") as stream:
                    paths.append(path)
                    json.dump(_portable_recipe(recipe), stream, ensure_ascii=False, indent=2)
            except FileExistsError:
                skipped += 1
        if not save_settings({**load_settings(), **restored}):
            raise OSError("Shadow could not save the restored settings.")
    except Exception:
        for path in paths:
            path.unlink(missing_ok=True)
        raise
    return len(paths), skipped
