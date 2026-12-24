# -*- coding: utf-8 -*-
"""مراحل الإضافي في عرض اليوم: الفعلي، والمعلّق، والمعتمد، والمستحق (= اللي الكشف بيدفعه)."""
import pytest

import kit
from kit import emp, metrics, policy, row, days, attend, workdays

W = workdays()


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def test_S01_short_overtime_pending_then_approved(env):
    """10 د بعد الشفت (تحت حد المراجعة 15): فعلي 10، معلّق 10، مستحق 0. بعد موافقة 10 د: مستحق 10 = الكشف."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '16:10')})
    d = days(pe, conn, 1)[W[0]]
    assert (d['ot_actual_mins'], d['ot_pending_mins'], d['ot_approved_mins'], d['ot_mins']) == (10, 10, None, 0)
    from utils.policies import approve_overtime
    approve_overtime(conn, 1, W[0], 10, None)
    conn.commit()
    d = days(pe, conn, 1)[W[0]]
    assert (d['ot_actual_mins'], d['ot_pending_mins'], d['ot_approved_mins'], d['ot_mins']) == (10, 0, 10, 10)
    assert metrics(pe, conn, 1)['ot_weekday_mins'] == 10


def test_S02_requires_approval_partial(env):
    """السياسة «محتاج موافقة»: اشتغل 120 واتوافق 60 → مستحق 60، والمعلّق صفر (القرار اتاخد)."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'overtime_requires_approval', '1')
    attend(conn, 1, override={W[0]: ('08:00', '18:00')})
    d = days(pe, conn, 1)[W[0]]
    assert (d['ot_actual_mins'], d['ot_pending_mins'], d['ot_mins']) == (120, 120, 0)
    from utils.policies import approve_overtime
    approve_overtime(conn, 1, W[0], 60, None)
    conn.commit()
    d = days(pe, conn, 1)[W[0]]
    assert (d['ot_actual_mins'], d['ot_pending_mins'], d['ot_approved_mins'], d['ot_mins']) == (120, 0, 60, 60)
    assert d['ot_mins'] == metrics(pe, conn, 1)['ot_weekday_mins']


def test_S03_below_minimum_is_not_pending(env):
    """«أقل حد للإضافي» 30 د وسياسته بتلغي اللي تحته: 20 د → مستحق 0 ومش معلّق."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'overtime_min_minutes', '30')
    attend(conn, 1, override={W[0]: ('08:00', '16:20')})
    d = days(pe, conn, 1)[W[0]]
    assert (d['ot_actual_mins'], d['ot_pending_mins'], d['ot_mins']) == (20, 0, 0)
