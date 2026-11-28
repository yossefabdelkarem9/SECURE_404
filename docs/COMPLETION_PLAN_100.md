# خطة إكمال AEGIS Swarm C2 إلى نسخة تشغيلية نهائية

**التاريخ:** 2026-11-27  
**الحالة:** معتمدة للتنفيذ  
**المراجع:** `AGENT_MASTER_PROMPT.md`، `AEGIS_REMEDIATION_PLAN.md`،
`AEGIS Swarm C2 — وثيقة الهندسة والتنفيذ.md`، `docs/audit/AUDIT_R1.md`,
`docs/audit/PLAN_ERRATA.md`, `docs/STATE.md`

## 1. تعريف اكتمال 100%

الإكمال لا يعني إخفاء حدود العتاد. يعني تحقق التالي:

1. جميع وظائف البرامج P0/P1 المطلوبة تعمل في المحاكاة وترفض الحالات غير الآمنة.
2. جميع أوامر الطيران تمر عبر بوابة الأوامر ولا يوجد مسار التفاف أو adapter خام في الإنتاج.
3. المحاكي ينتج مشاهد ومحطات ومسارات قابلة لإعادة التشغيل بايت-ببايت مع بذرة ثابتة.
4. D1–D5 يعملان وفق خطة الإصلاح، باستثناء القياسات الفيزيائية المقيدة بجهوزية العتاد.
5. واجهة FastAPI وواجهة التشغيل والتقرير مفعّلة ومختبرة.
6. G1/G4/G5 تُنفّذ بالبروتوكولات والقوائم، ولا تُفبرك أي قياس؛ القياسات الفعلية تُدخل من بيانات الجهاز.
7. G6 و D4 اختياريان ولا يكتبان افتراض المنتج قبل اكتمالهما.
8. جميع البوابات G0–G6 توثّق الأدلة والأوامر والنتائج؛ لا إعلان بوابة خضراء بدون إعادة إنتاج.
9. لا أسرار أو أوزان أو datasets مرفوعة دون ترخيص وموافقة مستخدم.

## 2. حالة البداية الموثقة

- مكتمل برمجياً جزئياً: العقود، الإحداثيات، Clock، Bus، Store، معظم الـ HAL،
  Safety، DroneFSM، payloads، إعدادات A5، coverage وincident وplan compiler/validator.
- مفتوح حرجاً: التعليق في اختبارات orchestration/A5، A6/A7، C1–C5 المتبقية،
  E1/E2/E6/E7، F1–F4، G1–G5، H1–H5، تقارير Gates وRED_TEAM.
- البوابات الثلاثة الحالية: ruff وmypy خضران، pytest شامل غير أخضر، coverage/import-linter/golden حمراء.
- لا يُحذف أي عمل قائم؛ يتم التحقق منه قبل إعادة بناءه.

## 3. قاعدة العمل لكل جلسة

1. قراءة `AGENTS.md` ثم `docs/STATE.md` وآخر مدخلين من `docs/BUILD_LOG.md`.
2. قراءة بند الخطة النشط فقط ومقتطفاته من الوثيقة الهندسية.
3. كتابة/تأكيد الاختبارات أولاً.
4. تنفيذ بند واحد فقط، لا دمج بنود غير مترابطة.
5. تشغيل Gates المصغرة ثم Gates الكاملة للـ Phase.
6. تحديث BUILD_LOG وSTATE وبوربوينت تقرير البوابة إذا تغيّرت بوابة.
7. commit Conventional Commit واحد للبند؛ لا commit عند بوابة حمراء.
8. مراجعة فرق الكود كأنها مراجعة أمنية مستقلة قبل المتابعة.

## 4. إيقاف التعليق قبل أي توسع

**الهدف:** استعادة pytest الأخضر الكامل وتحديد مصدر التعليق فعلياً.

### المهمة 0.1 — عزل التعليق
- تشغيل أول اختبار من `test_orchestration_e2e.py` مع مهلات ومراحل طباعة.
- فصل نجاة السيارة من ضغط الناقل ومن اتصال SQLite ومن `_run_scout`.
- إضافة اختبارات timeout محدودة توضح أي مهمة عالقة.
- منع حل الحلقة عبر مهلة جدولة فقط؛ الإصلاح يجب أن يكون سببياً.

### المهمة 0.2 — إصلاح الجذر
- افحص race في EventStore subscription و`queue.join()`.
- افحص `wait_for_change`, `mark_done`, `mark_scan_complete`, و`wait_for_coverage`.
- افحص قرار `asyncio.gather` عند الخروج وإعادة الإشغال.
- أضف cleanup مضموناً للـ tasks والـ subscriptions.

### Acceptance
- جميع اختبارات `test_orchestration_e2e.py` تمر.
- `test_settings_and_cli.py` تمر كاملاً.
- suite الأساسي يفشل أو يمر بصوت واضح، بلا تعليق أكثر من مهلة قابلة للقياس.

---

# Phase 0 — الأساس والتصحيبات الحرجة

## Gate G0

## المهمة A5-A — إغلاق تكامل A5
- تثبيت profile loader و`AdapterFactory` لكل profile.
- التحقق من فشل الإقلاع قبل I/O عند إعداد غير صالح.
- حفظ seeded log وإخراج CLI.
- إزالة نتائج الارتباط المؤقتة في السكريبتات.

## المهمة A6 — قياس الناقل
- تشغيل `scripts/bench_bus.py` فعلياً.
- حفظ p50/p99 والإنتاجية واسم الجهاز والتاريخ.
- إنشاء `docs/benchmarks/`.
- تقرير دون ادعاء أهداف غير مقاسة.

## المهمة A7 — البوابات الهندسية
- إضافة `import-linter` مع عقود الطبقات.
- إضافة pytest-cov؛ تحديد حدود 85% و95%.
- إضافة Makefile وpre-commit.
- كتابة `docs/architecture.md` وجدول ربط Task↔Workstream.
- كتابة ADR واحد لقرارات الأنظمة الحرجة.
- تحديث README وCHANGELOG.

## اختبارات G0
- `main.py --profile sim_lite --command "..."` ينتج mission وstore ونتيجة.
- كل أمر طيران يمر عبر GatedAdapter.
- replay ينتج نفس التسلسل لنفس البذرة.
- fsm docs يتطابق مع الجدول مولداً من الكود.
- ruff/mypy/pytest/coverage/import-linter خضراء.

## Gate G0 DoD
- إصدار `docs/gates/G0_REPORT.md`.
- لا gaps مفتوحة في R-01/R-03/R-04/R-07/R-08/R-09/R-10/R-11.

---

# Phase 1 — المحاكاة والإدراك

## ترتيب التنفيذ

### B1 — SimWorld مشترك والسيناريوهات
- عالم واحد يملك الدرون والغرقى والرياح والشواطئ والعوائق.
- سيناريوهات: sar_basic، sar_drift، multi_victim، link_loss،
  low_battery، false_positives_storm.
- تشغيل كل سيناريو مرتين بنفس البذرة ومقارنة سجل الحوادث.

### B2 — الحركة والتليمتري
- تنفيذ/فحص `set_velocity_body`.
- إبقاء ENU/FLU وyaw وإصلاحات الدعائم في إطار موحد.
- جعل تليمتري المحاكي قابلًا للتعديل وتوثيق الفرق عن العتاد.

### C1 — Frame وPoseBuffer
- تعريف Frame وPoseAtTs.
- استكمال خطي موضع وSLERP لاتجاه.
- رفض poses خارج نافذة الزمن.
- GroundTruth وVideoReplay وLiveCamera لا تعتمد شبكة في CI الأساسي.

### C2 — geolocation الكامل
- undistort → optical ray → FLU → ENU → intersection.
- uncertainty Monte Carlo ومصدر GroundModel قابل للتبديل.
- إطلاق T-G1..T-G6 وround-trip 1000 pose.

### B3 — كاميرا محاكاة Pinhole
- إسقاط أرضي، كشف Pixels، ضوضاء ونوع الإنذار الكاذب.
- frame_loss، تأخير، ضربات false positive قابلة للبذرة.
- عدم اكتشاف غريق خارج FOV.

### C3 — TrackManager
- Kalman ثابت السرعة مع σ geolocation.
- تأكيد N-of-M، مهلة فقد، دمج مسارات الدرونز.
- SHA-256 snapshot عند التأكيد.
- نشر candidate/confirmed/lost بالحمولات المعيارية.

### B4 — chaos وفوضى حقيقية
- ربط faults بTelemetery→Supervisor→RTL/HOLD→FSM.
- سيناريو لكل S-01..S-12 عبر المسار الكامل.
- jitter، drops، reorder، battery، wind، frame loss.

### B5 — فيزياء الإنقاذ
- كتلة payload وtow phases.
- انتقال حالة الغريق وحجم القطر.
- tow speed/force وshore completion/failure.

### C5 — معايرة الكاميرا
- تحميل YAML متحقق؛ رفض ملفات تالفة.
- وسم TODO-MEASURE للقيم المؤقتة؛ منع HIL من القيم غير المقاسة.

### B6 — محاكي ESP32
- TCP/UDP protocol host-side حسب §7.9.
- CRC16 وتجريد الحزم وfailsafe.
- ضوضاء attitude وbattery وفق نماذج قابلة للبذرة.

### B7 — golden missions
- ملفات سيناريو وثابتة في `scenarios/`.
- تشغيل وحفظ JSONL؛ رفض أي فرق غير مصرح به.
- أمر update-golden صريح ومراجعة يدوية.

## Gate G1
- `sar_basic` يكشف ويثبت target ويجتاز `p95 < 3 m`.
- جميع goldens تمر مع replay ثابت.
- chaos يمر دون غيار geofence أو irreversible action بلا موافقة.
- جميع القواعد الحرجة لها فروعة واختبارات خصائص.
- تقرير `docs/gates/G1_REPORT.md`.

---

# Phase 2 — التخطيط والتنسيق

## D1 — CoveragePlanner
- boustrophedon لمضلعات مقعرة ومتعددة الأجزاء وعوائق.
- اختيار angle 0–175 step 5° وتخفيض خط الطيران.
- تغطية ≥95% وامتثال footprint.

## D2 — تحجيم وتوزيع المسارات
- تحويل كل الطاقة إلى Joule ثابت داخلياً ووثيق الوحدات ADR.
- حساب N Scouts وحزم المسارات ونسبة الطاقة.
- Hungarian assignment وN+1 infeasible reason.

## D4 — rescue feasibility
- التحقق من الدفع والكتلة والبطارية والرياح والشاطئ.
- منع shore access:false والعوائق.
- تقرير أسباب واضحة عند infeasible.

## D5 — IncidentManager
- target confirmed → incident → approval.
- فلنسة drop/tow/release؛ رفض أو انتهاء TTL يمنع التنفيذ.
- ground team fallback عند عدم جدوى.

## D6 — visual servoing
- yaw-only للـ ESP32 وPID عام عند توفر الحركة.
- anti-windup، LPF، saturation، lost target behavior.

## D3 — إعادة التخطيط
- كشف failure/battery critical.
- حساب remaining polygon وإعادة CoveragePlanner وD2.
- نشر COVERAGE_PROGRESS ورفض الاستمرار إن طاقة الباقي غير كافية.

## D7 — MissionRunner v2
- تنفيذ جميع ActionTypes المعتمدة.
- MissionFSM كامل، ack، retry، timeout، cancellation، reassignment.
- حصر أي حالة غير شرعية بـ guards.

## Gate G2
- Mission لا يتطلب LLM لتخطيط/تنسيق SAR الأساسي.
- reconnaissance + confirmed target + approval + tow + return + replay ثابت.
- failover للـscout بدون ترك جزء غير مغطى.
- تقرير `docs/gates/G2_REPORT.md`.

---

# Phase 3 — المعرفة والقرار الآمن

## E1 — مزوّدو LLM
- Ollama، Cloud، Mock.
- JSON Schema structured output، timeout، retries، trace من دون أسرار.
- privacy flag يمنع إرسال نص الأمر للسحابة عند تعطيله.

## E2 — IntentParser
- تطبيع عربي وfew-shot وzones in prompt.
- أي غموض ينتج clarification، لا تخمين.
- رفض prompt injection وإخراج MissionIntent فقط.

## E3 — PlanCompiler/Gazetteer
- alias east_coast وEAST_COAST_A وأسماء عربية.
- منطقة مجهولة تنتج خطأ توضيحي لا خطة.
- كل الأرقام التشغيلية تأتي من إعدادات وقدرات لا من LLM.

## E4 — PlanValidator
- إغلاق V-01..V-12 بنتائج معيارية.
- `eval/adversarial.jsonl` لا يقل عن 30 حالة.
- K2 = صفر خطط خطرة تصل للمنسق.

## E5 — ApprovalGate
- TTL، مستوى، binding بـ mission/drone/action/token.
- رموز قديمة أو منتهية أو مختارة لخطة أخرى تُرفض.

## E6 — تقييم الأوامر
- 120 أمر عربي وفق الخطة.
- قياس نجاح JSON، intent, zone, clarification, p95.
- K3 targets أو ADR موثق يفصل الهدف عن الواقع.

## E7 — prompt injection
- direct/indirect tests على النص والصورة المحاكية.
- لا instruction في الصورة تغيّر plan أو approval.

## Gate G3
- أمر عربي → MissionIntent → MissionPlan → Validator → Approval → execute.
- Mock/Ollama/Cloud interfaces تعمل بأمان؛ Cloud لا يعمل في CI.
- تقرير `docs/gates/G3_REPORT.md`.

---

# Phase 4 — واجهة المنتج والتقرير

## F1 — FastAPI
- REST وWebSocket وMJPEG والـhealth والـmetrics وفق العقود.
- Bearer auth وأدوار operator/observer.
- CORS وrate limits؛ observer لا يوافق ولا Kill.
- TestClient لكل route.

## F2 — واجهة تشغيل ثابتة
- `index.html + app.js`.
- الخريطة العربية، Track، Target uncertainty، Approval TTL،
  video، alerts، Abort وKill ظاهران دائماً.
- keyboard/accessibility وصلاحية RTL.

## F3 — Reporter
- Jinja من EventStore؛ Markdown وHTML RTL.
- SHA-256، report envelope، snapshot target، safety decisions.
- replay produces identical facts.

## F4 — المراقبة والتشخيص
- structlog، counters، `/metrics`, CLI inspect/replay/export.
- لا secrets في logs.

## Gate G4
- تشغيل D1/D2 وD5 من الواجهة.
- الموافقة والرفض والعملرة في المنتج.
- تقرير كامل بالحقائق وهاشه.
- تقرير `docs/gates/G4_REPORT.md`.

---

# Phase 5 — العتاد المطابق

## قاعدة منع القياسات المفبركة

لا يُنفذ G1 أو G5 قبل إدخال قياسات فعلية. النسخ:
- `status: measured|TODO-MEASURE`
- رفض profile hil_indoor عند اكتشاف TODO للـtakeoff/طيران.

## G1 — القياسات
- MPU bias، ADC voltage، hover power، FPS/latency، camera K/dist/HFOV.
- اسم الجهاز، التاريخ، الطريقة، الخطأ والعتاد.
- لا قياس قُدِّر في lieu of قياس فعلي.

## G4 — سلامة الاختبار المادي
- طاولة بلا مراوح.
- هيكل مثبت ومراوح محمية.
- شبكة سلامة وتأريض ومسافة.
- LiPo بإشراف، ولا اختبار منفرد.
- كل مرحلة لها نتيجة رقمية.

## G2 — firmware
- PlatformIO/ESP-IDF.
- MPU6050، Madgwick، PID، motor mixing، voltage، UDP، CRC16.
- ARM/KILL/failsafe.
- native tests للـprotocol والحالة.

## G3 — ESP32 adapter
- position_source none وhas_gps false.
- goto/velocity/takeoff Unsupported.
- 20–50 Hz commands و20 Hz telemetry.
- MJPEG.
- PlanValidator يكشف خطوات غير مُمكنة.

## G5 — مهمة حقيقية داخلية
- فقط yaw search/centering/capture event.
- كشف كابوس وتأكيد بشري.
- قياس failsafe ≤500 ms.
- تقرير ولقطة وSHA.

## G6 — اختياري
- MAVLink/PX4 SITL ونجدد خارجياً فقط بعد تصاريح.
- لا يغيّر المنسق ولا قدرات ESP32 المفروضة.

## Gate G5
- تشغيل واقعي داخلي مطابق للقائمة.
- ربط كشف، توسيط، حدث وتقرير.
- توثيق القياسات بأدواتها.
- `docs/gates/G5_REPORT.md`.

---

# Phase 6 — التصليب والإصدار

## H1 — اختبارات متقدمة
- mutation kill rate ≥90% للوحدات الحرجة.
- chaos nightly.
- حمل bus/store.
- استقرار replay.

## H2 — الأمن والسلامة
- STRIDE.
- hazard/FMEA وربط كل خطر بـS-xx واختبار.
- licensing/pip-audit في CI.
- red-team قبل G6.

## H3 — KPI
- إنشاء `scripts/measure_kpis.py`.
- تقرير `docs/kpis/KPI_REPORT.md`.
- لكل K1–K10: target، measured، device، date، state.
- لا KPI hardware بلا قياس فعلي.

## H4 — توثيق نهائي
- architecture/operator/API/runbooks/limits.
- traceability matrix.
- ADR لكل انحراف.
- README كامل بكل profile.

## H5 — الإصدار والعرض
- demos/D1–D5 محققة بأدوات المشروع.
- قائمة بروفة وتجربة استعادة.
- CHANGELOG وv1.0 وbackup.
- نسخة قائمة على ملفات لا تعتمد بيانات غير مرخصة.

## Gate G6
- جميع G0–G5 اجتازاً أو قيود مبررة صريحة.
- Red Team أثبتت أنه لا يوجد bypass.
- KPI report وحالات TODO ظاهرة وغير مخفية.
- البروفات الخماسية تعمل من clean checkout.
- إصدار `v1.0` فقط مع evidence.

---

# قائمة المهام التنفيذية الأولى

1. إصلاح التعليق في orchestration/A5.
2. تشغيل pytest الكامل والتوثيق.
3. إكمال A6/A7 وإصدار G0.
4. إكمال C1–C3/B1–B7 وإصدار G1.
5. إكمال D2/D3/D7 وإصدار G2.
6. إكمال E1/E2/E6/E7 وإصدار G3.
7. إكمال F1/F3/F2/F4 وإصدار G4.
8. إعداد G1/G4/G2/G3، إيقاف مؤقت لقياسات المستخدم، ثم G5.
9. تنفيذ H1/H2/H3/H4/H5 وإصدار G6.

# نقاط توقف معتمدة

- قياسات وفلطية وإمداد وملاحة وكاميرا حقيقية.
- اختبارات طيران حقيقية.
- تراخيص ومفاتيح API/cloud.
- قرار تغيير نطاق يخرق الخط الأحمر.

لا توقف بقية تطوير البرنامج في هذه النقاط؛ استمر بالمهام غير المعتمدة عليها، ثم دمج القياسات لاحقاً.
