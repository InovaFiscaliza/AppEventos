/**
 * Consulta de uma UTE (utes/ute_query_detail.html): a sanfona das estações.
 *
 * O navegador já abre e fecha cada <details>, um por vez (o mesmo name). Aqui, com
 * espaço, a primeira estação vem aberta; no celular, a lista começa fechada, para
 * todas aparecerem.
 */
(() => {
    "use strict";

    const stations = document.querySelectorAll(".ute-sanfona > details");
    // Acima da largura em que o CSS empilha os dados da estação (utes-<n>.css).
    if (stations.length && window.matchMedia("(min-width: 601px)").matches) stations[0].open = true;

    for (const station of stations) {
        const summary = station.querySelector("summary");
        summary.addEventListener("click", () => {
            // Uma estação acima pode ter fechado e levado a linha tocada para fora da tela.
            requestAnimationFrame(() => {
                if (station.open) summary.scrollIntoView({ block: "nearest" });
            });
        });
    }
})();
