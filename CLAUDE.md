# CLAUDE.md

## الفروع — أين يُعمل

- **`new-design` هو فرع العمل الحالي لكل شيء:** التصميم الجديد (هوية مدار، PWA) **وشغل الرواتب** معًا.
  قرار 2026-12-20: لا عمل جديد على `payroll-policies`.
- `payroll-policies` متوقّف عند `2.45.103.0`، وكله داخل `new-design`. لا تُضف عليه commits،
  ولا تدمج `new-design` فيه.
- `main` قديم (`2.45.2.0`). لا تبدأ منه شغلًا جديدًا.
- فروع `vX.Y.Z.B` لقطات إصدارات: لا تُعدَّل.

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
