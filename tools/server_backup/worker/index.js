// مراقب النسخ. يعمل على Cloudflare لا على السيرفر: سيرفر واقع لا يبلّغ عن نفسه.
// يقرأ أسماء الملفات وأحجامها وتقرير التشغيل فقط، ولا يستطيع فك أي نسخة.
const HOUR = 3600e3;

async function listAll(bucket, opts) {
  const objects = [], prefixes = [];
  let cursor;
  do {
    const r = await bucket.list({ ...opts, cursor });
    objects.push(...r.objects);
    prefixes.push(...(r.delimitedPrefixes || []));
    cursor = r.truncated ? r.cursor : undefined;
  } while (cursor);
  return { objects, prefixes };
}

const median = (a) => a.slice().sort((x, y) => x - y)[Math.floor(a.length / 2)];

export async function check(bucket, now, ignore = []) {
  const problems = [], lines = [];
  const { objects } = await listAll(bucket, { prefix: "daily/" });
  const byTenant = {};
  for (const o of objects) (byTenant[o.key.split("/")[1]] ??= []).push(o);
  // الأسبوعي والشهري أيضًا: عميل توقّف نسخه أسبوعين يختفي من daily،
  // ولا يصح أن يسكت التنبيه معه.
  for (const p of ["weekly/", "monthly/"])
    for (const d of (await listAll(bucket, { prefix: p, delimiter: "/" })).prefixes)
      byTenant[d.split("/")[1]] ??= [];

  const tenants = Object.keys(byTenant).filter((t) => !ignore.includes(t)).sort();
  if (!tenants.length) problems.push("لا توجد أي نسخة على الإطلاق");
  for (const t of tenants) {
    const list = byTenant[t].sort((a, b) => b.uploaded - a.uploaded);
    if (!list.length || now - list[0].uploaded > 26 * HOUR) {
      problems.push(`${t}: لا نسخة خلال آخر 26 ساعة`);
      continue;
    }
    lines.push(`${t}: ${(list[0].size / 1e6).toFixed(1)}MB`);
    const prev = list.slice(1, 8).map((o) => o.size);
    if (prev.length && list[0].size < 0.6 * median(prev))
      problems.push(`${t}: حجم النسخة قلّ فجأة (${(list[0].size / 1e6).toFixed(1)}MB بدل ${(median(prev) / 1e6).toFixed(1)}MB)`);
  }

  const runs = (await listAll(bucket, { prefix: "status/" })).objects
    .sort((a, b) => b.uploaded - a.uploaded).filter((o) => now - o.uploaded < 26 * HOUR);
  const seen = new Set();
  for (const r of runs) {
    const s = await (await bucket.get(r.key)).json();
    for (const [t, v] of Object.entries(s.tenants)) {
      if (seen.has(t)) continue;      // الأحدث يكفي: فشلٌ أُعيد ونجح ليس مشكلة
      seen.add(t);
      if (!v.ok) problems.push(`${t}: ${v.error}`);
    }
  }
  return { problems, lines };
}

export default {
  async scheduled(event, env) {
    let r;
    try {
      r = await check(env.BUCKET, event.scheduledTime, (env.IGNORE || "").split(",").filter(Boolean));
    } catch (e) {
      r = { problems: [`المراقب نفسه فشل: ${e.message}`], lines: [] };
    }
    const sunday = new Date(event.scheduledTime).getUTCDay() === 0;
    // رسالة أسبوعية ولو كله سليم: غيابها معناه أن المراقب نفسه متوقف.
    if (!r.problems.length && !sunday) return;
    await env.EMAIL.send({
      from: env.MAIL_FROM,
      to: env.MAIL_TO,
      subject: r.problems.length ? `⚠ مشكلة في النسخ الاحتياطي (${r.problems.length})` : "النسخ الاحتياطي سليم — ملخص الأسبوع",
      text: [...r.problems, "", "آخر نسخة:", ...r.lines].join("\n"),
    });
  },
};
