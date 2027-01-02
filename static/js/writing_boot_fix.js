
(function() {
    if ('serviceWorker' in navigator) {
        navigator.serviceWorker.getRegistrations().then(function(regs) {
            regs.forEach(function(r) { r.unregister(); });
        }).catch(function(){});
    }
    if ('caches' in window) {
        caches.keys().then(function(keys) {
            keys.forEach(function(k) { caches.delete(k); });
        }).catch(function(){});
    }

    let sec = 0;
    const iv = setInterval(function() {
        const rs = document.getElementById('ready-screen');
        const ts = document.getElementById('test-screen');
        if ((rs && rs.style.display === 'block') || (ts && ts.style.display === 'block')) {
            clearInterval(iv);
            return;
        }
        sec++;
        const el = document.getElementById('prep-elapsed');
        if (el && el.textContent.trim() === 'Elapsed: 0s') {
            el.textContent = 'Elapsed: ' + sec + 's';
        }
    }, 1000);

    // Fallback direct loader if main script has not moved past preparing-screen after 2.5s
    setTimeout(async function() {
        const rs = document.getElementById('ready-screen');
        const ts = document.getElementById('test-screen');
        if ((rs && rs.style.display === 'block') || (ts && ts.style.display === 'block')) return;
        if (window.__writingStartedFetch) return;
        window.__writingStartedFetch = true;
        try {
            const qp = new URLSearchParams(window.location.search);
            const url = '/writing/start?difficulty=easy&from_full_test=' + (qp.get('full_test') === 'true') +
                        '&retake=' + (qp.get('retake') === 'true') +
                        '&force_new=' + (qp.get('new') === 'true');
            const r = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
            const d = await r.json();
            if (d && (d.task1 || (d.test_data && d.test_data.task1))) {
                window.task1Data = d.task1 || d.test_data.task1;
                window.task2Data = d.task2 || d.test_data.task2;
                window.currentTestId = d.test_id || null;
                window.resumeSessionId = d.session_id || null;
                if (typeof renderReadyScreen === 'function') {
                    renderReadyScreen(d.resumed === true, '', '', d.retake === true);
                } else {
                    const ps = document.getElementById('preparing-screen');
                    if (ps) ps.style.setProperty('display', 'none', 'important');
                    if (rs) rs.style.setProperty('display', 'block', 'important');
                    const t1El = document.getElementById('ready-task1-text');
                    const t2El = document.getElementById('ready-task2-text');
                    if (t1El) t1El.textContent = (window.task1Data.prompt || '').slice(0, 240);
                    if (t2El) t2El.textContent = (window.task2Data.prompt || '').slice(0, 240);
                }
            }
        } catch (err) {
            const pm = document.getElementById('prep-message');
            if (pm) pm.textContent = '⚠️ Error loading test: ' + err.message;
        }
    }, 2500);

    // Direct CSP-safe handler for "Start Writing Test" button
    document.addEventListener('click', function(e) {
        const btn = e.target.closest('#btn-start-writing, .btn-start-test');
        if (!btn) return;
        e.preventDefault();
        if (typeof window.startWritingTest === 'function') {
            window.startWritingTest();
            return;
        }
        const rs = document.getElementById('ready-screen');
        const ts = document.getElementById('test-screen');
        const ps = document.getElementById('preparing-screen');
        if (ps) ps.style.setProperty('display', 'none', 'important');
        if (rs) rs.style.setProperty('display', 'none', 'important');
        if (ts) ts.style.setProperty('display', 'block', 'important');
        if (typeof renderTestData === 'function') {
            renderTestData();
        } else if (window.task1Data) {
            const p1 = document.getElementById('task1-prompt-text');
            const p2 = document.getElementById('task2-prompt-text');
            if (p1) p1.textContent = window.task1Data.prompt || '';
            if (p2 && window.task2Data) p2.textContent = window.task2Data.prompt || '';
            if (typeof renderChart === 'function') {
                renderChart(window.task1Data.chart_base64 || window.task1Data.chart_image_url || '', window.task1Data.chart_data || {});
            }
        }
        if (typeof showPage === 'function') showPage(1);
        if (typeof startTimer === 'function') startTimer();
    }, true);
})();
