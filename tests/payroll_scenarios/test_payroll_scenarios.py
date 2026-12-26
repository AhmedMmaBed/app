# -*- coding: utf-8 -*-
"""مراجعة الرواتب بحالات حقيقية: كل حالة بتتبني على قاعدة مؤقتة وتعدّي على المحرك الحقيقي
(`utils/payroll_engine.py`)، والنتيجة بتتقارن بحساب يدوي من السياسة المضبوطة.

- حالة صح       → اختبار عادي.
- حالة غلط      → `xfail(strict=True)` والسبب مكتوب؛ لما الكود يتصلح الاختبار هيعدّي وينبّه.
- سياسة مش واضحة → الاختبار بيثبّت سلوك النظام الحالي، والتقرير بيشرح القانون والممارسة.

التقرير الكامل: docs/PAYROLL_SCENARIO_REVIEW.md

المرجع (kit.py): أغسطس 2026 (1–31)، راحة الجمعة + السبت → 22 يوم شغل. راتب 260، قاسم 26
→ أجر اليوم 10، شفت 08:00–16:00 (8 ساعات) → أجر الساعة 1.25. معاملات الإضافي 1.25 / 1.5 / 2.0.

يُشغَّل:  python -m pytest tests/payroll_scenarios -v
"""
import pytest

import kit
from kit import (allowance, amt, attend, days, emp, excuse, holiday, hourly_perm, leave, loan, metrics,
                 next_day, policy, punch, ramadan, row, setp, shift, tx, workdays)

W = workdays()
H = 10 / 8.0          # أجر الساعة المرجعي


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def ap(x, rel=None):
    return pytest.approx(x, abs=0.002)


# ====================================================================== ١. الشهر والخدمة

def test_C01_full_month(env):
    """حضور كامل 22 يوم → الراتب كامل 260."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1)
    r = row(pe, conn, 1)
    assert r['net'] == ap(260) and r['deductions'] == [] and r['allowances'] == []


def test_C02_hire_mid_month_26(env):
    """تعيين يوم الأحد 16/8، قاسم 26 (الافتراضي): بيتخصم 10 أيام شغل قبل التعيين × 10 = 100 → 160.
    سياسة: نفس قاعدة الغياب. التقويمي كان هيدي 260 × 16/31 = 134.19 (انظر C04)."""
    conn, pe = env
    emp(conn, 1, hire='2026-08-16')
    attend(conn, 1, days=workdays(start=16))
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'pre_hire_days') == ap(100) and r['net'] == ap(160)


def test_C03_hire_mid_month_30(env):
    """تعيين 16/8، قاسم 30: 15 يوم تقويمي قبل التعيين × 8.667 = 130 → 130."""
    conn, pe = env
    emp(conn, 1, hire='2026-08-16')
    setp(conn, daily_rate_basis=30)
    attend(conn, 1, days=workdays(start=16))
    assert row(pe, conn, 1)['net'] == ap(130)


def test_C04_hire_mid_month_calendar_proration(env):
    """تعيين 16/8 وسياسة التناسب «تقويمي»: 260 × 16/31 = 134.194."""
    conn, pe = env
    emp(conn, 1, hire='2026-08-16')
    policy(conn, 'proration_basis', 'calendar')
    attend(conn, 1, days=workdays(start=16))
    assert row(pe, conn, 1)['net'] == ap(260 * 16 / 31)


def test_C05_hire_mid_month_allowance_prorated(env):
    """تعيين 16/8 + سكن 104: السكن بنفس النسبة 104 − 104/26×10 = 64 → 160 + 64 = 224."""
    conn, pe = env
    emp(conn, 1, hire='2026-08-16')
    allowance(conn, 1, 'housing', 104)
    attend(conn, 1, days=workdays(start=16))
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'housing') == ap(64) and r['net'] == ap(224)


def test_C06_termination_mid_month_26(env):
    """نهاية خدمة الخميس 20/8، قاسم 26: 7 أيام شغل بعدها × 10 = 70 → 190 (نفس قاعدة C02)."""
    conn, pe = env
    emp(conn, 1, end_of_service_date='2026-08-20', is_active=0)
    attend(conn, 1, days=workdays(end=20))
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'post_service_days') == ap(70) and r['net'] == ap(190)


def test_C07_termination_mid_month_30(env):
    """نهاية خدمة 20/8، قاسم 30: 11 يوم تقويمي بعدها × 8.667 = 95.333 → 164.667.
    (كان بيخصم كمان يوم راحة 1/8 = 8.667 → 156 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1, end_of_service_date='2026-08-20', is_active=0)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1, days=workdays(end=20))
    assert row(pe, conn, 1)['net'] == ap(260 - 11 * 260 / 30)


def test_C09b_day_view_first_saturday_not_unpaid_rest(env):
    """رجوع: عرض اليوم بقاسم 30 — السبت 1/8 مش «راحة غير مدفوعة»، وراحة أسبوع الغياب (14، 15) لسه غير مدفوعة."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    dv = days(pe, conn, 1)
    assert dv['2026-08-01']['rest_unpaid'] is False
    assert dv['2026-08-14']['rest_unpaid'] is True and dv['2026-08-15']['rest_unpaid'] is True


def test_C08_suspension_then_reactivation(env):
    """إيقاف من 9 لـ 20/8 ورجوع (مافيش حالة «إيقاف» في النظام): بيتحسب غياب 10 أيام شغل × 10 = 100 → 160.
    علامة «غير نشط» من غير تاريخ نهاية خدمة مابتأثرش على الكشف (التاريخ هو اللي بيحكم)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, days=[d for d in W if not ('2026-08-09' <= d <= '2026-08-20')])
    conn.execute('UPDATE employees SET is_active = 0 WHERE id = 1')
    conn.commit()
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'absence_deduction') == ap(100) and r['net'] == ap(160)


def test_C09_full_month_basis_30(env):
    """حضور كامل بقاسم 30 → 260. (كان 251.333 بخصم «راحة غير مستحقة» للسبت 1/8 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1)
    assert row(pe, conn, 1)['net'] == ap(260)


# ====================================================================== ٢. التأخير والبصمات

def test_L01_late_inside_grace(env):
    """08:10 (السماح 10) → صفر."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:10', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L02_late_just_after_grace_counts_from_shift_start(env):
    """08:11 → 11 دقيقة من بداية الشفت (مش دقيقة واحدة) × 1.25/60 = 0.229. سياسة «من بداية الشفت» (الافتراضي)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:11', '16:00')})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(11 * H / 60)


def test_L03_repeated_lateness(env):
    """08:30 عشر مرات → 300 دقيقة × 1.25/60 = 6.25."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={d: ('08:30', '16:00') for d in W[:10]})
    assert amt(row(pe, conn, 1)['deductions'], 'lateness_deduction') == ap(6.25)


def test_L04_late_two_hours_every_day_not_capped(env):
    """10:00 كل يوم: 44 ساعة × 1.25 = 55. وقت ماتشتغلش (مش جزاء) فمابيدخلش سقف الـ5 أيام."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, t_in='10:00')
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(55) and r['unexecuted'] == []


def test_L05_late_counted_from_grace_end(env):
    """سياسة «من نهاية السماح»: 08:25 → 15 دقيقة = 0.3125."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, late_count_from='grace_end')
    attend(conn, 1, override={W[0]: ('08:25', '16:00')})
    assert amt(row(pe, conn, 1)['deductions'], 'lateness_deduction') == ap(15 * H / 60)


def test_L06_late_and_stay_late_without_netting(env):
    """09:00–17:00 والإعداد «الإضافي يتخصم منه التأخير» = لأ: تأخير 60 د (1.25) + إضافي 60 د × 1.25 (1.5625)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('09:00', '17:00')})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(1.25)
    assert amt(r['allowances'], 'overtime') == ap(H * 1.25)


def test_L07_late_offset_by_overtime_full(env):
    """09:00–17:00 والإعداد = أيوه: اشتغل 8 ساعات كاملة → مافيش إضافي ومافيش خصم → 260.
    كان المحرك بيخصم التأخير مرتين (258.75) — اتصلح."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, overtime_net_of_late=1)
    attend(conn, 1, override={W[0]: ('09:00', '17:00')})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L08_late_offset_by_overtime_partial(env):
    """09:00–16:30 والإعداد = أيوه: تأخير 60 اتعوض منه 30 → الصافي 30 د = 0.625 → 259.375. (كان 258.75 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    setp(conn, overtime_net_of_late=1)
    attend(conn, 1, override={W[0]: ('09:00', '16:30')})
    assert row(pe, conn, 1)['net'] == ap(260 - 30 * H / 60)


def test_L09_late_offset_by_overtime_with_ot_left(env):
    """08:30–18:00 والإعداد = أيوه: إضافي 120 − 30 = 90 د × 1.25 × 1.25 = 2.344 ومافيش خصم → 262.344.
    (كان 2.344 إضافي − 0.625 تأخير = 261.719 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    setp(conn, overtime_net_of_late=1)
    attend(conn, 1, override={W[0]: ('08:30', '18:00')})
    assert row(pe, conn, 1)['net'] == ap(260 + 1.5 * H * 1.25)


def test_L09b_net_of_late_quarter_day_policy(env):
    """رجوع: سياسة التأخير «ربع يوم» مع «الإضافي يتخصم منه التأخير»:
    09:00–17:00 (اتعوّض كله) → مافيش خصم؛ 09:00–16:30 (اتعوّض نصه) → ربع يوم 2.5 يفضل."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, overtime_net_of_late=1, late_arrival_policy='quarter_day')
    attend(conn, 1, override={W[0]: ('09:00', '17:00'), W[1]: ('09:00', '16:30')})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(2.5)
    assert amt(r['allowances'], 'overtime') == ap(0)
    dv = days(pe, conn, 1)
    assert dv[W[0]]['late_mins'] == 0 and dv[W[1]]['late_mins'] > 0


def test_L10_missing_checkout_first_is_free(env):
    """بصمة دخول بس مرة واحدة، السياسة المتدرجة (0 / 0.25 / 1) → صفر."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00',)})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L11_missing_checkout_three_times(env):
    """3 مرات: 0 + 0.25 + 1 = 1.25 يوم × 10 = 12.5."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={d: ('08:00',) for d in W[:3]})
    assert amt(row(pe, conn, 1)['deductions'], 'missing_punch_penalty') == ap(12.5)


def test_L12_missing_checkin_is_not_lateness(env):
    """بصمة واحدة 16:00 = خروج والدخول ناقص: بصمة ناقصة (أول مرة مجانية) ومش «تأخير 8 ساعات»."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('16:00',)})
    r = row(pe, conn, 1)
    assert r['net'] == ap(260) and metrics(pe, conn, 1)['late_mins'] == 0


def test_L13_missing_checkout_after_late_arrival(env):
    """دخول 09:00 بس: تأخير 60 د (1.25) + بصمة ناقصة أولى (0)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('09:00',)})
    assert row(pe, conn, 1)['net'] == ap(260 - 1.25)


def test_L14_missing_punch_invalid_policy(env):
    """سياسة «اليوم مش صالح»: بصمة ناقصة مرة = يوم كامل = 10."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, missing_punch_policy='invalid')
    attend(conn, 1, override={W[0]: ('08:00',)})
    assert amt(row(pe, conn, 1)['deductions'], 'missing_punch_penalty') == ap(10)


def test_L15_double_tap_is_a_missing_punch(env):
    """الجهاز سجّل 08:00 و08:02 ونسي الخروج: الصح بصمة ناقصة (أول مرة مجانية) → 260. (كان خصم 9.958 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:02')})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L15b_double_tap_then_normal_checkout(env):
    """رجوع: 08:00 و08:02 وخروج 16:00 → يوم عادي، مافيش انصراف ولا بصمة ناقصة."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:02', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260) and metrics(pe, conn, 1)['partial_days'] == 0


def test_L16_missing_presence_punch(env):
    """بصمة تواجد 12:00–13:00 ناقصة 3 أيام، سياسة «جزء من يوم» 0.25 → 0.75 يوم = 7.5."""
    conn, pe = env
    shift(conn, 'تواجد', '08:00', '16:00', presence=('12:00', '13:00'))
    emp(conn, 1, 'تواجد')
    setp(conn, presence_missing_policy='deduct_fraction')
    attend(conn, 1)
    for d in W[3:]:
        punch(conn, 1, f'{d} 12:30')
    assert amt(row(pe, conn, 1)['deductions'], 'presence_penalty') == ap(7.5)


def test_L17_early_leave_grace(env):
    """15:56 جوه سماح الانصراف (5) → صفر؛ 15:50 → 10 د من نهاية الشفت = 0.208."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '15:56'), W[1]: ('08:00', '15:50')})
    assert amt(row(pe, conn, 1)['deductions'], 'early_leave_deduction') == ap(10 * H / 60)


def test_L18_entry_excuse_waives_lateness(env):
    """عذر دخول ليوم وصل فيه 10:00 → مافيش خصم."""
    conn, pe = env
    emp(conn, 1)
    excuse(conn, 1, W[0], 'in')
    attend(conn, 1, override={W[0]: ('10:00', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L19_hourly_permission_cancel_default(env):
    """استئذان 08:00–10:00 ووصل 10:30: السياسة الافتراضية «يلغي» بتسامحه في الـ30 د الزيادة كمان → 260.
    (سياسة مش واضحة — انظر L20)."""
    conn, pe = env
    emp(conn, 1)
    hourly_perm(conn, 1, W[0], '08:00', '10:00')
    attend(conn, 1, override={W[0]: ('10:30', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L20_hourly_permission_reduce(env):
    """نفس L19 بسياسة «يقلل بمدته»: 150 − 120 = 30 د = 0.625."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'hourly_perm_effect', 'reduce')
    hourly_perm(conn, 1, W[0], '08:00', '10:00')
    attend(conn, 1, override={W[0]: ('10:30', '16:00')})
    assert amt(row(pe, conn, 1)['deductions'], 'lateness_deduction') == ap(0.625)


def test_L21_quarter_day_policy(env):
    """سياسة «ربع يوم» و08:15 كل يوم: 120 د × 22 = 44 ساعة = 55. الجزء الجزائي 48.125 < سقف 50 فمابيتقصش."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, late_arrival_policy='quarter_day')
    attend(conn, 1, t_in='08:15')
    assert amt(row(pe, conn, 1)['deductions'], 'lateness_deduction') == ap(55)


def test_L22_half_day_policy_hits_penalty_cap(env):
    """سياسة «نص يوم» و08:20 كل يوم: 240 × 22 د = 110. الوقت الفعلي 440 د = 9.167، والجزاء 100.833 يتقص لسقف
    5 أيام = 50 → الخصم 59.167، والباقي 50.833 «غير منفّذ»."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, late_arrival_policy='half_day')
    attend(conn, 1, t_in='08:20')
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(59.167)
    assert r['unexecuted'][0]['remaining'] == ap(50.833)


def test_L23_ramadan_six_hours_is_not_early_leave(env):
    """رمضان 16–31/8، الشفت 08–16 من غير شفت رمضان، مشي 14:00 (6 ساعات = حد المادة 64) → صفر.
    (كان «انصراف بدري» 120 د × 12 يوم = 30 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    ramadan(conn, '2026-08-16', '2026-08-31')
    attend(conn, 1, override={d: ('08:00', '14:00') for d in workdays(start=16)})
    assert row(pe, conn, 1)['net'] == ap(260)


def test_L23b_ramadan_leaving_before_six_hours(env):
    """رجوع: رمضان 16–31/8، مشي 13:00 (5 ساعات) يوم واحد → انصراف 60 د من 14:00 = 1.25."""
    conn, pe = env
    emp(conn, 1)
    ramadan(conn, '2026-08-16', '2026-08-31')
    attend(conn, 1, override={d: ('08:00', '14:00') for d in workdays(start=16)} | {'2026-08-17': ('08:00', '13:00')})
    assert row(pe, conn, 1)['net'] == ap(260 - 1.25)
    assert days(pe, conn, 1)['2026-08-17']['early_mins'] == 60


# ====================================================================== ٣. الإضافي

def test_O01_short_overtime_pending_review(env):
    """16:10 (10 د < حد المراجعة 15): مابيتصرفش لوحده، وبيطلع تنبيه «محتاج مراجعة»."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '16:10')})
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == 0
    assert 'ot_pending_review' in {w['code'] for w in r['law_warnings']}
    assert metrics(pe, conn, 1)['ot_pending_review'] == [(W[0], 10)]


def test_O02_short_overtime_after_approval(env):
    """نفس O01 واتوافق على 10 د → 10/60 × 1.25 × 1.25 = 0.260."""
    conn, pe = env
    emp(conn, 1)
    from utils.policies import approve_overtime
    approve_overtime(conn, 1, W[0], 10, None)
    conn.commit()
    attend(conn, 1, override={W[0]: ('08:00', '16:10')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(10 / 60 * H * 1.25)


def test_O03_daily_short_overtime_all_held(env):
    """14 د كل يوم × 22 = 308 د (5.1 ساعة) كلها «محتاج مراجعة» ومابيتصرفش منها حاجة من غير موافقة يوم بيوم."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, t_out='16:14')
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == 0
    assert sum(n for _, n in metrics(pe, conn, 1)['ot_pending_review']) == 308


def test_O04_normal_day_overtime(env):
    """08:00–18:00 → 120 د × 1.25 × 1.25 = 3.125."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '18:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(3.125)


def test_O05_early_arrival_is_not_overtime(env):
    """06:00–16:00 → الشفت الثابت بيحسب الإضافي بعد نهاية الشفت بس → صفر (سياسة مش واضحة)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('06:00', '16:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == 0


def test_O06_weekend_overtime(env):
    """السبت 8/8 من 8 لـ 4 → 8 س × 1.25 × 1.5 = 15."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1)
    punch(conn, 1, '2026-08-08 08:00', '2026-08-08 16:00')
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(15)


def test_O07_official_holiday_work(env):
    """عطلة رسمية الثلاثاء 25/8 واشتغل 8 س → 8 × 1.25 × 2.0 = 20 فوق الراتب (اليوم نفسه مدفوع في الراتب).
    سياسة مش واضحة: المادة 68 «ضعف الأجر» — 20 فوق الراتب = 3 أضعاف أجر اليوم في المجموع."""
    conn, pe = env
    emp(conn, 1)
    holiday(conn, '2026-08-25')
    attend(conn, 1)
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == ap(20) and r['net'] == ap(280)


def test_O08_holiday_on_rest_day(env):
    """عطلة رسمية يوم جمعة واشتغل فيها: بتتحسب «راحة» (1.5 = 15) مش «عطلة» (2.0). سياسة مش واضحة."""
    conn, pe = env
    emp(conn, 1)
    holiday(conn, '2026-08-07')
    attend(conn, 1)
    punch(conn, 1, '2026-08-07 08:00', '2026-08-07 16:00')
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(15)


def test_O09_long_overtime_same_day(env):
    """08:00–23:30 → 7.5 س × 1.25 × 1.25 = 11.719 + تنبيه تجاوز ساعتين في اليوم (المادة 66)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', '23:30')})
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == ap(11.719)
    assert 'ot_day_2h' in {w['code'] for w in r['law_warnings']}


def test_O10_day_shift_overtime_past_midnight(env):
    """الاثنين 3/8 من 08:00 لحد 01:00 الثلاثاء → 9 س إضافي × 1.25 × 1.25 = 14.0625.
    كان المحرك بيدي صفر واليوم «بصمة ناقصة» (الخروج راح للثلاثاء) — اتصلح."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', next_day('2026-08-03', '01:00'))})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(9 * H * 1.25)


def test_O11_evening_shift_checkout_after_midnight(env):
    """مسائي 14:00–22:00، خرج 00:30 ثلاث ليالي (3–5/8) → إضافي 3 × 2.5 س × 1.25 × 1.25 = 11.719.
    كان المحرك بيدي صفر إضافي وخصم «انصراف بدري» 960 د → 240 — اتصلح."""
    conn, pe = env
    shift(conn, 'مساء', '14:00', '22:00')
    emp(conn, 1, 'مساء')
    late = {d: ('14:00', next_day(d, '00:30')) for d in ('2026-08-03', '2026-08-04', '2026-08-05')}
    attend(conn, 1, t_in='14:00', t_out='22:00', override=late)
    assert row(pe, conn, 1)['net'] == ap(260 + 7.5 * H * 1.25)


def test_O11b_next_day_early_arrival_not_taken(env):
    """رجوع: نهاري 08–16، الثلاثاء 4/8 دخل 05:50 — بعد حد ضمّ بصمات الفجر (04:00 = 4 ساعات قبل الشفت)،
    فيفضل دخول الثلاثاء ومايتضمّش لخروج الاثنين.
    الاثنين 3/8 عادي 08–16؛ مافيش بصمات ناقصة ولا إضافي ولا خصم."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-04': ('05:50', '16:00')})
    m = metrics(pe, conn, 1)
    assert m['partial_days'] == 0 and m['ot_weekday_mins'] == 0
    dv = days(pe, conn, 1)
    assert dv['2026-08-03']['status'] == 'present' and dv['2026-08-04']['status'] == 'present'
    assert row(pe, conn, 1)['net'] == ap(260)


def test_O11c_day_view_shows_after_midnight_checkout(env):
    """رجوع: عرض اليوم لنفس حالة O10 — الاثنين حاضر بإضافي 540 د، والثلاثاء عادي من غير انصراف بدري."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={'2026-08-03': ('08:00', next_day('2026-08-03', '01:00'))})
    dv = days(pe, conn, 1)
    assert dv['2026-08-03']['status'] == 'present' and dv['2026-08-03']['ot_mins'] == 540
    assert dv['2026-08-04']['early_mins'] == 0 and dv['2026-08-04']['late_mins'] == 0


def test_O12_night_shift_crossing_midnight(env):
    """ليلي 22:00–06:00 الشهر كله، وأول ليلة خرج 08:00 → إضافي 2 س = 3.125، ومافيش بصمات ناقصة."""
    conn, pe = env
    shift(conn, 'ليل', '22:00', '06:00')
    emp(conn, 1, 'ليل')
    for d in W:
        punch(conn, 1, f'{d} 22:00', next_day(d, '08:00' if d == W[0] else '06:00'))
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == ap(3.125) and metrics(pe, conn, 1)['partial_days'] == 0


def test_O13_night_shift_on_rest_day(env):
    """ليلي اشتغل ليلة الجمعة 7/8 (22:00 → 06:00 السبت) → 8 س راحة × 1.5 = 15."""
    conn, pe = env
    shift(conn, 'ليل', '22:00', '06:00')
    emp(conn, 1, 'ليل')
    for d in W + ['2026-08-07']:
        punch(conn, 1, f'{d} 22:00', next_day(d, '06:00'))
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(15)


def test_O14_split_shift(env):
    """مقسّم 08–12 و17–21: أول يوم دخل الفترة التانية 17:20 وخرج 22:00 → تأخير 20 د (0.417) + إضافي 60 د (1.5625)."""
    conn, pe = env
    shift(conn, 'مقسم', '08:00', '21:00', periods=[('08:00', '12:00'), ('17:00', '21:00')])
    emp(conn, 1, 'مقسم')
    for d in W:
        second = ('17:20', '22:00') if d == W[0] else ('17:00', '21:00')
        punch(conn, 1, f'{d} 08:00', f'{d} 12:00', f'{d} {second[0]}', f'{d} {second[1]}')
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(20 * H / 60)
    assert amt(r['allowances'], 'overtime') == ap(H * 1.25)


def test_O15_flex_hours_overtime(env):
    """مرن «ساعات ثابتة» 8: يوم 10 ساعات → إضافي 2 س = 3.125."""
    conn, pe = env
    shift(conn, 'مرن8', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرن8')
    attend(conn, 1, override={W[0]: ('10:00', '20:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(3.125)


def test_O16_flex_hours_shortfall(env):
    """مرن 8 ساعات، يوم 09:00–13:00 (4 ساعات): الناقص 4 س × 1.25 = 5 → 255. (كان 260 — اتصلح.)"""
    conn, pe = env
    shift(conn, 'مرن8', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرن8')
    attend(conn, 1, override={W[0]: ('09:00', '13:00')})
    assert row(pe, conn, 1)['net'] == ap(255)


def test_O16b_flex_shortfall_inside_grace(env):
    """رجوع: مرن 8 ساعات، 09:00–16:57 (نقص 3 د جوه سماح الانصراف 5) → مافيش خصم؛ وعرض اليوم زي الكشف."""
    conn, pe = env
    shift(conn, 'مرن8ب', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرن8ب')
    attend(conn, 1, override={W[0]: ('09:00', '16:57'), W[1]: ('09:00', '13:00')})
    assert row(pe, conn, 1)['net'] == ap(255)
    dv = days(pe, conn, 1)
    assert dv[W[0]]['early_mins'] == 0 and dv[W[1]]['early_mins'] == 240


def test_O17_break_is_excluded(env):
    """شفت 08–17 فيه بريك 60 (8 ساعات صافي)، خرج 19:00 → إضافي 120 د = 3.125."""
    conn, pe = env
    shift(conn, 'بريك', '08:00', '17:00', brk=60)
    emp(conn, 1, 'بريك')
    attend(conn, 1, t_out='17:00', override={W[0]: ('08:00', '19:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(3.125)


def test_O18_overtime_requires_approval(env):
    """سياسة «الإضافي محتاج موافقة» واشتغل 120 د واتوافق على 60 → 60 د = 1.5625."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'overtime_requires_approval', '1')
    from utils.policies import approve_overtime
    approve_overtime(conn, 1, W[0], 60, None)
    conn.commit()
    attend(conn, 1, override={W[0]: ('08:00', '18:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(H * 1.25)


def test_O19_ramadan_extra_hours_only_warned(env):
    """رمضان 16–31/8 واشتغل 8 س عادي: الساعتين فوق الـ6 مابيتصرفوش إضافي، بس تنبيه «رمضان فوق 6». سياسة مش واضحة."""
    conn, pe = env
    emp(conn, 1)
    ramadan(conn, '2026-08-16', '2026-08-31')
    attend(conn, 1)
    r = row(pe, conn, 1)
    assert amt(r['allowances'], 'overtime') == 0
    assert 'ramadan_6h' in {w['code'] for w in r['law_warnings']}


def test_O20_day_view_matches_payroll_for_short_overtime(env):
    """إضافي 10 د: عرض اليوم لازم يقول نفس اللي الكشف بيدفعه (صفر لحد الموافقة)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '16:10')})
    assert days(pe, conn, 1)[W[0]]['ot_mins'] == metrics(pe, conn, 1)['ot_weekday_mins']


def test_O21_overtime_on_full_wage(env):
    """سكن 104: الإضافي والتأخير على الأجر الشامل (364/26/8 = 1.75 للساعة): تأخير 60 د = 1.75، إضافي 60 د = 2.1875."""
    conn, pe = env
    emp(conn, 1)
    allowance(conn, 1, 'housing', 104)
    attend(conn, 1, override={W[2]: ('09:00', '16:00'), W[3]: ('08:00', '17:00')})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'lateness_deduction') == ap(1.75)
    assert amt(r['allowances'], 'overtime') == ap(2.188)


# ====================================================================== ٤. الإجازات والغياب

def test_V01_annual_leave_week(env):
    """سنوية 9–13/8 (5 أيام شغل) → مدفوعة، الصافي 260."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    assert row(pe, conn, 1)['net'] == ap(260) and metrics(pe, conn, 1)['paid_leave_days'] == 5


def test_V02_annual_leave_over_weekend(env):
    """سنوية الخميس 6 → الأحد 9: الجمعة والسبت مش من الإجازة → يومين."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'annual', '2026-08-06', '2026-08-09')
    attend(conn, 1, skip={'2026-08-06', '2026-08-09'})
    assert metrics(pe, conn, 1)['paid_leave_days'] == 2 and row(pe, conn, 1)['net'] == ap(260)


def test_V03_annual_leave_over_holiday(env):
    """سنوية 9–13 وفيها عطلة رسمية 11/8 → 4 أيام إجازة."""
    conn, pe = env
    emp(conn, 1)
    holiday(conn, '2026-08-11')
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    assert metrics(pe, conn, 1)['paid_leave_days'] == 4


def test_V04_sick_tiers_first_in_year(env):
    """مرضية 20 يوم شغل أول السنة: 15 × 100% + 5 × 75% → الخصم 5 × 0.25 × 10 = 12.5."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'sick', '2026-08-02', '2026-08-27')
    attend(conn, 1, skip=set(workdays(start=2, end=27)))
    assert amt(row(pe, conn, 1)['deductions'], 'sick_tier_deduction') == ap(12.5)


def test_V05_sick_tiers_with_prior_sick(env):
    """15 يوم مرضي في مارس (1–19/3/2026 = 15 يوم شغل) + 5 في أغسطس → الأيام 16–20 بـ75% = 12.5."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'sick', '2026-03-01', '2026-03-19')
    leave(conn, 1, 'sick', '2026-08-02', '2026-08-06')
    attend(conn, 1, skip=set(workdays(start=2, end=6)))
    assert amt(row(pe, conn, 1)['deductions'], 'sick_tier_deduction') == ap(12.5)


def test_V06_deleted_sick_leave_not_counted(env):
    """مرضية مارس–أبريل اتمسحت، و5 أيام مرضي في أغسطس → أول 15 يوم بـ100% → صفر. (كان 50 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'sick', '2026-03-01', '2026-04-30')
    conn.execute('UPDATE leave_requests SET is_deleted = 1')
    conn.commit()
    leave(conn, 1, 'sick', '2026-08-02', '2026-08-06')
    attend(conn, 1, skip=set(workdays(start=2, end=6)))
    assert amt(row(pe, conn, 1)['deductions'], 'sick_tier_deduction') == 0


def test_V07_sick_tiers_on_full_wage(env):
    """نفس V04 + سكن 104 → 5 × 0.25 × 14 = 17.5 (شرائح المرضية على الأجر الشامل)."""
    conn, pe = env
    emp(conn, 1)
    allowance(conn, 1, 'housing', 104)
    leave(conn, 1, 'sick', '2026-08-02', '2026-08-27')
    attend(conn, 1, skip=set(workdays(start=2, end=27)))
    assert amt(row(pe, conn, 1)['deductions'], 'sick_tier_deduction') == ap(17.5)


def test_V08_unpaid_leave(env):
    """بدون راتب 9–11/8 → 3 × 10 = 30."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'unpaid', '2026-08-09', '2026-08-11')
    attend(conn, 1, skip=set(workdays(start=9, end=11)))
    assert amt(row(pe, conn, 1)['deductions'], 'unpaid_leave_deduction') == ap(30)


def test_V09_unpaid_leave_over_weekend(env):
    """بدون راتب الخميس 6 → الأحد 9: يومين بس (الراحة مستثناة) = 20."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'unpaid', '2026-08-06', '2026-08-09')
    attend(conn, 1, skip={'2026-08-06', '2026-08-09'})
    assert amt(row(pe, conn, 1)['deductions'], 'unpaid_leave_deduction') == ap(20)


def test_V10_absence_two_days(env):
    """غياب يومين من غير إجازة → 20."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, skip={W[3], W[4]})
    assert amt(row(pe, conn, 1)['deductions'], 'absence_deduction') == ap(20)


def test_V11_absence_around_weekend_26(env):
    """غياب الخميس 6 والأحد 9 (حوالين الراحة)، قاسم 26 → يومين = 20 (الراحة مالهاش سعر على 26)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, skip={'2026-08-06', '2026-08-09'})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'absence_deduction') == ap(20) and r['net'] == ap(240)


def test_V12_absence_whole_week_26(env):
    """غياب أسبوع كامل 9–13 بقاسم 26 → 5 × 10 = 50."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    assert row(pe, conn, 1)['net'] == ap(210)


def test_V13_absence_whole_week_30(env):
    """غياب أسبوع 9–13 بقاسم 30: 5 أيام + راحة الأسبوع (14، 15) = 7 × 8.667 = 60.667 → 199.333.
    (كان 8 أيام، فيهم 1/8 → 190.667 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    assert row(pe, conn, 1)['net'] == ap(260 - 7 * 260 / 30)


def test_V14_punch_on_annual_leave_day(env):
    """سنوية 9–13 وهو بصم الأيام دي: السياسة الافتراضية «الإجازة تفضل» → 260 ورصيد السنوية بيتخصم. سياسة مش واضحة."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    attend(conn, 1)
    assert row(pe, conn, 1)['net'] == ap(260) and metrics(pe, conn, 1)['paid_leave_days'] == 5


def test_V15_worked_during_unpaid_leave(env):
    """بدون راتب 9–13 وهو جه اشتغل: بيتخصم 50 والساعات بتتحسب فعلية — مافيش تنبيه. سياسة مش واضحة."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'unpaid', '2026-08-09', '2026-08-13')
    attend(conn, 1)
    assert amt(row(pe, conn, 1)['deductions'], 'unpaid_leave_deduction') == ap(50)


# ====================================================================== ٥. الفلوس

def test_M01_absence_on_full_wage(env):
    """سكن 104 + غياب يوم → (260 + 104) / 26 = 14."""
    conn, pe = env
    emp(conn, 1)
    allowance(conn, 1, 'housing', 104)
    attend(conn, 1, skip={W[2]})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'absence_deduction') == ap(14) and r['net'] == ap(350)


def test_M02_loan_installment_capped(env):
    """سلفة 300 قسطها 50، الحد 10% من 260 = 26 → يتخصم 26 ويترحل 24 لرصيد السلفة."""
    conn, pe = env
    emp(conn, 1)
    loan(conn, 1, 300, 50)
    attend(conn, 1)
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'loan_installment') == ap(26) and r['unexecuted'][0]['remaining'] == ap(24)


def test_M03_loan_last_installment(env):
    """سلفة 300 قسطها 20 والمدفوع 285 → الباقي 15 بس."""
    conn, pe = env
    emp(conn, 1)
    loan(conn, 1, 300, 20, paid=285)
    attend(conn, 1)
    assert amt(row(pe, conn, 1)['deductions'], 'loan_installment') == ap(15)


def test_M04_penalty_cap_missing_punches(env):
    """10 بصمات ناقصة: 0 + 0.25 + 8 = 8.25 يوم = 82.5 → سقف 5 أيام = 50، والباقي 32.5 غير منفّذ."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={d: ('08:00',) for d in W[:10]})
    r = row(pe, conn, 1)
    assert amt(r['deductions'], 'missing_punch_penalty') == ap(50) and r['unexecuted'][0]['remaining'] == ap(32.5)


def test_M05_admin_penalty_cap(env):
    """جزاء إداري 80 → سقف 5 أيام = 50، والباقي 30 للمراجعة."""
    conn, pe = env
    emp(conn, 1)
    tx(conn, 1, 'admin_penalty', 80)
    attend(conn, 1)
    assert amt(row(pe, conn, 1)['deductions'], 'admin_penalty') == ap(50)


def test_M06_pifss_kuwaiti(env):
    """كويتي 1000 + سكن 200، التأمينات مفعّلة: 1200 × 10.5% = 126."""
    conn, pe = env
    emp(conn, 1, nationality='kuwait', salary=1000)
    allowance(conn, 1, 'housing', 200)
    setp(conn, pifss_enabled=1)
    attend(conn, 1)
    assert amt(row(pe, conn, 1)['deductions'], 'social_insurance_emp') == ap(126)


def test_M07_locked_month_does_not_change(env):
    """اعتماد وقفل أغسطس (240 بعد قسط 20)، وبعدها اتضافت بصمة سبت واتمسح يوم: الكشف المقفول يفضل 240،
    والحساب الحي بيتغير. وسبتمبر بياخد القسط اللي بعده (20)."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1)
    loan(conn, 1, 100, 20)
    pe.attest_hours(conn, 8, 2026, [{'employee_id': 1}], None)
    pe.save_monthly_payroll(conn, 8, 2026, None)
    pe.lock_run(conn, 8, 2026, None)
    conn.commit()
    assert row(pe, conn, 1)['net'] == ap(240)
    punch(conn, 1, '2026-08-08 08:00', '2026-08-08 16:00')
    conn.execute("DELETE FROM attendance_records WHERE check_time LIKE '2026-08-03%'")
    conn.commit()
    assert row(pe, conn, 1)['net'] == ap(240)
    assert pe.compute_monthly_payroll(conn, 8, 2026, live=True)['rows'][0]['net'] != ap(240)
    from datetime import date
    for n in range(1, 31):
        d = date(2026, 9, n)
        if d.isoweekday() not in (5, 6):
            punch(conn, 1, f'{d} 08:00', f'{d} 16:00')
    assert amt(row(pe, conn, 1, 9, 2026)['deductions'], 'loan_installment') == ap(20)


def test_M08_raise_mid_month(env):
    """زيادة من 260 لـ 400 يوم 16: الأساسي (15×260 + 16×400)/31 = 332.258. غياب 4/8 و25/8 بمتوسط الدورة
    (332.258/26 × 2 = 25.558) — سياسة «متوسط الدورة» الافتراضية؛ «راتب اليوم» كانت هتدي 10 + 15.385 = 25.385."""
    conn, pe = env
    emp(conn, 1)
    from utils.pay_history import record_salary_change
    record_salary_change(conn, 1, 400, '2026-08-16', previous=260)
    conn.commit()
    attend(conn, 1, skip={'2026-08-04', '2026-08-25'})
    r = row(pe, conn, 1)
    assert r['basic'] == ap(332.258) and amt(r['deductions'], 'absence_deduction') == ap(25.558)


def test_M09_working_days_divisor(env):
    """قاسم «أيام الجدول» (22): غياب يوم = 260/22 = 11.818."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis='working')
    attend(conn, 1, skip={W[3]})
    assert amt(row(pe, conn, 1)['deductions'], 'absence_deduction') == ap(260 / 22)


def test_M10_daily_paid_worker_on_26(env):
    """عامل باليومية 10 في اليوم، اشتغل 20 من 22 يوم: الشهري المكافئ 10 × 26 = 260 − غياب 2 × 10 → 240.
    بالدفع عن الأيام الفعلية كان 200 (أو 220 لو الـ22 يوم كلهم). سياسة مش واضحة: قاسم 26 مع أسبوع 5 أيام بيزوّد اليومية."""
    conn, pe = env
    emp(conn, 1, salary=10, pay_type='daily')
    attend(conn, 1, days=W[:20])
    assert row(pe, conn, 1)['net'] == ap(240)


# ====================================================================== ٦. نهاية الخدمة (الكويت)

def _eos(conn, *a, **k):
    import importlib
    import routes.eos_routes as R
    importlib.reload(R)
    return R.compute_kuwait_eos(conn, *a, **k)


def test_E01_resignation_four_years(env):
    """استقالة بعد 4 سنين، أجر 260 + سكن 104 = 364 → يومي 14: 4 × 15 = 60 يوم = 840، النص (3–5 سنين) = 420."""
    conn, pe = env
    emp(conn, 1, hire='2022-08-31')
    allowance(conn, 1, 'housing', 104)
    c = _eos(conn, 1, '2026-08-31', 'resignation', leave_days=0)
    assert c['gross_gratuity'] == ap(840) and c['gratuity'] == ap(420)


def test_E02_termination_seven_years(env):
    """إنهاء من صاحب العمل بعد 7 سنين: 5 × 15 + 2 × 26 = 127 يوم × 10 = 1270."""
    conn, pe = env
    emp(conn, 1, hire='2019-08-31')
    assert _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)['gratuity'] == ap(1270)


def test_E03_cap_eighteen_months(env):
    """25 سنة: 75 + 20 × 26 = 595 يوم > السقف 18 شهر (468 يوم) → 4680."""
    conn, pe = env
    emp(conn, 1, hire='2001-08-31')
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)
    assert c['capped'] and c['gratuity'] == ap(4680)


def test_E04_settlement_with_loan_and_leave(env):
    """سنتين (30 يوم = 300) + رصيد إجازة 10 أيام (100) − باقي سلفة 200 → 200."""
    conn, pe = env
    emp(conn, 1, hire='2024-08-31')
    loan(conn, 1, 300, 50, 1, 2026, paid=100)
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=10)
    assert (c['gratuity'], c['leave_amount'], c['loans_total'], c['net']) == (ap(300), ap(100), ap(200), ap(200))


def test_E05_daily_paid_worker(env):
    """يومية 10، 7 سنين: 5 × 10 + 2 × 15 = 80 يوم × 10 = 800 (المادة 51-أ)."""
    conn, pe = env
    emp(conn, 1, hire='2019-08-31', salary=10, pay_type='daily')
    assert _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)['gratuity'] == ap(800)


def test_E06_eos_uses_salary_on_termination_date(env):
    """الراتب 260 لحد 30/9/2026، وزيادة لـ 400 من 1/10 (الملف بقى 400). نهاية خدمة 31/8 → 127 × 10 = 1270.
    (كان 127 × 400/26 = 1953.846 — اتصلح.)"""
    conn, pe = env
    emp(conn, 1, hire='2019-08-31', salary=400)
    from utils.pay_history import record_salary_change
    record_salary_change(conn, 1, 400, '2026-10-01', previous=260)
    conn.commit()
    assert _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)['gratuity'] == ap(1270)
