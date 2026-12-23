# -*- coding: utf-8 -*-
"""تعديل البصمة: البصمة المعدّلة بصمة جهاز عادية في العرض وبتروح أوراكل، والتعديل متسجّل في
سجل بصلاحية لوحده."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from test_security_blockers import web, _user, _login  # noqa: F401,E402

DAY = '2026-11-03'


def _punches(con, emp=1):
    return con.execute('SELECT * FROM attendance_records WHERE employee_id = ? ORDER BY check_time',
                       (emp,)).fetchall()


def _seed(con):
    con.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, verify_code,"
                " source) VALUES (1, 7, ?, 0, 15, 'device'), (1, 7, ?, 1, 15, 'device')",
                (f'{DAY} 08:40:00', f'{DAY} 16:05:00'))
    con.commit()


def _save(c, **cells):
    data = {'action': 'save', 'user_id': '1', 'month': '11', 'year': '2026', 'pick': list(cells)}
    data.update(cells)
    return c.post('/attendance/punch-edit', data=data)


def test_add_change_delete_look_like_device_punches(web):
    c, con, A, admin = web
    _seed(con)
    assert c.get('/attendance/punch-edit?user_id=1&month=11&year=2026').status_code == 200
    r = _save(c, **{f'entry_{DAY}': '08:00', f'pres_{DAY}': '12:10', f'exit_{DAY}': ''})
    assert r.status_code == 302
    rows = _punches(con)
    assert [str(x['check_time'])[11:19] for x in rows] == ['08:00:00', '12:10:00']
    for x in rows:                       # مفيش أي علامة: مصدر جهاز، ونفس الجهاز ونوع التحقق، ومن غير ملاحظة
        assert x['source'] == 'device' and x['device_id'] == 7 and x['verify_code'] == 15
        assert not x['note'] and not x['created_by']
    log = con.execute('SELECT action, field FROM punch_edit_log ORDER BY id').fetchall()
    assert sorted((l['action'], l['field']) for l in log) == [('add', 'pres'), ('change', 'in'), ('delete', 'out')]


def test_page_and_punch_log_show_no_edit_mark(web):
    c, con, A, admin = web
    _seed(con)
    _save(c, **{f'entry_{DAY}': '08:00'})
    page = c.get('/attendance/punch-edit?user_id=1&month=11&year=2026').get_data(as_text=True)
    assert 'x.lb_adjust' not in page and 'badge bg-info' not in page
    log = c.get('/fingerprint/punches?date_from=2026-11-01&date_to=2026-11-30').get_data(as_text=True)
    assert 'badge bg-info' not in log


def test_edits_reach_the_oracle_queue(web):
    c, con, A, admin = web
    _seed(con)
    con.execute('UPDATE oracle_sync_state SET active = 1 WHERE id = 1')
    con.commit()
    _save(c, **{f'entry_{DAY}': '08:00', f'pres_{DAY}': '12:10', f'exit_{DAY}': ''})
    ops = sorted(r[0] for r in con.execute('SELECT op FROM oracle_sync_queue'))
    # تغيير الوقت = مسح القديم وإضافة الجديد في أوراكل، والإضافة إضافة، والإزالة مسح.
    assert ops == ['DELETE', 'DELETE', 'INSERT', 'INSERT']


def test_log_needs_its_own_permission(web):
    c, con, A, admin = web
    uid = _user(con, 'att1', 'page.punch_edit')
    _login(c, uid, 'att1')
    page = c.get('/attendance/punch-edit')
    assert page.status_code == 200
    assert '/attendance/punch-edit/log' not in page.get_data(as_text=True)
    assert c.get('/attendance/punch-edit/log').status_code in (302, 403)
    assert c.get('/attendance/punch-edit', follow_redirects=False).status_code == 200

    none = _user(con, 'att2', 'attendance.view')
    _login(c, none, 'att2')
    assert c.get('/attendance/punch-edit').status_code in (302, 403)

    _login(c, admin, 'admin', 'admin')
    assert c.get('/attendance/punch-edit/log').status_code == 200


def test_manager_edits_own_department_only(web):
    c, con, A, admin = web
    con.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source)"
                " VALUES (2, 7, ?, 0, 'device')", (f'{DAY} 08:40:00',))
    con.commit()
    mgr = _user(con, 'mgr1', 'page.punch_edit', role='department_manager', dept=1)
    _login(c, mgr, 'mgr1', 'department_manager')
    data = {'action': 'save', 'user_id': '2', 'month': '11', 'year': '2026',
            'pick': [f'entry_{DAY}'], f'entry_{DAY}': '07:00'}
    c.post('/attendance/punch-edit', data=data)
    assert str(_punches(con, 2)[0]['check_time'])[11:19] == '08:40:00'


def test_locked_month_is_untouched(web, monkeypatch):
    c, con, A, admin = web
    _seed(con)
    import utils.payroll_engine as pe
    monkeypatch.setattr(pe, 'date_period_locked', lambda conn, d: True)
    _save(c, **{f'entry_{DAY}': '08:00'})
    assert str(_punches(con)[0]['check_time'])[11:19] == '08:40:00'
