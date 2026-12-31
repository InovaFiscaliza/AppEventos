/**
 * Seletor de ponto no mapa (Leaflet), compartilhado pelos formulários.
 *
 * O diálogo vem de layout/templates/partials/map_picker.html. Cada botão com
 * `data-mapa-latitude` e `data-mapa-longitude` (ids dos campos) abre o mapa;
 * `data-mapa-titulo` troca o título do diálogo. Quando os campos ainda não têm
 * ponto, `data-mapa-centro` ("latitude,longitude", como a do evento) centraliza
 * o mapa e, sem ele, `data-mapa-uf` (sigla da UF) enquadra o estado.
 *
 * 1. Elementos da página.
 * 2. Mapa: criação, abertura, tamanho e zoom pela roda do mouse.
 * 3. Confirmação: copia o ponto para os campos e dispara `input` e `change`,
 *    para o formulário reagir como se o usuário tivesse digitado (o de evento,
 *    por exemplo, consulta o município).
 * 4. Inicialização. Sem o Leaflet (CDN fora do ar), os botões ficam desabilitados.
 */
(() => {
    "use strict";

    // =========================================================================
    // 1. Elementos da página
    // =========================================================================

    const mapDialog = document.getElementById("dialog-mapa");
    if (!mapDialog) return;

    const mapTitle = document.getElementById("titulo-mapa");
    const expandMapButton = document.getElementById("expandir-mapa");
    const scrollZoomCheckbox = document.getElementById("zoom-scroll-mapa");
    const cancelMapButton = document.getElementById("cancelar-mapa");
    const confirmMapButton = document.getElementById("confirmar-mapa");
    const OPEN_BUTTON = "[data-mapa-latitude][data-mapa-longitude]";

    // =========================================================================
    // 2. Mapa
    // =========================================================================

    /** Centro e zoom iniciais sem ponto informado: o Brasil inteiro. */
    const INITIAL_MAP_VIEW = { center: [-14.2, -51.9], zoom: 4 };
    /** Zoom ao abrir sobre um ponto já informado nos campos. */
    const POINT_ZOOM = 15;
    /** Zoom ao abrir no centro do botão: o local do evento e os bairros em volta. */
    const CENTER_ZOOM = 14;
    /**
     * Retângulo aproximado de cada UF: [[sul, oeste], [norte, leste]], em graus.
     * Só enquadra o mapa; não valida o ponto.
     */
    const STATE_BOUNDS = {
        AC: [[-11.15, -73.99], [-7.11, -66.62]],
        AL: [[-10.50, -38.24], [-8.81, -35.15]],
        AM: [[-9.82, -73.80], [2.25, -56.10]],
        AP: [[-1.24, -54.88], [4.44, -49.88]],
        BA: [[-18.35, -46.62], [-8.53, -37.34]],
        CE: [[-7.86, -41.42], [-2.78, -37.25]],
        DF: [[-16.05, -48.29], [-15.50, -47.31]],
        ES: [[-21.30, -41.88], [-17.89, -39.66]],
        GO: [[-19.50, -53.25], [-12.39, -45.91]],
        MA: [[-10.26, -48.76], [-1.04, -41.80]],
        MG: [[-22.92, -51.05], [-14.23, -39.86]],
        MS: [[-24.07, -58.17], [-17.17, -50.92]],
        MT: [[-18.04, -61.63], [-7.35, -50.22]],
        PA: [[-9.84, -58.90], [2.59, -46.06]],
        PB: [[-8.30, -38.77], [-6.03, -34.79]],
        PE: [[-9.48, -41.36], [-7.27, -34.81]],
        PI: [[-10.93, -45.99], [-2.74, -40.37]],
        PR: [[-26.72, -54.62], [-22.52, -48.02]],
        RJ: [[-23.37, -44.89], [-20.76, -40.96]],
        RN: [[-6.98, -38.58], [-4.83, -34.97]],
        RO: [[-13.69, -66.81], [-7.97, -59.77]],
        RR: [[-1.58, -64.83], [5.27, -58.89]],
        RS: [[-33.75, -57.65], [-27.08, -49.69]],
        SC: [[-29.35, -53.84], [-25.96, -48.36]],
        SE: [[-11.57, -38.25], [-9.51, -36.39]],
        SP: [[-25.31, -53.11], [-19.78, -44.16]],
        TO: [[-13.47, -50.74], [-5.17, -45.70]],
    };

    /** Instância do Leaflet, criada na primeira abertura e reutilizada nas seguintes. */
    let pickerMap;
    /** Marcador do Leaflet, reaproveitado a cada clique. */
    let pickerMarker;
    /** Ponto clicado na abertura atual. Só vai para os campos ao confirmar. */
    let selectedPoint = null;
    /** Campos de latitude e longitude do botão que abriu o mapa. */
    let target = null;

    /** Cria o mapa e o marcador. Chamada com o diálogo já aberto, para o mapa ter dimensões. */
    function createMap() {
        pickerMap = L.map("mapa-selecao", { scrollWheelZoom: scrollZoomCheckbox.checked })
            .setView(INITIAL_MAP_VIEW.center, INITIAL_MAP_VIEW.zoom);

        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
            maxZoom: 19,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
        }).addTo(pickerMap);

        pickerMarker = L.marker([0, 0]);
        pickerMap.on("click", ({ latlng }) => {
            // wrap() traz de volta longitudes de cliques além de ±180°.
            selectedPoint = latlng.wrap();
            pickerMarker.setLatLng(selectedPoint).addTo(pickerMap);
            confirmMapButton.disabled = false;
        });
    }

    /**
     * Ponto já informado nos campos, se os dois forem válidos.
     * @returns {[number, number] | null}
     */
    function currentPoint() {
        const { latitude, longitude } = target;
        if (!latitude.value || !longitude.value ||
            !latitude.validity.valid || !longitude.validity.valid) {
            return null;
        }
        return [Number(latitude.value), Number(longitude.value)];
    }

    /**
     * Enquadra o mapa quando ainda não há ponto: no centro do botão
     * (data-mapa-centro), na UF dele (data-mapa-uf) ou no Brasil inteiro.
     * @param {HTMLButtonElement} button
     */
    function showStartingView(button) {
        const { mapaCentro: center, mapaUf: state } = button.dataset;
        if (center) {
            pickerMap.setView(center.split(",").map(Number), CENTER_ZOOM);
        } else if (STATE_BOUNDS[state]) {
            pickerMap.fitBounds(STATE_BOUNDS[state]);
        } else {
            pickerMap.setView(INITIAL_MAP_VIEW.center, INITIAL_MAP_VIEW.zoom);
        }
    }

    /**
     * Abre o mapa para os campos do botão clicado, no ponto já informado ou,
     * sem ele, no enquadramento inicial do botão.
     * @param {HTMLButtonElement} button
     */
    function openMapSelection(button) {
        target = {
            latitude: document.getElementById(button.dataset.mapaLatitude),
            longitude: document.getElementById(button.dataset.mapaLongitude),
        };
        mapTitle.textContent = button.dataset.mapaTitulo || "Local";
        mapDialog.showModal();
        if (!pickerMap) createMap();

        selectedPoint = null;
        confirmMapButton.disabled = true;
        // O Leaflet mede o contêiner; após abrir o diálogo, as dimensões mudaram.
        pickerMap.invalidateSize();

        const point = currentPoint();
        if (point) {
            pickerMarker.setLatLng(point).addTo(pickerMap);
            pickerMap.setView(point, POINT_ZOOM);
        } else {
            pickerMarker.remove();
            showStartingView(button);
        }
    }

    /** Alterna entre o tamanho normal e o expandido do diálogo. */
    function toggleMapSize() {
        const expanded = mapDialog.classList.toggle("mapa-expandido");
        expandMapButton.textContent = expanded ? "Restaurar tamanho" : "Expandir mapa";
        pickerMap?.invalidateSize();
    }

    /** Liga ou desliga o zoom pela roda do mouse, conforme a caixa de seleção. */
    function applyScrollZoom() {
        if (!pickerMap) return;
        if (scrollZoomCheckbox.checked) {
            pickerMap.scrollWheelZoom.enable();
        } else {
            pickerMap.scrollWheelZoom.disable();
        }
    }

    // =========================================================================
    // 3. Confirmação
    // =========================================================================

    /** Copia o ponto para os campos, com a precisão gravada no banco (6 casas). */
    function applyMapPoint() {
        if (!selectedPoint || !target) return;

        target.latitude.value = selectedPoint.lat.toFixed(6);
        target.longitude.value = selectedPoint.lng.toFixed(6);
        mapDialog.close();
        for (const input of [target.latitude, target.longitude]) {
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }
        // Um change só, depois dos dois valores: quem consulta o ponto o faz uma vez.
        target.longitude.dispatchEvent(new Event("change", { bubbles: true }));
    }

    // =========================================================================
    // 4. Inicialização
    // =========================================================================

    for (const button of document.querySelectorAll(OPEN_BUTTON)) {
        button.disabled = !window.L;
    }
    // No documento: vale também para botões incluídos depois (estações da UTE).
    document.addEventListener("click", (event) => {
        const button = event.target.closest(OPEN_BUTTON);
        if (button && window.L) openMapSelection(button);
    });
    expandMapButton.addEventListener("click", toggleMapSize);
    scrollZoomCheckbox.addEventListener("change", applyScrollZoom);
    cancelMapButton.addEventListener("click", () => mapDialog.close());
    confirmMapButton.addEventListener("click", applyMapPoint);
})();
