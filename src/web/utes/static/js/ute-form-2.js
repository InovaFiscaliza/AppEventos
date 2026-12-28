/**
 * Estações do formulário de UTE: cartões que abrem e fecham, cada um com a
 * tabela das frequências autorizadas.
 *
 * Os campos levam os nomes das listas station_*, que o servidor lê na ordem da
 * tela. As frequências de uma estação vão num input hidden só
 * (station_frequencies), uma por linha, como "467,15 / 12,5". A entidade e as
 * utilidades (window.RecordForm) vêm de common/static/js/record-form-<n>.js,
 * carregado antes.
 */
(() => {
    "use strict";

    const list = document.getElementById("ute-estacoes");
    if (!list) return;

    const { form, removeButton } = window.RecordForm;
    const template = document.getElementById("ute-estacao-modelo");
    const municipalities = document.getElementById("ute-municipios");
    const counter = document.getElementById("ute-estacoes-contagem");
    const listError = document.getElementById("ute-estacoes-erro");
    const addButton = document.getElementById("ute-estacao-adicionar");
    /** Distingue os ids das estações incluídas na tela. */
    let added = 0;

    // --- Estações ---

    /** @returns {HTMLElement[]} Cartões das estações. */
    const stations = () => [...list.querySelectorAll("[data-estacao]")];

    /**
     * Campo de uma estação pelo nome enviado.
     * @param {HTMLElement} station Cartão.
     * @param {string} name Nome sem o prefixo station_.
     * @returns {HTMLInputElement|HTMLSelectElement} Campo.
     */
    const field = (station, name) => station.querySelector(`[name="station_${name}"]`);

    /**
     * Linhas de frequência de uma estação.
     * @param {HTMLElement} station Cartão.
     * @returns {HTMLTableRowElement[]} Linhas da tabela.
     */
    const frequencyRows = (station) => [...station.querySelectorAll("tr[data-mhz]")];

    /**
     * Refaz o que depende dos campos: o resumo do cartão, o rótulo do × e as
     * frequências a enviar.
     * @param {HTMLElement} station Cartão.
     */
    function refreshStation(station) {
        const rows = frequencyRows(station);
        const name = `Estação ${field(station, "numbers").value}`.trim();
        const total = `${rows.length} ${rows.length === 1 ? "frequência" : "frequências"}`;
        const place = [field(station, "locations").value.trim(), field(station, "municipalities").value];
        station.querySelector("[data-estacao-nome]").textContent = name;
        station.querySelector("[data-estacao-resumo]").textContent = [...place, total].filter(Boolean).join(" · ");
        const remove = station.querySelector("[data-estacao-remover]");
        remove.title = `Remover ${name.toLowerCase()}`;
        remove.setAttribute("aria-label", remove.title);
        station.querySelector(".teste-emissoes-vazio").hidden = rows.length > 0;
        field(station, "frequencies").value = rows
            .map((row) => `${row.dataset.mhz} / ${row.dataset.khz}`)
            .join("\n");
    }

    /** Atualiza o total de estações. */
    function refreshCounter() {
        const total = stations().length;
        counter.textContent = `${total} ${total === 1 ? "estação" : "estações"}`;
    }

    /**
     * Completa a lista de municípios de um cartão aberto, mantendo o escolhido
     * (o do ato pode ser de outra UF).
     * @param {HTMLElement} station Cartão.
     */
    function fillMunicipalities(station) {
        const select = field(station, "municipalities");
        if (select.dataset.completo) return;
        select.dataset.completo = "1";
        const chosen = select.value;
        select.options.length = 1;
        select.append(municipalities.content.cloneNode(true));
        select.value = chosen;
        if (select.value !== chosen) select.add(new Option(chosen, chosen, true, true));
    }

    /**
     * Prepara um cartão que está na página.
     * @param {HTMLElement} station Cartão.
     */
    function setUpStation(station) {
        const details = station.querySelector("details");
        if (details.open) fillMunicipalities(station);
        details.addEventListener("toggle", () => {
            if (details.open) fillMunicipalities(station);
        });
        refreshStation(station);
    }

    /** Inclui uma estação vazia, com o maior número da lista mais um. */
    function addStation() {
        const numbers = stations().map((station) => Number(field(station, "numbers").value) || 0);
        added += 1;
        const copy = template.content.cloneNode(true);
        const attributes = ["id", "for", "data-mapa-latitude", "data-mapa-longitude"];
        for (const name of attributes) {
            for (const element of copy.querySelectorAll(`[${name}$="-nova"]`)) {
                element.setAttribute(name, `${element.getAttribute(name)}-${added}`);
            }
        }
        list.append(copy);
        const station = list.lastElementChild;
        field(station, "numbers").value = Math.max(0, ...numbers) + 1;
        setUpStation(station);
        refreshCounter();
        listError.textContent = "";
        field(station, "municipalities").focus();
    }

    // --- Frequências ---

    /**
     * Lê uma medida digitada, com vírgula ou ponto decimal.
     * @param {HTMLInputElement} input Campo.
     * @returns {string} Medida com vírgula (ex.: "467,15"), ou vazio se inválida.
     */
    function measure(input) {
        const value = input.value.trim().replace(",", ".");
        return /^\d+(\.\d+)?$/.test(value) && Number(value) > 0 ? value.replace(".", ",") : "";
    }

    /**
     * Mostra o erro de uma estação e abre o cartão dela.
     * @param {HTMLElement} station Cartão.
     * @param {string} message Mensagem, ou vazio para tirar a anterior.
     */
    function showError(station, message) {
        station.querySelector("[data-estacao-erro]").textContent = message;
        if (message) station.querySelector("details").open = true;
    }

    /**
     * Inclui na tabela a frequência digitada, conferida.
     * @param {HTMLElement} station Cartão.
     */
    function addFrequency(station) {
        const inputs = [station.querySelector("[data-frequencia]"), station.querySelector("[data-largura]")];
        const [mhz, khz] = inputs.map(measure);
        const isListed = frequencyRows(station)
            .some((row) => row.dataset.mhz === mhz && row.dataset.khz === khz);
        const error = (!mhz && "Informe a frequência maior que zero.")
            || (!khz && "Informe a largura de banda em kHz, maior que zero.")
            || (isListed && "Esta frequência já está na lista, com a mesma largura.")
            || "";
        showError(station, error);
        if (error) return;

        const row = document.createElement("tr");
        row.dataset.mhz = mhz;
        row.dataset.khz = khz;
        for (const content of [mhz, khz, removeButton(`Remover frequência ${mhz} MHz`)]) {
            const cell = document.createElement("td");
            cell.append(content);
            row.append(cell);
        }
        station.querySelector("tbody").append(row);
        refreshStation(station);
        // A largura costuma se repetir; a frequência muda a cada linha.
        inputs[0].value = "";
        inputs[0].focus();
    }

    // --- Eventos ---

    list.addEventListener("click", (event) => {
        const station = event.target.closest("[data-estacao]");
        if (event.target.closest("[data-frequencia-adicionar]")) {
            addFrequency(station);
            return;
        }
        const button = event.target.closest(".teste-remover");
        if (!button) return;
        // O botão sai com o item: o foco vai para um lugar que ainda existe.
        const row = button.closest("tr");
        if (row) {
            row.remove();
            refreshStation(station);
            station.querySelector("[data-frequencia]").focus();
        } else {
            station.remove();
            refreshCounter();
            addButton.focus();
        }
    });
    list.addEventListener("keydown", (event) => {
        // Enter inclui a frequência em vez de enviar o formulário.
        if (event.key !== "Enter" || !event.target.matches("[data-frequencia], [data-largura]")) return;
        event.preventDefault();
        addFrequency(event.target.closest("[data-estacao]"));
    });
    for (const type of ["input", "change"]) {
        list.addEventListener(type, (event) => refreshStation(event.target.closest("[data-estacao]")));
    }
    // Campo inválido num cartão fechado: sem abri-lo, o navegador não envia nem avisa.
    list.addEventListener("invalid", (event) => {
        event.target.closest("details").open = true;
    }, true);
    addButton.addEventListener("click", addStation);

    form.addEventListener("submit", (event) => {
        if (event.defaultPrevented) return;
        if (!stations().length) {
            event.preventDefault();
            listError.textContent = "Informe ao menos uma estação com as frequências.";
            addButton.focus();
            return;
        }
        for (const station of stations()) {
            const typed = station.querySelector("[data-frequencia]");
            // O digitado e não incluído se perderia sem aviso.
            const error = (typed.value && 'Toque em "Adicionar frequência" para incluir a que foi digitada, ou apague-a.')
                || (!frequencyRows(station).length && "Adicione ao menos uma frequência a esta estação.")
                || "";
            showError(station, error);
            if (error) {
                event.preventDefault();
                typed.focus();
                return;
            }
        }
    });

    stations().forEach(setUpStation);
    refreshCounter();
})();
