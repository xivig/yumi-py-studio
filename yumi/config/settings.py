"""Typed settings persistence wrappers backed by ``yumi_engine.core``."""

from typing import Any

from yumi_engine.core import SETTINGS_PATH, load_settings, save_settings


def settings_file_path():
    """Return the resolved path to the persisted settings JSON file."""
    return SETTINGS_PATH


def get_setting(key: str, default: Any = None) -> Any:
    """Read a single persisted setting with *default* fallback."""
    return load_settings().get(key, default)


def set_setting(key: str, value: Any) -> dict:
    """Update and persist a single setting key, returning updated settings."""
    return save_settings(**{key: value})


__all__ = [
    "SETTINGS_PATH",
    "get_setting",
    "load_settings",
    "save_settings",
    "set_setting",
    "settings_file_path",
]
