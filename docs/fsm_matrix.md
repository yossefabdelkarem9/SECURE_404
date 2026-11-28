# AEGIS Swarm C2 — FSM Transition & Command Matrix

Generated from `src/aegis/core/drone_fsm.py` and `src/aegis/core/state_machine.py`.

## 1. DroneFSM Transitions (§5.2)

| From | Event | To | Guard | Description |
|---|---|---|---|---|
| `ABORTING` | `ABORT_COMPLETE` | `RTL` | always | abort -> RTL |
| `ABORTING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `ABORTING` | `LAND` | `LANDING` | always | abort -> land |
| `ARMED` | `DISARM` | `IDLE` | always | disarm on ground |
| `ARMED` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `ARMED` | `TAKEOFF` | `TAKEOFF` | safety approved | takeoff command |
| `DISCONNECTED` | `CONNECT` | `IDLE` | capabilities received | connect succeeded |
| `DROPPING` | `ABORT` | `ABORTING` | always | mission aborted |
| `DROPPING` | `DROP_ACK` | `ON_SCENE` | always | payload release acknowledged |
| `DROPPING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `DROPPING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `DROPPING` | `LAND` | `LANDING` | always | immediate landing |
| `DROPPING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `FAULT` | `LAND` | `LANDING` | always | fault emergency land |
| `FAULT` | `RTL` | `RTL` | always | fault recovery RTL |
| `HOLD` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `HOLD` | `LINK_LOST` | `LINK_LOST` | heartbeat_age > link_rtl_s | extended link loss |
| `HOLD` | `RECOVER_HOLD` | `HOVERING` | link stable | recovered from hold |
| `HOVERING` | `ABORT` | `ABORTING` | always | mission aborted |
| `HOVERING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `HOVERING` | `GOTO` | `TRANSIT` | supports goto_local | goto accepted |
| `HOVERING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `HOVERING` | `LAND` | `LANDING` | always | immediate landing |
| `HOVERING` | `ORBIT` | `ORBITING` | camera & visual_servoing | orbit command |
| `HOVERING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `IDLE` | `DISCONNECT` | `DISCONNECTED` | always | disconnect from idle |
| `IDLE` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `IDLE` | `PREFLIGHT_START` | `PREFLIGHT` | always | mission assigned or preflight check |
| `LANDED` | `DISARM` | `IDLE` | always | disarm after landing |
| `LANDED` | `DISCONNECT` | `DISCONNECTED` | always | disconnect after landing |
| `LANDED` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `LANDING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `LANDING` | `TOUCHDOWN` | `LANDED` | always | touchdown |
| `LINK_LOST` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `LINK_LOST` | `LAND` | `LANDING` | always | link-lost failsafe land |
| `LINK_LOST` | `RTL` | `RTL` | always | link-lost failsafe RTL |
| `ON_SCENE` | `ABORT` | `ABORTING` | always | mission aborted |
| `ON_SCENE` | `DROP_APPROVED` | `DROPPING` | approval & alt<=drop_alt & confirm<=5s | drop approved |
| `ON_SCENE` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `ON_SCENE` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `ON_SCENE` | `LAND` | `LANDING` | always | immediate landing |
| `ON_SCENE` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `ON_SCENE` | `TOW_APPROVED` | `TOWING` | approval & grab & hook & shore & energy & wind | tow approved |
| `ORBITING` | `ABORT` | `ABORTING` | always | mission aborted |
| `ORBITING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `ORBITING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `ORBITING` | `LAND` | `LANDING` | always | immediate landing |
| `ORBITING` | `ORBIT_DONE` | `HOVERING` | always | orbit completed or target lost |
| `ORBITING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `PREFLIGHT` | `ARM` | `ARMED` | battery>=min & IMU & link & geofence & home & payload | preflight passed |
| `PREFLIGHT` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `PREFLIGHT` | `PREFLIGHT_FAIL` | `IDLE` | always | preflight failed, return to idle with reason |
| `RELEASING` | `ABORT` | `ABORTING` | always | mission aborted |
| `RELEASING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `RELEASING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `RELEASING` | `LAND` | `LANDING` | always | immediate landing |
| `RELEASING` | `RELEASE_DONE` | `RTL` | always | tow line released |
| `RELEASING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `RTL` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `RTL` | `LAND` | `LANDING` | always | reached home, descend |
| `SCANNING` | `ABORT` | `ABORTING` | always | mission aborted |
| `SCANNING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `SCANNING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `SCANNING` | `LAND` | `LANDING` | always | immediate landing |
| `SCANNING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `SCANNING` | `TARGET_CONFIRMED` | `TRACKING` | HOVER_AND_TRACK policy | target confirmed while scanning |
| `TAKEOFF` | `ABORT` | `ABORTING` | always | mission aborted |
| `TAKEOFF` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `TAKEOFF` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `TAKEOFF` | `LAND` | `LANDING` | always | immediate landing |
| `TAKEOFF` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `TAKEOFF` | `TAKEOFF_COMPLETE` | `HOVERING` | altitude within tolerance | reached takeoff altitude |
| `TOWING` | `ABORT` | `ABORTING` | always | mission aborted |
| `TOWING` | `ARRIVE_SHORE` | `RELEASING` | within safe shore radius | arrived at shore |
| `TOWING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `TOWING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `TOWING` | `LAND` | `LANDING` | always | immediate landing |
| `TOWING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `TOWING` | `TOW_ABORT` | `HOLD` | tow abort condition | tow aborted -> release & ground team |
| `TRACKING` | `ABORT` | `ABORTING` | always | mission aborted |
| `TRACKING` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `TRACKING` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `TRACKING` | `LAND` | `LANDING` | always | immediate landing |
| `TRACKING` | `RESUME_SCAN` | `SCANNING` | always | incident handed off or closed, resume sector |
| `TRACKING` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |
| `TRANSIT` | `ABORT` | `ABORTING` | always | mission aborted |
| `TRANSIT` | `ARRIVE_SCENE` | `ON_SCENE` | rescue unit & within target sigma | rescue arrived at target scene |
| `TRANSIT` | `ARRIVE_SECTOR` | `SCANNING` | at sector entry & GRID_SCAN | arrived at coverage sector |
| `TRANSIT` | `FAULT` | `FAULT` | always | critical hardware/power fault |
| `TRANSIT` | `HOLD` | `HOLD` | always | safety veto or short link loss |
| `TRANSIT` | `LAND` | `LANDING` | always | immediate landing |
| `TRANSIT` | `RTL` | `RTL` | always | mission end / low batt / supervisor RTL |

## 2. Command Acceptance Matrix (§5.3)

| State | `arm` | `takeoff` | `goto_local` | `set_velocity` | `release_payload` | `start_tow` | `stop_tow` | `rtl` | `land` | `kill` |
|---|---|---|---|---|---|---|---|---|---|---|
| `DISCONNECTED` | — | — | — | — | — | — | — | — | — | ✅ |
| `IDLE` | — | — | — | — | — | — | — | — | — | ✅ |
| `PREFLIGHT` | ✅ | — | — | — | — | — | — | — | — | ✅ |
| `ARMED` | — | ✅ | — | — | — | — | — | — | — | ✅ |
| `TAKEOFF` | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| `HOVERING` | — | — | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ |
| `TRANSIT` | — | — | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ |
| `SCANNING` | — | — | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ |
| `ORBITING` | — | — | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ |
| `TRACKING` | — | — | ✅ | ✅ | — | — | — | ✅ | ✅ | ✅ |
| `RTL` | — | — | — | — | — | — | — | — | ✅ | ✅ |
| `LANDING` | — | — | — | — | — | — | — | — | — | ✅ |
| `LANDED` | — | — | — | — | — | — | — | — | — | ✅ |
| `ON_SCENE` | — | — | ✅ | ✅ | — | ✅ | — | ✅ | ✅ | ✅ |
| `DROPPING` | — | — | — | — | ✅ | — | — | ✅ | ✅ | ✅ |
| `TOWING` | — | — | — | — | — | — | ✅ | ✅ | ✅ | ✅ |
| `RELEASING` | — | — | — | — | — | — | ✅ | ✅ | ✅ | ✅ |
| `HOLD` | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| `LINK_LOST` | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| `FAULT` | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |
| `ABORTING` | — | — | — | — | — | — | — | ✅ | ✅ | ✅ |

## 3. MissionFSM Transitions (§5.4)

| From | Event | To |
|---|---|---|
| `APPROVED` | `ABORT` | `ABORTED` |
| `APPROVED` | `FAIL` | `FAILED` |
| `APPROVED` | `START` | `RUNNING` |
| `AWAITING_APPROVAL` | `ABORT` | `ABORTED` |
| `AWAITING_APPROVAL` | `APPROVE` | `APPROVED` |
| `AWAITING_APPROVAL` | `FAIL` | `FAILED` |
| `AWAITING_APPROVAL` | `REJECT` | `REJECTED` |
| `COMPLETING` | `ABORT` | `ABORTED` |
| `COMPLETING` | `FAIL` | `FAILED` |
| `COMPLETING` | `REPORT` | `REPORTING` |
| `DRAFT` | `ABORT` | `ABORTED` |
| `DRAFT` | `FAIL` | `FAILED` |
| `DRAFT` | `VALIDATE` | `VALIDATING` |
| `INCIDENT_ACTIVE` | `ABORT` | `ABORTED` |
| `INCIDENT_ACTIVE` | `CLOSE_INCIDENT` | `RUNNING` |
| `INCIDENT_ACTIVE` | `COMPLETE` | `COMPLETING` |
| `INCIDENT_ACTIVE` | `FAIL` | `FAILED` |
| `REPORTING` | `ABORT` | `ABORTED` |
| `REPORTING` | `CLOSE` | `CLOSED` |
| `REPORTING` | `FAIL` | `FAILED` |
| `RUNNING` | `ABORT` | `ABORTED` |
| `RUNNING` | `COMPLETE` | `COMPLETING` |
| `RUNNING` | `FAIL` | `FAILED` |
| `RUNNING` | `OPEN_INCIDENT` | `INCIDENT_ACTIVE` |
| `VALIDATING` | `ABORT` | `ABORTED` |
| `VALIDATING` | `FAIL` | `FAILED` |
| `VALIDATING` | `REJECT` | `REJECTED` |
| `VALIDATING` | `REQUEST_APPROVAL` | `AWAITING_APPROVAL` |
