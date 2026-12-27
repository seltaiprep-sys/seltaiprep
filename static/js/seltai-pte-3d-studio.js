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

    var qc = document.getElementById("qc");
    var nav = document.getElementById("nav-buttons");
    if (qc && !document.getElementById("seltai-elena-left-card")) {
        var splitWrap = document.createElement("div");
        splitWrap.className = "seltai-pte-split-wrap";

        var waves = "";
        for (var i = 0; i < 18; i++) {
            waves += '<span style="animation-delay:' + ((i % 6) * 0.11).toFixed(2) + 's"></span>';
        }

        var leftCard = document.createElement("div");
        leftCard.id = "seltai-elena-left-card";
        leftCard.className = "seltai-elena-left-card";
        leftCard.innerHTML =
            '<div style="display:flex;align-items:center;justify-content:space-between;">' +
                '<div><div style="font-size:12px;font-weight:900;color:#ffffff;letter-spacing:0.6px;">DR. ELENA · AI EXAMINER</div>' +
                '<div id="elena-live-status" style="font-size:10.5px;font-weight:800;color:#38bdf8;margin-top:2px;">STATUS: READY</div></div>' +
                '<span style="width:9px;height:9px;border-radius:50%;background:#34d399;box-shadow:0 0 10px #34d399;"></span>' +
            '</div>' +
            '<div class="seltai-elena-holo-frame">' +
                '<svg width="168" height="168" viewBox="0 0 180 180" fill="none" style="margin:0 auto;display:block;">' +
                    '<defs>' +
                        '<radialGradient id="elenaGlow" cx="50%" cy="50%" r="50%"><stop offset="0%" stop-color="#38bdf8" stop-opacity="0.5"/><stop offset="70%" stop-color="#6366f1" stop-opacity="0.18"/><stop offset="100%" stop-color="#0f172a" stop-opacity="0"/></radialGradient>' +
                        '<linearGradient id="elenaSuit" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#38bdf8"/><stop offset="100%" stop-color="#818cf8"/></linearGradient>' +
                    '</defs>' +
                    '<circle cx="90" cy="90" r="82" fill="url(#elenaGlow)" stroke="rgba(56,189,248,0.45)" stroke-width="1.5" stroke-dasharray="6 4"/>' +
                    '<circle cx="90" cy="90" r="66" stroke="rgba(167,139,250,0.35)" stroke-width="1"/>' +
                    '<path d="M42 154C42 128 64 116 90 116C116 116 138 128 138 154" fill="url(#elenaSuit)" fill-opacity="0.42" stroke="#38bdf8" stroke-width="2.2"/>' +
                    '<circle cx="90" cy="76" r="28" fill="#1e293b" stroke="#7dd3fc" stroke-width="2.4"/>' +
                    '<path d="M62 74C62 53 74 43 90 43C106 43 118 53 118 74" stroke="#a5b4fc" stroke-width="4.2" stroke-linecap="round"/>' +
                    '<circle cx="80" cy="75" r="3.2" fill="#38bdf8"/><circle cx="100" cy="75" r="3.2" fill="#38bdf8"/>' +
                    '<path d="M82 87C85 91 95 91 98 87" stroke="#34d399" stroke-width="2.4" stroke-linecap="round"/>' +
                    '<path d="M58 76C58 55 72 41 90 41C108 41 122 55 122 76" stroke="#38bdf8" stroke-width="3"/>' +
                    '<rect x="52" y="68" width="7" height="17" rx="3.5" fill="#38bdf8"/>' +
                    '<rect x="121" y="68" width="7" height="17" rx="3.5" fill="#38bdf8"/>' +
                    '<path d="M122 83C116 93 104 95 96 94" stroke="#34d399" stroke-width="2.2" stroke-linecap="round"/>' +
                '</svg>' +
                '<div style="font-size:10.5px;font-weight:700;color:#7dd3fc;margin-top:4px;">● Live Audio &amp; Pronunciation AI</div>' +
            '</div>' +
            '<div class="seltai-elena-wave-strip">' + waves + '</div>' +
            '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">AUDIO FOCUS</span><strong style="color:#38bdf8;font-size:14px;">96%</strong></div>' +
            '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">ACCURACY TARGET</span><strong style="color:#a78bfa;font-size:14px;">91%</strong></div>' +
            '<div class="seltai-elena-metric"><span style="color:#94a3b8;font-weight:700;">AUDIO SPEED</span>' +
                '<div class="seltai-speed-pills">' +
                    '<button type="button" onclick="seltaiSetPteSpeed(0.8,this)">0.8x</button>' +
                    '<button type="button" class="active" onclick="seltaiSetPteSpeed(1.0,this)">1.0x</button>' +
                    '<button type="button" onclick="seltaiSetPteSpeed(1.2,this)">1.2x</button>' +
                '</div>' +
            '</div>';

        var rightCol = document.createElement("div");
        rightCol.style.minWidth = "0";
        qc.parentNode.insertBefore(splitWrap, qc);
        rightCol.appendChild(qc);
        if (nav) rightCol.appendChild(nav);
        splitWrap.appendChild(leftCard);
        splitWrap.appendChild(rightCol);
    }

    setInterval(function() {
        var btn = document.querySelector(".audio-player .play-btn");
        var card = document.getElementById("seltai-elena-left-card");
        var st = document.getElementById("elena-live-status");
        if (!btn || !card) return;
        var playing = btn.classList.contains("playing");
        card.classList.toggle("is-speaking", playing);
        if (st) st.textContent = playing ? "STATUS: PLAYING AUDIO" : "STATUS: READY";
    }, 250);
});
