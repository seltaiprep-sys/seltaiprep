document.addEventListener("DOMContentLoaded", function() {
    // 1) Inject Live Visa Officer Voice Stream Equalizer above question box in ukvi_test.html
    var qBox = document.querySelector(".question-box, #question-box");
    if (qBox && !document.getElementById("seltai-ukvi-wavebar")) {
        var wb = document.createElement("div");
        wb.id = "seltai-ukvi-wavebar";
        wb.className = "seltai-ukvi-wavebar";
        var bars = "";
        for (var i = 0; i < 16; i++) {
            bars += '<span style="animation-delay:' + ((i % 6) * 0.11).toFixed(2) + 's"></span>';
        }
        wb.innerHTML =
            '<div style="display:flex;align-items:center;gap:9px;">' +
                '<span style="width:9px;height:9px;border-radius:50%;background:#34d399;box-shadow:0 0 10px #34d399;"></span>' +
                '<strong style="font-size:12.5px;color:#ecfdf5;letter-spacing:0.3px;">🛂 3D Visa Officer Live Audio &amp; Credibility AI</strong>' +
            '</div>' +
            '<div class="seltai-ukvi-waves">' + bars + '</div>';
        qBox.insertAdjacentElement("beforebegin", wb);
    }

    // 2) Auto-scroll to top when Visa Interview Results appear
    ["results", "results-screen", "result-modal"].forEach(function(id) {
        var el = document.getElementById(id);
        if (!el) return;
        new MutationObserver(function() {
            if (el.style.display === "block" || el.style.display === "flex" || getComputedStyle(el).display !== "none") {
                window.scrollTo({ top: 0, behavior: "smooth" });
                document.documentElement.scrollTop = 0;
                document.body.scrollTop = 0;
            }
        }).observe(el, { attributes: true, attributeFilter: ["style", "class"] });
    });
});
