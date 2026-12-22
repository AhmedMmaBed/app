# -*- coding: utf-8 -*-
"""ما قبل الرفع على main: أرقام المال لمن يرى الرواتب فقط، وإلغاء نهاية الخدمة يرجّع
ما سوّته، وصورة الجهاز لا تتحوّل صفحة، وصفحة الخطأ لا تكشف التفاصيل، وما يكتبه
المستخدمون يدخل الصفحات نصًّا."""
import base64
import importlib
import os
import sqlite3
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv('HR_DATA_DIR', str(tmp_path))
    import utils.db as db
    importlib.reload(db)
    db.init_db()
    con = sqlite3.connect(db.DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("INSERT INTO departments_master (id, name) VALUES (1, 'المبيعات'), (2, 'المخازن')")
    con.execute("INSERT INTO employees (id, employee_number, name, hire_date, salary, nationality, gender,"
                " is_active, department, position) VALUES"
                " (1, '1', 'مبيعات', '2020-01-01', 600, 'Egypt', 'male', 1, 'المبيعات', 'مندوب'),"
                " (2, '2', 'مخازن', '2020-01-01', 450, 'Egypt', 'male', 1, 'المخازن', 'أمين')")
    con.execute("INSERT INTO employee_loans (id, employee_id, principal, monthly_installment, start_month,"
                " start_year, status) VALUES (1, 1, 300, 50, 1, 2025, 'active')")
    con.commit()
    import utils.auth as auth
    importlib.reload(auth)
    auth.get_current_license_info = lambda: {'ok': True}
    import app as A
    importlib.reload(A)
    A.app.before_request_funcs[None] = [f for f in A.app.before_request_funcs.get(None, [])
                                        if f.__name__ not in ('check_license_globally', 'enforce_plan_features')]
    A.app.config['TESTING'] = True
    c = A.app.test_client()
    admin = con.execute("SELECT id FROM users WHERE role = 'admin'").fetchone()[0]
    _login(c, admin, 'admin', 'admin')
    return c, con, A, admin


def _user(con, username, *codes, role='hr', dept=None):
    con.execute("INSERT INTO users (username, password, role, full_name, managed_department_id)"
                " VALUES (?, 'x', ?, ?, ?)", (username, role, username, dept))
    uid = con.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone()[0]
    rid = con.execute('INSERT INTO roles (name) VALUES (?)', ('دور ' + username,)).lastrowid
    if codes:
        marks = ','.join('?' * len(codes))
        con.execute(f'INSERT INTO role_permissions (role_id, permission_id) SELECT ?, id FROM permissions'
                    f' WHERE code IN ({marks})', (rid, *codes))
    con.execute('INSERT INTO user_roles (user_id, role_id) VALUES (?, ?)', (uid, rid))
    con.commit()
    return uid


def _login(c, uid, username, role='hr'):
    with c.session_transaction() as s:
        s.clear()
        s.update({'user_id': uid, 'role': role, 'username': username})


# ------------------------------------------------------------ المال لمن يرى الرواتب

def test_profile_hides_money_without_salary_view(web):
    c, con, A, admin = web
    d = c.get('/api/employees/profile?employee_id=1').get_json()
    assert d['employee']['basic'] == 600 and d['loans']

    uid = _user(con, 'hr1', 'employee.view', 'page.employee_profile')
    _login(c, uid, 'hr1')
    d = c.get('/api/employees/profile?employee_id=1').get_json()
    assert d['success'] and d['employee']['name'] == 'مبيعات'
    assert d['employee']['basic'] is None
    assert d['salary_structure'] == {'basic': None, 'fixed_earnings': [], 'monthly_total': None}
    assert d['loans'] == []
    assert all(a.get('category') != 'pay' for a in d['audit'])


def test_profile_is_limited_to_the_managers_department(web):
    c, con, A, admin = web
    uid = _user(con, 'dm1', 'employee.view', 'page.employee_profile', role='department_manager', dept=1)
    _login(c, uid, 'dm1', 'department_manager')
    assert c.get('/api/employees/profile?employee_id=1').status_code == 200
    assert c.get('/api/employees/profile?employee_id=2').status_code == 404
    assert c.get('/api/employees/profile/attendance?employee_id=2&month=1&year=2026').status_code == 404


def test_employee_list_hides_salary_without_salary_view(web):
    c, con, A, admin = web
    assert {e['salary'] for e in c.get('/api/employees').get_json()['employees']} == {600, 450}
    uid = _user(con, 'hr2', 'employee.view', 'page.employees')
    _login(c, uid, 'hr2')
    assert {e['salary'] for e in c.get('/api/employees').get_json()['employees']} == {None}


def test_salary_items_and_eos_calc_need_more_than_viewing(web):
    c, con, A, admin = web
    uid = _user(con, 'v1', 'employee.view', 'page.eos')
    _login(c, uid, 'v1')
    assert c.get('/api/employees/salary_items?employee_id=1').status_code == 403
    assert c.get('/api/eos/calculate?employee_id=1&termination_date=2026-01-01'
                 '&reason=resignation').status_code == 403


def test_dashboard_money_only_with_salary_view(web):
    c, con, A, admin = web
    con.execute("INSERT INTO payroll_ledger_postings (month, year, employees_count, total_basic, total_allowances,"
                " total_deductions, total_net, entry_hash, chain_hash) VALUES (1, 2026, 2, 1050, 0, 0, 1050, 'h', 'c')")
    con.commit()
    d = c.get('/api/dashboard/analytics').get_json()
    assert d['charts']['payroll_trend'] and d['open_items']['loans_outstanding'] == 300

    uid = _user(con, 'nobody')
    _login(c, uid, 'nobody')
    d = c.get('/api/dashboard/analytics').get_json()
    assert d['charts']['payroll_trend'] == [] and d['open_items']['loans_outstanding'] is None
    assert c.get('/api/recent-activities').get_json()['recent_salaries'] == []


def test_custom_report_without_salary_view_has_hours_but_no_money(web):
    c, con, A, admin = web
    q = '/api/fingerprint/custom_employees_report?start_date=2026-01-01&end_date=2026-01-31'
    d = c.get(q).get_json()
    assert d['success'] and d['show_money'] is True

    uid = _user(con, 'rep1', 'report.view', 'page.reports', 'employee.view')
    _login(c, uid, 'rep1')
    d = c.get(q).get_json()
    assert d['success'] and d['show_money'] is False and d['rows']
    for r in d['rows']:
        assert r['salary'] is None and r['financials'] == {} and 'required_hours' in r['stats']
    page = c.get('/fingerprint/custom_employees_report?start_date=2026-01-01&end_date=2026-01-31')
    assert page.status_code == 200
    assert '<!-- المالي -->' not in page.get_data(as_text=True)


# ------------------------------------------------------------ إلغاء نهاية الخدمة

def test_eos_cancel_needs_payroll_approval_and_restores_loans_and_debts(web):
    c, con, A, admin = web
    from utils import deduction_balances as DB_
    DB_.ensure_schema(con)
    con.execute("INSERT INTO payroll_deduction_balances (id, run_id, employee_id, month, year, code, name,"
                " original, deducted, remaining, status) VALUES (7, 1, 1, 12, 2025, 'x', 'دين', 40, 0, 40,"
                " 'pending_review')")
    con.commit()
    r = c.post('/eos/terminate', data={'employee_id': '1', 'termination_date': '2026-01-15',
                                       'reason': 'resignation', 'notes': '', 'leave_days': '0'})
    assert r.status_code in (200, 302)
    rec = con.execute('SELECT id FROM end_of_service_records WHERE employee_id = 1').fetchone()
    assert rec
    assert con.execute('SELECT status FROM employee_loans WHERE id = 1').fetchone()[0] == 'settled'
    assert con.execute('SELECT status FROM payroll_deduction_balances WHERE id = 7').fetchone()[0] == 'settled_eos'

    uid = _user(con, 'hr3', 'page.eos', 'employee.edit')
    _login(c, uid, 'hr3')
    c.post(f'/eos/cancel/{rec[0]}')
    assert con.execute('SELECT 1 FROM end_of_service_records WHERE id = ?', (rec[0],)).fetchone()

    _login(c, admin, 'admin', 'admin')
    c.post(f'/eos/cancel/{rec[0]}')
    assert not con.execute('SELECT 1 FROM end_of_service_records WHERE id = ?', (rec[0],)).fetchone()
    assert con.execute('SELECT status FROM employee_loans WHERE id = 1').fetchone()[0] == 'active'
    assert not con.execute("SELECT 1 FROM loan_payments WHERE loan_id = 1 AND source = 'eos'").fetchone()
    assert con.execute('SELECT status FROM payroll_deduction_balances WHERE id = 7').fetchone()[0] == 'pending_review'


# ------------------------------------------------------------ الصورة والرؤوس وصفحة الخطأ

def test_device_photo_is_served_only_as_jpeg_or_png(web):
    c, con, A, admin = web
    html = 'data:text/html;base64,' + base64.b64encode(b'<script>alert(1)</script>').decode()
    svg = 'data:image/svg+xml;base64,' + base64.b64encode(b'<svg onload="alert(1)"/>').decode()
    jpg = base64.b64encode(b'\xff\xd8\xff\xe0' + b'\x00' * 20).decode()
    con.executemany('INSERT INTO user_photos (device_sn, pin, photo_data) VALUES (?, ?, ?)',
                    [('SN', '1', html), ('SN', '2', svg), ('SN', '3', jpg)])
    con.commit()
    assert c.get('/api/employee-photo/1').status_code == 404
    assert c.get('/api/employee-photo/2').status_code == 404
    r = c.get('/api/employee-photo/3')
    assert r.status_code == 200 and r.mimetype == 'image/jpeg'
    assert r.headers['X-Content-Type-Options'] == 'nosniff'


def test_every_response_says_nosniff(web):
    c, con, A, admin = web
    assert c.get('/login').headers.get('X-Content-Type-Options') == 'nosniff'


def test_error_page_hides_details_outside_debug(web):
    c, con, A, admin = web
    A.app.debug = False
    with A.app.test_request_context('/'):
        body, code = A.internal_server_error(RuntimeError('no such table: secret_table'))
    assert code == 500 and 'secret_table' not in body
    src = open(os.path.join(ROOT, 'templates', 'errors', '500.html'), encoding='utf-8').read()
    assert 'or True' not in src


# ------------------------------------------------------------ ما يكتبه المستخدمون يدخل نصًّا

def _src(*parts):
    return open(os.path.join(ROOT, 'templates', *parts), encoding='utf-8').read()


def test_user_text_is_escaped_in_the_flagged_pages():
    portal = _src('portal', 'index.html')
    assert '"${r.reason}"' not in portal and '${pEsc(r.reason)}' in portal
    assert '>${m.name}<' not in portal
    report = _src('employee_detailed_report.html')
    assert '>${leave.reason}<' not in report and '${hEsc(leave.reason)}' in report
    custom = _src('custom_employees_report.html')
    assert '${r.name}\n' not in custom and "explainDay(${r.id}, '" not in custom
    emps = _src('employees.html')
    assert "quickPortalModal(${emp.id}, '" not in emps
    profile = _src('employee_profile.html')
    assert "generatePortalLink(${id}, '" not in profile


def test_flask_stack_is_on_patched_versions():
    req = open(os.path.join(ROOT, 'requirements.txt'), encoding='utf-8').read().split()
    pins = dict(x.split('==') for x in req if '==' in x)

    def v(s):
        return tuple(int(p) for p in s.split('.'))
    assert v(pins['Flask']) >= (3, 1, 3)
    assert v(pins['Werkzeug']) >= (3, 1, 9)
    assert v(pins['Jinja2']) >= (3, 1, 6)
