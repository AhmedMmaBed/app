# -*- coding: utf-8 -*-
"""صفحة وضع العرض: تشغيل البوت وإيقافه، وآخر ما عمله (utils/demo_bot).

بلا متغيّر البيئة HR_DEMO_MODE كل المسارات 404 — التركيبة العاديّة لا ترى
الصفحة ولا تقدر تشغّل البوت حتى لو عرفت العنوان. وللمسؤول وحده.
"""
from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_babel import gettext

from utils import demo_bot
from utils.auth import get_current_user, login_required
from utils.db import get_db_connection

demo_bp = Blueprint('demo', __name__, url_prefix='/demo')


@demo_bp.before_request
def _only_in_demo_installs():
    """قبل تسجيل الدخول نفسه: التركيبة العاديّة مافيهاش الصفحة دي أصلًا."""
    if not demo_bot.available():
        abort(404)


def demo_admin(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        from utils.rbac import can_manage_backup
        user = get_current_user()
        if not user or not can_manage_backup(user['id']):
            flash(gettext('gC.bk_admin_only'), 'error')
            return redirect(url_for('main.index'))
        return f(*args, **kwargs)
    return wrapper


@demo_bp.route('/')
@login_required
@demo_admin
def index():
    conn = get_db_connection()
    demo_bot.ensure_schema(conn)
    cfg = demo_bot.config(conn)
    # النِّسَب تتعرض نسبة مئوية (0.02 ← 2)
    pct = {k: round(cfg[k] * 100, 2) for k in demo_bot.PCT_FIELDS}
    return render_template(
        'demo_mode.html',
        running=demo_bot.is_on(conn),
        cfg=cfg, pct=pct, limits=demo_bot.INT_FIELDS,
        include_real=demo_bot.include_real(conn), real_count=len(demo_bot.real_employees(conn)),
        start_from=demo_bot.get_state(conn, 'start_from') or '',
        last_tick=demo_bot.get_state(conn, 'last_tick') or '',
        stats=demo_bot.stats(conn),
        employees=demo_bot.employees_overview(conn), modes=demo_bot.MODES, profiles=demo_bot.PROFILES,
        log=demo_bot.recent(conn, 150),
        env_var=demo_bot.ENV_VAR)


@demo_bp.route('/toggle', methods=['POST'])
@login_required
@demo_admin
def toggle():
    conn = get_db_connection()
    on = request.form.get('on') == '1'
    demo_bot.set_enabled(conn, on)
    if on:
        demo_bot.run_once(conn)
    flash(gettext('demo.f_on') if on else gettext('demo.f_off'), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/run', methods=['POST'])
@login_required
@demo_admin
def run_now():
    conn = get_db_connection()
    res = demo_bot.run_once(conn)
    if res is None:
        flash(gettext('demo.f_off'), 'warning')
    else:
        flash(gettext('demo.f_ran', p=res['punches'], l=res['leaves']), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/refill', methods=['POST'])
@login_required
@demo_admin
def refill():
    conn = get_db_connection()
    demo_bot.refill(conn)
    res = demo_bot.run_once(conn)
    if res is not None:
        flash(gettext('demo.f_ran', p=res['punches'], l=res['leaves']), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/settings', methods=['POST'])
@login_required
@demo_admin
def settings():
    conn = get_db_connection()
    demo_bot.ensure_schema(conn)
    raw = {}
    for k in demo_bot.INT_FIELDS:
        if request.form.get(k, '').strip():
            raw[k] = request.form[k]
    for k in demo_bot.PCT_FIELDS:
        v = request.form.get(k, '').strip()
        if v:
            try:
                raw[k] = float(v) / 100.0
            except ValueError:
                pass
    old = demo_bot.config(conn)
    raw = {**old, **raw}
    demo_bot.save_config(conn, raw)
    sf = request.form.get('start_from', '').strip()
    if sf and sf != (demo_bot.get_state(conn, 'start_from') or ''):
        try:
            from datetime import datetime as _dt
            demo_bot.set_start(conn, _dt.strptime(sf, '%Y-%m-%d').date())
        except ValueError:
            pass
    demo_bot._log(conn, 'settings', None, '', 'saved')
    conn.commit()
    flash(gettext('demo.f_saved'), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/preset', methods=['POST'])
@login_required
@demo_admin
def preset():
    conn = get_db_connection()
    demo_bot.ensure_schema(conn)
    name = request.form.get('name', 'calm')
    if name not in demo_bot.PRESETS:
        name = 'calm'
    demo_bot.save_config(conn, demo_bot.preset_config(name))
    demo_bot._log(conn, 'settings', None, '', 'preset ' + name)
    conn.commit()
    flash(gettext('demo.f_saved'), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/purge', methods=['POST'])
@login_required
@demo_admin
def purge():
    conn = get_db_connection()
    if request.form.get('confirm') != 'yes':
        return redirect(url_for('demo.index'))
    res = demo_bot.purge(conn)
    flash(gettext('demo.f_purged', p=res['punches'], l=res['leaves']), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/include-real', methods=['POST'])
@login_required
@demo_admin
def include_real():
    conn = get_db_connection()
    on = request.form.get('on') == '1'
    if on and request.form.get('confirm') != 'yes':
        return redirect(url_for('demo.index'))
    demo_bot.set_include_real(conn, on)
    flash(gettext('demo.f_real_on') if on else gettext('demo.f_real_off'), 'success')
    return redirect(url_for('demo.index'))


@demo_bp.route('/employees', methods=['POST'])
@login_required
@demo_admin
def employees():
    """اختيار الموظفين: لكل موظف mode_<id> وprofile_<id>."""
    conn = get_db_connection()
    choices = {}
    for key, val in request.form.items():
        if key.startswith('mode_') and key[5:].isdigit():
            eid = int(key[5:])
            choices[eid] = (val, request.form.get('profile_%d' % eid, 'auto'))
    demo_bot.set_employee_choices(conn, choices)
    flash(gettext('demo.f_emps_saved', n=len(choices)), 'success')
    return redirect(url_for('demo.index') + '#demoEmployees')
