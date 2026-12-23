#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""يفكّ نسخة ويفحصها في مجلد جديد فارغ. لا يلمس أي نظام شغّال.

    hr_restore.py archive.tar.gz.age OUT_DIR           # من ملف نزّلته
    hr_restore.py daily/X/2026-..age OUT_DIR --r2      # من R2 مباشرة
    ... --test                                         # افحص ثم امسح

المفتاح الخاص يُسأل عنه ولا يُطبع ولا يُحفظ، أو --identity ملف.
الناتج في OUT_DIR/data هو محتوى /app/data كما كان.
"""
import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import tarfile

import hr_backup as hb


def _safe(m, _dest):
    if not (m.isfile() or m.isdir()):
        raise hb.BackupError(f'عنصر غير متوقّع في الأرشيف: {m.name}')
    return tarfile.tar_filter(m, _dest)


def restore(enc, out, identity):
    if os.path.exists(out) and os.listdir(out):
        raise hb.BackupError(f'{out} ليس فارغًا')
    os.makedirs(out, mode=0o700, exist_ok=True)
    tgz = os.path.join(out, 'archive.tar.gz')
    r = subprocess.run(['age', '-d', '-i', '-', '-o', tgz, enc],
                       input=identity, capture_output=True)
    if r.returncode:
        raise hb.BackupError('فك التشفير فشل: ' + r.stderr.decode('utf-8', 'replace').strip()[-200:])
    with tarfile.open(tgz, 'r:gz') as t:
        t.extractall(out, filter=_safe, numeric_owner=True)
    os.remove(tgz)

    with open(os.path.join(out, 'manifest.json'), encoding='utf-8') as f:
        man = json.load(f)
    data = os.path.join(out, 'data')
    for rel, digest in man['files'].items():
        p = os.path.join(data, rel)
        if not os.path.isfile(p) or hb.sha256(p) != digest:
            raise hb.BackupError(f'ملف ناقص أو مختلف: {rel}')
    rows = hb.check_db(os.path.join(data, hb.DB_NAME))
    if rows != man['rows']:
        raise hb.BackupError('أعداد الصفوف لا تطابق وقت النسخ')
    return man


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('source')
    ap.add_argument('out')
    ap.add_argument('--r2', action='store_true')
    ap.add_argument('--config', default=hb.CONFIG)
    ap.add_argument('--identity')
    ap.add_argument('--test', action='store_true')
    a = ap.parse_args()
    os.umask(0o077)
    if os.path.exists(a.out):
        raise hb.BackupError(f'{a.out} موجود. اختر مجلدًا جديدًا')

    if a.identity:
        with open(a.identity, 'rb') as f:
            ident = f.read()
    else:
        ident = getpass.getpass('المفتاح الخاص (AGE-SECRET-KEY-...): ').strip().encode() + b'\n'

    src, tmp = a.source, None
    try:
        if a.r2:
            tmp = src = a.out.rstrip('/') + '.download'
            hb.R2(hb.load_config(a.config)).get(a.source, src)
        man = restore(src, a.out, ident)
        print(f"سليمة: {man['tenant']}  {man['created']}")
        print(f"  ملفات {len(man['files'])}، جداول {len(man['rows'])}، موظفون {man['rows'].get('employees', 0)}")
        print(f"  الصورة: {', '.join(man['images'])}")
    except BaseException:
        shutil.rmtree(a.out, ignore_errors=True)
        raise
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
    if a.test:
        shutil.rmtree(a.out)
        print('  اختبار فقط: مُسحت الملفات المؤقتة')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except hb.BackupError as e:
        print(f'FAIL  {e}', file=sys.stderr)
        sys.exit(2)
