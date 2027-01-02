
(function() {

    function forceRenderTask1Chart() {
        const sec = document.getElementById('chart-section');
        const t1 = window.task1Data || {};
        if (!sec) return;
        const rawImg = t1.chart_base64 || t1.chart_image_url || t1.chart_url || t1.image_url ||
                       (t1.chart_data && (t1.chart_data.chart_base64 || t1.chart_data.image_url)) || '';
        const cData = t1.chart_data || (t1.type ? t1 : {});
        if (typeof window.renderChart === 'function') {
            window.renderChart(rawImg, cData);
            if (sec.querySelector('img, svg, table, canvas')) return;
        }
        if (rawImg && rawImg.length > 50) {
            const src = (rawImg.startsWith('data:image') || rawImg.startsWith('http') || rawImg.startsWith('/'))
                        ? rawImg : ('data:image/png;base64,' + rawImg);
            sec.innerHTML = '<img src="' + src + '" alt="Task 1 Chart" style="max-width:100%;height:auto;border-radius:12px;box-shadow:0 16px 40px rgba(0,0,0,0.45);">';
            return;
        }
        if (cData && Array.isArray(cData.headers) && Array.isArray(cData.rows)) {
            let h = '<div style="width:100%;overflow-x:auto;"><h4 style="color:#7dd3fc;margin:0 0 10px;">' + (cData.title || 'Data Table') + '</h4><table style="width:100%;border-collapse:collapse;color:#f8fafc;font-size:13.5px;"><thead><tr style="background:rgba(56,189,248,0.2);">';
            cData.headers.forEach(col => { h += '<th style="padding:9px;border:1px solid rgba(148,163,184,0.35);text-align:left;">' + col + '</th>'; });
            h += '</tr></thead><tbody>';
            cData.rows.forEach(row => {
                h += '<tr>';
                (Array.isArray(row) ? row : Object.values(row)).forEach(cell => {
                    h += '<td style="padding:8px;border:1px solid rgba(148,163,184,0.25);">' + cell + '</td>';
                });
                h += '</tr>';
            });
            h += '</tbody></table></div>';
            sec.innerHTML = h;
            return;
        }
        if (cData && Array.isArray(cData.stages || cData.steps)) {
            const steps = cData.stages || cData.steps;
            let h = '<div style="width:100%;display:grid;gap:10px;text-align:left;">';
            steps.forEach((st, idx) => {
                const lbl = typeof st === 'string' ? st : (st.label || st.title || st.name || ('Stage ' + (idx + 1)));
                const desc = typeof st === 'object' ? (st.description || st.detail || '') : '';
                h += '<div style="padding:11px 14px;border-radius:12px;background:rgba(30,41,59,0.9);border-left:4px solid #38bdf8;color:#f8fafc;"><strong>Step ' + (idx + 1) + ':</strong> ' + lbl + (desc ? '<div style="font-size:12.5px;color:#cbd5e1;margin-top:3px;">' + desc + '</div>' : '') + '</div>';
            });
            h += '</div>';
            sec.innerHTML = h;
        }
    }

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
            forceRenderTask1Chart(); if (false && typeof renderChart === 'function') {
                renderChart(window.task1Data.chart_base64 || window.task1Data.chart_image_url || '', window.task1Data.chart_data || {});
            }
        }
        if (typeof showPage === 'function') showPage(1);
        if (typeof startTimer === 'function') startTimer();
    }, true);
})();
