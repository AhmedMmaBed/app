# -*- coding: utf-8 -*-
"""وضع العرض (utils/demo_bot): البوت يبصم كأنه موظفين حقيقيين — ومستحيل يشتغل بالغلط.

الوقت يُحقن (`now`) والبذرة ثابتة، فكل اختبار حتمي.
أغسطس 2026: الراحة الجمعة والسبت (7، 14، 21 جمعة).

يُشغَّل:  python -m pytest tests/test_demo_bot.py -v
"""
import importlib
import os
import sys
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payroll_scenarios import kit  # noqa: E402

TODAY = date(2026, 8, 20)
NIGHT = datetime(2026, 8, 20, 23, 59)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv('HR_DEMO_MODE', raising=False)
    conn, _pe = kit.make_env(tmp_path, monkeypatch)
    import utils.demo_bot as db_
    importlib.reload(db_)
    db_.ensure_schema(conn)
    for i in range(1, 6):
        kit.emp(conn, i)
    return conn, db_, monkeypatch


def _on(conn, bot, monkeypatch):
    monkeypatch.setenv('HR_DEMO_MODE', '1')
    bot.set_enabled(conn, True, today=TODAY)
    bot.set_state(conn, 'seed', 'test-seed')
    conn.commit()


def _punches(conn, emp=None):
    sql = "SELECT employee_id, check_time, source FROM attendance_records"
    args = ()
    if emp is not None:
        sql += ' WHERE employee_id = ?'
        args = (emp,)
    return [dict(r) for r in conn.execute(sql + ' ORDER BY employee_id, check_time', args)]


# ------------------------------------------------------------ الأمان

def test_off_by_default(env):
    conn, bot, _ = env
    assert not bot.available()
    assert not bot.is_on(conn)
    assert bot.start_background() is False
    with pytest.raises(RuntimeError):
        bot.set_enabled(conn, True, today=TODAY)
    # حتى لو قاعدة من تركيبة عرض فيها «مُفعَّل»: بلا متغيّر البيئة لا يكتب شيئًا
    bot.set_state(conn, 'enabled', '1')
    bot.set_state(conn, 'start_from', '2026-08-01')
    conn.commit()
    assert bot.run_once(conn, now=NIGHT) is None
    assert _punches(conn) == []


def test_enabled_flag_alone_is_not_enough(env):
    conn, bot, monkeypatch = env
    monkeypatch.setenv('HR_DEMO_MODE', '1')
    assert bot.available()
    assert bot.run_once(conn, now=NIGHT) is None       # الزرار لسه مطفأ
    assert _punches(conn) == []


def test_page_is_404_without_env(env):
    conn, bot, monkeypatch = env
    import utils.auth as auth
    importlib.reload(auth)
    auth.get_current_license_info = lambda: {'ok': True}
    import app as A
    importlib.reload(A)
    A.app.before_request_funcs[None] = [
        f for f in A.app.before_request_funcs.get(None, []) if f.__name__ != 'check_license_globally']
    A.app.config['TESTING'] = True
    c = A.app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
    assert c.get('/demo/').status_code == 404
    assert c.post('/demo/toggle', data={'on': '1'}).status_code == 404


def test_nothing_reaches_the_oracle_queue(env):
    conn, bot, monkeypatch = env
    from utils import oracle_db
    oracle_db.ensure_schema(conn)
    conn.execute('UPDATE oracle_sync_state SET active = 1 WHERE id = 1')
    conn.commit()
    _on(conn, bot, monkeypatch)
    res = bot.run_once(conn, now=NIGHT)
    assert res['punches'] > 100
    assert conn.execute('SELECT COUNT(*) FROM oracle_sync_queue').fetchone()[0] == 0
    # ضابط: بصمة جهاز حقيقية في نفس القاعدة بتدخل الطابور فعلًا
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-08-20 23:58:00', 0, 'adms')")
    assert conn.execute('SELECT COUNT(*) FROM oracle_sync_queue').fetchone()[0] == 1


def test_refuses_if_demo_becomes_an_oracle_source(env):
    conn, bot, monkeypatch = env
    from utils import oracle_db
    monkeypatch.setattr(oracle_db, '_SOURCES', "('device', 'demo')")
    _on(conn, bot, monkeypatch)
    assert bot.run_once(conn, now=NIGHT) is None
    assert _punches(conn) == []


def test_cloud_upload_skips_demo_rows(env):
    conn, bot, monkeypatch = env
    from utils import cloud_outbox as ob
    ob.install(conn)
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-08-02 07:00:00', 0, 'device')")
    real = conn.execute('SELECT id FROM attendance_records').fetchone()[0]
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    ids = [r[0] for r in conn.execute('SELECT id FROM attendance_records')]
    assert ob.baseline_batch(conn, 'attendance_records', size=10000) == [real]
    assert [r['id'] for r in ob.read_rows(conn, 'attendance_records', ids)] == [real]
    demo_leaves = [r[0] for r in conn.execute('SELECT leave_request_id FROM demo_leaves')]
    if demo_leaves:
        assert ob.read_rows(conn, 'leave_requests', demo_leaves) == []


# ------------------------------------------------------------ الواقعية

def test_no_punches_on_rest_days_holidays_or_leave(env):
    conn, bot, monkeypatch = env
    conn.execute("INSERT INTO official_holidays (name, date, type) VALUES ('عطلة', '2026-08-10', 'رسمية')")
    lt = conn.execute("SELECT id FROM leave_types WHERE law_kind = 'annual'").fetchone()[0]
    conn.execute("INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count, "
                 "status) VALUES (1, ?, '2026-08-12', '2026-08-13', 2, 'approved')", (lt,))
    conn.commit()
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    days = {(p['employee_id'], p['check_time'][:10]) for p in _punches(conn)}
    for d in ('2026-08-01', '2026-08-07', '2026-08-08', '2026-08-14', '2026-08-15', '2026-08-10'):
        assert not any(dd == d for _e, dd in days), d
    assert (1, '2026-08-12') not in days and (1, '2026-08-13') not in days
    assert (2, '2026-08-12') in days or (2, '2026-08-13') in days
    assert all(p['source'] == 'demo' for p in _punches(conn))


def test_times_within_spread_and_different(env):
    conn, bot, monkeypatch = env
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    from utils import workday
    shift = workday.load_shifts(conn)['صباح']
    ins = []
    d = date(2026, 8, 2)
    while d <= TODAY:
        for e in range(1, 6):
            plan = bot.plan_day('test-seed', e, d, shift)
            got = [p['check_time'] for p in _punches(conn, e) if p['check_time'][:10] == d.isoformat()]
            if not got:
                continue
            assert got == [t.strftime('%Y-%m-%d %H:%M:%S') for t, _s, _c in plan['punches']]
            if plan['status'] == 'on_time':
                t_in = plan['punches'][0][0]
                assert datetime(d.year, d.month, d.day, 8, 0) <= t_in <= datetime(d.year, d.month, d.day, 8, 30)
                t_out = plan['punches'][-1][0]
                assert datetime(d.year, d.month, d.day, 16, 0) <= t_out <= datetime(d.year, d.month, d.day, 16, 30)
                ins.append(t_in.strftime('%M:%S'))
        d += timedelta(days=1)
    assert len(ins) > 40
    assert len(set(ins)) > len(ins) * 0.9          # دقايق وثواني مختلفة


def test_no_duplicates_after_restart_and_catch_up(env):
    conn, bot, monkeypatch = env
    _on(conn, bot, monkeypatch)
    morning = datetime(2026, 8, 20, 9, 0)
    bot.run_once(conn, now=morning)
    first = _punches(conn)
    today_first = [p for p in first if p['check_time'].startswith('2026-08-20')]
    assert today_first and all(p['check_time'] <= '2026-08-20 09:00:00' for p in today_first)
    # «إعادة تشغيل»: الوحدة تتحمّل من جديد، ودورات متكرّرة
    importlib.reload(bot)
    for _ in range(3):
        bot.run_once(conn, now=morning)
    assert _punches(conn) == first
    bot.run_once(conn, now=NIGHT)
    after = _punches(conn)
    keys = [(p['employee_id'], p['check_time']) for p in after]
    assert len(keys) == len(set(keys))
    assert len(after) > len(first)


def test_deleted_punch_is_not_recreated(env):
    conn, bot, monkeypatch = env
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    n = len(_punches(conn))
    conn.execute('DELETE FROM attendance_records WHERE id = (SELECT MIN(id) FROM attendance_records)')
    conn.commit()
    bot.refill(conn)
    bot.run_once(conn, now=NIGHT)
    assert len(_punches(conn)) == n - 1


def test_overnight_and_split_shifts(env):
    conn, bot, monkeypatch = env
    kit.shift(conn, 'ليلي-ديمو', '22:00', '06:00')
    kit.shift(conn, 'مقسم-ديمو', '08:00', '20:00', periods=[('08:00', '12:00'), ('16:00', '20:00')])
    kit.emp(conn, 10, shift_name='ليلي-ديمو')
    kit.emp(conn, 11, shift_name='مقسم-ديمو')
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    from utils import workday
    shifts = workday.load_shifts(conn)
    night = _punches(conn, 10)
    split = _punches(conn, 11)
    assert night and split
    for e, name in ((10, 'ليلي-ديمو'), (11, 'مقسم-ديمو')):
        plan = bot.plan_day('test-seed', e, date(2026, 8, 18), shifts[name])
        if plan['status'] != 'on_time':
            continue
        times = [t for t, _s, _c in plan['punches']]
        if e == 10:
            assert times[0].date() == date(2026, 8, 18) and times[0].hour == 22
            assert times[-1].date() == date(2026, 8, 19) and times[-1].hour == 6
        else:
            assert [t.hour for t in times] == [8, 12, 16, 20]
        got = [p['check_time'] for p in (night if e == 10 else split)]
        for t in times:
            assert t.strftime('%Y-%m-%d %H:%M:%S') in got


def test_leaves_go_through_leave_requests(env):
    conn, bot, monkeypatch = env
    monkeypatch.setitem(bot.RATES, 'sick', 0.5)
    _on(conn, bot, monkeypatch)
    res = bot.run_once(conn, now=NIGHT)
    assert res['leaves'] > 0
    rows = conn.execute("SELECT lr.*, lt.law_kind FROM leave_requests lr JOIN leave_types lt "
                        "ON lt.id = lr.leave_type_id WHERE lr.id IN (SELECT leave_request_id FROM demo_leaves)"
                        ).fetchall()
    assert len(rows) == res['leaves']
    for r in rows:
        assert r['status'] == 'approved' and r['days_count'] >= 1
        punched = conn.execute('SELECT COUNT(*) FROM attendance_records WHERE employee_id = ? '
                               'AND DATE(check_time) BETWEEN ? AND ?',
                               (r['employee_id'], r['start_date'], r['end_date'])).fetchone()[0]
        assert punched == 0


def test_admin_page_toggle_and_banner(env):
    conn, bot, monkeypatch = env
    monkeypatch.setenv('HR_DEMO_MODE', '1')
    import utils.auth as auth
    importlib.reload(auth)
    auth.get_current_license_info = lambda: {'ok': True}
    import app as A
    importlib.reload(A)
    A.app.before_request_funcs[None] = [
        f for f in A.app.before_request_funcs.get(None, []) if f.__name__ != 'check_license_globally']
    A.app.config['TESTING'] = True
    admin = conn.execute("SELECT id FROM users WHERE role='admin'").fetchone()[0]
    c = A.app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = admin
        s['role'] = 'admin'
        s['username'] = 'admin'
    r = c.get('/demo/')
    assert r.status_code == 200
    assert 'id="demoBanner"' not in r.get_data(as_text=True)   # مفيش لافتة في الصفحات
    assert not bot.is_on(conn)
    r = c.post('/demo/toggle', data={'on': '1'})
    assert r.status_code == 302
    assert bot.is_on(conn)
    assert bot.get_state(conn, 'start_from') == date.today().replace(day=1).isoformat()
    body = c.get('/demo/').get_data(as_text=True)
    assert 'demo.' not in body                      # مفيش مفتاح ترجمة خام
    c.post('/demo/toggle', data={'on': '0'})
    assert not bot.is_on(conn)
    # «كمّل على البيانات الحقيقية»: من غير تأكيد مايتفعّلش
    c.post('/demo/include-real', data={'on': '1'})
    assert not bot.include_real(conn)
    c.post('/demo/include-real', data={'on': '1', 'confirm': 'yes'})
    assert bot.include_real(conn)
    assert 'demo.' not in c.get('/demo/').get_data(as_text=True)
    c.post('/demo/include-real', data={'on': '0'})
    assert not bot.include_real(conn)
    # اختيار الموظفين من الصفحة
    body = c.get('/demo/').get_data(as_text=True)
    assert 'id="demoEmployees"' in body and 'name="mode_1"' in body
    c.post('/demo/employees', data={'mode_1': 'off', 'profile_1': 'auto',
                                    'mode_2': 'punches', 'profile_2': 'perfect',
                                    'mode_3': 'full', 'profile_3': 'auto'})
    assert bot.employee_choices(conn) == {1: ('off', 'auto'), 2: ('punches', 'perfect')}


# ------------------------------------------------------------ الإعدادات

def test_config_defaults_bounds_and_presets(env):
    conn, bot, _ = env
    cfg = bot.config(conn)
    assert cfg['spread_in'] == 30 and cfg['sick'] == bot.RATES['sick']
    c = bot.clean_config({'spread_in': 9999, 'absent': 5, 'late_min': 50, 'late_max': 10, 'sick': 'x'})
    assert c['spread_in'] == 180 and c['absent'] == 1.0
    assert (c['late_min'], c['late_max']) == (10, 50)
    assert c['sick'] == bot.RATES['sick']
    act = bot.preset_config('active')
    assert act['late_punctual'] == pytest.approx(bot.RATES['late_punctual'] * 4)
    assert act['loose_share'] == bot.RATES['loose_share']


def test_saved_settings_drive_the_bot(env):
    conn, bot, monkeypatch = env
    _on(conn, bot, monkeypatch)
    bot.save_config(conn, {'spread_in': 10, 'spread_out': 5, 'late_punctual': 0, 'late_loose': 0,
                           'early': 0, 'overtime': 0, 'absent': 0, 'forgot_out': 0,
                           'annual': 0, 'sick': 0, 'emergency': 0, 'face_share': 1})
    conn.commit()
    bot.run_once(conn, now=NIGHT)
    rows = conn.execute('SELECT check_time, check_type, verify_code FROM attendance_records').fetchall()
    assert rows
    for r in rows:
        hm = r['check_time'][11:]
        if r['check_type'] == 0:
            assert '08:00:00' <= hm <= '08:10:00', hm
        else:
            assert '16:00:00' <= hm <= '16:05:00', hm
        assert r['verify_code'] == 15
    assert conn.execute('SELECT COUNT(*) FROM demo_leaves').fetchone()[0] == 0


def test_settings_form_saves_everything(env):
    conn, bot, monkeypatch = env
    monkeypatch.setenv('HR_DEMO_MODE', '1')
    import utils.auth as auth
    importlib.reload(auth)
    auth.get_current_license_info = lambda: {'ok': True}
    import app as A
    importlib.reload(A)
    A.app.before_request_funcs[None] = [
        f for f in A.app.before_request_funcs.get(None, []) if f.__name__ != 'check_license_globally']
    A.app.config['TESTING'] = True
    admin = conn.execute("SELECT id FROM users WHERE role='admin'").fetchone()[0]
    c = A.app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = admin
        s['role'] = 'admin'
        s['username'] = 'admin'
    body = c.get('/demo/').get_data(as_text=True)
    for k in list(bot.INT_FIELDS) + list(bot.PCT_FIELDS):
        assert f'name="{k}"' in body, k
    assert 'demo.' not in body
    r = c.post('/demo/settings', data={'spread_in': '12', 'ot_max': '200', 'sick': '5',
                                       'face_share': '50', 'start_from': '2026-08-03'})
    assert r.status_code == 302
    cfg = bot.config(conn)
    assert cfg['spread_in'] == 12 and cfg['ot_max'] == 200
    assert cfg['sick'] == pytest.approx(0.05) and cfg['face_share'] == pytest.approx(0.5)
    assert cfg['spread_out'] == 30                     # اللي ماتبعتش يفضل زي ما هو
    assert bot.get_state(conn, 'start_from') == '2026-08-03'
    c.post('/demo/preset', data={'name': 'medium'})
    assert bot.config(conn)['sick'] == pytest.approx(bot.RATES['sick'] * 2)
    st = c.get('/settings')
    assert st.status_code == 200 and 'href="/demo/"' in st.get_data(as_text=True)


# ------------------------------------------------------------ نسخة العرض (exe من فرع demo)

def _frozen(monkeypatch, tmp_path, marker):
    exe_dir = tmp_path / 'HRSystem'
    exe_dir.mkdir(exist_ok=True)
    if marker:
        (exe_dir / 'DEMO_BUILD').write_text('demo build')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(exe_dir / 'HRSystem.exe'))


def test_marker_is_ignored_outside_a_built_exe(env, tmp_path, monkeypatch):
    conn, bot, _ = env
    (tmp_path / 'DEMO_BUILD').write_text('x')
    monkeypatch.setattr(sys, 'executable', str(tmp_path / 'python'))
    assert not bot.demo_build() and not bot.available()


def test_exe_without_marker_is_a_customer_build(env, tmp_path, monkeypatch):
    conn, bot, _ = env
    _frozen(monkeypatch, tmp_path, marker=False)
    assert not bot.available()
    assert bot.auto_enable(conn) is False
    assert bot.get_state(conn, 'enabled') is None


def test_demo_exe_turns_itself_on_once(env, tmp_path, monkeypatch):
    conn, bot, _ = env
    conn.execute('DELETE FROM employees')          # قاعدة عرض جديدة فاضية
    conn.commit()
    _frozen(monkeypatch, tmp_path, marker=True)
    assert bot.available()
    assert bot.auto_enable(conn, today=TODAY) is True
    assert bot.is_on(conn) and bot.get_state(conn, 'start_from') == '2026-08-01'
    for i in range(1, 4):
        kit.emp(conn, i)
    bot.set_state(conn, 'seed', 'test-seed')
    assert bot.run_once(conn, now=NIGHT)['punches'] > 0
    # لو المسؤول طفاه، مايرجعش يشتغل لوحده
    bot.set_enabled(conn, False, today=TODAY)
    assert bot.auto_enable(conn, today=TODAY) is False
    assert not bot.is_on(conn)


# ------------------------------------------------------------ قاعدة حيّة

def test_demo_exe_on_a_live_database_stays_off(env, tmp_path, monkeypatch):
    conn, bot, _ = env                              # فيها موظفين
    _frozen(monkeypatch, tmp_path, marker=True)
    assert bot.auto_enable(conn, today=TODAY) is False
    assert not bot.is_on(conn)
    assert bot.get_state(conn, 'auto_checked') == 'existing_data'
    conn.execute('DELETE FROM employees')           # حتى لو فضيت بعدين: القرار اتاخد مرة
    conn.commit()
    assert bot.auto_enable(conn, today=TODAY) is False


def test_real_employees_are_never_touched(env):
    conn, bot, monkeypatch = env
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-07-30 08:01:00', 0, 'adms')")
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type) "
                 "VALUES (2, 1, '2026-07-30 08:02:00', 0)")
    conn.commit()
    monkeypatch.setitem(bot.RATES, 'sick', 0.5)
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    for e in (1, 2):
        assert [p for p in _punches(conn, e) if p['source'] == 'demo'] == []
        assert not conn.execute('SELECT 1 FROM demo_leaves WHERE employee_id = ?', (e,)).fetchone()
    assert [p for p in _punches(conn, 3) if p['source'] == 'demo']


def test_purge_removes_everything_the_bot_did(env):
    conn, bot, monkeypatch = env
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-07-30 08:01:00', 0, 'adms')")
    lt = conn.execute("SELECT id FROM leave_types WHERE law_kind = 'annual'").fetchone()[0]
    conn.execute("INSERT INTO leave_requests (employee_id, leave_type_id, start_date, end_date, days_count, "
                 "status) VALUES (1, ?, '2026-08-12', '2026-08-12', 1, 'approved')", (lt,))
    conn.commit()
    monkeypatch.setitem(bot.RATES, 'sick', 0.5)
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    assert conn.execute("SELECT COUNT(*) FROM attendance_records WHERE source = 'demo'").fetchone()[0] > 0
    assert conn.execute('SELECT COUNT(*) FROM demo_leaves').fetchone()[0] > 0
    res = bot.purge(conn, today=TODAY)
    assert res['punches'] > 0 and res['leaves'] > 0
    assert conn.execute("SELECT COUNT(*) FROM attendance_records WHERE source = 'demo'").fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM attendance_records').fetchone()[0] == 1     # الحقيقية فاضلة
    assert conn.execute('SELECT COUNT(*) FROM leave_requests').fetchone()[0] == 1          # إجازة الموظف الحقيقية
    assert not bot.is_on(conn)
    assert bot.run_once(conn, now=NIGHT) is None


def test_old_auto_start_on_live_data_is_stopped_after_update(env, tmp_path, monkeypatch):
    conn, bot, _ = env
    _frozen(monkeypatch, tmp_path, marker=True)
    bot.set_state(conn, 'enabled', '1')             # الإصدار الأول شغّله لوحده
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-07-30 08:01:00', 0, 'device')")
    conn.commit()
    assert bot.auto_enable(conn, today=TODAY) is False
    assert not bot.is_on(conn)


# ------------------------------------------------------------ كمّل على البيانات الحقيقية

def test_include_real_continues_after_last_real_punch(env):
    conn, bot, monkeypatch = env
    # موظف 1: آخر بصمة حقيقية يوم 2026-08-10
    for ts in ('2026-08-09 08:03:00', '2026-08-10 08:05:00', '2026-08-10 16:02:00'):
        conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                     "VALUES (1, 1, ?, 0, 'device')", (ts,))
    conn.commit()
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    assert [p for p in _punches(conn, 1) if p['source'] == 'demo'] == []   # مطفي افتراضًا

    bot.set_include_real(conn, True, today=TODAY)
    bot.run_once(conn, now=NIGHT)
    demo = [p for p in _punches(conn, 1) if p['source'] == 'demo']
    assert demo and min(str(p['check_time'])[:10] for p in demo) > '2026-08-10'
    assert len([p for p in _punches(conn, 1) if p['source'] == 'device']) == 3       # الحقيقي زي ما هو


def test_include_real_leaves_a_day_with_a_real_punch_alone(env):
    conn, bot, monkeypatch = env
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-08-03 08:05:00', 0, 'device')")
    conn.commit()
    _on(conn, bot, monkeypatch)
    bot.set_include_real(conn, True, today=TODAY)
    bot.run_once(conn, now=NIGHT)
    # جت بصمة حقيقية يوم جاي (بعد دورة البوت) ← اليوم ده مايتلمسش في الدورة الجاية
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-08-20 08:01:00', 0, 'adms')")
    conn.commit()
    conn.execute("DELETE FROM attendance_records WHERE source = 'demo' AND employee_id = 1 "
                 "AND check_time LIKE '2026-08-20%'")
    conn.execute("DELETE FROM demo_done WHERE employee_id = 1 AND day = '2026-08-20'")
    conn.commit()
    bot.run_once(conn, now=NIGHT)
    assert [p for p in _punches(conn, 1) if p['source'] == 'demo' and str(p['check_time']).startswith('2026-08-20')] == []


def test_purge_turns_include_real_off(env):
    conn, bot, monkeypatch = env
    _on(conn, bot, monkeypatch)
    bot.set_include_real(conn, True, today=TODAY)
    assert bot.include_real(conn)
    bot.purge(conn, today=TODAY)
    assert not bot.include_real(conn)


# ------------------------------------------------------------ اختيار الموظفين

def test_employee_modes(env):
    conn, bot, monkeypatch = env
    monkeypatch.setitem(bot.RATES, 'sick', 0.5)
    bot.set_employee_choices(conn, {1: ('off', 'auto'), 2: ('punches', 'auto')}, today=TODAY)
    _on(conn, bot, monkeypatch)
    bot.run_once(conn, now=NIGHT)
    assert [p for p in _punches(conn, 1) if p['source'] == 'demo'] == []
    assert [p for p in _punches(conn, 2) if p['source'] == 'demo']
    assert not conn.execute('SELECT 1 FROM demo_leaves WHERE employee_id = 2').fetchone()
    assert conn.execute('SELECT 1 FROM demo_leaves WHERE employee_id = 3').fetchone()


def test_perfect_profile_is_always_on_time():
    from utils import demo_bot as bot
    cfg = bot.default_config()
    for k in ('late_punctual', 'late_loose', 'absent', 'early', 'forgot_out', 'overtime'):
        cfg[k] = 1.0
    sh = {'start_time': '08:00', 'end_time': '16:00'}
    for i in range(30):
        d = date(2026, 8, 3) + timedelta(days=i)
        plan = bot.plan_day('s', 7, d, sh, cfg, 'perfect')
        assert plan['status'] == 'on_time'
        ins = [t for t, slot, _ in plan['punches'] if slot == 'in1']
        outs = [t for t, slot, _ in plan['punches'] if slot == 'out1']
        assert ins and outs
        assert ins[0] - datetime(d.year, d.month, d.day, 8) <= timedelta(minutes=cfg['spread_in'])
        assert timedelta(0) <= outs[0] - datetime(d.year, d.month, d.day, 16) <= timedelta(minutes=cfg['spread_out'])
    loose = bot.plan_day('s', 7, date(2026, 8, 3), sh, dict(cfg, absent=0), 'loose')
    assert loose['status'] == 'late'


def test_employees_overview_says_what_the_bot_does(env):
    conn, bot, monkeypatch = env
    conn.execute("INSERT INTO attendance_records (employee_id, device_id, check_time, check_type, source) "
                 "VALUES (1, 1, '2026-08-05 08:01:00', 0, 'device')")
    conn.commit()
    bot.set_employee_choices(conn, {2: ('off', 'auto'), 3: ('punches', 'loose')}, today=TODAY)
    rows = {r['id']: r for r in bot.employees_overview(conn, today=TODAY)}
    assert rows[1]['does'] == 'protected' and rows[1]['real_last'] == '2026-08-05'
    assert rows[2]['does'] == 'off'
    assert rows[3]['does'] == 'punches' and rows[3]['profile'] == 'loose'
    bot.set_include_real(conn, True, today=TODAY)
    assert {r['id']: r for r in bot.employees_overview(conn, today=TODAY)}[1]['does'] == 'full'
    # الرجوع للافتراضي بيمسح السطر
    bot.set_employee_choices(conn, {3: ('full', 'auto'), 2: ('bogus', 'x')}, today=TODAY)
    assert bot.employee_choices(conn) == {}
