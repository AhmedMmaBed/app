# -*- coding: utf-8 -*-
"""تحقّق مستقل من إصلاحات الرواتب (ced1426 و 0fc9333): الآثار الجانبية على باقي النظام.

كل رقم متوقَّع محسوب باليد من السياسة، مش من الدالة اللي بتتختبر.
- العيوب الـ11 اللي التحقق لقاها اتصلحت (70d9fcd وبعده)، فاتشال منها xfail؛ الأرقام زي ما هي.
- سلوك صح أو سلوك اتغيّر عن قصد → اختبار عادي بيثبّته.

التقرير: docs/PAYROLL_FIXES_VERIFICATION.md

المرجع (kit.py): أغسطس 2026 (1–31) يبدأ بالسبت، راحة الجمعة + السبت → 22 يوم شغل.
الأحد 2/8، الاثنين 3/8، الخميس 6/8، الجمعة 7/8.
"""
import pytest

import kit
from kit import (attend, days, emp, excuse, holiday, hourly_perm, metrics, next_day, punch, ramadan,
                 setp, shift, workdays)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


# ====================================================================== ١. بصمات بعد نص الليل (workday.build)

def test_S01_overflow_steals_next_day_early_arrival(env):
    """شفت 10:00–18:00، الأحد عادي، الاثنين دخول 05:45 (جرد) وخروج 18:00.
    يدويًا: الأحد 8 ساعات بلا إضافي. الاثنين حاضر، والإضافي بعد نهاية الشفت بس = 18:00 − 18:00 = 0."""
    conn, pe = env
    shift(conn, 'S10', '10:00', '18:00')
    emp(conn, 1, 'S10')
    attend(conn, 1, t_in='10:00', t_out='18:00', override={'2026-08-03': ('05:45', '18:00')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-02']['hours'] == 8.0 and dd['2026-08-02']['ot_mins'] == 0
    assert dd['2026-08-03']['status'] == 'present' and dd['2026-08-03']['check_in'] == '05:45'
    assert m['ot_weekday_mins'] == 0 and m['partial_days'] == 0


def test_S02_overflow_steals_rest_day_work(env):
    """شفت 10:00–18:00، الخميس عادي، الجمعة (راحة) شغل 05:30–11:30.
    يدويًا: إضافي الراحة = 6 ساعات = 360 د، وإضافي الأيام العادية 0."""
    conn, pe = env
    shift(conn, 'S10', '10:00', '18:00')
    emp(conn, 1, 'S10')
    attend(conn, 1, t_in='10:00', t_out='18:00')
    punch(conn, 1, '2026-08-07 05:30', '2026-08-07 11:30')
    m = metrics(pe, conn, 1)
    assert m['ot_weekend_mins'] == 360 and m['ot_weekday_mins'] == 0


def test_S03_after_midnight_checkout_is_counted_and_displayed(env):
    """الإصلاح نفسه صح: خروج 00:30 من شفت 08:00–16:00 → إضافي 8.5 ساعة = 510 د.
    العرض بالوقت الحقيقي 00:30 (مش 24:30)، واليوم اللي بعده سليم، والتصدير و«اتحسبت إزاي» شغّالين."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', next_day('2026-08-03', '00:30'))})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['ot_weekday_mins'] == 510 and dd['2026-08-03']['ot_mins'] == 510
    assert dd['2026-08-03']['check_out'] == '00:30'
    assert dd['2026-08-04']['status'] == 'present' and dd['2026-08-04']['check_in'] == '08:00'
    from utils.hours_export import build_hours_workbook
    from utils.explain import explain_day
    assert build_hours_workbook(conn, 8, 2026) is not None
    assert explain_day(conn, 1, '2026-08-03') is not None


def test_S04_after_midnight_with_net_of_late(env):
    """«التأخير يُخصم من الإضافي» مع خروج بعد نص الليل: دخول 09:00 (تأخير 60)، خروج 00:30.
    يدويًا: الزيادة بعد 16:00 = 510، المعوَّض = min(60, 510) = 60 → التأخير 0، الإضافي 510 − 60 = 450."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, overtime_net_of_late=1)
    attend(conn, 1, override={'2026-08-03': ('09:00', next_day('2026-08-03', '00:30'))})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['late_mins'] == 0 and m['ot_weekday_mins'] == 450
    assert dd['2026-08-03']['late_mins'] == 0 and dd['2026-08-03']['ot_mins'] == 450


def test_S05_missing_checkout_does_not_steal_normal_next_morning(env):
    """شفت 08:00 → حد الضم 04:00. الاثنين دخول بس، الثلاثاء 08:00–16:00 عادي.
    يدويًا: الاثنين بصمة ناقصة، الثلاثاء حاضر 8 ساعات."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00',)})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-03']['status'] == 'partial'
    assert dd['2026-08-04']['status'] == 'present' and dd['2026-08-04']['hours'] == 8.0
    assert m['partial_days'] == 1


def test_S06_overnight_shift_unaffected(env):
    """الشفت الليلي 22:00–06:00 ماعليهوش ضمّ: كل ليلة 22:00 → 06:00 الصبح.
    يدويًا: 0 تأخير، 0 انصراف، 0 غياب، 0 بصمة ناقصة."""
    conn, pe = env
    shift(conn, 'N', '22:00', '06:00')
    emp(conn, 1, 'N')
    for d in workdays():
        punch(conn, 1, f'{d} 22:00', next_day(d, '06:00'))
    m = metrics(pe, conn, 1)
    assert (m['late_mins'], m['early_mins'], m['absent_days'], m['partial_days']) == (0, 0, 0, 0)


def test_S07_evening_shift_checkout_after_midnight(env):
    """شفت مسائي 15:00–23:00 (مش ليلي)، خروج 01:30 → إضافي 2.5 ساعة = 150 د، واليوم اللي بعده سليم."""
    conn, pe = env
    shift(conn, 'EV', '15:00', '23:00')
    emp(conn, 1, 'EV')
    attend(conn, 1, t_in='15:00', t_out='23:00',
           override={'2026-08-03': ('15:00', next_day('2026-08-03', '01:30'))})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['ot_weekday_mins'] == 150 and m['partial_days'] == 0
    assert dd['2026-08-04']['check_in'] == '15:00'


# ====================================================================== ٢. البصمة المكرّرة (10 دقايق)

def test_S08_double_tap_hides_presence_punch(env):
    """نافذة تواجد 08:00–09:00. الاثنين: 07:56 دخول، 08:04 تواجد، 16:00 خروج. باقي الأيام 08:10–16:00.
    يدويًا: كل يوم فيه بصمة جوه النافذة → تواجد ناقص = 0."""
    conn, pe = env
    shift(conn, 'PR', '08:00', '16:00', presence=('08:00', '09:00'))
    emp(conn, 1, 'PR')
    attend(conn, 1, t_in='08:10', t_out='16:00', override={'2026-08-03': ('07:56', '08:04', '16:00')})
    assert metrics(pe, conn, 1)['presence_missing'] == 0


def test_S09_double_tap_genuine_short_visit_becomes_missing_punch(env):
    """سلوك اتغيّر عن قصد (للتوثيق): دخول 08:00 ومشي 08:07 من غير إذن.
    قبل الإصلاح: حاضر وانصراف 473 د. دلوقتي: «بصمة ناقصة» وانصراف 0 — أخف على الموظف.
    القرار للشركة (التقرير، بند الدبل تاب)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', '08:07')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-03']['status'] == 'partial' and m['partial_days'] == 1 and m['early_mins'] == 0


# ====================================================================== ٣. رمضان (_ramadan_view)

def test_S10_ramadan_hourly_permission_at_end(env):
    """رمضان، شفت 08:00–16:00 → نهاية رمضان 14:00. الاثنين 08:00–13:00 باستئذان معتمد 13:00–14:00.
    يدويًا: الاستئذان لآخر اليوم → الانصراف 0. باقي الأيام 08:00–14:00 → 0."""
    conn, pe = env
    emp(conn, 1)
    ramadan(conn, '2026-08-01', '2026-08-31')
    attend(conn, 1, t_in='08:00', t_out='14:00', override={'2026-08-03': ('08:00', '13:00')})
    hourly_perm(conn, 1, '2026-08-03', '13:00', '14:00')
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['early_mins'] == 0 and dd['2026-08-03']['early_mins'] == 0


def test_S11_ramadan_end_never_after_real_shift_end(env):
    """شفت جزئي 08:00–12:00 (hours_per_day = 8 زي الافتراضي)، رمضان، حضور 08:00–12:00 كل يوم.
    يدويًا: خرج في نهاية شفته → الانصراف 0."""
    conn, pe = env
    shift(conn, 'PT', '08:00', '12:00', hpd=8)
    emp(conn, 1, 'PT')
    ramadan(conn, '2026-08-01', '2026-08-31')
    attend(conn, 1, t_in='08:00', t_out='12:00')
    assert metrics(pe, conn, 1)['early_mins'] == 0


def test_S12_ramadan_overnight_shift(env):
    """رمضان على الشفت الليلي 22:00–06:00 (الساعة المُدارة): 22:00 → 04:00 = 6 ساعات.
    يدويًا: التأخير 0 والانصراف 0."""
    conn, pe = env
    shift(conn, 'N', '22:00', '06:00')
    emp(conn, 1, 'N')
    ramadan(conn, '2026-08-01', '2026-08-31')
    punch(conn, 1, '2026-08-03 22:00', next_day('2026-08-03', '04:00'))
    dd = days(pe, conn, 1)
    assert dd['2026-08-03']['late_mins'] == 0 and dd['2026-08-03']['early_mins'] == 0
    assert metrics(pe, conn, 1)['early_mins'] == 0


def test_S13_ramadan_split_shift(env):
    """مقسّم 08:00–12:00 + 16:00–20:00، رمضان، الاثنين 08–12 و16–18 = 6 ساعات.
    يدويًا (المادة 64، 6 ساعات): الانصراف 0."""
    conn, pe = env
    shift(conn, 'SP', '08:00', '20:00', periods=[('08:00', '12:00'), ('16:00', '20:00')])
    emp(conn, 1, 'SP')
    ramadan(conn, '2026-08-01', '2026-08-31')
    attend(conn, 1, days=['2026-08-03'], override={'2026-08-03': ('08:00', '12:00', '16:00', '18:00')})
    assert metrics(pe, conn, 1)['early_mins'] == 0


# ====================================================================== ٤. التأخير المعوَّض (_late_covered)

def test_S14_split_net_of_late_day_view_matches_month(env):
    """مقسّم 08–12 + 16–20، «التأخير يُخصم من الإضافي»، الاثنين 08:30–12:00 و16:00–20:30.
    يدويًا: تأخير 30، بقي 30 بعد 20:00 → المعوَّض 30 → التأخير 0 والإضافي 30 − 30 = 0، في الشهر وفي اليوم."""
    conn, pe = env
    shift(conn, 'SP', '08:00', '20:00', periods=[('08:00', '12:00'), ('16:00', '20:00')])
    emp(conn, 1, 'SP')
    setp(conn, overtime_net_of_late=1)
    attend(conn, 1, days=['2026-08-03'], override={'2026-08-03': ('08:30', '12:00', '16:00', '20:30')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['late_mins'] == 0 and m['ot_weekday_mins'] == 0
    assert dd['2026-08-03']['late_mins'] == m['late_mins']


# ====================================================================== ٥. المرن «ساعات ثابتة» (_flex_shortfall)

def test_S15_flex_rest_day_work_shows_no_early(env):
    """مرن 8 ساعات، الجمعة (راحة) شغل 09:00–12:00.
    يدويًا: يوم راحة → إضافي راحة 180 د، ومافيش انصراف."""
    conn, pe = env
    shift(conn, 'F', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'F')
    attend(conn, 1)
    punch(conn, 1, '2026-08-07 09:00', '2026-08-07 12:00')
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['ot_weekend_mins'] == 180 and m['early_mins'] == 0
    assert dd['2026-08-07']['status'] == 'weekly_off' and dd['2026-08-07']['early_mins'] == 0


def test_S16_flex_half_day_leave_day_view(env):
    """مرن 8 ساعات، الاثنين إجازة نص يوم معتمدة وبصمة 08:00–12:00.
    يدويًا: يوم إجازة → الانصراف 0 في الشهر وفي اليوم."""
    conn, pe = env
    shift(conn, 'F', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'F')
    attend(conn, 1, override={'2026-08-03': ('08:00', '12:00')})
    lt = conn.execute("SELECT id FROM leave_types WHERE law_kind = 'annual'").fetchone()[0]
    conn.execute("INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count,"
                 " leave_duration_type, status, is_paid_leave) VALUES (1, ?, '2026-08-03', '2026-08-03', 0.5,"
                 " 'half_day', 'approved', 1)", (lt,))
    conn.commit()
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['early_mins'] == 0
    assert dd['2026-08-03']['early_mins'] == 0


def test_S17_flex_shortfall_and_hourly_permission(env):
    """مرن 8 ساعات: الاثنين 08:00–14:00 (6 ساعات) → نقص 120 د انصراف.
    الثلاثاء 08:00–14:00 باستئذان معتمد 14:00–16:00 → النقص مغطّى → 0. المجموع 120."""
    conn, pe = env
    shift(conn, 'F', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'F')
    attend(conn, 1, override={'2026-08-03': ('08:00', '14:00'), '2026-08-04': ('08:00', '14:00')})
    hourly_perm(conn, 1, '2026-08-04', '14:00', '16:00')
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert m['early_mins'] == 120
    assert dd['2026-08-03']['early_mins'] == 120 and dd['2026-08-04']['early_mins'] == 0


def test_S18_flex_shortfall_waived_by_any_excuse(env):
    """سلوك للتوثيق: في المرن أي عذر (حتى «دخول») بيلغي النقص كله.
    الاثنين 10:00–15:00 (5 ساعات، نقص 180) بعذر دخول → 0. في الشفت العادي عذر الدخول بيلغي التأخير بس."""
    conn, pe = env
    shift(conn, 'F', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'F')
    attend(conn, 1, override={'2026-08-03': ('10:00', '15:00')})
    excuse(conn, 1, '2026-08-03', 'in')
    assert metrics(pe, conn, 1)['early_mins'] == 0


# ====================================================================== ٦. حد مراجعة الإضافي في عرض اليوم

def test_S19_short_overtime_day_view_month_and_approvals_screen(env):
    """إضافي 10 د (أقل من حد المراجعة 15): عرض اليوم 0، والشهر 0 و«محتاج مراجعة»،
    وشاشة الموافقات (raw_ot) لسه شايفاه 10 عشان يتوافق عليه."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', '16:10')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    raw = {d['date']: d for d in pe.compute_employee_days(conn, 1, 8, 2026, raw_ot=True)['days']}
    assert dd['2026-08-03']['ot_mins'] == 0 and raw['2026-08-03']['ot_mins'] == 10
    assert m['ot_weekday_mins'] == 0 and m['ot_pending_review'] == [('2026-08-03', 10)]


# ====================================================================== ٧. راحة حدّ الدورة (قاسم 30)

def test_S20_boundary_rest_not_charged_on_full_attendance(env):
    """الإصلاح نفسه صح: حضور الشهر كله → راحة غير مستحقة 0 (كان السبت 1/8 بيتخصم من الكل)."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1)
    assert metrics(pe, conn, 1)['unentitled_rest_days'] == 0


def test_S21_boundary_week_absent_in_previous_cycle_still_charged(env):
    """غايب من 26/7 لـ 30/7 كلها (أيام شغل يوليو)، حاضر أغسطس كله.
    يدويًا بالسياسة («أسبوع من غير شغل راحته غير مستحقة»): أغسطس = 1 (السبت 1/8)."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1, days=['2026-07-%02d' % d for d in (19, 20, 21, 22, 23)])
    attend(conn, 1)
    assert metrics(pe, conn, 1)['unentitled_rest_days'] == 1


# ====================================================================== ٨. نهاية الخدمة (compute_kuwait_eos)

def _eos_basic(conn, eid, term):
    from routes.eos_routes import compute_kuwait_eos
    return compute_kuwait_eos(conn, eid, term, 'termination')['wage_lines'][0]['amount']


def test_S22_eos_daily_paid_uses_rate_on_termination_date(env):
    """يومي: الأجر 8 لحد 31/8 وبعده 10 (زيادة بعد انتهاء الخدمة). انتهاء 30/6/2026.
    يدويًا: 8 × 26 = 208."""
    conn, pe = env
    emp(conn, 1, salary=10, pay_type='daily')
    conn.execute("INSERT INTO employee_salary_history (employee_id, salary, effective_from) VALUES"
                 " (1, 8, '0001-01-01'), (1, 10, '2026-09-01')")
    conn.commit()
    assert _eos_basic(conn, 1, '2026-06-30') == pytest.approx(208)


def test_S23_eos_without_history_uses_file_salary(env):
    """من غير تاريخ رواتب: الأساسي = راتب الملف 400."""
    conn, pe = env
    emp(conn, 1, salary=400)
    assert _eos_basic(conn, 1, '2026-06-30') == pytest.approx(400)


def test_S24_eos_ignores_raise_after_termination(env):
    """شهري: 300 من الأول، 400 من 1/9/2026. انتهاء 30/6/2026 → الأساسي 300."""
    conn, pe = env
    emp(conn, 1, salary=400)
    conn.execute("INSERT INTO employee_salary_history (employee_id, salary, effective_from) VALUES"
                 " (1, 300, '0001-01-01'), (1, 400, '2026-09-01')")
    conn.commit()
    assert _eos_basic(conn, 1, '2026-06-30') == pytest.approx(300)


def test_S25_eos_after_import_raise_without_history(env):
    """التاريخ فيه سطر الترحيل بس (300 من 0001)، والملف 400 بعد استيراد. انتهاء 30/6/2026.
    يدويًا: الراتب الحقيقي يوم الانتهاء 400."""
    conn, pe = env
    emp(conn, 1, salary=400)
    conn.execute("INSERT INTO employee_salary_history (employee_id, salary, effective_from) VALUES"
                 " (1, 300, '0001-01-01')")
    conn.commit()
    assert _eos_basic(conn, 1, '2026-06-30') == pytest.approx(400)


# ====================================================================== ٩. العطلة والمرن (تأكيد إن الشهر سليم)

def test_S26_flex_holiday_work_counts_as_holiday_ot(env):
    """مرن 8 ساعات، عطلة الثلاثاء 4/8 واشتغل 08:00–16:00 → إضافي عطلة 480 د، ومافيش انصراف."""
    conn, pe = env
    shift(conn, 'F', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'F')
    holiday(conn, '2026-08-04')
    attend(conn, 1)
    m = metrics(pe, conn, 1)
    assert m['ot_holiday_mins'] == 480 and m['early_mins'] == 0


# ====================================================================== بعد الإصلاح: رجوع

def test_S27_overflow_counts_after_dedupe(env):
    """الأحد 08:00 و08:01 (ضغطتين) و16:00 = يوم مكتمل بعد شيل التكرار → دخول الاثنين 05:45 مايتسحبش.
    يدويًا: الأحد 8 ساعات بلا إضافي، الاثنين حاضر من 05:45."""
    conn, pe = env
    shift(conn, 'S10b', '10:00', '18:00')
    emp(conn, 1, 'S10b')
    attend(conn, 1, t_in='10:00', t_out='18:00', override={'2026-08-03': ('05:45', '18:00')})
    punch(conn, 1, '2026-08-02 10:01')
    dd = days(pe, conn, 1)
    assert dd['2026-08-02']['ot_mins'] == 0 and dd['2026-08-03']['check_in'] == '05:45'


def test_S28_open_day_beyond_max_span_not_joined(env):
    """دخول الأحد 08:00 من غير خروج، والاثنين (يوم عادي، شفت 10:00) بصمة 05:30: بعد الدخول بـ21.5 ساعة،
    أكتر من 18، فمش خروج الأحد. يدويًا: الأحد بصمة ناقصة، والاثنين أول بصمة 05:30."""
    conn, pe = env
    shift(conn, 'S10c', '10:00', '18:00')
    emp(conn, 1, 'S10c')
    attend(conn, 1, t_in='10:00', t_out='18:00', override={'2026-08-02': ('08:00',), '2026-08-03': ('05:30', '18:00')})
    dd = days(pe, conn, 1)
    assert dd['2026-08-02']['status'] == 'partial' and dd['2026-08-03']['check_in'] == '05:30'


def test_S29_import_raise_writes_salary_history(env):
    """التعديل بالاستيراد بيسجّل في تاريخ الرواتب: record_salary_change بنفس الشكل اللي الاستيراد بيستخدمه.
    (الاستيراد نفسه محتاج طلب HTTP بملف إكسل؛ هنا بنثبت إن التسجيل بيخلّي المكافأة على 400.)"""
    conn, pe = env
    emp(conn, 1, salary=300)
    from utils.pay_history import record_salary_change
    record_salary_change(conn, 1, 400, '2026-06-01', None, previous=300)
    conn.execute('UPDATE employees SET salary = 400 WHERE id = 1')
    conn.commit()
    assert _eos_basic(conn, 1, '2026-06-30') == pytest.approx(400)
    assert _eos_basic(conn, 1, '2026-05-31') == pytest.approx(300)


# ====================================================================== الضمّ بعد نص الليل: حالات زيادة

def test_S01b_missing_checkout_then_early_arrival_next_day(env):
    """شفت 10:00–18:00. الأحد دخول بس (نسي الخروج)، الاثنين دخول بدري 05:45 وخروج 18:00.
    05:45 دخول الاثنين (من غيرها الاثنين مالوش غير بصمة 18:00) → الأحد بصمة ناقصة، الاثنين حاضر،
    ومافيش إضافي وهمي (الإضافي بعد نهاية الشفت بس = 0)."""
    conn, pe = env
    shift(conn, 'S10', '10:00', '18:00')
    emp(conn, 1, 'S10')
    attend(conn, 1, t_in='10:00', t_out='18:00',
           override={'2026-08-02': ('10:00',), '2026-08-03': ('05:45', '18:00')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-02']['status'] == 'partial'
    assert dd['2026-08-03']['status'] == 'present' and dd['2026-08-03']['check_in'] == '05:45'
    assert m['ot_weekday_mins'] == 0 and m['partial_days'] == 1


def test_S01c_long_overtime_past_midnight_still_joins(env):
    """شفت 10:00–18:00. الأحد 10:00 وخروج 02:00 الاثنين، والاثنين عادي 10:00–18:00.
    يدويًا: إضافي الأحد = 02:00 − 18:00 = 8 ساعات = 480 د، والاثنين حاضر من غير إضافي."""
    conn, pe = env
    shift(conn, 'S10', '10:00', '18:00')
    emp(conn, 1, 'S10')
    attend(conn, 1, t_in='10:00', t_out='18:00',
           override={'2026-08-02': ('10:00', next_day('2026-08-02', '02:00'))})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-02']['ot_mins'] == 480 and dd['2026-08-03']['status'] == 'present'
    assert m['ot_weekday_mins'] == 480 and m['partial_days'] == 0


def test_S01d_overtime_past_midnight_with_presence_punch(env):
    """نافذة تواجد 12:00–13:00. الاثنين 08:00، تواجد 12:00، خروج 00:30 الثلاثاء؛ الثلاثاء 08:00، 12:00، 16:00.
    يدويًا: إضافي الاثنين 510 د، والثلاثاء حاضر 8 ساعات من غير إضافي."""
    conn, pe = env
    shift(conn, 'PR', '08:00', '16:00', presence=('12:00', '13:00'))
    emp(conn, 1, 'PR')
    attend(conn, 1, override={'2026-08-03': ('08:00', '12:00', next_day('2026-08-03', '00:30'))},
           t_in='08:00', t_out='16:00')
    for d in workdays():
        if d != '2026-08-03':
            punch(conn, 1, f'{d} 12:00')
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-03']['ot_mins'] == 510 and dd['2026-08-04']['status'] == 'present'
    assert m['ot_weekday_mins'] == 510 and m['partial_days'] == 0 and m['presence_missing'] == 0


def test_S01e_early_leave_does_not_take_next_dawn(env):
    """شفت 10:00–18:00. الأحد 10:00–14:00 (مشي بدري)، الاثنين دخول بدري 05:45 وخروج 18:00.
    يدويًا: الأحد 4 ساعات وانصراف 240 د، الاثنين حاضر ومافيش إضافي."""
    conn, pe = env
    shift(conn, 'S10', '10:00', '18:00')
    emp(conn, 1, 'S10')
    attend(conn, 1, t_in='10:00', t_out='18:00',
           override={'2026-08-02': ('10:00', '14:00'), '2026-08-03': ('05:45', '18:00')})
    m, dd = metrics(pe, conn, 1), days(pe, conn, 1)
    assert dd['2026-08-02']['early_mins'] == 240 and dd['2026-08-03']['check_in'] == '05:45'
    assert m['ot_weekday_mins'] == 0


def test_S01f_double_tapped_exit_after_midnight(env):
    """الاثنين 08:00 وخروج 00:30 اتسجّل مرتين (00:30 و00:31)، والثلاثاء عادي 08:00–16:00.
    يدويًا: إضافي الاثنين 510 د، والثلاثاء أول بصمة 08:00 (التكرار مايبقاش دخوله) ومن غير انصراف."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', next_day('2026-08-03', '00:30'),
                                             next_day('2026-08-03', '00:31'))})
    dd = days(pe, conn, 1)
    assert dd['2026-08-03']['ot_mins'] == 510
    assert dd['2026-08-04']['check_in'] == '08:00' and dd['2026-08-04']['early_mins'] == 0

