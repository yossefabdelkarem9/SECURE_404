"""Small, strict YAML reader shared by the config loaders.

Configuration mistakes must fail loudly with the offending path, never fall
back to a default silently — a wrong geofence is a safety issue, not a typo.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

__all__ = ["YamlConfigError", "read_yaml_mapping"]


class YamlConfigError(ValueError):
    """Raised when a YAML config file is missing or not a mapping."""


def read_yaml_mapping(path: str | Path) -> dict[str, Any]:
    """Load ``path`` and return its top-level mapping."""
    config_path = Path(path)
    if not config_path.is_file():
        raise YamlConfigError(f"config file not found: {config_path}")
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise YamlConfigError(f"{config_path}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise YamlConfigError(f"{config_path}: top level must be a mapping")
    return raw
