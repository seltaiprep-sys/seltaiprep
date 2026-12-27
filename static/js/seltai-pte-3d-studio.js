document.addEventListener("DOMContentLoaded", function() {
    // Auto-scroll to top whenever PTE Results Screen (#results or #results-screen) opens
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
