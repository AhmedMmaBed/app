# -*- coding: utf-8 -*-
"""نهاية الخدمة: الراتب الساري يوم الانتهاء، ونسخة التصفية.

خدمة 31/8/2019 → 31/8/2026 = 7 سنين: 5 × 15 + 2 × 26 = 127 يوم × أجر اليوم (الراتب ÷ 26).
"""
import importlib

import pytest

import kit
from kit import emp


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def _eos(conn, *a, **k):
    import routes.eos_routes as R
    importlib.reload(R)
    return R.compute_kuwait_eos(conn, *a, **k)


def test_E10_snapshot_fields(env):
    """زيادة لاحقة (400 من 1/10): النسخة فيها راتب يوم الانتهاء 260 ومصدره التاريخ، والملف الحالي 400."""
    conn, _ = env
    emp(conn, 1, hire='2019-08-31', salary=400)
    from utils.pay_history import record_salary_change
    record_salary_change(conn, 1, 400, '2026-10-01', previous=260)
    conn.commit()
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)
    assert c['salary_on_termination'] == ap(260) and c['salary_source'] == 'history'
    assert c['salary_in_file_now'] == ap(400)
    assert (c['hire_date'], c['termination_date']) == ('2019-08-31', '2026-08-31')
    assert c['gratuity'] == ap(127 * 10)


def test_E11_no_history_uses_file(env):
    """مافيش تاريخ رواتب: الملف هو المرجع (260) ومصدره «file»."""
    conn, _ = env
    emp(conn, 1, hire='2019-08-31', salary=260)
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)
    assert c['salary_source'] == 'file' and c['gratuity'] == ap(1270)


def test_E12_raise_before_termination_counts(env):
    """زيادة من 260 لـ 520 سارية 1/6/2026 قبل الانتهاء → الأجر 520/26 = 20 → 127 × 20 = 2540."""
    conn, _ = env
    emp(conn, 1, hire='2019-08-31', salary=520)
    from utils.pay_history import record_salary_change
    record_salary_change(conn, 1, 520, '2026-06-01', previous=260)
    conn.commit()
    assert _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)['gratuity'] == ap(2540)


def test_E13_saved_settlement_prints_snapshot(env):
    """التصفية المحفوظة بتتطبع من نسختها: تعديل الراتب بعد الحفظ مابيغيّرش السجل."""
    import json
    conn, _ = env
    emp(conn, 1, hire='2019-08-31', salary=260)
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)
    conn.execute("INSERT INTO end_of_service_records (employee_id, termination_date, reason, net_payout, breakdown_json)"
                 " VALUES (1, '2026-08-31', 'termination', ?, ?)", (c['net'], json.dumps(c)))
    conn.execute('UPDATE employees SET salary = 999 WHERE id = 1')
    conn.commit()
    saved = json.loads(conn.execute('SELECT breakdown_json FROM end_of_service_records').fetchone()[0])
    assert saved['gratuity'] == ap(1270) and saved['salary_on_termination'] == ap(260)


def test_E14_file_drift_flagged(env):
    """التاريخ آخره 300 (سطر الترحيل) والملف 400 (اتغيّر من غير تاريخ): المكافأة على 400 والمصدر «file_drift»
    عشان يتراجع. 127 × 400/26 = 1953.846."""
    conn, _ = env
    emp(conn, 1, hire='2019-08-31', salary=400)
    conn.execute("INSERT INTO employee_salary_history (employee_id, salary, effective_from) VALUES (1, 300, '0001-01-01')")
    conn.commit()
    c = _eos(conn, 1, '2026-08-31', 'termination', leave_days=0)
    assert c['salary_source'] == 'file_drift' and c['gratuity'] == ap(127 * 400 / 26)
