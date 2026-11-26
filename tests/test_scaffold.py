"""Smoke tests for the Task 1.1 scaffold."""

from pathlib import Path

import aegis

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_package_importable() -> None:
    assert aegis.__version__ == "0.1.0"


def test_required_directories_exist() -> None:
    required = (
        "config",
        "tests",
        "storage",
        "docs/schemas",
        "src/aegis/contracts",
        "src/aegis/core",
        "src/aegis/adapters",
        "src/aegis/perception",
        "src/aegis/planning",
        "src/aegis/cognitive",
        "src/aegis/orchestration",
        "src/aegis/reporting",
        "src/aegis/api",
    )
    for relative in required:
        assert (PROJECT_ROOT / relative).is_dir(), relative
