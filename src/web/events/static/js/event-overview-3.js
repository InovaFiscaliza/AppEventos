/**
 * Mapa do local do evento, na página dele: mostra o ponto, com zoom, sem edição.
 *
 * O contêiner #evento-mapa traz `data-latitude` e `data-longitude`. "Expandir
 * mapa" leva o mesmo mapa ao diálogo #evento-mapa-dialogo, que ocupa a janela,
 * e fechá-lo o devolve à página. Sem o Leaflet (CDN fora do ar), o mapa e o
 * botão continuam ocultos e ficam as coordenadas em texto.
 */
(() => {
    "use strict";

    const container = document.getElementById("evento-mapa");
    if (!container || !window.L) return;

    const expandButton = document.getElementById("evento-mapa-expandir");
    const dialog = document.getElementById("evento-mapa-dialogo");
    const point = [Number(container.dataset.latitude), Number(container.dataset.longitude)];
    // O Leaflet mede o contêiner, que precisa estar visível.
    container.hidden = false;
    expandButton.hidden = false;
    const map = L.map(container).setView(point, 13);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(map);
    L.marker(point, { interactive: false, keyboard: false }).addTo(map);

    // A altura muda com os blocos ao lado, ao carregar as etiquetas, e no diálogo.
    new ResizeObserver(() => map.invalidateSize()).observe(container);

    // Marca o lugar do mapa na página enquanto ele está no diálogo.
    const place = document.createComment("mapa");
    expandButton.addEventListener("click", () => {
        container.replaceWith(place);
        dialog.append(container);
        dialog.showModal();
    });
    // Vale também para o Esc.
    dialog.addEventListener("close", () => place.replaceWith(container));
    document.getElementById("evento-mapa-fechar").addEventListener("click", () => dialog.close());
})();
