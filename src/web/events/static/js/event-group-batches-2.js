/**
 * Consulta › Grupo de eventos, modo de edição: impede faixas de etiquetas
 * sobrepostas antes do envio.
 *
 * Junta o que a página propõe gravar: as faixas gravadas, como estão nos campos
 * e sem as marcadas para excluir, e as faixas do Novo lote. Aplica a mesma regra
 * do servidor (LabelBatchWriter._check_overlap), que continua conferindo tudo na
 * gravação.
 *
 * 1. Leitura: as faixas propostas.
 * 2. Regra: quando duas faixas não podem coexistir.
 * 3. Aviso: lista os conflitos, marca as linhas e segura o envio.
 */
(() => {
    "use strict";

    const form = document.querySelector("form.consulta-grupo");
    if (!form) return;

    const SINGLE_PLACE = "UM_LOCAL";
    // Escopos do Novo lote e a permissão de cada um (BATCH_SCOPES no servidor).
    const SCOPE_PERMISSIONS = { all: "TODOS", forbidden: "NAO_PERMITIDO", regional: SINGLE_PLACE };
    const alertBox = document.getElementById("conflitos-etiquetas");
    const newRangesBox = form.querySelector(".consulta-lote-novo .etiquetas-faixas");
    const scopeSelect = document.getElementById("lote-vale");
    const eventSelect = document.getElementById("lote-evento");

    // =========================================================================
    // 1. Leitura
    // =========================================================================

    /**
     * Converte o número digitado; texto inválido fica para a conferência do servidor.
     * @param {string} value Valor do campo.
     * @returns {number} Número, ou NaN.
     */
    function toNumber(value) {
        return /^[0-9]+$/.test(value.trim()) ? Number(value) : Number.NaN;
    }

    /**
     * Faixas gravadas, como ficarão depois de salvar.
     * @returns {Array<{row: HTMLElement, code: string, first: number, last: number,
     *     permission: string, event: string}>} Uma por linha não marcada para excluir.
     */
    function savedRanges() {
        return Array.from(form.querySelectorAll("tr[data-lote]"))
            .filter((row) => !row.querySelector('[name="deleted_batch_ids"]').checked)
            .map((row) => ({
                row,
                code: row.querySelector('[name="batch_acronyms"]').value,
                first: toNumber(row.querySelector('[name="batch_initial_numbers"]').value),
                last: toNumber(row.querySelector('[name="batch_final_numbers"]').value),
                permission: row.dataset.permissao,
                event: row.querySelector('[name="batch_event_ids"]').value,
            }));
    }

    /**
     * Permissão e evento que o Novo lote dará às faixas dele.
     * @returns {{permission: string, event: string}} Evento vazio fora do regional.
     */
    function newOwner() {
        const permission = SCOPE_PERMISSIONS[scopeSelect.value] ?? "";
        return { permission, event: permission === SINGLE_PLACE ? eventSelect.value : "" };
    }

    /**
     * Faixas já acrescentadas ao Novo lote.
     * @returns {Array<object>} No mesmo formato de savedRanges; nenhuma se o bloco
     *     estiver escondido (grupo sem teste de etiquetagem).
     */
    function newRanges() {
        if (getComputedStyle(newRangesBox.closest(".etiquetas-bloco")).display === "none") return [];
        return Array.from(newRangesBox.querySelectorAll("tr[data-faixa]"), (row) => {
            const [code, first, last] = Array.from(row.querySelectorAll("input"), (input) => input.value);
            return { row, code, first: toNumber(first), last: toNumber(last || first), ...newOwner() };
        });
    }

    // =========================================================================
    // 2. Regra
    // =========================================================================

    /**
     * Indica se dois lotes valem no mesmo evento (LabelBatch.meets).
     * @param {object} one Faixa.
     * @param {object} other Outra faixa.
     * @returns {boolean} False só para lotes regionais de eventos diferentes ou
     *     que ainda aguardam o evento.
     */
    function meets(one, other) {
        if (one.permission !== SINGLE_PLACE || other.permission !== SINGLE_PLACE) return true;
        return one.event !== "" && one.event === other.event;
    }

    /**
     * Indica se as faixas repetem números onde as etiquetas se confundiriam: com
     * o mesmo prefixo, ou em lotes que valem num mesmo evento.
     * @param {object} one Faixa.
     * @param {object} other Outra faixa.
     * @returns {boolean} True se não podem coexistir.
     */
    function conflicts(one, other) {
        const overlap = one.first <= other.last && other.first <= one.last;
        const sameCode = normalize(one.code) === normalize(other.code);
        return overlap && (sameCode || meets(one, other));
    }

    /**
     * Prefixo como o servidor o compara.
     * @param {string} code Prefixo digitado.
     * @returns {string} Sem espaços sobrando e em minúsculas.
     */
    function normalize(code) {
        return code.trim().replace(/\s+/g, " ").toLowerCase();
    }

    /**
     * Texto da faixa nas mensagens, como no restante da página.
     * @param {object} range Faixa.
     * @returns {string} Prefixo e números com cinco dígitos.
     */
    function describe(range) {
        const pad = (number) => String(number).padStart(5, "0");
        return `${range.code.trim() || "sem prefixo"} (${pad(range.first)} a ${pad(range.last)})`;
    }

    // =========================================================================
    // 3. Aviso
    // =========================================================================

    /**
     * Confere todas as faixas propostas, marca as que conflitam e lista o motivo.
     * @returns {number} Quantidade de conflitos.
     */
    function check() {
        const ranges = [...savedRanges(), ...newRanges()]
            .filter((range) => Number.isInteger(range.first) && Number.isInteger(range.last));
        const messages = [];
        const marked = new Set();
        ranges.forEach((range, index) => {
            for (const other of ranges.slice(index + 1)) {
                if (!conflicts(range, other)) continue;
                messages.push(`A faixa ${describe(range)} se sobrepõe à faixa ${describe(other)}.`);
                marked.add(range.row).add(other.row);
            }
        });
        for (const row of form.querySelectorAll("tr[data-lote], tr[data-faixa]")) {
            row.classList.toggle("consulta-faixa-conflito", marked.has(row));
        }
        alertBox.replaceChildren(...messages.map((message) => {
            const item = document.createElement("p");
            item.textContent = message;
            return item;
        }));
        alertBox.hidden = messages.length === 0;
        return messages.length;
    }

    // O Novo lote recusa, ao adicionar, a faixa que bate com uma gravada.
    newRangesBox.findConflict = (typed) => {
        const candidate = { ...typed, ...newOwner() };
        const other = savedRanges().find((range) => conflicts(candidate, range));
        return other ? `A faixa ${describe(candidate)} se sobrepõe à faixa ${describe(other)}.` : null;
    };

    form.addEventListener("input", check);
    form.addEventListener("change", check);
    // As faixas do Novo lote entram e saem da lista sem evento de formulário.
    new MutationObserver(check).observe(newRangesBox.querySelector("tbody"), { childList: true });
    // Depois da captura de label-fields, que acrescenta a faixa ainda digitada.
    form.addEventListener("submit", (event) => {
        if (!check()) return;
        event.preventDefault();
        alertBox.focus();
    });
    check();
})();
