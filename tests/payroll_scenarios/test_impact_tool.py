# -*- coding: utf-8 -*-
"""tools/payroll_impact.py: بيطلع الفرق بين الكشف المحفوظ والحساب الحي، ومابيكتبش في القاعدة."""
import hashlib
import os
import sys

import pytest

import kit
from kit import attend, emp, leave, workdays

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'tools'))


def _sha(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()


def test_I01_locked_run_difference_reported_read_only(tmp_path, monkeypatch):
    conn, pe = kit.make_env(tmp_path, monkeypatch)
    emp(conn, 1)
    emp(conn, 2)
    leave(conn, 1, 'annual', '2026-08-09', '2026-08-13')
    attend(conn, 1, skip=set(workdays(start=9, end=13)))
    attend(conn, 2)
    pe.attest_hours(conn, 8, 2026, [{'employee_id': 1}, {'employee_id': 2}], None)
    pe.save_monthly_payroll(conn, 8, 2026, None)
    pe.lock_run(conn, 8, 2026, None)
    conn.execute('UPDATE leave_requests SET is_deleted = 1')      # إلغاء بأثر رجعي بعد الاعتماد
    conn.commit()
    conn.close()
    db = os.path.join(str(tmp_path), 'hr_system.db')
    before = _sha(db)
    import payroll_impact
    rows = payroll_impact.compare(db)
    assert _sha(db) == before                                       # الأصل مااتلمسش
    r1 = next(r for r in rows if r['employee_id'] == 1)
    r2 = next(r for r in rows if r['employee_id'] == 2)
    assert r1['status'] == 'approved' and r1['saved_net'] == pytest.approx(260)
    assert r1['diff'] == pytest.approx(-50, abs=0.002)               # 5 أيام × 10 بقت غياب
    assert r2['diff'] == pytest.approx(0, abs=0.0005)
