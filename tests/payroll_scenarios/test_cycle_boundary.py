# -*- coding: utf-8 -*-
"""حدّ الدورة على قاسم 30: الأسبوع اللي بيقطعه أول الدورة أو آخرها بيتحكم عليه بأيامه كلها.

الأسبوع بيبدأ الأحد، والراحة جمعة + سبت. أجر اليوم على 30 = 260 / 30 = 8.6667.
القيم المتوقعة محسوبة باليد، مش من المحرك.
"""
from datetime import date, timedelta

import pytest

import kit
from kit import emp, metrics, punch, row, setp, days

D30 = 260 / 30.0


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def work_range(conn, eid, start, end, skip=()):
    """بصمة 08–16 لكل يوم شغل (مش جمعة ولا سبت) من start لـ end."""
    d, e = date.fromisoformat(start), date.fromisoformat(end)
    while d <= e:
        if d.isoweekday() not in (5, 6) and d.isoformat() not in skip:
            punch(conn, eid, f'{d} 08:00', f'{d} 16:00')
        d += timedelta(days=1)


def cycle_start(conn, day):
    conn.execute('UPDATE system_settings SET payroll_period_start_day = ? WHERE id = 1', (day,))
    conn.commit()


def test_B01_previous_week_worked_full_salary(env):
    """أغسطس بيبدأ سبت. اشتغل 26–30/7 والشهر كله → السبت 1/8 مستحق → 260، ومافيش مراجعة."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-07-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)
    assert metrics(pe, conn, 1)['rest_review_days'] == 0


def test_B02_previous_week_absent_rest_is_charged(env):
    """غاب 26–30/7 كلها (والبيانات موجودة: حضر أول يوليو) → الأسبوع كله غياب → السبت 1/8 غير مستحق
    → خصم يوم = 8.667 → 251.333. (شهر يوليو هو اللي بيخصم أيام الغياب نفسها.)"""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-07-01', '2026-07-24')
    work_range(conn, 1, '2026-08-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260 - D30)
    assert days(pe, conn, 1)['2026-08-01']['rest_unpaid'] is True


def test_B03_previous_week_paid_leave_counts(env):
    """26–30/7 إجازة سنوية مدفوعة → الأسبوع مستحق → 260."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-07-01', '2026-07-24')
    kit.leave(conn, 1, 'annual', '2026-07-26', '2026-07-30')
    work_range(conn, 1, '2026-08-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)


def test_B04_no_history_flags_review_not_deduction(env):
    """النظام مافيهوش أي حضور قبل أغسطس (تثبيت جديد) → مايتخصمش، ويتعلّم «محتاج مراجعة» يوم واحد."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-08-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)
    assert metrics(pe, conn, 1)['rest_review_days'] == 1
    dv = days(pe, conn, 1)['2026-08-01']
    assert dv['rest_unpaid'] is False and dv['rest_review'] is True


def test_B05_hired_on_first_saturday(env):
    """اتعيّن السبت 1/8: مافيش يوم شغل مطلوب قبله في الأسبوع → السبت مايتخصمش → 260."""
    conn, pe = env
    emp(conn, 1, hire='2026-08-01')
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-08-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)
    assert metrics(pe, conn, 1)['rest_review_days'] == 0


def test_B06_month_starting_friday(env):
    """مايو 2026 بيبدأ جمعة (جمعة + سبت راحة في أول الدورة). اشتغل آخر أبريل والشهر كله → 260."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-04-01', '2026-05-31')
    assert row(pe, conn, 1, month=5, year=2026)['net'] == ap(260)


def test_B07_month_starting_friday_previous_week_absent(env):
    """مايو بيبدأ جمعة، وغاب 26–30/4 → الجمعة والسبت 1–2/5 غير مستحقين → 260 − 2 × 8.667 = 242.667."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    work_range(conn, 1, '2026-04-01', '2026-04-24')
    work_range(conn, 1, '2026-05-01', '2026-05-31')
    assert row(pe, conn, 1, month=5, year=2026)['net'] == ap(260 - 2 * D30)


def test_B08_cycle_16_to_15_absent_first_day_only(env):
    """دورة 16/7–15/8 (بتبدأ خميس). غاب الخميس 16/7 بس، واشتغل 12–15/7 قبل الدورة
    → الأسبوع مستحق من أيامه اللي برّه → خصم يوم الغياب بس 8.667 → 251.333 (من غير ما الجمعة والسبت يتخصموا)."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    cycle_start(conn, 16)
    work_range(conn, 1, '2026-07-01', '2026-08-31', skip={'2026-07-16'})
    assert row(pe, conn, 1)['net'] == ap(260 - D30)


def test_B09_cycle_26_to_25_full_attendance(env):
    """دورة 26/7–25/8 وحضور كامل → 260."""
    conn, pe = env
    emp(conn, 1)
    setp(conn, daily_rate_basis=30)
    cycle_start(conn, 26)
    work_range(conn, 1, '2026-07-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)


def test_B10_divisor_26_unaffected(env):
    """قاسم 26 مابيسعّرش الراحة: غياب 26–30/7 مالوش أثر على أغسطس → 260."""
    conn, pe = env
    emp(conn, 1)
    work_range(conn, 1, '2026-07-01', '2026-07-24')
    work_range(conn, 1, '2026-08-01', '2026-08-31')
    assert row(pe, conn, 1)['net'] == ap(260)
