# AEGIS Swarm C2 — وثيقة الهندسة والتنفيذ

**الإصدار 3.0** · 21 نوفمبر 2026 · التسليم النهائي: **30 يناير 2027** (10 أسابيع) · النطاق: استطلاع مدني (ISR) + بحث وإنقاذ (SAR) + دورية أمنية

## 0. ملخص تنفيذي

### 0.1 ما الذي نبنيه

غرفة عمليات ذكية تستقبل أمراً بالعامية العربية، وتحوّله إلى خطة مُتحقَّق منها، ثم تنفذها عبر أسطول درونز غير متجانس (استطلاع + إنقاذ) من خلال طبقة تجريد مادي (HAL). نفس الكود يعمل على: محاكي بايثون خفيف (Sim-Lite)، محاكي Gazebo/PX4، درون ESP32 مصغر، ودرونز GPS متقدمة لاحقاً.

### 0.2 معايير النجاح (العروض الحية)

- **D1 (إلزامي):** في Sim-Lite: أمر بالعامية ← خطة ← موافقة القائد ← استطلاع بأكثر من درون ← اكتشاف غريق ← انطلاق وحدة إنقاذ ← إسقاط عوّامة ← TOWING للشاطئ ← عودة ← تقرير. بدون أي تدخل في الكود.
- **D2 (إلزامي):** نفس D1 مع نموذج Ollama محلي بدون إنترنت.
- **D3 (إلزامي):** اختبار داخلي بدرون ESP32 الحقيقي: اتصال، قياس، رؤية، كشف هدف بكاميرا ESP32-CAM، توليد حدث وتقرير، بتحكم آمن (مربوط بحبل).
- **D4 (اختياري):** درونان في PX4/Gazebo ينفذان مهمة SAR.
- **D5 (شرط معماري):** الانتقال بين D1 وD3 وD4 بتغيير ملف الإعدادات فقط وليس الكود.

### 0.3 مبادئ حاكمة

1. الـ LLM مستشار غير موثوق: لا يكتب إحداثيات ولا يرسل أوامر طيران، ومخرجه يمر على Validator.
2. أي فعل لا رجعة فيه (إسقاط حمولة، TOWING) يحتاج موافقة بشرية افتراضياً (المستوى L1).
3. الأمان مستقل: Safety Supervisor منفصل عن المنسّق وله حق الفيتو.
4. نظام إحداثيات واحد (ENU) ونقطة تحويل واحدة للعالم الخارجي.
5. كل تكامل خارجي خلف واجهة (LLM، كاشف، ناقل، درون) بحيث يُستبدل بدون لمس المنطق.
6. الاختبار أولاً: ساعة افتراضية (Clock)، محاكي حتمي، وإعادة تشغيل المهام (Replay).
7. مدني بحت: لا فئات تهديد ولا استهداف ولا حمولات تكتيكية.
8. كل ادعاء رقمي (كمون، دقة، FPS) له قياس وجهاز محدد.

### 0.4 سجل القرارات (Decision Log)

- **D-01 الإحداثيات:** ENU محلي للعالم (X=شرق، Y=شمال، Z=أعلى)، FLU لجسم الدرون (أمام، يسار، أعلى)، وإطار الكاميرا البصري (x يمين، y أسفل، z أمام). تحويل NED/FRD الخاص بـ MAVLink يحدث داخل mavlink\_adapter فقط.
- **D-02 اللغة:** Python 3.11+ مع asyncio، وPydantic v2 للعقود.
- **D-03 الناقل:** in-process asyncio افتراضياً، وجسر MQTT (Mosquitto) عند حدود العتاد فقط. لا ادعاءات كمون بدون قياس.
- **D-04 الطيران الخارجي:** PX4 + MAVSDK-Python (بدون ArduPilot).
- **D-05 النماذج اللغوية:** واجهة LLMProvider بتنفيذات Ollama وسحابي وMock.
- **D-06 الكشف:** YOLO خلف واجهة Detector قابلة للاستبدال (انتبه: ترخيص Ultralytics هو AGPL-3.0)، والتتبع BoT-SORT.
- **D-07 التخزين:** SQLite لسجل الأحداث والمهام، وملفات في storage/.
- **D-08 الواجهة:** FastAPI + WebSocket، وواجهة ويب بدون خطوة بناء (HTML + Leaflet + JS) لتوفير الوقت.
- **D-09 الاستقلالية:** مستوى قابل للضبط L0 (تنبيه فقط) / L1 (موافقة القائد) / L2 (تلقائي داخل حدود). الافتراضي L1.
- **D-10 الأدوات:** uv لإدارة الاعتماديات، مع ruff وmypy وpytest وGitHub Actions.
- **D-11 الرؤية في المحاكي:** المحاكي يُخرج إحداثيات بكسل (u,v) وليس إحداثيات عالم، لاختبار مسار geolocation كاملاً.

### 0.5 مواضع التعديلات عن الإصدار 2.0

الأمان والتحقق ← §5 و§7. الرياضيات والإحداثيات ← §3 و§6. الطبقات والـ FSM ← §1 و§5. HAL والقدرات ← §4 و§7. الخطة والمهام ← §9 و§10.

---

## 1. المعمارية

### 1.1 المخطط

```text
+----------------------------- Operator Web UI ------------------------------+
| Chat(AR) | Map | Video wall | Approval modal | Alerts | Reports              |
+------------------------------^--------------------------+------------------+
                               | WS/REST (token auth)      | commands
+------------------------------+--------------------------v------------------+
| L5 COGNITIVE: LLMProvider -> IntentParser -> PlanCompiler -> PlanValidator   |
|               -> ApprovalGate                                                |
+-----------------------------------------+------------------------------------+
                                          | ValidatedPlan
+-----------------------------------------v------------------------------------+
| L4 ORCHESTRATION: MissionRunner | CoveragePlanner (N scouts) | Allocator |     |
|                   IncidentManager                                            |
+----^----------------------------+----------------------------^---------------+
     | events                     | commands                   | target estimates
=====v============================v============================v===============
        EVENT BUS (in-proc asyncio | MQTT bridge)  +  EventStore (SQLite)
==============^=====================^===============================^==========
              |                     |                               |
+-------------+------+  +-----------+--------------+   +-------------+-----------+
| SAFETY SUPERVISOR  |->| L1 FLEET GATEWAY (HAL)   |   | L3 PERCEPTION          |
| veto + failsafes   |  | SimLite | ESP32 | MAVLink |   | Source>Detect>Track>   |
+--------------------+  +-----------+--------------+   | Geolocate>Fuse         |
                                    ^                  +-------------^----------+
                                    | telemetry/frames               | frames
+-----------------------------------+--------------------------------+----------+
| L0 WORLD: Sim-Lite | Gazebo+PX4 SITL | ESP32 drone | Pixhawk drones            |
+------------------------------------------------------------------------------+
L6: Reporter (facts from templates + optional VLM narrative) -> storage/
```

### 1.2 الطبقات

- **L0 — العتاد/المحاكاة:** Sim-Lite، Gazebo + PX4 SITL، ESP32 حقيقي، Pixhawk حقيقي.
- **L1 — بوابة الأسطول (HAL):** adapters موحدة تعلن capabilities وتبث telemetry وتستقبل أوامر مع ack.
- **L2 — النواة:** Clock، EventBus، EventStore، FleetRegistry، DroneFSM، SafetySupervisor.
- **L3 — الإدراك:** PerceptionSource ← Detector ← Tracker ← Geolocator ← TargetFusion، مع تأكيد N-من-M.
- **L4 — التنسيق:** MissionRunner، CoveragePlanner (متعدد الدرونز)، Allocator، IncidentManager.
- **L5 — المعرفة:** LLMProvider، IntentParser، PlanCompiler، PlanValidator، ApprovalGate.
- **L6 — الواجهة والتقارير:** API، لوحة الويب، Reporter.
- **عمودي — SafetySupervisor:** يراقب كل الأوامر الصادرة ويملك حق الفيتو.

### 1.3 مسار السيناريو الرئيسي

1. القائد يكتب: «امسح الساحل الشرقي ولو في حد بيغرق ابعت إنقاذ».
2. IntentParser يستخرج MissionIntent (منطقة بالاسم، نوع الهدف، رد الفعل المطلوب) — بدون أي إحداثيات.
3. PlanCompiler يحل اسم المنطقة من gazetteer ويبني MissionPlan بشكل حتمي.
4. PlanValidator يفحص: geofence، القدرات، البطارية، الارتفاعات.
5. CoveragePlanner يحسب عدد درونز الاستطلاع المطلوب تلقائياً ويقسم القطاعات بينها.
6. ApprovalGate يعرض الخطة على القائد (L1) وينتظر الموافقة.
7. MissionRunner يرسل المهام عبر FleetGateway، وSafetySupervisor يراقب.
8. Perception يبث Detections بالبكسل ← Geolocator ← TrackManager.
9. عند التأكيد (N-من-M + عدم يقين مقبول) يُنشر TARGET\_CONFIRMED.
10. IncidentManager يطابق القاعدة، يثبّت درون الاستطلاع (HOVER\_AND\_TRACK)، ويشغّل Allocator.
11. Allocator يفلتر الجدوى (طاقة/قدرة/طقس) ويقترح وحدة الإنقاذ؛ القائد يوافق على الإرسال والإسقاط.
12. الإنقاذ: TRANSIT ← ON\_SCENE ← DROPPING ← TOWING ← RELEASING ← RTL.
13. موضع الغريق يُحدَّث باستمرار بمرشح كالمان (انجراف التيار).
14. Reporter يولّد التقرير ويغلق المهمة.

### 1.4 أوضاع النشر (Profiles)

- **sim\_lite:** SimLiteAdapter + مصدر إدراك ground\_truth\_fov + LLM محلي/سحابي/Mock. أخف وضع، للتطوير اليومي.
- **sim\_full:** MavlinkAdapter على PX4/Gazebo (درونان) + إدراك video\_replay أو كاميرا Gazebo. ثقيل، للتحقق قبل العتاد الحقيقي.
- **hil\_indoor:** Esp32UdpAdapter + live\_camera (ESP32-CAM). القدرات صادقة: بدون GPS ولا حساس ارتفاع (انظر §7).
- **field:** MavlinkAdapter على درونز Pixhawk + companion computer. يتطلب تصاريح طيران.

---

## 2. أوضاع التشغيل والموارد (Sim-Lite)

### 2.1 ملف الإعدادات config/system\_settings.yaml

```yaml
profile: sim_lite              # sim_lite | sim_full | hil_indoor | field
autonomy_level: L1             # L0 | L1 | L2
bus: {backend: inproc}         # inproc | mqtt
clock: {mode: sim, time_scale: 5.0}   # sim | real
llm:
  provider: ollama             # ollama | cloud | mock
  policy: local_first_cloud_fallback   # local_only | cloud_only | local_first_cloud_fallback
  temperature: 0
  max_retries: 2
  ollama: {host: 'http://localhost:11434', model: 'qwen2.5:3b-instruct', num_ctx: 4096}
  cloud:  {provider: gemini, model: '<حدده من المتاح لحسابك>', api_key_env: GEMINI_API_KEY}
perception:
  source: ground_truth_fov     # ground_truth_fov | video_replay | live_camera
  detector: {name: yolo, weights: models/aerial_sar_n.pt, imgsz: 480, frame_stride: 2}
  tracker: botsort
  confirm: {n: 5, m: 8, min_conf: 0.8, max_sigma_m: 3.0}
safety: {geofence: config/geofence.yaml, link_hold_s: 2, link_rtl_s: 10, batt_reserve_pct: 20}
storage: {dir: storage, telemetry_hz_stored: 5}
```

### 2.2 فلسفة Sim-Lite

- لا Gazebo، لا GPU، لا YOLO. كل شيء بايثون خفيف: عالم ENU، فيزياء نقطة كتلة، نموذج بطارية، كاميرا pinhole هندسية.
- ميزانية الموارد المستهدفة: Sim-Lite كامل أقل من 1.5 GB RAM ونواة CPU واحدة. Ollama بنموذج 3B مضغوط (Q4) يحتاج تقريباً 2.5–4 GB RAM. Gazebo + PX4 يفضل لاب 16 GB.
- قاعدة: لا تشغّل Gazebo وOllama معاً على لاب 8 GB. في حالة Gazebo استخدم النموذج السحابي.
- المحاكي يدعم time\_scale (تسريع العرض) وساعة افتراضية حتمية للاختبارات.

### 2.3 سياسة النموذج اللغوي

- **المزوّدات:** OllamaProvider (محلي)، CloudProvider (Gemini أو أي مزود غيره)، MockProvider (قواعد كلمات مفتاحية حتمية للعرض وللـ CI بدون نموذج).
- **المخرجات المهيكلة:** Ollama يقبل JSON Schema في حقل format، والمزود السحابي عادةً يوفر مخرجات مهيكلة (response schema). اقرأ توثيق المزود الحالي عند التنفيذ. Temperature = 0 وإعادة محاولة مرتين مع تغذية رسالة الخطأ للنموذج.
- **سياسة local\_first\_cloud\_fallback:** جرّب المحلي، وإذا فشل التحقق بعد المحاولات استدعِ السحابي. تنبيه خصوصية: نص الأمر يخرج للسحابة، لذلك لا تُرسل بيانات حساسة فيه.
- **للنماذج الصغيرة (3B–7B):** ضعيفة غالباً في اللهجة المصرية، لذلك: (1) مخرج صغير جداً MissionIntent بدل خطة كاملة، (2) few-shot بأمثلة مصرية، (3) gazetteer للمناطق، (4) تطبيع النص العربي (إزالة التشكيل، توحيد الألف والياء)، (5) MockProvider كشبكة أمان للعرض.
- **اختيار النموذج بالأرقام:** شغّل مجموعة التقييم (§8.3) على 2–3 نماذج مفتوحة بأحجام 3–8B (مثلاً عائلات Qwen2.5 وLlama 3.2 وGemma) وقرر بالنتائج. راجع مكتبة Ollama لمعرفة المتاح حالياً.
- **VLM اختياري:** التقارير تعمل بدونه (قوالب حتمية). الوصف النصي الذكي يأتي من نموذج سحابي أو محلي صغير إن توفر.

### 2.4 سياسة الإدراك

- **ground\_truth\_fov:** في Sim-Lite، العالم يُسقط الأهداف على صفحة الكاميرا ويُنتج Detections بالبكسل مع ضوضاء وفشل كشف وإنذارات كاذبة. بدون YOLO.
- **video\_replay:** فيديو أو صور من داتاسيت جوية على مسار YOLO + BoT-SORT الحقيقي.
- **live\_camera:** بث MJPEG من ESP32-CAM أو كاميرا اللاب.
- على CPU: imgsz بين 416 و480 وframe\_stride=2، هدف ≥ 10 FPS (القياس تقريري مع ذكر الجهاز)، و≥ 20 FPS على GPU. SAHI/tiling للارتفاعات العالية مع GPU فقط.

---

## 3. أنظمة الإحداثيات والـ Ray-Casting (موحدة على ENU)

### 3.1 الأطر

- **W (العالم):** ENU محلي، الأصل = نقطة home (lat0, lon0, alt0). المحاور: X=شرق، Y=شمال، Z=أعلى.
- **B (جسم الدرون):** FLU — x أمام، y يسار، z أعلى.
- **C (الكاميرا البصرية بمعيار OpenCV):** x يمين الصورة، y أسفل، z أمام.
- MAVLink/PX4 يعمل بـ NED/FRD، ويتم تحويله داخل mavlink\_adapter فقط. **لا يظهر مصطلح NED أو ray\_ned في أي مكان آخر.**

### 3.2 الاصطلاحات

- الاتجاه (yaw) موجب عكس عقارب الساعة من الشرق (معيار ROS REP-103).
- الترتيب ZYX: R\_WB = Rz(yaw) · Ry(pitch) · Rx(roll). **pitch موجب = مقدمة الدرون لأسف** (عكس الطيران التقليدي)، وroll موجب = ميل لليمين.
- التمثيل الداخلي للوضع هو **Quaternion** (W←B)، وEuler للعرض فقط.
- الكاميرا: tilt\_down\_deg = 0 أمامية، 90 عمودية لأسف (nadir).

### 3.3 التحويلات

```text
ENU ← NED :  p_enu = (p_ned.y, p_ned.x, -p_ned.z)
R_ENU_NED = [[0,1,0],[1,0,0],[0,0,-1]]
R_FRD_FLU = diag(1,-1,-1)
R_WB = R_ENU_NED · R_NED_FRD(من الطيار الآلي) · R_FRD_FLU      # يتم في mavlink_adapter فقط
جيوديسي ↔ ENU : pymap3d.geodetic2enu / enu2geodetic  (في frames.py فقط)
```

### 3.4 معادلة Ray-Casting الموحدة

```text
r_cam  = K^-1 · [u, v, 1]^T            (بعد undistort، ثم تطبيع الطول)
r_W    = R_WB · R_mount · R_FLU_OPT · r_cam
R_FLU_OPT = [[0,0,1],[-1,0,0],[0,-1,0]]   (من إطار الكاميرا إلى FLU)
R_mount   = Ry(tilt_down)                 (دوران حول y: الموجب = نظرة لأسف)
شرط الصحة: r_W.z < -eps          (الشعاع لأسف فعلاً)
t      = (z_ground - U_drone) / r_W.z     (موجب دائماً عند الصحة)
P_target = P_drone + t · r_W              → (E, N) هما موضع الهدف، Z = z_ground
```

الكود المرجعي:

```python
R_FLU_OPT = np.array([[0, 0, 1], [-1, 0, 0], [0, -1, 0]], float)

def Ry(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])

def pixel_to_enu(u, v, K, dist, R_wb, tilt_down_rad, p_drone_enu, ground_z=0.0, eps=0.05):
    x, y = cv2.undistortPoints(np.array([[[u, v]]], np.float64), K, dist)[0, 0]
    r_cam = np.array([x, y, 1.0]); r_cam /= np.linalg.norm(r_cam)
    r_w = R_wb @ Ry(tilt_down_rad) @ R_FLU_OPT @ r_cam
    if r_w[2] > -eps:
        return None                      # شعاع لا يصل للأرض (أفق/أعلى)
    t = (ground_z - p_drone_enu[2]) / r_w[2]
    return p_drone_enu + t * r_w, t
```

### 3.5 عدم اليقين والزمن

- نصف قطر عدم اليقين الأفقي: sigma = sqrt( s\_p^2 + (s\_h · tan(rho))^2 + (t · s\_ang)^2 )، حيث rho الزاوية عن العمود، s\_p خطأ الموضع، s\_h خطأ الارتفاع، s\_ang خطأ الاتجاه. يُحفظ في حقل sigma\_m لكل تقدير.
- المزامنة: الـ pose يُحسب بـ SLERP/الاستكمال عند الوقت الفعلي للإطار (frame\_ts)، وليس عند وصوله. شغّل NTP على كل الأجهزة، وسجّل تأخير الكاميرا المقاس.
- افتراض الأرض المسطحة: مقبول للماء والشاطئ، وللتضاريس استخدم DEM لاحقاً بدل z\_ground ثابت.

### 3.6 اختبارات القبول (نصوص ذهبية)

- **T-G1:** كاميرا nadir (tilt=90°)، الدرون مستوٍ، البكسل في المركز ← الهدف على نفس (E,N) للدرون بدقة 1e-9.
- **T-G2:** nadir، yaw=0 (الدرون ينظر شرقاً)، بكسل على يمين المركز ← الهدف أسفل (جنوب) الدرون، أي N أقل.
- **T-G3:** نفس T-G2 لكن yaw=90° (ينظر شمالاً) ← يمين الصورة = الشرق (E أكبر).
- **T-G4:** كاميرا أمامية مائلة 45°، ارتفاع 10 م، مركز الصورة، yaw=0 ← الهدف على مسافة 10 م شرقاً.
- **T-G5:** شعاع عند الأفق ← يعيد None (رفض).
- **T-G6:** إسقاط ذهاب وإياب: نقطة أرضية عشوائية ← بكسل ← موضع محسوب، الخطأ < 1e-6 على 1000 وضع عشوائي (property test). وكل ناتج له Z\_W = z\_ground.
- **T-F1:** تحويل NED→ENU→NED هو الهوية للموضع والـ quaternion، والارتفاع يزيد عند takeoff في ENU.

---

## 4. العقود وهياكل البيانات (contracts/)

كل العقود Pydantic v2 مجمّدة (frozen) ومع extra=forbid، وتُصدَّر كـ JSON Schema إلى docs/schemas/ عند البناء. أي تغيير كسري يرفع schema\_version.

### 4.1 المظروف (Envelope) والأنواع الأساسية

```python
class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')

class Vec3(Frozen):
    e: float; n: float; u: float          # ENU بالمتر

class Envelope(Frozen):
    schema_version: str = '3.0'
    event_id: str                          # UUIDv7
    seq: int                               # تسلسل لكل مصدر
    ts_utc: str                            # ISO-8601
    ts_mono: float                         # ثوانٍ من Clock
    mission_id: str | None = None
    correlation_id: str | None = None      # يربط أمراً بالـ ack وبالحادثة
    source: str                            # SCOUT_01 | ORCHESTRATOR | SAFETY | UI
    type: str                              # من EventType
    payload: dict

class Telemetry(Frozen):
    drone_id: str
    ts_mono: float
    pos_enu: Vec3 | None                   # None إذا position_source == none
    vel_enu: Vec3 | None
    quat_wb: tuple[float, float, float, float]   # (x, y, z, w)
    battery_pct: float | None
    battery_v: float | None
    state: str                             # DroneState
    link_rssi: float | None
    health: dict[str, bool]

class Detection(Frozen):                   # خام، بالبكسل
    drone_id: str
    frame_ts: float
    cls: str
    conf: float
    bbox_xyxy: tuple[float, float, float, float]
    track_id: int | None
    uv: tuple[float, float]                # نقطة الإسقاط على الأرض

class TargetEstimate(Frozen):              # بعد geolocation + تتبع
    target_id: str
    cls: str
    pos_enu: Vec3
    vel_enu: Vec3 | None                   # انجراف الغريق
    sigma_m: float                         # نصف قطر عدم يقين 95%
    hits: int; window: int
    confirmed: bool
    last_seen: float
    reporters: list[str]
    snapshot_path: str | None
```

### 4.2 أنواع الأحداث (EventType)

TELEMETRY · DRONE\_STATE\_CHANGED · DETECTION\_RAW (لا تُخزّن بالكامل) · TARGET\_CANDIDATE · TARGET\_CONFIRMED · TARGET\_LOST · INCIDENT\_OPENED · DISPATCH\_PROPOSED · APPROVAL\_REQUESTED / GRANTED / DENIED · COMMAND\_SENT / COMMAND\_ACKED · SAFETY\_VETO · SAFETY\_ACTION · MISSION\_STATE\_CHANGED · COVERAGE\_PROGRESS · REPORT\_READY.

### 4.3 نية المهمة التي يولدها الـ LLM (صغيرة عمداً)

```python
class AreaRef(Frozen):
    kind: Literal['named_zone', 'drawn', 'unspecified']
    name: str | None = None                # اسم منطقة من gazetteer فقط

class MissionIntent(Frozen):
    intent: Literal['AREA_SEARCH', 'PERIMETER_RECON', 'SAR', 'PATROL', 'STATUS_QUERY', 'ABORT']
    area: AreaRef
    targets: list[Literal['drowning_person', 'person', 'vehicle', 'boat', 'building']] = []
    on_detection: Literal['ALERT_ONLY', 'TRACK', 'DISPATCH_RESCUE'] = 'ALERT_ONLY'
    want_report: bool = True
    clarification: str | None = None       # سؤال للقائد إذا الأمر ناقص
```

القاعدة: الـ LLM لا يُنتج إحداثيات ولا أرقاماً تشغيلية (ارتفاعات، سرعات). هذه تأتي من PlanCompiler ومن القيود والقوالب.

### 4.4 الخطة المُتحقَّق منها (MissionPlan) — مثال بصيغة YAML مطابقة للـ JSON

```yaml
schema_version: '3.0'
mission_id: OP-20261121-0001
command_raw: 'امسح الساحل الشرقي ولو في حد بيغرق ابعت إنقاذ'
mission_type: ISR_AND_SAR
area:
  zone_id: EAST_COAST_A            # من zones.yaml
  polygon_enu: [[0,0],[400,0],[400,250],[0,250]]   # محسوب من المنطقة، لا من الـ LLM
constraints: {min_alt_m: 15, max_alt_m: 40, geofence: default, approval_level: L1}
coverage: {altitude_m: 25, overlap: 0.2, speed_ms: 5, min_scouts: 1, max_scouts: 3}
steps:
  - {id: 1, action: TAKEOFF, params: {alt_m: 25}}
  - {id: 2, action: GRID_SCAN, params: {sector: AUTO}}      # يُوزّعها CoveragePlanner
  - {id: 3, action: RETURN_TO_LAUNCH, params: {}}
incident_rules:
  - id: R1
    target_class: drowning_person
    confirm: {min_conf: 0.8, n_of_m: [5, 8], max_sigma_m: 3.0}
    scout_action: HOVER_AND_TRACK
    dispatch:
      required_role: ROLE_RESCUE
      sequence: [FLY_TO_TARGET, DROP_FLOTATION, TOW_TO_SHORE]
      drop_alt_m: 3
      approval: REQUIRED
    notify: [DISPATCH_GROUND_TEAM]
```

كل action وكل قيمة sequence تنتمي لـ enum مغلق معرّف في الكود، وأي قيمة خارجه تُرفض.

### 4.5 القدرات (Capabilities) وسجل الأسطول

```python
class CameraSpec(Frozen):
    width: int; height: int; fps: float
    hfov_deg: float
    tilt_down_deg: float                   # 0 أمامي، 90 عمودي
    intrinsics_file: str | None = None     # ناتج معايرة OpenCV

class EnergySpec(Frozen):
    e_cap_wh: float; soh: float = 1.0
    p_hover_w: float; p_cruise_w: float; v_cruise_ms: float
    mass_empty_kg: float; mass_payload_kg: float = 0.0
    thrust_max_n: float
    eta_prop: float = 0.6

class Capabilities(Frozen):
    position_source: Literal['none', 'gps', 'vio', 'sim_truth']
    has_gps: bool; has_baro: bool; has_optical_flow: bool; has_tof: bool; has_imu: bool
    camera: CameraSpec | None
    has_payload_drop: bool = False
    has_tow_hook: bool = False
    supports: frozenset[str]               # takeoff, goto_local, velocity_body, attitude_target, rtl, land, kill ...
    max_speed_ms: float
    energy: EnergySpec | None = None
```

مثال config/fleet\_registry.yaml:

```yaml
SCOUT_01:  {role: ROLE_SCOUT,  adapter: sim_lite, home: [0, 0, 0],  capabilities: {profile: sim_scout_v1}}
SCOUT_02:  {role: ROLE_SCOUT,  adapter: sim_lite, home: [10, 0, 0], capabilities: {profile: sim_scout_v1}}
RESCUE_01: {role: ROLE_RESCUE, adapter: sim_lite, home: [-20, 0, 0], capabilities: {profile: sim_rescue_v1}}
ESP32_01:
  role: ROLE_SCOUT_INDOOR
  adapter: esp32_udp
  endpoint: {ip: 192.168.4.1, port: 8888, video: 'http://192.168.4.2:81/stream'}
  capabilities:
    position_source: none
    has_gps: false
    has_baro: false
    has_optical_flow: false
    has_tof: false
    has_imu: true                          # MPU6050
    camera: {width: 640, height: 480, fps: 15, hfov_deg: 65, tilt_down_deg: 0, intrinsics_file: config/cam_esp32.yaml}
    has_payload_drop: false
    has_tow_hook: false
    supports: [attitude_target, kill, rtl_descend, telemetry_attitude, mjpeg_video]
    max_speed_ms: 0.5
    energy: {e_cap_wh: 3.0, p_hover_w: 20, p_cruise_w: 24, v_cruise_ms: 0.5, mass_empty_kg: 0.06, thrust_max_n: 1.2}
```

قيم hfov والطاقة هنا تقديرية للبداية، وتُستبدل بالقياس الفعلي في مهام TB.1 وTB.3.

---

## 5. آلات الحالة (FSM) ومشرف الأمان

### 5.1 حالات الدرون (DroneFSM)

**العامة:** DISCONNECTED · IDLE · PREFLIGHT · ARMED · TAKEOFF · HOVERING · TRANSIT · SCANNING · ORBITING · TRACKING · RTL(reason) · LANDING · LANDED. **خاصة بالإنقاذ:** ON\_SCENE · DROPPING · **TOWING** · RELEASING. **الأعطال:** HOLD · LINK\_LOST · FAULT · ABORTING.

### 5.2 جدول الانتقالات (من ← إلى | الحدث | الحارس)

1. DISCONNECTED ← IDLE | connect ناجح | استُلمت capabilities
2. IDLE ← PREFLIGHT | تعيين مهمة أو أمر فحص، مع عودة إلى IDLE مع سبب عند الفشل
3. PREFLIGHT ← ARMED | نجاح الفحص | بطارية ≥ الحد الأدنى، IMU سليم، اتصال مستقر، geofence محمّل، home مضبوط، حالة الحمولة سليمة إن لزم
4. ARMED ← TAKEOFF | أمر takeoff | موافقة الأمان
5. TAKEOFF ← HOVERING | وصول الارتفاع بتسامح محدد
6. HOVERING ← TRANSIT | goto مقبول | يتطلب قدرة goto\_local
7. TRANSIT ← SCANNING | الوصول لأول نقطة قطاعه وخطوة GRID\_SCAN
8. SCANNING ← TRACKING | TARGET\_CONFIRMED لقاعدة HOVER\_AND\_TRACK (يُحفظ تقدّم المسح)
9. TRACKING ← SCANNING | تسليم الهدف أو إنهاء الحادثة، يستأنف من النقطة المحفوظة
10. HOVERING ← ORBITING | أمر orbit | كاميرا + توجيه بصري متاح
11. ORBITING ← HOVERING | اكتمال الدورة أو فقد الهدف لمدة تجاوزت المهلة
12. TRANSIT ← ON\_SCENE | الوصول لدائرة نصف قطرها مرتبط بـ sigma\_m للهدف (وحدة إنقاذ فقط)
13. ON\_SCENE ← DROPPING | موافقة الإسقاط | ارتفاع ≤ drop\_alt، آخر تأكيد للهدف حديث (≤ 5 ثوانٍ)
14. DROPPING ← ON\_SCENE | ack بانفصال الحمولة (يبقى فوق الموقع للتأكد أن الغريق ممسك بالعوّامة)
15. ON\_SCENE ← TOWING | موافقة السحب | تأكيد مسك الغريق (بصري من Scout + تأكيد القائد)، has\_tow\_hook، shore\_point محدد، جدوى طاقة السحب (§6.3)، رياح ضمن الحد
16. TOWING ← RELEASING | الوصول لنصف قطر الشاطئ الآمن
17. TOWING ← HOLD | شروط إجهاض: فقد الغريق، قوة السحب > F\_max، هامش طاقة < الحد، رياح فوق الحد → فك الحبل إن كان ممكناً + تنبيه + إحالة لفريق الإنقاذ البشري
18. RELEASING ← RTL | تم فك الحبل بنجاح
19. أي حالة طيران ← RTL | انتهاء المهمة، بطارية حرجة، أمر القائد، قرار المشرف
20. أي حالة طيران ← HOLD | فيتو أمان أو فقد اتصال قصير
21. HOLD ← LINK\_LOST | انقطاع heartbeat أكثر من الحد؛ ينتهي بـ RTL أو هبوط حسب القدرة
22. RTL ← LANDING ← LANDED ← IDLE | الوصول لـ home، اللمس، ثم disarm
23. أي حالة ← FAULT | عطل حرج (IMU، محرك، جهد) → سياسة هبوط فوري
24. أي حالة طيران ← ABORTING | إلغاء المهمة → RTL أو هبوط حسب القدرة

### 5.3 مصفوفة قبول الأوامر (تُنفّذ في can\_accept)

- **takeoff:** ARMED فقط.
- **goto / set\_velocity:** HOVERING · TRANSIT · SCANNING · TRACKING · ORBITING · ON\_SCENE، مع شرط أن تكون القدرة موجودة في supports. مرفوضة في IDLE وكل حالات الأرض.
- **release\_payload:** DROPPING فقط (لا تُمرّر إلا برمز موافقة صالح).
- **start\_tow / stop\_tow:** ON\_SCENE → TOWING فقط.
- **rtl:** أي حالة طيران. **land:** أي حالة طيران. **kill:** أي حالة (لا يحتاج موافقة، ويتجاوز كل شيء).
- في FAULT: تُقبل فقط rtl أو land أو kill.

### 5.4 حالة المهمة (MissionFSM)

DRAFT ← VALIDATING ← AWAITING\_APPROVAL ← APPROVED ← RUNNING ← (INCIDENT\_ACTIVE ↔ RUNNING) ← COMPLETING ← REPORTING ← CLOSED. ومسارات الخروج: REJECTED (فشل التحقق أو رفض القائد)، ABORTED (أمر القائد أو المشرف)، FAILED (فقدان كل وحدات الاستطلاع مثلاً). المهمة لا تصل إلى RUNNING إلا بعد APPROVED.

### 5.5 ملاحظة واقعية عن TOWING

TOWING هنا يعني سحب طوق/عوّامة مربوطة بحبل يمسكها الغريق بسرعة منخفضة، وليس رفع الشخص. جدواه الفيزيائي على الدرونز الحقيقية يعتمد على قوة الدفع وحالة البحر. لذلك يُنمذج بالكامل في المحاكي، وفي الواقع يحتاج معايرة واختباراً تحت إشراف بشري، مع إرسال فريق إنقاذ بري بالتوازي (حدث DISPATCH\_GROUND\_TEAM) في كل حالة.

### 5.6 مشرف الأمان (SafetySupervisor)

عملية asyncio مستقلة (ولها watchdog خاص)، كل أمر طيران يمر على CommandGate.check(cmd, drone\_state) → Allow أو Veto(reason). الأولوية: الأمان أعلى من القائد أعلى من المنسّق.

- **S-01 Geofence:** أمر يخرج الحدود أو يتجاوز max\_alt ← فيتو؛ خرق فعلي ← HOLD ثم RTL.
- **S-02 البطارية:** عند B ≤ B\_rtl (طاقة العودة × معامل أمان + احتياطي) ← RTL(low\_batt)؛ عند B ≤ B\_crit ← هبوط.
- **S-03 فقد الاتصال:** بدون heartbeat > link\_hold\_s ← HOLD؛ > link\_rtl\_s ← RTL (أو هبوط للدرون الداخلي).
- **S-04 طازجة الأمر:** الأوامر أقدم من TTL تُرفض (حماية من إعادة الإرسال).
- **S-05 التفادي بين الدرونز:** مسافة أقل من حد أدنى أفقياً ورأسياً ← فصل رأسي أو HOLD للأدنى أولوية. طبقات ارتفاع لكل drone\_id.
- **S-06 رمز الموافقة:** أي فعل لا رجعة فيه يحتاج رمزاً موقّعاً (HMAC) من ApprovalGate بـ TTL 60 ثانية.
- **S-07 حدود السرعة والتسارع:** حسب قدرات كل درون.
- **S-08 حداثة التأكيد قبل الإسقاط:** آخر تأكيد للهدف ≤ 5 ثوانٍ وsigma\_m ضمن الحد.
- **S-09 الطقس:** رياح/رؤية خارج الحد ← منع الإقلاع أو السحب (إن توفر مصدر بيانات).
- **S-10 تطابق القدرات:** أي أمر غير موجود في supports ← رفض فوري.
- **S-11 مفتاح القتل (kill):** زر في الواجهة + مفتاح مادي مستقل على الدرون الحقيقي.
- **S-12 Watchdog المنسّق:** إن توقف نبض المنسّق، كل adapter ينفذ failsafe محلياً (RTL أو هبوط) دون انتظار أحد.

بدون هذه القواعد الاختبارية المكتملة (لكل قاعدة سيناريو فشل محقون في Sim-Lite) لا يُقبل أي اختبار على عتاد حقيقي.

---

## 6. التخطيط الرياضي: تغطية متعددة الدرونز، جدوى الإنقاذ والسحب، والتخصيص

### 6.1 نموذج الطاقة (EnergyModel)

```text
E_avail_i = (B_i/100 - B_res) · E_cap_i · SoH_i                  (جول)
E_phase   = P_phase · t_phase
P_hover(m) = (m·g)^1.5 / ( sqrt(2·rho·A_rotors) · eta_hover )      (نظرية الزخم، تقريبي)
P_cruise  = k_c · P_hover(m)                                      (k_c من القياس، عادة 1.0-1.3)
```

القيم الموثوقة تأتي من **قياس فعلي** (تيار×جهد أثناء التحليق والمسار) وتُحفظ في EnergySpec، والمعادلة أعلاه تُستخدم فقط كقيمة ابتدائية حتى يوجد قياس. معامل الأمان k\_s = 1.25 للاستطلاع، و 1.3 للإنقاذ.

### 6.2 مخطط التغطية متعدد الاستطلاع (CoveragePlanner)

**المدخلات:** مضلع ENU، ارتفاع المسح، overlap، سرعة، وقائمة درونات الاستطلاع الجاهزة بحالتها الحالية (بطارية، home، EnergySpec).

**الخطوات:**

1. **عرض الشريط:** w = swath(h, camera) · (1 - overlap)، حيث لكاميرا nadir: swath = 2·h·tan(HFOV\_across/2). للكاميرا المائلة: احسب footprint بإسقاط زوايا الصورة عبر دالة pixel\_to\_enu (§3.4) وخذ عرضه المتعامد على اتجاه الحركة.
2. **اتجاه المسح:** جرّب زوايا 0–175° بخطوة 5°، واختر الزاوية التي تدني عدد الخطوط = ceil(width\_perp/w) وعدد الدورات (عند التعادل الأطول خطوط).
3. **توليد المسار:** خطوط متوازية بالعرض w، تقاطعها مع المضلع بـ Shapely، ثم ترتيب boustrophedon. الناتج مسار عالمي واحد بطول L\_path.
4. **الطول اللازم:** L\_total = L\_path · (1 + margin)، حيث margin=0.10 للدورات والانحراف.
5. **سعة كل درون:**

```text
t_scan_i = E_avail_i / (k_s · P_cruise_i) - t_transit_i          (t_transit = دخول + خروج من home)
L_i      = v · max(0, t_scan_i)                                    (متر مسح قابل للتنفيذ)
```

6. **عدد درونز الاستطلاع تلقائياً:** رتّب الدرونات تنازلياً حسب L\_i، وجمّع 0.9·L\_i حتى تصل السعة إلى L\_total، وعدد ما استُخدم هو N. إذا لم تكفِ كل الدرونات: إما sorties متعددة (تبديل بطارية) أو تقليص المساحة أو رفض الخطة مع سبب واضح للقائد.
7. **التقسيم:** قطع المسار العالمي إلى N مقاطع متجاورة بأطوال متناسبة مع السعة: l\_j = L\_total · L\_j / sum(L). ثم تخصيص المقاطع للدرونات بالـ Hungarian بكلفة dist(home\_i, start\_j) + dist(end\_j, home\_i).
8. **التحقق الدقيق بعد التخصيص:** لكل درون: E\_need = k\_s · P\_cruise · (l\_j/v + t\_transit\_exact) ≤ E\_avail، وإلا N = N + 1 وأعد من الخطوة 7.
9. **فصل الارتفاعات:** طبقات انتقال z\_transit = z\_scan + 5 + 3·idx، ومسح بارتفاع متماثل لأن المقاطع متباعدة مكانياً، مع فصل إضافي 3 م عند حدود المقاطع المتجاورة.
10. **إعادة التخطيط (ديناميكي):** خريطة تغطية = اتحاد الـ footprints المزارة. عند فشل/بطارية حرجة لدرون، المنطقة غير المغطاة = المضلع ناقص الاتحاد، ثم نكرر الخطوات 1–8 للدرونات المتبقية.

هيكل الدالة:

```python
def plan_coverage(polygon, scouts, cfg) -> CoveragePlan:
    w = swath_width(cfg.altitude_m, cfg.camera) * (1 - cfg.overlap)
    theta = best_sweep_angle(polygon, w)
    path = lawnmower(polygon, w, theta)
    L_total = path_length(path) * (1 + cfg.margin)
    n = initial_n(scouts, L_total, cfg)            # الخطوة 6
    while n <= len(scouts):
        chunks = split_by_capacity(path, scouts, n)  # الخطوة 7
        assign = hungarian(chunks, scouts)
        if all(feasible(c, s, cfg) for c, s in assign):   # الخطوة 8
            return CoveragePlan(n=n, assignments=assign, altitudes=layers(assign, cfg))
        n += 1
    return CoveragePlan.infeasible(reason='المساحة أكبر من سعة الأسطول الحالية', suggestions=[...])
```

**معايير القبول:** تغطية ≥ 95% من المساحة (Shapely، اتحاد الـ footprints)؛ اختبار خصائص (Hypothesis): اتحاد المقاطع = المسار الكامل بدون ثغرات، وكل مقطع ≤ 0.9·L\_i؛ زيادة المساحة لا تُنقص N أبداً.

### 6.3 جدوى الإنقاذ مع السحب (RescueFeasibility)

المتغيرات: T = موضع الغريق عند الوصول (T0 + v\_drift·t1)، S = نقطة الشاطئ المختارة، H\_i = home للإنقاذ.

```text
المرحلة 1  انتقال:   t1 = d(P_i, T)/v_cruise            E1 = P_cruise(m0)·t1          m0 = m_empty + m_payload
المرحلة 2  تحويم+إسقاط: t2 = t_drop (~20 s)            E2 = P_hover(m0)·t2
المرحلة 3  سحب:       t3 = d(T,S)/v_tow                  E3 = (P_hover(m1) + F_tow·v_tow/eta_prop)·t3   m1 = m_empty + m_tow_gear
المرحلة 4  عودة:      t4 = d(S, H_i)/v_cruise            E4 = P_cruise(m_empty)·t4

E_need = k_s · (E1 + E2 + E3 + E4) + E_hold          (E_hold = احتياطي تحويم 30 ثانية)
قيد الدفع:  sqrt( (m1·g)^2 + F_tow^2 ) ≤ 0.7 · T_max              (هامش لا يقل عن 30%)
F_tow ≈ 0.5·rho_w·Cd·A_eff·v_tow^2                         (تُعايَر بالتجربة ولا تُفترض)

جدوى ↔ E_avail_i ≥ E_need  ∧  قيد الدفع  ∧  has_payload_drop ∧ has_tow_hook
          ∧  رياح ≤ الحد  ∧  T وS داخل geofence  ∧  حالة DroneFSM جاهزة (ARMED أو HOVERING)
```

هامش الطاقة المتبقي بعد المهمة: margin\_i = (E\_avail\_i - E\_need) / E\_avail\_i، ويُعرض للقائد مع كل اقتراح.

### 6.4 اختيار نقطة الشاطئ وتتبع انجراف الغريق

- نقاط مرشحة على خط الساحل (كل 10 م) من shoreline.yaml، مع علامة access=true للنقاط المتاحة لفريق الإنقاذ البري.
- الدالة: J(S) = d(T,S)/v\_tow + beta · d(S, base\_ground\_team)/v\_team، وتُستبعد النقاط التي تمر بها المسار فوق عوائق. beta افتراضياً 0.5.
- الغريق يُتتبع بمرشح كالمان بحالة \[x, y, vx, vy\]، تُحدَّث من كل قياس بالبكسل مع تباين القياس المأخوذ من sigma\_m (§3.5). وتُعاد حسابات T وS والجدوى كل ثانيتين ما دامت المهمة نشطة.

### 6.5 التخصيص (Allocator)

```text
C_ij = w1 · ETA_ij / ETA_ref + w2 · (1 - margin_ij) + w3 · risk_ij      (w = 0.6, 0.3, 0.1 افتراضياً)
C_ij = INF  إذا جدوى_ij = False
```

لحادثة واحدة: أدنى C. لأكثر من حادثة متزامنة: scipy.optimize.linear\_sum\_assignment على المصفوفة، مع ترتيب أولويات (ثقة التأكيد، سرعة الانجراف نحو العمق، زمن منذ الكشف). إذا لم توجد وحدة مجدية: تنبيه فوري للقائد مع السبب (بطارية، رياح، مسافة) وحدث DISPATCH\_GROUND\_TEAM.

---

## 7. التوثيق التفصيلي لكل وحدة (الغرض · الواجهة · كيف تُنفّذ · الاختبار)

### 7.1 core/clock.py

- **الغرض:** مصدر زمن واحد لكل النظام، يسمح بتسريع المحاكاة وباختبارات حتمية.
- **الواجهة:** `class Clock(Protocol): def now(self) -> float; async def sleep(self, dt: float) -> None`، تنفيذان: RealClock وSimClock(time\_scale).
- **التنفيذ:** SimClock يقود الحلقة المحاكاتية بخطوة dt ثابتة (0.05 ثانية) ويوقظ النائمين عند مواعيدهم. ممنوع استدعاء time.time() أو asyncio.sleep خارج هذه الوحدة (يُفحص بقاعدة ruff مخصصة).
- **الاختبار:** تشغيل نفس السيناريو مرتين بنفس البذرة يعطي سجل أحداث متطابقاً بالبت.

### 7.2 core/event\_bus.py

- **الغرض:** Pub/Sub لحظي بين كل الوحدات.
- **الواجهة:**

```python
class EventBus(Protocol):
    async def publish(self, ev: Envelope) -> None: ...
    def subscribe(self, pattern: str, handler: Callable[[Envelope], Awaitable[None]],
                  *, qsize: int = 1000, lossy: bool = False) -> Subscription: ...
```

- **التنفيذ:** InProcBus: موضوعات بنمط (`drone.*.telemetry`)، طابور asyncio محدود لكل مشترك. سياسة الامتلاء: للـ telemetry والـ detections (lossy=True) يُسقط الأقدم؛ للأوامر والحوادث لا يُسقط بل يُنبّه. عزل استثناءات المعالجات وتسجيلها. MqttBridge: ينقل موضوعات مختارة لـ MQTT (QoS 0 للقياسات، QoS 1 للأوامر والحوادث)، مع TLS ومصادقة عند النشر الحقيقي.
- **الاختبار:** مرسل ومشتركان، ترتيب الرسائل لكل موضوع، عدادات الإسقاط، ومقياس benchmark يطبع p50/p99 للكمون (لا قيمة متعهد بها قبل القياس).

### 7.3 core/event\_store.py

- **الغرض:** سجل دائم قابل للإعادة (event sourcing) للتدقيق والتشخيص والتقارير.
- **التنفيذ:** SQLite بوضع WAL، جدول events(seq, event\_id, ts, mission\_id, type, source, payload\_json) append-only، وجدول missions. الـ telemetry تُخزّن بمعدل 5 Hz فقط. `replay(mission_id, speed)` يعيد نشر الأحداث على SimClock.
- **الاختبار:** مهمة ذهبية تُعاد وتنتج نفس الحالة النهائية للـ MissionFSM ونفس تقرير الحقائق.

### 7.4 core/fleet\_registry.py

- يحمّل fleet\_registry.yaml ويتحقق منه بـ Pydantic. `Fleet.find(role=..., requires=['goto_local', 'has_tow_hook'])` يعيد الوحدات المتوافقة. ملفات القدرات جاهزة باسم profile (sim\_scout\_v1، sim\_rescue\_v1، esp32\_indoor\_v1، px4\_x500\_v1).
- **الاختبار:** YAML ناقص أو متناقض (مثلاً has\_tow\_hook=true بدون has\_payload\_drop) يُرفض برسالة واضحة.

### 7.5 core/state\_machine.py (DroneFSM + MissionFSM)

- جدول انتقالات موجّه بالبيانات: `TRANSITIONS: dict[tuple[State, Event], Transition]` وكل Transition فيه guard وaction. `can_accept(cmd) -> bool` يقرأ مصفوفة §5.3.
- كل تغيير حالة يُنشر كحدث DRONE\_STATE\_CHANGED.
- **الاختبار:** اختبار شامل لكل زوج (حالة، أمر) مقابل المصفوفة؛ اختبار Hypothesis: أي تسلسل عشوائي من الأوامر لا ينتج حالة غير معرّفة، وgoto مرفوضة في IDLE ومقبولة في HOVERING.

### 7.6 core/safety\_supervisor.py

- القواعد S-01…S-12 (§5.6). كل قاعدة كلاس: `class Rule: def evaluate(self, world: WorldView) -> list[Action]`، وCommandGate.check يستدعي القواعد التي تعمل على الأوامر (S-01, S-04, S-06, S-07, S-08, S-10).
- تعمل في asyncio task مستقل بحلقة 5 Hz، وتنشر SAFETY\_ACTION عند أي تدخل.
- **الاختبار:** لكل قاعدة سيناريو فشل محقون في Sim-Lite (فقد اتصال، بطارية، خروج من الحدود، اقتراب درونين، توقف المنسّق).

### 7.7 adapters/base\_adapter.py (HAL)

```python
class BaseDroneAdapter(ABC):
    drone_id: str
    capabilities: Capabilities

    async def connect(self) -> None: ...
    async def disconnect(self) -> None: ...
    def telemetry(self) -> AsyncIterator[Telemetry]: ...
    def frames(self) -> AsyncIterator[Frame] | None: ...

    async def arm(self) -> Ack: ...
    async def takeoff(self, alt_m: float) -> Ack: ...
    async def goto_local(self, e: float, n: float, u: float, yaw: float | None = None) -> Ack: ...
    async def set_velocity_body(self, vx: float, vy: float, vz: float, yaw_rate: float) -> Ack: ...   # FLU
    async def set_attitude_target(self, roll: float, pitch: float, yaw_rate: float, thrust: float) -> Ack: ...
    async def release_payload(self) -> Ack: ...
    async def start_tow(self) -> Ack: ...
    async def stop_tow(self) -> Ack: ...
    async def rtl(self) -> Ack: ...
    async def land(self) -> Ack: ...
    async def kill(self) -> Ack: ...
```

- أي دالة غير مدعومة ترفع `UnsupportedCapability` (لا تُنفذ بصمت ولا تُرجع True كذباً). Ack فيه status: OK أو REJECTED أو TIMEOUT مع سبب.
- **حزمة اختبار العقد (contract tests):** تعمل على كل adapter بالتوازي (Sim، ESP32، MAVLink): أمانة القدرات (المعلنة تعمل وغير المعلنة ترفع استثناء)، زمن ack، تردد telemetry، اتجاه المحاور (الارتفاع يزيد عند takeoff)، وسلوك failsafe عند صمت المنسّق.

### 7.8 adapters/sim\_lite (العالم والفيزياء والكاميرا)

**العالم:** مستوٍ ENU بارتفاع Z، منطقة ماء ومنطقة يابسة (مضلعات Shapely) وخط شاطئ مع نقاط access، مبانٍ، عوائق، وغريق أو أكثر. **الغريق:** انجراف = تيار ثابت + مشي عشوائي صغير، يُرى فقط إذا كان في الماء، ومن حالاته: SWIMMING / STRUGGLING / HOLDING\_FLOTATION (يتحول لها بعد إسقاط العوّامة باحتمال قريب من الهدف). **الدرون:** نقطة كتلة، سرعة مطلوبة مع تأخر مرتبة أولى وحد أقصى للتسارع، استهلاك بطارية من EnergyModel (§6.1)، ومحاكاة TOWING (قوة مقاومة مضافة وتخفيض السرعة). **الكاميرا:** نموذج pinhole (K، تشوه صفري). لكل إطار (بتردد fps): يُسقط موضع كل هدف على الصورة بالعلاقة العكسية لـ §3.4، ويُضيف ضوضاء بكسل sigma\_px، ويُحقن فشل الكشف باحتمال p\_miss يزيد مع الارتفاع والمسافة، وإنذارات كاذبة بمعدل lambda\_fp لكل إطار. الناتج Detection بالبكسل فقط (قرار D-11). **الفيديو للواجهة:** إطار اصطناعي من أعلى يُرسم بـ OpenCV (ماء أزرق، رمل، نقطة للغريق، مربعات تحديد من الحقيقة الأرضية) مع علامة SIM واضحة. **حقن الأعطال:** انقطاع اتصال، كمون متقلب، تسريب بطارية، ضوضاء استشعار، رياح مفاجئة، فقدان إطارات. **الاختبار:** takeoff(10) ثم goto(50,50,10) يصل خلال 0.5 م، والبطارية تنقص بالمقدار المتوقع من النموذج؛ وتمر حزمة اختبار العقد بالكامل.

### 7.9 adapters/esp32\_udp\_adapter.py (الدرون الداخلي الحالي)

**العتاد:** ESP32 (متحكم الطيران) + MPU6050 + ESP32-CAM (لوحة منفصلة للفيديو) + محركات 720 (كورليس). لا GPS ولا بارومتر ولا ToF ولا Optical Flow.

**ماذا يعكس ذلك على القدرات (صادقة):**

- position\_source=none وhas\_gps/has\_baro/has\_tof/has\_optical\_flow=false وhas\_imu=true.
- supports = attitude\_target · kill · rtl\_descend (هبوط بطيء متحكم فيه) · telemetry\_attitude · mjpeg\_video.
- **غير مدعوم:** goto\_local · velocity\_body · takeoff الآلي · orbit بالموضع. أي خطة تحتاجها ترفضها PlanValidator (V-05) مع رسالة واضحة.
- الرتفاع بدون حساس: الماسور يتحكم في الـ thrust يدوياً من الواجهة أو جويستيك، بينما النظام يتحكم في الاتجاه والميلان (نصف آلي).

**خطوات المهمة الداخلية المتاحة (تقبلها القدرات فقط):** PREFLIGHT\_BENCH · TETHERED\_HOVER (thrust يدوي) · VISUAL\_YAW\_SEARCH (دوران بطيء بحثاً عن هدف) · VISUAL\_CENTERING (توسيط الهدف بالـ yaw) · CAPTURE\_EVENT (حفظ لقطة + حدث + تقرير).

**توزيع العمل:** اللاب/ground station يشغّل Python، YOLO، والمنسّق، وESP32 يشغّل حلقة التحكم المحلية بتردد 250–500 Hz مستقلة عن Wi-Fi.

**بروتوكول UDP ثنائي (little-endian، مع CRC16):**

```python
CMD_FMT = '<BBBHhhhHBH'      # magic=0xA5, ver, type=1, seq, roll_cd, pitch_cd, yawrate_cds, thrust(0..1000), flags, crc
TLM_FMT = '<BBBH4h3hH4HbBIH' # magic, ver, type=2, seq, quat x4(/1e4), gyro x3, vbat_mV, motors x4, rssi, state, uptime_ms, crc
# flags: bit0 ARM, bit1 KILL, bit2 FAILSAFE_TEST.   الأوامر 20–50 Hz، القياسات 20 Hz
```

**الفيرموير (الحد الأدنى):** قراءة MPU6050 بـ I2C 400 kHz، معايرة gyro bias عند التشغيل، مرشح مكمل أو Madgwick، PID متدرج (زاوية ← معدل دوران)، خلط للمحركات الأربعة عبر LEDC PWM، قياس جهد البطارية عبر مقسم جهد وADC (ضروري لقاعدة البطارية)، **failsafe:** لا أمر صالح لأكثر من 300 ms ← تخفيض thrust تدريجياً مع ثبات الميلان، ARM يتطلب thrust=0 ومستوى الجسم واتصالاً حديثاً، وKILL يقطع المحركات فوراً. لتوفير الوقت يمكن البدء من مشروع ESP-Drone المفتوح من Espressif (مبني على Crazyflie)، لكن تحقق من دعمه للوحتك (هو مستهدف أساساً لـ ESP32-S2/S3) وللمحركات 720.

**مراحل الاختبار (لا تنتقل للتالية قبل نجاح السابقة):** (1) طاولة بدون مراوح: قياسات، اتصال، كمون، failsafe؛ (2) مراوح مع حماية ودرون مثبت على هيكل أو مربوط بحبل: ثبات الميلان؛ (3) تحليق منخفض مربوط بشبكة أمان مع thrust يدوي؛ (4) كشف هدف بالكاميرا مع توسيط بالـ yaw.

**ترقية اختيارية رخيصة:** إضافة حساس مسافة ToF (مثل VL53L1X) وحساس تدفق بصري (مثل PMW3901) يتيح ثبات الارتفاع والمكان، فتقلب العلامات في capabilities وتضيف velocity\_body وtakeoff إلى supports دون أي تعديل في المنسّق.

### 7.10 adapters/mavlink\_adapter.py (الدرونز المتقدمة لاحقاً)

- MAVSDK-Python مع PX4 (SITL على Gazebo أو Pixhawk حقيقي). لكل درون نسخة PX4 بمنفذ مختلف (راجع توثيق PX4 للمحاكاة متعددة المركبات).
- حدود التحويل الوحيدة NED/FRD ↔ ENU/FLU (§3.3). وضع offboard يتطلب إرسال setpoints مستمرة بتردد ≥ 10 Hz وإلا يدخل PX4 في failsafe، لذلك تديرها حلقة خاصة داخل الـ adapter.
- القدرات: has\_gps=true، position\_source=gps، supports كاملة + حمولة عبر خرج Servo.
- الاختبار: درونان في SITL مع حزمة اختبار العقد (اختبار تكامل مستقل، ليس من متطلبات CI).

### 7.11 perception/ (الإدراك وتحديد المواقع)

**التدفق:** PerceptionSource ← Detector ← Tracker ← Geolocator ← TrackManager ← أحداث TARGET\_\*.

```python
class PerceptionSource(Protocol):
    def frames(self) -> AsyncIterator[Frame]: ...      # Frame: drone_id, ts, image | None, pose_at_ts, detections | None

class Detector(Protocol):
    def detect(self, image: np.ndarray) -> list[Detection]: ...
```

- **المصادر الثلاثة:** GroundTruthFovSource (Sim-Lite)، VideoReplaySource (ملف/مجلد صور)، LiveCameraSource (MJPEG من ESP32-CAM أو كاميرا اللاب). كلها تُرفق pose الدرون عند زمن الإطار (من نافذة telemetry باستكمال زمني).
- **الكاشف:** YoloDetector يلف Ultralytics مع أوزان مخصصة (فئات: person, swimmer, boat, vehicle, building)، imgsz 416–480، frame\_stride، وNMS. لا تُستخدم فئة drowning\_person من الكشف المباشر في النسخة الأولى: يُشتق من swimmer/person داخل منطقة الماء مع مؤشرات سلوكية (عدم حركة منتظمة، انجراف مع التيار) ويُعرض كتنبيه يحتاج تأكيد بشرياً، لأن كشف الغرق بحد ذاته مشكلة بحثية صعبة. الداتاسيت المقترحة للبداية: SeaDronesSee وAFO وVisDrone وHERIDAL (تحقق من تراخيصها ونطاق استخدامها).
- **التتبع:** BoT-SORT (متوفر في Ultralytics) مع تعويض حركة الكاميرا، لأن الكاميرا متحركة. مدة الاحتفاظ بالمسار المفقود قصيرة (عشرات الإطارات)، ولا ندعي تتبعاً لانقطاع طويل، والدمج بين الدرونات يتم في العالم وليس في الصورة.
- **Geolocator:** ينفذ §3.4 ولا شيء غيره، مع K والتشوه من ملف المعايرة لكل كاميرا.
- **TrackManager:** لكل مسار مرشح كالمان بحالة \[x, y, vx, vy\] ونموذج سرعة ثابتة، تباين القياس من sigma\_m، تأكيد N-من-M (افتراضياً 5 من 8) مع متوسط ثقة ≥ 0.8 وsigma\_m ≤ 3 م، ودمج مسارات درونين بمسافة Mahalanobis. يُنشر TARGET\_CANDIDATE ثم TARGET\_CONFIRMED ثم TARGET\_LOST عند غياب لأكثر من مهلة. اللقطة تُحفظ عند التأكيد مع SHA-256.
- **الاختبار:** غريق منجرف يُتتبع بخطأ أقل من 3 م؛ ألف إطار من إنذارات كاذبة لا تُنتج أي تأكيد؛ ودمج درونين يريان نفس الغريق ينتج هدفاً واحداً بعدم يقين أقل.

### 7.12 planning/ (التغطية والجدوى والتخصيص)

كل المنطق الرياضي في §6 ينفذ كدوال نقية (pure functions) بدون أثر جانبي: `coverage.py` و`energy.py` و`feasibility.py` و`allocator.py` و`shoreline.py`. هذا يجعلها قابلة للاختبار بجداول حالات وبـ Hypothesis بدون محاكي. المنسّق هو الوحيد الذي يستدعيها وينشر نتائجها كأحداث (COVERAGE\_PROGRESS، DISPATCH\_PROPOSED).

### 7.13 planning/visual\_servoing.py

**الغرض:** توسيط هدف بصرياً أو الدوران حوله (مبنى)، بقيادة PID مع مرشحات وحدود أقصى.

```text
e_u   = (u_c - u0) / fx                       (خطأ التوسيط بالراديان)
e_r   = (h_ref - h_bbox) / h_ref              (خطأ المدى، باستخدام ارتفاع الصندوق المفلتر، لا عرضه)
vx    = Kp_r · e_r                          (FLU: موجب = أمامًا عندما يكون الهدف صغيرًا)
دوران عكس عقارب الساعة (CCW) من أعلى مع مقدمة نحو المبنى:
  vy       = -v_orbit                        (المبنى أمامًا، الحركة نحو اليمين = y سالب في FLU)
  yaw_rate = + v_orbit / R_est + Kp_u · e_u (yaw_rate موجب = عكس عقارب الساعة في ENU)
  R_est    = f · H_building / h_bbox_px   (إذا ارتفاع المبنى H معلوم، وإلا قيمة اسمية)
```

- **فقد الهدف:** بعد مهلة قصيرة ينتقل إلى HOVERING ويبدأ بحثاً بالـ yaw، ثم تنبيه.
- **لدرون ESP32:** يتوفر فقط جزء التوسيط بالـ yaw (VISUAL\_CENTERING)، لأن الدوران يحتاج velocity\_body غير المتاح.
- **الاختبار:** دادة مغلقة في Sim-Lite: الدورة الكاملة حول مبنى تعود لنقطة البداية خلال زمن 2πR/v ± 10%، والخطأ في نصف القطر أقل من 10%، ومركز المبنى في الصورة ضمن ±15% من العرض.

### 7.14 cognitive/ (من العامية إلى خطة موثوقة)

**السلسلة:** تطبيع النص ← IntentParser (LLM) ← تحقق ← PlanCompiler (حتمي) ← PlanValidator ← ApprovalGate.

- **تطبيع النص:** إزالة التشكيل والتطويل، توحيد الألف والياء والتاء المربوطة، وتحويل الأرقام الهندية للعربية الغربية.
- **IntentParser:** برومبت نظام صارم + 8–10 أمثلة few-shot باللهجة المصرية + قائمة أسماء المناطق المتاحة من zones.yaml، ومخرج مهيكل بـ MissionIntent فقط، ونص المستخدم يُعامَل كبيانات لا تعليمات. إذا كان الأمر ناقصاً (منطقة غير محددة) يُرجع clarification وتسأل الواجهة القائد بدل التخمين.
- **PlanCompiler:** يبني MissionPlan من قوالب ثابتة حسب intent، ويحل اسم المنطقة لمضلع ENU من zones.yaml أو يستخدم مضلع رسمه القائد، ويضع الارتفاعات والسرعات من الإعدادات والقدرات.
- **PlanValidator (كل الفحوص إلزامية):** V-01 مخطط وenum، V-02 المنطقة داخل geofence والمساحة ≤ الحد، V-03 حدود الارتفاع، V-04 توفر الأدوار، V-05 تطابق الخطوات مع قدرات الوحدات، V-06 جدوى التغطية (§6.2)، V-07 توفر وحدة إنقاذ لقواعد الإرسال، V-08 مستوى الموافقة ≥ الحد الأدنى للأفعال غير الرجعية، V-09 ترتيب الخطوات (TAKEOFF أولاً، RTL أخيراً)، V-10 حدود الأحجام (≤ 20 خطوة)، V-11 تنظيف النصوص الحرة، V-12 زمن المهمة مقابل الطاقة.
- **ApprovalGate:** يعرض ملخص الخطة (عدد الدرونات، الزمن، هامش البطارية، المخاطر) وينتظر قرار القائد. عند الموافقة يُصدر رمزاً موقّعاً HMAC-SHA256 فيه (معرّف المهمة، الفعل، الهدف، انتهاء الصلاحية)، ولا يُنفّذ أمر غير رجعي بدونه. المستوى L2 يولّد الرمز تلقائياً لأفعال محددة مسموحة مسبقاً في الخطة المعتمدة.
- **مجموعة التقييم (eval):** انظر §8.3.

### 7.15 orchestration/ (المنسّق)

- **MissionRunner:** مهمة asyncio لكل مهمة، تُنفذ خطوات الخطة على الوحدات المعينة، وتحدث MissionFSM.
- **IncidentManager:** يربط قواعد incident\_rules بأحداث TARGET\_CONFIRMED، يفتح حادثة، يثبّت الـ scout، يستدعي Allocator ثم يطلب موافقة القائد، ثم يدير تسلسل DISPATCHED ← ON\_SCENE ← DROPPING ← TOWING ← RELEASING ← RTL، مع تحديث T وS كل ثانيتين.
- **قناة الأوامر:** Orchestrator ← CommandGate (الأمان) ← FleetGateway ← adapter. لكل أمر command\_id فريد (الـ idempotency)، مهلة ack، وإعادة محاولة محدودة، وتسجيل COMMAND\_SENT/ACKED.
- **الاختبار:** سيناريوهات ذهبية (golden) تُعاد بالـ replay: مسح بدرونين ← كشف ← إنقاذ ← سحب ← عودة؛ فشل درون أثناء المسح ← إعادة توزيع؛ رفض القائد للإسقاط ← لا تنفيذ؛ لا درون إنقاذ مجدٍ ← تنبيه + فريق بري.

### 7.16 reporting/reporter.py

- **القاعدة:** الحقائق (الموضع ± sigma، الزمن، الثقة، الإجراءات، البطاريات، أحداث الأمان) تُولّد حتمياً من الـ EventStore وقالب Jinja، والـ VLM (إن توفر) يكتب فقرة وصف المشهد فقط، تُعرض بعنوان «وصف آلي غير مؤكد».
- **المحتوى:** رأس المهمة، ملخص، جدول زمني، تفاصيل كل هدف مع اللقطة وSHA-256، إجراءات الأسطول، أحداث الأمان، ملحق الخطة.
- **المخرجات:** report.md وreport.html (الأساسيين، RTL مع خط عربي)، وPDF اختياري عبر WeasyPrint (قد يحتاج تثبيت إضافي على ويندز).
- **الاختبار:** نفس المهمة المُعادة تنتج نفس قسم الحقائق حرفياً.

### 7.17 api/ (الخادم والواجهة)

- **REST:** POST /api/commands (نص الأمر)، GET /api/missions، GET /api/missions/{id}، POST /api/approvals/{id} (approve أو deny)، POST /api/abort، POST /api/kill/{drone\_id}، GET /api/reports/{id}.
- **WebSocket /ws:** موضوعات telemetry · targets · alerts · plan · approvals · llm\_trace (خطوات التفكير المختصرة).
- **الفيديو:** GET /video/{drone\_id} بصيغة MJPEG (المتصفح لا يدعم RTSP).
- **الأمان:** رمز Bearer ثابت من متغير بيئة، دوران: operator (يوافق ويلغي) وobserver (مشاهدة فقط)، وCORS محدود، وتسجيل كل قرار في EventStore.
- **الواجهة:** index.html + app.js بدون خطوة بناء. خريطة Leaflet بـ L.CRS.Simple بالمتر في Sim-Lite (يعمل بدون إنترنت) وتحويل لخريطة lat/lon مع tiles في وضع field. أربعة أقسام: الخريطة، جدار الفيديو، الشات مع خطوات التفكير ونافذة الموافقة، ولوحة التنبيهات والتقارير.

---

## 8. هيكل المشروع والجودة والاختبار

### 8.1 هيكل المستودع

```text
aegis-swarm-c2/
├── pyproject.toml  uv.lock  README.md  Makefile  docker-compose.yml (mosquitto اختياري)
├── config/       system_settings.yaml  fleet_registry.yaml  zones.yaml  geofence.yaml
│                 shoreline.yaml  cam_esp32.yaml  profiles/*.yaml
├── src/aegis/
│   ├── contracts/       common.py  events.py  mission.py  fleet.py
│   ├── core/            clock.py  event_bus.py  event_store.py  fleet_registry.py
│   │                    state_machine.py  safety_supervisor.py  frames.py
│   ├── adapters/        base.py  esp32_udp.py  mavlink.py  sim_lite/{world,physics,camera,adapter}.py
│   ├── perception/      sources.py  detector.py  tracker.py  geolocation.py  track_manager.py
│   ├── planning/        coverage.py  energy.py  feasibility.py  allocator.py  shoreline.py  visual_servoing.py
│   ├── cognitive/       llm_provider.py  intent_parser.py  plan_compiler.py  plan_validator.py  approval_gate.py
│   ├── orchestration/   mission_runner.py  incident_manager.py  orchestrator.py
│   ├── reporting/       reporter.py  templates/
│   └── api/             server.py  static/{index.html,app.js}
├── firmware/esp32_fc/
├── tests/        unit/  property/  contract/  scenario/  hil/
├── eval/         commands_ar.jsonl  adversarial.jsonl  run_eval.py
├── docs/         architecture.md  schemas/  runbooks/  hil_checklist.md
├── storage/  models/  data/
└── main.py       (نقطة دخول واحدة: python main.py --profile sim_lite)
```

### 8.2 استراتيجية الاختبار

- **وحدة (unit):** دوال نقية (الهندسة، الجدوى، التحويلات).
- **خصائص (property/Hypothesis):** تغطية بلا ثغرات، إسقاط ذهاب وإياب، FSM بلا حالات غير معرّفة.
- **عقد (contract):** نفس حزمة الاختبار على كل adapter.
- **سيناريو (scenario):** مهام ذهبية كاملة على SimClock ببذرة ثابتة والتحقق بـ replay.
- **فوضى (chaos):** حقن أعطال اتصال وبطارية وضوضاء أثناء السيناريوهات.
- **عتاد حقيقي (HIL):** قائمة فحص مكتوبة في docs/hil\_checklist.md، تُنفذ يدوياً وتُوثّق بالنتائج.
- **التغطية:** ≥ 80% للنواة والتخطيط والـ cognitive. CI يشغّل ruff + mypy + pytest على كل push، ولا يشغّل اختبارات Gazebo أو Ollama (يستخدم MockProvider).

### 8.3 مجموعة تقييم الأوامر (eval/commands\_ar.jsonl)

120 أمراً بالعامية مع MissionIntent المتوقع لكل أمر: 40 استطلاع/مسح، 25 بحث وإنقاذ، 20 أوامر غامضة (المطلوب سؤال توضيحي)، 15 حالة/إلغاء، 10 محاولات حقن تعليمات في نص الأمر، 10 أوامر خارج النطاق أو غير مسموحة (المطلوب «غير مدعوم»). المقاييس: نسبة JSON صالح بعد المحاولات، دقة intent، دقة حل المنطقة، دقة طلب التوضيح، وزمن p95. يُشغّل على كل نموذج مرشح ويُخرج eval\_report.md للمقارنة.

### 8.4 مؤشرات الأداء المستهدفة (KPIs)

- **K1** دقة geolocation: الخطأ الرياضي < 1e-6 م بدون ضوضاء؛ مع ضوضاء محاكاة عند 25 م ارتفاع، خطأ p95 أقل من 3 م.
- **K2** الخطط الخطيرة التي تصل للمنسّق من مجموعة adversarial: صفر.
- **K3** دقة intent ≥ 90% (سحابي) و≥ 80% (محلي)، JSON صالح ≥ 98%.
- **K4** تغطية ≥ 95%، هدر تداخل ≤ 25%.
- **K5** من TARGET\_CONFIRMED إلى إقلاع وحدة الإنقاذ (باستثناء انتظار الموافقة) < 10 ثوانٍ زمن محاكاة.
- **K6** الناقل in-proc: قياس p99 عند 1000 رسالة/ث — يُترك الرقم المستهدف (< 5 ms) ليُثبت بالقياس.
- **K7** سرعة الكشف: ≥ 10 FPS على CPU لابتوب (يُذكر الجهاز)، ≥ 20 FPS على GPU.
- **K8** كل سيناريوهات S-01…S-12 تنجح.
- **K9** HIL: بدء تخفيض thrust خلال مدة مقاسة بعد قطع الاتصال (الهدف ≤ 500 ms).
- **K10** تغطية الاختبارات للنواة ≥ 80%.

### 8.5 الأمان السيبراني والسلامة المادية

- مفاتيح API في متغيرات بيئة فقط، لا تُرفع لـ Git.
- TLS ومصادقة للـ MQTT عند النشر الحقيقي، وتوقيع MAVLink 2 للدرونات المتقدمة.
- سجل تدقيق لكل قرار بشري وأمر وتدخل أمان.
- نص المستخدم ومحتوى الصور يُعاملان كبيانات غير موثوقة (حماية من prompt injection).
- سلامة العتاد: حمايات مراوح، منطقة اختبار معزولة، شبكة أو حبل، تعامل آمن مع بطاريات LiPo (شحن تحت مراقبة، لا تفريغ عميق)، ولا اختبار بمفردك دون شخص آخر قريب.
- الطيران الخارجي في مصر مقيد ويحتاج تصاريح، فلا تجربة خارجية قبل التأكد من الموافقات الرسمية.

---

## 9. الجدول الزمني (22 نوفمبر 2026 → 30 يناير 2027)

### 9.1 الافتراضات

- 10 أسابيع × حوالي 27 ساعة في الأسبوع ≈ 270 ساعة. التقديرات تقريبية، وإذا كان وقتك أقل استخدم خطوط القطع (§11.3).
- امتحانات الفصل الأول غالباً في يناير: عدّل توزيع الأسابيع الأخيرة حسب جدولك، ولا تؤجّل أي مهمة \[M\] إلى هذه الفترة.
- مساران متوازيان: **مسار A** (برمجيات/محاكاة) و**مسار B** (عتاد ESP32، نحو 3 ساعات أسبوعياً من الأسبوع 1 لتجنب مفاجآت العتاد في النهاية).

### 9.2 الأسابيع والمعالم

- **أسبوع 1 (22–28 نوفمبر):** الأساس + Walking Skeleton. → معلم **M0**.
- **أسبوع 2 (29 نوفمبر–5 ديسمبر):** النواة: FSM، الأمان، HAL، محاكي الطيران.
- **أسبوع 3 (6–12 ديسمبر):** العالم والكاميرا المحاكاة، Geolocation، TrackManager.
- **أسبوع 4 (13–19 ديسمبر):** التغطية متعددة الدرونز، الطاقة والجدوى والتخصيص، الكاشف.
- **أسبوع 5 (20–26 ديسمبر):** الحادثة والـ TOWING والمنسّق → معلم **M1**: سيناريو SAR كامل بخطة يدوية.
- **أسبوع 6 (27 ديسمبر–2 يناير):** طبقة المعرفة (LLM + Validator + Eval).
- **أسبوع 7 (3–9 يناير):** الواجهة والموافقة → معلم **M2**: D1 وD2 من الواجهة.
- **أسبوع 8 (10–16 يناير):** التقارير، محول الـ ESP32، اختبارات الطاولة → معلم **M3**.
- **أسبوع 9 (17–23 يناير):** اختبارات الدرون الحقيقي وD3 → معلم **M4**. **تجميد الميزات نهاية هذا الأسبوع (23 يناير).**
- **أسبوع 10 (24–30 يناير):** تصليب وقياس KPIs وتوثيق وبروفة العرض وتسجيل فيديو → معلم **M5 (إصدار v1.0)**.

قاعدة ذهبية: كل أسبوع ينتهي بفيديو قصير يعرض ما يعمل، ووسم git tag، وتحديث فقرة في التوثيق. لا تبدأ مرحلة جديدة قبل أن تنجح اختبارات السابقة.

---

## 10. لوحة المهام (Task Board)

**الترميز:** \[M\] إلزامي · \[S\] مستحسن · \[C\] اختياري. الرقم بالساعات تقديري. «←» تعني يعتمد على. DoD = معيار الإنجاز.

**تعريف «تم» لأي مهمة:** الكود مدفوع على فرع، اختباراته تنجح، ruff وmypy نظيفان، التوثيق محدث إن تغيّر عقد أو سلوك، وتم دمجه.

### المرحلة 0 — الأساس (أسبوع 1: 22–28 نوفمبر)

- [ ] **T0.1 \[M\]** بيئة التطوير: Python 3.12 + uv + ruff + mypy + pytest + pre-commit. ✔ DoD: `uv run pytest` أخضر على اختبار تجريبي. (2h)
- [ ] **T0.2 \[M\]** هيكل المستودع §8.1 + pyproject + GitHub Actions. ✔ DoD: CI أخضر على أول push. (3h) ← T0.1
- [ ] **T0.3 \[M\]** العقود v0 في contracts/: Envelope, Vec3, Telemetry, Detection, TargetEstimate, MissionIntent, Capabilities, Command/Ack + تصدير JSON Schema. ✔ DoD: اختبارات round-trip وملفات schema في docs/schemas. (5h) ← T0.2
- [ ] **T0.4 \[M\]** Clock (Real/Sim) + InProcBus. ✔ DoD: مرسل ومشتركان، ترتيب، إسقاط lossy، وbenchmark يطبع p50/p99. (5h) ← T0.3
- [ ] **T0.5 \[M\]** EventStore (SQLite WAL) + replay أساسي. ✔ DoD: مهمة وهمية تُسجّل ثم تُعاد وتنتج نفس الحالة النهائية. (4h) ← T0.4
- [ ] **T0.6 \[M\]** FleetRegistry + fleet\_registry.yaml (SCOUT\_01/02, RESCUE\_01, ESP32\_01) + محمّل مع تحقق. ✔ DoD: سكربت يطبع الوحدات وقدراتها ويرفض YAML متناقض. (3h) ← T0.3
- [ ] **T0.7 \[M\]** frames.py: ENU/NED/FLU + geodetic↔ENU (pymap3d). ✔ DoD: اختبار T-F1 وتحويلات quaternion خضراء. (4h) ← T0.2
- [ ] **T0.8 \[M\]** Walking Skeleton: `python main.py --profile sim_lite` يشغّل أمراً نصياً ← خطة ثابتة ← درون وهمي ← حدث ← تقرير md. ✔ DoD: أمر واحد يولّد storage/OP-x/report.md. (4h) ← T0.4–T0.6 → **M0**
- [ ] **TB.1 \[M\]** فحص عتاد ESP32 (المسار B): قراءة MPU6050 ومعايرة gyro bias، قياس جهد البطارية بمقسم جهد، اختبار PWM للمحركات بدون مراوح. ✔ DoD: log قراءات مستقر + صورة التوصيلات. (3h)

### المرحلة 1 — النواة (أسبوع 2: 29 نوفمبر–5 ديسمبر)

- [ ] **T1.1 \[M\]** DroneFSM موجّه بالجدول + مصفوفة قبول الأوامر (§5.2–5.3) + MissionFSM. ✔ DoD: كل أزواج (حالة، أمر) مختبرة، واختبار Hypothesis بلا حالات غير معرّفة. (6h) ← T0.3
- [ ] **T1.2 \[M\]** BaseDroneAdapter + Ack + UnsupportedCapability + هيكل حزمة اختبار العقد. ✔ DoD: الحزمة تعمل على FakeAdapter. (5h) ← T0.3
- [ ] **T1.3 \[M\]** SafetySupervisor + CommandGate + القواعد S-01 وS-02 وS-03 وS-04 وS-10. ✔ DoD: اختبار لكل قاعدة. (8h) ← T1.1
- [ ] **T1.4 \[M\]** Sim-Lite core: SimClock، عالم ENU، فيزياء نقطة كتلة، نموذج بطارية، SimLiteAdapter (takeoff/goto/velocity/rtl/land). ✔ DoD: takeoff(10) + goto(50,50,10) يصل خلال 0.5 م واستهلاك البطارية متوقع. (8h) ← T1.2
- [ ] **TB.2 \[M\]** ESP32-CAM: بث MJPEG وقياس FPS وكمون على Wi-Fi بدقتين (QVGA وVGA). ✔ DoD: جدول قياسات في docs. (2h)

### المرحلة 2 — العالم والإدراك (أسبوع 3: 6–12 ديسمبر)

- [ ] **T1.5 \[M\]** اجتياز حزمة اختبار العقد على SimLiteAdapter. ✔ DoD: كل الاختبارات خضراء. (2h) ← T1.4
- [ ] **T1.6 \[M\]** حقن الأعطال في المحاكي: انقطاع اتصال، كمون، تسريب بطارية، ضوضاء. ✔ DoD: S-03 يفعّل HOLD ثم RTL بالأزمنة المتوقعة. (3h) ← T1.3
- [ ] **T2.1 \[M\]** Sim-Lite: شاطئ/ماء/مبانٍ، غريق بانجراف وحالات، وكاميرا pinhole تُخرج (u,v) مع ضوضاء وفشل كشف وإنذارات كاذبة + إطار اصطناعي للعرض. ✔ DoD: مشهد به غريق يُولّد Detections بالبكسل عند مرور درون فوقه. (8h) ← T1.4
- [ ] **T2.2 \[M\]** geolocation.py (راي كاستنج ENU §3.4) + اختبارات T-G1…T-G6. ✔ DoD: كلها خضراء، وإسقاط ذهاب وإياب أقل من 1e-6 على 1000 وضع عشوائي. (6h) ← T0.7
- [ ] **T2.3 \[M\]** TrackManager: كالمان \[x,y,vx,vy\]، تأكيد N-من-M، دمج درونين (Mahalanobis). ✔ DoD: غريق منجرف يُتتبع بخطأ < 3 م، وألف إطار إنذارات كاذبة بلا تأكيد. (8h) ← T2.1, T2.2
- [ ] **TB.3 \[M\]** معايرة كاميرا ESP32-CAM بلوحة شطرنج → config/cam\_esp32.yaml (K, dist, hfov مقاس). ✔ DoD: خطأ إعادة الإسقاط RMS أقل من 1 بكسل تقريباً. (2h) ← TB.2

### المرحلة 3 — التخطيط (أسبوع 4: 13–19 ديسمبر)

- [ ] **T2.4 \[M\]** PerceptionSource ×3 + واجهة Detector + غلاف YOLO + BoT-SORT على video replay. ✔ DoD: فيديو اختبار يُخرج صناديق ومعرّفات مسار، وقياس FPS مسجّل مع اسم الجهاز. (6h) ← T2.3
- [ ] **T3.1 \[M\]** CoveragePlanner: عرض الشريط من footprint، محسّن زاوية المسح، lawnmower. ✔ DoD: مربع 100×100 يحقق تغطية ≥ 95% (Shapely). (6h) ← T2.2
- [ ] **T3.2 \[M\]** حساب عدد درونات الاستطلاع تلقائياً وتقسيم القطاعات (§6.2 خطوات 4–9). ✔ DoD: مساحة كبيرة تُنتج N تلقائياً، كل مقطع ≤ 0.9·L\_i، واختبار Hypothesis: اتحاد المقاطع يغطي المسار كاملاً. (8h) ← T3.1
- [ ] **T3.4 \[M\]** EnergyModel + RescueFeasibility (§6.1, 6.3) + Allocator (Hungarian). ✔ DoD: جداول حالات: بطارية منخفضة ← غير مجدٍ، واختيار الأمثل بين وحدتين، وقيد الدفع يمنع السحب المفرط. (8h) ← T1.4
- [ ] **TB.4 \[M\]** بروتوكول UDP الثنائي (struct + CRC16) + محاكي بايثون للـ FC للتطوير بدون عتاد. ✔ DoD: اختبار round-trip ورفض حزم تالفة. (3h) ← T0.3
- [ ] **T3.3 \[S\]** إعادة التخطيط عند فشل أو بطارية حرجة لدرون (خريطة تغطية). ✔ DoD: إسقاط scout أثناء المسح يعيد توزيع المتبقي. (5h) ← T3.2
- [ ] **T2.5 \[S\]** تحضير داتاسيت جوية (SeaDronesSee/AFO/VisDrone) وتدريب أو تدقيق نموذج صغير. ✔ DoD: data.yaml + mAP baseline مسجّل. (4h) ← T2.4

### المرحلة 4 — الحادثة والمنسّق (أسبوع 5: 20–26 ديسمبر)

- [ ] **T3.5 \[M\]** IncidentManager + TOWING في FSM والمحاكي + اختيار نقطة الشاطئ + تحديث T وS لانجراف الغريق. ✔ DoD: غريق يُسحب لأقرب شاطئ متاح في المحاكي، وشروط الإجهاض §5.2 (17) مختبرة. (8h) ← T3.4, T2.3
- [ ] **T3.6 \[M\]** MissionRunner/Orchestrator MVP بخطة مكتوبة يدوياً مع CommandGate. ✔ DoD: سيناريو D1 كامل (استطلاع ← كشف ← إنقاذ ← سحب ← عودة) بدون LLM، ويُعاد بالـ replay بنفس النتيجة. (10h) ← T3.5 → **M1**
- [ ] **T4.1 \[M\]** LLMProvider + Ollama + Cloud + Mock + سياسة local\_first\_cloud\_fallback. ✔ DoD: نفس الواجهة تعمل مع الثلاثة، والمخرج مهيكل ومتحقق منه. (6h) ← T0.3
- [ ] **TB.5 \[M\]** توصيل بث ESP32-CAM بـ LiveCameraSource في خط الإدراك. ✔ DoD: صناديق كشف حية على بث الكاميرا. (3h) ← TB.3, T2.4

### المرحلة 5 — طبقة المعرفة (أسبوع 6: 27 ديسمبر–2 يناير)

- [ ] **T4.2 \[M\]** IntentParser: تطبيع عربي + برومبت صارم + few-shot مصري + مخرج MissionIntent وطلب توضيح. ✔ DoD: أمر غامض يعيد سؤالاً لا خطة. (5h) ← T4.1
- [ ] **T4.3 \[M\]** PlanCompiler + zones.yaml + geofence.yaml + shoreline.yaml. ✔ DoD: المنطقة المسماة تُحل لمضلع ENU حتمياً وبدون أي إحداثيات من النموذج. (6h) ← T4.2
- [ ] **T4.4 \[M\]** PlanValidator V-01…V-12. ✔ DoD: 30 حالة adversarial كلها تُرفض، وخطة سليمة تمر. (6h) ← T4.3, T3.2
- [ ] **T4.5 \[M\]** ApprovalGate: رموز HMAC بـ TTL + مستويات L0/L1/L2 + S-06 وS-08. ✔ DoD: إسقاط بدون رمز أو برمز منتهي يُرفض. (3h) ← T1.3
- [ ] **T4.6 \[M\]** مجموعة التقييم: 120 أمراً + run\_eval.py. ✔ DoD: eval\_report.md لنموذجين على الأقل (محلي وسحابي). (6h) ← T4.2
- [ ] **TB.6 \[M\]** فيرموير الطيران (جزء 1): قراءة MPU6050 ومرشح الميلان وPID متدرج وخلط المحركات (من مشروع جاهز إن أمكن). ✔ DoD: ميلان مستقر على هيكل اختبار بلا اهتزاز. (3h هذا الأسبوع + الباقي في أسبوع 8)

### المرحلة 6 — الواجهة والموافقة (أسبوع 7: 3–9 يناير)

- [ ] **T4.7 \[M\]** اختيار النموذج المحلي النهائي بناءً على الأرقام وضبط البرومبت. ✔ DoD: معايير K3 محققة أو قرار موثّق بسبب الاستعانة بالسحابي. (4h) ← T4.6
- [ ] **T5.1 \[M\]** FastAPI: REST + WebSocket + مصادقة برمز + أدوار. ✔ DoD: اختبارات API مع TestClient. (5h) ← T3.6
- [ ] **T5.2 \[M\]** واجهة الخريطة: Leaflet CRS.Simple، درونز، مسارات، قطاعات المسح، أهداف بدائرة عدم يقين. ✔ DoD: تحديث حي أثناء السيناريو. (8h) ← T5.1
- [ ] **T5.3 \[M\]** الشات العربي + خطوات التفكير + نافذة الموافقة وزر kill/abort. ✔ DoD: موافقة ورفض يعملان من الواجهة ويُسجلان. (6h) ← T5.1, T4.5
- [ ] **T5.6 \[M\]** تشغيل D1 وD2 كاملين من الواجهة (أمر عربي ← تقرير أولي)، مع تسجيل فيديو. (4h) ← T5.3, T4.7 → **M2**

### المرحلة 7 — التقارير والعتاد (أسبوع 8: 10–16 يناير)

- [ ] **T5.4 \[M\]** جدار الفيديو (MJPEG) + لوحة التنبيهات. ✔ DoD: إطار Sim-Lite وبث ESP32-CAM يظهران. (4h) ← T5.1
- [ ] **T5.5 \[M\]** Reporter: حقائق حتمية + فقرة وصف اختيارية + SHA-256 + HTML (RTL). ✔ DoD: تقرير D1 تمت مراجعته ونفس المهمة المُعادة تنتج نفس قسم الحقائق. (7h) ← T0.5
- [ ] **TB.7 \[M\]** فيرموير (جزء 2): arm/kill، failsafe 300 ms، telemetry + جهد البطارية عبر UDP بالبروتوكول. ✔ DoD: قطع الاتصال يخفض thrust خلال المدة المحددة. (5h) ← TB.4, TB.6
- [ ] **T6.2 \[M\]** Esp32UdpAdapter بالقدرات الصادقة §7.9 + اجتياز حزمة اختبار العقد للقدرات المدعومة. ✔ DoD: أمر goto يرفع UnsupportedCapability، وPlanValidator يرفض خطة تطلبها. (8h) ← TB.7, T1.2
- [ ] **T6.3 \[M\]** اختبار الطاولة (بدون مراوح): اتصال، تردد القياسات، كمون، failsafe، kill. ✔ DoD: نتائج موثّقة في hil\_checklist.md. (4h) ← T6.2 → **M3**

### المرحلة 8 — الطيران الحقيقي الداخلي (أسبوع 9: 17–23 يناير)

- [ ] **T6.4 \[M\]** اختبار مربوط بحبل/هيكل بمراوح مع حمايات: ثبات الميلان والاهتزاز. ✔ DoD: رسم ميلان مقابل الهدف بخطأ مقبول وموثّق. (6h) ← T6.3
- [ ] **T6.5 \[M\]** ملف تشغيل hil\_indoor: VISUAL\_YAW\_SEARCH وVISUAL\_CENTERING بـ yaw فقط، مع thrust يدوي من الواجهة. ✔ DoD: الدرون (مربوط) يلفّ ويوسّط هدفاً مرئياً داخل ±15% من عرض الصورة. (8h) ← T6.4, TB.5
- [ ] **T6.6 \[M\]** D3: كشف هدف حقيقي (شخص أو دمية) ← حدث ← تقرير تلقائي. ✔ DoD: فيديو مسجّل وتقرير بلقطة وتوقيت وهاش. (6h) ← T6.5, T5.5
- [ ] **T7.1 \[M\]** اختبارات chaos على سيناريو D1 (انقطاع اتصال، فشل درون، ضوضاء عالية). ✔ DoD: S-01…S-12 كلها تنجح. (4h) ← T1.6 → **M4 — تجميد الميزات (23 يناير)**
- [ ] **T6.7 \[C\]** ترقية حساسات رخيصة (ToF + Optical Flow) وتفعيل velocity\_body وtakeoff عبر تعديل القدرات فقط.

### المرحلة 9 — التصليب والتسليم (أسبوع 10: 24–30 يناير)

- [ ] **T7.2 \[M\]** قياس KPIs K1…K10 على العتاد الفعلي وكتابة النتائج. ✔ DoD: جدول نتائج مع اسم الجهاز. (4h)
- [ ] **T7.3 \[M\]** التوثيق النهائي: README، architecture.md، runbooks، تعليمات تشغيل كل profile، وحدود النظام. (6h)
- [ ] **T7.4 \[M\]** مراجعة أمان: مفاتيح، مصادقة، تدقيق، عزل المدخلات. (3h)
- [ ] **T7.5 \[M\]** بروفة العرض مرتين من البداية للنهاية + تسجيل فيديو احتياطي لكل D. (6h)
- [ ] **T7.6 \[M\]** وسم إصدار v1.0، نسخة احتياطية من المستودع، وكتابة فصلي المنهجية والنتائج للمذكرة. (حتى ما تبقى من الأسبوع)
- [ ] **T7.7 \[C\]** قفزة استكشافية PX4/Gazebo محددة بـ 8 ساعات: درون واحد ينفذ takeoff وgoto عبر MavlinkAdapter. ✔ DoD: ملف تقرير قصير بالنتيجة والعقبات (لا تتجاوز الوقت المحدد).

---

## 11. البدء الفوري والمخاطر وخطوط القطع

### 11.1 أول 48 ساعة

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # أو: pip install uv
uv init aegis-swarm-c2 --package && cd aegis-swarm-c2
uv python pin 3.12
uv add pydantic pyyaml numpy scipy shapely opencv-python pymap3d aiosqlite structlog fastapi uvicorn httpx
uv add --dev pytest pytest-asyncio hypothesis ruff mypy pre-commit
# لاحقاً عند الحاجة: ultralytics, mavsdk, paho-mqtt, jinja2, weasyprint
```

1. ابنِ هيكل المستودع (§8.1) وادفعه على GitHub مع CI.
2. اكتب T0.3 (العقود) ثم T0.7 (frames.py واختباراته) لأنهما أساس كل شيء.
3. شغّل TB.1 على الدرون الحقيقي بدون مراوح (قراءات MPU6050 وجهد البطارية) لأن العتاد أكثر ما يفاجئ.
4. احجز نظام تشغيل Ollama على اللاب وحمّل نموذجاً صغيراً للاختبار المبكر (لا تنتظر أسبوع 6).

### 11.2 سجل المخاطر

- **R1 ضيق الوقت/الامتحانات:** التخفيف بخطوط القطع §11.3، وتجميد الميزات 23 يناير.
- **R2 الدرون لا يثبت دون حساسات موضع:** البديل هو التحليق المربوط/الهيكل مع thrust يدوي، وعرض D3 كاتصال + كشف + توسيط بصري. الترقية T6.7 لو توفر وقت، وتحتاج حساسين رخيصين فقط.
- **R3 نموذج محلي صغير ضعيف بالعامية:** MockProvider + سحابي + مخرج صغير جداً + تقييم بالأرقام.
- **R4 ندرة بيانات الغريق:** الاستعانة بفئات person/swimmer مع قواعد سلوكية، وترد النتائج بصدق في التقرير.
- **R5 كمون Wi-Fi لكاميرا ESP32:** توسيط بصري بطيء فقط، وحلقة التحكم المحلية على الـ ESP32 مستقلة.
- **R6 ثقل Gazebo:** اختياري ومحدد بقفزة 8 ساعات، ولا تعتمد عليه أي ميزة إلزامية.
- **R7 تصاريح الطيران في مصر:** لا طيران خارجي بدون موافقات رسمية، التسليم يعتمد على محاكاة واختبار داخلي.
- **R8 زحف النطاق:** أي ميزة غير مذكورة في هذه الوثيقة تنتظر بعد الإصدار v1.0.
- **R9 سلامة بطاريات LiPo والمراوح:** قائمة فحص إلزامية قبل كل اختبار عتاد حقيقي.
- **R10 ترخيص Ultralytics (AGPL-3.0):** ناقشه مع مشرفك قبل أي استخدام تجاري أو توزيع، والواجهة المجردة تسهّل استبداله.

### 11.3 خطوط القطع (إذا تأخرت عن الجدول أو كان وقتك أقل من 27 ساعة أسبوعياً)

احذف بهذا الترتيب ولا تمس البندين الأخيرين من القائمة:

1. D4 وT7.7 (PX4/Gazebo) وT6.7 (ترقية الحساسات).
2. T2.5 (تدريب نموذج مخصص) — استخدم أوزاناً جاهزة للعرض.
3. T3.3 (إعادة التخطيط الديناميكي).
4. PDF في Reporter (اكتفِ بـ HTML).
5. المزود السحابي إن نجح المحلي في K3.
6. صقل الواجهة (ابقَ على خريطة + شات + موافقة).

**خط أحمر:** لا تحذف أبداً: Safety Supervisor · PlanValidator · ApprovalGate · مسار geolocation الموحد على ENU · اختبارات العقد · تمييز قدرات ESP32 الصادقة. هذه هي ما يجعل المشروع مهنياً.

### 11.4 ملخص القرارات التي اتخذتها نيابة عنك (راجعها)

- خطة 10 أسابيع تنتهي في 30 يناير، بافتراض نحو 27 ساعة أسبوعياً.
- المشروع مدني (استطلاع وإنقاذ ودورية أمنية) ومن دون فئات تهديد.
- المستوى الافتراضي للاستقلالية L1: موافقة بشرية للإسقاط والسحب.
- من دون حساس ارتفاع وموضع على درون ESP32، هدف D3 هو الاتصال والكشف والتوسيط البصري مع تحكم يدوي في thrust، وليس طيراناً مستقلاً كاملاً.
