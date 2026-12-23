# دليل الترحيل والتفعيل

## ترحيل قاعدة البيانات

| الإصدار | التغيير | مدمّر؟ |
|---|---|---|
| v69 | لو القاعدة كانت قبل v69: سطر سياسة شركة `flex_shortfall_mode = none` من `BASE_DATE`، بملاحظة «v69: preserved previous behavior». مابيتضافش لو فيه سطر ساري للمفتاح ده. | لا — سطر جديد بس |

- مافيش أعمدة اتمسحت، ولا أرصدة اتصفّرت، ولا بصمات اتمسحت، ولا كشوف اتلمست.
- `init_db()` بيشتغل مع كل إقلاع؛ الترحيل مشروط بـ `_version_before < 69`، فالتكرار آمن (اختبار M02).
- التثبيت الجديد مابياخدش السطر، فبيشتغل بالسلوك الصح (`daily`) على طول (اختبار M01).
- **`tools/check_migrations.py`** بيفشل في مسار «الترقية من مخطط قديم» بخطأ trigger
  (`lock_attendance_excuses_ins: no such table: main.payroll_runs`). **ده موجود قبل التغييرات دي**
  (اتجرّب على الكود من غير تعديلاتنا بـ `git stash` وطلع نفس الخطأ)، ومحتاج إصلاح لوحده قبل بناء نسخة.

## الخطوات قبل تفعيل التصحيحات عند عميل

1. **نسخة احتياطية** من `hr_system.db`.
2. **قيس الأثر من غير ما تكتب حاجة:**
   ```
   python tools/payroll_impact.py --db /path/hr_system.db --from 2026-01 --csv impact.csv
   ```
   بيقارن كل كشف محفوظ بالحساب الحالي، بالموظف وبالبند. شغال على نسخة، والأصل بيتفتح للقراءة بس.
3. **راجع السياسات الجديدة** في شاشة السياسات (`PAYROLL_POLICY_MATRIX.md`)، خصوصًا:
   - `flex_shortfall_mode` (مثبّت `none` عند الترقية): غيّره لـ `daily` بتاريخ سريان من أول دورة مفتوحة
     لو الشركة موافقة. جرّب الأول بـ `python tools/policy_compare.py --db ... --set flex_shortfall_mode=daily`.
   - `ramadan_overtime_mode`: بيفضل `warn` لحد قرار الشركة.
4. **الشهور المفتوحة:** اعتماد الساعات بتاعها هيبان «قديم» لو أرقامها اتغيّرت، ومحتاج اعتماد من جديد.
5. **الكشوف المعتمدة:** مابتتغيّرش. أي فرق في `payroll_impact` لكشف معتمد = اقتراح تسوية لمراجعة مختص:
   - موظف اتدفعله أقل: مستحق ليه.
   - موظف اتدفعله أكتر: **مايتخصمش منه غير بقرار وإجراء قانوني**.

## توافق الواجهات

- سجل `workday.build` بقى فيه عنصر تامن (`trace`). كل المستخدمين بيقروا بالـ index، فمافيش كسر.
- عرض اليوم (`compute_employee_days`) زوّد مفاتيح: `ot_actual_mins`، `ot_pending_mins`، `ot_approved_mins`،
  `punch_dropped`، `punch_ambiguous`، `rest_review`. `ot_mins` زي ما هو (المستحق).
- API البوابة (`/portal/api/attendance`) زوّد `ot_mins` و`ot_pending_mins` في كل سجل.
- مقاييس الشهر زوّدت حقول قانون (مش داخلة في توقيع الاعتماد): `rest_review_days`، `ambiguous_punch_days`،
  `ramadan_extra_mins`، `ramadan_weeks_over_36h`.

## بيئة الاختبار

```
bash tools/test_env.sh
```
بيعمل `.venv-test` ويثبّت `requirements.txt` (فيه `pyzk==0.9.0`) + pytest ويشغّل الاختبارات.
