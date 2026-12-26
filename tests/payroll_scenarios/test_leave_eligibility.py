# -*- coding: utf-8 -*-
"""الإجازة اللي تتحسب = معتمدة ومش ممسوحة (LEAVE_ELIGIBLE_SQL)، في كل الاستعلامات.

شرائح المرضي الافتراضية: أول 15 يوم 100%، و5 أيام مرضي في أغسطس. القيم محسوبة باليد.
"""
import pytest

import kit
from kit import amt, attend, emp, leave, metrics, row, workdays


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def _august_sick(conn):
    leave(conn, 1, 'sick', '2026-08-02', '2026-08-06')
    attend(conn, 1, skip=set(workdays(start=2, end=6)))


@pytest.mark.parametrize('status', ['rejected', 'pending'])
def test_V20_non_approved_history_not_counted(env, status):
    """مرضية مارس–أبريل حالتها «%s» → مابتتعدش في الشرائح → 5 أيام أغسطس بـ100% → خصم 0."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'sick', '2026-03-01', '2026-04-30')
    conn.execute('UPDATE leave_requests SET status = ?', (status,))
    conn.commit()
    _august_sick(conn)
    assert amt(row(pe, conn, 1)['deductions'], 'sick_tier_deduction') == 0


def test_V21_deleted_unpaid_leave_in_month_not_deducted(env):
    """بدون راتب 9–13 اتمسحت والموظف حضر الأيام دي → 260 ومافيش أيام بدون راتب."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'unpaid', '2026-08-09', '2026-08-13', paid=0)
    conn.execute('UPDATE leave_requests SET is_deleted = 1')
    conn.commit()
    attend(conn, 1)
    assert row(pe, conn, 1)['net'] == ap(260) and metrics(pe, conn, 1)['unpaid_days'] == 0


def test_V22_annual_balance_ignores_deleted(env):
    """رصيد السنوية: إجازة 5 أيام ممسوحة مابتنقصش الرصيد (نفس الرصيد من غيرها)."""
    conn, pe = env
    emp(conn, 1)
    from utils.leave_utils import calculate_leave_balance as bal
    before = bal(conn, 1, 8, 2026)
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    conn.execute('UPDATE leave_requests SET is_deleted = 1')
    conn.commit()
    assert bal(conn, 1, 8, 2026) == before


def test_V23_retro_cancellation_after_lock_keeps_run(env):
    """كشف أغسطس اتحفظ واتقفل وفيه سنوية مدفوعة؛ بعدها الإجازة اتمسحت → السطر المقفول زي ما هو،
    والحساب الحي بس هو اللي بيتغيّر (غياب 5 أيام = 50) — التعديل يحتاج قيد معتمد، مش إعادة فتح."""
    conn, pe = env
    emp(conn, 1)
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    pe.attest_hours(conn, 8, 2026, [{'employee_id': 1}], None)
    pe.save_monthly_payroll(conn, 8, 2026, None)
    pe.lock_run(conn, 8, 2026, None)
    conn.commit()
    saved = conn.execute('SELECT net FROM payroll_run_lines').fetchone()['net']
    conn.execute('UPDATE leave_requests SET is_deleted = 1')
    conn.commit()
    assert saved == ap(260)
    assert conn.execute('SELECT net FROM payroll_run_lines').fetchone()['net'] == ap(260)
    assert metrics(pe, conn, 1)['absent_days'] == 5
