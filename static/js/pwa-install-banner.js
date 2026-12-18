(function () {
  try {
    var p = window.location.pathname || '/';
    // Never show on Student Portal, UKVI B2B tests/portals, or Admin pages
    if (p.indexOf('/ukvi/track') === 0 || p.indexOf('/ukvi/b2b') === 0 || p.indexOf('/ukvi/test') === 0 || p.indexOf('/admin') === 0) {
      return;
    }
    var isAndroid = /Android/i.test(navigator.userAgent || '');
    var isStandalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
    if (!isAndroid || isStandalone) return;
    if (sessionStorage.getItem('sp_pwa_dismissed') === '1') return;

    var deferredPrompt = null;
    window.addEventListener('beforeinstallprompt', function (e) {
      e.preventDefault();
      deferredPrompt = e;
      showInstallPopup();
    });

    function showInstallPopup() {
      if (document.getElementById('sp-android-install-bar')) return;
      var bar = document.createElement('div');
      bar.id = 'sp-android-install-bar';
      bar.style.cssText = 'position:fixed;bottom:14px;left:12px;right:12px;z-index:9999;background:linear-gradient(135deg,#0f172a,#1e293b);color:#fff;border:1px solid rgba(129,140,248,0.45);border-radius:14px;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:10px;box-shadow:0 10px 30px rgba(0,0,0,0.45);font-family:system-ui,-apple-system,sans-serif;';
      bar.innerHTML =
        '<div style="display:flex;align-items:center;gap:10px;min-width:0;">' +
          '<img src="/static/icon-192.png" alt="SeltaPrep" style="width:38px;height:38px;border-radius:9px;flex-shrink:0;">' +
          '<div style="min-width:0;">' +
            '<div style="font-size:13.5px;font-weight:700;color:#f8fafc;">Install SeltaPrep App</div>' +
            '<div style="font-size:11.5px;color:#cbd5e1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">IELTS &amp; PTE AI Prep on your home screen</div>' +
          '</div>' +
        '</div>' +
        '<div style="display:flex;align-items:center;gap:6px;flex-shrink:0;">' +
          '<button id="sp-pwa-install-btn" style="background:#6366f1;color:#fff;border:none;border-radius:8px;padding:7px 12px;font-size:12.5px;font-weight:700;cursor:pointer;">Install</button>' +
          '<button id="sp-pwa-close-btn" style="background:transparent;color:#94a3b8;border:none;font-size:18px;line-height:1;padding:4px 6px;cursor:pointer;">&times;</button>' +
        '</div>';
      document.body.appendChild(bar);

      document.getElementById('sp-pwa-install-btn').onclick = async function () {
        if (!deferredPrompt) return;
        deferredPrompt.prompt();
        await deferredPrompt.userChoice;
        deferredPrompt = null;
        bar.remove();
      };
      document.getElementById('sp-pwa-close-btn').onclick = function () {
        sessionStorage.setItem('sp_pwa_dismissed', '1');
        bar.remove();
      };
    }
  } catch (err) {}
})();
