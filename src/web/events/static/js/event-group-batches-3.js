/**
 * Consulta › Grupo de eventos, modo de edição: impede faixas de etiquetas
 * sobrepostas antes do envio.
 *
 * Junta o que a página propõe gravar: as faixas gravadas, como estão nos campos
 * e sem as marcadas para excluir, e as novas. A regra é a de label-fields-<n>.js
 * (window.LabelFields), carregado antes; o servidor confere tudo na gravação.
 *
 * 1. Leitura: as faixas propostas.
 * 2. Aviso: lista os conflitos, marca as linhas e segura o envio.
 */
(() => {
    "use strict";

    const form = document.querySelector("form.consulta-grupo");
    if (!form) return;

    const { readRanges, conflicts, describe } = window.LabelFields;
    const alertBox = document.getElementById("conflitos-etiquetas");
    const newRangesBox = form.querySelector(".consulta-lote-novo .etiquetas-faixas");

    // =========================================================================
    // 1. Leitura
    // =========================================================================

    /**
     * Faixas gravadas, como ficarão depois de salvar.
     * @returns {Array<object>} No formato de LabelFields.readRanges, uma por linha
     *     não marcada para excluir.
     */
    function savedRanges() {
        return Array.from(form.querySelectorAll("tr[data-lote]"))
            .filter((row) => !row.querySelector('[name="deleted_batch_ids"]').checked)
            .map((row) => {
                const read = (name) => row.querySelector(`[name="batch_${name}"]`).value.trim();
                return {
                    row,
                    scope: row.dataset.escopo,
                    event: read("event_ids"),
                    code: read("acronyms"),
                    first: read("initial_numbers"),
                    last: read("final_numbers"),
                };
            });
    }

    /**
     * Faixas novas, já acrescentadas à lista.
     * @returns {Array<object>} Nenhuma se o bloco estiver escondido (grupo sem
     *     teste de etiquetagem).
     */
    function newRanges() {
        const isHidden = getComputedStyle(newRangesBox.closest(".etiquetas-bloco")).display === "none";
        return isHidden ? [] : readRanges(newRangesBox);
    }

    // =========================================================================
    // 2. Aviso
    // =========================================================================

    /**
     * Confere todas as faixas propostas, marca as que conflitam e lista o motivo.
     * @returns {number} Quantidade de conflitos.
     */
    function check() {
        const ranges = [...savedRanges(), ...newRanges()]
            .filter((range) => /^[0-9]+$/.test(range.first) && /^[0-9]+$/.test(range.last));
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

    // Ao adicionar, a faixa que bate com uma gravada é recusada.
    newRangesBox.findConflict = (typed) => {
        const other = savedRanges().find((range) => conflicts(typed, range));
        return other ? `A faixa ${describe(typed)} se sobrepõe à faixa ${describe(other)}.` : null;
    };

    form.addEventListener("input", check);
    form.addEventListener("change", check);
    // As faixas novas entram e saem da lista sem evento de formulário.
    new MutationObserver(check).observe(newRangesBox.querySelector("tbody"), { childList: true });
    // Depois da captura de label-fields, que acrescenta a faixa ainda digitada.
    form.addEventListener("submit", (event) => {
        if (!check()) return;
        event.preventDefault();
        alertBox.focus();
    });
    check();
})();
