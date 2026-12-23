# النسخ الاحتياطي الخارجي للعملاء

سكريبت يعمل على السيرفر المستضيف (لا داخل الحاويات)، ليلًا 02:17 بتوقيت الكويت.
لا يوقف نظامًا ولا يكتب في volume. المتطلبات: `python3` و`curl` و`docker` و`age`.

| الملف | الدور |
|---|---|
| `hr_backup.py` | لقطة، فحص، ضغط، تشفير، رفع، ثم تنزيل المرفوع ومقارنته |
| `hr_restore.py` | فك نسخة وفحصها في مجلد جديد |
| `hr-backup.service` / `.timer` | التشغيل اليومي |
| `worker/index.js` | المراقب على Cloudflare، يبلّغ بالإيميل |

## ما يُنسخ

كل ما في `/app/data`: القاعدة، `.secret_key`، `.instance_id` (الرخصة مربوطة به)،
`uploads`، `field_photos`، `generated_contracts`، `templates`، وأي ملف آخر.
ومعه إعدادات الحاويات (الصورة والمتغيّرات). المستبعد: `backups` و`before-restore-*.db`
وكاش الخرائط والسجلّات.

النسخة الداخلية في النظام (`utils/backup.py`) لا تكفي وحدها: على القرص نفسه، والأرشيف
الذي تُنزّله لا يشمل `uploads` ولا `.instance_id`.

## الإعداد `/etc/hr-backup.json` (صلاحية 600، ولا يُرفع إلى الريبو)

```json
{"endpoint": "https://<ACCOUNT_ID>.r2.cloudflarestorage.com", "bucket": "...",
 "access_key_id": "...", "secret_access_key": "...", "age_recipient": "age1..."}
```

المفتاح الخاص (`AGE-SECRET-KEY-...`) **لا يُحفظ على السيرفر**. ضياعه = ضياع كل النسخ.

## قواعد الـ bucket

| المجلد | القفل (bucket lock) | الحذف (lifecycle) |
|---|---|---|
| `daily/` | 14 يومًا | 15 |
| `weekly/` | 56 | 57 |
| `monthly/` | 365 | 366 |
| `status/` | — | 60 |

## الاسترجاع

```bash
hr_restore.py daily/<volume>/<التاريخ>.tar.gz.age /var/tmp/restore --r2
```

1. النتيجة في `/var/tmp/restore/data` هي محتوى `/app/data`، مفحوصة.
2. تُنسخ (`cp -a`) إلى volume **جديد**، وتُشغَّل عليه حاويات الويب والبصمة بالصورة
   المذكورة. الإعدادات في `containers.json`.
3. بعد التأكّد يُحوَّل الدومين. الـ volume القديم لا يُمسح.
4. تُمسح `/var/tmp/restore`: فيها بيانات رواتب غير مشفّرة.

الاختبار الشهري: الأمر نفسه مع `--test`، ويمسح ما فكّه.
