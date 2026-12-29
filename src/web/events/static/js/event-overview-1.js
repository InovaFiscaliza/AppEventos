/**
 * Mapa do local do evento, na página inicial: só mostra o ponto, sem edição.
 *
 * O contêiner #evento-mapa traz `data-latitude` e `data-longitude`. Sem o
 * Leaflet (CDN fora do ar), continua oculto e ficam as coordenadas em texto.
 */
(() => {
    "use strict";

    const container = document.getElementById("evento-mapa");
    if (!container || !window.L) return;

    const point = [Number(container.dataset.latitude), Number(container.dataset.longitude)];
    // O Leaflet mede o contêiner, que precisa estar visível.
    container.hidden = false;
    // Sem zoom pela roda do mouse: a página rola por cima do mapa.
    const map = L.map(container, { scrollWheelZoom: false }).setView(point, 13);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(map);
    L.marker(point, { interactive: false, keyboard: false }).addTo(map);
})();
