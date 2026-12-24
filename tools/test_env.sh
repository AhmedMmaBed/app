#!/usr/bin/env bash
# بيئة اختبار قابلة للتكرار: venv نضيف + المتطلبات المثبّتة بالضبط، ثم الاختبارات.
#   bash tools/test_env.sh            # يجهّز .venv-test ويشغّل كل الاختبارات
#   bash tools/test_env.sh -k payroll # أي باراميترات pytest
# ليه venv: setuptools المعدّل في بعض توزيعات Linux بيفشّل `pip install pyzk==0.9.0` على بايثون النظام؛
# في venv نضيف بيتثبّت عادي.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV=.venv-test
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r requirements.txt pytest
fi
"$VENV/bin/python" -m pytest tests -q "$@"
