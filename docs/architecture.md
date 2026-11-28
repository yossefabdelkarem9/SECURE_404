# AEGIS Swarm C2 — المعمارية الحالية

## اتجاه الاعتماديات

```text
contracts ← core ← adapters/perception/planning
                         ↓
                    cognitive/orchestration
                         ↓
                      api/reporting
```

الخطوط الحمراء:

- ENU للعالم، FLU للجسم، إطار بكسل OpenCV للكاميرا.
- زمن حتمي عبر `Clock`؛ لا زمن حائط في المنطق.
- كل أمر طيران عبر `FleetGateway` و`CommandGate`.
- نية LLM لا تنتج إحداثيات أو أوامر تنفيذية.
- عقود Pydantic مقفلة وغير قابلة للتعديل.

## مكونات G0

- `contracts/payloads.py`: حمولات مغلقة لكل EventType.
- `core/drone_fsm.py`: حالات الدرون والتحويلات وقبول الأوامر.
- `core/settings.py`: إعدادات النظام وprofiles.
- `adapters/factory.py`: تركيب adapters حسب القدرات وprofile.
- `app.py`: composition root.
- `cli.py`: run/replay/export/validate-config.
- `orchestration/fleet_gateway.py`: أوامر مغلفة بالبوابة.
- `core/event_store.py`: SQLite WAL append-only وإعادة تشغيل.

## جدول ربط المهام

| Task/Sprint | البند | التنفيذ |
|---|---|---|
| Phase 0 | A1/A2/A3/A4/A5 | frames، DroneFSM، Safety، payloads، settings/CLI |
| Phase 0 | A6/A7 | benchmark ونظافة هندسية |
| Phase 1 | B1–B7/C1–C5 | محاكاة وإدراك |
| Phase 2 | D1–D7 | تخطيط وتنفيذ SAR |
| Phase 3 | E1–E7 | LLM وValidator والموافقة |
| Phase 4 | F1–F4 | API وواجهة وتقارير |
| Phase 5 | G1–G5 | قياسات وHIL وESP32 |
| Phase 6 | H1–H5 | تصليب وإصدار |
