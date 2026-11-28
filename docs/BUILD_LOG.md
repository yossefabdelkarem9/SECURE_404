# سجل البناء — AEGIS Swarm C2

> هذا الملف هو السجل الرسمي الإلزامي لكل Task في المشروع، وفق **Mandatory
> Documentation Rule** المضافة إلى `AGENTS.md`. لا يُعد أي Task مكتملاً قبل
> تسجيل: ما تم بناؤه، ولماذا صُمم بهذه الطريقة، ووظيفة كل ملف ودالة، وكيف
> يرتبط بباقي طبقات النظام.

## معلومات المشروع

| البند | القيمة |
|---|---|
| المشروع | AEGIS Swarm C2 — غرفة عمليات مدنية للاستطلاع والبحث والإنقاذ |
| إصدار الوثيقة المرجعية | 3.0 |
| لغة التنفيذ | Python 3.11+ (التشغيل الحالي على 3.12.16) |
| إدارة الاعتماديات | `uv` + `uv.lock` |
| العقود | Pydantic v2 — `frozen=True`, `extra="forbid"` |
| بوابات الجودة | `ruff check .` · `mypy src/` (strict) · `pytest` |
| تاريخ بدء السجل | 2026-11-21 |

## فهرس المهام

| Task | العنوان | الحالة | تاريخ الإنجاز |
|---|---|---|---|
| 1.1 | هيكل المشروع والأدوات وبوابة CI | ✅ مكتمل | 2026-11-21 |
| 1.2 | عقود البيانات الصارمة وتصدير JSON Schemas | ✅ مكتمل | 2026-11-21 |
| 1.3 | البنية التحتية للزمن والحدث (Clock / EventBus / EventStore) | ✅ مكتمل | 2026-11-21 |
| 1.4 | الشريحة الرأسية الأولى (HAL + MockProvider + MissionRunner) | ✅ مكتمل | 2026-11-21 |
| 2.1 | ملفات الإعدادات وسجل الأسطول (`config/*` + `FleetRegistry`) | ✅ مكتمل | 2026-11-22 |
| 2.3 | مشرف الأمان وبوابة الأوامر (`SafetySupervisor` + `CommandGate`) | ✅ مكتمل | 2026-11-22 |
| 2.4 | محاكي Sim-Lite الموسّع: الطاقة، الغريق، السحب، الأعطال، وعقد HAL | ✅ مكتمل | 2026-11-23 |

---

# Task 1.1 — هيكل المشروع والأدوات وبوابة CI

## الهدف

تأسيس مستودع نظيف وقابل للتكرار قبل كتابة أي منطق تشغيلي: هيكل مجلدات
قياسي، إدارة اعتماديات بـ `uv`، قواعد lint تمنع كسر الحتمية، type-checking
صارم، وCI أساسي.

## ما تم بناؤه

1. **هيكل `src` layout** مع حزمة `aegis` وتسع طبقات فرعية:
   `contracts`, `core`, `adapters`, `perception`, `planning`, `cognitive`,
   `orchestration`, `reporting`, `api`.
2. **مجلدات التشغيل**: `config/`, `tests/`, `storage/`, `docs/schemas/`.
3. **`pyproject.toml`** يضم اعتماديات التشغيل وأدوات التطوير، وإعدادات
   `ruff` و`mypy` و`pytest`.
4. **`.github/workflows/ci.yml`** يشغّل البوابات الثلاث على كل push/PR.
5. **`.python-version`** على `3.12` مع `requires-python = ">=3.11"`.
6. **`uv.lock`** مُولَّد ومُثبَّت، و`uv sync --locked` يعمل.
7. **اختبار هيكلي** `tests/test_scaffold.py` يتحقق من الاستيراد ومن وجود
   المجلدات الإلزامية.

## لماذا صُمم بهذه الطريقة

- **`src` layout**: يمنع الاستيراد العرضي من جذر المشروع، ويجبر الاختبارات
  على استيراد الحزمة المثبَّتة فعلاً، فيظهر خطأ التغليف مبكراً.
- **فصل أدوات التطوير في `dependency-groups.dev`**: `uv sync` يثبّتها
  افتراضياً، لكنها تبقى منفصلة عن اعتماديات التشغيل عند بناء صورة إنتاجية.
- **حظر الزمن غير الحتمي عبر `flake8-tidy-imports` (`TID251`)**: القاعدة
  تمنع `time.time`, `datetime.now`, `datetime.utcnow`, `datetime.today`
  و`asyncio.sleep` في كل المشروع، مع استثناء واحد فقط لـ
  `src/aegis/core/clock.py`. هذا يحوّل قاعدة §7.1 من عُرف إلى فحص آلي.
- **`mypy --strict`**: يمنع تسرّب `Any` غير المقصود ويجعل عقود Pydantic
  قابلة للاعتماد عليها في الطبقات العليا.
- **CI مبكر**: أي كسر في العقد أو الأنواع يظهر في أول commit، لا عند
  التكامل مع المحاكي أو العتاد.

## الملفات ووظائفها

| الملف | الوظيفة |
|---|---|
| `pyproject.toml` | تعريف الحزمة والاعتماديات وإعدادات ruff/mypy/pytest |
| `uv.lock` | تثبيت شجري كامل للاعتماديات (reproducible builds) |
| `.python-version` | تثبيت نسخة Python المستخدمة محلياً وفي CI |
| `.gitignore` | استثناء `.venv`, caches, وملفات `storage/` مع إبقاء `.gitkeep` |
| `README.md` | نظرة سريعة على المشروع والهيكل وأوامر التشغيل |
| `.github/workflows/ci.yml` | `uv sync --locked` ثم ruff ثم mypy ثم pytest |
| `src/aegis/__init__.py` | تعريف الحزمة و`__version__` |
| `src/aegis/*/__init__.py` | تعريف الطبقات الفرعية كحزم Python |
| `config/.gitkeep`, `storage/.gitkeep`, `docs/schemas/.gitkeep` | إبقاء المجلدات الفارغة في المستودع |
| `tests/test_scaffold.py` | اختبار استيراد الحزمة ووجود المجلدات الإلزامية |

## العلاقة بباقي الطبقات

Task 1.1 لا يضيف منطقاً تشغيلياً؛ بل يفرض **اتجاه الاعتماديات** والحدود:
كل طبقة في `src/aegis/<layer>/` ستستورد العقود من `contracts`، والنواة من
`core`، ولا يُسمح لطبقة دنيا (مثل `contracts`) بالاعتماد على طبقة عليا.
هذا الهيكل هو ما سيجعل تبديل `sim_lite` بـ `esp32` أو `mavlink` لاحقاً
تغيير إعدادات لا إعادة كتابة.

## التحقق

| الأمر | النتيجة |
|---|---|
| `uv sync` | ✅ 38 حزمة |
| `uv sync --locked` | ✅ |
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 10 ملفات |
| `uv run pytest` | ✅ 2 اختبارات |

## ملاحظات

- `uv` لم يكن مثبتاً على الجهاز، فثُبّت في `~/.local/bin`.
- استثناء `clock.py` مُهيأ في `pyproject.toml` منذ الآن، لكن تنفيذ
  `RealClock`/`SimClock` نفسه مؤجل إلى المهمة §7.1 حتى لا يُخلط نطاق
  المهام.
- تم التحقق يدوياً (بملف مؤقت ثم حذفه) أن `TID251` يُطلق الخطأ خارج
  `clock.py` ولا يُطلقه داخله.

---

# Task 1.2 — عقود البيانات الصارمة وتصدير JSON Schemas

## الهدف

بناء **اللغة المشتركة** بين كل طبقات النظام: نماذج Pydantic v2 غير قابلة
للتعديل، مغلقة أمام الحقول الإضافية، ترفض القيم غير الصالحة، وتُصدَّر
كـ JSON Schemas لكي يستخدمها الـ LLM والواجهة والاختبارات وأي متكامل خارجي.

## ما تم بناؤه

1. حزمة `src/aegis/contracts/` مقسّمة بحسب المسؤولية (أساس، هندسة، أحداث،
   تليمتري، إدراك، نية، خطة، أسطول، قدرات، أوامر، أخطاء، تصدير).
2. كل النماذج ترث `Frozen(BaseModel)` المضبوط على:
   `frozen=True`, `extra="forbid"`, `allow_inf_nan=False`.
3. `EventType` كـ `StrEnum` مغلق، و`ActionType` و`RescueStep` كـ enums
   مغلقة، إضافة إلى enums مساعدة (`AreaKind`, `IntentType`, `OnDetection`,
   `TargetClass`, `MissionType`, `ScoutAction`, `ApprovalLevel`,
   `ApprovalRequirement`, `DroneRole`, `PositionSource`, `AckStatus`).
4. سكريبت `scripts/export_schemas.py` يولّد **19 ملف JSON Schema** داخل
   `docs/schemas/`.
5. `tests/test_contracts.py` يضم 47 اختباراً تغطي القيود العامة والخاصة،
   وتصدير المخططات، ومطابقة المخططات المثبتة بالمولّدة.
6. قاعدة `AGENTS.md` الإلزامية للتوثيق أُضيفت، وهذا الملف هو أول تطبيق لها.

## المبادئ التصميمية

1. **مصدر حقيقة واحد للسياسة العامة**: `Frozen` في `base.py` يضمن أن أي
   عقد جديد يرث الحظر والجمود تلقائياً، بدل تكرار `model_config` في كل
   نموذج.
2. **العقود ورقة شجرية بلا اعتماد خارجي**: `contracts` لا تستورد من
   `core` أو `adapters` أو أي طبقة أعلى. هذا يمنع الدورات ويجعل العقود
   قابلة للاستخدام في أي عملية (API، تقارير، أدوات، LLM).
3. **الرفض المبكر للانحراف**: `extra="forbid"` يمنع حقولاً غير معروفة،
   و`allow_inf_nan=False` يمنع NaN/Inf، والـ validators تمنع تركيبات
   متناقضة (مثل `has_tow_hook` بدون `has_payload_drop`).
4. **عزل الـ LLM بالبنية لا بالتعليمات**: `MissionIntent` لا يحتوي أي حقل
   إحداثيات أو ارتفاع أو سرعة. لا يمكن للـ LLM «تسريب» إحداثيات لأنه لا
   يملك حاوية لها في العقد.
5. **Enums مغلقة للأفعال**: أي action أو rescue step خارج القائمة يُرفض
   أثناء التحقق، قبل أن يصل إلى `PlanValidator` أو الـ HAL.
6. **UUIDv7 ووقت UTC صارم**: `event_id` يُتحقق من إصدار UUID = 7،
   و`ts_utc` يجب أن يحمل إزاحة UTC صفرية، مما يبقي الأحداث قابلة للترتيب
   وإعادة التشغيل.
7. **الفصل بين العقد والتحقق الدلالي**: العقد يتحقق من البنية والقيود
   المحلية (مثل `min_alt <= max_alt`، `n <= m`، polygon ≥ 3 رؤوس). أما
   قواعد المهمة الأعقد (V-01…V-12، geofence، ترتيب TAKEOFF/RTL) فتبقى في
   `PlanValidator` في Task لاحق.

## الملفات ووظائفها

### `src/aegis/contracts/base.py`

| العنصر | الوظيفة |
|---|---|
| `SCHEMA_VERSION = "3.0"` | إصدار العقود الحالي؛ أي تغيير كاسر يرفعه |
| `Frozen` | كلاس أساسي مجمّد، مغلق، ويرفض NaN/Inf |
| `_validate_uuid7(value)` | يتحقق أن النص UUID صالح وأن إصداره 7 |
| `_validate_iso8601_utc(value)` | يتحقق من ISO-8601 ومن إزاحة UTC = 0 |
| `UUIDv7Str` | نوع مُقيَّد لمعرّفات الأحداث |
| `Iso8601UtcStr` | نوع مُقيَّد للطوابع الزمنية |

### `src/aegis/contracts/geometry.py`

| العنصر | الوظيفة |
|---|---|
| `Vec3` | متجه ENU بالمتر (`e`, `n`, `u`)؛ التمثيل العالمي الوحيد |

### `src/aegis/contracts/events.py`

| العنصر | الوظيفة |
|---|---|
| `EventType` | كتالوج مغلق لكل أنواع الأحداث (بما فيها `DISPATCH_GROUND_TEAM`) |
| `Envelope` | مظروف موحّد: `event_id` UUIDv7، `seq`، `ts_utc`، `ts_mono`، `mission_id`، `correlation_id`، `source`، `type`، `payload` |

### `src/aegis/contracts/telemetry.py`

| العنصر | الوظيفة |
|---|---|
| `Telemetry` | عينة تليمتري: الموضع/السرعة ENU، quaternion، البطارية، الحالة، RSSI، health |

### `src/aegis/contracts/perception.py`

| العنصر | الوظيفة |
|---|---|
| `Detection` | كشف خام بالبكسل فقط (`uv`, `bbox_xyxy`, `conf`, `track_id`) |
| `Detection._validate_bbox` | يرفض صندوقاً مقلوباً (`x1 > x2` أو `y1 > y2`) |
| `TargetEstimate` | هدف مدمج بعد geolocation: `pos_enu`, `vel_enu`, `sigma_m`, `hits/window`, `reporters`, snapshot |
| `TargetEstimate._validate_hits` | يمنع `hits > window` |

### `src/aegis/contracts/intent.py`

| العنصر | الوظيفة |
|---|---|
| `AreaKind` | `named_zone` / `drawn` / `unspecified` |
| `IntentType` | نوايا المهمة المسموحة |
| `OnDetection` | رد الفعل عند التأكيد: تنبيه / تتبع / إرسال إنقاذ |
| `TargetClass` | الفئات المدنية فقط |
| `AreaRef` | مرجع منطقة بالاسم من الـ gazetteer، بلا إحداثيات |
| `AreaRef._named_zone_requires_name` | يفرض وجود اسم عند `named_zone` |
| `MissionIntent` | مخرج الـ LLM الصغير: نية + منطقة + فئات + رد فعل + طلب توضيح |

### `src/aegis/contracts/plan.py`

| العنصر | الوظيفة |
|---|---|
| `MissionType` | أنواع المهام القابلة للتنفيذ |
| `ActionType` | أفعال خطوات الخطة المغلقة (TAKEOFF, GRID_SCAN, …) |
| `RescueStep` | تسلسل الإنقاذ المغلق: `FLY_TO_TARGET`, `DROP_FLOTATION`, `TOW_TO_SHORE`, `RELEASE_LINE` |
| `ScoutAction` | سلوك الاستطلاع أثناء الإنقاذ |
| `ApprovalLevel` | L0 / L1 / L2 |
| `ApprovalRequirement` | REQUIRED / NOT_REQUIRED |
| `PlanArea` | `zone_id` + `polygon_enu` |
| `PlanArea._validate_polygon` | يفرض ≥ 3 رؤوس متمايزة |
| `PlanConstraints` | حدود الارتفاع، geofence، مستوى الموافقة |
| `PlanConstraints._validate_altitudes` | يمنع `min_alt > max_alt` |
| `CoverageSpec` | ارتفاع المسح، overlap، السرعة، حدود عدد الاستطلاع |
| `CoverageSpec._validate_scout_bounds` | يمنع `min_scouts > max_scouts` |
| `PlanStep` | خطوة ذات `id` و`action` و`params` |
| `ConfirmPolicy` | `min_conf` + `n_of_m` + `max_sigma_m` |
| `ConfirmPolicy._validate_n_of_m` | يفرض `1 <= n <= m` |
| `DispatchSpec` | دور الإنقاذ + التسلسل + ارتفاع الإسقاط + الموافقة |
| `DispatchSpec._validate_sequence` | يمنع تكرار خطوة في التسلسل |
| `IncidentRule` | ربط فئة الهدف بسياسة التأكيد والاستطلاع والإرسال |
| `MissionPlan` | الخطة الكاملة: المنطقة، القيود، التغطية، ≤ 20 خطوة، قواعد الحوادث |
| `MissionPlan._validate_unique_ids` | يفرض تفرد معرّفات الخطوات وقواعد الحوادث |

### `src/aegis/contracts/fleet.py`

| العنصر | الوظيفة |
|---|---|
| `DroneRole` | أدوار الأسطول: استطلاع، إنقاذ، استطلاع داخلي |

### `src/aegis/contracts/capabilities.py`

| العنصر | الوظيفة |
|---|---|
| `PositionSource` | `none` / `gps` / `vio` / `sim_truth` |
| `CameraSpec` | أبعاد الكاميرا، FPS، HFOV، tilt، ملف المعايرة |
| `EnergySpec` | سعة الطاقة، SoH، قدرات التحويم/الطيران، الكتلة، الدفع، كفاءة المروحة |
| `Capabilities` | إعلان صادق لما تستطيعه المنصة |
| `Capabilities._validate_consistency` | يمنع tow hook بلا payload drop، وGPS متناقضاً مع position_source |

### `src/aegis/contracts/commands.py`

| العنصر | الوظيفة |
|---|---|
| `AckStatus` | OK / REJECTED / TIMEOUT |
| `Ack` | إقرار أمر مرتبط بـ `command_id` و`drone_id` و`ts_mono` |

### `src/aegis/contracts/errors.py`

| العنصر | الوظيفة |
|---|---|
| `UnsupportedCapability` | استثناء صريح يُرفع عند طلب قدرة غير معلنة؛ لا فشل صامت ولا نجاح وهمي |

> ملاحظة: اسم `UnsupportedCapability` مطلوب حرفياً في §7.7، لذلك عُطِّل
> فحص `N818` لهذا السطر فقط مع تعليق يوضح السبب.

### `src/aegis/contracts/export.py`

| العنصر | الوظيفة |
|---|---|
| `CONTRACT_MODELS` | قائمة كل نماذج Pydantic الواجب تصديرها (19 نموذجاً) |
| `SCHEMA_DIR` | مسار `docs/schemas/` المحسوب من موقع الحزمة |
| `export_schemas(output_dir)` | يكتب `<Model>.schema.json` لكل عقد ويعيد المسارات |
| `main()` | نقطة الدخول للـ CLI وطباعة الملفات المكتوبة |

### `src/aegis/contracts/__init__.py`

يعيد تصدير الواجهة العامة كلها من مكان واحد، مع `__all__` مرتب، حتى لا
تعتمد الطبقات على المسارات الداخلية للملفات.

### `scripts/export_schemas.py`

غلاف CLI رفيع يستدعي `aegis.contracts.export.main()`. الفصل يسمح للاختبارات
باستدعاء `export_schemas(tmp_path)` مباشرة دون تشغيل عملية خارجية.

### `tests/test_contracts.py`

| المجموعة | ما تثبته |
|---|---|
| السياسة العامة | كل العقود ترث `Frozen`، ومضبوطة على frozen/forbid |
| `Vec3` | ENU، رفض الحقول الإضافية، الجمود، رفض NaN/Inf |
| `Envelope` | UUIDv7، UTC، `EventType` مغلق، رفض الحقول الزائدة والجمود |
| `Telemetry` | العينة الصالحة، غياب مصدر الموضع، حدود البطارية/الزمن، الجمود |
| `Detection` | البكسل فقط، رفض bbox المقلوب وconf>1، الجمود |
| `TargetEstimate` | sigma وdrift، رفض hits>window، لزوم reporters، رفض sigma سالب |
| `MissionIntent` | خلوّه من الإحداثيات، رفض enums غير صالحة، اشتراط اسم المنطقة، سماح التوضيح |
| `MissionPlan` | مثال الوثيقة، roundtrip JSON، الأفعال المغلقة، polygon، الارتفاعات، n-of-m، التسلسل، ≤20 خطوة، التفرد، الجمود |
| `Capabilities` | صدق ESP32، اتساق GPS، رفض tow hook بلا drop، حدود الكاميرا/الطاقة |
| `Ack` | كل الحالات المسموحة ورفض الحالات/الحقول الناقصة |
| `UnsupportedCapability` | حمل `drone_id` و`capability` ورسالة واضحة |
| التصدير | 19 مخططاً، `additionalProperties: false`، enum الأحداث، خلو مخطط النية من الإحداثيات، ومطابقة المخططات المثبتة للمولّدة |

## تفاصيل عقود مختارة

### `Envelope`

- `event_id`: نص UUIDv7 (time-ordered) لترتيب الأحداث وإعادة التشغيل.
- `seq`: تسلسل لكل مصدر، `>= 0`.
- `ts_utc`: ISO-8601 بإزاحة UTC صفرية.
- `ts_mono`: زمن الساعة الافتراضية بالثواني.
- `type`: `EventType` وليس نصاً حراً.
- `payload`: كائن JSON عام في هذه الطبقة؛ كل طبقة تُعرّف حمولتها لاحقاً.

### `MissionIntent` — عزل الـ LLM

الحقول المسموحة فقط:

```text
intent, area(kind, name), targets, on_detection, want_report, clarification
```

لا يوجد `e/n/u`، ولا `lat/lon`، ولا `altitude`، ولا `polygon`. أي محاولة
لتمرير `coordinates` تُرفض بـ `extra="forbid"`. هذا هو التطبيق البنيوي
للقيد الثالث في `AGENTS.md`.

### `MissionPlan` — أفعال مغلقة

- خطوات الخطة من `ActionType` فقط.
- تسلسل الإنقاذ من `RescueStep` فقط، ويشمل الأربعة المطلوبة صراحةً:
  `FLY_TO_TARGET`, `DROP_FLOTATION`, `TOW_TO_SHORE`, `RELEASE_LINE`.
- `steps` بين 1 و20 خطوة (حد V-10).
- معرّفات الخطوات وقواعد الحوادث فريدة.
- ترتيب TAKEOFF أولاً وRTL آخراً **ليس** من مسؤولية العقد؛ يبقى في
  `PlanValidator` (V-09).

### `Capabilities` — الصدق مع العتاد

- `position_source="none"` مع `has_gps=True` يُرفض.
- `position_source="gps"` مع `has_gps=False` يُرفض.
- `has_tow_hook=True` مع `has_payload_drop=False` يُرفض (اختبار §7.4).
- `supports` مجموعة مجمّدة `frozenset[str]`، وأي اسم فارغ يُرفض.

## توليد JSON Schemas

الأمر:

```bash
uv run python scripts/export_schemas.py
```

الملفات الناتجة (19):

```text
Ack, AreaRef, CameraSpec, Capabilities, ConfirmPolicy, CoverageSpec,
Detection, DispatchSpec, EnergySpec, Envelope, IncidentRule, MissionIntent,
MissionPlan, PlanArea, PlanConstraints, PlanStep, TargetEstimate, Telemetry,
Vec3
```

كل ملف يحتوي `additionalProperties: false`، ويحتوي `Envelope.schema.json`
على enum الأحداث المغلق. الاختبار
`test_committed_schemas_are_current` يفشل إذا نُسي إعادة التصدير بعد أي
تعديل على العقود.

## العلاقة بباقي الطبقات

| الطبقة | استخدامها للعقود |
|---|---|
| `core` | `Envelope` في `EventBus`/`EventStore`، `Telemetry` في `FleetRegistry`، و`DroneState` لاحقاً |
| `adapters` | `Capabilities`, `CameraSpec`, `EnergySpec`, `Telemetry`, `Ack`, `UnsupportedCapability` |
| `perception` | `Detection`, `TargetEstimate`, `Vec3` |
| `planning` | `MissionPlan`, `CoverageSpec`, `EnergySpec`, `TargetEstimate`, `RescueStep` |
| `cognitive` | `MissionIntent` (مخرج LLM)، `MissionPlan` (مخرج Compiler)، `AreaRef` |
| `orchestration` | `MissionPlan`, `IncidentRule`, `DispatchSpec`, `Ack`, `EventType` |
| `reporting` | `Envelope`, `TargetEstimate`, `MissionPlan` لبناء الحقائق |
| `api` | كل العقود + JSON Schemas للتحقق من مدخلات REST/WS |
| LLM | JSON Schema لـ `MissionIntent` كمخرج مهيكل (structured output) |

اتجاه الاعتماد سليم: **لا تستورد `contracts` أي طبقة أخرى**. هذا يجعل
العقود قابلة للاستخدام في CI، وفي أدوات خارجية، وفي الـ LLM، دون تشغيل
المحاكي أو الـ API.

## التحقق النهائي

| الأمر | النتيجة |
|---|---|
| `uv run python scripts/export_schemas.py` | ✅ 19 ملفاً |
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 22 ملفاً، بلا أخطاء (strict) |
| `uv run pytest` | ✅ 49 اختباراً ناجحاً |

## قرارات ومبررات إضافية

1. **`event_id` كنص مُتحقَّق بدل `UUID`**: يطابق نص الوثيقة (`str`) ويبقي
   الـ JSON مباشراً، مع تحقق صارم من الإصدار 7.
2. **`Envelope.type` كـ `EventType`**: أدق من `str` ويمنع الأحداث المجهولة
   عند حدود النظام.
3. **إضافة `DISPATCH_GROUND_TEAM` إلى `EventType`**: مذكور كحدث في §5.5
   و§6.5 رغم عدم ظهوره في قائمة §4.2 المختصرة.
4. **`RELEASE_LINE` ضمن `RescueStep`**: مطلوب صراحةً في هذه المهمة، حتى لو
   لم يظهر في مثال YAML المختصر.
5. **validators محلية للثوابت الرياضية البسيطة**: `min_alt <= max_alt`,
   `n <= m`, `hits <= window`, `min_scouts <= max_scouts`؛ أما القواعد
   السياقية فتُركت لـ `PlanValidator`.
6. **`allow_inf_nan=False`**: يمنع تسلل NaN/Inf من أجهزة الاستشعار إلى
   الحسابات اللاحقة.
7. **اختبار تطابق المخططات**: يمنع أن تصبح `docs/schemas/` قديمة بصمت.

## ما لم يُنفَّذ في هذه المهمة (مقصود)

- `PlanCompiler` و`PlanValidator` و`ApprovalGate` (المهام اللاحقة §7.14).
- `EventBus` و`EventStore` (المهام اللاحقة §7.2/§7.3).
- `DroneFSM` و`MissionFSM` و`SafetySupervisor`.
- `RealClock`/`SimClock` (مؤجلان إلى §7.1 مع أن استثناء الـ lint جاهز).
- أي منطق محاكاة أو إدراك أو API.

هذه الحدود مقصودة للحفاظ على Task 1.2 كـ **عقد فقط**: لا سلوك، لا آثار
جانبية، ولا اعتماديات على طبقات أعلى.

---

# Task 1.3 — البنية التحتية للزمن والحدث (Clock / EventBus / EventStore)

## الهدف

بناء الطبقة السفلية التي تعتمد عليها **كل** طبقات AEGIS اللاحقة، وفق
§7.1 و§7.2 و§7.3 من وثيقة الهندسة:

1. **مصدر زمن واحد** (`Clock`) يسمح بتسريع المحاكاة وباختبارات حتمية بالبت.
2. **ناقل أحداث لحظي** (`InProcBus`) باشتراكات نمطية وطوابير محدودة وسياسة
   امتلاء مختلفة للقياسات عن الأوامر.
3. **مخزن أحداث دائم** (`EventStore`) على SQLite بوضع WAL، جدول
   `append-only` غير قابل للتعديل أو الحذف، تقييد `TELEMETRY` عند 5 Hz،
   ودالة `replay` تعيد نشر مهمة كاملة على `SimClock`.

هذه المهمة **بنية تحتية فقط**: لا `MissionFSM`، ولا `PlanValidator`، ولا
`SafetyGate`، ولا أي Adapter. لم يُضف أي سلوك طيران أو قرار.

## ما تم بناؤه

| الملف | النوع | الحالة |
|---|---|---|
| `src/aegis/core/clock.py` | جديد | `Clock` + `RealClock` + `SimClock` |
| `src/aegis/core/event_bus.py` | جديد | `EventBus` + `InProcBus` + `Subscription` |
| `src/aegis/core/event_store.py` | جديد | `EventStore` (WAL، append-only، 5 Hz، replay) |
| `src/aegis/core/__init__.py` | جديد | إعادة تصدير واجهة الطبقة |
| `tests/test_core_infra.py` | جديد | 21 اختباراً |
| `pyproject.toml` | تعديل | توسيع قائمة `banned-api` |

## لماذا صُمم بهذه الطريقة

### 1. الزمن كاعتماد يُحقن، لا كدالة عامة

`AGENTS.md` يمنع `time.time()` و`datetime.now()` و`asyncio.sleep()` خارج
وحدة الزمن. السبب ليس شكلياً: أي استدعاء مباشر لساعة النظام يجعل سجل
الأحداث غير قابل لإعادة الإنتاج، ويحوّل كل اختبار زمني إلى اختبار هش
يعتمد على سرعة الجهاز. لذلك:

- كل مكوّن يستقبل `Clock` في مُنشئه (dependency injection).
- `clock.py` هو **الموضع الوحيد** المسموح له بلمس ساعة النظام، وهو مستثنى
  في `pyproject.toml` عبر `per-file-ignores`.
- أُضيفت إلى `banned-api` الدوال: `time.time`, `time.time_ns`,
  `time.monotonic`, `time.monotonic_ns`, `datetime.datetime.now`.
  إضافة `time.monotonic` كانت ضرورية لأن `RealClock` هو المكان الشرعي
  الوحيد لها، وأي استخدام خارج الملف يجب أن يفشل في الـ lint.

### 2. `SimClock` بخطوة ثابتة `dt = 0.05s` (20 Hz)

الخطوة الثابتة هي ما يجعل المحاكاة **قابلة للتكرار بالبت**: الزمن لا يتقدم
بمقدار ما طلبه النائم، بل يُقرَّب **لأعلى** إلى مضاعف صحيح للخطوة. فـ
`sleep(0.01)` يقدّم الزمن خطوة كاملة (0.05) بدل أن يخلق كسراً عشرياً
عشوائياً. النتيجة: نفس تسلسل الاستدعاءات يعطي دائماً نفس `now_mono`
ونفس `now_utc` بالضبط، بلا أي أثر لسرعة المعالج أو تحميل النظام.

### 3. النوم الحتمي مع عدة نائمين متزامنين

المشكلة الحقيقية ليست `sleep` المفرد، بل `asyncio.gather(sleep(0.1),
sleep(0.2))`. لو كان كل نائم يحرّك الساعة بنفسه لفسد الترتيب. لذلك:

- `sleep(dt)` يسجّل `(deadline, Future)` في `_waiters` ثم ينتظر الـ Future.
- **مهمة سائق واحدة** (`_drive`) تختار أقرب موعد، وتقدّم الساعة خطوة خطوة،
  وتوقظ كل من انتهى موعده عبر `_wake_due()`.
- النائمون يُوقَظون بترتيب مواعيدهم، لا بترتيب جدولتهم، لذا
  `gather(sleep(0.2), sleep(0.1))` يعطي دائماً `["early", "late"]`
  و`now_mono == 0.2`.
- السائق ينهي نفسه عند فراغ قائمة النائمين، ويُلغي أي Future معلّق عند
  الإلغاء، فلا تبقى مهام معلّقة (leak) بعد الاختبار.

### 4. الموضوعات مستنبطة من `Envelope` بدل حقل جديد

`Envelope` عقد مجمّد (`frozen=True`, `extra="forbid"`) مُثبَّت في Task 1.2،
ولا يجوز توسيعه في Task 1.3. لذلك يشتق الناقل الموضوع من `source` و`type`
ويولّد ثلاث صيغ متوافقة:

```
SCOUT_01.TELEMETRY   ·   SCOUT_01.telemetry   ·   drone.SCOUT_01.telemetry
```

هذا يسمح للمشتركين بالكتابة بأي من الأنماط الواردة في الوثيقة
(`drone.*.telemetry`، `SCOUT_01.*`) دون تعديل العقد. النمط `*` وحده يعني
"كل شيء" ويطابق أي عدد من المقاطع؛ أما `*` داخل نمط فيطابق **مقطعاً
واحداً** فقط، لذا `drone.*.telemetry` لا يطابق `drone.X.extra.telemetry`.

### 5. `lossy=True` مقابل `lossy=False` — قرار دلالي لا تقني

- **`lossy=True`** للقياسات والكشوفات: القيمة القديمة لم تعد مهمة إذا
  وصلت أحدث منها. عند امتلاء الطابور يُسقط **الأقدم**، ويُزاد
  `dropped_count`، ولا يتوقف الناشر أبداً. هذا يحمي الحلقة من التضخم عند
  معدل كاميرا/IMU أعلى من قدرة المستهلك.
- **`lossy=False`** للأوامر والحوادث: أي إسقاط هنا يعني أمراً مفقوداً أو
  حادثة أمان ضائعة، وهو غير مقبول. عند الامتلاء **ينتظر الناشر** حتى
  يفرّغ المشترك خانة (`await queue.put`)، ويُسجَّل ذلك في
  `backpressure_count` مع تحذير في السجل. الضغط الراجع هنا ميزة: إن كان
  المستهلك بطيئاً فيجب أن يبطئ المنتج بدل أن يفقد بيانات.

### 6. عزل استثناءات المعالجات

كل مشترك له **مهمة عامل مستقلة** (`Subscription._run`). الاستثناء يُلتقط
داخل حلقة العامل ويُسجَّل ويُعدّ في `handler_errors`، ثم تستمر الحلقة. لذا
معالج معطوب:

- لا يُسقط الناقل،
- لا يمنع وصول الحدث إلى المشتركين الآخرين،
- لا يُفقد الأحداث اللاحقة لذلك المشترك نفسه.

(بدون هذا العزل، كان استثناء واحد سيقتل مهمة العامل ويوقف الاشتراك صامتاً.)

### 7. `append-only` مفروض في قاعدة البيانات نفسها

المتطلب "غير قابل للتعديل أو الحذف" لا يُنفَّذ باصطلاح في الكود فقط، بل
بـ **triggers** داخل SQLite:

```sql
CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events is append-only: UPDATE forbidden'); END;

CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events is append-only: DELETE forbidden'); END;
```

الفائدة أن أي عميل خارجي (أداة تحليل، سكربت، أو خطأ بشري) لا يستطيع
إفساد سجل التدقيق حتى لو تجاوز طبقة Python. الاختبار يفتح القاعدة عبر
`sqlite3` مباشرة ويؤكد فشل `UPDATE` و`DELETE`.

### 8. تقييد `TELEMETRY` عند 5 Hz

معدل القياسات على الناقل قد يكون 50 Hz، لكن حفظها كلها في القرص تضخّم
بلا فائدة تحليلية. لذلك `EventStore.append` يرفض حدث `TELEMETRY` إذا كان
`ts_mono` أقل من `آخر_حفظ + 0.2s` لنفس `(mission_id, source)`.

- التقييد مبني على `ts_mono` **لا** على ساعة النظام، فيعمل بنفس الشكل في
  المحاكاة والإنتاج.
- المفتاح `(mission_id, source)` يعني أن كل مركبة لها معدلها المستقل، ولا
  تُحجب مركبة بسبب أخرى.
- العلامة المائية (`_last_telemetry`) تُعاد تحميلها من القاعدة عند
  `connect()`، فلا تُحفظ قياسات مكررة بعد إعادة التشغيل.
- الأحداث غير القياسية (أوامر، حوادث، حالات) **لا تُقيَّد إطلاقاً**.

### 9. `replay` يعيد الزمن الأصلي ويسرّعه فقط

`replay(mission_id, speed)` يقرأ الأحداث مرتبة بـ `(ts_mono, seq)`، ثم
ينتظر الفارق الزمني بين كل حدثين مقسوماً على `speed`، وينشر على الناقل.

- **الطوابع الأصلية محفوظة**: الحدث المُعاد نشره هو نفس `Envelope` بكامل
  حقوله، فلا يتغيّر `ts_mono` ولا `event_id`.
- `speed` يغيّر **الإيقاع فقط**: `speed=2.0` ينصّف كل تأخير.
- الانتظار يمر عبر `SimClock`، لذا فإن إعادة التشغيل نفسها حتمية، وتُقرَّب
  التأخيرات إلى خطوة 0.05s.
- ترتيب `(ts_mono, seq)` يضمن حتمية كاملة عند تساوي الطوابع الزمنية.

## الملفات ووظائفها

### `src/aegis/core/clock.py`

| العنصر | الوظيفة |
|---|---|
| `SIM_DT = 0.05` | الخطوة الثابتة (20 Hz) لكل تقدّم في المحاكاة |
| `Clock` (Protocol) | الواجهة المحقونة في كل المكوّنات |
| `Clock.now_mono()` | ثوانٍ أحادية الاتجاه للترتيب والمُدد و`ts_mono` |
| `Clock.now_utc()` | `datetime` واعٍ بالمنطقة الزمنية UTC |
| `Clock.now()` | اسم بديل لـ `now_mono` مطابق لنص §7.1 |
| `Clock.sleep(dt)` | انتظار حسب هذا الزمن لا حسب زمن النظام |
| `RealClock` | تنفيذ الإنتاج: `time.monotonic` / `datetime.now(UTC)` / `asyncio.sleep` |
| `SimClock(time_scale, *, start_mono, start_utc, dt)` | تنفيذ المحاكاة الحتمي |
| `SimClock.time_scale` / `step_s` | خصائص للقراءة فقط للفحص والتشخيص |
| `SimClock.sleep(dt)` | يحوّل الطلب إلى موعد مُقرَّب لأعلى ثم ينتظر الـ Future |
| `SimClock._quantize(v)` | تقريب لأعلى إلى مضاعف `dt` |
| `SimClock._drive()` | السائق الوحيد الذي يقدّم الزمن ويوقظ المستحقين |
| `SimClock._wake_due()` | فصل النائمين المستحقين عن المنتظرين |

تحقق المُنشئ من: `time_scale > 0`، `dt > 0`، `start_mono >= 0` ومضاعف
للخطوة، و`start_utc` واعٍ بالمنطقة الزمنية. الهدف: منع ساعة "صامتة"
تُنتج طوابع غير قابلة للمقارنة.

### `src/aegis/core/event_bus.py`

| العنصر | الوظيفة |
|---|---|
| `EventHandler` | `Callable[[Envelope], Awaitable[None]]` |
| `event_topics(ev)` | يشتق الصيغ الثلاث للموضوع من `source` و`type` |
| `topic_matches(pattern, topic)` | مطابقة مقطع-بمقطع مع دعم `*` |
| `Subscription` | مقبض حي: `pattern`, `handler`, `queue`, `lossy` |
| `Subscription.dropped_count` | عدد ما أُسقط (للـ lossy فقط) |
| `Subscription.handler_errors` | عدد استثناءات المعالج المعزولة |
| `Subscription.backpressure_count` | عدد مرات إيقاف الناشر (non-lossy) |
| `Subscription.start()` / `close()` | تشغيل/إيقاف العامل بشكل idempotent |
| `Subscription._run()` | حلقة الاستهلاك + عزل الاستثناءات |
| `EventBus` (Protocol) | `publish` و`subscribe` كما في §7.2 |
| `InProcBus.dropped_count` | مجموع الإسقاطات على كل الاشتراكات |
| `InProcBus.subscribe(...)` | إنشاء طابور محدود وبدء العامل |
| `InProcBus.publish(ev)` | توزيع الحدث على كل الاشتراكات المطابقة |
| `InProcBus._enqueue(...)` | سياسة الامتلاء: إسقاط الأقدم أو ضغط راجع |
| `InProcBus.close()` | إغلاق كل الاشتراكات وتفريغ المهام |

`publish` يجمع الإدخالات المتوازية عبر `asyncio.gather`، فلا يفرض مشترك
بطيء (lossy) تأخيراً على مشترك آخر، بينما مشترك non-lossy يوقف الناشر
بقصد.

### `src/aegis/core/event_store.py`

| العنصر | الوظيفة |
|---|---|
| `TELEMETRY_MIN_INTERVAL_S = 0.2` | الحد الأدنى بين قياسين محفوظين (5 Hz) |
| `_SCHEMA_SQL` | جدول `events` + فهرسان + جدول `missions` + trigger‑ان |
| `EventStore.connect()` | فتح القاعدة، تفعيل WAL، تطبيق المخطط، تحميل العلامات المائية |
| `EventStore.close()` | إغلاق الاتصال (idempotent) |
| `__aenter__` / `__aexit__` | استخدام `async with EventStore(...)` |
| `EventStore.append(ev) -> bool` | إلحاق حدث؛ `False` إذا خُنق أو كان مكرراً |
| `EventStore.fetch_events(mission_id)` | إعادة بناء `Envelope` مرتبة زمنياً |
| `EventStore.count_events(mission_id=None)` | عدّ الأحداث (كلها أو لمهمة) |
| `EventStore.journal_mode()` | قراءة وضع WAL للتحقق |
| `EventStore.upsert_mission(...)` | ملخص المهمة (حالة + خطة) |
| `EventStore.replay(mission_id, speed, *, bus, clock)` | إعادة النشر المتدرج |
| `EventStore._require_conn()` | حماية من الاستخدام قبل `connect()` |
| `EventStore._load_telemetry_watermarks()` | استعادة معدلات 5 Hz بعد إعادة التشغيل |
| `EventStore._row_to_envelope(row)` | تحويل صف SQLite إلى `Envelope` مطابق |

مخطط `events`:

```
seq · event_id · schema_version · source_seq · ts_utc · ts_mono
    · mission_id · correlation_id · type · source · payload_json
```

أُضيفت `schema_version` و`source_seq` و`correlation_id` — وهي ليست في
الحد الأدنى المذكور في §7.3 — لأن إعادة بناء `Envelope` بدقة يتطلبها،
ولأن `event_id` وحده لا يحفظ رقم التسلسل لكل مصدر. `payload_json` يُكتب
بـ `sort_keys=True` فيكون نصّه ثابتاً لنفس الحمولة، وهو ما يجعل مقارنة
سجلات تشغيلين ممكنة بايت-ببايت.

`append` يستخدم `INSERT OR IGNORE` مع `UNIQUE(event_id)`، فيصبح الإلحاق
**idempotent**: إعادة نشر نفس الحدث لا تُنشئ تكراراً. هذا ضروري لأن
`replay` يعيد نشر أحداث قد تكون وصلت للناقل من مصدرها الأصلي.

### `src/aegis/core/__init__.py`

يعيد تصدير `Clock`, `RealClock`, `SimClock`, `SIM_DT`, `EventBus`,
`InProcBus`, `Subscription`, `EventHandler`, `event_topics`,
`topic_matches`, `EventStore`, `TELEMETRY_MIN_INTERVAL_S`، ليكون
`from aegis.core import ...` هو نقطة الدخول الوحيدة للطبقة.

## العلاقة بباقي الطبقات

```
            ┌──────────────────────────────────────────┐
            │  Orchestrator · MissionFSM · SafetySup.  │
            │  Perception · Adapters · API · Reports   │
            └───────────────┬──────────────────────────┘
                            │  Envelope (عقود Task 1.2)
            ┌───────────────▼──────────────────────────┐
            │              core (Task 1.3)             │
            │  Clock ── EventBus ── EventStore         │
            └──────────────────────────────────────────┘
```

- **`Clock`** يُحقن في `MissionFSM` و`SafetySupervisor` و`CommandGate`
  وكل Adapter. كل `Envelope.ts_mono` في النظام يأتي منه، لذا فإن تبديل
  `RealClock` بـ `SimClock` يحوّل النظام كله إلى محاكاة دون تغيير سطر واحد
  في المنطق.
- **`EventBus`** هو شريان التواصل: `MissionFSM` ينشر
  `MISSION_STATE_CHANGED`، `SafetySupervisor` ينشر `SAFETY_VETO`،
  والـ Adapters تنشر `TELEMETRY`، وواجهة API/التقارير تشترك بـ `*`.
  اختيار `lossy` يقع على عاتق الطبقة العليا: القياسات `True`، الأوامر
  والحوادث `False`.
- **`EventStore`** يشترك في `*` (عبر `bus` المحقون) ليحفظ كل شيء، ويقدّم
  `replay` لاختبارات الانحدار وتحليل ما بعد المهمة. جدول `missions` هو
  المرساة التي تربط الأحداث بدورة حياة المهمة.
- **الطبقات الأعلى لا تعرف SQLite ولا `asyncio.Queue`**: تتعامل مع
  `Clock` و`EventBus` و`EventStore` كعقود، ما يسمح باستبدالها لاحقاً
  (ناقل شبكي، تخزين بعيد) دون مساس بالمنطق.

## الاختبارات — `tests/test_core_infra.py`

21 اختباراً موزعة على ثلاث مجموعات:

**الساعة (6)**

1. `test_sim_clock_advances_in_fixed_steps` — تقدّم بالخطوة 0.05 والتقريب
   لأعلى (`0.01 → 0.1`) وتطابق `now_utc` مع `now_mono`.
2. `test_sim_clock_honours_time_scale` — `time_scale=5` يحوّل 0.1 إلى 0.5.
3. `test_sim_clock_is_deterministic` — نفس السيناريو مرتين يعطي نفس
   `(now_mono, now_utc)` بالضبط.
4. `test_sim_clock_wakes_concurrent_sleepers_in_deadline_order` — نائمان
   0.1 و0.2 يستيقظان بالترتيب الصحيح.
5. `test_sim_clock_rejects_invalid_parameters` — رفض `time_scale=0`،
   `dt=0`، `start_mono<0`، `start_mono` غير مضاعف للخطوة، و`start_utc`
   بلا منطقة زمنية.
6. `test_real_clock_and_clock_protocol` — `isinstance(..., Clock)` وتقدّم
   الزمن الحقيقي.

**الناقل (5)**

7. `test_event_topics_and_pattern_matching` — الصيغ الثلاث، `*`،
   `drone.*.telemetry`، ورفض المطابقات الخاطئة.
8. `test_subscription_receives_matching_events_in_order` — فقط
   `drone.*.telemetry`، وبالترتيب، بلا إسقاط.
9. `test_star_subscription_receives_every_event` — `*` يستقبل كل الأنواع.
10. `test_lossy_subscription_drops_oldest` — `qsize=2`: الوصول
    `[1, 4, 5]`، `dropped_count == 2`، `backpressure_count == 0`.
11. `test_non_lossy_subscription_never_drops_and_applies_backpressure` —
    الناشر الثالث يُعلَّق فعلياً (`TimeoutError` مع `shield`)،
    `dropped_count == 0`، `backpressure_count == 1`، ثم يصل
    `[1, 2, 3]` كاملاً.
12. `test_handler_exception_is_isolated` — المعالج المعطوب يُسجّل
    `handler_errors` ويستمر، والمعالج السليم يستقبل كل الأحداث.

**المخزن (9)**

13. `test_event_store_uses_wal_and_is_append_only` — `journal_mode ==
    "wal"`، ثم `UPDATE`/`DELETE` عبر `sqlite3` مباشرة يفشلان بـ
    `IntegrityError` تحمل "append-only".
14. `test_telemetry_is_throttled_to_5hz` — من 5 طوابع تُحفظ 3 فقط،
    ومركبة ثانية تُحفظ مستقلة.
15. `test_non_telemetry_events_are_not_throttled` — 3 أحداث متقاربة
    زمنياً تُحفظ كلها.
16. `test_duplicate_event_id_is_idempotent` — الإلحاق الثاني يعيد `False`.
17. `test_telemetry_watermark_survives_reconnect` — العلامة المائية تُحمَّل
    من القاعدة بعد إعادة الفتح.
18. `test_replay_orders_events_and_paces_sim_clock` — 3 أحداث لمهمة `M1`
    وحدث لـ `M2`؛ يعاد نشر `M1` فقط، بالترتيب، و`clock.now_mono() == 0.2`
    عند `speed=2.0`.
19. `test_replay_empty_mission_returns_empty` — مهمة غير موجودة تعيد `[]`.
20. `test_replay_requires_bus_and_positive_speed` — `ValueError` عند غياب
    الناقل أو `speed <= 0`.
21. `test_mission_summary_upsert` — `ON CONFLICT DO UPDATE` يحدّث الحالة.

ملاحظة تقنية: الاختبارات لا تستدعي `asyncio.sleep` (ممنوع بالـ lint)، بل
تستخدم مساعد `_tick()` مبني على `loop.call_soon` لمنح حلقة الأحداث فرصة
واحدة — وهو كافٍ لأن طوابير `asyncio` لا تحتاج زمنًا حقيقياً.

## التحقق النهائي

| الأمر | النتيجة |
|---|---|
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 25 ملفاً، بلا أخطاء (strict) |
| `uv run pytest` | ✅ 70 اختباراً ناجحاً (49 سابقة + 21 جديدة) |
| فحص يدوي | ✅ WAL = `wal`، إسقاط/ضغط راجع صحيح، replay بالترتيب |

## قرارات ومبررات إضافية

1. **`now_mono` + `now_utc` بدل `now()` فقط**: نص §7.1 يذكر `now()`، لكن
   `Envelope` يحتاج `ts_utc` نصياً و`ts_mono` عددياً في الوقت نفسه. أُبقي
   `now()` كاسم بديل للتوافق، مع واجهة صريحة أوضح للقراءة.
2. **`SimClock.sleep` يقرّب لأعلى لا لأقرب**: التقريب لأقرب قد يعيد الزمن
   إلى الوراء عند `dt` صغير جداً، وهو ما يفسد ترتيب الأحداث. لأعلى يضمن
   رتابة صارمة.
3. **سائق واحد للساعة**: بديله أن يحسب كل نائم زمنه بنفسه، وهذا ينتج
   ترتيبات مختلفة حسب جدولة `asyncio`. السائق الواحد يجعل الترتيب جزءاً
   من التصميم.
4. **ثلاث صيغ للموضوع**: تسمح للطبقات العليا بالكتابة بصيغة المجال
   (`drone.*.telemetry`) أو صيغة المصدر (`SCOUT_01.*`) دون تعديل عقد
   `Envelope` المجمّد.
5. **الضغط الراجع يوقف الناشر ولا يُسقط**: البديل (طابور غير محدود)
   يحوّل بطء مستهلك واحد إلى استهلاك ذاكرة غير محدود، وهو أسوأ من البطء
   في نظام تحكم.
6. **`dropped_count` لكل اشتراك وأيضاً على الناقل**: الأولى للتشخيص
   الدقيق، والثانية للمراقبة العامة من واجهة API لاحقاً.
7. **أعمدة إضافية في `events`**: `source_seq`, `schema_version`,
   `correlation_id` ضرورية لإعادة بناء `Envelope` بدقة ولربط الأحداث
   المتسلسلة لاحقاً في `correlation_id`.
8. **`INSERT OR IGNORE` بدل رفض التكرار**: يجعل `append` آمناً تحت
   إعادة المحاولة، وهي حالة واقعية عند إعادة الاتصال.
9. **`missions` بجدول منفصل**: الأحداث append-only لا تصلح لتخزين الحالة
   الحالية المتغيرة؛ الفصل يحفظ نقاء سجل التدقيق.
10. **`replay` يقبل `bus`/`clock` اختياريين**: يسمح باستخدام ناقل أو ساعة
    خاصة بالاختبار دون إعادة بناء المخزن، مع الرجوع إلى المحقون في
    المُنشئ.

## ما لم يُنفَّذ في هذه المهمة (مقصود)

- `MissionFSM` و`DroneFSM` (مهام لاحقة).
- `PlanCompiler` و`PlanValidator` و`ApprovalGate`.
- `SafetySupervisor` و`CommandGate` (سيستخدمان `EventBus` و`Clock` لاحقاً).
- أي Adapter (`mavlink`, `esp32_udp`, `camera`) — لا اتصال عتاد.
- اشتراك `EventStore` التلقائي في الناقل: الواجهة موجودة (`bus` في
  المُنشئ)، لكن ربط دورة حياة المهمة بها يخص الـ Orchestrator.
- ضغط/تقليم القاعدة (retention) — سجل التدقيق يجب أن يبقى كاملاً.

---

# Task 1.4 — الشريحة الرأسية الأولى (Walking Skeleton)

## الهدف

أول شريحة تعمل من البداية للنهاية: جملة عربية واحدة تدخل، فيخرج سجل أحداث
كامل في `SQLite`. لا محاكي عالم كامل ولا إدراك ولا FSM — فقط إثبات أن
الطبقات تتكلم مع بعضها عبر العقود والناقل والمخزن:

```
جملة عربية → MockProvider → MissionIntent
           → خطة ثابتة (MissionPlan)
           → MissionRunner → SimLiteAdapter (HAL)
           → EventBus → EventStore (SQLite)
```

هذه المهمة تُثبت عملياً المبادئ الحاكمة §0.3: الـ LLM لا ينتج إحداثيات،
والعتاد خلف واجهة، وكل شيء يُسجَّل ويُعاد تشغيله.

## ما تم بناؤه

| الملف | النوع | المحتوى |
|---|---|---|
| `src/aegis/adapters/base_adapter.py` | جديد | `BaseDroneAdapter` — عقد الـ HAL (§7.7) |
| `src/aegis/adapters/sim_lite.py` | جديد | `SimLiteAdapter` — مركبة نقطية حتمية |
| `src/aegis/cognitive/mock_provider.py` | جديد | `MockProvider` + `LLMProvider` + `normalize_arabic` |
| `src/aegis/orchestration/mission_runner.py` | جديد | `MissionRunner` + `MissionRunResult` + `MissionRunError` |
| `src/aegis/core/ids.py` | جديد | `Uuid7Factory` — معرّفات حتمية |
| `src/aegis/core/__init__.py` | تعديل | تصدير `Uuid7Factory` |
| `src/aegis/adapters/__init__.py` | تعديل | تصدير واجهة الـ HAL |
| `src/aegis/cognitive/__init__.py` | تعديل | تصدير المزوّد |
| `src/aegis/orchestration/__init__.py` | تعديل | تصدير المنسّق |
| `tests/test_walking_skeleton.py` | جديد | 6 اختبارات (منها التكامل الكامل) |

## لماذا صُمم بهذه الطريقة

### 1. `Uuid7Factory` بدل `uuid.uuid4()`

عقد `Envelope` يفرض `event_id` من نوع UUIDv7، وUUIDv7 مرتّب زمنياً. لكن
`uuid4()` عشوائي، وأي عشوائية تنسف شرط «تشغيل نفس السيناريو مرتين يعطي
سجلاً متطابقاً بالبت» (§7.1). لذلك تُشتق المعرّفات من:

- **الطابع الزمني** من `Clock.now_utc()` (48 بت)،
- **بصمة المنتِج** (`tag`) بـ `blake2b` (14 بت) — لأن `hash()` مملّح لكل
  عملية ولا يصلح للحتمية،
- **عدّاد رتيب** (60 بت) يضمن عدم التكرار داخل نفس الملّي ثانية.

البصمة ضرورية: بدونها ينتج المنسّق والمهايئ نفس المعرّف في نفس اللحظة
الافتراضية، فيبتلع `INSERT OR IGNORE` الحدث الثاني بصمت. الاختبار
`test_two_runs_produce_identical_event_logs` يثبت أن السجلين متطابقان.

### 2. `BaseDroneAdapter` يعتمد على «القدرات المعلنة» فقط

كل دالة غير مدعومة ترفع `UnsupportedCapability` ولا تُرجع `True` كذباً
(§7.7). الأدوات الاختيارية (`set_velocity_body`, `release_payload`,
`kill`, …) لها تنفيذ افتراضي يرفع، فيكتب المهايئ الجديد ما يقدر عليه فقط.
`_require(capability)` يفحص `capabilities.supports` قبل التنفيذ،
و`_ack()` يختم كل ردّ بـ `ts_mono` من الساعة المحقونة.

### 3. `command_id` كوسيط اختياري في كل أمر

توقيع §7.7 لا يحمل `command_id`، لكن §7.15 يطلب معرّفاً فريداً لكل أمر
للـ idempotency وربط `COMMAND_SENT` بـ `COMMAND_ACKED`. الحل: وسيط
`command_id: str | None = None` — يمرّره المنسّق فيتحقق الترابط تماماً،
ويولّد المهايئ معرّفاً محلياً عند الاستدعاء المباشر (اختبارات/أدوات).

### 4. `connect()` تُرجع `None` كما في الوثيقة

الوثيقة تنص على `async def connect(self) -> None`، لذا لا نخترع `Ack`
لها. المنسّق هو من ينشر `COMMAND_SENT`/`COMMAND_ACKED` حولها ويبني الـ
`Ack` بنفسه. هذا يحفظ تطابق الـ HAL مع §7.7 دون فقدان أثر التدقيق.

### 5. `SimLiteAdapter` — كتلة نقطية بخطوة ثابتة

- الحركة تُحدَّث كل `MOTION_STEP_S = 0.05s` عبر `clock.sleep`، والسرعة
  تتزايد بـ `MAX_ACCEL_MS2 = 4 m/s²` والخطوة الأخيرة تُقصّ على المسافة
  المتبقية، فلا تجاوز للـ waypoint.
- `takeoff` يتطلب `ARMED`، و`goto_local` يتطلب الإقلاع، و`rtl` يعود ثم
  يهبط، و`land` على الأرض يعيد `OK` مع `"already landed"` (idempotent).
- كل انتقال حالة يُنشر كـ `DRONE_STATE_CHANGED` بالحقول `from`/`to`، وكل
  أمر يحمل `correlation_id = command_id`.
- `capabilities`: `position_source=sim_truth`, `has_gps/has_baro/has_imu`
  صحيحة، `camera=None`, `has_payload_drop=False`, و`supports` مقتصرة على
  الأوامر الخمسة المُنفَّذة فعلاً.

### 6. معدل القياسات 5 Hz بمواعيد مطلقة

`EventStore` يحفظ `TELEMETRY` بحد أقصى 5 Hz. لو نامت مهمة القياس
`period` من «الآن» في كل مرة، لتسرّبت خسارة زمنية: الساعة قد تكون تقدّمت
خطوة بين استيقاظ المهمة وجدولة استدعاء `sleep`. لذلك تُحسب الموعد التالي
من **آخر عيّنة** (`next_ts += period`)، فيبقى المعدل 5 Hz بالضبط (قياس
فعلي: 64 فجوة كلها 0.2s في تشغيل 12.8s).

### 7. `MockProvider` — لا يخمّن أبداً

- تطبيع أولاً: إزالة التشكيل والتطويل، توحيد `أ/إ/آ → ا` و`ى → ي` و
  `ة → ه`، وتحويل الأرقام الهندية/الفارسية إلى ASCII.
- قواعد النية **مرتّبة**: `ABORT` ثم `STATUS_QUERY` ثم `SAR` ثم
  `PERIMETER_RECON` ثم `PATROL` ثم `AREA_SEARCH`. الترتيب مقصود: جملة
  §1.3 تحتوي «امسح» **و** «بيغرق»، والمطلوب `SAR` لا `AREA_SEARCH`.
- منطقة غير معروفة ← `AreaRef(kind=unspecified)` مع `clarification`
  بالعربية، بدل اختيار منطقة افتراضية.
- المخرج `MissionIntent` فقط: اسم منطقة، لا إحداثيات ولا ارتفاعات.

### 8. المنسّق يسجّل كل شيء باشتراك واحد

بدل أن يُلحق المنسّق أحداثه بالمخزن مباشرة (فيصبح لدينا مساران للأحداث
ونسخ مزدوج)، يشترك في `*` ويُلحق **كل** ما يمر على الناقل: أحداثه، حالات
الطائرة، والقياسات. هذا هو نمط event sourcing الحقيقي، ويضمن أن المخزن
مرآة لما رآه باقي النظام فعلاً.

المشكلة العملية: الاشتراك غير متزامن، فقد يعود `run()` والمخزن لم يستقبل
آخر الأحداث. الحل `_flush()`: `await subscription.queue.join()` — لأن
`Subscription._run` ينادي `task_done()` **بعد** انتهاء المعالج، فالعودة
تعني أن كل حدث مُلحق فعلاً. هذا ما يجعل اختبار التكامل حتمياً بلا أي
انتظار حقيقي.

### 9. `run()` يغلّف المهمة بدورة حياة كاملة

```
MISSION_STATE_CHANGED(RUNNING)
  connect → arm → خطوات الخطة → disconnect
MISSION_STATE_CHANGED(COMPLETED)
```

وإن فشل أي أمر (أو رفع المهايئ استثناءً) يُنشر `FAILED` مع السبب، وتُحدَّث
صف المهمة إلى `FAILED`، ثم يُعاد رفع الاستثناء. كل خطوة تُترجم إلى أمر HAL
واحد، وأي `ActionType` خارج `TAKEOFF/GOTO/RETURN_TO_LAUNCH/LAND` يرفع
`MissionRunError` صراحةً بدل التخمين.

## الملفات ووظائفها

### `src/aegis/core/ids.py`

| العنصر | الوظيفة |
|---|---|
| `Uuid7Factory(clock, *, tag)` | مولّد معرّفات حتمي لمنتج واحد |
| `Uuid7Factory.new()` | يُرجع UUIDv7 التالي (طابع زمني + بصمة + عدّاد) |
| `_tag_value(tag)` | بصمة 14 بت ثابتة عبر العمليات عبر `blake2b` |

### `src/aegis/adapters/base_adapter.py`

| العنصر | الوظيفة |
|---|---|
| `BaseDroneAdapter.__init__` | يخزّن `drone_id` و`capabilities` و`clock` |
| `connect()` / `disconnect()` | دورة حياة الرابط (مجردة) |
| `telemetry()` | تدفّق `Telemetry` غير متزامن (مجرد) |
| `arm/takeoff/goto_local/rtl/land` | الأوامر الخمسة للشريحة (مجردة) |
| `set_velocity_body/set_attitude_target/release_payload/start_tow/stop_tow/kill` | افتراضياً `UnsupportedCapability` |
| `_require(cap)` | يرفع إن لم تُعلن القدرة |
| `_resolve_command_id(cid)` | يمرّر معرّف المنسّق أو يولّد محلياً |
| `_ack(cid, status, reason)` | يبني `Ack` بختم زمني من الساعة |

### `src/aegis/adapters/sim_lite.py`

| العنصر | الوظيفة |
|---|---|
| `SimDroneState` | `DISCONNECTED · CONNECTED · ARMED · TAKEOFF · HOVER · EN_ROUTE · RTL · LANDING · LANDED` |
| `default_sim_capabilities(max_speed)` | مجموعة القدرات الصادقة للمحاكي |
| `connect()` | يرفع الرابط ويبدأ مهمة القياسات |
| `disconnect()` | يلغي المهمة ويعلن `DISCONNECTED` (idempotent) |
| `telemetry()` | مولّد عيّنات بدورة القياس |
| `snapshot()` | يبني `Telemetry` من الحالة الحالية |
| `arm()` | يرفض إن لم يكن متصلاً؛ `already armed` إن تكرر |
| `takeoff(alt)` | يتطلب `ARMED`؛ يصعد ثم `HOVER` |
| `goto_local(e,n,u,yaw)` | يتطلب التحليق؛ يطير ثم `HOVER` |
| `rtl()` | يعود لنقطة الإطلاق ثم يهبط |
| `land()` | يهبط ويفك التسليح؛ `already landed` إن كان على الأرض |
| `_fly_to(...)` | تكامل نقطي بخطوة 0.05s وتسارع محدود |
| `_descend_and_disarm(cid)` | تسلسل `LANDING → LANDED` |
| `_drain_battery(dt)` | استهلاك البطارية أثناء التحليق/التسليح |
| `_quaternion()` | دوران الجسم→العالم من الـ yaw |
| `_set_state(new, cid)` | ينشر `DRONE_STATE_CHANGED` عند التغيّر فقط |
| `_telemetry_loop()` | بث 5 Hz بمواعيد مطلقة (بلا انحراف تراكمي) |
| `_emit(type, payload, cid)` | يبني `Envelope` وينشره على الناقل |

### `src/aegis/cognitive/mock_provider.py`

| العنصر | الوظيفة |
|---|---|
| `normalize_arabic(text)` | تطبيع التشكيل/الألف/الياء/التاء/الأرقام |
| `LLMProvider` (Protocol) | `parse_intent(text) -> MissionIntent` |
| `MockProvider.parse_intent` | يبني النية من قواعد الكلمات المفتاحية |
| `_match_intent` | أول قاعدة مطابقة بالترتيب المعلن |
| `_match_zone` | أطول كلمة مفتاحية تفوز (تجنّب «شرق» العامة) |
| `_match_targets` | `DROWNING_PERSON/PERSON/BOAT/VEHICLE/BUILDING` |
| `_match_reaction` | `DISPATCH_RESCUE` / `TRACK` / `ALERT_ONLY` |

### `src/aegis/orchestration/mission_runner.py`

| العنصر | الوظيفة |
|---|---|
| `MissionRunResult` | `mission_id`, `state`, `steps_executed`, `commands` |
| `MissionRunError` | فشل أمر أو خطوة غير مدعومة |
| `start()` | يوصل المخزن ويشترك بـ `*` |
| `close()` | يفرّغ ثم يغلق الاشتراك |
| `run(plan, drone_id)` | دورة المهمة الكاملة وإرجاع النتيجة |
| `_connect(...)` | يلتف حول `connect()` بنشر `COMMAND_SENT/ACKED` |
| `_dispatch(...)` | يترجم `PlanStep` إلى أمر HAL |
| `_command(...)` | ينشر الأمر والـ ack ويتحقق من `OK` |
| `_record_ack(...)` | يوحّد حمولة `COMMAND_ACKED` |
| `_persist(ev)` | يُلحق كل حدث بالمخزن |
| `_flush()` | ينتظر `queue.join()` حتى تُحفظ كل الأحداث |
| `_next_command_id()` | `{mission_id}-cmd-NNN` |
| `_emit(...)` | يبني `Envelope` (معرّف/تسلسل/طابع) وينشره |

## العلاقة بباقي الطبقات

- **L5 → L4:** `MockProvider` يُنتج `MissionIntent` (اسم منطقة فقط).
  عند إضافة `PlanCompiler` سيأخذ هذه النية ويبني نفس `MissionPlan` التي
  يستهلكها `MissionRunner` اليوم — أي أن المنسّق لا يتغيّر.
- **L4 → L1:** `MissionRunner` يتكلم مع `BaseDroneAdapter` فقط. استبدال
  `SimLiteAdapter` بـ `Esp32UdpAdapter` أو `MavlinkAdapter` لاحقاً لا
  يمسّ المنسّق (شرط D5).
- **L2:** كل حدث يمر على `EventBus` ويُحفظ في `EventStore`، وكل زمن من
  `Clock`. لا استدعاء لساعة النظام في أي من الملفات الجديدة (يفرضه
  `banned-api`).
- **الأمان لاحقاً:** `SafetySupervisor`/`CommandGate` سيُدرجان بين
  `MissionRunner` و`adapter`؛ لذلك كل أمر يحمل `command_id` و
  `correlation_id` من الآن، وكل شيء يُسجَّل قبل/بعد التنفيذ.

## تسلسل الأحداث الفعلي (تشغيل حقيقي)

```
 0.00 MISSION_RUNNER  MISSION_STATE_CHANGED  RUNNING
 0.00 MISSION_RUNNER  COMMAND_SENT           connect
 0.00 SCOUT_01        DRONE_STATE_CHANGED    CONNECTED
 0.00 MISSION_RUNNER  COMMAND_ACKED          connect
 0.20 SCOUT_01        TELEMETRY              CONNECTED
 0.20 SCOUT_01        DRONE_STATE_CHANGED    ARMED
 0.35 MISSION_RUNNER  COMMAND_SENT           takeoff
 0.40 SCOUT_01        DRONE_STATE_CHANGED    TAKEOFF
 5.70 SCOUT_01        DRONE_STATE_CHANGED    HOVER
 5.80 MISSION_RUNNER  COMMAND_ACKED          takeoff
 5.85 MISSION_RUNNER  COMMAND_SENT           goto_local
 ...
20.25 SCOUT_01        DRONE_STATE_CHANGED    LANDED
20.35 MISSION_RUNNER  COMMAND_ACKED          rtl
20.45 MISSION_RUNNER  COMMAND_SENT           land
20.45 MISSION_RUNNER  COMMAND_ACKED          land
20.65 SCOUT_01        DRONE_STATE_CHANGED    DISCONNECTED
20.65 MISSION_RUNNER  MISSION_STATE_CHANGED  COMPLETED
```

(مقتطف من تشغيل تجريبي؛ الاختبار يستخدم خطة أطول تنتهي بـ 12 م.)

## الاختبارات — `tests/test_walking_skeleton.py`

1. **`test_walking_skeleton_end_to_end`** — الشريحة كاملة:
   الجملة العربية ← `SAR` + `east_coast` + `DROWNING_PERSON` +
   `DISPATCH_RESCUE`؛ تنفيذ الخطة؛ ثم التحقق من:
   - وجود كل الأحداث في `SQLite` و`count_events` مطابق،
   - `ts_mono` غير متناقص،
   - أول حدث `RUNNING` وآخر حدث `COMPLETED`،
   - تسلسل الأوامر `connect, arm, takeoff, goto_local, goto_local, rtl,
     land`،
   - كل `COMMAND_SENT` قبل `COMMAND_ACKED` لنفس `command_id`، وكل
     `COMMAND_ACKED.correlation_id == command_id`، وكل الحالات `OK`،
   - انتقالات الطائرة تشمل `ARMED/TAKEOFF/HOVER/EN_ROUTE/RTL/LANDING/
     LANDED`، وأولها `CONNECTED` وآخرها `DISCONNECTED`،
   - القياسات ≥ 20 عيّنة، الارتفاع يبلغ 12 م ويهبط إلى 0، والبطارية < 100%،
   - `replay` يعيد نفس المعرّفات بالترتيب،
   - صف `missions` النهائي `COMPLETED`.
2. **`test_two_runs_produce_identical_event_logs`** — تشغيلان مستقلان
   (ساعة/ناقل/قاعدة جديدة) ينتجان سجلاً متطابقاً بايت-ببايت، بما في ذلك
   `event_id` و`ts_mono`.
3. **`test_adapter_is_honest_about_capabilities`** — الرفض قبل الاتصال
   وقبل التسليح، و`UnsupportedCapability` لـ `set_velocity_body`، ثم
   `arm` + `takeoff` ناجحان وارتفاع 10 م.
4. **`test_telemetry_iterator_yields_samples`** — مولّد `telemetry()`
   يُنتج عيّنات متزايدة زمنياً (عقد الـ HAL).
5. **`test_mock_provider_asks_for_clarification_without_a_zone`** — لا
   تخمين: `unspecified` + رسالة توضيح.
6. **`test_mock_provider_normalizes_arabic_diacritics`** — نص مشكّل
   ومكتوب بـ `ى` يُطابق نفس المنطقة.

## التحقق النهائي

| الأمر | النتيجة |
|---|---|
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 30 ملفاً، بلا أخطاء (strict) |
| `uv run pytest` | ✅ 76 اختباراً ناجحاً (70 سابقة + 6 جديدة) |
| قياس معدل القياسات | ✅ 5.0 Hz بالضبط (64 فجوة × 0.2s) |
| تشغيل تجريبي | ✅ 107 حدثاً، تسلسل صحيح، ارتفاع 0 عند الهبوط |

## قرارات ومبررات إضافية

1. **`ids.py` كملف مساند**: لم يكن في قائمة الملفات المطلوبة، لكن عقد
   UUIDv7 + شرط الحتمية يجعلانه ضرورة؛ وضعه في `core` يمنع تكرار المنطق
   في المهايئ والمنسّق.
2. **`seq` لكل منتِج**: `Envelope.seq` «رتيب لكل مصدر»، لذا للمنسّق عدّاد
   وللمهايئ عدّاد مستقل. إعادة استخدام عدّاد واحد كانت ستكسر الدلالة.
3. **عدم تصفير العدّادات بين التشغيلات**: تشغيل مهمة ثانية على نفس
   `MissionRunner` يُنتج معرّفات أوامر جديدة بدل إعادة استخدام القديمة.
4. **`rtl()` يهبط فعلاً و`land()` idempotent**: خطة الشريحة تحتوي
   `RETURN_TO_LAUNCH` ثم `LAND` (§7.7 يذكر الاثنين)، فالـ `land` بعد
   الهبوط يعيد `OK` مع سبب واضح بدل الفشل.
5. **`takeoff` يرفض إن كان محلّقاً**: يمنع خططاً مكررة من إحداث قفزة
   ارتفاع.
6. **`_flush` بـ `queue.join()`**: لا مؤقتات ولا `asyncio.sleep` في
   الاختبار، فالحتمية كاملة وسرعة الاختبار لا تعتمد على زمن حقيقي.
7. **`qsize=10_000` و`lossy=False` لاشتراك الحفظ**: سجل التدقيق لا يفقد
   حدثاً؛ الضغط الراجع مقبول لأنه يعني أن القرص أبطأ من الناقل.
8. **`mission_id` يُربط قبل `connect`**: كي تحمل أحداث `CONNECTED` أول
   قياس مهمتها من البداية.
9. **`frames()` غير موجودة عمداً**: عقد `Frame` يخص مهمة الإدراك؛ إضافة
   نوع مؤقت كانت ستُدخل نوعاً غير مُتحقَّق في الـ HAL.
10. **لا `asyncio.sleep` في أي ملف جديد**: كل الانتظار عبر `Clock`،
    والاختبار يستخدم `queue.join()` فقط.

## ما لم يُنفَّذ في هذه المهمة (مقصود)

- `PlanCompiler` و`PlanValidator` و`ApprovalGate`: الخطة في الاختبار ثابتة
  يدوياً.
- `SafetySupervisor` و`CommandGate`: لا فيتو ولا اعتراض أوامر بعد.
- `MissionFSM` و`DroneFSM`: الحالة هنا enum داخلي في المحاكي، وليست آلة
  حالات مُتحقَّقة بجدول انتقالات.
- `CoveragePlanner` و`Allocator` و`IncidentManager`: درون واحد وخطة واحدة.
- الإدراك والكاميرا والغريق والرياح والأعطال (§7.8، §7.11).
- `Esp32UdpAdapter` و`MavlinkAdapter`: الـ HAL جاهز لهما لكن غير منفذين.
- `Reporter` و`API`: لا تقارير ولا واجهة بعد.
- الأدوات الاختيارية في الـ HAL (`velocity_body`, `release_payload`,
  `start_tow`, `kill`): تُرفع كـ `UnsupportedCapability` حتى تنفّذها
  منصة حقيقية.

---

# Task 2.1 — ملفات الإعدادات وسجل الأسطول

## الهدف

تحويل كل ما يخصّ «من يطير وماذا يستطيع فعلاً» من ثوابت مكتوبة في الكود إلى
ملفات إعدادات مُتحقَّق منها عند الإقلاع: أسطول، مناطق، سياج جغرافي، خط
ساحل، وإعدادات نظام مطابقة لـ §2.1. أي تناقض في القدرات (مثل طوق سحب بلا
إسقاط حمولة، أو ESP32 يدّعي GPS) يجب أن يوقف النظام برسالة واضحة قبل أي
طيران.

## ما تم بناؤه

### 1. `config/system_settings.yaml`

مطابق لـ §2.1: `profile`, `autonomy_level`, `bus`, `clock`, `llm`,
`perception`, `safety`, `storage`. هذا الملف هو مفتاح شرط القبول D5: تبديل
`sim_lite → sim_full → hil_indoor → field` لا يحتاج تغيير كود.

### 2. `config/fleet_registry.yaml`

| الوحدة | الدور | المحوّل | القدرات |
|---|---|---|---|
| `SCOUT_01` | `ROLE_SCOUT` | `sim_lite` | بروفايل `sim_scout_v1` |
| `SCOUT_02` | `ROLE_SCOUT` | `sim_lite` | بروفايل `sim_scout_v1` |
| `RESCUE_01` | `ROLE_RESCUE` | `sim_lite` | بروفايل `sim_rescue_v1` |
| `ESP32_01` | `ROLE_SCOUT_INDOOR` | `esp32_udp` | inline، صادقة، بلا GPS |

`ESP32_01` يعلن صراحة: `position_source: none`, `has_gps: false`,
`has_baro: false`, `has_tof: false`, `has_optical_flow: false`,
`has_imu: true` (MPU6050)، ودعم
`attitude_target / kill / rtl_descend / telemetry_attitude / mjpeg_video`
فقط. لا `takeoff` ولا `goto_local` لأنه لا يملك تغذية موضع.

### 3. `config/capabilities/*.yaml`

أربعة بروفايلات جاهزة كما يطلب §7.4: `sim_scout_v1`, `sim_rescue_v1`,
`esp32_indoor_v1`, `px4_x500_v1`. كل بروفايل يحتوي `EnergySpec` كاملاً
(قيم ابتدائية تُستبدل بالقياس في TB.1/TB.3).

### 4. `config/zones.yaml` و `config/geofence.yaml` و `config/shoreline.yaml`

- `EAST_COAST_A` مضلع ENU (600×400 م) و`HARBOR_NORTH` كمنطقة ثانية.
- السياج: مضلع مغلق `[-50..950] × [-50..450]`، `max_alt_m: 120`،
  و`max_distance_from_home_m: 900`.
- خط الساحل: polyline + ثلاث نقاط وصول، إحداها `access: false` (جرف
  صخري) لاختبار أن النظام لا يرسل فريقاً إلى نقطة غير صالحة.

### 5. `config/cam_*.yaml`

مصفوفة `K` وتشويه صفري لكل كاميرا (قيم مؤقتة حتى المعايرة الفعلية).

### 6. `src/aegis/core/yaml_io.py`

| العنصر | الوظيفة |
|---|---|
| `YamlConfigError` | خطأ إعداد موحّد (ملف مفقود أو ليس mapping) |
| `read_yaml_mapping(path)` | يقرأ YAML بأمان ويضمن أن الجذر mapping |

### 7. `src/aegis/core/world_config.py`

| العنصر | الوظيفة |
|---|---|
| `ZoneDef` | منطقة باسم ومضلع ENU (≥3 رؤوس مختلفة) |
| `ZonesConfig.get` | البحث بالاسم — ما يسمح للـ LLM بتسمية منطقة فقط |
| `GeofenceConfig` | حدود أفقية + نطاق ارتفاع + مسافة من home |
| `GeofenceConfig.contains_horizontal/contains_3d` | اختبار الاحتواء |
| `AccessPoint` / `ShorelineConfig` | نقاط الإنقاذ البرية و`access` |
| `ShorelineConfig.accessible_points` | النقاط الصالحة فقط |
| `ShorelineConfig.nearest_accessible` | أقرب نقطة صالحة لموقع |
| `point_in_polygon` | ray-casting على مستوى ENU |
| `load_zones/load_geofence/load_shoreline/load_world_config` | تحميل مُتحقَّق |

### 8. `src/aegis/core/fleet_registry.py`

| العنصر | الوظيفة |
|---|---|
| `FleetConfigError` | خطأ سجل أسطول برسالة تحمل اسم الوحدة |
| `Endpoint` | `ip/port/video` لمنصة حقيقية |
| `FleetEntry` | وحدة واحدة + تحقق `_validate_entry` |
| `FleetEntry._validate_entry` | يرفض: ESP32 بلا endpoint، endpoint على محاكي، إنقاذ بلا إسقاط، `position_source=none` مع `goto_local/takeoff`، ارتفاع home سالب |
| `Fleet` | مجموعة ثابتة مرتّبة أبجدياً |
| `Fleet.find(role=..., requires=[...])` | يطابق الدور + كل المتطلبات (flags أو `supports`) |
| `_satisfies` | تفسير المتطلب: bool / كائن / اسم في `supports` |
| `_load_profile` | يحلّ `{profile: name}` من `config/capabilities/` ويرفض أي مسار |
| `load_fleet_registry` | التحميل والتحقق الكامل |

## لماذا صُمم بهذه الطريقة

- **الفشل عند الإقلاع لا في الجو:** كل تحقق في `Pydantic` (`extra="forbid"`)
  أو في `model_validator`، فيتحول خطأ إعداد إلى استثناء واضح قبل الطيران.
- **البروفايلات بدل التكرار:** `capabilities: {profile: sim_scout_v1}` يمنع
  اختلاف نسختين من نفس القدرات بين وحدتين.
- **`Fleet` مرتّبة أبجدياً:** قرارات التخصيص لاحقاً يجب أن تكون قابلة
  للإعادة؛ dict عشوائي الترتيب يكسر ذلك.
- **`find` تفهم الأعلام و`supports` معاً:** الطلب الشائع
  (`requires=['goto_local', 'has_tow_hook']`) يبقى تعبيراً واحداً.
- **رفض `position_source=none` مع `goto_local`:** محاكاة «طيران إلى نقطة»
  بلا تغذية موضع كذب صريح على الطبقات الأعلى.
- **`access: false` محفوظة:** حذف النقطة كان سيخفي معلومة تشغيلية (جرف،
  كثبان محمية) يحتاجها القائد.

## العلاقة بباقي الطبقات

- **L4/L5:** `PlanCompiler` سيقرأ `ZonesConfig` و`GeofenceConfig`، ويستعمل
  `Fleet.find` لتخصيص الوحدات — لا إحداثيات من الـ LLM.
- **L2:** `EventStore` و`MissionRunner` لا يتغيران؛ الإعدادات تُقرأ مرة عند
  الإقلاع.
- **L1:** `FleetEntry.capabilities` هو نفس عقد `Capabilities` الذي يعلنه
  المحوّل، لذا أي اختلاف بينهما يظهر فوراً.
- **الأمان:** `GeofenceConfig` هو نفسه الذي سيستهلكه `GeofenceRule` (S-01)،
  فلا يوجد مصدران للحقيقة.

## الاختبارات — `tests/test_fleet_registry.py` (22 اختباراً)

- تحميل السجل الحقيقي: الأربع وحدات، الأدوار، الـ endpoint، ترتيب أبجدي.
- صدق ESP32: كل الأعلام `false` عدا IMU، ولا `takeoff/goto_local`.
- حلّ البروفايلات من القرص (كاميرا، حمولة، طوق، سرعات).
- `find` بالدور، بالمتطلبات، بالكاميرا، وبتركيب مستحيل (نتيجة فارغة).
- ثبات ترتيب النتائج بين نداءين.
- رفض محقون لكل حالة: طوق بلا إسقاط، ESP32 يدّعي GPS، إنقاذ بلا إسقاط،
  ESP32 بلا endpoint، endpoint على محاكي، ارتفاع home سالب، `none` مع
  `goto_local`، غياب `capabilities`، بروفايل مجهول، محاولة path traversal،
  ملف مفقود، سجل فارغ.
- ملفات العالم: تحميل ثلاثتها معاً، نقاط الوصول الصالحة فقط وأقربها،
  `point_in_polygon`، ورفض نطاق ارتفاع مقلوب ومضلع منحلّ.

## التحقق النهائي (مع Task 2.3)

| الأمر | النتيجة |
|---|---|
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 34 ملفاً بلا أخطاء (strict) |
| `uv run pytest` | ✅ 141 اختباراً ناجحاً |

أُضيفت `types-PyYAML` إلى `dependency-groups.dev` كي يبقى `mypy --strict`
قادراً على فحص `yaml`.

## ما لم يُنفَّذ (مقصود)

- `PlanCompiler` / `PlanValidator`: يستهلكان هذه الملفات في Task 3.
- تحميل `system_settings.yaml` في كائن إعدادات واحد: حُمّلت منه حدود الأمان
  فقط (`SafetyLimits.from_settings`)، وباقي الأقسام تُستهلك في مهامها.
- كاميرا المحاكي والإدراك: `camera` في البروفايلات بيانات تخطيط فقط.

---

# Task 2.3 — مشرف الأمان وبوابة الأوامر

## الهدف

عملية `asyncio` مستقلة بتردد 5 Hz، لا تعتمد على حياة المنسّق، تملك بوابة
`CommandGate.check(cmd, drone_state) → Allow | Veto(reason)` تمر عبرها كل
أوامر الطيران، وتنفّذ القواعد S-01…S-12 من §5.6. الأولوية: الأمان ← القائد
← المنسّق.

## ما تم بناؤه — `src/aegis/core/safety_supervisor.py`

| العنصر | الوظيفة |
|---|---|
| `SafetyResponse` | `HOLD / RTL / LAND / KILL` |
| `SafetyAction` | تدخّل واحد يُنشر كـ `SAFETY_ACTION` (rule, drone_id, action, reason, ts_mono) |
| `FlightCommand` | أمر مرشح: هوية، عمر/TTL، هدف ENU، ارتفاع، سرعة، رمز موافقة، حداثة تأكيد الهدف وsigma |
| `DroneSnapshot` | رؤية المشرف لوحدة: الدور، القدرات، الموضع، home، البطارية، آخر heartbeat، الحالة |
| `WorldView` | لقطة ثابتة: الزمن، السياج، الوحدات، الطقس، نبض المنسّق |
| `WeatherView` | رياح/رؤية |
| `Allow` / `Veto` | نتيجة البوابة (Veto يحمل rule/reason/command_id/drone_id) |
| `Rule` | قاعدة أساسية: `check_command` (فيتو) و`evaluate` (تدخّل دوري) |
| `CommandGate.check` | يمرّر الأمر على القواعد بالترتيب ويعيد أول فيتو |
| `ApprovalTokenService` | إصدار/تحقق رموز HMAC-SHA256 |
| `SafetyLimits` | كل العتبات + `from_settings()` من `system_settings.yaml` |
| `SafetySupervisor` | الحالة، القواعد، البوابة، حلقة 5 Hz، نشر الأحداث |
| `SafetySupervisor.start/stop/tick/evaluate` | دورة الحياة والتقييم |
| `SafetySupervisor.heartbeat()` | نبض المنسّق (يُسلّح S-12) |
| `SafetySupervisor.record_veto/drain_vetoes` | تسجيل الفيتوات ونشرها |

### القواعد المنفَّذة

| القاعدة | التنفيذ | أين تعمل |
|---|---|---|
| S-01 | هدف خارج المضلع أو فوق `max_alt_m` أو تحت `min_alt_m` ← فيتو؛ خرق فعلي ← HOLD ثم RTL بعد `geofence_hold_s` | بوابة + تقييم |
| S-02 | عتبة RTL = max(العتبة، طاقة العودة×1.2 + احتياطي) من `EnergySpec`؛ `B ≤ crit` ← LAND | بوابة + تقييم |
| S-03 | صمت > `link_hold_s` ← HOLD؛ > `link_rtl_s` ← RTL، وللدرون الداخلي LAND | بوابة + تقييم |
| S-04 | أمر أقدم من `ttl_s` أو بتاريخ مستقبلي ← فيتو | بوابة |
| S-05 | هدف أقرب من الحد الأفقي والرأسي معاً من درون آخر ← فيتو؛ تعارض فعلي ← HOLD للأقل أولوية | بوابة + تقييم |
| S-06 | `release_payload/start_tow` بلا رمز صالح ← فيتو (الرمز مربوط بالأمر/الوحدة/الفعل/المهمة + TTL 60s) | بوابة |
| S-07 | سرعة > `max_speed_ms` أو ≤ 0 ← فيتو | بوابة |
| S-08 | إسقاط بلا تأكيد، أو أقدم من 5s، أو `sigma_m` > 3 ← فيتو | بوابة |
| S-09 | رياح/رؤية خارج الحد ← منع takeoff/goto/tow؛ وHOLD لوحدة TOWING | بوابة + تقييم |
| S-10 | فعل غير معلن في `supports` أو حمولة/طوق غير مركّب أو فعل مجهول ← فيتو | بوابة |
| S-11 | `kill` يُسمح دائماً ويتجاوز كل القواعد (Allow برقم S-11) | بوابة |
| S-12 | نبض منسّق قديم > `watchdog_timeout_s` ← فيتو لكل غير الطوارئ، وRTL/LAND للأسطول | بوابة + تقييم |

### رمز الموافقة (S-06)

`base64url(payload) + "." + base64url(HMAC-SHA256(payload))`، والحمولة JSON
مرتّب المفاتيح: `action, command_id, drone_id, expires_mono, mission_id`.
التحقق يرفض: صيغة تالفة، توقيعاً مغشوشاً، انتهاء الصلاحية، أو ارتباطاً
بأمر/وحدة/فعل/مهمة أخرى. هذا يمنع إعادة استخدام رمز إسقاط واحد لأمر ثانٍ.

## لماذا صُمم بهذه الطريقة

- **قواعد ككائنات:** كل قاعدة تعرف حالتها (آخر تدخّل، بداية الخرق)، وهذا
  يمنع نشر نفس `SAFETY_ACTION` كل 200 ms.
- **`WorldView` ثابتة:** القواعد دوال نقية على لقطة، فيمكن اختبارها بلا
  ساعة أو ناقل، وإعادة تشغيل سيناريو فشل بنفس النتيجة.
- **ترتيب البوابة مقصود:** TTL أولاً (أرخص وأمني)، ثم الموافقة (فعل خطير)،
  ثم القدرات، ثم الفيزياء. أي فيتو لاحق لا يكلّف شيئاً.
- **`kill` خارج القواعد:** S-11 يتجاوز كل شيء حتى لو كان المنسّق ميتاً أو
  الأمر منتهي الصلاحية؛ وضعه داخل `CommandGate` قبل أي قاعدة يضمن ذلك.
- **الحلقة مستقلة:** `_loop` لا يقرأ من المنسّق؛ حالة الوحدات تُدفع إليه.
  توقف المنسّق يجعل S-12 يتحرك من تلقاء نفسه.
- **`heartbeat()` صريح:** S-12 يُسلَّح فقط بعد أول نبضة. قبلها لا دليل على
  المنسّق، ومنع كل أمر أثناء الإقلاع كان سيجعل النظام غير قابل للتشغيل.
- **فيتو مسجَّل ثم منشور:** `check` متزامن (كي يُستدعى من أي طبقة)، والنشر
  يتم في `tick()` كي لا يتحول الفيتو إلى عملية I/O في مسار الأمر.

## العلاقة بباقي الطبقات

- **L1:** كل أمر HAL يجب أن يمر عبر `gate.check` قبل الوصول للمحوّل.
- **L4:** `MissionRunner` سيمرر أوامره عبر البوابة في Task 2.2، ويستدعي
  `heartbeat()` دورياً.
- **L2:** التدخلات والفيتوات تُنشر على `EventBus` (`SAFETY_ACTION`,
  `SAFETY_VETO`) وتُحفظ في `EventStore`، فتظهر في التقرير النهائي.
- **L5:** `ApprovalGate` (Task 3) سيستعمل نفس `ApprovalTokenService` بدل
  تعريف صيغة ثانية للرمز.
- **الإعدادات:** `SafetyLimits.from_settings()` يقرأ قسم `safety` من
  `system_settings.yaml`، فلا عتبات مكتوبة في الكود.

## الاختبارات — `tests/test_safety_supervisor.py` (43 اختباراً)

لكل قاعدة سيناريو فشل محقون واحد على الأقل، وأغلبها يمر عبر البوابة
الكاملة (بنفس ترتيب المشرف) لا عبر القاعدة منفردة:

- **S-01:** هدف خارج السياج، هدف فوق السقف، takeoff فوق السقف، هدف داخلي
  مسموح، وخرق فعلي HOLD ثم RTL ثم مسح الحالة بعد العودة.
- **S-02:** 24% ← RTL و5% ← LAND، زوال الإنذار بعد الشحن، فيتو takeoff عند
  20%، وعتبة أعلى لدرون بعيد عبر `EnergySpec`.
- **S-03:** HOLD عند 3s، RTL عند 11s، LAND للدرون الداخلي، وفيتو الأوامر.
- **S-04:** أمر منتهٍ، أمر بتاريخ مستقبلي، وأمر طازج مسموح.
- **S-05:** هدف قريب أفقياً ورأسياً، فصل رأسي كافٍ، وHOLD للأقل أولوية فقط
  مع عدم تكراره.
- **S-06:** بلا رمز، رمز صالح يسمح، رمز مربوط بأمر آخر، رمز منتهٍ، ورمز
  مغشوش.
- **S-07:** سرعة فوق الحد، سرعة صفر، وسرعة داخل الحد.
- **S-08:** تأكيد قديم، `sigma` كبير، وبلا تأكيد.
- **S-09:** رياح عالية تمنع takeoff، رؤية منخفضة تمنع transit، وHOLD لوحدة
  TOWING مع زواله.
- **S-10:** أمر غير معلن (ESP32 وgoto)، إسقاط على وحدة بلا حمولة، فعل مجهول،
  وقبول `set_attitude_target` للدرون الداخلي.
- **S-11:** kill مسموح مع كل المخالفات مجتمعة (سياج، بطارية، رابط، watchdog،
  TTL).
- **S-12:** فيتو بعد صمت المنسّق، معطّل قبل أول نبضة، وRTL/LAND للأسطول.
- **العتبات:** `SafetyLimits.from_settings()` تقرأ 5 Hz و2s و10s و20%.
- **الحلقة:** مشرف حقيقي على `SimClock` ينشر `SAFETY_ACTION` (RTL+LAND) عند
  أول دورة، وفيتو البوابة يصل كـ `SAFETY_VETO` مع `command_id`/`drone_id`.

## التحقق النهائي

| الأمر | النتيجة |
|---|---|
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 34 ملفاً بلا أخطاء (strict) |
| `uv run pytest` | ✅ 141 اختباراً ناجحاً (76 سابقة + 65 جديدة) |

## ما لم يُنفَّذ (مقصود)

- دمج البوابة داخل `MissionRunner`: يخص Task 2.2 (آلات الحالة والمنسّق).
- `ApprovalGate` (واجهة الموافقة البشرية): Task 3؛ الخدمة والتحقق جاهزان.
- `DroneFSM`: جدول §5.3 الكامل؛ مشرف الأمان يعمل على `DroneSnapshot` فقط.
- كاميرا/إدراك/طقس حقيقي: S-09 يعمل عند تزويد `WeatherView` فقط.

---

# Task 2.4 — محاكي Sim-Lite الموسّع وعقد HAL

## الهدف

تحويل Sim-Lite من «نقطة كتلة بسيطة» إلى عالم اختبار حقيقي للطبقات العليا:
فيزياء ENU بتأخر وتسارع محدود، بطارية محسوبة من `EnergyModel` لا من نسبة
ثابتة، غريق ينجرف ويتحوّل بين حالات واقعية، سحب يُبطئ الدرون ويزيد مقاومته،
ومحقن أعطال مجدول (فقد اتصال، تسريب بطارية، رياح مفاجئة، فقدان إطارات).
وبالتوازي، تثبيت **عقد HAL الموحّد** باختبارات تفرض أمانة القدرات، وزمن
`Ack`، واتجاه محور الارتفاع `U`، وسلوك `failsafe` المحلي عند صمت المنسّق.
وأخيراً إثبات أن `EventStore.replay()` يعيد إنتاج نفس حالة `MissionFSM`
وتاريخها بالضبط.

## ما تم بناؤه

### 1. `src/aegis/planning/energy.py` — نموذج الطاقة (§6.1)

| العنصر | الوظيفة |
|---|---|
| `GRAVITY` / `AIR_DENSITY` | ثوابت فيزيائية (`9.80665`, `1.225`) |
| `EnergyModel` | كائن ثابت (frozen dataclass) يحمل `EnergySpec` + مساحة المراوح وكفاءتها |
| `capacity_wh` | السعة القابلة للاستخدام بعد تدهور الحالة `e_cap_wh × soh` |
| `mass_kg` | الكتلة الكلية = فارغة + حمولة |
| `available_wh(battery_pct, reserve_pct)` | الطاقة فوق الاحتياطي فقط |
| `hover_power_estimate_w(mass)` | تقدير نظرية الزخم `(m·g)^1.5 / (sqrt(2ρA)·η)` — **قيمة ابتدائية فقط** |
| `cruise_power_estimate_w` | `k_c · P_hover` |
| `power_w(speed, extra_drag_n)` | تداخل خطي بين `p_hover_w` و`p_cruise_w` عند سرعة القياس، مضافاً إليه `F·v/eta_prop` عند السحب |
| `drain_pct(dt, speed, drag)` | نسبة البطارية المستهلكة في خطوة زمنية |
| `endurance_s` | الثواني المتبقية فوق الاحتياطي عند سرعة/سحب محددين |
| `return_energy_wh(distance)` | طاقة العودة إلى home |

القيم «الموثوقة» هي `p_hover_w` و`p_cruise_w` و`v_cruise_ms` القادمة من
`EnergySpec` (قياس فعلي لاحقاً). معادلة الزخم موجودة للتحقق الأولي فقط، ولا
تستبدل قياساً.

### 2. `src/aegis/adapters/faults.py` — محقن الأعطال

| العنصر | الوظيفة |
|---|---|
| `FaultKind` | `LINK_LOSS` / `BATTERY_LEAK` / `GUST` / `FRAME_LOSS` |
| `Fault` | نافذة عطل مجدولة: `start_s`, `duration_s` (أو دائم), `magnitude`, `direction_deg` مع تحقق كامل |
| `Fault.active_at(now_s)` | هل اللحظة داخل النافذة؟ (النهاية حصرية) |
| `FaultInjector` | يفرز الأعطال ترتيبياً ويجيب عن استفسارات «الآن» |
| `active(kind, now)` | أقوى عطل نشط من النوع (المقدار الأكبر، ثم الأقدم) |
| `is_active` / `link_available` / `frames_available` | استعلامات جاهزة |
| `battery_leak_pct_s(now)` | مجموع تسريبات البطارية النشطة (%/ث) |
| `wind_enu(now)` | مجموع متجهات الرياح النشطة في ENU |

الأعطال **بيانات مجدولة** لا مؤقتات: كل نافذة تُقيَّم مقابل ساعة المحاكي، لذا
نفس الجدول يعطي نفس الفشل في نفس الثانية الافتراضية.

### 3. `src/aegis/adapters/sim_world.py` — الغريق المنجرف

| العنصر | الوظيفة |
|---|---|
| `VictimState` | `SWIMMING` / `STRUGGLING` / `HOLDING_FLOTATION` |
| `DriftingVictim` | موضع ENU أفقي، تيار، مشي عشوائي، تحمّل، نصف قطر العوّامة |
| `drift_scale` | 1.0 عادةً، و0.5 عند الإمساك بالعوّامة (مرساة بحرية) |
| `step(dt)` | انجراف = تيار×مقياس + مشي عشوائي؛ استنزاف التحمّل ثم الانتقال إلى `SWIMMING` |
| `flotation_probability(d)` | احتمال خطي يتناقص مع المسافة ويصل صفراً عند نصف القطر |
| `drop_flotation(d)` | محاولة إعطاء العوّامة؛ تنجح حسب الاحتمال وتثبّت الحالة |
| `_rng` | `random.Random(seed)` لكل غريق → حتمية عبر التشغيلات |

المشي العشوائي يستخدم `gauss(0, sigma)·sqrt(dt)`، وهو سلوك Brownian مبسّط
يحافظ على قابلية إعادة الإنتاج.

### 4. `src/aegis/adapters/sim_lite.py` — الدرون والفيزياء

**الفيزياء (نقطة كتلة ENU):**

- `MOTION_STEP_S = 0.05` (20 Hz) داخل مهمة خلفية `_physics_loop`، فيستمر
  الطيران واستهلاك البطارية بين الأوامر.
- `VELOCITY_LAG_S = 0.4`: `dv/dt = (v_desired − v)/τ` (تأخر مرتبة أولى).
- `MAX_ACCEL_MS2 = 4.0`: تقييد مقدار التسارع.
- `APPROACH_TAU_S = 0.8`: `v_desired = min(v_max, distance/τ)` لملف فرملة.
- `POSITION_TOLERANCE_M = 0.02`: Snap عند الوصول لمنع التجاوز.
- `_integrate`: lag → تقييد تسارع → تقييد سرعة → إضافة الرياح إلى خطوة
  الأرض → تكامل الموضع → استنزاف البطارية.
- `FlightMode`: `IDLE` / `POSITION` / `FREEFALL` (الأخير لـ `kill`).

**البطارية:** `_drain_battery` يستدعي
`EnergyModel.drain_pct(speed, extra_drag_n)` ويضيف تسريب الأعطال
`battery_leak_pct_s`. لا توجد نسبة ثابتة في الكود.

**السحب (TOWING):**

- `TOW_DRAG_COEFF = 1.3` لمقاومة معايرة `F = c·v²` (ثابت معايرة لا قانون
  فيزيائي مفترض).
- `TOW_THRUST_MARGIN = 0.7`: لا يُستخدم أكثر من 70% من الدفع الأقصى.
- `tow_speed_cap_ms = sqrt(0.7·T_max/c)`، و`_effective_max_speed` تخفض الحد
  أثناء السحب.
- `start_tow` يتطلب `release_payload` أولاً (أمان التسلسل)، و`stop_tow`
  يعيد الحد الطبيعي.

**الأوامر:** `arm`, `takeoff`, `goto_local`, `rtl`, `land`, `kill`، ولنسخة
الإنقاذ `release_payload`, `start_tow`, `stop_tow`. كل أمر يبدأ بـ
`_require` فيرفع `UnsupportedCapability` إن لم يكن معلناً، ثم يفحص فقد
الاتصال (`_link_lost_ack` → `TIMEOUT`)، ثم يبني `Ack` من الساعة المحقونة.

**Failsafe محلي (S-12):** مهمة `_failsafe_loop` كل `0.2 s`؛ إذا مرّ
`FAILSAFE_TIMEOUT_S = 5.0` دون أمر أو `heartbeat()` والطائرة مسلّحة/في الجو،
تُنشر `SAFETY_ACTION` (rule=`S-12`) ويُنفَّذ `RTL`، أو `LAND` إذا كانت
`position_source = none`. تُعلَّق المراقبة أثناء وجود أمر قيد التنفيذ
(`_command_in_flight`) ويُجدَّد الاتصال عند بداية كل أمر وبعد كل حركة مكتملة.

**التليمتري:** كل `0.2 s` (5 Hz) بموعد محسوب من العينة السابقة (بلا انحراف
تراكمي)، ويُتخطى الإرسال أثناء فقد الاتصال. `link_rssi` = `-45` سليم،
`-120` مفقود.

**القدرات الصادقة:** `default_sim_capabilities(rescue=False)` تعلن
`{arm, takeoff, goto_local, rtl, land, kill}` فقط، و`rescue=True` تضيف
الإسقاط والسحب مع `EnergySpec` أثقل. `frames_available` خاصية منفصلة (لا
`frames()` في HAL بعد).

### 5. `src/aegis/core/state_machine.py` — `MissionFSM`

| العنصر | الوظيفة |
|---|---|
| `MissionState` | حالات §5.4 + مسارات الخروج |
| `MissionEvent` | أحداث الانتقال (`VALIDATE`, `APPROVE`, `START`, `COMPLETE`, `FAIL`, …) |
| `MissionTransition` | انتقال مسجّل: الحدث + من/إلى + `ts_mono` |
| `TRANSITIONS` | جدول `(state, event) → state` — مصدر الحقيقة الوحيد |
| `InvalidTransitionError` | خطأ انتقال غير قانوني (سُمّي `...Error` وفق `N818`) |
| `MissionFSM.fire` | تطبيق حدث أو رفع الخطأ |
| `MissionFSM.apply` | تقليل حدث `Envelope` واحد (يتجاهل مهمة أخرى) |
| `MissionFSM.handle` | محوّل async للاشتراك في الناقل |
| `MissionFSM.advance_to` | يمشي المسار القانوني `DRAFT→VALIDATING→AWAITING_APPROVAL→APPROVED→RUNNING` ويسجّل كل خطوة |
| `MissionFSM.from_events` | إعادة بناء FSM من حدث مخزّن |

`COMPLETED` من المنسّق تُفسَّر كـ `COMPLETING` (العمل انتهى، والتقرير لاحقاً).
هذا FSM أدنى وكافٍ لاختبار الإعادة؛ `DroneFSM` الكامل يبقى Task 2.2.

### 6. التصدير والإعدادات

- `src/aegis/adapters/__init__.py`: تصدير `Fault*`, `DriftingVictim`,
  `VictimState`, `SimLiteAdapter`, `SimDroneState`, `default_sim_capabilities`,
  `rescue_sim_capabilities`, `FAILSAFE_TIMEOUT_S`, `MOTION_STEP_S`.
- `src/aegis/planning/__init__.py`: تصدير `EnergyModel`, `GRAVITY`,
  `AIR_DENSITY`.
- `src/aegis/core/__init__.py`: تصدير `MissionFSM`, `MissionState`,
  `MissionEvent`, `MissionTransition`, `TRANSITIONS`,
  `InvalidTransitionError`.
- `config/capabilities/sim_scout_v1.yaml` و`sim_rescue_v1.yaml`: أُضيف `arm`
  وأُزيل `velocity_body` ليطابق ما يعلنه المحوّل فعلاً (لا قدرة معلنة بلا
  تنفيذ، ولا تنفيذ بلا إعلان).

## لماذا صُمم بهذه الطريقة

- **الحتمية أولاً:** كل قرار زمني عبر `Clock`، والأعطال نوافذ بيانات،
  والمشي العشوائي ببذرة ثابتة. نفس السيناريو = نفس السجل.
- **الطاقة من القياس لا من التخمين:** `EnergyModel` يقرأ `EnergySpec`؛
  معادلة الزخم للتحقق الأولي فقط كما يفرض §6.1.
- **السحب بمعامل معايرة:** `F = 1.3·v²` وهامش دفع 0.7 يعطيان سقف سرعة
  مشتقاً (`sqrt(0.7·T_max/c)`) بدل رقم مكتوب يدوياً.
- **الأمان مستقل:** `_failsafe_loop` لا يقرأ من المنسّق؛ صمته وحده يحرّك
  S-12، والمراقبة تُعلَّق فقط أثناء أمر فعلي قيد التنفيذ.
- **الأمانة في القدرات:** `_require` هو الحارس الوحيد؛ الدوال الاختيارية
  غير المعلنة ترفع `UnsupportedCapability`، والدوال المعلنة فقط تُنفَّذ.
- **FSM كجدول:** `TRANSITIONS` بيانات لا شروط `if`، فالإعادة والمقارنة
  بين تشغيل حي وإعادة تشغيل ممكنة بايت-ببايت.
- **`COMPLETED` ≠ `CLOSED`:** العمل ينتهي عند `COMPLETING`؛ الإغلاق والتقرير
  قرارات لاحقة، فلا يُخلط بين «تم» و«أُغلق».

## العلاقة بباقي الطبقات

- **L1 (HAL):** `SimLiteAdapter` يطبّق العقد نفسه الذي ستطبّقه منصات
  ESP32/MAVLink؛ اختبارات `test_hal_contract.py` تحمي هذا العقد.
- **L2 (الناقل والتخزين):** كل حدث (`TELEMETRY`, `DRONE_STATE_CHANGED`,
  `SAFETY_ACTION`) يُنشر على `EventBus` ويُحفظ في `EventStore`، والإعادة
  تعيد بناء `MissionFSM`.
- **L3 (الأمان):** `FaultInjector` يغذّي سيناريوهات S-02/S-03/S-09/S-12؛
  و`SAFETY_ACTION` المحلي يستخدم نفس شكل حمولة `SafetySupervisor`.
- **L4 (التخطيط):** `EnergyModel` سيستهلكه `PlanCompiler`/`PlanValidator`
  لحساب مدى المهمة وعتبات البطارية؛ `EnergySpec` يبقى مصدر الحقيقة.
- **L5 (المعرفة):** لا توجد إحداثيات من الـ LLM؛ الغريق والمناطق بيانات
  محاكاة، والقرار يبقى في الطبقات الحتمية.

## الاختبارات

### `tests/test_hal_contract.py` (11 اختباراً)

- أمانة القدرات: المجموعة المعلنة للاستطلاع والإنقاذ، وأن كل أمر معلن
  مُنفَّذ فعلاً (introspection على `BaseDroneAdapter`).
- كل دالة غير مدعومة (`set_velocity_body`, `set_attitude_target`,
  `release_payload`, `start_tow`, `stop_tow` في نسخة الاستطلاع) ترفع
  `UnsupportedCapability`.
- زمن `Ack`: `ts_mono` من الساعة المحقونة (0.0 ثم 0.5)، و`command_id`
  يُعاد كما هو، والأمر المرفوض يُؤكَّد أيضاً.
- `takeoff`: الارتفاع يزيد على `+U` فقط، والموضع الأفقي يبقى صفراً،
  والذروة 12 م، والحالة `HOVER`.
- `failsafe`: بعد صمت أطول من `FAILSAFE_TIMEOUT_S` تُنشر
  `SAFETY_ACTION` واحدة (S-12, RTL) وتغادر الطائرة `HOVER`؛ والنبضات
  الدورية تمنعه، ثم يتوقف النبض فيعمل.
- التليمتري 5 Hz: 10 عينات في 2.1 ث، بفواصل 0.2 ث.

### `tests/test_sim_world.py` (31 اختباراً)

- `EnergyModel`: السعة/الاحتياطي، منحنى القدرة، تكلفة السحب، استهلاك
  متناسب مع الزمن والسرعة، التحمل، طاقة العودة، ورفض المدخلات الفاسدة.
- `DriftingVictim`: الانجراف مع التيار، استنزاف التحمل → `SWIMMING`،
  تنصيف الانجراف مع العوّامة، احتمال خطي بالمسافة، النجاح داخل النصف قطر،
  الفشل خارجه، حتمية البذرة، والتحقق من المدخلات.
- `FaultInjector`: نافذة فقد الاتصال، نافذة فقد الإطارات، جمع التسريبات
  المتداخلة، جمع متجهات الرياح في ENU، اختيار الأقوى، ورفض الأعطال الفاسدة.
- `SimLiteAdapter`: سقف سرعة السحب من هامش الدفع، منع السحب قبل الإسقاط،
  إضافة السحب وخفض الحد ثم استرجاعه، إسقاط الحمولة مرة واحدة، استنزاف
  البطارية مطابقاً لـ `EnergyModel`، تسريب البطارية يزيد الاستنزاف 1%/ث،
  فقد الاتصال يرفض الأوامر ويصفّر RSSI ثم يتعافى، الرياح تدفع شرقاً 4 م
  في 2 ث، وفقد الإطارات يظهر عبر `frames_available`.

### `tests/test_replay_state.py` (3 اختبارات)

- تشغيل مهمة ناجحة مع `MissionFSM` حي مشترك في `*`، ثم إعادة تشغيل
  الأحداث المخزّنة على ناقل وساعة جديدين وFSM جديد، والتحقق من تطابق
  `state` و`history` بالكامل (بما فيه `ts_mono`).
- مهمة فاشلة (خطوة `ORBIT` خارج المنسّق) تنتهي `FAILED` وتُعاد بنفس
  الحالة والتاريخ.
- الإعادة تحافظ على ترتيب الأحداث وقيم `ts_mono` كما خُزّنت.

## التحقق النهائي

| الأمر | النتيجة |
|---|---|
| `uv run ruff check .` | ✅ All checks passed |
| `uv run mypy src/` | ✅ 38 ملفاً بلا أخطاء (strict) |
| `uv run pytest` | ✅ 186 اختباراً ناجحاً (141 سابقة + 45 جديدة) |

أُصلحت خلال البوابات: تسمية `InvalidTransitionError` (N818)، ترتيب
`__all__` (RUF022)، دمج فرعي `SIM114`، استبدال `×` في التعليقات (RUF002)،
إرجاع `float` صريح في `energy.py`، وإعادة هيكلة حلقتَي الفيزياء وFailsafe
لتفادي «عبارة غير قابلة للوصول» في `mypy`.

## ما لم يُنفَّذ / قيود معروفة (مقصود)

- **`DroneFSM` الكامل** (مصفوفة §5.3): يخص Task 2.2؛ الموجود هنا
  `MissionFSM` أدنى يكفي لإثبات الإعادة.
- **الكاميرا والإدراك:** لا يوجد `frames()` في HAL بعد؛ فقد الإطارات
  مكشوف كـ `frames_available` فقط لمن سيبني الإدراك لاحقاً.
- **الرياح المستمرة أثناء حركة موضعية:** وحدة التحكم لا تعوّض الرياح
  feed-forward، لذا قد تبقى الطائرة بإزاحة توازن ولا تصل. هذا سلوك واقعي
  يُفترض أن يمنعه S-09 (الطقس) قبل الإقلاع، ويُلتقط لاحقاً بمهلة حركة في
  المنسّق. لذلك تُجدول الرياح في الاختبارات بعد الإقلاع.
- **`PlanCompiler` / `PlanValidator` / `ApprovalGate`:** مهام لاحقة؛
  `MissionFSM` يسجّل المسار القانوني مؤقتاً حتى تُبنى البوابة.


---

# Phase 0 — A3-fix: توصيل `MissionRunner` بـ `FleetGateway` / `CommandGate` (إغلاق R-01)

**التاريخ:** 2026-11-27
**المرجع:** `AUDIT_R1.md` (ثغرة R-01) · `AEGIS_REMEDIATION_PLAN.md` (بند A3)

## ما الذي تم بناؤه

1. **`src/aegis/orchestration/fleet_gateway.py`:**
   - إضافة `FleetGateway.bind_mission(mission_id)` لربط `mission_id` بالبوابة وجميع الـ adapters المسجّلة دون إنشاء بوابة جديدة في كل مهمة.
2. **`src/aegis/orchestration/mission_runner.py`:**
   - تحديث `MissionRunner.__init__` ليقبل `gateway` اختيارياً أو يبني `FleetGateway` داخلياً مع تمرير `gate` و`world` و`snapshots` و`fleet`، وكشف الخاصية `MissionRunner.gateway`.
   - تمرير جميع أوامر `MissionRunner.run()` و`_dispatch()` (`connect`, `arm`, `takeoff`, `goto_local`, `rtl`, `land`) عبر `self._gateway.execute(...)` بدلاً من استدعاء `adapter` مباشرةً.
   - الحفاظ على فصل `source` الخاص بالبوابة (`FLEET_GATEWAY`) عن `source` المنسّق (`MISSION_RUNNER`) لمنع تصادم `Uuid7Factory` عند `ts_mono=0.0`.
3. **`src/aegis/core/event_store.py` و`tests/test_orchestration_e2e.py`:**
   - إزالة طباعات التصحيح المتبقية (`APPEND ...`, `UPSERT ...`) من `event_store.py`.
   - إصلاح طول السطر `E501` في `tests/test_orchestration_e2e.py:453`.
4. **`tests/test_mission_runner_gate.py` (اختباران جديدان):**
   - التحقق من استدعاء `CommandGate.check()` لكل أمر طيران في المسار الفردي (`takeoff`, `goto_local`, `rtl`, `land`).
   - التحقق من أن الفيتو (`CommandVetoedError`) يمنع استدعاء `adapter.goto_local` نهائياً (`call_count == 0`) ويسجّل `SAFETY_VETO` و`MISSION_STATE_CHANGED(FAILED)`.

## التحقق

- `uv run ruff check .` → ✅ All checks passed
- `uv run mypy src/` → ✅ Success: no issues found in 54 source files
- `uv run pytest tests/test_mission_runner_gate.py tests/test_walking_skeleton.py tests/test_replay_state.py` → ✅ 11 passed in 1.68s


---

# Phase 0 — A2: بناء `DroneFSM` الكامل ومصفوفة قبول الأوامر (§5.1–§5.3) + إصلاح R-03 و R-04

**التاريخ:** 2026-11-27
**المرجع:** `AEGIS_REMEDIATION_PLAN.md` (A2, R-03, R-04) · `AEGIS Swarm C2 — وثيقة الهندسة والتنفيذ.md` (§5.1–§5.3, §7.5)

## ما الذي تم بناؤه

1. **`src/aegis/core/drone_fsm.py`:**
   - تعريف `DroneState` (جميع الحالات الـ 21 في §5.1)، و`DroneEvent`، و`DroneContext`، و`DroneTransition`، و`DroneTransitionRecord`.
   - جدول انتقالات موجّه بالبيانات `TRANSITIONS: dict[tuple[DroneState, DroneEvent], DroneTransition]` مع حراس نقيين (`_guard_preflight`, `_guard_drop`, `_guard_tow`, `_guard_link_lost`, ...).
   - مصفوفة قبول الأوامر `can_accept(state, command, ctx) -> tuple[bool, str]` المطابقة للـ §5.3 (تشمل أولوية `kill` في كل الحالات، تقييد `FAULT` بـ `rtl/land/kill`، رفض `goto` في حالات الأرض، وفحص القدرات ورمز الموافقة).
   - `DroneFSM` مع `can()`, `fire()`, `can_accept()`, `apply()`, و`from_events()` لإعادة بناء الحالة من `EventStore`.
2. **`src/aegis/core/__init__.py`:** إعادة تصدير رموز `DroneFSM`.
3. **`scripts/gen_fsm_docs.py` و`docs/fsm_matrix.md`:** توليد آلي لجدول انتقالات `DroneFSM` و`MissionFSM` ومصفوفة قبول الأوامر.
4. **إغلاق R-03 و R-04:**
   - مواءمة `SimDroneState` في `src/aegis/adapters/sim_lite.py` مع الأسماء المعيارية (`HOVERING`, `TRANSIT`) وتحديث الاختبارات المتأثرة.
   - توحيد مصدر `FAILSAFE_TIMEOUT_S` في `SafetyLimits.failsafe_timeout_s` (`src/aegis/core/safety_supervisor.py`) وقراءته من هناك في `sim_lite.py`.
5. **`tests/test_drone_fsm.py` (7 اختبارات + Hypothesis `RuleBasedStateMachine`):**
   - التحقق من جميع الحالات الـ 21، مسارات `TOWING` والإجهاض، الحراس، مصفوفة `(state, command)` الكاملة، الإعادة من الأحداث، واختبار خصائص Hypothesis.

## التحقق

- `uv run python scripts/gen_fsm_docs.py` → ✅ `docs/fsm_matrix.md`
- `uv run ruff check .` → ✅ All checks passed
- `uv run mypy src/` → ✅ Success: no issues found in 55 source files
- `uv run pytest --ignore=tests/test_orchestration_e2e.py` → ✅ 332 passed in 5.05s


---

# Phase 0 — A4: عقود حمولات الأحداث (`contracts/payloads.py`)

**التاريخ:** 2026-11-27
**المرجع:** `AEGIS_REMEDIATION_PLAN.md` (بند A4)

## ما الذي تم بناؤه

1. **`src/aegis/contracts/payloads.py`:**
   - تعريف نموذج `Frozen` لكل `EventType` في الكتالوج المغلق (19 نوعاً)، بالإضافة إلى `NoPayload` وخريطة `PAYLOAD_MODELS: dict[EventType, type[Frozen]]`.
   - دالة `make_envelope(...)` للتحقق الصارم من الحمولة قبل بناء `Envelope` وإنتاجها بصيغة JSON متسقة (`exclude_none=True`, `by_alias=True`).
2. **`src/aegis/contracts/export.py` و`docs/schemas/*.schema.json`:**
   - إضافة جميع نماذج الحمولات إلى `CONTRACT_MODELS` وتحديث المخططات المصدّرة عبر `scripts/export_schemas.py`.
3. **ترحيل الناشرين الأساسيين:**
   - تحديث `_emit`/`_publish` في `FleetGateway`, `MissionRunner`, `SwarmMissionRunner`, `SimLiteAdapter`, و`SafetySupervisor` لاستخدام `make_envelope`.
4. **`tests/test_payloads.py` (4 اختبارات):**
   - التحقق من تغطية كل `EventType` في `PAYLOAD_MODELS`، قبول الحمولات الصحيحة، رفض الحقول الإضافية أو غير الصالحة، وصرامة `NoPayload`.

## التحقق

- `uv run python scripts/export_schemas.py` → ✅ 35 schema files
- `uv run ruff check .` → ✅ All checks passed
- `uv run mypy src/` → ✅ Success: no issues found in 56 source files
- `uv run pytest --ignore=tests/test_orchestration_e2e.py` → ✅ 336 passed in 4.66s

---

# تكامل ما بعد A4 — إصلاحات تشغيل وحتمية

**التاريخ:** 2026-11-27
**المرجع:** A5، بوابات الجودة، اختبار التعليق في A5 و`test_orchestration_e2e.py`

## ما تم بناؤه

1. **`src/aegis/app.py`:** إضافة استيرادات `asyncio` و`contextlib` الضرورية لمسار تنفيذ المهمة وإلغاء المهمة بأمان.
2. **`scripts/bench_bus.py`:** إزالة استدعاء `datetime.now` من خارج نواة الساعة؛ يعتمد اسم ملف القياس الآن على `SimClock.now_utc()` بدل الزمن الحائط.
3. **`src/aegis/contracts/payloads.py`:** إضافة حقل `reassignments` إلى حمولة `MISSION_STATE_CHANGED` حتى لا تُرفض أحداث إعادة التخصيص بعقد صارم.
4. **`src/aegis/core/event_bus.py`:** جعل تسرب تليمتري أمراً نوعياً عند امتلاء الطوابير بدلاً من حجب الناقل، مع إبقاء الأوامر والحوادث غير قابلة للإسقاط عند اشتراك غير lossy.
5. **`src/aegis/orchestration/mission_runner.py`:** توسيع طابور سجل Swarm runner إلى 100,000 حدث.

## لماذا صُمم بهذه الطريقة

- كل إسناد لحزمة غير مستوردة كان كسراً تجميعياً يجب إزالته قبل الإقلاع.
- القياس الحتمي لا يجوز أن يعتمد على تاريخ الحائط.
- حمولة حدث المهمة يجب أن تغطي حقول الناشر فعلياً، وليس حقولاً افتراضية فقط.
- تليمتري عالي المعدل مسموح له بخطر فقد الحزم، بينما أوامر السحب والإجهاض والحوادث لا يجوز إسقاطها بصمت.

## التحقق

- `uv run ruff check .` → ✅ All checks passed
- `uv run mypy src/` → ✅ Success: no issues found
- اختبارات الـMission runner gate → ✅ Passed
- اختبارات إعدادات الـprofiles الأولى → ✅ Passed
- `test_settings_and_cli.py` و`test_orchestration_e2e.py` → ⚠️ ما زالا يتوقفان في المسارات الشاملة؛ عُزل التعليق ولا يزال قيد التحقيق

## ما لم يُنفذ

- لم تُعلن بوابة G0 مكتملة بسبب التعليق المتبقي في الاختبارات الشاملة.
- لم تُنجز A6/A7 وما بعدها ضمن هذا التصحيح؛ لا توجد قياسات hardware أو قيم أداء مفبركة.

---

# Task 0.1 — إغلاق التعليق في Mission وrescue وCLI

**التاريخ:** 2026-11-27
**مرجع الخطة:** `docs/COMPLETION_PLAN_100.md` — المهمة 0.1

## ما تم بناؤه

1. إيقاف telemetry وphysics/failsafe tasks عند نهاية Mission عبر `disconnect`.
2. ربط DROP/TOW/RELEASE بالـ`command_id` نفسه الذي حصلت به الموافقة.
3. إعادة Scout إلى SCANNING قبل إغلاق الحادثة وإعادة Rescue إلى RTL.
4. إصلاح `cli.main` داخل حلقة asyncio موجودة.
5. تثبيت NumPy وcoverage وimport-linter/pre-commit للأدوات الموحدة.

## التحقق

- orchestration E2E: 5/5 نجح.
- pytest كامل: 348 نجح.
- ruff/mypy/import-linter: خضراء.
- benchmark: 18183.3 msg/s على الجهاز الحالي.
- coverage: 348 نجحا؛ الإجمالي 84.91%، المطلوب ≥85%.

## ما لم يُنفذ

- G0 لا يُعلن مكتملًا حتى رفع التغطية فوق الحد وإغلاق التغطيات الحرجة بنسبة 95%.

---

# Task F-Demo — خريطة عمليات ويب حية

**التاريخ:** 2026-11-28

## الهدف

إتاحة عرض بصري يعمل الآن للسيناريوهات والمحاكاة قبل ربط محاكي الطيران أو العتاد الحقيقي.

## ما تم بناؤه

1. `src/aegis/api/demo_server.py`: FastAPI demo engine و`/api/demo/state` و`/api/demo/scenarios` و`/api/demo/control`.
2. `src/aegis/api/demo.html`: خريطة ENU Canvas عربية RTL، أسطول، غرقى، شاطئ ونقاط الوصول.
3. أمر CLI: `aegis demo --host --port`.
4. `tests/test_demo_api.py`: اختبار الصفحة والقائمة والحالة وتغيّير السيناريو والتحكم المرفوض.

## لماذا صُمم بهذه الطريقة

- يعرض البيانات الفعلية من `SimWorld` و`fleet_registry` و`world_config`.
- لا يعتمد CDN أو مكتبة خريطة خارجية؛ يعمل داخل الشبكة المحلية بلا بناء frontend.
- لا يرسل أوامر طيران؛ هو عرض مشاهد ونقاط فقط.
- اللـLLM لم يُدمج هنا عمداً، لأن الإدخال النصي الآمن يدخل في Workstream E بعد اكتمال D5/G2.

## التحقق

- 16 اختبار demo/scenario نجح.
- ruff/mypy نجحا.
- الخادم تحقق من HTTP فعليًا على المنفذ 8000.
- `/api/demo/state` أعاد غريقًا ودرونات وseed وzone وshoreline فعليين.

## القيود

- العرض ثنائي الأبعاد على Canvas، وليس محرك 3D أو محاكي طيران.
- خطوط الدرونات تمثل snapshot تجريبيًا ولا تتصل بPOSIX flight dynamics بعد.

---

# Task F-Demo-Pro — غرفة عمليات تفاعلية كاملة

**التاريخ:** 2026-11-28

## ما تم بناؤه

- لوحة غرفة عمليات من ثلاثة أعمدة وخط زمني سفلي.
- خريطة Canvas قابلة للتكبير والتصغير والتحريك ومتابعة الغريق.
- وضع 2D Tactical ووضع 3D Perspective بصريًا.
- مسارات تاريخية للدرونات، الغريق، الشاطئ ونقاط الوصول.
- بطاقات battery/altitude/position/source لكل درون.
- مرحلة المهمة والتقدم والخط الزمني والأحداث والأعطال والـLLM status.

## التحقق

- تم فتح الصفحة فعليًا في المتصفح والتأكد من سيناريو SAR الأساسي وحركته.
- الشاشة بدأت بـ`sar_basic / seed 42` وأظهرت درونات وغريقًا ومسارًا في ENU.
- 364 اختبارًا إجماليًا نجحوا بعد الترقية.
- ruff/mypy نجحا.

## القيود

- منظور 3D حاليًا projection بصري وليس محرك Three.js أو flight dynamics.
- مسارات الدرونات في العرض هي نموذج تشغيلي للمشهد، وليست feed طيران حقيقي حتى ربط HAL/Flysim.

---

# Task B1 — عالم المحاكاة المشترك وسيناريوهات SAR

**التاريخ:** 2026-11-28
**مرجع الخطة:** `AEGIS_REMEDIATION_PLAN.md` بند B1

## الهدف

إنشاء عالم محاكاة مشترك وبيانات سيناريو حتمية تحتوي الغرقى والرياح والأعطال ومعايير القبول، مع عرض تشغيلي احترافي للعرض والتجربة.

## ما تم بناؤه

1. `src/aegis/adapters/sim_world.py`: عقود `ScenarioVictim`, `ScenarioFault`, `ScenarioSpec`, وعالم `SimWorld` مشترك ببذرة وClock.
2. `src/aegis/adapters/__init__.py`: تصدير رموز عالم السيناريو.
3. `src/aegis/app.py`: ربط `scenario_path` بجذر التركيب وتشغيل/إغلاق عالم السيناريو.
4. `src/aegis/cli.py`: خيار `--scenario` لأمر run.
5. مجلد `scenarios/`: ستة سيناريوهات جاهزة، وتشمل multi-victim وlink-loss وlow-battery وfalse-positive storm.
6. `scripts/demo_sar.py`: عرض خريطة ENU نصية احترافية للغرقى والدرونات والشاطئ واتجاه الانجراف.
7. `tests/test_scenarios.py`: اختبارات عقود، YAML، seed، faults، world، وapp wiring.

## لماذا صُمم بهذه الطريقة

- مصدر حقيقة واحد للغرقى والرياح والأعطال يمنع اختلاف المحاكي والسيناريو.
- العشوائية محصورة بـ `random.Random(seed)` ولا تدخل زمن الحائط.
- جميع السيناريوهات Pydantic strict؛ إدخال ناقص أو موقع غير صالح يفشل مبكرًا.
- العرض يعيد snapshot فعليًا من `SimWorld` ولا يفبرك حركة الغرقى.

## العلاقة بباقي الطبقات

- السيناريو يمدّ adapters والأمان والعرض ببيانات حتمية.
- `ScenarioSpec` لا ينتج إحداثيات بطريقه LLM؛ اللـLM سيصل لاحقًا ويملك اسم المنطقة فقط.
- العرض يقرأ سجل الأسطول والشاطئ ويقدم snapshot، ولا يمرر أوامر طيران مباشرة.

## الاختبارات

- 51 اختباراً مركزياً نجح للسيناريوهات والـworld والـsettings والـCLI.
- suite الأساسي كامل: 361 اختبارًا ناجحًا.
- ruff ومـypy نجحا.

## ما لم يُنفذ

- C1/C2/B3/B4/B7 لا تزال في خطة G1.
- العرض terminal فقط، واجهة المتصفح الاحترافية ينتظر F2 بعد G3 حسب الخطة.
- G0 ما زال معلّق جزئيًا على تغطية ≥85%/95% للوحدات الحرجة.

---

# Task F-Demo-Scenario — منطق إنقاذ متدرج ومفهوم

**التاريخ:** 2026-11-28

## المشكلة السابقة

كانت واجهة العرض تولّد مواقع الدرونات بعائدات دورية وألوان منفصلة عن الغريق. لم يكن موجودًا مرحلة كشف، توثيق حادثة، نسق سحب، وصول الشاطئ، أو إغلاق المهمة.

## ما تم بناؤه

1. مسارات Boustrophedon مؤقتة ومفهومة للـSCOUTs أثناء مرحلة الاستطلاع.
2. مرحلة تتبع تربط `SCOUT_01` بموقع الغريق من لحظة الكشف.
3. مرحلة APPROACH لوحدة الإنقاذ بين الانطلاق والغريق.
4. مرحلة TOW تربط حركة الإنقاذ والغريق إلى Access Point Bravo.
5. مرحلة COMPLETE عند وصول الغريق للشاطئ وإلغاء حالة التتبع.
6. سيناريو false-positive يبقي على المراقبة ولا يرسل rescue.
7. سيناريو low-battery يحول المهمة إلى ground-team ولا يحرك وحدة الإنقاذ.

## التحقق

- 7 اختبارات coordinated rescue/scenario نجحت.
- تم تشغيل sar_basic بسرعة ×8 حتى virtual 554 s.
- النتيجة: الغريق في `[300,195]`، state `HOLDING_FLOTATION`، و`RESCUE_01` في حالة `RETURN`.
- تم فتح الصفحة بصريًا والتأكد من تتبع الغريق، الحركة، خط الشاطئ، ومرحلة Rescue.
- ruff/mypy نجحا.

## القيود

- لا تزال هذه حركة مشهد محاكي، وليست feed Flight HAL حقيقي.
- الموافقة البشرية موزعة بصريًا ويمكن ربطها بـApprovalGate لاحقًا.
