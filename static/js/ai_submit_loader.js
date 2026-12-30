(function () {
    if (window.__seltaiRevealHookInstalled) return;
    window.__seltaiRevealHookInstalled = true;

    window.showSeltaiCheckingOverlay = function (targetUrl, scoreVal, titleStr) {
        if (!targetUrl) return;
        if (targetUrl.includes('/score-reveal')) {
            window.location.href = targetUrl;
            return;
        }
        const qs = new URLSearchParams();
        qs.set('next', targetUrl);
        if (scoreVal !== undefined && scoreVal !== null && scoreVal !== '') qs.set('score', String(scoreVal));
        if (titleStr) qs.set('title', String(titleStr));
        window.location.href = '/score-reveal?' + qs.toString();
    };

    // Automatically route any post-grading redirect to /score-reveal first
    const origAssign = window.location.assign.bind(window.location);
    window.location.assign = function (url) {
        if (typeof url === 'string' && /\/(results?|pte\/result|ukvi\/result)/i.test(url) && !url.includes('/score-reveal')) {
            window.showSeltaiCheckingOverlay(url);
            return;
        }
        origAssign(url);
    };
})();
