(function() {
  if (window.__seltaSmartRefreshInit) return;
  window.__seltaSmartRefreshInit = true;

  var INTERVAL_MS = parseInt(document.documentElement.getAttribute('data-smart-refresh') || '15000', 10);
  if (!INTERVAL_MS || INTERVAL_MS < 5000) INTERVAL_MS = 15000;

  var lastSignature = null;
  var busy = false;

  function isUserBusy() {
    if (document.hidden || document.getElementById("inst-live-chat-card")) return true;
    var ae = document.activeElement;
    if (ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA' || ae.tagName === 'SELECT' || ae.isContentEditable)) {
      return true;
    }
    var fileInputs = document.querySelectorAll('input[type="file"]');
    for (var i = 0; i < fileInputs.length; i++) {
      if (fileInputs[i].files && fileInputs[i].files.length > 0) return true;
    }
    var modals = document.querySelectorAll('[id*="Modal"], .modal.show, .modal.open');
    for (var j = 0; j < modals.length; j++) {
      var st = window.getComputedStyle(modals[j]);
      if (st.display !== 'none' && st.visibility !== 'hidden') return true;
    }
    return false;
  }

  function extractSignature(htmlText) {
    try {
      var doc = new DOMParser().parseFromString(htmlText, 'text/html');
      doc.querySelectorAll('script, style, input[name="_csrf_token"], meta').forEach(function(el) { el.remove(); });
      var main = doc.querySelector('main, .container, .c, body');
      return (main ? main.textContent : doc.body.textContent).replace(/\s+/g, ' ').trim();
    } catch (e) {
      return htmlText.length + ':' + htmlText.slice(0, 500);
    }
  }

  function checkForUpdates() {
    if (busy || isUserBusy()) return;
    busy = true;
    fetch(window.location.href, {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { 'X-Requested-With': 'SmartRefresh' }
    }).then(function(res) {
      if (!res.ok || res.redirected) return null;
      return res.text();
    }).then(function(html) {
      if (!html) return;
      var sig = extractSignature(html);
      if (lastSignature === null) {
        lastSignature = sig;
      } else if (sig && sig !== lastSignature && !isUserBusy()) {
        window.location.reload();
      }
    }).catch(function() {}).finally(function() {
      busy = false;
    });
  }

  window.addEventListener('load', function() {
    lastSignature = extractSignature(document.documentElement.outerHTML);
    setInterval(checkForUpdates, INTERVAL_MS);
  });
})();
