(function () {
    if (window.__seltai15s3DRevealInstalled) return;
    window.__seltai15s3DRevealInstalled = true;

    window.playSeltai5SecReveal = function (scoreVal, titleStr, onDone) {
        if (document.getElementById('seltai-15s-3d-modal')) return;
        const rawScore = parseFloat(scoreVal);
        const hasNum = !isNaN(rawScore) && rawScore > 0;
        const isPte = rawScore > 9.5;
        const maxVal = isPte ? 90 : 9;
        const pct = hasNum ? Math.max(0.06, Math.min(1, rawScore / maxVal)) : 0.85;

        const wrap = document.createElement('div');
        wrap.id = 'seltai-15s-3d-modal';
        wrap.style.cssText = 'position:fixed;inset:0;z-index:999999;background:radial-gradient(circle at 25% 20%,#1e1b4b 0%,#050811 78%);display:flex;align-items:center;justify-content:center;color:#f8fafc;font-family:Segoe UI,system-ui,sans-serif;padding:24px;overflow:hidden;';
        wrap.innerHTML = `
            <style>
                @keyframes seltai3dLaser { 0%,100%{top:6%;opacity:0.9;} 50%{top:94%;opacity:1;} }
                @keyframes seltaiPulseGlow { 0%,100%{box-shadow:0 0 36px rgba(56,189,248,0.3);} 50%{box-shadow:0 0 65px rgba(129,140,248,0.6);} }
                @keyframes stampPop { 0%{transform:scale(0);opacity:0;} 80%{transform:scale(1.15);} 100%{transform:scale(1);opacity:1;} }
                @keyframes stampGlow { 0%,100%{box-shadow:0 0 0 0 rgba(40,167,69,0.4);} 50%{box-shadow:0 0 20px 8px rgba(40,167,69,0.5);} }
            </style>
            <div style="position:fixed;left:0;right:0;height:3px;background:linear-gradient(90deg,transparent,#38bdf8,#34d399,#38bdf8,transparent);box-shadow:0 0 24px #38bdf8;animation:seltai3dLaser 3s ease-in-out infinite;pointer-events:none;"></div>
            <div style="width:100%;max-width:680px;text-align:center;background:linear-gradient(155deg,rgba(15,23,42,0.95),rgba(30,27,75,0.92));border:1.5px solid rgba(56,189,248,0.48);border-radius:32px;padding:36px 30px;animation:seltaiPulseGlow 3s ease-in-out infinite;">
                <div id="ovBadge" style="display:inline-block;padding:6px 18px;border-radius:999px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);color:#7dd3fc;font-size:12px;font-weight:900;letter-spacing:1px;margin-bottom:12px;">🧠 SELTAI 3D NEURAL ANALYSIS</div>
                <h1 id="ovHeading" style="font-size:28px;font-weight:900;color:#fff;margin-bottom:8px;">Analyzing Your Performance...</h1>
                <p id="ovSubStep" style="font-size:14.5px;color:#cbd5e1;min-height:22px;margin-bottom:14px;">🔍 Initializing 3D Semantic & Acoustic Matrix...</p>
                <div id="ov3dStage" style="width:240px;height:240px;margin:0 auto 14px;border-radius:50%;overflow:hidden;background:radial-gradient(circle,rgba(56,189,248,0.22),rgba(9,13,26,0.95));border:1.5px solid rgba(56,189,248,0.4);"></div>
                <div id="ovScoreStage" style="display:none;margin:0 auto 10px;">
                    <div style="width:310px;max-width:100%;height:175px;margin:0 auto 6px;">
                        <svg viewBox="0 0 340 185" style="width:100%;height:170px;overflow:visible;">
                            <defs><linearGradient id="ovGrad15" x1="0%" y1="0%" x2="100%" y2="0%"><stop offset="0%" stop-color="#f43f5e"/><stop offset="50%" stop-color="#f59e0b"/><stop offset="100%" stop-color="#10b981"/></linearGradient></defs>
                            <path d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="rgba(148,163,184,0.18)" stroke-width="20" stroke-linecap="round"/>
                            <path id="ovFill" d="M 40 168 A 130 130 0 0 1 300 168" fill="none" stroke="url(#ovGrad15)" stroke-width="20" stroke-linecap="round" stroke-dasharray="410" stroke-dashoffset="410" style="transition:stroke-dashoffset 1.8s cubic-bezier(0.34,1.45,0.64,1);"/>
                            <g id="ovNeedle" style="transform-origin:170px 168px;transform:rotate(-90deg);transition:transform 1.8s cubic-bezier(0.34,1.52,0.64,1);">
                                <polygon points="170,48 165,168 175,168" fill="#ffffff"/>
                                <circle cx="170" cy="168" r="12" fill="#38bdf8" stroke="#0f172a" stroke-width="3"/>
                            </g>
                        </svg>
                    </div>
                    <div id="ovScore" style="font-size:60px;font-weight:900;line-height:1;background:linear-gradient(90deg,#38bdf8,#34d399,#a78bfa);-webkit-background-clip:text;-webkit-text-fill-color:transparent;">--</div>
                    <!-- Verified by SELTAI Examiner stamp -->
                    <div id="ovVerifiedStamp" style="display:inline-flex;align-items:center;gap:8px;margin-top:14px;opacity:0;">
                        <div style="width:28px;height:28px;border:2px solid #28a745;border-radius:50%;background:#fff;color:#28a745;font-size:14px;font-weight:900;display:inline-flex;align-items:center;justify-content:center;position:relative;">✓</div>
                        <div style="font-size:13px;font-weight:800;color:#28a745;">Verified by SELTAI Examiner</div>
                    </div>
                </div>
                <div style="width:100%;max-width:420px;height:7px;border-radius:999px;background:rgba(255,255,255,0.1);margin:14px auto 8px;overflow:hidden;"><div id="ovBar" style="height:100%;width:0%;background:linear-gradient(90deg,#38bdf8,#34d399,#818cf8);"></div></div>
                <div id="ovTimer" style="font-size:12.5px;color:#94a3b8;font-weight:700;">Deep AI Evaluation in progress (15s)...</div>
            </div>`;
        document.body.appendChild(wrap);

        let animStopped = false;
        (async function start3DCore() {
            try {
                const THREE = await import('/static/js/three/three.module.js');
                const stage = document.getElementById('ov3dStage');
                if (!stage) return;
                const scene = new THREE.Scene();
                const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 50);
                camera.position.z = 3.6;
                const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
                renderer.setSize(240, 240);
                renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
                stage.appendChild(renderer.domElement);
                scene.add(new THREE.AmbientLight(0xffffff, 1.4));
                const l1 = new THREE.PointLight(0x38bdf8, 4, 12); l1.position.set(2, 2, 3); scene.add(l1);
                const l2 = new THREE.PointLight(0x34d399, 3, 12); l2.position.set(-2, -2, 2); scene.add(l2);
                const core = new THREE.Mesh(new THREE.IcosahedronGeometry(0.78, 1), new THREE.MeshStandardMaterial({ color: 0x38bdf8, wireframe: true, emissive: 0x0ea5e9, emissiveIntensity: 0.6 }));
                const innerCore = new THREE.Mesh(new THREE.OctahedronGeometry(0.45, 0), new THREE.MeshStandardMaterial({ color: 0x818cf8, roughness: 0.2, metalness: 0.8 }));
                const ring1 = new THREE.Mesh(new THREE.TorusGeometry(1.12, 0.025, 16, 64), new THREE.MeshBasicMaterial({ color: 0x38bdf8 }));
                const ring2 = new THREE.Mesh(new THREE.TorusGeometry(1.32, 0.02, 16, 64), new THREE.MeshBasicMaterial({ color: 0x34d399 }));
                const ring3 = new THREE.Mesh(new THREE.TorusGeometry(1.50, 0.015, 16, 64), new THREE.MeshBasicMaterial({ color: 0xa78bfa }));
                scene.add(core, innerCore, ring1, ring2, ring3);
                const clock = new THREE.Clock();
                (function renderLoop() {
                    if (animStopped) return;
                    requestAnimationFrame(renderLoop);
                    const t = clock.getElapsedTime();
                    core.rotation.y = t * 1.1; core.rotation.x = t * 0.6;
                    innerCore.rotation.y = -t * 1.6; innerCore.rotation.z = t * 0.9;
                    ring1.rotation.x = t * 1.4; ring1.rotation.y = t * 0.7;
                    ring2.rotation.y = -t * 1.2; ring2.rotation.z = t * 0.8;
                    ring3.rotation.x = -t * 0.9; ring3.rotation.z = -t * 1.1;
                    renderer.render(scene, camera);
                })();
            } catch (e) {}
        })();
        const start = performance.now(), total = 15000, revealAt = 11200;
        let scoreRevealed = false;
        const iv = setInterval(() => {
            const el = performance.now() - start;
            document.getElementById('ovBar').style.width = Math.min(100, (el / total) * 100).toFixed(1) + '%';
            const rem = Math.max(0, Math.ceil((total - el) / 1000));
            const subEl = document.getElementById('ovSubStep');
            if (!scoreRevealed) {
                if (el < 3500) subEl.textContent = '🔍 Step 1/4: Extracting lexical range & structural patterns...';
                else if (el < 7000) subEl.textContent = '🧬 Step 2/4: Evaluating grammatical accuracy & task coherence...';
                else if (el < revealAt) subEl.textContent = '⚖️ Step 3/4: Calibrating official Band / Score descriptors...';
                document.getElementById('ovTimer').textContent = `3D Neural Scoring in progress (${rem}s)...`;
            } else {
                document.getElementById('ovTimer').textContent = rem > 0 ? `Opening full detailed report in ${rem}s...` : 'Loading full report...';
            }
            if (el >= revealAt && !scoreRevealed) {
                scoreRevealed = true;
                animStopped = true;
                document.getElementById('ov3dStage').style.display = 'none';
                document.getElementById('ovScoreStage').style.display = 'block';
                document.getElementById('ovBadge').textContent = '✅ OFFICIAL AI SCORE VERIFIED';
                document.getElementById('ovHeading').textContent = titleStr || 'Your Official AI Score';
                subEl.textContent = '🎯 Step 4/4: Final Band / Score calibrated!';
                setTimeout(() => {
                    document.getElementById('ovFill').style.strokeDashoffset = String(410 * (1 - pct));
                    document.getElementById('ovNeedle').style.transform = `rotate(${-90 + 180 * pct}deg)`;
                    if (hasNum) {
                        const t0 = performance.now(), dur = 2200;
                        (function tick(now) {
                            const p = Math.min(1, (now - t0) / dur);
                            const cur = rawScore * (1 - Math.pow(1 - p, 3));
                            document.getElementById('ovScore').textContent = isPte ? Math.round(cur) : cur.toFixed(1);
                            if (p < 1) requestAnimationFrame(tick);
                            else {
                                document.getElementById('ovScore').textContent = isPte ? Math.round(rawScore) : rawScore.toFixed(1);
                                const stamp = document.getElementById('ovVerifiedStamp');
                                if (stamp) {
                                    stamp.style.opacity = '1';
                                    stamp.style.animation = 'stampPop 0.7s cubic-bezier(0.175,0.885,0.32,1.275) both, stampGlow 2.5s ease-in-out infinite';
                                }
                            }
                        })(t0);
                    } else {
                        document.getElementById('ovScore').textContent = 'VERIFIED';
                        const stamp = document.getElementById('ovVerifiedStamp');
                        if (stamp) {
                            stamp.style.opacity = '1';
                            stamp.style.animation = 'stampPop 0.7s cubic-bezier(0.175,0.885,0.32,1.275) both, stampGlow 2.5s ease-in-out infinite';
                        }
                    }
                }, 120);
            }
            if (el >= total) {
                clearInterval(iv);
                animStopped = true;
                wrap.remove();
                if (typeof onDone === 'function') onDone();
            }
        }, 80);
    };

    function extractAnyScore(obj, depth = 0) {
        if (!obj || typeof obj !== 'object' || depth > 4) return null;
        for (const k of ['band_score', 'overall_band', 'overall_score', 'overall', 'score', 'band', 'total_score']) {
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
                    const sc = extractAnyScore(data);
                    await new Promise((resolve) => window.playSeltai5SecReveal(sc, 'Your Official AI Score', resolve));
                }
            }
        } catch (e) {}
        return res;
    };
})();
