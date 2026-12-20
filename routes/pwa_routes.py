# -*- coding: utf-8 -*-
"""لوحة الإدارة كتطبيق ويب قابل للتثبيت (PWA).

البوّابةُ لها تطبيقُها من قبل (/portal/sw.js، نطاقه /portal/). وهذا للوحة
الإدارة: ملفُّ التعريف (manifest) وعاملُ الخدمة من جذر الموقع، فنطاقُه «/».
والمتصفّحُ يختار لكلّ صفحة أطولَ نطاقٍ يطابقها، فصفحاتُ /portal/ تبقى لعامل
البوّابة متى سُجّل، ولا يتدخّل فيها عاملُ الإدارة أصلًا (static/app/sw.js).

ثلاثتُها تُخدم بلا تسجيل دخول ولا فحص ترخيص (app.check_license_globally):
- المتصفّحُ يرفض عاملَ خدمةٍ يصل بتحويلة — فلو حُوِّل إلى صفحة الترخيص أو
  الدخول لسقط التثبيتُ بصمت.
- وصفحةُ «لا يوجد اتصال» يحفظها العاملُ عند التثبيت ليعرضها والخادمُ غائب،
  فلا تحمل بياناتٍ ولا تحتاج جلسة.
"""
import os

from flask import Blueprint, current_app, jsonify, render_template, send_from_directory

pwa_bp = Blueprint('pwa', __name__)

# المساراتُ التي يتجاوزها فحصُ الترخيص وخطّةُ الاشتراك (app.py).
PUBLIC_ENDPOINTS = frozenset({'pwa.manifest', 'pwa.service_worker', 'pwa.offline'})

_DEFAULT_AR_NAME = 'نظام إدارة الموارد البشرية'


def _app_name():
    """الاسمُ كما في الشريط العلوي (base.html): اسمُ الشركة من الإعدادات إن غُيّر."""
    from flask_babel import gettext, get_locale
    try:
        from utils.settings_utils import get_system_settings
        name = (get_system_settings() or {}).get('app_name')
    except Exception:
        name = None
    if name and (name != _DEFAULT_AR_NAME or str(get_locale()) == 'ar'):
        return name
    return gettext('app.name')


def _shortcuts():
    """اختصاراتُ أيقونة التطبيق (ضغطةٌ مطوّلة). بـ url_for: مسارٌ يتغيّر لا يترك اختصارًا ميتًا."""
    from flask import url_for
    from flask_babel import gettext
    icon = [{'src': '/static/app/icon-192.png', 'sizes': '192x192', 'type': 'image/png'}]
    items = [('pwa.sc_attendance', 'report.fingerprint_attendance'),
             ('pwa.sc_employees', 'employee.employees'),
             ('pwa.sc_alerts', 'main.alerts_center')]
    out = []
    for key, endpoint in items:
        try:
            url = url_for(endpoint, source='pwa')
        except Exception:
            continue
        out.append({'name': gettext(key), 'url': url, 'icons': icon})
    return out


@pwa_bp.route('/manifest.webmanifest')
def manifest():
    from flask_babel import gettext, get_locale
    locale = get_locale()
    lang = str(locale) if locale else 'ar'
    name = _app_name()
    data = {
        'id': '/',
        'name': name,
        'short_name': name if len(name) <= 12 else gettext('pwa.short_name'),
        'description': gettext('pwa.description'),
        'start_url': '/?source=pwa',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'any',
        'lang': lang,
        'dir': locale.text_direction if locale else 'rtl',
        # الشريطُ العلويّ أبيض، والخلفيّةُ --md-n50 (static/css/madar-shell.css).
        'theme_color': '#ffffff',
        'background_color': '#f7f8fa',
        'categories': ['business', 'productivity'],
        'icons': [
            {'src': '/static/app/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/app/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
            {'src': '/static/app/icon-maskable-192.png', 'sizes': '192x192', 'type': 'image/png',
             'purpose': 'maskable'},
            {'src': '/static/app/icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png',
             'purpose': 'maskable'},
        ],
        'shortcuts': _shortcuts(),
    }
    resp = jsonify(data)
    resp.mimetype = 'application/manifest+json'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@pwa_bp.route('/sw.js')
def service_worker():
    """من الجذر لا من /static/app/: نطاقُ عامل الخدمة مجلّدُ ملفّه."""
    resp = send_from_directory(os.path.join(current_app.root_path, 'static', 'app'), 'sw.js',
                               mimetype='application/javascript')
    # بلا هذا يبقى المتصفّحُ على نسخةٍ قديمة من العامل حتى تنتهي ذاكرتُه.
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@pwa_bp.route('/offline')
def offline():
    return render_template('offline.html')
