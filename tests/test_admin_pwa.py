"""لوحة الإدارة كتطبيق قابل للتثبيت (routes/pwa_routes.py، static/app/).

ما يُسقط التثبيت بصمت — بلا خطأ ظاهر — هو ما يُختبر هنا:
- عاملُ خدمةٍ يصل بتحويلة (للدخول أو للترخيص) يرفضه المتصفّح.
- ملفُّ تعريفٍ بلا أيقونة 192 و512 أو بلا start_url داخل النطاق لا يُثبَّت.
- عاملٌ يحفظ صفحات النظام يترك رواتبَ على جهازٍ قد يكون مشتركًا.

يُشغَّل:  python -m pytest tests/test_admin_pwa.py -v
"""
import os
import re

import pytest

from tests.test_eos_kuwait_reasons import env, web  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SW = os.path.join(ROOT, 'static', 'app', 'sw.js')


@pytest.fixture
def anon(web):
    """زائر بلا جلسة، وفحصُ الترخيص مفعَّلٌ ويرفض."""
    c, conn = web
    import app as A
    import utils.auth as auth
    with c.session_transaction() as s:
        s.clear()
    # web يزيل فحص الترخيص؛ هنا نعيده بترخيصٍ غير صالح لنتأكّد أن الثلاثة تتجاوزه.
    A.get_current_license_info = lambda: {'ok': False}
    auth.get_current_license_info = A.get_current_license_info
    A.app.before_request_funcs[None].insert(0, A.check_license_globally)
    yield c
    A.app.before_request_funcs[None].remove(A.check_license_globally)


def test_service_worker_served_from_root_without_login_or_license(anon):
    r = anon.get('/sw.js')
    assert r.status_code == 200, 'عامل الخدمة حُوِّل — المتصفّح يرفض التحويلة ويسقط التثبيت'
    assert 'javascript' in r.mimetype
    assert 'no-cache' in r.headers.get('Cache-Control', '')


def test_manifest_and_offline_need_no_login_or_license(anon):
    assert anon.get('/manifest.webmanifest').status_code == 200
    assert anon.get('/offline').status_code == 200


def test_other_pages_still_blocked_by_license(anon):
    """التجاوز للثلاثة فقط، لا لغيرها."""
    r = anon.get('/employees')
    assert r.status_code == 302 and '/license' in r.headers['Location']


def test_manifest_is_installable(web):
    c, _ = web
    r = c.get('/manifest.webmanifest')
    assert r.mimetype == 'application/manifest+json'
    m = r.get_json()
    assert m['display'] == 'standalone'
    assert m['scope'] == '/' and m['start_url'].startswith('/')
    assert m['name'] and m['short_name']
    sizes = {(i['sizes'], i.get('purpose', 'any')) for i in m['icons']}
    for need in [('192x192', 'any'), ('512x512', 'any'), ('512x512', 'maskable')]:
        assert need in sizes, need
    for icon in m['icons']:
        assert c.get(icon['src']).status_code == 200, icon['src']
    for sc in m['shortcuts']:
        assert sc['url'].startswith('/') and sc['name']
    assert len(m['shortcuts']) == 3


def test_manifest_follows_language(web):
    c, _ = web
    with c.session_transaction() as s:
        s['lang'] = 'en'
    m = c.get('/manifest.webmanifest').get_json()
    assert m['lang'] == 'en' and m['dir'] == 'ltr'
    with c.session_transaction() as s:
        s['lang'] = 'ar'
    m = c.get('/manifest.webmanifest').get_json()
    assert m['lang'] == 'ar' and m['dir'] == 'rtl'


def test_layout_and_login_link_the_app(web):
    c, _ = web
    html = c.get('/eos/list').get_data(as_text=True)
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert '/static/app/pwa.js' in html
    assert 'data-pwa-install' in html
    with c.session_transaction() as s:
        s.clear()
    login = c.get('/login').get_data(as_text=True)
    assert 'rel="manifest" href="/manifest.webmanifest"' in login
    assert 'data-pwa-install' in login


def test_offline_page_is_translated_and_standalone(web):
    c, _ = web
    html = c.get('/offline').get_data(as_text=True)
    assert 'pwa.offline_title' not in html  # مفتاح خام
    assert 'لا يوجد اتصال' in html
    assert 'sidebar' not in html  # لا base.html: لا قائمة ولا بيانات


def test_service_worker_never_caches_pages():
    """الصفحات من الخادم دائمًا؛ المحفوظ ملفات /static/ وصفحة «لا يوجد اتصال» فقط."""
    js = open(SW, encoding='utf-8').read()
    puts = re.findall(r'cache\.put\(', js)
    assert len(puts) == 1, 'cache.put في غير موضعه'
    # موضعه الوحيد داخل staleWhileRevalidate، وهذه لا تُستدعى إلا لـ /static/.
    swr = js[js.index('async function staleWhileRevalidate'):]
    assert 'cache.put(' in swr
    assert "url.pathname.startsWith('/static/')" in js
    nav = js[js.index('async function networkOrOffline'):js.index('async function staleWhileRevalidate')]
    assert 'cache.put' not in nav


def test_service_worker_leaves_portal_and_devices_alone():
    js = open(SW, encoding='utf-8').read()
    assert r'/^\/portal(\/|$)/' in js
    assert r'/^\/iclock(\/|$)/' in js
    # لا يحذف ذاكرة البوابة عند التفعيل
    assert "k.startsWith('admin-')" in js


def test_precached_files_exist(web):
    c, _ = web
    js = open(SW, encoding='utf-8').read()
    block = js[js.index('const PRECACHE = ['):js.index('];', js.index('const PRECACHE = ['))]
    urls = re.findall(r"'(/[^']+)'", block)
    assert '/offline' in js and urls
    for u in urls:
        assert c.get(u).status_code == 200, u
