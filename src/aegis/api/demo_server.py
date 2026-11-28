"""Interactive browser demo for the Sim-Lite world."""

from __future__ import annotations

import asyncio
import contextlib
import math
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse

from aegis.adapters import ScenarioSpec, SimWorld, VictimState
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
    _victim_reached_shore: bool = field(default=False, init=False)
    _towing_start: dict[str, tuple[float, float]] = field(
        default_factory=dict,
        init=False,
    )

    def load(self) -> None:
        scenario = ScenarioSpec.load(self.scenario_path)
        self._world = SimWorld(
            clock=self._clock,
            scenario=scenario,
            world_config=load_world_config(),
        )
        self._now_s = 0.0
        self._histories = {}
        self._victim_reached_shore = False
        self._towing_start = {
            victim.victim_id: victim.pos_enu
            for victim in self._world.victims.values()
        }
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
                self._sync_rescue_entities()

    def _sync_rescue_entities(self) -> None:
        if self._world is None:
            return
        rescue_allowed = self._world.scenario.name not in {
            "false_positives_storm",
            "low_battery",
        }
        if not rescue_allowed:
            return
        if 340 <= self._now_s < 500:
            shore = (300.0, 195.0)
            progress = (self._now_s - 340.0) / 160.0
            for victim_id, victim in self._world.victims.items():
                start = self._towing_start.get(victim_id, victim.pos_enu)
                victim.pos_enu = self._interpolate(start, shore, progress)
                victim.state = VictimState.HOLDING_FLOTATION
        elif self._now_s >= 500:
            for victim in self._world.victims.values():
                victim.pos_enu = (300.0, 195.0)
                victim.state = VictimState.HOLDING_FLOTATION
            self._victim_reached_shore = True

    def _mission_phase(self) -> tuple[str, str, int]:
        scenario_name = (
            self._world.scenario.name if self._world is not None else "sar_basic"
        )
        if scenario_name == "false_positives_storm":
            if self._now_s < 110:
                return "SCANNING", "مسح وسط عوامل طقس وجسم كاذب", 35
            if self._now_s < 220:
                return "FALSE_POSITIVE", "رفض تأكيد هدف غير مؤكد", 58
            return "COMPLETE", "أغلقت المهمة دون إنقاذ غير مؤكد", 100
        if scenario_name == "low_battery":
            if self._now_s < 250:
                return "SCANNING", "تقييم جدوى مهمة الإنقاذ", 45
            return "GROUND_TEAM", "لا جدوى للطائرة؛ فريق بري بديل", 100
        if self._now_s < 20:
            return "PREPARATION", "تمهيد وجاهزية الأسطول", 8
        if self._now_s < 110:
            return "SCANNING", "مسح ومراقبة القطاع", 28
        if self._now_s < 140:
            return "DETECTION", "اكتشاف هدف وتأكيده", 42
        if self._now_s < 210:
            return "TRACKING", "تتبع الهدف وإنشاء الحادثة", 62
        if self._now_s < 250:
            return "APPROVAL", "بانتظار موافقة بشرية على السحب", 72
        if self._now_s < 340:
            return "RESCUE", "إسقاط الطافية والتحرك إلى الغريق", 84
        if self._now_s < 500:
            return "TOWING", "السحب إلى نقطة الشاطئ", 92
        return "COMPLETE", "وصل الغريق للشاطئ وأُغلقت المهمة", 100

    @staticmethod
    def _point_on_path(
        points: list[tuple[float, float]],
        progress: float,
    ) -> tuple[float, float]:
        """Move deterministically along an ordered path."""
        if not points:
            return (0.0, 0.0)
        progress = min(1.0, max(0.0, progress))
        distances: list[float] = [0.0]
        for start, end in pairwise(points):
            distances.append(distances[-1] + math.dist(start, end))
        total = distances[-1]
        target = progress * total
        for index in range(len(points) - 1):
            if distances[index + 1] >= target:
                segment = distances[index + 1] - distances[index]
                ratio = 0.0 if segment <= 0 else (target - distances[index]) / segment
                start = points[index]
                end = points[index + 1]
                return (
                    start[0] + (end[0] - start[0]) * ratio,
                    start[1] + (end[1] - start[1]) * ratio,
                )
        return points[-1]

    def _interpolate(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        progress: float,
    ) -> tuple[float, float]:
        progress = min(1.0, max(0.0, progress))
        return (
            start[0] + (end[0] - start[0]) * progress,
            start[1] + (end[1] - start[1]) * progress,
        )

    def _drone_position(
        self,
        entry: Any,
        index: int,
        victim: Any | None,
    ) -> tuple[float, float, float]:
        world = self._world
        if world is None:
            home = entry.home
            return (float(home[0]), float(home[1]), float(home[2]))
        home_e, home_n, home_u = entry.home
        phase = self._now_s
        if "RESCUE" in entry.drone_id:
            rescue_allowed = world.scenario.name not in {
                "false_positives_storm",
                "low_battery",
            }
            if not rescue_allowed:
                return home_e, home_n, home_u + 8.0
            if phase < 250:
                return home_e, home_n, home_u + 8.0
            if 250 <= phase < 340 and victim is not None:
                approach = self._interpolate(
                    (home_e, home_n),
                    victim.pos_enu,
                    (phase - 250.0) / 90.0,
                )
                return (*approach, home_u + 8.0)
            if 340 <= phase < 500 and victim is not None:
                return (*victim.pos_enu, home_u + 8.0)
            if phase >= 500:
                return_position = self._interpolate(
                    (300.0, 195.0),
                    (home_e, home_n),
                    (phase - 500.0) / 120.0,
                )
                return (*return_position, home_u + 8.0)
        if "ESP32" in entry.drone_id:
            east = 70.0 + math.cos(phase * 0.02 + index) * 35.0
            north = 180.0 + math.sin(phase * 0.02 + index) * 28.0
            return east, north, 25.0
        if "SCOUT" in entry.drone_id:
            lane_offset = 0.0 if entry.drone_id == "SCOUT_01" else 55.0
            lawn = [
                (60.0 + lane_offset, 60.0),
                (240.0 + lane_offset, 60.0),
                (240.0 + lane_offset, 140.0),
                (60.0 + lane_offset, 140.0),
                (60.0 + lane_offset, 220.0),
                (240.0 + lane_offset, 220.0),
                (240.0 + lane_offset, 300.0),
                (60.0 + lane_offset, 300.0),
                (60.0 + lane_offset, 360.0),
            ]
            if phase < 20:
                return home_e, home_n, home_u + 30.0 + index * 5.0
            if 20 <= phase < 110:
                progress = (phase - 20.0) / 90.0
                scan_position = self._point_on_path(lawn, progress)
                return (*scan_position, home_u + 30.0 + index * 5.0)
            if (
                110 <= phase < 500
                and victim is not None
                and world.scenario.name not in {
                    "false_positives_storm",
                    "low_battery",
                }
            ):
                if entry.drone_id == "SCOUT_01":
                    return (*victim.pos_enu, home_u + 35.0)
                backup_position = self._point_on_path(
                    lawn,
                    (phase - 110.0) / 390.0,
                )
                return (*backup_position, home_u + 35.0)
            fallback_position = self._point_on_path(
                lawn,
                (phase - 110.0) / 390.0,
            )
            return (*fallback_position, home_u + 30.0 + index * 5.0)
        return home_e, home_n, home_u

    def _ensure_events(self) -> None:
        thresholds = (
            (20.0, "info", "انطلاق الاستطلاع", "مواقع الانطلاق ومسارات المسح مفعلة"),
            (110.0, "warning", "اكتشاف هدف مرشح", "تم جمع إطار بصري وإرسال موقعه"),
            (140.0, "info", "تأكيد التتبع", "درون الاستطلاع يثبت على الغريق"),
            (250.0, "critical", "طلب موافقة إنقاذ", "السحب والإفلات يحتاجان موافقة بشرية"),
            (340.0, "info", "تم إسقاط الطافية", "وحدة الإنقاذ تبدأ السحب"),
            (500.0, "warning", "الوصول للشاطئ", "تحرير الخط وإعادة الدرون إلى الرصيف"),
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
        self._sync_rescue_entities()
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
            if "RESCUE" in entry.drone_id:
                rescue_allowed = self._world.scenario.name not in {
                    "false_positives_storm",
                    "low_battery",
                }
                if not rescue_allowed:
                    status = "STANDBY" if self._now_s < 500 else "RETURN"
                elif self._now_s < 250:
                    status = "STANDBY"
                elif self._now_s < 340:
                    status = "APPROACH"
                elif self._now_s < 500:
                    status = "TOW"
                else:
                    status = "RETURN"
            elif entry.drone_id == "SCOUT_01" and 140 <= self._now_s < 500:
                status = "TRACK"
            elif (
                self._world.scenario.name == "link_loss"
                and 8 <= self._now_s <= 20
                and entry.drone_id == "SCOUT_01"
            ):
                status = "LINK_LOSS"
            else:
                status = "SEARCH"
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
