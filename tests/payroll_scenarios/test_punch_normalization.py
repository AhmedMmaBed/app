# -*- coding: utf-8 -*-
"""تطبيع البصمات قبل حساب اليوم (utils/workday.build).

الافتراضي: نافذة التكرار 3 د، وحد البصمتين القريبتين 30 د → بصمة ناقصة + مراجعة.
أجر الساعة 1.25، والبصمة الناقصة متدرجة 0 / 0.25 / 1 (أول مرة مجانية). القيم محسوبة باليد.
"""
import pytest

import kit
from kit import emp, metrics, next_day, policy, punch, row, shift, days, attend, workdays

W = workdays()

H = 1.25


def ap(x):
    return pytest.approx(x, abs=0.002)


@pytest.fixture
def env(tmp_path, monkeypatch):
    return kit.make_env(tmp_path, monkeypatch)


def raw_count(conn, eid, day):
    return conn.execute('SELECT COUNT(*) FROM attendance_records WHERE employee_id = ? AND DATE(check_time) = ?',
                        (eid, day)).fetchone()[0]


def test_P01_exact_duplicate_import_is_one_punch(env):
    """نفس البصمة 08:00 اتسجّلت مرتين (استيراد مكرّر) + 16:00 → يوم عادي 260. السجلّ الخام فيه 3 بصمات زي ما هو."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:00', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)
    assert raw_count(conn, 1, W[0]) == 3
    assert days(pe, conn, 1)[W[0]]['punch_dropped'] == [f'{W[0]} 08:00:00']


def test_P02_cross_device_duplicate(env):
    """جهاز A 08:00 وجهاز B 08:01 وخروج 16:00 → بصمة دخول واحدة، يوم عادي."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, skip={W[0]})
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type) VALUES (1, 'A', ?, 'I')",
                 (f'{W[0]} 08:00',))
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type) VALUES (1, 'B', ?, 'I')",
                 (f'{W[0]} 08:01',))
    punch(conn, 1, f'{W[0]} 16:00')
    assert row(pe, conn, 1)['net'] == ap(260) and metrics(pe, conn, 1)['partial_days'] == 0


def test_P03_genuine_short_visit_kept_as_recorded(env):
    """08:00 و08:40 (أكتر من حد الـ30 د) = زيارة قصيرة حقيقية: انصراف بدري 440 د × 1.25/60 = 9.1667."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:40')})
    assert row(pe, conn, 1)['net'] == ap(260 - 440 * H / 60)
    assert metrics(pe, conn, 1)['ambiguous_punch_days'] == 0


def test_P04_ambiguous_pair_missing_punch_and_review(env):
    """08:00 و08:12 → ملتبس: بصمة ناقصة (أول مرة مجانية) → 260، ويوم مراجعة واحد وتنبيه في الكشف."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:12')})
    r = row(pe, conn, 1)
    assert r['net'] == ap(260)
    assert metrics(pe, conn, 1)['ambiguous_punch_days'] == 1
    assert 'ambiguous_punch' in {w['code'] for w in r['law_warnings']}
    assert days(pe, conn, 1)[W[0]]['punch_ambiguous'] is True


def test_P05_ambiguous_pair_as_recorded_policy(env):
    """سياسة «زي ما هي»: 08:00 و08:12 دخول وخروج → انصراف 468 د = 9.75، والمراجعة متعلّمة برضه."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'punch_short_pair_action', 'as_recorded')
    attend(conn, 1, override={W[0]: ('08:00', '08:12')})
    assert row(pe, conn, 1)['net'] == ap(260 - 468 * H / 60)
    assert metrics(pe, conn, 1)['ambiguous_punch_days'] == 1


def test_P06_wider_duplicate_window_policy(env):
    """نافذة التكرار 10 د (سياسة): 08:00، 08:08، 16:00 → يوم عادي (08:08 مكرّرة)."""
    conn, pe = env
    emp(conn, 1)
    policy(conn, 'punch_duplicate_window_minutes', '10')
    attend(conn, 1, override={W[0]: ('08:00', '08:08', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)
    assert days(pe, conn, 1)[W[0]]['punch_dropped'] == [f'{W[0]} 08:08:00']


def test_P07_repeated_sync_is_idempotent(env):
    """نفس بصمات الشهر اتسحبت مرتين من الجهاز (كل سطر مكرّر) → نفس النتيجة بالظبط زي مرة واحدة."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('09:00', '17:30')})
    once = row(pe, conn, 1)
    attend(conn, 1, override={W[0]: ('09:00', '17:30')})
    twice = row(pe, conn, 1)
    assert twice['net'] == ap(once['net'])
    assert metrics(pe, conn, 1)['late_mins'] == 60


def test_P08_overnight_double_tap(env):
    """ليلي 22–06: 22:00 و22:01 والخروج 06:00 → ليلة عادية، مافيش بصمات ناقصة ولا انصراف."""
    conn, pe = env
    shift(conn, 'ليل2', '22:00', '06:00')
    emp(conn, 1, 'ليل2')
    for d in W:
        extra = (f'{d} 22:01',) if d == W[0] else ()
        punch(conn, 1, f'{d} 22:00', *extra, next_day(d, '06:00'))
    m = metrics(pe, conn, 1)
    assert m['partial_days'] == 0 and m['early_mins'] == 0
    assert row(pe, conn, 1)['net'] == ap(260)


def test_P09_triple_tap_then_checkout(env):
    """08:00، 08:01، 08:02 (3 ضغطات) و16:00 → يوم عادي، واتشالت بصمتين."""
    conn, pe = env
    emp(conn, 1)
    attend(conn, 1, override={W[0]: ('08:00', '08:01', '08:02', '16:00')})
    assert row(pe, conn, 1)['net'] == ap(260)
    assert len(days(pe, conn, 1)[W[0]]['punch_dropped']) == 2
