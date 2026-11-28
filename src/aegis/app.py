"""Composition root for AEGIS Swarm C2 (A5)."""

from __future__ import annotations

import asyncio
import contextlib
import random
from dataclasses import dataclass
from pathlib import Path

from aegis.adapters import BaseDroneAdapter, ScenarioSpec, SimWorld, build_adapters
from aegis.cognitive import (
    LLMProvider,
    MockProvider,
    PlanCompiler,
    PlanningSettings,
    load_planning_settings,
    validate_plan,
)
from aegis.cognitive.llm_provider import build_provider_from_files
from aegis.cognitive.plan_validator import PlanValidationResult
from aegis.contracts import MissionPlan
from aegis.core import (
    Clock,
    EventStore,
    Fleet,
    InProcBus,
    RealClock,
    SafetyLimits,
    SafetySupervisor,
    SimClock,
    SystemSettings,
    WorldConfig,
    load_fleet_registry,
    load_system_settings,
    load_world_config,
)
from aegis.orchestration import FleetGateway, SwarmMissionRunner, SwarmRunResult

__all__ = [
    "AegisApp",
    "build_app",
    "run_command_once",
]


@dataclass(slots=True)
class AegisApp:
    """Wired runtime container for one AEGIS session."""

    settings: SystemSettings
    clock: Clock
    bus: InProcBus
    store: EventStore
    fleet: Fleet
    world_config: WorldConfig
    supervisor: SafetySupervisor
    adapters: dict[str, BaseDroneAdapter]
    gateway: FleetGateway
    runner: SwarmMissionRunner
    provider: LLMProvider
    compiler: PlanCompiler
    planning_settings: PlanningSettings
    rng: random.Random
    world: SimWorld | None = None

    async def start(self) -> None:
        """Connect the store and start the safety supervisor."""
        await self.store.connect()
        await self.runner.start()
        await self.supervisor.start()
        if self.world is not None:
            await self.world.start()

    async def close(self) -> None:
        """Stop supervisor, flush runner, close store and bus."""
        await self.supervisor.stop()
        for adapter in self.adapters.values():
            await adapter.disconnect()
        if self.world is not None:
            await self.world.close()
        await self.runner.close()
        await self.store.close()
        await self.bus.close()


def build_app(
    *,
    profile: str | None = None,
    settings_path: str | Path = "config/system_settings.yaml",
    registry_path: str | Path = "config/fleet_registry.yaml",
    zones_path: str | Path = "config/zones.yaml",
    geofence_path: str | Path | None = None,
    shoreline_path: str | Path = "config/shoreline.yaml",
    db_path: str | Path | None = None,
    seed: int = 0,
    scenario_path: str | Path | None = None,
) -> AegisApp:
    """Assemble the full AEGIS runtime graph from configuration."""
    settings = load_system_settings(settings_path, profile=profile)
    clock: Clock = (
        SimClock() if settings.clock.mode == "sim" else RealClock()
    )
    bus = InProcBus()
    storage_dir = Path(settings.storage.dir)
    resolved_db = Path(db_path) if db_path is not None else storage_dir / "aegis.db"
    resolved_db.parent.mkdir(parents=True, exist_ok=True)
    store = EventStore(resolved_db, bus=bus)

    fleet = load_fleet_registry(registry_path)
    world_config = load_world_config(
        zones_path=zones_path,
        geofence_path=geofence_path or settings.safety.geofence,
        shoreline_path=shoreline_path,
    )
    limits = SafetyLimits(
        link_hold_s=settings.safety.link_hold_s,
        link_rtl_s=settings.safety.link_rtl_s,
        batt_reserve_pct=settings.safety.batt_reserve_pct,
    )
    supervisor = SafetySupervisor(
        clock=clock,
        bus=bus,
        geofence=world_config.geofence,
        limits=limits,
    )
    adapters = build_adapters(
        fleet,
        clock=clock,
        bus=bus,
        profile=settings.profile,
    )
    gateway = FleetGateway(
        bus=bus,
        clock=clock,
        adapters=adapters,
        gate=supervisor.gate,
        world=supervisor.world_view,
        fleet=fleet,
    )
    planning_settings = load_planning_settings(settings_path)
    runner = SwarmMissionRunner(
        bus=bus,
        store=store,
        clock=clock,
        gateway=gateway,
        fleet=fleet,
        settings=planning_settings,
    )
    provider: LLMProvider
    if settings.llm.provider == "mock":
        provider = MockProvider()
    else:
        provider = build_provider_from_files(
            settings_path=settings_path,
            zones_path=zones_path,
        )
    compiler = PlanCompiler(
        zones=world_config.zones,
        fleet=fleet,
        settings=planning_settings,
    )
    scenario_world: SimWorld | None = None
    if scenario_path is not None:
        scenario = ScenarioSpec.load(scenario_path)
        scenario_world = SimWorld(
            clock=clock,
            scenario=scenario,
            world_config=world_config,
        )
    return AegisApp(
        settings=settings,
        clock=clock,
        bus=bus,
        store=store,
        fleet=fleet,
        world_config=world_config,
        supervisor=supervisor,
        adapters=adapters,
        gateway=gateway,
        runner=runner,
        provider=provider,
        compiler=compiler,
        planning_settings=planning_settings,
        rng=random.Random(seed),
        world=scenario_world,
    )


async def run_command_once(
    app: AegisApp,
    command_text: str,
    *,
    mission_id: str = "M-CLI-001",
) -> tuple[MissionPlan, PlanValidationResult, SwarmRunResult]:
    """Parse Arabic command -> compile -> validate -> execute coverage."""
    intent = await app.provider.parse_intent(command_text)
    plan = app.compiler.compile(
        intent,
        mission_id=mission_id,
        command_raw=command_text,
    )
    validation = validate_plan(
        plan,
        zones=app.world_config.zones,
        geofence=app.world_config.geofence,
        fleet=app.fleet,
        shoreline=app.world_config.shoreline,
        settings=app.planning_settings,
    )
    if not validation.ok:
        reasons = "; ".join(f"{issue.code}: {issue.message}" for issue in validation.issues)
        raise ValueError(f"plan validation failed: {reasons}")

    app.gateway.bind_mission(plan.mission_id)
    session = await app.runner.prepare(plan)
    task = asyncio.create_task(session.execute())
    try:
        await session.wait_for_coverage()
        await session.finish()
        result = await task
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    return plan, validation, result
