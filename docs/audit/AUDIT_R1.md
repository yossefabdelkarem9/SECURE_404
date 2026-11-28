# تقرير التدقيق الشامل — AUDIT_R1

**التاريخ:** 2026-11-27  
**المدقق:** وكيل AEGIS (Phase 0 — مرحلة صفر)  
**نطاق التدقيق:** المستودع كاملاً حتى Task 2.4 (commit آخر)

---

## 1. مطابقة المعمارية

### 1.1 اتجاه الاعتمادية

| المستوى | الوصف | الحالة |
|---|---|---|
| L0: `contracts` | لا تستورد من أي طبقة أخرى | ✅ محققة |
| L1: `core` | تستورد فقط من `contracts` | ✅ محققة |
| L2: `adapters` | تستورد من `contracts` و`core` | ✅ محققة |
| L3: `perception`, `planning` | تستورد من `contracts`, `core`, `adapters` | ✅ محققة |
| L4: `cognitive`, `orchestration` | تستورد من الطبقات الأدنى | ✅ محققة |
| L5: `api`, `reporting` | قمة الهرم | ✅ (فارغان حالياً) |

**ملاحظة:** `perception/__init__.py` يعيد تصدير `ned_to_enu`/`enu_to_ned`/`R_ENU_NED`/`R_FRD_FLU` من `frames.py` — هذا صحيح وهدفه راحة الاستيراد، لكن لا يوجد كود خارج `frames.py` يستدعي تلك الدوال مباشرة على البيانات (تحقق: لا تسرب فعلي).

### 1.2 تقييم حدود المسؤولية

| المكوّن | الحد المُعلَن | الحد الفعلي |
|---|---|---|
| `contracts` | عقود بيانات فقط | ✅ لا سلوك، لا I/O |
| `core/clock.py` | مصدر الزمن الوحيد | ✅ الوحيد المستثنى من `banned-api` |
| `core/safety_supervisor.py` | أمان مستقل بـ 5 Hz | ✅ حلقة مستقلة، لا تعتمد على المنسّق |
| `adapters/sim_lite.py` | HAL يخفي تفاصيل المحاكاة | ✅ المنسّق لا يعرف بالفيزياء الداخلية |
| `orchestration/fleet_gateway.py` | واجهة أوامر موحّدة مع بوابة | ✅ تمر كل الأوامر عبر `CommandGate.check` |
| `orchestration/mission_runner.py` | منسّق مهام | ⚠️ **الكود الحالي لا يستخدم `FleetGateway` — يتعامل مباشرة مع `adapters`** (R-01) |
| `cognitive/plan_compiler.py` | مترجم حتمي للنية | ✅ لا إحداثيات من LLM |
| `cognitive/plan_validator.py` | مدقق V-01..V-12 | ✅ كامل |

### 1.3 تسرّب الاعتماديات المكتشف

- **لا يوجد** تسرب لـ `contracts` إلى طبقة دنيا.
- **لا يوجد** استيراد عكسي (طبقة دنيا تستورد طبقة أعلى).
- `perception/__init__.py` يصدّر MAVLink-boundary functions — مقبول كـ convenience re-export لأنها من `frames.py`.

---

## 2. التحقق من ادعاءات BUILD_LOG

### 2.1 ما وُجد فعلاً (تحقق بالكود)

| الادعاء في BUILD_LOG | التحقق |
|---|---|
| `frames.py` موجود | ✅ `/src/aegis/perception/frames.py` — 572 سطراً كاملاً |
| `FleetGateway` مع `CommandGate` | ✅ `fleet_gateway.py` — يمرر الأوامر عبر `_check_gate` |
| `PlanCompiler` و`PlanValidator` | ✅ `plan_compiler.py` و`plan_validator.py` — V-01..V-12 كاملة |
| `CoveragePlanner` | ✅ `planning/coverage.py` — 940 سطراً |
| `IncidentManager` | ✅ `orchestration/incident_manager.py` — 980 سطراً |
| `SwarmMissionRunner` و`ScoutController` | ✅ داخل `mission_runner.py` |
| `SafetySupervisor` + `CommandGate` | ✅ قواعد S-01..S-12 |
| 186 اختباراً | ⚠️ **الواقع: 328 اختباراً محصية** (نما المشروع ما بعد البناء الموثّق) |
| ruff/mypy نظيفان | ⚠️ **ruff: خطأ E501 واحد** في `tests/test_orchestration_e2e.py:453` |

### 2.2 الفجوات المكتشفة

| الملف | الحالة |
|---|---|
| `docs/STATE.md` | ❌ **غير موجود** (مطلوب بـ §15 في البرومت) |
| `docs/adr/` | ❌ **المجلد فارغ** (لا ADRs مكتوبة) |
| `docs/gates/` | ❌ **المجلد غير موجود** (لا تقارير بوابات) |
| `docs/architecture.md` | ❌ **غير موجود** |
| `Makefile` | ❌ **غير موجود** (مطلوب في A7) |
| `.pre-commit-config.yaml` | ❌ **غير موجود** (مطلوب في A7) |
| `import-linter` | ❌ **غير مُثبَّت** في `pyproject.toml` |
| `src/aegis/api/` | ✅ موجود لكن **فارغ تماماً** (فقط `__init__.py`) |
| `src/aegis/reporting/` | ✅ موجود لكن **فارغ تماماً** |
| `main.py` / `app.py` | ❌ **غير موجودَين** (R-09) |
| `scenarios/` | ❌ **غير موجود** (مطلوب لـ B1) |
| `tests/golden/` | ❌ **غير موجود** (مطلوب لـ B7) |
| `scripts/gen_fsm_docs.py` | ❌ **غير موجود** (مطلوب لـ A2) |
| `docs/fsm_matrix.md` | ❌ **غير موجود** |
| `eval/adversarial.jsonl` | ❌ **غير موجود** (مطلوب لـ E4) |
| `firmware/` | ❌ **غير موجود** (مطلوب لـ G2) |

---

## 3. التحقق من سجل التناقضات R-01..R-18

| المعرّف | الحالة الفعلية بعد التدقيق |
|---|---|
| **R-01**: `CommandGate` غير موصول | ⚠️ **جزئياً مُصلَح**: `FleetGateway` موجود ويمرر عبر البوابة، لكن `MissionRunner.run()` ما زال يستدعي `adapter.arm/takeoff/...` **مباشرة** بدون `FleetGateway`. الـ `SwarmMissionRunner` يستخدم `FleetGateway` ✅ |
| **R-02**: `frames.py` غير موجود | ✅ **مُصلَح**: `frames.py` موجود وكامل |
| **R-03**: حالات `SimDroneState` مختلفة | ⚠️ **مفتوح**: `SimDroneState` داخل `sim_lite.py` ما زال يختلف عن حالات `DroneFSM` المقررة (`HOVERING`/`TRANSIT` مقابل `HOVER`/`EN_ROUTE`) |
| **R-04**: Failsafe مزدوج | ⚠️ **مفتوح جزئياً**: `FAILSAFE_TIMEOUT_S=5.0` مكتوب في `sim_lite.py`، و`SafetyLimits` تُحمَّل من YAML — **مصدران مختلفان** |
| **R-05**: `east_coast` مقابل `EAST_COAST_A` | ✅ **مُصلَح**: `PlanCompiler._resolve_area` يقرأ من `zones.yaml` مباشرة؛ المعرّف `EAST_COAST_A` |
| **R-06**: `velocity_body` مُزالة | ⚠️ **مفتوح**: لا `set_velocity_body` في `SimLiteAdapter` |
| **R-07**: `Envelope.payload` حر | ⚠️ **مفتوح جزئياً**: لا ملف `contracts/payloads.py` بعد، لكن `FleetGateway` و`IncidentManager` يستخدمان هياكل موثّقة بشكل غير رسمي |
| **R-08**: `system_settings.yaml` جزئي | ⚠️ **مفتوح**: `SystemSettings` Pydantic كامل غير موجود؛ `PlanningSettings` موجود، `SafetyLimits` موجود |
| **R-09**: لا `main.py` ولا تقرير | ❌ **مفتوح**: لا `main.py`، لا `app.py` |
| **R-10**: لا benchmark للناقل | ❌ **مفتوح**: لا `scripts/bench_bus.py` |
| **R-11**: ترقيم Task مختلف | ⚠️ **مفتوح**: لا `docs/architecture.md` بعد |
| **R-12**: كتلة الحمولة في `EnergyModel` | ✅ **مُصلَح**: `EnergyModel.mass_kg` يأخذ `payload_kg`؛ `start_tow/stop_tow` يغيران `_tow_drag` |
| **R-13**: `MissionFSM` انتقالات ناقصة | ⚠️ **مفتوح**: `MissionFSM` المُنفَّذ `minimal`؛ REJECTED/ABORTED غير مختبرَين بالكامل |
| **R-14**: `cam_*.yaml` مؤقتة | ⚠️ **مفتوح**: موجودة لكن بدون `TODO-MEASURE` في رأس الملف |
| **R-15**: `EnergySpec` قيم ابتدائية | ⚠️ **مفتوح**: قيم غير مقاسة وغير موسومة `TODO-MEASURE` |
| **R-16**: `LLMProvider` داخل `mock_provider.py` | ✅ **مُصلَح**: `LLMProvider` في `cognitive/llm_provider.py` |
| **R-17**: معدل تليمتري 5 Hz مقابل 20 Hz | ⚠️ **مفتوح**: `_telemetry_loop` بـ `0.2s` ثابت (5 Hz) |
| **R-18**: `COMPLETED` → `COMPLETING` | ✅ **مُصلَح موثّق**: في `state_machine.py` بتعليق واضح |

---

## 4. فحص الأمان والحتمية

### 4.1 تجاوز CommandGate

**ثغرة حرجة (R-01):** `MissionRunner.run()` يستدعي `adapter.arm()` و`adapter.takeoff()` و`adapter.goto_local()` و`adapter.rtl()` و`adapter.land()` **مباشرة** بدون `CommandGate`. فقط `SwarmMissionRunner` (عبر `FleetGateway`) يمر بالبوابة.

**الأثر:** مهمة أحادية الدرون تتجاوز S-01..S-12 كلياً.  
**الإصلاح المطلوب:** `MissionRunner.run()` يجب أن يستخدم `FleetGateway` بدل الاستدعاء المباشر للـ adapter.

### 4.2 الزمن والعشوائية

- ✅ لا `time.time/datetime.now/asyncio.sleep` خارج `clock.py` (تأكيد grep)
- ✅ `DriftingVictim` يستخدم `random.Random(seed)` — بذرة صريحة
- ✅ `FaultInjector` بيانات مجدولة لا مؤقتات

### 4.3 استثناءات عارية وفشل صامت

- ✅ `plan_validator.py:789`: `except Exception as exc` — يُبلَّغ ويُضاف للمشاكل، لا يُبتلَع (صحيح دفاعياً)
- ✅ `mission_runner.py`: `except Exception as exc` ثم `raise` — صحيح
- ✅ `sim_lite.py`: failsafe `_failsafe_loop` معزول بـ `asyncio.CancelledError`
- ⚠️ `fleet_gateway.py:_snapshot()`: `getattr(adapter, 'position_enu', None)` — صامت لكن آمن (القيمة `None` تعني لا قيد جغرافي)

### 4.4 حالات FSM غير قانونية

- ✅ `MissionFSM.fire()` يرفع `InvalidTransitionError` لأي انتقال غير موجود في `TRANSITIONS`
- ⚠️ `DroneFSM` **غير موجود** بعد — `SimDroneState` داخلي بلا جدول انتقالات منفصل

### 4.5 نجاح وهمي في الأوامر

- ✅ `BaseDroneAdapter._require()` يرفع `UnsupportedCapability` لكل قدرة غير معلنة
- ✅ لا `True` كذباً في أي دالة HAL

---

## 5. جودة الاختبارات

### 5.1 الحالة الحالية

| الوحدة | الاختبارات | ملاحظات |
|---|---|---|
| `contracts` | 47+ | شاملة |
| `core/clock` | 6 | شاملة |
| `core/event_bus` | 5 | شاملة |
| `core/event_store` | 9 | شاملة |
| `core/safety_supervisor` | 43 | شاملة (S-01..S-12) |
| `adapters/sim_lite` | 11 (HAL) + 31 (sim_world) | جيدة |
| `orchestration/fleet_gateway` | ضمن e2e | لا unit tests مستقلة |
| `orchestration/incident_manager` | ضمن e2e | لا unit tests مستقلة |
| `cognitive/plan_validator` | ضمن `test_plan_validation...` | جيدة |
| `perception/frames` | `test_frames_raycast.py` | جيدة |
| `planning/coverage` | `test_coverage_and_servoing.py` | جيدة |
| `planning/feasibility` | `test_rescue_allocation.py` | جيدة |
| `core/state_machine (FSM)` | `test_replay_state.py` | **محدودة** — لا Hypothesis |

### 5.2 ثغرات حرجة في التغطية

1. **`FleetGateway` بدون gate**: لا اختبار يثبت أن أمراً حقيقياً يُرفض عند Veto عبر `MissionRunner` القديم.
2. **`DroneFSM`**: غير موجود — لا اختبارات FSM للدرون.
3. **`IncidentManager` المعزول**: اختبارات e2e فقط، لا unit tests لمسارات الرفض/الإلغاء.
4. **تغطية الفروع**: لم تُقَس بعد (لا `--cov` في CI الحالي).

### 5.3 اختبارات هشة

- لا اختبارات تعتمد على زمن جدار (تحقق: `SimClock` مستخدم في كل مكان) ✅
- `test_orchestration_e2e.py` طويل (453+ سطراً) — يخاطر بالتداخل بين الاختبارات إن شاركت موارد

---

## 6. تدقيق الوثيقة الهندسية

### 6.1 ما يجب التحقق منه (ملحق ج من الخطة)

| البند | التقييم |
|---|---|
| إشارات ray-casting | ✅ `frames.py:pixel_to_enu` يتحقق `r_W.z > -eps` — صحيح (النظر للأسفل = z سالب في ENU) |
| وحدات الطاقة (Wh مقابل J) | ⚠️ **يحتاج توثيق**: `EnergySpec` يستخدم `e_cap_wh`, `p_hover_w` — Wh وWatt، `EnergyModel.capacity_wh` بـ Wh، `drain_pct` بنسبة مئوية؛ لا خلط ظاهر لكن يجب ADR يوثّق الاختيار |
| معادلة الزخم للتحويم | ✅ `energy.py:hover_power_estimate_w` = `(m·g)^1.5 / (√(2ρA)·η)` — أبعاد فيزيائية صحيحة |
| إشارات الدوران CCW | ✅ `rot_z(angle_rad)` = دوران CCW من الشرق — صحيح REP-103 |
| عتبة 0.7·T_max | ✅ `TOW_THRUST_MARGIN = 0.7` قابل للضبط في `sim_lite.py` ووثيق |
| `pitch موجب = مقدمة لأسفل` | ✅ `rot_y` docstring: "positive = nose down" — صحيح REP-103 |

### 6.2 خطأ رياضي مشتبه به

**في `frames.py:rot_y`:**
```python
return np.array(
    [[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]],
    dtype=np.float64,
)
```
هذا دوران يمين حول +Y. في FLU يعني pitch موجب = مقدمة لأسفل (عكس كثير من التعريفات). **الاختبارات في `test_frames_raycast.py` تُعرّف الحقيقة** — يجب مراجعتها لتأكيد الاتساق مع تقييم الكاميرا.

---

## 7. المخاطر والافتراضات

### 7.1 المخاطر الحرجة

| المخاطرة | الخطورة | التخفيف المقترح |
|---|---|---|
| **R-01**: `MissionRunner` يتجاوز `CommandGate` | 🔴 حرج | A3: ترحيل `MissionRunner` لاستخدام `FleetGateway` |
| `DroneFSM` غير موجود | 🔴 حرج | A2: بناء `DroneFSM` بجدول انتقالات |
| لا `import-linter` في CI | 🟡 مهم | A7: إضافته لمنع انتهاكات الطبقات |
| `docs/STATE.md` غير موجود | 🟡 مهم | الجلسة الحالية: إنشاؤه فور انتهاء هذا التدقيق |
| قيم `EnergySpec` غير مقاسة وغير موسومة | 🟡 مهم | G1: وسم `TODO-MEASURE` وإصلاح التحميل |
| Failsafe مزدوج (R-04) | 🟡 مهم | A3: مصدر حقيقة واحد |
| `test_orchestration_e2e.py` رف 453 E501 | 🟢 صغير | إصلاح فوري |

### 7.2 ما هو أفضل مما ادّعته الخطة

- **`frames.py`**: موجود وكامل (R-02 مُغلَق) — سبق توقع الخطة.
- **`PlanCompiler` و`PlanValidator`**: موجودَان وكاملان — سبق توقع الخطة.
- **`IncidentManager`**: موجود وكامل — سبق توقع الخطة بمراحل.
- **`SwarmMissionRunner`**: موجود مع `ScoutController` وإعادة التخصيص.
- **`ApprovalGate`**: موجودة `cognitive/approval_gate.py`.

هذا يعني الوضع أفضل من وصف الخطة بكثير — المشروع أكثر نضجاً مما وثّقته `AEGIS_REMEDIATION_PLAN.md`.

---

## 8. خطة التنفيذ المُحدَّثة

### 8.1 الوضع الحقيقي (بعد التدقيق)

المشروع تخطى Phase 0 جزئياً:
- A1 (`frames.py`) ✅ مُكتمَل
- A2 (`DroneFSM`) ❌ **ما زال مطلوباً**
- A3 (ربط الأمان إلزامياً) ⚠️ جزئياً: `FleetGateway` موجود، لكن `MissionRunner.run()` يتجاوز البوابة
- A4 (حمولات الأحداث) ❌ لا `contracts/payloads.py`
- A5 (إعدادات + CLI) ❌ لا `SystemSettings` كامل، لا `main.py`
- A6 (benchmark) ❌
- A7 (بوابات النظافة) ❌ لا `import-linter`، لا `Makefile`

**الأجزاء المكتملة فعلاً (أبعد من Phase 0):**
- B5 جزء (فيزياء السحب والطاقة) ✅
- C2 (geolocation عبر `frames.py`) ✅
- D1 (CoveragePlanner) ✅
- D4 (feasibility/allocator) ✅
- D5 (IncidentManager) ✅
- D6 (visual_servoing) ✅ جزئياً
- E3 (PlanCompiler) ✅
- E4 (PlanValidator V-01..V-12) ✅
- E5 (ApprovalGate) ✅

### 8.2 الترتيب الموصى به للبنود المتبقية

```
الحرجة الآن:
1. إصلاح E501 في tests/test_orchestration_e2e.py (5 دقائق)
2. A3-fix: MissionRunner → FleetGateway (يغلق الثغرة الحرجة)
3. A2: DroneFSM + fsm_matrix + gen_fsm_docs.py
4. A4: contracts/payloads.py
5. A5: SystemSettings + main.py + aegis CLI
6. A7: import-linter + Makefile + pre-commit + بوابة التغطية
7. إنشاء docs/STATE.md

ثم يتابع Phase 1 (B1 → B2 → B3...) بعد G0
```

---

## 9. أسئلة للمستخدم

> وفق §9 من البرومت — فقط ما لا يمكن حله بـ ADR أو تحقيق مستقل.

**لا أسئلة عاجلة للمستخدم في هذه المرحلة.**  
جميع الغموضات يمكن حلها بـ ADR أو تحقيق كودي. سيُطلَب لاحقاً:
- قياسات `EnergySpec` الفعلية (G1 — عند الوصول للعتاد)
- مفاتيح API للـ LLM (E1)

---

## 10. ملخص الحالة الفعلية لبوابات الجودة

```
uv run ruff check .   → ⚠️ خطأ واحد E501 (tests/test_orchestration_e2e.py:453)
uv run mypy src/      → ✅ 54 ملفاً، لا أخطاء (strict)
uv run pytest         → 🔄 يعمل (328 اختباراً)
pytest --cov          → ❌ لم يُشغَّل (لا `pytest-cov`)
import-linter         → ❌ غير مُثبَّت
golden missions       → ❌ لا scenarios/tests/golden/ بعد
```

---

*هذا التقرير وثيقة حيّة — يُحدَّث مع كل Gate.*
