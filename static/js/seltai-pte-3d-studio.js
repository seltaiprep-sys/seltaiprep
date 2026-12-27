document.addEventListener("DOMContentLoaded", function() {
    // 1) Auto-scroll to top whenever PTE Results Screen (#results or #results-screen) opens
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

    // 2) Attach Live Soundwave Visualizer beside Dr. Elena without touching #audio-btn text/click
    function syncElenaSoundwave() {
        document.querySelectorAll(".audio-player").forEach(function(player) {
            var btn = player.querySelector(".play-btn");
            if (!btn) return;
            if (!player.querySelector(".elena-live-wave-box")) {
                var wb = document.createElement("div");
                wb.className = "elena-live-wave-box";
                var bars = "";
                for (var i = 0; i < 12; i++) {
                    bars += '<span style="animation-delay:' + ((i % 5) * 0.11).toFixed(2) + 's"></span>';
                }
                wb.innerHTML = bars;
                btn.insertAdjacentElement("afterend", wb);
            }
            if (btn.classList.contains("playing")) {
                player.classList.add("is-speaking");
            } else {
                player.classList.remove("is-speaking");
            }
        });
    }
    syncElenaSoundwave();
    new MutationObserver(syncElenaSoundwave).observe(document.body, {
        childList: true, subtree: true, attributes: true, attributeFilter: ["class"]
    });
});
