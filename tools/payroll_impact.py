# -*- coding: utf-8 -*-
"""أثر التصحيحات على الكشوف المحفوظة — للقراءة بس.

    python tools/payroll_impact.py --db /path/hr_system.db [--from 2026-01] [--to 2026-12] [--csv out.csv]

لكل شهر ليه كشف محفوظ (payroll_runs): بيقارن صافي كل موظف وبنوده في الكشف المحفوظ بالحساب الحي
بالكود الحالي، ويطلع الفرق بالموظف وبالبند، والإجمالي بالشهر، وهل الكشف معتمد (مقفول).

- بيشتغل على **نسخة** من الملف في فولدر مؤقت؛ الأصل مابيتفتحش للكتابة أصلًا (`mode=ro`).
- مابيكتبش ولا سطر في الكشوف، ومابيعملش تسويات. الفرق في كشف معتمد = **اقتراح** لمراجعة مختص
  (موظف اتدفعله أقل = مستحق له؛ اتدفعله أكتر = مايتخصمش منه غير بقرار وإجراء قانوني).
- مافيش أسماء ولا أرقام بنوك في المخرج: رقم الموظف الداخلي بس.
"""
import argparse
import csv
import json
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

EPS = 0.0005


def _items(details, key):
    out = {}
    for it in (details.get(key) or []):
        c = it.get('code') or it.get('name_en') or '?'
        out[c] = round(out.get(c, 0.0) + float(it.get('amount') or 0), 3)
    return out


def _diff_items(saved, live):
    keys = set(saved) | set(live)
    return {k: round(live.get(k, 0.0) - saved.get(k, 0.0), 3) for k in keys
            if abs(live.get(k, 0.0) - saved.get(k, 0.0)) > EPS}


def compare(db_path, ym_from=None, ym_to=None):
    """يرجّع [{month, year, status, employee_id, saved_net, live_net, diff, allowances, deductions}]."""
    tmp = tempfile.mkdtemp(prefix='payimpact_')
    try:
        copy = os.path.join(tmp, 'copy.db')
        src = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        dst = sqlite3.connect(copy)
        src.backup(dst)
        src.close()
        dst.close()
        con = sqlite3.connect(copy)
        con.row_factory = sqlite3.Row
        from utils import payroll_engine as pe
        out = []
        runs = con.execute('SELECT id, month, year, status FROM payroll_runs ORDER BY year, month').fetchall()
        for run in runs:
            ym = f"{run['year']:04d}-{run['month']:02d}"
            if (ym_from and ym < ym_from) or (ym_to and ym > ym_to):
                continue
            # الحساب الحي بالكود الحالي (من غير ما نلمس الكشف: _compute_monthly_payroll_live بيتجاهل المحفوظ)
            live = {r['employee_id']: r for r in
                    pe._compute_monthly_payroll_live(con, run['month'], run['year'])['rows']}
            for ln in con.execute('SELECT employee_id, net, details_json FROM payroll_run_lines WHERE run_id = ?',
                                  (run['id'],)):
                det = json.loads(ln['details_json'] or '{}')
                lv = live.get(ln['employee_id'])
                live_net = round(float(lv['net']), 3) if lv else None
                d = None if live_net is None else round(live_net - float(ln['net'] or 0), 3)
                out.append({'month': run['month'], 'year': run['year'], 'status': run['status'],
                            'employee_id': ln['employee_id'], 'saved_net': round(float(ln['net'] or 0), 3),
                            'live_net': live_net, 'diff': d,
                            'allowances': _diff_items(_items(det, 'allowances'), _items(lv or {}, 'allowances')),
                            'deductions': _diff_items(_items(det, 'deductions'), _items(lv or {}, 'deductions'))})
        con.close()
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    ap.add_argument('--from', dest='ym_from')
    ap.add_argument('--to', dest='ym_to')
    ap.add_argument('--csv')
    a = ap.parse_args()
    rows = compare(a.db, a.ym_from, a.ym_to)
    changed = [r for r in rows if r['diff'] is None or abs(r['diff']) > EPS]
    by_month = {}
    for r in changed:
        k = (r['year'], r['month'], r['status'])
        by_month.setdefault(k, [0, 0.0, 0.0])
        by_month[k][0] += 1
        if r['diff'] is not None:
            by_month[k][1 if r['diff'] > 0 else 2] += r['diff']
    print(f'{len(rows)} سطر محفوظ، {len(changed)} اتغيّر')
    for (y, m, st), (n, up, down) in sorted(by_month.items()):
        tag = 'معتمد' if st == 'approved' else 'محفوظ'
        print(f'{y}-{m:02d} [{tag}]: {n} موظف | مستحق للموظفين +{up:.3f} | مدفوع زيادة {down:.3f}')
    for r in changed:
        print(f"  {r['year']}-{r['month']:02d} موظف #{r['employee_id']}: {r['saved_net']} → {r['live_net']} "
              f"({r['diff']:+.3f})" if r['diff'] is not None else
              f"  {r['year']}-{r['month']:02d} موظف #{r['employee_id']}: مش في الحساب الحي")
        for k, v in sorted({**r['allowances'], **{'-' + k: v for k, v in r['deductions'].items()}}.items()):
            print(f'      {k}: {v:+.3f}')
    if a.csv:
        with open(a.csv, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)
            w.writerow(['year', 'month', 'status', 'employee_id', 'saved_net', 'live_net', 'diff', 'items'])
            for r in changed:
                w.writerow([r['year'], r['month'], r['status'], r['employee_id'], r['saved_net'], r['live_net'],
                            r['diff'], json.dumps({'allowances': r['allowances'], 'deductions': r['deductions']},
                                                  ensure_ascii=False)])
    print('\nللقراءة بس: مافيش ولا سطر اتكتب. أي تسوية لكشف معتمد بقرار مختص.')


if __name__ == '__main__':
    main()
