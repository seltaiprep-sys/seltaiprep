(function () {
  if (window.__seltHapticsLoaded) return;
  window.__seltHapticsLoaded = true;
  document.addEventListener('pointerdown', function (e) {
    var el = e.target && e.target.closest ? e.target.closest('button, .btn, [role="button"]') : null;
    if (!el || el.disabled) return;
    if (navigator.vibrate) { try { navigator.vibrate(10); } catch (_) {} }
  }, { passive: true });
})();
