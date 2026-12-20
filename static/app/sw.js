// عامل خدمة لوحة الإدارة — يُخدم من /sw.js (routes/pwa_routes.py)، ونطاقه «/».
//
// ما يُحفظ على الجهاز: ملفات الواجهة الثابتة (/static/) وصفحة «لا يوجد اتصال» فقط.
// صفحات النظام نفسها لا تُحفظ أبدًا: فيها رواتب وبيانات موظفين، والجهاز قد يكون
// مشتركًا، والنسخة المحفوظة تبقى بعد تسجيل الخروج. فالصفحة تأتي من الخادم دائمًا،
// وإن غاب الخادم تظهر صفحة «لا يوجد اتصال» بدل خطأ المتصفح.
//
// الملفات محلية لا من شبكات التوزيع: البرنامج يعمل في شبكة الشركة وقد لا يصل الإنترنت.
//
// غيّر رقم الإصدار متى تغيّرت قائمة PRECACHE أو منطق هذا الملف.
const VERSION = 'admin-v1';
const STATIC_CACHE = `${VERSION}-static`;
const OFFLINE_URL = '/offline';

const PRECACHE = [
  OFFLINE_URL,
  '/static/app/icon-192.png',
  '/static/app/icon-512.png',
  '/static/vendor/fonts/fonts.css',
  '/static/vendor/bootstrap/bootstrap.rtl.min.css',
  '/static/vendor/bootstrap/bootstrap.min.css',
  '/static/vendor/fontawesome/css/all.min.css',
  '/static/css/madar-shell.css',
  '/static/css/madar-ui.css',
  '/static/css/smart_table.css',
];

// مسارات لا يلمسها هذا العامل إطلاقًا:
// /portal/  — للبوابة عاملها الخاص (/portal/sw.js).
// /iclock/  — بروتوكول أجهزة البصمة (الأجهزة لا تشغّل عاملًا، والاستثناء للاحتياط).
// /api/     — بيانات حيّة.
const BYPASS = [/^\/portal(\/|$)/, /^\/iclock(\/|$)/, /\/api\//];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(STATIC_CACHE);
    // ملف واحد ناقص لا يُفشل التثبيت كله.
    await Promise.all(PRECACHE.map(url =>
      cache.add(new Request(url, { cache: 'reload' })).catch(() => null)));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    // يحذف نسخ هذا العامل القديمة فقط، لا ذاكرة البوابة (portal-cache-*).
    await Promise.all(keys
      .filter(k => k.startsWith('admin-') && !k.startsWith(VERSION))
      .map(k => caches.delete(k)));
    if (self.registration.navigationPreload) {
      await self.registration.navigationPreload.enable();
    }
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (BYPASS.some(re => re.test(url.pathname))) return;

  if (req.mode === 'navigate') {
    event.respondWith(networkOrOffline(event));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(staleWhileRevalidate(event, req));
  }
  // غير ذلك: المتصفح كالمعتاد.
});

async function networkOrOffline(event) {
  try {
    const preloaded = await event.preloadResponse;
    if (preloaded) return preloaded;
    return await fetch(event.request);
  } catch (err) {
    const cache = await caches.open(STATIC_CACHE);
    const offline = await cache.match(OFFLINE_URL);
    return offline || Response.error();
  }
}

async function staleWhileRevalidate(event, req) {
  const cache = await caches.open(STATIC_CACHE);
  const cached = await cache.match(req);
  const update = fetch(req).then(resp => {
    if (resp && resp.ok && resp.type === 'basic') cache.put(req, resp.clone());
    return resp;
  }).catch(() => null);
  if (cached) {
    event.waitUntil(update);
    return cached;
  }
  return (await update) || Response.error();
}
