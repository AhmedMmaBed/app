# -*- coding: utf-8 -*-
"""السعودية، المادة 107: ساعة الإضافي = أجر الساعة الفعلي + 50% من أجر الساعة الأساسي.

المثال: أساسي 4000، سكن 2000 (الفعلي 6000)، قاسم 30 × 8 ساعات = 240 ساعة.
الأساسي للساعة 16.6667، والفعلي 25، فساعة الإضافي = 25 + 8.3333 = 33.3333 (مش 1.5 × 25 = 37.5،
ولا 1.5 × 16.667 = 25). محسوب باليد.
"""
import pytest

import kit
from kit import allowance, amt, attend, emp, row, setp, workdays

W = workdays()


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def _case(conn, base):
    emp(conn, 1, salary=4000)
    allowance(conn, 1, 'housing', 2000)
    setp(conn, daily_rate_basis=30, weekday_ot_multiplier=1.5, overtime_wage_base=base)
    attend(conn, 1, override={W[0]: ('08:00', '18:00')})


def test_SA01_article_107_formula(env):
    """ساعتين إضافي = 2 × 33.3333 = 66.667."""
    conn, pe = env
    _case(conn, 'saudi_107')
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(2 * (25 + 0.5 * 4000 / 240))


def test_SA02_wage_base_differs(env):
    """للمقارنة: «الأجر الشامل» × 1.5 = 2 × 37.5 = 75 (الفرق اللي كان بيتدفع زيادة)."""
    conn, pe = env
    _case(conn, 'wage')
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(75)


def test_SA03_no_allowances_equals_basic(env):
    """من غير بدلات: الفعلي = الأساسي → 1.5 × 16.667 × 2 = 50."""
    conn, pe = env
    emp(conn, 1, salary=4000)
    setp(conn, daily_rate_basis=30, weekday_ot_multiplier=1.5, overtime_wage_base='saudi_107')
    attend(conn, 1, override={W[0]: ('08:00', '18:00')})
    assert amt(row(pe, conn, 1)['allowances'], 'overtime') == ap(50)
