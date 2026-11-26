"""Export all AEGIS contracts to ``docs/schemas/``.

Usage:
    uv run python scripts/export_schemas.py
"""

from __future__ import annotations

from aegis.contracts.export import main

if __name__ == "__main__":
    main()
