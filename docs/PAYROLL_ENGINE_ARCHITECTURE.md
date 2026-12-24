# معمار محرك الرواتب

الوصف ده للكود الموجود فعلًا (نسخة 2.47 + التقوية على `claude/payroll-scenarios-review`). مافيش طبقات
جديدة اتعملت فوقه؛ الإصلاحات اتبنت جوه نفس الدوال.

## مسار الحساب

```
attendance_records (خام، مابيتمسحش)
   │
   ▼
utils/workday.build()            ← توزيع البصمات على أيام الشغل
   │  • الشفت الساري يوم بيوم (employee_shift_history)
   │  • الخروج بعد نص الليل للشفت النهاري (لحد 06:00 أو 4 س قبل شفت بكرة)
   │  • التطبيع: تكرار ≤ نافذة السياسة بيتشال، والزوج القصير = ملتبس
   │  • السجل: (span, first, last, times, split_incomplete, real, datetimes, trace)
   ▼
payroll_engine.compute_month_metrics()     ← الأرقام (أيام، دقايق، إضافي) لكل موظف
   │  • السياسات يوم بيوم: utils/policies (_P.day_view)
   │  • الإجازات: LEAVE_ELIGIBLE_SQL (معتمدة ومش ممسوحة)
   │  • رمضان: _ramadan_view(ev) = الشفت الفعّال (بداية + 6 س + الاستراحة)
   │  • الراحة: _boundary_weeks / _boundary_rest_status للأسابيع المقطوعة
   ▼
payroll_hours_approvals (اعتماد الساعات — توقيع على METRIC_FIELDS)
   ▼
payroll_engine._compute_monthly_payroll_live()   ← الفلوس (أجر اليوم، الخصومات، الإضافي، الشرائح)
   ▼
save_monthly_payroll → payroll_runs / payroll_run_lines (details_json) / payroll_run_days
   ▼
lock_run → status = 'approved' (مقفول: الحفظ تاني مرفوض، والقراءة من النسخة)
```

`compute_monthly_payroll()` بيقرا الكشف المحفوظ لو موجود، وإلا الحي. `compute_employee_days()` هو عرض
اليوم (شاشة اعتماد الساعات، والبوابة، وشاشة اعتماد الإضافي بـ `raw_ot=True`). **العرض بيستخدم نفس
الدوال** (`_ramadan_view`، `_late_covered`، `_boundary_rest_status`، بوابة الإضافي) عشان مايختلفش عن
الكشف؛ الاختبارات R09 وS02 بتتأكد.

## المكونات

| الملف | المسؤولية |
|---|---|
| `utils/workday.py` | توزيع البصمات وتطبيعها، تاريخ الشفتات (`record_shift_change`) |
| `utils/payroll_engine.py` | الأرقام والفلوس والحفظ والقفل |
| `utils/policies.py` | السياسات بتاريخ سريان: موظف > مجموعة > نوع إجازة > بند > شركة > الإعدادات القديمة > الافتراضي |
| `utils/pay_history.py` | تاريخ الراتب (`salary_on`) والأجر الشهري المكافئ |
| `utils/labor_law.py` | ثوابت القانون الكويتي (حدود الإضافي، رمضان 6/36) |
| `routes/eos_routes.py` | نهاية الخدمة (`compute_kuwait_eos`) ونسخة التصفية في `breakdown_json` |
| `tools/policy_compare.py` | مقارنة سياسة بسياسة على نسخة من القاعدة |
| `tools/payroll_impact.py` | مقارنة الكشوف المحفوظة بالحساب الحالي (للقراءة بس) |

## الحفظ والقفل (الموجود)

- `payroll_runs.status`: `saved` ← `approved` (مقفول). مافيش `posted/paid` منفصلين في الكود الحالي.
- السياسات المستخدمة بتتحفظ مع الكشف (`policies.snapshot()`)، و`policies.impact()` بيبيّن الشهور اللي
  هيأثر فيها تغيير سياسة.
- أقساط السلف بتتسجّل في `loan_payments` مع **الحفظ** (`source='payroll'`)، والحفظ تاني لنفس الشهر بيمسحها
  ويكتبها من جديد (idempotent). مش مراجَع في الجولة دي بالتفصيل — شوف `PAYROLL_REMAINING_ISSUES.md`.

## اللي مش موجود (ومااتعملش في الجولة دي)

مصدر نتيجة موحّد لكل التقارير والتصدير، وحساب بالـ Decimal، ودفتر راحة تعويضية، وملفات دول بإصدارات،
وصناديق تأمين بتواريخ. التفاصيل والأولوية في `PAYROLL_REMAINING_ISSUES.md`.
