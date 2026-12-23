# -*- coding: utf-8 -*-
"""رمضان (الكويت، المادة 64: 6 ساعات في اليوم، 36 في الأسبوع) — الشفت الفعّال.

رمضان في الحالات دي 16–31/8/2026 (12 يوم شغل). أجر الساعة 1.25، معامل الإضافي العادي 1.25.
السياسة `ramadan_overtime_mode`: «warn» (الافتراضي) = الشغل بعد حدّ رمضان بيتسجّل وبيطلع تنبيه ومابيتدفعش
لوحده؛ «pay» = إضافي من حدّ رمضان. القيم محسوبة باليد.
"""
import pytest

import kit
from kit import emp, metrics, next_day, policy, punch, ramadan, row, shift, days, attend, workdays

W = workdays()
RD = workdays(start=16)          # 12 يوم شغل في رمضان
H = 1.25


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    conn, pe = kit.make_env(tmp_path, monkeypatch)
    ramadan(conn, '2026-08-16', '2026-08-31')
    return conn, pe


def test_R01_full_normal_shift_warn_mode(env):
    """08–16 كل أيام رمضان، الوضع «تنبيه»: مافيش إضافي ولا خصم → 260، و120 د × 12 = 1440 د متسجّلة + تنبيه."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1)
    r = row(pe, conn, 1)
    m = metrics(pe, conn, 1)
    assert r['net'] == ap(260)
    assert m['ramadan_extra_mins'] == 1440 and m['ot_weekday_mins'] == 0
    assert 'ramadan_extra' in {w['code'] for w in r['law_warnings']}


def test_R02_full_normal_shift_pay_mode(env):
    """نفسه والوضع «ادفع»: إضافي 2 س × 12 يوم × 1.25 × 1.25 = 37.5 → 297.5.
    والأسابيع 16–22 و23–29 فيها 40 ساعة > 36 → تنبيهين للمادة 64."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'ramadan_overtime_mode', 'pay')
    attend(conn, 1)
    r = row(pe, conn, 1)
    assert r['net'] == ap(260 + 24 * H * 1.25)
    assert metrics(pe, conn, 1)['ramadan_weeks_over_36h'] == 2
    codes = {w['code'] for w in r['law_warnings']}
    assert 'ramadan_week_36h' in codes and 'ramadan_extra' not in codes


def test_R03_left_before_ramadan_limit(env):
    """مشي 13:00 يوم رمضان واحد (5 ساعات) والباقي 08–14 → انصراف 60 د = 1.25."""
    conn, pe = env
    emp(conn, 1)
    over = {d: ('08:00', '14:00') for d in RD}
    over[RD[0]] = ('08:00', '13:00')
    attend(conn, 1, override=over)
    assert row(pe, conn, 1)['net'] == ap(260 - H)


def test_R04_evening_shift(env):
    """مسائي 14–22 في رمضان: الحد 20:00. مشي 20:00 كل يوم إلا يوم 19:00 → انصراف 60 د = 1.25."""
    conn, pe = env
    shift(conn, 'مساءر', '14:00', '22:00')
    emp(conn, 1, 'مساءر')
    over = {d: ('14:00', '20:00') for d in RD}
    over[RD[1]] = ('14:00', '19:00')
    attend(conn, 1, t_in='14:00', t_out='22:00', override=over)
    assert row(pe, conn, 1)['net'] == ap(260 - H)


def test_R05_explicit_ramadan_shift_from_history(env):
    """الشركة عاملة شفت رمضان 09–15 (6 ساعات) بيسري من 16/8: 09–15 كل يوم → مافيش خصم ولا دقايق زيادة."""
    conn, pe = env
    shift(conn, 'رمضان6', '09:00', '15:00', hpd=6)
    emp(conn, 1)
    from utils.workday import record_shift_change
    record_shift_change(conn, 1, 'رمضان6', '2026-08-16', previous='صباح')
    conn.commit()
    attend(conn, 1, override={d: ('09:00', '15:00') for d in RD})
    assert row(pe, conn, 1)['net'] == ap(260)
    assert metrics(pe, conn, 1)['ramadan_extra_mins'] == 0


def test_R06_flex_fixed_hours(env):
    """مرن 8 ساعات: 6 ساعات في رمضان = مكتمل (مافيش نقص). يوم 7 ساعات: «تنبيه» = 60 د متسجّلة ومن غير إضافي."""
    conn, pe = env
    shift(conn, 'مرنر', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرنر')
    over = {d: ('09:00', '15:00') for d in RD}
    over[RD[0]] = ('09:00', '16:00')
    attend(conn, 1, override=over)
    assert row(pe, conn, 1)['net'] == ap(260)
    m = metrics(pe, conn, 1)
    assert m['ramadan_extra_mins'] == 60 and m['ot_weekday_mins'] == 0


def test_R07_flex_fixed_hours_pay_mode(env):
    """نفسه بالوضع «ادفع»: الساعة السابعة إضافي = 1 × 1.25 × 1.25 = 1.5625."""
    conn, pe = env
    shift(conn, 'مرنر2', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرنر2')
    policy(conn, 'ramadan_overtime_mode', 'pay')
    over = {d: ('09:00', '15:00') for d in RD}
    over[RD[0]] = ('09:00', '16:00')
    attend(conn, 1, override=over)
    assert row(pe, conn, 1)['net'] == ap(260 + H * 1.25)


def test_R08_overnight_shift(env):
    """ليلي 22–06 في رمضان: الحد 04:00. خرج 04:00 كل ليالي رمضان → مافيش انصراف ولا بصمة ناقصة."""
    conn, pe = env
    shift(conn, 'ليلر', '22:00', '06:00')
    emp(conn, 1, 'ليلر')
    for d in W:
        punch(conn, 1, f'{d} 22:00', next_day(d, '04:00' if d in RD else '06:00'))
    m = metrics(pe, conn, 1)
    assert m['early_mins'] == 0 and m['partial_days'] == 0
    assert row(pe, conn, 1)['net'] == ap(260)


def test_R09_day_view_matches_payroll(env):
    """عرض اليوم زي الكشف: مشي 13:00 يوم رمضان → انصراف 60 د في الاتنين."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={RD[0]: ('08:00', '13:00')})
    assert days(pe, conn, 1)[RD[0]]['early_mins'] == 60
    assert metrics(pe, conn, 1)['early_mins'] == 60


def test_R10_split_shift_unchanged(env):
    """المقسّم مش بيتعدّل في رمضان (حدود الفترات هي المرجع) — مايقعش، والحساب زي برّه رمضان."""
    conn, pe = env
    shift(conn, 'مقسمر', '08:00', '17:00', periods=[('08:00', '12:00'), ('13:00', '17:00')])
    emp(conn, 1, 'مقسمر')
    for d in W:
        punch(conn, 1, f'{d} 08:00', f'{d} 12:00', f'{d} 13:00', f'{d} 17:00')
    assert row(pe, conn, 1)['net'] == ap(260)
