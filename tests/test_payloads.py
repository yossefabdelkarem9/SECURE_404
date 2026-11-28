"""A4: Tests for typed event payload contracts and ``make_envelope``."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from aegis.contracts.events import EventType
from aegis.contracts.payloads import (
    PAYLOAD_MODELS,
    CommandSentPayload,
    DroneStateChangedPayload,
    NoPayload,
    make_envelope,
)


def test_every_event_type_has_a_payload_model() -> None:
    for event_type in EventType:
        assert event_type in PAYLOAD_MODELS, f"missing payload model for {event_type}"


def test_make_envelope_validates_typed_and_dict_payloads() -> None:
    payload = DroneStateChangedPayload(
        drone_id="SCOUT_01",
        **{"from": "DISCONNECTED", "to": "IDLE"},
    )
    env = make_envelope(
        event_id="00000001-0000-7000-8000-000000000001",
        seq=1,
        ts_utc="2026-11-27T00:00:00+00:00",
        ts_mono=1.0,
        source="SCOUT_01",
        event_type=EventType.DRONE_STATE_CHANGED,
        payload=payload,
        mission_id="M-1",
    )
    assert env.type is EventType.DRONE_STATE_CHANGED
    assert env.payload == {"drone_id": "SCOUT_01", "from": "DISCONNECTED", "to": "IDLE"}

    env2 = make_envelope(
        event_id="00000001-0000-7000-8000-000000000002",
        seq=2,
        ts_utc="2026-11-27T00:00:01+00:00",
        ts_mono=2.0,
        source="GATEWAY",
        event_type=EventType.COMMAND_SENT,
        payload=CommandSentPayload(
            command_id="cmd-1",
            drone_id="SCOUT_01",
            action="takeoff",
            params={"alt_m": 10.0},
        ),
    )
    assert env2.payload["action"] == "takeoff"


def test_make_envelope_rejects_invalid_or_extra_payload_fields() -> None:
    with pytest.raises(ValidationError):
        make_envelope(
            event_id="00000001-0000-7000-8000-000000000003",
            seq=1,
            ts_utc="2026-11-27T00:00:00+00:00",
            ts_mono=1.0,
            source="GATEWAY",
            event_type=EventType.COMMAND_SENT,
            payload={"command_id": "c1", "unexpected_field": 123},
        )


def test_no_payload_is_frozen_and_forbids_extra() -> None:
    empty = NoPayload()
    assert empty.model_dump() == {}
    with pytest.raises(ValidationError):
        NoPayload.model_validate({"extra": 1})
