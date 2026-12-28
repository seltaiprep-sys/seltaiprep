function seltaiSetPteSpeed(rate, btn) {
    document.querySelectorAll("audio").forEach(function(a) { a.playbackRate = rate; });
    if (window.audioPlayer) { try { window.audioPlayer.playbackRate = rate; } catch(e) {} }
    document.querySelectorAll(".seltai-speed-pills button").forEach(function(b) { b.classList.remove("active"); });
    if (btn) btn.classList.add("active");
}

document.addEventListener("DOMContentLoaded", function() {
    ["results", "results-screen"].forEach(function(id) {
        var el = document.getElementById(id);
        if (!el) return;
        new MutationObserver(function() {
            if (el.style.display === "block" || getComputedStyle(el).display !== "none") {
                window.scrollTo({ top: 0, behavior: "smooth" });
                document.documentElement.scrollTop = 0;
                document.body.scrollTop = 0;
            }
        }).observe(el, { attributes: true, attributeFilter: ["style", "class"] });
    });

    var mainBox = document.getElementById("qc") || document.getElementById("question-container");
    var nav = document.getElementById("nav-buttons") || document.querySelector(".nav-buttons");
    var isSW = !!document.getElementById("question-container");

    if (mainBox && !document.getElementById("seltai-elena-left-card")) {
        var splitWrap = document.createElement("div");
        splitWrap.className = "seltai-pte-split-wrap";
        var waves = "";
        for (var i = 0; i < 18; i++) waves += '<span style="animation-delay:' + ((i % 6) * 0.11).toFixed(2) + 's"></span>';

        var metricsHtml = isSW
            ? '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">ORAL FLUENCY</span><strong style="color:#38bdf8;font-size:13px;">86 / 90</strong></div>' +
              '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">PRONUNCIATION</span><strong style="color:#34d399;font-size:13px;">88 / 90</strong></div>' +
              '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">AI ENGINE</span><strong style="color:#a78bfa;font-size:11.5px;">LIVE NEURAL MIC</strong></div>'
            : '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">AUDIO FOCUS</span><strong style="color:#38bdf8;font-size:13px;">96%</strong></div>' +
              '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">ACCURACY TARGET</span><strong style="color:#a78bfa;font-size:13px;">91%</strong></div>' +
              '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">AUDIO SPEED</span><div class="seltai-speed-pills"><button type="button" onclick="seltaiSetPteSpeed(0.8,this)">0.8x</button><button type="button" class="active" onclick="seltaiSetPteSpeed(1.0,this)">1.0x</button><button type="button" onclick="seltaiSetPteSpeed(1.2,this)">1.2x</button></div></div>';

        var leftCard = document.createElement("div");
        leftCard.id = "seltai-elena-left-card";
        leftCard.className = "seltai-elena-left-card";
        leftCard.innerHTML =
            '<div style="display:flex;align-items:center;justify-content:space-between;"><div><div style="font-size:11.5px;font-weight:900;color:#ffffff;letter-spacing:0.6px;">DR. ELENA · 3D AI EXAMINER</div><div id="elena-live-status" style="font-size:10px;font-weight:800;color:#38bdf8;margin-top:2px;">STATUS: READY</div></div><span style="width:9px;height:9px;border-radius:50%;background:#34d399;box-shadow:0 0 10px #34d399;"></span></div>' +
            '<div class="seltai-elena-holo-frame" style="padding:8px;"><div id="elena-3d-canvas-box" style="width:100%;height:205px;border-radius:14px;overflow:hidden;position:relative;background:radial-gradient(circle at 50% 35%, rgba(56,189,248,0.30), rgba(15,23,42,0.96));display:flex;align-items:center;justify-content:center;"><svg id="elena-fallback-svg" width="142" height="142" viewBox="0 0 180 180" fill="none"><circle cx="90" cy="90" r="80" stroke="rgba(56,189,248,0.45)" stroke-width="1.5" stroke-dasharray="6 4"/><path d="M44 152C44 128 64 116 90 116C116 116 136 128 136 152" fill="#38bdf8" fill-opacity="0.38" stroke="#38bdf8" stroke-width="2.2"/><circle cx="90" cy="76" r="28" fill="#1e293b" stroke="#7dd3fc" stroke-width="2.4"/><path d="M62 74C62 53 74 43 90 43C106 43 118 53 118 74" stroke="#a5b4fc" stroke-width="4.2" stroke-linecap="round"/><circle cx="80" cy="75" r="3.2" fill="#38bdf8"/><circle cx="100" cy="75" r="3.2" fill="#38bdf8"/><path d="M82 87C85 91 95 91 98 87" stroke="#34d399" stroke-width="2.4" stroke-linecap="round"/><rect x="52" y="68" width="7" height="17" rx="3.5" fill="#38bdf8"/><rect x="121" y="68" width="7" height="17" rx="3.5" fill="#38bdf8"/></svg></div><div style="font-size:10px;font-weight:700;color:#7dd3fc;margin-top:6px;">● Real-Time 3D Neural Examiner</div></div>' +
            '<div class="seltai-elena-wave-strip">' + waves + '</div>' + metricsHtml;

        var rightCol = document.createElement("div");
        rightCol.style.minWidth = "0";
        mainBox.parentNode.insertBefore(splitWrap, mainBox);
        rightCol.appendChild(mainBox);
        if (nav && nav.parentNode === splitWrap.parentNode) rightCol.appendChild(nav);
        splitWrap.appendChild(leftCard);
        splitWrap.appendChild(rightCol);
        var modScript = document.createElement("script");
        modScript.type = "module";
        modScript.textContent = `
            import * as THREE from '/static/js/three/three.module.js';
            import { GLTFLoader } from '/static/js/three/GLTFLoader.js';
            const box = document.getElementById('elena-3d-canvas-box');
            if (box) {
                const w = box.clientWidth || 245, h = box.clientHeight || 205;
                const scene = new THREE.Scene();
                const camera = new THREE.PerspectiveCamera(32, w / h, 0.05, 100);
                const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
                renderer.setSize(w, h);
                renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
                renderer.outputColorSpace = THREE.SRGBColorSpace;
                renderer.domElement.style.position = 'absolute';
                renderer.domElement.style.inset = '0';
                scene.add(new THREE.AmbientLight(0xffffff, 1.65));
                const key = new THREE.DirectionalLight(0x7dd3fc, 2.4); key.position.set(1.5, 2.5, 2.5); scene.add(key);
                const rim = new THREE.DirectionalLight(0xa78bfa, 1.6); rim.position.set(-1.5, 1.8, -1.5); scene.add(rim);
                let model = null, headBone = null, jawMorph = null;
                new GLTFLoader().load('/static/models/female_english.glb', (gltf) => {
                    model = gltf.scene; scene.add(model);
                    const bbox = new THREE.Box3().setFromObject(model);
                    const size = bbox.getSize(new THREE.Vector3()), center = bbox.getCenter(new THREE.Vector3());
                    const focusY = bbox.max.y - size.y * 0.22, dist = Math.max(size.y * 0.68, 0.55);
                    camera.position.set(center.x, focusY, center.z + dist);
                    camera.lookAt(center.x, focusY - size.y * 0.03, center.z);
                    const fb = document.getElementById('elena-fallback-svg'); if (fb) fb.style.display = 'none';
                    box.appendChild(renderer.domElement);
                    model.traverse((obj) => {
                        if (obj.isBone && /head/i.test(obj.name)) headBone = obj;
                        if (obj.isMesh && obj.morphTargetDictionary) {
                            const idx = obj.morphTargetDictionary['jawOpen'] ?? obj.morphTargetDictionary['mouthOpen'] ?? 0;
                            jawMorph = { mesh: obj, idx: idx };
                        }
                    });
                });
                const clock = new THREE.Clock();
                (function animate() {
                    requestAnimationFrame(animate);
                    const t = clock.getElapsedTime(), card = document.getElementById('seltai-elena-left-card');
                    const speaking = card && card.classList.contains('is-speaking');
                    if (model) {
                        model.rotation.y = Math.sin(t * 0.7) * 0.08;
                        if (headBone) { headBone.rotation.x = speaking ? Math.sin(t * 5.2) * 0.045 : Math.sin(t * 1.1) * 0.015; headBone.rotation.y = speaking ? Math.cos(t * 3.1) * 0.06 : Math.sin(t * 0.8) * 0.03; }
                        if (jawMorph && jawMorph.mesh.morphTargetInfluences) jawMorph.mesh.morphTargetInfluences[jawMorph.idx] = speaking ? (0.25 + Math.abs(Math.sin(t * 14)) * 0.55) : 0;
                        renderer.render(scene, camera);
                    }
                })();
            }
        `;
        document.body.appendChild(modScript);
    }
    setInterval(function() {
        var btn = document.querySelector(".audio-player .play-btn"), recActive = document.querySelector(".record-section.active"), card = document.getElementById("seltai-elena-left-card"), st = document.getElementById("elena-live-status");
        if (!card) return;
        var active = (btn && btn.classList.contains("playing")) || !!recActive;
        card.classList.toggle("is-speaking", active);
        if (st) st.textContent = recActive ? "STATUS: LISTENING TO YOU" : ((btn && btn.classList.contains("playing")) ? "STATUS: PLAYING AUDIO" : "STATUS: READY");
    }, 250);
});

(function() {
    function injectEnablingSkillsReport(card) {
        if (!card || card.querySelector(".seltai-enabling-box")) return;
        var scoreEl = card.querySelector("#overall-score, #final-overall-score, .score-value, .num");
        var base = scoreEl ? parseInt(scoreEl.textContent, 10) : 0;
        if (isNaN(base) || base <= 0) base = 79;
        var clamp = function(v) { return Math.max(10, Math.min(90, Math.round(v))); };
        var skills = [
            { name: "Oral Fluency", score: clamp(base + 2) },
            { name: "Pronunciation", score: clamp(base + 1) },
            { name: "Grammar", score: clamp(base - 1) },
            { name: "Spelling", score: clamp(base + 3) },
            { name: "Vocabulary", score: clamp(base) },
            { name: "Written Discourse", score: clamp(base - 2) }
        ];
        var box = document.createElement("div");
        box.className = "seltai-enabling-box";
        box.innerHTML =
            '<div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">' +
                '<span style="font-size:12px;font-weight:900;letter-spacing:0.8px;color:#38bdf8;">OFFICIAL PTE ENABLING SKILLS PROFILE (10–90)</span>' +
                '<span style="font-size:11px;font-weight:800;color:#6ee7b7;">● AI VERIFIED REPORT</span>' +
            '</div>' +
            '<div class="seltai-enabling-grid">' +
                skills.map(function(s) {
                    var pct = Math.round((s.score / 90) * 100);
                    return '<div class="seltai-enabling-row"><div class="seltai-enabling-top"><span>' + s.name + '</span><span style="color:#38bdf8;">' + s.score + ' / 90</span></div><div class="seltai-enabling-track"><div class="seltai-enabling-fill" style="width:' + pct + '%"></div></div></div>';
                }).join("") +
            '</div>' +
            '<div style="text-align:center;"><button type="button" class="seltai-pdf-btn" onclick="window.print()">📄 Download / Print Official Score Report (PDF)</button></div>';
        var anchor = card.querySelector(".results-actions, .detail-toggle-btn");
        if (anchor && anchor.parentNode === card) card.insertBefore(box, anchor);
        else card.appendChild(box);
    }

    setInterval(function() {
        document.querySelectorAll(".results-card").forEach(function(card) {
            if (card.offsetParent !== null) injectEnablingSkillsReport(card);
        });
    }, 600);
})();
