# -*- coding: utf-8 -*-
"""أدوات بناء حالات الرواتب: قاعدة مؤقتة، شفتات، موظفين، بصمات، إجازات — ثم المحرك الحقيقي.

الشهر المرجعي: أغسطس 2026 (الدورة 1–31). يبدأ بالسبت. الراحة الافتراضية الجمعة + السبت
→ 22 يوم شغل (الأحد–الخميس): 2–6، 9–13، 16–20، 23–27، 30–31.
الموظف المرجعي: راتب 260، قاسم 26 → أجر اليوم 10، شفت 8 ساعات → أجر الساعة 1.25.
"""
import importlib
import sys
import os
import sqlite3
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

MONTH, YEAR = 8, 2026


def make_env(tmp_path, monkeypatch):
    monkeypatch.setenv('HR_DATA_DIR', str(tmp_path))
    import utils.db as db
    importlib.reload(db)
    db.init_db()
    conn = sqlite3.connect(os.path.join(str(tmp_path), 'hr_system.db'))
    conn.row_factory = sqlite3.Row
    conn.execute('DELETE FROM official_holidays')
    shift(conn, 'صباح', '08:00', '16:00')
    conn.commit()
    import utils.payroll_engine as pe
    importlib.reload(pe)
    return conn, pe


def shift(conn, name, start, end, hpd=8, flex='none', brk=0, presence=None, periods=None):
    conn.execute("INSERT INTO shift_types (name, start_time, end_time, hours_per_day, flex_mode, is_active,"
                 " break_minutes, presence_start_time, presence_end_time, is_split) VALUES (?,?,?,?,?,1,?,?,?,?)",
                 (name, start, end, hpd, flex, brk, presence[0] if presence else None,
                  presence[1] if presence else None, 1 if periods else 0))
    if periods:
        sid = conn.execute('SELECT id FROM shift_types WHERE name = ?', (name,)).fetchone()[0]
        for i, (a, b) in enumerate(periods, 1):
            conn.execute('INSERT INTO shift_periods (shift_type_id, seq, start_time, end_time) VALUES (?,?,?,?)',
                         (sid, i, a, b))
    conn.commit()


def emp(conn, eid, shift_name='صباح', salary=260, hire='2020-01-01', **kw):
    cols = {'id': eid, 'employee_number': str(eid), 'name': f'E{eid}', 'arabic_name': f'موظف {eid}',
            'department': 'D', 'position': 'P', 'hire_date': hire, 'salary': salary,
            'is_active': 1, 'shift_type': shift_name, 'nationality': 'Egypt', 'gender': 'male'}
    cols.update(kw)
    conn.execute(f"INSERT INTO employees ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                 list(cols.values()))
    conn.commit()


def setp(conn, **kw):
    for k, v in kw.items():
        conn.execute('INSERT INTO salary_settings_v2 (setting_name, setting_value) VALUES (?, ?) '
                     'ON CONFLICT(setting_name) DO UPDATE SET setting_value = excluded.setting_value', (k, str(v)))
    conn.commit()


def punch(conn, eid, *stamps):
    for s in stamps:
        conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type)"
                     " VALUES (?, 'T', ?, 'I')", (eid, s))
    conn.commit()


def workdays(skip=(), start=1, end=31):
    out = []
    for n in range(start, end + 1):
        d = date(YEAR, MONTH, n)
        if d.isoweekday() not in (5, 6) and d.isoformat() not in skip:
            out.append(d.isoformat())
    return out


def attend(conn, eid, days=None, t_in='08:00', t_out='16:00', override=None, skip=()):
    """بصمتين لكل يوم شغل؛ override = {يوم: (دخول، خروج) أو (دخول,) أو ()}."""
    override = override or {}
    for d in (days if days is not None else workdays()):
        if d in skip:
            continue
        ts = override.get(d, (t_in, t_out))
        punch(conn, eid, *[t if ' ' in t else f'{d} {t}' for t in ts])


def leave(conn, eid, kind, start, end, paid=None):
    lt = conn.execute('SELECT id, is_paid FROM leave_types WHERE law_kind = ?', (kind,)).fetchone()
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    conn.execute("INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count,"
                 " leave_duration_type, status, is_paid_leave) VALUES (?,?,?,?,?, 'full_day', 'approved', ?)",
                 (eid, lt['id'], start, end, days, lt['is_paid'] if paid is None else paid))
    conn.commit()


def holiday(conn, d, name='عطلة'):
    conn.execute("INSERT INTO official_holidays (name, date, type, is_paid) VALUES (?, ?, 'رسمية', 1)", (name, d))
    conn.commit()


def allowance(conn, eid, code, amount, start=None, end=None):
    tid = conn.execute('SELECT id FROM payroll_item_types WHERE code = ?', (code,)).fetchone()[0]
    conn.execute("INSERT INTO employee_salary_items (employee_id, item_type_id, calc_method, amount, is_active,"
                 " start_date, end_date) VALUES (?, ?, 'fixed', ?, 1, ?, ?)", (eid, tid, amount, start, end))
    conn.commit()


def tx(conn, eid, code, amount, month=MONTH, year=YEAR):
    tid = conn.execute('SELECT id FROM payroll_item_types WHERE code = ?', (code,)).fetchone()[0]
    conn.execute("INSERT INTO payroll_transactions (employee_id, item_type_id, month, year, amount, status)"
                 " VALUES (?, ?, ?, ?, ?, 'active')", (eid, tid, month, year, amount))
    conn.commit()


def loan(conn, eid, principal, inst, start_month=MONTH, start_year=YEAR, paid=0):
    lid = conn.execute("INSERT INTO employee_loans (employee_id, principal, monthly_installment, start_month,"
                       " start_year, status) VALUES (?,?,?,?,?, 'active')",
                       (eid, principal, inst, start_month, start_year)).lastrowid
    if paid:
        conn.execute("INSERT INTO loan_payments (loan_id, amount, source, month, year) VALUES (?, ?, 'manual', 1, 2026)",
                     (lid, paid))
    conn.commit()
    return lid


def row(pe, conn, eid, month=MONTH, year=YEAR):
    return next(r for r in pe.compute_monthly_payroll(conn, month, year)['rows'] if r['employee_id'] == eid)


def metrics(pe, conn, eid, month=MONTH, year=YEAR):
    return pe.compute_month_metrics(conn, month, year)[eid]


def days(pe, conn, eid, month=MONTH, year=YEAR):
    return {d['date']: d for d in pe.compute_employee_days(conn, eid, month, year)['days']}


def item(items, code):
    return next((i for i in items if i['code'] == code), None)


def amt(items, code):
    i = item(items, code)
    return round(i['amount'], 3) if i else 0.0


def policy(conn, key, value, effective_from='2020-01-01'):
    """سياسة شركة بتاريخ سريان (utils/policies) — زي ما الشاشة بتسجلها."""
    from utils.policies import add
    add(conn, key, value, effective_from, None, note='حالة اختبار')
    conn.commit()


def ramadan(conn, start, end):
    conn.execute('CREATE TABLE IF NOT EXISTS ramadan_periods (id INTEGER PRIMARY KEY, start_date TEXT, end_date TEXT)')
    conn.execute('INSERT INTO ramadan_periods (start_date, end_date) VALUES (?, ?)', (start, end))
    conn.commit()


def excuse(conn, eid, d, side):
    conn.execute("INSERT INTO attendance_excuses (employee_id, date, reason, type, side) VALUES (?, ?, 'عذر', 'excuse', ?)",
                 (eid, d, side))
    conn.commit()


def hourly_perm(conn, eid, d, t_from, t_to):
    lt = conn.execute("SELECT id FROM leave_types WHERE law_kind = 'hourly'").fetchone()[0]
    conn.execute("INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count,"
                 " leave_duration_type, start_time, end_time, status, is_paid_leave)"
                 " VALUES (?, ?, ?, ?, 0, 'hourly', ?, ?, 'approved', 1)", (eid, lt, d, d, t_from, t_to))
    conn.commit()


def next_day(d, t):
    return f'{(date.fromisoformat(d) + timedelta(days=1)).isoformat()} {t}'
