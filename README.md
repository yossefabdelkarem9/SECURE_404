# AEGIS Swarm C2

Civil ISR + SAR mission control for a heterogeneous drone fleet (spec v3.0).

- Python 3.11+, `asyncio`, Pydantic v2 contracts.
- Single coordinate system: local ENU (world), FLU (body), OpenCV optical frame (camera).
- Deterministic `Clock` abstraction; direct wall-clock access is banned by lint.
- Tooling: `uv`, `ruff`, `mypy --strict`, `pytest`, GitHub Actions.

## Quick start

```bash
uv sync
uv run ruff check .
uv run mypy src/
uv run pytest
```

## Demo

Launch the live browser operations map:

```bash
uv run aegis demo --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/demo`.

```bash
uv run python scripts/demo_sar.py scenarios/sar_basic.yaml --steps 6 --step-s 10
```

Available scenarios live in `scenarios/`:

- `sar_basic.yaml`
- `sar_drift.yaml`
- `multi_victim.yaml`
- `link_loss.yaml`
- `low_battery.yaml`
- `false_positives_storm.yaml`

## Layout

```text
src/aegis/         # application package
  contracts/       # frozen Pydantic v2 contracts
  core/            # clock, event bus/store, FSM, safety
  adapters/        # HAL adapters (sim_lite, esp32, mavlink)
  perception/      # source → detect → track → geolocate → fuse
  planning/        # coverage, energy, feasibility, allocation
  cognitive/       # LLM → intent → plan → validation → approval
  orchestration/   # mission runner, incident manager
  reporting/       # deterministic reports
  api/             # FastAPI + WebSocket
config/            # system settings, fleet registry, geofence, zones
tests/             # pytest suite
storage/           # SQLite event store + generated artefacts
docs/schemas/      # exported JSON Schemas
```
