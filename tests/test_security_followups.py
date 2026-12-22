# -*- coding: utf-8 -*-
"""المؤجّل من فحص الأمان: النسخ الاحتياطي، وصفحات البوابة المحفوظة بعد الخروج، والأسماء
في باقي الصفحات، وإعادة تفعيل الموظف من تنبيه البصمات، والروابط التي تغيّر البيانات،
ونطاق مدير القسم في «فريق اليوم» والصور."""
import base64
import os

from test_security_blockers import web, _user, _login  # noqa: F401  (fixture + helpers)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(*parts):
    return open(os.path.join(ROOT, *parts), encoding='utf-8').read()


def test_backup_needs_the_full_admin_set(web):
    c, con, A, admin = web
    assert c.get('/backup/').status_code == 200
    uid = _user(con, 'danger1', 'admin.danger')
    _login(c, uid, 'danger1')
    r = c.get('/backup/')
    assert r.status_code == 302 and '/backup' not in r.headers['Location']
    assert c.get('/backup/download/db').status_code == 302
    uid = _user(con, 'full1', 'admin.danger', 'admin.users', 'admin.roles', 'salary.view')
    _login(c, uid, 'full1')
    assert c.get('/backup/').status_code == 200


def test_signed_out_clears_cached_portal_pages(web):
    c, con, A, admin = web
    r = c.get('/logout')
    assert r.headers.get('Clear-Site-Data') == '"cache"'
    assert 'window.PWA_SIGNED_OUT = true' in c.get('/login').get_data(as_text=True)
    js = _src('static', 'app', 'pwa.js')
    assert 'PWA_SIGNED_OUT' in js and '/portal/dashboard' in js
    sw = _src('static', 'portal', 'sw.js')
    # البوابة لا تمسح ملفات لوحة الإدارة (admin-*) على نفس الموقع
    assert "key.startsWith('portal-cache')" in sw


def test_names_are_escaped_in_the_remaining_pages():
    base = _src('templates', 'base.html')
    assert 'window.escHtml' in base and 'window.jsArg' in base
    assert '<td>${d.name}</td>' not in _src('templates', 'edit_employee.html')
    assert '<td>${a.asset_name}</td>' not in _src('templates', 'edit_employee.html')
    assert '${role.description}<' not in _src('templates', 'edit_employee.html')
    assert '<td>${info.device_name}</td>' not in _src('templates', 'fingerprint_devices.html')
    assert 'data-name="${employee.name}"' not in _src('templates', 'documents.html')
    monthly = _src('templates', 'monthly_employees_report.html')
    assert "'${r.name}'" not in monthly and '${jsArg(r.name)}' in monthly
    summary = _src('templates', 'attendance_summary.html')
    assert '${empName} (' not in summary and 'data-emp-name="${r.name}"' not in summary


def test_device_role_returns_punches_but_does_not_reactivate(web):
    c, con, A, admin = web
    con.execute('UPDATE employees SET is_active = 0 WHERE id = 2')
    con.commit()
    uid = _user(con, 'dev1', 'attendance.devices')
    _login(c, uid, 'dev1')
    d = c.post('/api/alerts/stopped_punches/2/accept').get_json()
    assert d['success'] and d['reactivated'] is False
    assert con.execute('SELECT is_active FROM employees WHERE id = 2').fetchone()[0] == 0
    _login(c, admin, 'admin', 'admin')
    d = c.post('/api/alerts/stopped_punches/2/accept').get_json()
    assert d['reactivated'] is True
    assert con.execute('SELECT is_active FROM employees WHERE id = 2').fetchone()[0] == 1


def test_links_that_change_data_are_post_only(web):
    c, con, A, admin = web
    con.execute("INSERT INTO fingerprint_devices (id, device_name, device_ip, is_active) VALUES (5, 'D', '10.0.0.5', 1)")
    con.execute("INSERT INTO official_holidays (id, name, date, type) VALUES (9, 'عيد', '2026-12-25', 'national')")
    con.commit()
    assert c.get('/fingerprint/devices/toggle/5').status_code == 405
    assert c.get('/official_holidays/delete/9').status_code == 405
    assert con.execute('SELECT is_active FROM fingerprint_devices WHERE id = 5').fetchone()[0] == 1
    assert con.execute('SELECT 1 FROM official_holidays WHERE id = 9').fetchone()
    c.post('/fingerprint/devices/toggle/5')
    assert con.execute('SELECT is_active FROM fingerprint_devices WHERE id = 5').fetchone()[0] == 0
    c.post('/official_holidays/delete/9')
    assert not con.execute('SELECT 1 FROM official_holidays WHERE id = 9').fetchone()


def test_old_standalone_test_app_is_gone():
    assert not os.path.exists(os.path.join(ROOT, 'fingerprint_app.py'))


def test_department_manager_sees_only_their_team_and_photos(web):
    c, con, A, admin = web
    jpg = base64.b64encode(b'\xff\xd8\xff\xe0' + b'\x00' * 20).decode()
    con.executemany('INSERT INTO user_photos (device_sn, pin, photo_data) VALUES (?, ?, ?)',
                    [('SN', '1', jpg), ('SN', '2', jpg)])
    con.commit()
    uid = _user(con, 'dm2', 'employee.view', role='department_manager', dept=1)
    _login(c, uid, 'dm2', 'department_manager')
    team = c.get('/api/team/today').get_json()['team']
    assert [t['employee_number'] for t in team] == ['1']
    assert c.get('/api/employee-photo/1').status_code == 200
    assert c.get('/api/employee-photo/2').status_code == 404
