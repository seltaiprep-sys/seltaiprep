(function () {
    if (window.__seltaiFetchRevealInstalled) return;
    window.__seltaiFetchRevealInstalled = true;

    window.playSeltai5SecReveal = function (scoreVal, titleStr, onDone) {
        if (document.getElementById('seltai-5s-reveal-modal')) return;
        const rawScore = parseFloat(scoreVal);
        const hasNum = !isNaN(rawScore) && rawScore > 0;
        const isPte = rawScore > 9.5;
        const maxVal = isPte ? 90 : 9;
        const pct = hasNum ? Math.max(0.06, Math.min(1, rawScore / maxVal)) : 0.85;

        const wrap = document.createElement('div');
        wrap.id = 'seltai-5s-reveal-modal';
        wrap.style.cssText = 'position:fixed;inset:0;z-index:999999;background:radial-gradient(circle at 25% 20%,#1e1b4b 0%,#060913 75%);display:flex;align-items:center;justify-content:center;color:#f8fafc;font-family:Segoe UI,system-ui,sans-serif;padding:24px;';
        wrap.innerHTML = `
            <div style="width:100%;max-width:640px;text-align:center;background:linear-gradient(155deg,rgba(15,23,42,0.96),rgba(30,27,75,0.92));border:1.5px solid rgba(56,189,248,0.48);border-radius:30px;padding:42px 32px;box-shadow:0 36px 95px rgba(0,0,0,0.8);">
                <div style="display:inline-block;padding:6px 16px;border-radius:999px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);color:#7dd3fc;font-size:12px;font-weight:900;letter-spacing:0.9px;margin-bottom:14px;">⚡ AI SCORING COMPLETE</div>
                <h1 style="font-size:30px;font-weight:900;color:#fff;margin-bottom:16px;">${titleStr || 'Your Official AI Score'}</h1>
                <div style="width:320px;max-width:100%;height:185px;margin:0 auto 8px;">
                    <svg viewBox="0 0 340 185" style="width:100%;height:180px;overflow:visible;">
                        <defs><linearGradient id="ovGrad" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#f43f5e"/><stop offset="50%" stop-color="#f59e0b"/><stop offset="100%" stop-color="#10b981"/></linearGradient></defs>
                        <path d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="rgba(148,163,184,0.18)" stroke-width="20" stroke-linecap="round"/>
                        <path id="ovFill" d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="url(#ovGrad)" stroke-width="20" stroke-linecap="round" stroke-dasharray="410" stroke-dashoffset="410" style="transition:stroke-dashoffset 2s cubic-bezier(0.34,1.45,0.64,1);"/>
                        <g id="ovNeedle" style="transform-origin:170px 168px;transform:rotate(-90deg);transition:transform 2s cubic-bezier(0.34,1.52,0.64,1);">
                            <polygon points="170,48 165,168 175,168" fill="#ffffff"/>
                            <circle cx="170" cy="168" r="12" fill="#38bdf8" stroke="#0f172a" stroke-width="3"/>
                        </g>
                    </svg>
                </div>
                <div id="ovScore" style="font-size:62px;font-weight:900;line-height:1;background:linear-gradient(90deg,#38bdf8,#34d399,#a78bfa);-webkit-background-clip:text;-webkit-text-fill-color:transparent;margin-bottom:8px;">${hasNum ? '0.0' : 'DONE'}</div>
                <div style="width:100%;max-width:340px;height:6px;border-radius:999px;background:rgba(255,255,255,0.1);margin:14px auto 8px;overflow:hidden;"><div id="ovBar" style="height:100%;width:0%;background:linear-gradient(90deg,#38bdf8,#34d399);"></div></div>
                <div id="ovTimer" style="font-size:12.5px;color:#94a3b8;font-weight:700;">Returning to your detailed result in 5s...</div>
            </div>`;
        document.body.appendChild(wrap);

        setTimeout(() => {
            document.getElementById('ovFill').style.strokeDashoffset = String(410 * (1 - pct));
            document.getElementById('ovNeedle').style.transform = `rotate(${-90 + 180 * pct}deg)`;
            if (hasNum) {
                const t0 = performance.now(), dur = 1900;
                (function tick(now) {
                    const p = Math.min(1, (now - t0) / dur);
                    const cur = rawScore * (1 - Math.pow(1 - p, 3));
                    document.getElementById('ovScore').textContent = isPte ? Math.round(cur) : cur.toFixed(1);
                    if (p < 1) requestAnimationFrame(tick);
                    else document.getElementById('ovScore').textContent = isPte ? Math.round(rawScore) : rawScore.toFixed(1);
                })(t0);
            }
        }, 200);

        const start = performance.now(), total = 5000;
        const iv = setInterval(() => {
            const el = performance.now() - start;
            document.getElementById('ovBar').style.width = Math.min(100, (el / total) * 100).toFixed(1) + '%';
            const rem = Math.max(0, Math.ceil((total - el) / 1000));
            document.getElementById('ovTimer').textContent = rem > 0 ? `Returning to your detailed result in ${rem}s...` : 'Opening detailed report...';
            if (el >= total) {
                clearInterval(iv);
                wrap.remove();
                if (typeof onDone === 'function') onDone();
            }
        }, 80);
    };

    // Intercept fetch() responses from any test submission endpoint
    const origFetch = window.fetch.bind(window);
    window.fetch = async function (input, init) {
        const res = await origFetch(input, init);
        try {
            const url = typeof input === 'string' ? input : (input && input.url) || '';
            const method = (init && init.method || 'GET').toUpperCase();
            if (method === 'POST' && /(submit|grade|evaluate|finish|complete)/i.test(url) && res.ok) {
                const clone = res.clone();
                const data = await clone.json().catch(() => null);
                if (data && (data.band_score !== undefined || data.overall_score !== undefined || data.score !== undefined)) {
                    const sc = data.band_score ?? data.overall_score ?? data.score;
                    await new Promise((resolve) => window.playSeltai5SecReveal(sc, 'Your Official AI Score', resolve));
                }
            }
        } catch (e) {}
        return res;
    };
})();
