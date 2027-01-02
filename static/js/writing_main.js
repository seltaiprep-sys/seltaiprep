
        function getCsrfToken() {
            const meta = document.querySelector('meta[name="csrf-token"]');
            return meta ? meta.getAttribute('content') : '';
        }

        const SERVER_FULL_TEST_MODE = window.location.search.includes('full_test=true');
        const urlParams = new URLSearchParams(window.location.search);
        const URL_FULL_TEST = urlParams.get('full_test') === 'true';
        const RESUME_ID = urlParams.get('resume');
        const RETAKE = urlParams.get('retake') === 'true';
        const FORCE_NEW_URL = urlParams.get('new') === 'true';
        const IS_FROM_FULL_TEST = SERVER_FULL_TEST_MODE || URL_FULL_TEST;

        const TIME_LIMIT_SECONDS = parseInt(urlParams.get('time_limit') || '3600', 10);
        const GRACE_SECONDS      = parseInt(urlParams.get('grace') || '300', 10);

        // ═══════════════════════════════════════════════════════════
        // TIME-BASED WAIT CONFIG — waits until test is fully generated
        // ═══════════════════════════════════════════════════════════
        const POOL_MAX_WAIT_MS = 10 * 60 * 1000;
        const POOL_RETRY_WAIT  = 3;
        const POOL_500_WAIT    = 2;

        // ═══════════════════════════════════════════════════════════
        // TOAST SYSTEM
        // ═══════════════════════════════════════════════════════════
        const Toast = {
            container: null,
            init() { this.container = document.getElementById('toast-container'); },
            show(msg, type = 'info', duration = 4000) {
                if (!this.container) this.init();
                const el = document.createElement('div');
                el.className = 'toast ' + type;
                el.innerHTML = msg;
                this.container.appendChild(el);
                setTimeout(() => {
                    el.style.opacity = '0';
                    el.style.transition = 'opacity 0.3s';
                    setTimeout(() => el.remove(), 300);
                }, duration);
            }
        };

        // ─── Globals ───
        let currentTestId = null;
        let resumeSessionId = null;
        let currentPoolId = null;
        let currentSource = null;
        let task1Data = null, task2Data = null;
        let timerInterval = null;
        let timeLeft = TIME_LIMIT_SECONDS;
        let isSubmitting = false; const _ov = document.getElementById('sp-writing-submitting-overlay'); if (_ov) _ov.classList.remove('active');
        let isAutoSubmitting = false;
        let _graceUsed = false;
        let currentPage = 1;
        let autoSaveInterval = null;
        let testStarted = false;
        const WORD_LIMITS = { task1: { min: 150 }, task2: { min: 250 } };
        let prepElapsedTimer = null;
        let prepStartedAt = 0;
        let timerWarningsShown = new Set();
        let tabSwitchCount = 0;

        // ─── Helper: scope keys ───
        function _scopeKey() { return currentTestId != null ? String(currentTestId) : 'default'; }
        function draftKey(suffix) { return 'writing_draft_' + _scopeKey() + '_' + suffix; }
        function timerKey() { return 'writing_timer_' + _scopeKey(); }
        function poolIdKey() { return 'writing_pool_id_' + (resumeSessionId || _scopeKey()); }

        // ─── Font size controls ───
        function setFontSize(size) {
            document.body.classList.remove('font-sm', 'font-lg');
            if (size === 'sm') document.body.classList.add('font-sm');
            else if (size === 'lg') document.body.classList.add('font-lg');
            try { localStorage.setItem('writing_font_size', size); } catch (e) {}
        }

        document.getElementById('font-dec-btn').addEventListener('click', () => setFontSize('sm'));
        document.getElementById('font-inc-btn').addEventListener('click', () => setFontSize('lg'));
        document.getElementById('focus-btn').addEventListener('click', () => {
            document.getElementById('main-wrapper').classList.toggle('focus-mode');
            document.getElementById('focus-btn').classList.toggle('active');
        });

        // ─── Full Test mode ───
        function applyFullTestMode() {
            if (!IS_FROM_FULL_TEST) return;
            document.getElementById('full-test-banner').classList.add('show');
            const forceLabel = document.getElementById('force-new-label');
            if (forceLabel) {
                forceLabel.style.opacity = '0.4';
                forceLabel.style.pointerEvents = 'none';
                const chk = document.getElementById('force-new-check');
                if (chk) { chk.checked = false; chk.disabled = true; }
            }
            const submitBtn = document.getElementById('submit-btn');
            if (submitBtn) submitBtn.textContent = '✅ Review & Submit → Finish Full Test';
        }

        function applyRetakeMode() {
            if (!RETAKE) return;
            document.getElementById('retake-banner').classList.add('show');
            const forceLabel = document.getElementById('force-new-label');
            if (forceLabel) {
                forceLabel.style.opacity = '0.4';
                forceLabel.style.pointerEvents = 'none';
                const chk = document.getElementById('force-new-check');
                if (chk) { chk.checked = false; chk.disabled = true; }
            }
        }

        // ─── Screen switching ───
        function showScreen(name) {
            const screens = ['preparing-screen', 'ready-screen', 'test-screen'];
            screens.forEach(id => {
                const el = document.getElementById(id);
                if (!el) return;
                if (id === name) {
                    el.style.setProperty('display', 'block', 'important');
                    if (id !== 'test-screen') el.classList.add('active');
                    else el.classList.remove('active');
                } else {
                    el.style.setProperty('display', 'none', 'important');
                    el.classList.remove('active');
                }
            });
            const rs = document.getElementById('results-screen');
            if (rs) rs.style.setProperty('display', 'none', 'important');
            window.scrollTo({ top: 0, behavior: 'smooth' });
        }

        // ─── Prep timer ───
        function startPrepTimer() {
            prepStartedAt = Date.now();
            if (prepElapsedTimer) clearInterval(prepElapsedTimer);
            prepElapsedTimer = setInterval(() => {
                const s = Math.floor((Date.now() - prepStartedAt) / 1000);
                const el = document.getElementById('prep-elapsed');
                if (el) el.textContent = `Elapsed: ${Math.floor(s / 60) > 0 ? Math.floor(s / 60) + 'm ' : ''}${s % 60}s`;
            }, 1000);
        }
        function stopPrepTimer() {
            if (prepElapsedTimer) { clearInterval(prepElapsedTimer); prepElapsedTimer = null; }
        }
        function setPrepStatus(text) {
            const el = document.getElementById('prep-status-text');
            if (el) el.textContent = text;
        }

        // ─── Status banner ───
        function showStatusBanner(message, type) {
            const banner = document.getElementById('status-banner');
            if (!banner) return;
            banner.textContent = message;
            banner.className = 'status-banner ' + type;
            banner.style.display = 'block';
            if (type === 'success' || type === 'info') {
                setTimeout(() => { banner.style.display = 'none'; }, 5000);
            }
        }

        function redirectToSubscription(data) {
            const msg = (data && data.error) ? data.error : 'Free limit reached. Please subscribe to continue.';
            const url = (data && data.redirect_to) ? data.redirect_to : '/subscription?module=ielts';
            showStatusBanner('⚠️ ' + msg, 'error');
            setTimeout(() => { window.location.href = url; }, 1500);
        }

        // ─── Word counters + essay stats ───
        function countWords(text) {
            if (!text || !text.trim()) return 0;
            return text.trim().split(/\s+/).filter(w => w.length > 0).length;
        }

        function countParagraphs(text) {
            if (!text || !text.trim()) return 0;
            return text.trim().split(/\n\s*\n/).filter(p => p.trim().length > 0).length || (text.trim() ? 1 : 0);
        }

        function countSentences(text) {
            if (!text || !text.trim()) return 0;
            return text.split(/[.!?]+/).filter(s => s.trim().length > 0).length;
        }

        function updateWordStats(essayId, countId, statusId, statsId, sidebarCardId, chipId, sbWordsId, sbBarId, limits) {
            const t = document.getElementById(essayId);
            if (!t) return;
            const text = t.value;
            const w = countWords(text);
            const para = countParagraphs(text);
            const sent = countSentences(text);
            const avg = sent > 0 ? Math.round(w / sent) : 0;

            document.getElementById(countId).textContent = w;

            const s = document.getElementById(statusId);
            s.classList.remove('insufficient', 'adequate');
            if (w >= limits.min) {
                s.textContent = '✅ Minimum met';
                s.classList.add('adequate');
            } else {
                s.textContent = 'Need ' + limits.min + '+ words';
                s.classList.add('insufficient');
            }

            if (statsId) {
                const statsEl = document.getElementById(statsId);
                statsEl.innerHTML = `
                    <span>Paragraphs: <strong>${para}</strong></span>
                    <span>Sentences: <strong>${sent}</strong></span>
                    <span>Avg words/sent: <strong>${avg}</strong></span>
                `;
            }

            // Sidebar
            if (sidebarCardId) {
                const card = document.getElementById(sidebarCardId);
                const chip = document.getElementById(chipId);
                const sbWords = document.getElementById(sbWordsId);
                const sbBar = document.getElementById(sbBarId);

                sbWords.textContent = w;
                const pct = Math.min(100, (w / limits.min) * 100);
                sbBar.style.width = pct + '%';

                if (w >= limits.min) {
                    chip.className = 'status-chip done';
                    chip.textContent = '✓ Done';
                    card.classList.add('completed');
                    card.classList.remove('warning');
                } else if (w > 0) {
                    chip.className = 'status-chip working';
                    chip.textContent = '✍️ Writing';
                    card.classList.add('warning');
                    card.classList.remove('completed');
                } else {
                    chip.className = 'status-chip pending';
                    chip.textContent = 'Pending';
                    card.classList.remove('completed', 'warning');
                }
            }

            // Global progress
            updateGlobalProgress();
        }

        function updateGlobalProgress() {
            const w1 = countWords(document.getElementById('task1-essay')?.value || '');
            const w2 = countWords(document.getElementById('task2-essay')?.value || '');
            const p1 = Math.min(1, w1 / WORD_LIMITS.task1.min);
            const p2 = Math.min(1, w2 / WORD_LIMITS.task2.min);
            const pct = ((p1 + p2) / 2) * 100;
            document.getElementById('progress-bar').style.width = pct + '%';
        }

        function setupWordCounters() {
            const t1 = document.getElementById('task1-essay');
            const t2 = document.getElementById('task2-essay');
            if (t1 && t1.dataset.wcWired !== '1') {
                t1.dataset.wcWired = '1';
                t1.addEventListener('input', () => {
                    updateWordStats('task1-essay', 'task1-word-count', 'task1-word-status', 'task1-stats', 'sidebar-t1', 'chip-t1', 'sb-t1-words', 'sb-t1-bar', WORD_LIMITS.task1);
                    showAutosaveIndicator();
                });
            }
            if (t2 && t2.dataset.wcWired !== '1') {
                t2.dataset.wcWired = '1';
                t2.addEventListener('input', () => {
                    updateWordStats('task2-essay', 'task2-word-count', 'task2-word-status', 'task2-stats', 'sidebar-t2', 'chip-t2', 'sb-t2-words', 'sb-t2-bar', WORD_LIMITS.task2);
                    showAutosaveIndicator();
                });
            }
            // Trigger initial
            updateWordStats('task1-essay', 'task1-word-count', 'task1-word-status', 'task1-stats', 'sidebar-t1', 'chip-t1', 'sb-t1-words', 'sb-t1-bar', WORD_LIMITS.task1);
            updateWordStats('task2-essay', 'task2-word-count', 'task2-word-status', 'task2-stats', 'sidebar-t2', 'chip-t2', 'sb-t2-words', 'sb-t2-bar', WORD_LIMITS.task2);
        }

        function showAutosaveIndicator() {
            const ind = document.getElementById('autosave-indicator');
            if (!ind) return;
            ind.classList.add('show');
            clearTimeout(ind._timeout);
            ind._timeout = setTimeout(() => ind.classList.remove('show'), 1500);
        }

        // ─── Pagination ───
        function showPage(n) {
            currentPage = n;
            document.querySelectorAll('.page-container').forEach(el => {
                el.classList.remove('active');
                el.style.setProperty('display', 'none', 'important');
            });
            const target = document.getElementById('page-' + n);
            if (target) {
                target.classList.add('active');
                target.style.setProperty('display', 'block', 'important');
            }

            const step1 = document.getElementById('step-1');
            const step2 = document.getElementById('step-2');
            const line = document.getElementById('step-line');

            if (n === 1) {
                step1.classList.add('active');
                step1.classList.remove('completed');
                step2.classList.remove('active', 'completed');
                line.classList.remove('completed');
            } else {
                step1.classList.remove('active');
                step1.classList.add('completed');
                step2.classList.add('active');
                line.classList.add('completed');
            }
            window.scrollTo({ top: 0, behavior: 'smooth' });
        }

        function nextPage() {
            const w1 = countWords(document.getElementById('task1-essay').value);
            if (w1 < WORD_LIMITS.task1.min) {
                if (!confirm('⚠️ Task 1 has only ' + w1 + ' words (minimum 150).\n\nContinue to Task 2 anyway?')) return;
            }
            showPage(2);
        }
        function prevPage() { showPage(1); }

        // ─── Chart rendering ───
        function build3DIsometricWritingMap(chartData) {
            const before = chartData.before || [];
            const after = chartData.after || [];
            const title = chartData.title || '3D Isometric Map Comparison (Before vs After)';

            function inferCompassSlot(text, idx) {
                const t = String(text || "").toLowerCase();
                if (t.includes("north-west") || t.includes("northwest")) return new Array(58, 58);
                if (t.includes("north-east") || t.includes("northeast")) return new Array(222, 58);
                if (t.includes("south-west") || t.includes("southwest")) return new Array(58, 222);
                if (t.includes("south-east") || t.includes("southeast")) return new Array(222, 222);
                if (t.includes("north")) return new Array(140, 48);
                if (t.includes("south")) return new Array(140, 232);
                if (t.includes("west"))  return new Array(48, 140);
                if (t.includes("east"))  return new Array(232, 140);
                if (t.includes("centre") || t.includes("center")) return new Array(140, 140);
                const fb = new Array(
                    new Array(65, 65), new Array(215, 65), new Array(140, 140),
                    new Array(65, 215), new Array(215, 215), new Array(140, 52), new Array(140, 228)
                );
                return fb[idx % fb.length];
            }

            function inferStyle(text) {
                const t = String(text || '').toLowerCase();
                if (t.includes('river') || t.includes('lake') || t.includes('pond') || t.includes('water') || t.includes('dock') || t.includes('marina')) return ['#38bdf8', '#0284c7', 5];
                if (t.includes('park') || t.includes('green') || t.includes('forest') || t.includes('woodland') || t.includes('grass')) return ['#4ade80', '#16a34a', 8];
                if (t.includes('farm') || t.includes('field')) return ['#bef264', '#65a30d', 5];
                if (t.includes('road') || t.includes('railway') || t.includes('highway') || t.includes('car park')) return ['#94a3b8', '#475569', 4];
                if (t.includes('house') || t.includes('housing') || t.includes('apartment') || t.includes('dormitor')) return ['#fbbf24', '#d97706', 18];
                if (t.includes('church') || t.includes('school') || t.includes('university') || t.includes('library')) return ['#c084fc', '#7e22ce', 24];
                if (t.includes('shop') || t.includes('supermarket') || t.includes('mall') || t.includes('market') || t.includes('cafe')) return ['#f472b6', '#be185d', 18];
                return ['#60a5fa', '#2563eb', 20];
            }

            function renderOneIsoPanel(items, label, accent) {
                const W = 720, H = 430, ox = 360, oy = 62, cosA = 0.92, sinA = 0.48;
                const iso = (x, y, z = 0) => [+(ox + (x - y) * cosA).toFixed(1), +(oy + (x + y) * sinA - z).toFixed(1)];
                const poly = (pts, fill, stroke = 'none', sw = 1, op = 1) =>
                    `<polygon points="${pts.map(p => p[0]+','+p[1]).join(' ')}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" opacity="${op}" stroke-linejoin="round" />`;

                let s = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://w3.org" style="width:100%;height:auto;background:linear-gradient(145deg,#e0f2fe,#eef2ff);border-radius:14px;border:1.5px solid ${accent};">`;
                s += `<text x="${W/2}" y="26" text-anchor="middle" font-size="14" font-weight="900" fill="#1e1b4b" letter-spacing="1.6">${label}</text>`;

                const g1 = iso(0, 0, 0), g2 = iso(280, 0, 0), g3 = iso(280, 280, 0), g4 = iso(0, 280, 0);
                const gb2 = iso(280, 0, -16), gb3 = iso(280, 280, -16), gb4 = iso(0, 280, -16);
                s += poly([g4, g3, gb3, gb4], '#065f46', '#042f2e', 1);
                s += poly([g3, g2, gb2, gb3], '#047857', '#042f2e', 1);
                s += poly([g1, g2, g3, g4], '#d1fae5', '#10b981', 1.8);

                s += poly([iso(132, 6, 0), iso(148, 6, 0), iso(148, 274, 0), iso(132, 274, 0)], '#cbd5e1', 'none', 0, 0.8);
                s += poly([iso(6, 132, 0), iso(274, 132, 0), iso(274, 148, 0), iso(6, 148, 0)], '#cbd5e1', 'none', 0, 0.8);

                s += `<g transform="translate(${W-34}, 34)"><circle cx="0" cy="0" r="14" fill="#ffffff" stroke="#6366f1" stroke-width="1.3"/><polygon points="0,-10 3,-2 0,-4 -3,-2" fill="#ef4444"/><text x="0" y="-16" text-anchor="middle" font-size="9.5" font-weight="800" fill="#1e1b4b">N</text></g>`;

                const placed = [];
                const nodes = items.map((rawLbl, idx) => {
                    let [gx, gy] = inferCompassSlot(rawLbl, idx);
                    for (const prev of placed) {
                        if (Math.hypot(gx - prev[0], gy - prev[1]) < 56) {
                            gx = Math.min(230, gx + 48);
                            gy = Math.max(50, gy - 36);
                        }
                    }
                    placed.push([gx, gy]);
                    const [bx, by] = iso(gx, gy, 14);
                    return { rawLbl, gx, gy, bx, by };
                });

                nodes.sort((a, b) => (a.gx + a.gy) - (b.gx + b.gy)).forEach(({ rawLbl, gx, gy }) => {
                    const [topCol, sideCol, h] = inferStyle(rawLbl);
                    const sz = 23;
                    const sh = sz + 3;
                    s += poly([iso(gx-sh+3, gy-sh+3, 0), iso(gx+sh+3, gy-sh+3, 0), iso(gx+sh+3, gy+sh+3, 0), iso(gx-sh+3, gy+sh+3, 0)], 'rgba(6,78,59,0.32)');
                    const b1 = iso(gx-sz, gy-sz, 0), b2 = iso(gx+sz, gy-sz, 0), b3 = iso(gx+sz, gy+sz, 0), b4 = iso(gx-sz, gy+sz, 0);
                    const t1 = iso(gx-sz, gy-sz, h), t2 = iso(gx+sz, gy-sz, h), t3 = iso(gx+sz, gy+sz, h), t4 = iso(gx-sz, gy+sz, h);
                    s += poly([b4, b3, t3, t4], sideCol, '#0f172a', 0.85);
                    s += poly([b3, b2, t2, t3], sideCol, '#0f172a', 0.85, 0.88);
                    s += poly([t1, t2, t3, t4], topCol, '#ffffff', 1.2);
                });

                const leftNodes = nodes.filter(n => n.bx < W / 2).sort((a, b) => a.by - b.by);
                const rightNodes = nodes.filter(n => n.bx >= W / 2).sort((a, b) => a.by - b.by);

                function drawSideCallouts(list, isLeft) {
                    const stepY = Math.min(54, Math.floor((H - 80) / Math.max(1, list.length)));
                    list.forEach((n, i) => {
                        const ly = 64 + i * stepY;
                        const cleanName = String(n.rawLbl).replace(/\s*\([^)]*\)/g, '').trim().slice(0, 22);
                        const dirMatch = String(n.rawLbl).match(/\(([^)]+)\)/);
                        const subDir = dirMatch ? dirMatch[1].slice(0, 22) : '';
                        const boxW = 168, boxH = subDir ? 34 : 24;
                        const boxX = isLeft ? 10 : (W - boxW - 10);
                        const anchorX = isLeft ? (boxX + boxW) : boxX;
                        const anchorY = ly + boxH / 2;

                        s += `<circle cx="${n.bx}" cy="${n.by}" r="3.5" fill="#0f172a" stroke="#ffffff" stroke-width="1.3"/>`;
                        s += `<polyline points="${n.bx},${n.by} ${isLeft ? anchorX + 14 : anchorX - 14},${anchorY} ${anchorX},${anchorY}" fill="none" stroke="#1e1b4b" stroke-width="1.5"/>`;
                        s += `<rect x="${boxX}" y="${ly}" width="${boxW}" height="${boxH}" rx="8" fill="#0f172a" stroke="${accent}" stroke-width="1.4"/>`;
                        s += `<text x="${boxX + boxW/2}" y="${ly + 14}" text-anchor="middle" font-size="10.5" font-weight="800" fill="#ffffff">${escapeHtml(cleanName)}</text>`;
                        if (subDir) {
                            s += `<text x="${boxX + boxW/2}" y="${ly + 27}" text-anchor="middle" font-size="9" font-weight="600" fill="#7dd3fc">(${escapeHtml(subDir)})</text>`;
                        }
                    });
                }

                drawSideCallouts(leftNodes, true);
                drawSideCallouts(rightNodes, false);

                s += `</svg>`;
                return s;
            }

            return `<div style="width:100%;text-align:center;">
                <div style="font-size:14px;font-weight:900;color:#7dd3fc;margin-bottom:10px;letter-spacing:0.4px;">🗺️ ${escapeHtml(title)} (3D Isometric View)</div>
                <div style="display:grid;grid-template-columns:1fr;gap:14px;">
                    ${renderOneIsoPanel(before, 'BEFORE', '#38bdf8')}
                    ${renderOneIsoPanel(after, 'AFTER', '#34d399')}
                </div>
            </div>`;
        }


        function build3DIsometricFlowChart(chartData) {
            const rawList = chartData.stages || chartData.steps || [];
            const title = chartData.title || '3D Isometric Process & Flow Chart';
            const steps = rawList.map((item, idx) => {
                if (typeof item === 'string') return { label: item, sub: '' };
                if (item && typeof item === 'object') {
                    const lbl = item.label || item.name || item.title || item.step || ('Stage ' + (idx + 1));
                    const sub = item.description || item.detail || item.note || '';
                    return { label: String(lbl), sub: String(sub) };
                }
                return { label: 'Stage ' + (idx + 1), sub: '' };
            }).slice(0, 8);

            const W = 740, H = 435, ox = 370, oy = 62, cosA = 0.92, sinA = 0.48;
            const iso = (x, y, z = 0) => [+(ox + (x - y) * cosA).toFixed(1), +(oy + (x + y) * sinA - z).toFixed(1)];
            const poly = (pts, fill, stroke = 'none', sw = 1, op = 1) =>
                `<polygon points="${pts.map(p => p[0]+','+p[1]).join(' ')}" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" opacity="${op}" stroke-linejoin="round" />`;

            let s = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://w3.org" style="width:100%;height:auto;background:linear-gradient(145deg,#e0f2fe,#eef2ff);border-radius:14px;border:1.5px solid #38bdf8;">`;
            s += `<defs><marker id="flow3d-arrow" markerWidth="10" markerHeight="8" refX="8" refY="4" orient="auto"><polygon points="0 0, 10 4, 0 8" fill="#0284c7"/></marker></defs>`;
            s += `<text x="${W/2}" y="26" text-anchor="middle" font-size="14" font-weight="900" fill="#1e1b4b" letter-spacing="1.4">⚙️ ${escapeHtml(title).slice(0, 48)} (3D FLOW)</text>`;

            // 3D Extruded Industrial / Studio Platform Plinth (280 x 280)
            const g1 = iso(0, 0, 0), g2 = iso(280, 0, 0), g3 = iso(280, 280, 0), g4 = iso(0, 280, 0);
            const gb2 = iso(280, 0, -16), gb3 = iso(280, 280, -16), gb4 = iso(0, 280, -16);
            s += poly([g4, g3, gb3, gb4], '#1e1b4b', '#0f172a', 1);
            s += poly([g3, g2, gb2, gb3], '#312e81', '#0f172a', 1);
            s += poly([g1, g2, g3, g4], '#e0e7ff', '#6366f1', 1.8);

            // S-curve serpentine pipeline coordinates across the 280x280 3D platform
            const pathSlots = new Array(
                new Array(56, 56), new Array(140, 56), new Array(224, 56),
                new Array(224, 140), new Array(140, 140), new Array(56, 140),
                new Array(56, 224), new Array(224, 224)
            );
            const stageColors = [
                ['#38bdf8', '#0284c7'], ['#818cf8', '#4f46e5'], ['#34d399', '#059669'],
                ['#fbbf24', '#d97706'], ['#f472b6', '#db2777'], ['#60a5fa', '#2563eb'],
                ['#a78bfa', '#7c3aed'], ['#2dd4bf', '#0d9488']
            ];

            const nodes = steps.map((st, idx) => {
                const slot = pathSlots[idx % pathSlots.length];
                const gx = slot[0], gy = slot[1];
                const [bx, by] = iso(gx, gy, 18);
                return { idx, label: st.label, sub: st.sub, gx, gy, bx, by };
            });

            // Draw glowing pipeline connectors between consecutive stages on terrain surface
            for (let i = 0; i < nodes.length - 1; i++) {
                const a = nodes[i], b = nodes[i + 1];
                const [ax, ay] = iso(a.gx, a.gy, 2);
                const [cx, cy] = iso(b.gx, b.gy, 2);
                s += `<line x1="${ax}" y1="${ay}" x2="${cx}" y2="${cy}" stroke="#0284c7" stroke-width="3.5" stroke-dasharray="6 4" marker-end="url(#flow3d-arrow)"/>`;
            }

            // Sort back-to-front so 3D blocks render with proper depth
            nodes.slice().sort((a, b) => (a.gx + a.gy) - (b.gx + b.gy)).forEach((n) => {
                const [topCol, sideCol] = stageColors[n.idx % stageColors.length];
                const h = 22, sz = 24, sh = 28;
                s += poly([iso(n.gx-sh+3, n.gy-sh+3, 0), iso(n.gx+sh+3, n.gy-sh+3, 0), iso(n.gx+sh+3, n.gy+sh+3, 0), iso(n.gx-sh+3, n.gy+sh+3, 0)], 'rgba(30,27,75,0.28)');
                const b1 = iso(n.gx-sz, n.gy-sz, 0), b2 = iso(n.gx+sz, n.gy-sz, 0), b3 = iso(n.gx+sz, n.gy+sz, 0), b4 = iso(n.gx-sz, n.gy+sz, 0);
                const t1 = iso(n.gx-sz, n.gy-sz, h), t2 = iso(n.gx+sz, n.gy-sz, h), t3 = iso(n.gx+sz, n.gy+sz, h), t4 = iso(n.gx-sz, n.gy+sz, h);
                s += poly([b4, b3, t3, t4], sideCol, '#0f172a', 0.9);
                s += poly([b3, b2, t2, t3], sideCol, '#0f172a', 0.9, 0.88);
                s += poly([t1, t2, t3, t4], topCol, '#ffffff', 1.3);

                // Step number badge on top of 3D stage cube
                const [tx, ty] = iso(n.gx, n.gy, h);
                s += `<circle cx="${tx}" cy="${ty}" r="11" fill="#0f172a" stroke="#ffffff" stroke-width="1.5"/>`;
                s += `<text x="${tx}" y="${ty + 4}" text-anchor="middle" font-size="10.5" font-weight="900" fill="#ffffff">${n.idx + 1}</text>`;
            });

            // Non-overlapping Left & Right Callout Cards for each Stage
            const leftNodes = nodes.filter(n => n.bx < W / 2).sort((a, b) => a.by - b.by);
            const rightNodes = nodes.filter(n => n.bx >= W / 2).sort((a, b) => a.by - b.by);

            function drawFlowCallouts(list, isLeft) {
                const stepY = Math.min(68, Math.floor((H - 80) / Math.max(1, list.length)));
                list.forEach((n, i) => {
                    const ly = 56 + i * stepY;
                    const mainTxt = ('Step ' + (n.idx + 1) + ': ' + n.label).slice(0, 26);
                    const subTxt = n.sub ? n.sub.slice(0, 28) : '';
                    const boxW = 182, boxH = subTxt ? 38 : 26;
                    const boxX = isLeft ? 10 : (W - boxW - 10);
                    const anchorX = isLeft ? (boxX + boxW) : boxX;
                    const anchorY = ly + boxH / 2;

                    s += `<polyline points="${n.bx},${n.by} ${isLeft ? anchorX + 14 : anchorX - 14},${anchorY} ${anchorX},${anchorY}" fill="none" stroke="#1e1b4b" stroke-width="1.5"/>`;
                    s += `<rect x="${boxX}" y="${ly}" width="${boxW}" height="${boxH}" rx="9" fill="#0f172a" stroke="#38bdf8" stroke-width="1.4"/>`;
                    s += `<text x="${boxX + boxW/2}" y="${ly + 16}" text-anchor="middle" font-size="10.5" font-weight="800" fill="#ffffff">${escapeHtml(mainTxt)}</text>`;
                    if (subTxt) {
                        s += `<text x="${boxX + boxW/2}" y="${ly + 30}" text-anchor="middle" font-size="9" font-weight="600" fill="#7dd3fc">${escapeHtml(subTxt)}</text>`;
                    }
                });
            }

            drawFlowCallouts(leftNodes, true);
            drawFlowCallouts(rightNodes, false);

            s += `</svg>`;
            return `<div style="width:100%;text-align:center;">
                <div style="font-size:14px;font-weight:900;color:#7dd3fc;margin-bottom:10px;letter-spacing:0.4px;">⚙️ ${escapeHtml(title)} (3D Isometric Process Flow)</div>
                ${s}
            </div>`;
        }


        function buildUniversal3DWritingChart(chartData) {
            if (!chartData || typeof chartData !== 'object') return null;
            const cType = String(chartData.chart_type || chartData.type || '').toLowerCase();
            const title = chartData.title || '3D Data Visualization';
            const unit = chartData.unit || chartData.y_label || '';
            const colors = new Array(
                new Array('#38bdf8', '#0284c7'), new Array('#818cf8', '#4f46e5'),
                new Array('#34d399', '#059669'), new Array('#fbbf24', '#d97706'),
                new Array('#f472b6', '#db2777'), new Array('#a78bfa', '#7c3aed'),
                new Array('#2dd4bf', '#0d9488'), new Array('#fb7185', '#e11d48')
            );

            if (cType === 'table' || (Array.isArray(chartData.rows) && chartData.rows.length > 0)) {
                const headers = chartData.headers || (chartData.labels ? new Array('Category', 'Value') : new Array());
                const rows = chartData.rows || (chartData.labels ? chartData.labels.map((l, i) => new Array(l, (chartData.values || new Array())[i])) : new Array());
                let thHtml = headers.map(h => `<th style="padding:11px 14px;background:linear-gradient(135deg,#4f46e5,#0ea5e9);color:#ffffff;font-weight:800;text-align:left;border-bottom:1px solid rgba(255,255,255,0.2);">${escapeHtml(String(h))}</th>`).join('');
                let trHtml = rows.map((r, ri) => {
                    const cells = Array.isArray(r) ? r : Object.values(r);
                    const bg = ri % 2 === 0 ? 'rgba(30,41,59,0.88)' : 'rgba(15,23,42,0.92)';
                    return `<tr style="background:${bg};">${cells.map((c, ci) => `<td style="padding:10px 14px;color:${ci === 0 ? '#7dd3fc' : '#f8fafc'};font-weight:${ci === 0 ? '700' : '600'};border-bottom:1px solid rgba(148,163,184,0.18);">${escapeHtml(String(c ?? ''))}</td>`).join('')}</tr>`;
                }).join('');
                return `<div style="width:100%;perspective:1100px;">
                    <div style="font-size:14px;font-weight:900;color:#7dd3fc;margin-bottom:10px;">📊 ${escapeHtml(title)} ${unit ? '(' + escapeHtml(unit) + ')' : ''}</div>
                    <div style="overflow-x:auto;border-radius:16px;border:1.5px solid rgba(56,189,248,0.45);box-shadow:0 20px 45px rgba(0,0,0,0.55);transform:rotateX(2deg);">
                        <table style="width:100%;border-collapse:collapse;font-size:13.5px;"><thead><tr>${thHtml}</tr></thead><tbody>${trHtml}</tbody></table>
                    </div>
                </div>`;
            }

            const labels = Array.isArray(chartData.labels) ? chartData.labels : new Array();
            let datasets = new Array();
            if (Array.isArray(chartData.datasets) && chartData.datasets.length > 0) {
                datasets = chartData.datasets.map((ds, i) => ({
                    label: ds.label || ds.name || ('Series ' + (i + 1)),
                    data: Array.isArray(ds.data) ? ds.data.map(Number) : new Array()
                }));
            } else if (Array.isArray(chartData.values) && chartData.values.length > 0) {
                datasets = new Array({ label: unit || 'Value', data: chartData.values.map(Number) });
            }
            if (!labels.length || !datasets.length || !datasets[0].data.length) return null;

            if (cType.includes('pie')) {
                const vals = datasets[0].data.map(v => Math.max(0, Number(v) || 0));
                const total = vals.reduce((a, b) => a + b, 0) || 1;
                const W = 720, H = 410, cx = 230, cy = 195, rx = 148, ry = 92, depth = 28;
                let s = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://w3.org" style="width:100%;height:auto;background:linear-gradient(145deg,#0b1124,#162040);border-radius:16px;border:1.5px solid rgba(56,189,248,0.45);">`;
                s += `<text x="${W/2}" y="28" text-anchor="middle" font-size="14.5" font-weight="900" fill="#e2e8f0">🥧 ${escapeHtml(title)} (3D)</text>`;
                let startAng = -Math.PI / 2;
                const slices = vals.map((v, i) => {
                    const ang = (v / total) * Math.PI * 2;
                    const endAng = startAng + ang;
                    const midAng = (startAng + endAng) / 2;
                    const pair = colors[i % colors.length];
                    const item = { v, pct: ((v / total) * 100).toFixed(1), label: labels[i] || ('Item ' + (i + 1)), startAng, endAng, midAng, topCol: pair[0], sideCol: pair[1] };
                    startAng = endAng;
                    return item;
                });
                slices.forEach(sl => {
                    if (sl.v <= 0) return;
                    const x1 = cx + rx * Math.cos(sl.startAng), y1 = cy + ry * Math.sin(sl.startAng);
                    const x2 = cx + rx * Math.cos(sl.endAng), y2 = cy + ry * Math.sin(sl.endAng);
                    const large = (sl.endAng - sl.startAng) > Math.PI ? 1 : 0;
                    s += `<path d="M ${x1} ${y1} A ${rx} ${ry} 0 ${large} 1 ${x2} ${y2} L ${x2} ${y2 + depth} A ${rx} ${ry} 0 ${large} 0 ${x1} ${y1 + depth} Z" fill="${sl.sideCol}" stroke="#090d1c" stroke-width="1"/>`;
                });
                slices.forEach((sl, idx) => {
                    if (sl.v <= 0) return;
                    const x1 = cx + rx * Math.cos(sl.startAng), y1 = cy + ry * Math.sin(sl.startAng);
                    const x2 = cx + rx * Math.cos(sl.endAng), y2 = cy + ry * Math.sin(sl.endAng);
                    const large = (sl.endAng - sl.startAng) > Math.PI ? 1 : 0;
                    s += `<path d="M ${cx} ${cy} L ${x1} ${y1} A ${rx} ${ry} 0 ${large} 1 ${x2} ${y2} Z" fill="${sl.topCol}" stroke="#ffffff" stroke-width="1.4"/>`;
                    const tx = cx + (rx * 0.64) * Math.cos(sl.midAng), ty = cy + (ry * 0.64) * Math.sin(sl.midAng);
                    s += `<text x="${tx}" y="${ty + 4}" text-anchor="middle" font-size="11.5" font-weight="900" fill="#090d1c">${sl.pct}%</text>`;
                    const ly = 64 + idx * Math.min(42, Math.floor(310 / Math.max(1, slices.length)));
                    s += `<rect x="425" y="${ly}" width="275" height="30" rx="8" fill="rgba(15,23,42,0.88)" stroke="${sl.topCol}" stroke-width="1.2"/>`;
                    s += `<circle cx="442" cy="${ly + 15}" r="6" fill="${sl.topCol}"/>`;
                    s += `<text x="456" y="${ly + 19}" font-size="11.5" font-weight="700" fill="#f8fafc">${escapeHtml(String(sl.label).slice(0, 22))}: ${sl.pct}%</text>`;
                });
                s += `</svg>`;
                return s;
            }
            if (cType.includes('line')) {
                const W = 740, H = 420, padL = 72, padR = 40, padT = 56, padB = 82;
                const plotW = W - padL - padR, plotH = H - padT - padB;
                const allVals = datasets.flatMap(d => d.data);
                const maxV = Math.max(...allVals, 1) * 1.12;
                const minV = Math.min(0, ...allVals);
                const span = (maxV - minV) || 1;
                let s = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://w3.org" style="width:100%;height:auto;background:linear-gradient(145deg,#0b1124,#162040);border-radius:16px;border:1.5px solid rgba(56,189,248,0.45);">`;
                s += `<text x="${W/2}" y="28" text-anchor="middle" font-size="14.5" font-weight="900" fill="#e2e8f0">📈 ${escapeHtml(title)} ${unit ? '(' + escapeHtml(unit) + ')' : ''}</text>`;
                for (let g = 0; g <= 5; g++) {
                    const gy = padT + (plotH * g) / 5;
                    const valLbl = (maxV - (span * g) / 5).toFixed(maxV >= 20 ? 0 : 1);
                    s += `<line x1="${padL}" y1="${gy}" x2="${padL+plotW}" y2="${gy}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="4 4"/>`;
                    s += `<text x="${padL - 10}" y="${gy + 4}" text-anchor="end" font-size="11" font-weight="700" fill="#94a3b8">${valLbl}</text>`;
                }
                const stepX = labels.length > 1 ? plotW / (labels.length - 1) : plotW / 2;
                labels.forEach((lbl, i) => {
                    const lx = padL + (labels.length > 1 ? i * stepX : plotW / 2);
                    s += `<text x="${lx}" y="${padT + plotH + 22}" text-anchor="middle" font-size="11" font-weight="700" fill="#cbd5e1">${escapeHtml(String(lbl).slice(0, 12))}</text>`;
                });
                datasets.forEach((ds, dIdx) => {
                    const pair = colors[dIdx % colors.length];
                    const topCol = pair[0], sideCol = pair[1];
                    const pts = ds.data.map((v, i) => new Array(padL + (labels.length > 1 ? i * stepX : plotW / 2), padT + plotH - ((v - minV) / span) * plotH, v));
                    for (let i = 0; i < pts.length - 1; i++) {
                        const p1 = pts[i], p2 = pts[i + 1];
                        s += `<polygon points="${p1[0]},${p1[1]} ${p1[0]+12},${p1[1]-8} ${p2[0]+12},${p2[1]-8} ${p2[0]},${p2[1]}" fill="${sideCol}" opacity="0.85"/>`;
                    }
                    s += `<polyline points="${pts.map(p => p[0] + ',' + p[1]).join(' ')}" fill="none" stroke="${topCol}" stroke-width="3.5" stroke-linecap="round"/>`;
                    pts.forEach(p => {
                        s += `<circle cx="${p[0]}" cy="${p[1]}" r="5.5" fill="${topCol}" stroke="#ffffff" stroke-width="2"/>`;
                        s += `<text x="${p[0]}" y="${p[1] - 11}" text-anchor="middle" font-size="10.5" font-weight="800" fill="#ffffff">${p[2]}</text>`;
                    });
                    const legX = 72 + dIdx * 175;
                    s += `<rect x="${legX}" y="${H - 34}" width="162" height="22" rx="11" fill="rgba(15,23,42,0.9)" stroke="${topCol}" stroke-width="1.2"/>`;
                    s += `<circle cx="${legX + 12}" cy="${H - 23}" r="5" fill="${topCol}"/>`;
                    s += `<text x="${legX + 24}" y="${H - 19}" font-size="11" font-weight="700" fill="#f8fafc">${escapeHtml(String(ds.label).slice(0, 18))}</text>`;
                });
                s += `</svg>`;
                return s;
            }

            const W = 740, H = 420, padL = 72, padR = 40, padT = 56, padB = 82;
            const plotW = W - padL - padR, plotH = H - padT - padB;
            const allVals = datasets.flatMap(d => d.data);
            const maxV = Math.max(...allVals, 1) * 1.15;
            let s = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://w3.org" style="width:100%;height:auto;background:linear-gradient(145deg,#0b1124,#162040);border-radius:16px;border:1.5px solid rgba(56,189,248,0.45);">`;
            s += `<text x="${W/2}" y="28" text-anchor="middle" font-size="14.5" font-weight="900" fill="#e2e8f0">📊 ${escapeHtml(title)} ${unit ? '(' + escapeHtml(unit) + ')' : ''}</text>`;
            for (let g = 0; g <= 5; g++) {
                const gy = padT + (plotH * g) / 5;
                const valLbl = (maxV * (1 - g / 5)).toFixed(maxV >= 20 ? 0 : 1);
                s += `<line x1="${padL}" y1="${gy}" x2="${padL+plotW}" y2="${gy}" stroke="rgba(148,163,184,0.22)" stroke-dasharray="4 4"/>`;
                s += `<text x="${padL - 10}" y="${gy + 4}" text-anchor="end" font-size="11" font-weight="700" fill="#94a3b8">${valLbl}</text>`;
            }
            const groupW = plotW / labels.length;
            const barW = Math.min(34, (groupW * 0.72) / datasets.length);
            const dx = 10, dy = -7;
            labels.forEach((lbl, i) => {
                const gx = padL + i * groupW + (groupW - barW * datasets.length) / 2;
                s += `<text x="${padL + i * groupW + groupW / 2}" y="${padT + plotH + 22}" text-anchor="middle" font-size="11" font-weight="700" fill="#cbd5e1">${escapeHtml(String(lbl).slice(0, 13))}</text>`;
                datasets.forEach((ds, dIdx) => {
                    const val = Math.max(0, Number(ds.data[i]) || 0);
                    const bh = Math.max(4, (val / maxV) * plotH);
                    const bx = gx + dIdx * (barW + 3);
                    const by = padT + plotH - bh;
                    const pair = colors[dIdx % colors.length];
                    s += `<rect x="${bx}" y="${by}" width="${barW}" height="${bh}" fill="${pair[0]}" stroke="#090d1c" stroke-width="0.8"/>`;
                    s += `<polygon points="${bx},${by} ${bx+dx},${by+dy} ${bx+barW+dx},${by+dy} ${bx+barW},${by}" fill="#ffffff" opacity="0.45"/>`;
                    s += `<polygon points="${bx+barW},${by} ${bx+barW+dx},${by+dy} ${bx+barW+dx},${by+bh+dy} ${bx+barW},${by+bh}" fill="${pair[1]}"/>`;
                    s += `<text x="${bx + barW/2 + 4}" y="${by + dy - 4}" text-anchor="middle" font-size="10.5" font-weight="800" fill="#ffffff">${val}</text>`;
                });
            });
            datasets.forEach((ds, dIdx) => {
                const topCol = colors[dIdx % colors.length][0];
                const legX = 72 + dIdx * 175;
                s += `<rect x="${legX}" y="${H - 34}" width="162" height="22" rx="11" fill="rgba(15,23,42,0.9)" stroke="${topCol}" stroke-width="1.2"/>`;
                s += `<circle cx="${legX + 12}" cy="${H - 23}" r="5" fill="${topCol}"/>`;
                s += `<text x="${legX + 24}" y="${H - 19}" font-size="11" font-weight="700" fill="#f8fafc">${escapeHtml(String(ds.label).slice(0, 18))}</text>`;
            });
            s += `</svg>`;
            return s;
        }


        function renderChart(base64Data, chartData) {
            const container = document.getElementById('chart-section');
            if (chartData && Array.isArray(chartData.before) && chartData.before.length > 0 && Array.isArray(chartData.after) && chartData.after.length > 0) {
                container.innerHTML = build3DIsometricWritingMap(chartData);
                return;
            }
            if (chartData && ((Array.isArray(chartData.stages) && chartData.stages.length > 0) || (Array.isArray(chartData.steps) && chartData.steps.length > 0))) {
                container.innerHTML = build3DIsometricFlowChart(chartData);
                return;
            }
            const universal3D = buildUniversal3DWritingChart(chartData);
            if (universal3D) {
                container.innerHTML = universal3D;
                return;
            }
            if (base64Data && base64Data.length > 100) {
                let imgSrc = base64Data.startsWith('data:image') ? base64Data : 'data:image/png;base64,' + base64Data;
                container.innerHTML = '<div style="perspective:1100px;width:100%;"><img src="' + imgSrc + '" alt="Task 1 Chart" onclick="openChartFullscreen(this.src)" style="transform:perspective(1100px) rotateX(2deg);box-shadow:0 20px 45px rgba(0,0,0,0.55),0 0 24px rgba(56,189,248,0.28);border:2px solid rgba(129,140,248,0.45);transition:transform 0.3s ease;" onmouseover="this.style.transform=\'perspective(1100px) rotateX(0deg) scale(1.02)\'" onmouseout="this.style.transform=\'perspective(1100px) rotateX(2deg)\'" onerror="this.style.display=\'none\';showChartError();"></div>';
                return;
            }
            if (chartData && chartData.labels && chartData.values) {
                let tableHtml = '<div style="overflow-x:auto;max-width:100%;"><table style="width:100%;border-collapse:collapse;margin:10px 0;font-size:14px;"><thead><tr style="background:#1a3a5c;color:white;"><th style="padding:8px;border:1px solid #ddd;">Category</th><th style="padding:8px;border:1px solid #ddd;">Value</th></tr></thead><tbody>';
                chartData.labels.forEach((label, i) => {
                    tableHtml += '<tr><td style="padding:8px;border:1px solid #ddd;">' + escapeHtml(label) + '</td><td style="padding:8px;border:1px solid #ddd;">' + (chartData.values[i] || '') + '</td></tr>';
                });
                tableHtml += '</tbody></table></div><p style="font-size:13px;color:#888;">📊 Chart data shown as table (image not available).</p>';
                container.innerHTML = tableHtml;
                return;
            }
            container.innerHTML = '<div class="chart-placeholder"><div class="icon">📊</div><p><strong>No chart provided</strong></p></div>';
        }


        function showChartError() {
            document.getElementById('chart-section').innerHTML = '<div style="background:#fff3cd;color:#856404;padding:20px;border-radius:8px;">⚠️ Chart could not be loaded. Proceed with the prompt.</div>';
        }

        // ─── Prompt helpers ───
        function getPrompt(obj) {
            if (!obj || typeof obj !== 'object') return null;
            for (const k of ['prompt', 'question', 'text', 'statement', 'topic', 'content', 'instructions']) {
                if (obj[k] && typeof obj[k] === 'string' && obj[k].length > 0) return obj[k];
            }
            return null;
        }

        function extractTaskData(data) {
            const possibleKeys = ['test', 'test_data', 'data', 'result', 'payload', 'content'];
            let extracted = null;
            for (const key of possibleKeys) {
                if (data[key] && typeof data[key] === 'object') { extracted = data[key]; break; }
            }
            if (!extracted) extracted = data;

            let t1 = extracted.task1 || data.task1 || null;
            let t2 = extracted.task2 || data.task2 || null;
            if (!t1) {
                for (const key in extracted) {
                    if (extracted[key] && typeof extracted[key] === 'object' && getPrompt(extracted[key])) { t1 = extracted[key]; break; }
                }
            }
            if (!t2) {
                for (const key in extracted) {
                    if (extracted[key] && typeof extracted[key] === 'object' && getPrompt(extracted[key]) && extracted[key] !== t1) { t2 = extracted[key]; break; }
                }
            }
            return { task1: t1, task2: t2 };
        }

        function renderTestData() {
            if (!task1Data) task1Data = { prompt: 'Task 1 prompt not available', chart_base64: '', chart_data: {} };
            if (!task2Data) task2Data = { prompt: 'Task 2 prompt not available' };
            const p1 = getPrompt(task1Data) || task1Data.question || task1Data.text || 'Summarise the information by selecting and reporting the main features.';
            const p2 = getPrompt(task2Data) || task2Data.question || task2Data.text || 'Write an essay on the given topic.';
            document.getElementById('task1-prompt-text').textContent = p1;
            document.getElementById('task2-prompt-text').textContent = p2;
            const imgSrc = task1Data.chart_base64 || task1Data.chart_image_url || task1Data.chart_url || task1Data.image_url || (task1Data.chart_data && (task1Data.chart_data.chart_base64 || task1Data.chart_data.image_url)) || '';
            const cData = task1Data.chart_data || (task1Data.type ? task1Data : {});
            renderChart(imgSrc, cData);
        }

        // ─── Draft management ───
        function clearDrafts() {
            if (!confirm('Clear both textareas and any saved draft for THIS test from your browser?')) return;
            try {
                localStorage.removeItem(draftKey('t1'));
                localStorage.removeItem(draftKey('t2'));
                sessionStorage.removeItem(timerKey());
            } catch (e) {}
            document.getElementById('task1-essay').value = '';
            document.getElementById('task2-essay').value = '';
            updateWordStats('task1-essay', 'task1-word-count', 'task1-word-status', 'task1-stats', 'sidebar-t1', 'chip-t1', 'sb-t1-words', 'sb-t1-bar', WORD_LIMITS.task1);
            updateWordStats('task2-essay', 'task2-word-count', 'task2-word-status', 'task2-stats', 'sidebar-t2', 'chip-t2', 'sb-t2-words', 'sb-t2-bar', WORD_LIMITS.task2);
            showStatusBanner('🗑️ Local drafts cleared.', 'info');
        }

        function restoreDraftsIfAny() {
            try {
                const t1 = localStorage.getItem(draftKey('t1'));
                const t2 = localStorage.getItem(draftKey('t2'));
                if (t1) { document.getElementById('task1-essay').value = t1; }
                if (t2) { document.getElementById('task2-essay').value = t2; }
            } catch (e) {}
            updateWordStats('task1-essay', 'task1-word-count', 'task1-word-status', 'task1-stats', 'sidebar-t1', 'chip-t1', 'sb-t1-words', 'sb-t1-bar', WORD_LIMITS.task1);
            updateWordStats('task2-essay', 'task2-word-count', 'task2-word-status', 'task2-stats', 'sidebar-t2', 'chip-t2', 'sb-t2-words', 'sb-t2-bar', WORD_LIMITS.task2);
        }

        function startAutoSave() {
            if (autoSaveInterval) clearInterval(autoSaveInterval);
            autoSaveInterval = setInterval(() => {
                try {
                    const t1 = document.getElementById('task1-essay').value;
                    const t2 = document.getElementById('task2-essay').value;
                    if (t1) localStorage.setItem(draftKey('t1'), t1);
                    if (t2) localStorage.setItem(draftKey('t2'), t2);
                    showAutosaveIndicator();
                } catch (e) {}
            }, 30000);
        }

        function stopAutoSave() {
            if (autoSaveInterval) { clearInterval(autoSaveInterval); autoSaveInterval = null; }
        }

        function updateTestIdChip() {
            const chip = document.getElementById('test-id-chip');
            if (currentTestId != null) {
                chip.textContent = 'Test #' + currentTestId;
                chip.style.display = 'inline-block';
            } else {
                chip.style.display = 'none';
            }
            const readyChip = document.getElementById('ready-test-id-chip');
            if (readyChip) {
                if (currentTestId != null) {
                    readyChip.textContent = 'Test #' + currentTestId;
                    readyChip.style.display = 'inline-block';
                } else {
                    readyChip.style.display = 'none';
                }
            }
        }

        function updateSourceBadge() {
            const badge = document.getElementById('ready-pool-badge');
            if (!badge) return;
            if (currentSource === 'pool') {
                badge.textContent = '⚡ Fast load';
                badge.className = 'pool-badge';
                badge.style.display = 'inline-block';
            } else if (currentSource === 'generated' || currentSource === 'on_demand') {
                badge.textContent = '🆕 Fresh';
                badge.className = 'pool-badge generated';
                badge.style.display = 'inline-block';
            } else {
                badge.style.display = 'none';
            }
        }

        // ─── Timer ───
        function startTimer() {
            if (timerInterval) clearInterval(timerInterval);
            try {
                const saved = sessionStorage.getItem(timerKey());
                if (saved !== null) {
                    const parsed = parseInt(saved, 10);
                    if (!isNaN(parsed) && parsed > 0 && parsed <= TIME_LIMIT_SECONDS) timeLeft = parsed;
                }
            } catch (e) {}
            updateTimerDisplay();

            timerInterval = setInterval(() => {
                timeLeft--;
                try { sessionStorage.setItem(timerKey(), String(timeLeft)); } catch (e) {}
                updateTimerDisplay();
                checkTimerWarnings();

                if (timeLeft <= 0) {
                    if (!_graceUsed && GRACE_SECONDS > 0 && _isMidWriting()) {
                        _graceUsed = true;
                        timeLeft = GRACE_SECONDS;
                        Toast.show('⏳ +' + (GRACE_SECONDS/60) + ' min grace added — please finish soon', 'warning', 8000);
                        document.getElementById('timer-box').classList.add('grace');
                        try { sessionStorage.setItem(timerKey(), String(timeLeft)); } catch (e) {}
                        return;
                    }
                    clearInterval(timerInterval);
                    timerInterval = null;
                    Toast.show('⏰ Time is up — submitting automatically', 'warning', 6000);
                    isAutoSubmitting = true;
                    submitTest();
                }
            }, 1000);
        }

        function checkTimerWarnings() {
            const warnings = [
                { at: 600, key: '10min', msg: '⏱️ 10 minutes remaining' },
                { at: 300, key: '5min', msg: '⏱️ 5 minutes remaining' },
                { at: 60, key: '1min', msg: '⚠️ 1 minute remaining!' },
            ];
            for (const w of warnings) {
                if (timeLeft === w.at && !timerWarningsShown.has(w.key)) {
                    timerWarningsShown.add(w.key);
                    Toast.show(w.msg, w.at === 60 ? 'error' : 'warning', 6000);
                }
            }
        }

        function _isMidWriting() {
            const t1 = document.getElementById('task1-essay');
            const t2 = document.getElementById('task2-essay');
            return (t1 && t1.value.trim().length > 20) || (t2 && t2.value.trim().length > 20);
        }

        function updateTimerDisplay() {
            const m = Math.floor(Math.max(0, timeLeft) / 60);
            const s = Math.max(0, timeLeft) % 60;
            document.getElementById('timer-display').textContent = String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');

            const box = document.getElementById('timer-box');
            box.classList.remove('warning', 'expired', 'grace');
            if (_graceUsed) box.classList.add('grace');
            else if (timeLeft <= 60) box.classList.add('expired');
            else if (timeLeft <= 300) box.classList.add('warning');
        }

        // ─── Pool-aware init with time-based retry ───
        async function initializeNewTest() {
            showScreen('preparing-screen');
            startPrepTimer();
            const _pm = document.getElementById('prep-message');
            if (_pm) _pm.textContent = '🤖 Generating fresh IELTS Task 1 visual chart & Task 2 essay topic with AI...';

            try {
                const forceNew = !!document.getElementById('force-new-check')?.checked;
                const autoGenerate = document.getElementById('auto-gen-check') ? document.getElementById('auto-gen-check').checked : true;
                const preserveUserEssay = document.getElementById('preserve-essay-check') ? document.getElementById('preserve-essay-check').checked : true;

                let url = '/writing/start?difficulty=easy&from_full_test=' + IS_FROM_FULL_TEST;
                url += '&force_new=' + forceNew;
                url += '&auto_generate=' + autoGenerate;
                url += '&preserve_user_essay=' + preserveUserEssay;
                if (RETAKE) { url = url.replace('&force_new=true', '&force_new=false') + '&retake=true&force_new=false'; }
                if (FORCE_NEW_URL) url += '&force_new=true';
                if (RESUME_ID && !RETAKE) url += '&resume=' + encodeURIComponent(RESUME_ID);

                let data = null;
                const startTime = Date.now();
                let attempt = 0;
                const maxSec = Math.floor(POOL_MAX_WAIT_MS / 1000);

                while (true) {
                    attempt++;
                    const elapsedMs = Date.now() - startTime;
                    const elapsedSec = Math.floor(elapsedMs / 1000);

                    if (elapsedMs > POOL_MAX_WAIT_MS) {
                        throw new Error(`Test generation took longer than ${maxSec}s. Please refresh.`);
                    }

                    let response;
                    try {
                        response = await fetch(url, {
                            method: 'GET',
                            credentials: 'same-origin',
                            headers: { 'X-CSRF-Token': getCsrfToken() }
                        });
                    } catch (netErr) {
                        if (attempt % 5 === 0) console.warn(`Network error attempt ${attempt}`);
                        setPrepStatus(`⚠️ Network error — retrying… (${elapsedSec}s)`);
                        await new Promise(r => setTimeout(r, 1000));
                        continue;
                    }

                    if (response.status === 402) {
                        let errData = {};
                        try { errData = await response.json(); } catch (e) {}
                        stopPrepTimer();
                        redirectToSubscription(errData);
                        return;
                    }
                    if (response.status === 401) { window.location.href = '/login'; return; }

                    if (response.status === 202) {
                        let waitData = {};
                        try { waitData = await response.json(); } catch (e) {}
                        const waitSec = Math.max(1, parseInt(waitData.retry_after || POOL_RETRY_WAIT, 10));
                        const prepMsg = document.getElementById('prep-message');
                        if (prepMsg) prepMsg.textContent = '⏳ Another student is generating a test. Retrying automatically…';
                        setPrepStatus(`⏳ Waiting... ${elapsedSec}s / ${maxSec}s (attempt ${attempt})`);
                        await new Promise(r => setTimeout(r, waitSec * 1000));
                        continue;
                    }

                    if (response.status === 503) {
                        let errData = {};
                        try { errData = await response.json(); } catch (e) {}
                        if (errData.source === 'exhausted') throw new Error('Test pool is temporarily full. Try again in a few minutes.');
                        throw new Error(errData.error || 'Test generation failed. Please try again.');
                    }

                    if (response.status >= 500) {
                        setPrepStatus(`⚠️ Server busy — retrying… (${elapsedSec}s)`);
                        await new Promise(r => setTimeout(r, POOL_500_WAIT * 1000));
                        continue;
                    }

                    if (!response.ok) throw new Error('Server error: ' + response.status);

                    data = await response.json();
                    break;
                }

                if (!data) throw new Error('No response from server.');
                console.log('✅ Success after', attempt, 'attempts,', Math.floor((Date.now() - startTime)/1000), 's');
                console.log('📦 Source:', data.source, '| pool_id:', data._pool_id);

                if (data.error || data.success === false) throw new Error(data.error || 'Failed to generate test');

                currentPoolId = data._pool_id || null;
                currentSource = data.source || null;
                if (currentPoolId != null) {
                    try { sessionStorage.setItem(poolIdKey(), String(currentPoolId)); } catch (e) {}
                }

                if (data.source === 'pool') {
                    const prepMsg = document.getElementById('prep-message');
                    if (prepMsg) prepMsg.textContent = '⚡ Loaded from test pool — starting immediately…';
                }

                currentTestId = (data.test_id != null) ? data.test_id : null;
                resumeSessionId = data.session_id || null;
                updateTestIdChip();

                let resumeTask1Essay = '';
                let resumeTask2Essay = '';

                if (data.resumed === true) {
                    const testData = data.test_data || data;
                    task1Data = testData.task1;
                    task2Data = testData.task2;
                    const answers = data.answers_so_far || {};
                    resumeTask1Essay = answers.task1_essay || '';
                    resumeTask2Essay = answers.task2_essay || '';
                } else if (data.retake === true) {
                    const ext = (typeof extractTaskData === 'function') ? extractTaskData(data) : {};
                    task1Data = data.task1 || ext.task1 || (data.test_data && data.test_data.task1) || {};
                    task2Data = data.task2 || ext.task2 || (data.test_data && data.test_data.task2) || {};
                } else {
                    const { task1, task2 } = extractTaskData(data);
                    if (!task1 || !task2) throw new Error('Invalid test data');
                    task1Data = task1;
                    task2Data = task2;
                }

                stopPrepTimer();
                renderReadyScreen(data.resumed === true, resumeTask1Essay, resumeTask2Essay, data.retake === true);

            } catch (error) {
                console.error('Failed:', error);
                stopPrepTimer();
                const prepTitle = document.getElementById('prep-title');
                const prepMsg = document.getElementById('prep-message');
                const prepHint = document.querySelector('.prep-hint');
                const prepIcon = document.querySelector('.prep-icon');
                if (prepTitle) prepTitle.textContent = 'Failed to prepare test';
                if (prepMsg) prepMsg.textContent = error.message || 'Unknown error';
                if (prepIcon) prepIcon.textContent = '⚠️';
                setPrepStatus('Please retry');
                if (prepHint) {
                    prepHint.innerHTML = '<button onclick="location.reload()" style="padding:10px 25px;background:#1a3a5c;color:white;border:none;border-radius:8px;cursor:pointer;font-weight:600;margin-right:10px;">🔄 Retry</button><button onclick="window.location.href=\'/dashboard\'" style="padding:10px 25px;background:white;color:#1a3a5c;border:2px solid #1a3a5c;border-radius:8px;cursor:pointer;font-weight:600;">📊 Dashboard</button>';
                }
            }
        }

        function renderReadyScreen(isResume, t1Essay, t2Essay, isRetake) {
            const ps = document.getElementById('preparing-screen');
            const rs = document.getElementById('ready-screen');
            if (ps) ps.style.setProperty('display', 'none', 'important');
            if (rs) rs.style.setProperty('display', 'block', 'important');
            const t1Prompt = getPrompt(task1Data) || 'Task 1 prompt not available';
            const t2Prompt = getPrompt(task2Data) || 'Task 2 prompt not available';

            document.getElementById('ready-task1-text').textContent = t1Prompt.length > 240 ? t1Prompt.slice(0, 240) + '…' : t1Prompt;
            document.getElementById('ready-task2-text').textContent = t2Prompt.length > 240 ? t2Prompt.slice(0, 240) + '…' : t2Prompt;

            const hero = document.querySelector('.ready-hero');
            if (hero) {
                const h1 = hero.querySelector('h1');
                const p = hero.querySelector('p');
                if (isRetake) {
                    if (h1) h1.textContent = 'Retake Ready';
                    if (p) p.innerHTML = 'You are retaking your previous writing test. Click <strong>Start Writing Test</strong>.';
                } else if (isResume) {
                    if (h1) h1.textContent = 'Resumed Session Ready';
                    if (p) p.innerHTML = 'Your previous session was restored. Click <strong>Start Writing Test</strong> to continue.';
                }
            }

            updateSourceBadge();
            window.__resumeTask1Essay = t1Essay || '';
            window.__resumeTask2Essay = t2Essay || '';
            showScreen('ready-screen');
        }

        function startWritingTest() {
            if (testStarted) return;
            testStarted = true;
            const rs = document.getElementById('ready-screen');
            const ts = document.getElementById('test-screen');
            if (rs) rs.style.setProperty('display', 'none', 'important');
            if (ts) ts.style.setProperty('display', 'block', 'important');
            if (typeof showScreen === 'function') showScreen('test-screen');
            renderTestData();

            const t1Essay = window.__resumeTask1Essay || '';
            const t2Essay = window.__resumeTask2Essay || '';
            if (t1Essay) document.getElementById('task1-essay').value = t1Essay;
            if (t2Essay) document.getElementById('task2-essay').value = t2Essay;
            if (!t1Essay && !t2Essay) restoreDraftsIfAny();
            else {
                updateWordStats('task1-essay', 'task1-word-count', 'task1-word-status', 'task1-stats', 'sidebar-t1', 'chip-t1', 'sb-t1-words', 'sb-t1-bar', WORD_LIMITS.task1);
                updateWordStats('task2-essay', 'task2-word-count', 'task2-word-status', 'task2-stats', 'sidebar-t2', 'chip-t2', 'sb-t2-words', 'sb-t2-bar', WORD_LIMITS.task2);
            }

            setupWordCounters();
            startAutoSave();
            startTimer();
            showPage(1);

            Toast.show('✅ Test started — good luck!', 'success', 3000);
        }

        // ─── Submit modal ───
        function openSubmitModal() {
            const w1 = countWords(document.getElementById('task1-essay').value);
            const w2 = countWords(document.getElementById('task2-essay').value);

            document.getElementById('modal-t1-words').textContent = w1;
            document.getElementById('modal-t2-words').textContent = w2;

            const t1Stat = document.getElementById('modal-t1-stat');
            const t2Stat = document.getElementById('modal-t2-stat');
            t1Stat.className = 'modal-stat ' + (w1 >= WORD_LIMITS.task1.min ? 'good' : (w1 > 0 ? 'warn' : 'bad'));
            t2Stat.className = 'modal-stat ' + (w2 >= WORD_LIMITS.task2.min ? 'good' : (w2 > 0 ? 'warn' : 'bad'));

            const warning = document.getElementById('modal-warning');
            const warnings = [];
            if (w1 < WORD_LIMITS.task1.min) warnings.push(`Task 1 has only ${w1} words (need 150+)`);
            if (w2 < WORD_LIMITS.task2.min) warnings.push(`Task 2 has only ${w2} words (need 250+)`);
            if (warnings.length > 0) {
                warning.style.display = 'block';
                warning.innerHTML = '⚠️ <strong>Word count below minimum:</strong><br>' + warnings.join('<br>');
            } else {
                warning.style.display = 'none';
            }

            document.getElementById('submit-modal').classList.add('show');
        }

        function closeSubmitModal() {
            document.getElementById('submit-modal').classList.remove('show');
        }

        function confirmSubmit() {
            closeSubmitModal();
            submitTest();
        }

        // ─── Submit test ───
        async function submitTest() {
            if (isSubmitting) return;
            const t1 = document.getElementById('task1-essay').value.trim();
            const t2 = document.getElementById('task2-essay').value.trim();

            // Allow submitting even with 0 words

            isSubmitting = true;
            let ov = document.getElementById('sp-writing-submitting-overlay');
            if (!ov) {
                ov = document.createElement('div');
                ov.id = 'sp-writing-submitting-overlay';
                ov.innerHTML = '<div style="position:fixed;left:0;right:0;height:3px;background:linear-gradient(90deg,transparent,#38bdf8,#34d399,#38bdf8,transparent);box-shadow:0 0 22px #38bdf8;animation:spWriteScan 2.6s ease-in-out infinite;"></div>' +
                    '<div style="max-width:480px;width:100%;text-align:center;background:linear-gradient(155deg,rgba(15,23,42,0.96),rgba(30,27,75,0.94));border:1.5px solid rgba(56,189,248,0.5);border-radius:28px;padding:34px 28px;box-shadow:0 28px 80px rgba(0,0,0,0.75),0 0 40px rgba(56,189,248,0.25);">' +
                        '
                        '<div style="font-size:12px;font-weight:900;letter-spacing:1px;color:#38bdf8;margin-bottom:6px;">SELTAI AI EXAMINER</div>' +
                        '<h2 style="font-size:23px;font-weight:900;color:#ffffff;margin:0 0 8px;">Evaluating Your Writing...</h2>' +
                        '<p style="font-size:13.5px;color:#cbd5e1;margin:0 0 18px;">Checking Task Achievement, Coherence, Lexical Resource & Grammar...</p>' +
                        '<div style="height:8px;background:rgba(255,255,255,0.1);border-radius:999px;overflow:hidden;">' +
                            '<div style="height:100%;background:linear-gradient(90deg,#38bdf8,#818cf8,#34d399);border-radius:999px;animation:spWriteBar 6s ease-out forwards;"></div>' +
                        '</div>' +
                    '</div>';
                document.body.appendChild(ov);
            }
            ov.classList.add('active');
            clearInterval(timerInterval);
            timerInterval = null;
            stopAutoSave();
            const btn = document.getElementById('submit-btn');
            if (btn) { btn.disabled = true; btn.textContent = '⏳ Submitting...'; }

            const autoGenerate = document.getElementById('auto-gen-check') ? document.getElementById('auto-gen-check').checked : true;
            const preserveUserEssay = document.getElementById('preserve-essay-check') ? document.getElementById('preserve-essay-check').checked : true;

            try {
                const body = {
                    test_id: currentTestId,
                    session_id: resumeSessionId,
                    task1_essay: t1,
                    task2_essay: t2,
                    time_taken: TIME_LIMIT_SECONDS - Math.max(0, timeLeft),
                    is_full_test: IS_FROM_FULL_TEST,
                    task1_chart_data: task1Data?.chart_data || null,
                    task1_chart_base64: task1Data?.chart_base64 || task1Data?.chart_image_url || null,
                    task1_prompt: getPrompt(task1Data) || '',
                    task2_prompt: getPrompt(task2Data) || '',
                    auto_generate: autoGenerate,
                    preserve_user_essay: preserveUserEssay,
                    _pool_id: currentPoolId || null
                };

                const r = await fetch('/writing/submit', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrfToken() },
                    body: JSON.stringify(body)
                });

                if (r.status === 402) {
                    let errData = {};
                    try { errData = await r.json(); } catch (e) {}
                    redirectToSubscription(errData);
                    return;
                }
                if (r.status === 401) { window.location.href = '/login'; return; }
                if (!r.ok) throw new Error('Server error: ' + r.status);
                const d = await r.json();

                try {
                    localStorage.removeItem(draftKey('t1'));
                    localStorage.removeItem(draftKey('t2'));
                    sessionStorage.removeItem(timerKey());
                    sessionStorage.removeItem(poolIdKey());
                } catch (e) {}

                const shouldRedirect = IS_FROM_FULL_TEST || d.is_full_test === true
                    || (typeof d.redirect === 'string' && d.redirect.length > 0);

                if (shouldRedirect) {
                    Toast.show('✅ Writing complete! Redirecting…', 'success');
                    const redirectUrl = (typeof d.redirect === 'string' && d.redirect) ? d.redirect : '/ielts-full-test?completed=writing';
                    setTimeout(() => { window.location.href = redirectUrl; }, 800);
                    return;
                }

                displayResults(d);
            } catch (e) {
                console.error(e);
                Toast.show('❌ Submit failed: ' + e.message, 'error', 6000);
                isSubmitting = false; const _ov = document.getElementById('sp-writing-submitting-overlay'); if (_ov) _ov.classList.remove('active');
                if (btn) {
                    btn.disabled = false;
                    btn.textContent = IS_FROM_FULL_TEST ? '✅ Review & Submit → Finish Full Test' : '✅ Review & Submit';
                }
                startTimer();
                startAutoSave();
            }
        }

        // ─── Results display ───
        function displayResults(r) {
            const _ov = document.getElementById('sp-writing-submitting-overlay');
            if (_ov) { _ov.classList.remove('active'); _ov.remove(); }
            isSubmitting = false;
            const ts = document.getElementById('test-screen');
            const rs = document.getElementById('results-screen');
            if (ts) ts.style.setProperty('display', 'none', 'important');
            if (rs) rs.style.setProperty('display', 'block', 'important');

            const upgraded1IsModel = (typeof r.upgraded1 === 'object' && r.upgraded1 !== null && (r.upgraded1.is_model_essay === true || r.upgraded1.short_response === true));
            const upgraded2IsModel = (typeof r.upgraded2 === 'object' && r.upgraded2 !== null && (r.upgraded2.is_model_essay === true || r.upgraded2.short_response === true));

            let userTask1 = (r.user_task1_band != null) ? r.user_task1_band : (upgraded1IsModel ? 0 : (r.task1_band || 0));
            let userTask2 = (r.user_task2_band != null) ? r.user_task2_band : (upgraded2IsModel ? 0 : (r.task2_band || 0));
            let userOverall = (r.user_overall_band != null) ? r.user_overall_band : ((r.overall_band != null && !upgraded1IsModel && !upgraded2IsModel) ? r.overall_band : Math.round(((Number(userTask1) + 2 * Number(userTask2)) / 3) * 2) / 2);

            document.getElementById('overall-score').textContent = userOverall;
            document.getElementById('task1-score').textContent = userTask1;
            document.getElementById('task2-score').textContent = userTask2;

            if (typeof window.playSeltai5SecReveal === 'function') {
                const rs = document.getElementById('results-screen');
                if (rs) rs.style.setProperty('display', 'none', 'important');
                window.playSeltai5SecReveal(userOverall, 'IELTS Writing Band Score', function() {
                    if (rs) rs.style.setProperty('display', 'block', 'important');
                });
            }

            let h = '';
            if (r.feedback) h += '<div style="margin-bottom:15px;"><strong>💬 Feedback:</strong><br>' + escapeHtml(r.feedback) + '</div>';
            if (r.task1_feedback) h += '<div style="margin-bottom:10px;"><strong>📊 Task 1:</strong> ' + escapeHtml(r.task1_feedback) + '</div>';
            if (r.task2_feedback) h += '<div style="margin-bottom:15px;"><strong>✍️ Task 2:</strong> ' + escapeHtml(r.task2_feedback) + '</div>';

            if (r.upgraded1) {
                const t1essay = typeof r.upgraded1 === 'string' ? r.upgraded1 : (r.upgraded1?.upgraded_essay || r.upgraded1?.model_essay || '');
                h += '<div class="upgraded-box"><h4>' + (upgraded1IsModel ? '📖 Band-Level Model Essay (Task 1)' : '📝 Upgraded Task 1') + '</h4>';
                h += '<div class="question-context"><strong>📊 Original Question:</strong><br>' + escapeHtml(getPrompt(task1Data) || r.task1_prompt || '') + '</div>';
                h += '<div class="essay-content">' + escapeHtml(t1essay) + '</div></div>';
            }

            if (r.upgraded2) {
                const t2essay = typeof r.upgraded2 === 'string' ? r.upgraded2 : (r.upgraded2?.upgraded_essay || r.upgraded2?.model_essay || '');
                h += '<div class="upgraded-box"><h4>' + (upgraded2IsModel ? '📖 Band-Level Model Essay (Task 2)' : '📝 Upgraded Task 2') + '</h4>';
                h += '<div class="question-context"><strong>✍️ Original Question:</strong><br>' + escapeHtml(getPrompt(task2Data) || r.task2_prompt || '') + '</div>';
                h += '<div class="essay-content">' + escapeHtml(t2essay) + '</div></div>';
            }

            document.getElementById('feedback-content').innerHTML = h || '<p>Test submitted.</p>';
            window.scrollTo({ top: 0, behavior: 'smooth' });
        }

        function escapeHtml(t) {
            if (!t) return '';
            const d = document.createElement('div');
            d.textContent = t;
            return d.innerHTML;
        }

        // ─── Anti-cheat: tab switch detection ───
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'hidden' && testStarted && !isSubmitting) {
                tabSwitchCount++;
                if (tabSwitchCount === 3) {
                    Toast.show('⚠️ Warning: Tab switches detected. Please stay on this page.', 'warning', 8000);
                } else if (tabSwitchCount === 5) {
                    Toast.show('⚠️ Final warning: Frequent tab switches detected.', 'error', 8000);
                }
            }
        });

        // ─── Keyboard shortcuts ───
        document.addEventListener('keydown', (e) => {
            // Ctrl+S = save draft
            if ((e.ctrlKey || e.metaKey) && e.key === 's') {
                e.preventDefault();
                try {
                    const t1 = document.getElementById('task1-essay').value;
                    const t2 = document.getElementById('task2-essay').value;
                    if (t1) localStorage.setItem(draftKey('t1'), t1);
                    if (t2) localStorage.setItem(draftKey('t2'), t2);
                    showAutosaveIndicator();
                    Toast.show('💾 Draft saved', 'success', 2000);
                } catch (err) {}
                return;
            }
            // Ctrl+Enter = open submit modal (if on last page)
            if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                if (testStarted && !isSubmitting) {
                    e.preventDefault();
                    if (currentPage === 2) openSubmitModal();
                }
            }
            // Escape = close modal
            if (e.key === 'Escape') closeSubmitModal();
        });

        // ─── Before unload protection ───
        window.addEventListener('beforeunload', function(e) {
            const t1 = document.getElementById('task1-essay')?.value?.trim();
            const t2 = document.getElementById('task2-essay')?.value?.trim();
            if (testStarted && (t1 || t2) && !isSubmitting) e.preventDefault();
        });

        // ─── Init ───
        function _bootWritingPage() {
            if (window.__writingBooted) return;
            window.__writingBooted = true;
            try {
                const savedFont = localStorage.getItem('writing_font_size');
                if (savedFont) setFontSize(savedFont);
            } catch (e) {}
            applyFullTestMode();
            applyRetakeMode();
            initializeNewTest();
        }
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', _bootWritingPage);
        } else {
            _bootWritingPage();
        }
    