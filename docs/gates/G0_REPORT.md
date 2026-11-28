# Gate G0 — تقرير حالة الأساس

## البنود المنجزة

- A1: الإحداثيات والتحويلات واختبارات Ray-casting.
- A2: DroneFSM ومصفوفة قبول الأوامر.
- A3: FleetGateway وMissionRunner وIncidentManager والسلسلة المغلقة بالأمان.
- A4: payload contracts وmake_envelope.
- A5: SystemSettings/profiles/AdapterFactory/app/CLI.
- A6: benchmark الناقل المسجل.
- A7 جزئيًا: ruff/mypy/import-linter/Makefile/pre-commit/architecture/CHANGELOG.

## معيار البوابة

**غير مكتمل:** التغطية العامة والفرعية الحرجة لم تحقق الحدود المطلوبة.

## نتائج البوابات

| البوابة | النتيجة |
|---|---|
| ruff | ✅ |
| mypy strict | ✅ |
| pytest | ✅ 348 |
| import-linter | ✅ 2 contract |
| coverage عام | ⚠️ 84.91%, المطلوب ≥85% |
| critical branch coverage | ⚠️ غير مكتمل بعد |
| benchmark | ✅ 18183.3 msg/s محليًا |

## الانحرافات

- التعليق في orchestration/A5 أُغلق.
- الموافقات مرتبطة بالـcommand_id.
- lifecycle adapters توقف telemetry قبل store flush.
- schemas أعيدت إلى الاتساق.

## المخاطر المتبقية

- فجوة تقريبية 0.09 نقطة في التغطية العامة.
- frames/safety/state_machine/plan_validator ليست عند ≥95% branch coverage.
- لا تقارير G1–G6 بعد.

## التالي

إضافة اختبارات تغطية للخطوط الحرجة، إعادة قياس coverage، ثم إكمال G0_REPORT.
