"""ترجمة آمنة خارج الطلب.

flask_babel.gettext خارج سياق الطلب (خيوط الخلفية، الاختبارات، سطر الأوامر)
يُرجع المفتاح خامًا مثل `gC.so_empno_used`. هنا: داخل الطلب = لغة المستخدم،
وخارجه = العربية (لغة النظام الافتراضية)، فلا يرى أحدٌ مفتاحًا خامًا.
"""
import gettext as _gt
import os
from flask import has_request_context
from flask_babel import gettext as _babel_gettext

_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'translations')
_ar = None


def _ar_catalog():
    global _ar
    if _ar is None:
        try:
            _ar = _gt.translation('messages', localedir=_DIR, languages=['ar'])
        except Exception:
            _ar = _gt.NullTranslations()
    return _ar


def t(key, **kw):
    if has_request_context():
        return _babel_gettext(key, **kw)
    s = _ar_catalog().gettext(key)
    return s % kw if kw else s
