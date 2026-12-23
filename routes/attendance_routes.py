from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify
from flask_babel import gettext
import threading
import time
import json
from utils.db import get_db_connection
from utils.db import get_db_connection
from utils.auth import login_required
from utils.rbac import require_permission, require_any_permission
from utils.fingerprint_utils import test_fingerprint_device, test_duplicate_prevention, get_sync_logs, upload_user_to_device, clear_fingerprint_device_users, get_device_user_count, reboot_fingerprint_device, factory_reset_fingerprint_device
from fingerprint_sync import sync_all_fingerprint_devices, sync_users_to_employees
from utils.license import get_effective_max_devices
from utils.oracle_db import get_sync_queue_stats

try:
    from zk import ZK, const
    FINGERPRINT_AVAILABLE = True
except ImportError:
    FINGERPRINT_AVAILABLE = False

attendance_bp = Blueprint('attendance', __name__)

@attendance_bp.route('/fingerprint')
@login_required
@require_permission('page.attendance')
def fingerprint():
    """صفحة إدارة نظام البصمة"""
    try:
        if not FINGERPRINT_AVAILABLE:
            flash(gettext('x.f_fp_unavailable_pyzk'), 'error')
            return redirect(url_for('main.index'))
        
        conn = get_db_connection()
        try:
            devices = conn.execute('SELECT * FROM fingerprint_devices ORDER BY device_name').fetchall()
        except Exception as e:
            print(f"خطأ في جلب الأجهزة: {e}")
            devices = []
        finally:
            pass # conn.close() removed to prevent leak in Flask g
        
        try:
            sync_logs = get_sync_logs(50)
        except Exception as e:
            print(f"خطأ في جلب سجلات المزامنة: {e}")
            sync_logs = []
        
        from utils import device_autosync
        return render_template(
            'fingerprint_dashboard.html',
            devices=[dict(d) for d in devices], 
            sync_logs=sync_logs,
            fingerprint_available=FINGERPRINT_AVAILABLE,
            autosync=device_autosync.status()
        )
    except Exception as e:
        print(f"خطأ في route /fingerprint: {e}")
        flash(gettext('x.f_error_occurred') % {'p0': f'{str(e)}'}, 'error')
        return redirect(url_for('main.index'))

@attendance_bp.route('/fingerprint/devices')
@login_required
@require_permission('attendance.devices')
def devices():
    conn = get_db_connection()
    devices = conn.execute('SELECT * FROM fingerprint_devices').fetchall()
    current_active = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
    
    # Query active branches
    try:
        branches = conn.execute('SELECT * FROM branches WHERE is_active = 1 ORDER BY name ASC').fetchall()
    except Exception:
        branches = []
        
    pass # conn.close() removed to prevent leak in Flask g
    
    try:
        max_devices = get_effective_max_devices()
    except:
        max_devices = 3
        
    return render_template('fingerprint_devices.html', devices=devices, max_devices=max_devices, current_active=current_active, branches=branches)

@attendance_bp.route('/fingerprint/device-access')
@login_required
@require_permission('attendance.devices')
def device_access_page():
    """مين يبصم فين: كلّ موظّف على أجهزة مكانه بس، ومعطّل على الباقي (utils/device_access)."""
    from utils import device_access as da
    conn = get_db_connection()
    da.ensure_schema(conn)
    devices = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1 ORDER BY id').fetchall()
    employees = conn.execute('''SELECT id, employee_number, name, department,
                                     COALESCE(branch_location, '') AS branch_location
                                FROM employees WHERE COALESCE(is_active, 1) = 1
                                ORDER BY department, name''').fetchall()
    restr = da.restriction_map(conn)
    rules = {num: sorted(ids) for num, (_since, ids) in restr.items()}
    try:
        branch_rows = [str(r['name']).strip() for r in conn.execute(
            'SELECT name FROM branches WHERE COALESCE(is_active, 1) = 1 ORDER BY name')]
    except Exception:
        branch_rows = []
    # الفروع من صفحة الفروع، ومعاها أيّ فرع مكتوب في بيانات موظّف ومش موجود هناك.
    branches = branch_rows + sorted({e['branch_location'] for e in employees
                                     if e['branch_location'] and e['branch_location'] not in branch_rows})
    branch_counts = {}
    for e in employees:
        branch_counts[e['branch_location'] or ''] = branch_counts.get(e['branch_location'] or '', 0) + 1
    departments = sorted({e['department'] for e in employees if e['department']})
    ignored = conn.execute('''SELECT i.id, i.check_time, i.created_at, e.employee_number, e.name, d.device_name
                               FROM ignored_punches i JOIN employees e ON e.id = i.employee_id
                               LEFT JOIN fingerprint_devices d ON d.id = i.device_id
                              WHERE i.reason = ? ORDER BY i.id DESC LIMIT 500''',
                           (da.WRONG_DEVICE_REASON,)).fetchall()
    cells, labels = da.bio_readiness(conn, devices)
    readiness = {f"{pin}|{dev}": v for (pin, dev), v in cells.items()}
    try:
        stopped_count = len(da.blocked_map(conn))
    except Exception:
        stopped_count = 0
    return render_template('device_access.html', devices=devices, employees=employees, rules=rules,
                           stopped_count=stopped_count,
                           branches=branches, departments=departments, ignored=ignored,
                           readiness=readiness, dev_labels=labels, branch_counts=branch_counts,
                           branch_devices={k: sorted(v) for k, v in da.branch_devices(conn).items()})


@attendance_bp.route('/fingerprint/device-access/print')
@login_required
@require_permission('attendance.devices')
def device_access_print():
    """تقرير «مين يبصم فين» للطباعة / PDF — مجمّع بالفرع، وبنفس فلاتر الصفحة."""
    from datetime import datetime as _dt
    from utils import device_access as da
    conn = get_db_connection()
    da.ensure_schema(conn)
    branch = request.args.get('branch', '')
    dept = request.args.get('dept', '')
    state = request.args.get('state', '')
    q = (request.args.get('q') or '').strip().lower()
    devices = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1 ORDER BY id').fetchall()
    names = {int(d['id']): d['device_name'] for d in devices}
    restr = da.restriction_map(conn)
    cells, _labels = da.bio_readiness(conn, devices)
    groups, totals = {}, {int(d['id']): 0 for d in devices}
    count = limited = stuck_n = 0
    for e in conn.execute('''SELECT employee_number, name, department, position,
                                     COALESCE(branch_location, '') AS branch_location
                                FROM employees WHERE COALESCE(is_active, 1) = 1
                                ORDER BY branch_location, department, name'''):
        num = str(e['employee_number']).strip()
        b = e['branch_location'] or ''
        if branch == '__none__' and b:
            continue
        if branch and branch != '__none__' and b != branch:
            continue
        if dept and (e['department'] or '') != dept:
            continue
        if q and q not in (e['name'] or '').lower() and q not in num:
            continue
        rule = restr.get(num)
        if state == 'all' and rule is not None or state == 'limited' and rule is None:
            continue
        allowed = sorted(rule[1]) if rule else [int(d['id']) for d in devices]
        ok = [i for i in allowed if cells.get((num, i)) in ('ok', 'unknown')]
        no_bio = [i for i in allowed if i in names and cells.get((num, i)) in ('none', 'empty')]
        for i in allowed:
            if i in totals:
                totals[i] += 1
        count += 1
        limited += rule is not None
        stuck = rule is not None and not ok
        stuck_n += stuck
        groups.setdefault(b, []).append({
            'num': num, 'name': e['name'], 'department': e['department'] or '', 'position': e['position'] or '',
            'all': rule is None,
            # بأسماء الفروع (كل أجهزة الفرع = اسم الفرع)، مش أسماء الأجهزة.
            'allowed': da.place_labels(conn, [i for i in allowed if i in names], names),
            'denied': da.place_labels(conn, [i for i in names if rule is not None and i not in rule[1]], names),
            'no_bio': da.place_labels(conn, no_bio, names), 'stuck': stuck,
            'since': (rule[0].strftime('%Y-%m-%d') if rule and rule[0] else ''),
        })
    header = ''
    try:
        row = conn.execute("SELECT setting_value FROM app_settings WHERE setting_key = 'report_header'").fetchone()
        header = row[0] if row else ''
    except Exception:
        pass
    filt = ' · '.join(x for x in (
        (gettext('x.branch') + ': ' + (gettext('gB.no_branch') if branch == '__none__' else branch)) if branch else '',
        (gettext('label.department') + ': ' + dept) if dept else '',
        {'all': gettext('gB.dap_all_dev'), 'limited': gettext('gB.dap_limited')}.get(state, ''),
        (gettext('btn.search') + ': ' + q) if q else '') if x)
    return render_template('device_access_print.html', groups=sorted(groups.items()), devices=devices,
                           totals=totals, count=count, limited=limited, stuck_n=stuck_n, header=header,
                           filt=filt, now=_dt.now().strftime('%Y-%m-%d %H:%M'),
                           auto=request.args.get('auto') == '1')


@attendance_bp.route('/fingerprint/device-access/remove-stopped', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def device_access_remove_stopped():
    """شيل الموقوفين من أجهزة ADMS (utils/device_access.adms_remove_blocked)."""
    from utils import device_access as da
    conn = get_db_connection()
    res = da.adms_remove_blocked(conn)
    conn.commit()
    da.apply_now()          # وأجهزة IP: الموقوف بيتعطّل عليها في الخلفية
    return jsonify({'success': True, **res})


@attendance_bp.route('/fingerprint/device-access/accept-punches', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def device_access_accept_punches():
    """سماح: بصمات اترفضت لأنها من جهاز مش مسموح للموظف ← تدخل الحضور (وممكن يتسمح له بالجهاز)."""
    from utils import device_access as da
    data = request.get_json(silent=True) or {}
    conn = get_db_connection()
    res = da.accept_ignored(conn, data.get('ids') or [], bool(data.get('allow_device')))
    conn.commit()
    if res.get('allowed'):
        da.apply_now()
    return jsonify({'success': True, **res})


@attendance_bp.route('/api/alerts/stopped_punches')
@login_required
@require_any_permission('attendance.devices', 'employee.edit')
def api_stopped_punch_alerts():
    """جرس «موظف موقوف/منتهية خدمته بيبصم» (utils/stopped_punch_alerts)."""
    from utils import stopped_punch_alerts as spa
    conn = get_db_connection()
    items = spa.pending(conn)
    conn.commit()
    return jsonify({'success': True, 'items': items})


@attendance_bp.route('/api/alerts/stopped_punches/<int:emp_id>/<action>', methods=['POST'])
@login_required
@require_any_permission('attendance.devices', 'employee.edit')
def api_stopped_punch_action(emp_id, action):
    """dismiss: تم المراجعة · accept: ارجع بصماته للحضور (لحد آخر يوم خدمته) وفعّله لو مالوش إنهاء خدمة."""
    from flask import session
    from utils import stopped_punch_alerts as spa
    from utils import device_access as da
    conn = get_db_connection()
    if action == 'dismiss':
        n = spa.dismiss(conn, emp_id)
        conn.commit()
        return jsonify({'success': True, 'dismissed': n})
    if action != 'accept':
        return jsonify({'success': False, 'error': 'bad action'}), 400
    emp = conn.execute('SELECT is_active, end_of_service_date FROM employees WHERE id = ?', (emp_id,)).fetchone()
    if not emp:
        return jsonify({'success': False, 'error': 'not found'}), 404
    res = da.accept_ignored(conn, spa.accept_ids(conn, emp_id))
    reactivated = False
    has_eos = (emp['end_of_service_date'] or '').strip() or conn.execute(
        'SELECT 1 FROM end_of_service_records WHERE employee_id = ?', (emp_id,)).fetchone()
    # إرجاع الموظف «نشطًا» يُدخله الرواتب: قرار تعديل موظف، لا قرار أجهزة.
    # بصلاحية الأجهزة وحدها ترجع البصمات فقط ويبقى الموظف كما هو.
    from utils.rbac import RBACService
    can_reactivate = RBACService.has_permission(session.get('user_id'), 'employee.edit')
    if not emp['is_active'] and not has_eos and can_reactivate:
        conn.execute('UPDATE employees SET is_active = 1 WHERE id = ?', (emp_id,))
        try:
            from utils.payroll_engine import log_employee_event
            log_employee_event(conn, emp_id, 'is_active', '0', '1', 'status',
                               user_id=session.get('user_id'), source='stopped_punch_alert',
                               note=f"إعادة تفعيل من تنبيه البصمات المرفوضة، ورجعت {res['accepted']} بصمة")
        except Exception as _e:
            print(f'audit log failed: {_e}')
        reactivated = True
    spa.dismiss(conn, emp_id)
    conn.commit()
    if reactivated:
        try:
            da.apply_now()
        except Exception as _e:
            print(f'device access apply failed: {_e}')
    return jsonify({'success': True, 'reactivated': reactivated, **res})


@attendance_bp.route('/fingerprint/device-lookup', methods=['GET', 'POST'])
@login_required
@require_permission('attendance.devices')
def device_lookup_page():
    """استعلام عن موظف من جوه الجهاز: بياناته لوحدها، وبصماته لوحدها، وقدّامها اللي عندنا."""
    from utils import device_access as da
    from utils import biometric_templates as bio
    conn = get_db_connection()
    if request.method == 'GET':
        devices = conn.execute('SELECT id, device_name, device_ip, is_adms, branch_name FROM fingerprint_devices '
                               'WHERE is_active = 1 ORDER BY id').fetchall()
        return render_template('device_lookup.html', devices=devices)
    data = request.get_json(silent=True) or {}
    pin = str(data.get('pin') or '').strip()
    dev = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (int(data.get('device_id') or 0),)).fetchone()
    if not dev or not pin:
        return jsonify({'success': False, 'message': gettext('gB.ar_choose_dev_pin')}), 400
    da.ensure_schema(conn)
    emp = conn.execute('SELECT id, name, card_number, password, privilege, is_active, branch_location '
                       'FROM employees WHERE CAST(employee_number AS TEXT) = ?', (pin,)).fetchone()
    restr = da.restriction_map(conn)
    ours = {
        'employee': dict(emp) if emp else None,
        'blocked': pin in da.blocked_map(conn),
        'denied_here': da.denied_on(restr, pin, dev['id']),
        'off_marker': bool(conn.execute('SELECT 1 FROM device_removed_users WHERE device_id = ? AND user_id = ?',
                                        (dev['id'], pin)).fetchone()),
        'stored': bio.employee_breakdown(conn, pin),
    }
    if ours['employee']:
        ours['employee'].pop('password', None)
    out = {'success': True, 'adms': bool(dev['is_adms']), 'device': dev['device_name'], 'ours': ours}
    if dev['is_adms']:
        if data.get('refresh'):
            from utils import adms_queue
            import json as _j
            for bt in (1, 9):
                adms_queue.queue_every(conn, dev['id'], 'DATA QUERY BIODATA', _j.dumps({'Type': bt, 'PIN': pin}), hours=0)
            adms_queue.queue_every(conn, dev['id'], 'DATA QUERY USERINFO', _j.dumps({'PIN': pin}), hours=0)
            conn.commit()
            out['queued'] = True
        u = conn.execute('SELECT name, privilege, card_number, group_id, password, created_at FROM fingerprint_users '
                         'WHERE device_id = ? AND CAST(user_id AS TEXT) = ?', (dev['id'], pin)).fetchone()
        ids = {str(dev[k]) for k in ('device_name', 'serial_number', 'device_ip') if k in dev.keys() and dev[k]}
        tpl = conn.execute(f"""SELECT COALESCE(template_type, 1) t, finger_id, COALESCE(major_ver, '') v,
                                      LENGTH(template_data) n, created_at FROM fingerprint_templates
                               WHERE pin = ? AND device_sn IN ({','.join('?' * len(ids))})
                               ORDER BY 1, 2""", [pin] + list(ids)).fetchall()
        out['device_data'] = {
            'user': ({'name': u['name'], 'privilege': u['privilege'], 'card': u['card_number'] or '',
                      'has_password': bool(str(u['password'] or '').strip()), 'reported_at': u['created_at']}
                     if u else None),
            'templates': [{'type': bio.TYPE_LABELS.get(int(r['t']), r['t']), 'no': r['finger_id'], 'version': r['v'],
                           'size': r['n'], 'at': r['created_at']} for r in tpl],
        }
        return jsonify(out)
    try:
        out['device_data'] = da.lookup_direct(dev, pin)
    except Exception as e:                      # noqa: BLE001
        return jsonify({'success': False, 'message': gettext('gB.ar_conn_fail', e=str(e)[:120])})
    return jsonify(out)


@attendance_bp.route('/fingerprint/settings', methods=['GET', 'POST'])
@login_required
@require_permission('attendance.devices')
def fingerprint_settings_page():
    """«إعدادات البصمة»: لكل جهاز — الموظف الممنوع أو الموقوف يتعطّل، ولا تتمسح بصماته ويفضل متسجّل."""
    from utils import device_access as da
    conn = get_db_connection()
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        changed, cmds = 0, 0
        for row in data.get('devices') or []:
            mode = row.get('mode') if row.get('mode') in (da.LOCK_DISABLE, da.LOCK_WIPE, '') else None
            if mode is None:
                continue
            dev = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (int(row.get('id') or 0),)).fetchone()
            if not dev or (dev['lock_mode'] or '') == mode:
                continue
            conn.execute('UPDATE fingerprint_devices SET lock_mode = ? WHERE id = ?', (mode or None, dev['id']))
            changed += 1
            cmds += da.reapply_device(conn, dev['id'])
        conn.commit()
        if changed:
            da.apply_now()
        return jsonify({'success': True, 'changed': changed, 'commands': cmds})
    devices = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1 ORDER BY id').fetchall()
    rows = [{'id': d['id'], 'name': d['device_name'], 'ip': d['device_ip'], 'adms': bool(d['is_adms']),
             'branch': d['branch_name'] or '', 'saved': d['lock_mode'] or '', 'effective': da.lock_mode(d)}
            for d in devices]
    return render_template('fingerprint_settings.html', devices=rows)


def _punches_query(args):
    """الحركات الخام بالفلاتر: من/إلى، وموظف (رقم أو اسم)، وجهاز. ← (sql, params, filters)."""
    from datetime import date as _date, timedelta as _td
    today = _date.today()
    start = (args.get('start') or (today - _td(days=6)).isoformat())[:10]
    end = (args.get('end') or today.isoformat())[:10]
    q = (args.get('q') or '').strip()
    dev = (args.get('device') or '').strip()
    where = ['a.check_time >= ?', 'a.check_time <= ?']
    params = [start, end + ' 23:59:59']
    if q:
        where.append('(CAST(e.employee_number AS TEXT) = ? OR e.name LIKE ?)')
        params += [q, f'%{q}%']
    if dev.isdigit():
        where.append('a.device_id = ?')
        params.append(int(dev))
    sql = f"""SELECT a.check_time, a.check_type, a.verify_code, COALESCE(a.source, 'device') AS source, a.note,
                     e.employee_number, e.name, e.department, d.device_name
              FROM attendance_records a JOIN employees e ON e.id = a.employee_id
              LEFT JOIN fingerprint_devices d ON d.id = a.device_id
              WHERE {' AND '.join(where)} ORDER BY a.check_time DESC"""
    return sql, params, {'start': start, 'end': end, 'q': q, 'device': dev}


@attendance_bp.route('/fingerprint/punches')
@login_required
@require_permission('attendance.view')
def punches_log():
    """سجل الحركات الخام: مين بصم، إمتى، على أنهي جهاز — أساس النسخة المجانية."""
    conn = get_db_connection()
    sql, params, f = _punches_query(request.args)
    total = conn.execute(f'SELECT COUNT(*) FROM ({sql})', params).fetchone()[0]
    rows = conn.execute(sql + ' LIMIT 1000', params).fetchall()
    devices = conn.execute('SELECT id, device_name FROM fingerprint_devices ORDER BY id').fetchall()
    return render_template('punches_log.html', rows=rows, total=total, devices=devices, f=f)


@attendance_bp.route('/fingerprint/punches/export')
@login_required
@require_permission('attendance.view')
def punches_log_export():
    """تصدير الحركات الخام Excel (كل اللي في الفلتر، مش أول ١٠٠٠ بس)."""
    import io
    from flask import send_file
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    conn = get_db_connection()
    sql, params, f = _punches_query(request.args)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Punches'
    ws.sheet_view.rightToLeft = True
    head = [gettext('x.the_number'), gettext('th.name'), gettext('label.department'), gettext('label.date'), gettext('gB.time'), gettext('label.type'),
            gettext('gB.verify_mode'), gettext('attendance.device'), gettext('gB.source'), gettext('gB.note')]
    ws.append(head)
    for c in ws[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='1F5C4A')
    for r in conn.execute(sql, params):
        t = str(r['check_time']).replace('T', ' ')
        ws.append([r['employee_number'], r['name'], r['department'] or '', t[:10], t[11:19], r['check_type'],
                   r['verify_code'], r['device_name'] or '', r['source'], r['note'] or ''])
    for col, w in zip('ABCDEFGHIJ', (10, 28, 18, 12, 10, 8, 12, 18, 12, 30)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"punches_{f['start']}_{f['end']}.xlsx",
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@attendance_bp.route('/fingerprint/device-access/save', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def device_access_save():
    """{rows: [{num, devices: [ids] أو null}]} — null: يبصم على كلّ الأجهزة.
    أو {auto_branch: [nums]}: كلّ موظّف على أجهزة فرعه."""
    from utils import device_access as da
    data = request.get_json(silent=True) or {}
    conn = get_db_connection()
    da.ensure_schema(conn)
    valid = {int(r['id']) for r in conn.execute('SELECT id FROM fingerprint_devices')}
    changed, skipped = [], []
    if 'set_branch' in data:
        # فرعُ الموظّفين في بياناتهم (نفس خانة «الفرع» في تعديل الموظّف).
        nums = [str(n) for n in data.get('nums') or []]
        name = str(data.get('set_branch') or '').strip()
        if nums:
            conn.execute(f"UPDATE employees SET branch_location = ? WHERE CAST(employee_number AS TEXT) "
                         f"IN ({','.join('?' * len(nums))})", [name] + nums)
        cmds, changed, no_devices = 0, [], False
        if nums and data.get('restrict'):
            # ويبصموا على أجهزة الفرع ده بس — خطوة واحدة.
            ids = da.branch_devices(conn).get(name)
            if ids:
                changed = da.set_allowed_devices(conn, nums, ids)
                cmds = da.apply_rules_adms(conn, changed) if changed else 0
            else:
                no_devices = True
        conn.commit()
        if changed:
            da.apply_now()
        return jsonify({'success': True, 'moved': len(nums), 'changed': len(changed), 'commands': cmds,
                        'no_devices': no_devices})
    if 'auto_branch' in data:
        by_branch = da.branch_devices(conn)
        nums = [str(n) for n in data.get('auto_branch') or []]
        rows = conn.execute('SELECT employee_number, name, COALESCE(branch_location, \'\') AS b FROM employees '
                            f"WHERE CAST(employee_number AS TEXT) IN ({','.join('?' * len(nums))})",
                            nums).fetchall() if nums else []
        for r in rows:
            ids = by_branch.get(str(r['b']).strip())
            if not ids:
                skipped.append(f"{r['name']} ({r['b'] or gettext('gB.no_branch')})")
                continue
            changed += da.set_allowed_devices(conn, [r['employee_number']], ids)
    else:
        for row in data.get('rows') or []:
            devs = row.get('devices')
            if devs is not None:
                devs = [int(x) for x in devs if int(x) in valid]
                if not devs:
                    skipped.append(str(row.get('num')))
                    continue
            changed += da.set_allowed_devices(conn, [row.get('num')], devs)
    cmds = da.apply_rules_adms(conn, changed) if changed else 0
    # تحذير: موظّف اتحصر في أجهزة مفيش عليها بصمة تنفع له — مش هيعرف يبصم في أيّ حتّة.
    warnings = []
    if changed:
        devs_rows = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1').fetchall()
        cells, _labels = da.bio_readiness(conn, devs_rows)
        restr = da.restriction_map(conn)
        names = {str(r['employee_number']).strip(): r['name'] for r in conn.execute(
            'SELECT employee_number, name FROM employees')}
        for num in changed:
            if num in restr and not any(cells.get((num, d)) in ('ok', 'unknown') for d in restr[num][1]):
                warnings.append(names.get(num, num))
    conn.commit()
    if changed:
        da.apply_now()      # الأجهزة المباشرة في الخلفيّة، والمقفول في المزامنة الجاية
    return jsonify({'success': True, 'changed': len(changed), 'commands': cmds, 'skipped': skipped,
                    'warnings': warnings})


@attendance_bp.route('/fingerprint/punch-shift', methods=['GET', 'POST'])
@login_required
@require_permission('attendance.devices')
def punch_shift_page():
    """تصحيح وقت بصمات اتسجّلت بساعة جهاز غلط (utils/punch_shift)."""
    from flask import session
    from utils import punch_shift as ps
    conn = get_db_connection()
    ps.ensure_schema(conn)
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        action = data.get('action')
        try:
            if action == 'undo':
                n = ps.undo(conn, data.get('batch'))
                return jsonify({'success': True, 'restored': n})
            devs = [int(x) for x in data.get('devices') or []]
            minutes = int(data.get('minutes') or 0)
            if not devs or not minutes or not data.get('date_from') or not data.get('date_to'):
                return jsonify({'success': False, 'message': gettext('gB.ar_choose_shift')}), 400
            # الكهربا لما بتفصل ساعة الجهاز ممكن ترجع أيام — مش ساعة بس.
            if abs(minutes) > 366 * 24 * 60:
                return jsonify({'success': False, 'message': gettext('gB.ar_max_year')}), 400
            if action == 'apply':
                res = ps.apply(conn, devs, data['date_from'], data['date_to'], minutes, session.get('user_id'))
            else:
                res = ps.preview(conn, devs, data['date_from'], data['date_to'], minutes)
            return jsonify({'success': True, **res})
        except ValueError:
            return jsonify({'success': False, 'message': gettext('gB.invalid_date')}), 400
    devices = conn.execute('SELECT id, device_name, device_ip FROM fingerprint_devices ORDER BY id').fetchall()
    names = {int(d['id']): d['device_name'] for d in devices}
    batches = []
    for b in ps.history(conn):
        b = dict(b)
        b['device_names'] = (gettext('x.comma') + ' ').join(names.get(int(x), x) for x in str(b['device_ids']).split(',') if x.isdigit())
        batches.append(b)
    return render_template('punch_shift.html', devices=devices, batches=batches)


@attendance_bp.route('/fingerprint/branches/add', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def add_branch_quick():
    conn = get_db_connection()
    name = (request.form.get('name') or (request.get_json(silent=True) or {}).get('name') or '').strip()
    if not name:
        return jsonify({'success': False, 'message': gettext('gB.ar_branch_required')}), 400
    try:
        conn.execute('INSERT OR IGNORE INTO branches (name) VALUES (?)', (name,))
        conn.commit()
        branch = conn.execute('SELECT * FROM branches WHERE name = ?', (name,)).fetchone()
        return jsonify({'success': True, 'branch': dict(branch) if branch else {'id': None, 'name': name}})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500

def _device_conflict(conn, device_name, device_ip, device_port, is_adms, exclude_id=None):
    """رسالة لو الجهاز متعارض مع جهاز مسجّل — أو None."""
    ex = exclude_id or 0
    if is_adms:
        if device_name and conn.execute('SELECT 1 FROM fingerprint_devices WHERE device_name = ? AND id != ?',
                                        (device_name, ex)).fetchone():
            return gettext('gB.ar_dup_serial', s=device_name)
        return None
    if conn.execute('SELECT 1 FROM fingerprint_devices WHERE device_ip = ? AND COALESCE(device_port, 4370) = ? '
                    'AND COALESCE(is_adms, 0) = 0 AND id != ?', (device_ip, device_port, ex)).fetchone():
        return gettext('gB.ar_dup_ip', a=f'{device_ip}:{device_port}')
    return None


@attendance_bp.route('/fingerprint/devices/add', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def add_device():
    conn = get_db_connection()
    
    # Enforce device limit on active devices
    try:
        max_devices = get_effective_max_devices()
        current_active = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
        
        if current_active >= max_devices:
            pass # conn.close() removed to prevent leak in Flask g
            flash(gettext('x.f_max_active_devices') % {'p0': f'{max_devices}'}, 'error')
            return redirect(url_for('attendance.devices'))
    except Exception as e:
        print(f"Error checking device limit: {e}")
        
    device_name = request.form.get('device_name')
    device_ip = request.form.get('device_ip')
    device_port = int(request.form.get('device_port', 4370))
    is_adms = 1 if 'is_adms' in request.form else 0
    branch_name = (request.form.get('branch_name') or '').strip()
    
    branch_id = None
    if branch_name:
        try:
            conn.execute('INSERT OR IGNORE INTO branches (name) VALUES (?)', (branch_name,))
            conn.commit()
            b_row = conn.execute('SELECT id FROM branches WHERE name = ?', (branch_name,)).fetchone()
            if b_row:
                branch_id = b_row['id']
        except Exception as be:
            print(f"Error registering branch: {be}")
    
    # أجهزة ADMS بتتعرّف برقمها التسلسلي، وكذا جهاز ممكن يوصل بنفس العنوان (خلف وسيط أو NAT)،
    # فالعنوان مايتكررش للأجهزة اللي البرنامج بيتصل بيها بس (السحب بالـ IP).
    dup = _device_conflict(conn, device_name, device_ip, device_port, is_adms)
    if dup:
        flash(dup, 'error')
        return redirect(url_for('attendance.devices'))
    try:
        conn.execute('''
            INSERT INTO fingerprint_devices (device_name, device_ip, device_port, is_active, is_adms, branch_name, branch_id, serial_number)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?)
        ''', (device_name, device_ip, device_port, is_adms, branch_name or 'الفرع الرئيسي', branch_id,
              device_name if is_adms else None))
        conn.commit()

        # جهاز ADMS اتعتمد: يتشال من قائمة الاكتشاف برقمه التسلسلي (مش بالعنوان — العنوان مشترك).
        if is_adms:
            conn.execute('DELETE FROM pending_adms_devices WHERE device_sn = ?', (device_name,))
            conn.commit()
             
        flash(gettext('x.f_device_added'), 'success')
    except Exception as e:
        flash(gettext('x.f_error_colon') % {'p0': f'{e}'}, 'error')
    finally:
        pass # conn.close() removed to prevent leak in Flask g
        
    return redirect(url_for('attendance.devices'))

@attendance_bp.route('/fingerprint/devices/edit/<int:id>', methods=['GET', 'POST'])
@login_required
@require_permission('attendance.devices')
def edit_device(id):
    conn = get_db_connection()
    
    if request.method == 'POST':
        device_name = request.form.get('device_name')
        device_ip = request.form.get('device_ip')
        device_port = int(request.form.get('device_port', 4370))
        is_active = 1 if 'is_active' in request.form else 0
        is_adms = 1 if 'is_adms' in request.form else 0
        branch_name = (request.form.get('branch_name') or '').strip()
        
        branch_id = None
        if branch_name:
            try:
                conn.execute('INSERT OR IGNORE INTO branches (name) VALUES (?)', (branch_name,))
                conn.commit()
                b_row = conn.execute('SELECT id FROM branches WHERE name = ?', (branch_name,)).fetchone()
                if b_row:
                    branch_id = b_row['id']
            except Exception as be:
                print(f"Error registering branch: {be}")
        
        # Enforce limit if activating
        if is_active == 1:
            try:
                from utils.db import get_setting
                max_devices = get_effective_max_devices()
                current_active = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1 AND id != ?', (id,)).fetchone()[0]
                if current_active >= max_devices:
                    is_active = 0
                    flash(gettext('x.f_device_saved_inactive') % {'p0': f'{max_devices}'}, 'warning')
            except Exception as e:
                print(e)
                
        dup = _device_conflict(conn, device_name, device_ip, device_port, is_adms, exclude_id=id)
        if dup:
            flash(dup, 'error')
            return redirect(url_for('attendance.edit_device', id=id))
        try:
            conn.execute('''
                UPDATE fingerprint_devices 
                SET device_name = ?, device_ip = ?, device_port = ?, is_active = ?, is_adms = ?, branch_name = ?, branch_id = ?
                WHERE id = ?
            ''', (device_name, device_ip, device_port, is_active, is_adms, branch_name or 'الفرع الرئيسي', branch_id, id))
            conn.commit()
            flash(gettext('x.f_device_updated'), 'success')
        except Exception as e:
            flash(gettext('x.f_error_colon') % {'p0': f'{e}'}, 'error')
        finally:
            pass # conn.close() removed to prevent leak in Flask g
        return redirect(url_for('attendance.devices'))
        
    device = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (id,)).fetchone()
    pass # conn.close() removed to prevent leak in Flask g
    
    if not device:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '') or True:
            return jsonify({'success': False, 'message': gettext('gB.device_not_found')}), 404
            
    dev_dict = dict(device)
    for k, v in dev_dict.items():
        if hasattr(v, 'isoformat'):
            dev_dict[k] = v.isoformat()
        elif v is None:
            dev_dict[k] = '' if k == 'branch_name' else None
            
    # Always return JSON since device editing is modal-based
    return jsonify(dev_dict)

@attendance_bp.route('/fingerprint/devices/toggle/<int:id>', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def toggle_device(id):
    conn = get_db_connection()
    device = conn.execute('SELECT is_active FROM fingerprint_devices WHERE id = ?', (id,)).fetchone()
    
    if device and not device['is_active']:
        try:
            from utils.db import get_setting
            max_devices = get_effective_max_devices()
            current_active = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
            if current_active >= max_devices:
                pass # conn.close() removed to prevent leak in Flask g
                flash(gettext('x.f_cannot_activate_device') % {'p0': f'{max_devices}'}, 'error')
                return redirect(url_for('attendance.devices'))
        except Exception as e:
            print(e)
            
    conn.execute('UPDATE fingerprint_devices SET is_active = NOT is_active WHERE id = ?', (id,))
    conn.commit()
    pass # conn.close() removed to prevent leak in Flask g
    flash(gettext('x.f_device_status_changed'), 'success')
    return redirect(url_for('attendance.devices'))

@attendance_bp.route('/fingerprint/devices/delete/<int:id>')
@login_required
@require_permission('attendance.devices')
def delete_device(id):
    # إلى سلّة المحذوفات بسجلّ — يُسترجع من صفحة «العمليات الحساسة».
    from utils import sensitive_ops
    conn = get_db_connection()
    sensitive_ops.delete_device(conn, id, note='من صفحة الأجهزة')
    pass # conn.close() removed to prevent leak in Flask g
    flash(gettext('x.f_device_deleted'), 'success')
    return redirect(url_for('attendance.devices'))

@attendance_bp.route('/fingerprint/test/<int:device_id>')
@login_required
@require_permission('attendance.devices')
def test_device_api(device_id):
    success, result = test_fingerprint_device(device_id)
    
    if success:
        return jsonify({
            'success': True,
            'message': gettext('gB.ar_conn_ok'),
            'device_info': result
        })
    else:
        return jsonify({
            'success': False,
            'message': result
        })

@attendance_bp.route('/fingerprint/devices/<int:device_id>/test')
@login_required
@require_permission('attendance.devices')
def test_device_route(device_id):
    success, message = test_fingerprint_device(device_id)
    if success:
        flash(message, 'success')
    else:
        flash(message, 'error')
    return redirect(url_for('attendance.devices'))

@attendance_bp.route('/fingerprint/sync', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def sync_fingerprint():
    # يمكن تحديد جهاز معين أو المزامنة للكل
    device_id = request.form.get('device_id')
    
    # تشغيل المزامنة
    # ملاحظة: هذا قد يأخذ وقتاً طويلاً، يفضل نقله لـ thread منفصل وإرجاع ID للمتابعة
    # ولكن للتبسيط سنبقيه كما هو حالياً مع استدعاء دالة المزامنة
    try:
        # إذا تم تحديد جهاز نمرره للدالة (تحتاج تعديل لاستقباله)
        # حالياً الدالة sync_all_fingerprint_devices تزامن الكل
        # القفلُ نفسُه الذي تمرّ به المزامنةُ التلقائيّة (كلَّ ساعة): مزامنتان
        # معًا تتداخل سجلّاتهما والجهازُ مُعطَّلٌ أثناء الأولى.
        from utils import device_autosync
        started = time.strftime('%Y-%m-%d %H:%M:%S')
        result = device_autosync.run_punches()
        if result is None:
            return jsonify({'success': False, 'busy': True,
                            'message': gettext('gB.ar_sync_busy')})
        device_autosync.log_run('manual', started, result, device_autosync.SKIP)
        from utils import remote_commands
        remote_commands.poll_soon()             # وطلباتُ البوّابة مع المزامنة
        return jsonify(result)
    except Exception as e:
        return jsonify({'success': False, 'message': gettext('gB.error_colon', e=str(e))})

@attendance_bp.route('/fingerprint/sync_users', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def sync_users():
    # تشغيل في thread منفصل لتجنب تجميد الواجهة — وبالقفل المشترك مع التلقائيّة.
    from utils import device_autosync
    if device_autosync.busy():
        return jsonify({'success': False, 'busy': True,
                        'message': gettext('gB.ar_sync_busy')})
    def _users_logged():
        started = time.strftime('%Y-%m-%d %H:%M:%S')
        res = device_autosync.run_users()
        if res is not None:
            device_autosync.log_run('manual', started, device_autosync.SKIP, res)
        from utils import remote_commands
        remote_commands.poll_soon()
    thread = threading.Thread(target=_users_logged, daemon=True)
    thread.start()
    
    return jsonify({
        'success': True, 
        'message': gettext('gB.ar_user_sync_started')
    })


@attendance_bp.route('/fingerprint/autosync', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def toggle_device_autosync():
    """تشغيلُ المزامنة التلقائيّة (كلَّ ساعة) أو إيقافُها."""
    from utils import device_autosync
    from utils.db import set_setting
    on = request.form.get('enabled') in ('1', 'on', 'true')
    set_setting(device_autosync.SETTING_ENABLED, '1' if on else '0')
    flash(gettext('gB.fd_autosync') + ': ' + (gettext('gB.enabled_f') if on else gettext('gB.stopped_f')), 'success')
    return redirect(url_for('attendance.fingerprint'))

@attendance_bp.route('/fingerprint/autosync/templates', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def toggle_device_autosync_templates():
    """سحبُ البصمات نفسِها (صوابع ووجه) من الأجهزة مرّةً في اليوم — تشغيل أو إيقاف."""
    from utils import device_autosync
    from utils.db import set_setting
    on = request.form.get('enabled') in ('1', 'on', 'true')
    set_setting(device_autosync.SETTING_TEMPLATES, '1' if on else '0')
    flash(gettext('gB.ar_daily_tpl') + ': ' + (gettext('gB.enabled') if on else gettext('gB.stopped')), 'success')
    return redirect(url_for('attendance.fingerprint'))

@attendance_bp.route('/fingerprint/autosync/run', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def run_device_autosync_now():
    """«مزامنة الآن» من بطاقة المزامنة التلقائيّة: البصماتُ والمستخدمون معًا، في الخلفيّة."""
    from utils import device_autosync
    if device_autosync.start_in_background('manual'):
        flash(gettext('gB.ar_sync_started'), 'success')
    else:
        flash(gettext('gB.ar_sync_busy2'), 'warning')
    return redirect(url_for('attendance.fingerprint'))


@attendance_bp.route('/fingerprint/test_duplicate_prevention')
@login_required
@require_permission('attendance.devices')
def test_duplicate_route():
    result = test_duplicate_prevention()
    return jsonify(result)
@attendance_bp.route('/fingerprint/upload_users')
@login_required
@require_permission('attendance.devices')
def upload_users_page():
    conn = get_db_connection()
    # Fetch employees with their template counts
    employees = conn.execute('''
        SELECT e.*, 
        (SELECT COUNT(*) FROM fingerprint_templates WHERE pin = e.employee_number) as fp_count,
        (SELECT COUNT(*) FROM fingerprint_faces WHERE pin = e.employee_number) as face_count
        FROM employees e 
        WHERE e.is_active = 1 
        ORDER BY e.name
    ''').fetchall()
    devices = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1 ORDER BY device_name').fetchall()
    return render_template('fingerprint_device_users.html', employees=employees, devices=devices,
                           active_tab='upload', **_bio_context(conn, devices))


def _bio_context(conn, devices):
    """البصماتُ المحفوظة بإصداراتها لكلّ موظّف، وإصدارُ البصمة لكلّ جهاز ADMS معروف."""
    from utils import biometric_templates as bio
    return {'bio_summary': bio.summary(conn),
            'device_versions': {d['id']: bio.device_versions(d).get(1) for d in devices
                                if bio.device_versions(d).get(1)}}

@attendance_bp.route('/fingerprint/api/upload_users', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def upload_users_api():
    data = request.json
    user_ids = data.get('user_ids', [])
    device_ids = data.get('device_ids', [])
    
    if not user_ids or not device_ids:
        return jsonify({'success': False, 'message': gettext('gB.ar_need_user_dev')})
        
    conn = get_db_connection()
    results = []
    
    # Pre-fetch employees to avoid repeated DB calls
    placeholders = ','.join('?' * len(user_ids))
    employees = conn.execute(f'SELECT * FROM employees WHERE id IN ({placeholders})', user_ids).fetchall()
    pass # conn.close() removed to prevent leak in Flask g
    
    from utils import device_access
    from utils import biometric_templates as bio
    from utils.fingerprint_utils import adms_template_commands
    for device_id in device_ids:
        device_results = {'device_id': device_id, 'success_count': 0, 'fail_count': 0, 'details': []}
        conn = get_db_connection()
        device = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (device_id,)).fetchone()
        if not device:
            device_results['fail_count'] = len(employees)
            device_results['details'].append({'user': '-', 'status': 'error', 'message': gettext('gB.device_not_found')})
            results.append(device_results)
            continue

        if device['is_adms']:
            for emp in employees:
                try:
                    card_num = int(emp['card_number']) if emp['card_number'] and str(emp['card_number']).isdigit() else 0
                except Exception:
                    card_num = 0
                payload = {
                    'PIN': str(emp['employee_number']),
                    'Name': emp['name'],
                    'Pri': int(emp['privilege']) if emp['privilege'] is not None else 0,
                    'Passwd': str(emp['password']) if emp['password'] else '',
                    'Card': card_num,
                    'Grp': str(emp['group_id']) if emp['group_id'] else '1',
                    'Enabled': 1,
                }
                try:
                    conn.execute('''INSERT INTO adms_commands (device_id, command_type, payload, status)
                                    VALUES (?, 'DATA UPDATE USERINFO', ?, 'PENDING')''',
                                 (device_id, json.dumps(payload)))
                    # البصماتُ بنوعها وإصدارها كما حُفظت (من ADMS أو من جهازٍ مباشر).
                    st = {}
                    cmds = adms_template_commands(conn, emp['employee_number'], device, st)
                    for ctype, cpayload in cmds:
                        conn.execute('''INSERT INTO adms_commands (device_id, command_type, payload, status)
                                        VALUES (?, ?, ?, 'PENDING')''', (device_id, ctype, cpayload))
                    conn.commit()
                    device_results['success_count'] += 1
                    if cmds:
                        msg, status = gettext('gB.ar_queued_n', n=len(cmds)), 'success'
                    elif st.get('skipped'):
                        msg, status = gettext('gB.ar_queued_none'), 'warning'
                    else:
                        msg, status = gettext('gB.ar_queued_nosaved'), 'warning'
                    if st.get('skipped'):
                        status = 'warning'
                        msg += gettext('gB.ar_skipped_ver', n=st['skipped'], v=bio.device_versions(device).get(1, '?'))
                    device_results['details'].append({'user': emp['name'], 'status': status, 'message': msg})
                except Exception as e:
                    device_results['fail_count'] += 1
                    device_results['details'].append({'user': emp['name'], 'status': 'error',
                                                      'message': f'Queue Error: {str(e)}'})
        else:
            # جهازٌ مباشر (IP + بورت، مثل K40): يُرفع ومعه بصماتُه المحفوظة عندنا.
            try:
                details, _ver = device_access.push_direct(conn, device, employees)
            except Exception as e:
                details = [{'user': emp['name'], 'status': 'error',
                            'message': gettext('gB.ar_conn_err', e=str(e)[:120])} for emp in employees]
            for d in details:
                if d['status'] == 'error':
                    device_results['fail_count'] += 1
                else:
                    device_results['success_count'] += 1
            device_results['details'].extend(details)
            
        results.append(device_results)
        
    return jsonify({'success': True, 'results': results})

@attendance_bp.route('/fingerprint/sync_from_device')
@login_required
@require_permission('attendance.edit')
def sync_from_device():
    """صفحة سحب البيانات من الأجهزة"""
    conn = get_db_connection()
    # كلُّ الأجهزة: ADMS بأوامر تُنفَّذ عند اتّصاله، والمباشرُ (IP + بورت) يُسحب منه فورًا.
    devices = conn.execute('SELECT * FROM fingerprint_devices WHERE is_active = 1 ORDER BY device_name').fetchall()
    
    # Fetch employees to allow specific selection
    employees = conn.execute('''
        SELECT e.*, 
               (SELECT COUNT(*) FROM fingerprint_templates WHERE pin = e.employee_number AND template_type = 1) as fp_count,
               (SELECT COUNT(*) FROM fingerprint_templates WHERE pin = e.employee_number AND template_type = 9) as face_count
        FROM employees e 
        WHERE is_active = 1 
        ORDER BY employee_number
    ''').fetchall()
    
    return render_template('fingerprint_device_users.html', devices=devices, employees=[dict(e) for e in employees],
                           active_tab='pull', **_bio_context(conn, devices))

@attendance_bp.route('/fingerprint/api/sync_from_device', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def sync_from_device_api():
    """جدولة أوامر سحب البيانات من أجهزة ADMS"""
    data = request.get_json()
    device_ids = data.get('device_ids', [])
    user_pins = data.get('user_pins', []) # New: specific pins to sync
    
    if not device_ids:
        return jsonify({'success': False, 'message': gettext('gB.no_devices_selected')})
        
    conn = get_db_connection()
    results = []
    
    try:
        from utils import device_access
        for dev_id in device_ids:
            device = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (dev_id,)).fetchone()
            if device and not device['is_adms']:
                # مباشر: البصماتُ تُسحب الآن وتُحفظ — لتُرفع منه لأيّ جهاز.
                try:
                    r = device_access.pull_direct(conn, device, user_pins or None)
                    msg = gettext('gB.ar_pulled', t=r['templates'], e=r['employees'])
                    if r['fp_version']:
                        msg += gettext('gB.ar_fpv_paren', v=r['fp_version'])
                    if r['unknown']:
                        msg += gettext('gB.ar_unknown_users', n=len(r['unknown']))
                    if r['missing']:
                        msg += gettext('gB.ar_missing_on_dev', l=', '.join(r['missing'][:10]))
                    results.append({'device_id': dev_id, 'success': True, 'message': msg})
                except Exception as e:
                    results.append({'device_id': dev_id, 'success': False,
                                    'message': gettext('gB.ar_conn_fail', e=str(e)[:120])})
                continue
            if user_pins:
                # Sync specific users
                for pin in user_pins:
                    # Query UserInfo for this pin
                    conn.execute('''
                        INSERT INTO adms_commands (device_id, command_type, payload, status)
                        VALUES (?, 'DATA QUERY USERINFO', ?, 'PENDING')
                    ''', (dev_id, json.dumps({"PIN": str(pin)})))
                    
                    # Query Templates for this pin
                    conn.execute('''
                        INSERT INTO adms_commands (device_id, command_type, payload, status)
                        VALUES (?, 'DATA QUERY FINGERTMP', ?, 'PENDING')
                    ''', (dev_id, json.dumps({"PIN": str(pin)})))
                    
                    # Query Face for this pin
                    conn.execute('''
                        INSERT INTO adms_commands (device_id, command_type, payload, status)
                        VALUES (?, 'DATA QUERY FACE', ?, 'PENDING')
                    ''', (dev_id, json.dumps({"PIN": str(pin)})))
                    # والأجهزةُ الأحدث (SpeedFace): الصوابعُ والوجهُ بالضوء المرئيّ من BIODATA.
                    for _bt in (1, 9):
                        conn.execute('''
                            INSERT INTO adms_commands (device_id, command_type, payload, status)
                            VALUES (?, 'DATA QUERY BIODATA', ?, 'PENDING')
                        ''', (dev_id, json.dumps({"Type": _bt, "PIN": str(pin)})))
                
                msg = gettext('gB.ar_sched_n', n=len(user_pins))
            else:
                # Bulk sync (All users)
                conn.execute('''
                    INSERT INTO adms_commands (device_id, command_type, payload, status)
                    VALUES (?, 'DATA QUERY USERINFO', '{"PIN": ""}', 'PENDING')
                ''', (dev_id,))
                conn.execute('''
                    INSERT INTO adms_commands (device_id, command_type, payload, status)
                    VALUES (?, 'DATA QUERY FINGERTMP', '{"PIN": ""}', 'PENDING')
                ''', (dev_id,))
                conn.execute('''
                    INSERT INTO adms_commands (device_id, command_type, payload, status)
                    VALUES (?, 'DATA QUERY FACE', '{"PIN": ""}', 'PENDING')
                ''', (dev_id,))
                for _bt in (1, 9):
                    conn.execute('''
                        INSERT INTO adms_commands (device_id, command_type, payload, status)
                        VALUES (?, 'DATA QUERY BIODATA', ?, 'PENDING')
                    ''', (dev_id, json.dumps({"Type": _bt})))
                msg = gettext('gB.ar_sched_all')
            
            results.append({
                'device_id': dev_id,
                'success': True,
                'message': msg
            })
            
        conn.commit()
        return jsonify({'success': True, 'results': results})
    except Exception as e:
        return jsonify({'success': False, 'message': gettext('gB.ar_sched_err', e=str(e))})
    finally:
        pass # conn.close() removed to prevent leak in Flask g

@attendance_bp.route('/fingerprint/api/adms/search')
@login_required
@require_permission('attendance.devices')
def search_adms_devices_api():
    """
    Return list of pending ADMS devices that contacted the server.
    """
    conn = get_db_connection()
    devices = conn.execute('SELECT * FROM pending_adms_devices ORDER BY last_activity DESC').fetchall()
    pass # conn.close() removed to prevent leak in Flask g
    
    return jsonify({
        'success': True,
        'devices': [dict(d) for d in devices]
    })

@attendance_bp.route('/fingerprint/api/scan_network')
@login_required
@require_permission('attendance.devices')
def scan_network_api():
    from utils.find_device_utils import NetworkScanner
    from flask import Response, stream_with_context
    import json
    
    mode = request.args.get('mode', 'local')
    scanner = NetworkScanner()
    
    subnets = None
    if mode == 'wide':
        subnets = ['192.168.0.0/16']
    
    def generate():
        # Generator for SSE
        for event in scanner.scan_yield(subnets=subnets):
            yield f"data: {json.dumps(event)}\n\n"
            
    return Response(stream_with_context(generate()), mimetype='text/event-stream')

@attendance_bp.route('/fingerprint/api/devices/bulk_add', methods=['POST'])
@login_required
@require_permission('attendance.devices')
def add_devices_bulk():
    data = request.json
    # Support both 'ips' (list of strings) and 'devices' (list of dicts {ip, name})
    devices = data.get('devices', [])
    if not devices and 'ips' in data:
        # Backwards compatibility or simple format
        devices = [{'ip': ip, 'name': f"Device {ip}"} for ip in data['ips']]
    
    if not devices:
        return jsonify({'success': False, 'message': gettext('gB.no_device_selected')})
        
    conn = get_db_connection()
    success_count = 0
    errors = []
    
    # Check limit before starting
    try:
        max_limit = get_effective_max_devices()
        current_active = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
        
        if current_active >= max_limit:
            pass # conn.close() removed to prevent leak in Flask g
            return jsonify({'success': False, 'message': gettext('gB.ar_max_dev', n=max_limit)})
    except Exception as e:
        print(f"Error checking limit in bulk add: {e}")
        max_limit = 3 # Fallback

    for dev in devices:
        # Check limit inside loop too in case multiple were selected
        try:
             count_now = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
             if count_now >= max_limit:
                 errors.append(gettext('gB.ar_max_reached', n=max_limit))
                 break
        except: pass

        ip = dev.get('ip')
        name = dev.get('name') or f"Device {ip}"
        
        branch_name = (dev.get('branch_name') or 'الفرع الرئيسي').strip()
        
        try:
            # Check if exists
            existing = conn.execute('SELECT id FROM fingerprint_devices WHERE device_ip = ?', (ip,)).fetchone()
            if not existing:
                conn.execute('''
                    INSERT INTO fingerprint_devices (device_name, device_ip, device_port, is_active, branch_name)
                    VALUES (?, ?, ?, 1, ?)
                ''', (name, ip, 4370, branch_name))
                success_count += 1
            else:
                errors.append(f"{ip}: {gettext('gB.already_exists')}")
        except Exception as e:
            errors.append(f"{ip}: {str(e)}")
            
    conn.commit()
    pass # conn.close() removed to prevent leak in Flask g
    return jsonify({
        'success': success_count > 0, 
        'count': success_count, 
        'message': gettext('gB.ar_added_n', n=success_count),
        'errors': errors
    })

@attendance_bp.route('/api/devices/limit', methods=['GET', 'POST'])
@login_required
@require_permission('attendance.devices')
def manage_device_limit():
    """API endpoint to view and control the allowed number of fingerprint devices"""
    from utils.db import get_setting, set_setting
    
    if request.method == 'POST':
        data = request.get_json()
        if not data or 'max_devices' not in data:
            return jsonify({'success': False, 'message': gettext('gB.incomplete_data')}), 400
            
        try:
            new_limit = int(data['max_devices'])
            if new_limit < 1:
                return jsonify({'success': False, 'message': gettext('gB.ar_min_1')}), 400
                
            set_setting('max_devices', str(new_limit))
            return jsonify({'success': True, 'message': gettext('gB.ar_limit_updated', n=new_limit)})
        except ValueError:
            return jsonify({'success': False, 'message': gettext('gB.invalid_value')}), 400
            
    # GET Request
    conn = get_db_connection()
    total_devices = conn.execute('SELECT COUNT(*) FROM fingerprint_devices').fetchone()[0]
    active_devices = conn.execute('SELECT COUNT(*) FROM fingerprint_devices WHERE is_active = 1').fetchone()[0]
    pass # conn.close() removed to prevent leak in Flask g
    
    max_devices = get_effective_max_devices()
    
    return jsonify({
        'success': True,
        'total_devices': total_devices,
        'active_devices': active_devices,
        'max_devices': max_devices,
        'available_slots': max(0, max_devices - total_devices),
        'can_add_more': total_devices < max_devices
    })

@attendance_bp.route('/attendance/oracle')
@login_required
@require_permission('page.oracle_control')
def oracle_control():
    """مركز التحكم في تكامل أوراكل"""
    import os as _os
    from utils.db import get_setting
    from utils.oracle_db import get_sync_queue_stats
    enabled = str(get_setting('oracle_enabled', '1')).strip() == '1'
    stats = get_sync_queue_stats()

    # «مفعَّلة» و«مضبوطة» شيئان.
    #
    # المفتاح مفتوح افتراضيًّا، فالشاشة كانت تقول «مفعَّلة» على نظامٍ
    # لم يُضبط فيه مضيفٌ ولا مستخدم — لا يُزامَن فيه شيء ولا يُكتب
    # طابور. فتُقال الحال كما هي بدل شارةٍ خضراء تكذب.
    from utils.oracle_db import _oracle_conf, oracle_configured
    configured = oracle_configured()
    cfg = {
        'host': _oracle_conf('oracle_host', 'ORACLE_HOST', 'localhost'),
        'port': _oracle_conf('oracle_port', 'ORACLE_PORT', '1521'),
        'service': _oracle_conf('oracle_service', 'ORACLE_SERVICE', 'XEPDB1'),
        'user': _oracle_conf('oracle_user', 'ORACLE_USER', 'HR'),
        'table': _oracle_conf('oracle_table', 'ORACLE_TABLE_NAME', 'ATTENDANCE_LOGS'),
        'lib_dir': str(get_setting('oracle_lib_dir', '') or ''),
        'password_set': bool(str(get_setting('oracle_password', '') or '').strip()),
    }
    return render_template('oracle_control.html', enabled=enabled,
                           configured=configured, stats=stats, cfg=cfg)

def _reconcile_unlocked():
    from flask import session
    return float(session.get('reconcile_until') or 0) > time.time()


@attendance_bp.route('/attendance/oracle/reconcile', methods=['GET', 'POST'])
@login_required
@require_permission('page.oracle_control')
def punch_reconcile_page():
    """«تسوية البصمة»: تكملة بصمات ناقصة لموظف بكتاب معتمد (utils/punch_reconcile). بباسورد لوحدها."""
    from flask import session
    from datetime import date as _date
    from utils import punch_reconcile as pr
    action = request.form.get('action') if request.method == 'POST' else None
    if action and 'oracle_delete_day' in request.form.getlist('action'):
        action = 'oracle_delete_day'           # زرار «امسح اليوم» جوه نفس فورم مسح البصمة
    if action == 'setup':
        # أول ضبط: لا باسورد افتراضي. صاحب الحساب يُثبت نفسه بباسورد دخوله.
        from utils.passwords import verify_password
        row = get_db_connection().execute('SELECT password FROM users WHERE id = ?',
                                          (session.get('user_id'),)).fetchone()
        if not row or not verify_password(row['password'], request.form.get('account_password') or ''):
            flash(gettext('error.incorrect_password'), 'error')
            return render_template('punch_reconcile.html', locked=True, needs_setup=not pr.is_password_set())
        if (request.form.get('new_password') or '') != (request.form.get('confirm_password') or ''):
            flash(gettext('gB.pr_pw_mismatch'), 'error')
            return render_template('punch_reconcile.html', locked=True, needs_setup=not pr.is_password_set())
        ok, msg = pr.set_initial_password(request.form.get('new_password'))
        flash(msg, 'success' if ok else 'error')
        if ok:
            session['reconcile_until'] = time.time() + 30 * 60
        return redirect(url_for('attendance.punch_reconcile_page'))
    if action == 'unlock':
        if pr.check_password(request.form.get('password')):
            session['reconcile_until'] = time.time() + 30 * 60      # نص ساعة
            return redirect(url_for('attendance.punch_reconcile_page'))
        flash(gettext('error.incorrect_password'), 'error')
        return render_template('punch_reconcile.html', locked=True, needs_setup=not pr.is_password_set())
    if not _reconcile_unlocked() or not pr.is_password_set():
        return render_template('punch_reconcile.html', locked=True, needs_setup=not pr.is_password_set())
    if action == 'lock':
        session.pop('reconcile_until', None)
        return redirect(url_for('attendance.punch_reconcile_page'))
    if action == 'password':
        ok, msg = pr.change_password(request.form.get('old_password'), request.form.get('new_password'))
        flash(msg, 'success' if ok else 'error')
        return redirect(url_for('attendance.punch_reconcile_page'))

    src = request.form if request.method == 'POST' else request.args
    today = _date.today()
    try:
        month = int(src.get('month') or today.month)
        year = int(src.get('year') or today.year)
        if not (1 <= month <= 12 and 2000 <= year <= 2100):
            raise ValueError
    except ValueError:
        month, year = today.month, today.year
    user_id = (src.get('user_id') or '').strip()
    windows, cfg_error = pr.parse_windows(src)
    codes = {k: (src.get(f'ct_{k}') or '').strip() for k in ('in', 'pres', 'out')}
    suggest = {k: src.get(f'suggest_{k}') for k in ('in', 'pres', 'out')}
    conn = get_db_connection()

    keep = ('user_id', 'month', 'year', 'in_from', 'in_to', 'pres_from', 'pres_to', 'out_from', 'out_to',
            'ct_in', 'ct_pres', 'ct_out', 'suggest_in', 'suggest_pres', 'suggest_out')
    if action == 'oracle_delete_day' and user_id:
        from utils.oracle_db import is_oracle_enabled
        if not is_oracle_enabled():
            flash(gettext('x.oracle_is_disabled'), 'error')
        else:
            dd = (request.form.get('day') or '').strip()
            r = pr.delete_day_from_oracle(conn, user_id, dd, request.form.get('book_no'), session.get('user_id'))
            if r.get('ok'):
                flash(gettext('gB.ar_day_deleted', d=dd, n=r['deleted'], b=request.form.get('book_no')), 'success')
            else:
                flash(gettext('gB.ar_not_deleted', e=r.get('error')) + (gettext('gB.ar_deleted_before', n=r['deleted']) if r.get('deleted') else ''),
                      'error')
        return redirect(url_for('attendance.punch_reconcile_page',
                                **{k: v for k, v in request.form.items() if k in keep}))

    if action == 'oracle_delete' and user_id:
        # «امسح من أوراكل»: بصمة معيّنة من جدول أوراكل بس، بكتاب معتمد ومتسجّلة.
        from utils.oracle_db import is_oracle_enabled
        if not is_oracle_enabled():
            flash(gettext('x.oracle_is_disabled'), 'error')
        else:
            t = (request.form.get('check_time') or '').strip()
            r = pr.delete_from_oracle(conn, user_id, t, request.form.get('book_no'), session.get('user_id'))
            if r.get('ok'):
                flash(gettext('gB.ar_punch_deleted', t=t, b=request.form.get('book_no')), 'success')
            else:
                flash(gettext('gB.ar_not_deleted', e=r.get('error')), 'error')
        return redirect(url_for('attendance.punch_reconcile_page',
                                **{k: v for k, v in request.form.items() if k in keep}))

    if action == 'save' and not cfg_error and user_id:
        # الخانات المتعلّم عليها بس (دخول أو تواجد أو خروج ليوم معيّن) — مش اليوم كله.
        picks = set(request.form.getlist('pick'))
        if picks:
            values = {k: v for k, v in request.form.items() if k in picks}
            days = sorted({k.split('_', 1)[1] for k in picks if '_' in k})
        else:                                   # الشكل القديم: اليوم كله
            days = request.form.getlist('selected_days')
            values = {k: v for k, v in request.form.items() if k.startswith(('entry_', 'pres_', 'exit_'))}
        built = pr.build(conn, user_id, month, year, windows, codes, suggest)
        res = pr.save(conn, user_id, days, values, windows, built.get('codes', codes),
                      request.form.get('book_no'), session.get('user_id'), clear_empty=bool(picks))
        if res.get('saved'):
            flash(gettext('gB.ar_saved_rec', n=res['saved'], r=res['replaced'], b=request.form.get('book_no')), 'success')
        if res.get('cleared') or res.get('oracle_deleted'):
            flash(gettext('gB.ar_cleared', n=res.get('cleared', 0), o=res.get('oracle_deleted', 0), b=request.form.get('book_no')), 'success')
        if not (res.get('saved') or res.get('cleared') or res.get('oracle_deleted') or res.get('errors')):
            flash(gettext('gB.no_changes_save'), 'warning')
        if res.get('locked'):
            flash(gettext('gB.ar_locked_days') + ' ' + (gettext('x.comma') + ' ').join(res['locked']), 'warning')
        for e in res.get('errors', [])[:15]:
            flash(e, 'error')
        q = {k: v for k, v in request.form.items() if k in (
            'user_id', 'month', 'year', 'in_from', 'in_to', 'pres_from', 'pres_to', 'out_from', 'out_to',
            'ct_in', 'ct_pres', 'ct_out', 'suggest_in', 'suggest_pres', 'suggest_out')}
        return redirect(url_for('attendance.punch_reconcile_page', **q))

    data, db_error = {}, None
    if user_id and not cfg_error:
        try:
            data = pr.build(conn, user_id, month, year, windows, codes, suggest)
            if data.get('error'):
                db_error, data = data['error'], {}
        except Exception as e:                  # noqa: BLE001
            db_error = str(e)[:300]
    # بصمات الموظف في أوراكل للشهر ده — عشان يقدر يمسح بصمة معيّنة من هناك.
    oracle = None
    if data and data.get('employee'):
        from utils import oracle_db as _odb
        if _odb.is_oracle_enabled():
            import calendar as _cal
            from datetime import datetime as _dtm, timedelta as _td
            a = _dtm(year, month, 1)
            b = a + _td(days=_cal.monthrange(year, month)[1])
            oracle = _odb.oracle_punches(data['employee']['employee_number'], a, b)
            if oracle.get('ok'):
                have = set()
                for r in conn.execute('''SELECT check_time FROM attendance_records WHERE employee_id = ?
                                         AND check_time >= ? AND check_time < ?''',
                                      (data['employee']['id'], a.strftime('%Y-%m-%d'), b.strftime('%Y-%m-%d'))):
                    have.add(str(r['check_time']).replace('T', ' ')[:19])
                for row in oracle['rows']:
                    row['local'] = row['time'] in have
    return render_template('punch_reconcile.html', locked=False, user_id=user_id, month=month, year=year,
                           windows=windows, cfg_error=cfg_error, db_error=db_error, data=data, oracle=oracle,
                           codes=data.get('codes', codes), suggest=data.get('suggest', pr.DEFAULT_SUGGEST),
                           fields=pr.FIELDS, history=pr.history(conn, user_id or None, 30))


@attendance_bp.route('/attendance/punch-edit', methods=['GET', 'POST'])
@login_required
@require_permission('page.punch_edit')
def punch_edit_page():
    """«تعديل البصمة»: نفس خانات تسوية البصمة من غير رقم كتاب. البصمة المعدّلة بتفضل بصمة جهاز
    في العرض وبتروح أوراكل، والتعديل متسجّل في سجل منفصل بصلاحية لوحده (utils/punch_edit)."""
    from flask import session
    from datetime import date as _date
    from utils import punch_reconcile as pr, punch_edit as pe
    from utils.auth import get_allowed_department_name
    from utils.rbac import RBACService
    src = request.form if request.method == 'POST' else request.args
    today = _date.today()
    try:
        month = int(src.get('month') or today.month)
        year = int(src.get('year') or today.year)
        if not (1 <= month <= 12 and 2000 <= year <= 2100):
            raise ValueError
    except ValueError:
        month, year = today.month, today.year
    user_id = (src.get('user_id') or '').strip()
    windows, cfg_error = pr.parse_windows(src)
    codes = {k: (src.get(f'ct_{k}') or '').strip() for k in ('in', 'pres', 'out')}
    suggest = {k: src.get(f'suggest_{k}') for k in ('in', 'pres', 'out')}
    conn = get_db_connection()
    db_error = None
    if user_id:
        # مدير القسم: موظفين قسمه بس.
        dept = get_allowed_department_name()
        emp = pr._employee(conn, user_id)
        if emp and dept is not None and (emp['department'] or '') != dept:
            db_error = gettext('gB.pr_no_emp', n=user_id)
            user_id = ''

    keep = ('user_id', 'month', 'year', 'in_from', 'in_to', 'pres_from', 'pres_to', 'out_from', 'out_to',
            'ct_in', 'ct_pres', 'ct_out', 'suggest_in', 'suggest_pres', 'suggest_out')
    if request.method == 'POST' and request.form.get('action') == 'save' and not cfg_error and user_id:
        picks = set(request.form.getlist('pick'))
        values = {k: request.form.get(k, '') for k in picks}
        built = pr.build(conn, user_id, month, year, windows, codes, suggest)
        res = pe.save(conn, user_id, values, windows, built.get('codes', codes), session.get('user_id'))
        if res.get('saved') or res.get('cleared'):
            flash(gettext('gE.pe_saved', n=res.get('saved', 0), c=res.get('cleared', 0)), 'success')
        elif not (res.get('errors') or res.get('locked')):
            flash(gettext('gB.no_changes_save'), 'warning')
        if res.get('locked'):
            flash(gettext('gB.ar_locked_days') + ' ' + (gettext('x.comma') + ' ').join(res['locked']), 'warning')
        for e in res.get('errors', [])[:15]:
            flash(e, 'error')
        return redirect(url_for('attendance.punch_edit_page',
                                **{k: v for k, v in request.form.items() if k in keep}))

    data = {}
    if user_id and not cfg_error:
        try:
            data = pr.build(conn, user_id, month, year, windows, codes, suggest)
            if data.get('error'):
                db_error, data = data['error'], {}
        except Exception as e:                  # noqa: BLE001
            db_error = str(e)[:300]
    return render_template('punch_edit.html', user_id=user_id, month=month, year=year,
                           windows=windows, cfg_error=cfg_error, db_error=db_error, data=data,
                           codes=data.get('codes', codes), suggest=data.get('suggest', pr.DEFAULT_SUGGEST),
                           fields=pr.FIELDS,
                           can_log=RBACService.has_permission(session.get('user_id'), 'attendance.punch_edit_log'))


@attendance_bp.route('/attendance/punch-edit/log')
@login_required
@require_permission('attendance.punch_edit_log')
def punch_edit_log_page():
    """سجل تعديل البصمة: مش ظاهر في أي صفحة حضور ولا تقرير، بصلاحية لوحده."""
    import json as _json
    from utils import punch_edit as pe
    user_id = (request.args.get('user_id') or '').strip()
    rows = []
    for r in pe.history(get_db_connection(), user_id or None, 500):
        d = dict(r)
        try:
            d['old_list'] = _json.loads(d.get('old_times') or '[]')
        except ValueError:
            d['old_list'] = []
        rows.append(d)
    return render_template('punch_edit_log.html', history=rows, user_id=user_id)


@attendance_bp.route('/attendance/oracle/toggle', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def oracle_toggle():
    from utils.db import set_setting
    from utils import oracle_db as _odb
    new_state = '1' if request.form.get('enable') == '1' else '0'
    set_setting('oracle_enabled', new_state)
    _odb.refresh_state()        # الـtriggers تبدأ/توقف والعامل يصحى على طول
    if new_state == '1':
        flash(gettext('x.f_oracle_enabled'), 'success')
    else:
        flash(gettext('x.f_oracle_disabled'), 'success')
    return redirect(url_for('attendance.oracle_control'))

@attendance_bp.route('/attendance/oracle/settings', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def oracle_save_settings():
    from utils.db import set_setting
    for form_key, setting_key in [('host', 'oracle_host'), ('port', 'oracle_port'),
                                  ('service', 'oracle_service'), ('user', 'oracle_user'),
                                  ('table', 'oracle_table'), ('lib_dir', 'oracle_lib_dir')]:
        set_setting(setting_key, request.form.get(form_key, '').strip())
    pw = request.form.get('password', '')
    if pw.strip():
        set_setting('oracle_password', pw.strip())
    try:
        from utils import oracle_db as _odb
        _odb.refresh_state()
    except Exception:
        pass
    flash(gettext('x.f_oracle_settings_saved'), 'success')
    return redirect(url_for('attendance.oracle_control'))

@attendance_bp.route('/attendance/api/oracle/test')
@login_required
@require_permission('attendance.view')
def oracle_test():
    from utils.oracle_db import check_oracle_connection, is_oracle_enabled
    if not is_oracle_enabled():
        return jsonify({'success': True, 'enabled': False, 'alive': False})
    return jsonify({'success': True, 'enabled': True, 'alive': bool(check_oracle_connection())})

@attendance_bp.route('/attendance/oracle/history')
@login_required
@require_permission('attendance.view')
def oracle_history():
    """Oracle Sync History Page"""
    import os
    conn = get_db_connection()
    # Get last 100 records
    from utils import oracle_db as _odb
    _odb.ensure_schema(conn)
    # كان بيطلب عمود device_ip مش موجود في الطابور — الصفحة كانت بتقع.
    history = conn.execute('''
        SELECT id, user_id, check_time, check_type, verify_code, device_id, retry_count, status, created_at,
               COALESCE(op, 'INSERT') AS op, last_error, synced_at
        FROM oracle_sync_queue 
        ORDER BY id DESC 
        LIMIT 200
    ''').fetchall()
    table_name = _odb.table_name()
    sync_interval = gettext('gB.ar_instant', n=_odb.SYNC_SECONDS)
    
    return render_template('oracle_history.html', 
                          history=history, 
                          table_name=table_name,
                          sync_interval=sync_interval)

@attendance_bp.route('/attendance/api/oracle/stats')
@login_required
@require_permission('attendance.view')
def oracle_stats():
    """API for Oracle Sync Dashboard"""
    from utils.oracle_db import get_sync_queue_stats as _stats
    st = _stats()
    # «متصل» من آخر مزامنة نجحت (العامل بيبعت كل ثواني) — كان بيفتح اتصال جديد بأوراكل مع كل سؤال
    # من الشاشة ويسيبه مفتوح.
    is_online = bool(st.get('active') and st.get('last_ok_at') and not st.get('last_error'))
    return jsonify({'success': True, 'is_online': is_online, 'stats': st})

@attendance_bp.route('/attendance/api/oracle/sync_missing', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def sync_missing_to_oracle():
    """بصمات أجهزة في الحضور ماتحطّتش في طابور أوراكل — تتحط وتتبعت (utils/oracle_db.backfill).
    (كانت بتقع دايمًا: الاستعلام كان بيسمّي جدول مش موجود فيه.)"""
    from utils.oracle_db import is_oracle_enabled, backfill
    if not is_oracle_enabled():
        return jsonify({'success': False, 'message': gettext('x.oracle_is_disabled')})
    from datetime import datetime as _dtm
    body = request.get_json(silent=True) or {}

    def pick(k):
        return (str(body.get(k) or request.form.get(k) or '')).strip()[:10] or None
    since, until = pick('since'), pick('until')
    resend = str(body.get('resend') or request.form.get('resend') or '') in ('1', 'true', 'True', 'on')
    for v in (since, until):
        if v:
            try:
                _dtm.strptime(v, '%Y-%m-%d')
            except ValueError:
                return jsonify({'success': False, 'message': gettext('gB.ar_bad_date', v=v)})
    if since and until and until < since:
        return jsonify({'success': False, 'message': gettext('portal.end_before_start')})
    try:
        added = backfill(since, until=until, resend=resend)
        rng = (gettext('gB.ar_rng_from', d=since) if since else '') + (gettext('gB.ar_rng_until', d=until) if until else '')
        msg = (gettext('gB.ar_resent', n=added, r=rng)
               if resend else gettext('gB.ar_backfilled', n=added, r=rng))
        return jsonify({'success': True, 'message': msg, 'added_count': added})
    except ValueError as e:
        return jsonify({'success': False, 'message': str(e)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})

@attendance_bp.route('/attendance/oracle/check')
@login_required
@require_permission('page.oracle_control')
def oracle_check():
    """فحص أوراكل: الجدول وصل لحد فين، ومن تاريخ لتاريخ قد إيه عندنا وقد إيه هناك، والناقص."""
    from datetime import date as _date, timedelta as _td
    from utils import oracle_db as _odb
    today = _date.today()
    since = (request.args.get('since') or (today - _td(days=6)).isoformat())[:10]
    until = (request.args.get('until') or today.isoformat())[:10]
    enabled = _odb.is_oracle_enabled()
    summary = result = None
    error = None
    if enabled:
        summary = _odb.oracle_table_summary()
        if request.args.get('run'):
            try:
                result = _odb.compare_with_oracle(since, until)
            except ValueError as e:
                error = str(e)
            if result is not None and not result.get('ok'):
                error, result = result.get('error'), None
    return render_template('oracle_check.html', enabled=enabled, summary=summary, result=result,
                           error=error, since=since, until=until, stats=_odb.get_sync_queue_stats(),
                           table=_odb.table_name(), max_days=_odb.CHECK_MAX_DAYS)


@attendance_bp.route('/attendance/oracle/check/upload', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def oracle_check_upload():
    """«ارفع الناقص»: اللي الفحص لقاه مش في أوراكل يتبعت دلوقتي (ومن غير تكرار)."""
    from utils import oracle_db as _odb
    since, until = (request.form.get('since') or '')[:10], (request.form.get('until') or '')[:10]
    if not _odb.is_oracle_enabled():
        flash(gettext('x.oracle_is_disabled'), 'error')
        return redirect(url_for('attendance.oracle_check'))
    try:
        r = _odb.upload_missing(since, until)
    except ValueError as e:
        r = {'ok': False, 'error': str(e)}
    if r.get('ok'):
        flash(gettext('gB.ar_queued_missing', n=r['queued'], m=r['missing']), 'success')
    else:
        flash(gettext('gB.ar_upload_missing_fail', e=r.get('error')), 'error')
    return redirect(url_for('attendance.oracle_check', since=since, until=until, run=1))


@attendance_bp.route('/attendance/api/oracle/retry', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def oracle_retry():
    """الفاشل والمستني يتبعتوا دلوقتي."""
    from utils.oracle_db import is_oracle_enabled, retry_failed
    if not is_oracle_enabled():
        return jsonify({'success': False, 'message': gettext('x.oracle_is_disabled')})
    n = retry_failed()
    return jsonify({'success': True, 'message': gettext('gB.ar_retry_now', n=n)})

@attendance_bp.route('/api/adms/sync_users/<int:device_id>', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def adms_sync_users(device_id):
    """Queue commands to sync users for an ADMS device"""
    from utils.db import get_db_connection
    conn = get_db_connection()
    try:
        device = conn.execute('SELECT * FROM fingerprint_devices WHERE id = ?', (device_id,)).fetchone()
        if not device:
            return jsonify({'success': False, 'message': 'Device not found'})
        
        if not device['is_adms']:
            return jsonify({'success': False, 'message': 'Device is not an ADMS device'})

        import json
        
        # Get all employees
        employees = conn.execute('SELECT employee_number FROM employees WHERE is_active = 1').fetchall()
        
        if not employees:
            return jsonify({'success': False, 'message': gettext('gB.ar_no_active_sync')})
            
        count = 0
        for emp in employees:
            pin = str(emp['employee_number'])
            payload = json.dumps({"PIN": pin})
            
            # Request User Info
            conn.execute('''
                INSERT INTO adms_commands (device_id, command_type, payload, status)
                VALUES (?, 'DATA QUERY USERINFO', ?, 'PENDING')
            ''', (device_id, payload))
            
            # Request Fingerprints
            conn.execute('''
                INSERT INTO adms_commands (device_id, command_type, payload, status)
                VALUES (?, 'DATA QUERY FINGERTMP', ?, 'PENDING')
            ''', (device_id, payload))
            
            count += 2
            
        # Optional: Ask the device to re-upload attendance logs just in case
        conn.execute('''
            INSERT INTO adms_commands (device_id, command_type, payload, status)
            VALUES (?, 'DATA QUERY ATTLOG', '{}', 'PENDING')
        ''', (device_id,))
        
        conn.commit()
        return jsonify({'success': True, 'message': gettext('gB.ar_cmds_queued', n=count)})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)})
    finally:
        pass # conn.close() removed to prevent leak in Flask g

@attendance_bp.route('/attendance/sync_queue')
@login_required
@require_permission('attendance.view')
def sync_queue():
    """View pending records in the Oracle sync queue"""
    stats = get_sync_queue_stats()
    return render_template('sync_queue.html', stats=stats)

@attendance_bp.route('/api/attendance/sync_queue/data')
@login_required
@require_permission('attendance.view')
def sync_queue_data_api():
    """API endpoint to get pending records for the UI"""
    try:
        conn = get_db_connection()
        records = conn.execute("SELECT user_id, check_time, check_type, status, retry_count, last_error FROM oracle_sync_queue "
                               "WHERE status IN ('PENDING', 'FAILED') ORDER BY id DESC LIMIT 200").fetchall()
        pass # conn.close() removed to prevent leak in Flask g
        return jsonify([dict(r) for r in records])
    except Exception as e:
        return jsonify({'error': str(e)}), 500
@attendance_bp.route('/fingerprint/api/devices/clear_users/<int:device_id>', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def clear_device_users_api(device_id):
    """API endpoint to clear all users from a device"""
    success, message = clear_fingerprint_device_users(device_id)
    return jsonify({
        'success': success,
        'message': message
    })
@attendance_bp.route('/fingerprint/api/devices/user_count/<int:device_id>', methods=['GET'])
@login_required
@require_any_permission('attendance.view', 'attendance.devices')
def get_device_user_count_api(device_id):
    """API endpoint to get the number of users on a device"""
    success, result = get_device_user_count(device_id)
    if success:
        return jsonify({
            'success': True,
            'count': result['count'],
            'message': result['message'],
            'is_adms': result['is_adms']
        })
    else:
        return jsonify({
            'success': False,
            'message': result
        })

@attendance_bp.route('/fingerprint/api/devices/reboot/<int:device_id>', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def reboot_device_api(device_id):
    """API endpoint to reboot a device"""
    success, message = reboot_fingerprint_device(device_id)
    return jsonify({
        'success': success,
        'message': message
    })

@attendance_bp.route('/fingerprint/api/devices/factory_reset/<int:device_id>', methods=['POST'])
@login_required
@require_permission('attendance.edit')
def factory_reset_device_api(device_id):
    """API endpoint to factory reset a device"""
    success, message = factory_reset_fingerprint_device(device_id)
    return jsonify({
        'success': success,
        'message': message
    })
