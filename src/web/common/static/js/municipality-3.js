/**
 * Município pelo ponto, nos registros com local próprio (emissão suspeita,
 * incidente, estações da UTE).
 *
 * Como no cadastro de evento, o município é só leitura: sai quando latitude ou
 * longitude mudam e volta pela consulta ao Ibama (rota lookup_municipality).
 * Cada ponto da tela é um elemento data-ponto com os campos data-latitude,
 * data-longitude e os de common/partials/municipality_field.html. Os eventos são
 * delegados ao formulário: valem para as estações incluídas depois.
 *
 * Se a consulta falhar ou o ponto não tiver município, aparece a lista dos
 * municípios da UF do evento, onde o formulário a tiver (emissão e incidente, em
 * que o município é obrigatório). Mudar o ponto refaz a consulta.
 *
 * O campo do município dispara change ao mudar, para quem o mostra em outro lugar.
 */
(() => {
    "use strict";

    const form = document.querySelector("form[data-registro]");
    if (!form || form.classList.contains("form-somente-leitura")) return;

    const COORDINATES = "[data-latitude], [data-longitude]";
    const CHOOSE = "Escolha o município na lista.";
    /** Consulta em andamento em cada ponto. */
    const lookups = new Map();

    /** @returns {HTMLElement[]} Pontos da tela. */
    const points = () => [...form.querySelectorAll("[data-ponto]")];

    /**
     * Lê o ponto, se as duas coordenadas forem válidas.
     * @param {HTMLElement} point Elemento data-ponto.
     * @returns {URLSearchParams|null} Parâmetros da consulta.
     */
    function coordinates(point) {
        const latitude = point.querySelector("[data-latitude]");
        const longitude = point.querySelector("[data-longitude]");
        const isValid = [latitude, longitude].every((input) => input.value && input.validity.valid);
        return isValid ? new URLSearchParams({ latitude: latitude.value, longitude: longitude.value }) : null;
    }

    /**
     * Escreve o município e a mensagem de um ponto.
     * @param {HTMLElement} point Elemento data-ponto.
     * @param {{code: number, name: string, state: string}|null} found Município, ou null.
     * @param {string} [message] Situação da consulta.
     */
    function showMunicipality(point, found, message = "") {
        const input = point.querySelector("[data-municipio]");
        const code = point.querySelector("[data-municipio-codigo]");
        const text = found ? `${found.name}/${found.state}` : "";
        const hasChanged = input.value !== text;
        input.value = text;
        if (code) code.value = found ? found.code : "";
        point.querySelector("[data-municipio-status]").textContent = message;
        if (hasChanged) input.dispatchEvent(new Event("change", { bubbles: true }));
    }

    /**
     * Mostra ou esconde a lista de municípios, sem escolha feita.
     * @param {HTMLElement} point Elemento data-ponto.
     * @param {boolean} isOffered Se a lista aparece.
     * @returns {boolean} Se o formulário tem a lista.
     */
    function offerList(point, isOffered) {
        const list = point.querySelector("[data-municipio-lista]");
        if (!list) return false;
        list.value = "";
        list.closest("[data-municipio-alternativa]").hidden = !isOffered;
        return true;
    }

    /**
     * Usa o município escolhido na lista.
     * @param {HTMLSelectElement} list Lista de municípios.
     */
    function chooseFromList(list) {
        const [name, state] = list.selectedOptions[0].text.trim().split("/");
        const found = list.value ? { code: list.value, name, state } : null;
        showMunicipality(list.closest("[data-ponto]"), found, found ? "Município escolhido na lista." : CHOOSE);
    }

    /**
     * Tira o município, que era do ponto anterior, e interrompe a consulta dele.
     * @param {HTMLElement} point Elemento data-ponto.
     */
    function clearMunicipality(point) {
        lookups.get(point)?.abort();
        lookups.delete(point);
        offerList(point, false);
        showMunicipality(point, null);
    }

    /**
     * Identifica o município do ponto, se ele estiver completo.
     * @param {HTMLElement} point Elemento data-ponto.
     * @returns {Promise<void>}
     */
    async function lookupMunicipality(point) {
        clearMunicipality(point);
        const params = coordinates(point);
        if (!params) return;

        const lookup = new AbortController();
        lookups.set(point, lookup);
        showMunicipality(point, null, "Identificando município…");
        let found = null;
        let message = "";
        try {
            const url = point.querySelector("[data-municipio]").dataset.consultaUrl;
            const response = await fetch(`${url}?${params}`, { signal: lookup.signal });
            if (!response.ok) throw new Error(String(response.status));
            // O servidor devolve null quando o ponto não tem município único.
            found = await response.json();
            if (!found) message = "Nenhum município identificado nesse ponto.";
        } catch {
            message = "Não foi possível consultar o município.";
        }
        if (lookup.signal.aborted) return;
        lookups.delete(point);
        if (!found && offerList(point, true)) message += ` ${CHOOSE}`;
        showMunicipality(point, found, message);
    }

    /**
     * Identifica o município que falta num ponto já preenchido (do ato da UTE ou
     * de um envio recusado). Estação fechada espera abrir: um ato pode ter muitas.
     * @param {HTMLElement} point Elemento data-ponto.
     */
    function completeMunicipality(point) {
        const isClosed = point.closest("details:not([open])");
        if (!isClosed && !lookups.has(point) && !point.querySelector("[data-municipio]").value) {
            lookupMunicipality(point);
        }
    }

    form.addEventListener("input", (event) => {
        if (event.target.matches(COORDINATES)) clearMunicipality(event.target.closest("[data-ponto]"));
    });
    // O mapa dispara um change só, na longitude, depois de preencher os dois campos.
    form.addEventListener("change", (event) => {
        if (event.target.matches(COORDINATES)) lookupMunicipality(event.target.closest("[data-ponto]"));
        if (event.target.matches("[data-municipio-lista]")) chooseFromList(event.target);
    });
    // toggle não borbulha: só a captura o vê no formulário.
    form.addEventListener("toggle", (event) => {
        event.target.querySelectorAll("[data-ponto]").forEach(completeMunicipality);
    }, true);

    // O navegador não valida campo somente leitura.
    form.addEventListener("submit", (event) => {
        if (event.defaultPrevented) return;
        for (const point of points()) {
            const input = point.querySelector("[data-municipio]");
            const isWaiting = lookups.has(point);
            if (!isWaiting && (input.value || !("obrigatorio" in input.dataset))) continue;
            event.preventDefault();
            const list = point.querySelector("[data-municipio-alternativa]:not([hidden]) [data-municipio-lista]");
            if (list) {
                point.querySelector("[data-municipio-status]").textContent = CHOOSE;
                list.focus();
                return;
            }
            // Sem lista a oferecer (evento sem UF), tenta a consulta de novo.
            if (!isWaiting) lookupMunicipality(point);
            const details = point.closest("details");
            if (details) details.open = true;
            point.querySelector("[data-municipio-status]").textContent =
                "Identificando município… Salve de novo quando ele aparecer.";
            input.focus();
            return;
        }
    });

    points().forEach(completeMunicipality);
})();
