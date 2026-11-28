"""Command-line interface for AEGIS Swarm C2 (A5)."""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypeVar

from aegis.app import build_app, run_command_once
from aegis.core import (
    EventStore,
    InProcBus,
    MissionFSM,
    SimClock,
    load_fleet_registry,
    load_system_settings,
    load_world_config,
)

T = TypeVar("T")


def _run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Run an async CLI command from sync or already-async Python contexts."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


def _cmd_validate_config(profile: str | None) -> int:
    settings = load_system_settings(profile=profile)
    fleet = load_fleet_registry()
    world = load_world_config(geofence_path=settings.safety.geofence)
    print(
        f"OK profile={settings.profile} drones={len(fleet)} "
        f"zones={len(world.zones.zones)}"
    )
    return 0


async def _cmd_run(
    *,
    profile: str,
    command: str,
    mission_id: str,
    db_path: str | None,
    seed: int,
    scenario: str | None,
) -> int:
    app = build_app(
        profile=profile,
        db_path=db_path,
        seed=seed,
        scenario_path=scenario,
    )
    await app.start()
    try:
        plan, validation, result = await run_command_once(
            app, command, mission_id=mission_id
        )
        print(
            f"mission={plan.mission_id} valid={validation.ok} "
            f"state={result.state} coverage_complete={result.coverage_complete}"
        )
    finally:
        await app.close()
    return 0


async def _cmd_replay(*, mission_id: str, db_path: str, speed: float) -> int:
    store = EventStore(db_path)
    await store.connect()
    bus = InProcBus()
    fsm = MissionFSM(mission_id)
    sub = bus.subscribe("*", fsm.handle, qsize=100_000, lossy=False)
    try:
        events = await store.replay(mission_id, speed, bus=bus, clock=SimClock())
        await sub.queue.join()
        print(
            f"replayed={len(events)} mission={mission_id} "
            f"state={fsm.state.value} transitions={len(fsm.history)}"
        )
    finally:
        await sub.close()
        await bus.close()
        await store.close()
    return 0


async def _cmd_export(*, mission_id: str, db_path: str, out_path: str) -> int:
    store = EventStore(db_path)
    await store.connect()
    try:
        events = await store.fetch_events(mission_id)
    finally:
        await store.close()
    payload = [ev.model_dump(mode="json") for ev in events]
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"exported={len(payload)} path={target}")
    return 0


def _cmd_demo(*, host: str, port: int) -> int:
    import uvicorn

    from aegis.api.demo_server import create_demo_app

    uvicorn.run(create_demo_app(), host=host, port=port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the ``aegis`` argument parser."""
    parser = argparse.ArgumentParser(prog="aegis", description="AEGIS Swarm C2 CLI")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_val = sub.add_parser("validate-config", help="Validate YAML config files")
    p_val.add_argument("--profile", default=None)

    p_run = sub.add_parser("run", help="Run one mission command")
    p_run.add_argument("--profile", default="sim_lite")
    p_run.add_argument("--command", required=True)
    p_run.add_argument("--mission-id", default="M-CLI-001")
    p_run.add_argument("--db", default=None)
    p_run.add_argument("--seed", type=int, default=0)
    p_run.add_argument("--scenario", default=None)

    p_rep = sub.add_parser("replay", help="Replay a stored mission")
    p_rep.add_argument("--mission-id", required=True)
    p_rep.add_argument("--db", default="storage/aegis.db")
    p_rep.add_argument("--speed", type=float, default=10.0)

    p_exp = sub.add_parser("export", help="Export mission events to JSON")
    p_exp.add_argument("--mission-id", required=True)
    p_exp.add_argument("--db", default="storage/aegis.db")
    p_exp.add_argument("--out", required=True)

    p_demo = sub.add_parser("demo", help="Launch the live browser simulation")
    p_demo.add_argument("--host", default="127.0.0.1")
    p_demo.add_argument("--port", type=int, default=8000)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.subcommand == "validate-config":
        return _cmd_validate_config(args.profile)
    if args.subcommand == "run":
        return _run_async(
            _cmd_run(
                profile=args.profile,
                command=args.command,
                mission_id=args.mission_id,
                db_path=args.db,
                seed=args.seed,
                scenario=args.scenario,
            )
        )
    if args.subcommand == "replay":
        return _run_async(
            _cmd_replay(
                mission_id=args.mission_id,
                db_path=args.db,
                speed=args.speed,
            )
        )
    if args.subcommand == "export":
        return _run_async(
            _cmd_export(
                mission_id=args.mission_id,
                db_path=args.db,
                out_path=args.out,
            )
        )
    if args.subcommand == "demo":
        return _cmd_demo(host=args.host, port=args.port)
    parser.error(f"unknown subcommand: {args.subcommand}")


if __name__ == "__main__":
    raise SystemExit(main())
