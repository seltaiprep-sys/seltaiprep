// ============ MAP VISUALIZATION ============

function renderMap(containerId, locations) {
    const container = document.getElementById(containerId);
    if (!container) return;

    const cols = 4;
    const rows = 2;
    const width = 400;
    const height = 200;
    const cellW = width / cols;
    const cellH = height / rows;

    let svg = `
        <svg width="${width}" height="${height}" 
             style="border:1px solid #ccc; border-radius:8px; background:#f8f9fa;">
    `;

    locations.forEach((loc, index) => {
        const row = Math.floor(index / cols);
        const col = index % cols;
        const cx = col * cellW + cellW / 2;
        const cy = row * cellH + cellH / 2;

        svg += `
            <g>
                <circle cx="${cx}" cy="${cy}" r="16" fill="#007bff" stroke="#fff" stroke-width="2" />
                <text x="${cx}" y="${cy + 5}" text-anchor="middle" fill="white" font-weight="bold" font-size="14">
                    ${loc.letter}
                </text>
                <text x="${cx}" y="${cy + 30}" text-anchor="middle" font-size="12" fill="#333">
                    ${loc.name}
                </text>
            </g>
        `;
    });

    svg += `</svg>`;
    container.innerHTML = svg;
}

// ============ RENDER MAPS ON PAGE LOAD ============
document.addEventListener('DOMContentLoaded', function() {
    // Assume you have a global variable `questionsData` injected from the backend
    if (typeof questionsData !== 'undefined') {
        questionsData.forEach(q => {
            if (q.type === 'map_labeling') {
                const containerId = `map-container-${q.id}`;
                if (document.getElementById(containerId)) {
                    renderMap(containerId, q.map_locations);
                }
            }
        });
    }

    // ═══ PAGE TRANSITION CROSS-FADE ═══
    document.body.classList.add('fade-in');

    // Intercept internal nav clicks for a smooth exit fade
    document.addEventListener('click', function (e) {
        const link = e.target.closest('a[href]');
        if (!link) return;
        const href = link.getAttribute('href');
        if (!href || href.startsWith('#') || href.startsWith('http') || href.startsWith('mailto:')) return;
        if (link.target === '_blank') return;
        if (link.hasAttribute('download')) return;
        if (link.onclick) return;
        e.preventDefault();
        document.body.classList.remove('fade-in');
        document.body.classList.add('fade-out');
        setTimeout(() => { window.location.href = href; }, 220);
    });
});

// ═══ NAVIGATION UNDERLINE DRAW ═══
document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('nav a, .nav-links a, .header a, .admin-header a').forEach(function (a) {
        a.addEventListener('mouseenter', function () {
            a.style.transition = 'all 0.2s ease';
            a.style.transform = 'translateY(-1px)';
        });
        a.addEventListener('mouseleave', function () {
            a.style.transform = 'translateY(0)';
        });
    });
});