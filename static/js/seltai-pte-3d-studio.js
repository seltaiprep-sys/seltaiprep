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
            player.classList.toggle("is-speaking", btn.classList.contains("playing"));
        });
    }
    setInterval(syncElenaSoundwave, 300);
});
