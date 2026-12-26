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
    return render_template(
        'demo_mode.html',
        running=demo_bot.is_on(conn),
        spread=demo_bot.spread(conn),
        start_from=demo_bot.get_state(conn, 'start_from') or '',
        last_tick=demo_bot.get_state(conn, 'last_tick') or '',
        stats=demo_bot.stats(conn),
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
    try:
        v = int(request.form.get('spread', demo_bot.DEFAULT_SPREAD))
    except (TypeError, ValueError):
        v = demo_bot.DEFAULT_SPREAD
    demo_bot.set_state(conn, 'spread', max(1, min(v, 120)))
    conn.commit()
    flash(gettext('demo.f_saved'), 'success')
    return redirect(url_for('demo.index'))
