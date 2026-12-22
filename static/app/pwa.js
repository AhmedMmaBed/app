// تسجيل عامل خدمة لوحة الإدارة وزر «تثبيت التطبيق» (templates/_partials/pwa_head.html).
(function () {
  'use strict';

  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function (err) {
        console.warn('Admin PWA: service worker not registered', err);
      });
    });
  }

  // صفحة الدخول = لا جلسة: تُمسح صفحات البوابة المحفوظة للفتح بلا شبكة
  // (فيها بيانات آخر موظف دخل). على موبايل مشترك كان من يمسكه بعد
  // تسجيل الخروج يفتح البوابة بلا شبكة فيرى صفحة غيره.
  if (window.PWA_SIGNED_OUT && 'caches' in window) {
    caches.keys().then(function (keys) {
      keys.filter(function (k) { return k.indexOf('portal-cache') === 0; }).forEach(function (k) {
        caches.open(k).then(function (c) {
          ['/portal/dashboard', '/portal/trip'].forEach(function (u) { c.delete(u); });
        });
      });
    }).catch(function () {});
  }

  var standalone = window.matchMedia('(display-mode: standalone)').matches ||
    window.navigator.standalone === true;
  if (standalone) {
    document.documentElement.classList.add('pwa-standalone');
    return; // مثبَّت فعلًا: لا زر.
  }

  var deferred = null;
  var ua = navigator.userAgent || '';
  // iPadOS يقدّم نفسه كـ Mac، فيُعرف بشاشة اللمس.
  var isIOS = /iPad|iPhone|iPod/.test(ua) || (ua.indexOf('Macintosh') > -1 && navigator.maxTouchPoints > 1);

  function buttons() { return document.querySelectorAll('[data-pwa-install]'); }
  function show(on) {
    buttons().forEach(function (b) { b.classList.toggle('d-none', !on); });
  }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); // نعرض زرّنا بدل شريط المتصفح.
    deferred = e;
    show(true);
  });

  window.addEventListener('appinstalled', function () {
    deferred = null;
    show(false);
  });

  function iosHint() {
    var t = window.PWA_I18N || {};
    if (window.Swal) {
      window.Swal.fire({ icon: 'info', title: t.iosTitle, text: t.iosSteps, confirmButtonText: t.ok });
    } else {
      window.alert((t.iosTitle ? t.iosTitle + '\n\n' : '') + (t.iosSteps || ''));
    }
  }

  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-pwa-install]');
    if (!btn) return;
    e.preventDefault();
    if (deferred) {
      deferred.prompt();
      deferred.userChoice.finally(function () { deferred = null; show(false); });
    } else if (isIOS) {
      iosHint();
    }
  });

  // Safari على iOS لا يرسل beforeinstallprompt: الزر يشرح الخطوات يدويًا.
  document.addEventListener('DOMContentLoaded', function () {
    if (isIOS) show(true);
  });
})();
