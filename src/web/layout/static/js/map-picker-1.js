/**
 * Seletor de ponto no mapa (Leaflet), compartilhado pelos formulários.
 *
 * O diálogo vem de layout/templates/map_picker.html. Cada botão com
 * `data-mapa-latitude` e `data-mapa-longitude` (ids dos campos) abre o mapa;
 * `data-mapa-titulo` troca o título do diálogo.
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
    const openButtons = document.querySelectorAll("[data-mapa-latitude][data-mapa-longitude]");

    // =========================================================================
    // 2. Mapa
    // =========================================================================

    /** Centro e zoom iniciais sem ponto informado: o Brasil inteiro. */
    const INITIAL_MAP_VIEW = { center: [-14.2, -51.9], zoom: 4 };
    /** Zoom ao abrir sobre um ponto já informado nos campos. */
    const POINT_ZOOM = 15;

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
     * Abre o mapa para os campos do botão clicado, centrado no ponto já informado.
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
            pickerMap.setView(INITIAL_MAP_VIEW.center, INITIAL_MAP_VIEW.zoom);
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

    for (const button of openButtons) {
        button.disabled = !window.L;
        button.addEventListener("click", () => openMapSelection(button));
    }
    expandMapButton.addEventListener("click", toggleMapSize);
    scrollZoomCheckbox.addEventListener("change", applyScrollZoom);
    cancelMapButton.addEventListener("click", () => mapDialog.close());
    confirmMapButton.addEventListener("click", applyMapPoint);
})();
