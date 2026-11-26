"""Tests for Task 1.3: Clock, InProcBus and EventStore."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aegis.contracts import Envelope, EventType
from aegis.core import (
    SIM_DT,
    TELEMETRY_MIN_INTERVAL_S,
    Clock,
    EventStore,
    InProcBus,
    RealClock,
    SimClock,
    event_topics,
    topic_matches,
)


def _uuid7(counter: int) -> str:
    return f"0193f0a0-0000-7000-8000-{counter:012x}"


def _envelope(
    counter: int,
    *,
    event_type: EventType = EventType.MISSION_STATE_CHANGED,
    mission_id: str | None = "M1",
    source: str = "ORCHESTRATOR",
    ts_mono: float = 0.0,
    payload: dict[str, Any] | None = None,
) -> Envelope:
    return Envelope(
        event_id=_uuid7(counter),
        seq=counter,
        ts_utc="2026-11-21T12:00:00+00:00",
        ts_mono=ts_mono,
        mission_id=mission_id,
        source=source,
        type=event_type,
        payload={} if payload is None else payload,
    )


async def _tick() -> None:
    """Yield to the event loop without using the banned ``asyncio.sleep``."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[None] = loop.create_future()
    loop.call_soon(future.set_result, None)
    await future


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------


async def test_sim_clock_advances_in_fixed_steps() -> None:
    clock = SimClock()
    start_utc = clock.now_utc()

    assert clock.now_mono() == 0.0
    assert clock.step_s == SIM_DT

    await clock.sleep(SIM_DT)
    assert clock.now_mono() == pytest.approx(SIM_DT)

    await clock.sleep(0.01)
    assert clock.now_mono() == pytest.approx(2 * SIM_DT)

    await clock.sleep(0.06)
    assert clock.now_mono() == pytest.approx(4 * SIM_DT)
    assert clock.now_utc() - start_utc == timedelta(seconds=4 * SIM_DT)


async def test_sim_clock_honours_time_scale() -> None:
    clock = SimClock(time_scale=5.0)
    await clock.sleep(0.1)
    assert clock.now_mono() == pytest.approx(0.5)
    assert clock.now() == clock.now_mono()


async def test_sim_clock_is_deterministic() -> None:
    async def scenario() -> tuple[float, datetime]:
        clock = SimClock()
        await clock.sleep(0.05)
        await clock.sleep(0.2)
        await clock.sleep(0.01)
        return clock.now_mono(), clock.now_utc()

    first = await scenario()
    second = await scenario()
    assert first == second


async def test_sim_clock_wakes_concurrent_sleepers_in_deadline_order() -> None:
    clock = SimClock()
    order: list[str] = []

    async def sleeper(name: str, dt: float) -> None:
        await clock.sleep(dt)
        order.append(name)

    await asyncio.wait_for(
        asyncio.gather(sleeper("late", 0.2), sleeper("early", 0.1)),
        timeout=1.0,
    )

    assert order == ["early", "late"]
    assert clock.now_mono() == pytest.approx(0.2)


async def test_sim_clock_rejects_invalid_parameters() -> None:
    with pytest.raises(ValueError):
        SimClock(time_scale=0)
    with pytest.raises(ValueError):
        SimClock(dt=0)
    with pytest.raises(ValueError):
        SimClock(start_mono=-1)
    with pytest.raises(ValueError):
        SimClock(start_mono=0.03)
    with pytest.raises(ValueError):
        SimClock(start_utc=datetime(2026, 1, 1))


async def test_real_clock_and_clock_protocol() -> None:
    clock = RealClock()
    assert isinstance(clock, Clock)
    assert isinstance(SimClock(), Clock)

    before = clock.now_mono()
    await clock.sleep(0.001)
    assert clock.now_mono() >= before
    assert clock.now_utc().utcoffset() == timedelta(0)


# ---------------------------------------------------------------------------
# Event bus: patterns, ordering, lossy/lossless, isolation
# ---------------------------------------------------------------------------


def test_event_topics_and_pattern_matching() -> None:
    event = _envelope(1, event_type=EventType.TELEMETRY, source="SCOUT_01")
    topics = event_topics(event)

    assert "SCOUT_01.TELEMETRY" in topics
    assert "SCOUT_01.telemetry" in topics
    assert "drone.SCOUT_01.telemetry" in topics

    assert topic_matches("*", "anything")
    assert topic_matches("drone.*.telemetry", "drone.SCOUT_01.telemetry")
    assert topic_matches("SCOUT_01.*", "SCOUT_01.TELEMETRY")
    assert not topic_matches(
        "drone.*.telemetry", "drone.SCOUT_01.TARGET_CONFIRMED"
    )
    assert not topic_matches(
        "drone.*.telemetry", "drone.SCOUT_01.extra.telemetry"
    )


async def test_subscription_receives_matching_events_in_order() -> None:
    bus = InProcBus()
    received: list[int] = []
    done = asyncio.Event()

    async def handler(event: Envelope) -> None:
        await _tick()
        received.append(event.seq)
        if len(received) == 5:
            done.set()

    subscription = bus.subscribe("drone.*.telemetry", handler)
    try:
        await bus.publish(_envelope(1, event_type=EventType.TARGET_CONFIRMED))
        for counter in range(2, 7):
            await bus.publish(
                _envelope(
                    counter,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_01",
                    ts_mono=0.1 * counter,
                )
            )

        await asyncio.wait_for(done.wait(), timeout=1.0)
        assert received == [2, 3, 4, 5, 6]
        assert subscription.dropped_count == 0
        assert subscription.handler_errors == 0
    finally:
        await subscription.close()
        await bus.close()


async def test_star_subscription_receives_every_event() -> None:
    bus = InProcBus()
    received: list[EventType] = []
    done = asyncio.Event()

    async def handler(event: Envelope) -> None:
        await _tick()
        received.append(event.type)
        if len(received) == 3:
            done.set()

    subscription = bus.subscribe("*", handler)
    try:
        await bus.publish(_envelope(1, event_type=EventType.TARGET_CONFIRMED))
        await bus.publish(_envelope(2, event_type=EventType.SAFETY_VETO))
        await bus.publish(_envelope(3, event_type=EventType.REPORT_READY))

        await asyncio.wait_for(done.wait(), timeout=1.0)
        assert received == [
            EventType.TARGET_CONFIRMED,
            EventType.SAFETY_VETO,
            EventType.REPORT_READY,
        ]
    finally:
        await subscription.close()
        await bus.close()


async def test_lossy_subscription_drops_oldest() -> None:
    bus = InProcBus()
    started = asyncio.Event()
    release = asyncio.Event()
    done = asyncio.Event()
    received: list[int] = []

    async def handler(event: Envelope) -> None:
        await _tick()
        received.append(event.seq)
        started.set()
        await release.wait()
        if len(received) == 3:
            done.set()

    subscription = bus.subscribe("*", handler, qsize=2, lossy=True)
    try:
        await bus.publish(_envelope(1))
        await asyncio.wait_for(started.wait(), timeout=1.0)

        for counter in (2, 3, 4, 5):
            await bus.publish(_envelope(counter))

        assert subscription.dropped_count == 2
        assert subscription.backpressure_count == 0
        assert bus.dropped_count == 2

        release.set()
        await asyncio.wait_for(done.wait(), timeout=1.0)
        assert received == [1, 4, 5]
    finally:
        release.set()
        await subscription.close()
        await bus.close()


async def test_non_lossy_subscription_never_drops_and_applies_backpressure() -> None:
    bus = InProcBus()
    started = asyncio.Event()
    release = asyncio.Event()
    done = asyncio.Event()
    publisher_started = asyncio.Event()
    received: list[int] = []

    async def handler(event: Envelope) -> None:
        await _tick()
        received.append(event.seq)
        started.set()
        await release.wait()
        if len(received) == 3:
            done.set()

    subscription = bus.subscribe("*", handler, qsize=1, lossy=False)
    publisher: asyncio.Task[None] | None = None
    try:
        await bus.publish(_envelope(1))
        await asyncio.wait_for(started.wait(), timeout=1.0)
        await bus.publish(_envelope(2))

        async def publish_third() -> None:
            publisher_started.set()
            await bus.publish(_envelope(3))

        publisher = asyncio.create_task(publish_third())
        await asyncio.wait_for(publisher_started.wait(), timeout=1.0)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(publisher), timeout=0.05)

        assert not publisher.done()
        assert subscription.dropped_count == 0
        assert subscription.backpressure_count == 1
        assert bus.dropped_count == 0

        release.set()
        await asyncio.wait_for(publisher, timeout=1.0)
        await asyncio.wait_for(done.wait(), timeout=1.0)
        assert received == [1, 2, 3]
    finally:
        release.set()
        if publisher is not None and not publisher.done():
            publisher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await publisher
        await subscription.close()
        await bus.close()


async def test_handler_exception_is_isolated() -> None:
    bus = InProcBus()
    good_received: list[int] = []
    bad_attempts: list[int] = []
    good_done = asyncio.Event()
    bad_twice = asyncio.Event()

    async def good_handler(event: Envelope) -> None:
        await _tick()
        good_received.append(event.seq)
        if len(good_received) == 2:
            good_done.set()

    async def bad_handler(event: Envelope) -> None:
        await _tick()
        bad_attempts.append(event.seq)
        if len(bad_attempts) == 2:
            bad_twice.set()
        raise RuntimeError("intentional handler failure")

    good_subscription = bus.subscribe("*", good_handler)
    bad_subscription = bus.subscribe("*", bad_handler)
    try:
        await bus.publish(_envelope(1))
        await bus.publish(_envelope(2))

        await asyncio.wait_for(good_done.wait(), timeout=1.0)
        await asyncio.wait_for(bad_twice.wait(), timeout=1.0)

        assert good_received == [1, 2]
        assert bad_attempts == [1, 2]
        assert bad_subscription.handler_errors >= 1
    finally:
        await good_subscription.close()
        await bad_subscription.close()
        await bus.close()


# ---------------------------------------------------------------------------
# Event store: WAL, append-only, telemetry throttling, replay
# ---------------------------------------------------------------------------


async def test_event_store_uses_wal_and_is_append_only(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"

    async with EventStore(db_path) as store:
        assert await store.journal_mode() == "wal"
        assert await store.append(_envelope(1)) is True
        assert await store.count_events("M1") == 1

    with sqlite3.connect(db_path) as conn, pytest.raises(
        sqlite3.IntegrityError, match="append-only"
    ):
        conn.execute("UPDATE events SET source = 'HACKED'")

    with sqlite3.connect(db_path) as conn, pytest.raises(
        sqlite3.IntegrityError, match="append-only"
    ):
        conn.execute("DELETE FROM events")

    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT source FROM events").fetchall()
    assert rows == [("ORCHESTRATOR",)]


async def test_telemetry_is_throttled_to_5hz(tmp_path: Path) -> None:
    interval = TELEMETRY_MIN_INTERVAL_S
    timestamps = (0.0, interval / 2, interval, interval * 1.25, interval * 2)
    expected_stored = {0.0, interval, interval * 2}

    async with EventStore(tmp_path / "events.db") as store:
        for counter, ts_mono in enumerate(timestamps):
            stored = await store.append(
                _envelope(
                    counter,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_01",
                    ts_mono=ts_mono,
                )
            )
            assert stored is (ts_mono in expected_stored)

        assert await store.count_events("M1") == 3

        assert (
            await store.append(
                _envelope(
                    10,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_02",
                    ts_mono=interval / 2,
                )
            )
            is True
        )
        assert await store.count_events("M1") == 4


async def test_non_telemetry_events_are_not_throttled(tmp_path: Path) -> None:
    async with EventStore(tmp_path / "events.db") as store:
        for counter, ts_mono in enumerate((0.0, 0.01, 0.02)):
            assert (
                await store.append(
                    _envelope(
                        counter,
                        event_type=EventType.TARGET_CONFIRMED,
                        ts_mono=ts_mono,
                    )
                )
                is True
            )
        assert await store.count_events("M1") == 3


async def test_duplicate_event_id_is_idempotent(tmp_path: Path) -> None:
    async with EventStore(tmp_path / "events.db") as store:
        event = _envelope(1)
        assert await store.append(event) is True
        assert await store.append(event) is False
        assert await store.count_events("M1") == 1


async def test_telemetry_watermark_survives_reconnect(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"
    async with EventStore(db_path) as store:
        assert (
            await store.append(
                _envelope(
                    1,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_01",
                    ts_mono=1.0,
                )
            )
            is True
        )

    async with EventStore(db_path) as store:
        assert (
            await store.append(
                _envelope(
                    2,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_01",
                    ts_mono=1.1,
                )
            )
            is False
        )
        assert (
            await store.append(
                _envelope(
                    3,
                    event_type=EventType.TELEMETRY,
                    source="SCOUT_01",
                    ts_mono=1.2,
                )
            )
            is True
        )
        assert await store.count_events("M1") == 2


async def test_replay_orders_events_and_paces_sim_clock(tmp_path: Path) -> None:
    bus = InProcBus()
    received: list[Envelope] = []
    done = asyncio.Event()

    async def handler(event: Envelope) -> None:
        await _tick()
        received.append(event)
        if len(received) == 3:
            done.set()

    subscription = bus.subscribe("*", handler)
    clock = SimClock()
    try:
        async with EventStore(tmp_path / "events.db", bus=bus) as store:
            assert (
                await store.append(
                    _envelope(
                        1,
                        event_type=EventType.MISSION_STATE_CHANGED,
                        ts_mono=0.0,
                    )
                )
                is True
            )
            assert (
                await store.append(
                    _envelope(
                        2,
                        event_type=EventType.TELEMETRY,
                        source="SCOUT_01",
                        ts_mono=0.2,
                    )
                )
                is True
            )
            assert (
                await store.append(
                    _envelope(
                        3,
                        event_type=EventType.TARGET_CONFIRMED,
                        ts_mono=0.4,
                    )
                )
                is True
            )
            assert (
                await store.append(
                    _envelope(
                        4,
                        event_type=EventType.TARGET_CONFIRMED,
                        mission_id="M2",
                        ts_mono=0.6,
                    )
                )
                is True
            )

            replayed = await store.replay("M1", 2.0, clock=clock)

        await asyncio.wait_for(done.wait(), timeout=1.0)
        assert [event.event_id for event in received] == [
            event.event_id for event in replayed
        ]
        assert [event.type for event in received] == [
            EventType.MISSION_STATE_CHANGED,
            EventType.TELEMETRY,
            EventType.TARGET_CONFIRMED,
        ]
        assert clock.now_mono() == pytest.approx(0.2)
    finally:
        await subscription.close()
        await bus.close()


async def test_replay_empty_mission_returns_empty(tmp_path: Path) -> None:
    async with EventStore(tmp_path / "events.db") as store:
        assert await store.replay("MISSING") == []


async def test_replay_requires_bus_and_positive_speed(tmp_path: Path) -> None:
    async with EventStore(tmp_path / "events.db") as store:
        assert await store.append(_envelope(1)) is True
        with pytest.raises(ValueError, match="EventBus"):
            await store.replay("M1")
        with pytest.raises(ValueError, match="speed"):
            await store.replay("M1", 0.0)


async def test_mission_summary_upsert(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"
    async with EventStore(db_path) as store:
        await store.upsert_mission(
            "M1",
            "RUNNING",
            created_ts_utc="2026-11-21T12:00:00+00:00",
        )
        await store.upsert_mission(
            "M1",
            "CLOSED",
            created_ts_utc="2026-11-21T12:00:00+00:00",
        )

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT state FROM missions WHERE mission_id = 'M1'"
        ).fetchone()
    assert row == ("CLOSED",)
