(function () {
    if (window.__seltai15s3DRevealInstalled) return;
    window.__seltai15s3DRevealInstalled = true;

    window.playSeltai5SecReveal = function (scoreVal, titleStr, onDone) {
        if (document.getElementById('seltai-15s-3d-modal')) return;
        const rawScore = parseFloat(scoreVal);
        const hasNum = !isNaN(rawScore) && rawScore >= 0;
        const isPte = rawScore > 9.5;
        const maxVal = isPte ? 90 : 9;
        const pct = hasNum ? Math.max(0.03, Math.min(1, rawScore / maxVal)) : 0.03;

        const wrap = document.createElement('div');
        wrap.id = 'seltai-15s-3d-modal';
        wrap.style.cssText = 'position:fixed;inset:0;z-index:999999;background:radial-gradient(circle at 25% 20%,#1e1b4b 0%,#050811 78%);display:flex;align-items:center;justify-content:center;color:#f8fafc;font-family:Segoe UI,system-ui,sans-serif;padding:24px;overflow:hidden;';
        wrap.innerHTML = `
            <div style="width:100%;max-width:560px;text-align:center;background:linear-gradient(155deg,rgba(15,23,42,0.96),rgba(30,27,75,0.94));border:1.5px solid rgba(56,189,248,0.52);border-radius:30px;padding:34px 28px;box-shadow:0 28px 80px rgba(0,0,0,0.75),0 0 40px rgba(56,189,248,0.28);">
                <div id="ovBadge" style="display:inline-block;padding:6px 18px;border-radius:999px;background:rgba(16,185,129,0.18);border:1px solid rgba(52,211,153,0.45);color:#6ee7b7;font-size:12px;font-weight:900;letter-spacing:1px;margin-bottom:10px;">✅ OFFICIAL AI SCORE VERIFIED</div>
                <h1 id="ovHeading" style="font-size:26px;font-weight:900;color:#fff;margin-bottom:6px;">${titleStr || 'Your Official AI Score'}</h1>
                <p id="ovSubStep" style="font-size:13.5px;color:#cbd5e1;margin-bottom:14px;">Calibrating official Band / Score descriptors...</p>
                <div id="ovScoreStage" style="margin:0 auto 8px;">
                    <div style="width:310px;max-width:100%;height:175px;margin:0 auto 4px;">
                        <svg viewBox="0 0 340 185" style="width:100%;height:170px;overflow:visible;">
                            <defs><linearGradient id="ovGrad15" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#f43f5e"/><stop offset="50%" stop-color="#f59e0b"/><stop offset="100%" stop-color="#10b981"/></linearGradient></defs>
                            <path d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="rgba(148,163,184,0.18)" stroke-width="20" stroke-linecap="round"/>
                            <path id="ovFill" d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="url(#ovGrad15)" stroke-width="20" stroke-linecap="round" stroke-dasharray="410" stroke-dashoffset="410" style="transition:stroke-dashoffset 1.6s cubic-bezier(0.34,1.45,0.64,1);"/>
                            <g id="ovNeedle" style="transform-origin:170px 168px;transform:rotate(-90deg);transition:transform 1.6s cubic-bezier(0.34,1.52,0.64,1);">
                                <polygon points="170,48 165,168 175,168" fill="#ffffff"/>
                                <circle cx="170" cy="168" r="12" fill="#38bdf8" stroke="#0f172a" stroke-width="3"/>
                            </g>
                        </svg>
                    </div>
                    <div id="ovScore" style="font-size:58px;font-weight:900;line-height:1;color:#38bdf8;">${hasNum ? (isPte ? Math.round(rawScore) : rawScore.toFixed(1)) : '0.0'}</div>
                    <div id="ovVerifiedStamp" style="display:inline-flex;align-items:center;gap:8px;margin-top:14px;opacity:1;">
                        <div style="width:26px;height:26px;border:2px solid #28a745;border-radius:50%;background:#fff;color:#28a745;font-size:13px;font-weight:900;display:inline-flex;align-items:center;justify-content:center;">✓</div>
                        <div style="font-size:13px;font-weight:800;color:#34d399;">Verified by SELTAI Examiner</div>
                    </div>
                </div>
                <div style="width:100%;max-width:380px;height:6px;border-radius:999px;background:rgba(255,255,255,0.1);margin:14px auto 8px;overflow:hidden;"><div id="ovBar" style="height:100%;width:0%;background:linear-gradient(90deg,#38bdf8,#34d399,#818cf8);"></div></div>
                <div id="ovTimer" style="font-size:12px;color:#94a3b8;font-weight:700;">Opening detailed report...</div>
            </div>`;
        document.body.appendChild(wrap);

        setTimeout(() => {
            const fill = document.getElementById('ovFill');
            const needle = document.getElementById('ovNeedle');
            if (fill) fill.style.strokeDashoffset = String(410 * (1 - pct));
            if (needle) needle.style.transform = `rotate(${-90 + 180 * pct}deg)`;
            if (hasNum) {
                const t0 = performance.now(), dur = 1600;
                (function tick(now) {
                    const p = Math.min(1, (now - t0) / dur);
                    const cur = rawScore * (1 - Math.pow(1 - p, 3));
                    const scEl = document.getElementById('ovScore');
                    if (scEl) scEl.textContent = isPte ? Math.round(cur) : cur.toFixed(1);
                    if (p < 1) requestAnimationFrame(tick);
                    else if (scEl) scEl.textContent = isPte ? Math.round(rawScore) : rawScore.toFixed(1);
                })(t0);
            }
        }, 80);

        const start = performance.now(), total = 3400;
        const iv = setInterval(() => {
            const el = performance.now() - start;
            const bar = document.getElementById('ovBar');
            if (bar) bar.style.width = Math.min(100, (el / total) * 100).toFixed(1) + '%';
            if (el >= total) {
                clearInterval(iv);
                wrap.remove();
                if (typeof onDone === 'function') onDone();
            }
        }, 60);
    };

    function extractAnyScore(obj, depth = 0) {
        if (!obj || typeof obj !== 'object' || depth > 4) return null;
        for (const k of ['user_overall_band', 'band_score', 'overall_band', 'overall_score', 'overall', 'score', 'band', 'total_score']) {
            if (obj[k] !== undefined && obj[k] !== null && !isNaN(parseFloat(obj[k]))) {
                return parseFloat(obj[k]);
            }
        }
        for (const v of Object.values(obj)) {
            if (v && typeof v === 'object') {
                const found = extractAnyScore(v, depth + 1);
                if (found !== null) return found;
            }
        }
        return null;
    }

    const origFetch = window.fetch.bind(window);
    window.fetch = async function (input, init) {
        const res = await origFetch(input, init);
        try {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            const method = (init && init.method || 'GET').toUpperCase();
            if (method === 'POST' && /(submit|grade|evaluate|finish|complete)/i.test(url) && !/heartbeat|autosave|save-progress/i.test(url) && res.ok) {
                const clone = res.clone();
                const data = await clone.json().catch(() => null);
                if (data && (data.success !== false)) {
                    const _ov = document.getElementById('sp-writing-submitting-overlay');
                    if (_ov) { _ov.classList.remove('active'); _ov.remove(); }
                    const sc = extractAnyScore(data);
                    await new Promise((resolve) => window.playSeltai5SecReveal(sc !== null ? sc : 0, 'Your Official AI Score', resolve));
                }
            }
        } catch (e) {}
        return res;
    };
})();
