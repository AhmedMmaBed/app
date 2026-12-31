# -*- coding: utf-8 -*-
"""وضع العرض (الديمو): موظّفون «حقيقيّون» يبصمون ويأخذون إجازات وحدهم.

## لمن هذا

لتركيبة عرضٍ يراها عميلٌ محتمل: يضيف صاحبُ العرض موظّفين ويعطي كلًّا شفتًا،
والبوت يبصم عنهم كل يوم عمل كما يبصم الناس — دخولٌ بين بداية الشفت وبعدها بنصف
ساعة (قابلة للضبط)، كلُّ موظّف بدقائق وثوانٍ مختلفة كل يوم، وخروجٌ مثله عند
النهاية — ويأخذون إجازاتٍ سنويّة ومرضيّة وطارئة بمعدّلاتٍ هادئة.

## الأمان: مستحيلٌ أن يعمل عند عميلٍ بالغلط

١) **متغيّر البيئة `HR_DEMO_MODE=1` شرطٌ أوّل.** بدونه لا يبدأ الخيطُ، ولا تفتح
   الصفحةُ (404)، ولا يُكتب شيء حتى لو كان الزرار «مُفعَّلًا» في قاعدةٍ نُقلت من
   تركيبة عرض. التركيبة العاديّة لا تضبطه أبدًا.
٢) **ثم زرارٌ في الصفحة** — مطفأٌ افتراضًا.
٣) **لافتةٌ في كل صفحة** طول ما المتغيّر مضبوط: «تركيبة عرض».

## ولا شيء يخرج من الجهاز

- البصمةُ مصدرُها `demo`، وتريجرات أوراكل (utils/oracle_db) تطابق قائمةَ مصادر
  ليس فيها `demo` — فلا تدخل طابورَ أوراكل ولو كانت المزامنةُ مفعّلة. و`run_once`
  يرفض العمل لو أُضيف `demo` لتلك القائمة يومًا.
- والرفعُ السحابيّ (utils/cloud_outbox) يرشّح بصمات `demo` وإجازاتِ البوت
  (`demo_leaves`) فلا تُرفع.

## مثل البصمة الحقيقيّة

تُكتب في `attendance_records` كما يكتبها ADMS (نفس الأعمدة، ومنع التكرار بالموظّف
والوقت)، والشفتُ يُقرأ من تاريخ الشفتات (utils/workday) فالمقسّم والليليّ يعملان،
وأيامُ الراحة من `_WeeklyOff` (المحرّك نفسه)، والعطلاتُ الرسميّة والإجازاتُ
المعتمدة لا بصمة فيها، والشهرُ المقفول لا يُلمس. والإجازة تُنشأ كما تنشئها صفحةُ
الإجازات: `calculate_actual_leave_days` ثم `leave_decision` ثم `save_leave_balance`.

## «شغّال دايمًا» وبلا تكرار

الخطةُ حتميّة: عشوائيّةٌ مبذورةٌ بـ(بذرة التركيبة، الموظّف، اليوم) — فإعادةُ
التشغيل تعيد الأوقاتَ نفسها. وكلُّ خانةٍ نُفّذت تُسجَّل في `demo_done`، فلا
تتكرّر، ولو حذف المسؤولُ بصمةً بيده لا يعيدها البوت. وبعد إعادة التشغيل يكمّل
من آخر يومٍ اشتغل فيه (وأوّل تفعيلٍ يملأ من أول الشهر).
"""
import logging
import os
import random
import secrets
import sys
import threading
import time
from datetime import date, datetime, timedelta

logger = logging.getLogger(__name__)

ENV_VAR = 'HR_DEMO_MODE'
SOURCE = 'demo'
DEFAULT_SPREAD = 30          # دقائق بعد بداية الشفت / نهايته
TICK_SECONDS = 60
LOG_KEEP = 500

# معدّلات «هادية» (اختيار صاحب العرض). لكل يوم عمل، أو لكل موظّف.
RATES = {
    'loose_share': 0.30,      # نسبة الموظفين «المتسيّبين» شوية
    'late_punctual': 0.02,    # تأخير للموظف المنضبط
    'late_loose': 0.12,       # تأخير للمتسيّب
    'absent': 0.005,          # غياب بدون إذن
    'early': 0.02,            # انصراف بدري
    'overtime': 0.06,         # إضافي بعد الشفت
    'forgot_out': 0.005,      # نسي بصمة الخروج
    'presence_skip': 0.02,    # نسي بصمة التواجد (لو الشفت فيه نافذة)
    'annual': 0.011,          # بداية إجازة سنوية (1–3 أيام)
    'sick': 0.022,            # مرضية (يوم، وأحيانًا يومين)
    'emergency': 0.004,       # طارئة (يوم)
}

_LOCK = threading.Lock()
_STARTED = False


# ------------------------------------------------------------ التشغيل

MARKER = 'DEMO_BUILD'


def demo_build():
    """نسخة ويندوز مبنيّة من فرع demo؟ — ملف DEMO_BUILD جنب HRSystem.exe.

    الملف مش في الريبو: الـAction «Build Windows» بيكتبه بس لو البناء من فرع demo
    (refs/heads/demo). فبناء main أو فرع إصدار مايبقاش فيه أبدًا، حتى لو الكود ده
    اتدمج هناك. ونسخة غير مجمّعة (سيرفر/تطوير) مابتقراهوش خالص."""
    if not getattr(sys, 'frozen', False):
        return False
    return os.path.isfile(os.path.join(os.path.dirname(sys.executable), MARKER))


def available():
    """متغيّر البيئة مضبوط، أو نسخة عرض مبنيّة؟ — الشرطُ الأوّل لأي شيء في هذه الوحدة."""
    if os.environ.get(ENV_VAR, '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return True
    return demo_build()


def fresh_database(conn):
    """قاعدة جديدة فاضية؟ — مفيش بصمات ولا إجازات ولا موظفين."""
    for t in ('attendance_records', 'leave_requests', 'employees'):
        try:
            if conn.execute(f'SELECT 1 FROM {t} LIMIT 1').fetchone():
                return False
        except Exception:
            pass
    return True


def auto_enable(conn, today=None):
    """نسخة العرض: البوت يشتغل لوحده — **على قاعدة جديدة فاضية بس**، ومرة واحدة.

    نسخة العرض اتفتحت مرة على قاعدة عميل حيّة فبصم وعمل إجازات لموظفين حقيقيين.
    فالقرار بيتاخد أول إقلاع بس (`auto_checked`): قاعدة فيها موظفين أو بصمات أو
    إجازات ← البوت يفضل مطفي، ومايشتغلش غير بزرار من صفحته. ولو حد طفاه بيفضل مطفي."""
    ensure_schema(conn)
    if not demo_build() or get_state(conn, 'auto_checked'):
        return False
    if get_state(conn, 'enabled') is not None:
        # قاعدة شغّلها الإصدار الأول لوحده: لو فيها بصمات حقيقية يتطفي البوت.
        if get_state(conn, 'enabled') == '1' and real_employees(conn):
            set_state(conn, 'enabled', '0')
            set_state(conn, 'auto_checked', 'existing_data')
            _log(conn, 'off', None, (today or date.today()).isoformat(), 'auto-stopped: real punches found')
            conn.commit()
        return False
    fresh = fresh_database(conn)
    set_state(conn, 'auto_checked', 'fresh' if fresh else 'existing_data')
    if not fresh:
        _log(conn, 'settings', None, (today or date.today()).isoformat(), 'auto-start skipped: existing data')
        conn.commit()
        return False
    set_enabled(conn, True, today=today)
    return True


MODES = ('full', 'punches', 'off')          # بصمات وإجازات | بصمات بس | مايلمسوش
PROFILES = ('auto', 'punctual', 'loose', 'perfect')


def employee_choices(conn):
    """{employee_id: (mode, profile)} للموظفين اللي اتحدّد لهم حاجة."""
    ensure_schema(conn)
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        'SELECT employee_id, mode, profile FROM demo_employees')}


def set_employee_choices(conn, choices, today=None):
    """choices: {employee_id: (mode, profile)} — قيم غلط بترجع للافتراضي."""
    ensure_schema(conn)
    n = 0
    for eid, (mode, profile) in choices.items():
        mode = mode if mode in MODES else 'full'
        profile = profile if profile in PROFILES else 'auto'
        if mode == 'full' and profile == 'auto':
            conn.execute('DELETE FROM demo_employees WHERE employee_id = ?', (int(eid),))
        else:
            conn.execute('INSERT OR REPLACE INTO demo_employees (employee_id, mode, profile) VALUES (?, ?, ?)',
                         (int(eid), mode, profile))
        n += 1
    _log(conn, 'settings', None, (today or date.today()).isoformat(), 'employees saved: %d' % n)
    conn.commit()


def employees_overview(conn, today=None):
    """كل موظف نشط: شفته، بياناته الحقيقية، اختياره، والبوت هيعمل له إيه، وعمل إيه لحد دلوقتي."""
    from utils import workday
    ensure_schema(conn)
    today = today or date.today()
    shifts = workday.load_shifts(conn)
    emps = conn.execute('SELECT * FROM employees WHERE COALESCE(is_active, 1) = 1 '
                        'ORDER BY CAST(employee_number AS INTEGER), employee_number, id').fetchall()
    hist = workday.shift_history(conn, [e['id'] for e in emps])
    last_real = {r[0]: str(r[1])[:10] for r in conn.execute(
        "SELECT employee_id, MAX(check_time) FROM attendance_records "
        "WHERE COALESCE(source, 'device') != ? GROUP BY employee_id", (SOURCE,))}
    punches = {r[0]: (r[1], str(r[2])[:16]) for r in conn.execute(
        'SELECT employee_id, COUNT(*), MAX(check_time) FROM attendance_records WHERE source = ? '
        'GROUP BY employee_id', (SOURCE,))}
    leaves = {r[0]: r[1] for r in conn.execute(
        'SELECT employee_id, COUNT(*) FROM demo_leaves GROUP BY employee_id')}
    choices = employee_choices(conn)
    real_ok = include_real(conn)
    out = []
    for e in emps:
        eid = e['id']
        cur = e['shift_type'] if 'shift_type' in e.keys() else None
        sh_name = workday.shift_on(hist.get(eid), cur, today.isoformat())
        mode, profile = choices.get(eid, ('full', 'auto'))
        real = last_real.get(eid)
        if mode == 'off':
            does = 'off'
        elif real and not real_ok:
            does = 'protected'
        elif not sh_name or sh_name not in shifts:
            does = 'no_shift'
        else:
            does = mode
        keys = e.keys()
        out.append({
            'id': eid, 'number': e['employee_number'],
            'name': (e['arabic_name'] if 'arabic_name' in keys and e['arabic_name'] else e['name']),
            'department': e['department'] if 'department' in keys else '',
            'shift': sh_name or '', 'mode': mode, 'profile': profile,
            'real_last': real or '', 'does': does,
            'punches': punches.get(eid, (0, ''))[0], 'last_punch': punches.get(eid, (0, ''))[1],
            'leaves': leaves.get(eid, 0),
        })
    return out


def include_real(conn):
    """«كمّل على البيانات الحقيقية» مفعّل؟ — مطفي افتراضًا، وبيتفعّل بزرار وتأكيد بس."""
    return get_state(conn, 'include_real') == '1'


def set_include_real(conn, on, today=None):
    ensure_schema(conn)
    set_state(conn, 'include_real', '1' if on else '0')
    _log(conn, 'settings', None, (today or date.today()).isoformat(),
         'include real employees: %s' % ('on' if on else 'off'))
    conn.commit()


def real_employees(conn):
    """موظفين ليهم بصمة مش من البوت (جهاز، بوابة، يدوي...) — البوت مايلمسهمش أبدًا."""
    return {r[0] for r in conn.execute(
        "SELECT DISTINCT employee_id FROM attendance_records WHERE COALESCE(source, 'device') != ?",
        (SOURCE,))}


def purge(conn, today=None):
    """«امسح كل اللي عمله البوت»: بصماته وإجازاته وسجلّه، ويرجع يحسب أرصدة الإجازات.

    ويطفي البوت، ويعلّم القاعدة إنها مش قاعدة عرض جديدة فمايشتغلش لوحده تاني."""
    ensure_schema(conn)
    today = today or date.today()
    out = {'punches': 0, 'leaves': 0}
    out['punches'] = conn.execute('DELETE FROM attendance_records WHERE source = ?', (SOURCE,)).rowcount
    affected = set()
    for r in conn.execute('SELECT lr.id, lr.employee_id, lr.start_date, lr.end_date FROM leave_requests lr '
                          'WHERE lr.id IN (SELECT leave_request_id FROM demo_leaves)').fetchall():
        for v in (r['start_date'], r['end_date']):
            dd = _d(v)
            if dd:
                affected.add((r['employee_id'], dd.month, dd.year))
    out['leaves'] = conn.execute(
        'DELETE FROM leave_requests WHERE id IN (SELECT leave_request_id FROM demo_leaves)').rowcount
    conn.execute('DELETE FROM demo_leaves')
    conn.execute('DELETE FROM demo_done')
    conn.execute('DELETE FROM demo_log')
    set_state(conn, 'enabled', '0')
    set_state(conn, 'include_real', '0')
    set_state(conn, 'auto_checked', 'purged')
    conn.execute("DELETE FROM demo_state WHERE key IN ('start_from', 'last_run_day', 'last_tick')")
    _log(conn, 'settings', None, today.isoformat(),
         'purged %d punches, %d leaves' % (out['punches'], out['leaves']))
    conn.commit()
    if affected:
        from utils.leave_utils import save_leave_balance
        for eid, m, y in sorted(affected):
            save_leave_balance(conn, eid, m, y)
        conn.commit()
    return out


def ensure_schema(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS demo_state (key TEXT PRIMARY KEY, value TEXT)')
    conn.execute('''CREATE TABLE IF NOT EXISTS demo_done (
        employee_id INTEGER NOT NULL,
        day TEXT NOT NULL,
        slot TEXT NOT NULL,
        at TEXT,
        PRIMARY KEY (employee_id, day, slot))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS demo_leaves (
        leave_request_id INTEGER PRIMARY KEY,
        employee_id INTEGER,
        kind TEXT,
        created_at TEXT DEFAULT (datetime('now', 'localtime')))''')
    # اختيار الموظفين: البوت يعمل إيه لكل موظف (فاضي = افتراضي: بصمات وإجازات، طبع تلقائي)
    conn.execute('''CREATE TABLE IF NOT EXISTS demo_employees (
        employee_id INTEGER PRIMARY KEY,
        mode TEXT NOT NULL DEFAULT 'full',
        profile TEXT NOT NULL DEFAULT 'auto')''')
    conn.execute('''CREATE TABLE IF NOT EXISTS demo_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT DEFAULT (datetime('now', 'localtime')),
        kind TEXT,
        employee_id INTEGER,
        day TEXT,
        detail TEXT)''')


def get_state(conn, key, default=None):
    try:
        r = conn.execute('SELECT value FROM demo_state WHERE key = ?', (key,)).fetchone()
    except Exception:
        return default
    return r[0] if r and r[0] is not None else default


def set_state(conn, key, value):
    conn.execute('INSERT INTO demo_state (key, value) VALUES (?, ?) '
                 'ON CONFLICT(key) DO UPDATE SET value = excluded.value', (key, str(value)))


def is_on(conn):
    return available() and get_state(conn, 'enabled') == '1'


# ------------------------------------------------------------ الإعدادات
#
# كلُّ حاجة في البوت قابلة للضبط من صفحته. النِّسَب بتتخزّن كسور (0.02) وتتعرض
# في الصفحة نسبة مئوية (2%). المحفوظ في demo_state['config'] (JSON) والناقص منه
# بيتاخد من الافتراضي — فإضافة إعداد جديد بعدين مابتكسرش قاعدة قديمة.

# (المفتاح، أقل، أكبر) — دقايق أو أيام أو نسبة مئوية للعرض
INT_FIELDS = {
    'spread_in': (1, 180),        # الدخول بين بداية الشفت وبعدها بكام دقيقة
    'spread_out': (1, 180),       # الخروج بين نهاية الشفت وبعدها بكام دقيقة
    'late_min': (1, 240),         # التأخير: كام دقيقة بعد المدى (من)
    'late_max': (1, 240),         # (إلى)
    'early_min': (1, 240),        # الانصراف البدري: قبل النهاية بكام دقيقة (من)
    'early_max': (1, 240),
    'ot_min': (1, 480),           # الإضافي: بعد النهاية بكام دقيقة (من)
    'ot_max': (1, 480),
    'annual_max_days': (1, 15),   # أطول إجازة سنوية (أيام عمل)
    'sick_max_days': (1, 10),     # أطول مرضية
}
PCT_FIELDS = ('loose_share', 'late_punctual', 'late_loose', 'absent', 'early', 'overtime',
              'forgot_out', 'presence_skip', 'annual', 'sick', 'emergency', 'face_share')
DEFAULTS = {
    'spread_in': DEFAULT_SPREAD, 'spread_out': DEFAULT_SPREAD,
    'late_min': 5, 'late_max': 45, 'early_min': 15, 'early_max': 60, 'ot_min': 45, 'ot_max': 120,
    'annual_max_days': 3, 'sick_max_days': 2,
}
EXTRA_RATES = {'face_share': 0.30}   # نسبة البصمات بالوجه (والباقي بصمة إصبع)
# الضبط الجاهز: مضاعف لمعدّلات الأحداث (مش نسبة الموظفين المتسيّبين ولا الوجه)
PRESETS = {'calm': 1.0, 'medium': 2.0, 'active': 4.0}
_EVENT_RATES = ('late_punctual', 'late_loose', 'absent', 'early', 'overtime', 'forgot_out',
                'presence_skip', 'annual', 'sick', 'emergency')


def default_config():
    cfg = dict(DEFAULTS)
    cfg.update(RATES)            # يُقرأ وقت النداء (الاختبارات بتعدّل RATES)
    cfg.update(EXTRA_RATES)
    return cfg


def clean_config(raw):
    """أي dict ← إعدادات سليمة: أرقام في حدودها، ونِسَب بين 0 و1، والـ(من) ≤ (إلى)."""
    cfg = default_config()
    raw = raw or {}
    for k, (lo, hi) in INT_FIELDS.items():
        try:
            cfg[k] = max(lo, min(hi, int(float(raw.get(k, cfg[k])))))
        except (TypeError, ValueError):
            pass
    for k in PCT_FIELDS:
        try:
            cfg[k] = max(0.0, min(1.0, float(raw.get(k, cfg[k]))))
        except (TypeError, ValueError):
            pass
    for a, b in (('late_min', 'late_max'), ('early_min', 'early_max'), ('ot_min', 'ot_max')):
        if cfg[a] > cfg[b]:
            cfg[a], cfg[b] = cfg[b], cfg[a]
    return cfg


def config(conn):
    import json
    raw = {}
    try:
        raw = json.loads(get_state(conn, 'config') or '{}')
    except (TypeError, ValueError):
        raw = {}
    old = get_state(conn, 'spread')            # الإصدار الأول كان بيخزّن المدى لوحده
    if old and 'spread_in' not in raw:
        raw['spread_in'] = raw['spread_out'] = old
    return clean_config(raw)


def save_config(conn, raw):
    import json
    cfg = clean_config(raw)
    set_state(conn, 'config', json.dumps(cfg, sort_keys=True))
    return cfg


def preset_config(name):
    """ضبط جاهز (هادية/متوسطة/نشيطة): المعدّلات الافتراضية × المضاعف، والباقي افتراضي."""
    cfg = default_config()
    mult = PRESETS.get(name, 1.0)
    for k in _EVENT_RATES:
        cfg[k] = min(1.0, cfg[k] * mult)
    return clean_config(cfg)


def spread(conn):
    return config(conn)['spread_in']


def set_enabled(conn, on, today=None):
    """تشغيل/إيقاف من الصفحة. أوّل تشغيل يملأ من أول الشهر الحالي."""
    ensure_schema(conn)
    if on and not available():
        raise RuntimeError('demo mode is not available: %s is not set' % ENV_VAR)
    today = today or date.today()
    if on:
        if not get_state(conn, 'seed'):
            set_state(conn, 'seed', secrets.token_hex(8))
        if not get_state(conn, 'start_from'):
            set_state(conn, 'start_from', today.replace(day=1).isoformat())
        set_state(conn, 'enabled', '1')
    else:
        set_state(conn, 'enabled', '0')
    _log(conn, 'on' if on else 'off', None, today.isoformat(), '')
    conn.commit()


def set_start(conn, d, today=None):
    """«يملأ من يوم»: يوم في الماضي (أو النهارده) — ويرجع يملأ من عنده."""
    today = today or date.today()
    d = min(d, today)
    set_state(conn, 'start_from', d.isoformat())
    set_state(conn, 'last_run_day', d.isoformat())
    _log(conn, 'settings', None, today.isoformat(), 'start_from ' + d.isoformat())
    conn.commit()


def refill(conn):
    """«املأ الأيام الفايتة»: يعيد المرور من أول يوم — آمن لأن المنفَّذ مسجّل."""
    start = get_state(conn, 'start_from')
    if start:
        set_state(conn, 'last_run_day', start)
        conn.commit()


def _oracle_guard():
    """`demo` لازم مايكونش من مصادر أوراكل — وإلا البوت يرفض يكتب."""
    try:
        from utils import oracle_db
    except Exception:
        return True              # oracledb مش متثبّت: مفيش أوراكل أصلًا
    src = getattr(oracle_db, '_SOURCES', '')
    return ("'%s'" % SOURCE) not in src


# ------------------------------------------------------------ الخطة

def _m(t):
    try:
        h, mi = str(t)[:5].split(':')
        return int(h) * 60 + int(mi)
    except (TypeError, ValueError):
        return None


def periods_of(sh, d):
    """[(بداية، نهاية)] حقيقيّة لشفت اليوم d — الليليّ نهايتُه بكرة، والمقسّم فتراته."""
    base = datetime(d.year, d.month, d.day)
    raw = ([(p['start_time'], p['end_time']) for p in sh.get('periods') or []]
           if sh.get('is_split') else [(sh['start_time'], sh['end_time'])])
    out, prev = [], None
    for s, e in raw:
        sm, em = _m(s), _m(e)
        if sm is None or em is None:
            continue
        s_dt = base + timedelta(minutes=sm)
        while prev is not None and s_dt < prev:
            s_dt += timedelta(days=1)
        e_dt = s_dt.replace(hour=0, minute=0) + timedelta(minutes=em)
        while e_dt <= s_dt:
            e_dt += timedelta(days=1)
        out.append((s_dt, e_dt))
        prev = e_dt
    return out


def _rng(seed, *parts):
    return random.Random('|'.join([str(seed)] + [str(p) for p in parts]))


def plan_day(seed, emp_id, d, sh, cfg=None, profile='auto'):
    """خطةُ يوم عمل: {'status', 'punches': [(وقت، خانة، نوع البصمة)]} — حتميّة.

    profile: auto (عشوائي حسب loose_share) | punctual (منضبط) | loose (بيتأخر كتير)
    | perfect (دايمًا في ميعاده: لا تأخير ولا غياب ولا انصراف بدري ولا نسيان)."""
    rates = cfg = cfg or default_config()
    spread_in, spread_out = cfg['spread_in'], cfg['spread_out']
    per = periods_of(sh, d)
    if not per:
        return {'status': 'no_shift', 'punches': []}
    rng = _rng(seed, emp_id, d.isoformat())
    loose = _rng(seed, emp_id, 'trait').random() < rates['loose_share']
    if profile in ('punctual', 'perfect'):
        loose = False
    elif profile == 'loose':
        loose = True
    absent = rng.random() < rates['absent']
    late = rng.random() < (rates['late_loose'] if loose else rates['late_punctual'])
    early = rng.random() < rates['early']
    ot = rng.random() < rates['overtime']
    forgot = rng.random() < rates['forgot_out']
    skip_presence = rng.random() < rates['presence_skip']
    if profile == 'perfect':
        absent = late = early = ot = forgot = skip_presence = False
    if absent:
        return {'status': 'absent', 'punches': []}
    punches = []
    n = len(per)
    for i, (s, e) in enumerate(per):
        first, last = i == 0, i == n - 1
        if first and late:
            off = spread_in * 60 + rng.randint(cfg['late_min'] * 60, cfg['late_max'] * 60)
        else:
            off = rng.randint(0, spread_in * 60)
        off = min(off, int((e - s).total_seconds() // 3))
        t_in = s + timedelta(seconds=off)
        if last and early:
            t_out = e - timedelta(seconds=rng.randint(cfg['early_min'] * 60, cfg['early_max'] * 60))
        elif last and ot:
            t_out = e + timedelta(seconds=rng.randint(cfg['ot_min'] * 60, cfg['ot_max'] * 60))
        else:
            room = spread_out * 60
            if not last:
                room = min(room, int((per[i + 1][0] - e).total_seconds() * 0.6))
            t_out = e + timedelta(seconds=rng.randint(0, max(0, room)))
        if t_out <= t_in + timedelta(minutes=30):
            t_out = t_in + timedelta(minutes=30, seconds=rng.randint(0, 600))
        punches.append((t_in, 'in%d' % (i + 1), 0))
        if not (last and forgot):
            punches.append((t_out, 'out%d' % (i + 1), 1))
    ps, pe = _m(sh.get('presence_start_time')), _m(sh.get('presence_end_time'))
    if ps is not None and pe is not None and not skip_presence:
        base = datetime(d.year, d.month, d.day)
        a = base + timedelta(minutes=ps)
        if a < per[0][0]:
            a += timedelta(days=1)
        b = a.replace(hour=0, minute=0) + timedelta(minutes=pe)
        while b <= a:
            b += timedelta(days=1)
        lo = max(a, punches[0][0] + timedelta(minutes=10))
        hi = min(b, (punches[-1][0] if punches[-1][2] == 1 else per[-1][1]) - timedelta(minutes=10))
        if hi > lo:
            t = lo + timedelta(seconds=rng.randint(0, int((hi - lo).total_seconds())))
            punches.append((t, 'presence', 0))
    punches.sort(key=lambda p: p[0])
    status = 'late' if late else ('early' if early else ('overtime' if ot else 'on_time'))
    return {'status': status, 'punches': punches}


def leave_roll(seed, emp_id, d, cfg=None):
    """(نوع، أيام عمل) لو اليوم ده بداية إجازة، وإلا None — حتميّ."""
    rates = cfg = cfg or default_config()
    rng = _rng(seed, emp_id, d.isoformat(), 'leave')
    r = rng.random()
    if r < rates['annual']:
        return 'annual', rng.randint(1, cfg['annual_max_days'])
    r -= rates['annual']
    if r < rates['sick']:
        return 'sick', 1 if rng.random() < 0.8 else rng.randint(1, cfg['sick_max_days'])
    r -= rates['sick']
    if r < rates['emergency']:
        return 'emergency', 1
    return None


# ------------------------------------------------------------ التنفيذ

class _Ctx:
    def __init__(self, conn, d_from, d_to, today):
        from utils import workday
        from utils.payroll_engine import _WeeklyOff
        self.conn = conn
        self.shifts = workday.load_shifts(conn)
        self.emps = [r for r in conn.execute(
            'SELECT * FROM employees WHERE COALESCE(is_active, 1) = 1 ORDER BY id').fetchall()]
        # موظف حقيقي (ليه بصمة مش من البوت) مايتلمسش — ولو البوت اتشغّل على قاعدة حيّة —
        # إلا لو المسؤول فعّل «كمّل على البيانات الحقيقية» بنفسه (include_real).
        # ساعتها البوت بيكمّل لكل موظف حقيقي من اليوم اللي بعد آخر بصمة حقيقية ليه،
        # ومابيلمسش أي يوم قبلها ولا أي يوم فيه بصمة حقيقية.
        self.last_real = {r[0]: _d(str(r[1])[:10]) for r in conn.execute(
            "SELECT employee_id, MAX(check_time) FROM attendance_records "
            "WHERE COALESCE(source, 'device') != ? GROUP BY employee_id", (SOURCE,))}
        if not include_real(conn):
            self.emps = [e for e in self.emps if e['id'] not in self.last_real]
        self.choice = employee_choices(conn)
        self.emps = [e for e in self.emps if self.choice.get(e['id'], ('full',))[0] != 'off']
        self.hist = workday.shift_history(conn, [e['id'] for e in self.emps])
        self.holidays = {str(r[0])[:10] for r in conn.execute(
            'SELECT date FROM official_holidays WHERE DATE(date) BETWEEN ? AND ?',
            ((d_from - timedelta(days=7)).isoformat(), (d_to + timedelta(days=30)).isoformat()))}
        try:
            from utils.policies import load as _lp
            default_off = _lp(conn).get('default_weekly_off', day=today)
        except Exception:
            default_off = None
        self.wo = _WeeklyOff(conn, default_off)
        self.done = {(r[0], r[1], r[2]) for r in conn.execute(
            'SELECT employee_id, day, slot FROM demo_done WHERE day >= ?',
            ((d_from - timedelta(days=1)).isoformat(),))}
        self._locked = {}

    def shift_for(self, emp, d):
        from utils import workday
        cur = emp['shift_type'] if 'shift_type' in emp.keys() else None
        return self.shifts.get(workday.shift_on(self.hist.get(emp['id']), cur, d.isoformat()))

    def workday(self, emp, d):
        if d.isoformat() in self.holidays:
            return False
        return (d.isoweekday() % 7) not in self.wo.on(emp, d)

    def locked(self, d):
        if d not in self._locked:
            try:
                from utils.payroll_engine import date_period_locked
                self._locked[d] = bool(date_period_locked(self.conn, d))
            except Exception:
                self._locked[d] = False
        return self._locked[d]


def _d(v):
    try:
        return datetime.strptime(str(v)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _on_leave(conn, emp_id, d):
    return conn.execute(
        "SELECT 1 FROM leave_requests WHERE employee_id = ? AND status = 'approved' "
        "AND COALESCE(is_deleted, 0) = 0 AND COALESCE(leave_duration_type, 'full_day') = 'full_day' "
        "AND DATE(start_date) <= ? AND DATE(end_date) >= ?",
        (emp_id, d.isoformat(), d.isoformat())).fetchone() is not None


def _has_punches(conn, emp_id, day_start, real_only=False):
    """بصمةٌ في نافذة يوم الشفت (مش خروج شفت ليلي إمبارح الصبح). real_only: مش من البوت."""
    lo = (day_start - timedelta(hours=3)).strftime('%Y-%m-%d %H:%M:%S')
    hi = (day_start + timedelta(hours=20)).strftime('%Y-%m-%d %H:%M:%S')
    sql = ('SELECT 1 FROM attendance_records WHERE employee_id = ? AND check_time >= ? '
           'AND check_time < ?')
    args = [emp_id, lo, hi]
    if real_only:
        sql += " AND COALESCE(source, 'device') != ?"
        args.append(SOURCE)
    return conn.execute(sql, args).fetchone() is not None


def _log(conn, kind, emp_id, day, detail):
    conn.execute('INSERT INTO demo_log (kind, employee_id, day, detail) VALUES (?, ?, ?, ?)',
                 (kind, emp_id, day, detail))


def _mark(conn, ctx, emp_id, day, slot, at=''):
    conn.execute('INSERT OR IGNORE INTO demo_done (employee_id, day, slot, at) VALUES (?, ?, ?, ?)',
                 (emp_id, day, slot, at))
    ctx.done.add((emp_id, day, slot))


def _create_leave(conn, ctx, emp, kind, n_days, d):
    """إجازة معتمدة بنفس طريق صفحة الإجازات. يرجّع (رقم الطلب، النهاية) أو None."""
    lt = conn.execute('SELECT * FROM leave_types WHERE law_kind = ? AND COALESCE(is_deleted, 0) = 0 '
                      'ORDER BY id LIMIT 1', (kind,)).fetchone()
    if not lt:
        return None
    end, left, x = d, n_days, d
    while left > 0 and (x - d).days < 14:
        if ctx.workday(emp, x):
            end = x
            left -= 1
        x += timedelta(days=1)
    if any(ctx.locked(d + timedelta(days=i)) for i in range((end - d).days + 1)):
        return None
    from utils.leave_utils import calculate_actual_leave_days, save_leave_balance
    from utils.labor_law import leave_decision
    s_iso, e_iso = d.isoformat(), end.isoformat()
    days_count = calculate_actual_leave_days(conn, s_iso, e_iso, emp['id'], lt['id'])
    if not days_count or days_count <= 0:
        return None
    dec = leave_decision(conn, emp['id'], lt, s_iso, e_iso, days_count)
    if dec['error']:
        return None
    if kind in ('annual', 'emergency') and (not dec['paid'] or dec['warning']):
        return None              # مفيش رصيد (أو سلفة) — الموظف مايطلبهاش
    cur = conn.execute(
        'INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count, '
        'leave_duration_type, start_time, end_time, attachment_path, reason, is_paid_leave, status, '
        "current_step) VALUES (?, ?, ?, ?, ?, 'full_day', NULL, NULL, NULL, '', ?, 'approved', 1)",
        (emp['id'], lt['id'], s_iso, e_iso, days_count, 1 if dec['paid'] else 0))
    lr_id = cur.lastrowid
    conn.execute('INSERT OR IGNORE INTO demo_leaves (leave_request_id, employee_id, kind) VALUES (?, ?, ?)',
                 (lr_id, emp['id'], kind))
    save_leave_balance(conn, emp['id'], d.month, d.year)
    return lr_id, end


def _employee_day(conn, ctx, emp, d, now, seed, cfg, counts):
    eid, ds = emp['id'], d.isoformat()
    hire = _d(emp['hire_date'])
    eos = _d(emp['end_of_service_date']) if 'end_of_service_date' in emp.keys() else None
    if (hire and d < hire) or (eos and d > eos):
        return
    last = ctx.last_real.get(eid)
    if last and d <= last:
        return                   # تاريخ حقيقي: البوت بيكمّل بعده بس
    sh = ctx.shift_for(emp, d)
    if not sh or not ctx.workday(emp, d) or ctx.locked(d) or _on_leave(conn, eid, d):
        return
    mode, profile = ctx.choice.get(eid, ('full', 'auto'))
    plan = plan_day(seed, eid, d, sh, cfg, profile)
    if last and _has_punches(conn, eid, periods_of(sh, d)[0][0], real_only=True):
        return                   # بصمة حقيقية وصلت النهارده: اليوم ده للموظف مش للبوت
    if not plan['punches'] and plan['status'] != 'absent':
        return
    day_start = periods_of(sh, d)[0][0]
    if now < day_start - timedelta(hours=3):
        return                   # اليوم لسه مابدأش
    roll = leave_roll(seed, eid, d, cfg) if mode == 'full' else None
    if roll and (eid, ds, 'leave') not in ctx.done and not _has_punches(conn, eid, day_start):
        got = _create_leave(conn, ctx, emp, roll[0], roll[1], d)
        if got:
            _mark(conn, ctx, eid, ds, 'leave', str(got[0]))
            _log(conn, 'leave', eid, ds, '%s %s→%s' % (roll[0], ds, got[1].isoformat()))
            counts['leaves'] += 1
            return
    if plan['status'] == 'absent':
        if now >= day_start + timedelta(hours=2) and (eid, ds, 'absent') not in ctx.done:
            _mark(conn, ctx, eid, ds, 'absent')
            _log(conn, 'absent', eid, ds, '')
            counts['absent'] += 1
        return
    for t, slot, ctype in plan['punches']:
        if t > now or (eid, ds, slot) in ctx.done:
            continue
        ts = t.strftime('%Y-%m-%d %H:%M:%S')
        if not conn.execute('SELECT 1 FROM attendance_records WHERE employee_id = ? AND check_time = ?',
                            (eid, ts)).fetchone():
            verify = 15 if _rng(seed, eid, 'verify').random() < cfg['face_share'] else 1   # وجه أو بصمة
            conn.execute('INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, '
                         'verify_code, source) VALUES (?, 0, ?, ?, ?, ?)', (eid, ts, ctype, verify, SOURCE))
            counts['punches'] += 1
            _log(conn, 'punch', eid, ds, '%s %s' % (slot, ts[11:]))
        _mark(conn, ctx, eid, ds, slot, ts)


def run_once(conn=None, now=None):
    """دورةٌ واحدة: كل خانةٍ فات وقتُها ولم تُنفَّذ تُنفَّذ. يرجّع العدّادات أو None لو مطفأ."""
    own = conn is None
    if own:
        from utils.db import get_db_connection
        conn = get_db_connection()
    try:
        ensure_schema(conn)
        if not is_on(conn):
            return None
        if not _oracle_guard():
            logger.error('demo bot refused: %r is an Oracle source', SOURCE)
            return None
        now = now or datetime.now()
        today = now.date()
        with _LOCK:
            start = _d(get_state(conn, 'start_from')) or today.replace(day=1)
            last = _d(get_state(conn, 'last_run_day')) or start
            d0 = max(start, last - timedelta(days=1))
            if d0 > today:
                d0 = today
            seed = get_state(conn, 'seed') or '0'
            cfg = config(conn)
            ctx = _Ctx(conn, d0, today, today)
            counts = {'punches': 0, 'leaves': 0, 'absent': 0}
            d = d0
            while d <= today:
                for emp in ctx.emps:
                    _employee_day(conn, ctx, emp, d, now, seed, cfg, counts)
                d += timedelta(days=1)
            set_state(conn, 'last_run_day', today.isoformat())
            set_state(conn, 'last_tick', now.strftime('%Y-%m-%d %H:%M:%S'))
            conn.execute('DELETE FROM demo_log WHERE id <= (SELECT MAX(id) FROM demo_log) - ?', (LOG_KEEP,))
            conn.commit()
            return counts
    finally:
        if own:
            try:
                conn.close()
            except Exception:
                pass


def recent(conn, limit=100):
    ensure_schema(conn)
    return conn.execute(
        'SELECT l.at, l.kind, l.day, l.detail, l.employee_id, '
        'COALESCE(e.arabic_name, e.name) AS emp_name, e.employee_number '
        'FROM demo_log l LEFT JOIN employees e ON e.id = l.employee_id '
        'ORDER BY l.id DESC LIMIT ?', (limit,)).fetchall()


def stats(conn):
    ensure_schema(conn)
    return {
        'punches': conn.execute('SELECT COUNT(*) FROM attendance_records WHERE source = ?',
                                (SOURCE,)).fetchone()[0],
        'leaves': conn.execute('SELECT COUNT(*) FROM demo_leaves').fetchone()[0],
    }


# ------------------------------------------------------------ الخلفيّة

def background_worker(interval=TICK_SECONDS):
    """يدور مع التطبيق: كل دقيقة دورة. مطفأ = لا يكتب شيئًا."""
    from utils.db import _create_new_connection
    while True:
        try:
            conn = _create_new_connection()
            try:
                auto_enable(conn)
                run_once(conn)
            finally:
                conn.close()
        except Exception as e:
            logger.warning('demo bot tick failed: %s', e)
        time.sleep(interval)


def start_background():
    """من app.main (السيرفر وويندوز معًا). بلا متغيّر البيئة لا يبدأ خيط أصلًا."""
    global _STARTED
    if not available() or _STARTED:
        return False
    _STARTED = True
    threading.Thread(target=background_worker, name='demo-bot', daemon=True).start()
    return True
