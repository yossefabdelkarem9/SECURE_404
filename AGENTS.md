# AGENTS.md — AEGIS Swarm C2 (v3.0) Rules

## Core Architecture & Stack
- Language: Python 3.11+ with `asyncio`, managed via `uv` (`pyproject.toml`).
- Data Contracts: Strict `Pydantic v2` models in `src/aegis/contracts/` with `ConfigDict(frozen=True, extra="forbid")`.
- Storage: `SQLite` (WAL mode) append-only `EventStore` in `src/aegis/core/event_store.py`.

## Strict Non-Negotiable Constraints
1. **Coordinate System:** Strictly local `ENU` (East, North, Up) for world, `FLU` for body, OpenCV optical frame for camera. `NED/FRD` is FORBIDDEN everywhere except inside `mavlink_adapter.py`.
2. **Deterministic Clock:** NEVER call `time.time()`, `datetime.now()`, or `asyncio.sleep()` directly. Always inject and use `Clock` (`RealClock` / `SimClock`).
3. **LLM Isolation:** `LLMProvider` outputs ONLY a small `MissionIntent` (zone name from `zones.yaml`, never raw coordinates). All coordinates and flight steps are compiled deterministically by `PlanCompiler` and checked by `PlanValidator`.
4. **Safety Veto:** `SafetySupervisor` runs as an independent `asyncio` task with `CommandGate` veto power over all commands.
5. **Hardware Honesty:** `Esp32UdpAdapter` has `position_source="none"` and `has_gps=False` (for the indoor ESP32 + MPU6050 + Coreless 720 testbed); unsupported methods MUST raise `UnsupportedCapability`.

## Workflow Per Task
- Implement one task at a time from `docs/ARCHITECTURE_v3.md`.
- After writing any module, always run `uv run ruff check .`, `uv run mypy src/`, and `uv run pytest` before moving to the next task.

## Documentation
- **Mandatory Documentation Rule:** لا يُعد أي Task مكتملاً إلا بعد تسجيله بالتفصيل في ملف `docs/BUILD_LOG.md` (يشمل: ما الذي تم بناؤه، لماذا صُمم بهذه الطريقة، وظيفة كل ملف ودالة، وكيف يرتبط بباقي طبقات النظام)، بالإضافة إلى عرض تقرير مختصر في الشات بعد الانتهاء.