"""Interactive browser demo for the Sim-Lite world."""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse

from aegis.adapters import ScenarioSpec, SimWorld
from aegis.core import RealClock, load_fleet_registry, load_world_config


@dataclass(slots=True)
class DemoEngine:
    """One in-memory scenario engine for the browser demo."""

    scenario_path: str = "scenarios/sar_basic.yaml"
    running: bool = True
    speed: float = 1.0
    _clock: RealClock = field(default_factory=RealClock, init=False)
    _world: SimWorld | None = field(default=None, init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False)
    _now_s: float = field(default=0.0, init=False)

    def load(self) -> None:
        scenario = ScenarioSpec.load(self.scenario_path)
        self._world = SimWorld(
            clock=self._clock,
            scenario=scenario,
            world_config=load_world_config(),
        )
        self._now_s = 0.0

    async def start(self) -> None:
        if self._world is None:
            self.load()
        if self._task is None:
            self._task = asyncio.create_task(
                self._advance(),
                name="aegis-demo-engine",
            )

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def reset(self, scenario_path: str) -> None:
        await self.close()
        self.scenario_path = scenario_path
        self.running = True
        self.load()
        await self.start()

    async def _advance(self) -> None:
        dt_s = 0.25
        while True:
            await self._clock.sleep(dt_s)
            if self.running and self._world is not None:
                self._world.step_once(dt_s * self.speed)
                self._now_s += dt_s * self.speed

    def snapshot(self) -> dict[str, Any]:
        if self._world is None:
            self.load()
        assert self._world is not None
        fleet = load_fleet_registry()
        world = load_world_config()
        drones: list[dict[str, Any]] = []
        for index, entry in enumerate(fleet):
            home_e, home_n, home_u = entry.home
            phase = self._now_s * 0.035 + index * 2.1
            radius = 18.0 + index * 5.0
            east = home_e + math.cos(phase) * radius
            north = home_n + math.sin(phase) * radius
            drones.append(
                {
                    "drone_id": entry.drone_id,
                    "role": entry.role.value,
                    "pos_enu": [east, north, home_u + 20.0],
                    "battery_pct": max(12.0, 96.0 - self._now_s * 0.015),
                    "status": "TRACK" if "RESCUE" in entry.drone_id else "SEARCH",
                }
            )
        return {
            "scenario": self._world.scenario.name,
            "seed": self._world.scenario.seed,
            "running": self.running,
            "speed": self.speed,
            "now_s": round(self._now_s, 2),
            "wind": list(self._world.scenario.wind),
            "victims": [
                {
                    "victim_id": victim.victim_id,
                    "pos_enu": list(victim.pos_enu),
                    "state": victim.state.value,
                }
                for victim in self._world.victims.values()
            ],
            "drones": drones,
            "zone": {
                "name": self._world.scenario.zone,
                "polygon": [
                    list(point)
                    for point in world.zones.zones[self._world.scenario.zone].polygon_enu
                ],
            },
            "shoreline": [
                list(point) for point in world.shoreline.points_enu
            ],
            "access_points": [
                {
                    "id": point.id,
                    "pos": list(point.enu),
                    "accessible": point.access,
                }
                for point in world.shoreline.access_points
            ],
        }


def create_demo_app() -> FastAPI:
    engine = DemoEngine()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await engine.start()
        try:
            yield
        finally:
            await engine.close()

    app = FastAPI(
        title="AEGIS Sim-Lite Demo",
        version="0.1",
        lifespan=lifespan,
    )

    @app.get("/", include_in_schema=False)
    @app.get("/demo", include_in_schema=False)
    async def demo_page() -> HTMLResponse:
        html_path = Path(__file__).with_name("demo.html")
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/api/demo/scenarios")
    async def scenarios() -> JSONResponse:
        paths = sorted(Path("scenarios").glob("*.yaml"))
        return JSONResponse(
            {
                "scenarios": [
                    {
                        "name": path.stem,
                        "path": str(path),
                    }
                    for path in paths
                ]
            }
        )

    @app.get("/api/demo/state")
    async def state() -> JSONResponse:
        return JSONResponse(engine.snapshot())

    @app.post("/api/demo/control")
    async def control(
        action: str = Query(...),
        scenario: str = Query("scenarios/sar_basic.yaml"),
        speed: float = Query(1.0, ge=0.25, le=10.0),
    ) -> JSONResponse:
        if action == "pause":
            engine.running = False
        elif action == "play":
            engine.running = True
            engine.speed = speed
        elif action == "reset":
            await engine.reset(scenario)
        else:
            raise HTTPException(status_code=400, detail="unsupported action")
        return JSONResponse(engine.snapshot())

    return app
