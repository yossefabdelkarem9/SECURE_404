# PLAN_ERRATA — تصحيحات وترتيب التنفيذ المقترح لخطة الإصلاح

بناءً على التدقيق الميداني في `docs/audit/AUDIT_R1.md`، تبيّن أن المستودع يتقدم على الوصف الأولي في `AEGIS_REMEDIATION_PLAN.md` في عدة وحدات. لا نعدّل `AEGIS_REMEDIATION_PLAN.md` مباشرةً إلا عبر ADR، ونوثّق هنا الفروقات وترتيب التنفيذ الفعلي.

## 1. بنود منجزة مسبقاً (لا تحتاج إعادة بناء من الصفر)

| البند في الخطة | الحالة الفعلية | المرجع في الكود |
|---|---|---|
| `A1` (`frames.py` + `R-02`) | منجز بالكامل (572 سطر، اختبارات شاملة) | `src/aegis/perception/frames.py` |
| `A3` (جزئياً: `FleetGateway` + `CommandGate`) | منجز لمسار الأسطول (`SwarmMissionRunner`) فقط | `src/aegis/orchestration/fleet_gateway.py` |
| `D1` (`CoveragePlanner`) | منجز (940 سطر) | `src/aegis/planning/coverage.py` |
| `D4` (`RescueFeasibility` + `Allocator`) | منجز | `src/aegis/planning/feasibility.py`, `allocator.py` |
| `D5` (`IncidentManager`) | منجز (980 سطر) | `src/aegis/orchestration/incident_manager.py` |
| `D6` (جزئياً: `VisualServoing`) | منجز جزئياً | `src/aegis/planning/visual_servoing.py` |
| `E3` (`PlanCompiler`) | منجز | `src/aegis/cognitive/plan_compiler.py` |
| `E4` (`PlanValidator` V-01..V-12) | منجز | `src/aegis/cognitive/plan_validator.py` |
| `E5` (`ApprovalGate`) | منجز | `src/aegis/cognitive/approval_gate.py` |

## 2. ترتيب التنفيذ المُحدَّث لـ Phase 0 (حتى بوابة G0)

1. **`A3-fix` (أولوية قصوى — إغلاق ثغرة R-01):** تمرير كل أوامر `MissionRunner.run()` عبر `FleetGateway` / `CommandGate` بدلاً من استدعاء `adapter` مباشرةً.
2. **`A2` (`DroneFSM` + `R-03` + `R-04`):** بناء `DroneFSM` في `src/aegis/core/state_machine.py` (أو `drone_fsm.py` مع إعادة التصدير)، ومصفوفة `can_accept` (§5.3)، ومواءمة `SimDroneState` (`HOVERING`, `TRANSIT`)، وتوحيد مصدر `FAILSAFE_TIMEOUT_S`، وإضافة `scripts/gen_fsm_docs.py`.
3. **`A4` (`contracts/payloads.py`):** نماذج حمولة صلبة لكل `EventType` + `make_envelope` + تحديث `export.py` والناشرين.
4. **`A5` (`SystemSettings` + `AdapterFactory` + `app.py` + `CLI`):** جذر التركيب وملفات البروفايلات (`sim_lite`, `sim_full`, `hil_indoor`, `field`).
5. **`A6` (Bus Benchmark):** قياس زمن الاستجابة والإنتاجية في `scripts/bench_bus.py`.
6. **`A7` (Engineering Hygiene):** `import-linter`، `pytest-cov` (85% عام / 95% فروع للحرج)، `Makefile`، `.pre-commit-config.yaml`، `docs/architecture.md`، `docs/adr/0001-coordination-framework.md`، `CHANGELOG.md`.
7. **بوابة `G0`:** التحقق الكامل وإصدار `docs/gates/G0_REPORT.md`.
