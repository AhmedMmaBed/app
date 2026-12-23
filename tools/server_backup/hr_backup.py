#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""نسخ احتياطي يومي لكل عميل، يُشغَّل على السيرفر نفسه (خارج الحاويات).

لكل volume مركّب على /app/data: لقطة SQLite سليمة والنظام شغّال، ومعها بقية
الملفات، ثم فحص، ثم ضغط، ثم تشفير، ثم رفع إلى R2، ثم تنزيل ما رُفع ومقارنته.

* لا يكتب في أي volume، ولا يوقف حاوية، ولا يعيد تشغيلها.
* التشفير بمفتاح عام (age). السيرفر لا يملك مفتاح الفك، فمن يخترقه لا
  يقرأ النسخ القديمة. ومعنى ذلك أيضًا: ضياع المفتاح الخاص = ضياع النسخ.
* السيرفر لا يحذف شيئًا من R2. الحذف بقواعد lifecycle، والقفل بـ bucket lock.

المتطلبات: python3 وcurl وage وdocker. لا مكتبات خارجية.

    hr_backup.py --list                  # ماذا سيُنسخ، دون نسخ (قراءة فقط)
    hr_backup.py --only abc_hr_data      # عميل واحد
    hr_backup.py                         # الكل
"""
import argparse
import base64
import fnmatch
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

CONFIG = '/etc/hr-backup.json'
DATA_MOUNT = '/app/data'
DB_NAME = 'hr_system.db'
KUWAIT = timezone(timedelta(hours=3))
SQLITE_MAGIC = b'SQLite format 3\x00'

# قائمة استبعاد لا قائمة شمول: إصدارات العملاء مختلفة، وملفٌّ لا نعرفه
# يجب أن يُنسخ لا أن يُنسى بصمت.
SKIP_TOP = [
    'backups',               # النسخ التلقائية الداخلية: تكرار للقاعدة
    'before-restore-*.db',
    'map_tiles', 'buildings',  # كاش خرائط يُعاد تنزيله
    '*.log', '*.log.*',
]
SKIP_ANY = ['*-wal', '*-shm', '*-journal', '*.part']


class BackupError(Exception):
    pass


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode:
        err = r.stderr.decode('utf-8', 'replace').strip()[-300:]
        raise BackupError(f'{os.path.basename(cmd[0])}: {err or r.returncode}')
    return r.stdout


# ------------------------------------------------------------- العملاء

def discover():
    """{اسم الـ volume: {'path', 'containers'}} لكل ما يُركَّب على /app/data."""
    ids = run(['docker', 'ps', '-aq']).decode().split()
    if not ids:
        raise BackupError('لا توجد حاويات')
    found = {}
    for c in json.loads(run(['docker', 'inspect', *ids])):
        for m in c.get('Mounts') or []:
            if m.get('Type') == 'volume' and m.get('Destination') == DATA_MOUNT:
                t = found.setdefault(m['Name'], {'path': m['Source'], 'containers': []})
                t['containers'].append(c)
    return found


# -------------------------------------------------------------- اللقطة

def snapshot_db(src, dst):
    """واجهة النسخ في SQLite: تقرأ ما في الـ WAL وتعطي لقطة لحظة واحدة."""
    s = sqlite3.connect(f'file:{quote(src)}?mode=ro', uri=True, timeout=60)
    try:
        d = sqlite3.connect(dst)
        try:
            s.backup(d)
            # الهدف يرث وضع WAL. نردّه ملفًا واحدًا لا يحتاج رفيقًا.
            d.execute('PRAGMA journal_mode=DELETE')
        finally:
            d.close()
    finally:
        s.close()


def check_db(path):
    c = sqlite3.connect(f'file:{quote(path)}?mode=ro', uri=True)
    try:
        res = c.execute('PRAGMA integrity_check').fetchone()[0]
        if res != 'ok':
            raise BackupError(f'integrity_check: {str(res)[:200]}')
        names = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: c.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        c.close()


def is_sqlite(path):
    with open(path, 'rb') as f:
        return f.read(16) == SQLITE_MAGIC


def _match(name, patterns):
    return any(fnmatch.fnmatch(name, p) for p in patterns)


def collect(src, dst):
    """ينسخ محتوى الـ volume إلى dst. يُرجع [(المسار النسبي، الحجم)]."""
    if not os.path.isfile(os.path.join(src, DB_NAME)):
        raise BackupError(f'{DB_NAME} غير موجود')

    # القاعدة أولًا: ملفٌّ أُضيف بعدها زيادةٌ لا تضرّ، أما صفٌّ يشير إلى
    # ملف لم يُنسخ بعدُ فنقص.
    dbs = [DB_NAME]
    files = []
    for root, dirs, names in os.walk(src):
        rel = os.path.relpath(root, src)
        top = rel == '.'
        if top:
            dirs[:] = [d for d in dirs if not _match(d, SKIP_TOP)]
        for d in dirs:
            p = os.path.join(root, d)
            if not os.path.islink(p):
                files.append((os.path.normpath(os.path.join(rel, d)), True))
        for n in names:
            r = os.path.normpath(os.path.join(rel, n))
            if r == DB_NAME or _match(n, SKIP_ANY) or (top and _match(n, SKIP_TOP)):
                continue
            files.append((r, False))

    snapshot_db(os.path.join(src, DB_NAME), os.path.join(dst, DB_NAME))
    _copy_meta(os.path.join(src, DB_NAME), os.path.join(dst, DB_NAME))

    for r, is_dir in files:
        a, b = os.path.join(src, r), os.path.join(dst, r)
        try:
            if is_dir:
                os.makedirs(b, exist_ok=True)
            else:
                if not stat.S_ISREG(os.lstat(a).st_mode):
                    continue
                os.makedirs(os.path.dirname(b), exist_ok=True)
                if is_sqlite(a):
                    snapshot_db(a, b)
                    dbs.append(r)
                else:
                    shutil.copyfile(a, b)
            _copy_meta(a, b)
        except FileNotFoundError:
            continue              # حُذف أثناء النسخ
    # جذر الـ volume نفسه: حاوية لا تعمل بـ root لا تكتب في مجلد ليس لها.
    _copy_meta(src, dst)
    return dbs


def _copy_meta(a, b):
    st = os.stat(a)
    os.chmod(b, stat.S_IMODE(st.st_mode))
    if os.geteuid() == 0:
        os.chown(b, st.st_uid, st.st_gid)
    os.utime(b, (st.st_atime, st.st_mtime))


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def build(tenant, info, work, recipient):
    """يُرجع (الملف المشفّر، ملخّص)."""
    data = os.path.join(work, 'data')
    os.makedirs(data)
    dbs = collect(info['path'], data)

    rows = {}
    for r in dbs:
        counts = check_db(os.path.join(data, r))
        if r == DB_NAME:
            rows = counts
    if not rows.get('users'):
        raise BackupError('القاعدة بلا جدول users أو فارغة')

    manifest = {
        'tenant': tenant,
        'created': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'images': sorted({c['Config']['Image'] for c in info['containers']}),
        'rows': rows,
        'files': {},
    }
    for root, _d, names in os.walk(data):
        for n in names:
            p = os.path.join(root, n)
            manifest['files'][os.path.relpath(p, data)] = sha256(p)
    with open(os.path.join(work, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    # إعدادات الحاويات (المتغيّرات والدومين والصورة) خارج الـ volume، وبدونها
    # لا يُعاد التركيب كما كان. فيها أسرار، وهي داخل الأرشيف المشفّر.
    with open(os.path.join(work, 'containers.json'), 'w', encoding='utf-8') as f:
        json.dump(info['containers'], f, ensure_ascii=False, indent=1)

    archive = os.path.join(work, 'archive.tar.gz')
    with tarfile.open(archive, 'w:gz', compresslevel=6) as t:
        for n in ('manifest.json', 'containers.json', 'data'):
            t.add(os.path.join(work, n), n)
    # يُقرأ كاملًا قبل التشفير: بعده لا يستطيع السيرفر فتحه.
    with tarfile.open(archive, 'r:gz') as t:
        for m in t:
            if m.isfile() and m.name.startswith('data/'):
                h = hashlib.sha256()
                f = t.extractfile(m)
                for chunk in iter(lambda: f.read(1 << 20), b''):
                    h.update(chunk)
                if h.hexdigest() != manifest['files'][m.name[5:]]:
                    raise BackupError(f'الأرشيف لا يطابق المصدر: {m.name}')

    enc = os.path.join(work, 'archive.age')
    run(['age', '-r', recipient, '-o', enc, archive])
    os.remove(archive)
    return enc, {
        'bytes': os.path.getsize(enc),
        'files': len(manifest['files']),
        'tables': len(rows),
        'employees': rows.get('employees', 0),
    }


# ------------------------------------------------------------------ R2

class R2:
    def __init__(self, cfg):
        self.base = f"{cfg['endpoint'].rstrip('/')}/{cfg['bucket']}"
        # المفتاح يصل curl عبر stdin: وسيط سطر الأوامر يظهر في ps للجميع.
        self.auth = f'user = "{cfg["access_key_id"]}:{cfg["secret_access_key"]}"\n'.encode()

    def _curl(self, args, key):
        return subprocess.run(
            ['curl', '-sS', '-K', '-', '--aws-sigv4', 'aws:amz:auto:s3',
             '--connect-timeout', '20', '--max-time', '1800',
             '-w', '%{http_code}', *args, f'{self.base}/{quote(key)}'],
            input=self.auth, capture_output=True)

    def _try(self, args, key, tries=4):
        code = err = ''
        for i in range(tries):
            if i:
                time.sleep(5 * 2 ** (i - 1))
            r = self._curl(args, key)
            code = r.stdout.decode('ascii', 'replace')[-3:]
            err = r.stderr.decode('utf-8', 'replace').strip()[-200:]
            if r.returncode == 0 and code[:1] in '234' and code != '429':
                return code
        raise BackupError(f'R2 {code} {err}')

    def exists(self, key):
        code = self._try(['-I', '-o', os.devnull], key)
        if code in ('200', '404'):
            return code == '200'
        raise BackupError(f'R2 HEAD {code}')

    def put(self, path, key):
        md5 = hashlib.md5()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                md5.update(chunk)
        code = self._try(['-T', path, '-o', os.devnull,
                          '-H', f'x-amz-content-sha256: {sha256(path)}',
                          '-H', 'Content-MD5: ' + base64.b64encode(md5.digest()).decode()], key)
        if code != '200':
            raise BackupError(f'R2 PUT {code}')

    def get(self, key, path):
        code = self._try(['-o', path], key)
        if code != '200':
            raise BackupError(f'R2 GET {code}')


def upload(r2, enc, tenant, now, work):
    """يومي دائمًا، والأسبوعي والشهري إن لم يوجدا بعد لهذه الفترة.

    «إن لم يوجد» لا «يوم الجمعة»: سيرفر مطفأ ليلة الجمعة لا يُفقد أسبوعًا.
    """
    y, w, _ = now.isocalendar()
    keys = [f'daily/{tenant}/{now:%Y-%m-%dT%H%M%S}.tar.gz.age']
    for k in (f'weekly/{tenant}/{y}-W{w:02d}.tar.gz.age',
              f'monthly/{tenant}/{now:%Y-%m}.tar.gz.age'):
        if not r2.exists(k):
            keys.append(k)
    want = sha256(enc)
    back = os.path.join(work, 'back')
    for k in keys:
        r2.put(enc, k)
        r2.get(k, back)
        if sha256(back) != want:
            raise BackupError(f'المرفوع لا يطابق الأصل: {k}')
        os.remove(back)
    return keys


# ---------------------------------------------------------------- الدخول

def load_config(path):
    st = os.stat(path)
    if st.st_mode & 0o077:
        raise BackupError(f'{path} مقروء لغير صاحبه. نفّذ: chmod 600 {path}')
    with open(path, encoding='utf-8') as f:
        cfg = json.load(f)
    for k in ('endpoint', 'bucket', 'access_key_id', 'secret_access_key', 'age_recipient'):
        if not cfg.get(k):
            raise BackupError(f'{path}: ينقصه {k}')
    if not cfg['age_recipient'].startswith('age1'):
        raise BackupError('age_recipient يجب أن يكون المفتاح العام (age1...)')
    return cfg


def dir_size(path):
    total = 0
    for root, _d, names in os.walk(path):
        for n in names:
            try:
                total += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=CONFIG)
    ap.add_argument('--only', action='append', help='اسم volume، ويتكرّر')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--work-dir', default='/var/tmp')
    a = ap.parse_args()
    os.umask(0o077)

    tenants = discover()
    if a.only:
        missing = set(a.only) - set(tenants)
        if missing:
            raise BackupError('غير موجود: ' + ', '.join(sorted(missing)))
        tenants = {k: v for k, v in tenants.items() if k in a.only}
    if not tenants:
        raise BackupError(f'لا volume مركّب على {DATA_MOUNT}')
    if a.list:
        for t, i in sorted(tenants.items()):
            names = ', '.join(c['Name'].lstrip('/') for c in i['containers'])
            print(f"{t}\t{dir_size(i['path']) / 1e6:.0f}MB\t{names}")
        return 0

    cfg = load_config(a.config)
    import fcntl      # هنا لا فوق: hr_restore يستورد هذا الملف على ويندوز
    lock = open(os.path.join(a.work_dir, 'hr-backup.lock'), 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise BackupError('نسخة أخرى تعمل الآن')

    r2 = R2(cfg)
    now = datetime.now(KUWAIT)
    status = {'started': now.isoformat(timespec='seconds'), 'partial': bool(a.only), 'tenants': {}}
    for t, info in sorted(tenants.items()):
        work = tempfile.mkdtemp(prefix='hr-backup-', dir=a.work_dir)
        try:
            # نسخة عارية + أرشيف + مشفّر + ما يُنزَّل للمقارنة
            need = dir_size(info['path']) * 4 + 200_000_000
            if shutil.disk_usage(work).free < need:
                raise BackupError('مساحة القرص لا تكفي')
            enc, summary = build(t, info, work, cfg['age_recipient'])
            summary['keys'] = upload(r2, enc, t, now, work)
            status['tenants'][t] = {'ok': True, **summary}
            print(f"OK    {t}  {summary['bytes'] / 1e6:.1f}MB  {len(summary['keys'])} رفع", flush=True)
        except Exception as e:                           # noqa: BLE001
            # فشل عميل لا يمنع نسخ الباقين.
            status['tenants'][t] = {'ok': False, 'error': f'{type(e).__name__}: {e}'[:300]}
            print(f'FAIL  {t}  {e}', file=sys.stderr, flush=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    failed = [t for t, s in status['tenants'].items() if not s['ok']]
    with tempfile.NamedTemporaryFile('w', suffix='.json', dir=a.work_dir, encoding='utf-8') as f:
        json.dump(status, f, ensure_ascii=False)
        f.flush()
        r2.put(f.name, f'status/{now:%Y-%m-%dT%H%M%S}.json')
    return 1 if failed else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BackupError as e:
        print(f'FAIL  {e}', file=sys.stderr)
        sys.exit(2)
