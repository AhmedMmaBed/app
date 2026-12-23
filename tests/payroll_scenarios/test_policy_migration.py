# -*- coding: utf-8 -*-
"""الترحيل v69: القواعد الموجودة بتتثبّت على السلوك القديم للحاجات اللي بتقلّل صافي موظفين.

- قاعدة موجودة (v68) بتترقّى → سياسة شركة «flex_shortfall_mode = none» متسجّلة (السلوك القديم).
- تثبيت جديد → مافيش سطر، والافتراضي «daily» (الصح).
- تشغيل init_db تاني مابيكرّرش السطر، وسياسة الشركة اللي اتسجّلت بإيدها مابتتلمسش.
"""
import importlib
import os
import sqlite3

import pytest

import kit
from kit import emp, row, shift, attend, workdays

W = workdays()


def _db(tmp_path):
    c = sqlite3.connect(os.path.join(str(tmp_path), 'hr_system.db'))
    c.row_factory = sqlite3.Row
    return c


def _rerun_init(tmp_path, monkeypatch):
    monkeypatch.setenv('HR_DATA_DIR', str(tmp_path))
    import utils.db as db
    importlib.reload(db)
    db.init_db()


def _pins(conn):
    return conn.execute("SELECT value FROM payroll_policies WHERE key = 'flex_shortfall_mode' "
                        "AND revoked_at IS NULL").fetchall()


def test_M01_fresh_install_has_no_pin(tmp_path, monkeypatch):
    conn, pe = kit.make_env(tmp_path, monkeypatch)
    assert _pins(conn) == []


def test_M02_upgrade_from_v68_pins_previous_behavior(tmp_path, monkeypatch):
    """قاعدة v68 فيها موظف مرن نقص 4 ساعات: بعد الترقية صافيه زي ما كان (260) لحد ما الشركة تغيّر السياسة."""
    conn, pe = kit.make_env(tmp_path, monkeypatch)
    shift(conn, 'مرنم', '08:00', '16:00', flex='fixed_hours')
    emp(conn, 1, 'مرنم')
    attend(conn, 1, override={W[0]: ('09:00', '13:00')})
    conn.execute("UPDATE app_settings SET setting_value = '68' WHERE setting_key = 'schema_version'")
    conn.commit()
    conn.close()
    _rerun_init(tmp_path, monkeypatch)
    conn = _db(tmp_path)
    assert [r['value'] for r in _pins(conn)] == ['none']
    import utils.payroll_engine as pe2
    importlib.reload(pe2)
    assert row(pe2, conn, 1)['net'] == pytest.approx(260, abs=0.002)
    _rerun_init(tmp_path, monkeypatch)          # تكرار: مابيضيفش سطر تاني
    assert len(_pins(_db(tmp_path))) == 1


def test_M03_upgrade_keeps_company_choice(tmp_path, monkeypatch):
    """الشركة مسجّلة «daily» بنفسها قبل الترقية → الترقية مابتغيّرش اختيارها."""
    conn, pe = kit.make_env(tmp_path, monkeypatch)
    kit.policy(conn, 'flex_shortfall_mode', 'daily')
    conn.execute("UPDATE app_settings SET setting_value = '68' WHERE setting_key = 'schema_version'")
    conn.commit()
    conn.close()
    _rerun_init(tmp_path, monkeypatch)
    assert [r['value'] for r in _pins(_db(tmp_path))] == ['daily']
