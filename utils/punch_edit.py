# -*- coding: utf-8 -*-
"""تعديل البصمة داخل النظام — زي «تسوية البصمة» من غير رقم كتاب.

لكل يوم ٣ خانات (دخول، وتواجد، وخروج) بنفس نوافذ صفحة التسوية (utils/punch_reconcile).
الفرق إن البصمة المعدّلة بتفضل بصمة جهاز عادية في كل العرض:
- مصدرها `device`، ومفيش ملاحظة، ورقم الجهاز ونوع التحقق من آخر بصمة جهاز للموظف.
- تغيير الوقت بيعدّل نفس البصمة، فالجهاز ونوع التحقق بيفضلوا زي ما هم.
- بتوصل أوراكل بنفس التريجرات اللي بتبعت بصمة الجهاز (إضافة، وتعديل، ومسح).

**السجل:** كل تعديل بيتسجّل في `punch_edit_log` (مين، وإمتى، والقديم والجديد). السجل ده مش ظاهر
في أي صفحة حضور ولا تقرير، وبيفتح من صفحة لوحده بصلاحية `attendance.punch_edit_log` بس.
لو مفيش سجل، أي حد معاه الصفحة يقدر يزوّد ساعات لنفسه أو لغيره ومفيش طريقة تعرف.

الشهر اللي كشفه اتقفل مابيتلمسش.
"""
import json
from datetime import datetime

from utils import punch_reconcile as pr

FIELDS = pr.FIELDS
_DEVICE_SOURCES = "(source IS NULL OR source IN ('device', 'adms', ''))"


def ensure_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS punch_edit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        day TEXT NOT NULL,
        field TEXT NOT NULL,
        action TEXT NOT NULL,
        old_times TEXT,
        new_time TEXT,
        user_id INTEGER,
        created_at TEXT DEFAULT (datetime('now', 'localtime'))
    )''')


def _device_defaults(conn, emp_id):
    """رقم الجهاز ونوع التحقق من آخر بصمة جهاز للموظف، عشان البصمة الجديدة تتعرض زي التانيين."""
    r = conn.execute(f'''SELECT device_id, verify_code FROM attendance_records
                         WHERE employee_id = ? AND {_DEVICE_SOURCES} AND COALESCE(device_id, 0) != 0
                         ORDER BY check_time DESC LIMIT 1''', (emp_id,)).fetchone()
    if r:
        return r['device_id'], r['verify_code']
    return 0, 1


def _code(codes, key):
    c = str(codes.get(key, '')).strip()
    return int(c) if c.lstrip('-').isdigit() else 0


def _log(conn, emp_id, d, key, action, olds, new_ts, by_user):
    conn.execute('''INSERT INTO punch_edit_log (employee_id, day, field, action, old_times, new_time, user_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)''',
                 (emp_id, d, key, action, json.dumps([str(r['check_time']) for r in olds]), new_ts, by_user))


def save(conn, user_id, values, windows, codes, by_user=None):
    """يحفظ الخانات المتعلّم عليها. values: {'entry_2026-10-05': '08:03', 'exit_2026-10-05': '', ...}.
    خانة فاضية = امسح بصمات نافذتها اليوم ده.
    يُرجع {'saved', 'cleared', 'locked': [days], 'errors': [..]}."""
    ensure_schema(conn)
    emp = pr._employee(conn, user_id)
    if not emp:
        return {'errors': [pr._tr('gB.pr_no_emp', 'لا يوجد موظف برقم %(n)s', n=user_id)]}
    try:
        from utils.payroll_engine import date_period_locked
    except Exception:
        date_period_locked = None
    out = {'saved': 0, 'cleared': 0, 'locked': [], 'errors': []}
    keys = {f: k for f, k, _l in FIELDS}
    dev = None
    for name in sorted(values):
        field, _, d = name.partition('_')
        key = keys.get(field)
        if not key:
            continue
        try:
            datetime.strptime(d, '%Y-%m-%d')
        except ValueError:
            continue
        if date_period_locked:
            try:
                if date_period_locked(conn, d):
                    if d not in out['locked']:
                        out['locked'].append(d)
                    continue
            except Exception:
                pass
        raw = values[name]
        t = pr._norm_time(raw)
        if t is False or (t and pr.window_of(t, windows) != key):
            out['errors'].append(f'{d} {pr._lbl(key)}: ' + pr._tr(
                'gB.pr_not_in_win', 'الوقت «%(t)s» ليس داخل نافذة %(w)s', t=raw, w=pr._lbl(key)))
            continue
        existing = conn.execute('''SELECT id, check_time FROM attendance_records
                                   WHERE employee_id = ? AND check_time >= ? AND check_time <= ?
                                   ORDER BY check_time''',
                                (emp['id'], f'{d} 00:00:00', f'{d} 23:59:59')).fetchall()
        olds = [r for r in existing
                if pr.window_of(str(r['check_time']).replace('T', ' ')[11:19], windows) == key]
        if t is None:                                  # فاضية = امسح
            if not olds:
                continue
            for r in olds:
                conn.execute('DELETE FROM attendance_records WHERE id = ?', (r['id'],))
            _log(conn, emp['id'], d, key, 'delete', olds, None, by_user)
            out['cleared'] += len(olds)
            continue
        new_ts = f'{d} {t}'
        if len(olds) == 1 and str(olds[0]['check_time']).replace('T', ' ')[:19] == new_ts:
            continue                                   # نفس الوقت: مفيش تغيير
        if olds:
            # الخروج بياخد آخر بصمة، والباقي أول بصمة: دي اللي بتتعدّل، والزيادة في النافذة تتشال.
            keep = olds[-1] if key == 'out' else olds[0]
            conn.execute('UPDATE attendance_records SET check_time = ? WHERE id = ?', (new_ts, keep['id']))
            for r in olds:
                if r['id'] != keep['id']:
                    conn.execute('DELETE FROM attendance_records WHERE id = ?', (r['id'],))
            _log(conn, emp['id'], d, key, 'change', olds, new_ts, by_user)
        else:
            if dev is None:
                dev = _device_defaults(conn, emp['id'])
            conn.execute('''INSERT INTO attendance_records (employee_id, device_id, check_time, check_type,
                                                            verify_code, source)
                            VALUES (?, ?, ?, ?, ?, 'device')''',
                         (emp['id'], dev[0], new_ts, _code(codes, key), dev[1]))
            _log(conn, emp['id'], d, key, 'add', [], new_ts, by_user)
        out['saved'] += 1
    conn.commit()
    try:
        from utils.oracle_db import wake
        wake()
    except Exception:
        pass
    return out


def history(conn, user_id=None, limit=200):
    ensure_schema(conn)
    sql = '''SELECT l.*, e.employee_number, e.name, u.username FROM punch_edit_log l
             JOIN employees e ON e.id = l.employee_id LEFT JOIN users u ON u.id = l.user_id'''
    args = []
    if user_id:
        sql += ' WHERE CAST(e.employee_number AS TEXT) = ?'
        args.append(str(user_id).strip())
    return conn.execute(sql + ' ORDER BY l.id DESC LIMIT ?', args + [limit]).fetchall()
