document.addEventListener("DOMContentLoaded", function() {
    // 1) Inject Dr. Elena AI Examiner Studio Strip into PTE Test Screens
    var testRoot = document.getElementById("test-screen") || document.querySelector(".test-container, .container");
    if (testRoot && !document.getElementById("seltai-pte-elena-bar")) {
        var bar = document.createElement("div");
        bar.id = "seltai-pte-elena-bar";
        bar.className = "seltai-pte-elena-bar";
        var waves = "";
        for (var i = 0; i < 18; i++) {
            waves += '<span style="animation-delay:' + ((i % 6) * 0.11).toFixed(2) + 's"></span>';
        }
        bar.innerHTML =
            '<div style="display:flex;align-items:center;gap:12px;">' +
                '<div style="width:42px;height:42px;border-radius:50%;background:linear-gradient(135deg,#4f46e5,#0ea5e9);display:flex;align-items:center;justify-content:center;font-size:20px;box-shadow:0 0 18px rgba(56,189,248,0.5);">👩‍🏫</div>' +
                '<div>' +
                    '<div style="font-size:13.5px;font-weight:900;color:#ffffff;">DR. ELENA · PTE AI EXAMINER STUDIO</div>' +
                    '<div style="font-size:11.5px;color:#7dd3fc;">● LIVE SCORING · Oral Fluency · Pronunciation · Grammar · Spelling</div>' +
                '</div>' +
            '</div>' +
            '<div style="display:flex;align-items:center;gap:12px;">' +
                '<div class="seltai-pte-waves">' + waves + '</div>' +
                '<span style="background:rgba(16,185,129,0.2);border:1px solid rgba(52,211,153,0.45);color:#6ee7b7;padding:4px 11px;border-radius:999px;font-size:11.5px;font-weight:800;">Target 79+ Ready</span>' +
            '</div>';
        testRoot.prepend(bar);
    }

    // 2) Auto-scroll to top whenever PTE Results Screen (#results or #results-screen) opens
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
});

// Replace plain Play button inside .audio-player with Dr. Elena 3D AI Examiner Voice Pill
(function() {
    function upgradeAudioButtonsToElena() {
        document.querySelectorAll(".audio-player .play-btn").forEach(function(btn) {
            var isPlaying = btn.classList.contains("playing");
            var labelTxt = isPlaying ? "Dr. Elena Speaking…" : "Ask Dr. Elena ▶";
            if (btn.dataset.elenaState === labelTxt) return;
            btn.dataset.elenaState = labelTxt;
            btn.innerHTML = '<span class="elena-btn-avatar">👩‍🏫</span><span>' + labelTxt + '</span>';
        });
    }
    document.addEventListener("DOMContentLoaded", function() {
        upgradeAudioButtonsToElena();
        new MutationObserver(upgradeAudioButtonsToElena).observe(document.body, {
            childList: true, subtree: true, attributes: true, attributeFilter: ["class", "disabled"]
        });
    });
})();
