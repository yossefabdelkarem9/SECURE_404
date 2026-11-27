"""Durable, append-only event store with deterministic replay.

The store is the audit/diagnostic backbone of AEGIS:

- SQLite in WAL mode for concurrent readers while a writer appends.
- ``events`` is append-only at the database level: ``UPDATE`` and ``DELETE``
  are rejected by triggers, so the log can be trusted for event sourcing.
- Telemetry is persisted at most at 5 Hz per ``(mission, source)``; higher
  rates are useful on the bus but wasteful in durable storage.
- ``replay`` republishes a mission's events in ``ts_mono`` order, paced by a
  :class:`~aegis.core.clock.SimClock`, so the same mission can be reproduced
  deterministically.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import TracebackType
from typing import Self

import aiosqlite

from aegis.contracts import Envelope, EventType

from .clock import SimClock
from .event_bus import EventBus

TELEMETRY_MIN_INTERVAL_S = 0.2
"""5 Hz maximum durable telemetry rate per (mission, source)."""

_EPS = 1e-9

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT    NOT NULL UNIQUE,
    schema_version TEXT    NOT NULL,
    source_seq     INTEGER NOT NULL,
    ts_utc         TEXT    NOT NULL,
    ts_mono        REAL    NOT NULL,
    mission_id     TEXT,
    correlation_id TEXT,
    type           TEXT    NOT NULL,
    source         TEXT    NOT NULL,
    payload_json   TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_mission_time
    ON events (mission_id, ts_mono, seq);

CREATE INDEX IF NOT EXISTS idx_events_telemetry_watermark
    ON events (type, mission_id, source, ts_mono);

CREATE TABLE IF NOT EXISTS missions (
    mission_id      TEXT PRIMARY KEY,
    created_ts_utc  TEXT NOT NULL,
    state           TEXT NOT NULL,
    plan_json       TEXT
);

CREATE TRIGGER IF NOT EXISTS events_no_update
BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events is append-only: UPDATE forbidden');
END;

CREATE TRIGGER IF NOT EXISTS events_no_delete
BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events is append-only: DELETE forbidden');
END;
"""

__all__ = ["TELEMETRY_MIN_INTERVAL_S", "EventStore"]


class EventStore:
    """Async SQLite event store (WAL, append-only events, replay)."""

    def __init__(
        self,
        db_path: str | Path = "storage/aegis.db",
        *,
        bus: EventBus | None = None,
    ) -> None:
        self._db_path = str(db_path)
        self._bus = bus
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()
        self._last_telemetry: dict[tuple[str | None, str], float] = {}

    async def connect(self) -> None:
        """Open the database, apply the schema and load telemetry watermarks."""
        if self._conn is not None:
            return

        if self._db_path != ":memory:":
            Path(self._db_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )

        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row
        async with conn.execute("PRAGMA journal_mode=WAL") as cursor:
            await cursor.fetchone()
        async with conn.execute("PRAGMA synchronous=NORMAL"):
            pass
        await conn.executescript(_SCHEMA_SQL)
        await conn.commit()
        self._conn = conn
        await self._load_telemetry_watermarks()

    async def close(self) -> None:
        """Close the database connection (idempotent)."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def __aenter__(self) -> Self:
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def append(self, ev: Envelope) -> bool:
        """Append one event; return ``False`` if throttled or already stored.

        Telemetry is throttled to :data:`TELEMETRY_MIN_INTERVAL_S` based on
        the event's ``ts_mono`` (not wall time), per ``(mission_id, source)``.
        Duplicate ``event_id`` values are ignored idempotently.
        """
        conn = self._require_conn()
        key = (ev.mission_id, ev.source)

        print("APPEND acquire", ev.type, flush=True)
        async with self._lock:
            print("APPEND locked", ev.type, flush=True)
            if ev.type is EventType.TELEMETRY:
                last = self._last_telemetry.get(key)
                if (
                    last is not None
                    and ev.ts_mono + _EPS < last + TELEMETRY_MIN_INTERVAL_S
                ):
                    return False

            payload_json = json.dumps(ev.payload, ensure_ascii=False, sort_keys=True)
            cursor = await conn.execute(
                """
                INSERT OR IGNORE INTO events (
                    event_id, schema_version, source_seq, ts_utc, ts_mono,
                    mission_id, correlation_id, type, source, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev.event_id,
                    ev.schema_version,
                    ev.seq,
                    ev.ts_utc,
                    ev.ts_mono,
                    ev.mission_id,
                    ev.correlation_id,
                    ev.type.value,
                    ev.source,
                    payload_json,
                ),
            )
            try:
                inserted = cursor.rowcount > 0
            finally:
                await cursor.close()
            await conn.commit()
            print("APPEND committed", ev.type, flush=True)

            if inserted and ev.type is EventType.TELEMETRY:
                self._last_telemetry[key] = ev.ts_mono
            return inserted

    async def fetch_events(self, mission_id: str) -> list[Envelope]:
        """Return one mission's events in deterministic chronological order."""
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT schema_version, event_id, source_seq, ts_utc, ts_mono,
                   mission_id, correlation_id, type, source, payload_json
            FROM events
            WHERE mission_id = ?
            ORDER BY ts_mono ASC, seq ASC
            """,
            (mission_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return [self._row_to_envelope(row) for row in rows]

    async def count_events(self, mission_id: str | None = None) -> int:
        """Count stored events, optionally filtered by mission."""
        conn = self._require_conn()
        if mission_id is None:
            query = "SELECT COUNT(*) AS n FROM events"
            params: tuple[str, ...] = ()
        else:
            query = "SELECT COUNT(*) AS n FROM events WHERE mission_id = ?"
            params = (mission_id,)

        async with conn.execute(query, params) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return 0
        return int(row["n"])

    async def journal_mode(self) -> str:
        """Return the active SQLite journal mode (should be ``wal``)."""
        conn = self._require_conn()
        async with conn.execute("PRAGMA journal_mode") as cursor:
            row = await cursor.fetchone()
        if row is None:
            return ""
        return str(row[0])

    async def upsert_mission(
        self,
        mission_id: str,
        state: str,
        *,
        created_ts_utc: str,
        plan_json: str | None = None,
    ) -> None:
        """Create or update the missions summary row."""
        conn = self._require_conn()
        print("UPSERT acquire", flush=True)
        async with self._lock:
            print("UPSERT locked", flush=True)
            await conn.execute(
                """
                INSERT INTO missions (mission_id, created_ts_utc, state, plan_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(mission_id) DO UPDATE SET
                    state = excluded.state,
                    plan_json = excluded.plan_json
                """,
                (mission_id, created_ts_utc, state, plan_json),
            )
            await conn.commit()

    async def replay(
        self,
        mission_id: str,
        speed: float = 1.0,
        *,
        bus: EventBus | None = None,
        clock: SimClock | None = None,
    ) -> list[Envelope]:
        """Republish a mission's stored events in order on a SimClock.

        ``speed`` is a multiplier: ``2.0`` halves every inter-event delay.
        The original event timestamps are preserved; the clock only paces the
        republication.  Delays are rounded up to the clock's fixed step.
        """
        if speed <= 0:
            raise ValueError("speed must be positive")

        events = await self.fetch_events(mission_id)
        if not events:
            return []

        target_bus = bus if bus is not None else self._bus
        if target_bus is None:
            raise ValueError("replay requires an EventBus")

        replay_clock = clock if clock is not None else SimClock()
        previous_ts = events[0].ts_mono
        for event in events:
            delta = max(0.0, (event.ts_mono - previous_ts) / speed)
            if delta > 0:
                await replay_clock.sleep(delta)
            await target_bus.publish(event)
            previous_ts = event.ts_mono

        return events

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("EventStore is not connected; call connect() first")
        return self._conn

    async def _load_telemetry_watermarks(self) -> None:
        conn = self._require_conn()
        async with conn.execute(
            """
            SELECT mission_id, source, MAX(ts_mono) AS max_ts
            FROM events
            WHERE type = ?
            GROUP BY mission_id, source
            """,
            (EventType.TELEMETRY.value,),
        ) as cursor:
            rows = await cursor.fetchall()

        watermarks: dict[tuple[str | None, str], float] = {}
        for row in rows:
            watermarks[(row["mission_id"], row["source"])] = float(row["max_ts"])
        self._last_telemetry = watermarks

    @staticmethod
    def _row_to_envelope(row: aiosqlite.Row) -> Envelope:
        return Envelope(
            schema_version=row["schema_version"],
            event_id=row["event_id"],
            seq=row["source_seq"],
            ts_utc=row["ts_utc"],
            ts_mono=row["ts_mono"],
            mission_id=row["mission_id"],
            correlation_id=row["correlation_id"],
            source=row["source"],
            type=EventType(row["type"]),
            payload=json.loads(row["payload_json"]),
        )
