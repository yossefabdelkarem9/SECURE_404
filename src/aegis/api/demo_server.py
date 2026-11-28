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
    _histories: dict[str, list[list[float]]] = field(default_factory=dict, init=False)
    _events: list[dict[str, Any]] = field(default_factory=list, init=False)

    def load(self) -> None:
        scenario = ScenarioSpec.load(self.scenario_path)
        self._world = SimWorld(
            clock=self._clock,
            scenario=scenario,
            world_config=load_world_config(),
        )
        self._now_s = 0.0
        self._histories = {}
        self._events = [
            {"time_s": 0.0, "level": "info", "title": "تم تحميل السيناريو",
             "detail": f"{scenario.name} / seed {scenario.seed}"},
            {"time_s": 20.0, "level": "info", "title": "انطلاق الاستطلاع",
             "detail": "تكوين مسارات التغطية ورفع الدرونات"},
            {"time_s": 90.0, "level": "warning", "title": "مكتسبات هدف محتملة",
             "detail": "تنفيذ تأكيد لاحق وعدد عينات"},
        ]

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
                if round(self._now_s, 1) in {20.0, 90.0, 180.0}:
                    pass

    def _mission_phase(self) -> tuple[str, str, int]:
        if self._now_s < 30:
            return "PREPARATION", "تمهيد وجاهزية الأسطول", 8
        if self._now_s < 120:
            return "SCANNING", "مسح ومراقبة القطاع", 28
        if self._now_s < 260:
            return "TRACKING", "تتبع هدف وإنشاء حادثة", 62
        if self._now_s < 360:
            return "RESCUE", "إرسال وحدة الإنقاذ والموافقة", 84
        return "RETURN", "العودة وإغلاق المهمة", 100

    def _drone_position(
        self,
        entry: Any,
        index: int,
        victim: Any | None,
    ) -> tuple[float, float, float]:
        home_e, home_n, home_u = entry.home
        phase = self._now_s
        if "RESCUE" in entry.drone_id:
            if phase < 260:
                east = home_e + min(phase / 260.0, 1.0) * 12.0
                north = home_n + min(phase / 260.0, 1.0) * 12.0
            elif victim is not None:
                east, north = victim.pos_enu
            else:
                east, north = home_e, home_n
            return east, north, home_u + 8.0
        if "ESP32" in entry.drone_id:
            east = 70.0 + math.cos(phase * 0.02 + index) * 35.0
            north = 180.0 + math.sin(phase * 0.02 + index) * 28.0
            return east, north, 25.0
        column = index - 1
        lane = 40.0 + column * 150.0
        cycle = 130.0
        progress = (phase * 0.65 + lane) % (cycle * 2)
        if progress < cycle:
            east = progress + lane
            north = 100.0 + column * 95.0
        else:
            east = lane + cycle - (progress - cycle)
            north = 220.0 + column * 95.0
        east = max(20.0, min(580.0, east))
        north = max(40.0, min(380.0, north))
        return east, north, home_u + 30.0 + index * 5.0

    def _ensure_events(self) -> None:
        thresholds = (
            (30.0, "info", "بدء مسح القطاع", "تم تثبيت مسارات الاستطلاع"),
            (120.0, "warning", "هدف محتمل", "تجمع عينات التأكيد N-of-M"),
            (260.0, "critical", "حادثة إنقاذ مقترحة", "بانتظار الموافقة البشرية"),
            (360.0, "info", "بدء العودة", "الوحدة تتجه إلى نقطة الشاطئ"),
        )
        existing = {event["title"] for event in self._events}
        for threshold, level, title, detail in thresholds:
            if self._now_s >= threshold and title not in existing:
                self._events.append(
                    {
                        "time_s": threshold,
                        "level": level,
                        "title": title,
                        "detail": detail,
                    }
                )

    def snapshot(self) -> dict[str, Any]:
        if self._world is None:
            self.load()
        assert self._world is not None
        self._ensure_events()
        fleet = load_fleet_registry()
        world = load_world_config()
        drones: list[dict[str, Any]] = []
        victims = [
            {
                "victim_id": victim.victim_id,
                "pos_enu": list(victim.pos_enu),
                "state": victim.state.value,
                "stamina_s": round(victim._struggling_s, 1),
            }
            for victim in self._world.victims.values()
        ]
        first_victim = next(iter(self._world.victims.values()), None)
        for index, entry in enumerate(fleet):
            east, north, altitude = self._drone_position(entry, index, first_victim)
            status = "TRACK" if "RESCUE" in entry.drone_id and self._now_s >= 260 else (
                "LINK_LOSS" if self._world.scenario.name == "link_loss"
                and 8 <= self._now_s <= 20 and entry.drone_id == "SCOUT_01"
                else "SEARCH"
            )
            battery = max(
                12.0,
                (99.0 - self._now_s * 0.012)
                if entry.drone_id != "RESCUE_01"
                else (92.0 - self._now_s * 0.018),
            )
            heading = math.degrees(math.atan2(
                north - entry.home[1],
                east - entry.home[0],
            ))
            drones.append(
                {
                    "drone_id": entry.drone_id,
                    "role": entry.role.value,
                    "pos_enu": [east, north, altitude],
                    "heading_deg": round(heading, 1),
                    "battery_pct": round(battery, 1),
                    "status": status,
                    "position_source": (
                        "none" if entry.drone_id == "ESP32_01" else "simulated"
                    ),
                }
            )
            history = self._histories.setdefault(entry.drone_id, [])
            if not history or math.dist(history[-1][:2], (east, north)) > 2.0:
                history.append([round(east, 2), round(north, 2), round(altitude, 2)])
                if len(history) > 80:
                    del history[:len(history) - 80]
        phase_name, phase_label, progress = self._mission_phase()
        coverage = min(100.0, progress + max(0.0, self._now_s - 120) * 0.05)
        return {
            "scenario": self._world.scenario.name,
            "seed": self._world.scenario.seed,
            "running": self.running,
            "speed": self.speed,
            "now_s": round(self._now_s, 2),
            "wind": list(self._world.scenario.wind),
            "victims": victims,
            "drones": drones,
            "histories": self._histories,
            "mission": {
                "phase": phase_name,
                "phase_label": phase_label,
                "progress": round(min(100.0, coverage), 1),
                "objective": (
                    "بحث وإنقاذ غريق واحد"
                    if len(victims) == 1
                    else f"بحث وإنقاذ {len(victims)} غرقى"
                ),
            },
            "timeline": [
                {"time_s": 0, "title": "جاهزية الأسطول", "phase": "PREPARATION"},
                {"time_s": 30, "title": "بدء المسح", "phase": "SCANNING"},
                {"time_s": 120, "title": "تأكيد هدف", "phase": "TRACKING"},
                {"time_s": 260, "title": "إرسال الإنقاذ", "phase": "RESCUE"},
                {"time_s": 360, "title": "العودة للشاطئ", "phase": "RETURN"},
            ],
            "events": self._events,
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
