# CLAUDE.md

## الفروع — أين يُعمل

- **`new-design` هو فرع العمل الحالي لكل شيء:** التصميم الجديد (هوية مدار، PWA) **وشغل الرواتب** معًا.
  قرار 2026-12-20: لا عمل جديد على `payroll-policies`.
- `payroll-policies` متوقّف عند `2.45.103.0`، وكله داخل `new-design`. لا تُضف عليه commits،
  ولا تدمج `new-design` فيه.
- `main` فيه آخر نسخة مستقرة: `2.48.0.0`، اتدمج فيه `new-design` يوم 2026-12-26.
  الرقم الحالي دايمًا في `utils/version_info.py` على `main`.
  الشغل الجديد على `new-design`، وبيتدمج في `main` بـ pull request لما يبقى جاهز.
- فروع `vX.Y.Z.B` لقطات إصدارات: لا تُعدَّل.

## الإصدار

- رفع فرع `vX.Y.Z.B` هو اللي بيشغّل الإصدار: Action «Build Windows» بيبني نسخة الويندوز،
  ويجرّبها، ويعمل GitHub Release فيه لينك التنزيل. الدمج في `main` لوحده ما بيبنيش حاجة.
- الخطوات: ارفع الرقم في `utils/version_info.py`، وضيف قسمه في `CHANGELOG.md` (ده بيبقى
  ملاحظات الإصدار)، وبعدين `python tools/tag_version.py --push`.
- `PRERELEASE = True` بيعلّم الإصدار على GitHub تجريبي.
- إصدار بيغيّر حساب الرواتب: قبل تحديث أي عميل شغّل `python tools/payroll_impact.py --db <نسخة من قاعدته>`
  (بيقرا بس) عشان تعرف مين مرتبه هيتغيّر. الشهور المقفولة مابتتغيرش.

## قبل أي commit

- `python -m pytest tests -q` — كلها تنجح.
- `python tools/check_translations.py` — أي نص جديد في القوالب له مفتاح في
  `translations/ar` و`translations/en`، ثم `pybabel compile -d translations` (ملفات `.mo` مرفوعة في الريبو).
- طريقة كتابة رسائل الـ commit: `tools/WORKFLOW.md`.

## التصميم

- الهوية كلها في `static/css/madar-shell.css` (الإطار) و`static/css/madar-ui.css` (المكوّنات).
  إصلاح نمطٍ يتكرّر في صفحات كثيرة يكون هناك، لا في كل قالب.
- اللون الأساسي فحمي `#2a2d34`. الأخضر والأحمر والكهرماني للحالات فقط. لا تدرّجات ولا blur ولا الأخضر القديم `#1F5C4A`.
- الأيقونات تُرسم بـ `tools/build_app_icons.py` (لوحة الإدارة والبوابة).
